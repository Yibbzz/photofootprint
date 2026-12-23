"""Camera poses from a structure-from-motion reconstruction (OpenSfM or COLMAP). NumPy only, no QGIS.

Structure from motion (SfM) works out where each photo was taken and which way it pointed from the
features it shares with overlapping photos. Its headings are far better than a phone compass, which
is why Mapillary's corrected headings come from it. This module reads the two common open-source
tools' outputs and turns each camera into the plugin's (position, heading, pitch, roll).

OpenSfM reconstruction.json with a reference_lla (in the file or a reference_lla.json beside it):
  the world frame is east-north-up metres around that latitude/longitude, so poses come out on the
  globe directly (OpenSfM fits the model to the photos' GPS and to "most photos are held upright").

COLMAP text models (cameras.txt and images.txt), or OpenSfM without a reference: the world frame is
  arbitrary. align() places it: "up" is the average of the cameras' up directions (photos are held
  roughly level on average), then a scale, turn and shift in the horizontal plane are fitted to the
  photos' GPS positions. A straight walk is enough for this, unlike a full 3D fit, which cannot tell
  how the model is rolled about the line of the walk.

Both tools use the same camera frame: x right, y down, z forward; a pose is the rotation R and
translation t taking world points into the camera (x_cam = R x_world + t), so the camera centre is
-R^T t. The plugin's camera frame is x right, y forward, z up (camera/model.py).
"""

import math
import os
import json
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

# plugin camera vector (right, forward, up) -> SfM camera vector (right, down, forward)
C_PLUGIN_TO_SFM = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])
MIN_ALIGN_PHOTOS = 3
MIN_SPREAD_M = 5.0          # matched photos must spread this far (rms from their centre) to fix scale and turn
OUTLIER_FACTOR = 3.0        # GPS fixes further than this times the median residual are left out of the fit


@dataclass
class SfmCamera:
    """One reconstructed photo. In a georeferenced model x, y, z are east, north, up metres around the
    reference; otherwise they are the model's own units until align() is applied."""
    name: str
    x: float
    y: float
    z: float
    matrix: np.ndarray          # plugin camera frame -> model world frame
    width: Optional[int] = None
    height: Optional[int] = None
    focal_px: Optional[float] = None    # None for 360 cameras
    is_360: bool = False

    def angles(self) -> Tuple[float, float, float]:
        """(heading, pitch, roll) in degrees, heading clockwise from the model's +y axis."""
        return matrix_to_angles(self.matrix)

    @property
    def hfov(self) -> Optional[float]:
        if self.is_360:
            return 360.0
        if not self.focal_px or not self.width:
            return None
        return math.degrees(2 * math.atan(self.width / 2.0 / self.focal_px))


@dataclass
class Reconstruction:
    cameras: List[SfmCamera]
    reference: Optional[Tuple[float, float, float]] = None   # (lat, lon, alt) of the ENU origin
    source: str = ""

    @property
    def georeferenced(self) -> bool:
        return self.reference is not None


@dataclass
class Alignment:
    scale: float
    turn_deg: float             # model azimuth -> map azimuth, degrees clockwise
    used: int                   # photos the fit used
    left_out: List[str] = field(default_factory=list)   # names whose GPS disagreed and were left out
    rms_m: float = 0.0          # GPS residual of the photos used
    spread_m: float = 0.0       # rms distance of the photos used from their centre

    @property
    def heading_sd(self) -> float:
        """1-sd error of the fitted turn (degrees): GPS noise over the spread of the photos."""
        return math.degrees(self.rms_m / (self.spread_m * math.sqrt(max(self.used, 1))))


# --- rotations -------------------------------------------------------------------------------------

def rodrigues(v) -> np.ndarray:
    v = np.asarray(v, float)
    th = np.linalg.norm(v)
    if th < 1e-12:
        return np.eye(3)
    k = v / th
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(th) * K + (1 - math.cos(th)) * K @ K


def rotvec(R) -> np.ndarray:
    """Inverse of rodrigues (angle-axis vector of a rotation matrix)."""
    R = np.asarray(R, float)
    c = max(-1.0, min(1.0, (np.trace(R) - 1) / 2))
    th = math.acos(c)
    if th < 1e-9:
        return np.zeros(3)
    if th > math.pi - 1e-6:                     # 180 degrees: the axis is the eigenvector with eigenvalue 1
        vals, vecs = np.linalg.eig(R)
        k = np.real(vecs[:, int(np.argmin(np.abs(vals - 1)))])
        return th * k / np.linalg.norm(k)
    w = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    return th * w / (2 * math.sin(th))


