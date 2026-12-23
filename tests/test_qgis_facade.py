"""Walk fit to building outlines and depth-scale calibration, with a stand-in helper (the real one needs PyTorch)."""
import sys

import pytest

pytest.importorskip("qgis.core")

from builders import make_real_jpeg, standard_tiff  # noqa: E402

M_PER_DEG_LAT = 111_200.0

FIT_HELPER = r"""
import json, sys
req = json.load(sys.stdin)["lod2"]
assert req["footprints"] and req["depth_scale"] > 0, req.keys()
out = []
for i, p in enumerate(req["photos"]):
    print(f"photo {i + 1}/{len(req['photos'])}", file=sys.stderr, flush=True)
    if i == 0:
        out.append(dict(id=p["id"], verdict="confident", reason="agrees with window 2", x=p["x"] + 2.0, y=p["y"] - 1.0,
                        heading=(p["heading"] + 4.0) % 360, turn_deg=4.0, moved_m=2.24, axis_deg=90.0, axis_ratio=0.04,
                        gap_m=0.12, certified=True, wall_share=0.41))
    else:
        out.append(dict(id=p["id"], verdict="unsure", reason="window 1: no neighbour agrees; recorded pose kept"))
print(json.dumps(dict(device="cpu", results=out, windows=1, n_rings=len(req["footprints"]))))
"""

SCALE_HELPER = r"""
import json, sys
ph = json.load(sys.stdin)["lod2_scale"]["photos"]
sc = [0.50, 0.52, 0.51, 0.49] if len(ph) == 4 else [0.5, 0.7, 0.5]
out = [dict(distance=p["distance"], scale=s) for p, s in zip(ph, sc)]
med = sorted(sc)[len(sc) // 2]
spread = max(abs(s / med - 1) for s in sc)
print(json.dumps(dict(depth_scale=med, spread=spread, ok=spread <= 0.10, shots=out)))
"""


@pytest.fixture(autouse=True)
def own_settings_key(monkeypatch):
    """Never read or write the user's real saved depth scales: a throwaway key, removed afterwards."""
    import uuid
    from photofootprint.auto import facade_algorithm as fa
    key = f"photofootprint/test_depth_scale_{uuid.uuid4().hex}/"
    monkeypatch.setattr(fa, "SCALE_KEY", key)
    yield key
    try:
        from qgis.core import QgsSettings
        QgsSettings().remove(key.rstrip("/"))
    except ImportError:
        pass


def _cmd(tmp_path, name, script):
    f = tmp_path / name
    f.write_text(script)
    return f'"{sys.executable}" "{f}"' if sys.platform == "win32" else f"{sys.executable} {f}"


@pytest.fixture
def walk(qgis_app, tmp_path):
    """Four photos 10 m apart walking north, looking east at a long building 15 m east of the walk."""
    import processing
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer
    lat, lon = 51.5007, -0.1246
    d = tmp_path / "photos"
    d.mkdir()
    for i in range(4):
        make_real_jpeg(str(d / f"p{i}.jpg"), 400, 300, standard_tiff(lat=lat + 10 * i / M_PER_DEG_LAT, lon=lon,
                                                                     heading=90))
    gpkg = str(tmp_path / "photos.gpkg")
    processing.run("photofootprint:importphotos", {"FOLDER": str(d), "CRS": "EPSG:27700", "OUTPUT": gpkg})
    layer = QgsVectorLayer(gpkg, "photos", "ogr")
    x0 = min(f["x"] for f in layer.getFeatures())
    y0 = min(f["y"] for f in layer.getFeatures())
    b = QgsVectorLayer("Polygon?crs=EPSG:27700", "buildings", "memory")
    f = QgsFeature()
    f.setGeometry(QgsGeometry.fromPolygonXY([[QgsPointXY(x0 + 15, y0 - 20), QgsPointXY(x0 + 30, y0 - 20),
                                              QgsPointXY(x0 + 30, y0 + 60), QgsPointXY(x0 + 15, y0 + 60)]]))
    b.dataProvider().addFeatures([f])
    QgsProject.instance().addMapLayers([layer, b])
    yield layer, b
    QgsProject.instance().removeAllMapLayers()


def test_fit_needs_a_depth_scale(walk, tmp_path):
    import processing
    layer, b = walk
    with pytest.raises(Exception, match="No saved depth scale"):
        processing.run("photofootprint:fittobuildings", {"PHOTOS": layer, "BUILDINGS": b, "SCALE": 0,
                                                         "COMMAND": _cmd(tmp_path, "h.py", FIT_HELPER),
                                                         "OUTPUT": str(tmp_path / "o.gpkg")})


