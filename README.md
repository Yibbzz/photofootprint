# PhotoFootprint

A QGIS plugin that answers **"which of my site photos shows this spot?"**

It reads the GPS position, compass heading and lens data from geotagged photos (normal and 360) and works out the ground each photo shows on an elevation model, minus whatever buildings and terrain hide. Click the map to get the photos that show that spot, best first. Click a photo to see where that spot is on the map.

**New users: read the [user guide](docs/USER-GUIDE.md).** See [BRIEF.md](BRIEF.md) for the full plan and [ARCHITECTURE.md](ARCHITECTURE.md) for how the code fits together.

## Status

In development (version 0.4.0, experimental). Milestones M3 (core features), M4 (heading correction), M5 part 1 (probable footprints) and M7 (Mapillary and reconstruction import) are in.

| Works now | Coming next |
| --- | --- |
| **Import photos**: a folder of JPEG/HEIC photos becomes a point layer, with field of view from EXIF (or a clearly marked default) | 360 viewer |
| **Import Mapillary photos** for an area, with Mapillary's reconstructed positions and directions | Testing with real photo walks |
| **Take directions from a 3D reconstruction** (OpenSfM `reconstruction.json`, COLMAP text model), placed from the photos' GPS when the model isn't georeferenced | Listing in the QGIS plugin repository |
| **Generate footprints**: the ground each photo shows, with buildings and terrain cut out | |
| **Photo panel**: view a photo, see its footprint, adjust heading and pitch live, click the photo to find that spot on the map | |
| **Find photos** at a map spot or at many points, best first, with how likely each photo really shows it | |
| **Probable footprints**: where a photo probably looks, given compass and GPS uncertainty | |
| **Correct heading** from matched points (1 to 5 or more), carried to nearby photos from the same phone | |
| **Check skyline**: correct heading and pitch from the skyline against a DSM, applied only when trusted | |
| **Footprint overlap** between pairs of photos | |

## Install

Download `photofootprint-<version>.zip` from the [releases page](https://github.com/Yibbzz/photofootprint/releases), or build it:

```bash
python3 scripts/package.py      # writes dist/photofootprint-<version>.zip
```

Releasing a version is described in [docs/PUBLISHING.md](docs/PUBLISHING.md).

In QGIS: **Plugins → Manage and Install Plugins → Install from ZIP**. Then, from the **Plugins → PhotoFootprint** menu:

1. **Import photos…** Choose your photo folder.
2. **Generate footprints…** Choose the photo layer and an elevation model. A DSM with buildings gives occlusion. In England, the Environment Agency's free 1 m LiDAR DSM works well.
3. **Photo panel.** Select a photo on the map to see it with its footprint, or press **Find photos at a map spot** and click the map.
4. **Find photos at points…** Runs the lookup for every point in a layer.

The tools are also in the Processing Toolbox under *PhotoFootprint*, so they work in batch mode and the model builder.

Requires QGIS 3.34 or later (Qt5 or Qt6). It uses only what ships with QGIS.

## Tests

```bash
python3 -m pytest
```

The camera and EXIF tests need only Python and NumPy. The import tests run inside a headless QGIS and are skipped when QGIS isn't installed. CI runs everything on QGIS 3.34 and the latest QGIS.

## Licence

GPL-3.0-or-later.
