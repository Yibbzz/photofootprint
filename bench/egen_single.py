"""Single-photo localisation on egenioussBench against the open LoD2 model only (no mesh, no other photos).

Prior: the phone's own GNSS position and orientation (pitch, roll; heading corrected by the compass bias measured on
the validation split). Evidence:
  1. facade points: Metric3D v2 metric depth (cached by tools/egen_depth.py) at pixels SegFormer labels building,
     lifted to 3D with the phone's pitch/roll, must fall on LoD2 walls: score = mean truncated distance to the
     nearest wall (2D distance field of the LoD2 wall footprints, 0.1 m);
  2. silhouette (bench.egen_lod2): building/sky agreement with the rendered LoD2 panorama, evaluated on the best
     depth candidates.
Search: heading +-HS deg, position +-PS m, depth scale 0.85-1.15; refined locally.
Usage: python -m bench.egen_single SPLIT OUT.json [N]   (SPLIT val: scored against the truth; test: poses written)"""
import glob, json, math, os, re, sys
import cv2
import numpy as np
from osgeo import gdal
from photofootprint.camera.model import rotation

SPLIT, OUT = sys.argv[1], sys.argv[2]
N = int(sys.argv[3]) if len(sys.argv) > 3 else 0
E = os.path.expanduser("~/pf-data/egenious")
Q = f"{E}/egenioussBench/query_images"
GMLS = sorted(glob.glob(f"{E}/lgln/LoD2_32_*_ni.gml")); DGMS = sorted(glob.glob(f"{E}/lgln/dgm1_32_*_ni_2019.tif"))
PS, HS = float(os.environ.get("PS", "12")), float(os.environ.get("HS", "15"))
TRUNC = float(os.environ.get("TRUNC", "2.0")); LAM = float(os.environ.get("LAM", "1.0"))
NCAND = int(os.environ.get("NCAND", "20"))
FOOT = os.environ.get("FOOT", "ground")
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
F, CX, CY = 27.505 * PXMM, 12.7008 * PXMM, 16.8111 * PXMM
K = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])


# ---------------- poses (same conversion as bench.egen_prep)
def quat(qw, qx, qy, qz):
    n = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz); qw, qx, qy, qz = qw / n, qx / n, qy / n, qz / n
    return np.array([[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
                     [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
                     [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]])


MF = {"opencv": np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]]), "opengl": np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])}


def read_poses(path):
    out = {}
    for line in open(path):
        if line.startswith("#") or not line.strip():
            continue
        t = line.replace(",", " ").split()
        if len(t) >= 8:
            out[t[0]] = [float(x) for x in t[1:8]]
    return out


def frame_of(P):
    sc = {}
    for fr, m in MF.items():
        for inv in (False, True):
            sc[(fr, inv)] = float(np.median([((quat(*v[:4]).T if inv else quat(*v[:4])) @ m)[2, 2] for v in P.values()]))
    return max(sc, key=sc.get)


def to_hpr(R):
    f = R[:, 1]; h = math.degrees(math.atan2(f[0], f[1])) % 360; p = math.degrees(math.asin(max(-1, min(1, f[2]))))
    Ry = rotation(h, p, 0.0).T @ R
    return h, p, math.degrees(math.atan2(Ry[0, 2], Ry[0, 0]))


def hpr_poses(P, fr):
    out = {}
    for k, v in P.items():
        R = quat(*v[:4]); R = R.T if fr[1] else R
        h, p, r = to_hpr(R @ MF[fr[0]])
        out[k] = dict(x=v[4], y=v[5], z=v[6], heading=h, pitch=p, roll=r)
    return out


