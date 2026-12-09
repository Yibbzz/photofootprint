"""Calibration test, review version (Paper G review of 2026-12-09, M5). mapillary_calibration.py is kept unchanged.

Changes: the truth (does the photo show the spot) uses the SfM position, heading, PITCH and ROLL, with camera
height from the bare-earth DTM when given; photos from g2common.load_photos (SfM moved the position, heading
not copied; PHONES_ONLY and CAP as there). The sampled models start from the uploaded position and heading
with pitch and roll 0 (phones do not record them), so pitch_sd is now testable. Output adds the expected
calibration error over all pairs and over pairs with non-zero probability, and the number of photos and
sequences, so that spatial or photo overlap with other runs can be checked.
Usage: python mapillary_calibration2.py images.jsonl dsm.tif OUT.json [N_SPOTS] [SAMPLES]
Env: CAL_MODELS (JSON {name: [heading_sd, position_sd, pitch_sd, p_gross]}), CAL_SEED, DTM, plus g2common's.
"""
import json, math, os, sys, time

import numpy as np
from osgeo import gdal, osr

sys.path.insert(0, __file__.rsplit('/spike/', 1)[0])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from photofootprint.camera.attrs import CameraSetup                     # noqa: E402
from photofootprint.camera.model import PinholeCamera                   # noqa: E402
from photofootprint.footprint.probable import PoseUncertainty           # noqa: E402
from photofootprint.lookup.rank import PhotoAt, find_photos             # noqa: E402
from photofootprint.terrain.dem import Dem                              # noqa: E402
import g2common                                                          # noqa: E402

gdal.UseExceptions(); osr.UseExceptions()
images, dsm_path, out_path = sys.argv[1:4]
N_SPOTS = int(sys.argv[4]) if len(sys.argv) > 4 else 300
SAMPLES = int(sys.argv[5]) if len(sys.argv) > 5 else 30
MAX_RANGE = 80.0
MODELS = {k: PoseUncertainty(*v) for k, v in json.loads(os.environ['CAL_MODELS']).items()}
rng = np.random.default_rng(int(os.environ.get('CAL_SEED', 3)))
dem = Dem(dsm_path)
dtm = Dem(os.environ['DTM']) if os.environ.get('DTM') else None
gt = dem.gt; W, H = dem.ds.RasterXSize, dem.ds.RasterYSize
x0, x1 = gt[0] + 150, gt[0] + W * gt[1] - 150
y1, y0 = gt[3] - 150, gt[3] + H * gt[5] + 150
photos, conv, info = g2common.load_photos(images, (x0, x1, y0, y1), PinholeCamera, min_move_m=0.3)
print(json.dumps(info), flush=True)
P_raw = np.array([p['raw'] for p in photos]); P_true = np.array([p['true'] for p in photos])


def at(i, kind, u=None):
    p = photos[i]
    if kind == 'true':
        return PhotoAt(i, CameraSetup(p['cam'], p['h_true'], p['p_true'], p['r_true'], 1.6, False), *p['true'], None, p['id'])
    return PhotoAt(i, CameraSetup(p['cam'], p['h_raw'], 0.0, 0.0, 1.6, False), *p['raw'], u, p['id'])


pairs = {k: [] for k in MODELS}
rank = {k: [0, 0] for k in ['recorded'] + list(MODELS)}
spot_xy = []
spots = tries = 0; t0 = time.time()
while spots < N_SPOTS and tries < 50 * N_SPOTS:
    tries += 1
    i = rng.integers(len(photos))
    ang = rng.uniform(0, 2 * math.pi); r = MAX_RANGE * math.sqrt(rng.uniform(0.02, 1))
    sx, sy = P_true[i][0] + r * math.sin(ang), P_true[i][1] + r * math.cos(ang)
    if not (x0 < sx < x1 and y0 < sy < y1):
        continue
    reach = MAX_RANGE + 30
    near = np.nonzero((np.hypot(*(P_true - (sx, sy)).T) <= reach) | (np.hypot(*(P_raw - (sx, sy)).T) <= reach))[0]
    try:
        win = dem.window(sx, sy, reach + 10)
    except ValueError:
        continue
    truth = find_photos(win, sx, sy, [at(j, 'true') for j in near], MAX_RANGE, dtm)
    shows = {m.key for m in truth}
    if not shows:
        continue
    spots += 1; spot_xy.append([round(sx, 1), round(sy, 1)])
    right = truth[0].key
    rec = [m.key for m in find_photos(win, sx, sy, [at(j, 'raw') for j in near], MAX_RANGE, dtm)[:3]]
    rank['recorded'][0] += right in rec; rank['recorded'][1] += 1
    for name, u in MODELS.items():
        found = find_photos(win, sx, sy, [at(j, 'raw', u) for j in near], MAX_RANGE, dtm, samples=SAMPLES)
        prob = {m.key: m.probability for m in found}
        for j in near:
            pairs[name].append((prob.get(j, 0.0), j in shows))
        rank[name][0] += right in [m.key for m in found[:3]]; rank[name][1] += 1
    if spots % 25 == 0:
        print(spots, 'spots', round(time.time() - t0), 's', flush=True)

out = dict(info=info, spots=spots, samples=SAMPLES, max_range_m=MAX_RANGE, seed=int(os.environ.get('CAL_SEED', 3)),
           dtm=bool(dtm), spot_xy=spot_xy,
           right_photo_top3_pct={k: round(100 * a / max(b, 1), 1) for k, (a, b) in rank.items()}, models={})
edges = [0.0, 1e-9, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0 + 1e-9]
for name, pr in pairs.items():
    p = np.array([a for a, _ in pr]); y = np.array([b for _, b in pr], float)
    bins = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p < hi)
        if m.sum():
            ob = float(y[m].mean()); n = int(m.sum())
            bins.append(dict(p_from=round(lo, 2), p_to=round(min(hi, 1.0), 2), n=n, mean_p=round(float(p[m].mean()), 3),
                             observed=round(ob, 3), observed_se=round(math.sqrt(max(ob * (1 - ob), 1e-12) / n), 3)))
    nz = p > 0
    ece_all = sum(b['n'] * abs(b['mean_p'] - b['observed']) for b in bins) / len(p)
    nzb = [b for b in bins if b['p_to'] > 0]
    ece_nz = sum(b['n'] * abs(b['mean_p'] - b['observed']) for b in nzb) / max(sum(b['n'] for b in nzb), 1)
    clim = float(y.mean())
    out['models'][name] = dict(params=list(json.loads(os.environ['CAL_MODELS'])[name]), pairs=len(pr),
                               pairs_nonzero=int(nz.sum()), base_rate=round(clim, 4),
                               brier=round(float(np.mean((p - y) ** 2)), 5),
                               brier_climatology=round(float(np.mean((clim - y) ** 2)), 5),
                               brier_skill=round(1 - float(np.mean((p - y) ** 2)) / float(np.mean((clim - y) ** 2)), 4),
                               ece_all=round(ece_all, 4), ece_nonzero=round(ece_nz, 4), reliability=bins)
json.dump(out, open(out_path, 'w'), indent=1)
print(json.dumps({k: v for k, v in out.items() if k not in ('spot_xy',)}, indent=1)[:4000])
