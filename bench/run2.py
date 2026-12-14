"""Test harness, round 2: point placement, a user-facing score, and any study area.

As bench.run (true pose -> synthetic photo -> phone-like reported pose -> correction), plus:
- Point placement for matched points (k = 3 unless stated): random, near (hit 25-50 m away), far (> 100 m),
  spread (one point in each third of the image width, the farthest available in each), and random k = 5.
- Footprint recall: S ground spots the photo truly shows (pixels hitting the surface 10-150 m away, sampled
  uniformly over pixels) are tested against each method's pose: a spot counts as shown if it projects inside
  the frame and has line of sight from the method's camera position (the plugin's own projection and line-of-sight
  code). Recall = share of truly shown spots the method's footprint still contains: the chance that "find photos
  at this spot" can return this photo.
Usage: python -m bench.run2 DSM DTM OUT.jsonl N SEED GPS_SD HEADING_SD CX CY R"""
import json, math, sys, time
import numpy as np
from photofootprint.terrain.dem import Dem
from photofootprint.terrain.raycast import line_of_sight
from photofootprint.camera.model import PinholeCamera, Pose, point_to_pixel
from photofootprint.camera import skyline, correct
from bench.render import render
from bench.poses import random_poses

a = sys.argv
dsm_p, dtm_p, out = a[1:4]; N, SEED = int(a[4]), int(a[5])
GPS_SD, HEADING_SD = float(a[6]), float(a[7]); CX, CY, R = float(a[8]), float(a[9]), float(a[10])
CLICK_PX, MAP_M, S = 2.0, 0.5, 150
D, T = Dem(dsm_p), Dem(dtm_p)
rng = np.random.default_rng(SEED)
poses = random_poses(D, T, (CX - R, CY - R, CX + R, CY + R), N, rng)
cam = PinholeCamera(640, 480, 640 / 2 / math.tan(math.radians(32.5)))
wrap = lambda x: (x + 180.0) % 360.0 - 180.0
f = open(out, 'w')
print('poses', len(poses), flush=True)
for i, tp in enumerate(poses):
    win = D.window(tp.x, tp.y, 700)
    t0 = time.time(); r = render(win, cam, tp, seed=i)
    rx, ry = tp.x + rng.normal(0, GPS_SD), tp.y + rng.normal(0, GPS_SD)
    rp = Pose(rx, ry, tp.z, (tp.heading + rng.normal(0, HEADING_SD)) % 360, 0.0, 0.0)
    vis = np.argwhere(np.isfinite(r.dist) & (r.dist > 10) & (r.dist < 150))
    spots = r.hit[tuple(vis[rng.choice(len(vis), size=min(S, len(vis)), replace=False)].T)] if len(vis) else np.empty((0, 3))
    def recall(h, p, x, y):
        if len(spots) == 0: return None
        pose = Pose(x, y, tp.z, h % 360, p, 0.0)
        u, v, inside = point_to_pixel(cam, pose, spots)
        shown = 0
        for k in np.nonzero(inside)[0]:
            shown += line_of_sight(win, pose.centre, spots[k] + np.array([0, 0, 0.05]))
        return shown / len(spots)
    base = dict(i=i, seed=SEED, gps_sd=GPS_SD, heading_sd=HEADING_SD, sky=float(np.isnan(r.dist).mean()),
                relief=float(np.nanmax(win.z) - np.nanmin(win.z)), n_spots=len(spots))
    def emit(method, h, p, x, y, **kw):
        f.write(json.dumps(dict(base, method=method, err_heading=abs(wrap(h - tp.heading)), err_pitch=abs(p - tp.pitch),
                                err_pos=math.hypot(x - tp.x, y - tp.y), recall=recall(h, p, x, y), **kw)) + '\n')
    emit('truth', tp.heading, tp.pitch, tp.x, tp.y)
    emit('exif', rp.heading, rp.pitch, rx, ry)
    try:
        s = skyline.check(D.window(rx, ry, 700), cam, rp, r.image)
    except Exception:
        s = None
    if s is not None and s.trusted:
        emit('skyline', rp.heading + s.heading_offset_deg, rp.pitch + s.pitch_offset_deg, rx, ry, applied=True)
    else:
        emit('skyline', rp.heading, rp.pitch, rx, ry, applied=False)
    cand = np.argwhere(np.isfinite(r.dist) & (r.dist > 25))
    dists = r.dist[tuple(cand.T)] if len(cand) else np.empty(0)
    def pick(strategy, k):
        if strategy == 'random':
            m = np.ones(len(cand), bool)
        elif strategy == 'near':
            m = dists < 50
        elif strategy == 'far':
            m = dists > 100
        elif strategy == 'spread':
            out_ = []
            for t in range(3):
                inb = np.nonzero((cand[:, 1] >= t * cam.width / 3) & (cand[:, 1] < (t + 1) * cam.width / 3))[0]
                if len(inb) == 0: return None
                top = inb[np.argsort(dists[inb])[-max(1, len(inb) // 10):]]     # the farthest 10 % in this third
                out_.append(cand[rng.choice(top)])
            return np.array(out_)
        idx = np.nonzero(m)[0]
        if len(idx) < k: return None
        return cand[rng.choice(idx, size=k, replace=False)]
    for name, strategy, k in (('pts1_random', 'random', 1), ('pts3_random', 'random', 3), ('pts3_near', 'near', 3),
                              ('pts3_far', 'far', 3), ('pts3_spread', 'spread', 3), ('pts5_random', 'random', 5)):
        sel = pick(strategy, k)
        if sel is None:
            emit(name, rp.heading, rp.pitch, rx, ry, applied=False); continue
        pairs = []
        for (row, col) in sel:
            X = r.hit[row, col]
            pairs.append((col + 0.5 + rng.normal(0, CLICK_PX), row + 0.5 + rng.normal(0, CLICK_PX),
                          X[0] + rng.normal(0, MAP_M), X[1] + rng.normal(0, MAP_M), X[2]))
        try:
            c = correct.solve(cam, (rx, ry, tp.z), rp.heading, rp.pitch, rp.roll, pairs,
                              position_sd=GPS_SD if (k >= 2 and GPS_SD > 0) else None)
            emit(name, c.heading, c.pitch, c.x if c.x is not None else rx, c.y if c.y is not None else ry,
                 applied=True, rms=c.rms_deg)
        except Exception as e:
            emit(name, rp.heading, rp.pitch, rx, ry, applied=False, error=str(e)[:80])
    f.flush()
    print(i, f'{time.time() - t0:.1f}s', flush=True)
