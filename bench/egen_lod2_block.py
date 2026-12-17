"""Place the GPS-placed SfM block of egenioussBench on the open LoD2 city model (LGLN, CC BY 4.0) by silhouette
alignment pooled over photos: one rotation + shift for the whole block. Like bench.sfm_osm (2D outlines) but scored on
3D building silhouettes against SegFormer building/sky labels (see bench.egen_lod2 for the single-photo version).
Per fitting photo, scores are tabulated over a position grid and heading offsets around its block pose; the block
search sums them (bilinear in position) over a rotation/shift grid; a finer second pass refines. The correction is
applied to all photos of the block and scored against the surveyed truth.
Usage: python -m bench.egen_lod2_block POSES.json SFM_TXTDIR IMGDIR LOD2.gml DGM1.tif OUT.json [NFIT]"""
import json, math, os, re, sys
import cv2
import numpy as np
from osgeo import gdal
from photofootprint.camera.model import rotation
from photofootprint.importer import sfm

poses_p, d, imgdir, gml_p, dgm_p, out = sys.argv[1:7]
NFIT = int(sys.argv[7]) if len(sys.argv) > 7 else 40
RES = 0.2
EL0, EL1 = -40.0, 80.0
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
F, CX, CY = 27.505 * PXMM, 12.7008 * PXMM, 16.8111 * PXMM
K = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])

poses = {sfm.match_key(r['image']): r for r in json.load(open(poses_p)) if 'android' in r}
gps = {k: (r['android']['x'], r['android']['y'], None) for k, r in poses.items()}
rec = sfm.read_colmap(d)
placed, al = sfm.align(rec, gps)
cams = [c for c in placed if sfm.match_key(c.name) in poses]
cams.sort(key=lambda c: c.name)
SHIFT = int(os.environ.get('SHIFT', '0'))
fit = [cams[(i + SHIFT) % len(cams)] for i in np.linspace(0, len(cams) - 1, NFIT).astype(int)]
C0 = np.array([np.mean([c.x for c in cams]), np.mean([c.y for c in cams])])
print(f'{len(cams)} placed photos; fitting on {len(fit)}', flush=True)

txt = open(gml_p, encoding='utf-8').read()
polys = []
for m in re.finditer(r'<bldg:(Wall|Roof)Surface\b.*?</bldg:\1Surface>', txt, re.S):
    for pl in re.findall(r'<gml:posList[^>]*>([^<]+)</gml:posList>', m.group(0)):
        v = np.array(pl.split(), float).reshape(-1, 3)
        if np.hypot(v[:, 0].mean() - C0[0], v[:, 1].mean() - C0[1]) > 250:
            continue
        dense = []
        for a, b in zip(v[:-1], v[1:]):
            n = max(1, int(math.ceil(np.linalg.norm(b - a) / 0.5)))
            dense.append(a + (b - a) * np.arange(n)[:, None] / n)
        polys.append(np.vstack(dense))
del txt
lens = np.array([len(p) for p in polys]); starts = np.r_[0, np.cumsum(lens)[:-1]]
V = np.vstack(polys); pid = np.repeat(np.arange(len(polys)), lens)
W, H = int(round(360 / RES)), int(round((EL1 - EL0) / RES))
dgm = gdal.Open(dgm_p); gt = dgm.GetGeoTransform(); dz = dgm.ReadAsArray().astype(float)
ground = lambda x, y: float(dz[int((y - gt[3]) / gt[5]), int((x - gt[0]) / gt[1])])


def panorama(x, y):
    dd = V - (x, y, ground(x, y) + 1.5)
    az = np.degrees(np.arctan2(dd[:, 0], dd[:, 1]))
    el = np.degrees(np.arctan2(dd[:, 2], np.hypot(dd[:, 0], dd[:, 1])))
    az0 = az[starts][pid]; az = az0 + wrap(az - az0)
    span = np.maximum.reduceat(az, starts) - np.minimum.reduceat(az, starts)
    near = np.minimum.reduceat(np.hypot(dd[:, 0], dd[:, 1]), starts)
    pts = np.stack([az / RES, (EL1 - el) / RES], 1) * 16
    img = np.zeros((H, W), np.uint8)
    for i in np.nonzero((span < 170) & (near > 0.5))[0]:
        p = pts[starts[i]:starts[i] + lens[i]]
        for sh in (-W * 16, 0, W * 16):
            q = p + (sh, 0)
            if q[:, 0].max() >= 0 and q[:, 0].min() < W * 16:
                cv2.fillPoly(img, [q.astype(np.int32)], 1, shift=4)
    return img


