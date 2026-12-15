"""End-to-end check of 'correct from earlier photos' through the real helper (photos.py), on WRIVA A01:
references = autumn-2022 photos at their surveyed poses; queries = spring-2023 photos at their phone GPS with the
heading + N(0, 15 deg). With POS=1 the request names the elevation model (A01/dsm.tif), so position is corrected
too; camera heights are set as the plugin does (elevation model under the camera + 1.5 m), and the lens
calibration is passed. Data: IARPA WRIVA, CC BY 4.0. Usage: python -m bench.wriva_photos_helper_check A01_DIR N"""
import datetime, json, math, os, subprocess, sys
import numpy as np

A, N = sys.argv[1], int(sys.argv[2])
POS = os.environ.get("POS", "0") == "1"
rng = np.random.default_rng(5)
wrap = lambda x: (x + 180) % 360 - 180
year = lambda g: datetime.datetime.fromtimestamp(g['timestamp'], datetime.timezone.utc).year
G = [g for g in json.load(open(f'{A}/ground_poses.json')) if g.get('timestamp')]
dsm = None
if POS:
    from photofootprint.terrain.dem import Dem
    dsm = Dem(f'{A}/dsm.tif')


def ground(x, y):
    w = dsm.window(x, y, 5)
    v = [w.value_at(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    v = [z for z in v if z is not None and np.isfinite(z)]
    return min(v) if v else None


def cam(g):
    k = g['intrinsics']
    return dict(width=k['columns'], height=k['rows'], focal_px=k['fx'], cx=k['cx'], cy=k['cy'])


def ph(g, x, y, h, trusted_pos=False):
    k = g['intrinsics']
    p = dict(id=g['name'], path=f'{A}/ground/images/{g["name"]}', camera=cam(g), x=x, y=y, z=0.0,
             heading=h, pitch=g['pitch'], roll=g['roll'], position_sd=5.0, heading_sd=15.0)
    if POS:
        p['distortion'] = [k['k1'], k['k2'], k['p1'], k['p2'], k['k3']]
        gz = ground(x, y)
        p['z'] = gz + 1.5 if gz is not None else None
        p['position_trusted'] = trusted_pos and gz is not None
    return p


refs = [ph(g, g['x'], g['y'], g['heading'], True) for g in G if year(g) == 2022]
qs = [g for g in G if year(g) == 2023]
qs = [qs[i] for i in np.linspace(0, len(qs) - 1, N).astype(int)]
truth, photos = {}, []
for g in qs:
    h0 = (g['heading'] + rng.normal(0, 15)) % 360
    photos.append(ph(g, g['gps_x'], g['gps_y'], h0)); truth[g['name']] = (g, h0)
req = dict(references=refs, photos=photos)
if POS:
    req['dsm'] = f'{A}/dsm.tif'
p = subprocess.run([sys.executable, '-m', 'photofootprint.auto.helper'], input=json.dumps(req),
                   capture_output=True, text=True)
if p.returncode:
    sys.exit(p.stderr[-3000:])
R = json.loads(p.stdout)['results']
json.dump(R, open(os.path.expanduser(f'~/pf-data/wriva/helper_photos_{"pos" if POS else "head"}_{N}.json'), 'w'))
gps = [math.hypot(g['gps_x'] - g['x'], g['gps_y'] - g['y']) for g, _ in truth.values()]
print('start heading median', round(float(np.median([abs(wrap(h0 - g['heading'])) for g, h0 in truth.values()])), 1),
      '| GPS error median', round(float(np.median(gps)), 1),
      '| seconds per photo', round(float(np.median([r.get('seconds', 0) for r in R])), 1))
by = {}
for r in R:
    g, h0 = truth[r['id']]
    by.setdefault(r['verdict'], []).append(r)
for v, rs in sorted(by.items()):
    eh = [abs(wrap(r['heading'] - truth[r['id']][0]['heading'])) for r in rs if r.get('heading') is not None]
    s = f'heading median {np.median(eh):.2f} | within 2 deg {np.mean(np.array(eh) < 2):.0%} | wrong (>5 deg) {sum(e > 5 for e in eh)}' if eh else ''
    print(f'{v}: {len(rs)} {s}')
    moved = [r for r in rs if r.get('x') is not None]
    if moved:
        ep = np.array([math.hypot(r['x'] - truth[r['id']][0]['x'], r['y'] - truth[r['id']][0]['y']) for r in moved])
        eg = np.array([math.hypot(truth[r['id']][0]['gps_x'] - truth[r['id']][0]['x'],
                                  truth[r['id']][0]['gps_y'] - truth[r['id']][0]['y']) for r in moved])
        print(f'  moved {len(moved)} | position median {np.median(ep):.2f} m (their GPS {np.median(eg):.1f}) | worst {ep.max():.1f} | '
              f'within 2 m {np.mean(ep < 2):.0%} | worse than GPS {int(np.sum(ep > eg))} | wrong (>3 m) {int(np.sum(ep > 3))}')
