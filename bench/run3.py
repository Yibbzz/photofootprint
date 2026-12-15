"""Test harness, round 3: the fixes suggested by round 2 (bench/RESULTS-round2.md).

Same poses as round 2 for the same arguments (poses are drawn first from the seed), same recall score. Methods:
- exif, pts3_random, pts3_far, pts5_random: round-2 baselines, recomputed.
- pts3_mix: 1 point near (25-50 m) + 2 far (> 100 m).  pts5_mix: 2 near + 3 far.
- pts3_far_2step / pts3_mix_2step: solve angles from one point first (no position move), then solve all points
  with position moving, starting only from that heading (correct.solve multistart=False).
- skyline: the check as shipped (search +-30 deg).  skyline_wide: search +-60 deg.
- sky_near1: skyline_wide heading/pitch when trusted, then one near point moves the camera: x, y solved by
  least squares on that point's ray direction with the GPS sd as a prior (heading and pitch held).
Usage: python -m bench.run3 DSM DTM OUT.jsonl N SEED GPS_SD HEADING_SD CX CY R"""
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
psd = GPS_SD if GPS_SD > 0 else None


def move_from_point(h, p, x0, y0, z, pair, sd):
    """Hold heading/pitch; move x, y so the clicked pixel's ray points at its world point (prior: sd)."""
    if sd is None: return x0, y0
    xy = np.zeros(2)
    def res(q):
        rays, d = correct._angles(cam, np.array([x0 + q[0], y0 + q[1], z]), (h, p, 0.0), np.asarray([pair], float))
        return np.concatenate([((rays - d) / math.radians(correct.CLICK_SD_DEG)).ravel(), q / sd])
    for _ in range(20):
        r = res(xy); J = np.empty((len(r), 2))
        for k in range(2):
            dq = np.zeros(2); dq[k] = 1e-3; J[:, k] = (res(xy + dq) - r) / 1e-3
        st, *_ = np.linalg.lstsq(J, -r, rcond=None); xy += st
        if np.max(np.abs(st)) < 1e-6: break
    return x0 + xy[0], y0 + xy[1]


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
        return sum(line_of_sight(win, pose.centre, spots[k] + np.array([0, 0, 0.05])) for k in np.nonzero(inside)[0]) / len(spots)
    base = dict(i=i, seed=SEED, gps_sd=GPS_SD, heading_sd=HEADING_SD, sky=float(np.isnan(r.dist).mean()),
                relief=float(np.nanmax(win.z) - np.nanmin(win.z)), n_spots=len(spots))
    def emit(method, h, p, x, y, **kw):
        f.write(json.dumps(dict(base, method=method, err_heading=abs(wrap(h - tp.heading)), err_pitch=abs(p - tp.pitch),
                                err_pos=math.hypot(x - tp.x, y - tp.y), recall=recall(h, p, x, y), **kw)) + '\n')
    emit('exif', rp.heading, rp.pitch, rx, ry)
    rwin = D.window(rx, ry, 700)
    sky = {}
    for name, ms in (('skyline', skyline.MAX_SHIFT_DEG), ('skyline_wide', 60.0)):
        try: s = skyline.check(rwin, cam, rp, r.image, max_shift_deg=ms)
        except Exception: s = None
        if s is not None and s.trusted:
            sky[name] = (rp.heading + s.heading_offset_deg, rp.pitch + s.pitch_offset_deg)
            emit(name, *sky[name], rx, ry, applied=True)
        else:
            emit(name, rp.heading, rp.pitch, rx, ry, applied=False)

    cand = np.argwhere(np.isfinite(r.dist) & (r.dist > 25))
    dists = r.dist[tuple(cand.T)] if len(cand) else np.empty(0)
    near_i, far_i = np.nonzero(dists < 50)[0], np.nonzero(dists > 100)[0]
    def take(idx, k):
        return None if len(idx) < k else list(cand[rng.choice(idx, size=k, replace=False)])
    def to_pairs(sel):
        out_ = []
        for (row, col) in sel:
            X = r.hit[row, col]
            out_.append((col + 0.5 + rng.normal(0, CLICK_PX), row + 0.5 + rng.normal(0, CLICK_PX),
                         X[0] + rng.normal(0, MAP_M), X[1] + rng.normal(0, MAP_M), X[2]))
        return out_
    n1, n2, f2, f3 = take(near_i, 1), take(near_i, 2), take(far_i, 2), take(far_i, 3)
    sets = {'pts3_random': take(np.arange(len(cand)), 3), 'pts5_random': take(np.arange(len(cand)), 5),
            'pts3_far': f3, 'pts3_mix': (n1 + f2) if n1 and f2 else None,
            'pts5_mix': (n2 + f3) if n2 and f3 else None}
    pairs = {k: to_pairs(v) for k, v in sets.items() if v is not None}
    def solve(name, P, two_step=False):
        try:
            h0, p0 = rp.heading, rp.pitch
            if two_step:
                c1 = correct.solve(cam, (rx, ry, tp.z), rp.heading, rp.pitch, 0.0, P[:1])
                h0, p0 = c1.heading, c1.pitch
            c = correct.solve(cam, (rx, ry, tp.z), h0, p0, 0.0, P, position_sd=psd, multistart=not two_step)
            emit(name, c.heading, c.pitch, c.x if c.x is not None else rx, c.y if c.y is not None else ry,
                 applied=True, rms=c.rms_deg)
        except Exception as e:
            emit(name, rp.heading, rp.pitch, rx, ry, applied=False, error=str(e)[:80])
    for name in ('pts3_random', 'pts5_random', 'pts3_far', 'pts3_mix', 'pts5_mix'):
        if name in pairs: solve(name, pairs[name])
        else: emit(name, rp.heading, rp.pitch, rx, ry, applied=False)
    for name, src in (('pts3_far_2step', 'pts3_far'), ('pts3_mix_2step', 'pts3_mix')):
        if src in pairs: solve(name, pairs[src], two_step=True)
        else: emit(name, rp.heading, rp.pitch, rx, ry, applied=False)
    # skyline + one near point
    if 'skyline_wide' in sky and n1:
        h, p = sky['skyline_wide']
        x, y = move_from_point(h, p, rx, ry, tp.z, to_pairs(n1)[0], psd)
        emit('sky_near1', h, p, x, y, applied=True)
    else:
        emit('sky_near1', *(sky.get('skyline_wide') or (rp.heading, rp.pitch)), rx, ry, applied=False)
    f.flush()
    print(i, f'{time.time() - t0:.1f}s', flush=True)
