"""Test harness, round 5: realistic clicking error, one wrong click, wrong focal length.

Points are a near/far mix (K=3: 1 near + 2 far; 5: 2 + 3; 8: 3 + 3 + 2 any). GPS sd 5 m, compass sd 15 deg.
A  click: photo click sd {2, 5, 10} px x map click sd {0.5, 1, 2} m x K {3, 5, 8}.
B  wrong click: K=5, one point's map position swapped for another visible surface point 10-60 m from it.
   'raw' = solve as is; 'check' = drop the worst-fitting point if its angular error > max(1 deg, 3x the
   median of the others) and re-solve. Clean sets go through the same check (false alarms).
C  focal: the solver and footprint use the focal length off by {-20, -10, +10, +20} %, K=5.
Recall (as rounds 2-3) is computed for K=5 rows and C rows.
Usage: python -m bench.run5 DSM DTM OUT.jsonl N SEED CX CY R"""
import json, math, sys, time
import numpy as np
from photofootprint.terrain.dem import Dem
from photofootprint.terrain.raycast import line_of_sight
from photofootprint.camera.model import PinholeCamera, Pose, point_to_pixel
from photofootprint.camera import correct
from bench.render import render
from bench.poses import random_poses

a = sys.argv
dsm_p, dtm_p, out = a[1:4]; N, SEED = int(a[4]), int(a[5]); CX, CY, R = float(a[6]), float(a[7]), float(a[8])
GPS_SD, HEADING_SD, S = 5.0, 15.0, 150
D, T = Dem(dsm_p), Dem(dtm_p)
rng = np.random.default_rng(SEED)
poses = random_poses(D, T, (CX - R, CY - R, CX + R, CY + R), N, rng)
F0 = 640 / 2 / math.tan(math.radians(32.5))
cam = PinholeCamera(640, 480, F0)
wrap = lambda x: (x + 180.0) % 360.0 - 180.0
MIX = {3: (1, 2, 0), 5: (2, 3, 0), 8: (3, 3, 2)}
f = open(out, 'w')
for i, tp in enumerate(poses):
    win = D.window(tp.x, tp.y, 700)
    t0 = time.time(); r = render(win, cam, tp, seed=i)
    rx, ry = tp.x + rng.normal(0, GPS_SD), tp.y + rng.normal(0, GPS_SD)
    rh = (tp.heading + rng.normal(0, HEADING_SD)) % 360
    vis = np.argwhere(np.isfinite(r.dist) & (r.dist > 10) & (r.dist < 150))
    if len(vis) < 50: continue
    spots = r.hit[tuple(vis[rng.choice(len(vis), size=min(S, len(vis)), replace=False)].T)]
    def recall(c_, h, p, x, y):
        pose = Pose(x, y, tp.z, h % 360, p, 0.0)
        u, v, inside = point_to_pixel(c_, pose, spots)
        return sum(line_of_sight(win, pose.centre, spots[k] + np.array([0, 0, 0.05])) for k in np.nonzero(inside)[0]) / len(spots)
    cand = np.argwhere(np.isfinite(r.dist) & (r.dist > 25))
    dists = r.dist[tuple(cand.T)]
    near_i, far_i, all_i = np.nonzero(dists < 50)[0], np.nonzero(dists > 100)[0], np.arange(len(cand))
    sets = {}
    for K, (nn, nf, na) in MIX.items():
        if len(near_i) < nn or len(far_i) < nf: continue
        s = list(rng.choice(near_i, nn, replace=False)) + list(rng.choice(far_i, nf, replace=False))
        if na: s += list(rng.choice(np.setdiff1d(all_i, s), na, replace=False))
        sets[K] = cand[s]
    def pairs_for(sel, px, mm, z_noise=True):
        return [(c + 0.5 + rng.normal(0, px), rr + 0.5 + rng.normal(0, px),
                 r.hit[rr, c][0] + rng.normal(0, mm), r.hit[rr, c][1] + rng.normal(0, mm),
                 r.hit[rr, c][2] + (rng.normal(0, mm / 2) if z_noise else 0.0)) for rr, c in sel]
    def solve(c_, P):
        return correct.solve(c_, (rx, ry, tp.z), rh, 0.0, 0.0, P, position_sd=GPS_SD)
    def emit(test, c, c_=None, **kw):
        row = dict(i=i, test=test, err_heading=abs(wrap(c.heading - tp.heading)), err_pitch=abs(c.pitch - tp.pitch),
                   err_pos=math.hypot(c.x - tp.x, c.y - tp.y), rms=c.rms_deg, **kw)
        if c_ is not None: row['recall'] = recall(c_, c.heading, c.pitch, c.x, c.y)
        f.write(json.dumps(row) + '\n')
    if 5 in sets:   # phone baseline recall for reference
        f.write(json.dumps(dict(i=i, test='exif', recall=recall(cam, rh, 0.0, rx, ry),
                                err_heading=abs(wrap(rh - tp.heading)), err_pos=math.hypot(rx - tp.x, ry - tp.y))) + '\n')
    # A
    for K, sel in sets.items():
        for px in (2.0, 5.0, 10.0):
            for mm in (0.5, 1.0, 2.0):
                try: emit('A', solve(cam, pairs_for(sel, px, mm)), cam if K == 5 else None, K=K, px=px, map_m=mm)
                except Exception: pass
    if 5 not in sets: f.flush(); continue
    sel = sets[5]
    # B
    def checked(P):
        c = solve(cam, P)
        e = correct.angular_errors(cam, (c.x, c.y, tp.z), c.heading, c.pitch, c.roll, P)
        k = int(np.argmax(e)); others = np.delete(e, k)
        if e[k] > max(1.0, 3 * np.median(others)):
            return solve(cam, [p for j, p in enumerate(P) if j != k]), k
        return c, None
    for wrong in (False, True):
        P = pairs_for(sel, 2.0, 0.5)
        bad = None
        if wrong:
            bad = int(rng.integers(5)); X = np.array(P[bad][2:5])
            dd = np.hypot(*(r.hit[tuple(cand.T)][:, :2] - X[:2]).T)
            ok = np.nonzero((dd > 10) & (dd < 60))[0]
            if not len(ok): continue
            Y = r.hit[tuple(cand[rng.choice(ok)])]
            P[bad] = (P[bad][0], P[bad][1], Y[0], Y[1], Y[2])
        try:
            emit('B', solve(cam, P), cam, wrong=wrong, mode='raw')
            c, dropped = checked(P)
            emit('B', c, cam, wrong=wrong, mode='check', dropped=dropped, caught=(dropped == bad) if wrong else None)
        except Exception: pass
    # C
    for e_ in (-0.2, -0.1, 0.1, 0.2):
        c_ = PinholeCamera(640, 480, F0 * (1 + e_))
        try: emit('C', solve(c_, pairs_for(sel, 2.0, 0.5)), c_, focal_err=e_)
        except Exception: pass
    f.flush(); print(i, f'{time.time() - t0:.1f}s', flush=True)
