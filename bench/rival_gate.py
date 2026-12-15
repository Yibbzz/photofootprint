"""Choose the rival ratio for search-all-round (no heading) from bench.egen_helper_check output.
Design on even rows, validate on odd rows. Wrong = heading error > 5 deg or position error > 5 m.
Usage: python -m bench.rival_gate helper_check_rival.json"""
import json, sys

rows = json.load(open(sys.argv[1]))['rows']
for r in rows:
    r['wrong'] = r['verdict'] != 'failed' and (r['err_h'] > 5 or r['err_pos'] > 5)
    r['good'] = r['verdict'] != 'failed' and not r['wrong']
halves = {'design': rows[0::2], 'validate': rows[1::2]}
print('photos', len(rows), '| verdicts', {v: sum(r['verdict'] == v for r in rows) for v in ('confident', 'unsure', 'failed')})
print('wrong answers (any verdict):', sum(r['wrong'] for r in rows))
for r in rows:
    if r['wrong'] or (r['rival'] and r['n_inliers'] and r['n_inliers'] < 2.5 * r['rival']):
        print(f"  {'WRONG' if r['wrong'] else 'ok   '} {r['verdict']:9s} inliers {r['n_inliers']:5} rival {r['rival']:5} "
              f"share {r['share']:.2f} err {r.get('err_h', 0):6.1f} deg {r.get('err_pos', 0):5.1f} m")
print(f"{'ratio':>6} | {'design: confident good / wrong':>32} | {'validate: confident good / wrong':>34}")
for ratio in (1.0, 1.2, 1.5, 1.75, 2.0, 2.5, 3.0):
    cells = []
    for name, rr in halves.items():
        conf = [r for r in rr if r['verdict'] == 'confident' and not (r['rival'] and r['n_inliers'] < ratio * r['rival'])]
        cells.append(f"{sum(r['good'] for r in conf):3d} of {sum(r['good'] for r in rr):3d} / {sum(r['wrong'] for r in conf):2d}")
    print(f"{ratio:6.2f} | {cells[0]:>32} | {cells[1]:>34}")