van = read_poses(f"{Q}/val_android_poses.csv"); vgt = read_poses(f"{Q}/val_gt_poses.txt")
fa, fg = frame_of(van), frame_of(vgt)
VA, VG = hpr_poses(van, fa), hpr_poses(vgt, fg)
OFF = float(np.median([wrap(VA[k]["heading"] - VG[k]["heading"]) for k in VA if k in VG]))
if SPLIT == "val":
    prior, truth = VA, VG
    if os.environ.get("DIAG"):                                     # pitch/roll at the truth instead of the phone's
        prior = {k: dict(VA[k], pitch=VG[k]["pitch"], roll=VG[k]["roll"]) if os.environ.get("DIAG") == "gtpr" else VA[k] for k in VA}
else:
    prior, truth = hpr_poses(read_poses(f"{Q}/test_android_poses.csv"), fa), {}
names = sorted(prior)
if N:
    names = [names[i] for i in np.linspace(0, len(names) - 1, N).astype(int)]
print(f"{SPLIT}: {len(names)} photos; compass bias from val {OFF:+.2f} deg", flush=True)

# ---------------- LoD2: wall distance field + polygons for the silhouette renderer
txt = "".join(open(g, encoding="utf-8").read() for g in GMLS)
xs = [prior[n]["x"] for n in names]; ys = [prior[n]["y"] for n in names]
X0, X1, Y0, Y1 = min(xs) - 120, max(xs) + 120, min(ys) - 120, max(ys) + 120
G = 0.1
mask = np.zeros((int((Y1 - Y0) / G) + 1, int((X1 - X0) / G) + 1), np.uint8)
polys = []
for m in re.finditer(r"<bldg:(Wall|Roof|Ground)Surface\b.*?</bldg:\1Surface>", txt, re.S):
    for pl in re.findall(r"<gml:posList[^>]*>([^<]+)</gml:posList>", m.group(0)):
        v = np.array(pl.split(), float).reshape(-1, 3)
        if not (X0 < v[:, 0].mean() < X1 and Y0 < v[:, 1].mean() < Y1):
            continue
        if m.group(1) == "Ground" or (FOOT == "roof" and m.group(1) == "Roof"):   # footprints (walls, no overhang)
            q = np.stack([(v[:, 0] - X0) / G, (Y1 - v[:, 1]) / G], 1)
            cv2.fillPoly(mask, [np.round(q * 16).astype(np.int32)], 1, shift=4)
        if m.group(1) == "Ground":
            continue
        dense = []
        for a, b in zip(v[:-1], v[1:]):
            n = max(1, int(math.ceil(np.linalg.norm(b - a) / 0.5)))
            dense.append(a + (b - a) * np.arange(n)[:, None] / n)
        polys.append(np.vstack(dense))
del txt
mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))  # seal hairline gaps between roofs
DOUT = cv2.distanceTransform((1 - mask).astype(np.uint8), cv2.DIST_L2, 5) * G   # outside: distance to the facade line
DIN = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5) * G          # inside: depth behind the facade
INSIDE = mask.astype(bool)
# point cost: on the outer facade 0, in front of it its distance, behind it its depth (> 0.7 m counts as a miss)
D = np.where(INSIDE, np.where(DIN > 0.7, TRUNC, DIN), np.minimum(DOUT, TRUNC)).astype(np.float32)
lens = np.array([len(p) for p in polys]); starts = np.r_[0, np.cumsum(lens)[:-1]]
V = np.vstack(polys); pid = np.repeat(np.arange(len(polys)), lens)
RES, EL0, EL1 = 0.2, -40.0, 80.0
W, H = int(round(360 / RES)), int(round((EL1 - EL0) / RES))
dgm = gdal.BuildVRT("/vsimem/dgm.vrt", DGMS); gt = dgm.GetGeoTransform(); dz = dgm.ReadAsArray().astype(float)
ground = lambda x, y: float(dz[int((y - gt[3]) / gt[5]), int((x - gt[0]) / gt[1])])
print(f"LoD2: wall field {D.shape[1]}x{D.shape[0]} at {G} m, {len(polys)} polygons", flush=True)


