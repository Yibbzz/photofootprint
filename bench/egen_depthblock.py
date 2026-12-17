"""Block fit on facade depth (egenioussBench): the GPS-placed SfM block is moved by one turn + shift so that the
facade points of its photos (Metric3D v2 metric depth at SegFormer building pixels, lifted with each photo's block
rotation) fall on the outer walls of the LoD2 footprints. Score: mean truncated distance (outside: to the facade
line; inside: depth behind it, > 0.7 m counts as a miss), as bench.egen_single. No rendering: lookups only.
Compared with GPS alone and reported against the surveyed truth.
Usage: python -m bench.egen_depthblock OUT.json   env NFIT (photos used, 0 = all) PTS (points per photo) TRUNC"""
import json, math, os, re, sys, time
import cv2
import numpy as np
from photofootprint.importer import sfm

OUT = sys.argv[1]
NFIT = int(os.environ.get("NFIT", "0")); PTS = int(os.environ.get("PTS", "60")); TRUNC = float(os.environ.get("TRUNC", "2.0"))
E = os.path.expanduser("~/pf-data/egenious"); Q = f"{E}/egenioussBench/query_images"
GML = f"{E}/lgln/LoD2_32_603_5792_1_ni.gml"
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
F, CX, CY = 27.505 * PXMM, 12.7008 * PXMM, 16.8111 * PXMM
K = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])

poses = {sfm.match_key(r["image"]): r for r in json.load(open(f"{E}/pf/poses.json")) if "android" in r}
gps = {k: (r["android"]["x"], r["android"]["y"], None) for k, r in poses.items()}
rec = sfm.read_colmap(f"{E}/sfm/txt/0")
placed, al = sfm.align(rec, gps)
cams = sorted([c for c in placed if sfm.match_key(c.name) in poses], key=lambda c: c.name)
fit = cams if not NFIT else [cams[i] for i in np.linspace(0, len(cams) - 1, NFIT).astype(int)]
C0 = np.array([np.mean([c.x for c in cams]), np.mean([c.y for c in cams])])
print(f"{len(cams)} placed photos, fitting on {len(fit)}", flush=True)

# footprint cost field (as bench.egen_single)
txt = open(GML, encoding="utf-8").read()
X0, X1, Y0, Y1 = C0[0] - 400, C0[0] + 400, C0[1] - 400, C0[1] + 400
G = 0.1
mask = np.zeros((int((Y1 - Y0) / G) + 1, int((X1 - X0) / G) + 1), np.uint8)
for m in re.finditer(r"<bldg:GroundSurface\b.*?</bldg:GroundSurface>", txt, re.S):
    for pl in re.findall(r"<gml:posList[^>]*>([^<]+)</gml:posList>", m.group(0)):
        v = np.array(pl.split(), float).reshape(-1, 3)
        q = np.stack([(v[:, 0] - X0) / G, (Y1 - v[:, 1]) / G], 1)
        cv2.fillPoly(mask, [np.round(q * 16).astype(np.int32)], 1, shift=4)
del txt
mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
DOUT = cv2.distanceTransform((1 - mask).astype(np.uint8), cv2.DIST_L2, 5) * G
DIN = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5) * G
D = np.where(mask > 0, np.where(DIN > 0.7, TRUNC, DIN), np.minimum(DOUT, TRUNC)).astype(np.float32)


def dfield(px, py):
    j = ((px - X0) / G).astype(np.int32); i = ((Y1 - py) / G).astype(np.int32)
    ok = (i >= 0) & (i < D.shape[0]) & (j >= 0) & (j < D.shape[1])
    return np.where(ok, D[np.clip(i, 0, D.shape[0] - 1), np.clip(j, 0, D.shape[1] - 1)], TRUNC)


def rotm(deg):
    phi = -math.radians(deg); return np.array([[math.cos(phi), -math.sin(phi)], [math.sin(phi), math.cos(phi)]])


# facade points per photo, as world offsets from its camera at the block pose
import torch
from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor
dev = "cuda" if torch.cuda.is_available() else "cpu"
MODEL = "nvidia/segformer-b2-finetuned-ade-512-512"
proc = SegformerImageProcessor.from_pretrained(MODEL); seg = SegformerForSemanticSegmentation.from_pretrained(MODEL).eval().to(dev)
lab = seg.config.label2id
BUILD = [lab[k] for k in ("wall", "building", "house", "skyscraper", "tower") if k in lab]
depth = np.load(f"{E}/depth/val.npz")
uu, vv = np.meshgrid(np.arange(4, 960, 8), np.arange(4, 1280, 8))
RAY = np.stack([(uu - CX) / F, np.ones_like(uu, dtype=float), (CY - vv) / F], -1).reshape(-1, 3)
DI = (np.clip((vv / 4).astype(int), 0, 319), np.clip((uu / 4).astype(int), 0, 239))
rng = np.random.default_rng(0)
cam_xy, offsets = [], []
t0 = time.time()
true_xy = []; pid = []
for ci, c in enumerate(fit):
    name = os.path.basename(c.name)
    im = cv2.imread(f"{Q}/val/{name}")
    im = cv2.resize(im, (960, 1280), interpolation=cv2.INTER_AREA) if im.shape[1] != 960 else im
    im = cv2.undistort(im, K, DIST)
    with torch.no_grad():
        o = seg(**proc(images=cv2.cvtColor(im, cv2.COLOR_BGR2RGB), return_tensors="pt").to(dev)).logits
    cls = torch.nn.functional.interpolate(o, size=(1280, 960), mode="bilinear").argmax(1)[0].cpu().numpy()
    lb = np.isin(cls[vv, uu].ravel(), BUILD)
    dep = depth[name].astype(float)[DI].ravel()
    Pw = (RAY * dep[:, None]) @ np.asarray(c.matrix).T             # world-frame offsets at the block rotation
    ok = lb & (dep > 2) & (dep < 50) & (Pw[:, 2] < 12)
    Pw = Pw[ok][:, :2]
    if len(Pw) > PTS:
        Pw = Pw[rng.choice(len(Pw), PTS, replace=False)]
    g = poses[sfm.match_key(c.name)]["gt"]
    for o_ in Pw:
        cam_xy.append((c.x, c.y)); offsets.append(o_); pid.append(ci); true_xy.append((g["x"], g["y"], wrap(g["heading"] - c.angles()[0])))
