"""Step 3 of the automatic pipeline: tighten a GPS-placed SfM block against the DSM.
The block's 3D points must sit on surfaces: a point floating above the DSM (in the air over a street) means
the block is shifted or turned. Search a small shift (+-SHIFT m), turn (+-TURN deg, about the block's centre)
and height; keep the one with the fewest floating points (robust: a point counts as floating when it is more than
TOL m above the DSM). Scores before/after against egenioussBench ground truth.
Usage: python -m bench.sfm_dsm_fit POSES.json TXTDIR DSM.tif"""
import json, math, os, sys
import numpy as np
from osgeo import gdal
from photofootprint.importer import sfm

gdal.UseExceptions()
poses_p, d, dsm_p = sys.argv[1:4]
SHIFT = float(os.environ.get('SHIFT', '6')); STEP = float(os.environ.get('STEP', '0.5'))
TURN = float(os.environ.get('TURN', '3')); TSTEP = float(os.environ.get('TSTEP', '0.25'))
TOL = float(os.environ.get('TOL', '0.5'))
poses = {sfm.match_key(r['image']): r for r in json.load(open(poses_p)) if 'android' in r}
wrap = lambda a: (a + 180) % 360 - 180
gps = {k: (r['android']['x'], r['android']['y'], None) for k, r in poses.items()}
rec = sfm.read_colmap(d)
placed, al = sfm.align(rec, gps)

# similarity (model -> map) from the camera centres, applied to the model's 3D points
A = np.array([[c.x, c.y, c.z] for c in rec.cameras]); B = np.array([[c.x, c.y, c.z] for c in placed])
ma, mb = A.mean(0), B.mean(0); U, S, Vt = np.linalg.svd((B - mb).T @ (A - ma))
D = np.diag([1, 1, np.sign(np.linalg.det(U @ Vt))]); R = U @ D @ Vt
s = np.trace(np.diag(S) @ D) / np.sum((A - ma) ** 2)
pts = []
for line in open(os.path.join(d, 'points3D.txt')):
    if line.startswith('#') or not line.strip():
        continue
    f = line.split()
    if float(f[7]) < 2.0 and len(f) >= 8 + 2 * 3:      # reprojection error < 2 px and seen by >= 3 photos
        pts.append([float(f[1]), float(f[2]), float(f[3])])
P = (s * (R @ (np.array(pts) - ma).T)).T + mb
print(f'{len(P)} good 3D points; similarity fit of cameras: {np.sqrt(np.mean(np.sum(((s * (R @ (A - ma).T)).T + mb - B) ** 2, 1))):.3f} m')

ds = gdal.Open(dsm_p); gt = ds.GetGeoTransform()
x0, x1, y0, y1 = P[:, 0].min() - SHIFT - 5, P[:, 0].max() + SHIFT + 5, P[:, 1].min() - SHIFT - 5, P[:, 1].max() + SHIFT + 5
c0, r0 = int((x0 - gt[0]) / gt[1]), int((y1 - gt[3]) / gt[5])
nc, nr = int((x1 - x0) / gt[1]), int((y1 - y0) / -gt[5])
Z = ds.GetRasterBand(1).ReadAsArray(c0, r0, nc, nr).astype(np.float32)
ox, oy = gt[0] + c0 * gt[1], gt[3] + r0 * gt[5]


def dsm_at(x, y):
    j = ((x - ox) / gt[1]).astype(int); i = ((y - oy) / gt[5]).astype(int)
    ok = (i >= 0) & (i < nr) & (j >= 0) & (j < nc)
    z = np.full(len(x), np.nan, np.float32); z[ok] = Z[i[ok], j[ok]]
    return z


ctr = P[:, :2].mean(0)
# height: the block's z is only GPS-free up to an offset; set it so the lowest decile of points meets the ground
rng = np.random.default_rng(0)
Ps = P[rng.choice(len(P), min(40000, len(P)), replace=False)]


def move(xy, dx, dy, dt, k):
    t = math.radians(-dt); c, si = math.cos(t), math.sin(t)
    q = (xy - ctr) * k
    return ctr[0] + c * q[:, 0] - si * q[:, 1] + dx, ctr[1] + si * q[:, 0] + c * q[:, 1] + dy


def score(dx, dy, dt, k, pts=None):
    pts = Ps if pts is None else pts
    x, y = move(pts[:, :2], dx, dy, dt, k)
    z = dsm_at(x, y); ok = np.isfinite(z)
    r = pts[ok, 2] * k - z[ok]
    r = r - np.percentile(r, 10)        # lift so that the lowest points sit on the surface
    return -np.mean(np.abs(r) < TOL)    # maximise the share of points lying on a surface


def search(c, spans, steps):
    best = None
    grids = [np.arange(c[i] - spans[i], c[i] + spans[i] + 1e-9, steps[i]) for i in range(4)]
    for k in grids[3]:
        for dt in grids[2]:
            for dx in grids[0]:
                for dy in grids[1]:
                    f = score(dx, dy, dt, k)
                    if best is None or f < best[0]:
                        best = (f, (dx, dy, dt, k))
    return best

f1, b = search((0, 0, 0, 1.0), (SHIFT, SHIFT, TURN, 0.03), (1.0, 1.0, 0.5, 0.01))
f2, b = search(b, (1.0, 1.0, 0.5, 0.01), (0.25, 0.25, 0.1, 0.0025))
dx, dy, dt, k = b
print(f'on-surface points: {-score(0, 0, 0, 1.0):.1%} as placed by GPS -> {-f2:.1%} after shift ({dx:+.2f}, {dy:+.2f}) m, '
      f'turn {dt:+.2f} deg, scale x{k:.4f}')


def evaluate(dx, dy, dt, k):
    eh, ep, X, G = [], [], [], []
    for cam in placed:
        r = poses.get(sfm.match_key(cam.name))
        if r is None:
            continue
        x, y = move(np.array([[cam.x, cam.y]]), dx, dy, dt, k)
        g = r['gt']
        eh.append(abs(wrap(cam.angles()[0] + dt - g['heading']))); ep.append(math.hypot(x[0] - g['x'], y[0] - g['y']))
    return np.array(eh), np.array(ep)


# what the best possible similarity would give (fitted to the truth): the floor for any block placement
src = np.array([[c.x, c.y] for c in placed if sfm.match_key(c.name) in poses])
dst = np.array([[poses[sfm.match_key(c.name)]['gt']['x'], poses[sfm.match_key(c.name)]['gt']['y']] for c in placed
                if sfm.match_key(c.name) in poses])
a, bb = sfm._fit_2d(src, dst)
res = np.abs(a * (src[:, 0] + 1j * src[:, 1]) + bb - (dst[:, 0] + 1j * dst[:, 1]))
print(f'truth-fitted block (floor): position median {np.median(res):.2f} p90 {np.percentile(res, 90):.2f} m; '
      f'scale x{abs(a):.4f}, turn {-math.degrees(np.angle(a)):+.2f} deg')
for name, args in (('GPS only', (0, 0, 0, 1.0)), ('GPS + DSM fit', (dx, dy, dt, k))):
    eh, ep = evaluate(*args)
    print(f'{name:14s}: heading median {np.median(eh):.2f} p90 {np.percentile(eh, 90):.2f} deg | position median '
          f'{np.median(ep):.2f} p90 {np.percentile(ep, 90):.2f} m | within 1 m {np.mean(ep < 1):.0%}')