def quat_to_matrix(qw, qx, qy, qz) -> np.ndarray:
    q = np.array([qw, qx, qy, qz], float)
    w, x, y, z = q / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def matrix_from_world_to_camera(R) -> np.ndarray:
    """Plugin camera -> world matrix from an SfM world -> camera rotation."""
    return np.asarray(R, float).T @ C_PLUGIN_TO_SFM


def matrix_to_angles(M) -> Tuple[float, float, float]:
    """(heading, pitch, roll) of a plugin camera -> world matrix (the inverse of model.rotation)."""
    M = np.asarray(M, float)
    fwd = M[:, 1]
    h = math.degrees(math.atan2(fwd[0], fwd[1]))
    p = math.degrees(math.asin(max(-1.0, min(1.0, fwd[2]))))
    hr, pr = math.radians(h), math.radians(p)
    rz = np.array([[math.cos(hr), math.sin(hr), 0], [-math.sin(hr), math.cos(hr), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, math.cos(pr), -math.sin(pr)], [0, math.sin(pr), math.cos(pr)]])
    ry = (rz @ rx).T @ M
    r = math.degrees(math.atan2(ry[0, 2], ry[0, 0]))
    return h % 360.0, p, r


# --- the globe -------------------------------------------------------------------------------------

_A = 6378137.0
_E2 = 6.69437999014e-3


def lla_to_ecef(lat, lon, alt):
    la, lo = math.radians(lat), math.radians(lon)
    n = _A / math.sqrt(1 - _E2 * math.sin(la) ** 2)
    return np.array([(n + alt) * math.cos(la) * math.cos(lo), (n + alt) * math.cos(la) * math.sin(lo),
                     (n * (1 - _E2) + alt) * math.sin(la)])


def _enu_axes(lat, lon):
    la, lo = math.radians(lat), math.radians(lon)
    e = np.array([-math.sin(lo), math.cos(lo), 0.0])
    n = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
    u = np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])
    return np.stack([e, n, u], axis=1)          # columns: east, north, up in ECEF


def ecef_to_lla(p) -> Tuple[float, float, float]:
    x, y, z = p
    lon = math.atan2(y, x)
    r = math.hypot(x, y)
    lat = math.atan2(z, r * (1 - _E2))
    for _ in range(6):
        n = _A / math.sqrt(1 - _E2 * math.sin(lat) ** 2)
        alt = r / math.cos(lat) - n
        lat = math.atan2(z, r * (1 - _E2 * n / (n + alt)))
    n = _A / math.sqrt(1 - _E2 * math.sin(lat) ** 2)
    return math.degrees(lat), math.degrees(lon), r / math.cos(lat) - n


def enu_to_lla(e, n, u, ref) -> Tuple[float, float, float]:
    lat0, lon0, alt0 = ref
    return ecef_to_lla(lla_to_ecef(lat0, lon0, alt0) + _enu_axes(lat0, lon0) @ np.array([e, n, u], float))


def lla_to_enu(lat, lon, alt, ref) -> np.ndarray:
    lat0, lon0, alt0 = ref
    return _enu_axes(lat0, lon0).T @ (lla_to_ecef(lat, lon, alt) - lla_to_ecef(lat0, lon0, alt0))


def enu_matrix_at(matrix, e, n, ref) -> np.ndarray:
    """Turn a camera matrix in the reference's ENU frame into the ENU frame at the camera itself, so its
    heading is a true bearing there (matters only kilometres from the reference)."""
    lat, lon, _ = enu_to_lla(e, n, 0.0, ref)
    return _enu_axes(lat, lon).T @ _enu_axes(ref[0], ref[1]) @ matrix


# --- readers ---------------------------------------------------------------------------------------

def _opensfm_camera(cam: dict):
    """(width, height, focal_px or None, is_360) of an OpenSfM camera."""
    w, h = cam.get("width"), cam.get("height")
    w, h = (int(w) if w else None), (int(h) if h else None)
    if cam.get("projection_type") in ("spherical", "equirectangular"):
        return w, h, None, True
    f = cam.get("focal", cam.get("focal_x"))
    return w, h, (float(f) * max(w, h) if f and w and h else None), False


