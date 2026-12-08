"""Ranking test on Mapillary (M4 target): does "Find photos" put the right photo in its top 3?

Truth: each image's pose computed by Mapillary's structure-from-motion (position and heading). For
random map spots, the truth ranking is the plugin's own find_photos() run with the computed poses;
the "right photo" is its first entry. Each scenario runs find_photos() with other poses:
  raw              phone GPS and compass (what the plugin gets from EXIF)
  heading_fixed    phone GPS, computed heading (a perfect heading correction)
  corrected_1pt    phone GPS, computed heading + N(0, 1.5 deg)   (one-point correction, M4)
  corrected_2pt    phone GPS, computed heading + N(0, 0.75 deg)  (two-point correction)
  gps_fixed        computed position, phone compass (how much is GPS, how much compass)
  solved_1pt       the plugin's solver from 1 control point, starting at the phone pose
  solved_3pt       the plugin's solver from 3 control points with position_sd = 5 m (moves position)
Control points for the solved scenarios: pixels in the lower two-thirds of the frame, cast at the
computed pose onto the DSM (5-300 m away), then clicked with 3 px (photo) and 0.3 m (map) of noise.
Metrics per scenario, over spots that at least one photo shows (truth):
  hit3     the right photo is in the top 3
  any3     at least one of the top 3 really shows the spot
  prec3    share of the top 3 that really show the spot
Pitch and roll are 0 in all scenarios (not recorded by most phones), so only heading and position
differ. Perspective images from 2019-2021 only (the DSM is from 2019-2020).
Usage: python mapillary_rank.py images.jsonl dsm.tif OUT.json [N_SPOTS] [MAX_RANGE]
"""
import json, math, sys, time

import numpy as np
from osgeo import gdal, osr

sys.path.insert(0, __file__.rsplit("/spike/", 1)[0])
from photofootprint.camera.attrs import CameraSetup          # noqa: E402
from photofootprint.camera.correct import solve                # noqa: E402
from photofootprint.camera.model import PinholeCamera, Pose, pixel_to_ray   # noqa: E402
from photofootprint.lookup.rank import camera_centre            # noqa: E402
from photofootprint.terrain.raycast import first_hit            # noqa: E402
from photofootprint.lookup.rank import PhotoAt, find_photos   # noqa: E402
from photofootprint.terrain.dem import Dem                    # noqa: E402

gdal.UseExceptions(); osr.UseExceptions()
images, dsm_path, out_path = sys.argv[1:4]
N_SPOTS = int(sys.argv[4]) if len(sys.argv) > 4 else 400
MAX_RANGE = float(sys.argv[5]) if len(sys.argv) > 5 else 80.0
rng = np.random.default_rng(20261208)

src = osr.SpatialReference(); src.ImportFromEPSG(4326); src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
dst = osr.SpatialReference(); dst.ImportFromEPSG(2193); dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
ct = osr.CoordinateTransformation(src, dst)


def nztm(lonlat):
    x, y, _ = ct.TransformPoint(*lonlat)
    return x, y


# grid convergence for the area (true north -> NZTM grid heading), as geo.true_north_offset does
ax, ay = nztm((174.778, -41.32)); bx, by = nztm((174.778, -41.319))
OFFSET = math.degrees(math.atan2(bx - ax, by - ay))

dem = Dem(dsm_path)
gt = dem.gt; W, H = dem.ds.RasterXSize, dem.ds.RasterYSize
x0, x1 = gt[0] + 150, gt[0] + W * gt[1] - 150
y1, y0 = gt[3] - 150, gt[3] + H * gt[5] + 150

photos = []
for line in open(images):
    d = json.loads(line)
    if d.get("is_pano") or not d.get("camera_parameters") or not d.get("width") or not d.get("height"):
        continue
    if d.get("compass_angle") is None or d.get("computed_compass_angle") is None:
        continue
    if not d.get("geometry") or not d.get("computed_geometry"):
        continue
    if time.gmtime(d["captured_at"] / 1000).tm_year not in (2019, 2020, 2021):
        continue
    f = d["camera_parameters"][0]
    if not 0.3 < f < 3.0:
        continue
    w, h = int(d["width"]), int(d["height"])
    cam = PinholeCamera(w, h, f * max(w, h))
    rx, ry = nztm(d["geometry"]["coordinates"]); tx, ty = nztm(d["computed_geometry"]["coordinates"])
    if not (x0 < tx < x1 and y0 < ty < y1):
        continue
    photos.append(dict(id=d["id"], cam=cam, raw=(rx, ry), true=(tx, ty),
                       h_raw=(d["compass_angle"] + OFFSET) % 360, h_true=(d["computed_compass_angle"] + OFFSET) % 360))
