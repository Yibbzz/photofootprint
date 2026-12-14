# PhotoFootprint: product vision and next stage

Written 2026-12-14. Builds on [BRIEF.md](../BRIEF.md) (requirements, prior art as of 19 Nov 2026),
[PLAN-M4-M6.md](../PLAN-M4-M6.md) and [ARCHITECTURE.md](../ARCHITECTURE.md). This is a direction document, not a
committed plan: the competitor and market check in section 6 comes first.

## 1. The idea in one line

Get the most out of every site photo, however poor its metadata: work out exactly where it was taken from, which way
it points, what it can and cannot see, and then let people click any spot and get the photo that shows it best, or
from the angle they want.

## 2. Why now: data, not algorithms, is the limit

Research on 14 Dec 2026 (viewshed-research: totals/DISCOVERY-2026-12-14.md, access/ERROR-BUDGET-PROTOCOL.md,
discovery/REPORT-data-limits-2026-12-14.md) audited mainstream GIS algorithms: reprojection of count rasters, area
weighting in zonal statistics, slope on lon/lat elevation models, and travel-time move sets. The errors were a few
percent at most and were swamped by input-data error. In a Kenya travel-time study the algorithm moved the headline
answer by 0.4 percentage points, while road-speed assumptions moved it by about 2.

PhotoFootprint already found the same thing (PLAN-M4-M6): its visibility engine agrees with GRASS r.viewshed on over
99 % of cells, while phone compass error (5-15 deg) shifts a footprint 17-52 m sideways at 200 m. **The value is in
fixing the camera's own data, not in a better viewshed.** That is the product's core.

## 3. What exists today (version 0.4.0)

- Import of geotagged photos (normal and 360) and of Mapillary photos with reconstructed positions and directions.
- Directions from 3D reconstructions (OpenSfM, COLMAP).
- Footprints on an elevation model with buildings and terrain cut out.
- Linked photo panel: click the map to find photos showing a spot, best first, with a probability; click the photo
  to find the spot on the map.
- Probable footprints from compass and GPS uncertainty.
- Heading correction from 1-5 matched points, carried to nearby photos from the same phone.
- Skyline check against a surface model (applied only when trusted).
- Footprint overlap between photos.

## 4. What the vision adds

### 4.1 Pose from every available clue (the core engine)
Combine every source of information about where a photo was taken and where it points, each with an honest
uncertainty, into one best estimate:

| Clue | What it fixes | Status |
| --- | --- | --- |
| EXIF GPS, heading, lens, accuracy tags | rough position and direction | done |
| Matched points (user clicks) | heading, pitch, position | done |
| Neighbouring photos from the same phone/time | shared compass offset | done |
| 3D reconstruction from overlapping photos | all six pose values | import done |
| Skyline against a surface model | heading, pitch | built; NO-GO on phone photos as an automatic step (Paper I, 2026-12-14) |
| Terrain and building edges in the image | heading, position | new |
| Recognised landmarks (masts, churches, named buildings) | position and heading by resection | new |
| Text in the image (street and shop signs) read and geocoded | position | new |
| Matching against open street-level imagery (Mapillary, Panoramax) | full pose where coverage exists | new; coverage is thin off main roads (Kenya: 0-5 % of minor roads) |

Combination: a statistical fit (each clue a likelihood term), so a strong clue tightens the answer and a weak one
cannot spoil it. Output is always a pose with an uncertainty, which drives the probable footprints already built.

Test for each clue (fixed before building it): on a held-out set of photos with known pose, the clue must reduce the
median heading or position error by a stated amount, or it is dropped. Paper I's skyline result shows why this gate
matters.

### 4.2 Best view, not just any view
Rank photos at a clicked spot by what the user asks for: the clearest (detail in cm per pixel), the most likely to
truly show it, or the nearest to a chosen viewing direction ("show me the north face"). A small step from the
current reverse lookup.

### 4.3 Coverage for a whole site
The union of what all photos can see, as a map: covered, probably covered, not covered. Answers "where do we still
need photos?" before leaving site.

### 4.4 Web app
The QGIS plugin stays the free, open base. A web app adds features for teams, possibly paid: upload, shared projects,
the heavy pose engine (recognition, sign reading, image matching) run on a server, and reports. Site photos are
often confidential, so hosting, privacy and "never upload by default" (BRIEF.md) must carry over.

### 4.5 Ground truth and the test harness
Every clue in 4.1 is accepted only if it measurably reduces pose error against known true poses. Three sources,
used together:

1. **Own field sets (gold standard).** Photos taken while a survey-grade GNSS receiver (RTK, about 2 cm, or a
   good handheld, about 1 m) logs the camera position; true heading from a sighted landmark or a second surveyed
   point. Scenarios varied on purpose: open ground, near buildings, under trees, near cars and metal; flat and
   hilly ground; level and tilted phone; several phones. Target a few hundred photos over several sessions. These
   photos are private and stay out of repositories.
2. **Synthetic photos with exact poses.** Rendered from open LiDAR surface models and 3D buildings (for example
   England's 1 m DSM) at known poses, then given realistic GPS, compass and tilt error. Unlimited and free; tests the
   geometric clues (skyline, terrain, building edges) but not landmark or sign reading.
3. **Public sets with known poses.** Visual-localisation benchmarks with surveyed poses, and Mapillary reconstructed
   poses as a rougher reference; used to compare against published methods.

Order: build the harness on 2 and 3 first, then design field sessions around the scenarios the harness shows are
hardest. Metrics: median and 90th-percentile position error (m) and heading error (deg), and the share of
reverse lookups whose top photo truly shows the clicked spot.

## 5. Open questions
- Who pays, and how much: surveyors, highways and utilities teams, landscape visual impact consultants, heritage
  and environmental consultants (BRIEF.md target users)?
- What is free in QGIS and what is paid?
- How much of the pose engine works on real phone photos (the Paper I lesson)?
- Licensing: the plugin is GPL-3.0-or-later; a hosted service has different obligations from a distributed one.

## 6. First step: competitor and market check
The November check found ArcGIS Oriented Imagery the closest rival (linked footprints and photo finding, but it needs
an ArcGIS licence); free QGIS tools draw fixed cones. For a paid product the check must widen to commercial
street-imagery and site-imagery platforms, construction 360 tools (OpenSpace, HoloBuilder, StructionSite), drone and
photogrammetry platforms, and AI photo-geolocation tools. Output: who does what, at what price, and where the gap is.
Then a staged roadmap with an objective test per milestone, in the style of PLAN-M4-M6.

## 7. Other research leads from 14 Dec (parked if this goes full-time)
From discovery/REPORT-data-limits-2026-12-14.md: road speeds measured from Mapillary capture times (largely killed
for Kenya by thin coverage), a full input-error budget for hospital access in Kenya, and a calibration test of open
place-data confidence scores against England's food hygiene register.