import torch
from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor
MODEL = 'nvidia/segformer-b2-finetuned-ade-512-512'
proc = SegformerImageProcessor.from_pretrained(MODEL); seg = SegformerForSemanticSegmentation.from_pretrained(MODEL).eval()
lab = seg.config.label2id
BUILD = [lab[k] for k in ('wall', 'building', 'house', 'skyscraper', 'tower') if k in lab]; SKY = [lab['sky']]
STEP = 8
uu, vv = np.meshgrid(np.arange(STEP / 2, 960, STEP), np.arange(STEP / 2, 1280, STEP))
ray = np.stack([uu - CX, np.full(uu.shape, F), CY - vv], -1).reshape(-1, 3)
ray /= np.linalg.norm(ray, axis=1, keepdims=True)
HOFF = np.arange(-8, 8 + 1e-9, RES)                 # heading offsets tabulated around each photo's block heading


def labels(c):
    name = os.path.basename(c.name)
    im = cv2.imread(os.path.join(imgdir, name))
    im = cv2.resize(im, (960, 1280), interpolation=cv2.INTER_AREA) if im.shape[1] != 960 else im
    im = cv2.undistort(im, K, DIST)
    with torch.no_grad():
        o = seg(**proc(images=cv2.cvtColor(im, cv2.COLOR_BGR2RGB), return_tensors='pt')).logits
    cls = torch.nn.functional.interpolate(o, size=(1280, 960), mode='bilinear').argmax(1)[0].numpy()
    cc = cls[vv.astype(int), uu.astype(int)].ravel()
    lb = np.where(np.isin(cc, BUILD), 1, np.where(np.isin(cc, SKY), 0, -1))
    h, p, r = c.angles()
    dd = ray @ rotation(0.0, p, r).T
    az0 = np.degrees(np.arctan2(dd[:, 0], dd[:, 1])); el = np.degrees(np.arcsin(np.clip(dd[:, 2], -1, 1)))
    ok = (lb >= 0) & (el > EL0) & (el < EL1)
    az0, el, lb = az0[ok], el[ok], lb[ok]
    vi = np.clip(((EL1 - el) / RES).astype(int), 0, H - 1)
    ui = (((az0[None, :] + (h + HOFF)[:, None]) % 360) / RES).astype(int) % W
    return vi, ui, lb, max(1, (lb == 1).sum()), max(1, (lb == 0).sum())


def table(L, x0, y0, offs):
    vi, ui, lb, nb, ns = L
    T = np.zeros((len(offs), len(offs), len(HOFF)), np.float32)
    for a, dx in enumerate(offs):
        for b, dy in enumerate(offs):
            hit = panorama(x0 + dx, y0 + dy)[vi[None, :], ui]
            T[a, b] = 0.5 * ((hit * (lb == 1)).sum(1) / nb + ((1 - hit) * (lb == 0)).sum(1) / ns)
    return T


def block_search(tabs, offs, rots, sxs, sys_):
    """tabs[i]: (photo xy, grid centre xy, table). Returns best (rot deg, sx, sy, score)."""
    best = (-1, 0, 0, 0); env = np.full((len(sxs), len(sys_)), -np.inf)
    step = offs[1] - offs[0]
    for rot in rots:
        phi = -math.radians(rot)                      # heading turns clockwise; positions turn by -rot (math sense)
        R = np.array([[math.cos(phi), -math.sin(phi)], [math.sin(phi), math.cos(phi)]])
        hi = int(round((rot - HOFF[0]) / RES))
        if not 0 <= hi < len(HOFF):
            continue
        tot = np.zeros((len(sxs), len(sys_)))
        for p, g0, T in tabs:
            q = R @ (p - C0) + C0 - g0                # position relative to the table centre, before the shift
            fx = (q[0] + sxs[:, None] - offs[0]) / step; fy = (q[1] + sys_[None, :] - offs[0]) / step
            fx = np.broadcast_to(fx, tot.shape); fy = np.broadcast_to(fy, tot.shape)
            inside = (fx >= 0) & (fx <= len(offs) - 1) & (fy >= 0) & (fy <= len(offs) - 1)
            ix = np.clip(np.floor(fx).astype(int), 0, len(offs) - 2); iy = np.clip(np.floor(fy).astype(int), 0, len(offs) - 2)
            wx = np.clip(fx - ix, 0, 1); wy = np.clip(fy - iy, 0, 1)
            S = T[:, :, hi]
            val = (S[ix, iy] * (1 - wx) * (1 - wy) + S[ix + 1, iy] * wx * (1 - wy) + S[ix, iy + 1] * (1 - wx) * wy
                   + S[ix + 1, iy + 1] * wx * wy)
            tot += np.where(inside, val, 0.0)
        env = np.maximum(env, tot)
        j = np.unravel_index(tot.argmax(), tot.shape)
        if tot[j] > best[0]:
            best = (float(tot[j]), rot, float(sxs[j[0]]), float(sys_[j[1]]))
    # trust check: the best pose more than 3 m away in shift (any turn), and whether the answer sits on the search edge
    X, Y = np.meshgrid(sxs, sys_, indexing='ij')
    far = np.hypot(X - best[2], Y - best[3]) > 3.0
    rival = float(env[far].max()) if far.any() else -1.0
    edge = (min(abs(best[2] - sxs[0]), abs(best[2] - sxs[-1]), abs(best[3] - sys_[0]), abs(best[3] - sys_[-1])) < 0.6
            or min(abs(best[1] - rots[0]), abs(best[1] - rots[-1])) < 0.3)
    block_search.trust = dict(margin=(best[0] - rival) / max(1, len(tabs)), edge=bool(edge))
    return best


