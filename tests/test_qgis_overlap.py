"""Footprint overlap: shared ground between pairs of footprints."""

import pytest

pytest.importorskip("qgis.core")


def _square(x0, y0, size):
    from qgis.core import QgsGeometry
    return QgsGeometry.fromWkt(f"POLYGON(({x0} {y0},{x0+size} {y0},{x0+size} {y0+size},{x0} {y0+size},{x0} {y0}))")


def test_overlaps_pairs_once_with_areas(qgis_app):
    from photofootprint.footprint.overlap import overlaps
    items = [("a", _square(0, 0, 10)), ("b", _square(5, 0, 10)), ("c", _square(100, 0, 10)),
             ("d", _square(9.5, 9.5, 10))]
    got = {(a, b): (round(area, 2), round(pa, 1), round(pb, 1)) for a, b, _, area, pa, pb in overlaps(items, 0.0)}
    assert got[("a", "b")] == (50.0, 50.0, 50.0)
    assert got[("a", "d")] == (0.25, 0.2, 0.2) and ("b", "d") in got
    assert not any("c" in k for k in got)
    assert ("a", "d") not in {(a, b) for a, b, *_ in overlaps(items, 1.0)}   # below minimum area


def test_overlap_algorithm(qgis_app, tmp_path):
    import processing
    from qgis.core import QgsFeature, QgsField, QgsVectorLayer
    from qgis.PyQt.QtCore import QVariant
    lay = QgsVectorLayer("Polygon?crs=EPSG:27700", "fp", "memory")
    lay.dataProvider().addAttributes([QgsField("photo_id", QVariant.String)])
    lay.updateFields()
    for pid, g in (("p1", _square(0, 0, 20)), ("p2", _square(10, 10, 20)), ("p3", _square(500, 0, 5))):
        f = QgsFeature(lay.fields())
        f.setGeometry(g)
        f["photo_id"] = pid
        lay.dataProvider().addFeature(f)
    out = str(tmp_path / "ov.gpkg")
    res = processing.run("photofootprint:footprintoverlap", {"FOOTPRINTS": lay, "MIN_AREA": 10, "OUTPUT": out})
    assert res["PAIRS"] == 1
    (row,) = list(QgsVectorLayer(out, "o", "ogr").getFeatures())
    assert (row["photo_a"], row["photo_b"]) == ("p1", "p2")
    assert row["area_m2"] == pytest.approx(100.0) and row["pct_of_a"] == pytest.approx(25.0)
