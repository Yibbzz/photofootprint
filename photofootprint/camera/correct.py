"""Correct a photo's heading, pitch, roll and position from control points. NumPy only, no QGIS.

A control point pairs a pixel (u, v) in the photo with the world point (x, y, z) it shows. The angles,
and with enough points the horizontal camera position, are solved so that each pixel's ray points at
its world point: least squares on the angle between them (Gauss-Newton, numeric Jacobian), so it works
for pinhole and 360 cameras alike and the residual comes out in degrees.

  1 point:   heading and pitch (roll and position kept)
  2 points:  heading, pitch and roll (if the points are well apart in the image); with a position
             uncertainty given, heading, pitch and position instead (roll kept)
  3+ points: heading, pitch, roll and, with a position uncertainty given, position

Position is anchored to the GPS fix by a prior (its 1-sd position_sd), so few or sloppy points cannot
pull the camera far. Measured on Mapillary (spike/MAPILLARY-FINDINGS.md), GPS error moves the ranking
more than compass error at 20-80 m, which is why position is worth solving.
Headings here are on the same grid as the camera position (see geo.py); the caller converts.
"""

import math
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

import numpy as np

from .model import Pose, pixel_to_ray

# Heading uncertainty (1 sd, degrees) by source, used by probable footprints (PLAN-M4-M6.md, M5).
# Inferred headings depend on the time gap: see uncertainty.inferred_sd.
# skyline: trusted skyline checks on Mapillary test photos, median 1 deg, p90 2-7 deg from the SfM heading
# sfm: structure from motion (Mapillary, OpenSfM, COLMAP). Assumed, not measured here: small next to a
# compass, but a reconstruction can also fail outright (P_GROSS in footprint/probable.py)
# auto_mesh: automatic matching to a textured mesh, confident verdicts on real photos (egenioussBench):
# median 0.26 deg, p90 0.63 deg (bench/RESULTS-egenioussBench.md)
HEADING_SD = {"exif": 14.0, "manual": 5.0, "skyline": 2.0, "sfm": 3.0, "corrected_1": 1.5, "corrected_2": 0.75,
              "auto_mesh": 0.6, "auto_photos": 1.5}
# auto_photos: from earlier photos (WRIVA, autumn references, spring photos): median about 1 deg, p90 about 3 deg
MIN_SEPARATION_PX = 50.0   # two control points closer than this in the image don't fix roll
RECOMMENDED_POINTS = 5     # enough to correct position with phone GPS (spike/MAPILLARY-FINDINGS.md)
CLICK_SD_DEG = 0.3         # 1-sd angular error of a clicked control point (a few pixels, plus the map click)


@dataclass(frozen=True)
class Correction:
    heading: float
    pitch: float
    roll: float
    n_points: int
    rms_deg: float        # angle between each corrected pixel ray and its world point, RMS
    max_deg: float
    solved: Tuple[str, ...]
    heading_change: float = 0.0   # solved minus starting heading, wrapped to +-180 deg
    x: float = None       # camera position after correction (unchanged unless position was solved)
    y: float = None
    moved_m: float = 0.0
    position_sd: float = None   # 1-sd horizontal position uncertainty after correction, if solved
    method: str = None          # set for corrections not made from clicked points, e.g. "auto_mesh"

    @property
    def position_solved(self) -> bool:
        return "x" in self.solved

    @property
    def source(self) -> str:
        if self.method:
            return self.method
        return "corrected_1" if self.n_points == 1 else "corrected_2"

    @property
    def heading_sd(self) -> float:
        """1-sd heading uncertainty: the source's floor, or the fit's own residual if larger."""
        return max(HEADING_SD[self.source], self.rms_deg)


def _angles(camera, centre, angles, pairs):
    pose = Pose(*centre, *angles)
    rays = pixel_to_ray(camera, pose, pairs[:, 0], pairs[:, 1])
    d = pairs[:, 2:5] - centre
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    return rays, d


