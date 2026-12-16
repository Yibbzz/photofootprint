"""Open city model (LoD2, LGLN, CC BY 4.0) as the stand-in for a textured mesh: silhouette alignment on egenioussBench.

Each undistorted photo is labelled building / sky / other by SegFormer (ADE20K). Around the phone's GPS (+-SEARCH m)
the LoD2 buildings are rendered as 360 deg building masks (equirectangular, RES deg per pixel; mask union, so no
depth test is needed); the heading search slides the photo's labels around each panorama. The score is the balanced
agreement (building pixels on buildings, sky pixels off buildings); trees, cars and people are ignored. Camera height:
open DGM1 + 1.5 m. Pitch and roll: the phone's. Scored against the surveyed truth.
Usage: python -m bench.egen_lod2 POSES.json IMGDIR LOD2.gml DGM1.tif OUT.json [N]"""
import json, math, os, re, sys
import cv2
import numpy as np
from osgeo import gdal
from photofootprint.camera.model import rotation

poses_p, imgdir, gml_p, dgm_p, out = sys.argv[1:6]
N = int(sys.argv[6]) if len(sys.argv) > 6 else 40
SEARCH = float(os.environ.get('SEARCH', '10'))     # half-width of the position search, m
HSEARCH = float(os.environ.get('HSEARCH', '15'))   # half-width of the heading search, deg
RES = float(os.environ.get('RES', '0.2'))          # panorama deg per pixel
EL0, EL1 = -40.0, 80.0
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
F, CX, CY = 27.505 * PXMM, 12.7008 * PXMM, 16.8111 * PXMM
K = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])

