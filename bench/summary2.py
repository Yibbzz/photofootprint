"""Summarise bench.run2 output files: per file and method, applied share, heading/pitch/position errors (median,
p90) and footprint recall (mean; share of photos with recall < 0.5). Usage: python -m bench.summary2 A.jsonl [B.jsonl ...]"""
import json, sys
import numpy as np
M = ('truth', 'exif', 'skyline', 'pts1_random', 'pts3_random', 'pts3_near', 'pts3_far', 'pts3_spread', 'pts5_random')
for path in sys.argv[1:]:
    rows = [json.loads(l) for l in open(path)]
    if not rows: continue
    print(f"\n== {path.split('/')[-1]}: {len(set(r['i'] for r in rows))} photos, GPS sd {rows[0]['gps_sd']} m, "
          f"heading sd {rows[0]['heading_sd']} deg, median relief {np.median([r['relief'] for r in rows]):.0f} m")
    print(f"{'method':12s} {'applied':>7s} {'heading med/p90':>16s} {'pitch med':>9s} {'pos med':>8s} {'recall':>7s} {'rec<0.5':>8s}")
    for m in list(dict.fromkeys([r['method'] for r in rows])):
        R = [r for r in rows if r['method'] == m]
        if not R: continue
        e = lambda k: np.array([r[k] for r in R], float)
        rec = np.array([r['recall'] for r in R if r['recall'] is not None], float)
        ap = np.mean([r.get('applied', True) for r in R])
        print(f"{m:14s} {ap:7.0%} {np.median(e('err_heading')):7.2f}/{np.percentile(e('err_heading'), 90):6.2f}  "
              f"{np.median(e('err_pitch')):9.2f} {np.median(e('err_pos')):8.2f} {rec.mean():7.3f} {np.mean(rec < 0.5):8.0%}")
    A = [r for r in rows if r['method'] == 'skyline' and r.get('applied')]
    if A:
        print(f"skyline when applied: n={len(A)}, heading med {np.median([r['err_heading'] for r in A]):.2f}, "
              f"recall {np.mean([r['recall'] for r in A if r['recall'] is not None]):.3f}")