L = {c.name: labels(c) for c in fit}
print('labels done', flush=True)
offs1 = np.arange(-10, 10 + 1e-9, 1.0)
tabs = []
for k, c in enumerate(fit):
    tabs.append((np.array([c.x, c.y]), np.array([c.x, c.y]), table(L[c.name], c.x, c.y, offs1)))
    if k % 10 == 9:
        print(f'coarse tables {k + 1}/{len(fit)}', flush=True)
sh1 = np.arange(-9, 9 + 1e-9, 0.25)
s1, rot1, sx1, sy1 = block_search(tabs, offs1, np.arange(-6, 6 + 1e-9, 0.2), sh1, sh1)
print(f'coarse: turn {rot1:+.1f} deg, shift ({sx1:+.2f}, {sy1:+.2f}) m, score {s1 / len(fit):.4f}', flush=True)
trust1 = dict(block_search.trust)
# split-half check: fit even- and odd-indexed photos alone; trust when the halves agree
hA = block_search(tabs[0::2], offs1, np.arange(-6, 6 + 1e-9, 0.2), sh1, sh1)
hB = block_search(tabs[1::2], offs1, np.arange(-6, 6 + 1e-9, 0.2), sh1, sh1)
trust1.update(half_turn=abs(hA[1] - hB[1]), half_shift=float(np.hypot(hA[2] - hB[2], hA[3] - hB[3])))
trust1['ok'] = (not trust1['edge']) and trust1['half_turn'] <= 1.0 and trust1['half_shift'] <= 1.5
print(f"split halves: turns {hA[1]:+.1f} / {hB[1]:+.1f} deg, shifts ({hA[2]:+.2f}, {hA[3]:+.2f}) / ({hB[2]:+.2f}, {hB[3]:+.2f}) m -> trusted {trust1['ok']}", flush=True)
print(f"trust: margin {trust1['margin']:.4f} per photo over the best pose >3 m away, on search edge: {trust1['edge']}", flush=True)


def moved(c, rot, sx, sy):
    phi = -math.radians(rot)
    R = np.array([[math.cos(phi), -math.sin(phi)], [math.sin(phi), math.cos(phi)]])
    return R @ (np.array([c.x, c.y]) - C0) + C0 + (sx, sy)


offs2 = np.arange(-1.5, 1.5 + 1e-9, 0.25)
tabs2 = []
for c in fit:
    g0 = moved(c, rot1, sx1, sy1)
    tabs2.append((np.array([c.x, c.y]), g0, table(L[c.name], *g0, offs2)))
fine = np.arange(-1.25, 1.25 + 1e-9, 0.05)
s2, rot, sx, sy = block_search(tabs2, offs2, np.arange(rot1 - 1, rot1 + 1 + 1e-9, 0.2), sx1 + fine, sy1 + fine)
print(f'fine: turn {rot:+.2f} deg, shift ({sx:+.2f}, {sy:+.2f}) m, score {s2 / len(fit):.4f}', flush=True)


def evaluate(apply, rot=0.0, sx=0.0, sy=0.0):
    eh, ep = [], []
    for c in cams:
        g = poses[sfm.match_key(c.name)]['gt']
        p = moved(c, rot, sx, sy) if apply else np.array([c.x, c.y]); h = c.angles()[0] + (rot if apply else 0.0)
        eh.append(abs(wrap(h - g['heading']))); ep.append(math.hypot(p[0] - g['x'], p[1] - g['y']))
    return np.array(eh), np.array(ep)


res = {}
for name, args in (('GPS only', (False,)), ('GPS + LoD2 coarse', (True, rot1, sx1, sy1)), ('GPS + LoD2 fine', (True, rot, sx, sy))):
    eh, ep = evaluate(*args)
    res[name] = dict(heading_med=float(np.median(eh)), heading_p90=float(np.percentile(eh, 90)),
                     pos_med=float(np.median(ep)), pos_p90=float(np.percentile(ep, 90)), within1=float(np.mean(ep < 1)))
    print(f'{name:18s}: heading median {np.median(eh):.2f} p90 {np.percentile(eh, 90):.2f} deg | position median '
          f'{np.median(ep):.2f} p90 {np.percentile(ep, 90):.2f} m | within 1 m {np.mean(ep < 1):.0%}')
res['correction'] = dict(turn=rot1, shift=[sx1, sy1], nfit=len(fit), trust=trust1)
json.dump(res, open(out, 'w'), indent=1)
