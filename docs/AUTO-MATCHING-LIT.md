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
