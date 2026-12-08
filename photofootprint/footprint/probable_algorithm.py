"""Processing algorithm: probable footprints (M5) for every photo in a photo layer."""

from qgis.core import (
    QgsCategorizedSymbolRenderer, QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField,
    QgsFields, QgsFillSymbol, QgsGeometry, QgsProcessingAlgorithm, QgsProcessingException,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource,
    QgsProcessingParameterNumber, QgsProcessingParameterRasterLayer, QgsProcessingUtils,
    QgsRendererCategory,
)

from .. import compat
from ..camera.attrs import camera_from_attributes
from ..camera.correct import HEADING_SD
from ..camera.uncertainty import DEFAULT_POSITION_SD_M
from ..geo import to_grid, true_north_offset
from ..terrain.dem import Dem
from .algorithm import raster_path
from .probable import DEFAULT_SAMPLES, LEVELS, PoseUncertainty, photo_seed, probable_footprint

FIELDS = [("photo_id", compat.STRING), ("probability", compat.DOUBLE), ("area_m2", compat.DOUBLE),
          ("samples", compat.INT), ("heading_source", compat.STRING), ("heading_sd", compat.DOUBLE),
          ("position_sd", compat.DOUBLE), ("p_gross", compat.DOUBLE)]
# sequential blue (dataviz reference ramp): darker = more certain
LEVEL_COLOURS = {0.9: "#1757ac", 0.5: "#519ced", 0.1: "#b6d5f8"}


def _num(v, default):
    try:
        v = float(v)
        return v if v == v and v > 0 else default
    except (TypeError, ValueError):
        return default


def uncertainty_from_attributes(attrs) -> PoseUncertainty:
    source = str(attrs.get("heading_source") or "exif")
    hsd = _num(attrs.get("heading_sd"), HEADING_SD.get(source, HEADING_SD["exif"]))
    psd = _num(attrs.get("position_sd"), DEFAULT_POSITION_SD_M)
    return PoseUncertainty.for_source(source, hsd, psd)


class ProbableFootprintsAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, DEM, DTM, MAX_RANGE, SAMPLES, OUTPUT = "PHOTOS", "DEM", "DTM", "MAX_RANGE", "SAMPLES", "OUTPUT"

    def name(self):
        return "probablefootprints"

    def displayName(self):
        return "Generate probable footprints"

    def shortHelpString(self):
        return ("The ground each photo probably shows, given how uncertain its position and compass "
                "heading are. The pose is sampled many times and each sample's visible footprint is "
                "counted; the output has one polygon per photo for each probability level: shown in "
                "at least 90 %, 50 % and 10 % of the samples.\n\nUncertainty comes from the photo "
                "layer (heading_sd, position_sd, heading_source). Raw phone compasses are sometimes "
                "wrong by anything (about 1 photo in 10), so uncorrected photos have a wide, faint "
                "outer band; correcting a photo (Correct heading) narrows it.")

    def createInstance(self):
        return ProbableFootprintsAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer", [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterRasterLayer(self.DEM, "Elevation model (DSM with buildings preferred)"))
        self.addParameter(QgsProcessingParameterRasterLayer(self.DTM, "Ground model (DTM) for camera height",
                                                            optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.MAX_RANGE, "Maximum range (m)",
                                                       type=compat.NUMBER_DOUBLE, defaultValue=300.0, minValue=1.0))
        self.addParameter(QgsProcessingParameterNumber(self.SAMPLES, "Samples per photo",
                                                       type=compat.NUMBER_INTEGER, defaultValue=DEFAULT_SAMPLES,
                                                       minValue=5, maxValue=1000))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Probable footprints",
                                                            type=compat.SOURCE_POLYGON))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        dem_layer = self.parameterAsRasterLayer(parameters, self.DEM, context)
        dtm_layer = self.parameterAsRasterLayer(parameters, self.DTM, context)
        max_range = self.parameterAsDouble(parameters, self.MAX_RANGE, context)
        samples = self.parameterAsInt(parameters, self.SAMPLES, context)
        if source is None or dem_layer is None:
            raise QgsProcessingException("A photo layer and an elevation model are required.")
        dem_crs = dem_layer.crs()
        if not dem_crs.isValid() or dem_crs.isGeographic():
            raise QgsProcessingException("The elevation model must be in a projected CRS in metres.")
        dem = Dem(raster_path(dem_layer))
        dtm = Dem(raster_path(dtm_layer)) if dtm_layer is not None else None
        fields = QgsFields()
        for n, t in FIELDS:
            fields.append(QgsField(n, t))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, compat.WKB_MULTIPOLYGON, dem_crs)
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        to_dem = QgsCoordinateTransform(source.sourceCrs(), dem_crs, context.transformContext())
        total = source.featureCount() or 1
        done = skipped = 0
        for i, feat in enumerate(source.getFeatures()):
            if feedback.isCanceled():
                break
            feedback.setProgress(100.0 * i / total)
            attrs = {f.name(): feat[f.name()] for f in source.fields()}
            label = attrs.get("photo_id") or f"feature {feat.id()}"
            try:
                setup = camera_from_attributes(attrs)
                if feat.geometry().isEmpty():
                    raise ValueError("no geometry")
                pt = to_dem.transform(feat.geometry().asPoint())
                grid = to_grid(setup, true_north_offset(feat.geometry().asPoint(), source.sourceCrs(),
                                                        dem_crs, context.transformContext()))
                u = uncertainty_from_attributes(attrs)
                pf = probable_footprint(dem, pt.x(), pt.y(), grid, u, max_range, samples,
                                        seed=photo_seed(label), dtm=dtm)
            except Exception as e:   # one bad photo must never stop the batch
                skipped += 1
                feedback.pushWarning(f"Skipped {label}: {e}")
                continue
            for level in LEVELS:
                wkt = pf.contour_wkt(level)
                if not wkt:
                    continue
                f = QgsFeature(fields)
                f.setGeometry(QgsGeometry.fromWkt(wkt))
                f.setAttributes([attrs.get("photo_id"), level, round(pf.area_at_least(level), 1), samples,
                                 str(attrs.get("heading_source") or "exif"), u.heading_sd, u.position_sd, u.p_gross])
                sink.addFeature(f, QgsFeatureSink.FastInsert)
            done += 1
        feedback.pushInfo(f"Probable footprints for {done} photos, skipped {skipped}.")
        self._results = {self.OUTPUT: dest, "DONE": done, "SKIPPED": skipped}
        return self._results

    def postProcessAlgorithm(self, context, feedback):
        layer = QgsProcessingUtils.mapLayerFromString(self._results.get(self.OUTPUT, ""), context)
        if layer is not None:
            cats = []
            for level in sorted(LEVEL_COLOURS):          # faint first, so the certain core draws on top
                sym = QgsFillSymbol.createSimple({"color": LEVEL_COLOURS[level], "outline_style": "no"})
                sym.setOpacity(0.55)
                cats.append(QgsRendererCategory(level, sym, f"shown in at least {level:.0%} of samples"))
            layer.setRenderer(QgsCategorizedSymbolRenderer("probability", cats))
            layer.triggerRepaint()
        return self._results
