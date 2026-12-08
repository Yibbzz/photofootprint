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
