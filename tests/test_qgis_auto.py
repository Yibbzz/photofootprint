"""Auto-correct (mesh) in the panel, with a stand-in helper (the real one needs PyTorch and a mesh)."""
import json
import sys

import pytest

pytest.importorskip("qgis.core")

from test_auto import FAKE, FAKE_SERVE  # noqa: E402
from test_qgis_lookup import _panel, scene  # noqa: E402,F401  (fixture re-export)


def _settings(dock, tmp_path, script=FAKE):
    f = tmp_path / "helper.py"
    f.write_text(script)
    cmd = f'"{sys.executable}" "{f}"' if sys.platform == "win32" else f"{sys.executable} {f}"
    dock._auto_values = lambda: (str(tmp_path / "mesh"), cmd, "0 0 0")   # never the user's QGIS settings


def test_auto_correct_applies_a_confident_result_and_saves_it(scene, tmp_path):
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        _settings(dock, tmp_path)
        layer.selectByIds([feats["a.jpg"].id()])
        h0 = dock.heading.value()
        mesh, cmd, req = dock.auto_request()
        p = req["photos"][0]
        assert p["heading_sd"] == pytest.approx(14.0) and p["camera"]["width"] == 400
        r = dock.auto_correct(sync=True)
        assert r["verdict"] == "confident"
        assert abs((dock.heading.value() - h0 - 3.0 + 180) % 360 - 180) < 0.05
        assert "Auto-corrected" in dock.status.text()
        dock.save()
        f = layer.getFeature(feats["a.jpg"].id())
        assert f["heading_source"] == "auto_mesh" and f["heading_sd"] == pytest.approx(0.6)
        assert f["position_source"] == "corrected"
        assert f.geometry().asPoint().x() == pytest.approx(x + 1.5, abs=0.01)
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()


def test_photo_without_heading_asks_for_a_search_all_round(scene, tmp_path):
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        _settings(dock, tmp_path)
        layer.selectByIds([feats["c.jpg"].id()])
        _, _, req = dock.auto_request()
        assert req["photos"][0]["heading"] is None and req["photos"][0]["heading_sd"] is None
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()


def test_failed_result_leaves_the_photo_unchanged(scene, tmp_path):
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    failed = FAKE_SERVE + ("serve(lambda req: dict(device='cpu', results=[dict(id=req['photos'][0]['id'], "
                           "verdict='failed', reason='too few matches with the reference')]))\n")
    try:
        _settings(dock, tmp_path, failed)
        layer.selectByIds([feats["a.jpg"].id()])
        h0 = dock.heading.value()
        dock.auto_correct(sync=True)
        assert dock.heading.value() == pytest.approx(h0) and dock.correction is None
        assert "no reliable pose" in dock.status.text()
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()


BATCH = """
import json, sys
req = json.load(sys.stdin)
out = []
for i, p in enumerate(req["photos"]):
    print(f"photo {i + 1}/{len(req['photos'])}: {p['id']}", file=sys.stderr, flush=True)
    if p["heading"] is None:
        out.append(dict(id=p["id"], verdict="failed", reason="too few matches with the reference"))
        continue
    v = "confident" if i == 0 else "unsure"
    out.append(dict(id=p["id"], verdict=v, reason="test", heading=p["heading"] + 4.0, pitch=1.0, roll=0.3,
                    x=p["x"] + 2.0, y=p["y"], moved_m=2.0, rms_deg=0.3, max_deg=0.8, heading_change=4.0,
                    position_sd=1.0, solved=["heading", "pitch", "roll", "x", "y"], n_matches=100,
                    n_inliers=80 if v == "confident" else 30, inlier_share=0.8 if v == "confident" else 0.3))
print(json.dumps(dict(device="cpu", results=out)))
"""


