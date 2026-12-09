"""Mapillary photos for an area: metadata from the Mapillary API turned into photo records. No QGIS.

Mapillary reconstructs its photos with structure from motion (OpenSfM), so most photos come with a
corrected position (computed_geometry) and direction (computed_rotation, computed_compass_angle).
Those are used when present (heading_source 'sfm'); otherwise the uploader's compass and GPS
(heading_source 'exif'). Network access is passed in (get_json, get_bytes) so QGIS can use its own
network settings and tests can run offline.

Mapillary images are licensed CC BY-SA 4.0: anyone who publishes them must credit Mapillary and
the contributors and share alike. The importer writes that in each photo's notes. Contributor
user names are not requested.
"""

import math
import os
import urllib.parse
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np

from ..camera.intrinsics import DEFAULT_FOCAL_35MM
from . import sfm

API = "https://graph.mapillary.com/images"
FIELDS = ("id,captured_at,compass_angle,computed_compass_angle,geometry,computed_geometry,altitude,"
          "computed_altitude,computed_rotation,camera_type,camera_parameters,make,model,sequence,"
          "is_pano,width,height,thumb_2048_url")
LIMIT = 2000            # the API's most images per request; a full answer means the cell is split again
CELL_DEG = 0.005        # requests cover at most this many degrees a side (the API refuses large boxes)
MAX_DEPTH = 6
LICENCE_NOTE = "Mapillary image {id}, CC BY-SA 4.0 (credit Mapillary and its contributors)"


def cells(bbox, cell_deg=CELL_DEG):
    lon0, lat0, lon1, lat1 = bbox
    if lon1 <= lon0 or lat1 <= lat0:
        raise ValueError("empty area")
    n = max(1, math.ceil((lon1 - lon0) / cell_deg - 1e-9))
    m = max(1, math.ceil((lat1 - lat0) / cell_deg - 1e-9))
    for i in range(n):
        for j in range(m):
            yield (lon0 + i * cell_deg, lat0 + j * cell_deg,
                   min(lon1, lon0 + (i + 1) * cell_deg), min(lat1, lat0 + (j + 1) * cell_deg))


def request_url(bbox) -> str:
    q = urllib.parse.urlencode({"fields": FIELDS, "bbox": ",".join(f"{v:.6f}" for v in bbox), "limit": LIMIT})
    return f"{API}?{q}"


def fetch(bbox, get_json: Callable[[str], dict], max_images: Optional[int] = None,
          is_canceled: Callable[[], bool] = lambda: False, progress: Callable[[float], None] = lambda p: None):
    """Image metadata in a lon/lat box (lon0, lat0, lon1, lat1): a list of the API's dicts, no repeats.
    get_json(url) returns the parsed answer; the caller adds the access token."""
    seen, out = set(), []
    todo = list(cells(bbox))

    def one(b, depth):
        if is_canceled() or (max_images and len(out) >= max_images):
            return
        data = get_json(request_url(b)).get("data", [])
        if len(data) >= LIMIT and depth < MAX_DEPTH:
            x0, y0, x1, y1 = b
            xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
            for q in ((x0, y0, xm, ym), (xm, y0, x1, ym), (x0, ym, xm, y1), (xm, ym, x1, y1)):
                one(q, depth + 1)
            return
        for d in data:
            if d.get("id") is not None and d["id"] not in seen:
                seen.add(d["id"])
                out.append(d)

    for k, b in enumerate(todo):
        one(b, 0)
        progress((k + 1) / len(todo))
    out.sort(key=lambda d: (str(d.get("sequence")), d.get("captured_at") or 0, str(d["id"])))
    return out[:max_images] if max_images else out


