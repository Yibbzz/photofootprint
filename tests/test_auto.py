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


FAKE = textwrap.dedent("""
    import json, sys
    req = json.load(sys.stdin)
    print("loading mesh", file=sys.stderr, flush=True)
    p = req["photos"][0]
    if p["id"] == "bad":
        sys.exit(2)
    print(json.dumps(dict(device="cpu", results=[dict(id=p["id"], verdict="confident", reason="90 of 100 matches agree",
          heading=p["heading"] + 3.0, pitch=1.0, roll=0.2, x=p["x"] + 1.5, y=p["y"], moved_m=1.5, rms_deg=0.3,
          max_deg=0.9, heading_change=3.0, position_sd=1.0, solved=["heading", "pitch", "roll", "x", "y"],
          n_matches=100, n_inliers=90, inlier_share=0.9, seconds=1.0, pad="x" * 200000)])))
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
