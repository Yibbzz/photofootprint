"""Position (and heading) from earlier photos, no mesh, on WRIVA A01 across seasons.

Per query (spring 2023; start = phone GPS, heading + N(0, 15 deg)):
1. references: autumn-2022 photos with surveyed poses within 30 m of the GPS position, facing within 60 deg;
2. a reference pair A, B (nearest first) with a baseline of 1.5-20 m and headings within 50 deg: RoMa's dense
   warp A -> B, triangulated with the known poses, gives a 3D point for many pixels of A (a depth map);
3. RoMa query <-> A: query pixels get the 3D point of their A pixel; PnP + RANSAC gives the query's full pose.
Do-no-harm rule candidates are printed at the end. Data: IARPA WRIVA, CC BY 4.0.
Usage: python -m bench.wriva_p2p_pos A01_DIR N OUT.jsonl"""
import datetime, json, math, os, sys, time
import numpy as np
from osgeo import gdal  # noqa: F401  (before torch)
import cv2
import torch
from PIL import Image
from photofootprint.camera.model import rotation
from photofootprint.auto.photos import to_hpr

A, N, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
UNDIST = os.environ.get("UNDIST", "0") == "1"
DSM_DZ = float(os.environ.get('DSM_DZ', '0'))   # vertical shift applied to elevation-model points
DEPTH = os.environ.get("DEPTH", "pair")      # pair: triangulate two references; dsm: ray-cast one into dsm.tif
rng = np.random.default_rng(5)
dev = torch.device('cuda')
from romatch import roma_outdoor
H, W = 480, 640
roma = roma_outdoor(device=dev, coarse_res=420, upsample_res=(H, W), use_custom_corr=False)
CV = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
wrap = lambda x: (x + 180) % 360 - 180
year = lambda g: datetime.datetime.fromtimestamp(g['timestamp'], datetime.timezone.utc).year
G = [g for g in json.load(open(f'{A}/ground_poses.json')) if g.get('timestamp')]
O = np.array([np.mean([g['x'] for g in G]), np.mean([g['y'] for g in G]), np.mean([g['z'] for g in G])])
refs = [g for g in G if year(g) == 2022]
qs = [g for g in G if year(g) == 2023]
qs = [qs[i] for i in np.linspace(0, len(qs) - 1, N).astype(int)]
RP = np.array([[g['x'], g['y']] for g in refs])
_img = {}


def img(g):
    if g['name'] not in _img:
        im = cv2.cvtColor(cv2.imread(f'{A}/ground/images/{g["name"]}'), cv2.COLOR_BGR2RGB)
        if UNDIST:   # Brown model from the reference calibration (Pix4D R1-R3, T1-T2), scaled to this image size
            k = g['intrinsics']; s = im.shape[1] / k['columns']
            Kf = np.array([[k['fx'] * s, 0, k['cx'] * s], [0, k['fy'] * s, k['cy'] * s], [0, 0, 1]])
            im = cv2.undistort(im, Kf, np.array([k['k1'], k['k2'], k['p1'], k['p2'], k['k3']]))
        if len(_img) > 60:
            _img.pop(next(iter(_img)))
        _img[g['name']] = (cv2.resize(im, (W, H), interpolation=cv2.INTER_AREA), W / im.shape[1], H / im.shape[0])
    return _img[g['name']]


def K(g):
    _, sx, sy = img(g); k = g['intrinsics']
    return np.array([[k['fx'] * sx, 0, k['cx'] * sx], [0, k['fy'] * sy, k['cy'] * sy], [0, 0, 1]])


def P(g):
    """3x4 projection (local frame) and camera centre."""
    Rcw = (rotation(g['heading'], g['pitch'], g['roll']) @ CV).T
    C = np.array([g['x'], g['y'], g['z']]) - O
    return K(g) @ np.hstack([Rcw, (-Rcw @ C)[:, None]]), C


def warp(a, b):
    with torch.no_grad():
        w, c = roma.match(Image.fromarray(img(a)[0]), Image.fromarray(img(b)[0]), device=dev)
    return w, c


