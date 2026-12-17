# Ideas from the research review: first tests (2026-12-15/16)

Ideas from an outside review of the project's gaps. Each was given a cheap test on data we already have. All
numbers are small samples.

## 1. Spreading a position fix to photos taken just before or after (idea 9)

If phone GPS errors drift slowly, a corrected position could carry over to time-neighbours, as heading does.

- **WRIVA A01 cannot test this.** Its "phone GPS" errors are uncorrelated even between photos under 5 s apart
  (correlation 0.02 east and north over 644 pairs). They are zero-mean with a 4-5 m spread, so they look like
  independent simulated noise per photo; the GPS heights scatter by about 17 m too. The WRIVA position results
  remain a fair test of starting from about 6 m off, but not of real GPS behaviour over time.
- **Mapillary Wellington (33,112 real phone photos, GPS vs Mapillary's computed position):**

| time gap | error left after carrying a perfect fix | GPS alone | better than GPS |
|---|---|---|---|
| 0-5 s | 1.30 m | 2.95 m | 69 % |
| 5-15 s | 2.60 m | 2.79 m | 50 % |
| 15-60 s | 3.57 m | 2.78 m | 38 % |
| 1-5 min | 4.45 m | 2.76 m | 31 % |

Phone GPS error is correlated only over a few seconds, unlike compass error. Carrying a position fix helps only
for photos within about 5 s (bursts), and hurts beyond about 15 s. Caveat: Mapillary's computed positions have
their own correlated error.

## 2. Heading from building edges vs mapped wall directions (idea 1; bench/egen_vp.py)

No matcher, no reference photos, CPU only.
- Straight segments (OpenCV LSD) in the undistorted photo, with the phone's pitch and roll, give horizontal
  directions relative to the camera.
- The heading that best lines them up (modulo 180 deg) with LoD2 wall directions near the phone's GPS position
  wins.
- Search: compass +- 40 deg. Gate: the best heading's score with no rival above RIVAL of it, more than 4 deg away.

egenioussBench, 80 validation photos. Compass: truth + N(0, 15 deg) for 90 %, uniform for 10 % (median 12 deg
off, 10 photos more than 40 deg off).

| gate (rival at most) | kept | median | within 2 deg | wrong (> 5 deg) |
|---|---|---|---|---|
| 0.9 | 73 | 1.66 | 55 % | 14 |
| 0.6 | 35 | 0.62 | 69 % | 5 |
| 0.5 | 27 | 0.50 | 74 % | 4 |
| 0.6, compass within 40 deg (70 photos) | 31 | **0.48** | | **1 (5.5 deg)** |

Four of the five wrong answers at 0.6 started 108-174 deg off. They snapped to a wall direction 90 or 180 deg
away: rectangular buildings repeat every 90 deg, so this cue cannot catch a grossly wrong compass by itself.
**Use:** a refinement for a compass that is roughly right. It needs a second, independent cue (skyline, mesh,
photo-to-photo, or a visibility check against the elevation model) to rule out 90/180 deg errors before it may
apply anything. Licence-clean, milliseconds per photo, works where only a building map exists (LoD2 or OSM).

### Can the skyline settle the 90/180 deg ambiguity? (SKY=1)

For each edge answer, the four headings 90 deg apart are scored by skyline agreement with the elevation model
(columns within 1 deg, shift up to 3 deg, at least 8 columns). The best one is taken if it beats the second by
0.15. All 80 photos, including the heavy-tailed compass errors:

| gate | kept | median | wrong (> 5 deg) |
|---|---|---|---|
| rival <= 0.6, skyline clear | 16 | 1.29 | 4 |
| rival <= 1.0, skyline clear | 34 | 1.86 | 13 |

Of the 10 photos whose compass was more than 40 deg off, the skyline chose an answer for 6, and 4 were right. On
these narrow streets the skyline is too weak to make the edge method safe on its own (46 of 80 had no clear
vote). Not a usable gate. Another independent cue is still needed: the mesh, photo-to-photo, or matching to the
elevation model's depth.
(Bug found on the way: undistorted photos have black top corners, which hide the sky from the skyline detector.
The plugin's skyline check reads the photo as shot, so it is not affected.)

## 3. Structure in real compass errors (idea 10; Mapillary Wellington, 33,482 phone photos)

Compass minus Mapillary's computed heading. Median error 16.8 deg; 25.7 % are more than 45 deg off.
- **Clusters at 90 and 180 deg:** of the errors over 45 deg, 36 % lie within 10 deg of +-90 or 180 (22 % if they
  were spread evenly). The biggest cluster is at -90 deg (1,540 photos within 10 deg, about twice the
  neighbouring bins), probably phones held sideways with the orientation not applied.
- **Large differences between phone makes:** median error by make (300 photos or more) runs from 5.0 to 50.1
  deg; the share over 45 deg runs from 5 % to 55 %.

Use: the all-round search should try the compass, then -90, +90 and 180 deg, before even 60 deg steps. Heading
uncertainty should come per phone model and be updated from the user's own corrected photos, not one 14 deg
value for all.

## 4. Magnetic headings (found during idea 10)

Samsung phones write GPSImgDirectionRef = M (magnetic). The importer used them as true north, a fixed error of
the local declination (about 23 deg in Wellington). Fixed in 4c3595f (WMM2025).

Signed median error by make (errors within +-45 deg): most makes are within 3 deg of zero, but LG devices show a
steady **+19.7 deg bias** (3,940 photos). It is not magnetic, which would read about -23 deg here. Samsung photos
via Mapillary read -3.3 deg, so the Mapillary app already writes true headings. A per-device bias, learned from
the user's own corrected photos, would remove such an offset outright, not just widen the uncertainty.

## 5. Ground in the photo vs an orthophoto (idea 7; bench/egen_bev.py): does not work here

The photo's ground was warped to a top-down view from the rough pose. Photo rays were cast into the elevation
model and only those landing on open ground were kept; a first version that warped ground cells into the photo
filled them with walls and sky from buildings in front. The top-down view was matched with RoMa to the
orthophoto (pf/ortho.tif, rendered top-down from the city mesh, 0.25 m), then PnP.

| grid | photos | answered | result |
|---|---|---|---|
| 40 m at 0.1 m, centred 16 m ahead | 8 | 2 | both tens of metres off |
| 20 m at 0.05 m, centred 8 m ahead | 20 | 2 | both wrong (40 m, 2.5 km) |

Phone photos taken at eye level along a street see a thin wedge of near ground at a grazing angle, often covered
by parked cars. That is too little for matching against an aerial view. Same conclusion as for the
orthophoto-draped elevation model earlier: top-down references do not work for street-level phone photos.
Dropped.

### Building edges on all 412 egenioussBench photos (larger sample)

| gate | kept | median | within 2 deg | wrong (> 5 deg) |
|---|---|---|---|---|
| rival <= 0.6, all compasses | 218 of 412 | 0.89 | 72 % | 33 |
| rival <= 0.5, all compasses | 147 | 0.76 | 77 % | 21 |
| rival <= 0.6, compass within 40 deg (375) | 196 | 0.79 | | **12 (6 %)** |

The 80-photo sample (1 wrong) was lucky. On its own the edge method gets about 6 % wrong even when the compass is
roughly right, so it may not apply anything alone. It is a useful independent vote, for example to confirm a
photo-to-photo or mesh answer, or to choose between rival headings in the all-round search.

## Summary of this round

| idea | verdict |
|---|---|
| position from earlier photos + elevation model | **works**: in the plugin; 100 WRIVA photos, 68 moved to 0.61 m median from 5.7 m GPS, 0 wrong headings |
| magnetic headings (Samsung) | **bug fixed**: WMM2025 declination at import |
| lens distortion in photo matching | **matters**: strict-rule position 0.45 -> 0.36 m, heading 0.87 -> 0.34 deg |
| spreading a position fix over time | only within about 5 s (real phone GPS); WRIVA GPS is simulated noise |
| compass error structure | clusters at -90/+90/180; per-make bias (LG +19.7 deg): try those directions first, learn per device |
| building edges vs LoD2 walls | 0.8 deg median where it answers, but 6 % wrong alone: a vote, not a corrector |
| skyline to settle 90/180 deg | too weak on narrow streets |
| ground vs orthophoto | does not work for street-level photos |

Not tested (need installs or more days): monocular metric depth matched to the elevation model (Depth Anything 3,
licence to verify), multi-view models (MapAnything Apache variant), a session-wide joint adjustment, and
semantic render-and-compare.

## 6. Per-phone compass offset on a real portrait walk: no steady offset to learn

16 hand-corrected photos from one Samsung phone (95-photo walk, all portrait). The compass error (corrected minus
recorded) ranged from -110 to +133 deg: median +32, sd 72. Two photos 2 s apart differed by 182 deg. A per-device
offset cannot be learnt from this. The likely cause: Android works out azimuth from the phone's top edge, which
points at the sky when the phone is held upright for a portrait photo. Field advice added to the user guide:
landscape, or tilt the phone slightly down. Photo-to-photo on the same walk: 0 confident, 3 unsure of 79. Only 7
photos had a reference within 30 m facing within 60 deg, because the walk rarely looked at the same thing twice.

## 7. Claude picking the points by eye (bench/egen_vlm_prep.py, egen_vlm_solve.py)

Claude was shown 10 egenioussBench photos (undistorted, with a pixel grid) and a 100 m orthophoto of each spot (metre
grid, phone position and compass arrow). It picked matching points without seeing the true pose; they were then
solved with the plugin's point solver and scored against the truth.

| photos | heading after | position |
|---|---|---|
| 8 along a straight street (one point: the street's vanishing direction vs the line of parked cars) | 0.1-0.7 deg | not solved (1 point) |
| 2 at a tram junction (one point: a building corner about 40 m away) | 7.6 and 8.2 deg (from 14 and 17) | not solved |
| all 10 | median 0.4 deg, 80 % within 2 deg, worst 8.2 | |

Straight streets are easy: the vanishing direction against the line of the street on the map gives the heading
within a degree. Recognising a specific building corner across views was much rougher: half the error was removed,
but the result was still 8 deg off. Caveats: a small sample, 8 of 10 on one street, and those 8 started within 5 deg.
Only single points were picked, so positions were not corrected. A useful fallback for photos looking along a street.
It is not a general solution, and it costs several image views per photo.

## 8. Moving phone positions out of buildings (bench/egen_unbuild.py): no gain

A building cell is DSM > ground + 2.5 m and smooth (3x3 sd < ROUGH; ground = 25 m moving minimum of the DSM).
A photo inside a building moves to the nearest open cell within 15 m. On 412 egenioussBench Android positions
(median error 5.3 m), only 4-9 positions were inside a building. Moving them made 4 worse and at most 2 better.
Phone position errors here run mostly along the street, not into buildings. Nearest open ground is often not where
the photographer stood. On a real portrait walk in Reading, 22 of 95 positions were over something taller than
2.5 m (buildings or street trees; no building outlines to separate them). Wrong-side-of-the-road and along-street
errors need evidence from the photo: 5+ points, photo-to-photo with an elevation model, or structure from motion.

## 9. Trying +-90 and 180 deg when the compass start fails (mesh auto-correct): works, now in the helper

When a photo with a usable compass gets no confident answer from its own heading, the helper also starts from
heading +90, -90 and 180, and judges all four with the existing rival rule (helper.py, gate.GROSS_DIRECTIONS).
egenioussBench, 40 photos, 22 given a gross compass error (bench/egen_helper_check.py, GROSS=0.5):

| | gross-error photos (22) | clean photos (18) |
|---|---|---|
| without the sweep | 0 confident; 11 unsure, all wrong (median 160 deg off); 11 failed | 14 confident, 0 wrong |
| **with the sweep** | **17 confident, 0 wrong** (0.21 deg, 0.55 m); 5 unsure, all right | 14 confident, 0 wrong (unchanged) |

Cost: only photos that fail the first try run four times (median 41 s per photo in this mix, half of them gross).
Not yet tested on real phone gross errors.

## 10. Automatic pipeline: structure from motion + GPS + DSM (egenioussBench, all 412 validation photos)

COLMAP 4.2 (GPU SIFT, sequential matching with overlap 20, about 25 min): **all 412 photos in one model**, 217k
points. Placed on the map with the plugin's importer.sfm.align (2D similarity to the phones' GPS, outliers left out).
Scored against the ground truth (bench/sfm_score.py, sfm_dsm_fit.py, sfm_icp.py; tools/sfm_egen.sh):

| placement | heading median (p90) | position median (p90) |
|---|---|---|
| phone compass and GPS as recorded | 1.6 (5.2) deg | 5.32 (7.06) m |
| block fitted to the phones' GPS | 2.54 (2.87) | 4.68 (7.54) |
| + DSM grid search for shift/turn | 0.29 (0.62) | 7.38 (8.79) |
| + DSM 3D ICP, rigid | 0.80 (1.13) | 3.74 (5.24) |
| *block fitted to the true positions (floor)* | | *0.12 (0.48)* |

- The block's internal geometry is excellent: placed right, every photo would be within 0.12 m (median).
- The phones' GPS here shares a common bias (fit residual 1.1 m, yet 4.7 m from the truth, scale 2.4 % off), so
  averaging GPS cannot remove it.
- The DSM fixes heading (0.3-0.8 deg), but not position. Even started from the true placement, ICP drifts 1.8 m
  to a better-scoring fit: tree/car points and DSM-truth mismatch limit a pure DSM fit to about 2 m here.
- Next: anchor the block on a few photos located precisely by another method (mesh or photo-to-photo with the DSM,
  or points picked by Claude or a person). Fitting the block to 3-5 such anchors should approach the 0.12 m floor,
  averaged over the anchors' own errors.

### Anchoring the block on a few precisely located photos (bench/sfm_anchor.py, simulated anchors)

k photos spread along the block get their true pose plus noise; the block is fitted to them; all 412 are scored
(median over 50 trials):

| anchors | anchors good to 0.5 m / 0.5 deg | anchors good to 1 m / 1 deg |
|---|---|---|
| 3 | 0.48 m, 0.27 deg | 0.81 m, 0.38 deg |
| 5 | 0.38 m, 0.25 deg | 0.70 m, 0.46 deg |
| 12 | 0.30 m, 0.16 deg | 0.51 m, 0.24 deg |

Five anchors from the mesh auto-correct (about 0.5 m) or careful clicks would put all 412 photos at about 0.4 m
and 0.25 deg, from 5.3 m and 1.6 deg. This is the design for "upload and correct": SfM ties the set together,
and a handful of anchors from whichever method works on that site (mesh, photo-to-photo, Claude or a person)
place it. The anchors here are simulated; the next step is to use real auto-correct answers as anchors.

### Real anchors: mesh auto-correct answers (bench/sfm_real_anchor.py)

The plugin's helper ran on 15 photos spread along the walk (phone compass as recorded): 13 confident (0.62 m,
0.27 deg median; 0 wrong), 2 unsure (wrong; not used). The block was fitted to the confident answers:

| anchors | all 412 photos: position median (p90) | heading median (p90) |
|---|---|---|
| all 13 | **0.58 (0.86) m** | **0.34 (0.67) deg** |
| 5 (200 random picks) | 0.69 m, worst pick 1.94 m | 0.34 deg, worst 0.87 |
| 3 (200 random picks) | 0.80 m, worst pick 3.06 m | 0.34 deg, worst 0.94 |

**End to end and fully automatic, all 412 photos go from 5.3 m / 1.6 deg to 0.58 m / 0.34 deg**, with the mesh
auto-correct run on only 15 of them (about 3 minutes rather than 80). This works where a mesh exists. Elsewhere
the anchors must come from photo-to-photo with the DSM, or a few points picked by Claude or a person.

### Claude as an anchor source (5-point picks): not with this imagery

To be an anchor a photo needs its position corrected, which needs 5 or more well-spread points, some within about
10 m. A zoomed orthophoto (40 m square; the mesh ortho is 0.25 m per pixel) was prepared. Near ground features
(kerbs, tree pits, manholes) could not be told apart: the ortho is soft when enlarged, and the near ground is
mostly under tree crowns and parked cars. Only one photo got two confident points (a building corner 6 m away and
the street's far end). Position 2.1 -> 2.0 m (no gain); heading 1.8 deg, worse than the one-point street pick
(0.7). With this imagery, Claude is a heading aid for street views, not an anchor source. Anchors should come
from the mesh auto-correct, photo-to-photo with the DSM, or a person clicking in the plugin. Sharper imagery
(5-10 cm aerials, crisp LiDAR building outlines) might change this; untested.

## 11. "Correct a photo set" end to end in QGIS on a real Mapillary phone walk (Reading)

150 consecutive photos of one iPhone walk (Mapillary, CC BY-SA; 2048 px, about 3.8 m apart). The uploader's
original GPS and compass were written into EXIF and imported with the plugin. Scored against Mapillary's own
reconstruction, which is not ground truth: about 3 deg, and its positions are fitted to the same GPS.

- COLMAP split the walk into 5 models of 50, 30-39, 19, 17 and 16 photos (at corners). The tool now places each
  model on its own.
- New rule: a smaller model placed from GPS with a turn vaguer than +-2 deg is left alone. Without it, short
  models made headings worse than the compass (median 6.7, p90 26 deg). It also caught a broken model (scale off
  3x, GPS fit 12.6 m).

| run | photos updated | heading median (p90) | position median (p90) |
|---|---|---|---|
| phone as recorded | - | 8.5 deg | 2.2 m |
| GPS only | 85 of 150 | 2.4 (5.1) deg | 1.7 (3.2) m |
| 15 stand-in anchors (1 in 10) | 100 of 150 | 1.2 (4.8) deg | 0.6 (2.9) m |

The stand-in anchors carry Mapillary's computed pose, so position against the same reference flatters the anchored
run. Heading agreement is the more telling number. Coverage is limited by the walk splitting into pieces.

### Joining the pieces with looser COLMAP mapper thresholds: rejected

Matching was already exhaustive. Looser mapper thresholds (abs_pose inliers 10, ratio 0.1, init inliers 30,
min matches 8) grew the biggest model from 50 to 99 photos, but the joins were false. Anchor fit 5-12 m (was
0.2-1 m), heading p90 150-180 deg, position median 6 m (was 0.6). Some photos were in two models. The default
thresholds stay. Next idea: better matches (LightGlue) rather than looser acceptance.

### COLMAP + LightGlue (all pairs) and MASt3R-SfM on the same walk: both false (2026-12-16)

Scored with tools/score_models.py: the plugin's own placement against Mapillary's poses. A "camera up spread" (each
camera's up vector against the model's median up) checks whether a model is sane.

| model | photos in biggest model | up spread median / max | placed with 15 anchors |
|---|---|---|---|
| COLMAP default (SIFT, exhaustive) | 50 (5 pieces of 16-50) | 6 / 14 deg | 104 photos: 1.21 deg, 0.66 m |
| COLMAP + LightGlue (SuperPoint, all 11,175 pairs, default thresholds) | 150 | 16 / 74 deg | 135 photos: 31.7 deg, 45.7 m |
| MASt3R-SfM (512 px, time window 4 + 6 GPS neighbours) | 150 | 32 / 131 deg | rejected by the up check |

LightGlue's single model is false: it holds a few huge jumps (path length 4,223 model units against a median step
of 0.15). Likely cause: confident matches between look-alike facades far apart, since every pair was matched.
MASt3R on a 6 GB GPU at 512 px gave no usable geometry for a 150-photo walk. Next: LightGlue matches kept only
between photos within 20 or 40 m by GPS. Licence note: SuperPoint weights and MASt3R are non-commercial.

## 12. Placing a block on OpenStreetMap building outlines (bench/sfm_osm.py; egenioussBench, 412 photos)

2D trimmed ICP of facade and roof points (2 m or more above the cameras' ground) to OSM outlines sampled every
0.2 m (531 buildings, ODbL), after the GPS placement. No anchors, no lidar.

| variant | heading median (p90) | position median (p90) | within 1 m |
|---|---|---|---|
| GPS only | 2.54 (2.87) deg | 4.68 (7.54) m | 0 % |
| OSM, rigid, trim 0.5 | 0.30 (0.63) | 3.85 (5.57) | 0 % |
| OSM, rigid, trim 0.3 | 0.31 (0.64) | 3.29 (5.02) | 0 % |
| OSM, with scale, trim 0.5 | 0.33 (0.66) | 2.88 (6.44) | 19 % |
| OSM, rigid, points 4 m up | 0.32 (0.65) | 3.64 (5.36) | 0 % |

Open outlines fix heading as well as the DSM did (0.30 vs 0.29 deg), but position only by 1-2 m: OSM tracing
accuracy and non-wall points limit it. Heading can be fixed from open data alone; position still needs anchors.

### LightGlue within 20/40 m, and GLOMAP (global SfM, COLMAP 4.2 global_mapper): no fix (2026-12-16)

| matches / mapper | biggest model | heading median (p90), 15 anchors | position median |
|---|---|---|---|
| SIFT exhaustive / incremental (reference) | 50 | 1.21 (5.6) deg | 0.66 m |
| LightGlue within 40 m (3,591 of 10,389 pairs) / incremental | 107 | 17.6 (176) | 22 m |
| LightGlue within 20 m (1,588 pairs) / incremental | 107 | 0.94 (174) | 3.2 m |
| SIFT exhaustive / GLOMAP | 108 + 42 | 2.81 (172) | 4.2 m |
| LightGlue within 20 m / GLOMAP | 150 | 10.6 (118) | 58 m |
| LightGlue all pairs / GLOMAP | 150 | 163 | 48 m |

Every route to bigger models gave some photos about 170 deg off. The global mapper absorbs false links that the
incremental mapper's per-image checks reject. Open question: look-alike false matches (Doppelgangers) or a route
that passes the same street twice in opposite directions.

### Why bigger models flip: the walk goes out and back (2026-12-16)

The Mapillary walk passes the same street twice in opposite directions: 122 photo pairs within 15 m and 20+ photos
apart face opposite ways (more than 150 deg); none face the same way. Views from opposite ends share little that
matches reliably, so any method that forces the two legs together tends to join them wrongly and turns a leg by
about 180 deg. The incremental mapper refuses those links and stays in 5 correct pieces. Survey advice: walk a
loop, or shoot along each side; avoid out-and-back.

## 13. Mapillary photos as bridges on a sparse walk (author's 95 portrait photos, Reading)

295 Mapillary perspective photos within 15 m of the walk (33 sequences, 2017-2025), COLMAP exhaustive matching
(one camera for the author's phone, one per Mapillary photo).

| set | models of 8+ photos containing the author's photos | author's photos joined |
|---|---|---|
| author's 95 alone | none | 0 of 95 |
| + 295 Mapillary bridges | 4 (97, 48, 22, 36 photos) | 10 of 95 |

Bridges help a little: Mapillary's viewpoints rarely overlap the author's closely enough (portrait photos 12.7 m
apart, many facing facades). Crowd photos are no substitute for an overlapping survey.

## 14. Open LoD2 city model: silhouette alignment (egenioussBench, 2026-12-16)

LGLN LoD2 buildings (CityGML 2024, every building CC BY 4.0), camera height from the open DGM1 + 1.5 m. Photos are
labelled building / sky / other by SegFormer-B2 (ADE20K); the LoD2 walls and roofs are rendered as 360 deg building
masks (0.2 deg/px) and the photo's labels slid round them; score = balanced agreement, trees and cars ignored. At the
true pose the score is 0.94-0.99, so heights and conventions are right (bench/egen_lod2.py, egen_lod2_block.py).

| placement | photos | heading median (p90) | position median (p90) | within 1 m |
|---|---|---|---|---|
| phone | 40 | 1.71 (5.43) deg | 5.45 (6.72) m | |
| LoD2, one photo at a time (+-10 m, +-15 deg) | 40 | 0.52 (4.47) | 3.73 (9.37) | 8 % |
| SfM block placed on GPS | 412 | 2.54 (2.87) | 4.68 (7.54) | 0 % |
| **SfM block + LoD2 (one turn + shift, fitted on 40 photos)** | **412** | **0.34 (0.67)** | **0.79 (1.99)** | **61 %** |
| (fitted on 3 photos) | 412 | 0.14 (0.52) | 0.80 (2.34) | 62 % |

Repeat fits (different photos): 20 photos, subset 3: coarse 0.78 m / 0.16 deg, fine 1.07 m; 20 photos, subset 7:
coarse 0.79 m / 0.34 deg, fine 0.82 m. The coarse pass (1 m tables, bilinear) gives 0.78-0.80 m in all four fits;
the fine pass (0.25 m tables over +-1.5 m) never improves on it (0.82-1.32 m), so the coarse pass is the method.

Pooled over a block, an open city model places the photos as well as three mesh anchors (0.80 m) and close to
thirteen (0.58 m); no anchors, no mesh, fully automatic. Single photos are noisy: the score surface is flat over a
few metres. Correction found: turn -2.2 deg, shift (-1.75, -4.00) m, matching the GPS block bias.

### More negative results (2026-12-16)

| method | result |
|---|---|
| OrienterNet (CVPR 2023, MGL weights), OSM tile 64 m around the GPS, 40 photos | position 13.95 m median (p90 37.2), heading 4.4 deg but p90 179 |
| same, phone pitch/roll rectification | 16.38 m, heading 2.6 deg (p90 179) |
| LightGlue + Doppelgangers++ (0.8) on the Mapillary walk | 5 models, biggest 83 photos with up spread 10.8 deg; anchors 12.1 m, heading p90 30 deg |
| LightGlue + Doppelgangers (original, 0.8) | biggest 107 photos, up spread 14.7 deg; anchors 17.7 m, heading p90 144 deg |
| VGGT-Long loop detection (SALAD) on the Mapillary walk | 0 loop pairs found |
| MP-SfM (sp-lg_m3dv2-small: SuperPoint+LightGlue, Metric3D v2 depth and normals; about 2.5 h for 150 photos) | one 150-photo model, but the out-and-back walk is folded: up spread 15.1 deg median, heading on GPS 169 deg, anchors p90 174 deg / 61 m. Monocular depth priors do not stop the false join |
| VGGT-Long (VGGT-1B, fp16 backbone, chunks of 4 with overlap 2: the most a 6 GB GPU holds; authors use 60) | one 150-photo model, no flips (up spread 7.4 deg median; heading p90 10.9 deg on GPS) but drift: GPS 8.06 deg / 5.54 m, 15 anchors 4.20 deg / 9.80 m (COLMAP pieces on anchors: 1.21 deg / 0.66 m) |



### EA lidar point cloud as the UK stand-in for LoD2 (Mapillary walk, Reading, 2026-12-16)

National LIDAR Programme 2019 (OGL), tile SU77SW; building tops from class 6 (0.5 m grid, 3x3 grey closing; only
about 0.3 building returns per m2), ground from class 2. The building silhouette per azimuth is the highest building
edge along the ray; sky pixels should lie above it and building pixels below. Each COLMAP piece (5 pieces, 132
photos with reference headings) placed on GPS, then one turn + shift fitted on up to 20 photos
(tools/mly_lidar_block.py).

| placement | heading median (p90) | position median (p90), against Mapillary |
|---|---|---|
| pieces on GPS | 4.08 (15.6) deg | 2.07 (9.04) m |
| + lidar silhouettes | 3.70 (9.7) deg | 6.01 (9.05) m |

Inconclusive, leaning negative: four of five pieces were turned 6-9 deg and shifted 3-7 m, near the search limits,
which marks an unreliable fit (sparse roof returns, short pieces). Mapillary's positions are fitted to the same GPS,
so the position column cannot judge a correction away from GPS; the heading column shows little gain. The LoD2
result does not carry over to this UK lidar.


## 15. LoD2 follow-ups: trust checks, a fair 3D renderer, facade depth, single photos (2026-12-17)

### Labelling bug and the 3D renderer
The portable silhouette fit (tools/site_block.py, tools/mly_lidar_block.py) assumed 2048x1536 landscape photos;
egenioussBench photos are 960x1280 portrait, so labels were mis-scaled. Fixed (real size and orientation). As a
control on egenioussBench (412 photos, fit on 40): 2.5D silhouettes from a roof-height grid 8.18 m before the fix,
1.71 m / 0.14 deg after; full 3D LoD2 wall and roof panoramas (now in site_block, RENDER=3d) 0.91 m (p90 1.72) /
0.16 deg, close to bench/egen_lod2_block.py (0.79 m). Rendering is parallel over 10 processes (same results,
56 s instead of 275 s for 4 photos). The 2.5D grid loses about 0.8 m; the 3D model is needed.

### Trust checks: none can be judged without real truth
A fit can be wrong (Reading lidar pieces pushed to the search edge). Tried, per piece:

| check | rule | outcome |
|---|---|---|
| score margin | best vs best pose > 3 m away | useless: the good egenioussBench fit has margin 0.008, bad Reading pieces 0.02-0.03 |
| search edge | correction at the search limit | flags Reading pieces 1 and 3; piece 3 was in fact the biggest improvement (7.7 -> 1.8 deg) |
| plausibility | turn <= max(3 deg, 3 x GPS heading sd) | rejected helpful pieces; dropped |
| split halves | odd/even photos fitted separately agree (1 deg, 1.5 m) | passed egenioussBench 3D; rejected the 2.5D egenioussBench gain and passed biased Reading pieces |
| held-out gain | correction fitted on one half improves the other half's score over GPS | passed every piece everywhere (+0.04 to +0.19), including Reading piece 2, made worse (1.6 -> 5.0 deg against Mapillary) |

Score-based checks reward agreement with the model, not with the truth. Mapillary references come from the same
GPS, so they cannot calibrate any of these; KITTI-360 (centimetre poses) is used for that below.

### A second LoD2 site: Duesseldorf (NRW open LoD2), Mapillary phone walk
150 photos (2026, motorola), 5 COLMAP pieces (25/70/37/16/17), 4 LoD2 tiles. 2.5D silhouettes: heading against
Mapillary 4.52 -> 5.12 deg; per piece 57.5->50.3, 3.64->2.95, 1.84->4.19, 14.09->7.69, 2.11->5.95 deg. Split halves
rejected all pieces. Inconclusive: the reference shares the GPS, and the first piece is a bad reconstruction. 3D
renderer (20 photos per piece): heading 4.52 -> 5.52 deg; per piece 57.5->49.5, 3.64->2.82, 1.84->4.99, 14.09->6.89,
2.11->5.95 deg. Same pattern as 2.5D: pieces with bad GPS headings (0, 3) are improved, pieces that were already
good (2, 4) are made worse by turns of 4-8 deg; the held-out check rejected only piece 0 (negative gain) and passed
the two made worse. Lower agreement scores than egenioussBench (0.51-0.80 vs 0.94): Mapillary photos are wide,
cluttered and tree-lined. Negative for now; truth is too weak to say more.

### Facade depth instead of silhouettes (bench/egen_depthblock.py)
Metric3D v2 (ViT-small) metric depth at SegFormer building pixels, lifted with each photo's block rotation, gives
facade points; one turn + shift of the block is searched so they fall on the LoD2 outer walls (footprints filled,
mean truncated distance to the outline, points deep inside a building count as misses). No rendering: lookups.

| placement (412 photos, surveyed truth) | heading median (p90) | position median (p90) | within 1 m | search |
|---|---|---|---|---|
| SfM block on GPS | 2.54 (2.87) deg | 4.68 (7.54) m | 0 % | |
| + LoD2 silhouettes (bench/egen_lod2_block.py, 40 photos) | 0.34 (0.67) | 0.79 (1.99) | 61 % | ~40 min |
| **+ LoD2 facade depth, 40 photos** | **0.20 (0.58)** | **0.92 (1.73)** | 55 % | **2 s** |
| **+ LoD2 facade depth, all 412 photos** | **0.20 (0.58)** | **0.82 (1.86)** | 58 % | 26 s (+73 s labels) |

The two cues are independent and agree on the correction (turn -2.7 vs -2.2 deg, shift (-2.2, -4.0) vs
(-1.75, -4.0) m). Same accuracy, about a thousand times faster: practical in the plugin, and every photo can be used.

### One photo at a time (bench/egen_single.py): silhouettes + facade depth
Per photo: depth score on the footprint distance field over +-12 m / +-15 deg (coarse 0.5 m / 1 deg), 20 distinct
candidates refined, silhouette score on each; pick = silhouette - w_d x depth - w_p x (distance from GPS / 5 m)^2.
Weights tuned on 40 validation photos (w_d 0.5, w_p 0.02), reported on the other 372. Compass bias (-105.6 deg, a
known magnetometer fault, per the benchmark README) measured on validation.

| placement (372 held-out validation photos) | position median (p90) | heading median | 0.5 m,2 deg / 2 m,5 deg / 5 m,10 deg |
|---|---|---|---|
| phone | 5.32 (7.06) m | 1.60 deg | 0 / 3 / 38 % |
| depth only | 3.00 (15.1) | 0.90 | 8 / 38 / 63 % |
| silhouette + depth, untuned | 2.41 (10.2) | 0.90 | 8 / 43 / 71 % |
| **silhouette + depth + GPS prior, tuned** | **2.60 (5.98)** | **0.90** | **6 / 41 / 82 %** |
| closest of the 20 candidates (oracle) | 0.63 | | 95 % within 2 m |

The right pose is almost always among the candidates, but the scores cannot rank candidates a few metres apart
along the street (facades parallel to the view fix the cross-street position, sd 0.7 m, not the along-street,
sd 1.5 m). A learned ranker (logistic, 9 features, cross-validated halves) did not help (2.0-3.5 m). Earlier
diagnostics: depth scale is right (about 1.05), phone vs true pitch/roll makes no difference, GroundSurface and
roof footprints give the same field.

Official benchmark scorer (scripts/eval.py) on all 412 validation photos, full 6-DoF (height = DGM1 + 1.57 m, the
median validation camera height; pitch and roll from the phone): **2.64 m / 1.82 deg median, 4.1 / 40.5 / 81.1 %**;
the phone poses score 5.32 m / 105.6 deg, 0 / 0 / 0 %. The benchmark's mesh baselines (test split, published):
0.89-0.97 m, 19 / 67-69 / 76-79 %. A test-split file (42 poses; one photo with too little building falls back to
the phone) is in ~/pf-data/egenious; not submitted (the author's decision; the stated deadline was November 2026).

### KITTI-360 as centimetre truth (Karlsruhe, LGL BW LoD2, dl-de/by-2-0)
Car-mounted fisheye cameras with centimetre poses. World frame to UTM by a 2D similarity on the OXTS GPS track
(drive 0003: residual 0.14 m median, camera 2.2 m above LoD2 ground). Drive 0003 has almost no buildings (7 in the
3D boxes; frames of fields): an undisplaced fit still moved the block 2.2 and 8.9 m. Overlays show the LoD2 render
exactly on the real houses, so the geometry is right and the data is the problem. Drive 0010 (167 buildings, a
median 9 in view; residual 0.69 m, camera 1.62 m above ground) is used instead. Fisheye images are reprojected
exactly (MEI model) to 640x480 90 deg perspective views tilted up 15 deg; 2018 views, 80 % with at least 30 facade
points. Displaced-segment depth-block fits (tools/kitti_depthblock.py): 30 segments of about 120 m, each displaced
5 times by a random turn U(-3, 3) deg and shift U(2, 6) m, then fitted (150 fits):

| | position median (p90) | heading median (p90) | within 1 m / 2 m |
|---|---|---|---|
| displaced start | 3.91 m | (up to 3 deg) | |
| after depth block fit | 2.56 (11.86) m | 1.08 (6.03) deg | 7 / 23 % |

Improved 55 % of fits, worsened 45 %. Per segment the result is consistent across starts (segment medians 0.2-15 m):
segments with continuous facades close to the road come back to 0.2-1.2 m, open stretches fail. Without any
displacement the fit still moves the block 2.7 m (median) and the true pose never scores best. Diagnosis: at the
true pose only 13 % of facade points lie within 0.5 m of a LoD2 wall (best depth scale 1.05-1.1, the same for both
cameras; a global turn/shift of the whole drive gains nothing, so the georeference is right). A top view shows the
points tracing the right walls and corners but spread 1-3 m in depth, plus clutter (parked cars, trees) labelled as
building: monocular depth on reprojected car fisheye views is much looser than on the phone photos. Same check on
egenioussBench (80 photos, points placed from the surveyed poses; bench/egen_depthblock.py, ONWALL=1): 55 % of
facade points within 0.5 m of a wall (57 % at scale 1.05), points 9.9 m away (median) against 15.3 m on KITTI.

Trust signals against the true error (rank correlation over 150 fits): peak ratio (best vs best > 3 m away) -0.57,
score +0.59, number of facade points -0.66, gain over the start -0.50, split-half shift +0.47; held-out gain -0.08
(useless). Accepting fits with peak ratio > 0.05 (33 %) and keeping the start otherwise: median 2.88 m (p90 5.15)
against 3.91 m; accepted fits median 2.01 m, rejected 4.70 m. Score < 0.8 accepts 7 % at 0.93 m. A real trust
signal exists, but it is weak and the accepted fits are not yet reliable.

### Facade depth on Duesseldorf (tools/site_depthblock.py)
Same per-piece pattern as silhouettes: heading against Mapillary 57.5->49.0, 3.64->3.01, 1.84->6.69, 14.09->5.59,
2.11->4.85 deg (overall 4.52 -> 5.44). Piece 0 has no facade points near any building (score 2.0 everywhere: no
evidence). Here the held-out gain separates the pieces: positive for the two improved (+0.135, +0.316), zero or
negative for the other three; applying only those: heading 4.52 -> 3.41 deg (p90 49 -> 49). On KITTI the held-out
gain does not predict error, so this is not a rule.

### LoD2 as a check on false joins (bench/egen_foldcheck.py; after Heinly et al.'s conflicting observations)
The correctly placed egenioussBench block (412 photos, facade depth, 40 points per photo) has a leg of 20 or 40
consecutive photos folded (turned about its first camera), at 5 places along the walk. Per 20-photo window: the
window's facade-depth score, and the gain of its best local turn (+-180 deg, 5 deg steps) and shift (+-8 m).
Thresholds = 95th percentile over the 40 windows of the unfolded block (5 % false alarms): score 1.75, gain 0.43
(unfolded gain median 0.07). Walk: 0.35 m per photo, so a 20-photo leg is about 7 m.

| leg | fold 5 deg | 10 | 20 | 45 | 90 | 180 |
|---|---|---|---|---|---|---|
| 20 photos, flagged by window score | 20 % | 0 | 80 | 100 | 60 | 100 |
| 20 photos, flagged by local gain | **100 %** | **100** | **100** | **100** | **80** | **100** |
| 40 photos, flagged by window score | 0 % | 100 | 80 | 80 | 40 | 100 |
| 40 photos, flagged by local gain | **100 %** | **100** | **100** | **100** | **80** | **100** |

The local-gain check flags 80-100 % of folds from 5 deg up, at 5 % false alarms; the raw score is unreliable
(a fold can land facades on other walls). Caveats: 5 positions per case; the test window is centred on the folded
leg (a sliding window overlaps it only partly); and it needs facade depth as good as these phone photos (55 % of
points on walls, against 13 % on KITTI). Untested on a real false join: the folded Mapillary models are in Reading,
which has no LoD2.

### Building corners as single-photo evidence (bench/egen_corners.py)
Photos levelled with the phone's pitch/roll so world verticals are image columns; long near-vertical LSD segments on
building pixels give edge bearings; LoD2 footprint corners (turn > 20 deg) and party-wall joins visible from the
candidate (3-50 m, not behind a footprint) give predicted bearings; score = share of predicted corners with an edge
within SIG. Added to the single-photo ranking (weight tuned on 40 validation photos, reported on the other 372):

| ranking | median | 0.5 m,2 deg / 2 m,5 deg / 5 m,10 deg |
|---|---|---|
| silhouette + depth + prior | 2.60 m | 6 / 41 / 82 % |
| + corners, edges >= 20 % of image height, SIG 0.8 deg (3 edges per photo) | 2.49 m | 8 / 42 / 83 % |
| + corners, edges >= 10 %, SIG 1.5 deg (13 edges per photo) | 2.41 m | 9 / 44 / 79 % |

A small gain, not the step to the mesh baselines (19 / 67 / 76 %): long building edges are few (half the photos show
fewer than 3), and shorter edges admit window frames and drainpipes, which cost robustness at 5 m.

### Why the LoD2 block stops at 0.8 m: scale (bench/egen_depthdiag.py)
The facade-depth fit lands 0.14 m and 0.3 deg from the turn + shift that best fits the surveyed truth, and that best
rigid correction itself gives 0.79 m (p90 1.76): the fit is at the ceiling of a turn + shift. With scale, the truth
fit gives 0.12 m (scale 1.0244: the GPS-placed block is 2.4 % too small; block radius median 36 m, max 87 m). Depth
points are metric, so the city model can fit scale too:

| placement (412 photos, no anchors) | position median (p90) | within 1 m |
|---|---|---|
| LoD2 facade depth, turn + shift | 0.82 (1.86) m | 58 % |
| best turn + shift to truth (ceiling) | 0.79 (1.76) | |
| **LoD2 facade depth, turn + shift + scale** | **0.50 (2.02)** | **70 %** |
| best turn + shift + scale to truth (floor) | 0.12 | |

Fitted scale 1.040 against the true 1.024 (overshoot; the p90 rises slightly). Better than 13 mesh anchors (0.58 m)
with open data only. Tested on this site only.

### Real fold, Bonn (Mapillary 2014 Samsung walk, 144 photos, out and back; NRW LoD2; tools/bonn_fold.sh)
COLMAP defaults: two pieces of 68 and 67 photos (the legs kept apart), heading against Mapillary 0.3 and 8.3 deg.
LightGlue (all pairs) + COLMAP mapper: one 143-photo model, folded: photos 0-74 off by 138-151 deg, the rest 13 deg.
Fold check (20-photo windows, facade depth, tools/site_foldcheck.py): folded windows flagged 25 %, good windows 8 %
at the egenioussBench threshold; AUC 0.35. No evidence either way: every window scores 1.7-2.0 (cap 2.0; 0.69 on
egenioussBench), also the correct COLMAP pieces. The walk crosses an open square (opera forecourt; trees, a
cantilevered theatre, distant buildings), so few facade points fall near any LoD2 wall. Rule for the tool: a
window scoring near the cap means "cannot check", not "passed".
Is the scale overshoot depth bias? No: fitting with depth stretched by 5 / 10 % lowers the block scale only to
1.035 / 1.030 but worsens the score (0.723 -> 0.735 / 0.753) and the result (0.50 -> 0.72 / 0.95 m). Depth as
measured is best; the overshoot has another cause.

### LaMAR, Zurich old town: phone tracking as the block (tools/lamar_*.py, 2026-12-17)

Data: LaMAR LIN (Sarlin et al., ECCV 2022; CC BY-SA 4.0, ETH Zurich / Microsoft), kept in ~/pf-data/lamar.
City model: swissBUILDINGS3D 3.0 tile 1091-41 (© swisstopo), clipped to 700 m around the Lindenhof.

**Georeference** (tools/lamar_align.py). The phones' GPS in LIN is Wi-Fi positioning (sigma 65 m) and cannot place the
local frame (residual about 50 m). Instead, the NavVis session's simplified lidar mesh (4.8 GB, fetched by HTTP range
reads from the 21 GB zip; its alignment_global is the identity, so it is in the benchmark frame) was fitted to the
city-model walls: vertical cells (0.25 m, z span > 2.5 m) against model wall segments; FFT correlation over all turns
(1°) and shifts (0.5 m), then a 0.1 m truncated-distance refinement.

| | turn | E | N | wall cells within 1 m |
|---|---|---|---|---|
| whole scan | 346.38° | 2683270.24 | 1247359.44 | 63 % (median 0.60 m) |
| west half, own global search | 346.50° | 2683270.36 | 1247359.52 | 61 % |
| east half, own global search | 346.40° | 2683270.21 | 1247359.43 | 64 % |

Peak: 0.614 against 0.540 for the best other solution. dz = +412.6 m (street level near model bases). Mapping
cameras inside footprints: 1.6 %. Truth good to roughly 0.2-0.4 m in the city-model frame; circular in that the
same model is the method's reference (disclosed in Paper K).

Note: query_val_phone/trajectories.txt is the phone's ARKit tracking (y-up, local); the truth is
proc/alignment_trajectories.txt. The ARKit frame converts to z-up as (x, -z, y) (mean camera down axis
(0.01, 0.10, -0.96)).

**Facade-depth fit** (tools/lamar_depthpts.py, tools/lamar_depthblock.py). 700 images, Metric3D v2 ViT-S + SegFormer-B2
at 480x640, 120 facade points per image (every image has at least 30). Windows of 40 images (step 20, 25-35 m),
5 displacements each (turn U(-3, 3)°, shift 2-6 m), search ±6° / ±9 m as on KITTI-360.

| block | fits | before -> after (median) | within 1 / 2 m | improved | p90 after |
|---|---|---|---|---|---|
| true rotations | 170 | 4.13 -> 1.63 m | 32 / 52 % | 65 % | 10.9 m |
| ARKit tracking (floor 0.09 m) | 170 | 3.77 -> 1.55 m | 36 / 54 % | 63 % | 11.1 m |

At the true pose: 35 % of facade points within 0.5 m of a wall (KITTI-360 13 %, egen 55 %); signed offset +0.20 m
median (quartiles -0.28 / +0.98), i.e. swissBUILDINGS3D walls are at the facade, not at the eaves. The tail is fits
snapped to a parallel facade across a lane.

**Trust signals** (tools/lamar_trust.py), ARKit block (true rotations similar):

| signal | rank correlation with error |
|---|---|
| on-wall share at the solution | -0.82 |
| score | +0.77 |
| peak ratio | -0.64 |
| half-split shift | +0.56 |
| held-out gain | -0.53 |

| accept | kept | median | within 1 m | worse than start | rejected median |
|---|---|---|---|---|---|
| peak > 0.05 (rule fixed on KITTI-360) | 66 % | 0.94 m | 52 % | 19 % | 6.99 m |
| score < 1.0 | 59 % | 0.82 m | 60 % | 15 % | 4.63 m |
| on-wall > 0.45 (chosen here) | 39 % | 0.54 m | 82 % | 1 % | 4.26 m |
| peak > 0.05 and score < 1.0 | 52 % | 0.72 m | 66 % | 9 % | 4.63 m |

The KITTI-360 peak rule holds out of sample. The on-wall threshold was picked on this data; its out-of-sample test on
egen and KITTI-360 (same code via tools/export_pts.py, tools/onwall_test.sh) and a scale-search variant are running.
