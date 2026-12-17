"""Building corners as evidence for single-photo LoD2 localisation (egenioussBench). Photo: levelled with the phone's
pitch/roll so world verticals are image columns; long near-vertical line segments (LSD) on building pixels give edge
bearings. Map: LoD2 footprint corners (turn > 20 deg) and party-wall joins (vertices shared by two buildings),
visible from the candidate (not behind a footprint), 3-50 m away, inside the field of view. Score per candidate: share
of predicted corners with an observed edge within SIG deg (weighted by edge length). Re-ranks the candidates saved by
bench.egen_single (cands), tuned on 40 validation photos, reported on the rest.
Usage: python -m bench.egen_corners RESULTS.json OUT.json   env SPLIT (val) MINLEN SIG"""
import json, math, os, re, sys
RES_IN, OUTF = sys.argv[1], sys.argv[2]
SPLIT = os.environ.get("SPLIT", "val")
sys.argv = [sys.argv[0], SPLIT, "/dev/null"]
src = open(os.path.join(os.path.dirname(__file__), "egen_single.py"), encoding="utf-8").read()
exec(src[:src.index("\n# ---------------- LoD2")])
import torch
from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor
MINLEN = float(os.environ.get("MINLEN", "0.2")); SIG = float(os.environ.get("SIG", "0.8"))
rows = [r for r in json.load(open(RES_IN))["rows"] if r.get("cands")]
# ---- LoD2 footprints: corners and joins, occlusion mask
txt = "".join(open(g, encoding="utf-8").read() for g in GMLS)
xs = [r["prior"]["x"] for r in rows]; ys = [r["prior"]["y"] for r in rows]
X0, X1, Y0, Y1 = min(xs) - 100, max(xs) + 100, min(ys) - 100, max(ys) + 100
G = 0.1
mask = np.zeros((int((Y1 - Y0) / G) + 1, int((X1 - X0) / G) + 1), np.uint8)
verts = []
for m in re.finditer(r"<bldg:GroundSurface\b.*?</bldg:GroundSurface>", txt, re.S):
    for pl in re.findall(r"<gml:posList[^>]*>([^<]+)</gml:posList>", m.group(0)):
        v = np.array(pl.split(), float).reshape(-1, 3)[:, :2]
        if not (X0 < v[:, 0].mean() < X1 and Y0 < v[:, 1].mean() < Y1):
            continue
        q = np.stack([(v[:, 0] - X0) / G, (Y1 - v[:, 1]) / G], 1)
        cv2.fillPoly(mask, [np.round(q * 16).astype(np.int32)], 1, shift=4)
        P = v[:-1] if np.allclose(v[0], v[-1]) else v
        for i in range(len(P)):
            a, b, c = P[i - 1], P[i], P[(i + 1) % len(P)]
            t = abs(wrap(math.degrees(math.atan2(*(c - b)[::-1]) - math.atan2(*(b - a)[::-1]))))
            verts.append((b[0], b[1], t))
del txt
mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
V = np.array(verts)
key = np.round(V[:, :2] / 0.3).astype(np.int64); _, inv, cnt = np.unique(key[:, 0] * 10 ** 7 + key[:, 1], return_inverse=True, return_counts=True)
shared = cnt[inv] >= 2
keepv = (V[:, 2] > 20) | shared
CORN = np.unique(np.round(V[keepv, :2], 1), axis=0)
print(f"{len(CORN)} LoD2 corners/joins (of {len(V)} footprint vertices)", flush=True)


def visible_bearings(x, y, h, hfov):
    d = CORN - (x, y); r = np.hypot(d[:, 0], d[:, 1])
    az = np.degrees(np.arctan2(d[:, 0], d[:, 1])); rel = wrap(az - h)
    sel = (r > 3) & (r < 50) & (np.abs(rel) < hfov)
    out = []
    for (dx, dy), rr, a in zip(d[sel], r[sel], rel[sel]):
        t = np.linspace(0, 1, max(2, int(rr / 0.2)))[:-1] * (rr - 0.6) / rr   # stop 0.6 m short of the corner
        px, py = x + dx * t, y + dy * t
        j = ((px - X0) / G).astype(int); i = ((Y1 - py) / G).astype(int)
        ok = (i >= 0) & (i < mask.shape[0]) & (j >= 0) & (j < mask.shape[1])
        if not mask[i[ok], j[ok]].any():
            out.append(a)
    return np.array(out)


