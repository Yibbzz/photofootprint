"""Skyline check: does the photo's skyline match the one the surface model predicts? NumPy + GDAL, no QGIS.

From the photo's pose, trace the skyline the DSM predicts (per image column, the highest elevation angle
of the surface along that column's direction), detect the skyline in the photo (per column, where a sky
coloured top ends), and find the horizontal and vertical shift that makes most columns agree. The shift
is the heading and pitch error; the number of agreeing columns says whether to trust it.

Ported from spike/mapillary_skyline.py. On 89 Wellington Mapillary photos with lidar, the check agreed
with Mapillary's own reconstruction to a median 2.6 deg (p90 13.5 deg). Search shifts never wrap columns
round the frame, and shifts are scored by agreeing columns (within INLIER_DEG), not by median residual,
which let a shift win by shrinking the overlap.

Only "reliable" predicted columns count: the skyline point is far (over FAR_M) or on a flat roof (the
surface varies by under ROUGH_M within one cell). Nearby trees are skipped: lidar often puts canopy too
low, and trees grow after the survey.

Only pinhole photos are checked; 360 photos are skipped.
"""

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np
from osgeo import gdal

from ..terrain.raycast import sample
from .model import PinholeCamera, Pose, point_to_pixel

gdal.UseExceptions()

COLS = 96               # image columns compared
RANGE_M = 400.0         # how far the predicted skyline is traced
FAR_M = 50.0
ROUGH_M = 0.4
INLIER_DEG = 0.5        # a column agrees if within this after the shift
MIN_COLUMNS = 15        # fewer reliable sky columns than this: no answer
MAX_SHIFT_DEG = 30.0    # search half-width for the heading error
WORK_WIDTH = 1024       # photos are read at this width
AMBIGUOUS_SHARE = 0.8   # a clearly different shift agreeing this well, relative to the best
MAX_PEAK_WIDTH_DEG = 6.0
RESTART_DEG = 15.0      # the check is repeated from the heading turned this far each way
CONVERGE_DEG = 2.0      # trusted only if all three starts end within this of each other


@dataclass
class SkylineResult:
    heading_offset_deg: float     # add to the heading to match the skyline
    pitch_offset_deg: float       # add to the pitch
    agreeing_columns: int         # columns within INLIER_DEG after the shift
    compared_columns: int         # columns with both a predicted and an observed skyline
    residual_deg: float           # median misfit of the compared columns after the shift
    runner_up_agreement: float = 0.0   # best agreement outside the best shift's own peak
    peak_width_deg: float = 0.0        # headings round the best that fit nearly as well
    converged: bool = False            # restarts from other headings found the same answer

    @property
    def agreement(self) -> float:
        return self.agreeing_columns / self.compared_columns if self.compared_columns else 0.0

    @property
    def ambiguous(self) -> bool:
        """Another heading fits almost as well (a repetitive skyline), or a wide range of headings fits (a
        featureless one): do not trust the correction."""
        return (self.runner_up_agreement >= AMBIGUOUS_SHARE * self.agreement
                or self.peak_width_deg > MAX_PEAK_WIDTH_DEG)

    @property
    def trusted(self) -> bool:
        """On 300 Wellington Mapillary photos (1024 px), converged answers were within 3 deg of the SfM
        heading 81 % of the time (median 1.7 deg); the rest had a median error of 7 deg."""
        return self.converged and not self.ambiguous




def column_us(camera: PinholeCamera, cols: int = COLS) -> np.ndarray:
    """Image x of `cols` columns spaced evenly in angle across the frame, so a heading change is a
    whole-column shift everywhere in the photo, not only near its centre."""
    half = math.atan(camera.width / 2 / camera.focal_px)
    th = -half + (np.arange(cols) + 0.5) * 2 * half / cols
    return camera.cx + camera.focal_px * np.tan(th)


def _elevation_deg(camera: PinholeCamera, us, vs):
    """Angle above the camera's horizontal plane for image points (exact for a level camera)."""
    return np.degrees(np.arctan2(camera.cy - vs, np.hypot(camera.focal_px, us - camera.cx)))


