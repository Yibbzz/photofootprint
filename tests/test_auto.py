"""Auto-correct (mesh): the robust solve and verdict, the helper protocol and path handling. No QGIS, no torch."""
import json
import os
import sys
import textwrap

import numpy as np
import pytest

from photofootprint.auto import client, gate
from photofootprint.auto.helper import to_local_path
from photofootprint.camera.model import PinholeCamera, Pose, point_to_pixel

CAM = PinholeCamera(640, 480, 500.0)
TRUE = Pose(1000.0, 2000.0, 1.6, 30.0, 2.0, 0.5)


def _matches(n_good, n_bad, rng):
    """Matches as automatic matching gives them: good ones within a pixel, wrong ones anywhere."""
    out = []
    while len(out) < n_good:
        d, b, h = rng.uniform(8, 120), rng.uniform(-25, 25), rng.uniform(-1, 12)
        a = np.radians(TRUE.heading + b)
        X = np.array([TRUE.x + d * np.sin(a), TRUE.y + d * np.cos(a), h])
        u, v, inside = point_to_pixel(CAM, TRUE, X)
        if inside:
            out.append((u + rng.normal(0, 0.7), v + rng.normal(0, 0.7), *X))
    for _ in range(n_bad):
        out.append((rng.uniform(0, 640), rng.uniform(0, 480), TRUE.x + rng.uniform(-80, 80),
                    TRUE.y + rng.uniform(-80, 80), rng.uniform(0, 12)))
    return np.array(out)


def _run(P, start_heading=38.0, start_xy=(1003.0, 1997.0), sd=5.0):
    centre = np.array([*start_xy, TRUE.z])
    c, inl = gate.robust_solve(CAM, centre, start_heading, 0.0, 0.0, P, sd, rng=np.random.default_rng(1))
    return gate.judge([(start_heading, c, inl, len(P))], phone_heading=start_heading)


def test_mostly_good_matches_give_a_confident_correction():
    r = _run(_matches(120, 60, np.random.default_rng(2)))
    assert r.verdict == "confident"
    c = r.correction
    assert abs(gate.wrap(c.heading - TRUE.heading)) < 0.3
    assert np.hypot(c.x - TRUE.x, c.y - TRUE.y) < 1.0
    assert r.to_json()["position_sd"] >= gate.MIN_POSITION_SD


def test_mostly_wrong_matches_are_unsure_and_noise_fails():
    rng = np.random.default_rng(3)
    assert _run(_matches(40, 120, rng)).verdict == "unsure"
    assert _run(_matches(0, 150, rng)).verdict == "failed"
    assert _run(_matches(3, 4, rng)).verdict == "failed"      # too few to try


def test_do_no_harm_refuses_a_large_turn():
    # the matches agree on a pose 70 deg from where the search started: never applied
    r = _run(_matches(150, 0, np.random.default_rng(4)), start_heading=100.0)
    assert r.verdict == "failed"


def test_sweep_only_for_a_poor_or_missing_compass():
    assert gate.sweep_directions(15.0) == [0.0]
    assert len(gate.sweep_directions(45.0)) == 6 and len(gate.sweep_directions(None)) == 6


@pytest.mark.skipif(os.name == "nt", reason="translation applies to a helper running on Linux")
def test_windows_paths_are_translated_for_a_helper_in_wsl():
    assert to_local_path(r"C:\Users\me\photos\a.jpg") == "/mnt/c/Users/me/photos/a.jpg"
    assert to_local_path(r"\\wsl$\Ubuntu\home\me\mesh") == "/home/me/mesh"
    assert to_local_path(r"\\wsl.localhost\Ubuntu\home\me\mesh") == "/home/me/mesh"
    assert to_local_path("/home/me/mesh") == "/home/me/mesh"


FAKE_SERVE = textwrap.dedent("""
    import json, os, sys

    def serve(handle):
        # the helper's two modes: one request to EOF, or --serve: one request per line
        if "--serve" not in sys.argv:
            print(json.dumps(handle(json.load(sys.stdin))))
            return
        for line in sys.stdin:
            if line.strip():
                print(json.dumps(handle(json.loads(line))), flush=True)
""")

