"""Processing algorithm: correct photos from earlier photos of the same place (no mesh), in one helper run.

Heading, pitch and roll always; position too when an elevation model is given (photos.py)."""
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields,
    QgsGeometry, QgsPointXY, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource, QgsProcessingParameterRasterLayer,
    QgsProcessingParameterString, QgsSettings,
)

from .. import compat
from ..camera.attrs import camera_from_attributes
from ..camera.correct import HEADING_SD
from ..camera.model import PinholeCamera
from ..camera.skyline_algorithm import ground_height
from ..camera.uncertainty import DEFAULT_POSITION_SD_M
from ..footprint.algorithm import raster_path
from ..geo import to_grid, true_north_offset
from ..paths import resolve_photo_path
from ..terrain.dem import Dem
from . import client
from .algorithm import COMMAND_KEY, _num, _round

TRUSTED = ("corrected_1", "corrected_2", "skyline", "sfm", "auto_mesh")   # never auto_photos: no chains of guesses
TRUSTED_POSITION = ("corrected", "surveyed")    # only these references are used to correct position
FIELDS = [("auto_verdict", compat.STRING), ("auto_reason", compat.STRING), ("auto_inliers", compat.INT),
          ("auto_share", compat.DOUBLE), ("auto_heading_change", compat.DOUBLE), ("auto_reference_m", compat.DOUBLE),
          ("auto_moved_m", compat.DOUBLE)]


class AutoCorrectPhotosAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, DEM, DTM, COMMAND, APPLY, UNSURE, OUTPUT = "PHOTOS", "DEM", "DTM", "COMMAND", "APPLY", "UNSURE", "OUTPUT"
    MANUAL = "MANUAL"

    def name(self):
        return "autocorrectphotos"

    def displayName(self):
        return "Correct photos from earlier photos"

    def shortHelpString(self):
        return ("Corrects photos by matching each to earlier photos of the same place whose heading is already "
                "trusted: corrected by clicked points, a skyline check, structure from motion or a mesh "
                "(heading_source corrected_1, corrected_2, skyline, sfm or auto_mesh). No mesh is needed.\n\n"
                "Heading, pitch and roll: each photo is compared with up to three trusted photos within 30 m that "
                "face within 60 degrees of its heading. 'confident' needs the two strongest to give the same heading "
                "(within 2 degrees), or else one within 10 m with 80 % of matches agreeing. Across seasons (autumn "
                "references, spring photos) this kept half of the photos, at 1 degree median, with none wrong in "
                "97.\n\n"
                "Position (only with an elevation model, and only from references whose position was itself "
                "corrected, position_source 'corrected'): the reference's matched pixels get 3D points from the "
                "elevation model and the photo's full pose is solved. 'confident' needs two references that place "
                "the photo within 1.5 m of each other, no more than 15 m from its GPS. On 40 test photos this kept "
                "23, at 0.8 m median (GPS was 6.6 m), worst 2.0 m.\n\n"
                "The rest are 'unsure' or 'failed' and stay unchanged unless you tick 'Also apply unsure'. Corrected "
                "photos get heading_source 'auto_photos'; they are not used as references in later runs. Uses the "
                "same helper program as the mesh auto-correct (docs/AUTO-CORRECT.md).")

    def createInstance(self):
        return AutoCorrectPhotosAlgorithm()

    def initAlgorithm(self, config=None):
        s = QgsSettings()
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer", [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterRasterLayer(
            self.DEM, "Elevation model (DSM), to correct position too", optional=True))
        self.addParameter(QgsProcessingParameterRasterLayer(self.DTM, "Ground model (DTM) for camera height",
                                                            optional=True))
        self.addParameter(QgsProcessingParameterString(self.COMMAND, "Helper command",
                                                       defaultValue=str(s.value(COMMAND_KEY, "") or "")))
        self.addParameter(QgsProcessingParameterBoolean(
            self.MANUAL, "Also use photos set with the sliders (manual) as references: about 5 deg less exact",
            defaultValue=True))
        self.addParameter(QgsProcessingParameterBoolean(
            self.APPLY, "Apply confident corrections (leave off to only report, and check first)", defaultValue=False))
        self.addParameter(QgsProcessingParameterBoolean(self.UNSURE, "Also apply unsure corrections",
                                                        defaultValue=False))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Photos corrected from earlier photos",
                                                            type=compat.SOURCE_POINT))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        layer = self.parameterAsVectorLayer(parameters, self.PHOTOS, context)
        dem_layer = self.parameterAsRasterLayer(parameters, self.DEM, context)
        dtm_layer = self.parameterAsRasterLayer(parameters, self.DTM, context)
        command = self.parameterAsString(parameters, self.COMMAND, context).strip()
        apply = self.parameterAsBool(parameters, self.APPLY, context)
        apply_unsure = apply and self.parameterAsBool(parameters, self.UNSURE, context)
        if source is None:
            raise QgsProcessingException("A photo layer is required.")
        if not command:
            raise QgsProcessingException("Give the helper command (see docs/AUTO-CORRECT.md).")
        layer_source = layer.source() if layer is not None else ""
        geo = None
        if dem_layer is not None:
            crs = dem_layer.crs()
            if not crs.isValid() or crs.isGeographic():
                raise QgsProcessingException("The elevation model must be in a projected CRS in metres.")
            geo = dict(crs=crs, dsm=Dem(raster_path(dem_layer)),
                       dtm=Dem(raster_path(dtm_layer)) if dtm_layer is not None else None,
                       to=QgsCoordinateTransform(source.sourceCrs(), crs, context.transformContext()),
                       back=QgsCoordinateTransform(crs, source.sourceCrs(), context.transformContext()))
            to_xy = geo["to"]
        else:
            to_xy = self._local_transform(source, context)

        self._use_manual = self.parameterAsBoolean(parameters, self.MANUAL, context)
        rows, refs, photos, offsets = [], [], [], {}
        for feat in source.getFeatures():
            attrs = {f.name(): feat[f.name()] for f in source.fields()}
            note, req, trusted, off = self._request(feat, attrs, to_xy, layer_source, geo, source, context,
                                                    use_manual=self._use_manual)
            rows.append((feat, attrs, note if not trusted else "reference (trusted heading)"))
            if req is None:
                continue
            offsets[feat.id()] = off
            (refs if trusted else photos).append(req)
        if not refs:
            raise QgsProcessingException("No photo in the layer has a trusted heading (heading_source corrected_1, "
                                         "corrected_2, skyline, sfm or auto_mesh, or manual with the slider option). Correct a few first, by clicking "
                                         "points or with the mesh auto-correct.")
        results = {}
        if photos:
            n_pos = sum(1 for r in refs if r.get("position_trusted"))
            feedback.pushInfo(f"Sending {len(photos)} photos and {len(refs)} trusted photos to the helper"
                              + (f"; {n_pos} of them have a corrected position for position fixes." if geo else "."))
            if geo and n_pos < 2:
                feedback.pushWarning("Fewer than two references have a corrected position: positions will not "
                                     "change. Correct a few photos' positions first (5 clicked points, or the mesh "
                                     "auto-correct).")
            n = len(photos)

            def progress(line):
                feedback.pushInfo(line)
                if line.startswith("photo ") and "/" in line:
                    try:
                        feedback.setProgress(100.0 * (int(line.split()[1].split("/")[0]) - 1) / n)
                    except ValueError:
                        pass

            req = client.request_photos(refs, photos, raster_path(dem_layer) if geo else None)
            try:
                ans = client.run_helper(command, req, on_progress=progress,
                                        timeout=max(client.TIMEOUT_S, 120 * n), cancelled=feedback.isCanceled)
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
        n_manual = sum(1 for _f, a, _n in rows if str(a.get("heading_source")) == "manual") if self._use_manual else 0
        sd_out = max(HEADING_SD[client.METHOD_PHOTOS], HEADING_SD["manual"]) if n_manual else HEADING_SD[client.METHOD_PHOTOS]
        if n_manual:
            feedback.pushInfo(f"{n_manual} slider-set (manual) photos used as references: corrected headings get +/-{sd_out:g} deg, not +/-{HEADING_SD[client.METHOD_PHOTOS]:g}.")
        stats = {"confident": 0, "unsure": 0, "failed": 0, "skipped": 0, "applied": 0, "moved": 0}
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
                out.update(auto_verdict=v, auto_reason=r.get("reason"), auto_inliers=r.get("n_inliers"),
                           auto_share=r.get("inlier_share"), auto_heading_change=_round(r.get("heading_change")),
                           auto_reference_m=_round(r.get("reference_m"), 1), auto_moved_m=_round(r.get("moved_m")))
                c = client.to_correction(r, client.METHOD_PHOTOS)
                if c is not None and apply and (v == "confident" or apply_unsure):
                    if "heading_exif" in names and attrs.get("heading_exif") in (None, "", "NULL") \
                            and _num(attrs.get("heading")) is not None:
                        out["heading_exif"] = attrs.get("heading")
                    out["heading"] = round((c.heading - offsets.get(feat.id(), 0.0)) % 360, 2)   # grid -> true
                    out["pitch"] = round(c.pitch, 2)
                    out["roll"] = round(c.roll, 2)
                    out["heading_source"] = client.METHOD_PHOTOS
                    for k, val in (("pitch_source", client.METHOD_PHOTOS), ("heading_sd", sd_out)):
                        if k in names:
                            out[k] = val
                    if geo and c.position_solved and c.x is not None:
                        p = geo["back"].transform(QgsPointXY(c.x, c.y))
                        geom = QgsGeometry.fromPointXY(p)
                        for k, val in (("x", p.x()), ("y", p.y()), ("position_source", "corrected"),
                                       ("position_sd", round(c.position_sd or 1.0, 2))):
                            if k in names:
                                out[k] = val
                        stats["moved"] += 1
                    stats["applied"] += 1
            f = QgsFeature(fields)
            f.setGeometry(geom)
            f.setAttributes([out.get(n_) for n_ in names])
            sink.addFeature(f, QgsFeatureSink.FastInsert)
        feedback.pushInfo(f"From earlier photos: {stats['confident']} confident, {stats['unsure']} unsure, "
                          f"{stats['failed']} failed, {stats['skipped']} skipped or references; {stats['applied']} "
                          f"applied ({stats['moved']} also moved), of {source.featureCount()}.")
        return {self.OUTPUT: dest, **{k.upper(): v for k, v in stats.items()}}

    @staticmethod
    def _local_transform(source, context):
        """Layer CRS -> a local transverse Mercator in metres centred on the photos (distances only)."""
        e = source.sourceExtent()
        to_geo = QgsCoordinateTransform(source.sourceCrs(), QgsCoordinateReferenceSystem("EPSG:4326"),
                                        context.transformContext())
        c = to_geo.transform(e.center())
        local = QgsCoordinateReferenceSystem.fromProj(
            f"+proj=tmerc +lat_0={c.y():.6f} +lon_0={c.x():.6f} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m +no_defs")
        return QgsCoordinateTransform(source.sourceCrs(), local, context.transformContext())

    @staticmethod
    def _request(feat, attrs, to_xy, layer_source, geo, source, context, use_manual=False):
        """(note, request or None, trusted, true-north offset). Never raises."""
        try:
            setup = camera_from_attributes(attrs)
            if not isinstance(setup.camera, PinholeCamera):
                return "360 photo: not corrected", None, False, 0.0
            if feat.geometry().isEmpty():
                return "no location", None, False, 0.0
            trusted = str(attrs.get("heading_source")) in TRUSTED or (
                use_manual and str(attrs.get("heading_source")) == "manual")
            if trusted and setup.heading is None:
                return "trusted source but no heading", None, False, 0.0
            pt = to_xy.transform(feat.geometry().asPoint())
            path = resolve_photo_path(str(attrs.get("path") or ""), layer_source)
            psd = _num(attrs.get("position_sd"))
            psd = psd if psd and psd > 0 else DEFAULT_POSITION_SD_M
            if geo is None:
                req = client.photo_request(feat.id(), path, setup.camera, (pt.x(), pt.y(), 0.0), setup.heading,
                                           setup.pitch, setup.roll, psd, None)
                return "", req, trusted, 0.0
            off = true_north_offset(feat.geometry().asPoint(), source.sourceCrs(), geo["crs"],
                                    context.transformContext())
            grid = to_grid(setup, off)
            win = geo["dsm"].window(pt.x(), pt.y(), 50.0)
            g = ground_height(win, geo["dtm"], pt.x(), pt.y()) if win.contains(pt.x(), pt.y()) else None
            z = g + grid.height_agl if g is not None else None
            req = client.photo_request(feat.id(), path, setup.camera, (pt.x(), pt.y(), z if z is not None else 0.0),
                                       grid.heading if setup.heading is not None else None, grid.pitch, grid.roll,
                                       psd, None)
            if z is None:
                req["z"] = None                     # outside the elevation model: heading only
            req["position_trusted"] = trusted and str(attrs.get("position_source")) in TRUSTED_POSITION and z is not None
            return "", req, trusted, off
        except Exception as e:
            return f"error: {e}", None, False, 0.0
