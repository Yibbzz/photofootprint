"""Photo-to-photo with position: triangulate from two reference photos, then PnP for the query.

References (other validation photos, excluding the query's 5 sequence neighbours): r1 = nearest to the query's
phone position within 3-30 m whose heading is within 60 deg of the (noisy) phone heading; r2 = another such
photo 2-15 m from r1 with heading within 45 deg of r1's. RoMa dense match r1 -> r2 gives, for every r1 pixel, its
r2 position; RoMa q <-> r1 matches pick r1 pixels; each is triangulated with r1/r2 poses, and the query pose is
solved by PnP + RANSAC (OpenCV). Anchor quality: reference poses are perturbed by ANCHOR_DEG (heading; pitch and
roll at half) and ANCHOR_M (horizontal), independently per reference, as for photos corrected earlier.
Usage: python -m bench.egen_p2p2 POSES.json IMGDIR OUT.jsonl N"""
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
LEVELS = [(0.0, 0.0), (0.5, 0.5), (1.0, 1.0), (2.0, 2.0)]       # (anchor deg, anchor m)
rng = np.random.default_rng(3)
dev = torch.device('cuda')
from romatch import roma_outdoor
roma = roma_outdoor(device=dev, coarse_res=420, upsample_res=(640, 480), use_custom_corr=False)
PXMM = 960 / 25.39996800000000121145
K = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])
Kh = K.copy(); Kh[:2] *= 0.5
A = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)   # OpenCV camera vector -> ours
wrap = lambda x: (x + 180) % 360 - 180
_cache = {}


def load(name):
    if name not in _cache:
        im = cv2.cvtColor(cv2.imread(os.path.join(imgdir, name)), cv2.COLOR_BGR2RGB)
        _cache[name] = cv2.resize(cv2.undistort(im, K, DIST), (480, 640), interpolation=cv2.INTER_AREA)
        if len(_cache) > 40: _cache.pop(next(iter(_cache)))
    return _cache[name]


def roma_pts(a, b, num=3000):
    with torch.no_grad():
        warp, cert = roma.match(Image.fromarray(load(a)), Image.fromarray(load(b)), device=dev)
        m, c = roma.sample(warp, cert, num=num)
        ka, kb = roma.to_pixel_coordinates(m, 640, 480, 640, 480)
    return ka.cpu().numpy().astype(np.float64), kb.cpu().numpy().astype(np.float64), warp, cert


rows = [r for r in json.load(open(poses_p)) if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
O = np.array([rows[0]['gt']['x'], rows[0]['gt']['y'], rows[0]['gt']['z']])      # local origin for numerics
G = np.array([[r['gt']['x'], r['gt']['y'], r['gt']['z']] for r in rows]) - O


def anchor(j, deg, m):
    g = rows[j]['gt']
    h, p, rl = g['heading'] + rng.normal(0, deg), g['pitch'] + rng.normal(0, deg / 2), g['roll'] + rng.normal(0, deg / 2)
    C = G[j] + np.array([rng.normal(0, m), rng.normal(0, m), 0.0])
    Rcw = (rotation(h, p, rl) @ A).T                    # world -> OpenCV camera
    return Rcw, C


pick = np.linspace(0, len(rows) - 1, N).astype(int)
f = open(out, 'w')
for qi in pick:
    t0 = time.time(); q = rows[qi]; an, g = q['android'], q['gt']
    ph = np.array([an['x'], an['y']]) - O[:2]; h_ph = (an['heading'] - OFF + rng.normal(0, HEAD_SD)) % 360
    d = np.hypot(*(G[:, :2] - ph).T)
    ok = [j for j in np.argsort(d) if 3 <= d[j] < 30 and abs(j - qi) > 5 and abs(wrap(rows[j]['gt']['heading'] - h_ph)) < 60]
    base = dict(image=q['image'], err_heading_start=abs(wrap(h_ph - g['heading'])),
                err_pos_start=float(math.hypot(an['x'] - g['x'], an['y'] - g['y'])))
    if not ok:
        f.write(json.dumps(dict(base, note='no r1')) + '\n'); continue
    r1 = ok[0]
    r2s = [j for j in ok[1:] if 2 <= np.hypot(*(G[j, :2] - G[r1, :2])) <= 15
           and abs(wrap(rows[j]['gt']['heading'] - rows[r1]['gt']['heading'])) < 45]
    if not r2s:
        f.write(json.dumps(dict(base, note='no r2')) + '\n'); continue
    r2 = r2s[0]
    kq, k1, _, _ = roma_pts(q['image'], rows[r1]['image'])          # query pixels <-> r1 pixels
    _, _, warp12, cert12 = roma_pts(rows[r1]['image'], rows[r2]['image'], num=10)
    # r1 pixel -> r2 pixel from the dense warp (warp is (H, 2W, 4) for the symmetric model: take the left half)
    W12 = warp12.squeeze().cpu().numpy(); C12 = cert12.squeeze().cpu().numpy()
    if W12.shape[1] == 960: W12, C12 = W12[:, :480], C12[:, :480]
    assert W12.shape[:2] == (640, 480), (warp12.shape, cert12.shape)
    vi = np.clip(k1[:, 1].astype(int), 0, 639); ui = np.clip(k1[:, 0].astype(int), 0, 479)
    w = W12[vi, ui]; cert = C12[vi, ui]
    k2 = np.stack([(w[:, 2] + 1) * 480 / 2, (w[:, 3] + 1) * 640 / 2], 1).astype(np.float64)
    keep = cert > 0.3
    for deg, m in LEVELS:
        row = dict(base, anchor_deg=deg, anchor_m=m, r_dist=float(d[r1]), baseline=float(np.hypot(*(G[r2, :2] - G[r1, :2]))))
        R1, C1 = anchor(r1, deg, m); R2, C2 = anchor(r2, deg, m)
        P1 = Kh @ np.hstack([R1, (-R1 @ C1)[:, None]]); P2 = Kh @ np.hstack([R2, (-R2 @ C2)[:, None]])
        X = cv2.triangulatePoints(P1, P2, k1[keep].T, k2[keep].T); X = (X[:3] / X[3]).T
        z1 = (X - C1) @ R1[2]; z2 = (X - C2) @ R2[2]
        good = (z1 > 1) & (z2 > 1) & (z1 < 200)
        Xg, qg = X[good], kq[keep][good]
        row['n_3d'] = int(len(Xg))
        if len(Xg) >= 12:
            okp, rvec, tvec, inl = cv2.solvePnPRansac(Xg, qg, Kh, None, reprojectionError=3.0, iterationsCount=2000,
                                                      flags=cv2.SOLVEPNP_SQPNP)
            if okp and inl is not None and len(inl) >= 12:
                Rcw = cv2.Rodrigues(rvec)[0]; Cq = -Rcw.T @ tvec.ravel()
                h, p, rl = to_hpr(Rcw.T @ A.T)
                gq = G[qi]
                row.update(n_inl=int(len(inl)), err_heading=abs(wrap(h - g['heading'])),
                           err_pos=float(np.hypot(*(Cq[:2] - gq[:2]))), err_z=float(Cq[2] - gq[2]))
        f.write(json.dumps(row) + '\n')
    f.flush(); print(qi, f'{time.time() - t0:.1f}s', flush=True)
