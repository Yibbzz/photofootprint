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


def _fake_check(trusted_for):
    """A stand-in for skyline.check: a trusted +10 deg / +1 deg result for photos of width 400 whose pose
    is at y == trusted_for (photo a; b is 60 m south), no answer for the others."""
    from photofootprint.camera.skyline import SkylineResult

    def fake(win, camera, pose, img, *a, **k):
        if abs(pose.y - trusted_for) < 0.5:
            return SkylineResult(10.0, 1.0, 80, 90, 0.1, 0.0, 1.0, converged=True)
        return None
    return fake


def test_trusted_correction_is_applied_and_carried_to_nearby_photos(scene, tmp_path, monkeypatch):
    import processing
    from qgis.core import QgsVectorLayer
    import photofootprint.camera.skyline_algorithm as alg
    layer, dem, feats, (x, y) = scene
    monkeypatch.setattr(alg, "check", _fake_check(y))
    out = str(tmp_path / "sky2.gpkg")
    res = processing.run("photofootprint:skylinecheck", {"PHOTOS": layer, "DEM": dem, "APPLY": True,
                                                         "PROPAGATE": True, "OUTPUT": out})
    assert res["APPLIED"] == 1 and res["INFERRED"] == 1
    rows = {r["photo_id"]: r for r in QgsVectorLayer(out, "s", "ogr").getFeatures()}
    a, b = rows[feats["a.jpg"]["photo_id"]], rows[feats["b.jpg"]["photo_id"]]
    assert a["heading_source"] == "skyline" and abs(a["heading"] - 10.0) < 1e-6 and a["heading_exif"] == 0
    assert b["heading_source"] == "inferred" and abs(b["heading"] - 10.0) < 1e-6   # same phone, same minute
    assert "inferred" in b["sky_note"]


def test_no_propagation_unless_asked(scene, tmp_path, monkeypatch):
    import processing
    import photofootprint.camera.skyline_algorithm as alg
    layer, dem, feats, (x, y) = scene
    monkeypatch.setattr(alg, "check", _fake_check(y))
    res = processing.run("photofootprint:skylinecheck", {"PHOTOS": layer, "DEM": dem, "APPLY": True,
                                                         "PROPAGATE": False, "OUTPUT": str(tmp_path / "s3.gpkg")})
    assert res["APPLIED"] == 1 and res["INFERRED"] == 0


def test_panel_skyline_check_draws_lines_and_moves_sliders_only_when_trusted(scene, monkeypatch):
    from test_qgis_lookup import _panel
    import photofootprint.ui.footprint_dock as fd
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        monkeypatch.setattr(fd, "skyline_check", _fake_check(y))
        layer.selectByIds([feats["a.jpg"].id()])
        h0 = dock.heading.value()
        r = dock.check_skyline()
        assert r is not None and r.trusted
        assert {"skyline_now", "skyline_fit"} <= set(dock.image.lines())
        assert abs((dock.heading.value() - h0 - 10.0 + 180) % 360 - 180) < 0.1
        dock.save()
        f = layer.getFeature(feats["a.jpg"].id())
        assert f["heading_source"] == "skyline" and f["heading_sd"] == 2.0
        # photo b: no answer, the sliders stay, only the predicted line is drawn
        layer.selectByIds([feats["b.jpg"].id()])
        hb = dock.heading.value()
        assert dock.check_skyline() is None and dock.heading.value() == hb
        assert "skyline_fit" not in dock.image.lines()
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()
