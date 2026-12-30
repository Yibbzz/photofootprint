"""Names that differ between QGIS 3.34 (Qt5) and newer QGIS / QGIS 4 (Qt6)."""

from qgis.core import (Qgis, QgsProcessing, QgsProcessingParameterFile,
                       QgsProcessingParameterNumber)

NEW_API = Qgis.QGIS_VERSION_INT >= 33800

if NEW_API:
    from qgis.PyQt.QtCore import QMetaType
    STRING = QMetaType.Type.QString
    DOUBLE = QMetaType.Type.Double
    INT = QMetaType.Type.Int
else:
    from qgis.PyQt.QtCore import QVariant
    STRING = QVariant.String
    DOUBLE = QVariant.Double
    INT = QVariant.Int

FOLDER = getattr(getattr(Qgis, "ProcessingFileParameterBehavior", None), "Folder",
                 getattr(QgsProcessingParameterFile, "Folder", 1))
NUMBER_DOUBLE = getattr(getattr(Qgis, "ProcessingNumberParameterType", None), "Double",
                        getattr(QgsProcessingParameterNumber, "Double", 1))
NUMBER_INTEGER = getattr(getattr(Qgis, "ProcessingNumberParameterType", None), "Integer",
                         getattr(QgsProcessingParameterNumber, "Integer", 0))
SOURCE_POINT = getattr(getattr(Qgis, "ProcessingSourceType", None), "VectorPoint",
                       getattr(QgsProcessing, "TypeVectorPoint", 0))
SOURCE_POLYGON = getattr(getattr(Qgis, "ProcessingSourceType", None), "VectorPolygon",
                         getattr(QgsProcessing, "TypeVectorPolygon", 2))
WKB_POINT = Qgis.WkbType.Point
WKB_MULTIPOLYGON = Qgis.WkbType.MultiPolygon
GEOM_POLYGON = Qgis.GeometryType.Polygon


def symbol_property(name):
    """QgsSymbolLayer.Property<Name> (3.34) or QgsSymbolLayer.Property.<Name> (newer)."""
    from qgis.core import QgsSymbolLayer
    scoped = getattr(QgsSymbolLayer, "Property", None)
    if scoped is not None and hasattr(scoped, name):
        return getattr(scoped, name)
    return getattr(QgsSymbolLayer, "Property" + name)


# GUI enums: scoped in Qt6 / newer QGIS, flat in Qt5 / QGIS 3.34
from qgis.core import QgsFeatureSink, QgsMapLayerProxyModel  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402


def enum(cls, enum_name, name):
    """cls.EnumName.Name (Qt6 / newer QGIS) or cls.Name (Qt5)."""
    scoped = getattr(cls, enum_name, None)
    if scoped is not None and hasattr(scoped, name):
        return getattr(scoped, name)
    return getattr(cls, name)


def enum_qt(enum_name, name):
    return enum(Qt, enum_name, name)


_qt = enum_qt


def _layer_filter(name):
    """Qgis.LayerFilter.<name> (newer QGIS) or the QgsMapLayerProxyModel one (QGIS 3.34)."""
    if hasattr(getattr(Qgis, "LayerFilter", None), name):
        return getattr(Qgis.LayerFilter, name)
    return enum(QgsMapLayerProxyModel, "Filter", name)


LAYER_FILTER_POINT = _layer_filter("PointLayer")
LAYER_FILTER_RASTER = _layer_filter("RasterLayer")
FAST_INSERT = enum(QgsFeatureSink, "Flag", "FastInsert")


HORIZONTAL = _qt("Orientation", "Horizontal")
DASH_LINE = _qt("PenStyle", "DashLine")
DOCK_RIGHT = _qt("DockWidgetArea", "RightDockWidgetArea")