def panorama(x, y):
    d = V - (x, y, ground(x, y) + 1.5)
    az = np.degrees(np.arctan2(d[:, 0], d[:, 1])); el = np.degrees(np.arctan2(d[:, 2], np.hypot(d[:, 0], d[:, 1])))
    az0 = az[starts][pid]; az = az0 + wrap(az - az0)
    span = np.maximum.reduceat(az, starts) - np.minimum.reduceat(az, starts)
    near = np.minimum.reduceat(np.hypot(d[:, 0], d[:, 1]), starts)
    pts = np.stack([az / RES, (EL1 - el) / RES], 1) * 16
    img = np.zeros((H, W), np.uint8)
    for i in np.nonzero((span < 170) & (near > 0.5))[0]:
        q0 = pts[starts[i]:starts[i] + lens[i]]
        for sh in (-W * 16, 0, W * 16):
            q = q0 + (sh, 0)
            if q[:, 0].max() >= 0 and q[:, 0].min() < W * 16:
                cv2.fillPoly(img, [q.astype(np.int32)], 1, shift=4)
    return img


def dfield(px, py):
    j = ((px - X0) / G).astype(np.int32); i = ((Y1 - py) / G).astype(np.int32)
    ok = (i >= 0) & (i < D.shape[0]) & (j >= 0) & (j < D.shape[1])
    return np.where(ok, D[np.clip(i, 0, D.shape[0] - 1), np.clip(j, 0, D.shape[1] - 1)], TRUNC)


# ---------------- photo evidence
import torch
from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor
dev = "cuda" if torch.cuda.is_available() else "cpu"
MODEL = "nvidia/segformer-b2-finetuned-ade-512-512"
proc = SegformerImageProcessor.from_pretrained(MODEL); seg = SegformerForSemanticSegmentation.from_pretrained(MODEL).eval().to(dev)
lab = seg.config.label2id
BUILD = [lab[k] for k in ("wall", "building", "house", "skyscraper", "tower") if k in lab]; SKY = [lab["sky"]]
depth = np.load(f"{E}/depth/{SPLIT}.npz")
STEP = 8
uu, vv = np.meshgrid(np.arange(STEP / 2, 960, STEP), np.arange(STEP / 2, 1280, STEP))
RAY = np.stack([(uu - CX) / F, np.ones_like(uu), (CY - vv) / F], -1).reshape(-1, 3)   # z-depth rays
DI = (np.clip((vv / 4).astype(int), 0, 319), np.clip((uu / 4).astype(int), 0, 239))


def evidence(name, p, r):
    im = cv2.imread(f"{Q}/{SPLIT}/{name}")
    im = cv2.resize(im, (960, 1280), interpolation=cv2.INTER_AREA) if im.shape[1] != 960 else im
    im = cv2.undistort(im, K, DIST)
    with torch.no_grad():
        o = seg(**proc(images=cv2.cvtColor(im, cv2.COLOR_BGR2RGB), return_tensors="pt").to(dev)).logits
    cls = torch.nn.functional.interpolate(o, size=(1280, 960), mode="bilinear").argmax(1)[0].cpu().numpy()
    cc = cls[vv.astype(int), uu.astype(int)].ravel()
    lb = np.where(np.isin(cc, BUILD), 1, np.where(np.isin(cc, SKY), 0, -1))
    dd = RAY @ rotation(0.0, p, r).T                               # heading-0 world frame, per unit z-depth
    dep = depth[name].astype(float)[DI].ravel()
    P = dd * dep[:, None]
    ok = (lb == 1) & (dep > 2) & (dep < 50) & (P[:, 2] < 12)
    pts = P[ok][:, :2]
    if len(pts) > 600:
        pts = pts[np.random.default_rng(0).choice(len(pts), 600, replace=False)]
    un = dd / np.linalg.norm(dd, axis=1, keepdims=True)
    az0 = np.degrees(np.arctan2(un[:, 0], un[:, 1])); el = np.degrees(np.arcsin(np.clip(un[:, 2], -1, 1)))
    k = (lb >= 0) & (el > EL0) & (el < EL1)
    return pts, (az0[k], el[k], lb[k])