FAKE = FAKE_SERVE + textwrap.dedent("""
    def handle(req):
        print("loading mesh", file=sys.stderr, flush=True)
        p = req["photos"][0]
        if p["id"] == "bad":
            sys.exit(2)
        return dict(device="cpu", pid=os.getpid(), results=[dict(id=p["id"], verdict="confident",
             reason="90 of 100 matches agree", heading=p["heading"] + 3.0, pitch=1.0, roll=0.2, x=p["x"] + 1.5,
             y=p["y"], moved_m=1.5, rms_deg=0.3, max_deg=0.9, heading_change=3.0, position_sd=1.0,
             solved=["heading", "pitch", "roll", "x", "y"], n_matches=100, n_inliers=90, inlier_share=0.9,
             seconds=1.0, pad="x" * 200000)])

    serve(handle)
""")


def _fake_command(tmp_path):
    f = tmp_path / "fake_helper.py"
    f.write_text(FAKE)
    return [sys.executable, str(f)]


def test_run_helper_speaks_the_protocol_and_reads_a_large_answer(tmp_path):
    lines = []
    req = client.request("/mesh", [client.photo_request("p1", "/a.jpg", CAM, (1.0, 2.0, 3.0), 10.0, 0.0, 0.0, 5.0, 14.0)])
    ans = client.run_helper(_fake_command(tmp_path), req, on_progress=lines.append)
    assert lines == ["loading mesh"]
    r = ans["results"][0]
    c = client.to_correction(r)
    assert c.source == "auto_mesh" and c.heading == pytest.approx(13.0) and c.position_solved
    assert c.heading_sd == pytest.approx(0.6)
    assert "Auto-corrected" in client.describe(r)


def test_run_helper_reports_a_failed_helper(tmp_path):
    req = client.request("/mesh", [client.photo_request("bad", "/a.jpg", CAM, (1, 2, 3), None, 0, 0, 5.0, None)])
    with pytest.raises(RuntimeError, match="helper failed"):
        client.run_helper(_fake_command(tmp_path), req)
    with pytest.raises(RuntimeError, match="no helper command"):
        client.run_helper("", req)


def test_failed_and_unsure_results():
    assert client.to_correction(dict(verdict="failed", reason="too few matches")) is None
    assert "no reliable pose" in client.describe(dict(verdict="failed", reason="too few matches"))
    assert "Unsure" in client.describe(dict(verdict="unsure", reason="only 30 % agree"))


def test_360_photos_are_refused():
    from photofootprint.camera.model import EquirectCamera
    with pytest.raises(ValueError, match="360"):
        client.photo_request("p", "/a.jpg", EquirectCamera(2000, 1000), (0, 0, 0), 0, 0, 0, 5, 14)


