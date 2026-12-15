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
