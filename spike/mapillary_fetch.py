"""Fetch Mapillary image metadata for a lon/lat box (test data for M4/M5, not part of the plugin).

For each image: raw compass and GPS from the uploader (compass_angle, geometry, altitude) and the
values Mapillary's structure-from-motion computed (computed_compass_angle, computed_geometry,
computed_altitude, computed_rotation), plus camera, time and sequence. The box is split into cells
small enough for the API; a full cell (2,000 images) is split again.

Token: MAPILLARY_TOKEN from the environment (never printed, sent as a header).
Images are CC BY-SA 4.0 (Mapillary); keep them and this data out of the repository.
Usage: python mapillary_fetch.py LON0 LAT0 LON1 LAT1 OUT.jsonl
"""
import json, os, sys, time, urllib.parse, urllib.request

FIELDS = ("id,captured_at,compass_angle,computed_compass_angle,geometry,computed_geometry,altitude,"
          "computed_altitude,computed_rotation,camera_type,camera_parameters,make,model,sequence,"
          "is_pano,width,height,quality_score")
API = "https://graph.mapillary.com/images"
LIMIT = 2000
CELL = 0.005   # degrees


def get(bbox, token):
    q = urllib.parse.urlencode({"fields": FIELDS, "bbox": ",".join(f"{v:.6f}" for v in bbox), "limit": LIMIT})
    req = urllib.request.Request(f"{API}?{q}", headers={"Authorization": f"OAuth {token}"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r).get("data", [])
        except Exception as e:     # rate limits and timeouts: back off
            if attempt == 4:
                raise RuntimeError(f"bbox {bbox}: {e}") from None
            time.sleep(5 * 2 ** attempt)


def cell(bbox, token, seen, out, depth=0):
    data = get(bbox, token)
    if len(data) >= LIMIT and depth < 6:
        x0, y0, x1, y1 = bbox; xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        for b in ((x0, y0, xm, ym), (xm, y0, x1, ym), (x0, ym, xm, y1), (xm, ym, x1, y1)):
            cell(b, token, seen, out, depth + 1)
        return
    for d in data:
        if d["id"] not in seen:
            seen.add(d["id"]); out.write(json.dumps(d) + "\n")


def main():
    lon0, lat0, lon1, lat1 = map(float, sys.argv[1:5])
    token = os.environ["MAPILLARY_TOKEN"]
    seen = set()
    with open(sys.argv[5], "w") as out:
        n = int((lon1 - lon0) / CELL + 0.999); m = int((lat1 - lat0) / CELL + 0.999)
        for i in range(n):
            for j in range(m):
                b = (lon0 + i * CELL, lat0 + j * CELL, min(lon1, lon0 + (i + 1) * CELL), min(lat1, lat0 + (j + 1) * CELL))
                cell(b, token, seen, out)
                out.flush()
            print(f"column {i + 1}/{n}: {len(seen)} images", flush=True)
    print("total", len(seen))


if __name__ == "__main__":
    main()
