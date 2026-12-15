# Real photos: egenioussBench (2026-12-15)

Data: egenioussBench (Fanta-Jende et al. 2025; CC BY-NC-SA 4.0, research use; kept in ~/pf-data, not in this repo).
Braunschweig validation images (smartphone, cm ground truth). Start pose: Android position, pitch and roll;
Android heading minus the dataset-wide 105.6 deg offset (an axis-convention difference in their export, so the
remaining heading error, median 1.6 deg, is optimistic for real phones; position error 5 m is realistic).
Pipeline (bench/egen_run.py): render the reference from the start pose, RoMa matches photo <-> render, lift to 3D,
RANSAC (start-heading only, +-45 deg) + correct.solve with a 5 m GPS prior. No user clicks.

| reference rendered from | photos | heading med / p90 | position med / p90 | within 2 m & 5 deg |
|---|---|---|---|---|
| start (phone) | 80 | 1.6 / 4.6 deg | 5.1 / 6.9 m | - |
| untextured DSM (built from their mesh) | 20 | 17 / 37 | 23 / 58 | 0 % |
| orthophoto draped on DSM, walls grey | 12 | 8.8 / 28 | 7.6 / 20 | 0 % |
| **textured mesh** | **80** | **0.26 / 0.63** | **0.60 / 1.45** | **94 %** (30 % within 0.5 m & 2 deg; 100 % within 5 m & 10 deg) |

Published baselines on the 42-image test split (different split, retrieval-based, textured mesh): MeshLoc
0.97 m / 0.63 deg median, 66.67 % within 2 m & 5 deg; Vultaggio et al. 0.89 m / 0.56 deg, 69.05 %.
Not directly comparable (their test split withholds truth, and they start without our phone prior), but it
shows a phone-prior + RoMa + textured-render pipeline is at least competitive.

## Realistic compass error (textured mesh, 40 photos each)

Extra heading noise added to the start (1 sd). Sweep = render at the start heading and +-60, +-120, 180 deg and
keep the candidate with most RANSAC inliers. "Wrong" = accepted but outside 2 m & 5 deg (some only just).

| start heading error | method | within 2 m & 5 deg | accepted but wrong | left at phone pose | heading med / p90 |
|---|---|---|---|---|---|
| sd 15 (med 11.5, p90 30) | refine from phone | 36 (90 %) | 3 | 1 | 0.23 / 1.3 |
| sd 45 (med 35, p90 98) | refine from phone | 18 (45 %) | 13 | 9 | 1.2 / 107 |
| sd 45 | **sweep 6 directions** | **35 (88 %)** | 5 | 0 | **0.34 / 1.1** |

Confidence gate (accept only if inlier share >= 0.5, else keep the phone pose): wrong corrections fall to 0 / 1 /
1 but well-corrected photos also fall (36 -> 27, 18 -> 16, 35 -> 28). Inlier share of good solves is about 0.7,
of wrong ones 0.1-0.45. A strict gate is safe; a looser one keeps more good corrections. Sweep costs 6x time
(about 70 s per photo on a GTX 1660).

## Photo-to-photo (no mesh; bench/egen_p2p.py), 40 queries

References: other validation photos with their ground-truth pose, chosen by the query's phone position, excluding
its 5 sequence neighbours, heading within 60 deg of the (noisy, sd 15) phone heading. RoMa + essential matrix.

| reference distance | heading med / p90 | within 2 deg | phone start (med) |
|---|---|---|---|
| 3-10 m | 0.01 / 0.04 deg | 100 % | 9.5 deg |
| 10-25 m | 0.02 / 0.1 | 100 % | 9.5 |
| 25-50 m | 0.13 / 0.8 | 92 % | 9.5 |

Caveats: their ground truth was itself made by photogrammetry on these photos, so photo-to-photo rotations agree
with it unusually well; real references (photos corrected by hand or from a mesh) carry their own 0.5-1 deg
error, which the query inherits. Position from two reference rays did not work: along a street the rays are
nearly parallel (median 0.7 deg apart). Next: triangulate 3D points from two references with known poses and
solve the query by PnP (the standard structure-from-motion localisation, e.g. hloc).

