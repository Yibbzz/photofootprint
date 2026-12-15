"""Pose from the ground seen in the photo vs an orthophoto (review idea 7): egenioussBench.

1. From the rough pose (Android GPS, compass + noise, Android pitch/roll, height = ground + 1.5 m), warp the
   photo's ground (flat-ground assumption; cells where the elevation model stands > 0.5 m above the ground are
   masked) to a north-up top-down image: 40 x 40 m at 0.1 m, centred 16 m ahead.
2. RoMa matches it to the orthophoto crop of the same area (egenioussBench: pf/ortho.tif, rendered top-down from
   the city mesh at 0.25 m by bench/egen_ortho.py, a stand-in for a real aerial orthophoto).
3. Each match pairs a photo pixel (the top-down cell projected back with the rough pose) with a world point (the
   orthophoto cell at ground height). PnP + RANSAC -> full pose.
Usage: python -m bench.egen_bev POSES.json IMGDIR N"""
import json, math, os, sys, time
import numpy as np
from osgeo import gdal
import cv2
import torch
from PIL import Image
from photofootprint.camera.model import PinholeCamera, Pose, point_to_pixel
from photofootprint.terrain.dem import Dem
from photofootprint.terrain.raycast import sample
from photofootprint.auto.photos import to_hpr

poses_p, imgdir, N = sys.argv[1], sys.argv[2], int(sys.argv[3])
HEAD_SD = float(os.environ.get('HEAD_SD', '15'))
rng = np.random.default_rng(3)
wrap = lambda x: (x + 180) % 360 - 180
CV = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
PXMM = 960 / 25.39996800000000121145
K = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])
CAM = PinholeCamera(960, 1280, K[0, 0], K[0, 2], K[1, 2])
E = os.path.expanduser('~/pf-data/egenious/pf')
D = Dem(f'{E}/dsm.tif')
O = gdal.Open(f'{E}/ortho.tif'); OGT = O.GetGeoTransform()
ORTHO = np.ascontiguousarray(np.dstack([O.GetRasterBand(b).ReadAsArray() for b in (1, 2, 3)]))
SIZE = 400
RES = float(os.environ.get('BEV_RES', '0.1'))
AHEAD = float(os.environ.get('BEV_AHEAD', '16'))
dev = torch.device('cuda')
from romatch import roma_outdoor
roma = roma_outdoor(device=dev, coarse_res=420, upsample_res=(SIZE, SIZE), use_custom_corr=False)


def grid(cx, cy):
    """World x, y of a north-up SIZE x SIZE grid centred at (cx, cy)."""
    j, i = np.meshgrid(np.arange(SIZE) + 0.5, np.arange(SIZE) + 0.5)
    return cx + (j - SIZE / 2) * RES, cy - (i - SIZE / 2) * RES


def topdown(img, pose, zg, X, Y):
    """Cast photo rays (every 2nd pixel) into the elevation model; rays that land on open ground (within 0.4 m of
    the ground height) are splatted into the grid, so ground hidden behind buildings is never filled with walls."""
    from photofootprint.camera.model import pixel_to_ray
    from photofootprint.terrain.raycast import hit_map
    win = D.window(pose.x, pose.y, 60)
    vv, uu = np.mgrid[640:1280:2, 0:960:2]            # lower half of the portrait photo: where ground is
    u, v = uu.ravel() + 0.5, vv.ravel() + 0.5
    hit = hit_map(win, pose.centre, pixel_to_ray(CAM, pose, u, v), 45.0)
    good = np.isfinite(hit[:, 0]) & (np.abs(hit[:, 2] - zg) < 0.4)
    j = ((hit[good, 0] - X[0, 0]) / RES + 0.5).astype(int)
    i = ((Y[0, 0] - hit[good, 1]) / RES + 0.5).astype(int)
    inside = (i >= 0) & (i < SIZE) & (j >= 0) & (j < SIZE)
    i, j, us, vs = i[inside], j[inside], u[good][inside], v[good][inside]
    out = np.zeros((SIZE, SIZE, 3), np.uint8)
    out[i, j] = img[vs.astype(int), us.astype(int)]
    ok = np.zeros((SIZE, SIZE), bool); ok[i, j] = True
    # close the small holes between splatted rays
    k = np.ones((3, 3), np.uint8)
    filled = cv2.dilate(out, k)
    ok2 = cv2.dilate(ok.astype(np.uint8), k).astype(bool)
    out[~ok & ok2] = filled[~ok & ok2]
    return out, ok2


def ortho_crop(X, Y):
    c = ((X - OGT[0]) / OGT[1] - 0.5).astype(np.float32)
    r = ((Y - OGT[3]) / OGT[5] - 0.5).astype(np.float32)
    return cv2.remap(ORTHO, c, r, cv2.INTER_LINEAR, borderValue=0)


