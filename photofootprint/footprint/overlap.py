"""Processing algorithm: where two photos show the same ground.

Input is a footprint layer (from "Generate footprints"). For every pair of footprints that overlap
by at least a minimum area, writes the shared ground as a polygon with both photo ids and how much
of each footprint it is. Useful to pick photos that show a place from two sides, or to find photos
to use as references for each other.
"""

from qgis.core import (
    QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsProcessingAlgorithm, QgsProcessingException,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource,
    QgsProcessingParameterNumber, QgsSpatialIndex,
)

from .. import compat

OVERLAP_FIELDS = [
    ("photo_a", compat.STRING), ("photo_b", compat.STRING), ("area_m2", compat.DOUBLE),
    ("pct_of_a", compat.DOUBLE), ("pct_of_b", compat.DOUBLE),
]


def overlaps(items, min_area):
    """items: list of (photo_id, QgsGeometry). Yields (id_a, id_b, geometry, area, pct_a, pct_b),
    each pair once, a before b in input order."""
    index = QgsSpatialIndex()
    for i, (_, g) in enumerate(items):
        f = QgsFeature(i)
        f.setGeometry(g)
        index.addFeature(f)
    areas = [g.area() for _, g in items]
    for i, (pid, g) in enumerate(items):
        if g.isEmpty():
            continue
        for j in sorted(index.intersects(g.boundingBox())):
            if j <= i or items[j][1].isEmpty():
                continue
            shared = g.intersection(items[j][1])
            if shared.isEmpty():
                continue
            a = shared.area()
            if a < min_area:
                continue
            yield (pid, items[j][0], shared, a,
                   100.0 * a / areas[i] if areas[i] else 0.0,
                   100.0 * a / areas[j] if areas[j] else 0.0)


class FootprintOverlapAlgorithm(QgsProcessingAlgorithm):
    FOOTPRINTS, MIN_AREA, OUTPUT = "FOOTPRINTS", "MIN_AREA", "OUTPUT"

    def name(self):
        return "footprintoverlap"

    def displayName(self):
        return "Footprint overlap"

    def shortHelpString(self):
        return ("For every pair of photos whose footprints overlap, the ground both photos show, with "
                "its area and how much of each photo's footprint it is.\n\nUse the visible footprints "
                "from Generate footprints. Pairs sharing less than the minimum area are left out.")

    def createInstance(self):
        return FootprintOverlapAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.FOOTPRINTS, "Footprint layer", [compat.SOURCE_POLYGON]))
        self.addParameter(QgsProcessingParameterNumber(
            self.MIN_AREA, "Minimum shared area (m²)", type=compat.NUMBER_DOUBLE,
            defaultValue=10.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUTPUT, "Overlaps", type=compat.SOURCE_POLYGON))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.FOOTPRINTS, context)
        min_area = self.parameterAsDouble(parameters, self.MIN_AREA, context)
        if source is None:
            raise QgsProcessingException("A footprint layer is required.")
        crs = source.sourceCrs()
        if crs.isGeographic():
            raise QgsProcessingException("The footprint layer must be in a projected CRS in metres.")
        names = source.fields().names()
        items = []
        for f in source.getFeatures():
            pid = f["photo_id"] if "photo_id" in names else str(f.id())
            items.append((str(pid), f.geometry()))
        fields = QgsFields()
        for name, typ in OVERLAP_FIELDS:
            fields.append(QgsField(name, typ))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields,
                                          compat.WKB_MULTIPOLYGON, crs)
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        n = 0
        for a, b, g, area, pa, pb in overlaps(items, min_area):
            if feedback.isCanceled():
                break
            g.convertToMultiType()
            out = QgsFeature(fields)
            out.setGeometry(g)
            out.setAttributes([a, b, round(area, 1), round(pa, 1), round(pb, 1)])
            sink.addFeature(out, QgsFeatureSink.FastInsert)
            n += 1
        feedback.pushInfo(f"{n} overlapping pair(s) from {len(items)} footprints.")
        return {self.OUTPUT: dest, "PAIRS": n}
