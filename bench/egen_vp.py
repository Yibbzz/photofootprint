"""Heading from building edges vs mapped wall directions (no matcher, no reference photos): egenioussBench.

Idea (Arth et al. 2015, line segments vs 2.5D maps): straight horizontal edges in a photo (window rows, eaves,
kerbs along walls) run along the walls. With the phone's pitch and roll, each image segment gives a horizontal
direction relative to the camera; adding the heading turns it into a map direction. The heading is the one that
best lines the photo's edges up with the directions of the walls the phone faces (LoD2 CityGML WallSurfaces,
within 80 m of the phone's GPS position and inside the view +-15 deg). Directions are compared modulo 180 deg.

Start: Android position, pitch and roll (dataset frame offset removed, as in the other egenioussBench benches),
heading = truth + noise: N(0, HEAD_SD) for 90 %, uniform for 10 % (a heavy tail like real compasses).
Search: start +- 40 deg. Gate: a sharp peak with no rival above RIVAL of it more than 4 deg away.
Usage: python -m bench.egen_vp POSES.json IMGDIR LOD2_DIR N"""
import glob, json, math, os, re, sys
import numpy as np
import cv2
from photofootprint.camera.model import rotation

poses_p, imgdir, lod2, N = sys.argv[1:5]; N = int(N)
HEAD_SD = float(os.environ.get('HEAD_SD', '15'))
RIVAL = float(os.environ.get('RIVAL', '0.8'))
SIGMA = 1.0
rng = np.random.default_rng(11)
wrap = lambda x: (x + 180) % 360 - 180
wrap90 = lambda x: (x + 90) % 180 - 90
PXMM = 960 / 25.39996800000000121145
K = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])
HFOV = 2 * math.degrees(math.atan(480 / K[0, 0]))


def walls():
    cache = os.path.expanduser('~/pf-data/egenious/lod2_walls.npy')
    if os.path.exists(cache):
        return np.load(cache)
    out = []
    for f in sorted(glob.glob(os.path.join(lod2, '*.gml'))):
        txt = open(f, encoding='utf-8', errors='ignore').read()
        for block in re.findall(r'<bldg:WallSurface.*?</bldg:WallSurface>', txt, re.S):
            for pl in re.findall(r'<gml:posList[^>]*>(.*?)</gml:posList>', block, re.S):
                v = np.array(pl.split(), float).reshape(-1, 3)
                xy = v[:, :2]
                if len(xy) < 3:
                    continue
                c = xy.mean(0); u, s, vt = np.linalg.svd(xy - c)
                d = vt[0]; length = float(np.ptp((xy - c) @ d))
                if length < 2.0:
                    continue
                az = math.degrees(math.atan2(d[0], d[1])) % 180
                out.append((c[0], c[1], az, length))
    W = np.array(out)
    np.save(cache, W)
    return W


def line_azimuths(img, pitch, roll):
    """Horizontal direction (deg mod 180, relative to heading 0) and weight of each non-vertical segment."""
    g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    lsd = cv2.createLineSegmentDetector()
    segs = lsd.detect(g)[0]
    if segs is None:
        return np.zeros(0), np.zeros(0)
    segs = segs.reshape(-1, 4)
    L = np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1])
    segs, L = segs[L > 30], L[L > 30]
    R0 = rotation(0.0, pitch, roll)
    f, cx, cy = K[0, 0], K[0, 2], K[1, 2]
    def ray(u, v):
        return np.stack([(u - cx) / f, np.ones_like(u), -(v - cy) / f], 1)
    n = np.cross(ray(segs[:, 0], segs[:, 1]), ray(segs[:, 2], segs[:, 3])) @ R0.T
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    keep = np.abs(n[:, 2]) > math.sin(math.radians(20))           # drop near-vertical 3D lines
    d = np.cross(n[keep], [0, 0, 1.0])
    return np.degrees(np.arctan2(d[:, 0], d[:, 1])) % 180, L[keep]


def solve(a, wa, wdir, ww, h0):
    H = np.arange(h0 - 40, h0 + 40.01, 0.2)
    S = np.zeros_like(H)
    for wd, w in zip(wdir, ww):
        delta = wrap90(wd - (a[None, :] + H[:, None]))
        S += w * (wa[None, :] * np.exp(-0.5 * (delta / SIGMA) ** 2)).sum(1)
    i = int(np.argmax(S))
    far = np.abs(H - H[i]) > 4
    rival = S[far].max() / S[i] if far.any() and S[i] > 0 else 1.0
    return H[i] % 360, rival, float(S[i])


SKY = os.environ.get('SKY', '0') == '1'
_dsm = None


