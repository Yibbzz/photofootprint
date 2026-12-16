"""The reconstruction and Mapillary import tools in QGIS (network replaced by fakes)."""

import json
import math

import numpy as np
import pytest

pytest.importorskip("qgis.core")

from test_qgis_lookup import scene  # noqa: E402,F401  (fixture re-export)
from builders import make_jpeg  # noqa: E402
from photofootprint.camera.model import rotation  # noqa: E402
from photofootprint.importer import sfm  # noqa: E402


def _diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def _shot(e, n, u, h, p=0.0, r=0.0, R_world=np.eye(3), scale=1.0):
    R = sfm.C_PLUGIN_TO_SFM @ rotation(h, p, r).T @ R_world.T
    c = scale * R_world @ np.array([e, n, u])
    return R, c


def test_opensfm_directions_are_applied(scene, tmp_path):
    import processing
    from qgis.core import QgsVectorLayer
    layer, dem, feats, (x, y) = scene
    lat, lon = 51.5007, -0.1246                     # photo a (see the scene fixture)
    shots = {}
    for name, (e, n, h) in {"a.jpg": (1.0, 0.0, 30.0), "b.jpg": (0.0, -60.0, 200.0)}.items():
        R, c = _shot(e, n, 1.6, h, p=-2.0)
        shots[name] = {"rotation": list(sfm.rotvec(R)), "translation": list(-R @ c), "camera": "c"}
    rec = [{"cameras": {"c": {"projection_type": "perspective", "width": 400, "height": 300, "focal": 1.0}},
            "shots": shots, "reference_lla": {"latitude": lat, "longitude": lon, "altitude": 0.0}}]
    model = tmp_path / "reconstruction.json"
    model.write_text(json.dumps(rec))
    out = str(tmp_path / "sfm.gpkg")
    res = processing.run("photofootprint:applysfmposes", {"PHOTOS": layer, "MODEL": str(model), "MOVE": True,
                                                         "OUTPUT": out})
    assert res["MATCHED"] == 2 and res["UNMATCHED"] == 1
    rows = {r["path"].split("/")[-1]: r for r in QgsVectorLayer(out, "s", "ogr").getFeatures()}
    a, b, c = rows["a.jpg"], rows["b.jpg"], rows["c.jpg"]
    assert a["heading_source"] == "sfm" and _diff(a["heading"], 30.0) < 0.05 and a["heading_exif"] == 0
    assert _diff(b["heading"], 200.0) < 0.05 and abs(b["pitch"] + 2.0) < 0.05
    assert a["hfov"] == pytest.approx(math.degrees(2 * math.atan(0.5)), abs=0.01)
    assert abs(a["x"] - (x + 1.0)) < 0.2 and abs(a["y"] - y) < 0.2      # moved 1 m east
    assert a.geometry().asPoint().x() == pytest.approx(a["x"])
    assert "moved 1.0 m" in a["sfm_note"]
    assert c["sfm_note"] == "not in the reconstruction" and c["heading_source"] != "sfm"


def test_colmap_model_is_placed_from_the_layer_gps(scene, tmp_path):
    import processing
    from qgis.core import QgsPointXY, QgsVectorLayer
    from photofootprint.geo import true_north_offset
    layer, dem, feats, (x, y) = scene
    offset = true_north_offset(QgsPointXY(x, y), layer.crs(), layer.crs(), layer.transformContext())
    true_h = {"a.jpg": 10.0, "b.jpg": 95.0, "c.jpg": 250.0}
    Rw = sfm.rodrigues([0.4, -0.9, 1.3])
    lines = []
    for i, (name, f) in enumerate(feats.items()):
        R, c = _shot(f["x"] - x, f["y"] - y, 1.6, true_h[name] + offset, R_world=Rw, scale=0.25)
        t = -R @ c
        w = math.sqrt(1 + np.trace(R)) / 2
        q = (w, (R[2, 1] - R[1, 2]) / (4 * w), (R[0, 2] - R[2, 0]) / (4 * w), (R[1, 0] - R[0, 1]) / (4 * w))
        lines += [f"{i + 1} {' '.join(map(str, q))} {t[0]} {t[1]} {t[2]} 1 {name}", ""]
    (tmp_path / "cameras.txt").write_text("1 PINHOLE 400 300 300 300 200 150\n")
    (tmp_path / "images.txt").write_text("\n".join(lines) + "\n")
    out = str(tmp_path / "colmap.gpkg")
    res = processing.run("photofootprint:applysfmposes", {"PHOTOS": layer, "MODEL": str(tmp_path / "images.txt"),
                                                         "MOVE": False, "OUTPUT": out})
    assert res["MATCHED"] == 3
    rows = {r["path"].split("/")[-1]: r for r in QgsVectorLayer(out, "s", "ogr").getFeatures()}
    for name, h in true_h.items():
        assert _diff(rows[name]["heading"], h) < 0.1, name
        assert rows[name]["position_source"] != "sfm"          # not moved
    assert rows["c.jpg"]["status"] == "ok"                     # had no compass heading, now has one


