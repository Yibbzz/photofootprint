"""Mapillary metadata to photo records, offline. No QGIS."""

import math

import numpy as np
import pytest

from photofootprint.camera.model import rotation
from photofootprint.importer import mapillary, sfm


def _image(i, **kw):
    d = {"id": str(1000 + i), "captured_at": 1600000000000 + i * 2000, "sequence": "seqA",
         "geometry": {"type": "Point", "coordinates": [-0.12 + i * 1e-5, 51.5]},
         "computed_geometry": {"type": "Point", "coordinates": [-0.12 + i * 1e-5, 51.50001]},
         "compass_angle": 50.0, "computed_compass_angle": 62.0,
         "computed_rotation": list(sfm.rotvec(sfm.C_PLUGIN_TO_SFM @ rotation(62.0, -3.0, 1.0).T)),
         "camera_type": "perspective", "camera_parameters": [0.8, 0.0, 0.0], "make": "Acme", "model": "P1",
         "width": 4000, "height": 3000, "thumb_2048_url": f"https://example.invalid/{i}.jpg"}
    d.update(kw)
    return d


def test_reconstructed_photo_uses_computed_pose():
    r = mapillary.to_record(_image(0))
    assert r["heading_source"] == "sfm" and r["position_source"] == "sfm"
    assert r["heading"] == pytest.approx(62.0, abs=1e-6)
    assert r["pitch"] == pytest.approx(-3.0, abs=1e-6) and r["roll"] == pytest.approx(1.0, abs=1e-6)
    assert r["lat"] == pytest.approx(51.50001)
    assert r["hfov"] == pytest.approx(math.degrees(2 * math.atan(2000 / 3200)))
    assert r["datetime"] == "2020:09:13 12:26:40"
    assert any("CC BY-SA" in n for n in r["notes"])


def test_unreconstructed_photo_keeps_compass():
    r = mapillary.to_record(_image(1, computed_geometry=None, computed_compass_angle=None, computed_rotation=None))
    assert r["heading_source"] == "exif" and r["heading"] == 50.0 and r["position_source"] == "gps"
    assert r["lat"] == pytest.approx(51.5)


def test_panorama_and_missing_position():
    r = mapillary.to_record(_image(2, is_pano=True, camera_type="spherical"))
    assert r["type"] == "360" and r["hfov"] == 360.0
    assert mapillary.to_record(_image(3, geometry=None, computed_geometry=None)) is None


def test_fetch_splits_full_cells_and_drops_repeats():
    calls = []

    def get_json(url):
        calls.append(url)
        if len(calls) == 1:          # the first cell is "full": split into four
            return {"data": [_image(i) for i in range(mapillary.LIMIT)]}
        return {"data": [_image(len(calls)), _image(0)]}

    out = mapillary.fetch((-0.12, 51.5, -0.118, 51.502), get_json)
    assert len(calls) == 5
    assert len({d["id"] for d in out}) == len(out) == 5
    assert "access_token" not in calls[0]          # the token goes in a header, never the URL


def test_fetch_stops_at_max():
    out = mapillary.fetch((-0.13, 51.5, -0.11, 51.51), lambda url: {"data": [_image(i) for i in range(3)]},
                          max_images=2)
    assert len(out) == 2


def test_cells_cover_the_box():
    cs = list(mapillary.cells((0.0, 0.0, 0.012, 0.004)))
    assert len(cs) == 3 and cs[-1][2] == pytest.approx(0.012)


def test_save_thumb_and_jpeg_size(tmp_path):
    from builders import make_jpeg
    src = tmp_path / "src.jpg"
    make_jpeg(str(src), 64, 48)
    data = src.read_bytes()
    assert mapillary.jpeg_size(data) == (64, 48)
    r = mapillary.to_record(_image(4))
    got = []
    path = mapillary.save_thumb(r, str(tmp_path), lambda url: got.append(url) or data)
    assert r["width"] == 64 and r["height"] == 48 and path.endswith("mly_1004.jpg")
    mapillary.save_thumb(r, str(tmp_path), lambda url: pytest.fail("downloaded twice"))
    assert len(got) == 1
    with pytest.raises(ValueError):
        mapillary.save_thumb(mapillary.to_record(_image(5)), str(tmp_path), lambda url: b"<html>")