def _residual(camera, centre, angles, pairs):
    rays, d = _angles(camera, centre, angles, pairs)
    return (rays - d).ravel()


def angular_errors(camera, centre, heading, pitch, roll, pairs) -> np.ndarray:
    """Degrees between each control pixel's ray and the direction to its world point."""
    rays, d = _angles(camera, np.asarray(centre, float), (heading, pitch, roll), np.asarray(pairs, float))
    # atan2(|a x b|, a . b): accurate for small angles, where arccos(a . b) loses precision
    return np.degrees(np.arctan2(np.linalg.norm(np.cross(rays, d), axis=1), np.sum(rays * d, axis=1)))


def solve(camera, centre, heading: float, pitch: float, roll: float,
          pairs: Sequence[Tuple[float, float, float, float, float]], position_sd: Optional[float] = None,
          iterations: int = 30, multistart: bool = True) -> Correction:
    """pairs: (u, v, x, y, z) per control point. Starts from the current angles (EXIF or slider) and
    position. position_sd (metres, 1 sd): give it to let 2+ points also move the camera horizontally,
    anchored to where it started. multistart=False starts only from the given heading (for a heading that
    is already trusted, e.g. from an earlier one-point solve or the skyline check)."""
    pairs = np.asarray(pairs, float).reshape(-1, 5)
    c0 = np.asarray(centre, float)
    n = len(pairs)
    if n == 0:
        raise ValueError("no control points")
    if np.any(np.linalg.norm(pairs[:, 2:5] - c0, axis=1) < 1e-6):
        raise ValueError("a control point is at the camera")
    separated = n >= 2 and max(math.hypot(*(pairs[i, :2] - pairs[j, :2]))
                               for i in range(n) for j in range(i + 1, n)) >= MIN_SEPARATION_PX
    move = position_sd is not None and position_sd > 0 and n >= 2 and separated
    free = ["heading", "pitch"]
    if separated and (n >= 3 or not move):
        free.append("roll")
    if move:
        free += ["x", "y"]
    names = ("heading", "pitch", "roll", "x", "y")
    idx = [names.index(f) for f in free]
    steps = {0: 1e-4, 1: 1e-4, 2: 1e-4, 3: 1e-3, 4: 1e-3}
    ang = math.radians(CLICK_SD_DEG)

    def residual(p):
        c = c0 + np.array([p[3], p[4], 0.0])
        rays, d = _angles(camera, c, p[:3], pairs)
        r = ((rays - d) / ang).ravel()
        if move:
            r = np.concatenate([r, [p[3] / position_sd, p[4] / position_sd]])
        return r

    n_ang = sum(1 for i in idx if i < 3)

    def gauss_newton(p):
        J = None
        for _ in range(iterations):
            r = residual(p)
            J = np.empty((len(r), len(idx)))
            for k, i in enumerate(idx):
                dp = np.zeros(5); dp[i] = steps[i]
                J[:, k] = (residual(p + dp) - r) / steps[i]
            step, *_ = np.linalg.lstsq(J, -r, rcond=None)
            step[:n_ang] = np.clip(step[:n_ang], -30.0, 30.0)
            p[idx] += step
            if np.max(np.abs(step)) < 1e-7:
                break
        return p, J, float(np.sum(residual(p) ** 2))

    # Several starts: the given heading, the bearing to the points, and every 45 deg. A compass can be
    # off by 90 deg or more (Mapillary: about 1 photo in 10), and from there Gauss-Newton can settle in
    # a wrong minimum, especially when it may also move the camera. Keep the best fit; prefer the
    # given heading's result when it is as good (within 1 %).
    bearing = math.degrees(math.atan2(*(pairs[:, 2:4].mean(axis=0) - c0[:2]))) % 360.0
    starts = [heading, bearing] + [(heading + k * 45.0) % 360.0 for k in range(1, 8)] if multistart else [heading]
    best = None
    for h0 in starts:
        cand = gauss_newton(np.array([h0, pitch, roll, 0.0, 0.0], float))
        if best is None or cand[2] < best[2] * 0.99:
            best = cand
    p, J, _ = best
    p[1] = max(-90.0, min(90.0, p[1]))
    c = c0 + np.array([p[3], p[4], 0.0])
    err = angular_errors(camera, c, *p[:3], pairs)
    psd = None
    if move:
        try:
            cov = np.linalg.inv(J.T @ J)
            ix, iy = free.index("x"), free.index("y")
            psd = float(math.sqrt((cov[ix, ix] + cov[iy, iy]) / 2))
        except np.linalg.LinAlgError:
            psd = position_sd
    return Correction(float(p[0] % 360.0), float(p[1]), float(p[2]), n,
                      float(np.sqrt(np.mean(err ** 2))), float(err.max()), tuple(free),
                      float((p[0] - heading + 180.0) % 360.0 - 180.0),
                      float(c[0]), float(c[1]), float(math.hypot(p[3], p[4])), psd)