def depth_scores(pts, x0, y0, h0, hs, ps, step, hstep, scales=(0.85, 1.0, 1.15)):
    """Mean truncated wall distance for every (heading, scale, x, y) on the grid; returns the array and axes."""
    H_ = np.arange(h0 - hs, h0 + hs + 1e-9, hstep); S_ = np.array(scales)
    gx = np.arange(-ps, ps + 1e-9, step)
    GX, GY = np.meshgrid(gx, gx, indexing="ij"); GX = GX.ravel() + x0; GY = GY.ravel() + y0
    out = np.empty((len(H_), len(S_), len(GX)), np.float32)
    for a, h in enumerate(H_):
        c, s = math.cos(math.radians(h)), math.sin(math.radians(h))
        rx = pts[:, 0] * c + pts[:, 1] * s; ry = -pts[:, 0] * s + pts[:, 1] * c
        for b, sc in enumerate(S_):
            out[a, b] = dfield(GX[:, None] + sc * rx[None, :], GY[:, None] + sc * ry[None, :]).mean(1)
    j = ((GX - X0) / G).astype(np.int32); i = ((Y1 - GY) / G).astype(np.int32)
    cam_in = INSIDE[np.clip(i, 0, INSIDE.shape[0] - 1), np.clip(j, 0, INSIDE.shape[1] - 1)]
    out[:, :, cam_in] = TRUNC                                      # the camera cannot stand inside a building
    return out, H_, S_, GX, GY


def sil_score(sil, x, y, h):
    az0, el, lb = sil
    img = panorama(x, y)
    hit = img[np.clip(((EL1 - el) / RES).astype(int), 0, H - 1), (((az0 + h) % 360) / RES).astype(int) % W]
    nb, ns = max(1, (lb == 1).sum()), max(1, (lb == 0).sum())
    return 0.5 * ((hit * (lb == 1)).sum() / nb + ((1 - hit) * (lb == 0)).sum() / ns)


res = []
for i, name in enumerate(names):
    pr = prior[name]; h0 = (pr["heading"] - OFF) % 360
    pts, sil = evidence(name, pr["pitch"], pr["roll"])
    row = dict(image=name, prior=dict(x=pr["x"], y=pr["y"], heading=h0), npts=len(pts))
    if len(pts) >= 30:
        sc, H_, S_, GX, GY = depth_scores(pts, pr["x"], pr["y"], h0, HS, PS, 0.5, 1.0)
        flat = sc.reshape(-1)
        order = np.argsort(flat)
        cands, seen = [], []
        for j in order:                                            # best distinct candidates (>2 m or >5 deg apart)
            a, b, g = np.unravel_index(j, sc.shape)
            c = (H_[a], S_[b], GX[g], GY[g], float(flat[j]))
            if all(math.hypot(c[2] - q[2], c[3] - q[3]) > 2 or abs(wrap(c[0] - q[0])) > 5 for q in cands):
                cands.append(c)
            if len(cands) >= NCAND:
                break
        refined = []
        for (h, s_, x, y, v) in cands:                             # local refinement of each candidate
            sc2, H2, S2, GX2, GY2 = depth_scores(pts, x, y, h, 1.0, 0.6, 0.1, 0.25)
            a, b, g = np.unravel_index(np.argmin(sc2), sc2.shape)
            refined.append(dict(heading=float(H2[a] % 360), scale=float(S2[b]), x=float(GX2[g]), y=float(GY2[g]),
                                dscore=float(sc2[a, b, g])))
        for c in refined:
            c["sil"] = float(sil_score(sil, c["x"], c["y"], c["heading"]))
            c["comb"] = c["sil"] - LAM * c["dscore"] / TRUNC
        for c in refined:
            c["dprior"] = math.hypot(c["x"] - pr["x"], c["y"] - pr["y"]); c["hprior"] = abs(wrap(c["heading"] - h0))
        row["cands"] = refined
        row["depth_only"] = min(refined, key=lambda c: c["dscore"])
        row["combined"] = max(refined, key=lambda c: c["comb"])
    if name in truth:
        row["truth"] = dict(x=truth[name]["x"], y=truth[name]["y"], heading=truth[name]["heading"])
        if len(pts) >= 30:
            st, *_ = depth_scores(pts, truth[name]["x"], truth[name]["y"], truth[name]["heading"], 0.0, 0.0, 1.0, 1.0)
            row["truth_dscore"] = float(st.min()); row["best_dscore"] = row["depth_only"]["dscore"]
            if os.environ.get("DIAG"):
                sc_ = np.arange(0.5, 1.61, 0.05)
                st2, H2, S2, GX2, GY2 = depth_scores(pts, truth[name]["x"], truth[name]["y"], truth[name]["heading"], 3.0, 3.0, 0.25, 0.5, sc_)
                a, b, g = np.unravel_index(np.argmin(st2), st2.shape)
                row["diag"] = dict(best_scale=float(S2[b]), dx=float(GX2[g] - truth[name]["x"]), dy=float(GY2[g] - truth[name]["y"]),
                                   dh=float(wrap(H2[a] - truth[name]["heading"])), score=float(st2[a, b, g]),
                                   score_s1=float(st2[:, np.argmin(abs(S2 - 1.0))].min()))
    res.append(row)
    if (i + 1) % 20 == 0:
        print(f"{i + 1}/{len(names)}", flush=True)