def depth_map(a, b):
    """3D point (local frame) per A pixel on a 2-px grid, NaN where unknown."""
    w, c = warp(a, b)
    w, c = w.squeeze(0).cpu().numpy(), c.squeeze(0).cpu().numpy()
    w, c = w[:, :W], c[:, :W]
    assert w.shape[:2] == (H, W), w.shape
    ys, xs = np.mgrid[0:H:2, 0:W:2]
    m = c[ys, xs] > 0.6
    ua = np.stack([xs[m], ys[m]], 1).astype(float) + 0.5
    nb = w[ys, xs][m][:, 2:]
    ub = np.stack([(nb[:, 0] + 1) * W / 2, (nb[:, 1] + 1) * H / 2], 1)
    (Pa, Ca), (Pb, Cb) = P(a), P(b)
    ua, ub = ua.astype(np.float64), ub.astype(np.float64)
    X = cv2.triangulatePoints(Pa, Pb, ua.T.copy(), ub.T.copy()); X = (X[:3] / X[3]).T
    ok = np.ones(len(X), bool)
    for Pm, u in ((Pa, ua), (Pb, ub)):
        x = (Pm @ np.hstack([X, np.ones((len(X), 1))]).T).T
        ok &= x[:, 2] > 0
        ok &= np.linalg.norm(x[:, :2] / x[:, 2:] - u, axis=1) < 2.0
    ra, rb = X - Ca, X - Cb
    ang = np.degrees(np.arccos(np.clip((ra * rb).sum(1) / np.linalg.norm(ra, axis=1) / np.linalg.norm(rb, axis=1), -1, 1)))
    ok &= (ang > 1.5) & (np.linalg.norm(ra, axis=1) < 150)
    D = np.full((H // 2, W // 2, 3), np.nan)
    D[(ua[ok, 1] // 2).astype(int), (ua[ok, 0] // 2).astype(int)] = X[ok]
    return D, int(ok.sum())


_dsm = None


def dsm_depth(a):
    """3D point (local frame) per A pixel on a 2-px grid, by casting A's rays into the elevation model."""
    global _dsm
    from photofootprint.camera.model import PinholeCamera, Pose
    from photofootprint.terrain.dem import Dem
    from bench.render import render
    if _dsm is None:
        _dsm = Dem(f'{A}/dsm.tif')
    k = K(a)
    cam = PinholeCamera(W // 2, H // 2, k[0, 0] / 2, k[0, 2] / 2, k[1, 2] / 2)
    win = _dsm.window(a['x'], a['y'], 120.0)
    hit = render(win, cam, Pose(a['x'], a['y'], a['z'] - DSM_DZ, a['heading'], a['pitch'], a['roll']), max_range=120.0).hit
    ok = np.isfinite(hit[..., 0]) & (np.hypot(hit[..., 0] - a['x'], hit[..., 1] - a['y']) > 2.0)
    D = np.full(hit.shape, np.nan)
    D[ok] = hit[ok] - O + [0, 0, DSM_DZ]
    return D, int(ok.sum())


def locate(q, a, D):
    w, c = warp(q, a)
    m, cert = roma.sample(w, c, num=3000)
    kq, ka = roma.to_pixel_coordinates(m, H, W, H, W)
    kq, ka = kq.cpu().numpy(), ka.cpu().numpy()
    X = D[np.clip(ka[:, 1] // 2, 0, H // 2 - 1).astype(int), np.clip(ka[:, 0] // 2, 0, W // 2 - 1).astype(int)]
    ok = np.isfinite(X[:, 0])
    if ok.sum() < 30:
        return None, int(ok.sum())
    ret, rv, tv, inl = cv2.solvePnPRansac(X[ok], kq[ok].astype(float), K(q), None, iterationsCount=2000,
                                          reprojectionError=4.0, confidence=0.999, flags=cv2.SOLVEPNP_EPNP)
    if not ret or inl is None or len(inl) < 12:
        return None, int(ok.sum())
    ii = inl.ravel()
    rv, tv = cv2.solvePnPRefineLM(X[ok][ii], kq[ok][ii].astype(float), K(q), None, rv, tv)
    R = cv2.Rodrigues(rv)[0]
    C = -R.T @ tv.ravel() + O
    h, p, r = to_hpr(R.T @ CV.T)
    return dict(x=C[0], y=C[1], z=C[2], h=h, n3d=int(ok.sum()), n_in=len(ii)), int(ok.sum())


f = open(out, 'w')
for q in qs:
    t0 = time.time()
    h0 = (q['heading'] + rng.normal(0, 15)) % 360
    d = np.hypot(*(RP - [q['gps_x'], q['gps_y']]).T)
    cand = [j for j in np.argsort(d) if d[j] <= 30 and abs(wrap(refs[j]['heading'] - h0)) < 60][:6]
    row = dict(name=q['name'], gps_err=float(math.hypot(q['gps_x'] - q['x'], q['gps_y'] - q['y'])),
               start_h=abs(wrap(h0 - q['heading'])), n_cand=len(cand), tries=[])
    pairs = [(i, j) for i in cand for j in cand if i != j
             and 1.5 <= math.hypot(*(RP[i] - RP[j])) <= 20 and abs(wrap(refs[i]['heading'] - refs[j]['heading'])) < 50]
    if DEPTH == 'dsm':                        # one reference each, depth from the elevation model
        pairs = [(i, None) for i in cand]
    for i, j in pairs[:2]:
        a, b = refs[i], (refs[j] if j is not None else None)
        D, n_pts = depth_map(a, b) if b is not None else dsm_depth(a)
        res, n3d = locate(q, a, D)
        t = dict(gps_dist_a=float(d[i]), baseline=float(math.hypot(*(RP[i] - RP[j]))) if j is not None else 0.0,
                 depth_pts=n_pts, n3d=n3d)
        if res:
            t.update(pos_err=float(math.hypot(res['x'] - q['x'], res['y'] - q['y'])), z_err=float(res['z'] - q['z']),
                     h_err=abs(wrap(res['h'] - q['heading'])), n_in=res['n_in'], share=res['n_in'] / max(res['n3d'], 1),
                     moved_from_gps=float(math.hypot(res['x'] - q['gps_x'], res['y'] - q['gps_y'])), x=res['x'], y=res['y'])
        row['tries'].append(t)
    f.write(json.dumps(row) + '\n'); f.flush()
    best = max([t for t in row['tries'] if 'pos_err' in t], key=lambda t: t['n_in'], default=None)
    print(q['name'], f'{time.time() - t0:.0f}s gps {row["gps_err"]:.1f}',
          f'-> {best["pos_err"]:.1f} m, {best["h_err"]:.2f} deg, {best["n_in"]} in' if best else '-> none', flush=True)
