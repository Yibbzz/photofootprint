"""Skyline check on a synthetic town: a ring of flat-roofed blocks of different heights, and a photo
rendered from the true pose (sky above the predicted skyline, buildings below)."""
import math

import numpy as np
import pytest

from photofootprint.camera.model import PinholeCamera, Pose
from photofootprint.camera.skyline import (_ORIENT, check, column_us, match, observed_skyline,
                                           predicted_skyline)
from photofootprint.terrain.dem import Window

RES = 1.0
N = 801            # 800 m square, camera at the centre


def town():
    xs = (np.arange(N) + 0.5) * RES - N * RES / 2
    gx, gy = np.meshgrid(xs, -xs)
    r = np.hypot(gx, gy)
    az = np.degrees(np.arctan2(gx, gy)) % 360
    block = np.floor(az / 12).astype(int)            # 30 blocks round the circle
    h = np.random.default_rng(7).uniform(6, 28, 30)[block]   # random heights: no shift looks alike
    z = np.where((r > 90) & (r < 160), h, 0.0)
    gt = (-N * RES / 2, RES, 0, N * RES / 2, 0, -RES)
    return Window(z, gt, "")


def render(win, cam, pose):
    """Sky (pale blue) above the predicted skyline in every pixel column, grey buildings below."""
    _, v, _ = predicted_skyline(win, cam, pose, np.arange(cam.width) + 0.5)
    rows = np.arange(cam.height)[:, None] + 0.5
    sky = rows < np.where(np.isnan(v), -1, v)[None, :]
    img = np.empty((3, cam.height, cam.width))
    img[0] = np.where(sky, 190, 90)
    img[1] = np.where(sky, 215, 90)
    img[2] = np.where(sky, 245, 95)
    return img


@pytest.fixture(scope="module")
def scene():
    win = town()
    cam = PinholeCamera(800, 600, 800 / 2 / math.tan(math.radians(35)))     # 70 deg hfov
    true = Pose(0.0, 0.0, 1.6, heading=40.0, pitch=4.0, roll=0.0)
    return win, cam, true, render(win, cam, true)


def test_observed_matches_rendered(scene):
    win, cam, true, img = scene
    us = column_us(cam, 96)
    obs = observed_skyline(img, us)
    _, pv, _ = predicted_skyline(win, cam, true, us)
    ok = ~np.isnan(obs) & ~np.isnan(pv)
    assert ok.sum() > 60
    assert np.median(np.abs(obs[ok] - pv[ok])) < 1.5


def test_correct_pose_needs_no_correction(scene):
    win, cam, true, img = scene
    r = check(win, cam, true, img)
    assert r is not None
    assert abs(r.heading_offset_deg) < 0.5 and abs(r.pitch_offset_deg) < 0.3
    assert r.agreement > 0.8


@pytest.mark.parametrize("dh,dp", [(8.0, -2.0), (-15.0, 1.5), (25.0, 0.0)])
def test_recovers_heading_and_pitch_error(scene, dh, dp):
    win, cam, true, img = scene
    wrong = Pose(true.x, true.y, true.z, true.heading + dh, true.pitch + dp, 0.0)
    r = check(win, cam, wrong, img)
    assert r is not None
    assert abs(r.heading_offset_deg + dh) < 0.7
    assert abs(r.pitch_offset_deg + dp) < 0.4


def test_photo_at_any_size(scene):
    win, cam, true, img = scene
    small = img[:, ::2, ::2]
    wrong = Pose(true.x, true.y, true.z, true.heading + 6, true.pitch, 0.0)
    r = check(win, cam, wrong, small)
    assert r is not None and abs(r.heading_offset_deg + 6) < 0.8


def test_no_sky_no_answer(scene):
    win, cam, true, _ = scene
    grey = np.full((3, cam.height, cam.width), 80.0)
    assert check(win, cam, true, grey) is None


def test_match_does_not_win_by_shrinking_overlap():
    rng = np.random.default_rng(3)
    pred = 5 + 4 * rng.random(96)
    obs = pred + rng.normal(0, 0.05, 96)
    r = match(pred, obs, step_deg=0.7, max_shift_deg=40)
    assert r is not None and abs(r.heading_offset_deg) < 1e-9 and r.agreeing_columns > 90


def test_orientation_rotations():
    a = np.arange(6).reshape(2, 3)          # 2 rows, 3 cols as stored
    assert _ORIENT[6](a).tolist() == np.rot90(a, -1).tolist()   # 90 clockwise
    assert _ORIENT[8](a).tolist() == np.rot90(a, 1).tolist()
    assert _ORIENT[3](a).tolist() == np.rot90(a, 2).tolist()


def test_clean_match_is_trusted(scene):
    win, cam, true, img = scene
    wrong = Pose(true.x, true.y, true.z, true.heading + 10, true.pitch, 0.0)
    r = check(win, cam, wrong, img)
    assert r is not None and r.trusted and not r.ambiguous


def test_repeating_skyline_is_flagged():
    """Blocks repeating every 18 deg: a heading 18 deg off fits as well, so the answer is not trusted."""
    win = town()
    xs, ys = win.cell_centres()
    gx, gy = np.meshgrid(xs, ys)
    az = np.degrees(np.arctan2(gx, gy)) % 360
    r_ = np.hypot(gx, gy)
    h = np.array([8.0, 20.0, 13.0])[(np.floor(az / 6).astype(int)) % 3]
    rep = Window(np.where((r_ > 90) & (r_ < 160), h, 0.0), win.gt, "")
    cam = PinholeCamera(800, 600, 800 / 2 / math.tan(math.radians(35)))
    true = Pose(0.0, 0.0, 1.6, heading=40.0, pitch=4.0)
    img = render(rep, cam, true)
    r = check(rep, cam, Pose(0.0, 0.0, 1.6, heading=47.0, pitch=4.0), img)
    assert r is not None and r.ambiguous and not r.trusted


def test_featureless_skyline_is_flagged():
    """Every block the same height: the heading is unconstrained, so the answer is not trusted."""
    win = town()
    flat = Window(np.where(win.z > 0, 15.0, 0.0), win.gt, "")
    cam = PinholeCamera(800, 600, 800 / 2 / math.tan(math.radians(35)))
    true = Pose(0.0, 0.0, 1.6, heading=40.0, pitch=4.0)
    r = check(flat, cam, Pose(0.0, 0.0, 1.6, heading=45.0, pitch=4.0), render(flat, cam, true))
    assert r is None or not r.trusted