json.dump(dict(off=OFF, rows=res), open(OUT, "w"))


def report(key):
    eh, ep = [], []
    for r in res:
        if "truth" not in r:
            continue
        e = r.get(key, r["prior"]) if key != "prior" else r["prior"]
        eh.append(abs(wrap(e["heading"] - r["truth"]["heading"]))); ep.append(math.hypot(e["x"] - r["truth"]["x"], e["y"] - r["truth"]["y"]))
    if not eh:
        return
    eh, ep = np.array(eh), np.array(ep)
    b = [np.mean((ep < t) & (eh < a)) * 100 for t, a in ((0.5, 2), (2, 5), (5, 10))]
    print(f"{key:11s}: heading median {np.median(eh):.2f} deg | position median {np.median(ep):.2f} p90 "
          f"{np.percentile(ep, 90):.2f} m | 0.5m,2deg / 2m,5deg / 5m,10deg: {b[0]:.0f} / {b[1]:.0f} / {b[2]:.0f} %")


for k in ("prior", "depth_only", "combined"):
    report(k)
td = [(r["truth_dscore"], r["best_dscore"]) for r in res if "truth_dscore" in r]
if td:
    td = np.array(td)
    print(f"depth score at the truth {np.median(td[:, 0]):.3f} vs at the found pose {np.median(td[:, 1]):.3f} (median); "
          f"truth no worse than found in {np.mean(td[:, 0] <= td[:, 1] + 0.01) * 100:.0f} %")
dg = [r["diag"] for r in res if "diag" in r]
if dg:
    f = lambda k: np.array([d[k] for d in dg])
    print(f"near the truth (+-3 m, +-3 deg, scale 0.5-1.6): best scale median {np.median(f('best_scale')):.2f} "
          f"(IQR {np.percentile(f('best_scale'), 25):.2f}-{np.percentile(f('best_scale'), 75):.2f}); offset dx {np.median(f('dx')):+.2f} "
          f"dy {np.median(f('dy')):+.2f} m, |offset| {np.median(np.hypot(f('dx'), f('dy'))):.2f} m, dh {np.median(f('dh')):+.2f} deg; "
          f"score {np.median(f('score')):.3f} (at scale 1: {np.median(f('score_s1')):.3f})")
