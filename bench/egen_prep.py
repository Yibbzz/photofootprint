"""egenioussBench (CC BY-NC-SA 4.0, research use; data stays in ~/pf-data) -> PhotoFootprint inputs.

1. dsm: rasterise the mesh tiles to a 0.5 m DSM GeoTIFF (EPSG:25832, highest surface per cell). Untextured,
   like UK LiDAR: the hard case. (Their texture is not used.)
2. poses: convert their quaternion poses (ground truth and Android) to heading/pitch/roll in our convention.
   The convention is chosen from the data: the candidate whose camera 'up' points up for most photos.
Usage: python -m bench.egen_prep ROOT OUTDIR"""
import glob, json, math, os, sys
import numpy as np
from osgeo import gdal, osr

ROOT, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
RES = 0.5


def read_obj(path):
    V, F = [], []
    with open(path) as fh:
        for line in fh:
            if line.startswith('v '):
                V.append(line.split()[1:4])
            elif line.startswith('f '):
                F.append([int(t.split('/')[0]) for t in line.split()[1:4]])
    return np.array(V, float), np.array(F, int) - 1


def build_dsm():
    tiles = sorted(glob.glob(os.path.join(ROOT, 'meshes', '*.obj')))
    data = [read_obj(t) for t in tiles]
    allv = np.vstack([v for v, _ in data])
    x0, y0 = math.floor(allv[:, 0].min()), math.floor(allv[:, 1].min())
    x1, y1 = math.ceil(allv[:, 0].max()), math.ceil(allv[:, 1].max())
    nx, ny = int((x1 - x0) / RES), int((y1 - y0) / RES)
    dsm = np.full(ny * nx, -1e9)
    for V, F in data:
        T = V[F]                                           # (n, 3 vertices, xyz)
        edge = np.max(np.linalg.norm(T - np.roll(T, 1, axis=1), axis=2), axis=1)
        k = np.clip(np.ceil(edge / (RES / 2)).astype(int), 1, 40)
        for kk in np.unique(k):
            tri = T[k == kk]
            a, b = np.meshgrid(np.arange(kk + 1), np.arange(kk + 1))
            m = a + b <= kk
            w1, w2 = a[m] / kk, b[m] / kk; w0 = 1 - w1 - w2
            P = (w0[None, :, None] * tri[:, None, 0] + w1[None, :, None] * tri[:, None, 1]
                 + w2[None, :, None] * tri[:, None, 2]).reshape(-1, 3)
            c = ((P[:, 0] - x0) / RES).astype(int); r = ((y1 - P[:, 1]) / RES).astype(int)
            ok = (c >= 0) & (c < nx) & (r >= 0) & (r < ny)
            np.maximum.at(dsm, r[ok] * nx + c[ok], P[ok, 2])
    dsm = dsm.reshape(ny, nx); dsm[dsm < -1e8] = np.nan
    # fill small holes with the 3x3 max
    holes = np.isnan(dsm)
    if holes.any():
        pad = np.pad(dsm, 1, constant_values=np.nan)
        nb = np.nanmax(np.stack([pad[i:i + ny, j:j + nx] for i in range(3) for j in range(3)]), axis=0)
        dsm[holes] = nb[holes]
    drv = gdal.GetDriverByName('GTiff')
    ds = drv.Create(os.path.join(OUT, 'dsm.tif'), nx, ny, 1, gdal.GDT_Float32, ['COMPRESS=DEFLATE', 'TILED=YES'])
    ds.SetGeoTransform((x0, RES, 0, y1, 0, -RES))
    s = osr.SpatialReference(); s.ImportFromEPSG(25832); ds.SetProjection(s.ExportToWkt())
    b = ds.GetRasterBand(1); b.SetNoDataValue(-9999); b.WriteArray(np.nan_to_num(dsm, nan=-9999)); ds = None
    print('dsm', nx, ny, 'holes left', int(np.isnan(dsm).sum()), flush=True)


def quat(qw, qx, qy, qz):
    n = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz); qw, qx, qy, qz = qw / n, qx / n, qy / n, qz / n
    return np.array([[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
                     [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
                     [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]])


# ours (x right, y forward, z up) -> other camera frames
M = {'opencv': np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]]),    # x right, y down, z forward
     'opengl': np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])}    # x right, y up, z back


def read_poses(path):
    out = {}
    for line in open(path):
        if line.startswith('#') or not line.strip(): continue
        t = line.replace(',', ' ').split()
        if len(t) >= 8: out[t[0]] = [float(x) for x in t[1:8]]
    return out


def to_hpr(R):
    f = R[:, 1]; h = math.degrees(math.atan2(f[0], f[1])) % 360; p = math.degrees(math.asin(max(-1, min(1, f[2]))))
    from photofootprint.camera.model import rotation
    Ry = rotation(h, p, 0.0).T @ R
    return h, p, math.degrees(math.atan2(Ry[0, 2], Ry[0, 0]))


def convert():
    q = os.path.join(ROOT, 'query_images')
    gt, an = read_poses(os.path.join(q, 'val_gt_poses.txt')), read_poses(os.path.join(q, 'val_android_poses.csv'))
    best = {}
    for src, P in (('gt', gt), ('android', an)):
        scores = {}
        for frame, m in M.items():
            for inv in (False, True):
                ups = []
                for v in P.values():
                    Rq = quat(*v[:4]); Rq = Rq.T if inv else Rq
                    ups.append((Rq @ m)[2, 2])               # world z of our camera 'up'
                scores[(frame, inv)] = float(np.median(ups))
        best[src] = max(scores, key=scores.get)
        print(src, {f'{k[0]}{"_T" if k[1] else ""}': round(s, 3) for k, s in scores.items()}, '->', best[src])
    rows = []
    for name in gt:
        r = dict(image=name)
        for src, P in (('gt', gt), ('android', an)):
            if name not in P: continue
            frame, inv = best[src]; v = P[name]
            Rq = quat(*v[:4]); Rq = Rq.T if inv else Rq
            h, p, rl = to_hpr(Rq @ M[frame])
            r[src] = dict(x=v[4], y=v[5], z=v[6], heading=h, pitch=p, roll=rl)
        rows.append(r)
    json.dump(rows, open(os.path.join(OUT, 'poses.json'), 'w'))
    both = [r for r in rows if 'android' in r]
    dh = [abs((r['android']['heading'] - r['gt']['heading'] + 180) % 360 - 180) for r in both]
    dp = [math.hypot(r['android']['x'] - r['gt']['x'], r['android']['y'] - r['gt']['y']) for r in both]
    dz = [r['android']['z'] - r['gt']['z'] for r in both]
    print(f"{len(rows)} poses, {len(both)} with android. android vs truth: heading med {np.median(dh):.1f} p90 "
          f"{np.percentile(dh, 90):.1f} deg; position med {np.median(dp):.1f} p90 {np.percentile(dp, 90):.1f} m; "
          f"height diff med {np.median(dz):.1f} m; gt pitch med {np.median([r['gt']['pitch'] for r in rows]):.1f}, "
          f"roll med {np.median([r['gt']['roll'] for r in rows]):.1f}")


if __name__ == '__main__':
    convert()
    if not os.path.exists(os.path.join(OUT, 'dsm.tif')):
        build_dsm()
