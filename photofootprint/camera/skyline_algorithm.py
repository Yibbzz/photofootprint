"""Processing algorithm: check each photo's heading against the skyline the surface model predicts."""

from qgis.core import (
    QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsProcessingAlgorithm,
    QgsProcessingException, QgsProcessingParameterBoolean, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource, QgsProcessingParameterRasterLayer,
)

from .. import compat
from ..footprint.algorithm import raster_path
from ..geo import to_grid, true_north_offset
from ..importer.exif import read_metadata
from ..paths import resolve_photo_path
from ..terrain.dem import Dem
from .attrs import camera_from_attributes
from .correct import HEADING_SD
from .model import PinholeCamera, Pose
from .skyline import RANGE_M, check, load_photo

FIELDS = [("sky_heading_offset", compat.DOUBLE), ("sky_pitch_offset", compat.DOUBLE),
          ("sky_agreement", compat.DOUBLE), ("sky_trusted", compat.INT), ("sky_note", compat.STRING)]
GROUND_SEARCH_M = 2.0


def ground_height(dsm_win, dtm, x, y):
    if dtm is not None:
        try:
            g = dtm.window(x, y, 2 * dtm.res).value_at(x, y)
            if g is not None:
                return g
        except ValueError:
            pass
    return dsm_win.lowest_near(x, y, max(GROUND_SEARCH_M, dsm_win.res))


class SkylineCheckAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, DEM, DTM, APPLY, OUTPUT = "PHOTOS", "DEM", "DTM", "APPLY", "OUTPUT"

    def name(self):
        return "skylinecheck"

    def displayName(self):
        return "Check headings against the skyline"

    def shortHelpString(self):
        return ("Compares the skyline in each photo with the skyline the surface model predicts from the "
                "photo's position, and finds the heading and pitch that make them match.\n\n"
                "Needs a surface model with buildings (DSM, about 1 m) and some sky in the photo. Photos "
                "under trees, facing a wall or with no sky get no answer. A result is trusted only if "
                "the check finds the same heading when started from three different headings and no "
                "other heading fits almost as well; on Mapillary test photos, trusted results were within "
                "3 degrees of the reconstructed heading 80-100 % of the time, but only a few percent of "
                "photos got one.\n\nThe output is a copy of the photo layer with the check's results. "
                "With 'Apply trusted corrections', trusted photos also get the corrected heading and "
                "pitch (heading_source 'skyline'); the compass value stays in heading_exif.")

    def createInstance(self):
        return SkylineCheckAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer", [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterRasterLayer(self.DEM, "Surface model with buildings (DSM)"))
        self.addParameter(QgsProcessingParameterRasterLayer(self.DTM, "Ground model (DTM) for camera height",
                                                            optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.APPLY, "Apply trusted corrections", defaultValue=False))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Photos with skyline check",
                                                            type=compat.SOURCE_POINT))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        layer = self.parameterAsVectorLayer(parameters, self.PHOTOS, context)
        dem_layer = self.parameterAsRasterLayer(parameters, self.DEM, context)
        dtm_layer = self.parameterAsRasterLayer(parameters, self.DTM, context)
        apply = self.parameterAsBool(parameters, self.APPLY, context)
        if source is None or dem_layer is None:
            raise QgsProcessingException("A photo layer and a surface model are required.")
        dem_crs = dem_layer.crs()
        if not dem_crs.isValid() or dem_crs.isGeographic():
            raise QgsProcessingException("The surface model must be in a projected CRS in metres.")
        dsm = Dem(raster_path(dem_layer))
        dtm = Dem(raster_path(dtm_layer)) if dtm_layer is not None else None
        layer_source = layer.source() if layer is not None else ""

        fields = QgsFields(source.fields())
        for n, t in FIELDS:
            if fields.indexOf(n) < 0:
                fields.append(QgsField(n, t))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, source.wkbType(),
                                          source.sourceCrs())
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        to_dem = QgsCoordinateTransform(source.sourceCrs(), dem_crs, context.transformContext())
        names = [f.name() for f in fields]
        total = source.featureCount() or 1
        stats = {"answered": 0, "trusted": 0, "applied": 0}
        for i, feat in enumerate(source.getFeatures()):
            if feedback.isCanceled():
                break
            feedback.setProgress(100.0 * i / total)
            attrs = {f.name(): feat[f.name()] for f in source.fields()}
            out = dict(attrs)
            note, r = self._check_one(attrs, feat, source, dsm, dtm, to_dem, dem_crs, layer_source, context)
            if r is not None:
                stats["answered"] += 1
                out.update(sky_heading_offset=round(r.heading_offset_deg, 2),
                           sky_pitch_offset=round(r.pitch_offset_deg, 2),
                           sky_agreement=round(r.agreement, 2), sky_trusted=int(r.trusted))
                note = ("trusted" if r.trusted else
                        "ambiguous: another heading fits as well" if r.ambiguous else
                        "not trusted: restarts did not agree")
                if r.trusted:
                    stats["trusted"] += 1
                    if apply:
                        if attrs.get("heading_exif") in (None, "") and "heading_exif" in names:
                            out["heading_exif"] = attrs.get("heading")
                        out["heading"] = round((float(attrs["heading"]) + r.heading_offset_deg) % 360, 2)
                        out["pitch"] = round(float(attrs.get("pitch") or 0.0) + r.pitch_offset_deg, 2)
                        out["heading_source"] = "skyline"
                        out["heading_sd"] = HEADING_SD["skyline"]
                        if "pitch_source" in names:
                            out["pitch_source"] = "skyline"
                        stats["applied"] += 1
                        note += ", applied"
            out["sky_note"] = note
            f = QgsFeature(fields)
            f.setGeometry(feat.geometry())
            f.setAttributes([out.get(n) for n in names])
            sink.addFeature(f, QgsFeatureSink.FastInsert)
        feedback.pushInfo(f"Skyline check: {stats['answered']} photos answered, {stats['trusted']} trusted, "
                          f"{stats['applied']} corrections applied, of {source.featureCount()}.")
        return {self.OUTPUT: dest, "ANSWERED": stats["answered"], "TRUSTED": stats["trusted"],
                "APPLIED": stats["applied"]}

    def _check_one(self, attrs, feat, source, dsm, dtm, to_dem, dem_crs, layer_source, context):
        """(note, result or None). Never raises: one bad photo must not stop the batch."""
        try:
            setup = camera_from_attributes(attrs)
            if setup.heading is None:
                return "no heading", None
            if not isinstance(setup.camera, PinholeCamera):
                return "360 photo: not checked", None
            if feat.geometry().isEmpty():
                return "no location", None
            path = resolve_photo_path(str(attrs.get("path") or ""), layer_source)
            try:
                orientation = read_metadata(path).orientation
            except Exception:
                orientation = 1
            img = load_photo(path, orientation)
            pt = to_dem.transform(feat.geometry().asPoint())
            grid = to_grid(setup, true_north_offset(feat.geometry().asPoint(), source.sourceCrs(), dem_crs,
                                                    context.transformContext()))
            win = dsm.window(pt.x(), pt.y(), RANGE_M)
            if not win.contains(pt.x(), pt.y()):
                return "outside the surface model", None
            g = ground_height(win, dtm, pt.x(), pt.y())
            if g is None:
                return "no elevation under the camera", None
            pose = Pose(pt.x(), pt.y(), g + grid.height_agl, grid.heading, grid.pitch, grid.roll)
            r = check(win, setup.camera, pose, img)
            return ("no skyline found (too little sky, or nearby trees)" if r is None else ""), r
        except Exception as e:
            return f"error: {e}", None
