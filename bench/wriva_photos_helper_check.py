"""End-to-end check of 'correct from earlier photos' through the real helper (photos.py), on WRIVA A01:
references = autumn-2022 photos at their surveyed poses; queries = spring-2023 photos at their phone GPS with the
heading + N(0, 15 deg). Data: IARPA WRIVA, CC BY 4.0. Usage: python -m bench.wriva_photos_helper_check A01_DIR N"""
import datetime, json, subprocess, sys
import numpy as np

A, N = sys.argv[1], int(sys.argv[2])
rng = np.random.default_rng(5)
wrap = lambda x: (x + 180) % 360 - 180
year = lambda g: datetime.datetime.fromtimestamp(g['timestamp'], datetime.timezone.utc).year
G = [g for g in json.load(open(f'{A}/ground_poses.json')) if g.get('timestamp')]


def cam(g):
    k = g['intrinsics']
    return dict(width=k['columns'], height=k['rows'], focal_px=k['fx'], cx=k['cx'], cy=k['cy'])


def ph(g, x, y, h):
    return dict(id=g['name'], path=f'{A}/ground/images/{g["name"]}', camera=cam(g), x=x, y=y, z=0.0,
                heading=h, pitch=g['pitch'], roll=g['roll'], position_sd=5.0, heading_sd=15.0)


refs = [ph(g, g['x'], g['y'], g['heading']) for g in G if year(g) == 2022]
qs = [g for g in G if year(g) == 2023]
qs = [qs[i] for i in np.linspace(0, len(qs) - 1, N).astype(int)]
truth, photos = {}, []
for g in qs:
    h0 = (g['heading'] + rng.normal(0, 15)) % 360
    photos.append(ph(g, g['gps_x'], g['gps_y'], h0)); truth[g['name']] = (g['heading'], h0)
p = subprocess.run([sys.executable, '-m', 'photofootprint.auto.helper'], input=json.dumps(dict(references=refs, photos=photos)),
                   capture_output=True, text=True)
if p.returncode:
    sys.exit(p.stderr[-3000:])
R = json.loads(p.stdout)['results']
by = {}
for r in R:
    t, h0 = truth[r['id']]
    e = abs(wrap(r['heading'] - t)) if r.get('heading') is not None else None
    by.setdefault(r['verdict'], []).append(e)
print('start heading median', round(float(np.median([abs(wrap(h0 - t)) for t, h0 in truth.values()])), 1),
      '| seconds per photo', round(float(np.median([r.get('seconds', 0) for r in R])), 1))
for v, es in sorted(by.items()):
    es = [e for e in es if e is not None]
    s = f'median {np.median(es):.2f} | within 2 deg {np.mean(np.array(es) < 2):.0%} | wrong (>5 deg) {sum(e > 5 for e in es)}' if es else ''
    print(f'{v}: {len(by[v])} {s}')
