"""Auto-correct on WRIVA A01 ground photos against the mesh built from the site's drone images (COLMAP + OpenMVS,
~/pf-data/tools/wriva_mesh.sh). Data: IARPA WRIVA public data, CC BY 4.0. Start: the photo's own GPS (input metadata),
camera height from the DSM + 1.6 m, heading = surveyed heading + N(0, HEAD_SD) (WRIVA has no compass), pitch/roll
from the survey + N(0, 3). Scored against the surveyed (RTK-tied) poses. Called as the plugin calls the helper.
Usage: python -m bench.wriva_helper_check A01_DIR N OUT.json [HEAD_SD] [UNKNOWN_HEADING]"""
import json, math, os, subprocess, sys
import numpy as np
from photofootprint.terrain.dem import Dem

A, N, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
HEAD_SD = float(sys.argv[4]) if len(sys.argv) > 4 else 15.0
UNKNOWN = len(sys.argv) > 5 and sys.argv[5] == '1'
wrap = lambda a: (a + 180) % 360 - 180
O = json.load(open(f'{A}/recon/origin.json'))
G = json.load(open(f'{A}/ground_poses.json'))
D = Dem(f'{A}/dsm.tif')
rng = np.random.default_rng(11)
MESH = os.environ.get('MESH', 'mesh')              # mesh2: drone + 2022 ground photos
YEAR = os.environ.get('YEAR')                     # test only photos from this year (2023: not in mesh2)
if YEAR:
    import datetime
    G = [g for g in G if g.get('timestamp') and str(datetime.datetime.fromtimestamp(g['timestamp'], datetime.timezone.utc).year) == YEAR]
pick = [G[i] for i in np.linspace(0, len(G) - 1, N).astype(int)]
photos, truth = [], {}
for g in pick:
    try:
        win = D.window(g['gps_x'], g['gps_y'], 20)
        ground = win.lowest_near(g['gps_x'], g['gps_y'], 2.0)
    except ValueError:
        ground = None
    if ground is None:
        continue
    k = g['intrinsics']
    h = (g['heading'] + rng.normal(0, HEAD_SD)) % 360
    photos.append(dict(id=g['name'], path=f'{A}/ground/images/{g["name"]}',
                       camera=dict(width=k['columns'], height=k['rows'], focal_px=k['fx'], cx=k['cx'], cy=k['cy']),
                       x=g['gps_x'], y=g['gps_y'], z=ground + 1.6, heading=None if UNKNOWN else h,
                       pitch=g['pitch'] + rng.normal(0, 3), roll=g['roll'] + rng.normal(0, 3), position_sd=5.0,
                       heading_sd=None if UNKNOWN else max(15.0, HEAD_SD)))
    truth[g['name']] = (g, h)
req = dict(mesh=f'{A}/{MESH}', offset=[O['x'], O['y'], O['z']], photos=photos)
p = subprocess.run([sys.executable, '-m', 'photofootprint.auto.helper'], input=json.dumps(req), capture_output=True, text=True)
sys.stderr.write(p.stderr[-2500:])
ans = json.loads(p.stdout)
rep = []
for a in ans['results']:
    g, h = truth[a['id']]
    row = dict(id=a['id'], verdict=a['verdict'], reason=a.get('reason'), start_h=abs(wrap(h - g['heading'])),
               start_pos=math.hypot(g['gps_x'] - g['x'], g['gps_y'] - g['y']), share=a.get('inlier_share'),
               n_inliers=a.get('n_inliers'), n_matches=a.get('n_matches'), seconds=a.get('seconds'))
    if a['verdict'] != 'failed':
        row.update(err_h=abs(wrap(a['heading'] - g['heading'])), err_pos=math.hypot(a['x'] - g['x'], a['y'] - g['y']))
    rep.append(row)
json.dump(dict(rows=rep), open(out, 'w'), indent=1)
print('start: heading med', round(float(np.median([r['start_h'] for r in rep])), 1), '| pos med',
      round(float(np.median([r['start_pos'] for r in rep])), 1))
for v in ('confident', 'unsure', 'failed'):
    rr = [r for r in rep if r['verdict'] == v]
    if not rr:
        continue
    line = f'{v}: {len(rr)}'
    if v != 'failed':
        eh = np.array([r['err_h'] for r in rr]); ep = np.array([r['err_pos'] for r in rr])
        line += (f' | heading med {np.median(eh):.2f} p90 {np.percentile(eh, 90):.2f} | pos med {np.median(ep):.2f} '
                 f'p90 {np.percentile(ep, 90):.2f} | within 2 m & 5 deg {np.mean((eh < 5) & (ep < 2)):.0%} | wrong (>5 deg) {int(np.sum(eh > 5))}')
    else:
        line += ' | reasons: ' + '; '.join(sorted({str(r['reason'])[:50] for r in rr}))
    print(line)
print('matches median', np.median([r['n_matches'] or 0 for r in rep]), '| inliers median',
      np.median([r['n_inliers'] or 0 for r in rep]))
