"""Solve and score the points picked by eye for bench/egen_vlm_prep.py.
picks.json: {"<k>": [[u, v, E, N], ...]} with E/N in metres from the phone position (the map grid).
Usage: python -m bench.egen_vlm_solve OUTDIR DSM.tif"""
import json, math, os, sys
import numpy as np
from photofootprint.camera.correct import solve
from photofootprint.camera.model import PinholeCamera
from photofootprint.terrain.dem import Dem

outdir, dsm_p = sys.argv[1:3]
meta = json.load(open(os.path.join(outdir, 'meta.json')))['meta']
picks = json.load(open(os.path.join(outdir, 'picks.json')))
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
cam = PinholeCamera(960, 1280, 27.505 * PXMM, 12.7008 * PXMM, 16.8111 * PXMM)
D = Dem(dsm_p)
eh, ep = [], []
for m in meta:
    pts = picks.get(str(m['k']))
    if not pts:
        print(m['k'], 'no points'); continue
    win = D.window(m['x0'], m['y0'], 80)
    ring = [win.value_at(m['x0'] + dx, m['y0'] + dy) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
    zc = min(z for z in ring if z is not None and np.isfinite(z)) + 1.5
    pairs = []
    for u, v, e, n in pts:
        x, y = m['x0'] + e, m['y0'] + n
        z = win.value_at(x, y)
        if z is not None and np.isfinite(z):
            pairs.append((u, v, x, y, float(z)))
    psd = 5.0 if len(pairs) >= int(os.environ.get('POSMIN', '5')) else None
    c = solve(cam, (m['x0'], m['y0'], zc), m['heading0'], m['pitch0'], m['roll0'], pairs, position_sd=psd)
    g = m['gt']
    e_h = abs(wrap(c.heading - g['heading']))
    x, y = (c.x, c.y) if c.position_solved else (m['x0'], m['y0'])
    e_p = math.hypot(x - g['x'], y - g['y'])
    eh.append(e_h); ep.append(e_p)
    print(f"{m['k']:2d} points {len(pairs)} | start {m['start_err']:5.1f} deg -> {e_h:5.1f} deg | "
          f"position {math.hypot(m['x0'] - g['x'], m['y0'] - g['y']):.1f} -> {e_p:.1f} m | fit {c.rms_deg:.2f} deg")
if eh:
    eh = np.array(eh)
    print(f'photos {len(eh)} | heading median {np.median(eh):.1f} deg | within 2 deg {np.mean(eh < 2):.0%} | '
          f'within 5 deg {np.mean(eh < 5):.0%} | worst {eh.max():.1f} | position median {np.median(ep):.1f} m')
