"""Debug: why the skyline vote is empty on egenioussBench (counts of observed / predicted skyline columns)."""
import json, math, os, sys
import numpy as np
import cv2
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera, Pose
from photofootprint.camera import skyline as sk

poses_p, imgdir = sys.argv[1:3]
PXMM = 960 / 25.39996800000000121145
K = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
rows = [r for r in json.load(open(poses_p)) if 'android' in r]
D = Dem(os.path.expanduser('~/pf-data/egenious/pf/dsm.tif'))
for r in rows[::50][:6]:
    g = r['gt']
    im = cv2.cvtColor(cv2.imread(os.path.join(imgdir, r['image'])), cv2.COLOR_BGR2RGB)
    small = cv2.resize(im, (480, 640), interpolation=cv2.INTER_AREA)
    cam = PinholeCamera(480, 640, K[0, 0] / 2, K[0, 2] / 2, K[1, 2] / 2)
    us = sk.column_us(cam, sk.COLS)
    obs = sk.observed_skyline(np.transpose(small, (2, 0, 1)), us)
    win = D.window(g['x'], g['y'], sk.RANGE_M)
    _, pv, rel = sk.predicted_skyline(win, cam, Pose(g['x'], g['y'], g['z'], g['heading'], g['pitch'], g['roll']), us)
    top = small[:20].reshape(-1, 3).mean(0)
    print(f"obs columns {int(np.isfinite(obs).sum())} | predicted {int(np.isfinite(pv).sum())} reliable {int(rel.sum())} | "
          f"top-of-image mean RGB {np.round(top).astype(int)} | DSM nan share {float(np.isnan(win.z).mean()):.2f}")
print('--- sky_vote path (android pose, DSM height)')
for r in rows[::50][:4]:
    an = r['android']
    win = D.window(an['x'], an['y'], sk.RANGE_M)
    ring = [win.value_at(an['x'] + dx, an['y'] + dy) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
    ring = [z for z in ring if z is not None and np.isfinite(z)]
    print('ring values', len(ring), 'min', round(min(ring), 2) if ring else None, '| gt z', round(r['gt']['z'], 2),
          '| android pitch/roll', round(an['pitch'], 1), round(an['roll'], 1), '| gt', round(r['gt']['pitch'], 1), round(r['gt']['roll'], 1))
print('--- match at the true pose')
for r in rows[::50][:4]:
    g = r['gt']
    im = cv2.cvtColor(cv2.imread(os.path.join(imgdir, r['image'])), cv2.COLOR_BGR2RGB)
    small = cv2.resize(im, (480, 640), interpolation=cv2.INTER_AREA)
    cam = PinholeCamera(480, 640, K[0, 0] / 2, K[0, 2] / 2, K[1, 2] / 2)
    us = sk.column_us(cam, sk.COLS)
    obs = sk._elevation_deg(cam, us, sk.observed_skyline(np.transpose(small, (2, 0, 1)), us))
    win = D.window(g['x'], g['y'], sk.RANGE_M)
    _, pv, rel = sk.predicted_skyline(win, cam, Pose(g['x'], g['y'], g['z'], g['heading'], g['pitch'], g['roll']), us)
    step = math.degrees(2 * math.atan(cam.width / 2 / cam.focal_px)) / sk.COLS
    pe = sk._elevation_deg(cam, us, pv)
    both = np.isfinite(pe) & np.isfinite(obs)
    print('both', int(both.sum()), '| median obs-pred', round(float(np.nanmedian(obs[both] - pe[both])), 2) if both.any() else None,
          '| match', sk.match(pe, obs, step, max_shift_deg=3.0, inlier_deg=1.0, min_columns=8))
