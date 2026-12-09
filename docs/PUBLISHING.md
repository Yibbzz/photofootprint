# Releasing PhotoFootprint

## Before the first release to the QGIS plugin repository

1. **Contact email.** `email=` in `photofootprint/metadata.txt` must be a real address: the plugin repository shows it to the QGIS team, though not to the public. The release build refuses to run while it says `TODO`.
2. **OSGeo account.** Uploading to [plugins.qgis.org](https://plugins.qgis.org) needs a free OSGeo ID (sign up at id.osgeo.org).
3. **First upload by hand.** Log in at plugins.qgis.org → *Upload a plugin*, and choose the zip from step 3 below. The QGIS team reviews new plugins, usually within a few days. While `experimental=True`, users see it only after ticking *Show also experimental plugins*.
4. **Optional: automatic uploads.** Add repository secrets `OSGEO_USERNAME` and `OSGEO_PASSWORD` (GitHub → Settings → Secrets and variables → Actions). Tagged releases are then uploaded for you.

## Each release

1. Raise `version=` in `photofootprint/metadata.txt`, and add a line at the top of `changelog=`.
2. Check that everything passes: `python3 -m pytest` (CI runs it on QGIS 3.34 and the latest QGIS).
3. Build and check the zip locally: `python3 scripts/package.py --release`. Install it from the zip in a clean QGIS profile and try a few tools.
4. Tag and push: `git tag v0.4.0 && git push origin v0.4.0`. The *release* workflow builds the zip, attaches it to a GitHub release, and uploads it to plugins.qgis.org when the secrets are set.

## What the repository checks, and how this plugin meets it

| Requirement | Here |
|---|---|
| Zip with one top-level folder named like the plugin | `photofootprint/` (built by `scripts/package.py`) |
| `metadata.txt` with name, description, about, version, QGIS version, author, email, repository, tracker | Checked by `scripts/package.py` and `tests/test_package.py` |
| An icon | `photofootprint/icon.png` (drawn by `scripts/make_icon.py`) |
| A licence compatible with QGIS (GPL 2 or later) | GPL-3.0-or-later; `LICENSE` is copied into the zip |
| No compiled files or binaries | `.pyc` and caches are left out; the plugin is pure Python plus NumPy and GDAL, which come with QGIS |
| No bundled third-party data | No photos or Mapillary data are included. Mapillary images are only ever downloaded by the user, with their own token |
