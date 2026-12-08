"""Compass and GPS error of Mapillary images: uploader's values vs Mapillary's computed ones.

Computed values come from structure-from-motion and are themselves not perfect, so these are
errors relative to the reconstruction, an upper bound on what a phone gets wrong plus what SfM does.
Reports: heading error (median |e|, 68th and 90th percentiles, robust sd), position error, by camera
type and make; and whether heading error is shared within a sequence (spread within a sequence vs
across all; change between images by time gap), which is what "Apply to nearby photos" relies on.
Usage: python mapillary_errors.py images.jsonl OUT.json
"""
import json, math, sys
from collections import defaultdict

import numpy as np

R = 6371008.8


def wrap(a):
    return (a + 180.0) % 360.0 - 180.0


def dist_m(a, b):
    (lon0, lat0), (lon1, lat1) = a, b
    x = math.radians(lon1 - lon0) * math.cos(math.radians((lat0 + lat1) / 2)) * R
    y = math.radians(lat1 - lat0) * R
    return math.hypot(x, y)


def stats(v):
    v = np.abs(np.asarray(v, float))
    if len(v) == 0:
        return {"n": 0}
    return {"n": int(len(v)), "median": round(float(np.median(v)), 2), "p68": round(float(np.percentile(v, 68)), 2),
            "p90": round(float(np.percentile(v, 90)), 2), "p99": round(float(np.percentile(v, 99)), 2)}


rows = []
for line in open(sys.argv[1]):
    d = json.loads(line)
    if d.get("compass_angle") is None or d.get("computed_compass_angle") is None:
        continue
    if not d.get("geometry") or not d.get("computed_geometry"):
        continue
    rows.append(dict(
        id=d["id"], seq=d.get("sequence"), t=d.get("captured_at", 0) / 1000.0,
        pano=bool(d.get("is_pano")), ctype=d.get("camera_type") or "?",
        make=(d.get("make") or "?").strip().title() or "?",
        model=(d.get("model") or "?").strip(),
        eh=wrap(d["compass_angle"] - d["computed_compass_angle"]),
        ep=dist_m(d["geometry"]["coordinates"], d["computed_geometry"]["coordinates"]),
        year=__import__("time").gmtime(d.get("captured_at", 0) / 1000.0).tm_year))

out = {"images": len(rows)}
groups = {"all": rows, "perspective": [r for r in rows if not r["pano"]], "360": [r for r in rows if r["pano"]]}
by_make = defaultdict(list)
for r in rows:
    if not r["pano"]:
        by_make[r["make"]].append(r)
for k, v in sorted(by_make.items(), key=lambda kv: -len(kv[1]))[:8]:
    groups[f"make:{k}"] = v
out["heading_error_deg"] = {k: stats([r["eh"] for r in v]) for k, v in groups.items()}
out["position_error_m"] = {k: stats([r["ep"] for r in v]) for k, v in groups.items()}
out["sequences"] = len({r["seq"] for r in rows})

# shared error within sequences: compare an image's error with the previous image in its sequence
seqs = defaultdict(list)
for r in rows:
    if not r["pano"]:
        seqs[r["seq"]].append(r)
pairs = defaultdict(list)            # gap bucket -> |e_i - e_j|
within, overall = [], []
for s in seqs.values():
    if len(s) < 5:
        continue
    s.sort(key=lambda r: r["t"])
    e = np.array([r["eh"] for r in s])
    med = float(np.median(e))
    within.append(float(np.median(np.abs(e - med))))     # spread around the sequence's own offset
    overall.append(abs(med))                              # the sequence's shared offset
    for i in range(len(s)):
        for j in range(i + 1, min(len(s), i + 60)):
            gap = s[j]["t"] - s[i]["t"]
            b = ("<10 s" if gap < 10 else "10-60 s" if gap < 60 else "1-5 min" if gap < 300
                 else "5-10 min" if gap < 600 else None)
            if b:
                pairs[b].append(abs(wrap(s[i]["eh"] - s[j]["eh"])))
out["within_sequence"] = {
    "sequences_used": len(within),
    "median_abs_sequence_offset_deg": round(float(np.median(overall)), 2) if overall else None,
    "median_within_sequence_spread_deg": round(float(np.median(within)), 2) if within else None,
    "abs_change_between_images_by_gap_deg": {k: stats(v) for k, v in pairs.items()},
}
out["years"] = {str(y): sum(1 for r in rows if r["year"] == y) for y in sorted({r["year"] for r in rows})}
json.dump(out, open(sys.argv[2], "w"), indent=1)
print(json.dumps(out, indent=1))
