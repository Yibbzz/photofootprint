"""Score an unreferenced COLMAP model placed on the map from the phones' GPS (the plugin's importer.sfm.align),
against egenioussBench ground truth; the phones' own GPS and compass are the baseline.
Usage: python -m bench.sfm_score POSES.json TXTDIR [TXTDIR...]"""
import json, math, sys
import numpy as np
from photofootprint.importer import sfm

poses = {r['image']: r for r in json.load(open(sys.argv[1])) if 'android' in r}
wrap = lambda a: (a + 180) % 360 - 180
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in poses.values()]))
gps = {sfm.match_key(k): (r['android']['x'], r['android']['y'], None) for k, r in poses.items()}
for d in sys.argv[2:]:
    rec = sfm.read_colmap(d)
    try:
        placed, al = sfm.align(rec, gps)
    except ValueError as e:
        print(d, 'not placed:', e); continue
    eh, ep, bh, bp = [], [], [], []
    for c in placed:
        r = next((poses[k] for k in poses if sfm.match_key(k) == sfm.match_key(c.name)), None)
        if r is None:
            continue
        g, an = r['gt'], r['android']
        h = c.angles()[0]
        eh.append(abs(wrap(h - g['heading']))); ep.append(math.hypot(c.x - g['x'], c.y - g['y']))
        bh.append(abs(wrap(an['heading'] - OFF - g['heading']))); bp.append(math.hypot(an['x'] - g['x'], an['y'] - g['y']))
    eh, ep, bh, bp = map(np.array, (eh, ep, bh, bp))
    print(f'{d}: {len(eh)} photos placed (scale {al.scale:.3f}, fit rms {al.rms_m:.2f} m, {len(al.left_out)} GPS left out)')
    print(f'  heading: phone median {np.median(bh):.1f} p90 {np.percentile(bh, 90):.1f} -> SfM median {np.median(eh):.2f} '
          f'p90 {np.percentile(eh, 90):.2f} | within 2 deg {np.mean(eh < 2):.0%} | over 5 deg {int(np.sum(eh > 5))}')
    print(f'  position: phone median {np.median(bp):.2f} p90 {np.percentile(bp, 90):.2f} -> SfM median {np.median(ep):.2f} '
          f'p90 {np.percentile(ep, 90):.2f} m | within 2 m {np.mean(ep < 2):.0%}')
