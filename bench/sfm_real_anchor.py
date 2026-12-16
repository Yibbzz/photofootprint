"""Anchor the SfM block on real mesh auto-correct answers (confident only), not simulated ones.
The block is fitted to the anchors' corrected positions (2D similarity, one pass leaving out anchors more than
2 m off the fit), the turn also voted by the anchors' corrected headings; all photos scored against the truth.
Usage: python -m bench.sfm_real_anchor POSES.json TXTDIR HELPER_CHECK.json"""
import json, math, sys
import numpy as np
from photofootprint.importer import sfm

poses = {sfm.match_key(r['image']): r for r in json.load(open(sys.argv[1])) if 'android' in r}
wrap = lambda a: (a + 180) % 360 - 180
rec = sfm.read_colmap(sys.argv[2])
rows = [r for r in json.load(open(sys.argv[3]))['rows'] if r['verdict'] == 'confident']
gps = {k: (r['android']['x'], r['android']['y'], None) for k, r in poses.items()}
placed, _ = sfm.align(rec, gps)
by = {sfm.match_key(c.name): c for c in placed}
cams = [c for c in placed if sfm.match_key(c.name) in poses]
src_all = np.array([[c.x, c.y] for c in cams])
gt = np.array([[poses[sfm.match_key(c.name)]['gt'][k] for k in ('x', 'y')] for c in cams])
gh = np.array([poses[sfm.match_key(c.name)]['gt']['heading'] for c in cams])
h0 = np.array([c.angles()[0] for c in cams])
anc = [(by[sfm.match_key(r['id'])], r) for r in rows if sfm.match_key(r['id']) in by]
print(f'{len(anc)} confident anchors; their own errors: position median {np.median([r["err_pos"] for _, r in anc]):.2f} m, '
      f'heading median {np.median([r["err_h"] for _, r in anc]):.2f} deg')


def fit(sel):
    src = np.array([[c.x, c.y] for c, _ in sel]); dst = np.array([[r['x'], r['y']] for _, r in sel])
    a, b = sfm._fit_2d(src, dst)
    res = np.abs(a * (src[:, 0] + 1j * src[:, 1]) + b - (dst[:, 0] + 1j * dst[:, 1]))
    keep = res <= 2.0
    if keep.sum() >= 2 and not keep.all():
        a, b = sfm._fit_2d(src[keep], dst[keep])
    dturn = float(np.median([wrap(r['heading'] - c.angles()[0]) for c, r in sel]))
    w = a * (src_all[:, 0] + 1j * src_all[:, 1]) + b
    ep = np.abs(w - (gt[:, 0] + 1j * gt[:, 1]))
    eh = np.abs(wrap(h0 + dturn - gh))
    return np.median(ep), np.percentile(ep, 90), np.median(eh), np.percentile(eh, 90)


print(f'all {len(anc)} anchors: position median {fit(anc)[0]:.2f} p90 {fit(anc)[1]:.2f} m | heading median '
      f'{fit(anc)[2]:.2f} p90 {fit(anc)[3]:.2f} deg')
rng = np.random.default_rng(0)
for k in (3, 5):
    out = np.array([fit([anc[i] for i in rng.choice(len(anc), k, replace=False)]) for _ in range(200)])
    print(f'{k} anchors (200 random picks): position median {np.median(out[:, 0]):.2f} m (worst pick {out[:, 0].max():.2f}) | '
          f'heading median {np.median(out[:, 2]):.2f} deg (worst pick {out[:, 2].max():.2f})')
