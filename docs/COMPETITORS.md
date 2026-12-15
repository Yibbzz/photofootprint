# Competitor and market check (first pass, 2026-12-14)

Web search only; vendor claims are as stated by vendors. Follows the 19 Nov check in BRIEF.md. Prices are given
where public.

| Product | What it does | Overlap with PhotoFootprint | Gap |
| --- | --- | --- | --- |
| ArcGIS Oriented Imagery (Esri) | Click the map, get the best image of that spot; gallery of all images showing it; coverage footprints from camera parameters ([layer docs](https://pro.arcgis.com/en/pro-app/3.6/help/data/imagery/oriented-imagery-layer.htm), [footprint tool](https://doc.esri.com/en/arcgis-pro/latest/tool-reference/oriented-imagery/build-oriented-imagery-footprint.html)). Authoring needs ArcGIS Pro Standard or Advanced ([licensing](https://doc.esri.com/en/arcgis-pro/latest/tool-reference/oriented-imagery/oriented-imagery-toolbox-license.html)) | Closest: the reverse lookup and linked viewer | Assumes the camera pose is already right; no correction of poor phone metadata or uncertainty found in the docs; ArcGIS licence |
| Cyclomedia Street Smart | Own measurable 360 street imagery and LiDAR, cloud viewer, about GBP 90-180 per user per year on UK G-Cloud ([listing](https://www.applytosupply.digitalmarketplace.service.gov.uk/g-cloud/services/227663326052566), [product](https://www.cyclomedia.com/us/street-smart)) | Measuring from georeferenced photos | Their imagery only, captured by their vehicles; no customer site photos found |
| OpenSpace, HoloBuilder, DroneDeploy | 360 site walkthroughs placed automatically on floor plans; quote-based pricing ([OpenSpace pricing](https://www.openspace.ai/pricing), [DroneDeploy vs OpenSpace](https://dronedeploy.com/compare/dronedeploy-vs-openspace)) | Automatic positioning of site imagery | Indoor and floor-plan based; reviewers report misalignment ([G2](https://www.g2.com/products/openspace/pricing)); not GIS or terrain |
| SiteCam, KeoGeo Photos to GIS, GeoTag | Photos on a map from EXIF; KeoGeo shows viewing direction ([SiteCam](https://sitecam.io/geotag-inspection-photos/), [KeoGeo](https://keogeo.io/photos-to-gis)) | Site photo mapping | Points or arrows; no terrain, occlusion or pose correction |
| GeoSpy (Graylark) | AI guesses where a photo was taken, without metadata; sold to government and police ([PetaPixel](https://petapixel.com/2025/01/24/geospy-is-an-ai-tool-that-can-geolocate-photos-in-seconds/), [404 Media](https://www.404media.co/the-powerful-ai-tool-that-cops-or-stalkers-can-use-to-geolocate-photos-in-seconds/)) | "Information from the image itself" | Location only, no heading or footprint; closed; reputational baggage |
| Google ARCore Geospatial API (VPS) | Live phone pose from Street View-derived maps, often sub-metre and sub-degree ([docs](https://developers.google.com/ar/develop/geospatial)) | Precise pose from imagery | Live AR session only, not past photos; needs Google coverage |
| QGIS plugins: camera2geo, Pic2Map, Photo viewpoint, QCALVIEW, ZIV_prime, Viewshed Calculator | Footprints from camera model (camera2geo, QGIS 4, [PyPI](https://pypi.org/project/camera2geo)); monoplotting ([Pic2Map](https://github.com/tproduit/pic2map)); cones; viewpoint calibration ([QCALVIEW](https://plugins.qgis.org/plugins/QCALVIEW/)); viewsheds ([ZIV_prime](https://plugins.qgis.org/plugins/ZIV_prime/), [Viewshed Calculator](https://plugins.qgis.org/plugins/viewshed_calculator_plugin/)) | Pieces of the pipeline | None combines batch footprints, occlusion, pose correction, uncertainty and reverse lookup |

## Reading
- The reverse lookup itself is not unique: Esri has it, behind an ArcGIS licence. PhotoFootprint's free version of it
  is still the only open one found.
- Nobody found takes ordinary, poorly tagged site photos and corrects their pose from clues in the image, with an
  honest uncertainty, before the footprint and lookup. That is the gap and the proposed moat (VISION.md 4.1).
- The technology for precise pose from imagery exists (VPS, structure from motion), but only live, for a vendor's own
  imagery, or for overlapping photo sets. Single, old, isolated site photos are not served.
- Pricing anchors: Cyclomedia about GBP 90-180 per user per year (public sector); OpenSpace priced on project value;
  ArcGIS Pro Standard is a substantial licence. A team web app in the tens of pounds per user per month would sit
  below these.

## Still to check
Esri's Oriented Imagery handling of pose error and depth/occlusion in detail; Pix4D and Bentley iTwin capture;
Mapillary for Organizations today; academic single-image camera pose from DSM/skyline (existing methods and their
accuracies, for the harness); actual willingness to pay among surveyors and LVIA consultants (needs conversations,
which are the user's decision).


## Verified check, 2026-12-15 (official pages read; gaps stated)

| Product | What it does with photos | Pose correction of existing photos? | Fit vs PhotoFootprint |
|---|---|---|---|
| Mapillary | API image fields include `computed_geometry` ("location after running image processing"), `computed_compass_angle`, `computed_rotation` ("corrected orientation"), `atomic_scale` ("scale of the SfM reconstruction"). OpenSfM (BSD-2) "reconstructing camera poses ... integrates external sensor (e.g. GPS ...) measurements". | Yes, for imagery uploaded to Mapillary (public street-level platform); no API found to submit your own photos and get corrected poses back. No accuracy figures published (help centre returned 403; terms not read). The mapillary/OpenSfM repo is archived, pointing to github.com/OpenSfM/OpenSfM. | Closest application of photo-to-photo correction, but platform-bound; no footprints/uncertainty/GIS workflow. |
| Esri ArcGIS Oriented Imagery | Camera pose stored in fields (CameraHeading/Pitch/Roll, height); ElevationSource "DEM or a constant value" for ground-to-image; Build Oriented Imagery Footprint tool; Explore Images: "the best image of that location is loaded"; Footprints button shows all images depicting a location. | Not found in the docs read: pose is taken from the fields. (Intro and what's-new pages 404 after Esri's doc move; not exhaustive.) | Overlaps our *base* features (footprints, best-photo lookup). Our difference: correction of poor poses, uncertainty, open/QGIS. |
| Reconstruct | Standard and 360 photos/video and drone data -> 3D model; "determines your camera's position and orientation for each image"; footage "automatically organized against the reality map floor plan or models". 360 labelled indoors, drone outdoors, phone "on-demand captures". Pricing not public. | Within its own captures/reconstruction; no claim found of registering arbitrary phone photos to an external drone model or BIM. | Construction-focused competitor; closest commercially for site work. Worth watching. |
| Sturfee | VPS: "extract visual fingerprints from the user's ground camera and match against our fingerprint map"; built on satellite imagery; ~15 cities (US, Tokyo, Seoul, Shanghai, Dubai); outdoors. | Live camera only; no existing-photo workflow stated. Site footer "© 2024", SDK "Coming Soon": activity in 2025-26 unconfirmed. | Not a competitor for photo archives. |

Sources: mapillary.com/developer/api-documentation; github.com/mapillary/OpenSfM; reconstructinc.com (home,
product/photogrammetry-reality-mapping, pricing); sturfee.com (home, vps, digital-twin);
pro.arcgis.com/en/pro-app/3.6/help/data/imagery/oriented-imagery-dataset.htm and oriented-imagery-layer.htm.

Reading: the building blocks are productised (Mapillary SfM, photogrammetry suites, live-AR VPS, Esri footprints
and best-image lookup), but no product found that corrects *existing ad-hoc photos* against a user-supplied
reference (drone mesh, city mesh, earlier photos), reports uncertainty, refuses unsure corrections, and works in
open GIS. Esri already covers footprints + "best image of this location" for well-posed imagery, so pose
correction and honesty about uncertainty are the differentiators, not footprints alone.
