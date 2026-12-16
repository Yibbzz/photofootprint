# Licence audit: can each piece be used in a commercial product? (December 2026, to confirm before any release)

Not legal advice. "Check" means: read the licence file of the exact version shipped.

## Shipped with or run by the plugin

| Component | Used for | Licence | Commercial use |
|---|---|---|---|
| PhotoFootprint (this code) | everything | GPL-3.0 | yes; any copy you give out must stay GPL with source (a QGIS plugin must be GPL anyway) |
| QGIS, GDAL, PROJ | host, rasters, CRS | GPL-2.0+ / MIT / MIT | yes |
| numpy, Pillow, OpenCV | maths, images | BSD / HPND / Apache-2.0 | yes |
| PyTorch | helper | BSD-3 | yes |
| RoMa (romatch): code and weights | auto-correct matcher | MIT | yes (an older README said non-commercial; the current one says MIT: check) |
| DINOv2 (inside RoMa) | backbone | Apache-2.0 | yes, keep the notice |
| COLMAP | photo-set reconstruction | BSD-3 | yes (check the bundled libraries of the build you ship) |
| WMM2025 coefficients | magnetic declination | public domain | yes |

## Tried in the bench, not shipped

| Component | Licence | Commercial use |
|---|---|---|
| LightGlue code | Apache-2.0 | yes |
| SuperPoint weights (Magic Leap) | non-commercial research only | **no**: use LightGlue with ALIKED (BSD-3) or DISK (Apache-2.0) instead (licences to check) |
| MASt3R / DUSt3R code and weights | CC BY-NC-SA 4.0 | **no** without a licence from Naver |
| OpenMVS (installed, not used) | AGPL-3.0 | yes, but a hosted service must publish its source |

## Data

| Data | Licence | Commercial use |
|---|---|---|
| Environment Agency lidar | Open Government Licence | yes, with attribution |
| OpenStreetMap | ODbL | yes, with attribution; derived databases share-alike |
| Mapillary photos | CC BY-SA 4.0 | yes, with attribution; share-alike |
| egenioussBench | CC BY-NC-SA 4.0 | **no**: research and the paper only |
| WRIVA | CC BY 4.0 (Maxar imagery: its own EULA) | yes for CC BY parts; check the EULA |
| Google Maps Platform (Street View, 3D Tiles) | terms forbid derived data | **no**, paid or not |

## Conclusion

The shipped plugin is clear for commercial use. The non-commercial pieces are all bench-only: SuperPoint weights,
MASt3R and egenioussBench. If LightGlue goes into the product, ship it with ALIKED or DISK, not SuperPoint.