def read_opensfm(path: str) -> Reconstruction:
    """The largest reconstruction in an OpenSfM reconstruction.json."""
    with open(path) as fh:
        data = json.load(fh)
    recs = data if isinstance(data, list) else [data]
    if not recs:
        raise ValueError("the file holds no reconstruction")
    rec = max(recs, key=lambda r: len(r.get("shots", {})))
    ref = rec.get("reference_lla")
    side = os.path.join(os.path.dirname(path), "reference_lla.json")
    if ref is None and os.path.exists(side):
        with open(side) as fh:
            ref = json.load(fh)
    reference = ((float(ref["latitude"]), float(ref["longitude"]), float(ref.get("altitude", 0.0)))
                 if ref else None)
    cams = {k: _opensfm_camera(v) for k, v in rec.get("cameras", {}).items()}
    out = []
    for name, shot in rec.get("shots", {}).items():
        R = rodrigues(shot["rotation"])
        c = -R.T @ np.asarray(shot["translation"], float)
        w, h, f, pano = cams.get(shot.get("camera"), (None, None, None, False))
        out.append(SfmCamera(name, float(c[0]), float(c[1]), float(c[2]), matrix_from_world_to_camera(R),
                             w, h, f, pano))
    if not out:
        raise ValueError("the reconstruction has no cameras")
    return Reconstruction(out, reference, "OpenSfM")


def _lines(path):
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#"):
                yield line


def read_colmap(folder: str) -> Reconstruction:
    """A COLMAP text model: a folder with cameras.txt and images.txt (File > Export model as text)."""
    with open(os.path.join(folder, "cameras.txt")) as fc, open(os.path.join(folder, "images.txt")) as fi:
        return parse_colmap(fc.read(), fi.read())


def parse_colmap(cameras_txt: str, images_txt: str) -> Reconstruction:
    """A COLMAP text model given as the contents of cameras.txt and images.txt."""
    cams = {}
    for line in (ln.strip() for ln in cameras_txt.splitlines()):
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        cid, model, w, h = parts[0], parts[1].upper(), int(parts[2]), int(parts[3])
        params = [float(v) for v in parts[4:]]
        pano = model in ("SPHERE", "EQUIRECTANGULAR")
        cams[cid] = (w, h, None if pano else params[0], pano)
    out = []
    # two lines per image: the pose line, then its 2D points (which may be an empty line)
    lines = [ln.strip() for ln in images_txt.splitlines() if not ln.startswith("#")]
    while lines and not lines[-1]:
        lines.pop()
    for line in lines[0::2]:
        parts = line.split()
        if len(parts) < 10:
            raise ValueError("images.txt is not a COLMAP text model (expected two lines per image)")
        qw, qx, qy, qz, tx, ty, tz = (float(v) for v in parts[1:8])
        R = quat_to_matrix(qw, qx, qy, qz)
        c = -R.T @ np.array([tx, ty, tz])
        w, h, f, pano = cams.get(parts[8], (None, None, None, False))
        out.append(SfmCamera(" ".join(parts[9:]), float(c[0]), float(c[1]), float(c[2]),
                             matrix_from_world_to_camera(R), w, h, f, pano))
    if not out:
        raise ValueError("no images found in images.txt")
    return Reconstruction(out, None, "COLMAP")


def read_model(path: str) -> Reconstruction:
    """OpenSfM reconstruction.json, or a COLMAP text model (its folder, or its images.txt)."""
    if os.path.isdir(path):
        if os.path.exists(os.path.join(path, "images.txt")):
            return read_colmap(path)
        if os.path.exists(os.path.join(path, "reconstruction.json")):
            return read_opensfm(os.path.join(path, "reconstruction.json"))
        raise ValueError("no reconstruction.json or images.txt in that folder")
    if os.path.basename(path).lower() in ("images.txt", "cameras.txt"):
        return read_colmap(os.path.dirname(path))
    if path.lower().endswith(".json"):
        return read_opensfm(path)
    if path.lower().endswith(".bin"):
        raise ValueError("binary COLMAP models are not read: export the model as text in COLMAP first")
    raise ValueError("expected an OpenSfM reconstruction.json or a COLMAP images.txt")


def match_key(name: str) -> str:
    """Photos are matched to the layer by file name, ignoring folders and case."""
    return os.path.basename(str(name).replace("\\", "/")).lower()


# --- placing an unreferenced model -----------------------------------------------------------------

