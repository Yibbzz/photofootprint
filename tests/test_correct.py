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
