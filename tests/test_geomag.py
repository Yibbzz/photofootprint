import pytest

from builders import make_jpeg, standard_tiff
from photofootprint.geomag import declination
from photofootprint.importer.scan import build_record


@pytest.mark.parametrize("lat, lon, expected", [
    (-41.29, 174.78, 23.2),    # Wellington
    (51.51, -0.13, 1.1),       # London
    (39.17, -76.85, -10.8),    # Maryland
    (52.27, 10.52, 4.3),       # Braunschweig
])
def test_declination_wmm2025(lat, lon, expected):
    assert declination(lat, lon, 2026.0) == pytest.approx(expected, abs=0.3)


def test_magnetic_heading_is_turned_to_true_north(tmp_path):
    p = make_jpeg(tmp_path / "m.jpg", tiff=standard_tiff(lat=-41.29, lon=174.78, heading=100.0, heading_ref="M",
                                                         make="samsung", model="SM-S911B"))
    r = build_record(str(p))
    assert r.heading == pytest.approx(123.2, abs=0.3) and r.heading_ref == "T"
    assert any("magnetic" in n and "+23" in n for n in r.notes)


def test_true_heading_is_unchanged(tmp_path):
    p = make_jpeg(tmp_path / "t.jpg", tiff=standard_tiff(lat=-41.29, lon=174.78, heading=100.0))
    r = build_record(str(p))
    assert r.heading == pytest.approx(100.0) and not any("magnetic" in n for n in r.notes)