def _turn_to_z(g) -> np.ndarray:
    """Rotation taking unit vector g to +z (the shortest turn)."""
    g = np.asarray(g, float) / np.linalg.norm(g)
    z = np.array([0.0, 0.0, 1.0])
    v = np.cross(g, z)
    s, c = np.linalg.norm(v), float(g @ z)
    if s < 1e-12:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K * ((1 - c) / s ** 2)


def _level(recon: Reconstruction) -> np.ndarray:
    """Rotation making the cameras' average up direction vertical."""
    g = np.array([c.matrix[:, 2] for c in recon.cameras]).mean(axis=0)
    if np.linalg.norm(g) < 0.5:                 # average of unit vectors: short when they disagree
        raise ValueError("the cameras do not agree on which way is up; is this a 360 or drone model?")
    return _turn_to_z(g)


def _fit_2d(src, dst):
    """Scale-turn-shift taking 2D points src to dst (least squares): (a, b) with dst ~ a * src + b as
    complex numbers, a = scale * exp(i * turn)."""
    zs = src[:, 0] + 1j * src[:, 1]
    zd = dst[:, 0] + 1j * dst[:, 1]
    ms, md = zs.mean(), zd.mean()
    a = np.sum(np.conj(zs - ms) * (zd - md)) / np.sum(np.abs(zs - ms) ** 2)
    return a, md - a * ms


def align(recon: Reconstruction, gps: Dict[str, Tuple[float, float, Optional[float]]]):
    """Place an unreferenced model on the map from the photos' GPS.

    gps: match_key(name) -> (x, y, z or None) in a projected CRS in metres. Returns (cameras with x, y, z
    and matrices in that CRS's frame, headings relative to its grid north; Alignment). Raises ValueError
    when too few photos match or they are too close together to fix the scale and turn."""
    cams = [c for c in recon.cameras if match_key(c.name) in gps]
    if len(cams) < MIN_ALIGN_PHOTOS:
        raise ValueError(f"only {len(cams)} reconstructed photos match the photo layer by file name "
                         f"(at least {MIN_ALIGN_PHOTOS} are needed to place the model)")
    ups = np.array([c.matrix[:, 2] for c in recon.cameras])
    g = ups.mean(axis=0)
    if np.linalg.norm(g) < 0.5:                 # average of unit vectors: short when they disagree
        raise ValueError("the cameras do not agree on which way is up; is this a 360 or drone model?")
    Q = _turn_to_z(g)
    src = np.array([Q @ np.array([c.x, c.y, c.z]) for c in cams])
    dst = np.array([gps[match_key(c.name)][:2] for c in cams], float)
    keep = np.ones(len(cams), bool)
    for _ in range(2):                          # fit, leave out GPS fixes far off, fit again
        a, b = _fit_2d(src[keep, :2], dst[keep])
        res = np.abs(a * (src[:, 0] + 1j * src[:, 1]) + b - (dst[:, 0] + 1j * dst[:, 1]))
        med = float(np.median(res[keep]))
        new = res <= max(OUTLIER_FACTOR * med, 1.0)
        if new.sum() < MIN_ALIGN_PHOTOS or (new == keep).all():
            break
        keep = new
    a, b = _fit_2d(src[keep, :2], dst[keep])
    spread = float(np.sqrt(np.mean(np.sum((dst[keep] - dst[keep].mean(axis=0)) ** 2, axis=1))))
    if spread < MIN_SPREAD_M:
        raise ValueError(f"the matched photos are within {spread:.1f} m of each other: too close together "
                         "to place the model from GPS")
    scale, turn = abs(a), -math.degrees(np.angle(a))      # complex angle is anticlockwise
    res = np.abs(a * (src[keep, 0] + 1j * src[keep, 1]) + b - (dst[keep, 0] + 1j * dst[keep, 1]))
    rms = float(np.sqrt(np.mean(res ** 2)))
    zoff = [gps[match_key(c.name)][2] - scale * s[2] for c, s, k in zip(cams, src, keep)
            if k and gps[match_key(c.name)][2] is not None]
    dz = float(np.median(zoff)) if zoff else 0.0
    t = math.radians(-turn)
    Rz = np.array([[math.cos(t), -math.sin(t), 0], [math.sin(t), math.cos(t), 0], [0, 0, 1.0]])
    placed = []
    for c in recon.cameras:
        p = Q @ np.array([c.x, c.y, c.z])
        w = a * (p[0] + 1j * p[1]) + b
        placed.append(replace(c, x=float(w.real), y=float(w.imag), z=float(scale * p[2] + dz),
                              matrix=Rz @ Q @ c.matrix))
    left = [c.name for c, k in zip(cams, keep) if not k]
    return placed, Alignment(float(scale), float(turn % 360.0), int(keep.sum()), left, rms, spread)