def test_fit_applies_confident_and_draws_the_weak_direction(walk, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, b = walk
    before = {f.id(): f for f in layer.getFeatures()}
    out, marks = str(tmp_path / "fit.gpkg"), str(tmp_path / "marks.gpkg")
    res = processing.run("photofootprint:fittobuildings", {
        "PHOTOS": layer, "BUILDINGS": b, "SCALE": 0.53, "COMMAND": _cmd(tmp_path, "h.py", FIT_HELPER), "APPLY": True,
        "OUTPUT": out, "MARKS": marks})
    assert res["CONFIDENT"] == 1 and res["UNSURE"] == 3 and res["APPLIED"] == 1
    rows = list(QgsVectorLayer(out, "o", "ogr").getFeatures())
    conf = [r for r in rows if r["auto_verdict"] == "confident"]
    assert len(conf) == 1
    c = conf[0]
    src = min(before.values(), key=lambda f: str(f["datetime"]) + str(f.id()))      # first in walk order
    assert c["heading_source"] == "auto_facade" and c["position_source"] == "auto_facade"
    assert c.geometry().asPoint().x() == pytest.approx(src.geometry().asPoint().x() + 2.0, abs=0.01)
    assert c.geometry().asPoint().y() == pytest.approx(src.geometry().asPoint().y() - 1.0, abs=0.01)
    from qgis.core import QgsProject
    from photofootprint.geo import true_north_offset
    off = true_north_offset(src.geometry().asPoint(), layer.crs(), layer.crs(), QgsProject.instance().transformContext())
    assert abs(off) > 1.0                                    # grid east is not true east here (BNG convergence)
    assert c["weak_axis_deg"] == pytest.approx((90.0 - off) % 180, abs=0.1)     # helper's grid bearing, as true
    assert c["heading"] == pytest.approx((src["heading"] + 4.0) % 360, abs=0.01)
    assert c["weak_axis_ratio"] == pytest.approx(0.04)
    assert c["auto_certified"] == "yes" and c["auto_gap_m"] == pytest.approx(0.12) and c["auto_wall_share"] == pytest.approx(0.41)
    for r in rows:
        if r["auto_verdict"] == "unsure":
            assert r["heading_source"] != "auto_facade"
    m = {f["arm"]: f.geometry().length() for f in QgsVectorLayer(marks, "m", "ogr").getFeatures()}
    assert m["weak"] == pytest.approx(8.0, abs=0.05) and m["strong"] == pytest.approx(2.0, abs=0.05)


def test_calibration_saves_an_accepted_scale_and_rejects_a_spread_one(walk, tmp_path):
    import processing
    from qgis.core import QgsField, QgsSettings, QgsVectorLayer
    from qgis.PyQt.QtCore import QVariant
    from photofootprint.auto import facade_algorithm as fa
    layer, b = walk
    layer.startEditing()
    layer.addAttribute(QgsField("dist_m", QVariant.Double))
    layer.updateFields()
    k = layer.fields().indexOf("dist_m")
    for i, f in enumerate(layer.getFeatures()):
        layer.changeAttributeValue(f.id(), k, [5.0, 5.0, 10.0, 15.0][i])
    assert layer.commitChanges()
    res = processing.run("photofootprint:calibratedepthscale", {
        "PHOTOS": layer, "DISTANCE": "dist_m", "COMMAND": _cmd(tmp_path, "s.py", SCALE_HELPER), "SAVE": True})
    assert res["OK"] and res["DEPTH_SCALE"] == pytest.approx(0.51)
    assert fa.saved_scale(res["CAMERA"]) == pytest.approx(0.51)
    out = str(tmp_path / "fit.gpkg")                         # the walk fit now runs with scale 0 (saved)
    r2 = processing.run("photofootprint:fittobuildings", {
        "PHOTOS": layer, "BUILDINGS": b, "SCALE": 0, "COMMAND": _cmd(tmp_path, "h.py", FIT_HELPER), "OUTPUT": out})
    assert r2["CONFIDENT"] == 1 and r2["APPLIED"] == 0       # report only by default
    QgsSettings().remove(fa.SCALE_KEY + res["CAMERA"])
    layer.startEditing()
    layer.deleteFeature(next(layer.getFeatures()).id())
    assert layer.commitChanges()
    bad = processing.run("photofootprint:calibratedepthscale", {
        "PHOTOS": layer, "DISTANCE": "dist_m", "COMMAND": _cmd(tmp_path, "s.py", SCALE_HELPER), "SAVE": True})
    assert not bad["OK"] and fa.saved_scale(bad["CAMERA"]) is None


def test_mark_lengths():
    from photofootprint.auto.facade_algorithm import mark_half_lengths
    assert mark_half_lengths(1.0) == (1.0, 1.0)
    assert mark_half_lengths(0.25) == (2.0, 1.0)
    assert mark_half_lengths(0.0) == (4.0, 1.0)
