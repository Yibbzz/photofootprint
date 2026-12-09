"""M5 in QGIS: the probable footprints processing tool."""

import pytest

pytest.importorskip("qgis.core")

from test_qgis_lookup import scene  # noqa: E402,F401  (fixture re-export)


def test_probable_footprints_algorithm(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, (x, y) = scene
    out = str(tmp_path / "prob.gpkg")
    res = processing.run("photofootprint:probablefootprints", {
        "PHOTOS": layer, "DEM": dem, "MAX_RANGE": 150, "SAMPLES": 20, "OUTPUT": out})
    assert res["DONE"] == 2 and res["SKIPPED"] == 1          # c.jpg has no heading
    rows = list(QgsVectorLayer(out, "p", "ogr").getFeatures())
    a = {r["probability"]: r for r in rows if r["photo_id"] == feats["a.jpg"]["photo_id"]}
    assert set(a) <= {0.9, 0.5, 0.1} and 0.1 in a and 0.5 in a
    # nested: the more certain the level, the smaller the area, and inside the less certain one
    assert a[0.1]["area_m2"] >= a[0.5]["area_m2"] >= a.get(0.9, a[0.5])["area_m2"]
    assert a[0.1].geometry().buffer(0.01, 2).contains(a[0.5].geometry())
    assert a[0.1]["p_gross"] == pytest.approx(0.10) and a[0.1]["heading_source"] == "exif"


def test_probable_footprints_are_reproducible(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, _ = scene
    areas = []
    for k in range(2):
        out = str(tmp_path / f"p{k}.gpkg")
        processing.run("photofootprint:probablefootprints",
                       {"PHOTOS": layer, "DEM": dem, "MAX_RANGE": 120, "SAMPLES": 15, "OUTPUT": out})
        areas.append(sorted((r["photo_id"], r["probability"], r["area_m2"])
                            for r in QgsVectorLayer(out, "p", "ogr").getFeatures()))
    assert areas[0] == areas[1]


def test_panel_shows_probable_footprint_and_lookup_probability(scene):
    from qgis.core import QgsPointXY
    from test_qgis_lookup import _panel
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        layer.selectByIds([feats["a.jpg"].id()])
        pf = dock.show_probable()
        assert pf is not None and pf.area_at_least(0.5) > 0
        assert pf.area_at_least(0.1) >= pf.area_at_least(0.5)
        assert "sampled poses" in dock.status.text()
        assert not dock.prob_bands[0.5].asGeometry().isEmpty()
        matches = dock.find_photos_at(QgsPointXY(x, y + 30))       # in front of a.jpg
        assert matches and 0 < matches[0].probability <= 1
        assert "likely" in dock.results.item(0).text()
        dock.clear_bands()
        assert dock.last_probable is None and dock.prob_bands[0.5].asGeometry().isEmpty()
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()


def test_selecting_another_photo_clears_the_probable_footprint(scene):
    from test_qgis_lookup import _panel
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        layer.selectByIds([feats["a.jpg"].id()])
        assert dock.show_probable() is not None
        layer.selectByIds([feats["b.jpg"].id()])
        assert dock.last_probable is None and dock.prob_bands[0.1].asGeometry().isEmpty()
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()
