"""How good is Mapillary's computed pose? Skyline check against the lidar surface model.

For each photo: from Mapillary's computed position and rotation, trace the skyline the DSM predicts
(the highest elevation angle of the surface along each image column's direction, out to 400 m), and
detect the skyline in the photo (per column, the first strong edge below a sky-coloured top). The
best horizontal and vertical shift between the two (degrees) is the pose's heading and pitch misfit;
the residual after the shift says whether the match is trustworthy.

Only "reliable" skyline columns are scored: the skyline point is a building (flat: DSM varies by
under ROUGH m within 1 m) or more than FAR m away. Nearby trees are skipped: lidar often places
canopy too low, and trees grow after the survey (seen in the pilot overlays).

A self-check: the heading implied by computed_rotation must agree with computed_compass_angle.
Thumbnails (1024 px) are downloaded to OUT_DIR, outside the repository (CC BY-SA 4.0, Mapillary).
Usage: python mapillary_skyline.py images.jsonl dsm.tif dem.tif OUT_DIR N [SEED]
"""
import json, math, os, sys, time, urllib.request

import numpy as np
from osgeo import gdal, osr

gdal.UseExceptions(); osr.UseExceptions()
images, dsm_path, dem_path, out_dir = sys.argv[1:5]
N = int(sys.argv[5]); SEED = int(sys.argv[6]) if len(sys.argv) > 6 else 1
# Search half-width in columns. Default 12 (about +-9-13 deg, wrapping columns: the run of 2026-12-08).
# SHIFT_COLS set: that half-width without wrapping, results to skyline_shift<N>.json (review of 2026-12-09).
WIDE = bool(os.environ.get("SHIFT_COLS"))
SHIFT = int(os.environ.get("SHIFT_COLS", "12"))
INLIER_DEG = float(os.environ.get("INLIER_DEG", "0.5"))   # wide search: columns within this agree
TOKEN = os.environ["MAPILLARY_TOKEN"]
os.makedirs(out_dir, exist_ok=True)
EYE = 1.8            # camera height above ground, metres (phones and car mounts, 1.5-2.2)
RANGE = 400.0
COLS = 96
FAR = 50.0
ROUGH = 0.4

src = osr.SpatialReference(); src.ImportFromEPSG(4326); src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
dst = osr.SpatialReference(); dst.ImportFromEPSG(2193); dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
ct = osr.CoordinateTransformation(src, dst)
ax, ay, _ = ct.TransformPoint(174.778, -41.32); bx, by, _ = ct.TransformPoint(174.778, -41.319)
CONV = math.atan2(bx - ax, by - ay)          # true north -> grid north, radians


class Grid:
    def __init__(self, path):
        d = gdal.Open(path); self.gt = d.GetGeoTransform()
        self.z = d.GetRasterBand(1).ReadAsArray().astype(np.float32)
        nd = d.GetRasterBand(1).GetNoDataValue()
        if nd is not None:
            self.z[self.z == nd] = np.nan

    def at(self, x, y):
        c = ((np.asarray(x) - self.gt[0]) / self.gt[1]).astype(int)
        r = ((np.asarray(y) - self.gt[3]) / self.gt[5]).astype(int)
        ok = (c >= 0) & (r >= 0) & (c < self.z.shape[1]) & (r < self.z.shape[0])
        out = np.full(c.shape, np.nan, np.float32)
        out[ok] = self.z[r[ok], c[ok]]
        return out


dsm, dem = Grid(dsm_path), Grid(dem_path)


def rodrigues(v):
    v = np.asarray(v, float); th = np.linalg.norm(v)
    if th < 1e-12:
        return np.eye(3)
    k = v / th; K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K


def predicted_skyline(R, f, w, h, x, y, zc):
    """Per column u: image row v of the DSM skyline, or nan (no surface above the camera's view)."""
    Rt = R.T                                    # camera -> world (ENU, true north)
    rot = np.array([[math.cos(CONV), math.sin(CONV), 0], [-math.sin(CONV), math.cos(CONV), 0], [0, 0, 1]])
    d = np.arange(3.0, RANGE, 1.0)
    us = (np.arange(COLS) + 0.5) * w / COLS
    vs = np.full(COLS, np.nan)
    reliable = np.zeros(COLS, bool)
    for i, u in enumerate(us):
        dirw = rot @ (Rt @ np.array([(u - w / 2) / f, 0.0, 1.0]))   # column's direction (grid)
        az = math.atan2(dirw[0], dirw[1])
        px, py = x + d * math.sin(az), y + d * math.cos(az)
        z = dsm.at(px, py)
        if np.isnan(z).mean() > 0.2:
            continue
        ang = np.arctan2(z - zc, d)
        k = int(np.nanargmax(ang)); el = ang[k]
        sx, sy = px[k], py[k]
        nb = dsm.at(np.array([sx + 1, sx - 1, sx, sx]), np.array([sy, sy, sy + 1, sy - 1]))
        flat = np.nanmax(np.abs(nb - z[k])) < ROUGH if not np.isnan(nb).all() else False
        reliable[i] = d[k] > FAR or flat
        # world point on that skyline, back into the camera
        pw = np.array([math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)])
        pc = R @ (rot.T @ pw)
        if pc[2] <= 0:
            continue
        vs[i] = h / 2 + f * pc[1] / pc[2]
    return us, vs, reliable