print(len(photos), "photos; grid convergence %.2f deg" % OFFSET, flush=True)
P_true = np.array([p["true"] for p in photos]); P_raw = np.array([p["raw"] for p in photos])
noise1 = rng.normal(0, 1.5, len(photos)); noise2 = rng.normal(0, 0.75, len(photos))
solved = {}     # (photo index, n points) -> (x, y, heading) or None


def solved_pose(i, npts):
    key = (i, npts)
    if key in solved:
        return solved[key]
    p = photos[i]; cam = p["cam"]; out = None
    try:
        win = dem.window(*p["true"], 310)
        ct_ = camera_centre(win, *p["true"], 1.6)
        cr_ = camera_centre(win, *p["raw"], 1.6)
        if ct_ is not None and cr_ is not None:
            prng = np.random.default_rng(int(p["id"]) % 2**32)
            pose = Pose(*ct_, p["h_true"], 0.0, 0.0)
            pairs = []
            for _ in range(40):
                u, v = prng.uniform(0.1, 0.9) * cam.width, prng.uniform(0.4, 0.95) * cam.height
                hit = first_hit(win, ct_, pixel_to_ray(cam, pose, u, v), 300.0)
                if hit is None or hit[1] < 5:
                    continue
                q = hit[0] + np.array([*prng.normal(0, 0.3, 2), 0.0])
                pairs.append((u + prng.normal(0, 3), v + prng.normal(0, 3), *q))
                if len(pairs) == npts:
                    break
            if len(pairs) == npts:
                c = solve(cam, cr_, p["h_raw"], 0.0, 0.0, pairs, position_sd=5.0 if npts >= 2 else None)
                out = (c.x, c.y, c.heading)
    except ValueError:
        out = None
    solved[key] = out
    return out


def setups(kind, idx):
    out = []
    for i in idx:
        p = photos[i]
        pos, hd = {
            "truth": (p["true"], p["h_true"]), "raw": (p["raw"], p["h_raw"]),
            "heading_fixed": (p["raw"], p["h_true"]),
            "corrected_1pt": (p["raw"], (p["h_true"] + noise1[i]) % 360),
            "corrected_2pt": (p["raw"], (p["h_true"] + noise2[i]) % 360),
            "gps_fixed": (p["true"], p["h_raw"]),
            "solved_1pt": None, "solved_3pt": None,
        }[kind] if not kind.startswith("solved") else (None, None)
        if kind.startswith("solved"):
            sp = solved_pose(i, 1 if kind == "solved_1pt" else 3)
            pos, hd = ((sp[0], sp[1]), sp[2]) if sp else (p["raw"], p["h_raw"])   # no points found: raw
        out.append(PhotoAt(i, CameraSetup(p["cam"], hd, 0.0, 0.0, 1.6, False), pos[0], pos[1]))
    return out


KINDS = ["raw", "heading_fixed", "corrected_1pt", "corrected_2pt", "gps_fixed", "solved_1pt", "solved_3pt"]
res = {k: {"hit3": 0, "any3": 0, "prec3": 0.0} for k in KINDS}
spots = 0; tries = 0; t0 = time.time()
while spots < N_SPOTS and tries < 50 * N_SPOTS:
    tries += 1
    i = rng.integers(len(photos))               # spots near where photos are: within range of one
    ang = rng.uniform(0, 2 * math.pi); r = MAX_RANGE * math.sqrt(rng.uniform(0.02, 1))
    sx, sy = P_true[i][0] + r * math.sin(ang), P_true[i][1] + r * math.cos(ang)
    if not (x0 < sx < x1 and y0 < sy < y1):
        continue
    near = np.nonzero((np.hypot(*(P_true - (sx, sy)).T) <= MAX_RANGE + 20) |
                      (np.hypot(*(P_raw - (sx, sy)).T) <= MAX_RANGE + 20))[0]
    try:
        win = dem.window(sx, sy, MAX_RANGE + 40)
    except ValueError:
        continue
    truth = find_photos(win, sx, sy, setups("truth", near), MAX_RANGE)
    if not truth:
        continue
    spots += 1
    right = truth[0].key; shows = {m.key for m in truth}
    for k in KINDS:
        top = [m.key for m in find_photos(win, sx, sy, setups(k, near), MAX_RANGE)[:3]]
        res[k]["hit3"] += right in top
        res[k]["any3"] += any(t in shows for t in top)
        res[k]["prec3"] += (sum(t in shows for t in top) / len(top)) if top else 0.0
    if spots % 50 == 0:
        print(spots, "spots,", round(time.time() - t0), "s", flush=True)

ok = [v for v in solved.values() if v is not None]
summary = {"spots": spots, "photos": len(photos), "max_range_m": MAX_RANGE,
           "solved_poses": len(solved), "solved_with_points": len(ok),
           "scenarios": {k: {m: round(100 * v / spots, 1) for m, v in r.items()} for k, r in res.items()}}
json.dump(summary, open(out_path, "w"), indent=1)
print(json.dumps(summary, indent=1))
