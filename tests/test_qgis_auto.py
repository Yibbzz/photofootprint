"""Auto-correct (mesh) in the panel, with a stand-in helper (the real one needs PyTorch and a mesh)."""
import json
import sys

import pytest

pytest.importorskip("qgis.core")

from test_auto import FAKE  # noqa: E402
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
    failed = ("import json, sys\nreq = json.load(sys.stdin)\nprint(json.dumps(dict(device='cpu', results=[dict("
              "id=req['photos'][0]['id'], verdict='failed', reason='too few matches with the reference')])))\n")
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
