"""M5: probable footprints on synthetic terrain (no QGIS)."""

import math

import numpy as np
import pytest

from photofootprint.camera.attrs import CameraSetup
from photofootprint.footprint.compute import footprint, prepare
from photofootprint.footprint.probable import (PoseUncertainty, photo_seed, probable_footprint,
                                               sample_poses)
from test_footprint import CAM, X0, Y0, make_dem

DEM = make_dem(size_m=600, buildings=((-20, 60, 20, 70, 10.0),))


def setup(heading=0.0):
    return CameraSetup(CAM, heading, 0.0, 0.0, 1.6, False)


def test_samples_are_reproducible_and_start_at_the_recorded_pose():
    u = PoseUncertainty(10.0, 5.0, 5.0, 0.1)
    a, b = sample_poses(u, 200, 42), sample_poses(u, 200, 42)
    assert np.array_equal(a, b) and np.all(a[0] == 0)
    assert not np.array_equal(a, sample_poses(u, 200, 43))
    gross = np.abs(a[1:, 2]) > 45
    assert 0.05 < gross.mean() < 0.2                     # about p_gross (plus the normal tail)
    assert photo_seed("IMG_1.jpg") == photo_seed("IMG_1.jpg") != photo_seed("IMG_2.jpg")


def test_no_uncertainty_equals_the_single_footprint():
    u = PoseUncertainty(0.0, 0.0, 0.0, 0.0)
    pf = probable_footprint(DEM, X0, Y0, setup(), u, 150.0, samples=5)
    single = footprint(prepare(DEM, X0, Y0, 1.6, 150.0), CAM, 0.0, 0.0)
    assert set(np.unique(pf.probability)) <= {0.0, 1.0}
    assert pf.area_at_least(1.0) == pytest.approx(single.visible_area_m2)
    assert pf.positions == 1


def test_uncertainty_spreads_and_softens_the_footprint():
    tight = probable_footprint(DEM, X0, Y0, setup(), PoseUncertainty(1.0, 0.5, 0.5, 0.0), 150.0, 40, seed=1)
    loose = probable_footprint(DEM, X0, Y0, setup(), PoseUncertainty(15.0, 5.0, 5.0, 0.1), 150.0, 40, seed=1)
    assert loose.area_at_least(0.1) > 1.3 * tight.area_at_least(0.1)   # wider at low probability
    assert loose.area_at_least(0.9) < 0.7 * tight.area_at_least(0.9)   # smaller certain core
    # straight ahead, in front of the building: likely from both; far to the side: only from loose
    assert tight.probability_at(X0, Y0 + 40) > 0.9 and loose.probability_at(X0, Y0 + 40) > 0.6
    side = (X0 + 100 * math.sin(math.radians(45)), Y0 + 100 * math.cos(math.radians(45)))
    assert tight.probability_at(*side) == 0.0 and loose.probability_at(*side) > 0.0


def test_true_footprint_mostly_above_half_when_the_compass_is_off():
    """Plan test: true heading 0, recorded 12 deg off, heading_sd 10: the true footprint's cells
    have P >= 0.5 over most of their area."""
    truth = footprint(prepare(DEM, X0, Y0, 1.6, 150.0), CAM, 0.0, 0.0, polygons=False)
    pf = probable_footprint(DEM, X0, Y0, setup(12.0), PoseUncertainty(10.0, 1.0, 1.0, 0.0), 150.0, 80, seed=3)
    prep = prepare(DEM, X0, Y0, 1.6, 150.0)
    from photofootprint.footprint.compute import _frame_ok
    ok = _frame_ok(prep, CAM, 0.0, 0.0, 0.0)
    raw = np.zeros(prep.in_range.shape, bool); raw.flat[prep.cells] = ok
    vis = raw & prep.seen_for(ok)
    xs, ys = prep.window.cell_centres()
    rr, cc = np.nonzero(vis)
    p = np.array([pf.probability_at(xs[c], ys[r]) for r, c in zip(rr, cc)])
    assert (p >= 0.5).mean() > 0.6
    assert truth.visible_area_m2 > 0


def test_building_still_blocks_in_every_sample():
    pf = probable_footprint(DEM, X0, Y0, setup(), PoseUncertainty(5.0, 1.0, 1.0, 0.0), 150.0, 30, seed=2)
    assert pf.probability_at(X0, Y0 + 120) < 0.1      # behind the 10 m building


def test_no_heading_is_refused():
    with pytest.raises(ValueError):
        probable_footprint(DEM, X0, Y0, CameraSetup(CAM, None, 0, 0, 1.6, False),
                           PoseUncertainty(5, 1), 100.0, 5)


def test_for_source_sets_gross_share_and_pitch():
    assert PoseUncertainty.for_source("exif", 10, 5).p_gross == pytest.approx(0.10)
    c = PoseUncertainty.for_source("corrected_2", 0.75, 1)
    assert c.p_gross == 0 and c.pitch_sd == 0.5
