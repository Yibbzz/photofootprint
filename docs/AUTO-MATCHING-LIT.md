# Automatic control points: literature and code check (2026-12-15)

Question: can the plugin find photo-to-map point matches itself, so users never click? First pass from web
searches; abstracts and READMEs read, most full papers not yet. Licences must be confirmed at source.

## What exists

| Line of work | Examples | What it matches | Relevance |
|---|---|---|---|
| Photo to 2D map | OrienterNet (Sarlin et al., CVPR 2023); MapLocNet | Photo to OpenStreetMap (bird's-eye features) | Direct competitor to the "no clicks" idea for position and heading. Code public; README mirror lists model and weights CC-BY-NC (non-commercial): confirm at github.com/facebookresearch/OrienterNet. |
| Photo to city model | Loeper, Gerke, Fanta-Jende, ISPRS 2024 and 2026 | Smartphone photo to textureless LoD2/CityGML renders (lines, semantic masks + matchers such as LoFTR, MINIMA-RoMa) | Closest to our pipeline (render the model, match to the photo). Results not yet read. |
| Photo to city mesh | MeshVPR (ECCV 2024); ISPRS 2024 aerial-mesh localisation; egenioussBench (2025-26) | Photo to rendered aerial meshes | Render-to-real gap is large for retrieval, smaller for local features. egenioussBench has smartphone photos with cm ground truth: a possible test set. |
| Photo to building outlines | Armagan et al., BMVC 2017 | Segmented facade edges to 2D building map, minimal solvers | Old but same idea, street level. |
| Photo to LiDAR point cloud | LCD (2020), DeepI2P (2021), 2D3D-MATR (2023), FreeReg (uses monocular depth), I2PNet, 2025 point-pixel matching | Learned 2D-3D descriptors | Mostly driving datasets (KITTI, nuScenes) with a LiDAR on the car; not airborne DSM. |
| Aerial image to DSM | 2D orthogonal corners (LLNL); Mastin et al. 2009 | Building corners in image and DSM | Aerial, not street level. |

## Building blocks and licences (as found; confirm before shipping)

- Matchers: LightGlue Apache-2.0; RoMa code MIT (uses DINOv2, Apache-2.0); SuperPoint restrictive (avoid;
  ALIKED BSD-3 is the usual swap).
- Monocular depth: Depth Anything V2 Small Apache-2.0; Base/Large/Giant CC-BY-NC. MoGe code MIT, weights to check.
- OrienterNet: CC-BY-NC per mirror (research use only unless confirmed otherwise).

## Reading

- Not new: matching photos to city models/meshes and to OSM is an active research area (2023-2026).
- Apparently open: existing photos with poor metadata, matched to national airborne LiDAR DSMs (not driving LiDAR,
  not CityGML), producing a pose with honest uncertainty, inside GIS, plus coverage/footprint products.
- Practical route: render the DSM from the rough pose (bench/render.py already does), match photo to render with
  a permissive matcher (LightGlue+ALIKED, RoMa) and/or depth/segmentation edges, then the existing solver with a
  robust outlier check (round 6). OrienterNet is a strong baseline to compare against (research use).
- To read next: Loeper 2026 results; egenioussBench (data licence, whether it is UK/usable); MeshVPR local-feature
  findings.

## Read in full (2026-12-15)

**Vultaggio, Fanta-Jende, Schörghuber, Kern, Gerke 2024, "Investigating Visual Localization Using Geospatial
Meshes" (ISPRS, CC BY 4.0).** Smartphone photos against a textured city mesh from aerial oblique imagery.
Pipeline: render views along OSM roads; retrieve similar renders (global descriptors); filter by the phone's GNSS;
match query to render; lift matches to 3D with the rendered depth; PnP + RANSAC; refine by re-rendering.
Matchers compared: SIFT+LightGlue, XFeat+LG, SuperPoint+LG, eLoFTR, RoMa. Best rows: RoMa 29.14 / 73.44 / 79.08 %
within (0.5 m, 2°) / (2 m, 5°) / (5 m, 10°), median 0.84 m / 0.93°... (Table 2 columns as printed); eLoFTR
similar and about 4x faster. SIFT far worse (median ~2 m). About 20-30 % of photos still fail beyond 5 m / 10°.

**egenioussBench (Fanta-Jende, Vultaggio, Kern, Loeper, Gerke 2025, CC BY 4.0 paper).** Braunschweig (DE).
Reference: airborne-image mesh (7.5 cm GSD) and CityGML LoD2. Queries: smartphone rigidly mounted to an INS;
ground truth by PPK + SfM bundle adjustment with GCPs (check-point error about 10 cm). 42 test images (ground
truth withheld, public leaderboard) + 412 sequential validation images with poses. Baselines (SuperPoint
features): MeshLoc 19.05 / 66.67 / 76.19 %, median 0.97 m, 0.63°; their method 19.05 / 69.05 / 78.57 %, 0.89 m,
0.56°, 41 s per image. Data and code: github.com/fratopa/egenioussBench, egeniouss.eu (data licence not stated in
the paper: check). Their stated open problems include "robust cross-domain correspondence between real images
and texture-less or low-detail geometric models (e.g. LoD2)" and "retrieval and initialisation strategies that
exploit weak priors": exactly the untextured-LiDAR + phone-prior case.

### What this means for PhotoFootprint
- Reuse: their pipeline shape (render from the GNSS prior, dense matcher, lift to 3D, robust PnP, re-render
  refine) is the one our prototype follows; RoMa (MIT) or eLoFTR are the matchers to use, not SIFT.
- State of the art with a *textured* mesh: about 0.9 m / 0.6° median but 20-25 % failures. UK national LiDAR is
  untextured (closer to their LoD2 open problem), so expect harder matching; possible aids: orthophoto draped on
  the DSM for texture, depth/edge matching, skyline.
- Not covered by them: uncertainty per photo, footprints/coverage, GIS workflow, existing photo archives.
- egenioussBench licence (checked 2026-12-15): data CC BY-NC-SA 4.0 (Zenodo 10.5281/zenodo.17644019, one 676.5 MB
  .7z, no registration); code GPL-3.0. Fine for research evaluation and reporting results with attribution; not
  for training a commercial model or shipping derived data in a paid product. Poses in UTM (zone not stated;
  Braunschweig is 32N), Pix4D camera convention; images 960x1280. Leaderboard by email (egeniouss@ait.ac.at);
  the stated deadline (Nov 2026) has passed.
- egenioussBench's 412 validation images (licence allows research use) are a ready real test set with cm truth:
  build a DSM from their mesh and run our pipeline. Could also enter the leaderboard.

## Sources
- https://arxiv.org/abs/2304.02009 (OrienterNet); https://huggingface.co/spaces/wangerniu/MapLocNet/blame/main/README.md
- https://isprs-archives.copernicus.org/articles/XLIX-B4-2026/407/2026/ (Loeper 2026)
- https://isprs-archives.copernicus.org/articles/XLVIII-2-W8-2024/311/2024/ (Loeper 2024)
- https://arxiv.org/html/2406.02776v1 (MeshVPR)
- https://isprs-archives.copernicus.org/articles/XLVIII-2-W8-2024/447/2024/isprs-archives-XLVIII-2-W8-2024-447-2024.pdf
- https://isprs-archives.copernicus.org/articles/XLVIII-1-W6-2025/75/2025/isprs-archives-XLVIII-1-W6-2025-75-2025.pdf (egenioussBench)
- https://vincentlepetit.github.io/files/papers/comp_armagan_bmvc17.pdf
- https://arxiv.org/pdf/2310.03420 (FreeReg); https://github.com/hkust-vgd/lcd; https://arxiv.org/pdf/2506.22784
- https://www.osti.gov/servlets/purl/1132031; https://people.csail.mit.edu/fisher/publications/papers/mastin09cvpr.pdf
- https://github.com/DepthAnything/Depth-Anything-V2; https://arxiv.org/html/2507.02546v1 (MoGe-2)
- https://github.com/Parskatt/roma; https://ar5iv.labs.arxiv.org/html/2306.13643 (LightGlue)