def sky_vote(im, an, h):
    """Skyline agreement (share of columns within 0.5 deg, small shift allowed) for h, h+90, h+180, h+270.
    -> (heading of the clear winner or None, sorted agreements)."""
    global _dsm
    from photofootprint.terrain.dem import Dem
    from photofootprint.camera.model import PinholeCamera, Pose
    from photofootprint.camera import skyline as sk
    if _dsm is None:
        _dsm = Dem(os.path.expanduser('~/pf-data/egenious/pf/dsm.tif'))
    win = _dsm.window(an['x'], an['y'], sk.RANGE_M)
    ring = [win.value_at(an['x'] + dx, an['y'] + dy) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
    ring = [z for z in ring if z is not None and np.isfinite(z)]
    if not ring:
        return None, [0, 0]
    z = min(ring) + 1.5
    small = cv2.resize(im, (480, 640), interpolation=cv2.INTER_AREA)
    cam = PinholeCamera(480, 640, K[0, 0] / 2, K[0, 2] / 2, K[1, 2] / 2)
    img = np.transpose(small, (2, 0, 1))
    us = sk.column_us(cam, sk.COLS)
    obs = sk._elevation_deg(cam, us, sk.observed_skyline(img, us))
    step = math.degrees(2 * math.atan(cam.width / 2 / cam.focal_px)) / sk.COLS
    scores = []
    for k in range(4):
        hh = (h + 90 * k) % 360
        _, pv, rel = sk.predicted_skyline(win, cam, Pose(an['x'], an['y'], z, hh, an['pitch'], an['roll']), us)
        r = sk.match(sk._elevation_deg(cam, us, pv), obs, step, max_shift_deg=3.0, inlier_deg=1.0, min_columns=8)
        scores.append((r.agreement if r is not None else 0.0, hh))
    if os.environ.get('SKYDBG'):
        print('DBG ring', len(ring), 'obs', int(np.isfinite(obs).sum()), 'pred', int(np.isfinite(pv).sum()), 'scores', [round(s, 2) for s, _ in scores], flush=True)
    scores.sort(reverse=True)
    votes = [s for s, _ in scores]
    if votes[0] >= 0.3 and votes[0] - votes[1] >= SKY_MARGIN:
        return scores[0][1], votes
    return None, votes


SKY_MARGIN = float(os.environ.get('SKY_MARGIN', '0.15'))
rows = [r for r in json.load(open(poses_p)) if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
W = walls()
print('walls', len(W), '| photos', len(rows))
res = []
for r in [rows[i] for i in np.linspace(0, len(rows) - 1, N).astype(int)]:
    an, g = r['android'], r['gt']
    h0 = (g['heading'] + (rng.normal(0, HEAD_SD) if rng.random() > 0.1 else rng.uniform(-180, 180))) % 360
    dx, dy = W[:, 0] - an['x'], W[:, 1] - an['y']
    dist = np.hypot(dx, dy)
    bear = np.degrees(np.arctan2(dx, dy))
    vis = (dist < 80) & (dist > 2) & (np.abs(wrap(bear - h0)) < HFOV / 2 + 15)
    im = cv2.cvtColor(cv2.imread(os.path.join(imgdir, r['image'])), cv2.COLOR_BGR2RGB)
    raw = im
    im = cv2.undistort(im, K, DIST)
    a, wa = line_azimuths(im, an['pitch'], an['roll'])
    row = dict(start=abs(wrap(h0 - g['heading'])), n_walls=int(vis.sum()), n_lines=len(a))
    if vis.sum() and len(a):
        h, rival, score = solve(a, wa, W[vis, 2], W[vis, 3] / np.maximum(dist[vis], 5), h0)
        row.update(err=abs(wrap(h - g['heading'])), rival=rival)
        if SKY:
            pick, votes = sky_vote(raw, an, h)   # raw: the undistorted photo has black top corners
            row.update(sky_votes=votes)
            if pick is not None:
                row.update(sky_err=abs(wrap(pick - g['heading'])), sky_margin=votes[0] - votes[1])
    res.append(row)
ok = [x for x in res if 'err' in x]
e = np.array([x['err'] for x in ok]); s = np.array([x['start'] for x in res])
print(f'start heading: median {np.median(s):.1f}, over 40 deg {int(np.sum(s > 40))} of {len(res)}')
print(f'answered {len(ok)}: median {np.median(e):.2f} | within 2 deg {np.mean(e < 2):.0%} | wrong (>5) {int(np.sum(e > 5))}')
for th in (0.9, 0.8, 0.7, 0.6, 0.5):
    k = [x for x in ok if x['rival'] <= th]
    if k:
        ee = np.array([x['err'] for x in k])
        print(f'  rival <= {th}: kept {len(k)} | median {np.median(ee):.2f} | within 2 deg {np.mean(ee < 2):.0%} | wrong (>5) {int(np.sum(ee > 5))}')
print('wrong answers kept at rival <= 0.6: start error, rival, walls, lines')
for x in sorted([x for x in ok if x['rival'] <= 0.6 and x['err'] > 5], key=lambda x: x['start']):
    print(f"  err {x['err']:6.1f} | start {x['start']:6.1f} | rival {x['rival']:.2f} | walls {x['n_walls']} | lines {x['n_lines']}")
k = [x for x in ok if x['start'] <= 40]
ee = np.array([x['err'] for x in k if x['rival'] <= 0.6])
print(f'compass within 40 deg ({len(k)} photos), rival <= 0.6: kept {len(ee)} | median {np.median(ee):.2f} | wrong (>5) {int(np.sum(ee > 5))}')
if SKY:
    print('--- with the skyline choosing among the four 90-deg candidates (all compass errors)')
    for th in (0.6, 0.8, 1.0):
        k = [x for x in ok if x['rival'] <= th and 'sky_err' in x]
        if k:
            ee = np.array([x['sky_err'] for x in k])
            print(f'  rival <= {th}, skyline clear: kept {len(k)} of {len(ok)} | median {np.median(ee):.2f} | within 2 deg {np.mean(ee < 2):.0%} | wrong (>5) {int(np.sum(ee > 5))}')
    big = [x for x in ok if x['start'] > 40]
    print(f'  compass > 40 deg off: {len(big)} photos; skyline-chosen answers {sum("sky_err" in x for x in big)}, right (<5) {sum(x.get("sky_err", 99) < 5 for x in big)}')
    print(f'  photos with no clear skyline vote: {sum("sky_err" not in x for x in ok)}')
if SKY:
    v = [x.get('sky_votes') for x in ok if x.get('sky_votes')]
    print('  votes (best, second) for the first 10:', [tuple(round(a, 2) for a in x[:2]) for x in v[:10]])