# A point is suspect when the fit with all points is poor (RMS >= SUSPECT_MIN_DEG) and leaving that one point
# out improves the RMS of the rest by SUSPECT_FACTOR. bench/RESULTS-round6.md (synthetic, 4-8 points):
# 8.7 % false alarms on clean sets; catches 62 % of near misses (5-15 m) and 84 % of wrong buildings.
SUSPECT_MIN_DEG = 0.8
SUSPECT_FACTOR = 2.0
MOVE_WARN_SD = 3.0         # warn when the camera moves more than this many GPS sds (round 6: 3 % of clean
                           # sets, 25 % of near misses, 45 % of wrong buildings)


@dataclass(frozen=True)
class PointCheck:
    misfit_deg: Tuple[float, ...]   # per point: angle it misses by when solved from all the others
    suspect: Optional[int]          # index of the point that is probably a wrong match, or None
    move_warning: bool              # the correction moved the camera further than the GPS makes plausible
    rest_rms_deg: Tuple[float, ...] = ()   # per point: RMS of the other points' fit without it


def check_points(camera, centre, heading: float, pitch: float, roll: float,
                 pairs: Sequence[Tuple[float, float, float, float, float]],
                 position_sd: Optional[float] = None, correction: Optional[Correction] = None) -> PointCheck:
    """Find a wrongly matched point by leaving each out in turn: the set without the wrong point fits
    much better. (Ranking points by their own leave-one-out miss works badly: a wrong point inflates every
    other point's miss too.) Needs 4+ points to name a suspect; with fewer, only the move warning is
    given. bench/RESULTS-round6.md tests it."""
    pairs = [tuple(p) for p in pairs]
    n = len(pairs)
    moved = correction.moved_m if correction is not None else 0.0
    move_warning = bool(position_sd and moved > MOVE_WARN_SD * position_sd)
    if n < 4:
        return PointCheck(tuple(), None, move_warning)
    if correction is None:
        correction = solve(camera, centre, heading, pitch, roll, pairs, position_sd=position_sd)
        move_warning = bool(position_sd and correction.moved_m > MOVE_WARN_SD * position_sd)
    mis, rest_rms = [], []
    for k in range(n):
        rest = pairs[:k] + pairs[k + 1:]
        c = solve(camera, centre, heading, pitch, roll, rest, position_sd=position_sd)
        cx, cy = (c.x, c.y) if c.x is not None else (centre[0], centre[1])
        mis.append(float(angular_errors(camera, (cx, cy, centre[2]), c.heading, c.pitch, c.roll, [pairs[k]])[0]))
        rest_rms.append(c.rms_deg)
    k = int(np.argmin(rest_rms))
    full = correction.rms_deg
    suspect = k if full >= SUSPECT_MIN_DEG and full >= SUSPECT_FACTOR * max(rest_rms[k], 1e-3) else None
    return PointCheck(tuple(mis), suspect, move_warning, tuple(rest_rms))
