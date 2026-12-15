"""Summarise bench.run5. Usage: python -m bench.summary5 A.jsonl [B.jsonl ...]"""
import json, sys
import numpy as np
rows = [json.loads(l) for p in sys.argv[1:] for l in open(p)]
q = lambda x: f"{np.median(x):5.2f}/{np.percentile(x, 90):6.2f}"
def line(label, R):
    if not R: return
    rec = [r['recall'] for r in R if 'recall' in r]
    print(f"{label:28s} n={len(R):4d}  heading {q([r['err_heading'] for r in R])}  pos {q([r['err_pos'] for r in R])}"
          + (f"  recall {np.mean(rec):.3f}" if rec else ""))
print(f"photos: {len(set((r['i'], 0) for r in rows))} (per file indices merged)")
line('phone (exif)', [r for r in rows if r['test'] == 'exif'])
print("\nA: click error (photo px, map m), K = 3 / 5 / 8; heading & pos med/p90")
for K in (3, 5, 8):
    for px in (2.0, 5.0, 10.0):
        for mm in (0.5, 1.0, 2.0):
            line(f"K={K} px={px:g} map={mm:g}m", [r for r in rows if r['test'] == 'A' and r['K'] == K and r['px'] == px and r['map_m'] == mm])
print("\nB: one wrong click among 5")
for wrong in (False, True):
    for mode in ('raw', 'check'):
        R = [r for r in rows if r['test'] == 'B' and r['wrong'] == wrong and r['mode'] == mode]
        line(f"{'wrong' if wrong else 'clean'} {mode}", R)
        if mode == 'check' and R:
            d = np.mean([r['dropped'] is not None for r in R])
            extra = f", right point dropped {np.mean([bool(r['caught']) for r in R]):.0%}" if wrong else ""
            print(f"{'':28s} a point was dropped in {d:.0%}{extra}")
print("\nC: focal length error, K = 5")
for e in (-0.2, -0.1, 0.1, 0.2):
    line(f"focal {e:+.0%}", [r for r in rows if r['test'] == 'C' and r['focal_err'] == e])
line("focal exact (A K=5 2px 0.5m)", [r for r in rows if r['test'] == 'A' and r['K'] == 5 and r['px'] == 2 and r['map_m'] == 0.5])
