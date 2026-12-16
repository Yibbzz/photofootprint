"""Does moving phone positions out of buildings help? egenioussBench: Android positions vs ground truth.
A cell is 'building' when the DSM stands > 2.5 m above the ground and is smooth (roof, not tree canopy):
3x3 standard deviation of the DSM < ROUGH m. The ground is the DTM if given, else a 25 m moving minimum of the DSM.
A photo inside a building moves to the nearest open cell (DSM within 1 m of the ground) within 15 m.
Usage: python -m bench.egen_unbuild POSES.json DSM.tif [DTM.tif]"""
import json, math, os, sys
import cv2
import numpy as np
from osgeo import gdal

gdal.UseExceptions()
poses_p, dsm_p = sys.argv[1:3]
dtm_p = sys.argv[3] if len(sys.argv) > 3 else None
ROUGH = float(os.environ.get('ROUGH', '0.5'))
R = 20.0
S = gdal.Open(dsm_p); gt = S.GetGeoTransform(); res = gt[1]
T = gdal.Open(dtm_p) if dtm_p else None


def win(ds, x, y, r):
    g = ds.GetGeoTransform()
    c0, r0 = int((x - r - g[0]) / g[1]), int((y + r - g[3]) / g[5]); n = int(2 * r / g[1])
    a = ds.GetRasterBand(1).ReadAsArray(c0, r0, n, n).astype(np.float32)
    return a, c0, r0


rows = [r for r in json.load(open(poses_p)) if 'android' in r]
before, after, moved, inside = [], [], 0, 0
better = worse = 0
for r in rows:
    an, g = r['android'], r['gt']
    s, c0, r0 = win(S, an['x'], an['y'], R + 15)
    s = np.where(np.isfinite(s) & (s > -1000), s, np.nan)
    if T is not None:
        d, _, _ = win(T, an['x'], an['y'], R + 15)
    else:
        k = int(25 / res) | 1
        d = cv2.erode(np.nan_to_num(s, nan=1e4), np.ones((k, k), np.uint8))
    h = s - d
    sd = np.sqrt(np.maximum(cv2.blur(s * s, (3, 3)) - cv2.blur(s, (3, 3)) ** 2, 0))
    building = (h > 2.5) & (sd < ROUGH)
    open_ = h < 1.0
    n = s.shape[0]; cc = n // 2
    x, y = an['x'], an['y']
    e0 = math.hypot(x - g['x'], y - g['y'])
    if building[cc, cc]:
        inside += 1
        idx = np.argwhere(open_)
        if len(idx):
            dist = np.hypot(idx[:, 0] - cc, idx[:, 1] - cc) * res
            j = int(np.argmin(dist))
            if dist[j] <= 15:
                rr, cc2 = idx[j]
                x = gt[0] + (c0 + cc2 + 0.5) * res
                y = gt[3] - (r0 + rr + 0.5) * res
                moved += 1
    e1 = math.hypot(x - g['x'], y - g['y'])
    before.append(e0); after.append(e1)
    if e1 < e0 - 0.5: better += 1
    if e1 > e0 + 0.5: worse += 1
b, a = np.array(before), np.array(after)
print(f'photos {len(b)} | inside a building {inside} | moved {moved} (better {better}, worse {worse} by > 0.5 m)')
print(f'position error all photos: median {np.median(b):.2f} -> {np.median(a):.2f} m, p90 {np.percentile(b, 90):.2f} -> '
      f'{np.percentile(a, 90):.2f} m')
m = np.array([x != y for x, y in zip(before, after)])
if m.any():
    print(f'moved photos only: median {np.median(b[m]):.2f} -> {np.median(a[m]):.2f} m')
