"""The PhotoFootprint panel.

- Select a photo on the map: it opens in the viewer and its footprint is drawn.
- Heading and pitch sliders redraw the footprint live; Save writes them to the photo.
- Correct heading: click a spot in the photo, then the same spot on the map (one or more
  times); heading, pitch and (from two points) roll are solved to match. Save keeps them.
- Apply to nearby photos: after saving a correction, give the same compass offset to photos
  from the same camera taken within a minute (marked "inferred").
- Click in the photo: a marker drops on the map where that pixel hits the ground.
- "Find photos" map tool: click the map, get the photos that show that spot,
  best first. Choosing one opens it with the spot marked.
"""

import math

from qgis.core import (QgsApplication, QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject,
                       QgsSettings, QgsTask, QgsVectorLayer, edit)
from qgis.gui import (QgsDockWidget, QgsMapLayerComboBox, QgsMapToolEmitPoint, QgsRubberBand,
                      QgsVertexMarker)
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                                 QListWidget, QListWidgetItem, QPushButton, QSlider,
                                 QSplitter, QVBoxLayout, QWidget)

from .. import compat
from ..auto import client as auto_client
from ..camera.attrs import CameraSetup, camera_from_attributes
from ..camera.correct import HEADING_SD, MOVE_WARN_SD, RECOMMENDED_POINTS, check_points, solve
from ..camera.model import PinholeCamera, Pose
from ..camera.skyline import RANGE_M as SKY_RANGE_M, check as skyline_check, column_us, load_photo, predicted_skyline
from ..importer.exif import read_metadata
from ..camera.uncertainty import (DEFAULT_POSITION_SD_M, INFERRED_WINDOW_MIN, PhotoInfo, heading_offset, inferred_heading,
                                  neighbours, parse_time)
from ..footprint.algorithm import raster_path
from ..footprint.compute import prepare, timed_footprint
from ..footprint.probable import (DEFAULT_SAMPLES, photo_seed, probable_footprint,
                                  uncertainty_from_attributes)
from ..geo import to_grid, true_north_offset
from ..lookup.algorithm import DEFAULT_LOOKUP_SAMPLES, photos_in_crs
from ..lookup.rank import camera_centre, find_photos, image_to_ground
from ..paths import resolve_photo_path
from ..terrain.dem import Dem
from .image_view import ImageView

DEBOUNCE_MS = 60
AUTO_MESH_KEY = "PhotoFootprint/auto_mesh_folder"
AUTO_COMMAND_KEY = "PhotoFootprint/auto_helper_command"
AUTO_OFFSET_KEY = "PhotoFootprint/auto_mesh_offset"
AUTO_COMMAND_EXAMPLE = "python -m photofootprint.auto.helper"
USER_ROLE = compat.enum_qt("ItemDataRole", "UserRole")


class _AngleControl(QWidget):
    """Slider + spin box kept in step. Calls `on_change` when the user changes either."""

    def __init__(self, minimum, maximum, on_change, wrap=False):
        super().__init__()
        self.slider = QSlider(compat.HORIZONTAL)
        self.slider.setRange(int(minimum * 10), int(maximum * 10))
        self.spin = QDoubleSpinBox()
        self.spin.setRange(minimum, maximum)
        self.spin.setDecimals(1)
        self.spin.setSuffix("°")
        self.spin.setWrapping(wrap)
        self.spin.setMinimumWidth(80)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        self.slider.valueChanged.connect(lambda v: self._set(v / 10.0, from_slider=True))
        self.spin.valueChanged.connect(lambda v: self._set(v, from_slider=False))
        self._on_change = on_change

    def _set(self, value, from_slider):
        widget = self.spin if from_slider else self.slider
        widget.blockSignals(True)
        widget.setValue(value if from_slider else int(round(value * 10)))
        widget.blockSignals(False)
        self._on_change()

    def value(self):
        return self.spin.value()

    def set_value(self, value):
        for w, v in ((self.spin, value), (self.slider, int(round(value * 10)))):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)


LARGE_HEADING_CHANGE_DEG = 45.0


NEAR_M, FAR_M = 50.0, 100.0   # bench/RESULTS-round3-4.md: a mix of near and far points does best


def point_advice(n, dists=None):
    """What n control points correct, and what more would add (spike/MAPILLARY-FINDINGS.md: with phone
    GPS, about 5 points are needed to correct the camera position as well as the direction).
    dists: horizontal distance (m) from the camera to each point. Near points (< 50 m) fix where the
    photo was taken, far points (> 100 m) fix where it points; the synthetic harness (rounds 3-4) found
    a mix of both does best."""
    if n >= RECOMMENDED_POINTS:
        text = f" Points: {n}/{RECOMMENDED_POINTS}: direction and position corrected."
    elif n == 1:
        text = (f" Points: 1/{RECOMMENDED_POINTS}. One point corrects where the photo points, not where it "
                "was taken; add more, spread across the photo, to correct the position too.")
    else:
        text = (f" Points: {n}/{RECOMMENDED_POINTS}: position partly corrected; "
                f"{RECOMMENDED_POINTS - n} more, spread across the photo, to finish.")
    if dists:
        near = sum(d < NEAR_M for d in dists)
        far = sum(d > FAR_M for d in dists)
        if near == 0:
            text += f" Add a near point (under {NEAR_M:.0f} m away): it fixes where the photo was taken."
        elif far == 0:
            text += f" Add a far point (over {FAR_M:.0f} m away) if the photo shows one: it fixes the direction."
        if near and far and n >= 3:
            typical = "about 1° and 1-1.5 m" if n >= RECOMMENDED_POINTS else "about 1-2° and 2 m"
            text += f" With near and far points, typical accuracy (simulated photos): {typical}."
    return text


def check_text(chk, position_sd=None):
    """Status text for a correct.PointCheck: per-point misfits, a suspect wrong match, a large camera move."""
    if chk is None:
        return ""
    text = ""
    if chk.misfit_deg:
        parts = [f"{i + 1}: {m:.1f}°" + (" (suspect)" if i == chk.suspect else "") for i, m in enumerate(chk.misfit_deg)]
        text += " Misfit of each point when solved from the others: " + ", ".join(parts) + "."
    if chk.suspect is not None:
        better = ""
        if chk.rest_rms_deg:
            better = f" (the others then fit within {chk.rest_rms_deg[chk.suspect]:.2f}°)"
        text += (f" Point {chk.suspect + 1} looks like a wrong match{better}: check that its photo and map clicks "
                 "show the same spot, or press Remove suspect point.")
    if chk.move_warning:
        lim = f" ({MOVE_WARN_SD:g} x the GPS uncertainty of {position_sd:.0f} m)" if position_sd else ""
        text += f" Warning: the camera moved further than the GPS makes plausible{lim}; a point may be wrong."
    return text


