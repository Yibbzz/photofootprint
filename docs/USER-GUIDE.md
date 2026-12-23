# PhotoFootprint user guide

PhotoFootprint answers one question: **which of my photos shows this spot?**

It reads where each photo was taken and which way the camera pointed, works out the ground the photo shows on an elevation model, and removes whatever buildings and terrain hide. Then you can click the map to find the photos that show a spot, or click a photo to find that spot on the map.

This guide covers:

1. [Before you start](#1-before-you-start)
2. [Import photos](#2-import-photos) (from a folder, or from Mapillary)
3. [The photo panel](#3-the-photo-panel)
4. [Find photos that show a spot](#4-find-photos-that-show-a-spot)
5. [Footprint layers](#5-footprint-layers)
6. [How far to trust a photo's direction](#6-how-far-to-trust-a-photos-direction)
7. [Correcting headings](#7-correcting-headings)
8. [Photo layer fields](#8-photo-layer-fields)
9. [Problems and fixes](#9-problems-and-fixes)

---

## 1. Before you start

**You need:**

- **QGIS 3.34 or later.** No extra Python packages are needed.
- **Geotagged photos**, JPEG or HEIC. Most phone photos qualify if location was turned on. The compass direction is stored too on most iPhones and many Android phones.
- **An elevation model** of the area, in a projected coordinate system in metres. Not latitude/longitude.

**Which elevation model:**

| You have | What you get |
|---|---|
| A **DSM** (surface model, includes buildings and trees), about 1 m | The best result: footprints stop at walls, and the skyline check works. |
| A **DTM** (bare ground) | Footprints follow hills but go through buildings. |
| A coarse national or global model (5–30 m) | Rough footprints for open country. Occlusion is switched off automatically. |

In England, the Environment Agency's free 1 m lidar DSM and DTM are ideal. Many countries publish similar lidar. If you have both a DSM and a DTM, give the DSM as the elevation model and the DTM as the ground model. The DTM is used to place the camera at the right height above the ground.

**Install:** Plugins → Manage and Install Plugins → Install from ZIP, choosing the `photofootprint-<version>.zip` from the project's [releases page](https://github.com/Yibbzz/photofootprint/releases). Once the plugin is in the QGIS plugin repository, search for *PhotoFootprint* under All instead (tick *Show also experimental plugins* in Settings). The tools then appear in the **Plugins → PhotoFootprint** menu and in the Processing Toolbox under *PhotoFootprint*. In the Toolbox they work in batch mode and in the model builder.

### Taking photos for a site survey

Any geotagged photos work. If you are photographing a site on purpose, these habits make the directions far more reliable and let the automatic corrections work:

- **Hold the phone in landscape, or tilt it slightly down.** Phones work out the compass direction from the top edge of the phone. Held upright for a portrait photo, that edge points at the sky and the recorded direction becomes close to random: on one test walk, portrait photos were off by anything from −110° to +130°, even two seconds apart.
- **Overlap your photos.** Each photo should share about half its view with the one before. Take a step or two, turn a little, shoot again.
- **Keep them 5–15 m apart, and walk around the site.** Cover it from several directions: front, corners, sides. Take at least two photos facing roughly the same way from slightly different spots.
- **Frame fixed things.** Building corners, kerbs, walls and roof lines. Avoid frames full of cars, people or trees.
- **Use the main (1×) camera** with location turned on. Avoid shooting straight into the sun.

Back at the desk, correct about one photo in four by matching points (5 points where you can), spread around the site and covering each direction. Then run *Correct photos from earlier photos* to correct the rest.

---

## 2. Import photos

**Plugins → PhotoFootprint → Import photos…**

| Setting | What it does |
|---|---|
| Photo folder | The folder holding your photos. |
| Include subfolders | Also reads photos in folders inside it. |
| Projected CRS | The layer's coordinate system. Leave empty to use the local UTM zone, or pick the one your elevation model uses. |
| Camera height above ground | 1.6 m suits a handheld phone. Use your own eye height, or the mast height for mounted cameras. |
| Pitch to assume | For photos that don't record their tilt. 0 is level. |
| Focal length to assume | For photos with no lens data. 26 mm equivalent is a typical phone main camera. |

The result is a point layer with one point per photo. Photos without a GPS position are skipped, and the log lists them.

**Check the `notes` and `status` fields after importing:**

- `no_heading`: the photo has no compass direction. It still appears, but it has no footprint until you set a heading in the photo panel.
- `no focal length: assumed 26 mm`: the field of view is a guess. Check `fov_source`: anything but `default` came from the photo itself.
- `compass heading was magnetic: declination +X deg added for true north`: some phones (Samsung, for example) record compass headings relative to magnetic north. The importer turns them to true north with the World Magnetic Model (WMM2025, valid 2025-2030) at the photo's position and date. The declination is about 1° in Britain, about 20-23° in New Zealand and about -11° on the US east coast. Layers imported with an older version still hold the magnetic value: re-import those photos.
- Headings are true bearings (from true north). The plugin converts them to your map's grid north itself.

### From Mapillary

**Plugins → PhotoFootprint → Import Mapillary photos…** downloads the street photos people have shared on [Mapillary](https://www.mapillary.com) for an area, and makes the same kind of photo layer.

Mapillary rebuilds its photos in 3D, so most come with a **corrected position and direction**, far better than a phone compass (`heading_source` = `sfm`). Photos it could not rebuild keep the uploader's compass (`exif`).

| Setting | What it does |
|---|---|
| Area | Draw or pick it. Up to about 10 km a side, but start small: a few streets can hold thousands of photos. |
| Mapillary token | See below. |
| Folder to save the photos in | Photos are saved here, 2048 pixels wide. Photos already there are not downloaded again. |
| Most photos to download | Stops after this many. |
| Camera height above ground | 2 m suits most Mapillary photos (hand-held or on a car roof). |

**The token.** Mapillary asks for a free access token: sign in at mapillary.com, open *Dashboard → Developers*, register an application, and copy its *client token* (it starts `MLY|`). Store it in QGIS's encrypted password store: **Settings → Options → Authentication → ➕**, method *Basic*, any user name, the token in the *password* box. Then choose that entry in the tool. The token is never written to the layer or the log.

**Licence.** Mapillary photos are licensed **CC BY-SA 4.0**. You can use them freely, but if you publish them or something made from them (a report figure, say), credit "Mapillary and its contributors" and share alike. Each photo's `notes` field says so.

### Directions from a 3D reconstruction (OpenSfM, COLMAP)

If you took many overlapping photos, for example walking along a street, **structure-from-motion** software can work out exactly where each was taken and which way it pointed, from what the photos have in common. [OpenSfM](https://opensfm.org) (used by Mapillary and OpenDroneMap) and [COLMAP](https://colmap.github.io) are free. Their directions are typically within a few degrees, against a typical 9–23° for a phone compass (section 6).

1. Import your photos as usual (section 2).
2. Run OpenSfM or COLMAP on the same photo folder. From COLMAP, use *File → Export model as text*.
3. Run **Plugins → PhotoFootprint → Take directions from a 3D reconstruction…**, with the photo layer and the model file: OpenSfM's `reconstruction.json`, or COLMAP's `images.txt` (with `cameras.txt` beside it).

Photos are matched to the layer **by file name**. Matched photos get the reconstructed heading, pitch, roll and field of view (`heading_source` = `sfm`). With *Also move photos* ticked, the positions come from the model too.

**How the model is placed on the map.** An OpenSfM model with a `reference_lla` is already placed, because OpenSfM used the GPS itself. Any other model (all COLMAP models) floats in its own space, so the plugin places it from your photos' GPS. It takes "up" to be the average of the cameras' up directions, since photos are held roughly level on average. Then it scales, turns and shifts the model to fit the GPS positions. This needs at least 3 matched photos a few metres apart; a longer walk with more photos gives a better direction. GPS fixes that disagree with the rest are left out, and the log lists them. The log also gives the fit's uncertainty, which goes into `heading_sd` when it is larger than the usual 3°.

**Anchors: placing the model on corrected photos.** Phone GPS is often off by several metres *in the same direction* for a whole walk, and fitting to it cannot remove that. If 3 or more photos in the model already have a corrected position (`position_source` = `corrected` or `surveyed`: from 5 or more clicked points, the mesh auto-correct, or a survey), the model is placed on those instead, and photos with a trusted heading also set its turn. Five or more anchors, spread along the walk, are better. The anchors keep their own pose; the log warns about any that disagree with the rest. Untick *Place on corrected photos* to place from GPS only.

The output is a copy of the photo layer, with a `sfm_note` field saying what happened to each photo.

### Correct a whole photo set in one step

**Processing Toolbox → PhotoFootprint → Correct a photo set (structure from motion)** does all of the above for you: the helper (see the auto-correct tools) runs COLMAP on the layer's photos, and the model is placed on your corrected photos (anchors), or on GPS if there are fewer than 3. Give the helper command and the COLMAP program as the helper sees it.

What to expect: the photos must **overlap** (see *Taking photos for a site survey* in section 1). On a 412-photo test walk, all photos joined one model in about 25 minutes on a GPU; placed on 13 photos corrected by the mesh auto-correct, every photo came out within 0.58 m and 0.34° (median), from 5.3 m and 1.6° for the phones' own GPS and compass. Placed on GPS alone, positions stayed about 4.7 m off, because the phones' GPS shared a common error. A walk where each photo looks somewhere new does not join up: one such 95-photo walk gave a model of only 5 photos.

---

## 3. The photo panel

**Plugins → PhotoFootprint → Photo panel** opens a panel beside the map. Choose the photo layer and the elevation model at the top, then select a photo on the map. ◀ and ▶ step through the photos in time order.

**What you see:**

- **The photo.** Scroll to zoom and drag to pan.
- **On the map:**
  - **orange**: the ground the photo shows;
  - **grey dashed**: the photo's full frame before buildings and terrain are removed.

**What you can do:**

| Action | Result |
|---|---|
| Click in the photo | A yellow ✕ marks where that pixel meets the ground on the map, with its distance from the camera. A click on the sky finds nothing. |
| Drag the **Heading** and **Pitch** sliders | The footprint redraws as you drag. **Save heading and pitch** writes them to the layer, marked `manual`. |
| **Probable footprint** | Shades where the photo *probably* looks, given how unreliable its compass and GPS are. See [section 6](#6-how-far-to-trust-a-photos-direction). |
| **Correct heading** | Fix the direction by matching points. See [section 7](#7-correcting-headings). |
| **Check skyline** | Fix the direction from the skyline. See [section 7](#7-correcting-headings). |
| **Apply to nearby photos** | After correcting a photo, carries the same compass correction to photos taken just before and after it. See [section 7](#7-correcting-headings). |

**Max range** limits how far a footprint reaches. 500 m suits towns; use more for open views.

---

## 4. Find photos that show a spot

**One spot:** in the panel, press **Find photos at a map spot** and click the map. You get a list of photos that may show it, best first, for example:

> 1. IMG_0412: 85 % likely, 42 m away, 1.3 cm/px

- **% likely**: how probably the photo really shows the spot, allowing for compass and GPS errors. 100 % means it shows the spot whichever way the error goes; 20 % means only if the compass happened to be close.
- **m away**: the distance from the camera.
- **cm/px**: the detail you'll see. Smaller is sharper.
- **near the edge**: the spot is near the side of the frame, where a small direction error would push it out.

The best photo opens with the spot marked. Click another line to open that photo.

**Many spots:** **Plugins → PhotoFootprint → Find photos at points…** does the same for every point in a layer, for example a list of survey points or reported problems. It writes a table you can save as CSV.

| Setting | What it does |
|---|---|
| Photos per point | How many of the best photos to keep. 0 keeps all of them. |
| Pose samples | How many possible directions are tried for each photo to estimate "% likely". 0 uses only the recorded direction: faster, but with no probability. |

---

## 5. Footprint layers

| Tool | Output |
|---|---|
| **Generate footprints** | For every photo, the ground it shows (visible footprints) and optionally its full frame (raw footprints). **Occlusion** set to *Auto* uses buildings and terrain when the elevation model is 5 m or finer. |
| **Generate probable footprints** | For every photo, three nested areas: shown in at least 90 %, 50 % and 10 % of the possible directions. Darker blue is more certain. |
| **Footprint overlap** | For every pair of photos whose footprints overlap, the ground both show. Useful for finding before-and-after pairs, or photos to compare. |

Footprints are ordinary polygon layers: style, filter, measure and export them like any other layer.

---

## 6. How far to trust a photo's direction

A phone's GPS position is usually right to a few metres. **Its compass is the weak part.** We measured over 300,000 phone photos uploaded to Mapillary in ten cities against Mapillary's own photo reconstruction:

- the typical compass error was **9–23°**, depending on the city;
- **8–45 %** of photos pointed more than 45° away from where the camera really faced. Phones held sideways, magnetic surroundings and cars are common causes;
- errors depend heavily on the person and the phone. The same phone tends to be wrong in the same way for minutes at a time.

So a photo's recorded direction is a good guess, not a fact. The plugin handles this in two ways:

1. **Probabilities everywhere.** Lookups give "% likely", and probable footprints shade the likely and possible areas. An uncorrected compass is treated as about ±14° (1 standard deviation), with a 1 in 10 chance of being wrong by anything. In tests in three cities these probabilities were well calibrated: a "70 %" came true about 70 % of the time.
2. **Correction tools** ([section 7](#7-correcting-headings)) narrow the uncertainty. Footprints and lookups then use the tighter values automatically.

How sure the plugin is about each photo:

| `heading_source` | Meaning | Uncertainty (1 sd) |
|---|---|---|
| `exif` | The phone's compass, uncorrected | 14°, and 10 % chance of a large error |
| `inferred` | Corrected from a nearby corrected photo | 4° plus 0.2° per second apart |
| `manual` | Set by hand with the slider | 5° |
| `skyline` | Corrected by a trusted skyline match | 2° |
| `sfm` | From a 3D reconstruction: Mapillary, OpenSfM or COLMAP | 3° (assumed), 2 % chance of a large error |
| `corrected_1` | Corrected with 1 matched point | 1.5° |
| `corrected_2` | Corrected with 2 or more matched points | 0.75° |

The field of view comes from the camera's lens data and is reliable. It isn't treated as uncertain.

---

## 7. Correcting headings

### Matching points: the most reliable fix

1. In the photo panel, press **Correct heading**.
2. Click a spot in the photo that you can also find on the map, such as a building corner, a lamp post or a kerb junction. Far away and near the ground is best.
3. Click the same spot on the map.
4. Repeat for more points if you can. Then press **Save heading and pitch**.

| Points | What gets fixed |
|---|---|
| 1 | Direction and tilt. Usually enough. |
| 2 or more, well apart in the photo | Also the sideways tilt (roll). |
| 5, spread across the photo | Also the camera position, within the GPS uncertainty. In tests: about 1° and under 1 m. |

The status line shows how well the points fit. It warns you if the correction turns the photo by a lot, which often means a photo click and a map click don't match.

### Check skyline: automatic, but only sometimes possible

**Check skyline** compares the skyline in the photo, where the sky meets the rooftops, with the skyline the elevation model predicts. It needs:

- a **DSM with buildings**, about 1 m;
- **sky** along the top of the photo. Photos under trees, facing a wall or pointing down usually have no answer.

What you see on the photo:

- **orange dashed**: the predicted skyline at the current heading;
- **green**: the heading and tilt where it fits best.

A result is **trusted** only if the check lands on the same heading when started from three different directions, and no other heading fits almost as well (a row of identical buildings can fool it). **A trusted result moves the sliders for you**; press Save to keep it. An untrusted result is drawn but doesn't move the sliders. Compare the green line with the photo and decide yourself.

**What to expect.** On Mapillary test photos (small 1024 px images), trusted results were within 3° of the true direction 80–100 % of the time, but only a few photos in a hundred got one. Full-size photos with open sky do better. The check never invents a correction it isn't sure of.

For many photos at once, use the Processing tool **Check headings against the skyline**:

| Setting | What it does |
|---|---|
| Surface model (DSM) | Must include buildings. |
| Ground model (DTM) | Optional. Places the camera at the right height. |
| Apply trusted corrections | Off: the output only reports results. On: trusted photos also get the new heading and pitch. |
| Also correct nearby photos | Carries each applied correction to nearby photos (see below). |

The output is a copy of your photo layer with extra fields:

- `sky_heading_offset` and `sky_pitch_offset`: the suggested change, in degrees;
- `sky_agreement`: the share of sky columns that matched;
- `sky_trusted`;
- `sky_note`: why there was no answer, or why the result isn't trusted.

Your original layer is not changed.

### Carrying a correction to nearby photos

A phone's compass error changes slowly. If one photo was 12° off, the photos taken seconds before and after it are probably about 12° off too. So one correction can fix a whole run of photos:

- **In the panel:** after correcting a photo with points or the skyline and saving, press **Apply to nearby photos**.
- **In the skyline tool:** tick *Also correct nearby photos*.

Only photos from the **same phone model**, taken **within 1 minute**, that **still have their original compass heading** are changed. Photos you corrected or set by hand are never overwritten. They're marked `inferred`, with an uncertainty that grows with the time gap. Where several corrected photos are near, each photo takes the correction from the one closest in time. The original compass value is always kept in `heading_exif`.

---

## 8. Photo layer fields

| Field | Meaning |
|---|---|
| `photo_id`, `path` | Name and file path. Relative paths are relative to the layer's file, so the folder can be moved as a whole. |
| `type` | `perspective` (an ordinary photo) or `360`. |
| `datetime` | When the photo was taken. |
| `x`, `y`, `z` | Position in the layer's CRS, and GPS altitude. |
| `height_agl` | Camera height above the ground. |
| `heading`, `pitch`, `roll` | Direction (true bearing, degrees clockwise from north), tilt (+ is up) and sideways tilt. **Edit these freely**: footprints follow. |
| `heading_source`, `heading_sd` | Where the heading came from, and its uncertainty ([section 6](#6-how-far-to-trust-a-photos-direction)). |
| `heading_exif` | The compass value as recorded. Never changed by corrections. |
| `hfov`, `vfov`, `focal_*`, `sensor_w_mm`, `fov_source` | Field of view and where it came from. Editing `hfov` is enough to change the field of view. |
| `width`, `height` | Image size as displayed. |
| `gps_error_m`, `gps_dop`, `position_sd`, `position_source` | GPS accuracy, if the phone recorded it, and the position uncertainty used. `position_source` = `sfm` when the position came from a 3D reconstruction. |
| `make`, `model` | The camera. Used to group photos from one phone. |
| `status`, `notes` | Import problems and assumptions. |

---

## 9. Problems and fixes

| Problem | Cause and fix |
|---|---|
| "elevation model must be in a projected CRS" | The elevation model is in latitude/longitude. Reproject it (Raster → Projections → Warp) to a metre-based CRS such as British National Grid or UTM. |
| No footprint, "camera is outside the elevation raster" | The photo is outside the elevation model's area. Use a larger model, or check that the photo's GPS is right. |
| Footprints go through buildings | The elevation model is a DTM, or coarser than 5 m (occlusion is then off). Use a DSM, or set Occlusion to *On*. |
| A footprint points the wrong way | The compass is off: common, see [section 6](#6-how-far-to-trust-a-photos-direction). Use Correct heading, or Check skyline. |
| Footprint too wide or narrow | The field of view is a default (`fov_source` = `default`). Set `hfov` from the phone's specifications. |
| Photo won't display (HEIC) | This QGIS can't read HEIC images. Footprints and lookups still work; convert to JPEG to view. |
| Skyline check: "No skyline match" | Not enough sky, trees close by, or no buildings in the elevation model. Use Correct heading instead. |
| Mapillary: "refused the token" | The token is wrong or was revoked. Copy the *client token* again from mapillary.com → Dashboard → Developers. |
| Reconstruction: "only N photos match" | Photos are matched by file name. Make sure the model was built from the same files, not renamed copies. |
| Reconstruction: "too close together" | The matched photos are within a few metres of each other, so GPS can't fix the model's scale and direction. Include photos from further along the walk. |
| Footprints start on a roof | Without a DTM, the camera is placed on the lowest ground within 2 m of the GPS point. Add a DTM as the ground model. |

**Privacy:** everything runs on your computer. Your photos and their locations are never sent anywhere. The only tool that goes online is *Import Mapillary photos*, which sends Mapillary the area you chose and your token, and downloads its photos.
