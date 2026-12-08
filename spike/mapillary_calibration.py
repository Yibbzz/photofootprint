"""M5 calibration on Mapillary: does "P = 80 % likely" mean the photo shows the spot 80 % of the time?

For random map spots, every photo near the spot gets a probability from find_photos(samples=N) using
its phone pose (raw GPS and compass) and an uncertainty model; the outcome is whether it shows the
spot from Mapillary's computed pose (the same frame and line-of-sight test). Probabilities are binned
and compared with observed frequencies (reliability), with the Brier score; the ranking by
probability is compared with the recorded-pose-only ranking (right photo in top 3).
Models (heading_sd deg, position_sd m, p_gross):
  defaults   10, 8, 0.10   the plugin's defaults for raw EXIF
  measured   17, 3, 0.20   Wellington's medians (spike/MAPILLARY-FINDINGS.md), about 26 % beyond 45 deg
Usage: python mapillary_calibration.py images.jsonl dsm.tif OUT.json [N_SPOTS] [SAMPLES]
"""
import json, math, os, sys, time

import numpy as np
from osgeo import osr

sys.path.insert(0, __file__.rsplit("/spike/", 1)[0])
from photofootprint.camera.attrs import CameraSetup                     # noqa: E402
from photofootprint.camera.model import PinholeCamera                    # noqa: E402
from photofootprint.footprint.probable import PoseUncertainty            # noqa: E402
from photofootprint.lookup.rank import PhotoAt, find_photos              # noqa: E402
from photofootprint.terrain.dem import Dem                               # noqa: E402

osr.UseExceptions()
images, dsm_path, out_path = sys.argv[1:4]
N_SPOTS = int(sys.argv[4]) if len(sys.argv) > 4 else 300
SAMPLES = int(sys.argv[5]) if len(sys.argv) > 5 else 30
MAX_RANGE = 80.0
MODELS = {"defaults": PoseUncertainty(10.0, 8.0, 5.0, 0.10), "measured": PoseUncertainty(17.0, 3.0, 5.0, 0.20)}
if os.environ.get("CAL_MODELS"):    # JSON {name: [heading_sd, position_sd, pitch_sd, p_gross]}
    MODELS = {k: PoseUncertainty(*v) for k, v in json.loads(os.environ["CAL_MODELS"]).items()}
rng = np.random.default_rng(int(os.environ.get("CAL_SEED", 20261208)))

s_ = osr.SpatialReference(); s_.ImportFromEPSG(4326); s_.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
t_ = osr.SpatialReference(); t_.ImportFromEPSG(2193); t_.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
ct = osr.CoordinateTransformation(s_, t_)
a_, b_ = ct.TransformPoint(174.778, -41.32), ct.TransformPoint(174.778, -41.319)
OFFSET = math.degrees(math.atan2(b_[0] - a_[0], b_[1] - a_[1]))

dem = Dem(dsm_path)
gt = dem.gt; W, H = dem.ds.RasterXSize, dem.ds.RasterYSize
x0, x1 = gt[0] + 150, gt[0] + W * gt[1] - 150
y1, y0 = gt[3] - 150, gt[3] + H * gt[5] + 150

photos = []
for line in open(images):
    d = json.loads(line)
    if d.get("is_pano") or not d.get("camera_parameters") or not d.get("width"):
        continue
    if d.get("compass_angle") is None or d.get("computed_compass_angle") is None or not d.get("computed_geometry"):
        continue
    if time.gmtime(d["captured_at"] / 1000).tm_year not in (2019, 2020, 2021):
        continue
    f = d["camera_parameters"][0]
    if not 0.3 < f < 3.0:
        continue
    w, h = int(d["width"]), int(d["height"])
    raw = ct.TransformPoint(*d["geometry"]["coordinates"])[:2]
    true = ct.TransformPoint(*d["computed_geometry"]["coordinates"])[:2]
    if not (x0 < true[0] < x1 and y0 < true[1] < y1):
        continue
    if math.hypot(raw[0] - true[0], raw[1] - true[1]) < 0.3:
        continue     # SfM did not refine the position: no independent truth for it
    photos.append(dict(id=d["id"], cam=PinholeCamera(w, h, f * max(w, h)), raw=raw, true=true,
                       h_raw=(d["compass_angle"] + OFFSET) % 360, h_true=(d["computed_compass_angle"] + OFFSET) % 360))
