"""Round 3, like-for-like: only photos where every point method applied. Mean recall, heading p90, pos median."""
import json, sys
import numpy as np
M = ('exif', 'pts3_random', 'pts3_far', 'pts3_mix', 'pts3_far_2step', 'pts3_mix_2step', 'pts5_random', 'pts5_mix')
for path in sys.argv[1:]:
    rows = [json.loads(l) for l in open(path)]
    by = {}
    for r in rows: by.setdefault(r['i'], {})[r['method']] = r
    ok = [d for d in by.values() if all(d.get(m, {}).get('applied', m == 'exif') for m in M[1:]) and d['exif']['recall'] is not None]
    print(f"\n== {path.split('/')[-1]}: {len(ok)} photos with all methods applied")
    for m in M:
        rec = np.array([d[m]['recall'] for d in ok]); h = np.array([d[m]['err_heading'] for d in ok])
        print(f"{m:15s} recall {rec.mean():.3f}  rec<0.5 {np.mean(rec < .5):4.0%}  heading p90 {np.percentile(h, 90):6.2f}  "
              f"pos med {np.median([d[m]['err_pos'] for d in ok]):5.2f}")
