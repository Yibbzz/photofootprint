"""How many precisely located photos ('anchors') does an SfM block need? Anchors are k photos spread along the
block, given their true position plus noise (NOISE m, 1 sd per axis; the mesh auto-correct's typical error) and
their true heading plus noise (HNOISE deg). The block is fitted to them (2D similarity) and all photos are scored.
Usage: python -m bench.sfm_anchor POSES.json TXTDIR"""
import json, math, os, sys
import numpy as np
from photofootprint.importer import sfm

poses = {sfm.match_key(r['image']): r for r in json.load(open(sys.argv[1])) if 'android' in r}
NOISE = float(os.environ.get('NOISE', '0.5')); HNOISE = float(os.environ.get('HNOISE', '0.5'))
wrap = lambda a: (a + 180) % 360 - 180
rec = sfm.read_colmap(sys.argv[2])
gps = {k: (r['android']['x'], r['android']['y'], None) for k, r in poses.items()}
placed, _ = sfm.align(rec, gps)             # only to get map-frame headings; positions refitted below
cams = [c for c in placed if sfm.match_key(c.name) in poses]
cams.sort(key=lambda c: c.name)              # time order
src = np.array([[c.x, c.y] for c in cams])
gt = np.array([[poses[sfm.match_key(c.name)]['gt'][k] for k in ('x', 'y')] for c in cams])
gh = np.array([poses[sfm.match_key(c.name)]['gt']['heading'] for c in cams])
h0 = np.array([c.angles()[0] for c in cams])
for k in (2, 3, 5, 8, 12):
    eps, ehs = [], []
    for trial in range(50):
        rng = np.random.default_rng(trial)
        idx = np.linspace(0, len(cams) - 1, k).astype(int) + rng.integers(-5, 6, k)
        idx = np.clip(idx, 0, len(cams) - 1)
        dst = gt[idx] + rng.normal(0, NOISE, (k, 2))
        a, b = sfm._fit_2d(src[idx], dst)
        turn = -math.degrees(np.angle(a))
        # anchors' headings also vote on the turn (each anchor's heading error is HNOISE)
        hv = wrap(gh[idx] + rng.normal(0, HNOISE, k) - h0[idx])
        turn_h = float(np.median(hv))
        w = a * (src[:, 0] + 1j * src[:, 1]) + b
        eps.append(np.median(np.abs(w - (gt[:, 0] + 1j * gt[:, 1]))))
        ehs.append(np.median(np.abs(wrap(h0 + turn_h - gh))))
    print(f'{k:2d} anchors: position median {np.median(eps):.2f} m (worst trial {max(eps):.2f}) | '
          f'heading median {np.median(ehs):.2f} deg (worst trial {max(ehs):.2f})')
