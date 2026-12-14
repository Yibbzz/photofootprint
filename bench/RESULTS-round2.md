# Harness round 2: results and what they mean for the plugin (overnight 14-15 Dec 2026)

Runs: bench/run2.py; raw rows in ~/pf-data/bench/r2_*.jsonl (not in the repo); summary ~/pf-data/bench/r2_summary.txt.
1,000 synthetic photos: Reading (flat, built-up) and Wellington (hilly, 181 m median relief in a 1.4 km window).
Phone errors: GPS N(0, 5 m) per axis (or exact), heading N(0, 10 deg) (or 30 deg), pitch and roll unrecorded.

**Recall** = share of the ground spots a photo truly shows (10-150 m away) that its footprint still contains: the
chance "find photos at this spot" can return the photo. The true pose scores 0.99 (strict line of sight).

## Headline table (recall, mean; heading error median / p90 in deg)

| Method | Reading, GPS 5 m, compass 10 | Wellington, GPS 5 m, compass 10 | Wellington, GPS exact, compass 10 | Reading, GPS 5 m, compass 30 |
| --- | --- | --- | --- | --- |
| EXIF only | 0.63 (6.1 / 15.9) | 0.65 (7.2 / 16.1) | 0.85 (6.6 / 17.1) | 0.49 (19.5 / 46.1) |
| Skyline (used on) | 0.65 (24 %) | 0.66 (24 %) | 0.89 (38 %) | 0.49 (10 %) |
| 1 point | 0.70 (3.8 / 14.6) | 0.72 (3.7 / 13.6) | 0.94 (0.5 / 2.5) | 0.71 (4.3 / 18.2) |
| 3 points, random | 0.84 (1.6 / 9.6) | 0.84 (1.0 / 7.9) | 0.98 (0.3 / 1.3) | 0.79 (1.9 / 13.0) |
| 3 points, near (25-50 m) | 0.81 (3.9 / 12.2) | 0.80 (3.6 / 12.1) | 0.97 | 0.77 |
| 3 points, far (> 100 m) | 0.73 (1.2 / 7.5) | 0.77 (0.9 / 5.9) | 0.96 | 0.69 (1.5 / 25.6) |
| 3 points, spread across frame, far | 0.80 (1.1 / 7.9) | 0.83 (0.7 / 8.3) | 0.96 | 0.73 (1.4 / 29.9) |
| 5 points, random | **0.88** (0.8 / 5.1) | **0.89** (0.6 / 5.2) | **0.98** | **0.85** (1.0 / 11.3) |

## Findings

1. **GPS position error costs as much as compass error.** With a 10 deg compass error, removing the GPS error
   alone lifts recall from 0.65 to 0.85 (Wellington). For spots within 150 m, a 5 m position error moves the
   footprint as much as a 10 deg heading error does. Heading accuracy in degrees is the wrong target on its own.

2. **The best points to click are a mix of near and far, not just far.** Far points pin the heading (best median
   heading) but say little about position, so recall is lower (0.73-0.77) than with random points (0.84). Near
   points pin position but leave heading loose. Random points naturally mix both. Plugin rule to adopt: ask for at
   least one point within about 50 m and at least one beyond about 100 m, and prefer 4-5 points; show the user
   which is missing.

3. **More points keep paying.** Recall rises 0.70 -> 0.84 -> 0.88 for 1, 3 and 5 points (GPS 5 m). With exact
   GPS, 3 points already give 0.98.

4. **Far-only or spread-only points fail badly when the compass is very wrong.** With a 30 deg compass error,
   their p90 heading error is 26-30 deg: the solve, started far from the answer and given only distant points,
   lands in the wrong place. Plugin fix to test: solve heading from one point first, then refine with all points.

5. **The skyline check is trusted on about a quarter of photos, in both cities** (24 % with GPS error, 38 % with
   exact GPS); when trusted it fixes heading to about 1.2 deg (0.12 deg with exact GPS) but cannot fix position,
   so recall only reaches 0.82-0.84 on those photos. Hills did not raise the trust rate in this Wellington window,
   which is largely built-up. With a 30 deg compass error it is trusted on only 10 %: its search range (30 deg) and
   restarts (15 deg) are sized for small errors. Fix to test: widen the search when the heading is uncorrected.

6. **A bad compass (30 deg) roughly halves EXIF recall (0.49)**, and points recover most of it (0.85 with 5).
   Paper G found 8-45 % of real phone headings more than 45 deg off, so this case is common, not extreme.

## Next
- Implement and test in the harness: the near-plus-far point guidance (2), one-point-then-refine solving (4) and a
  wider skyline search for uncorrected headings (5).
- Combine skyline with one near point (heading from the skyline, position from the point).
- Real photos with surveyed poses (field sets) to check how much of this survives real images.