cam_xy, offsets = np.array(cam_xy), np.array(offsets)
true_xy = np.array(true_xy); pid = np.array(pid)
if os.environ.get("ONWALL"):
    # facade points placed from the surveyed camera positions, offsets turned by each photo's true heading error
    P = np.array([true_xy[i, :2] + rotm(true_xy[i, 2]) @ offsets[i] for i in range(len(offsets))])
    d = dfield(P[:, 0], P[:, 1]); dist = np.linalg.norm(offsets, axis=1)
    for sc_ in (0.9, 1.0, 1.05, 1.1):
        Ps = np.array([true_xy[i, :2] + sc_ * (rotm(true_xy[i, 2]) @ offsets[i]) for i in range(len(offsets))])
        print(f"at truth, depth scale {sc_}: on wall (<0.5 m) {np.mean(dfield(Ps[:, 0], Ps[:, 1]) < 0.5) * 100:.0f} %", flush=True)
    print(f"point distance median {np.median(dist):.1f} m; mean truncated distance at truth {d.mean():.3f}", flush=True)
print(f"{len(offsets)} facade points from {len(fit)} photos ({time.time() - t0:.0f} s)", flush=True)


def search(rots, sxs, sys_):
    best = (np.inf, 0, 0, 0)
    GX, GY = np.meshgrid(sxs, sys_, indexing="ij"); GX, GY = GX.ravel(), GY.ravel()
    for r in rots:
        Rm = rotm(r)
        base = (Rm @ (cam_xy - C0).T).T + C0 + (Rm @ offsets.T).T          # point positions for this turn, no shift
        sc = np.empty(len(GX))
        for k in range(0, len(GX), 256):
            sc[k:k + 256] = dfield(base[None, :, 0] + GX[k:k + 256, None], base[None, :, 1] + GY[k:k + 256, None]).mean(1)
        j = int(np.argmin(sc))
        if sc[j] < best[0]:
            best = (float(sc[j]), float(r), float(GX[j]), float(GY[j]))
    return best


t0 = time.time()
s0 = search([0.0], np.array([0.0]), np.array([0.0]))[0]
b1 = search(np.arange(-6, 6 + 1e-9, 0.5), np.arange(-8, 8 + 1e-9, 0.5), np.arange(-8, 8 + 1e-9, 0.5))
b2 = search(np.arange(b1[1] - 0.5, b1[1] + 0.5 + 1e-9, 0.1), np.arange(b1[2] - 0.6, b1[2] + 0.6 + 1e-9, 0.1),
            np.arange(b1[3] - 0.6, b1[3] + 0.6 + 1e-9, 0.1))
print(f"score at GPS {s0:.3f} -> coarse {b1[0]:.3f} (turn {b1[1]:+.1f}, shift {b1[2]:+.1f},{b1[3]:+.1f}) -> fine {b2[0]:.3f} "
      f"(turn {b2[1]:+.2f} deg, shift {b2[2]:+.2f},{b2[3]:+.2f} m); search {time.time() - t0:.0f} s", flush=True)


def evaluate(rot, sx, sy):
    eh, ep = [], []
    for c in cams:
        g = poses[sfm.match_key(c.name)]["gt"]
        p = rotm(rot) @ (np.array([c.x, c.y]) - C0) + C0 + (sx, sy)
        eh.append(abs(wrap(c.angles()[0] + rot - g["heading"]))); ep.append(math.hypot(p[0] - g["x"], p[1] - g["y"]))
    return np.array(eh), np.array(ep)


res = {}
for name, args in (("GPS only", (0, 0, 0)), ("GPS + depth block", b2[1:])):
    eh, ep = evaluate(*args)
    res[name] = dict(heading_median=float(np.median(eh)), position_median=float(np.median(ep)), position_p90=float(np.percentile(ep, 90)),
                     within1=float(np.mean(ep < 1)))
    print(f"{name:18s}: heading median {np.median(eh):.2f} p90 {np.percentile(eh, 90):.2f} deg | position median {np.median(ep):.2f} "
          f"p90 {np.percentile(ep, 90):.2f} m | within 1 m {np.mean(ep < 1) * 100:.0f}%")
json.dump(dict(nfit=len(fit), points=len(offsets), correction=b2, results=res), open(OUT, "w"), indent=1)
