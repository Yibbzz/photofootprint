"""M4: correct a photo's heading by clicking the same spot in the photo and on the map."""

import pytest

pytest.importorskip("qgis.core")

from test_qgis_lookup import _panel, scene  # noqa: E402,F401  (fixture re-export)


def _pixel_of(dock, wx, wy):
    """Pixel where the photo shows map point (wx, wy) on the surface, at the current angles."""
    from photofootprint.camera.model import Pose, point_to_pixel
    from photofootprint.lookup.rank import camera_centre
    prep = dock._prepared()
    s = dock.current_setup()
    c = camera_centre(prep.window, prep.x, prep.y, s.height_agl)
    wz = prep.window.value_at(wx, wy)
    u, v, inside = point_to_pixel(s.camera, Pose(*c, s.heading, s.pitch, s.roll), [wx, wy, wz])
    assert inside
    return float(u), float(v)


def test_importer_writes_heading_sd(scene):
    layer, dem, feats, _ = scene
    assert feats["a.jpg"]["heading_sd"] == pytest.approx(10.0)
    assert feats["c.jpg"]["heading_sd"] is None or str(feats["c.jpg"]["heading_sd"]) == "NULL"


def test_one_point_corrects_a_wrong_heading_and_saves_it(scene):
    from qgis.core import QgsPointXY
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        layer.selectByIds([feats["a.jpg"].id()])
        true_heading = dock.heading.value()
        u, v = _pixel_of(dock, x + 10, y + 52)           # a point on the building's roof edge
        dock.heading.set_value((true_heading + 14.0) % 360)   # compass 14 degrees off
        dock.correct_button.setChecked(True)
        dock.image_clicked(u, v)
        assert dock.canvas.mapTool() is dock.pick_tool
        c = dock.control_point_on_map(QgsPointXY(x + 10, y + 52))
        assert c is not None and c.n_points == 1
        diff = (dock.heading.value() - true_heading + 180) % 360 - 180
        assert abs(diff) < 0.2
        assert "Corrected from 1 point" in dock.status.text()
        dock.correct_button.setChecked(False)
        dock.save()
        f = layer.getFeature(feats["a.jpg"].id())
        assert f["heading_source"] == "corrected_1"
        assert f["heading_sd"] == pytest.approx(1.5)
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()


def test_map_click_without_photo_click_is_refused(scene):
    from qgis.core import QgsPointXY
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        layer.selectByIds([feats["a.jpg"].id()])
        dock.correct_button.setChecked(True)
        assert dock.control_point_on_map(QgsPointXY(x, y + 30)) is None
        assert "photo first" in dock.status.text()
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()
