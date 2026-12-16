"""Reading OpenSfM and COLMAP poses, and placing an unreferenced model from GPS. No QGIS."""

import json
import math

import numpy as np
import pytest

from photofootprint.camera.model import rotation
from photofootprint.importer import sfm

REF = (51.5, -0.12, 20.0)


def _poses(n=8, rng=None, line=False):
    """A walk: positions (east, north, up) and (heading, pitch, roll) per photo."""
    rng = rng or np.random.default_rng(3)
    out = []
    for i in range(n):
        e, nn = (i * 6.0, 0.5 * i) if line else (i * 6.0, 25 * math.sin(i / 2.0))
        out.append(((e, nn, 1.6), (float(rng.uniform(0, 360)), float(rng.normal(0, 4)), float(rng.normal(0, 2)))))
    return out


def _sfm_R(h, p, r):
    """World -> SfM camera rotation for plugin angles (inverse of matrix_from_world_to_camera)."""
    return sfm.C_PLUGIN_TO_SFM @ rotation(h, p, r).T


def _angle_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def test_matrix_to_angles_inverts_rotation():
    for h, p, r in [(0, 0, 0), (123.4, -10, 5), (359, 40, -20), (90, -60, 30)]:
        hh, pp, rr = sfm.matrix_to_angles(rotation(h, p, r))
        assert _angle_diff(hh, h) < 1e-9 and abs(pp - p) < 1e-9 and abs(rr - r) < 1e-9


def test_rodrigues_round_trip():
    rng = np.random.default_rng(1)
    for _ in range(20):
        v = rng.normal(size=3)
        v *= rng.uniform(0.1, 3.1) / np.linalg.norm(v)
        assert np.allclose(sfm.rodrigues(sfm.rotvec(sfm.rodrigues(v))), sfm.rodrigues(v), atol=1e-9)


def test_enu_lla_round_trip():
    lat, lon, alt = sfm.enu_to_lla(1200.0, -800.0, 15.0, REF)
    assert np.allclose(sfm.lla_to_enu(lat, lon, alt, REF), [1200.0, -800.0, 15.0], atol=1e-6)
    assert lat < REF[0] and lon > REF[1]


def test_opensfm_georeferenced(tmp_path):
    poses = _poses()
    shots = {}
    for i, ((e, n, u), (h, p, r)) in enumerate(poses):
        R = _sfm_R(h, p, r)
        shots[f"IMG_{i}.jpg"] = {"rotation": list(sfm.rotvec(R)), "translation": list(-R @ np.array([e, n, u])),
                                 "camera": "c1"}
    rec = [{"cameras": {"c1": {"projection_type": "perspective", "width": 4000, "height": 3000, "focal": 0.8}},
            "shots": shots}]
    (tmp_path / "reconstruction.json").write_text(json.dumps(rec))
    (tmp_path / "reference_lla.json").write_text(json.dumps(
        {"latitude": REF[0], "longitude": REF[1], "altitude": REF[2]}))
    model = sfm.read_model(str(tmp_path))
    assert model.georeferenced and model.reference == REF and len(model.cameras) == len(poses)
    by = {c.name: c for c in model.cameras}
    for i, ((e, n, u), (h, p, r)) in enumerate(poses):
        c = by[f"IMG_{i}.jpg"]
        assert np.allclose([c.x, c.y, c.z], [e, n, u], atol=1e-6)
        hh, pp, rr = c.angles()
        assert _angle_diff(hh, h) < 1e-6 and abs(pp - p) < 1e-6 and abs(rr - r) < 1e-6
        assert c.hfov == pytest.approx(math.degrees(2 * math.atan(2000 / 3200)))


def _colmap(tmp_path, poses, scale=0.37, turn=(0.3, -1.1, 2.0), shift=(5.0, -2.0, 9.0)):
    """Write a COLMAP text model of the poses in an arbitrary frame: world_model = S (R_w world) + t."""
    Rw = sfm.rodrigues(turn)
    lines = []
    for i, ((e, n, u), (h, p, r)) in enumerate(poses):
        R = _sfm_R(h, p, r) @ Rw.T                    # model -> camera
        c = scale * Rw @ np.array([e, n, u]) + np.array(shift)
        t = -R @ c
        q = _quat(R)
        lines.append(f"{i + 1} {q[0]} {q[1]} {q[2]} {q[3]} {t[0]} {t[1]} {t[2]} 1 IMG_{i}.JPG")
        lines.append("1.0 2.0 -1" if i % 2 else "")
    (tmp_path / "cameras.txt").write_text("# Camera list\n1 SIMPLE_RADIAL 4000 3000 3200 2000 1500 0.01\n")
    (tmp_path / "images.txt").write_text("# Image list\n# two lines per image\n" + "\n".join(lines) + "\n")


def _quat(R):
    w = math.sqrt(max(0.0, 1 + np.trace(R))) / 2
    if w > 1e-6:
        return (w, (R[2, 1] - R[1, 2]) / (4 * w), (R[0, 2] - R[2, 0]) / (4 * w), (R[1, 0] - R[0, 1]) / (4 * w))
    raise AssertionError("pick another test rotation")