P_raw = np.array([p["raw"] for p in photos]); P_true = np.array([p["true"] for p in photos])
print(len(photos), "photos", flush=True)


def at(i, kind, u=None):
    p = photos[i]
    pos, hd = (p["true"], p["h_true"]) if kind == "true" else (p["raw"], p["h_raw"])
    return PhotoAt(i, CameraSetup(p["cam"], hd, 0.0, 0.0, 1.6, False), pos[0], pos[1], u, p["id"])


pairs = {k: [] for k in MODELS}            # (probability, outcome)
rank = {k: [0, 0] for k in ["recorded"] + list(MODELS)}   # right photo in top 3 / spots
spots = tries = 0; t0 = time.time()
while spots < N_SPOTS and tries < 50 * N_SPOTS:
    tries += 1
    i = rng.integers(len(photos))
    ang = rng.uniform(0, 2 * math.pi); r = MAX_RANGE * math.sqrt(rng.uniform(0.02, 1))
    sx, sy = P_true[i][0] + r * math.sin(ang), P_true[i][1] + r * math.cos(ang)
    if not (x0 < sx < x1 and y0 < sy < y1):
        continue
    reach = MAX_RANGE + 30
    near = np.nonzero((np.hypot(*(P_true - (sx, sy)).T) <= reach) | (np.hypot(*(P_raw - (sx, sy)).T) <= reach))[0]
    try:
        win = dem.window(sx, sy, reach + 10)
    except ValueError:
        continue
    truth = find_photos(win, sx, sy, [at(j, "true") for j in near], MAX_RANGE)
    shows = {m.key for m in truth}
    if not shows:
        continue
    spots += 1
    right = truth[0].key
    rec = [m.key for m in find_photos(win, sx, sy, [at(j, "raw") for j in near], MAX_RANGE)[:3]]
    rank["recorded"][0] += right in rec; rank["recorded"][1] += 1
    for name, u in MODELS.items():
        found = find_photos(win, sx, sy, [at(j, "raw", u) for j in near], MAX_RANGE, samples=SAMPLES)
        prob = {m.key: m.probability for m in found}
        for j in near:
            pairs[name].append((prob.get(j, 0.0), j in shows))
        rank[name][0] += right in [m.key for m in found[:3]]; rank[name][1] += 1
    if spots % 25 == 0:
        print(spots, "spots", round(time.time() - t0), "s", flush=True)

out = {"photos": len(photos), "spots": spots, "samples": SAMPLES, "max_range_m": MAX_RANGE,
       "right_photo_top3_pct": {k: round(100 * a / max(b, 1), 1) for k, (a, b) in rank.items()}, "models": {}}
edges = [0.0, 1e-9, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0 + 1e-9]
for name, pr in pairs.items():
    p = np.array([a for a, _ in pr]); y = np.array([b for _, b in pr], float)
    bins = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p < hi)
        if m.sum():
            bins.append({"p_from": round(lo, 2), "p_to": round(min(hi, 1.0), 2), "n": int(m.sum()),
                         "mean_p": round(float(p[m].mean()), 3), "observed": round(float(y[m].mean()), 3)})
    clim = float(y.mean())
    out["models"][name] = {"pairs": len(pr), "base_rate": round(clim, 3),
                           "brier": round(float(np.mean((p - y) ** 2)), 4),
                           "brier_climatology": round(float(np.mean((clim - y) ** 2)), 4), "reliability": bins}
json.dump(out, open(out_path, "w"), indent=1)
print(json.dumps(out, indent=1))
