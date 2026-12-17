"""Re-rank the single-photo LoD2 candidates (bench.egen_single output) by render-and-match with MINIMA-RoMa.

egen_single finds, per photo, 20 distinct candidate poses from facade depth + silhouettes; the right one is usually
among them (top 6 by its score: oracle about 0.75 m) but its score cannot tell candidates a few metres apart along a
street. Here each of the top K candidates is rendered from the open LoD2 model (bench.lod2render, textureless), the
photo is matched to the render with MINIMA-RoMa, the matches are lifted to 3D with the render and a PnP RANSAC counts
inliers. Reported on held-out validation photos (the 40 used to tune egen_single are skipped):
  current  : egen_single's pick (silhouette + depth score)
  inliers  : the candidate with most PnP inliers
  refined  : that candidate moved to its PnP pose when the move is under MAXMOVE m and 5 deg (else kept)
  hybrid   : candidates ranked by comb + W * inliers / 100 (W from env, default 1)
  oracle   : the best of the K (unreachable; shows the room left)
Camera height: open DGM1 + 1.5 m; pitch and roll: the phone's. Research use (egenioussBench CC BY-NC-SA 4.0).
Usage: python -m bench.egen_rerank SINGLE.json OUT.jsonl [N]   (env K=6, MAXMOVE=3, W=1)"""
import glob, json, math, os, sys, time
import numpy as np
from osgeo import gdal  # noqa: F401  (before torch)
import cv2
import torch
from PIL import Image
from photofootprint.camera.model import PinholeCamera, Pose
from photofootprint.terrain.dem import Dem
from bench.lod2render import LoD2Scene

single_p, out_p = sys.argv[1], sys.argv[2]
N = int(sys.argv[3]) if len(sys.argv) > 3 else 150
KC, MAXMOVE, WH = int(os.environ.get("K", "6")), float(os.environ.get("MAXMOVE", "3")), float(os.environ.get("W", "1"))
E = os.path.expanduser("~/pf-data/egenious"); Q = f"{E}/egenioussBench/query_images/val"
wrap = lambda a: (a + 180) % 360 - 180
dev = torch.device("cuda")
PXMM = 960 / 25.39996800000000121145
K0 = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])
S = 0.5; KH = K0 * np.array([[S], [S], [1]])
cam = PinholeCamera(480, 640, KH[0, 0], KH[0, 2], KH[1, 2])

R = json.load(open(single_p))["rows"]
tune = set(np.linspace(0, len(R) - 1, 40).astype(int).tolist())          # egen_single tuned its weights on these
held = [i for i in range(len(R)) if i not in tune and "cands" in R[i] and "truth" in R[i]]
pick = [held[i] for i in np.linspace(0, len(held) - 1, min(N, len(held))).astype(int)]
phone = {r["image"]: r["android"] for r in json.load(open(f"{E}/pf/poses.json")) if "android" in r}
print(f"{len(pick)} held-out photos, top {KC} candidates each", flush=True)

D = Dem(f"{E}/lgln/dgm1_mosaic.vrt")
scene = LoD2Scene(sorted(glob.glob(f"{E}/lgln/LoD2_32_60*_5792_1_ni.gml")),
                  (np.mean([R[i]["prior"]["x"] for i in pick]), np.mean([R[i]["prior"]["y"] for i in pick])), dev)
from romatch import roma_outdoor
_w = torch.load(os.path.expanduser("~/opt/minima/MINIMA/weights/minima_roma.pth"), map_location="cpu", weights_only=False)
roma = roma_outdoor(device=dev, weights=_w.get("state_dict", _w), coarse_res=420, upsample_res=(640, 480))


def ground(x, y):
    w = D.window(x, y, 20); z = w.value_at(x, y)
    return float(z) if z is not None and np.isfinite(z) else None


