"""LoD2 facade fit (auto/lod2fit.py) on synthetic streets: the wall field, CityGML footprints, facade points from a
depth map, the window search and a whole walk with consensus."""
import math

import numpy as np
import pytest

from photofootprint.auto import lod2fit as lf
from photofootprint.camera.model import rotation


def street(n_blocks=8, block=15.0, gap=6.0, depth=12.0, half_width=8.0):
    """Two rows of rectangular buildings either side of an east-west street along y = 0, with gaps between them."""
    rings = []
    for side in (1, -1):
        for b in range(n_blocks):
            x0 = b * (block + gap) + (0 if side > 0 else 7.0)   # rows offset so gaps do not line up
            y0 = side * half_width
            y1 = side * (half_width + depth)
            rings.append(np.array([[x0, y0], [x0 + block, y0], [x0 + block, y1], [x0, y1]]))
    return rings


def wall_points(rings, cam, rng, n=20, reach=25.0):
    """Points on the walls facing ``cam`` within ``reach`` (gap walls included): what a facade depth map sees."""
    pts = []
    for r in rings:
        c = r.mean(0)
        for a, b in zip(r, np.roll(r, -1, 0)):
            t = np.linspace(0, 1, 30)[:, None]
            p = a + t * (b - a)
            nrm = np.array([b[1] - a[1], a[0] - b[0]])
            nrm = nrm / np.linalg.norm(nrm)
            if np.dot(nrm, (a + b) / 2 - c) < 0:
                nrm = -nrm                                        # outward
            vis = ((p - cam) @ nrm < 0) & (np.hypot(*(p - cam).T) < reach)
            pts.append(p[vis])
    P = np.concatenate(pts)
    return P[rng.choice(len(P), min(n, len(P)), replace=False)]


def field_for(rings, xy):
    lo, hi = xy.min(0) - lf.MARGIN_M, xy.max(0) + lf.MARGIN_M
    return lf.WallField.from_rings(rings, (lo[0], lo[1], hi[0], hi[1]))


def test_wall_field_values():
    sq = [np.array([[0, 0], [10, 0], [10, 10], [0, 10]], float)]
    f = lf.WallField.from_rings(sq, (-10, -10, 20, 20), cell=0.1)
    assert f(np.array([-0.05]), np.array([5.0]))[0] < 0.15        # on the wall
    assert abs(f(np.array([-1.05]), np.array([5.0]))[0] - 1.0) < 0.15
    assert f(np.array([-5.0]), np.array([5.0]))[0] == pytest.approx(lf.TRUNC_M)
    assert abs(f(np.array([0.35]), np.array([5.0]))[0] - 0.35) < 0.15   # just behind the wall
    assert f(np.array([5.0]), np.array([5.0]))[0] == pytest.approx(lf.TRUNC_M)   # deep inside: a miss
    assert f(np.array([100.0]), np.array([5.0]))[0] == pytest.approx(lf.TRUNC_M)  # off the grid


def test_read_footprints(tmp_path):
    g = tmp_path / "t.gml"
    g.write_text("""<core:CityModel><bldg:Building><bldg:boundedBy><bldg:GroundSurface><gml:posList srsDimension="3">
        0 0 50 10 0 50 10 10 50 0 10 50 0 0 50</gml:posList></bldg:GroundSurface></bldg:boundedBy>
        <bldg:boundedBy><bldg:WallSurface><gml:posList>0 0 50 0 0 60 10 0 60</gml:posList></bldg:WallSurface>
        </bldg:boundedBy></bldg:Building></core:CityModel>""")
    rings = lf.read_footprints([str(g)])
    assert len(rings) == 1 and rings[0].shape == (5, 2) and rings[0][2].tolist() == [10, 10]
    assert lf.read_footprints([str(g)], bbox=(100, 100, 200, 200)) == []


def test_facade_offsets_from_a_wall_ahead():
    H, W, f = 120, 160, 100.0
    depth = np.full((H, W), 10.0)
    labels = np.zeros((H, W), int)
    labels[:, :80] = 1                                            # left half is building
    R = rotation(90.0, 0.0, 0.0)                                  # looking east
    P = lf.facade_offsets(depth, labels, {1}, f, W / 2, H / 2, R, n=1000, stride=4)
    assert len(P) > 50
    assert np.allclose(P[:, 0], 10.0)                             # 10 m east
    assert (P[:, 1] >= -0.01).all()                               # left of an east-looking camera is north


