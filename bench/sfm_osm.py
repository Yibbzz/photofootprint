"""Place a GPS-placed SfM block on OpenStreetMap building outlines (2D trimmed ICP of facade points to OSM edges).
Like bench.sfm_icp, but the target is the OSM outline (ODbL) instead of the DSM: no anchors, no lidar.
Usage: python -m bench.sfm_osm POSES.json TXTDIR OSM_BUILDINGS.json EPSG"""
import json, math, os, sys
import numpy as np
from osgeo import osr
from scipy.spatial import cKDTree
from photofootprint.importer import sfm

poses_p, d, osm_p, epsg = sys.argv[1:5]
TRIM = float(os.environ.get('TRIM', '0.5'))
ITERS = int(os.environ.get('ITERS', '50'))
SCALE = os.environ.get('SCALE', '0') == '1'
ABOVE = float(os.environ.get('ABOVE', '2.0'))       # facade points: this far above the block's ground level
poses = {sfm.match_key(r['image']): r for r in json.load(open(poses_p)) if 'android' in r}
wrap = lambda a: (a + 180) % 360 - 180
gps = {k: (r['android']['x'], r['android']['y'], None) for k, r in poses.items()}
rec = sfm.read_colmap(d)
placed, al = sfm.align(rec, gps)
A = np.array([[c.x, c.y, c.z] for c in rec.cameras]); B = np.array([[c.x, c.y, c.z] for c in placed])


def umeyama(X, Y, with_scale=True):
    mx, my = X.mean(0), Y.mean(0)
    U, S, Vt = np.linalg.svd((Y - my).T @ (X - mx))
    D = np.eye(len(mx)); D[-1, -1] = np.sign(np.linalg.det(U @ Vt)); R = U @ D @ Vt
    s = np.trace(np.diag(S) @ D) / np.sum((X - mx) ** 2) if with_scale else 1.0
    return s, R, my - s * R @ mx


s0, R0, t0 = umeyama(A, B)
pts = []
for line in open(os.path.join(d, 'points3D.txt')):
    if line.startswith('#') or not line.strip():
        continue
    f = line.split()
    if float(f[7]) < 2.0 and len(f) >= 14:
        pts.append([float(f[1]), float(f[2]), float(f[3])])
P = (s0 * (R0 @ np.array(pts).T)).T + t0
cam_z = np.median(B[:, 2])                          # cameras at about 1.5 m above ground
P = P[P[:, 2] > cam_z - 1.5 + ABOVE]                # drop ground: keep walls (and roofs, which sit on outlines too)
# OSM edges, sampled every 0.2 m, in the block's CRS
s4326 = osr.SpatialReference(); s4326.ImportFromEPSG(4326); s4326.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
dst = osr.SpatialReference(); dst.ImportFromEPSG(int(epsg)); dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
ct = osr.CoordinateTransformation(s4326, dst)
edge = []
for el in json.load(open(osm_p))['elements']:
    rings = [el['geometry']] if el['type'] == 'way' else [m['geometry'] for m in el.get('members', []) if m.get('geometry')]
    for g in rings:
        xy = np.array([ct.TransformPoint(p['lon'], p['lat'])[:2] for p in g])
        for a, b in zip(xy, xy[1:]):
            n = max(1, int(np.hypot(*(b - a)) / 0.2))
            edge.append(a + np.linspace(0, 1, n, endpoint=False)[:, None] * (b - a))
E = np.concatenate(edge)
tree = cKDTree(E)
Q = P[:, :2][np.random.default_rng(1).choice(len(P), min(60000, len(P)), replace=False)].copy()
print(f'{len(P)} facade/roof SfM points; OSM edges {len(E)} samples')
s_acc, R_acc, t_acc = 1.0, np.eye(2), np.zeros(2)
for it in range(ITERS):
    dist, idx = tree.query(Q, distance_upper_bound=4.0)
    good = np.isfinite(dist)
    cut = np.quantile(dist[good], TRIM)
    use = good & (dist <= cut)
    s, R, t = umeyama(Q[use], E[idx[use]], SCALE)
    Q = (s * (R @ Q.T)).T + t
    s_acc, R_acc, t_acc = s * s_acc, R @ R_acc, s * (R @ t_acc) + t
    if it % 10 == 9:
        print(f'iter {it + 1}: median distance {np.median(dist[use]):.3f} m (cut {cut:.2f} m)')
turn = math.degrees(math.atan2(R_acc[1, 0], R_acc[0, 0]))
print(f'correction: scale x{s_acc:.4f}, turn {-turn:+.2f} deg, shift ({t_acc[0]:+.1f}, {t_acc[1]:+.1f})')


def evaluate(apply):
    eh, ep = [], []
    for cam in placed:
        r = poses.get(sfm.match_key(cam.name))
        if r is None:
            continue
        p = np.array([cam.x, cam.y]); h = cam.angles()[0]
        if apply:
            p = s_acc * R_acc @ p + t_acc; h = h - turn
        g = r['gt']
        eh.append(abs(wrap(h - g['heading']))); ep.append(math.hypot(p[0] - g['x'], p[1] - g['y']))
    return np.array(eh), np.array(ep)


for name, ap in (('GPS only', False), ('GPS + OSM fit', True)):
    eh, ep = evaluate(ap)
    print(f'{name:14s}: heading median {np.median(eh):.2f} p90 {np.percentile(eh, 90):.2f} deg | position median '
          f'{np.median(ep):.2f} p90 {np.percentile(ep, 90):.2f} m | within 1 m {np.mean(ep < 1):.0%}')