def score(img, pose):
    ref, hit = scene.render(cam, pose)
    with torch.no_grad():
        warp, cert = roma.match(Image.fromarray(img), Image.fromarray(ref), device=dev)
        m, c = roma.sample(warp, cert, num=1500)
        ka, kb = roma.to_pixel_coordinates(m, 640, 480, 640, 480)
    ka, kb = ka.cpu().numpy(), kb.cpu().numpy()
    X = hit[np.clip(kb[:, 1].astype(int), 0, 639), np.clip(kb[:, 0].astype(int), 0, 479)]
    ok = np.all(np.isfinite(X), axis=1)
    if ok.sum() < 12: return 0, None
    o = np.array([pose.x, pose.y, pose.z])                              # local origin for numerical stability
    good, rv, tv, inl = cv2.solvePnPRansac((X[ok] - o).astype(np.float64), ka[ok].astype(np.float64), KH, None,
                                           iterationsCount=1000, reprojectionError=4.0, flags=cv2.SOLVEPNP_EPNP)
    if not good or inl is None: return 0, None
    Rm, _ = cv2.Rodrigues(rv); C = (-Rm.T @ tv).ravel() + o
    fwd = Rm.T @ np.array([0, 0, 1.0])                                   # OpenCV camera z axis in the world
    return int(len(inl)), dict(x=float(C[0]), y=float(C[1]), heading=float(math.degrees(math.atan2(fwd[0], fwd[1])) % 360))


f = open(out_p, "w"); t0 = time.time()
for n, i in enumerate(pick):
    r = R[i]; an = phone[r["image"]]; t = r["truth"]
    img = cv2.cvtColor(cv2.imread(f"{Q}/{r['image']}"), cv2.COLOR_BGR2RGB)
    img = cv2.resize(cv2.undistort(cv2.resize(img, (960, 1280), interpolation=cv2.INTER_AREA) if img.shape[1] != 960 else img, K0, DIST),
                     (480, 640), interpolation=cv2.INTER_AREA)
    cands = sorted(r["cands"], key=lambda c: -c["comb"])[:KC]
    for c in cands:
        z = ground(c["x"], c["y"]); z = (z if z is not None else an["z"] - 1.5) + 1.5
        c["inl"], c["pnp"] = score(img, Pose(c["x"], c["y"], z, c["heading"], an["pitch"], an["roll"]))
    err = lambda p: (math.hypot(p["x"] - t["x"], p["y"] - t["y"]), abs(wrap(p["heading"] - t["heading"])))
    best = max(cands, key=lambda c: c["inl"])
    ref = best
    if best["pnp"] is not None:
        mv = math.hypot(best["pnp"]["x"] - best["x"], best["pnp"]["y"] - best["y"])
        if mv < MAXMOVE and abs(wrap(best["pnp"]["heading"] - best["heading"])) < 5: ref = best["pnp"]
    hyb = max(cands, key=lambda c: c["comb"] + WH * c["inl"] / 100)
    row = dict(image=r["image"], current=err(r["combined"]), inliers=err(best), refined=err(ref), hybrid=err(hyb),
               oracle=min((err(c) for c in cands), key=lambda e: e[0]), prior=err(r["prior"]),
               n_inl=[c["inl"] for c in cands])
    f.write(json.dumps(row) + "\n"); f.flush()
    if n % 10 == 0:
        print(f"{n}/{len(pick)} {time.time() - t0:.0f} s; current {row['current'][0]:.2f} -> inliers {row['inliers'][0]:.2f} m", flush=True)
f.close()

rows = [json.loads(l) for l in open(out_p)]
for k in ("prior", "current", "inliers", "refined", "hybrid", "oracle"):
    p = np.array([r[k][0] for r in rows]); h = np.array([r[k][1] for r in rows])
    b = [np.mean((p < a) & (h < d)) * 100 for a, d in ((0.5, 2), (2, 5), (5, 10))]
    print(f"{k:8s}: position median {np.median(p):.2f} (p90 {np.percentile(p, 90):.2f}) m, heading {np.median(h):.2f} deg | "
          f"0.5m,2deg / 2m,5deg / 5m,10deg: {b[0]:.0f} / {b[1]:.0f} / {b[2]:.0f} %")
