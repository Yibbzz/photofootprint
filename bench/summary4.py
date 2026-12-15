"""Summarise bench.run4: per K and map error, position/heading error of resection truth (median, p90, p95).
Usage: python -m bench.summary4 A.jsonl [B.jsonl ...]"""
import json, sys
import numpy as np
for path in sys.argv[1:]:
    rows = [json.loads(l) for l in open(path)]
    print(f"\n== {path.split('/')[-1]}: {len(set(r['i'] for r in rows))} photos")
    print(f"{'K':>2s} {'map m':>5s} {'n':>4s} {'fail':>5s} {'pos med/p90/p95 m':>20s} {'heading med/p90/p95 deg':>24s}")
    for K in sorted(set(r['K'] for r in rows)):
        for m in (0.2, 0.5, 1.0):
            R = [r for r in rows if r['K'] == K and r['map_m'] == m]
            ok = [r for r in R if 'err_pos' in r]
            if not ok: continue
            p = np.array([r['err_pos'] for r in ok]); h = np.array([r['err_heading'] for r in ok])
            q = lambda x: f"{np.median(x):5.2f}/{np.percentile(x, 90):5.2f}/{np.percentile(x, 95):5.2f}"
            print(f"{K:2d} {m:5.1f} {len(R):4d} {1 - len(ok) / len(R):5.0%} {q(p):>20s} {q(h):>24s}")
