"""Test harness, round 6: catching a wrongly matched point (leave-one-out check).

Near/far mixed points, K in {4, 5, 6, 8}; clicks 3 px / 0.7 m; GPS sd 5 m, compass sd 15 deg. Per set: clean,
'near_miss' (one point's map position moved to another surface point 5-15 m away: the next corner) and
'swap' (moved 15-60 m: a different building). Records the full solve, and for each left-out point its
misfit and the solve without it, so thresholds can be tuned offline (bench.summary6).
Usage: python -m bench.run6 DSM DTM OUT.jsonl N SEED CX CY R"""
import json, math, sys, time
import numpy as np
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera
from photofootprint.camera import correct
from bench.render import render
from bench.poses import random_poses

a = sys.argv
dsm_p, dtm_p, out = a[1:4]; N, SEED = int(a[4]), int(a[5]); CX, CY, R = float(a[6]), float(a[7]), float(a[8])
GPS_SD, HEADING_SD, PX, MM = 5.0, 15.0, 3.0, 0.7
D, T = Dem(dsm_p), Dem(dtm_p)
rng = np.random.default_rng(SEED)
poses = random_poses(D, T, (CX - R, CY - R, CX + R, CY + R), N, rng)
cam = PinholeCamera(640, 480, 640 / 2 / math.tan(math.radians(32.5)))
wrap = lambda x: (x + 180.0) % 360.0 - 180.0
MIX = {4: (2, 2), 5: (2, 3), 6: (3, 3), 8: (4, 4)}
f = open(out, 'w')
for i, tp in enumerate(poses):
    t0 = time.time(); r = render(D.window(tp.x, tp.y, 700), cam, tp, seed=i)
    rx, ry = tp.x + rng.normal(0, GPS_SD), tp.y + rng.normal(0, GPS_SD)
    rh = (tp.heading + rng.normal(0, HEADING_SD)) % 360
    centre = (rx, ry, tp.z)
    cand = np.argwhere(np.isfinite(r.dist) & (r.dist > 25) & (r.dist < 250))
    if len(cand) < 50: continue
    dists = r.dist[tuple(cand.T)]; hits = r.hit[tuple(cand.T)]
    near_i, far_i = np.nonzero(dists < 50)[0], np.nonzero(dists > 100)[0]
    err = lambda c: (abs(wrap(c.heading - tp.heading)), math.hypot(c.x - tp.x, c.y - tp.y))
    for K, (nn, nf) in MIX.items():
        if len(near_i) < nn or len(far_i) < nf: continue
        idx = list(rng.choice(near_i, nn, replace=False)) + list(rng.choice(far_i, nf, replace=False))
        base = [(cand[j][1] + 0.5 + rng.normal(0, PX), cand[j][0] + 0.5 + rng.normal(0, PX),
                 hits[j][0] + rng.normal(0, MM), hits[j][1] + rng.normal(0, MM), hits[j][2]) for j in idx]
        for case, lo, hi in (('clean', 0, 0), ('near_miss', 5, 15), ('swap', 15, 60)):
            P, bad = list(base), None
            if case != 'clean':
                bad = int(rng.integers(K)); X = np.array(P[bad][2:4])
                dd = np.hypot(*(hits[:, :2] - X).T)
                ok = np.nonzero((dd > lo) & (dd < hi))[0]
                if not len(ok): continue
                Y = hits[rng.choice(ok)]
                P[bad] = (P[bad][0], P[bad][1], Y[0] + rng.normal(0, MM), Y[1] + rng.normal(0, MM), Y[2])
            try:
                full = correct.solve(cam, centre, rh, 0.0, 0.0, P, position_sd=GPS_SD)
                loo = []
                for k in range(K):
                    c = correct.solve(cam, centre, rh, 0.0, 0.0, P[:k] + P[k + 1:], position_sd=GPS_SD)
                    m = float(correct.angular_errors(cam, (c.x, c.y, tp.z), c.heading, c.pitch, c.roll, [P[k]])[0])
                    loo.append(dict(misfit=m, rest_rms=c.rms_deg, moved=c.moved_m, err_heading=err(c)[0], err_pos=err(c)[1]))
                fe = correct.angular_errors(cam, (full.x, full.y, tp.z), full.heading, full.pitch, full.roll, P)
                f.write(json.dumps(dict(i=i, K=K, case=case, bad=bad, err_heading=err(full)[0], err_pos=err(full)[1],
                                        moved=full.moved_m, rms=full.rms_deg, full_resid=[float(x) for x in fe], loo=loo)) + '\n')
            except Exception as e:
                print('err', e, flush=True)
    f.flush(); print(i, f'{time.time() - t0:.1f}s', flush=True)
