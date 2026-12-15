import math

import numpy as np
import pytest

from photofootprint.camera.correct import HEADING_SD, angular_errors, solve
from photofootprint.camera.model import EquirectCamera, PinholeCamera, Pose, point_to_pixel

CENTRE = np.array([1000.0, 2000.0, 51.6])
TRUE = (73.0, -4.0, 1.5)
WORLD = np.array([[1150.0, 2060.0, 49.0], [1180.0, 2100.0, 58.0], [1200.0, 1990.0, 47.0]])


def control(camera, points, angles=TRUE):
    u, v, inside = point_to_pixel(camera, Pose(*CENTRE, *angles), points)
    assert inside.all()
    return [(u[i], v[i], *points[i]) for i in range(len(points))]


def test_one_point_fixes_heading_and_pitch():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control(cam, WORLD[:1])
    c = solve(cam, CENTRE, 61.0, 0.0, TRUE[2], pairs)     # EXIF 12 degrees off, roll known
    assert c.solved == ("heading", "pitch")
    assert abs(c.heading - TRUE[0]) < 0.01 and abs(c.pitch - TRUE[1]) < 0.01
    assert c.rms_deg < 1e-3 and c.source == "corrected_1"


def test_two_points_fix_roll_too():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control(cam, WORLD[:2])
    c = solve(cam, CENTRE, 55.0, 5.0, 0.0, pairs)
    assert c.solved == ("heading", "pitch", "roll")
    assert np.allclose([c.heading, c.pitch, c.roll], TRUE, atol=0.01)
    assert c.heading_sd == HEADING_SD["corrected_2"]


def test_noisy_clicks_give_a_residual_and_a_wider_sd():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = [list(p) for p in control(cam, WORLD)]
    pairs[0][0] += 40; pairs[1][1] -= 40; pairs[2][0] -= 30          # clicks tens of pixels off
    c = solve(cam, CENTRE, 60.0, 0.0, 0.0, pairs)
    assert abs(c.heading - TRUE[0]) < 1.0
    assert 0.1 < c.rms_deg < 2.0 and c.max_deg >= c.rms_deg
    assert c.heading_sd >= c.rms_deg


def test_heading_wraps_through_north():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pts = np.array([CENTRE + [-20.0, 150.0, -2.0]])
    angles = (355.0, -1.0, 0.0)
    pairs = control(cam, pts, angles)
    c = solve(cam, CENTRE, 8.0, 0.0, 0.0, pairs)
    assert min(abs(c.heading - 355.0), 360 - abs(c.heading - 355.0)) < 0.01


def test_close_points_do_not_fix_roll():
    cam = PinholeCamera(4000, 3000, 3200.0)
    p = WORLD[0]
    pairs = control(cam, np.array([p, p + [0.05, 0.0, 0.0]]))
    assert solve(cam, CENTRE, 60.0, 0.0, TRUE[2], pairs).solved == ("heading", "pitch")


def test_360_camera():
    cam = EquirectCamera(8000, 4000)
    pts = np.array([CENTRE + [100.0, -50.0, -3.0], CENTRE + [-80.0, -60.0, 4.0]])   # behind and beside
    pairs = control(cam, pts, (200.0, 0.0, 0.0))
    c = solve(cam, CENTRE, 170.0, 0.0, 0.0, pairs)
    assert abs(c.heading - 200.0) < 0.01 and c.rms_deg < 1e-3


def test_angular_errors_zero_at_truth():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control(cam, WORLD)
    assert np.all(angular_errors(cam, CENTRE, *TRUE, pairs) < 1e-6)


def test_rejects_point_at_camera():
    cam = PinholeCamera(4000, 3000, 3200.0)
    with pytest.raises(ValueError):
        solve(cam, CENTRE, 0, 0, 0, [(2000, 1500, *CENTRE)])


# --- position (resection anchored to the GPS fix)

TRUE_C = CENTRE + np.array([4.0, -3.0, 0.0])          # camera is really 5 m from its GPS fix
NEAR_FAR = np.array([[1030.0, 2020.0, 50.5], [1120.0, 2040.0, 53.0], [1060.0, 1985.0, 49.0],
                     [1200.0, 2075.0, 56.0]])            # 25-215 m away, spread across the frame


