"""Probable footprints (M5): the chance that each cell is shown, given the photo's pose uncertainty.

The pose is sampled K times and each sample's visible footprint is accumulated on one grid; the
fraction of samples showing a cell is its probability. NumPy and GDAL only, no QGIS.

Error model, from Mapillary measurements (spike/MAPILLARY-FINDINGS.md, five cities):
- heading: a mixture. Most photos are within a few multiples of heading_sd (normal), but a fraction
  p_gross are off by anything (uniform over 360 deg): about 1 photo in 10 for raw phone compasses
  (orientation mix-ups, mounted phones). Corrected photos have no gross component.
- position: normal in x and y with position_sd (GPS 1.4-4.3 m median by city).
- pitch: normal with pitch_sd (phones rarely record pitch; 2 deg unless corrected, see below).
Defaults for raw EXIF (heading_sd 14 deg, position_sd 2 m, pitch_sd 2 deg, p_gross 0.10). Heading,
position and gross share were chosen on
Wellington Mapillary photos in two stages (a grid on 120 map spots, six candidates on 300 more) and
then scored on 300 further spots (spike/mapillary_calibration.py, CAL_SEED=3; same photos, so this
checks spot sampling, not other places): with pitch 0, ECE 0.009, Brier skill 48 %, right photo in
the top 3 52.7 % against 43.0 % from the recorded pose alone; the earlier guesses (10 deg, 8 m, 5 deg)
scored ECE 0.016 and 44.3 %. Pitch is NOT fitted: the test's truth assumes level photos (pitch 0),
which favours pitch_sd 0 by construction, so pitch_sd keeps a conservative 2 deg.
Sampling is reproducible: a fixed seed per photo, so footprints do not change between redraws.
Samples whose camera positions round to the same POSITION_QUANTUM_M share their visibility.
"""

import hashlib
import math
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np

from ..terrain.dem import Dem, Window
from .compute import _frame_ok, polygonize, prepare

POSITION_QUANTUM_M = 1.0
DEFAULT_SAMPLES = 50
# Share of photos whose heading is wrong by anything, by heading source (Mapillary: 6-29 % of phone
# photos were off by more than 45 deg, by city; 10 % is a middle value).
P_GROSS = {"exif": 0.10, "inferred": 0.05, "manual": 0.02, "skyline": 0.02, "sfm": 0.02, "corrected_1": 0.0,
           "corrected_2": 0.0, "auto_mesh": 0.02, "auto_photos": 0.03}   # auto: 0-1 wrong in 40 after the gate (compass test)
PITCH_SD = {"skyline": 1.0, "sfm": 1.0, "corrected_1": 1.0, "corrected_2": 0.5, "auto_mesh": 0.5, "auto_photos": 1.0}
DEFAULT_PITCH_SD = 2.0
LEVELS = (0.9, 0.5, 0.1)


def _pos(v, default):
    try:
        v = float(v)
        return v if v == v and v > 0 else default
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class PoseUncertainty:
    heading_sd: float           # degrees, 1 sd of the core
    position_sd: float          # metres, 1 sd in x and in y
    pitch_sd: float = DEFAULT_PITCH_SD
    p_gross: float = 0.0        # chance the heading is wrong by anything

    @classmethod
    def for_source(cls, source: Optional[str], heading_sd: float, position_sd: float):
        s = (source or "exif").strip().lower()
        return cls(heading_sd, position_sd, PITCH_SD.get(s, DEFAULT_PITCH_SD), P_GROSS.get(s, P_GROSS["exif"]))


def uncertainty_from_attributes(attrs) -> "PoseUncertainty":
    """From a photo layer's attributes (heading_source, heading_sd, position_sd), with defaults."""
    from ..camera.correct import HEADING_SD
    from ..camera.uncertainty import DEFAULT_POSITION_SD_M
    source = str(attrs.get("heading_source") or "exif")
    hsd = _pos(attrs.get("heading_sd"), HEADING_SD.get(source, HEADING_SD["exif"]))
    psd = _pos(attrs.get("position_sd"), DEFAULT_POSITION_SD_M)
    return PoseUncertainty.for_source(source, hsd, psd)