def test_windows_of():
    assert lf.windows_of(10, 40) == [(0, 10)]
    w = lf.windows_of(100, 40)
    assert w[0] == (0, 40) and w[1] == (20, 60) and w[-1][1] == 100


def _walk(rng, turn=2.0, shift=(3.0, 1.0), n=60, pts=20):
    rings = street()
    true = np.stack([np.linspace(5, 150, n), rng.normal(0, 0.5, n)], 1)
    offs_true = {i: wall_points(rings, true[i], rng, pts) - true[i] for i in range(n)}
    c = true.mean(0)
    R = lf.rot2(-turn)                                            # the recorded block is turned by -turn ...
    rec = (true - c) @ R.T + c - np.asarray(shift)                # ... and shifted by -shift
    offs = {i: offs_true[i] @ R.T for i in range(n)}              # offsets lifted with the recorded (wrong) heading
    return rings, true, rec, offs


def test_window_candidates_recover_turn_and_shift():
    rng = np.random.default_rng(1)
    rings, true, rec, offs = _walk(rng, n=20)
    idx = range(20)
    cxy = np.concatenate([np.repeat(rec[i][None], len(offs[i]), 0) for i in idx])
    off = np.concatenate([offs[i] for i in idx])
    cands = lf.window_candidates(field_for(rings, rec), cxy, off, rec.mean(0))
    assert len(cands) == lf.K
    fixed = lf.place(rec, rec.mean(0), cands[0])
    assert np.median(np.hypot(*(fixed - true).T)) < 0.3
    assert cands[0].score <= cands[1].score


def test_fit_walk_confident_and_accurate():
    rng = np.random.default_rng(2)
    rings, true, rec, offs = _walk(rng)
    out = lf.fit_walk(range(len(rec)), rec, offs, field_for(rings, rec), seg=20)
    conf = [o for o in out if o.verdict == "confident"]
    assert len(conf) >= 0.8 * len(out)
    err = [math.hypot(o.x - true[o.id][0], o.y - true[o.id][1]) for o in conf]
    assert np.median(err) < 0.3 and max(err) < 1.0
    assert all(abs(o.turn - 2.0) < 0.5 for o in conf)
    assert all(abs(o.moved_m - math.hypot(*(np.array([o.x, o.y]) - rec[o.id]))) < 1e-9 for o in conf)


def test_fit_walk_without_points_keeps_recorded_poses():
    rings = street()
    rec = np.stack([np.linspace(5, 150, 30), np.zeros(30)], 1)
    out = lf.fit_walk(range(30), rec, {}, field_for(rings, rec), seg=20)
    assert all(o.verdict == "unsure" and o.x is None for o in out)


