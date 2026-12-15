"""Test harness, round 4: is feature-based ground truth (resection) good enough to replace an RTK receiver?

For each synthetic photo, K features with known map positions (e.g. LiDAR-picked building/kerb corners) are
clicked; the camera position (x, y) and heading/pitch/roll are solved from them alone, starting from the phone's
GPS and compass with only a weak position prior (50 m sd). Features are 10-150 m away, spread over the image.
Varies K (4, 6, 8) and the features' map error (0.2, 0.5, 1.0 m horizontal sd; height error half that).
Reports position and heading error of the solved "truth". Target: well under phone error (5 m, 10 deg).
Usage: python -m bench.run4 DSM DTM OUT.jsonl N SEED CX CY R"""
import json, math, sys, time
import numpy as np
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera, Pose
from photofootprint.camera import correct
from bench.render import render
from bench.poses import random_poses

a = sys.argv
dsm_p, dtm_p, out = a[1:4]; N, SEED = int(a[4]), int(a[5]); CX, CY, R = float(a[6]), float(a[7]), float(a[8])
CLICK_PX, GPS_SD, HEADING_SD = 2.0, 5.0, 20.0
D, T = Dem(dsm_p), Dem(dtm_p)
rng = np.random.default_rng(SEED)
poses = random_poses(D, T, (CX - R, CY - R, CX + R, CY + R), N, rng)
cam = PinholeCamera(640, 480, 640 / 2 / math.tan(math.radians(32.5)))
wrap = lambda x: (x + 180.0) % 360.0 - 180.0
f = open(out, 'w')
for i, tp in enumerate(poses):
    t0 = time.time(); r = render(D.window(tp.x, tp.y, 700), cam, tp, seed=i)
    rx, ry = tp.x + rng.normal(0, GPS_SD), tp.y + rng.normal(0, GPS_SD)
    rh = (tp.heading + rng.normal(0, HEADING_SD)) % 360
    cand = np.argwhere(np.isfinite(r.dist) & (r.dist > 10) & (r.dist < 150))
    if len(cand) < 50: continue
    for K in (4, 6, 8):
        # spread: one feature per K-th of the image width, alternating near (<50 m) / any where possible
        sel = []
        for t in range(K):
            inb = cand[(cand[:, 1] >= t * cam.width / K) & (cand[:, 1] < (t + 1) * cam.width / K)]
            if len(inb): sel.append(inb[rng.integers(len(inb))])
        if len(sel) < 4: continue
        for map_m in (0.2, 0.5, 1.0):
            pairs = []
            for (row, col) in sel:
                X = r.hit[row, col]
                pairs.append((col + 0.5 + rng.normal(0, CLICK_PX), row + 0.5 + rng.normal(0, CLICK_PX),
                              X[0] + rng.normal(0, map_m), X[1] + rng.normal(0, map_m), X[2] + rng.normal(0, map_m / 2)))
            try:
                c = correct.solve(cam, (rx, ry, tp.z), rh, 0.0, 0.0, pairs, position_sd=50.0)
                row_ = dict(i=i, K=len(sel), map_m=map_m, err_pos=math.hypot(c.x - tp.x, c.y - tp.y),
                            err_heading=abs(wrap(c.heading - tp.heading)), err_pitch=abs(c.pitch - tp.pitch),
                            rms=c.rms_deg, med_dist=float(np.median(r.dist[tuple(np.array(sel).T)])))
            except Exception as e:
                row_ = dict(i=i, K=len(sel), map_m=map_m, error=str(e)[:80])
            f.write(json.dumps(row_) + '\n')
    f.flush(); print(i, f'{time.time() - t0:.1f}s', flush=True)
