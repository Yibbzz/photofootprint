"""Correct a photo's heading (and pitch, roll) from control points. NumPy only, no QGIS.

A control point pairs a pixel (u, v) in the photo with the world point (x, y, z) it shows. The camera
position is kept; the angles are solved so that each pixel's ray points at its world point, by least
squares on the angle between them (Gauss-Newton, numeric Jacobian). This works for pinhole and 360
cameras alike, and the residual comes out directly in degrees.

  1 point:  heading and pitch (two equations, two unknowns; roll kept)
  2+ points: heading, pitch and roll

Headings here are on the same grid as the camera position (see geo.py); the caller converts.
"""

import math
from dataclasses import dataclass
from typing import Sequence, Tuple

import numpy as np

from .model import Pose, pixel_to_ray

# Heading uncertainty (1 sd, degrees) by source, used by probable footprints (PLAN-M4-M6.md, M5).
# Inferred headings depend on the time gap: see uncertainty.inferred_sd.
HEADING_SD = {"exif": 10.0, "manual": 5.0, "corrected_1": 1.5, "corrected_2": 0.75}
MIN_SEPARATION_PX = 50.0   # two control points closer than this in the image don't fix roll


@dataclass(frozen=True)
class Correction:
    heading: float
    pitch: float
    roll: float
    n_points: int
    rms_deg: float        # angle between each corrected pixel ray and its world point, RMS
    max_deg: float
    solved: Tuple[str, ...]

    @property
    def source(self) -> str:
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
          pairs: Sequence[Tuple[float, float, float, float, float]], iterations: int = 30) -> Correction:
    """pairs: (u, v, x, y, z) per control point. Starts from the current angles (EXIF or slider)."""
    pairs = np.asarray(pairs, float).reshape(-1, 5)
    centre = np.asarray(centre, float)
    n = len(pairs)
    if n == 0:
        raise ValueError("no control points")
    if np.any(np.linalg.norm(pairs[:, 2:5] - centre, axis=1) < 1e-6):
        raise ValueError("a control point is at the camera")
    free = ("heading", "pitch")
    if n >= 2:
        sep = max(math.hypot(*(pairs[i, :2] - pairs[j, :2])) for i in range(n) for j in range(i + 1, n))
        if sep >= MIN_SEPARATION_PX:
            free = ("heading", "pitch", "roll")
    idx = [("heading", "pitch", "roll").index(f) for f in free]
    x = np.array([heading, pitch, roll], float)
    for _ in range(iterations):
        r = _residual(camera, centre, x, pairs)
        J = np.empty((len(r), len(idx)))
        for k, i in enumerate(idx):
            dx = np.zeros(3); dx[i] = 1e-4
            J[:, k] = (_residual(camera, centre, x + dx, pairs) - r) / 1e-4
        step, *_ = np.linalg.lstsq(J, -r, rcond=None)
        step = np.clip(step, -30.0, 30.0)          # keep early steps sane when the start is far off
        x[idx] += step
        if np.max(np.abs(step)) < 1e-7:
            break
    x[1] = max(-90.0, min(90.0, x[1]))
    err = angular_errors(camera, centre, *x, pairs)
    return Correction(float(x[0] % 360.0), float(x[1]), float(x[2]), n,
                      float(np.sqrt(np.mean(err ** 2))), float(err.max()), free)