def predicted_skyline(win, camera: PinholeCamera, pose: Pose, us=None,
                      max_range: float = RANGE_M, far: float = FAR_M, rough: float = ROUGH_M):
    """Per column x in us: image row of the predicted skyline (NaN where none), and whether it is reliable."""
    us = column_us(camera) if us is None else np.asarray(us, float)
    vs = np.full(len(us), np.nan)
    reliable = np.zeros(len(us), bool)
    step = max(win.res, 0.5)
    d = np.arange(max(3.0, step), max_range, step)
    R = pose.matrix
    for i, u in enumerate(us):
        dirw = R @ np.array([u - camera.cx, camera.focal_px, 0.0])   # column direction at the centre row
        az = math.atan2(dirw[0], dirw[1])
        sa, ca = math.sin(az), math.cos(az)
        px, py = pose.x + d * sa, pose.y + d * ca
        z = sample(win, px, py)
        if np.isnan(z).mean() > 0.2:
            continue
        ang = np.arctan2(z - pose.z, d)
        k = int(np.nanargmax(ang))
        el = float(ang[k])
        nb = sample(win, np.array([px[k] + win.res, px[k] - win.res, px[k], px[k]]),
                    np.array([py[k], py[k], py[k] + win.res, py[k] - win.res]))
        flat = (not np.isnan(nb).all()) and float(np.nanmax(np.abs(nb - z[k]))) < rough
        dc = np.array([sa * math.cos(el), ca * math.cos(el), math.sin(el)]) @ R   # camera frame
        if dc[1] <= 1e-6:
            continue
        _, v, _ = point_to_pixel(camera, pose, (pose.centre + 1000.0 * (R @ dc))[None, :])
        if not 0 <= float(v[0]) <= camera.height:
            continue
        vs[i] = float(v[0])
        reliable[i] = d[k] > far or flat
    return us, vs, reliable


def observed_skyline(img: np.ndarray, us) -> np.ndarray:
    """Per column x in us: row where the sky at the top of the photo ends, or NaN.

    img is (bands, rows, cols) RGB or (rows, cols) grey, 0-255.
    """
    img = np.asarray(img, float)
    g = img[:3].mean(axis=0) if img.ndim == 3 else img
    b = img[2] if img.ndim == 3 and img.shape[0] >= 3 else g
    r = img[0] if img.ndim == 3 else g
    sky = (g > 120) & (b >= r - 10)                       # bright and not reddish: sky or cloud
    gy = np.abs(np.diff(g, axis=0))
    hh, ww = g.shape
    us = np.asarray(us, float)
    half = max(float(np.min(np.diff(us))) / 2 if len(us) > 1 else 1.0, 0.5)
    out = np.full(len(us), np.nan)
    for i, u in enumerate(us):
        c0 = int(np.clip(round(u - half), 0, ww - 1))
        c1 = int(np.clip(round(u + half), c0 + 1, ww))
        col_sky = sky[:, c0:c1].mean(axis=1) > 0.8
        if not col_sky[:3].all():
            continue                                     # the top of the column is not sky
        k = int(np.argmax(~col_sky))                      # first non-sky row
        if k == 0:
            continue
        lo, hi = max(k - 6, 0), min(k + 6, hh - 1)
        out[i] = lo + int(np.argmax(gy[lo:hi, c0:c1].mean(axis=1))) + 0.5 if hi > lo else k
    return out


def match(predicted_deg: np.ndarray, observed_deg: np.ndarray, step_deg: float,
          max_shift_deg: float = MAX_SHIFT_DEG, inlier_deg: float = INLIER_DEG,
          min_columns: int = MIN_COLUMNS) -> Optional[SkylineResult]:
    """Best shift of the predicted skyline onto the observed one, or None if too few columns agree.

    Both are skyline elevations in degrees, per column, columns step_deg apart in heading.
    """
    pred, obs = np.asarray(predicted_deg, float), np.asarray(observed_deg, float)
    if (~np.isnan(pred) & ~np.isnan(obs)).sum() < min_columns:
        return None
    n = len(pred)
    max_s = min(int(math.ceil(max_shift_deg / step_deg)), n - 1)
    best, by_shift = None, {}
    for s in range(-max_s, max_s + 1):
        a = np.full(n, np.nan)                             # predicted moved right by s, no wrapping
        if s >= 0:
            a[s:] = pred[:n - s]
        else:
            a[:s] = pred[-s:]
        m = ~np.isnan(a) & ~np.isnan(obs)
        if m.sum() < min_columns:
            continue
        diff = obs[m] - a[m]
        dv = float(np.median(diff))
        inl = int((np.abs(diff - dv) < inlier_deg).sum())
        res = float(np.median(np.abs(diff - dv)))
        by_shift[s] = inl / m.sum()
        key = (inl, -res, -abs(s))     # most agreeing columns, so a shift cannot win by shrinking the overlap
        if best is None or key > best[0]:
            best = (key, s, dv, inl, int(m.sum()), res)
    if best is None or best[3] < min_columns:
        return None
    _, s, dv, inl, m, res = best
    # The best shift's peak: neighbouring shifts that still fit nearly as well. Beyond it, a second peak
    # that fits nearly as well means another heading is just as plausible.
    level = AMBIGUOUS_SHARE * by_shift[s]
    lo = hi = s
    while lo - 1 in by_shift and by_shift[lo - 1] >= level:
        lo -= 1
    while hi + 1 in by_shift and by_shift[hi + 1] >= level:
        hi += 1
    runner_up = max((v for k, v in by_shift.items() if k < lo - 1 or k > hi + 1), default=0.0)
    # Photo content further right than predicted: the camera was turned further left.
    # Skyline lower in the photo than predicted: the camera was pitched further up.
    return SkylineResult(heading_offset_deg=-s * step_deg, pitch_offset_deg=-dv,
                         agreeing_columns=inl, compared_columns=m, residual_deg=res,
                         runner_up_agreement=runner_up, peak_width_deg=(hi - lo) * step_deg)


