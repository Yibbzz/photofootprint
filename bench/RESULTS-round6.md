# Harness round 6 (2026-12-15): catching a wrongly matched point

About 280 synthetic photos per point count (Reading + Wellington), near/far mixed points, clicks 3 px / 0.7 m,
GPS sd 5 m, compass sd 15 deg. Cases: clean; near miss (one map click on another surface point 5-15 m away);
wrong building (15-60 m away). Raw: r6_summary.txt.

| rule | false alarm (clean) | near miss caught | wrong building caught |
|---|---|---|---|
| point's own leave-one-out miss >= max(1.5 deg, 4x others) | 35 % | 22 % | 26 % |
| drop worst residual of the full fit (round 5) | 4-32 % by K | 24-61 % | 23-84 % |
| **rest fit: full RMS >= 0.8 deg and >= 2x RMS without the point (shipped)** | **8.7 %** | **62 %** | **84 %** |
| camera moved > 3 GPS sd (15 m) | 3 % | 25 % | 45 % |

- Ranking points by their own leave-one-out miss fails: a wrong point drags the solves of every other point.
  Comparing how well the *rest* fit without each point works.
- A wrong point hurts most with few points: K=4 wrong building, raw position median 19.5 m; K=8, 4.6 m.
  More points both dilute and expose a wrong one.
- Shipped in correct.check_points (SUSPECT_MIN_DEG 0.8, SUSPECT_FACTOR 2.0, MOVE_WARN_SD 3). Panel use still to
  do: show the suspect and each point's misfit; let the user drop it. With automatic matching, RANSAC
  (bench/automatch.py) does the same job over hundreds of matches.
