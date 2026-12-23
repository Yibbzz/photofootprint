from photofootprint.camera.attention import needs_attention


def test_trusted_headings_need_nothing():
    for s in ("corrected_1", "corrected_2", "skyline", "sfm", "auto_mesh", "auto_photos"):
        assert needs_attention(dict(heading=10.0, heading_source=s, auto_verdict="unsure")) is None


def test_compass_unsure_failed_and_missing_need_a_person():
    assert "compass" in needs_attention(dict(heading=10.0, heading_source="exif"))
    assert "unsure" in needs_attention(dict(heading=10.0, heading_source="exif", auto_verdict="unsure", auto_reason="r"))
    assert "(r)" in needs_attention(dict(heading=10.0, heading_source="exif", auto_verdict="failed", auto_reason="r"))
    assert "no heading" in needs_attention(dict(heading=None, heading_source="NULL"))