def test_distance_fallback_matches_scipy(monkeypatch):
    pytest.importorskip("scipy")
    rings = street(n_blocks=3)
    bbox = (-10, -30, 70, 30)
    a = lf.WallField.from_rings(rings, bbox, cell=0.25).d
    import builtins
    real = builtins.__import__

    def no_scipy(name, *args, **kw):
        if name.startswith("scipy"):
            raise ImportError(name)
        return real(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", no_scipy)
    b = lf.WallField.from_rings(rings, bbox, cell=0.25).d
    assert np.abs(a - b).max() < 1e-4


def test_estimate_scale_recovers_a_steady_depth_error():
    rng = np.random.default_rng(3)
    rings, true, rec, offs = _walk(rng, turn=0.0, shift=(0.0, 0.0), n=60)
    bad = {i: o * 1.9 for i, o in offs.items()}                   # a depth model 1.9x too far, as ZoeDepth on phones
    s, curve = lf.estimate_scale(range(60), rec, bad, field_for(rings, rec), seg=20, n_windows=3)
    assert abs(s * 1.9 - 1.0) < 0.06
    assert curve.argmin() not in (0, len(curve) - 1)


def test_rescale_applies_limits_after_the_scale():
    P = np.array([[1.0, 0.0, 0.0], [10.0, 0.0, 0.0], [30.0, 0.0, 0.0], [10.0, 0.0, 20.0]])
    out = lf.rescale(P, 2.0)
    assert out.tolist() == [[20.0, 0.0]]                          # 2 m is too near, 60 m too far, 40 m too high


def test_wall_depth_uses_the_central_building_pixels():
    d = np.full((100, 100), 30.0); d[30:70, 30:70] = 10.0          # wall in the centre, far background around it
    lab = np.zeros((100, 100), int); lab[30:70, 30:70] = 1
    assert lf.wall_depth(d, lab, {1}) == 10.0
    assert lf.wall_depth(d) == 10.0                                # the central 40 % box is all wall here


def test_calibrate_scale_accepts_agreeing_shots_and_rejects_others():
    true = [5, 5, 10, 10, 15, 15]
    s, spread, ok = lf.calibrate_scale([(t * 1.87 * f, t) for t, f in zip(true, [1, 1.02, 0.97, 1, 1.04, 0.99])])
    assert ok and abs(s * 1.87 - 1) < 0.03 and spread < 0.10
    s, spread, ok = lf.calibrate_scale([(t * 1.87 * f, t) for t, f in zip(true, [1, 1, 1, 1, 1.4, 1.4])])
    assert not ok
    assert not lf.calibrate_scale([(9.3, 5), (18.7, 10)])[2]       # fewer than three shots


def test_weak_axis_follows_a_straight_street_front():
    rings = [np.array([[0.0, 10.0], [200.0, 10.0], [200.0, 30.0], [0.0, 30.0]])]   # one long front along x at y = 10
    f = lf.WallField.from_rings(rings, (-20, -20, 220, 50), cell=0.2)
    pts = np.c_[np.linspace(20, 180, 200), np.full(200, 10.0)]
    bearing, ratio = lf.weak_axis(f, pts)
    assert abs(bearing - 90.0) < 5 and ratio < 0.05       # along the street (east), one direction only


def test_weak_axis_corner_has_both_directions():
    rings = [np.array([[0.0, 10.0], [50.0, 10.0], [50.0, 60.0], [0.0, 60.0]])]
    f = lf.WallField.from_rings(rings, (-20, -20, 80, 80), cell=0.2)
    pts = np.r_[np.c_[np.linspace(5, 45, 100), np.full(100, 10.0)], np.c_[np.full(100, 50.0), np.linspace(15, 55, 100)]]
    assert lf.weak_axis(f, pts)[1] > 0.5
    assert lf.weak_axis(f, np.zeros((0, 2))) == (None, None)


def test_fit_walk_reports_the_weak_axis_for_confident_photos():
    rng = np.random.default_rng(4)
    rings, true, rec, offs = _walk(rng, turn=1.5, shift=(2.0, -1.0), n=60)
    fits = lf.fit_walk(range(60), rec, offs, field_for(rings, rec), seg=20)
    conf = [f for f in fits if f.verdict == "confident"]
    assert conf and all(f.axis_deg is not None and 0 <= f.axis_deg < 180 and 0 <= f.axis_ratio <= 1 for f in conf)


def test_certified_photos_are_accurate():
    rng = np.random.default_rng(2)
    rings, true, rec, offs = _walk(rng)
    fits = lf.fit_walk(range(len(rec)), rec, offs, field_for(rings, rec), seg=20)
    cert = [f for f in fits if f.certified]
    assert len(cert) >= 0.5 * len(fits)
    assert all(f.gap_m > lf.CERT_GAP and f.wall_share >= lf.WALL_FLOOR for f in cert)
    assert max(math.hypot(f.x - true[f.id][0], f.y - true[f.id][1]) for f in cert) < 1.0


def test_consistent_wrong_chain_is_confident_but_not_certified():
    # Neighbours agree on a wrong set of walls (the consensus uses agreement only): the check passes, the gap does not.
    rng = np.random.default_rng(4)
    rings, true, rec, offs = _walk(rng, turn=1.5, shift=(2.0, -1.0), n=60)
    fits = lf.fit_walk(range(60), rec, offs, field_for(rings, rec), seg=20)
    wrong = [f for f in fits if f.verdict == "confident" and math.hypot(f.x - true[f.id][0], f.y - true[f.id][1]) > 3]
    assert wrong and not any(f.certified for f in wrong)


def test_wall_share():
    rings = [np.array([[0.0, 10.0], [50.0, 10.0], [50.0, 30.0], [0.0, 30.0]])]
    f = lf.WallField.from_rings(rings, (-20, -20, 80, 60), cell=0.2)
    on = np.c_[np.linspace(5, 45, 50), np.full(50, 10.0)]
    assert lf.wall_share(f, on) > 0.9 and lf.wall_share(f, on + (0, -5)) == 0.0 and lf.wall_share(f, np.zeros((0, 2))) == 0.0
