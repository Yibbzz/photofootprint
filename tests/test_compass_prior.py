"""The compass prior in the single-photo direction choice (Paper G model; K2 tests 33-34)."""
import math
from dataclasses import dataclass
from photofootprint.auto import gate


@dataclass
class C:
    heading: float
    heading_change: float = 0.0


def cand(h, n_inl, n=100):
    return (h, C(h), list(range(n_inl)), n)


def test_prior_is_heavy_tailed():
    assert gate.compass_log_prior(0) > gate.compass_log_prior(30) > gate.compass_log_prior(90)
    # the uniform floor: 90 and 180 degrees off are about equally likely, and not impossible
    assert abs(gate.compass_log_prior(90) - gate.compass_log_prior(180)) < 0.01
    assert math.isfinite(gate.compass_log_prior(180))


def test_equal_fit_keeps_the_compass_side():
    r = gate.judge([cand(100.0, 60), cand(280.0, 60)], phone_heading=98.0)
    assert abs(gate.wrap(r.correction.heading - 100.0)) < 1e-6


def test_clearly_better_far_direction_wins():
    # a grossly wrong compass: the opposite direction finds many more agreeing matches
    r = gate.judge([cand(10.0, 30), cand(190.0, 80)], phone_heading=10.0)
    assert abs(gate.wrap(r.correction.heading - 190.0)) < 1e-6


def test_small_edge_far_away_does_not_win():
    # a few more matches 180 deg away are not enough against a good compass
    r = gate.judge([cand(10.0, 60), cand(190.0, 65)], phone_heading=10.0)
    assert abs(gate.wrap(r.correction.heading - 10.0)) < 1e-6


def test_no_compass_is_unchanged():
    r = gate.judge([cand(10.0, 60), cand(190.0, 65)], phone_heading=None)
    assert abs(gate.wrap(r.correction.heading - 190.0)) < 1e-6
