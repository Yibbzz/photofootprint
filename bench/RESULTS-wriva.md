# Auto-correct against a mesh built from a site's own drone images (WRIVA A01), 2026-12-15

Data: IARPA WRIVA public data, "reconstructed-area" set (IEEE DataPort; CC BY 4.0, "Collected for the IARPA WRIVA
program"). Site A01 (Maryland, office park). Kept in ~/pf-data/wriva, not in the repo.

## What is in the set
- 905 unique ground photos (one camera, 1892 x 1418), each with GPS-only input metadata and a reference pose
  (Pix4D omega/phi/kappa, survey-tied, "accuracies measured in centimeters"). GPS vs reference: median 5.6 m,
  p90 10.5 m (phone-like).
- 41 drone images (camA007, about 90 m above ground, oblique) and 4 from an aircraft at about 1.5 km.
- No mesh: built here.

## Mesh build (tools in ~/pf-data/tools: wriva_mesh.sh, wriva_post.py)
COLMAP 4.2.1 + OpenMVS 2.4.0 (conda-forge, env `sfm`, CUDA), on the GTX 1660 SUPER, about 17 minutes in all.
- SfM: 39 of 41 drone images registered, 14,316 points, 1.0 px reprojection error.
- Placed on the map by a similarity fit to the surveyed camera positions: residual 0.86 m mean, 0.76 m median.
  That is looser than RTK should allow (lens model or GPS timing); fine for this test.
- Dense: 2.43 M points; mesh 2.65 M faces; textured (2 atlases). DSM at 0.5 m from the mesh vertices.
- Pose conversion checked visually: the mesh rendered at reference poses lines up with the photos' rooflines and
  building edges.
- **Most building walls are untextured.** The 90 m drone views barely see them.

## Auto-correct on 20 ground photos (bench/wriva_helper_check.py)
Start: the photo's own GPS (median 7.8 m off), heading = reference + N(0, 15 deg) (no compass in the set),
height from the DSM + 1.6 m.

| verdict | photos | result |
|---|---|---|
| confident (applied) | 0 | |
| unsure (not applied by default) | 11 | 9 were in fact wrong (> 5 deg) |
| failed (unchanged) | 9 | |

3-10 % of matches agreed, against 60-90 % on egenioussBench's city mesh. **The gate did no harm:** nothing wrong
would have been applied.

## Renderer fixes found here (photofootprint/auto/mesh.py)
- Texture v direction is detected per material: OpenMVS writes it top-down, Skyline/egenioussBench bottom-up.
- Only triangles in or near the view are sampled, so the point budget goes where the camera looks.
- Up to 20,000 points per triangle, for large flat triangles near a ground-level camera.

Regression check on egenioussBench after the fixes (20 photos, phone compass): 18 confident, 0.22 deg / 0.64 m
median, 94 % within 2 m & 5 deg, 0 wrong; 2 unsure (both right); 11 s per photo.

## What it means
A standard mapping flight (high, mostly looking down) gives roofs and ground, not the walls a person photographs
from the street. That matches the egenioussBench finding that untextured or top-down references fail. For
auto-correct, the reference needs wall texture:
- a drone flight with low oblique passes or orbits around the buildings; or
- a city mesh made for street level; or
- earlier ground photos of the site ("bring your own reference" via photo-to-photo matching).

Untested here: adding the 905 ground photos themselves (or some of them) to the reconstruction would texture the
walls. That is the "earlier photos as reference" case, and the natural next experiment on this site.

## Second try: a mesh from earlier ground photos (2022 sessions), tested on 2023 photos

Reference: 200 ground photos from autumn 2022 (every other one); test: 20 photos from spring 2023 (not in the
mesh). This is a harder case than real use: different season, leaves out, cars moved.
- **With free SfM (realistic):** the ground photos did not link to the drone images: COLMAP made separate models
  of 39 drone and 121 ground images. The ground model was also geometrically wrong: fitted to the photos' *true*
  positions it was off by a 48 m median, likely from the site's repetitive facades. It was not usable, and no
  auto-correct test was run on it.
- **With the surveyed poses fixed (upper bound):** triangulation was consistent (200 photos, 12,052 points,
  1.5 px). But OpenMVS densified only 46k points (2.4 M for the drone mesh), giving a coarse mesh of 63k faces.
  The street photos overlap much less than a drone grid.

| mesh | confident | unsure (wrong) | failed |
|---|---|---|---|
| drone only (41 images) | 0 | 11 (9) | 0 + 9 |
| 2022 ground photos, surveyed poses | 0 | 9 (6) | 11 |

The gate held in both cases: nothing wrong was applied. On this site, neither a standard drone flight nor a
mesh from sparse earlier street photos is a usable reference. Matching photo to photo directly, with no mesh
(bench/egen_p2p.py, which corrected heading well on egenioussBench), is the more promising use of earlier
photos. Not yet tested here.

## Third try: photo to photo, no mesh (bench/wriva_p2p.py), 30 spring-2023 queries

References: the 408 autumn-2022 photos with their surveyed poses (stand-ins for earlier photos already located).
Per query: start from its phone GPS, heading = surveyed + N(0, 15 deg). Candidates: 2022 photos 3-30 m from the
GPS position and within 60 deg of the start heading. Then RoMa, essential matrix and relative rotation; best of up
to 3 references by inliers. 28 of 30 queries had a reference; about 17 s each. Start heading error: median 10.1 deg.

| kept when matches agreeing | kept | heading median | within 2 deg | wrong (> 5 deg) |
|---|---|---|---|---|
| all answers | 28 | 1.73 | 57 % | 7 |
| >= 50 % | 23 | 1.14 | 70 % | 4 |
| >= 70 % | 16 | 1.09 | 81 % | 1 |
| **>= 80 %** | **15** | **1.05** | **87 %** | **0** |

All 7 wrong answers came from references 15-24 m away or with a low agreeing share. Across seasons, matching to
the nearest earlier photos works where the meshes did not: about half the photos get a heading within about 1 deg,
and none wrong. Small sample (28); the rule needs a larger run before it goes into the plugin. Position is not
corrected by this method (see the photo-to-photo position results in RESULTS-egenioussBench.md).

### Larger run: 100 spring-2023 queries (97 with a reference)

| kept when matches agreeing | kept | heading median | within 2 deg | wrong (> 5 deg) |
|---|---|---|---|---|
| all answers | 97 | 1.78 | 55 % | 20 |
| >= 70 % | 52 | 1.20 | 73 % | 1 |
| >= 80 % | 38 | 0.97 | 76 % | 1 |
| >= 80 % and reference <= 15 m away | 32 | | 26 within 2 deg | 0 |

The one wrong answer that passed (15 deg off, 93 % agreeing) used a reference 17.6 m away. Proposed rule for the
plugin: at least 80 % of matches agreeing, and a reference within 15 m. Caveat: the distances here are true
distances. In use only GPS distances are known (about 5-10 m error), so the plugin should use a tighter limit
(about 10 m by GPS) or require two references that agree.

### Choosing the plugin's rule on GPS distances (same 100 queries, every reference recorded)

| rule (GPS distances only) | kept of 97 | median | within 2 deg | wrong |
|---|---|---|---|---|
| one reference, <= 10 m, >= 80 % agree | 27 | 0.83 | 67 % | 1 |
| two references agree within 2 deg (<= 30 m, >= 50 % agree) | 38 | 0.82 | 79 % | 0 |
| **two agree, else one <= 10 m with >= 80 % agree** (chosen) | **48** | **1.01** | **73 %** | **0** |

### End to end through the helper (photofootprint/auto/photos.py, bench/wriva_photos_helper_check.py)

40 spring-2023 photos, start heading median 10.1 deg, about 17 s per photo:
confident 15 (median 0.64 deg, 80 % within 2 deg, 0 wrong), unsure 14 (5 wrong, not applied by default), failed 11.

## Fourth try: position from earlier photos (bench/wriva_p2p_pos.py), 40 spring-2023 queries

Two autumn-2022 photos with surveyed poses (nearest pair within 30 m, 1.5-20 m apart) give a depth map by
triangulating RoMa's dense warp. The new photo is matched to one of them, and PnP + RANSAC gives its full pose.
Two pairs were tried per photo. Phone GPS error: median 6.7 m. 32 of 40 got an answer (about 25-50 s each).

| rule | kept | position median | worst | heading wrong (> 5 deg) |
|---|---|---|---|---|
| any answer | 32 | 0.7 m | 46 m | many |
| >= 200 matches agreeing | 24 | 0.57 m | 8.2 m | 2 |
| **>= 200 agreeing, share >= 60 %, second pair within 1.5 m** | **14** | **about 0.45 m** | **2.4 m** | **1 (5.3 deg)** |

The wrong answers with many matches came from shares near 50 %. Two of them (8.2 m and 38 m) had a second pair
that agreed, so agreement between pairs alone is not enough: the share matters. Small sample: the rule needs a
larger run before it goes into the plugin. This is the first method here that corrects position without a mesh,
from about 7 m to about half a metre.

### With lens distortion corrected (UNDIST=1; the earlier runs ignored the calibration's k1 = 0.15)

Same 40 queries and code; images undistorted with the reference calibration before matching.

| rule | distortion ignored | distortion corrected |
|---|---|---|
| >= 200 agreeing | 24 kept, 0.57 m, heading 1.21 deg, 2 wrong | 25 kept, 0.45 m, heading 0.72 deg, 3 wrong |
| strict (>= 200, share >= 60 %, second pair within 1.5 m) | 14 kept, 0.45 m (max 2.4), heading 0.87, 1 wrong | **14 kept, 0.36 m (max 2.0), heading 0.34, 0 wrong** |

The heading-only photo-to-photo results above also ignored distortion, so they are likely pessimistic.

### Depth from the elevation model instead of a second photo (DEPTH=dsm)

One earlier photo per try: its pixels are ray-cast into `A01/dsm.tif` (0.5 m, built from our drone mesh), then
PnP as before. Two single references are tried per photo. Images undistorted. Caveat: this DSM sat 1.27 m too
high against the camera heights (median camera-to-DSM 0.23 m). The run lowers it by 1.27 m, assuming a 1.5 m
camera height. Its plan offset (the drone mesh aligned to about 0.8 m) is not corrected, so real LiDAR may do
better. About 14 s per photo (25-50 s for the pair method). 37 of 40 answered.

Rule for both: the two best tries give positions within X m, at most 15 m from GPS, >= 200 agreeing.

| depth source | agree within | kept of 40 | position median | worst | heading median | wrong (> 3 m or > 5 deg) |
|---|---|---|---|---|---|---|
| second photo (triangulated) | 0.5 m | 16 | 0.32 m | 2.6 m | 0.51 | 0 |
| second photo (triangulated) | 1.5 m | 22 | 0.38 m | 9.3 m | 0.63 | 2 |
| **elevation model** | **1.5 m** | **23** | **0.79 m** | **2.0 m** | **1.24** | **0** |

The elevation model keeps more photos with a tighter worst case. Its median is worse, probably because of our
DSM's own offset. The two are complementary: when both agree the answer is very likely right.

### Validation: position in the plugin's helper, 100 spring-2023 photos (bench/wriva_photos_helper_check.py, POS=1)

The plugin's own code path:
- elevation-model depth;
- two references must agree within 1.5 m, at most 15 m from GPS;
- lens calibration passed;
- camera heights as the plugin sets them (elevation model + 1.5 m).

Start: heading 9.5 deg median off, GPS 5.9 m median off. About 17 s per photo.

| verdict | photos | heading | position |
|---|---|---|---|
| confident | 74 | median 0.99 deg, 76 % within 2 deg, 0 wrong | 68 moved: median **0.61 m** (their GPS 5.7 m), 93 % within 2 m, worst 3.4 m (1 photo worse than its GPS) |
| unsure | 9 | 4 wrong (not applied) | - |
| failed | 17 | - | - |
