"""Photo-to-photo correction on egenioussBench real photos: no mesh, only other photos with known poses.

References = other validation photos with their ground-truth pose (stand-ins for photos corrected earlier, e.g.
by hand or from a mesh). For each query (start: phone position, heading with extra compass noise):
- pick reference photos by the query's *phone* position: in distance bins 3-10, 10-25, 25-50 m, excluding the
  query's 5 neighbours in the sequence, preferring references whose heading is within 60 deg of the phone heading;
- RoMa matches query <-> reference; essential matrix (RANSAC) -> relative rotation -> query heading/pitch/roll;
- position: the two best references in the bin each give a ray (reference centre + direction to the query);
  the query position is the closest point to both rays (horizontal), if they are not near-parallel.
Usage: python -m bench.egen_p2p POSES.json IMGDIR OUT.jsonl N"""
import json, math, os, sys, time
import numpy as np
from osgeo import gdal  # noqa: F401
import cv2
import torch
from PIL import Image
from photofootprint.camera.model import rotation
from bench.egen_prep import to_hpr

poses_p, imgdir, out, N = sys.argv[1:5]; N = int(N)
HEAD_SD = float(os.environ.get('HEAD_SD', '15'))
rng = np.random.default_rng(2)
dev = torch.device('cuda')
from romatch import roma_outdoor
roma = roma_outdoor(device=dev, coarse_res=420, upsample_res=(640, 480), use_custom_corr=False)
PXMM = 960 / 25.39996800000000121145
K = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])
Kh = K.copy(); Kh[:2] *= 0.5
A = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)   # OpenCV camera vector -> ours (x right, y fwd, z up)
wrap = lambda x: (x + 180) % 360 - 180
_cache = {}


def load(name):
    if name not in _cache:
        im = cv2.cvtColor(cv2.imread(os.path.join(imgdir, name)), cv2.COLOR_BGR2RGB)
        _cache[name] = cv2.resize(cv2.undistort(im, K, DIST), (480, 640), interpolation=cv2.INTER_AREA)
        if len(_cache) > 60: _cache.pop(next(iter(_cache)))
    return _cache[name]


def relative(q, r):
    """R, t, inliers with X_ref = R X_query + t (OpenCV camera frames), or None."""
    with torch.no_grad():
        warp, cert = roma.match(Image.fromarray(load(q)), Image.fromarray(load(r)), device=dev)
        m, c = roma.sample(warp, cert, num=2000)
        ka, kb = roma.to_pixel_coordinates(m, 640, 480, 640, 480)
    ka, kb = ka.cpu().numpy().astype(np.float64), kb.cpu().numpy().astype(np.float64)
    E, mask = cv2.findEssentialMat(ka, kb, Kh, method=cv2.USAC_MAGSAC, prob=0.999, threshold=1.0)
    if E is None or E.shape != (3, 3): return None
    n, R, t, mask2 = cv2.recoverPose(E, ka, kb, Kh, mask=mask)
    return R, t.ravel(), int(n), len(ka)


rows = json.load(open(poses_p))
rows = [r for r in rows if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
G = np.array([[r['gt']['x'], r['gt']['y'], r['gt']['z']] for r in rows])
Rw = [rotation(r['gt']['heading'], r['gt']['pitch'], r['gt']['roll']) @ A for r in rows]   # OpenCV cam -> world
pick = np.linspace(0, len(rows) - 1, N).astype(int)
f = open(out, 'w')
for qi in pick:
    t0 = time.time(); q = rows[qi]; an, g = q['android'], q['gt']
    ph = np.array([an['x'], an['y']]); h_ph = (an['heading'] - OFF + rng.normal(0, HEAD_SD)) % 360
    d = np.hypot(*(G[:, :2] - ph).T)
    for lo, hi in ((3, 10), (10, 25), (25, 50)):
        cand = [j for j in np.argsort(d) if lo <= d[j] < hi and abs(j - qi) > 5
                and abs(wrap(rows[j]['gt']['heading'] - h_ph)) < 60]
        row = dict(image=q['image'], bin=f'{lo}-{hi}', n_cand=len(cand), err_heading_start=abs(wrap(h_ph - g['heading'])),
                   err_pos_start=float(math.hypot(an['x'] - g['x'], an['y'] - g['y'])))
        res = []
        if cand:   # second reference: seen from a different direction (bearing from the phone position 30-150 deg apart)
            bear = lambda j: math.degrees(math.atan2(*(G[j, :2] - ph)))
            second = [j for j in cand[1:] if 30 <= abs(wrap(bear(j) - bear(cand[0]))) <= 150][:1]
            cand = [cand[0]] + second
        for j in cand[:2]:
            rp = relative(q['image'], rows[j]['image'])
            if rp is None: continue
            R, t, n_in, n_all = rp
            Rq = Rw[j] @ R @ A.T                                  # ours cam -> world, for the query
            h, p, rl = to_hpr(Rq)
            res.append(dict(j=int(j), h=h, p=p, n_in=n_in, share=n_in / max(n_all, 1),
                            c=G[j], dirw=Rw[j] @ t / np.linalg.norm(t)))
        if res:
            b = max(res, key=lambda x: x['n_in'])
            row.update(err_heading=abs(wrap(b['h'] - g['heading'])), n_inliers=b['n_in'], share=b['share'],
                       ref_dist_true=float(np.hypot(*(G[b['j'], :2] - G[qi, :2]))))
        if len(res) == 2:
            (c1, d1), (c2, d2) = (res[0]['c'], res[0]['dirw']), (res[1]['c'], res[1]['dirw'])
            # closest point between rays c1 + s d1 and c2 + u d2
            M = np.array([[d1 @ d1, -d1 @ d2], [d1 @ d2, -d2 @ d2]]); bvec = np.array([(c2 - c1) @ d1, (c2 - c1) @ d2])
            ang = math.degrees(math.acos(min(1, abs(d1 @ d2))))
            row['ray_angle'] = ang
            if ang > 10 and abs(np.linalg.det(M)) > 1e-9:
                s, u = np.linalg.solve(M, bvec)
                if s > 0 and u > 0:
                    X = 0.5 * (c1 + s * d1 + c2 + u * d2)
                    row.update(err_pos=float(math.hypot(X[0] - g['x'], X[1] - g['y'])), ray_angle=ang)
        f.write(json.dumps(row) + '\n')
    f.flush(); print(qi, f'{time.time() - t0:.1f}s', flush=True)
