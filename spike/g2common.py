"""Shared helpers for the Paper G review reruns (mapillary_rank2.py, mapillary_calibration2.py).

- device(make, model): phone / action / dash / other / unknown (same rules as paper/g_review_fixes.py).
- course_sequences(records): ids of sequences whose uploaded heading follows the GPS track (at least 60 %
  of interior images within 2 deg of the bearing from the previous to the next uploaded position).
- sfm_hpr(rotation, conv): heading, pitch, roll in the plugin's convention (camera/model.rotation: camera x
  right, y forward, z up; heading clockwise from grid north) from Mapillary's computed_rotation (OpenSfM:
  axis-angle, world -> camera, camera x right, y down, z forward; world east-north-up, true north).
- load_photos(...): the filtered photo list used by both scripts.
Environment for load_photos: YEARS (comma list), CONV_LONLAT (lon,lat for grid convergence), EPSG (2193),
PHONES_ONLY (1: phone makes, course-derived sequences dropped), CREATORS + CAP (max photos per contributor).
"""
import json, math, os, time
from collections import defaultdict

import numpy as np
from osgeo import osr

PHONE = ('samsung', 'oneplus', 'oneplu', 'huawei', 'honor', 'lg electronics', 'lge', 'google', 'xiaomi', 'lenovo',
         'motorola', 'nokia', 'hmd global', 'oppo', 'vivo', 'realme', 'fairphone', 'zte', 'htc', 'asus', 'sony mobile',
         'meizu', 'nothing')
ACTION = ('gopro', 'garmin', 'insta360', 'dji', 'sjcam', 'akaso', 'ricoh', 'arashi', 'kandao')
DASH = ('blackvue', 'nextbase', 'viofo', 'thinkware', 'tesla')


def device(make, model):
    mk = (make or '').strip().lower(); md = (model or '').strip().lower()
    if mk in ('', 'none'):
        return 'unknown'
    if mk == 'apple':
        return 'phone' if md.startswith('iphone') else 'other'
    if mk == 'unknown':
        return 'phone' if md == 'jolla' else 'unknown'
    if mk == 'sony':
        if md.startswith(('hdr-as', 'fdr-x')):
            return 'action'
        return 'other' if md.startswith(('dslr', 'ilce', 'nex', 'dsc')) else 'phone'
    if mk == 'xiaomi' and (md.startswith('yi') or ' yi' in md):
        return 'action'
    if mk.startswith(DASH):
        return 'dash'
    if mk.startswith(ACTION):
        return 'action'
    if mk.startswith(PHONE):
        return 'phone'
    return 'other'


def _dist(a, b):
    lon1, lat1 = map(math.radians, a[:2]); lon2, lat2 = map(math.radians, b[:2])
    return 6371008.8 * math.hypot((lon2 - lon1) * math.cos((lat1 + lat2) / 2), lat2 - lat1)


def _bearing(a, b):
    lon1, lat1 = map(math.radians, a[:2]); lon2, lat2 = map(math.radians, b[:2])
    return math.degrees(math.atan2((lon2 - lon1) * math.cos((lat1 + lat2) / 2), lat2 - lat1)) % 360


def course_sequences(records):
    seqs = defaultdict(list)
    for d in records:
        if d.get('geometry') and d.get('compass_angle') is not None:
            seqs[d.get('sequence')].append(d)
    out = set()
    for k, s in seqs.items():
        s.sort(key=lambda d: d.get('captured_at') or 0)
        like = []
        for i in range(1, len(s) - 1):
            a, m, b = s[i - 1]['geometry']['coordinates'], s[i]['geometry']['coordinates'], s[i + 1]['geometry']['coordinates']
            if _dist(a, m) < 2 or _dist(m, b) < 2:
                continue
            like.append(abs((s[i]['compass_angle'] - _bearing(a, b) + 180) % 360 - 180) < 2)
        if len(like) >= 5 and np.mean(like) >= 0.6:
            out.add(k)
    return out


def rodrigues(v):
    v = np.asarray(v, float); th = np.linalg.norm(v)
    if th < 1e-12:
        return np.eye(3)
    k = v / th; K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K


C_PLUGIN_TO_SFM = np.array([[1.0, 0, 0], [0, 0, -1.0], [0, 1.0, 0]])   # (right, fwd, up) -> (right, down, fwd)