def test_batch_tool_applies_confident_keeps_unsure_and_failed(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, (x, y) = scene
    f = tmp_path / "batch_helper.py"
    f.write_text(BATCH)
    cmd = f'"{sys.executable}" "{f}"' if sys.platform == "win32" else f"{sys.executable} {f}"
    (tmp_path / "mesh").mkdir()
    out = str(tmp_path / "auto.gpkg")
    res = processing.run("photofootprint:autocorrectmesh", {
        "PHOTOS": layer, "DEM": dem, "MESH": str(tmp_path / "mesh"), "OFFSET": "0 0 0", "COMMAND": cmd,
        "APPLY": True, "UNSURE": False, "OUTPUT": out})
    assert res["CONFIDENT"] == 1 and res["UNSURE"] == 1 and res["FAILED"] == 1 and res["APPLIED"] == 1
    rows = {r["path"].replace("\\", "/").split("/")[-1]: r for r in QgsVectorLayer(out, "o", "ogr").getFeatures()}
    first = [r for r in rows.values() if r["auto_verdict"] == "confident"][0]
    name = [k for k, r in rows.items() if r["auto_verdict"] == "confident"][0]
    before = feats[name]
    assert first["heading_source"] == "auto_mesh" and first["heading_sd"] == pytest.approx(0.6)
    assert abs((first["heading"] - before["heading"] - 4.0 + 180) % 360 - 180) < 0.01
    assert first["heading_exif"] == pytest.approx(before["heading"])
    assert first.geometry().asPoint().x() == pytest.approx(before.geometry().asPoint().x() + 2.0, abs=0.01)
    unsure = [r for r in rows.values() if r["auto_verdict"] == "unsure"][0]
    assert unsure["heading_source"] != "auto_mesh"                       # not applied without the tick
    assert rows["c.jpg"]["auto_verdict"] == "failed" and rows["c.jpg"]["heading_source"] != "auto_mesh"


PHOTOS_HELPER = r"""
import json, sys
req = json.load(sys.stdin)
assert "mesh" not in req and req["references"], req
out = []
for i, p in enumerate(req["photos"]):
    print(f"photo {i + 1}/{len(req['photos'])}: {p['id']}", file=sys.stderr, flush=True)
    if p["heading"] is None:
        out.append(dict(id=p["id"], verdict="failed", reason="no earlier photo matched"))
        continue
    v = "confident" if i == 0 else "unsure"
    out.append(dict(id=p["id"], verdict=v, reason="test", heading=(p["heading"] + 3.0) % 360, pitch=1.5, roll=0.2,
                    heading_change=3.0, n_matches=1600, n_inliers=1500, inlier_share=0.94, reference_m=6.0))
print(json.dumps(dict(device="cpu", results=out, refs=len(req["references"]))))
"""


def test_correct_from_earlier_photos_uses_trusted_photos_as_references(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, (x, y) = scene
    f = tmp_path / "photos_helper.py"
    f.write_text(PHOTOS_HELPER)
    cmd = f'"{sys.executable}" "{f}"' if sys.platform == "win32" else f"{sys.executable} {f}"
    with pytest.raises(Exception, match="trusted heading"):
        processing.run("photofootprint:autocorrectphotos", {"PHOTOS": layer, "COMMAND": cmd, "APPLY": True,
                                                             "UNSURE": False, "OUTPUT": str(tmp_path / "none.gpkg")})
    ref = feats["a.jpg"]
    layer.startEditing()
    layer.changeAttributeValue(ref.id(), layer.fields().indexOf("heading_source"), "corrected_2")
    assert layer.commitChanges()
    out = str(tmp_path / "p2p.gpkg")
    res = processing.run("photofootprint:autocorrectphotos", {"PHOTOS": layer, "COMMAND": cmd, "APPLY": True,
                                                               "UNSURE": False, "OUTPUT": out})
    rows = {r["path"].replace("\\", "/").split("/")[-1]: r for r in QgsVectorLayer(out, "o", "ogr").getFeatures()}
    assert rows["a.jpg"]["auto_verdict"] == "skipped" and rows["a.jpg"]["heading_source"] == "corrected_2"
    conf = [k for k, r in rows.items() if r["auto_verdict"] == "confident"]
    assert res["CONFIDENT"] == 1 and res["APPLIED"] == 1 and len(conf) == 1
    c, before = rows[conf[0]], feats[conf[0]]
    assert c["heading_source"] == "auto_photos" and c["heading_sd"] == pytest.approx(1.5)
    assert abs((c["heading"] - before["heading"] - 3.0 + 180) % 360 - 180) < 0.01
    assert c["auto_reference_m"] == pytest.approx(6.0)
    assert c.geometry().asPoint().x() == pytest.approx(before.geometry().asPoint().x())     # position unchanged
    for k, r in rows.items():
        if r["auto_verdict"] in ("unsure", "failed"):
            assert r["heading_source"] != "auto_photos"


def test_next_to_check_skips_trusted_photos(scene):
    layer, dem, feats, (x, y) = scene
    names = sorted(feats)
    layer.startEditing()
    for n in names[:-1]:                                        # all but the last are trusted
        layer.changeAttributeValue(feats[n].id(), layer.fields().indexOf("heading_source"), "corrected_2")
    assert layer.commitChanges()
    dock, canvas = _panel(layer, dem, x, y)
    try:
        reason = dock.next_needing_attention()
        assert reason and layer.selectedFeatureIds() == [feats[names[-1]].id()]
        assert "1 photos need attention" in dock.status.text()
        layer.startEditing()
        layer.changeAttributeValue(feats[names[-1]].id(), layer.fields().indexOf("heading_source"), "auto_photos")
        assert layer.commitChanges()
        assert dock.next_needing_attention() is None and "No photo needs attention" in dock.status.text()
    finally:
        dock.cleanup()


POSITION_HELPER = r"""
import json, sys
req = json.load(sys.stdin)
assert req.get("dsm") and req["references"][0]["position_trusted"] is True, req
out = []
for p in req["photos"]:
    if p["heading"] is None:
        out.append(dict(id=p["id"], verdict="failed", reason="no heading"))
        continue
    out.append(dict(id=p["id"], verdict="confident", reason="test", heading=(p["heading"] + 2.0) % 360, pitch=0.5,
                    roll=0.1, heading_change=2.0, x=p["x"] + 3.0, y=p["y"], moved_m=3.0, position_sd=1.0,
                    solved=["heading", "pitch", "roll", "x", "y"], n_matches=1500, n_inliers=900))
print(json.dumps(dict(device="cpu", results=out)))
"""


def test_correct_from_earlier_photos_moves_photos_with_an_elevation_model(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, (x, y) = scene
    f = tmp_path / "pos_helper.py"
    f.write_text(POSITION_HELPER)
    cmd = f'"{sys.executable}" "{f}"' if sys.platform == "win32" else f"{sys.executable} {f}"
    ref = feats["a.jpg"]
    layer.startEditing()
    layer.changeAttributeValue(ref.id(), layer.fields().indexOf("heading_source"), "corrected_2")
    layer.changeAttributeValue(ref.id(), layer.fields().indexOf("position_source"), "corrected")
    assert layer.commitChanges()
    out = str(tmp_path / "pos.gpkg")
    res = processing.run("photofootprint:autocorrectphotos", {"PHOTOS": layer, "DEM": dem, "COMMAND": cmd,
                                                               "APPLY": True, "UNSURE": False, "OUTPUT": out})
    assert res["MOVED"] >= 1 and res["MOVED"] == res["APPLIED"]
    rows = {r["path"].replace("\\", "/").split("/")[-1]: r for r in QgsVectorLayer(out, "o", "ogr").getFeatures()}
    moved = [k for k, r in rows.items() if r["auto_verdict"] == "confident"]
    for k in moved:
        r, before = rows[k], feats[k]
        assert r["position_source"] == "corrected" and r["auto_moved_m"] == pytest.approx(3.0)
        dx = r.geometry().asPoint().x() - before.geometry().asPoint().x()
        dy = r.geometry().asPoint().y() - before.geometry().asPoint().y()
        assert (dx * dx + dy * dy) ** 0.5 == pytest.approx(3.0, abs=0.05)
        assert abs((r["heading"] - before["heading"] - 2.0 + 180) % 360 - 180) < 0.05


def test_correct_from_earlier_photos_can_use_slider_photos(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, (x, y) = scene
    f = tmp_path / "photos_helper.py"
    f.write_text(PHOTOS_HELPER)
    cmd = f'"{sys.executable}" "{f}"' if sys.platform == "win32" else f"{sys.executable} {f}"
    layer.startEditing()
    layer.changeAttributeValue(feats["a.jpg"].id(), layer.fields().indexOf("heading_source"), "manual")
    assert layer.commitChanges()
    with pytest.raises(Exception, match="trusted heading"):
        processing.run("photofootprint:autocorrectphotos", {"PHOTOS": layer, "COMMAND": cmd, "MANUAL": False,
                                                             "APPLY": True, "OUTPUT": str(tmp_path / "none.gpkg")})
    out = str(tmp_path / "manual.gpkg")
    res = processing.run("photofootprint:autocorrectphotos", {"PHOTOS": layer, "COMMAND": cmd, "MANUAL": True,
                                                               "APPLY": True, "UNSURE": False, "OUTPUT": out})
    rows = {r["path"].replace("\\", "/").split("/")[-1]: r for r in QgsVectorLayer(out, "o", "ogr").getFeatures()}
    assert rows["a.jpg"]["auto_verdict"] == "skipped" and rows["a.jpg"]["heading_source"] == "manual"
    conf = [r for r in rows.values() if r["auto_verdict"] == "confident"]
    assert res["APPLIED"] == 1 and conf[0]["heading_sd"] == pytest.approx(5.0)
