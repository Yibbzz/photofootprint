from datetime import datetime

import pytest

from photofootprint.camera.uncertainty import (
    DEFAULT_POSITION_SD_M, PhotoInfo, heading_offset, inferred_heading, neighbours, parse_time,
    position_sd,
)


def test_position_sd_prefers_the_phones_own_error_then_dop_then_default():
    assert position_sd(4.2, 1.0) == (4.2, "exif_error")
    assert position_sd(None, 1.6) == (8.0, "exif_dop")
    assert position_sd(0, None) == (DEFAULT_POSITION_SD_M, "default")
    assert position_sd(0.1, None)[0] == 1.0          # clamped to a sane range
    assert position_sd(None, 99.0)[0] == 100.0


def test_parse_time_drops_offset_and_rejects_junk():
    assert parse_time("2026-11-19T10:27:52+01:00") == datetime(2026, 11, 19, 10, 27, 52)
    assert parse_time("NULL") is None and parse_time(None) is None and parse_time("yesterday") is None


def test_heading_offset_wraps():
    assert heading_offset(5.0, 355.0) == pytest.approx(10.0)
    assert heading_offset(350.0, 10.0) == pytest.approx(-20.0)


def _p(key, minute, make="Apple", model="iPhone 15", src="exif", heading=100.0):
    return PhotoInfo(key, make, model, datetime(2026, 11, 19, 10, minute), heading, src)


def test_neighbours_same_phone_within_window_and_only_uncorrected():
    src = _p("a", 20, src="corrected_1")
    photos = [src,
              _p("b", 25), _p("c", 29),                    # same phone, within 10 min
              _p("d", 35),                                 # 15 min later
              _p("e", 22, model="Pixel 8"),                # other phone
              _p("f", 21, src="corrected_2"),              # already corrected: keep
              _p("g", 23, src="manual"),                   # set by hand: keep
              _p("h", 24, heading=None)]                   # no compass
    assert [p.key for p in neighbours(src, photos)] == ["b", "c"]
    assert [p.key for p in neighbours(src, photos, window_min=20)] == ["b", "c", "d"]


def test_inferred_heading_applies_offset():
    h, source, sd = inferred_heading(_p("b", 25, heading=350.0), 15.0)
    assert h == pytest.approx(5.0) and source == "inferred" and sd == 6.0