def test_bad_model_is_reported(scene, tmp_path):
    import processing
    from qgis.core import QgsProcessingException
    layer, *_ = scene
    p = tmp_path / "reconstruction.json"
    p.write_text("[]")
    with pytest.raises(QgsProcessingException):
        processing.run("photofootprint:applysfmposes", {"PHOTOS": layer, "MODEL": str(p),
                                                         "OUTPUT": "TEMPORARY_OUTPUT"})


def test_mapillary_import_with_fake_network(qgis_app, tmp_path, monkeypatch):
    import processing
    from qgis.core import QgsVectorLayer
    import photofootprint.importer.mapillary_algorithm as alg
    src = tmp_path / "thumb.jpg"
    make_jpeg(str(src), 2048, 1536)
    R = sfm.C_PLUGIN_TO_SFM @ rotation(80.0, 0.0, 0.0).T
    images = [{"id": "11", "captured_at": 1600000000000, "computed_geometry": {"coordinates": [-0.1246, 51.5007]},
               "computed_rotation": list(sfm.rotvec(R)), "camera_type": "perspective",
               "camera_parameters": [0.9, 0, 0], "width": 4000, "height": 3000, "thumb_2048_url": "u11"},
              {"id": "12", "captured_at": 1600000002000, "geometry": {"coordinates": [-0.1245, 51.5007]},
               "compass_angle": 120.0, "width": 4000, "height": 3000, "thumb_2048_url": "u12"}]
    seen = {}
    monkeypatch.setattr(alg, "_token", lambda authcfg: "MLY|fake")
    monkeypatch.setattr(alg, "_get_json", lambda url, token: seen.setdefault("token", token) and {"data": images})
    monkeypatch.setattr(alg, "_get_bytes", lambda url: src.read_bytes())
    out = str(tmp_path / "mly.gpkg")
    res = processing.run("photofootprint:importmapillary", {
        "EXTENT": "-0.125,-0.124,51.500,51.501 [EPSG:4326]", "AUTH": "abc1234", "FOLDER": str(tmp_path / "imgs"),
        "CRS": "EPSG:27700", "OUTPUT": out})
    assert res["IMPORTED"] == 2 and seen["token"] == "MLY|fake"
    rows = {r["photo_id"]: r for r in QgsVectorLayer(out, "m", "ogr").getFeatures()}
    a, b = rows["mly_11"], rows["mly_12"]
    assert a["heading_source"] == "sfm" and _diff(a["heading"], 80.0) < 0.01 and a["position_source"] == "sfm"
    assert a["width"] == 2048 and a["hfov"] == pytest.approx(math.degrees(2 * math.atan(2000 / 3600)), abs=0.01)
    assert b["heading_source"] == "exif" and b["heading"] == 120.0
    assert "CC BY-SA" in a["notes"] and "MLY" not in a["notes"]
    assert (tmp_path / "imgs" / "mly_11.jpg").exists()


def _model_text(feats, x, y, true_h, offset, shift=(0.0, 0.0)):
    """COLMAP text of the scene's photos in an arbitrary frame; positions moved by `shift` (metres) first."""
    Rw = sfm.rodrigues([0.4, -0.9, 1.3])
    lines = []
    for i, (name, f) in enumerate(feats.items()):
        R, c = _shot(f["x"] - x + shift[0], f["y"] - y + shift[1], 1.6, true_h[name] + offset, R_world=Rw, scale=0.25)
        t = -R @ c
        w = math.sqrt(1 + np.trace(R)) / 2
        q = (w, (R[2, 1] - R[1, 2]) / (4 * w), (R[0, 2] - R[2, 0]) / (4 * w), (R[1, 0] - R[0, 1]) / (4 * w))
        lines += [f"{i + 1} {' '.join(map(str, q))} {t[0]} {t[1]} {t[2]} 1 {name}", ""]
    return "1 PINHOLE 400 300 300 300 200 150\n", "\n".join(lines) + "\n"