def control_from(camera, points, centre, angles=TRUE):
    u, v, inside = point_to_pixel(camera, Pose(*centre, *angles), points)
    assert inside.all()
    return [(u[i], v[i], *points[i]) for i in range(len(points))]


def test_check_points_names_a_wrong_match_and_passes_a_clean_set():
    from photofootprint.camera.correct import check_points
    cam = PinholeCamera(4000, 3000, 3200.0)
    pts = np.vstack([NEAR_FAR, [[1090.0, 2005.0, 50.0], [1150.0, 2090.0, 57.0]]])
    pairs = [list(p) for p in control_from(cam, pts, TRUE_C)]
    rng = np.random.default_rng(1)
    for p in pairs:
        p[0] += rng.normal(0, 3); p[1] += rng.normal(0, 3)
    clean = check_points(cam, CENTRE, 60.0, 0.0, 0.0, pairs, position_sd=5.0)
    assert clean.suspect is None and len(clean.misfit_deg) == 6
    pairs[2][2] += 25.0                                   # map click on a building 25 m away
    bad = check_points(cam, CENTRE, 60.0, 0.0, 0.0, pairs, position_sd=5.0)
    assert bad.suspect == 2
    assert check_points(cam, CENTRE, 60.0, 0.0, 0.0, pairs[:3], position_sd=5.0).suspect is None


def test_three_points_recover_position_and_angles():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control_from(cam, NEAR_FAR[:3], TRUE_C)
    c = solve(cam, CENTRE, 60.0, 0.0, 0.0, pairs, position_sd=5.0)
    assert c.position_solved and "roll" in c.solved
    assert math.hypot(c.x - TRUE_C[0], c.y - TRUE_C[1]) < 0.5
    assert abs(c.heading - TRUE[0]) < 0.2
    assert c.moved_m == pytest.approx(5.0, abs=0.5)
    assert c.position_sd is not None and c.position_sd < 5.0


def test_position_is_not_moved_without_a_prior_or_with_one_point():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control_from(cam, NEAR_FAR[:3], TRUE_C)
    assert not solve(cam, CENTRE, 60.0, 0.0, 0.0, pairs).position_solved
    one = solve(cam, CENTRE, 60.0, 0.0, 0.0, pairs[:1], position_sd=5.0)
    assert not one.position_solved and one.moved_m == 0.0


def test_two_points_move_position_and_hold_roll():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control_from(cam, NEAR_FAR[[0, 3]], TRUE_C, angles=(73.0, -4.0, 0.0))
    c = solve(cam, CENTRE, 60.0, 0.0, 0.0, pairs, position_sd=5.0)
    assert c.solved == ("heading", "pitch", "x", "y")


def test_prior_stops_sloppy_points_dragging_the_camera_far():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = [list(p) for p in control_from(cam, NEAR_FAR[:3], CENTRE)]
    for p, (du, dv) in zip(pairs, ((60, 0), (-60, 30), (0, -60))):   # clicks 60 px off, no real offset
        p[0] += du; p[1] += dv
    c = solve(cam, CENTRE, 70.0, 0.0, 0.0, pairs, position_sd=3.0)
    assert c.moved_m < 3 * 3.0


def test_far_off_compass_still_converges_with_position():
    """A compass 85 deg off (an action camera mounted sideways): multi-start finds the right answer."""
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control_from(cam, NEAR_FAR[:3], TRUE_C)
    for start in (TRUE[0] + 85.0, TRUE[0] - 120.0, TRUE[0] + 180.0):
        c = solve(cam, CENTRE, start % 360.0, 0.0, 0.0, pairs, position_sd=5.0)
        assert abs((c.heading - TRUE[0] + 180) % 360 - 180) < 0.3
        assert math.hypot(c.x - TRUE_C[0], c.y - TRUE_C[1]) < 0.5
        assert abs(c.heading_change) > 80.0


def test_heading_change_is_reported():
    cam = PinholeCamera(4000, 3000, 3200.0)
    pairs = control_from(cam, NEAR_FAR[:1], CENTRE)
    c = solve(cam, CENTRE, TRUE[0] + 10.0, 0.0, 0.0, pairs)
    assert c.heading_change == pytest.approx(-10.0, abs=0.2)
