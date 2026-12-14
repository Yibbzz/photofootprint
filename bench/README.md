# Test harness (not part of the plugin package)

Measures how well each pose-correction method recovers a camera's true pose. See docs/VISION.md, section 4.5.

## Synthetic set (built 2026-12-14)
- `render.py`: renders a synthetic photo from a DSM at an exact pose by marching every pixel ray across the
  bilinear surface the plugin uses. Returns the image, the world point hit by each pixel and its distance.
  Hit points reproject to their pixels exactly (checked in `smoke.py`).
- `poses.py`: random true poses on open ground (DSM within 0.3 m of the DTM within 3 m), eye height 1.6 m,
  uniform heading, pitch N(0, 4 deg), roll N(0, 1.5 deg).
- `run.py`: the phone reports the pose with GPS error N(0, GPS_SD) per axis and heading error N(0,
  HEADING_SD), pitch and roll unknown. Methods: no correction, the skyline check (applied only when trusted),
  and 1-3 matched points (pixel noise 2 px, map noise 0.5 m). Writes one JSON line per photo and method.
- `summary.py`: median and 90th-percentile heading, pitch and position errors per method.

Run (Reading, Environment Agency 1 m DSM and DTM, OGL v3):

    python -m bench.run DSM.vrt DTM.vrt OUT.jsonl 150 SEED [GPS_SD HEADING_SD]
    python -m bench.summary OUT.jsonl

## Limits of the synthetic images
Plain shading, no texture or colour detail, no people, cars, clouds or lens distortion; the DSM is both the
world and the model, so the skyline check sees a perfect match when the pose is right. Results are therefore an
upper bound for the geometric clues and say nothing about recognition or sign reading. Real photos with
surveyed poses (field sets) are the next stage.

## First results (2026-12-14, Reading, 150 photos each, heading error sd 10 deg)
| Method | GPS sd 5 m: heading med / p90 | GPS exact: heading med / p90 |
| --- | --- | --- |
| none (EXIF) | 6.8 / 18.2 | 7.7 / 15.3 |
| skyline, when trusted | 1.1 / 4.8 (19 %% of photos) | 0.09 / 0.23 (31 %%) |
| 1 point | 4.9 / 17.2 | 0.47 / 1.7 |
| 3 points | 1.6 / 12.5 (position 6.3 -> 2.6 m) | 0.37 / 1.2 |

Reading: once heading is corrected, GPS error is the limit. A 5 m position error seen from points 25 m away is
about 11 deg, which the 2-3 point position solve only partly removes; it also lowers how often the skyline check
trusts itself (31 -> 19 %%). Next: prefer distant, well-spread points (or warn), and test more points and position
priors; repeat on hilly terrain (Wellington).
