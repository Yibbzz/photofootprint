"""The skyline check processing tool in QGIS."""

import pytest

pytest.importorskip("qgis.core")

from test_qgis_lookup import scene  # noqa: E402,F401  (fixture re-export)


def test_skyline_check_algorithm_runs_and_reports(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, _ = scene
    out = str(tmp_path / "sky.gpkg")
    res = processing.run("photofootprint:skylinecheck", {"PHOTOS": layer, "DEM": dem, "APPLY": True,
                                                         "OUTPUT": out})
    rows = list(QgsVectorLayer(out, "s", "ogr").getFeatures())
    assert len(rows) == layer.featureCount()                 # every photo is copied, answered or not
    assert all(r["sky_note"] for r in rows)                  # and says why it has no answer
    assert res["APPLIED"] <= res["TRUSTED"] <= res["ANSWERED"] <= len(rows)
    by_id = {r["photo_id"]: r for r in rows}
    c = by_id[feats["c.jpg"]["photo_id"]]
    assert c["sky_note"] == "no heading"
    for r in rows:                                           # nothing applied without a trusted result
        if r["sky_trusted"] != 1:
            assert r["heading_source"] != "skyline"