rows = [r for r in json.load(open(poses_p)) if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
pick = [rows[i] for i in np.linspace(0, len(rows) - 1, N).astype(int)]

# --- LoD2 wall and roof polygons, densified to <= 0.5 m segments, near the walk
txt = open(gml_p, encoding='utf-8').read()
cx0 = np.mean([r['android']['x'] for r in pick]); cy0 = np.mean([r['android']['y'] for r in pick])
polys = []
for m in re.finditer(r'<bldg:(Wall|Roof)Surface\b.*?</bldg:\1Surface>', txt, re.S):
    for pl in re.findall(r'<gml:posList[^>]*>([^<]+)</gml:posList>', m.group(0)):
        v = np.array(pl.split(), float).reshape(-1, 3)
        if np.hypot(v[:, 0].mean() - cx0, v[:, 1].mean() - cy0) > 250:
            continue
        dense = []
        for a, b in zip(v[:-1], v[1:]):
            n = max(1, int(math.ceil(np.linalg.norm(b - a) / 0.5)))
            dense.append(a + (b - a) * np.arange(n)[:, None] / n)
        polys.append(np.vstack(dense))
del txt
lens = np.array([len(p) for p in polys]); starts = np.r_[0, np.cumsum(lens)[:-1]]
V = np.vstack(polys); pid = np.repeat(np.arange(len(polys)), lens)
print(f'{len(polys)} LoD2 wall/roof polygons within 250 m, {len(V)} vertices', flush=True)
W, H = int(round(360 / RES)), int(round((EL1 - EL0) / RES))


def panorama(x, y, z):
    d = V - (x, y, z)
    az = np.degrees(np.arctan2(d[:, 0], d[:, 1]))
    el = np.degrees(np.arctan2(d[:, 2], np.hypot(d[:, 0], d[:, 1])))
    az0 = az[starts][pid]
    az = az0 + wrap(az - az0)                           # unwrap each polygon about its first vertex
    span = np.maximum.reduceat(az, starts) - np.minimum.reduceat(az, starts)
    near = np.minimum.reduceat(np.hypot(d[:, 0], d[:, 1]), starts)
    u = az / RES; v = (EL1 - el) / RES
    img = np.zeros((H, W), np.uint8)
    pts = np.stack([u, v], 1) * 16
    keep = (span < 170) & (near > 0.5)
    lst = []
    for i in np.nonzero(keep)[0]:
        p = pts[starts[i]:starts[i] + lens[i]]
        for sh in (-W * 16, 0, W * 16):
            q = p + (sh, 0)
            if q[:, 0].max() >= 0 and q[:, 0].min() < W * 16:
                lst.append(q.astype(np.int32))
    for q in lst:
        cv2.fillPoly(img, [q], 1, shift=4)
    return img


# --- photo labels (SegFormer ADE20K): 1 building, 0 sky, -1 ignored
import torch
from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor
MODEL = os.environ.get('SEG', 'nvidia/segformer-b2-finetuned-ade-512-512')
proc = SegformerImageProcessor.from_pretrained(MODEL); seg = SegformerForSemanticSegmentation.from_pretrained(MODEL).eval()
lab = seg.config.label2id
BUILD = {lab[k] for k in ('wall', 'building', 'house', 'skyscraper', 'tower') if k in lab}
SKY = {lab['sky']}
dgm = gdal.Open(dgm_p); gt = dgm.GetGeoTransform(); dz = dgm.ReadAsArray().astype(float)
ground = lambda x, y: float(dz[int((y - gt[3]) / gt[5]), int((x - gt[0]) / gt[1])])
STEP = 8
uu, vv = np.meshgrid(np.arange(STEP / 2, 960, STEP), np.arange(STEP / 2, 1280, STEP))
ray = np.stack([uu - CX, np.full(uu.shape, F), CY - vv], -1).reshape(-1, 3)
ray /= np.linalg.norm(ray, axis=1, keepdims=True)
res = []
for k, r in enumerate(pick):
    an, g = r['android'], r['gt']
    im = cv2.imread(os.path.join(imgdir, r['image']))
    im = cv2.resize(im, (960, 1280), interpolation=cv2.INTER_AREA) if im.shape[1] != 960 else im
    im = cv2.undistort(im, K, DIST)
    with torch.no_grad():
        o = seg(**proc(images=cv2.cvtColor(im, cv2.COLOR_BGR2RGB), return_tensors='pt')).logits
    cls = torch.nn.functional.interpolate(o, size=(1280, 960), mode='bilinear').argmax(1)[0].numpy()
    c = cls[vv.astype(int), uu.astype(int)].ravel()
    label = np.where(np.isin(c, list(BUILD)), 1, np.where(np.isin(c, list(SKY)), 0, -1))
    d = ray @ rotation(0.0, an['pitch'], an['roll']).T
    az0 = np.degrees(np.arctan2(d[:, 0], d[:, 1])); el = np.degrees(np.arcsin(np.clip(d[:, 2], -1, 1)))
    ok = (label >= 0) & (el > EL0) & (el < EL1)
    az0, el, label = az0[ok], el[ok], label[ok]
    vi = np.clip(((EL1 - el) / RES).astype(int), 0, H - 1)
    nb, ns = max(1, (label == 1).sum()), max(1, (label == 0).sum())
    h0 = (an['heading'] - OFF) % 360
    hs = h0 + np.arange(-HSEARCH, HSEARCH + 1e-9, RES)
    ui = (((az0[None, :] + hs[:, None]) % 360) / RES).astype(int) % W

    def score(x, y):
        pan = panorama(x, y, ground(x, y) + 1.5)
        hit = pan[vi[None, :], ui]
        s = 0.5 * ((hit * (label == 1)).sum(1) / nb + ((1 - hit) * (label == 0)).sum(1) / ns)
        j = int(s.argmax()); return float(s[j]), float(hs[j] % 360)

    best = []
    for st, half, cx, cy in ((1.0, SEARCH, an['x'], an['y']), (0.25, 1.0, None, None)):
        if cx is None:
            cx, cy = best[0][1], best[0][2]
        for dx in np.arange(-half, half + 1e-9, st):
            for dy in np.arange(-half, half + 1e-9, st):
                s, h = score(cx + dx, cy + dy)
                best.append((s, cx + dx, cy + dy, h))
        best.sort(key=lambda t: -t[0])
    s, x, y, h = best[0]
    rival = max((t[0] for t in best if math.hypot(t[1] - x, t[2] - y) > 3), default=0.0)
    s_gps, h_gps = score(an['x'], an['y'])
    pan_t = panorama(g['x'], g['y'], g['z'])
    vt = np.clip(((EL1 - el) / RES).astype(int), 0, H - 1)
    sh_t = None
    d_t = ray @ rotation(g['heading'], g['pitch'], g['roll']).T
    az_t = np.degrees(np.arctan2(d_t[:, 0], d_t[:, 1])); el_t = np.degrees(np.arcsin(np.clip(d_t[:, 2], -1, 1)))
    hit_t = pan_t[np.clip(((EL1 - el_t[ok]) / RES).astype(int), 0, H - 1), ((az_t[ok] % 360) / RES).astype(int) % W]
    s_true = float(0.5 * ((hit_t * (label == 1)).sum() / nb + ((1 - hit_t) * (label == 0)).sum() / ns))
    if os.environ.get('DEBUG'):
        os.makedirs(os.environ['DEBUG'], exist_ok=True)
        allv = ray @ rotation(g['heading'], g['pitch'], g['roll']).T
        a2 = np.degrees(np.arctan2(allv[:, 0], allv[:, 1])); e2 = np.degrees(np.arcsin(np.clip(allv[:, 2], -1, 1)))
        m2 = pan_t[np.clip(((EL1 - e2) / RES).astype(int), 0, H - 1), ((a2 % 360) / RES).astype(int) % W].reshape(uu.shape)
        lab2 = np.where(np.isin(cls, list(BUILD)), 1, np.where(np.isin(cls, list(SKY)), 0, -1))
        small = cv2.resize(im, (uu.shape[1] * 4, uu.shape[0] * 4))
        tint = np.zeros_like(small); L2 = cv2.resize(lab2[::2, ::2].astype(np.int8), (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
        tint[L2 == 1] = (0, 0, 255); tint[L2 == 0] = (255, 128, 0)
        vis = cv2.addWeighted(small, 0.6, tint, 0.4, 0)
        M = cv2.resize(m2.astype(np.uint8) * 255, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
        cs, _ = cv2.findContours(M, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(vis, cs, -1, (0, 255, 0), 2)
        cv2.imwrite(os.path.join(os.environ['DEBUG'], f"{k:02d}_{r['image']}"), vis)
    q = dict(image=r['image'], score=s, score_true=s_true, rival=rival, margin=s - rival, n_build=int(nb), n_sky=int(ns),
             err_pos=math.hypot(x - g['x'], y - g['y']), err_pos_phone=math.hypot(an['x'] - g['x'], an['y'] - g['y']),
             err_h=abs(wrap(h - g['heading'])), err_h_phone=abs(wrap(h0 - g['heading'])),
             err_h_gpspos=abs(wrap(h_gps - g['heading'])))
    res.append(q)
    print(f"{k + 1}/{len(pick)} {r['image']}: pos {q['err_pos_phone']:.1f} -> {q['err_pos']:.1f} m, heading "
          f"{q['err_h_phone']:.1f} -> {q['err_h']:.2f} deg (at GPS position {q['err_h_gpspos']:.2f}), margin {q['margin']:.3f}, score best {s:.3f} vs true pose {s_true:.3f}", flush=True)
json.dump(res, open(out, 'w'), indent=1)
A = lambda k, sel=None: np.array([q[k] for q in res if sel is None or sel(q)])
med = lambda a: f'{np.median(a):.2f} (p90 {np.percentile(a, 90):.2f})'
conf = np.median(A('margin'))
print(f'\nLoD2 silhouette alignment, {len(res)} photos, search +-{SEARCH} m / +-{HSEARCH} deg:')
print(f"  phone:            position {med(A('err_pos_phone'))} m, heading {med(A('err_h_phone'))} deg")
print(f"  heading only (at GPS position): heading {med(A('err_h_gpspos'))} deg")
print(f"  position+heading: position {med(A('err_pos'))} m, within 1 m {np.mean(A('err_pos') < 1):.0%}, within 2 m "
      f"{np.mean(A('err_pos') < 2):.0%}; heading {med(A('err_h'))} deg")
print(f"  more confident half: position {med(A('err_pos', lambda q: q['margin'] >= conf))} m, "
      f"heading {med(A('err_h', lambda q: q['margin'] >= conf))} deg")
