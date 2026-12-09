"""The plugin zip: what goes in, and the metadata checks. No QGIS."""

import os
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import package  # noqa: E402


def test_zip_holds_the_plugin_only(tmp_path):
    out = package.build(str(tmp_path))
    names = zipfile.ZipFile(out).namelist()
    assert all(n.startswith("photofootprint/") for n in names)
    for needed in ("metadata.txt", "__init__.py", "icon.png", "LICENSE", "camera/sensors.json",
                   "importer/mapillary_algorithm.py", "importer/sfm_algorithm.py"):
        assert f"photofootprint/{needed}" in names
    assert not any("__pycache__" in n or n.endswith(".pyc") or "/tests/" in n for n in names)
    assert os.path.basename(out) == f"photofootprint-{package.read_metadata()['version']}.zip"


def test_metadata_has_what_the_repository_asks_for():
    meta = package.read_metadata()
    problems = package.check(meta)
    assert problems == []
    assert meta["qgisMinimumVersion"] == "3.34" and meta["hasProcessingProvider"] == "yes"


def test_release_check_refuses_placeholders_and_wrong_tag():
    meta = dict(package.read_metadata())
    meta["email"] = "TODO"
    assert any("placeholder" in p for p in package.check(meta, release=True))
    meta["email"] = "someone@example.org"
    assert package.check(meta, release=True, tag="v" + meta["version"]) == []
    assert any("tag" in p for p in package.check(meta, release=True, tag="v9.9.9"))
