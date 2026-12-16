"""Claude-as-clicker trial: for N egenioussBench validation photos, write the undistorted photo with a labelled pixel
grid and a top-down view (the mesh orthophoto, 0.25 m) of 100 m around the phone's position with a metre grid, the
phone's position and its compass heading (dataset offset removed). Points picked by eye are then solved and scored
by bench/egen_vlm_solve.py. Outputs stay in ~/pf-data (CC BY-NC-SA data).
Usage: python -m bench.egen_vlm_prep POSES.json IMGDIR ORTHO.tif OUTDIR N"""
import json, os, sys
import cv2
import numpy as np
from osgeo import gdal

poses_p, imgdir, ortho_p, outdir, N = sys.argv[1:6]
N = int(N)
os.makedirs(outdir, exist_ok=True)
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
F, CX, CY = 27.505 * PXMM, 12.7008 * PXMM, 16.8111 * PXMM
K = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])
rows = [r for r in json.load(open(poses_p)) if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
SHIFT = int(os.environ.get('SHIFT', '5'))
pick = [rows[(i + SHIFT) % len(rows)] for i in np.linspace(0, len(rows) - 1, N).astype(int)]
ds = gdal.Open(ortho_p)
gt = ds.GetGeoTransform()
HALF = float(os.environ.get('HALF', '50'))      # half-width of the map square, m
SCALE = int(os.environ.get('SCALE', '2'))       # screen px per ortho px
STEPM = int(os.environ.get('GRID', '10'))       # grid spacing, m
TAG = os.environ.get('TAG', 'map')
meta = []
for k, r in enumerate(pick, 1):
    an = r['android']
    h0 = (an['heading'] - OFF) % 360
    im = cv2.imread(os.path.join(imgdir, r['image']))
    im = cv2.resize(im, (960, 1280), interpolation=cv2.INTER_AREA) if im.shape[1] != 960 else im
    im = cv2.undistort(im, K, DIST)
    g = im.copy()
    for u in range(0, 960, 80):
        cv2.line(g, (u, 0), (u, 1279), (0, 255, 255), 1)
        cv2.putText(g, str(u), (u + 2, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
    for v in range(0, 1280, 80):
        cv2.line(g, (0, v), (959, v), (0, 255, 255), 1)
        cv2.putText(g, str(v), (2, v + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
    cv2.imwrite(os.path.join(outdir, f'{k:02d}_photo.jpg'), g, [cv2.IMWRITE_JPEG_QUALITY, 90])
    # top-down crop, north up
    c0 = int((an['x'] - HALF - gt[0]) / gt[1]); r0 = int((an['y'] + HALF - gt[3]) / gt[5])
    n = int(2 * HALF / gt[1])
    bands = [ds.GetRasterBand(b + 1).ReadAsArray(c0, r0, n, n) for b in range(min(3, ds.RasterCount))]
    m = np.dstack(bands[::-1]).astype(np.uint8) if len(bands) == 3 else cv2.cvtColor(bands[0].astype(np.uint8), cv2.COLOR_GRAY2BGR)
    m = cv2.resize(m, (n * SCALE, n * SCALE), interpolation=cv2.INTER_CUBIC)
    S = m.shape[0]; ppm = S / (2 * HALF)
    for d in range(-int(HALF), int(HALF) + 1, STEPM):
        p = int(round((d + HALF) * ppm))
        cv2.line(m, (p, 0), (p, S - 1), (255, 255, 0), 1)
        cv2.line(m, (0, S - 1 - p), (S - 1, S - 1 - p), (255, 255, 0), 1)
        cv2.putText(m, f'E{d:+d}', (p + 2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 0), 1)
        cv2.putText(m, f'N{d:+d}', (2, S - 1 - p - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 0), 1)
    cc = (S // 2, S // 2)
    a = np.radians(h0)
    tip = (int(cc[0] + HALF / 2 * ppm * np.sin(a)), int(cc[1] - HALF / 2 * ppm * np.cos(a)))
    cv2.circle(m, cc, 6, (0, 0, 255), 2)
    cv2.arrowedLine(m, cc, tip, (0, 0, 255), 2, tipLength=0.08)
    cv2.imwrite(os.path.join(outdir, f'{k:02d}_{TAG}.jpg'), m, [cv2.IMWRITE_JPEG_QUALITY, 90])
    meta.append(dict(k=k, image=r['image'], x0=an['x'], y0=an['y'], heading0=h0, pitch0=an['pitch'],
                     roll0=an['roll'], gt=r['gt'], start_err=abs(wrap(h0 - r['gt']['heading']))))
    print(k, r['image'], f'start heading error {meta[-1]["start_err"]:.1f} deg')
json.dump(dict(off=OFF, half=HALF, meta=meta), open(os.path.join(outdir, 'meta.json'), 'w'), indent=1)
