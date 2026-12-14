"""Summarise bench.run output: per method, median and 90th percentile errors, share applied.
Usage: python -m bench.summary OUT.jsonl"""
import json, sys
import numpy as np
rows = [json.loads(l) for l in open(sys.argv[1])]
print(f"{len(set(r['i'] for r in rows))} photos; GPS sd {rows[0]['gps_sd']} m, heading sd {rows[0]['heading_sd']} deg")
print(f"{'method':10s} {'applied':>8s} {'heading med/p90':>16s} {'pitch med/p90':>14s} {'pos m med/p90':>14s}")
for m in ('exif', 'skyline', 'points_1', 'points_2', 'points_3'):
    R = [r for r in rows if r['method'] == m]
    if not R: continue
    q = lambda k: (np.median([r[k] for r in R]), np.percentile([r[k] for r in R], 90))
    ap = np.mean([r.get('applied', True) for r in R])
    h, p, x = q('err_heading'), q('err_pitch'), q('err_pos')
    print(f'{m:10s} {ap:8.0%} {h[0]:7.2f}/{h[1]:6.2f}  {p[0]:6.2f}/{p[1]:6.2f}  {x[0]:6.2f}/{x[1]:6.2f}')
    if m == 'skyline':
        A = [r for r in R if r.get('applied')]
        if A:
            print(f"{'  applied':10s} {len(A):8d} {np.median([r['err_heading'] for r in A]):7.2f}/{np.percentile([r['err_heading'] for r in A], 90):6.2f}")
