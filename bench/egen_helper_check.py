"""End-to-end check of photofootprint.auto.helper on egenioussBench validation photos, called exactly as the plugin
calls it (a subprocess, JSON request on stdin). Starts from the Android pose (dataset heading offset removed, plus
optional compass noise HEAD_SD), camera height from the DSM; scores the answers against the ground truth.
Usage: python -m bench.egen_helper_check DSM POSES.json IMGDIR MESHDIR N OUT.json [HEAD_SD] [UNKNOWN_HEADING]"""
import json, math, os, subprocess, sys
import numpy as np
from photofootprint.terrain.dem import Dem

dsm_p, poses_p, imgdir, mesh, N, out = sys.argv[1:7]
N = int(N)
HEAD_SD = float(sys.argv[7]) if len(sys.argv) > 7 else 0.0
UNKNOWN = len(sys.argv) > 8 and sys.argv[8] == '1'
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
cam = dict(width=960, height=1280, focal_px=27.505 * PXMM, cx=12.7008 * PXMM, cy=16.8111 * PXMM)
DIST = [0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841]
rows = [r for r in json.load(open(poses_p)) if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
SHIFT = int(os.environ.get('SHIFT', '0'))   # pick a different subset (validation)
pick = [rows[(i + SHIFT) % len(rows)] for i in np.linspace(0, len(rows) - 1, N).astype(int)]
D = Dem(dsm_p)
rng = np.random.default_rng(7)
GROSS = float(os.environ.get('GROSS', '0'))          # share of photos given a gross compass error (+-90 or 180)
SWEEP = os.environ.get('GROSS_SWEEP', '1') == '1'    # let the helper try +-90 and 180 when the compass start fails
grng = np.random.default_rng(11)
photos, truth = [], {}
for r in pick:
    an, g = r['android'], r['gt']
    win = D.window(an['x'], an['y'], 20)
    ring = [win.value_at(an['x'] + dx, an['y'] + dy) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
    ring = [z for z in ring if z is not None and np.isfinite(z)]
    if not ring:
        continue
    h = (an['heading'] - OFF + (rng.normal(0, HEAD_SD) if HEAD_SD else 0.0)) % 360
    gross = GROSS and grng.random() < GROSS
    if gross:
        h = (h + float(grng.choice([90.0, -90.0, 180.0]))) % 360
    photos.append(dict(id=r['image'], path=os.path.join(imgdir, r['image']), camera=cam, distortion=DIST,
                       x=an['x'], y=an['y'], z=min(ring) + 1.5, heading=None if UNKNOWN else h,
                       pitch=an['pitch'], roll=an['roll'], position_sd=5.0,
                       heading_sd=None if UNKNOWN else max(15.0, HEAD_SD), gross_sweep=SWEEP))
    truth[r['image']] = (g, h, an, bool(gross))
req = dict(mesh=mesh, photos=photos)
p = subprocess.run([sys.executable, '-m', 'photofootprint.auto.helper'], input=json.dumps(req),
                   capture_output=True, text=True)
sys.stderr.write(p.stderr[-3000:])
ans = json.loads(p.stdout)
rep = []
for a in ans['results']:
    g, h, an, gross = truth[a['id']]
    row = dict(id=a['id'], verdict=a['verdict'], start_h=abs(wrap(h - g['heading'])) if not UNKNOWN else None,
               start_pos=math.hypot(an['x'] - g['x'], an['y'] - g['y']), seconds=a.get('seconds'),
               n_inliers=a.get('n_inliers'), rival=a.get('rival_inliers'), directions=a.get('directions'),
               share=a.get('inlier_share'), gross=gross)
    if a['verdict'] != 'failed':
        row.update(err_h=abs(wrap(a['heading'] - g['heading'])), err_pos=math.hypot(a['x'] - g['x'], a['y'] - g['y']))
        row.update(x=a['x'], y=a['y'], heading=a['heading'])
    rep.append(row)
json.dump(dict(device=ans.get('device'), rows=rep), open(out, 'w'), indent=1)
for v, grp in [(v, g) for g in ('clean', 'gross') for v in ('confident', 'unsure', 'failed')]:
    rr = [r for r in rep if r['verdict'] == v and r['gross'] == (grp == 'gross')]
    if not rr:
        continue
    line = f'{grp} {v}: {len(rr)}'
    if v != 'failed':
        eh = np.array([r['err_h'] for r in rr]); ep = np.array([r['err_pos'] for r in rr])
        good = np.mean((eh < 5) & (ep < 2))
        line += (f' | heading med {np.median(eh):.2f} p90 {np.percentile(eh, 90):.2f} | pos med {np.median(ep):.2f} '
                 f'p90 {np.percentile(ep, 90):.2f} | within 2 m & 5 deg {good:.0%} | wrong (>5 deg) {int(np.sum(eh > 5))}')
    print(line)
print('seconds per photo, median', np.median([r['seconds'] for r in rep if r['seconds']]))
