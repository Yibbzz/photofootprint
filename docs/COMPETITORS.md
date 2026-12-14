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