MIN_ANCHORS = 3
ANCHOR_OUTLIER_M = 2.0       # anchors further than this (or 3x the median) from the fit are left out


def align_to_anchors(recon: Reconstruction, anchors: Dict[str, Tuple[float, float]],
                     headings: Optional[Dict[str, float]] = None):
    """Place an unreferenced model on photos whose position is already known precisely ('anchors': corrected by
    clicked points, the mesh auto-correct or a survey), instead of on GPS.

    anchors: match_key(name) -> (x, y) in a projected CRS in metres. headings: match_key(name) -> heading relative
    to that CRS's grid north, for photos whose heading is trusted; with 3 or more, their median disagreement with
    the placed model turns it (about the anchors' centre). Returns (placed cameras, Alignment); raises ValueError
    with fewer than MIN_ANCHORS usable anchors or anchors too close together. z is left in model units times scale
    (no height reference)."""
    Q = _level(recon)
    cams = [c for c in recon.cameras if match_key(c.name) in anchors]
    if len(cams) < MIN_ANCHORS:
        raise ValueError(f"only {len(cams)} anchor photos are in the reconstruction (at least {MIN_ANCHORS} needed)")
    src = np.array([Q @ np.array([c.x, c.y, c.z]) for c in cams])
    dst = np.array([anchors[match_key(c.name)] for c in cams], float)
    keep = np.ones(len(cams), bool)
    for _ in range(3):
        a, b = _fit_2d(src[keep, :2], dst[keep])
        res = np.abs(a * (src[:, 0] + 1j * src[:, 1]) + b - (dst[:, 0] + 1j * dst[:, 1]))
        new = res <= max(OUTLIER_FACTOR * float(np.median(res[keep])), ANCHOR_OUTLIER_M)
        if new.sum() < MIN_ANCHORS or (new == keep).all():
            break
        keep = new
    a, b = _fit_2d(src[keep, :2], dst[keep])
    spread = float(np.sqrt(np.mean(np.sum((dst[keep] - dst[keep].mean(axis=0)) ** 2, axis=1))))
    if spread < MIN_SPREAD_M:
        raise ValueError(f"the anchor photos are within {spread:.1f} m of each other: too close together to place "
                         "the model")
    scale = abs(a)
    res = np.abs(a * (src[keep, 0] + 1j * src[keep, 1]) + b - (dst[keep, 0] + 1j * dst[keep, 1]))
    rms = float(np.sqrt(np.mean(res ** 2)))
    t = -np.angle(a)                                   # model -> map, clockwise radians
    turn = math.degrees(t)
    centre = dst[keep].mean(axis=0)
    dturn = 0.0
    if headings:
        votes = []
        for c in cams:
            k = match_key(c.name)
            if k in headings:
                h = matrix_to_angles(_rz(t) @ Q @ c.matrix)[0]
                votes.append((headings[k] - h + 180.0) % 360.0 - 180.0)
        if len(votes) >= MIN_ANCHORS:
            dturn = float(np.median(votes))
    ct, st = math.cos(math.radians(-dturn)), math.sin(math.radians(-dturn))
    placed = []
    for c in recon.cameras:
        p = Q @ np.array([c.x, c.y, c.z])
        w = a * (p[0] + 1j * p[1]) + b
        x, y = w.real - centre[0], w.imag - centre[1]
        x, y = centre[0] + ct * x - st * y, centre[1] + st * x + ct * y
        placed.append(replace(c, x=float(x), y=float(y), z=float(scale * p[2]),
                              matrix=_rz(t + math.radians(dturn)) @ Q @ c.matrix))
    left = [c.name for c, k in zip(cams, keep) if not k]
    return placed, Alignment(float(scale), float((turn + dturn) % 360.0), int(keep.sum()), left, rms, spread)


def _rz(t):
    """Rotation about the vertical by t radians, clockwise seen from above (as headings turn)."""
    return np.array([[math.cos(t), math.sin(t), 0], [-math.sin(t), math.cos(t), 0], [0, 0, 1.0]])
