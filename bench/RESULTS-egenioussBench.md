# Real photos: egenioussBench (2026-12-15)

Data: egenioussBench (Fanta-Jende et al. 2025; CC BY-NC-SA 4.0, research use; kept in ~/pf-data, not in this repo).
Braunschweig validation images (smartphone, cm ground truth). Start pose: Android position, pitch and roll;
Android heading minus the dataset-wide 105.6 deg offset (an axis-convention difference in their export, so the
remaining heading error, median 1.6 deg, is optimistic for real phones; position error 5 m is realistic).
Pipeline (bench/egen_run.py): render the reference from the start pose, RoMa matches photo <-> render, lift to 3D,
RANSAC (start-heading only, +-45 deg) + correct.solve with a 5 m GPS prior. No user clicks.

| reference rendered from | photos | heading med / p90 | position med / p90 | within 2 m & 5 deg |
|---|---|---|---|---|
| start (phone) | 80 | 1.6 / 4.6 deg | 5.1 / 6.9 m | - |
| untextured DSM (built from their mesh) | 20 | 17 / 37 | 23 / 58 | 0 % |
| orthophoto draped on DSM, walls grey | 12 | 8.8 / 28 | 7.6 / 20 | 0 % |
| **textured mesh** | **80** | **0.26 / 0.63** | **0.60 / 1.45** | **94 %** (30 % within 0.5 m & 2 deg; 100 % within 5 m & 10 deg) |

Published baselines on the 42-image test split (different split, retrieval-based, textured mesh): MeshLoc
0.97 m / 0.63 deg median, 66.67 % within 2 m & 5 deg; Vultaggio et al. 0.89 m / 0.56 deg, 69.05 %.
Not directly comparable (their test split withholds truth, and they start without our phone prior), but it
shows a phone-prior + RoMa + textured-render pipeline is at least competitive.

Conclusions
- Automatic control points work on real photos when the reference has wall texture (oblique-imagery mesh).
- Untextured LiDAR, and LiDAR with an orthophoto draped on it, do not: street photos are mostly walls, which
  top-down data cannot show. In those areas the plugin falls back to skyline + guided manual points, and
  automatic correction must pass a do-no-harm gate (turn <= 45 deg, move <= 4 GPS sd) or be discarded.
- Next: the heading prior here is too good; test with realistic compass error (add 10-30 deg noise, MULTI=1),
  and tune the gate on these runs.