def test_colmap_model_is_placed_from_gps(tmp_path):
    rng = np.random.default_rng(5)
    poses = _poses(12, rng)
    _colmap(tmp_path, poses)
    model = sfm.read_model(str(tmp_path / "images.txt"))
    assert not model.georeferenced and len(model.cameras) == 12
    # GPS: true position plus 3 m noise, and one fix 40 m off
    gps = {}
    for i, ((e, n, u), _) in enumerate(poses):
        dx, dy = rng.normal(0, 3, 2)
        gps[f"img_{i}.jpg"] = (e + dx + (40 if i == 4 else 0), n + dy, u + 50.0)
    placed, fit = sfm.align(model, gps)
    assert "IMG_4.JPG" in fit.left_out and fit.used == 11
    assert fit.scale == pytest.approx(1 / 0.37, rel=0.1)   # 3 m GPS noise
    by = {c.name: c for c in placed}
    herr = [_angle_diff(by[f"IMG_{i}.JPG"].angles()[0], h) for i, (_, (h, p, r)) in enumerate(poses)]
    perr = [abs(by[f"IMG_{i}.JPG"].angles()[1] - p) for i, (_, (h, p, r)) in enumerate(poses)]
    poserr = [math.hypot(by[f"IMG_{i}.JPG"].x - e, by[f"IMG_{i}.JPG"].y - n) for i, ((e, n, u), _) in enumerate(poses)]
    assert max(herr) < 3 * fit.heading_sd + 0.5  # the turn is fitted to noisy GPS; its sd says how well
    assert max(perr) < 4.0                       # pitch is relative to the average camera tilt
    assert np.median(poserr) < 3.0
    assert 0.5 < fit.heading_sd < 4.0
    assert abs(by["IMG_0.JPG"].z - (1.6 + 50.0)) < 3.0


def test_straight_walk_is_still_placed(tmp_path):
    poses = _poses(10, np.random.default_rng(8), line=True)
    _colmap(tmp_path, poses, turn=(1.0, 0.2, -0.4))
    model = sfm.read_model(str(tmp_path))
    gps = {f"img_{i}.jpg": (e, n, None) for i, ((e, n, u), _) in enumerate(poses)}
    placed, fit = sfm.align(model, gps)
    by = {c.name: c for c in placed}
    assert max(_angle_diff(by[f"IMG_{i}.JPG"].angles()[0], h) for i, (_, (h, p, r)) in enumerate(poses)) < 2.0


def test_align_refuses_too_few_or_too_close(tmp_path):
    poses = _poses(6)
    _colmap(tmp_path, poses)
    model = sfm.read_model(str(tmp_path))
    with pytest.raises(ValueError, match="match"):
        sfm.align(model, {"img_0.jpg": (0, 0, None), "img_1.jpg": (6, 0, None)})
    with pytest.raises(ValueError, match="too close"):
        sfm.align(model, {f"img_{i}.jpg": (0.1 * i, 0, None) for i in range(6)})


def test_read_model_rejects_unknown(tmp_path):
    p = tmp_path / "points3D.bin"
    p.write_bytes(b"x")
    with pytest.raises(ValueError, match="text"):
        sfm.read_model(str(p))
    with pytest.raises(ValueError):
        sfm.read_model(str(tmp_path))


def test_model_is_placed_on_anchor_photos(tmp_path):
    """A few precisely known photos place the model far better than biased GPS: the shift is removed."""
    rng = np.random.default_rng(11)
    poses = _poses(14, rng)
    _colmap(tmp_path, poses)
    model = sfm.parse_colmap((tmp_path / "cameras.txt").read_text(), (tmp_path / "images.txt").read_text())
    # GPS all off by the same 6 m: the GPS fit cannot see it
    gps = {f"img_{i}.jpg": (e + 6.0, n - 1.0, None) for i, ((e, n, u), _) in enumerate(poses)}
    placed, _ = sfm.align(model, gps)
    gps_err = np.median([math.hypot(c.x - poses[i][0][0], c.y - poses[i][0][1]) for i, c in enumerate(placed)])
    # anchors: 4 photos known to 0.2 m, one wrong by 15 m (left out); 3 trusted headings, one 1 deg off
    anchors = {}
    for i in (0, 4, 9, 13):
        e, n, _ = poses[i][0]
        anchors[f"img_{i}.jpg"] = (e + rng.normal(0, 0.2), n + rng.normal(0, 0.2))
    anchors["img_6.jpg"] = (poses[6][0][0] + 15.0, poses[6][0][1])
    heads = {f"img_{i}.jpg": poses[i][1][0] + (1.0 if i == 9 else 0.0) for i in (0, 4, 9)}
    placed, fit = sfm.align_to_anchors(model, anchors, heads)
    assert "IMG_6.JPG" in fit.left_out and fit.used == 4
    by = {c.name: c for c in placed}
    perr = [math.hypot(by[f"IMG_{i}.JPG"].x - e, by[f"IMG_{i}.JPG"].y - n) for i, ((e, n, u), _) in enumerate(poses)]
    herr = [_angle_diff(by[f"IMG_{i}.JPG"].angles()[0], h) for i, (_, (h, p, r)) in enumerate(poses)]
    assert gps_err > 5.0 and np.median(perr) < 0.5
    assert max(herr) < 0.6


def test_anchors_refused_when_too_few(tmp_path):
    poses = _poses(8)
    _colmap(tmp_path, poses)
    model = sfm.read_model(str(tmp_path))
    with pytest.raises(ValueError, match="anchor"):
        sfm.align_to_anchors(model, {"img_0.jpg": (0.0, 0.0), "img_5.jpg": (30.0, 0.0)})