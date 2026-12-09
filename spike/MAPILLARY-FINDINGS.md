# Phone compass and GPS error, measured on Mapillary (Wellington, 2026-12-08)

Data: 34,274 Mapillary images (298 sequences, 2014-2026) in LINZ tile BQ31_10000_0304 (south-central
Wellington, 174.750-174.806 E, 41.289-41.355 S), fetched with `spike/mapillary_fetch.py`; analysis
`spike/mapillary_errors.py`. Each image has the uploader's compass and GPS and the values Mapillary's
structure-from-motion computed. Errors are relative to that reconstruction, which is not perfect, so
they are an upper bound. The data (CC BY-SA 4.0, Mapillary) is kept outside the repository, in
`~/pf-data/wellington/`.

Caveat: Mapillary is mostly walking and driving sequences, often with the phone mounted, and a few
contributors dominate (one phone make is 44 % of images). Deliberate site photos, taken standing
still, should be better than this. The numbers are a pessimistic reference, not a description of
site photos.

## Heading (compass minus computed)

| Group | Images | Median abs. error | 68 % within | 90 % within |
| --- | --- | --- | --- | --- |
| All | 34,274 | 16° | 30° | 97° |
| Perspective (normal) | 33,482 | 17° | 31° | 97° |
| 360 | 792 | 4° | 8° | 33° |
| Best makes (Samsung, Sony, Huawei) | 672-4,195 | 5-7° | 10-12° | 27-35° |
| Worst makes (OnePlus, LG) | 3,940-14,602 | 22-23° | 27-62° | 42-126° |

The error is heavy-tailed, not Gaussian: most images are within 10-30°, but about one in ten is off
by more than 90° (likely mounted phones, compass taken from the direction of travel, or portrait/
landscape mix-ups).

## Position (GPS vs computed)

Median 2.8 m, 68 % within 4.9 m, 90 % within 12.5 m, 99 % within 56 m (360 cameras worse: 68 %
within 11 m).

## Is the compass error shared between photos taken close together?

Within a sequence, the change in heading error between two images grows with the time between them:

| Time apart | Median change | 68 % within |
| --- | --- | --- |
| under 10 s | 3.6° | 7.9° |
| 10-60 s | 8.8° | 18° |
| 1-5 min | 13° | 25° |
| 5-10 min | 23° | 36° |

So the error is shared over seconds and fades within minutes. A correction carries over well to
photos taken within about a minute, roughly as well as no correction after five.

## Consequences for the plugin

1. **Apply to nearby photos (M4):** the 10-minute window is too long. Use about 1 minute by default,
   and let the inferred heading uncertainty grow with the time gap (about 4° within 10 s, 9° within
   a minute; beyond that the correction is worth little).
2. **Default heading uncertainty:** 10° (1 sd) is optimistic for phones on this data; 68 % are
   within about 30°. Probable footprints (M5) should use a heavy-tailed model (for example a mixture:
   most photos within 10-15°, about 10 % anywhere), or flag photos whose compass is not trustworthy,
   rather than a single Gaussian.
3. **Default position uncertainty:** 8 m (1 sd) is a little pessimistic; 68 % are within 5 m. Keep
   GPSHPositioningError where present.
4. **Heading correction matters more than expected:** with errors this size, an uncorrected footprint
   at 100 m range is often 30-50 m off sideways. Two-point correction (M4) is the main accuracy gain.

## Ranking test: is the right photo in the top 3? (spike/mapillary_rank.py)

