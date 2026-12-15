"""Processing algorithm: auto-correct every photo against a textured mesh, in one helper run."""
import math

from qgis.core import (
    QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry, QgsPointXY,
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource, QgsProcessingParameterFile, QgsProcessingParameterRasterLayer,
    QgsProcessingParameterString, QgsSettings,
)

from .. import compat
from ..camera.attrs import camera_from_attributes
from ..camera.correct import HEADING_SD
from ..camera.model import PinholeCamera
from ..camera.uncertainty import DEFAULT_POSITION_SD_M
from ..camera.skyline_algorithm import ground_height
from ..footprint.algorithm import raster_path
from ..geo import to_grid, true_north_offset
from ..paths import resolve_photo_path
from ..terrain.dem import Dem
from . import client

FIELDS = [("auto_verdict", compat.STRING), ("auto_reason", compat.STRING), ("auto_inliers", compat.INT),
          ("auto_share", compat.DOUBLE), ("auto_heading_change", compat.DOUBLE), ("auto_moved_m", compat.DOUBLE)]
# shared with the panel's Mesh… settings
MESH_KEY = "PhotoFootprint/auto_mesh_folder"
COMMAND_KEY = "PhotoFootprint/auto_helper_command"
OFFSET_KEY = "PhotoFootprint/auto_mesh_offset"


def _num(v):
    try:
        v = float(v)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


class AutoCorrectAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, DEM, DTM, MESH, OFFSET, COMMAND, APPLY, UNSURE, OUTPUT = (
        "PHOTOS", "DEM", "DTM", "MESH", "OFFSET", "COMMAND", "APPLY", "UNSURE", "OUTPUT")

    def name(self):
        return "autocorrectmesh"

    def displayName(self):
        return "Auto-correct photos against a textured mesh"

    def shortHelpString(self):
        return ("Corrects each photo's heading, pitch, roll and position by matching it to a textured 3D mesh of the "
                "area (OBJ tiles with textures, e.g. a drone or city mesh, in the elevation model's CRS). All photos "
                "go to the helper program in one run, so the mesh and the matcher load once. See "
                "docs/AUTO-CORRECT.md for the helper.\n\n"
                "Each photo gets a verdict: 'confident' (at least half the matches agree), 'unsure' (a pose passed "
                "the do-no-harm limits but few matches agree) or 'failed'. On real phone photos against a city "
                "mesh, confident results were within 2 m and 5 degrees 95 % of the time, with no wrong ones in 20.\n\n"
                "The output is a copy of the photo layer with the verdicts. With 'Apply confident corrections', "
                "those photos also get the new heading, pitch, roll and position (heading_source 'auto_mesh'); the "
                "compass value stays in heading_exif. Unsure ones are applied only if you tick that too.\n\n"
                "Photos without a heading are searched all round (slower: six views each).")

    def createInstance(self):
        return AutoCorrectAlgorithm()

    def initAlgorithm(self, config=None):
        s = QgsSettings()
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer", [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterRasterLayer(self.DEM, "Elevation model (DSM; same CRS as the mesh)"))
        self.addParameter(QgsProcessingParameterRasterLayer(self.DTM, "Ground model (DTM) for camera height",
                                                            optional=True))
        self.addParameter(QgsProcessingParameterFile(self.MESH, "Mesh folder (textured OBJ tiles)",
                                                     behavior=compat.enum(QgsProcessingParameterFile, "Behavior", "Folder"),
                                                     defaultValue=str(s.value(MESH_KEY, "") or "") or None))
        self.addParameter(QgsProcessingParameterString(self.OFFSET, "Mesh offset added to every vertex (x y z)",
                                                       defaultValue=str(s.value(OFFSET_KEY, "0 0 0") or "0 0 0")))
        self.addParameter(QgsProcessingParameterString(self.COMMAND, "Helper command",
                                                       defaultValue=str(s.value(COMMAND_KEY, "") or "")))
        self.addParameter(QgsProcessingParameterBoolean(self.APPLY, "Apply confident corrections", defaultValue=True))
        self.addParameter(QgsProcessingParameterBoolean(self.UNSURE, "Also apply unsure corrections",
                                                        defaultValue=False))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Photos with auto-correction",
                                                            type=compat.SOURCE_POINT))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        layer = self.parameterAsVectorLayer(parameters, self.PHOTOS, context)
        dem_layer = self.parameterAsRasterLayer(parameters, self.DEM, context)
        dtm_layer = self.parameterAsRasterLayer(parameters, self.DTM, context)
        mesh = self.parameterAsFile(parameters, self.MESH, context)
        command = self.parameterAsString(parameters, self.COMMAND, context).strip()
        apply = self.parameterAsBool(parameters, self.APPLY, context)
        apply_unsure = apply and self.parameterAsBool(parameters, self.UNSURE, context)
        try:
            offset = [float(v) for v in self.parameterAsString(parameters, self.OFFSET, context).replace(",", " ").split()]
        except ValueError:
            offset = []
        if len(offset) != 3:
            raise QgsProcessingException("The mesh offset needs three numbers (x y z).")
        if source is None or dem_layer is None or not mesh:
            raise QgsProcessingException("A photo layer, an elevation model and a mesh folder are required.")
        if not command:
            raise QgsProcessingException("Give the helper command (see docs/AUTO-CORRECT.md).")
        dem_crs = dem_layer.crs()
        if not dem_crs.isValid() or dem_crs.isGeographic():
            raise QgsProcessingException("The elevation model must be in a projected CRS in metres.")
        dsm = Dem(raster_path(dem_layer))
        dtm = Dem(raster_path(dtm_layer)) if dtm_layer is not None else None
        layer_source = layer.source() if layer is not None else ""
        to_dem = QgsCoordinateTransform(source.sourceCrs(), dem_crs, context.transformContext())
        from_dem = QgsCoordinateTransform(dem_crs, source.sourceCrs(), context.transformContext())

        rows, photos, offsets = [], [], {}
        for feat in source.getFeatures():
            attrs = {f.name(): feat[f.name()] for f in source.fields()}
            note, req, off = self._request(feat, attrs, source, dsm, dtm, to_dem, dem_crs, layer_source, context)
            rows.append((feat, attrs, note))
            if req is not None:
                photos.append(req)
                offsets[req["id"]] = off
        results = {}
        if photos:
            feedback.pushInfo(f"Sending {len(photos)} photos to the helper; the first minute loads the mesh and matcher.")
            n = len(photos)

            def progress(line):
                feedback.pushInfo(line)
                if line.startswith("photo ") and "/" in line:
                    try:
                        feedback.setProgress(100.0 * (int(line.split()[1].split("/")[0]) - 1) / n)
                    except ValueError:
                        pass

            try:
                ans = client.run_helper(command, client.request(mesh, photos, offset), on_progress=progress,
                                        timeout=max(client.TIMEOUT_S, 240 * n), cancelled=feedback.isCanceled)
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
        stats = {"confident": 0, "unsure": 0, "failed": 0, "skipped": 0, "applied": 0}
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
                           auto_moved_m=_round(r.get("moved_m")))
                c = client.to_correction(r)
                if c is not None and (v == "confident" or apply_unsure) and apply:
                    if attrs.get("heading_exif") in (None, "") or str(attrs.get("heading_exif")) == "NULL":
                        if "heading_exif" in names and _num(attrs.get("heading")) is not None:
                            out["heading_exif"] = attrs.get("heading")
                    out["heading"] = round((c.heading - offsets[feat.id()]) % 360, 2)   # grid -> true bearing
                    out["pitch"] = round(c.pitch, 2)
                    out["roll"] = round(c.roll, 2)
                    out["heading_source"] = client.METHOD
                    for k, val in (("pitch_source", client.METHOD), ("heading_sd", round(c.heading_sd, 2))):
                        if k in names:
                            out[k] = val
                    if c.position_solved and c.x is not None:
                        p = from_dem.transform(QgsPointXY(c.x, c.y))
                        geom = QgsGeometry.fromPointXY(p)
                        for k, val in (("x", p.x()), ("y", p.y()), ("position_source", "corrected"),
                                       ("position_sd", round(c.position_sd or 1.0, 2))):
                            if k in names:
                                out[k] = val
                    stats["applied"] += 1
            f = QgsFeature(fields)
            f.setGeometry(geom)
            f.setAttributes([out.get(n_) for n_ in names])
            sink.addFeature(f, QgsFeatureSink.FastInsert)
        feedback.pushInfo(f"Auto-correct: {stats['confident']} confident, {stats['unsure']} unsure, {stats['failed']} "
                          f"failed, {stats['skipped']} skipped; {stats['applied']} applied, of {source.featureCount()}.")
        return {self.OUTPUT: dest, **{k.upper(): v for k, v in stats.items()}}

    def _request(self, feat, attrs, source, dsm, dtm, to_dem, dem_crs, layer_source, context):
        """(note, request or None, true-north offset). Never raises: one bad photo must not stop the batch."""
        try:
            setup = camera_from_attributes(attrs)
            if not isinstance(setup.camera, PinholeCamera):
                return "360 photo: not corrected", None, 0.0
            if feat.geometry().isEmpty():
                return "no location", None, 0.0
            off = true_north_offset(feat.geometry().asPoint(), source.sourceCrs(), dem_crs, context.transformContext())
            grid = to_grid(setup, off)
            pt = to_dem.transform(feat.geometry().asPoint())
            win = dsm.window(pt.x(), pt.y(), 50.0)
            if not win.contains(pt.x(), pt.y()):
                return "outside the elevation model", None, off
            g = ground_height(win, dtm, pt.x(), pt.y())
            if g is None:
                return "no elevation under the camera", None, off
            hsd = _num(attrs.get("heading_sd"))
            known = setup.heading is not None
            if known and (hsd is None or hsd <= 0):
                hsd = HEADING_SD["exif"]
            psd = _num(attrs.get("position_sd"))
            path = resolve_photo_path(str(attrs.get("path") or ""), layer_source)
            req = client.photo_request(feat.id(), path, setup.camera, (pt.x(), pt.y(), g + grid.height_agl),
                                       grid.heading if known else None, grid.pitch, grid.roll,
                                       psd if psd and psd > 0 else DEFAULT_POSITION_SD_M, hsd if known else None)
            return "", req, off
        except Exception as e:
            return f"error: {e}", None, 0.0


def _round(v, n=2):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), n)
