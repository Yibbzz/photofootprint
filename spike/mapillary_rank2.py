"""Ranking test, review version (Paper G review of 2026-12-09, M3/M4/M8). The original mapillary_rank.py is kept
unchanged so draft 2's numbers stay reproducible.

Changes from mapillary_rank.py:
- Truth uses the SfM position, heading, PITCH and ROLL (computed_rotation); camera height 1.6 m above the
  bare-earth DTM when given (DTM env), not the lowest DSM cell within 2 m.
- Photos as in g2common.load_photos: SfM moved the position (> 1 cm), heading not copied; optional
  PHONES_ONLY (phone makes, course-derived sequences dropped) and CAP per contributor (CREATORS).
- Scenarios: raw (uploaded position and heading, pitch and roll 0); heading_fixed (uploaded position, SfM
  heading, pitch/roll 0); gps_fixed (SfM position, uploaded heading, pitch/roll 0); sfm_level (SfM position
  and heading, pitch/roll 0: the cost of not knowing pitch and roll); solved_1pt/3pt/5pt (the plugin's
  current solver, its solved pitch and roll kept; 5 m GPS prior; photos for which no control points are
  found keep the raw pose and are counted).
- Metrics: hit3 (right photo in top 3), any3 (a top-3 photo shows the spot), prec3, seq3 (a top-3 photo is
  from the right photo's sequence within 10 m of it), and per-spot records (right photo's heading and
  position error, candidates, per-scenario hit/any) for paired tests and stratification.
Usage: python mapillary_rank2.py images.jsonl dsm.tif OUT.json [N_SPOTS] [MAX_RANGE]
"""
import json, math, os, sys, time

import numpy as np
from osgeo import gdal, osr

sys.path.insert(0, __file__.rsplit('/spike/', 1)[0])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from photofootprint.camera.attrs import CameraSetup                     # noqa: E402
from photofootprint.camera.correct import solve                         # noqa: E402
from photofootprint.camera.model import PinholeCamera, Pose, pixel_to_ray   # noqa: E402
from photofootprint.lookup.rank import PhotoAt, camera_centre, find_photos   # noqa: E402
from photofootprint.terrain.dem import Dem                              # noqa: E402
from photofootprint.terrain.raycast import first_hit                    # noqa: E402
import g2common                                                          # noqa: E402

gdal.UseExceptions(); osr.UseExceptions()
images, dsm_path, out_path = sys.argv[1:4]
N_SPOTS = int(sys.argv[4]) if len(sys.argv) > 4 else 400
MAX_RANGE = float(sys.argv[5]) if len(sys.argv) > 5 else 80.0
rng = np.random.default_rng(int(os.environ.get('SEED', 20261209)))
dem = Dem(dsm_path)
dtm = Dem(os.environ['DTM']) if os.environ.get('DTM') else None
gt = dem.gt; W, H = dem.ds.RasterXSize, dem.ds.RasterYSize
x0, x1 = gt[0] + 150, gt[0] + W * gt[1] - 150
y1, y0 = gt[3] - 150, gt[3] + H * gt[5] + 150
photos, conv, info = g2common.load_photos(images, (x0, x1, y0, y1), PinholeCamera)
print(json.dumps(info), flush=True)
P_true = np.array([p['true'] for p in photos]); P_raw = np.array([p['raw'] for p in photos])
solved = {}
fallback = {}


def solved_pose(i, npts, psd=5.0):
    key = (i, npts)
    if key in solved:
        return solved[key]
    p = photos[i]; cam = p['cam']; out = None
    try:
        win = dem.window(*p['true'], 310)
        ct_ = camera_centre(win, *p['true'], 1.6, dtm)
        cr_ = camera_centre(win, *p['raw'], 1.6, dtm)
        if ct_ is not None and cr_ is not None:
            prng = np.random.default_rng(int(p['id']) % 2**32)
            pose = Pose(*ct_, p['h_true'], p['p_true'], p['r_true'])
            pairs = []
            for _ in range(60):
                u, v = prng.uniform(0.1, 0.9) * cam.width, prng.uniform(0.4, 0.95) * cam.height
                hit = first_hit(win, ct_, pixel_to_ray(cam, pose, u, v), 300.0)
                if hit is None or hit[1] < 5:
                    continue
                q = hit[0] + np.array([*prng.normal(0, 0.3, 2), 0.0])
                pairs.append((u + prng.normal(0, 3), v + prng.normal(0, 3), *q))
                if len(pairs) == npts:
                    break
            if len(pairs) == npts:
                c = solve(cam, cr_, p['h_raw'], 0.0, 0.0, pairs, position_sd=psd if npts >= 2 else None)
                out = (c.x if c.x is not None else cr_[0], c.y if c.y is not None else cr_[1],
                       c.heading, c.pitch or 0.0, c.roll or 0.0)
    except ValueError:
        out = None
    solved[key] = out
    return out


SOLVED = {'solved_1pt': 1, 'solved_3pt': 3, 'solved_5pt': 5}