rows = [r for r in json.load(open(poses_p)) if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
res = []
for r in [rows[i] for i in np.linspace(0, len(rows) - 1, N).astype(int)]:
    t0 = time.time()
    an, g = r['android'], r['gt']
    h0 = (an['heading'] - OFF + rng.normal(0, HEAD_SD)) % 360
    win = D.window(an['x'], an['y'], 10)
    ring = [win.value_at(an['x'] + dx, an['y'] + dy) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
    ring = [z for z in ring if z is not None and np.isfinite(z)]
    if not ring:
        continue
    zg = min(ring)
    pose = Pose(an['x'], an['y'], zg + 1.5, h0, an['pitch'], an['roll'])
    img = cv2.undistort(cv2.cvtColor(cv2.imread(os.path.join(imgdir, r['image'])), cv2.COLOR_BGR2RGB), K, DIST)
    cx, cy = an['x'] + AHEAD * math.sin(math.radians(h0)), an['y'] + AHEAD * math.cos(math.radians(h0))
    X, Y = grid(cx, cy)
    bev, ok = topdown(img, pose, zg, X, Y)
    ort = ortho_crop(X, Y)
    if os.environ.get('SAVE'):
        cv2.imwrite(os.path.expanduser(f"~/pf-data/egenious/bev_{r['image']}"), cv2.cvtColor(np.hstack([bev, ort]), cv2.COLOR_RGB2BGR))
    row = dict(start_pos=math.hypot(an['x'] - g['x'], an['y'] - g['y']), start_h=abs(wrap(h0 - g['heading'])),
               ground_px=int(ok.sum()))
    if ok.sum() > 2000:
        with torch.no_grad():
            w, c = roma.match(Image.fromarray(bev), Image.fromarray(ort), device=dev)
            m, cert = roma.sample(w, c, num=2000)
            ka, kb = roma.to_pixel_coordinates(m, SIZE, SIZE, SIZE, SIZE)
        ka, kb = ka.cpu().numpy(), kb.cpu().numpy()
        ia, ja = np.clip(ka[:, 1].astype(int), 0, SIZE - 1), np.clip(ka[:, 0].astype(int), 0, SIZE - 1)
        keep = ok[ia, ja]
        kb, ia, ja = kb[keep], ia[keep], ja[keep]
        pa = np.stack([X[ia, ja], Y[ia, ja], np.full(len(ia), zg)], 1)
        u, v, _ = point_to_pixel(CAM, pose, pa)
        wx = cx + (kb[:, 0] - SIZE / 2) * RES
        wy = cy - (kb[:, 1] - SIZE / 2) * RES
        o = np.array([an['x'], an['y'], zg])
        Xw = np.stack([wx, wy, np.full(len(wx), zg)], 1) - o
        uv = np.stack([np.asarray(u), np.asarray(v)], 1).astype(float)
        row['n_matches'] = len(uv)
        if len(uv) >= 30:
            good, rv, tv, inl = cv2.solvePnPRansac(Xw, uv, K, None, iterationsCount=2000, reprojectionError=6.0,
                                                   confidence=0.999, flags=cv2.SOLVEPNP_EPNP)
            if good and inl is not None and len(inl) >= 12:
                i = inl.ravel()
                rv, tv = cv2.solvePnPRefineLM(Xw[i], uv[i], K, None, rv, tv)
                R = cv2.Rodrigues(rv)[0]
                C = -R.T @ tv.ravel() + o
                h, p, rl = to_hpr(R.T @ CV.T)
                row.update(pos_err=math.hypot(C[0] - g['x'], C[1] - g['y']), h_err=abs(wrap(h - g['heading'])),
                           n_in=len(i), share=len(i) / len(uv), moved=math.hypot(C[0] - an['x'], C[1] - an['y']))
    res.append(row)
    print(f"{time.time() - t0:.0f}s start {row['start_pos']:.1f} m {row['start_h']:.1f} deg ground {row['ground_px']} -> "
          + (f"{row['pos_err']:.1f} m {row['h_err']:.1f} deg in {row['n_in']} share {row['share']:.2f}" if 'pos_err' in row else 'none'),
          flush=True)
ok = [x for x in res if 'pos_err' in x]
print(f"photos {len(res)} | start position median {np.median([x['start_pos'] for x in res]):.1f} m, heading "
      f"{np.median([x['start_h'] for x in res]):.1f} deg | answered {len(ok)}")
for th in (0.0, 0.3, 0.5, 0.7):
    k = [x for x in ok if x['share'] >= th and x['moved'] <= 15]
    if k:
        p = np.array([x['pos_err'] for x in k]); h = np.array([x['h_err'] for x in k])
        print(f"  share >= {th}, moved <= 15 m: kept {len(k)} | position median {np.median(p):.2f} worst {p.max():.1f} | "
              f"within 2 m {np.mean(p < 2):.0%} | heading median {np.median(h):.2f} wrong>5 {int(np.sum(h > 5))}")