def test_model_is_placed_on_anchor_photos(scene, tmp_path):
    """With 3 corrected photos the model is placed on them, not on GPS, and they keep their own pose."""
    import processing
    from qgis.core import QgsPointXY, QgsVectorLayer
    from photofootprint.geo import true_north_offset
    layer, dem, feats, (x, y) = scene
    offset = true_north_offset(QgsPointXY(x, y), layer.crs(), layer.crs(), layer.transformContext())
    true_h = {"a.jpg": 10.0, "b.jpg": 95.0, "c.jpg": 250.0}
    cams, imgs = _model_text(feats, x, y, true_h, offset)
    (tmp_path / "cameras.txt").write_text(cams)
    (tmp_path / "images.txt").write_text(imgs)
    layer.startEditing()
    for name, f in feats.items():
        layer.changeAttributeValue(f.id(), layer.fields().indexOf("position_source"), "corrected")
    assert layer.commitChanges()
    out = str(tmp_path / "anch.gpkg")
    processing.run("photofootprint:applysfmposes", {"PHOTOS": layer, "MODEL": str(tmp_path / "images.txt"),
                                                   "MOVE": True, "ANCHORS": True, "OUTPUT": out})
    rows = {r["path"].split("/")[-1]: r for r in QgsVectorLayer(out, "s", "ogr").getFeatures()}
    assert all(r["sfm_note"] == "anchor: kept its corrected pose" for r in rows.values())
    out2 = str(tmp_path / "noanch.gpkg")
    processing.run("photofootprint:applysfmposes", {"PHOTOS": layer, "MODEL": str(tmp_path / "images.txt"),
                                                    "MOVE": False, "ANCHORS": False, "OUTPUT": out2})
    rows = {r["path"].split("/")[-1]: r for r in QgsVectorLayer(out2, "s", "ogr").getFeatures()}
    for name, h in true_h.items():
        assert _diff(rows[name]["heading"], h) < 0.1, name


SFM_HELPER = r"""
import json, sys
req = json.load(sys.stdin)
assert len(req["sfm"]["photos"]) == 3 and req["sfm"]["colmap"] == "my-colmap", req
print("finding features in 3 photos", file=sys.stderr, flush=True)
d = json.load(open(sys.argv[1]))
print(json.dumps(dict(cameras_txt=d["c"], images_txt=d["i"], registered=3, photos=3, models=[3])))
"""


def test_correct_photo_set_runs_the_helper(scene, tmp_path):
    import processing
    from qgis.core import QgsPointXY, QgsVectorLayer
    from photofootprint.geo import true_north_offset
    layer, dem, feats, (x, y) = scene
    offset = true_north_offset(QgsPointXY(x, y), layer.crs(), layer.crs(), layer.transformContext())
    true_h = {"a.jpg": 10.0, "b.jpg": 95.0, "c.jpg": 250.0}
    cams, imgs = _model_text(feats, x, y, true_h, offset)
    (tmp_path / "model.json").write_text(json.dumps(dict(c=cams, i=imgs)))
    f = tmp_path / "sfm_helper.py"
    f.write_text(SFM_HELPER)
    import sys
    cmd = (f'"{sys.executable}" "{f}" "{tmp_path / "model.json"}"' if sys.platform == "win32"
           else f"{sys.executable} {f} {tmp_path / 'model.json'}")
    out = str(tmp_path / "set.gpkg")
    res = processing.run("photofootprint:correctphotoset", {"PHOTOS": layer, "COMMAND": cmd, "COLMAP": "my-colmap",
                                                           "MOVE": False, "ANCHORS": True, "OUTPUT": out})
    assert res["MATCHED"] == 3
    rows = {r["path"].split("/")[-1]: r for r in QgsVectorLayer(out, "s", "ogr").getFeatures()}
    for name, h in true_h.items():
        assert _diff(rows[name]["heading"], h) < 0.1 and rows[name]["heading_source"] == "sfm", name
