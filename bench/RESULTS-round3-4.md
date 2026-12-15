# Harness rounds 3 and 4 (2026-12-15)

Synthetic photos, Reading and Wellington, GPS sd 5 m. Raw summaries: r3_summary.txt, r3_paired.txt, r4_summary.txt.

## Round 3: the fixes suggested by round 2 (800 photos)

Like-for-like on photos where every point method applied (138-166 per run):

| method | recall (4 runs) | heading p90 (deg) | position median (m) |
|---|---|---|---|
| phone EXIF | 0.51-0.67 | 15-50 | 5.6-6.7 |
| 3 random | 0.87-0.90 | 5.0-6.1 | 2.0-2.1 |
| 3 far | 0.75-0.80 | 2.5-3.3 | 3.5-4.5 |
| 3 mix (1 near + 2 far) | 0.86-0.89 | 1.4-2.0 | 1.8-2.2 |
| 5 random | 0.92-0.93 | 1.9-3.4 | 1.2-1.4 |
| 5 mix (2 near + 3 far) | 0.92-0.94 | 0.8-1.0 | 1.2-1.5 |

- Near + far mix: keeps the recall of random points and cuts the heading tail by 3x. Guidance: about 5 points,
  at least 2 near (< 50 m) and 2 far (> 100 m).
- Solving from one point first, then refining: no gain (equal or slightly worse). Dropped.
- Skyline search widened to +-60 deg: trusted on fewer photos (5-14 % vs 8-25 %): more look-alike matches. Dropped.
- Skyline + one near point: usable only when the skyline is trusted; too rare to matter.

## Round 4: can feature-based truth (resection) replace an RTK receiver? (289 photos)

K features with known map positions solve camera position and angles from a weak 50 m prior. Rows with
K = 5 or 7 are too few to read (the spread rule rarely yields them).

| K | map error | position med / p90 (m) | heading med / p90 (deg) |
|---|---|---|---|
| 4 | 0.2 m | 0.5 / 1.3-1.5 | 0.5 / 2.7 |
| 6 | 0.2 m | 0.3-0.5 / 0.8 | 0.3-0.4 / 1.1-1.6 |
| 8 | 0.2 m | 0.3 / 0.6-0.7 | 0.2-0.3 / 0.8-0.9 |
| 8 | 0.5 m | 0.7 / 1.3-1.7 | 0.6 / 2.0-2.4 |
| 8 | 1.0 m | 1.5-1.6 / 3.1-3.3 | 1.4-1.5 / 4.4-5.2 |

Reading: truth must be well below the error being measured. Against raw phone data (5 m, 10-30 deg) 8 features
at 0.5 m are enough. Against the plugin's corrected result (about 1.3 m, p90 heading about 1 deg) only 0.2 m
features would do, and map features (LiDAR or OS building corners) are more like 0.3-0.5 m. Real photos add lens
distortion and click error. So feature truth can show the gain over phone data, but not grade the corrected
pose; that needs an independent camera position (RTK/PPK), after which features give heading to a fraction of a degree.