The plugin's own find_photos() on 9,014 perspective images from 2019-2021, LINZ 1 m DSM 2019-2020,
400 random map spots that at least one photo shows (truth: Mapillary's computed poses), max range
80 m, pitch and roll 0 throughout. "Right photo" = the truth ranking's first photo.

| Poses used | Right photo in top 3 | A top-3 photo shows the spot | Share of top 3 that show it |
| --- | --- | --- | --- |
| Phone GPS and compass (raw EXIF) | 46.5 % | 67 % | 51 % |
| Phone GPS, perfect heading | 59 % | 76 % | 64 % |
| Phone GPS, heading corrected from 1 point (simulated, 1.5° sd) | 59 % | 76 % | 64 % |
| Phone GPS, heading corrected from 2 points (simulated, 0.75° sd) | 58.5 % | 76 % | 64 % |
| Computed position, phone compass | 74 % | 87 % | 78 % |

Findings:
- On raw phone data the plugin finds a photo that shows the spot in its top 3 two times in three,
  and the best photo about half the time.
- **Position error matters more than heading error at these ranges.** Fixing the heading alone
  lifts the top-3 hit rate from 47 % to 59 %; fixing the position alone lifts it to 74 %. A 3-5 m GPS
  error at 20-80 m moves a target by several degrees in the frame, and changes which buildings block it.
- Once the heading is within about 1.5°, better heading accuracy no longer helps; the rest is position.
- Caveats: the truth is itself a reconstruction; sequences have many near-identical frames, so
  "right photo" is strict (the "shows the spot" columns are the fairer measure); the simulated
  corrections keep the phone's GPS position, which a real correction partly compensates.

Consequence for M4: control points should also correct the camera **position** when there are enough
of them (3 or more, or 2 with pitch and roll held), with the GPS position and its position_sd as a
prior so few points cannot pull the camera far. That is a resection, and it is where the remaining
ranking gain is.

### With the plugin's own solver (position correction, run 2)

Same 400 spots. Control points simulated: pixels in the lower part of the frame cast at the computed
pose onto the DSM (5-300 m), clicked with 3 px and 0.3 m noise; solver started at the phone pose,
position_sd 5 m. 71 % of photos found enough points (10,771 of 15,212); the rest stay raw.

| Poses used | Right photo in top 3 | A top-3 photo shows the spot | Share of top 3 that show it |
| --- | --- | --- | --- |
| Raw | 46.5 % | 67 % | 51 % |
| Solver, 1 point (heading, pitch) | 58.5 % | 74.5 % | 61 % |
| Solver, 3 points (+ roll, position) | 61 % | 79.5 % | 67.5 % |
| True position, phone compass (ceiling for position) | 74 % | 87 % | 78 % |

Three points gain only a little over one: they recover part of the position error, well short of
the true-position ceiling. Likely causes, to check next: points from a 1.6 m camera are mostly near
and low, which constrains sideways position weakly; the 5 m prior holds the camera back; and 29 % of
photos fall back to raw, which dilutes every solved scenario.

## How good is the "truth"? Skyline check of computed poses against the lidar (spike/mapillary_skyline.py)

From each computed pose, the skyline the 1 m DSM predicts (buildings, or anything over 50 m away;
nearby trees skipped, since lidar canopy is often too low and trees grow) is compared with the skyline
detected in the 1024 px thumbnail; the best shift is the pose's heading and pitch misfit. 300 random
2019-2021 photos: 157 have usable sky, 90 match cleanly (residual under 1° after the shift).
Self-check: the heading implied by computed_rotation equals computed_compass_angle (median 0.00°).

| Match quality (residual after shift) | Photos | Heading misfit, median / 68 % | Pitch misfit, median / 68 % | Signed pitch, median |
| --- | --- | --- | --- | --- |
| under 0.5° (and 25+ columns) | 20 | 0.9 / 2.3° | 1.8 / 2.5° | -1.3° |
| under 1.0° | 49 | 2.2 / 3.1° | 1.8 / 2.6° | -1.0° |
| under 1.5° | 68 | 2.6 / 3.6° | 1.9 / 3.0° | -1.2° |

Reading: the misfit is an upper bound on SfM error, since it also contains the check's own errors (a
1.8 m eye height assumed, lens distortion ignored, a 0.6° column step, residual position error, and
DSM-vs-photo differences). Mapillary's computed headings are within about 1-3° (median) of the lidar;
the phone compass errors measured against them (median 17°, 5° for the best makes) are much larger,
so they are real phone error, not SfM noise. The constant -1° pitch suggests the assumed eye height
or distortion, not the poses. For the paper: state results "relative to SfM, which agrees with the
lidar to about 2°", and treat phone errors under about 3° as unresolved.