def sfm_hpr(rotation, conv_deg):
    """(heading, pitch, roll) in degrees, heading relative to grid north (true heading + conv_deg)."""
    M = rodrigues(rotation).T @ C_PLUGIN_TO_SFM          # plugin camera -> world (true north)
    fwd = M @ np.array([0.0, 1.0, 0.0])
    h = math.degrees(math.atan2(fwd[0], fwd[1]))
    p = math.degrees(math.asin(max(-1.0, min(1.0, fwd[2]))))
    hr, pr = math.radians(h), math.radians(p)
    rz = np.array([[math.cos(hr), math.sin(hr), 0], [-math.sin(hr), math.cos(hr), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, math.cos(pr), -math.sin(pr)], [0, math.sin(pr), math.cos(pr)]])
    ry = (rz @ rx).T @ M
    r = math.degrees(math.atan2(ry[0, 2], ry[0, 0]))
    return (h + conv_deg) % 360, p, r


def load_photos(images, bounds, PinholeCamera, min_move_m=0.0):
    """Photos inside bounds (x0, x1, y0, y1 in the projected CRS) with raw and SfM poses."""
    years = tuple(int(y) for y in os.environ.get('YEARS', '2019,2020,2021').split(','))
    lon, lat = map(float, os.environ.get('CONV_LONLAT', '174.778,-41.32').split(','))
    s = osr.SpatialReference(); s.ImportFromEPSG(4326); s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    t = osr.SpatialReference(); t.ImportFromEPSG(int(os.environ.get('EPSG', '2193')))
    t.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(s, t)
    a, b = ct.TransformPoint(lon, lat), ct.TransformPoint(lon, lat + 0.001)
    conv = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1]))
    recs = [json.loads(l) for l in open(images)]
    phones_only = os.environ.get('PHONES_ONLY') == '1'
    course = course_sequences(recs) if phones_only else set()
    creator = {}
    if os.environ.get('CREATORS'):
        for l in open(os.environ['CREATORS']):
            d = json.loads(l); creator[d['id']] = (d.get('creator') or {}).get('id')
    x0, x1, y0, y1 = bounds
    photos, check = [], []
    for d in recs:
        if d.get('is_pano') or not d.get('camera_parameters') or not d.get('width') or not d.get('height'):
            continue
        if d.get('compass_angle') is None or d.get('computed_compass_angle') is None or not d.get('computed_rotation'):
            continue
        if not d.get('geometry') or not d.get('computed_geometry'):
            continue
        if time.gmtime(d['captured_at'] / 1000).tm_year not in years:
            continue
        dev = device(d.get('make'), d.get('model'))
        if phones_only and (dev != 'phone' or d.get('sequence') in course):
            continue
        f = d['camera_parameters'][0]
        if not 0.3 < f < 3.0:
            continue
        raw = ct.TransformPoint(*d['geometry']['coordinates'])[:2]
        true = ct.TransformPoint(*d['computed_geometry']['coordinates'])[:2]
        if not (x0 < true[0] < x1 and y0 < true[1] < y1):
            continue
        if math.hypot(raw[0] - true[0], raw[1] - true[1]) <= max(min_move_m, 0.01):
            continue        # SfM did not move the position: no independent position truth
        e = (d['compass_angle'] - d['computed_compass_angle'] + 180) % 360 - 180
        if abs(e) < 0.01:
            continue        # copied heading
        h, p, r = sfm_hpr(d['computed_rotation'], conv)
        check.append(abs((h - (d['computed_compass_angle'] + conv) + 180) % 360 - 180))
        w, hh = int(d['width']), int(d['height'])
        photos.append(dict(id=d['id'], seq=d.get('sequence'), who=creator.get(d['id']), dev=dev,
                           cam=PinholeCamera(w, hh, f * max(w, hh)), raw=raw, true=true,
                           h_raw=(d['compass_angle'] + conv) % 360, h_true=(d['computed_compass_angle'] + conv) % 360,
                           p_true=p, r_true=r, head_err=abs(e)))
    cap = int(os.environ.get('CAP', '0'))
    if cap:
        by = defaultdict(list)
        for p in photos:
            by[p['who']].append(p)
        crng = np.random.default_rng(1)
        photos = [q for v in by.values() for q in (v if len(v) <= cap else
                  [v[i] for i in sorted(crng.choice(len(v), cap, replace=False))])]
    info = dict(photos=len(photos), contributors=len({p['who'] for p in photos}), conv_deg=round(conv, 3),
                rotation_vs_compass_median_deg=round(float(np.median(check)), 3) if check else None,
                sfm_pitch_median_abs=round(float(np.median([abs(p['p_true']) for p in photos])), 2) if photos else None,
                sfm_roll_median_abs=round(float(np.median([abs(p['r_true']) for p in photos])), 2) if photos else None,
                heading_err_median=round(float(np.median([p['head_err'] for p in photos])), 2) if photos else None,
                heading_err_beyond45_pct=round(100 * float(np.mean([p['head_err'] > 45 for p in photos])), 1) if photos else None)
    return photos, conv, info
