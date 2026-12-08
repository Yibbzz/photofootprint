# PhotoFootprint: plan after M3 (heading correction, probable footprints, fast engine, Mapillary)

Written 2026-12-08. Builds on [BRIEF.md](BRIEF.md) (requirements, prior art) and [ARCHITECTURE.md](ARCHITECTURE.md).

## Why this order

The footprint is now accurate *given* the camera: the plugin's sweep agrees with GRASS r.viewshed on over 99 % of cells, and strict line of sight removed the 5-8 % over-visibility. The remaining error comes almost entirely from the phone's own data:

| Source | Typical size | Effect at 200 m range |
| --- | --- | --- |
| Compass heading | 5-15 deg (phones, near metal or buildings worse) | footprint shifted 17-52 m sideways |
| GPS position | 5-10 m (urban canyons 20 m+) | footprint shifted by the same; occlusion edges move more |
| Pitch / roll | a few degrees | near edge of the footprint moves tens of metres on flat ground |
| Visibility algorithm | under 1 % of cells (measured vs exact line of sight) | negligible next to the above |

The same holds in our viewshed research (Leeks 2026, paper E): once the algorithm is accurate, input error dominates, and the honest output is a probability, not a yes/no. So the next work is (M4) fix the inputs where the user can, (M5) report what can't be fixed as a probability, and (M6) make that fast enough to be interactive.

## M4: heading and position correction

Already planned in BRIEF.md (requirement 9). Concretely:

1. **Two-point correction.** In the photo panel, the user clicks a feature in the photo and the same feature on the map; the heading is solved so the two agree (one point fixes heading, a second fixes pitch, or position along the view). Store the corrected heading and the residual; keep the EXIF value.
2. **Propagate along a sequence.** Photos taken minutes apart by the same phone usually share the compass offset (a local magnetic disturbance or a badly calibrated phone). Offer "apply this correction to photos from this device within N minutes", flagged as inferred.
3. **Record confidence per photo.** Each photo gets a heading uncertainty: EXIF only (default 10 deg), EXIF with `GPSImgDirectionRef` and accuracy tags (use them), corrected by one point (about 1-2 deg), corrected by two points (sub-degree). The same for position (EXIF `GPSHPositioningError` where present, else 8 m). M5 uses these.

**Test:** on the real test set, corrected headings bring the correct photo into the top 3 for at least 9 of 10 hand-picked points (M3 target was 8 of 10), and the residual after correction is under 2 deg.

## M5: probable footprints

For each photo, sample K cameras from its uncertainty (heading, position, pitch; normal distributions from M4's confidence, K = 50-100), compute each footprint, and average:

- **Probable footprint:** P(spot shown) per cell, drawn as a graded layer (for example 90 %, 50 % and 10 % contours) instead of one polygon.
- **Reverse lookup by probability:** "Find photos at a map spot" ranks by P(shown) x detail (cm per pixel), and shows the probability, so "almost certainly shows it" is separated from "might, if the compass was right". This is the user-facing gain: fewer wrong photos at the top.
- **Certain core:** cells shown under every sample (and, optionally, under the worst case within the stated bounds) form a "certainly shown" core, useful in reports.
- Photos corrected in M4 get narrow distributions, so their footprints sharpen automatically: correction is rewarded visibly.

Design notes:
- The camera-frame test is cheap; visibility is the cost. Positions change between samples, so the per-sector cache (keyed by camera position) needs a position quantum (for example 1 m) to be reused across nearby samples.
- Sampling must be reproducible (fixed seed per photo) so footprints do not flicker between redraws.
- No other free tool offers probable photo footprints (BRIEF.md prior art; rechecked 2026-12-08: Photo2GeoJSON, GeoPhoto and the other photo plugins draw points or fixed cones, with no terrain).

**Test:** synthetic camera with known true heading; perturbed EXIF; the true footprint's cells have P >= 0.5 for at least 90 % of their area, and P(shown) of the hand-picked points is calibrated (points shown at P about 0.8 are in the photo about 80 % of the time on the real test set).

## M6: fast engine (optional)

K samples per photo make M5 K times dearer: at about 180 ms per first footprint, 50 samples is about 9 s per photo and over an hour for 500 photos. Options:

1. **Keep the Python sweep, cache harder** (position quantum, sectors). Zero new dependencies. Likely 3-5x.
2. **Optional `viewshed` package** (Rust, exact line of sight on the same bilinear surface, wheels on PyPI for Windows, macOS and Linux; Leeks 2026a). If importable, use it; if not, fall back to the Python sweep with identical results up to the documented any-part-of-cell rule. Keeps the BRIEF rule that the core plugin works with only what ships with QGIS.
3. Offer M5 only for the photos the user is looking at (panel and lookup results), with the batch tool as an explicit long-running job.

Do 1 and 3 first, measure, then 2 if needed. Add a test that the two engines agree on the cross-check surfaces (as tests/test_grass_crosscheck.py does for GRASS).

## M7: Mapillary poses and automatic correction

Measured on Mapillary (spike/MAPILLARY-FINDINGS.md): phone compasses are off by 17 deg (median, heavy
tail) and GPS by 2.8 m, and GPS error matters most for finding photos; Mapillary's computed poses
agree with the lidar to about 2 deg. Three steps, in order of value:

1. **Import from Mapillary.** A processing tool "Import Mapillary images": area (map extent or a
   polygon), date range, perspective/360. Writes the same photo layer as the EXIF importer, with the
   computed position, heading, pitch and roll (from computed_rotation), the camera's focal length
   and distortion, heading_source = "mapillary_sfm", heading_sd = 2 deg, position_sd = 1 m, and the
   image's thumbnail URL instead of a file path (the panel loads it on demand; nothing is copied).
   The token is the user's own (QGIS authentication manager, never stored in the project). Every
   view of a Mapillary image shows the CC BY-SA 4.0 attribution and a link to the image.
   Tests: a recorded API response (no network in CI), rotation-to-angles against the skyline-checked
   examples.
2. **Automatic heading from the skyline.** For a single photo with sky in view: detect the skyline,
   compare with the DSM skyline from the GPS position, and solve heading and pitch (the spike's
   method, buildings and distant terrain only). Offered as "Suggest correction", shown before it is
   saved, with the match quality; falls back to clicking when the match is poor.
3. **Photos as references for each other (optional, later).** Match features between a user photo and
   overlapping photos with good poses (corrected, or Mapillary), and use the matches as control points
   for the existing solver. Needs OpenCV, which QGIS does not ship on every platform, so it stays an
   optional extra; the plugin works without it. Full structure-from-motion stays outside (see below).

## Not now

Structure-from-motion (OpenSfM) heading solving stays an optional outside step (BRIEF.md risk 6). Facade-aware footprints need 3D building models, not a DSM (BRIEF.md risk 4).

## Open questions for the owner

1. Default uncertainties when EXIF has none: 10 deg heading and 8 m position are reasonable for phones; are your site photos mostly phones, or cameras with external GPS?
2. Is a "certainly shown" core useful in your reports, or is the probability layer enough?
3. Is an optional compiled dependency (the `viewshed` wheel) acceptable for M6, or must everything stay pure Python?