# ---- photo edges
dev = "cuda" if torch.cuda.is_available() else "cpu"
MODEL = "nvidia/segformer-b2-finetuned-ade-512-512"
proc = SegformerImageProcessor.from_pretrained(MODEL); seg = SegformerForSemanticSegmentation.from_pretrained(MODEL).eval().to(dev)
lab = seg.config.label2id; BUILD = [lab[k] for k in ("wall", "building", "house", "skyscraper", "tower") if k in lab]
lsd = cv2.createLineSegmentDetector()
WI, HI = 960, 1280
uu, vv = np.meshgrid(np.arange(WI, dtype=np.float32), np.arange(HI, dtype=np.float32))
HFOV = math.degrees(math.atan(max(CX, WI - CX) / F))


def edges(name, pitch, roll):
    im = cv2.imread(f"{Q}/{SPLIT}/{name}")
    im = cv2.resize(im, (WI, HI), interpolation=cv2.INTER_AREA) if im.shape[1] != WI else im
    im = cv2.undistort(im, K, DIST)
    ray = np.stack([(uu - CX) / F, np.ones_like(uu), (CY - vv) / F], -1)          # level camera rays
    c = ray @ rotation(0.0, pitch, roll)                                          # into the phone camera frame (R^T)
    mx = (F * c[..., 0] / c[..., 1] + CX).astype(np.float32); my = (CY - F * c[..., 2] / c[..., 1]).astype(np.float32)
    lev = cv2.remap(im, mx, my, cv2.INTER_LINEAR)
    with torch.no_grad():
        o = seg(**proc(images=cv2.cvtColor(lev, cv2.COLOR_BGR2RGB), return_tensors="pt").to(dev)).logits
    cls = torch.nn.functional.interpolate(o, size=(HI, WI), mode="bilinear").argmax(1)[0].cpu().numpy()
    bmask = cv2.dilate(np.isin(cls, BUILD).astype(np.uint8), np.ones((9, 9), np.uint8))
    L = lsd.detect(cv2.cvtColor(lev, cv2.COLOR_BGR2GRAY))[0]
    out = []
    if L is not None:
        for x1, y1, x2, y2 in L.reshape(-1, 4):
            ln = math.hypot(x2 - x1, y2 - y1)
            if ln < MINLEN * HI or abs(x2 - x1) > 0.05 * ln:
                continue
            s = np.linspace(0, 1, 9); px = (x1 + (x2 - x1) * s).astype(int); py = (y1 + (y2 - y1) * s).astype(int)
            ok = (px >= 0) & (px < WI) & (py >= 0) & (py < HI)
            if ok.sum() < 5 or bmask[py[ok], px[ok]].mean() < 0.6:
                continue
            out.append((math.degrees(math.atan(((x1 + x2) / 2 - CX) / F)), ln / HI))
    return np.array(out).reshape(-1, 2)


def cscore(obs, pred):
    if len(pred) == 0:
        return 0.0, 0
    if len(obs) == 0:
        return 0.0, len(pred)
    d = np.abs(pred[:, None] - obs[None, :, 0])
    w = np.exp(-0.5 * (d / SIG) ** 2) * np.minimum(1.0, obs[None, :, 1] / 0.4)
    return float(w.max(1).mean()), len(pred)


out = []
for i, r in enumerate(rows):
    n = r["image"]; pr = prior[n]
    E_ = edges(n, pr["pitch"], pr["roll"])
    for c in r["cands"]:
        c["corner"], c["ncorner"] = cscore(E_, visible_bearings(c["x"], c["y"], c["heading"], HFOV))
    t = truth.get(n)
    tc = cscore(E_, visible_bearings(t["x"], t["y"], t["heading"], HFOV)) if t else (None, None)
    out.append(dict(image=n, nedges=len(E_), cands=r["cands"], truth=t, truth_corner=tc[0], truth_ncorner=tc[1], prior=r["prior"]))
    if i % 50 == 0:
        print(f"{i}/{len(rows)}: {len(E_)} long vertical edges; truth corner score {tc[0]}", flush=True)
json.dump(dict(rows=out), open(OUTF, "w"))
print(f"edges per photo median {np.median([o['nedges'] for o in out]):.0f}")