def test_a_close_rival_direction_makes_an_all_round_search_unsure(monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(gate, "RIVAL_RATIO", 2.0)
    r = _run(_matches(120, 30, np.random.default_rng(5)))
    c = r.correction
    far = replace(c, heading=(c.heading + 120) % 360)
    near = replace(c, heading=(c.heading + 1) % 360)
    win, rival = np.arange(100), np.arange(70)
    close = gate.judge([(0.0, c, win, 150), (120.0, far, rival, 150)])
    assert close.verdict == "unsure" and "another direction" in close.reason and close.extra["rival_inliers"] == 70
    clear = gate.judge([(0.0, c, win, 150), (120.0, far, np.arange(40), 150)])
    assert clear.verdict == "confident"
    same = gate.judge([(0.0, c, win, 150), (60.0, near, rival, 150)])   # neighbours agreeing support it
    assert same.verdict == "confident" and same.extra["rival_inliers"] == 0
    one = gate.judge([(0.0, c, win, 150)])                               # phone compass: no rivalry test
    assert one.verdict == "confident"


def test_session_keeps_one_helper_for_several_requests_and_restarts_after_a_failure(tmp_path):
    s = client.Session(_fake_command(tmp_path))
    try:
        req = client.request("/mesh", [client.photo_request("p1", "/a.jpg", CAM, (1, 2, 3), 10.0, 0, 0, 5.0, 14.0)])
        first, second = s.request(req), s.request(req)
        assert first["pid"] == second["pid"] and s.alive()
        bad = client.request("/mesh", [client.photo_request("bad", "/a.jpg", CAM, (1, 2, 3), 10.0, 0, 0, 5.0, 14.0)])
        with pytest.raises(RuntimeError, match="helper failed"):
            s.request(bad)
        assert not s.alive()
        assert s.request(req)["pid"] != first["pid"]                    # a fresh helper
    finally:
        s.close()


# --- correct from earlier photos (photos.py) ---
from photofootprint.auto import photos as p2p


def _ans(h, n_in=1500, n_all=1600, dist=5.0):
    return dict(heading=h, pitch=0.0, roll=0.0, n_in=n_in, n_all=n_all, dist=dist)


def test_photos_two_references_agree_confident():
    r = p2p.judge([_ans(100.0, dist=20), _ans(101.0, dist=25)], phone_heading=90.0)
    assert r["verdict"] == "confident" and abs(r["heading"] - 100.0) < 1e-9 and r["heading_change"] == 10.0


def test_photos_two_references_disagree_unsure():
    assert p2p.judge([_ans(100.0, dist=20), _ans(110.0, dist=25)])["verdict"] == "unsure"
    r = p2p.judge([_ans(110.0, n_in=1550, dist=20), _ans(100.0, dist=6)])          # disagree, but one is near
    assert r["verdict"] == "confident" and r["heading"] == 100.0 and r["reference_m"] == 6.0


def test_photos_one_reference_needs_near_and_share():
    assert p2p.judge([_ans(100.0, dist=8)])["verdict"] == "confident"
    assert p2p.judge([_ans(100.0, dist=17)])["verdict"] == "unsure"                # far
    assert p2p.judge([_ans(100.0, n_in=1200, n_all=1600, dist=5)])["verdict"] == "unsure"   # 75 % agree


def test_photos_weak_answers_fail():
    assert p2p.judge([_ans(100.0, n_in=600, n_all=1600)])["verdict"] == "failed"
    assert p2p.judge([])["verdict"] == "failed"


def test_photos_pick_references():
    photo = dict(id=1, x=0, y=0, heading=0.0)
    refs = [dict(id=1, x=0, y=0, heading=0), dict(id=2, x=5, y=0, heading=50), dict(id=3, x=2, y=0, heading=350),
            dict(id=4, x=40, y=0, heading=0), dict(id=5, x=3, y=0, heading=90)]
    assert [r["id"] for _, r in p2p.pick_references(photo, refs)] == [3, 2]


def test_photos_rotation_round_trip():
    import numpy as np
    from photofootprint.camera.model import rotation
    R = rotation(123.0, -4.0, 2.5)
    h, p, r = p2p.to_hpr(R)
    assert abs(h - 123.0) < 1e-6 and abs(p + 4.0) < 1e-6 and abs(r - 2.5) < 1e-6


def test_photos_position_needs_two_agreeing_fixes_and_a_plausible_move():
    photo = dict(x=0.0, y=0.0, position_sd=5.0)
    f = lambda x, y, n=300: dict(x=x, y=y, z=0, heading=0, pitch=0, roll=0, n_in=n)
    assert p2p.judge_position([f(5, 0), f(5.5, 0.5)], photo)["moved"] == pytest.approx(5.0)
    assert p2p.judge_position([f(5, 0)], photo) is None                     # one fix only
    assert p2p.judge_position([f(5, 0), f(8, 0)], photo) is None            # disagree by 3 m
    assert p2p.judge_position([f(30, 0), f(30, 0.2)], photo) is None        # implausible move from GPS
    assert p2p.judge_position([f(5, 0, 50), f(5, 0, 40)], photo) is None    # too few matches
    assert p2p.judge_position([f(5, 0), None, f(5.2, 0)], photo) is not None