def _iso(ms) -> Optional[str]:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc).strftime("%Y:%m:%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def to_record(d: dict) -> Optional[dict]:
    """A photo layer row (lon/lat, not yet projected) from one API image, or None without a position.
    Width and height are the original image's; the caller scales them to the downloaded file."""
    geom = d.get("computed_geometry") or d.get("geometry")
    if not geom or not geom.get("coordinates"):
        return None
    lon, lat = (float(v) for v in geom["coordinates"][:2])
    computed = d.get("computed_geometry") is not None
    pano = bool(d.get("is_pano")) or d.get("camera_type") in ("spherical", "equirectangular")
    w, h = d.get("width"), d.get("height")
    notes = [LICENCE_NOTE.format(id=d["id"])]
    if d.get("sequence"):
        notes.append(f"sequence {d['sequence']}")
    heading, pitch, roll = None, 0.0, 0.0
    heading_source, pitch_source = "none", "default"
    if d.get("computed_rotation") is not None:
        h_, pitch, roll = sfm.matrix_to_angles(sfm.matrix_from_world_to_camera(sfm.rodrigues(d["computed_rotation"])))
        # 360 images too: OpenSfM's spherical camera puts its forward axis at the image's centre column
        heading, heading_source, pitch_source = h_, "sfm", "sfm"
    elif d.get("computed_compass_angle") is not None:
        heading, heading_source = float(d["computed_compass_angle"]) % 360.0, "sfm"
    elif d.get("compass_angle") is not None:
        heading, heading_source = float(d["compass_angle"]) % 360.0, "exif"
        notes.append("no reconstruction: uploader's compass and GPS")
    hfov = vfov = None
    fov_source = "default"
    if pano:
        hfov, vfov, fov_source = 360.0, 180.0, "360"
    else:
        params = d.get("camera_parameters") or []
        if params and params[0] and w and h and d.get("camera_type", "perspective") in ("perspective", "brown",
                                                                                        "fisheye", None):
            f = float(params[0]) * max(w, h)
            hfov = math.degrees(2 * math.atan(w / 2.0 / f))
            vfov = math.degrees(2 * math.atan(h / 2.0 / f))
            fov_source = "mapillary"
        elif w and h:
            hfov = math.degrees(2 * math.atan(36.0 / 2 / DEFAULT_FOCAL_35MM * (1.0 if w >= h else 24.0 / 36)))
            vfov = math.degrees(2 * math.atan(math.tan(math.radians(hfov) / 2) * h / w))
            notes.append(f"focal length assumed ({DEFAULT_FOCAL_35MM:g} mm equivalent)")
    alt = d.get("computed_altitude") if computed else d.get("altitude")
    return {
        "mapillary_id": str(d["id"]), "lon": lon, "lat": lat, "alt": alt,
        "datetime": _iso(d.get("captured_at")), "type": "360" if pano else "perspective",
        "width": w, "height": h, "heading": heading, "heading_source": heading_source,
        "pitch": pitch, "pitch_source": pitch_source, "roll": roll, "hfov": hfov, "vfov": vfov,
        "fov_source": fov_source, "make": d.get("make"), "model": d.get("model"),
        "position_source": "sfm" if computed else "gps", "thumb_url": d.get("thumb_2048_url"),
        "status": "ok" if heading is not None else "no_heading", "notes": notes,
    }


def jpeg_size(data: bytes) -> Optional[Tuple[int, int]]:
    """(width, height) from a JPEG's frame header, or None."""
    i = 2
    if data[:2] != b"\xff\xd8":
        return None
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            i += 1 if marker == 0xFF else 2
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            return w, h
        i += 2 + length
    return None


def save_thumb(rec: dict, folder: str, get_bytes: Callable[[str], bytes]) -> str:
    """Download the photo (2048 px wide) unless it is already there; set rec's path and size. Returns the
    path. The image keeps its field of view, so only width and height change."""
    path = os.path.join(folder, f"mly_{rec['mapillary_id']}.jpg")
    if not os.path.exists(path):
        if not rec.get("thumb_url"):
            raise ValueError("no image link from Mapillary")
        data = get_bytes(rec["thumb_url"])
        if not jpeg_size(data):
            raise ValueError("the download is not a JPEG image")
        tmp = path + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    with open(path, "rb") as fh:
        size = jpeg_size(fh.read(262144))
    if size:
        rec["width"], rec["height"] = size
    rec["path"] = path
    return path