class FootprintDock(QgsDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("PhotoFootprint", parent)
        self.setObjectName("PhotoFootprintDock")
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self._prep_key = None
        self._prep = None
        self._dem = None
        self._photo = None          # (layer, feature id, setup, geometry, attributes)
        self._watched = None
        self._pending_marker = None  # (feature id, u, v) to show once that photo opens
        self.last_footprint = None
        self.last_ground_hit = None  # (x, y, z, distance) in the DEM CRS
        self.last_matches = []
        self._pairs = []             # control points (u, v, x, y, z), DEM CRS
        self._pending_px = None      # photo pixel waiting for its map click
        self._roll = None            # roll solved by a correction (no slider)
        self._moved = None           # camera (x, y) in the DEM CRS after a correction moved it
        self.correction = None       # last camera.correct.Correction
        self.last_skyline = None     # last camera.skyline.SkylineResult
        self._sky_applied = None     # (heading, pitch) the sliders were set to by a trusted skyline check

        # --- settings
        form = QFormLayout()
        self.photo_combo = QgsMapLayerComboBox()
        self.photo_combo.setFilters(compat.LAYER_FILTER_POINT)
        self.dem_combo = QgsMapLayerComboBox()
        self.dem_combo.setFilters(compat.LAYER_FILTER_RASTER)
        self.range_spin = QDoubleSpinBox()
        self.range_spin.setRange(10, 5000)
        self.range_spin.setValue(500)
        self.range_spin.setSuffix(" m")
        form.addRow("Photos", self.photo_combo)
        form.addRow("Elevation", self.dem_combo)
        form.addRow("Max range", self.range_spin)

        # --- photo viewer
        self.photo_label = QLabel("Select a photo on the map, or use Find photos.")
        self.photo_label.setWordWrap(True)
        self.prev_button = QPushButton("◀")
        self.next_button = QPushButton("▶")
        for b, step in ((self.prev_button, -1), (self.next_button, 1)):
            b.setFixedWidth(32)
            b.clicked.connect(lambda _=False, s=step: self.step_photo(s))
        nav = QHBoxLayout()
        nav.addWidget(self.prev_button)
        nav.addWidget(self.photo_label, 1)
        nav.addWidget(self.next_button)
        self.attention_button = QPushButton("Next to check")
        self.attention_button.setToolTip("Select the next photo (in time order) whose heading is still only the "
                                         "compass, or that auto-correct left unsure or failed.")
        self.attention_button.clicked.connect(lambda: self.next_needing_attention())
        nav.addWidget(self.attention_button)
        self.image = ImageView()
        self.image.setToolTip("Scroll to zoom, drag to pan, click to find that spot on the map.")
        self.image.clicked.connect(self.image_clicked)

        # --- angles
        angles = QFormLayout()
        self.heading = _AngleControl(0, 359.9, self.schedule_update, wrap=True)
        self.pitch = _AngleControl(-90, 90, self.schedule_update)
        angles.addRow("Heading", self.heading)
        angles.addRow("Pitch", self.pitch)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.save_button = QPushButton("Save heading and pitch")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save)
        self.find_button = QPushButton("Find photos at a map spot")
        self.find_button.setCheckable(True)
        self.find_button.setToolTip("Then click the map. Uses each photo's saved heading.")
        self.find_button.toggled.connect(self._toggle_find_tool)
        self.correct_button = QPushButton("Correct heading")
        self.correct_button.setCheckable(True)
        self.correct_button.setToolTip(
            "Click a spot in the photo, then the same spot on the map. One point fixes heading and "
            "pitch; two or more, well apart in the photo, fix roll too. Untoggle to stop; Save keeps it.")
        self.correct_button.toggled.connect(self._toggle_correct)
        buttons = QHBoxLayout()
        buttons.addWidget(self.find_button)
        buttons.addWidget(self.correct_button)
        buttons.addWidget(self.save_button)
        self.remove_button = QPushButton("Remove last point")
        self.remove_button.setEnabled(False)
        self.remove_button.setToolTip(
            "Drop a matched point and re-solve from the rest. With 4+ points the panel checks each one; a point "
            "that looks like a wrong match turns red and this button removes it.")
        self.remove_button.clicked.connect(self.remove_point)
        buttons.addWidget(self.remove_button)
        self.apply_button = QPushButton("Apply to nearby photos")
        self.apply_button.setEnabled(False)
        self.apply_button.setToolTip(
            f"Give this photo's compass correction to photos from the same camera taken within "
            f"{INFERRED_WINDOW_MIN:g} minute(s) that still have their compass heading. Marked 'inferred', "
            "with an uncertainty that grows with the time between the photos.")
        self.apply_button.clicked.connect(self.apply_to_neighbours)
        buttons.addWidget(self.apply_button)
        self.probable_button = QPushButton("Probable footprint")
        self.probable_button.setToolTip(
            "Where this photo probably looks, given its compass and GPS uncertainty: dark blue is "
            "shown in at least half of the sampled poses, light blue in at least 1 in 10. "
            "Takes a few seconds.")
        self.probable_button.clicked.connect(self.show_probable)
        buttons.addWidget(self.probable_button)
        self.skyline_button = QPushButton("Check skyline")
        self.skyline_button.setToolTip(
            "Compare the skyline in the photo with the one the elevation model (a DSM with buildings) "
            "predicts. Orange dashed: predicted at the current heading. Green: where it fits best. A "
            "trusted fit moves the heading and pitch sliders; Save keeps it.")
        self.skyline_button.clicked.connect(self.check_skyline)
        buttons.addWidget(self.skyline_button)
        self.auto_button = QPushButton("Auto-correct (mesh)")
        self.auto_button.setToolTip(
            "Match the photo to a textured 3D mesh of the area (e.g. a drone or city mesh) and correct its heading, "
            "pitch, roll and position automatically. Needs the helper program (a Python with PyTorch and RoMa). "
            "A result most matches agree with is applied; an unsure one is shown with a warning; Save keeps it.")
        self.auto_button.clicked.connect(lambda: self.auto_correct())
        buttons.addWidget(self.auto_button)
        self.auto_settings_button = QPushButton("Mesh…")
        self.auto_settings_button.setToolTip("Choose the mesh folder, its offset and the helper command.")
        self.auto_settings_button.clicked.connect(lambda: self.auto_settings())
        buttons.addWidget(self.auto_settings_button)
        self._auto_task = None
        self._auto_msg = ""
        self._auto_session = None
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(500)
        self._auto_timer.timeout.connect(lambda: self.status.setText(f"Auto-correct: {self._auto_msg}"))

        # --- lookup results
        self.results = QListWidget()
        self.results.setMinimumHeight(70)
        self.results.setVisible(False)
        self.results.itemClicked.connect(self._open_result)

        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addLayout(form)
        tl.addLayout(nav)
        tl.addWidget(self.image, 1)
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addLayout(angles)
        bl.addLayout(buttons)
        bl.addWidget(self.status)
        bl.addWidget(self.results, 1)
        splitter = QSplitter(compat.enum_qt("Orientation", "Vertical"))
        splitter.addWidget(top)
        splitter.addWidget(bottom)
        bottom.setMinimumHeight(bottom.sizeHint().height())
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setChildrenCollapsible(False)
        self.setWidget(splitter)

        # --- map graphics
        self.visible_band = QgsRubberBand(self.canvas, compat.GEOM_POLYGON)
        self.visible_band.setColor(QColor(230, 85, 13, 200))
        self.visible_band.setFillColor(QColor(230, 85, 13, 70))
        self.visible_band.setWidth(2)
        self.raw_band = QgsRubberBand(self.canvas, compat.GEOM_POLYGON)
        self.raw_band.setColor(QColor(120, 120, 120, 200))
        self.raw_band.setFillColor(QColor(0, 0, 0, 0))
        self.raw_band.setLineStyle(compat.DASH_LINE)
        self.raw_band.setWidth(1)
        # probable footprint (M5): sequential blue, light = possible, dark = likely
        self.prob_bands = {}
        for level, rgb in ((0.1, (182, 213, 248)), (0.5, (81, 156, 237))):
            band = QgsRubberBand(self.canvas, compat.GEOM_POLYGON)
            band.setColor(QColor(*rgb, 0))
            band.setFillColor(QColor(*rgb, 110))
            self.prob_bands[level] = band
        self.last_probable = None
        self.hit_marker = self._marker(QColor(255, 220, 0), "ICON_X")
        self.lookup_marker = self._marker(QColor(49, 130, 189), "ICON_CROSS")
        self.pick_markers = []

        self.pick_tool = QgsMapToolEmitPoint(self.canvas)
        self.pick_tool.canvasClicked.connect(self.control_point_on_map)

        self.find_tool = QgsMapToolEmitPoint(self.canvas)
        self.find_tool.canvasClicked.connect(self.find_photos_at)
        self.find_tool.deactivated.connect(lambda: self.find_button.setChecked(False))

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(DEBOUNCE_MS)
        self.timer.timeout.connect(self.update_footprint)

        self.photo_combo.layerChanged.connect(self._photo_layer_changed)
        self.dem_combo.layerChanged.connect(self._dem_changed)
        self.range_spin.valueChanged.connect(self.schedule_update)
        self._photo_layer_changed(self.photo_combo.currentLayer())
        self._dem_changed(self.dem_combo.currentLayer())

    def _marker(self, color, icon):
        m = QgsVertexMarker(self.canvas)
        m.setColor(color)
        m.setIconType(compat.enum(QgsVertexMarker, "IconType", icon))
        m.setIconSize(16)
        m.setPenWidth(3)
        m.setVisible(False)
        return m

    # ------------------------------------------------------------ inputs

    def _photo_layer_changed(self, layer):
        if self._watched is not None:
            try:
                self._watched.selectionChanged.disconnect(self.load_selected)
            except (TypeError, RuntimeError):
                pass
        self._watched = layer if isinstance(layer, QgsVectorLayer) else None
        if self._watched is not None:
            self._watched.selectionChanged.connect(self.load_selected)
        self.load_selected()

    def _dem_changed(self, layer):
        self._dem = None
        self._prep_key = None
        if layer is not None:
            try:
                if layer.crs().isGeographic():
                    raise ValueError("elevation model must be in a projected CRS in metres")
                self._dem = (layer, Dem(raster_path(layer)))
            except Exception as e:
                self.status.setText(f"Can't use {layer.name()}: {e}")
        self.load_selected()

    def load_selected(self, *args):
        layer = self._watched
        if (self._pairs and self._photo is not None and layer is not None
                and [int(i) for i in layer.selectedFeatureIds()] == [int(self._photo[1])]):
            return                      # the same photo re-selected (e.g. a map click on it): keep the points
        self._photo = None
        self._reset_correction()
        self.clear_probable()           # a new photo: the old probable footprint no longer applies
        self.save_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.hit_marker.setVisible(False)
        feats = list(layer.getSelectedFeatures()) if layer is not None else []
        if not feats:
            self.photo_label.setText("Select a photo on the map, or use Find photos.")
            self.image.clear()
            self.clear_bands()
            return
        feat = feats[0]
        attrs = {f.name(): feat[f.name()] for f in layer.fields()}
        try:
            setup = camera_from_attributes(attrs)
        except ValueError as e:
            self.photo_label.setText(f"Can't use this photo: {e}")
            self.image.clear()
            self.clear_bands()
            return
        name = attrs.get("photo_id") or feat.id()
        note = "" if setup.heading is not None else " (no heading: drag the slider to set one)"
        self.heading.set_value(setup.heading if setup.heading is not None else 0.0)
        self.pitch.set_value(setup.pitch)
        self._photo = (layer, feat.id(), setup, feat.geometry(), attrs)
        self.save_button.setEnabled(True)
        self.apply_button.setEnabled(str(attrs.get("heading_source")) in ("corrected_1", "corrected_2", "skyline", "auto_mesh", "auto_photos")
                                     and attrs.get("heading_exif") not in (None, "")
                                     and str(attrs.get("heading_exif")) != "NULL")

        path = resolve_photo_path(str(attrs.get("path") or ""), layer.source())
        problem = self.image.load(path, setup.camera.width)
        self.photo_label.setText(f"Photo {name}{note}" + (f" (can't display: {problem})" if problem else ""))
        if self._pending_marker and self._pending_marker[0] == feat.id():
            self.image.show_marker(*self._pending_marker[1:])
        self._pending_marker = None
        self.schedule_update()

    def _time_order(self, layer):
        names = layer.fields().names()

        def key(f):
            dt = f["datetime"] if "datetime" in names else None
            return (str(dt) if dt not in (None, "") and str(dt) != "NULL" else "~",
                    str(f["photo_id"]) if "photo_id" in names else "", f.id())

        return sorted(layer.getFeatures(), key=key)

    def step_photo(self, step):
        """Select the previous/next photo in time order (then photo_id)."""
        layer = self._watched
        if layer is None:
            return
        order = [f.id() for f in self._time_order(layer)]
        if not order:
            return
        current = self._photo[1] if self._photo else None
        i = order.index(current) if current in order else -1
        layer.selectByIds([order[(i + step) % len(order)]])

    def next_needing_attention(self):
        """Select the next photo after the current one (time order) that needs a person; returns its reason."""
        from ..camera.attention import needs_attention
        layer = self._watched
        if layer is None:
            self.status.setText("Choose a photo layer first.")
            return None
        names = layer.fields().names()
        todo = []
        for f in self._time_order(layer):
            reason = needs_attention({n: f[n] for n in names})
            if reason:
                todo.append((f.id(), reason))
        if not todo:
            self.status.setText("No photo needs attention: every heading is corrected or trusted.")
            return None
        ids = [i for i, _ in todo]
        order = [f.id() for f in self._time_order(layer)]
        current = self._photo[1] if self._photo else None
        pos = order.index(current) if current in order else -1
        nxt = next(((i, r) for i, r in todo if order.index(i) > pos), todo[0])
        layer.selectByIds([nxt[0]])
        self.status.setText(f"{len(ids)} photos need attention ({ids.index(nxt[0]) + 1} of {len(ids)}): {nxt[1]}.")
        return nxt[1]

    # ------------------------------------------------------------ footprint

    def schedule_update(self, *args):
        self.timer.start()

    def current_setup(self):
        """The selected photo's camera with the slider angles applied, heading on the
        DEM's grid (the slider shows the true bearing)."""
        _, _, s, _, _ = self._photo
        roll = s.roll if self._roll is None else self._roll
        return to_grid(CameraSetup(s.camera, self.heading.value(), self.pitch.value(), roll,
                                   s.height_agl, s.is_360), self._grid_offset())

    def _grid_offset(self):
        layer, _, _, geom, _ = self._photo
        if self._dem is None:
            return 0.0
        return true_north_offset(geom.asPoint(), layer.crs(), self._dem[0].crs(),
                                 QgsProject.instance().transformContext())

    def _prepared(self):
        dem_layer, dem = self._dem
        layer, fid, setup, geom, _ = self._photo
        max_range = self.range_spin.value()
        key = (layer.id(), fid, dem_layer.id(), max_range, setup.height_agl, self._moved)
        if key != self._prep_key:
            x, y = self._moved if self._moved is not None else self._gps_xy()
            self._prep = prepare(dem, x, y, setup.height_agl, max_range)
            self._prep_key = key
        return self._prep

    def _gps_xy(self):
        """The photo's recorded position in the DEM CRS."""
        layer, _, _, geom, _ = self._photo
        tr = QgsCoordinateTransform(layer.crs(), self._dem[0].crs(), QgsProject.instance())
        pt = tr.transform(geom.asPoint())
        return pt.x(), pt.y()

    def _position_sd(self):
        v = self._photo[4].get("position_sd")
        try:
            v = float(v)
        except (TypeError, ValueError):
            return DEFAULT_POSITION_SD_M
        return v if v > 0 and v == v else DEFAULT_POSITION_SD_M

    def update_footprint(self):
        if self._photo is None:
            return
        if self._dem is None:
            self.status.setText("Choose an elevation model.")
            self.clear_bands()
            return
        dem_layer, _ = self._dem
        s = self.current_setup()
        try:
            prep = self._prepared()
            fp, ms = timed_footprint(prep, s.camera, s.heading, s.pitch, s.roll)
        except Exception as e:
            self.status.setText(f"No footprint: {e}")
            self.clear_bands()
            return
        self._set_band(self.visible_band, fp.visible_wkt, dem_layer.crs())
        self._set_band(self.raw_band, fp.raw_wkt, dem_layer.crs())
        occ = "occlusion on" if fp.occlusion else "occlusion off"
        capped = ", reaches max range" if fp.capped else ""
        self.status.setText(
            f"Visible {fp.visible_area_m2:,.0f} m² ({fp.visible_pct:.0f}% of frame){capped}. "
            f"DEM {fp.dem_res_m:g} m, {occ}. Updated in {ms:.0f} ms.")
        self.last_footprint = fp

    def _set_band(self, band, wkt, crs):
        if wkt:
            band.setToGeometry(QgsGeometry.fromWkt(wkt), crs)
        else:
            band.reset(compat.GEOM_POLYGON)

    def clear_bands(self):
        self.visible_band.reset(compat.GEOM_POLYGON)
        self.raw_band.reset(compat.GEOM_POLYGON)
        self.clear_probable()

    def clear_probable(self):
        for band in self.prob_bands.values():
            band.reset(compat.GEOM_POLYGON)
        self.last_probable = None

    def show_probable(self):
        """Probable footprint of the selected photo at the current angles and position."""
        if self._photo is None or self._dem is None:
            self.status.setText("Select a photo and an elevation model first.")
            return None
        dem_layer, dem = self._dem
        attrs = dict(self._photo[4])
        if self.correction is not None:          # unsaved correction: use its narrower uncertainty
            attrs["heading_source"] = self.correction.source
            attrs["heading_sd"] = self.correction.heading_sd
            if self.correction.position_sd is not None:
                attrs["position_sd"] = self.correction.position_sd
        u = uncertainty_from_attributes(attrs)
        x, y = self._moved if self._moved is not None else self._gps_xy()
        try:
            pf = probable_footprint(dem, x, y, self.current_setup(), u, self.range_spin.value(),
                                    DEFAULT_SAMPLES, seed=photo_seed(attrs.get("photo_id") or self._photo[1]))
        except Exception as e:
            self.status.setText(f"No probable footprint: {e}")
            return None
        for level, band in self.prob_bands.items():
            self._set_band(band, pf.contour_wkt(level), dem_layer.crs())
        self.last_probable = pf
        self.status.setText(
            f"Probable footprint from {pf.samples} sampled poses (compass ±{u.heading_sd:g}°, "
            f"{u.p_gross:.0%} chance it is wrong by anything; GPS ±{u.position_sd:g} m): "
            f"{pf.area_at_least(0.5):,.0f} m² shown at least half the time, "
            f"{pf.area_at_least(0.1):,.0f} m² at least 1 in 10.")
        return pf

    # ------------------------------------------------------------ image -> map

    def image_clicked(self, u, v):
        if self._photo is None or self._dem is None:
            return
        self.image.show_marker(u, v)
        if self.correct_button.isChecked():
            self._pending_px = (u, v)
            self.canvas.setMapTool(self.pick_tool)
            self.status.setText(f"Point {len(self._pairs) + 1}: now click the same spot on the map "
                                f"({len(self._pairs)} placed so far; another photo click moves this point).")
            return
        dem_layer, _ = self._dem
        try:
            prep = self._prepared()
            hit = image_to_ground(prep.window, self.current_setup(), prep.x, prep.y, u, v,
                                  self.range_spin.value())
        except Exception as e:
            self.status.setText(f"Can't place that point: {e}")
            return
        if hit is None:
            self.hit_marker.setVisible(False)
            self.last_ground_hit = None
            self.status.setText("That pixel doesn't hit the ground within the max range (sky or too far).")
            return
        p, dist = hit
        self.last_ground_hit = (float(p[0]), float(p[1]), float(p[2]), float(dist))
        tr = QgsCoordinateTransform(dem_layer.crs(), self.canvas.mapSettings().destinationCrs(),
                                    QgsProject.instance())
        self.hit_marker.setCenter(tr.transform(QgsPointXY(p[0], p[1])))
        self.hit_marker.setVisible(True)
        self.status.setText(f"Clicked point: E {p[0]:.1f}, N {p[1]:.1f}, height {p[2]:.1f} m, "
                            f"{dist:.1f} m from the camera ({dem_layer.crs().authid()}).")

    # ------------------------------------------------------------ map -> photos

    def _toggle_find_tool(self, on):
        if on:
            self.canvas.setMapTool(self.find_tool)
        elif self.canvas.mapTool() is self.find_tool:
            self.canvas.unsetMapTool(self.find_tool)

    def find_photos_at(self, point, button=None):
        """Point is in the canvas CRS."""
        layer = self._watched
        if layer is None or self._dem is None:
            self.status.setText("Choose a photo layer and an elevation model first.")
            return []
        dem_layer, dem = self._dem
        canvas_crs = self.canvas.mapSettings().destinationCrs()
        self.lookup_marker.setCenter(point)
        self.lookup_marker.setVisible(True)
        tr = QgsCoordinateTransform(canvas_crs, dem_layer.crs(), QgsProject.instance())
        pt = tr.transform(point)
        max_range = self.range_spin.value()
        photos, attrs = photos_in_crs(layer, dem_layer.crs(), QgsProject.instance())  # grid headings
        extra = max((3.0 * p.uncertainty.position_sd for p in photos), default=0.0)
        photos = [p for p in photos if math.hypot(p.x - pt.x(), p.y - pt.y()) <= max_range + extra]
        try:
            win = dem.window(pt.x(), pt.y(), max_range + extra + 5 * dem.res)
            matches = find_photos(win, pt.x(), pt.y(), photos, max_range, samples=DEFAULT_LOOKUP_SAMPLES)
        except ValueError as e:
            self.status.setText(f"Can't look up that spot: {e}")
            return []

        self.last_matches = matches
        self.results.clear()
        self.results.setVisible(True)
        if not matches:
            self.results.addItem("No photo shows this spot.")
            self.status.setText(f"No photo within {max_range:g} m shows this spot.")
            return matches
        for rank, m in enumerate(matches, 1):
            name = attrs[m.key].get("photo_id") or m.key
            item = QListWidgetItem(
                f"{rank}. {name}: {m.probability:.0%} likely, {m.distance_m:.0f} m away, {m.gsd_cm:.1f} cm/px"
                + ("" if m.off_centre < 0.6 else ", near the edge"))
            item.setData(USER_ROLE, (m.key, m.u, m.v))
            self.results.addItem(item)
        sure = sum(m.probability >= 0.9 for m in matches)
        self.status.setText(f"{len(matches)} photo(s) may show this spot, {sure} almost certainly "
                            "(given their compass and GPS uncertainty). Opened the best one.")
        self._open_result(self.results.item(0))
        return matches

    def _open_result(self, item):
        data = item.data(USER_ROLE) if item is not None else None
        if not data or self._watched is None:
            return
        fid, u, v = data
        if self._photo is not None and self._photo[1] == fid:
            self.image.show_marker(u, v)
            return
        self._pending_marker = (fid, u, v)
        self._watched.selectByIds([fid])

    # ------------------------------------------------------------ heading correction

    def _toggle_correct(self, on):
        if on:
            if self._photo is None or self._dem is None:
                self.status.setText("Select a photo and an elevation model first.")
                self.correct_button.setChecked(False)
                return
            self.find_button.setChecked(False)
            self.status.setText("Click a spot in the photo that you can also find on the map "
                                "(a corner, post or junction, near the ground). "
                                "1 point fixes where the photo points; about 5, spread across the photo, "
                                "with some near (under 50 m) and some far (over 100 m), also fix where it was taken.")
        else:
            self._pending_px = None
            if self.canvas.mapTool() is self.pick_tool:
                self.canvas.unsetMapTool(self.pick_tool)

    def _reset_correction(self):
        self._pairs = []
        self._check = None
        self._centre = None
        if hasattr(self, "remove_button"):
            self.remove_button.setEnabled(False)
            self.remove_button.setText("Remove last point")
        self._pending_px = None
        if hasattr(self, "image"):
            self.image.show_points([])
        self._roll = None
        self._moved = None
        self.correction = None
        self.last_skyline = None
        self._sky_applied = None
        for m in self.pick_markers:
            self.canvas.scene().removeItem(m)
        self.pick_markers = []
        if hasattr(self, "correct_button") and self.correct_button.isChecked():
            self.correct_button.setChecked(False)

    def control_point_on_map(self, point, button=None):
        """Point is in the canvas CRS. Pairs it with the pending photo pixel and re-solves."""
        if self._pending_px is None or self._photo is None or self._dem is None:
            self.status.setText("Click the spot in the photo first.")
            return None
        dem_layer, _ = self._dem
        tr = QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(), dem_layer.crs(),
                                    QgsProject.instance())
        pt = tr.transform(point)
        try:
            prep = self._prepared()
            z = prep.window.value_at(pt.x(), pt.y())
            if z is None:
                raise ValueError("that spot is outside the elevation model around this photo")
            pairs = self._pairs + [(*self._pending_px, pt.x(), pt.y(), float(z))]
            c = self._solve_pairs(pairs)
        except Exception as e:
            self.status.setText(f"Can't use that point: {e}")
            return None
        self._pending_px = None
        m = self._marker(QColor(44, 160, 44), "ICON_CIRCLE")
        m.setCenter(point)
        m.setVisible(True)
        self.pick_markers.append(m)
        self.canvas.unsetMapTool(self.pick_tool)
        self._show_correction(c)
        return c

    def _solve_pairs(self, pairs):
        """Solve from pairs (dem CRS) from the current sliders and the GPS fix; stores pairs and the check."""
        prep = self._prepared()
        s = self.current_setup()
        gx, gy = self._gps_xy()                     # the GPS fix anchors the position, always
        centre = camera_centre(prep.window, gx, gy, s.height_agl)
        if centre is None:
            raise ValueError("the photo position is outside the elevation model")
        c = solve(s.camera, centre, s.heading if s.heading is not None else 0.0, s.pitch, s.roll, pairs,
                  position_sd=self._position_sd())
        self._check = check_points(s.camera, centre, s.heading if s.heading is not None else 0.0, s.pitch, s.roll,
                                   pairs, position_sd=self._position_sd(), correction=c)
        self._pairs = list(pairs)
        self._centre = centre
        return c

    def remove_point(self):
        """Drop the suspect point if there is one, else the last; re-solve from the rest."""
        if not self._pairs:
            return None
        chk = getattr(self, "_check", None)
        k = chk.suspect if chk is not None and chk.suspect is not None else len(self._pairs) - 1
        pairs = self._pairs[:k] + self._pairs[k + 1:]
        if k < len(self.pick_markers):
            self.canvas.scene().removeItem(self.pick_markers.pop(k))
        if not pairs:
            self._pairs, self._check, self.correction = [], None, None
            self.remove_button.setEnabled(False)
            self.status.setText(f"Point {k + 1} removed; no points left. The sliders keep their values.")
            return None
        try:
            c = self._solve_pairs(pairs)
        except Exception as e:
            self.status.setText(f"Can't re-solve without point {k + 1}: {e}")
            return None
        self._show_correction(c, removed=k)
        return c

    def _show_correction(self, c, removed=None):
        pairs, centre = self._pairs, self._centre
        self.correction = c
        self.heading.set_value((c.heading - self._grid_offset()) % 360.0)   # slider shows true bearing
        self.pitch.set_value(c.pitch)
        if "roll" in c.solved:
            self._roll = c.roll
        self._moved = (c.x, c.y) if c.position_solved else None
        self.update_footprint()
        roll = f", roll {c.roll:.1f}°" if "roll" in c.solved else ""
        moved = f", camera moved {c.moved_m:.1f} m" if c.position_solved else ""
        cx, cy = (c.x, c.y) if c.position_solved else (centre[0], centre[1])
        more = point_advice(len(pairs), [math.hypot(p[2] - cx, p[3] - cy) for p in pairs])
        if abs(c.heading_change) > LARGE_HEADING_CHANGE_DEG:
            more += (f" Check: this turns the photo {c.heading_change:+.0f}° from its compass heading; "
                     "make sure each photo click matches its map click.")
        more += check_text(self._check, self._position_sd())
        for i, mk in enumerate(self.pick_markers):        # the suspect point turns red on the map
            bad = self._check is not None and self._check.suspect == i
            mk.setColor(QColor(214, 39, 40) if bad else QColor(44, 160, 44))
        self.image.show_points([(p[0], p[1]) for p in pairs])
        self.image.hide_marker()
        self.remove_button.setEnabled(bool(pairs))
        self.remove_button.setText("Remove suspect point" if self._check is not None and self._check.suspect is not None
                                   else "Remove last point")
        gone = f"Point {removed + 1} removed. " if removed is not None else ""
        self.status.setText(
            f"{gone}Corrected from {len(pairs)} point(s): heading {self.heading.value():.1f}°, "
            f"pitch {c.pitch:.1f}°{roll}{moved}; fit within {c.rms_deg:.2f}° (RMS). Save to keep it.{more}")
        return c

    def _info(self, f, names):
        get = lambda n: f[n] if n in names else None
        num = get("heading_exif")
        try:
            num = None if num in (None, "") or str(num) == "NULL" else float(num)
        except (TypeError, ValueError):
            num = None
        return PhotoInfo(f.id(), get("make"), get("model"), parse_time(get("datetime")), num,
                         str(get("heading_source")))

    def apply_to_neighbours(self):
        """Returns the feature ids changed."""
        if self._photo is None:
            return []
        layer, fid, _, _, attrs = self._photo
        names = layer.fields().names()
        need = [n for n in ("heading_exif", "heading_sd", "datetime") if n not in names]
        if need:
            self.status.setText(f"Can't apply: the layer has no {', '.join(need)} field "
                                "(re-import the photos with this version).")
            return []
        src = self._info(layer.getFeature(fid), names)
        if src.heading_exif is None or src.time is None:
            self.status.setText("This photo has no compass heading or time to compare with.")
            return []
        offset = heading_offset(float(attrs.get("heading")), src.heading_exif)
        targets = neighbours(src, [self._info(f, names) for f in layer.getFeatures()])
        if not targets:
            self.status.setText(f"No other photos from this camera within {INFERRED_WINDOW_MIN:g} minute(s) "
                                "still have their compass heading.")
            return []
        idx = {n: layer.fields().indexOf(n) for n in ("heading", "heading_source", "heading_sd")}
        was_editing = layer.isEditable()
        if not was_editing:
            layer.startEditing()
        for p in targets:
            h, source, sd = inferred_heading(p, offset, src.time)
            layer.changeAttributeValue(p.key, idx["heading"], round(h, 2))
            layer.changeAttributeValue(p.key, idx["heading_source"], source)
            layer.changeAttributeValue(p.key, idx["heading_sd"], sd)
        if not was_editing:
            layer.commitChanges()
        self.status.setText(f"Applied a {offset:+.1f}° compass correction to {len(targets)} nearby photo(s) "
                            f"(marked inferred).")
        return [p.key for p in targets]

    # ------------------------------------------------------------ skyline

    def _sliders_hold_skyline(self):
        if self._sky_applied is None:
            return False
        h, pch = self._sky_applied
        return (abs((self.heading.value() - h + 180) % 360 - 180) < 0.05
                and abs(self.pitch.value() - pch) < 0.05)

    def check_skyline(self):
        """Check the selected photo's heading against the DSM skyline; draw both skylines on the photo.
        A trusted result sets the sliders. Returns the SkylineResult or None."""
        if self._photo is None or self._dem is None:
            self.status.setText("Select a photo and an elevation model first.")
            return None
        layer, _, setup, _, attrs = self._photo
        if not isinstance(setup.camera, PinholeCamera):
            self.status.setText("The skyline check works on ordinary photos, not 360 photos.")
            return None
        _, dem = self._dem
        s = self.current_setup()
        try:
            prep = self._prepared()
            x, y = self._moved if self._moved is not None else self._gps_xy()
            win = dem.window(x, y, SKY_RANGE_M)
            pose = Pose(x, y, prep.ground_z + s.height_agl, s.heading, s.pitch, s.roll)
            path = resolve_photo_path(str(attrs.get("path") or ""), layer.source())
            try:
                orientation = read_metadata(path).orientation
            except Exception:
                orientation = 1
            img = load_photo(path, orientation)
            r = skyline_check(win, s.camera, pose, img)
        except Exception as e:
            self.status.setText(f"Can't check the skyline: {e}")
            return None
        us = column_us(s.camera, 240)
        _, v_now, _ = predicted_skyline(win, s.camera, pose, us)
        self.image.hide_line()
        self.image.show_line("skyline_now", us, v_now, QColor(230, 85, 13), dashed=True)
        self.last_skyline = r
        if r is None:
            self.status.setText("No skyline match: too little sky in the photo, nearby trees, or the "
                                "elevation model has no buildings. The dashed line is the predicted skyline.")
            return None
        fit = Pose(x, y, pose.z, (s.heading + r.heading_offset_deg) % 360, s.pitch + r.pitch_offset_deg, s.roll)
        _, v_fit, _ = predicted_skyline(win, s.camera, fit, us)
        self.image.show_line("skyline_fit", us, v_fit, QColor(44, 160, 44))
        change = f"heading {r.heading_offset_deg:+.1f}°, pitch {r.pitch_offset_deg:+.1f}°"
        if r.trusted:
            h = (self.heading.value() + r.heading_offset_deg) % 360
            pch = self.pitch.value() + r.pitch_offset_deg
            self.heading.set_value(h)
            self.pitch.set_value(pch)
            self._sky_applied = (self.heading.value(), self.pitch.value())
            self.schedule_update()
            self.status.setText(f"Skyline fits after {change} ({r.agreement:.0%} of sky columns agree, found "
                                "the same from three starting headings). Sliders moved; Save to keep it.")
        else:
            why = ("another heading fits almost as well" if r.ambiguous
                   else "checks from other starting headings disagreed")
            self.status.setText(f"Best skyline fit is {change}, but it is not trusted ({why}). The sliders "
                                "were not moved: compare the green line with the photo and set them by hand, "
                                "or use Correct heading.")
            if abs(r.heading_offset_deg) > 15:
                self.status.setText(self.status.text() + " The skyline check is most reliable when the compass "
                                    "is already close; for a large error, matched points work better.")
        return r

    # ------------------------------------------------------------ save

    # ------------------------------------------------------------ auto-correct (mesh)

    @staticmethod
    def _auto_values():
        s = QgsSettings()
        return (str(s.value(AUTO_MESH_KEY, "") or ""), str(s.value(AUTO_COMMAND_KEY, "") or ""),
                str(s.value(AUTO_OFFSET_KEY, "0 0 0") or "0 0 0"))

    def auto_settings(self):
        """Ask for the mesh folder, the helper command and the mesh offset. True when all were given."""
        mesh, cmd, off = self._auto_values()
        folder = QFileDialog.getExistingDirectory(
            self, "Folder of textured OBJ mesh tiles (same CRS as the elevation model)", mesh)
        if not folder:
            return False
        cmd, ok = QInputDialog.getText(
            self, "Auto-correct helper", "Command that runs the helper (a Python with PyTorch and RoMa):",
            text=cmd or AUTO_COMMAND_EXAMPLE)
        if not ok or not cmd.strip():
            return False
        off, ok = QInputDialog.getText(
            self, "Mesh offset", "Added to every mesh vertex (x y z, metres). 0 0 0 if the mesh is in map coordinates:",
            text=off)
        if not ok:
            return False
        s = QgsSettings()
        s.setValue(AUTO_MESH_KEY, folder)
        s.setValue(AUTO_COMMAND_KEY, cmd.strip())
        s.setValue(AUTO_OFFSET_KEY, off.strip() or "0 0 0")
        self.status.setText(f"Auto-correct will use the mesh in {folder}.")
        return True

    def auto_request(self):
        """The helper request for the selected photo, from the sliders' pitch and roll, the phone's heading
        (or none, to search all round) and the GPS fix."""
        mesh, cmd, off = self._auto_values()
        offset = [float(v) for v in off.replace(",", " ").split()]
        if len(offset) != 3:
            raise ValueError("the mesh offset needs three numbers (x y z)")
        layer, fid, setup0, _, attrs = self._photo
        s = self.current_setup()
        prep = self._prepared()
        gx, gy = self._gps_xy()
        centre = camera_centre(prep.window, gx, gy, s.height_agl)
        if centre is None:
            raise ValueError("the photo position is outside the elevation model")
        try:
            hsd = float(attrs.get("heading_sd"))
            hsd = hsd if hsd == hsd and hsd > 0 else None
        except (TypeError, ValueError):
            hsd = None
        known = setup0.heading is not None
        if known and hsd is None:
            hsd = HEADING_SD["exif"]
        path = resolve_photo_path(str(attrs.get("path") or ""), layer.source())
        photo = auto_client.photo_request(fid, path, s.camera, centre, s.heading if known else None, s.pitch, s.roll,
                                          self._position_sd(), hsd if known else None)
        return mesh, cmd, auto_client.request(mesh, [photo], offset)

    def auto_correct(self, sync=False):
        """Runs the helper on the selected photo, in the background (sync=True waits: for tests)."""
        if self._photo is None:
            self.status.setText("Select a photo first.")
            return None
        if self._dem is None:
            self.status.setText("Choose an elevation model first.")
            return None
        if self._auto_task is not None:
            self.status.setText("Auto-correct is already running.")
            return None
        mesh, cmd, _ = self._auto_values()
        if (not mesh or not cmd) and (sync or not self.auto_settings()):
            if sync:
                self.status.setText("Set the mesh folder and helper command first (Mesh…).")
            return None
        try:
            mesh, cmd, req = self.auto_request()
        except Exception as e:
            self.status.setText(f"Can't auto-correct: {e}")
            return None
        key = (self._photo[0].id(), self._photo[1])
        self._auto_msg = "starting the helper (the first run loads the mesh and the matcher; this can take a minute)"
        self.status.setText(f"Auto-correct: {self._auto_msg}")

        def progress(line):
            self._auto_msg = line

        if sync:
            try:
                ans = self._session(cmd).request(req, on_progress=progress)
            except Exception as e:
                return self._auto_done(e, None, key)
            return self._auto_done(None, ans, key)

        def work(task):
            return self._session(cmd).request(req, on_progress=progress, cancelled=task.isCanceled)

        def finished(exception, answer=None):
            self._auto_done(exception, answer, key)

        self._auto_task = QgsTask.fromFunction("PhotoFootprint auto-correct", work, on_finished=finished)
        self.auto_button.setEnabled(False)
        self._auto_timer.start()
        QgsApplication.taskManager().addTask(self._auto_task)
        return None

    def _session(self, cmd):
        """The running helper (kept alive between presses so the mesh and matcher load once)."""
        if self._auto_session is None or self._auto_session.command != cmd:
            if self._auto_session is not None:
                self._auto_session.close()
            self._auto_session = auto_client.Session(cmd)
        return self._auto_session

    def _auto_done(self, exception, answer, key):
        self._auto_task = None
        self._auto_timer.stop()
        self.auto_button.setEnabled(True)
        if exception is not None:
            self.status.setText(f"Auto-correct failed: {exception}")
            return None
        res = (answer or {}).get("results") or [{}]
        res = res[0]
        if self._photo is None or (self._photo[0].id(), self._photo[1]) != key:
            self.status.setText("Auto-correct finished for a photo that is no longer selected; select it and run again.")
            return None
        c = auto_client.to_correction(res)
        if c is None:
            self.status.setText(auto_client.describe(res))
            return res
        self._reset_correction()
        self.correction = c
        self.heading.set_value((c.heading - self._grid_offset()) % 360.0)   # slider shows true bearing
        self.pitch.set_value(c.pitch)
        self._roll = c.roll
        self._moved = (c.x, c.y) if c.position_solved and c.x is not None else None
        self.update_footprint()
        took = f" ({res.get('seconds')} s on {answer.get('device')})" if res.get("seconds") is not None else ""
        self.status.setText(auto_client.describe(res) + took)
        return res

    def save(self):
        if self._photo is None:
            return
        layer, fid, _, _, _ = self._photo
        names = [f.name() for f in layer.fields()]
        c = self.correction
        source = c.source if c is not None else ("skyline" if self._sliders_hold_skyline() else "manual")
        values = {"heading": round(self.heading.value(), 2), "heading_source": source,
                  "pitch": round(self.pitch.value(), 2), "pitch_source": source}
        if self._roll is not None:
            values["roll"] = round(self._roll, 2)
        if "heading_sd" in names:   # layers imported before M4 lack it; it is optional
            values["heading_sd"] = round(c.heading_sd if c is not None else HEADING_SD[source], 2)
        missing = [n for n in values if n not in names]
        if missing:
            self.status.setText(f"Can't save: the layer has no {', '.join(missing)} field.")
            return
        geom = None
        if c is not None and c.position_solved and self._moved is not None:
            tr = QgsCoordinateTransform(self._dem[0].crs(), layer.crs(), QgsProject.instance())
            moved = tr.transform(QgsPointXY(*self._moved))
            geom = QgsGeometry.fromPointXY(moved)
            for name, value in (("position_sd", round(c.position_sd, 2)), ("position_source", "corrected"),
                                ("x", moved.x()), ("y", moved.y())):   # x, y mirror the point
                if name in names:      # optional: layers imported before M4 lack them
                    values[name] = value

        def write():
            for name, value in values.items():
                layer.changeAttributeValue(fid, layer.fields().indexOf(name), value)
            if geom is not None:
                layer.changeGeometry(fid, geom)

        was_editing = layer.isEditable()
        if was_editing:
            write()
        else:
            with edit(layer):
                write()
        self.load_selected()
        note = "saved" if not was_editing else "changed; save the layer's edits to keep it"
        self.photo_label.setText(f"{self.photo_label.text()} ({note})")

    def cleanup(self):
        self.timer.stop()
        self._auto_timer.stop()
        if self._auto_task is not None:
            self._auto_task.cancel()
            self._auto_task = None
        if self._auto_session is not None:
            self._auto_session.close()
            self._auto_session = None
        self._toggle_find_tool(False)
        self._reset_correction()
        self._photo_layer_changed(None)
        for item in (self.visible_band, self.raw_band, self.hit_marker, self.lookup_marker,
                     *self.prob_bands.values()):
            self.canvas.scene().removeItem(item)