## Photo-to-photo with position: triangulate from two references + PnP (bench/egen_p2p2.py), 40 queries

Reference pair: r1 within 3-30 m of the query's phone position, r2 2-15 m from r1, similar headings. Anchor
poses perturbed independently per reference (heading sd; pitch/roll half; horizontal position sd).
Phone start: heading 9.6 deg, position 5.4 m (median).

| anchor error | solved | heading med / p90 | position med / p90 | within 1 m & 2 deg |
|---|---|---|---|---|
| perfect | 40/40 | 0.01 / 0.1 deg | 0.04 / 0.1 m | 100 % |
| 0.5 deg / 0.5 m | 40/40 | 0.59 / 1.6 | 1.6 / 3.2 | 32 % |
| 1 deg / 1 m | 40/40 | 0.83 / 5.2 | 2.8 / 8.5 | 15 % |
| 2 deg / 2 m | 38/40 | 1.6 / 7.4 | 4.5 / 18 | 12 % |

The method itself is exact (perfect anchors: 4 cm), but anchor errors are amplified about 3x in position by the
short reference baseline (2-15 m). Heading inherits roughly the anchor error. Anchors must be good (about 0.5 deg
/ 0.5 m, e.g. from a textured mesh, not quick hand clicks) and the position should be checked against the GPS
prior; using more and wider-spaced references (a joint adjustment) should reduce the amplification.

Conclusions
- Automatic control points work on real photos when the reference has wall texture (oblique-imagery mesh).
- Untextured LiDAR, and LiDAR with an orthophoto draped on it, do not: street photos are mostly walls, which
  top-down data cannot show. In those areas the plugin falls back to skyline + guided manual points, and
  automatic correction must pass a do-no-harm gate (turn <= 45 deg, move <= 4 GPS sd) or be discarded.
- Next: the heading prior here is too good; test with realistic compass error (add 10-30 deg noise, MULTI=1),
  and tune the gate on these runs.

## The plugin's auto-correct, end to end (2026-12-15)

Same method, run through the plugin's own code: `photofootprint/auto` (helper program in WSL with the GPU,
called from Windows QGIS).

| Run | Photos | Confident (applied) | Unsure | Failed | Confident accuracy | Wrong confident (>5 deg) | Time |
|---|---|---|---|---|---|---|---|
| Helper check, phone compass (bench/egen_helper_check.py) | 20 | 19 | 1 (was right) | 0 | 0.25 deg / 0.56 m median; 95 % within 2 m & 5 deg | 0 | 13 s/photo |
| Helper check, **no heading** (search all round) | 10 | 10 | 0 | 0 | 0.20 deg / 0.72 m median; 90 % within | **1** | 69 s/photo |
| Batch tool from Windows QGIS, demo kit (EXIF from the phone pose) | 30 | 23 | 5 | 2 | 0.19 deg / 0.59 m median, max 0.75 deg / 2.1 m | 0 | 400 s for 30 |

Unsure and failed photos were left as the phone recorded them (not applied). With a compass, the gate let no
wrong correction through in 50 photos. Without a heading, 1 in 10 confident results was wrong, so the
search-all-round case needs a stricter gate: e.g. require the best direction to clearly beat the second best.

### Stricter gate for the no-heading search (rival direction), 60 photos

With no compass the helper tries 6 start headings. New rule: if another direction lands on a genuinely different
pose (> 5 deg away) with at least winner/1.5 agreeing matches, the verdict is unsure. Run: 60 validation photos
(bench/egen_helper_check.py, no heading, SHIFT 3), rule chosen with bench/rival_gate.py (design = even rows,
validate = odd rows).

| winner / rival ratio | good kept confident (of 59) | wrong confident |
|---|---|---|
| none | 51 | 1 |
| 1.2 | 50 | 1 |
| **1.5 (chosen)** | **49** | **0** |
| 2.0 | 47 | 0 |
| 3.0 | 32 | 0 |

The one wrong result (7.5 deg, 3.2 m) had a rival at 1.28x. Only one wrong case in 60, so this is a guard, not a
measured rate. Confident accuracy (before the rule): 0.26 deg / 0.56 m median, 98 % within 2 m and 5 deg; 69 s/photo.
