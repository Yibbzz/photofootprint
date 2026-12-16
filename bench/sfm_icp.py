"""Step 3, second try: register the GPS-placed SfM point cloud to the DSM in 3D (trimmed ICP, similarity).
The DSM becomes a 3D point set: one point per cell on its surface, plus points down every wall (where a cell
stands more than 1 m above a neighbour), so facades constrain the fit as much as roofs and ground.
Usage: python -m bench.sfm_icp POSES.json TXTDIR DSM.tif"""
import json, math, os, sys
import numpy as np
from osgeo import gdal
from scipy.spatial import cKDTree
from photofootprint.importer import sfm

gdal.UseExceptions()
poses_p, d, dsm_p = sys.argv[1:4]
TRIM = float(os.environ.get('TRIM', '0.6'))       # use the closest share of matches each iteration
ITERS = int(os.environ.get('ITERS', '40'))
SCALE = os.environ.get('SCALE', '1') == '1'       # also fit scale
poses = {sfm.match_key(r['image']): r for r in json.load(open(poses_p)) if 'android' in r}
wrap = lambda a: (a + 180) % 360 - 180
gps = {k: (r['android']['x'], r['android']['y'], None) for k, r in poses.items()}
rec = sfm.read_colmap(d)
placed, al = sfm.align(rec, gps)

A = np.array([[c.x, c.y, c.z] for c in rec.cameras]); B = np.array([[c.x, c.y, c.z] for c in placed])


def umeyama(X, Y, with_scale=True):
    mx, my = X.mean(0), Y.mean(0)
    U, S, Vt = np.linalg.svd((Y - my).T @ (X - mx))
    D = np.diag([1, 1, np.sign(np.linalg.det(U @ Vt))]); R = U @ D @ Vt
    s = np.trace(np.diag(S) @ D) / np.sum((X - mx) ** 2) if with_scale else 1.0
    return s, R, my - s * R @ mx


if os.environ.get('START') == 'truth':     # diagnostic: start from the truth-fitted placement (x, y), not GPS
    keys = [sfm.match_key(c.name) for c in rec.cameras]
    B = np.array([[poses[k]['gt']['x'], poses[k]['gt']['y'], b[2]] if k in poses else list(b)
                  for k, b in zip(keys, B)])
    placed = [__import__('dataclasses').replace(c, x=float(b[0]), y=float(b[1])) for c, b in zip(placed, B)]
s0, R0, t0 = umeyama(A, B)
pts = []
for line in open(os.path.join(d, 'points3D.txt')):
    if line.startswith('#') or not line.strip():
        continue
    f = line.split()
    if float(f[7]) < 2.0 and len(f) >= 14:
        pts.append([float(f[1]), float(f[2]), float(f[3])])
P = (s0 * (R0 @ np.array(pts).T)).T + t0
# z: GPS gave none, so the block's height is free: start with the lowest decile of points on the DSM ground
ds = gdal.Open(dsm_p); gt = ds.GetGeoTransform()
pad = 20
x0, x1, y0, y1 = P[:, 0].min() - pad, P[:, 0].max() + pad, P[:, 1].min() - pad, P[:, 1].max() + pad
c0, r0 = int((x0 - gt[0]) / gt[1]), int((y1 - gt[3]) / gt[5])
nc, nr = int((x1 - x0) / gt[1]), int((y1 - y0) / -gt[5])
Z = ds.GetRasterBand(1).ReadAsArray(c0, r0, nc, nr).astype(np.float32)
res = gt[1]
jj, ii = np.meshgrid(np.arange(nc), np.arange(nr))
X = gt[0] + (c0 + jj + 0.5) * res; Y = gt[3] + (r0 + ii + 0.5) * gt[5]
ok = np.isfinite(Z) & (Z > -1000)
surf = [np.stack([X[ok], Y[ok], Z[ok]], 1)]
for di, dj in ((0, 1), (1, 0)):                      # walls between neighbouring cells
    za, zb = Z[:nr - di, :nc - dj], Z[di:, dj:]
    xa = (X[:nr - di, :nc - dj] + X[di:, dj:]) / 2; ya = (Y[:nr - di, :nc - dj] + Y[di:, dj:]) / 2
    w = ok[:nr - di, :nc - dj] & ok[di:, dj:] & (np.abs(za - zb) > 1.0)
    lo, hi = np.minimum(za, zb)[w], np.maximum(za, zb)[w]
    for f in np.arange(0.1, 1.0, 0.2):
        surf.append(np.stack([xa[w], ya[w], lo + f * (hi - lo)], 1))
S3 = np.concatenate(surf)
tree = cKDTree(S3)
print(f'{len(P)} SfM points; DSM surface {len(S3)} points (with walls)')
zg = []
for p in P[np.random.default_rng(0).choice(len(P), 5000, replace=False)]:
    j, i = int((p[0] - x0) / res), int((y1 - p[1]) / res)
    if 0 <= i < nr and 0 <= j < nc and ok[i, j]:
        zg.append(p[2] - Z[i, j])
dz = -np.percentile(zg, 10)
P[:, 2] += dz
rng = np.random.default_rng(1)
Ps = P[rng.choice(len(P), min(60000, len(P)), replace=False)]

# accumulate the correction as one similarity (s, R, t) applied after the GPS placement
s_acc, R_acc, t_acc = 1.0, np.eye(3), np.array([0, 0, dz])
Q = Ps.copy()
for it in range(ITERS):
    dist, idx = tree.query(Q, distance_upper_bound=5.0)
    good = np.isfinite(dist)
    cut = np.quantile(dist[good], TRIM)
    use = good & (dist <= cut)
    s, R, t = umeyama(Q[use], S3[idx[use]], SCALE)
    Q = (s * (R @ Q.T)).T + t
    s_acc, R_acc, t_acc = s * s_acc, R @ R_acc, s * (R @ t_acc) + t
    if it % 10 == 9 or it == ITERS - 1:
        print(f'iter {it + 1}: median distance of used matches {np.median(dist[use]):.3f} m (cut {cut:.2f} m)')
turn = math.degrees(math.atan2(R_acc[1, 0], R_acc[0, 0]))
print(f'correction: scale x{s_acc:.4f}, turn {-turn:+.2f} deg, shift ({t_acc[0]:+.1f}, {t_acc[1]:+.1f}) before rotation')


def evaluate(apply):
    eh, ep = [], []
    for cam in placed:
        r = poses.get(sfm.match_key(cam.name))
        if r is None:
            continue
        p = np.array([cam.x, cam.y, cam.z])
        h = cam.angles()[0]
        if apply:
            p = s_acc * R_acc @ p + t_acc
            h = h - turn                    # R_acc turns anticlockwise by `turn`; headings are clockwise
        g = r['gt']
        eh.append(abs(wrap(h - g['heading']))); ep.append(math.hypot(p[0] - g['x'], p[1] - g['y']))
    return np.array(eh), np.array(ep)


for name, ap in (('GPS only', False), ('GPS + DSM ICP', True)):
    eh, ep = evaluate(ap)
    print(f'{name:14s}: heading median {np.median(eh):.2f} p90 {np.percentile(eh, 90):.2f} deg | position median '
          f'{np.median(ep):.2f} p90 {np.percentile(ep, 90):.2f} m | within 1 m {np.mean(ep < 1):.0%}')
