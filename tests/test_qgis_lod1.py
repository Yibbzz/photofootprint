import pytest

pytest.importorskip("qgis.core")


def _raster(path, value_fn, x0=1000.0, y0=2010.0, n=20):
    from osgeo import gdal, osr
    ds = gdal.GetDriverByName("GTiff").Create(str(path), n, n, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((x0, 1.0, 0, y0, 0, -1.0))
    s = osr.SpatialReference(); s.ImportFromEPSG(27700); ds.SetProjection(s.ExportToWkt())
    b = ds.GetRasterBand(1)
    import struct
    for r in range(n):
        b.WriteRaster(0, r, n, 1, struct.pack(f"{n}f", *[value_fn(x0 + c + 0.5, y0 - r - 0.5) for c in range(n)]))
    b.SetNoDataValue(-9999); ds = None


def test_building_heights(qgis_app, tmp_path):
    import processing
    from qgis.core import QgsFeature, QgsGeometry, QgsVectorLayer
    inside = lambda x, y: 1004 <= x <= 1012 and 1996 <= y <= 2004
    _raster(tmp_path / "dtm.tif", lambda x, y: 30.0)
    _raster(tmp_path / "dsm.tif", lambda x, y: 42.0 if inside(x, y) else 30.0)
    lyr = QgsVectorLayer("Polygon?crs=EPSG:27700&field=name:string", "b", "memory")
    f = QgsFeature(lyr.fields()); f.setGeometry(QgsGeometry.fromWkt("POLYGON((1004 1996,1012 1996,1012 2004,1004 2004,1004 1996))")); f["name"] = "house"
    g = QgsFeature(lyr.fields()); g.setGeometry(QgsGeometry.fromWkt("POLYGON((1014 1992,1018 1992,1018 1995,1014 1995,1014 1992))")); g["name"] = "yard"
    lyr.dataProvider().addFeatures([f, g])
    out = processing.run("photofootprint:buildingheights", {"INPUT": lyr, "DSM": str(tmp_path / "dsm.tif"), "DTM": str(tmp_path / "dtm.tif"),
                                                            "MIN_HEIGHT": 2.0, "OUTPUT": "memory:"})["OUTPUT"]
    rows = {r["name"]: r for r in out.getFeatures()}
    assert rows["house"]["lod1_ground"] == pytest.approx(30.0) and rows["house"]["lod1_height"] == pytest.approx(12.0)
    assert rows["house"]["lod1_roof"] == pytest.approx(42.0)
    assert rows["yard"]["lod1_height"] in (None,) or str(rows["yard"]["lod1_height"]) == "NULL"