def observed_skyline(img):
    """Per column: first row from the top where the image stops being sky, or nan."""
    g = img.mean(axis=0) if img.ndim == 3 else img.astype(float)
    hh, ww = g.shape
    b = img[2].astype(float) if img.ndim == 3 else g
    r = img[0].astype(float) if img.ndim == 3 else g
    sky = (g > 120) & (b >= r - 10)                       # bright, not reddish: sky or cloud
    gy = np.abs(np.diff(g, axis=0))
    out = np.full(COLS, np.nan)
    for i in range(COLS):
        c0, c1 = int(i * ww / COLS), int((i + 1) * ww / COLS)
        col_sky = sky[:, c0:c1].mean(axis=1) > 0.8
        if not col_sky[:3].all():
            continue                                     # top of the column is not sky
        edge = gy[:, c0:c1].mean(axis=1)
        k = np.argmax(~col_sky)                           # first non-sky row
        if k == 0:
            continue
        lo, hi = max(k - 6, 0), min(k + 6, hh - 1)
        out[i] = lo + int(np.argmax(edge[lo:hi]))
    return out


def fetch_thumb(i):
    path = os.path.join(out_dir, f"{i}.jpg")
    if not os.path.exists(path):
        req = urllib.request.Request(f"https://graph.mapillary.com/{i}?fields=thumb_1024_url",
                                     headers={"Authorization": f"OAuth {TOKEN}"})
        url = json.load(urllib.request.urlopen(req, timeout=60))["thumb_1024_url"]
        urllib.request.urlretrieve(url, path)
    a = gdal.Open(path).ReadAsArray()
    return a


cands = []
for line in open(images):
    d = json.loads(line)
    if d.get("is_pano") or not d.get("computed_rotation") or not d.get("computed_geometry"):
        continue
    if time.gmtime(d["captured_at"] / 1000).tm_year not in (2019, 2020, 2021):
        continue
    if not d.get("camera_parameters") or not 0.4 < d["camera_parameters"][0] < 2.0:
        continue
    cands.append(d)
rng = np.random.default_rng(SEED)
rng.shuffle(cands)

rows = []
for d in cands:
    if len(rows) >= N:
        break
    x, y, _ = ct.TransformPoint(*d["computed_geometry"]["coordinates"])
    g = dem.at(np.array([x]), np.array([y]))[0]
    if np.isnan(g):
        continue
    R = rodrigues(d["computed_rotation"])
    axis = R.T @ np.array([0, 0, 1.0])
    head_rot = math.degrees(math.atan2(axis[0], axis[1])) % 360
    check = (head_rot - d["computed_compass_angle"] + 180) % 360 - 180
    try:
        img = fetch_thumb(d["id"])
    except Exception as e:
        print("skip", d["id"], e, flush=True); continue
    h, w = img.shape[-2:]
    f = d["camera_parameters"][0] * max(w, h)
    us, pv, rel = predicted_skyline(R, f, w, h, x, y, g + EYE)
    pv = np.where(rel, pv, np.nan)
    ov = observed_skyline(img)
    ok = ~np.isnan(pv) & ~np.isnan(ov)
    rec = {"id": d["id"], "rotation_vs_compass_deg": round(check, 2), "columns": int(ok.sum())}
    if ok.sum() >= 15:
        best = None
        for s in range(-SHIFT, SHIFT + 1):                 # horizontal shift in columns
            if WIDE:                                       # shift without wrapping columns round the frame
                a = np.full_like(pv, np.nan)
                if s >= 0:
                    a[s:] = pv[:len(pv) - s]
                else:
                    a[:s] = pv[-s:]
            else:
                a = np.roll(pv, s)
            m = ok & ~np.isnan(a)
            if m.sum() < 15:
                continue
            dv = np.median(ov[m] - a[m]); res = np.median(np.abs(ov[m] - a[m] - dv))
            if WIDE:   # score by agreeing columns, so a shift cannot win by shrinking the overlap
                tol = math.tan(math.radians(INLIER_DEG)) * f
                score = -int((np.abs(ov[m] - a[m] - dv) < tol).sum())
            else:
                score = res
            if best is None or score < best[4]:
                best = (s, dv, res, int(m.sum()), score)
        if best:
            s, dv, res, m, _ = best
            deg_px = math.degrees(math.atan(1 / f))
            rec.update(heading_misfit_deg=round(s * (w / COLS) * deg_px, 2),
                       pitch_misfit_deg=round(dv * deg_px, 2), residual_deg=round(res * deg_px, 2),
                       residual_unshifted_deg=round(float(np.median(np.abs(ov[ok] - pv[ok]))) * deg_px, 2),
                       matched_columns=m)
    rows.append(rec)
    print(json.dumps(rec), flush=True)

json.dump(rows, open(os.path.join(out_dir, f"skyline_shift{SHIFT}.json" if WIDE else "skyline.json"), "w"), indent=1)
good = [r for r in rows if "residual_deg" in r and r["residual_deg"] < 1.0]
print("photos", len(rows), "with a skyline", sum("residual_deg" in r for r in rows), "good match", len(good))
if good:
    for k in ("heading_misfit_deg", "pitch_misfit_deg", "residual_unshifted_deg"):
        v = np.abs([r[k] for r in good])
        print(k, "median %.2f  p68 %.2f  p90 %.2f" % (np.median(v), np.percentile(v, 68), np.percentile(v, 90)))
print("rotation vs computed compass, median abs %.2f deg" % np.median(np.abs([r["rotation_vs_compass_deg"] for r in rows])))
