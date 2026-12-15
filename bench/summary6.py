"""Summarise bench.run6 and tune the suspect rule. Rule: suspect = argmax leave-one-out misfit if it is
>= max(MIN, FACTOR x median of the others); the suspect is then dropped. Also compares with the older
drop-worst-full-residual rule. Usage: python -m bench.summary6 A.jsonl [B.jsonl ...]"""
import json, sys
import numpy as np
rows = [json.loads(l) for p in sys.argv[1:] for l in open(p)]
q = lambda x: f"{np.median(x):5.2f}/{np.percentile(x, 90):6.2f}"


def apply(r, mn, fac, key='loo'):
    if key == 'rest':   # drop the point whose removal leaves the best fit, if the fit improves by fac x
        rr = np.array([x['rest_rms'] for x in r['loo']]); k = int(np.argmin(rr))
        if r['rms'] >= mn and r['rms'] >= fac * max(rr[k], 1e-3):
            return k, r['loo'][k]['err_heading'], r['loo'][k]['err_pos']
        return None, r['err_heading'], r['err_pos']
    m = np.array([x['misfit'] for x in r['loo']]) if key == 'loo' else np.array(r['full_resid'])
    k = int(np.argmax(m)); others = np.median(np.delete(m, k))
    if m[k] >= max(mn, fac * others):
        return k, r['loo'][k]['err_heading'], r['loo'][k]['err_pos']
    return None, r['err_heading'], r['err_pos']


print("Threshold sweep (all K): false alarm on clean; caught right point on near_miss / swap")
for mn in (1.0, 1.5, 2.0, 3.0):
    for fac in (3.0, 4.0, 6.0):
        s = []
        for case in ('clean', 'near_miss', 'swap'):
            R = [r for r in rows if r['case'] == case]
            res = [apply(r, mn, fac) for r in R]
            s.append(np.mean([k is not None for k, *_ in res]) if case == 'clean'
                     else np.mean([k == r['bad'] for (k, *_), r in zip(res, R)]))
        print(f"  min {mn:3.1f} factor {fac:3.0f}:  false alarm {s[0]:5.1%}   near_miss caught {s[1]:5.1%}   swap caught {s[2]:5.1%}")

print("\nRest-fit rule sweep: full RMS >= MIN deg and >= FACTOR x RMS without the point")
for mn in (0.3, 0.5, 0.8):
    for fac in (1.5, 2.0, 3.0):
        s = []
        for case in ('clean', 'near_miss', 'swap'):
            R = [r for r in rows if r['case'] == case]
            res = [apply(r, mn, fac, 'rest') for r in R]
            s.append(np.mean([k is not None for k, *_ in res]) if case == 'clean'
                     else np.mean([k == r['bad'] for (k, *_), r in zip(res, R)]))
        print(f"  min {mn:3.1f} factor {fac:3.1f}:  false alarm {s[0]:5.1%}   near_miss caught {s[1]:5.1%}   swap caught {s[2]:5.1%}")
print("\nBy case, share with full-solve camera move > 2 / 3 GPS sd (10 / 15 m):")
for case in ('clean', 'near_miss', 'swap'):
    R = [r for r in rows if r['case'] == case]
    print(f"  {case:9s} {np.mean([r['moved'] > 10 for r in R]):5.1%} {np.mean([r['moved'] > 15 for r in R]):5.1%}")

MN, FAC = 1.5, 4.0   # = correct.SUSPECT_MIN_DEG, SUSPECT_FACTOR
print(f"\nChosen rule (min {MN}, factor {FAC}) by K and case: heading med/p90, pos med/p90")
for K in sorted(set(r['K'] for r in rows)):
    for case in ('clean', 'near_miss', 'swap'):
        R = [r for r in rows if r['K'] == K and r['case'] == case]
        if not R: continue
        raw_h = [r['err_heading'] for r in R]; raw_p = [r['err_pos'] for r in R]
        res = [apply(r, MN, FAC) for r in R]
        old = [apply(r, 1.0, 3.0, key='full') for r in R]
        caught = np.mean([k == r['bad'] for (k, *_), r in zip(res, R)]) if case != 'clean' else np.mean([k is not None for k, *_ in res])
        oc = np.mean([k == r['bad'] for (k, *_), r in zip(old, R)]) if case != 'clean' else np.mean([k is not None for k, *_ in old])
        mv = np.mean([r['moved'] > 15 for r in R])
        print(f"K={K} {case:9s} n={len(R):4d}  raw h {q(raw_h)} p {q(raw_p)}  | checked h {q([x[1] for x in res])} "
              f"p {q([x[2] for x in res])}  {'flag' if case == 'clean' else 'caught'} {caught:4.0%} (old rule {oc:4.0%})  moved>15m {mv:4.0%}")
