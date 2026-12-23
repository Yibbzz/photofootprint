"""Processing algorithms: fit a photo walk to building walls (any outline layer), and calibrate the depth scale.

The fit (lod2_helper.run_lod2) needs only building outlines, so any polygon layer works: OS OpenMap Local or OS
MasterMap in the UK, OSM, a cadastre, or LoD2 footprints loaded into QGIS. It needs the depth model's scale for the
camera, measured once from wall photos at known distances (the calibration algorithm here), to within about 5 %.
"""
import math

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry,
    QgsPointXY, QgsProcessing, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource, QgsProcessingParameterField,
    QgsProcessingParameterNumber, QgsProcessingParameterString, QgsSettings, QgsWkbTypes,
)

from .. import compat
from ..camera.attrs import camera_from_attributes
from ..camera.model import PinholeCamera
from ..geo import to_grid, true_north_offset
from ..paths import resolve_photo_path
from . import client
from .algorithm import COMMAND_KEY, _round

METHOD = "auto_facade"
SCALE_KEY = "photofootprint/depth_scale/"          # + camera key: the calibrated depth scale per camera
FIELDS = [("auto_verdict", compat.STRING), ("auto_reason", compat.STRING), ("auto_moved_m", compat.DOUBLE),
          ("auto_turn", compat.DOUBLE), ("weak_axis_deg", compat.DOUBLE), ("weak_axis_ratio", compat.DOUBLE),
          ("auto_certified", compat.STRING), ("auto_gap_m", compat.DOUBLE), ("auto_wall_share", compat.DOUBLE)]
MARK_M = 1.0                                       # half-length of the mark across the weak axis


def camera_key(attrs):
    """The settings key for a camera: make, model and image width (a phone's main and wide lenses differ)."""
    parts = [str(attrs.get(k) or "").strip() for k in ("make", "model", "width")]
    return "_".join(p.replace("/", "-").replace(" ", "-") for p in parts if p and p != "NULL") or "unknown"


def saved_scale(key):
    v = QgsSettings().value(SCALE_KEY + key, None)
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def mark_half_lengths(ratio):
    """(along, across) half-lengths in metres of the weak-axis mark: across is MARK_M, along grows as the walls become
    one direction (ratio -> 0), up to 4 x. A picture of relative weakness, not a calibrated error."""
    r = max(float(ratio), 1.0 / 16)
    return MARK_M * min(4.0, 1.0 / math.sqrt(r)), MARK_M


def _command(alg, parameters, context):
    c = alg.parameterAsString(parameters, "COMMAND", context).strip()
    if not c:
        raise QgsProcessingException("Give the helper command (see docs/AUTO-CORRECT.md).")
    return c


def _work_crs(source, context):
    """The photos' CRS if projected in metres, else a local transverse Mercator centred on them."""
    crs = source.sourceCrs()
    if crs.isValid() and not crs.isGeographic():
        return crs
    e = source.sourceExtent()
    c = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), context.transformContext()).transform(
        e.center())
    return QgsCoordinateReferenceSystem.fromProj(
        f"+proj=tmerc +lat_0={c.y():.6f} +lon_0={c.x():.6f} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m +no_defs")


class FitToBuildingsAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, BUILDINGS, COMMAND, SCALE, SEG, APPLY, OUTPUT, MARKS = (
        "PHOTOS", "BUILDINGS", "COMMAND", "SCALE", "SEG", "APPLY", "OUTPUT", "MARKS")

    def name(self):
        return "fittobuildings"

    def displayName(self):
        return "Correct a photo walk from building walls"

    def shortHelpString(self):
        return ("Corrects the position and heading of photos taken along a street walk by fitting the building fronts "
                "seen in the photos to building outlines from any polygon layer (OS OpenMap Local or MasterMap, OSM, a "
                "cadastre or LoD2 footprints). No mesh or elevation model is needed.\n\n"
                "Photos are taken in walk order (by 'datetime', else by feature order) and fitted in windows of about "
                "40; each window's best fits are compared with its neighbours', and a window is 'confident' only when "
                "its choice agrees with a neighbour's within 1 m. The rest keep their recorded pose ('unsure').\n\n"
                "Depth scale: the depth model's distances need a factor for your camera, measured once with 'Calibrate "
                "depth scale from wall photos'; leave the value at 0 to use the saved one. It must be right to about "
                "5 %: at 15 % off, tests put 6-7 % of windows on wrong walls.\n\n"
                "Each confident photo also gets the direction along which its position is least certain "
                "(weak_axis_deg, clockwise from north, 0-180). Along a straight street front the fit fixes the "
                "position across the street but not along it; weak_axis_ratio near 0 means one wall direction only, "
                "near 1 walls of all directions. 'auto_certified' is yes when the window's best fit beats its second best by "
                "more than 5 cm and at least 5 % of its points lie on walls; in tests certified windows were wrong "
                "about 3 % of the time and the rest 44 %. The optional mark layer draws this as a cross whose long arm lies "
                "along the weak direction.\n\n"
                "Limits found in testing: on streets of parallel, similar facades a neighbour can agree on the wrong "
                "wall; tests on Munich routes accepted 11-54 % wrong windows. Check confident photos against the map "
                "before relying on them there.")

    def createInstance(self):
        return FitToBuildingsAlgorithm()

    def initAlgorithm(self, config=None):
        s = QgsSettings()
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer (one walk)",
                                                              [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.BUILDINGS, "Building outlines (polygons)", [QgsProcessing.TypeVectorPolygon]))
        self.addParameter(QgsProcessingParameterString(self.COMMAND, "Helper command",
                                                       defaultValue=str(s.value(COMMAND_KEY, "") or "")))
        self.addParameter(QgsProcessingParameterNumber(
            self.SCALE, "Depth scale for this camera (0 = the saved calibration)", QgsProcessingParameterNumber.Double,
            defaultValue=0.0, minValue=0.0, maxValue=5.0))
        self.addParameter(QgsProcessingParameterNumber(self.SEG, "Photos per window", defaultValue=40, minValue=10,
                                                       maxValue=200))
        self.addParameter(QgsProcessingParameterBoolean(
            self.APPLY, "Apply confident corrections (leave off to only report, and check first)", defaultValue=False))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Photos fitted to building walls",
                                                            type=compat.SOURCE_POINT))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.MARKS, "Weak-direction marks", type=QgsProcessing.TypeVectorLine, optional=True,
            createByDefault=False))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        layer = self.parameterAsVectorLayer(parameters, self.PHOTOS, context)
        bsrc = self.parameterAsSource(parameters, self.BUILDINGS, context)
        if source is None or bsrc is None:
            raise QgsProcessingException("A photo layer and a building outline layer are required.")
        command = _command(self, parameters, context)
        apply = self.parameterAsBool(parameters, self.APPLY, context)
        work = _work_crs(source, context)
        to_w = QgsCoordinateTransform(source.sourceCrs(), work, context.transformContext())
        back = QgsCoordinateTransform(work, source.sourceCrs(), context.transformContext())
        layer_source = layer.source() if layer is not None else ""

        feats = list(source.getFeatures())
        names_in = [f.name() for f in source.fields()]
        if "datetime" in names_in:
            feats.sort(key=lambda f: (str(f["datetime"] or ""), f.id()))
        rows, photos, offsets, keys = [], [], {}, set()
        for feat in feats:
            attrs = {n: feat[n] for n in names_in}
            note, req, off = self._request(feat, attrs, to_w, layer_source, source, work, context)
            rows.append((feat, attrs, note))
            if req is not None:
                photos.append(req)
                offsets[feat.id()] = off
                keys.add(camera_key(attrs))
        if len(photos) < 3:
            raise QgsProcessingException("Fewer than three photos have a location, a heading and an ordinary (not 360) "
                                         "camera.")

        scale = self.parameterAsDouble(parameters, self.SCALE, context)
        if scale <= 0:
            found = {k: saved_scale(k) for k in keys}
            missing = [k for k, v in found.items() if v is None]
            if missing:
                raise QgsProcessingException(
                    f"No saved depth scale for camera {', '.join(missing)}. Run 'Calibrate depth scale from wall "
                    f"photos' with this camera first, or give the scale.")
            if len(set(found.values())) > 1:
                raise QgsProcessingException("The photos come from several cameras with different depth scales: fit "
                                             "one camera's walk at a time.")
            scale = next(iter(found.values()))
            feedback.pushInfo(f"Depth scale {scale:.3f} from the saved calibration for {', '.join(sorted(keys))}.")

        ext = to_w.transformBoundingBox(source.sourceExtent())
        ext.grow(150.0)
        to_wb = QgsCoordinateTransform(bsrc.sourceCrs(), work, context.transformContext())
        rings = []
        for b in bsrc.getFeatures():
            g = QgsGeometry(b.geometry())
            if g.isEmpty():
                continue
            g.transform(to_wb)
            if not g.boundingBox().intersects(ext):
                continue
            for poly in (g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]):
                if poly and len(poly[0]) >= 4:
                    rings.append([[p.x(), p.y()] for p in poly[0]])
        if not rings:
            raise QgsProcessingException("No building outlines near the photos.")
        feedback.pushInfo(f"Fitting {len(photos)} photos to {len(rings)} building outlines.")

        n = len(photos)

        def progress(line):
            feedback.pushInfo(line)

        req = {"lod2": {"footprints": rings, "photos": photos, "depth_scale": scale,
                        "seg": self.parameterAsInt(parameters, self.SEG, context)}}
        try:
            ans = client.run_helper(command, req, on_progress=progress, timeout=max(client.TIMEOUT_S, 30 * n),
                                    cancelled=feedback.isCanceled)
        except RuntimeError as e:
            raise QgsProcessingException(str(e))
        results = {r.get("id"): r for r in ans.get("results", [])}

        fields = QgsFields(source.fields())
        for n_, t in FIELDS:
            if fields.indexOf(n_) < 0:
                fields.append(QgsField(n_, t))
        names = [f.name() for f in fields]
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, source.wkbType(),
                                          source.sourceCrs())
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        mfields = QgsFields()
        for n_, t in (("photo_fid", compat.INT), ("arm", compat.STRING), ("weak_axis_ratio", compat.DOUBLE)):
            mfields.append(QgsField(n_, t))
        msink, mdest = self.parameterAsSink(parameters, self.MARKS, context, mfields, QgsWkbTypes.LineString,
                                            source.sourceCrs())
        stats = {"confident": 0, "unsure": 0, "failed": 0, "skipped": 0, "applied": 0, "few_walls": 0}
        for feat, attrs, note in rows:
            out = dict(attrs)
            geom = feat.geometry()
            r = results.get(feat.id())
            if r is None:
                out.update(auto_verdict="skipped", auto_reason=note or "not sent")
                stats["skipped"] += 1
            else:
                v = r.get("verdict", "failed")
                stats[v if v in stats else "failed"] += 1
                off = offsets.get(feat.id(), 0.0)
                axis = r.get("axis_deg")
                out.update(auto_verdict=v, auto_reason=r.get("reason"), auto_moved_m=_round(r.get("moved_m")),
                           auto_turn=_round(r.get("turn_deg")),
                           weak_axis_deg=None if axis is None else round((axis - off) % 180.0, 1),
                           weak_axis_ratio=_round(r.get("axis_ratio")),
                           auto_certified=None if r.get("certified") is None else ("yes" if r["certified"] else "no"),
                           auto_gap_m=_round(r.get("gap_m"), 3), auto_wall_share=_round(r.get("wall_share")))
                if r.get("wall_share") is not None and r["wall_share"] < 0.05:
                    stats["few_walls"] += 1
                if v == "confident" and r.get("x") is not None:
                    wp = QgsPointXY(float(r["x"]), float(r["y"]))
                    if apply:
                        p = back.transform(wp)
                        geom = QgsGeometry.fromPointXY(p)
                        out["heading"] = round((float(r["heading"]) - off) % 360.0, 2)
                        out["heading_source"] = METHOD
                        for k, val in (("x", p.x()), ("y", p.y()), ("position_source", METHOD)):
                            if k in names:
                                out[k] = val
                        stats["applied"] += 1
                    if msink is not None and axis is not None and r.get("axis_ratio") is not None:
                        along, across = mark_half_lengths(r["axis_ratio"])
                        for arm, b, L in (("weak", axis, along), ("strong", axis + 90.0, across)):
                            dx, dy = L * math.sin(math.radians(b)), L * math.cos(math.radians(b))
                            line = QgsGeometry.fromPolylineXY([QgsPointXY(wp.x() - dx, wp.y() - dy),
                                                               QgsPointXY(wp.x() + dx, wp.y() + dy)])
                            line.transform(back)
                            m = QgsFeature(mfields)
                            m.setGeometry(line)
                            m.setAttributes([feat.id(), arm, _round(r["axis_ratio"])])
                            msink.addFeature(m, QgsFeatureSink.FastInsert)
            f = QgsFeature(fields)
            f.setGeometry(geom)
            f.setAttributes([out.get(n_) for n_ in names])
            sink.addFeature(f, QgsFeatureSink.FastInsert)
        feedback.pushInfo(f"Fitted to building walls: {stats['confident']} confident, {stats['unsure']} unsure, "
                          f"{stats['failed']} failed, {stats['skipped']} skipped; {stats['applied']} applied, of "
                          f"{source.featureCount()}.")
        if stats["few_walls"]:
            feedback.pushWarning(f"{stats['few_walls']} confident photos have under 5 % of their facade points on a "
                                 "wall (indoors, or depth that does not match the outlines): treat them as unsure.")
        n_cert = sum(1 for _f, _a, _n in rows if results.get(_f.id(), {}).get("certified"))
        feedback.pushInfo(f"{n_cert} confident photos are certified (best fit by a clear margin; in tests about 3 % of "
                          "certified windows were wrong, against 44 % of the rest).")
        res = {self.OUTPUT: dest, **{k.upper(): v for k, v in stats.items()}}
        if msink is not None:
            res[self.MARKS] = mdest
        return res

    @staticmethod
    def _request(feat, attrs, to_w, layer_source, source, work, context):
        """(note, request or None, true-north offset). Never raises."""
        try:
            setup = camera_from_attributes(attrs)
            if not isinstance(setup.camera, PinholeCamera):
                return "360 photo: not fitted", None, 0.0
            if feat.geometry().isEmpty():
                return "no location", None, 0.0
            if setup.heading is None:
                return "no heading", None, 0.0
            off = true_north_offset(feat.geometry().asPoint(), source.sourceCrs(), work, context.transformContext())
            grid = to_grid(setup, off)
            pt = to_w.transform(feat.geometry().asPoint())
            path = resolve_photo_path(str(attrs.get("path") or ""), layer_source)
            req = client.photo_request(feat.id(), path, setup.camera, (pt.x(), pt.y(), 0.0), grid.heading, grid.pitch,
                                       grid.roll, 5.0, None)
            return "", req, off
        except Exception as e:
            return f"error: {e}", None, 0.0


class CalibrateDepthScaleAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, DISTANCE, COMMAND, SAVE = "PHOTOS", "DISTANCE", "COMMAND", "SAVE"

    def name(self):
        return "calibratedepthscale"

    def displayName(self):
        return "Calibrate depth scale from wall photos"

    def shortHelpString(self):
        return ("Measures the depth model's scale for your camera, which 'Correct a photo walk from building walls' "
                "needs. Do this once per camera (and per lens).\n\n"
                "Take six photos of a large flat wall, square-on, two each from 5, 10 and 15 m (measured with a tape "
                "from the foot of the wall, at a right angle to it), with little sky or ground in the frame. Import "
                "them, add a number field with each photo's distance in metres, and run this.\n\n"
                "The scale is the median of the six; the set is accepted only if every shot is within 10 % of it. The "
                "walk fit needs the scale to about 5 %: if the set is rejected, retake the shots at a flatter stretch "
                "of wall. When accepted, the scale is saved for this camera (make, model and image width) and used by "
                "the walk fit when its scale is left at 0.")

    def createInstance(self):
        return CalibrateDepthScaleAlgorithm()

    def initAlgorithm(self, config=None):
        s = QgsSettings()
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Wall photos", [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterField(self.DISTANCE, "Field with the distance to the wall (m)",
                                                      parentLayerParameterName=self.PHOTOS,
                                                      type=QgsProcessingParameterField.Numeric))
        self.addParameter(QgsProcessingParameterString(self.COMMAND, "Helper command",
                                                       defaultValue=str(s.value(COMMAND_KEY, "") or "")))
        self.addParameter(QgsProcessingParameterBoolean(self.SAVE, "Save the scale for this camera if accepted",
                                                        defaultValue=True))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        layer = self.parameterAsVectorLayer(parameters, self.PHOTOS, context)
        field = self.parameterAsString(parameters, self.DISTANCE, context)
        command = _command(self, parameters, context)
        layer_source = layer.source() if layer is not None else ""
        shots, keys = [], set()
        for feat in source.getFeatures():
            attrs = {f.name(): feat[f.name()] for f in source.fields()}
            try:
                dist = float(attrs.get(field))
            except (TypeError, ValueError):
                feedback.pushWarning(f"Photo {feat.id()}: no distance, skipped.")
                continue
            setup = camera_from_attributes(attrs)
            if not isinstance(setup.camera, PinholeCamera) or dist <= 0:
                feedback.pushWarning(f"Photo {feat.id()}: not an ordinary photo or no distance, skipped.")
                continue
            c = setup.camera
            shots.append(dict(path=resolve_photo_path(str(attrs.get("path") or ""), layer_source), distance=dist,
                              camera=dict(width=c.width, height=c.height, focal_px=c.focal_px, cx=c.cx, cy=c.cy)))
            keys.add(camera_key(attrs))
        if len(shots) < 3:
            raise QgsProcessingException("At least three wall photos with a distance are needed (six is better: two "
                                         "each at 5, 10 and 15 m).")
        if len(keys) > 1:
            raise QgsProcessingException(f"The photos come from more than one camera ({', '.join(sorted(keys))}): "
                                         "calibrate one camera at a time.")
        try:
            ans = client.run_helper(command, {"lod2_scale": {"photos": shots}}, on_progress=feedback.pushInfo,
                                    timeout=max(client.TIMEOUT_S, 60 * len(shots)), cancelled=feedback.isCanceled)
        except RuntimeError as e:
            raise QgsProcessingException(str(e))
        scale, spread, ok = ans.get("depth_scale"), ans.get("spread"), bool(ans.get("ok"))
        for sh in ans.get("shots", []):
            feedback.pushInfo(f"  {sh.get('distance'):g} m: scale {sh.get('scale') or float('nan'):.3f}")
        if scale is None:
            raise QgsProcessingException("The helper found no wall depth in these photos.")
        key = next(iter(keys))
        feedback.pushInfo(f"Depth scale {scale:.3f} for {key}; the shots differ from it by up to {100 * spread:.0f} %.")
        if not ok:
            feedback.pushWarning("Rejected: a shot is more than 10 % from the median. Retake the photos square-on at "
                                 "a flatter stretch of wall; the scale was not saved.")
        elif self.parameterAsBool(parameters, self.SAVE, context):
            QgsSettings().setValue(SCALE_KEY + key, float(scale))
            feedback.pushInfo("Saved: the walk fit uses it when its scale is left at 0.")
        return {"DEPTH_SCALE": float(scale), "SPREAD": float(spread or 0.0), "OK": ok, "CAMERA": key}
