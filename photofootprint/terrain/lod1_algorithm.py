"""Processing algorithm: add ground and height fields to a building outline layer from a surface and a terrain model.

The output is a copy of the outlines with lod1_ground, lod1_height and lod1_roof (metres), ready for QGIS's 3D view
(extrude by lod1_height on lod1_ground) or for single-photo silhouette checks. Both rasters must share the outline
layer's CRS or be reprojected first.
"""
from qgis.core import (
    QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry, QgsPointXY, QgsProcessing,
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource, QgsProcessingParameterNumber, QgsProcessingParameterRasterLayer, QgsRectangle,
)

from .. import compat
from .lod1 import MIN_HEIGHT, block_height

NEW = [("lod1_ground", compat.DOUBLE), ("lod1_height", compat.DOUBLE), ("lod1_roof", compat.DOUBLE)]


def _cells(layer, rect):
    """Cell centres and values of a raster inside rect: (x0, dx, y0, dy, cols, rows, values-by-row)."""
    ext = layer.extent()
    dx, dy = layer.rasterUnitsPerPixelX(), layer.rasterUnitsPerPixelY()
    c0 = max(0, int((rect.xMinimum() - ext.xMinimum()) / dx)); c1 = min(layer.width(), int((rect.xMaximum() - ext.xMinimum()) / dx) + 1)
    r0 = max(0, int((ext.yMaximum() - rect.yMaximum()) / dy)); r1 = min(layer.height(), int((ext.yMaximum() - rect.yMinimum()) / dy) + 1)
    if c1 <= c0 or r1 <= r0:
        return None
    sub = QgsRectangle(ext.xMinimum() + c0 * dx, ext.yMaximum() - r1 * dy, ext.xMinimum() + c1 * dx, ext.yMaximum() - r0 * dy)
    block = layer.dataProvider().block(1, sub, c1 - c0, r1 - r0)
    vals = [[None if block.isNoData(r, c) else block.value(r, c) for c in range(c1 - c0)] for r in range(r1 - r0)]
    return ext.xMinimum() + (c0 + 0.5) * dx, dx, ext.yMaximum() - (r0 + 0.5) * dy, dy, c1 - c0, r1 - r0, vals


def _at(grid, x, y):
    x0, dx, y0, dy, nc, nr, vals = grid
    c, r = int(round((x - x0) / dx)), int(round((y0 - y) / dy))
    return vals[r][c] if 0 <= c < nc and 0 <= r < nr else None


class BuildingHeightsAlgorithm(QgsProcessingAlgorithm):
    def name(self):
        return "buildingheights"

    def displayName(self):
        return "Building heights from elevation models (LoD1)"

    def shortHelpString(self):
        return ("Adds ground, height and roof level to building outlines (OSM, OS OpenMap Local, a cadastre) from a "
                "surface model (DSM) and a terrain model (DTM), such as open lidar. Height is the median of DSM minus "
                "DTM inside each outline; outlines lower than the minimum height get no value. The result is a "
                "flat-roofed LoD1 model.")

    def createInstance(self):
        return BuildingHeightsAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource("INPUT", "Building outlines", [QgsProcessing.TypeVectorPolygon]))
        self.addParameter(QgsProcessingParameterRasterLayer("DSM", "Surface model (DSM)"))
        self.addParameter(QgsProcessingParameterRasterLayer("DTM", "Terrain model (DTM)"))
        self.addParameter(QgsProcessingParameterNumber("MIN_HEIGHT", "Minimum building height (m)",
                                                       QgsProcessingParameterNumber.Double, MIN_HEIGHT, minValue=0.0))
        self.addParameter(QgsProcessingParameterFeatureSink("OUTPUT", "Buildings with heights"))

    def processAlgorithm(self, parameters, context, feedback):
        src = self.parameterAsSource(parameters, "INPUT", context)
        dsm = self.parameterAsRasterLayer(parameters, "DSM", context)
        dtm = self.parameterAsRasterLayer(parameters, "DTM", context)
        if src is None or dsm is None or dtm is None:
            raise QgsProcessingException("Give an outline layer, a DSM and a DTM.")
        if dsm.crs() != dtm.crs():
            raise QgsProcessingException("The DSM and DTM must use the same CRS; reproject one first.")
        minh = self.parameterAsDouble(parameters, "MIN_HEIGHT", context)
        fields = QgsFields(src.fields())
        for n, t in NEW:
            if fields.indexOf(n) < 0:
                fields.append(QgsField(n, t))
        sink, dest = self.parameterAsSink(parameters, "OUTPUT", context, fields, src.wkbType(), src.sourceCrs())
        tr = QgsCoordinateTransform(src.sourceCrs(), dsm.crs(), context.transformContext())
        total = max(1, src.featureCount()); done = given = 0
        for i, f in enumerate(src.getFeatures()):
            if feedback.isCanceled():
                break
            g = QgsGeometry(f.geometry()); g.transform(tr)
            ground = height = None
            grid = _cells(dsm, g.boundingBox()) if not g.isEmpty() else None
            if grid is not None:
                tgrid = _cells(dtm, g.boundingBox().buffered(max(dtm.rasterUnitsPerPixelX(), dtm.rasterUnitsPerPixelY())))
                x0, dx, y0, dy, nc, nr, vals = grid
                s, t = [], []
                for r in range(nr):
                    for c in range(nc):
                        x, y = x0 + c * dx, y0 - r * dy
                        if g.contains(QgsGeometry.fromPointXY(QgsPointXY(x, y))):
                            s.append(vals[r][c]); t.append(_at(tgrid, x, y) if tgrid else None)
                ground, height = block_height(s, t, min_height=minh)
            out = QgsFeature(fields); out.setGeometry(f.geometry())
            attrs = list(f.attributes()) + [None] * (fields.count() - len(f.attributes()))
            out.setAttributes(attrs)
            if height is not None:
                given += 1
                out["lod1_ground"], out["lod1_height"], out["lod1_roof"] = round(ground, 2), round(height, 2), round(ground + height, 2)
            sink.addFeature(out, QgsFeatureSink.FastInsert)
            done += 1; feedback.setProgress(100.0 * (i + 1) / total)
        feedback.pushInfo(f"Heights given to {given} of {done} outlines.")
        return {"OUTPUT": dest}
