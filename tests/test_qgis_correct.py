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
    assert feats["a.jpg"]["heading_sd"] == pytest.approx(14.0)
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


@pytest.fixture
def sequence(qgis_app, tmp_path):
    """Four photos: a (corrected later), b 20 s after a, c 5 min after, d from another phone."""
    import processing
    from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer
    from builders import make_real_jpeg, standard_tiff
    from test_qgis_footprints import write_dem
    lat, lon = 51.5007, -0.1246
    d = tmp_path / "seq"
    d.mkdir()
    for name, t, heading, model, err in (
            ("a", "10:30:00", 0.0, "iPhone 15", 4.0), ("b", "10:30:20", 10.0, "iPhone 15", None),
            ("c", "10:35:00", 20.0, "iPhone 15", None), ("d", "10:30:10", 30.0, "Pixel 8", None)):
        make_real_jpeg(str(d / f"{name}.jpg"), 400, 300, standard_tiff(
            lat=lat, lon=lon, heading=heading, model=model, gps_error=err, time=f"2026:11:14 {t}"))
    gpkg = str(tmp_path / "seq.gpkg")
    processing.run("photofootprint:importphotos", {"FOLDER": str(d), "CRS": "EPSG:27700", "OUTPUT": gpkg})
    layer = QgsVectorLayer(gpkg, "seq", "ogr")
    feats = {f["path"].replace("\\", "/").split("/")[-1][0]: f for f in layer.getFeatures()}
    x, y = feats["a"]["x"], feats["a"]["y"]
    dem = QgsRasterLayer(write_dem(str(tmp_path / "dsm2.tif"), x, y), "dsm2")
    QgsProject.instance().addMapLayers([layer, dem])
    yield layer, dem, feats, (x, y)
    QgsProject.instance().removeAllMapLayers()


def test_import_records_position_uncertainty(sequence):
    _, _, feats, _ = sequence
    assert feats["a"]["position_sd"] == pytest.approx(4.0) and feats["a"]["position_source"] == "exif_error"
    assert feats["b"]["position_sd"] == pytest.approx(2.0) and feats["b"]["position_source"] == "default"
    assert feats["a"]["heading_exif"] == pytest.approx(0.0)


def test_apply_correction_to_nearby_photos_from_the_same_phone(sequence):
    from qgis.core import edit
    layer, dem, feats, (x, y) = sequence
    a = feats["a"].id()
    with edit(layer):                                   # as if a's heading was corrected to 12
        for name, value in (("heading", 12.0), ("heading_source", "corrected_1"), ("heading_sd", 1.5)):
            layer.changeAttributeValue(a, layer.fields().indexOf(name), value)
    dock, canvas = _panel(layer, dem, x, y)
    try:
        layer.selectByIds([a])
        assert dock.apply_button.isEnabled()
        changed = dock.apply_to_neighbours()
        assert changed == [feats["b"].id()]
        b = layer.getFeature(feats["b"].id())
        assert b["heading"] == pytest.approx(22.0) and b["heading_source"] == "inferred"
        assert b["heading_sd"] == pytest.approx(8.0)       # 4 + 0.2 x 20 s
        assert layer.getFeature(feats["c"].id())["heading_source"] == "exif"     # 5 min later
        assert layer.getFeature(feats["d"].id())["heading_source"] == "exif"     # other phone
        layer.selectByIds([feats["b"].id()])
        assert not dock.apply_button.isEnabled()        # inferred photos don't spread further
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()


def test_three_points_move_the_camera_and_save_the_new_position(scene):
    from qgis.core import QgsPointXY
    from photofootprint.camera.model import Pose, point_to_pixel
    from photofootprint.lookup.rank import camera_centre
    layer, dem, feats, (x, y) = scene
    dock, canvas = _panel(layer, dem, x, y)
    try:
        layer.selectByIds([feats['a.jpg'].id()])
        prep = dock._prepared()
        s = dock.current_setup()
        true_c = camera_centre(prep.window, x + 3.0, y, s.height_agl)     # really 3 m east of the GPS fix
        spots = [(x - 12, y + 50), (x + 12, y + 50), (x, y + 30), (x - 6, y + 20)]
        dock.correct_button.setChecked(True)
        for wx, wy in spots:
            wz = prep.window.value_at(wx, wy)
            u, v, inside = point_to_pixel(s.camera, Pose(*true_c, s.heading, s.pitch, s.roll), [wx, wy, wz])
            assert inside
            dock.image_clicked(float(u), float(v))
            c = dock.control_point_on_map(QgsPointXY(wx, wy))
            assert c is not None
        assert c.position_solved and abs(c.x - (x + 3.0)) < 1.0 and abs(c.y - y) < 1.0
        assert 'camera moved' in dock.status.text() and 'Points: 4/5' in dock.status.text()
        dock.correct_button.setChecked(False)
        dock.save()
        f = layer.getFeature(feats['a.jpg'].id())
        assert f.geometry().asPoint().x() == pytest.approx(x + 3.0, abs=1.0)
        assert f['position_source'] == 'corrected' and f['position_sd'] < 8.0
        assert f['x'] == pytest.approx(f.geometry().asPoint().x()) and f['y'] == pytest.approx(f.geometry().asPoint().y())
    finally:
        dock.cleanup()
        dock.deleteLater()
        canvas.deleteLater()


def test_point_advice_says_what_each_count_corrects():
    from photofootprint.ui.footprint_dock import point_advice
    assert 'not where it' in point_advice(1)
    assert '3/5' in point_advice(3) and '2 more' in point_advice(3)
    assert 'position corrected' in point_advice(5) and 'position corrected' in point_advice(7)


def test_check_text_names_the_suspect_and_the_move_warning():
    from photofootprint.camera.correct import PointCheck
    from photofootprint.ui.footprint_dock import check_text
    t = check_text(PointCheck((0.2, 3.1, 0.3, 0.2), 1, True, (0.9, 0.1, 0.8, 0.9)), 5.0)
    assert "2: 3.1° (suspect)" in t and "Point 2 looks like a wrong match" in t and "Warning" in t
    assert check_text(PointCheck((0.2, 0.3, 0.2, 0.2), None, False), 5.0).count("suspect") == 0
    assert check_text(None) == ""


def test_point_advice_asks_for_near_and_far():
    from photofootprint.ui.footprint_dock import point_advice
    assert 'near point' in point_advice(2, [120.0, 150.0])
    assert 'far point' in point_advice(2, [20.0, 40.0])
    both = point_advice(5, [20.0, 30.0, 120.0, 140.0, 70.0])
    assert 'Add a near point' not in both and 'Add a far point' not in both and 'about 1°' in both
    assert 'typical' not in point_advice(2, [20.0, 120.0])
