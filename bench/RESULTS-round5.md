# Harness round 5 (2026-12-15): click error, one wrong click, focal error

Synthetic photos, Reading and Wellington, about 180 each. GPS sd 5 m, compass sd 15 deg. Points are a near/far
mix. Raw: r5_summary_reading.txt, r5_summary_wlg.txt (their "photos:" line miscounts; n per row is right).
Phone data alone: heading 9.5-10 deg median, position 6.3-6.4 m, recall 0.59-0.61.

## A. Click error (heading / position, median; Reading, Wellington similar)

| points | photo 2 px, map 0.5 m | photo 10 px, map 0.5 m | photo 2 px, map 2 m | photo 10 px, map 2 m |
|---|---|---|---|---|
| 3 | 0.6 deg / 2.7 m | 1.1 / 4.5 | 1.0 / 5.0 | 1.8 / 7.0 |
| 5 | 0.3 / 1.5 (recall 0.92) | 0.8 / 2.4 (0.87) | 1.0 / 5.0 (0.76) | 1.2 / 6.7 (0.76) |
| 8 | 0.2 / 0.9 | 0.6 / 1.5 | 0.8 / 3.7 | 1.0 / 4.0 |

- The map click matters far more than the photo click. At 2 m map error the corrected position is no better
  than phone GPS (and p90 12-22 m is worse); heading still improves to about 1 deg.
- 8 points roughly halve position error against 5 at any click quality.
- Plugin: help the map click (snap to a corner/edge of the surface model near the click; zoom prompt), and
  when clicks are loose, ask for 8 points rather than 5.

## B. One wrong click among 5

| | heading med / p90 | position med / p90 | recall |
|---|---|---|---|
| clean | 0.3 / 0.9 | 1.4 / 4-5 | 0.91-0.94 |
| one wrong, raw | 2.5-3.5 / 21-27 | 10-14 / 71-84 | 0.56 |
| one wrong, drop-worst check | 0.9-1.0 / 15-18 | 4.2-4.5 / 61-73 | 0.67 |

- One wrong click makes the result worse than the phone's own data (recall 0.56 vs 0.60).
- The simple drop-worst-point check fixes it only about 40 % of the time (false alarms on clean sets 2-4 %):
  with 5 points and position free, a wrong point is often absorbed by moving the camera.
- Plugin: needs a stronger check (try every subset leaving one out, compare fits; with 6+ points), show each
  point's misfit to the user, and never move the camera more than the GPS uncertainty allows without a warning.

## C. Focal length wrong (5 points)

| focal error | heading med / p90 | position med | recall |
|---|---|---|---|
| exact | 0.3 / 1.0 | 1.3-1.5 | 0.92-0.93 |
| -10 % / +10 % | 1.2-1.7 / 2.4-2.9 | 3.7-4.2 | 0.83-0.91 |
| -20 % / +20 % | 2.4-3.5 / 4.3-6.0 | 6.9-7.6 | 0.71-0.84 |

- A 10 % focal error (zoomed or cropped photo, unknown phone) already doubles to quadruples the error; 20 % makes
  the position no better than phone GPS.
- Plugin: solve the focal length as well when there are 5+ points and the focal came from a default or the
  photo was cropped/zoomed (fov_source field). Test that solving it does not hurt photos with a correct focal.