def setup(i, kind):
    p = photos[i]
    if kind.startswith('solved'):
        sp = solved_pose(i, SOLVED[kind])
        if sp is None:
            return PhotoAt(i, CameraSetup(p['cam'], p['h_raw'], 0.0, 0.0, 1.6, False), *p['raw'])
        return PhotoAt(i, CameraSetup(p['cam'], sp[2], sp[3], sp[4], 1.6, False), sp[0], sp[1])
    pos, hd, pt, rl = {
        'truth': (p['true'], p['h_true'], p['p_true'], p['r_true']),
        'raw': (p['raw'], p['h_raw'], 0.0, 0.0),
        'heading_fixed': (p['raw'], p['h_true'], 0.0, 0.0),
        'gps_fixed': (p['true'], p['h_raw'], 0.0, 0.0),
        'sfm_level': (p['true'], p['h_true'], 0.0, 0.0),
    }[kind]
    return PhotoAt(i, CameraSetup(p['cam'], hd, pt, rl, 1.6, False), pos[0], pos[1])


KINDS = ['raw', 'heading_fixed', 'gps_fixed', 'sfm_level'] + list(SOLVED)
res = {k: dict(hit3=0, any3=0, prec3=0.0, seq3=0) for k in KINDS}
per_spot = []
spots = tries = 0; t0 = time.time()
while spots < N_SPOTS and tries < 50 * N_SPOTS:
    tries += 1
    i = rng.integers(len(photos))
    ang = rng.uniform(0, 2 * math.pi); r = MAX_RANGE * math.sqrt(rng.uniform(0.02, 1))
    sx, sy = P_true[i][0] + r * math.sin(ang), P_true[i][1] + r * math.cos(ang)
    if not (x0 < sx < x1 and y0 < sy < y1):
        continue
    near = np.nonzero((np.hypot(*(P_true - (sx, sy)).T) <= MAX_RANGE + 20) |
                      (np.hypot(*(P_raw - (sx, sy)).T) <= MAX_RANGE + 20))[0]
    try:
        win = dem.window(sx, sy, MAX_RANGE + 40)
    except ValueError:
        continue
    truth = find_photos(win, sx, sy, [setup(j, 'truth') for j in near], MAX_RANGE, dtm)
    if not truth:
        continue
    spots += 1
    right = truth[0].key; shows = {m.key for m in truth}; rp = photos[right]
    rec = dict(spot=[round(sx, 1), round(sy, 1)], candidates=int(len(near)), showing=len(shows),
               right_head_err=round(rp['head_err'], 2),
               right_pos_err=round(math.hypot(rp['raw'][0] - rp['true'][0], rp['raw'][1] - rp['true'][1]), 2))
    for k in KINDS:
        found = find_photos(win, sx, sy, [setup(j, k) for j in near], MAX_RANGE, dtm)
        top = [m.key for m in found[:3]]
        hit = right in top; anyk = any(t in shows for t in top)
        seq = any(photos[t]['seq'] == rp['seq'] and math.dist(photos[t]['true'], rp['true']) <= 10 for t in top)
        res[k]['hit3'] += hit; res[k]['any3'] += anyk; res[k]['seq3'] += seq
        res[k]['prec3'] += (sum(t in shows for t in top) / len(top)) if top else 0.0
        rec[k] = [int(hit), int(anyk), int(seq), len(found)]
    per_spot.append(rec)
    if spots % 50 == 0:
        print(spots, 'spots,', round(time.time() - t0), 's', flush=True)

used = {k[0] for k in solved}
summary = dict(info=info, spots=spots, max_range_m=MAX_RANGE, dtm=bool(dtm), seed=int(os.environ.get('SEED', 20261209)),
               scenarios={k: {m: round(100 * v / spots, 1) for m, v in r.items()} for k, r in res.items()},
               candidates_mean=round(float(np.mean([p['candidates'] for p in per_spot])), 1),
               showing_mean=round(float(np.mean([p['showing'] for p in per_spot])), 1),
               solves={k: dict(attempted=sum(1 for (i, n) in solved if n == v),
                               with_points=sum(1 for (i, n), s in solved.items() if n == v and s is not None))
                       for k, v in SOLVED.items()})
ids = [i for i in used if all(solved.get((i, v)) is not None for v in SOLVED.values())]


def err(i, x, y, h):
    p = photos[i]
    return math.hypot(x - p['true'][0], y - p['true'][1]), abs((h - p['h_true'] + 180) % 360 - 180)


pe = {'raw': np.array([err(i, *photos[i]['raw'], photos[i]['h_raw']) for i in ids])}
for k, v in SOLVED.items():
    pe[k] = np.array([err(i, *solved[(i, v)][:3]) for i in ids])
summary['pose_error_solved_photos'] = {'photos': len(ids), **{
    k: {'pos_median_m': round(float(np.median(a[:, 0])), 2), 'pos_p68_m': round(float(np.percentile(a[:, 0], 68)), 2),
        'head_median_deg': round(float(np.median(a[:, 1])), 2), 'head_p68_deg': round(float(np.percentile(a[:, 1], 68)), 2)}
    for k, a in pe.items() if len(a)}}
summary['per_spot'] = per_spot
json.dump(summary, open(out_path, 'w'), indent=1)
print(json.dumps({k: v for k, v in summary.items() if k != 'per_spot'}, indent=1))