def photo_seed(key) -> int:
    return int.from_bytes(hashlib.sha256(str(key).encode()).digest()[:4], "little")


def sample_poses(u: PoseUncertainty, k: int, seed: int) -> np.ndarray:
    """(k, 4): dx, dy, dheading, dpitch. Sample 0 is the recorded pose itself."""
    rng = np.random.default_rng(seed)
    out = np.empty((k, 4))
    out[:, 0:2] = rng.normal(0.0, u.position_sd, (k, 2))
    out[:, 2] = rng.normal(0.0, u.heading_sd, k)
    gross = rng.random(k) < u.p_gross
    out[gross, 2] = rng.uniform(-180.0, 180.0, gross.sum())
    out[:, 3] = rng.normal(0.0, u.pitch_sd, k)
    out[0] = 0.0
    return out


@dataclass
class ProbableFootprint:
    probability: np.ndarray     # (rows, cols) fraction of samples showing each cell
    window: Window              # grid of `probability` (cells of the DEM)
    samples: int
    positions: int              # distinct (quantised) camera positions visited

    def area_at_least(self, p: float) -> float:
        return float((self.probability >= p).sum()) * self.window.res ** 2

    def contour_wkt(self, p: float) -> Optional[str]:
        return polygonize(self.probability >= p, self.window)

    def probability_at(self, x: float, y: float) -> float:
        g = self.window.gt
        c = int(math.floor((x - g[0]) / g[1])); r = int(math.floor((y - g[3]) / g[5]))
        if 0 <= r < self.probability.shape[0] and 0 <= c < self.probability.shape[1]:
            return float(self.probability[r, c])
        return 0.0


def probable_footprint(dem: Dem, x: float, y: float, setup, u: PoseUncertainty, max_range: float,
                       samples: int = DEFAULT_SAMPLES, seed: int = 0,
                       dtm: Optional[Dem] = None) -> ProbableFootprint:
    """setup: CameraSetup with the heading on the DEM's grid. x, y: recorded position (DEM CRS)."""
    if setup.heading is None and not setup.is_360:
        raise ValueError("no heading (set one, or correct the photo)")
    margin = 3.0 * u.position_sd + 2 * dem.res
    common = dem.window(x, y, max_range + margin)
    counts = np.zeros(common.z.shape, dtype=np.int32)
    g0 = common.gt
    cache: Dict[Tuple[int, int], object] = {}
    q = POSITION_QUANTUM_M
    for dx, dy, dh, dp in sample_poses(u, samples, seed):
        key = (int(round((x + dx) / q)), int(round((y + dy) / q)))
        prep = cache.get(key)
        if prep is None:
            try:
                prep = prepare(dem, key[0] * q, key[1] * q, setup.height_agl, max_range, dtm=dtm)
            except ValueError:
                prep = False
            cache[key] = prep
        if prep is False:
            continue
        heading = ((setup.heading or 0.0) + dh) % 360.0
        ok = _frame_ok(prep, setup.camera, heading, setup.pitch + dp, setup.roll)
        raw = np.zeros(prep.in_range.shape, dtype=bool)
        raw.flat[prep.cells] = ok
        vis = raw & prep.seen_for(ok)
        # windows are cut from the same DEM grid: integer offsets
        g = prep.window.gt
        c_off = int(round((g[0] - g0[0]) / g0[1])); r_off = int(round((g[3] - g0[3]) / g0[5]))
        rr, cc = np.nonzero(vis)
        rr = rr + r_off; cc = cc + c_off
        keep = (rr >= 0) & (cc >= 0) & (rr < counts.shape[0]) & (cc < counts.shape[1])
        np.add.at(counts, (rr[keep], cc[keep]), 1)
    return ProbableFootprint(counts / float(samples), common, samples, sum(1 for v in cache.values() if v))
