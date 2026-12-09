from datetime import datetime, timedelta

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


def _p(key, second, make="Apple", model="iPhone 15", src="exif", heading=100.0):
    return PhotoInfo(key, make, model, datetime(2026, 11, 19, 10, 0) + timedelta(seconds=second), heading, src)


def test_neighbours_same_phone_within_window_and_only_uncorrected():
    src = _p("a", 600, src="corrected_1")
    photos = [src,
              _p("b", 610), _p("c", 550),                  # same phone, within a minute
              _p("d", 900),                                # 5 min later
              _p("e", 605, model="Pixel 8"),               # other phone
              _p("f", 601, src="corrected_2"),             # already corrected: keep
              _p("g", 602, src="manual"),                  # set by hand: keep
              _p("h", 603, heading=None)]                  # no compass
    assert [p.key for p in neighbours(src, photos)] == ["b", "c"]
    assert [p.key for p in neighbours(src, photos, window_min=10)] == ["b", "c", "d"]


def test_inferred_heading_applies_offset():
    a = _p("a", 0)
    h, source, sd = inferred_heading(_p("b", 10, heading=350.0), 15.0, a.time)
    assert h == pytest.approx(5.0) and source == "inferred" and sd == pytest.approx(6.0)
    assert inferred_heading(_p("c", 60), 15.0, a.time)[2] == pytest.approx(16.0)   # grows with the gap
    assert inferred_heading(_p("c", 60), 15.0)[2] == pytest.approx(16.0)           # no source time: full window


def test_propagate_takes_the_nearest_source_in_time():
    from datetime import datetime, timedelta
    from photofootprint.camera.uncertainty import PhotoInfo, propagate
    t0 = datetime(2026, 5, 1, 12, 0, 0)
    mk = lambda k, s, src="exif", h=100.0: PhotoInfo(k, "Apple", "iPhone 13", t0 + timedelta(seconds=s), h, src)
    a, b = mk("a", 0, "skyline"), mk("b", 50, "skyline")
    photos = [a, b, mk("n1", 10), mk("n2", 45), mk("far", 200), mk("manual", 20, "manual"),
              PhotoInfo("other", "Samsung", "S21", t0, 100.0, "exif")]
    out = propagate([(a, 10.0), (b, -20.0)], photos)
    assert set(out) == {"n1", "n2"}
    assert out["n1"][0] == 110.0 and out["n2"][0] == 80.0      # n1 nearer a, n2 nearer b
    assert out["n1"][1] == "inferred"
    assert out["n1"][2] == 6.0 and out["n2"][2] == 5.0          # sd grows with the gap (10 s, 5 s)
