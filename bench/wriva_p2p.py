"""Photo-to-photo heading on WRIVA A01 across seasons: queries from spring 2023, references from autumn 2022 with
their surveyed poses (stand-ins for earlier photos already located). No mesh.
Per query: start from its phone GPS and heading = surveyed + N(0, HEAD_SD); candidates = 2022 photos 3-30 m from the
GPS position and within 60 deg of the start heading, nearest first; RoMa matches, essential matrix, relative rotation
-> query heading; the best of up to 3 references by inlier count. Data: IARPA WRIVA, CC BY 4.0.
Usage: python -m bench.wriva_p2p A01_DIR N OUT.jsonl"""
import datetime, json, math, os, sys, time
import numpy as np
from osgeo import gdal  # noqa: F401  (before torch)
import cv2
import torch
from PIL import Image
from photofootprint.camera.model import rotation
from bench.egen_prep import to_hpr

A, N, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
HEAD_SD = float(os.environ.get('HEAD_SD', '15'))
MAX_REFS = 3
rng = np.random.default_rng(5)
dev = torch.device('cuda')
from romatch import roma_outdoor
roma = roma_outdoor(device=dev, coarse_res=420, upsample_res=(480, 640), use_custom_corr=False)
CV = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)   # OpenCV camera vector -> ours (x right, y fwd, z up)
wrap = lambda x: (x + 180) % 360 - 180
year = lambda g: datetime.datetime.fromtimestamp(g['timestamp'], datetime.timezone.utc).year
G = [g for g in json.load(open(f'{A}/ground_poses.json')) if g.get('timestamp')]
refs = [g for g in G if year(g) == 2022]
queries = [g for g in G if year(g) == 2023]
queries = [queries[i] for i in np.linspace(0, len(queries) - 1, N).astype(int)]
RP = np.array([[g['x'], g['y']] for g in refs])
W = 640
_cache = {}


def load(g):
    if g['name'] not in _cache:
        im = cv2.cvtColor(cv2.imread(f'{A}/ground/images/{g["name"]}'), cv2.COLOR_BGR2RGB)
        s = W / im.shape[1]
        _cache[g['name']] = (cv2.resize(im, (W, round(im.shape[0] * s)), interpolation=cv2.INTER_AREA), s)
        if len(_cache) > 80:
            _cache.pop(next(iter(_cache)))
    return _cache[g['name']]


def K(g, s):
    k = g['intrinsics']
    return np.array([[k['fx'] * s, 0, k['cx'] * s], [0, k['fy'] * s, k['cy'] * s], [0, 0, 1]])


def relative(q, r):
    """R with X_ref = R X_query (OpenCV camera frames), inliers, matches; or None."""
    (a, sa), (b, sb) = load(q), load(r)
    with torch.no_grad():
        warp, cert = roma.match(Image.fromarray(a), Image.fromarray(b), device=dev)
        m, _ = roma.sample(warp, cert, num=2000)
        ka, kb = roma.to_pixel_coordinates(m, a.shape[0], a.shape[1], b.shape[0], b.shape[1])
    ka, kb = ka.cpu().numpy().astype(np.float64), kb.cpu().numpy().astype(np.float64)
    Ka, Kb = K(q, sa), K(r, sb)
    na = cv2.undistortPoints(ka.reshape(-1, 1, 2), Ka, None).reshape(-1, 2)    # normalised coordinates
    nb = cv2.undistortPoints(kb.reshape(-1, 1, 2), Kb, None).reshape(-1, 2)
    E, mask = cv2.findEssentialMat(na, nb, np.eye(3), method=cv2.USAC_MAGSAC, prob=0.999, threshold=1.0 / Ka[0, 0])
    if E is None or E.shape != (3, 3):
        return None
    n, R, t, _ = cv2.recoverPose(E, na, nb, np.eye(3), mask=mask)
    return R, int(n), len(ka)


f = open(out, 'w')
for q in queries:
    t0 = time.time()
    h0 = (q['heading'] + rng.normal(0, HEAD_SD)) % 360
    d = np.hypot(*(RP - [q['gps_x'], q['gps_y']]).T)
    cand = [j for j in np.argsort(d) if 3 <= d[j] <= 30 and abs(wrap(refs[j]['heading'] - h0)) < 60][:MAX_REFS]
    row = dict(name=q['name'], n_cand=len(cand), start_h=abs(wrap(h0 - q['heading'])))
    best = None
    for j in cand:
        r = refs[j]
        rp = relative(q, r)
        if rp is None:
            continue
        R, n_in, n_all = rp
        Rr = rotation(r['heading'], r['pitch'], r['roll']) @ CV                 # reference OpenCV cam -> world
        h, p, rl = to_hpr(Rr @ R @ CV.T)
        cand_row = dict(gps_dist=float(d[j]), err=abs(wrap(h - q['heading'])), h=h, n_in=n_in, share=n_in / max(n_all, 1), ref_dist=float(math.hypot(r['x'] - q['x'], r['y'] - q['y'])),
                        ref_turn=abs(wrap(r['heading'] - q['heading'])))
        row.setdefault('refs', []).append(cand_row)
        if best is None or n_in > best['n_in']:
            best = cand_row
    if best:
        row.update(err_h=abs(wrap(best['h'] - q['heading'])), n_inliers=best['n_in'], share=best['share'],
                   ref_dist=best['ref_dist'], ref_turn=best['ref_turn'])
    f.write(json.dumps(row) + '\n'); f.flush()
    print(q['name'], f"{time.time() - t0:.1f}s", row.get('n_inliers'), round(row['start_h'], 1), round(row.get('err_h', -1), 2), flush=True)
f.close()
R = [json.loads(l) for l in open(out)]
ok = [r for r in R if 'err_h' in r]
print(f'queries {len(R)}, with a reference {sum(r["n_cand"] > 0 for r in R)}, answered {len(ok)}')
print('start heading median', round(float(np.median([r['start_h'] for r in R])), 1))
if ok:
    e = np.array([r['err_h'] for r in ok])
    print(f'answered: heading median {np.median(e):.2f} p90 {np.percentile(e, 90):.2f} | within 2 deg {np.mean(e < 2):.0%} | within 5 deg {np.mean(e < 5):.0%}')
    for th in (50, 100, 200):
        g = [r for r in ok if r['n_inliers'] >= th]
        if g:
            ee = np.array([r['err_h'] for r in g])
            print(f'  inliers >= {th}: {len(g)} kept | median {np.median(ee):.2f} | within 2 deg {np.mean(ee < 2):.0%} | wrong (>5 deg) {int(np.sum(ee > 5))}')