def _check_from(win, cam, pose, img, obs, step, cols, max_shift_deg):
    total_h = total_p = 0.0
    result, runner_up, width = None, 0.0, 0.0
    for fine in (1, 4):
        n = cols * fine
        us = column_us(cam, n)
        o = obs if fine == 1 else observed_skyline(img, us)
        p = Pose(pose.x, pose.y, pose.z, (pose.heading + total_h) % 360, pose.pitch + total_p, pose.roll)
        _, pv, rel = predicted_skyline(win, cam, p, us)
        r = match(_elevation_deg(cam, us, np.where(rel, pv, np.nan)), _elevation_deg(cam, us, o),
                  step / fine, max_shift_deg, min_columns=MIN_COLUMNS * fine)
        if r is None:
            break
        if fine == 1:
            runner_up, width = r.runner_up_agreement, r.peak_width_deg   # the wide pass decides ambiguity
        total_h += r.heading_offset_deg
        total_p += r.pitch_offset_deg
        result = SkylineResult(total_h, total_p, r.agreeing_columns // fine, r.compared_columns // fine,
                               r.residual_deg, runner_up, width)
        max_shift_deg = 2 * step
    return result


def check(win, camera: PinholeCamera, pose: Pose, img: np.ndarray, cols: int = COLS,
          max_shift_deg: float = MAX_SHIFT_DEG, restarts: bool = True) -> Optional[SkylineResult]:
    """Heading and pitch corrections that make the photo's skyline match the surface model, or None.

    img must be the photo as displayed, at any size; the camera is scaled to it. Each search is a wide
    pass, then a narrow one from the corrected pose that refines the answer below one column's width.
    The search is repeated from the heading turned RESTART_DEG each way: the answer is only `converged`
    if all three end at the same heading.
    """
    if not isinstance(camera, PinholeCamera):
        raise ValueError("only ordinary (not 360) photos can be checked")
    h, w = np.asarray(img).shape[-2:]
    if abs(w / h - camera.width / camera.height) > 0.02:
        raise ValueError("photo shape does not match its width/height attributes")
    k = w / camera.width
    cam = PinholeCamera(w, h, camera.focal_px * k, camera.cx * k, camera.cy * k)
    step = math.degrees(2 * math.atan(w / 2 / cam.focal_px)) / cols
    obs = observed_skyline(img, column_us(cam, cols))
    main = _check_from(win, cam, pose, img, obs, step, cols, max_shift_deg)
    if main is None or not restarts:
        return main
    ends = [main.heading_offset_deg]
    for d in (RESTART_DEG, -RESTART_DEG):
        p = Pose(pose.x, pose.y, pose.z, (pose.heading + d) % 360, pose.pitch, pose.roll)
        r = _check_from(win, cam, p, img, obs, step, cols, max_shift_deg)
        if r is None:
            return main
        ends.append(d + r.heading_offset_deg)
    main.converged = max(ends) - min(ends) <= CONVERGE_DEG
    return main


_ORIENT = {2: lambda a: a[..., ::-1], 3: lambda a: a[..., ::-1, ::-1], 4: lambda a: a[..., ::-1, :],
           5: lambda a: np.swapaxes(a, -1, -2), 6: lambda a: np.swapaxes(a, -1, -2)[..., ::-1],
           7: lambda a: np.swapaxes(a, -1, -2)[..., ::-1, ::-1],
           8: lambda a: np.swapaxes(a, -1, -2)[..., ::-1, :]}


def load_photo(path: str, orientation: int = 1, work_width: int = WORK_WIDTH) -> np.ndarray:
    """The photo as displayed (EXIF orientation applied), about work_width wide, (bands, rows, cols)."""
    ds = gdal.Open(path)
    if ds is None:
        raise ValueError(f"cannot open photo {path}")
    w, h = ds.RasterXSize, ds.RasterYSize
    k = min(1.0, work_width / max(w, h))
    a = ds.ReadAsArray(buf_xsize=max(int(w * k), 1), buf_ysize=max(int(h * k), 1))
    ds = None
    if orientation in _ORIENT:
        a = _ORIENT[orientation](a)
    return np.ascontiguousarray(a)
