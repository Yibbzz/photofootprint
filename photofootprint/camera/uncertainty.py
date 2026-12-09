"""Per-photo uncertainty and propagating a heading correction. Pure Python, no QGIS.

Position: EXIF GPSHPositioningError (metres) if the phone wrote it, else a DOP-based guess, else a
default. Heading: see correct.HEADING_SD. Both are 1 sd and feed probable footprints (M5).

Propagation: a phone's compass error is often the same for photos taken minutes apart (a badly
calibrated phone or a local magnetic disturbance), so a correction of one photo can be applied to
its neighbours in time from the same camera, marked "inferred".
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, List, Optional, Tuple


DEFAULT_POSITION_SD_M = 2.0
M_PER_DOP = 5.0          # rough horizontal error per unit of DOP for phone GNSS
POSITION_SD_RANGE = (1.0, 100.0)
# Measured on 34k Mapillary images (spike/MAPILLARY-FINDINGS.md): the change in compass error between
# photos of one sequence is about 4 deg (median) within 10 s, 9 deg within a minute, 13 deg at 1-5 min.
INFERRED_WINDOW_MIN = 1.0
INFERRED_SD_BASE = 4.0       # degrees, 1 sd, for photos taken at the same moment
INFERRED_SD_PER_S = 0.2      # plus this per second apart (10 deg at 30 s, 16 deg at 60 s)


def position_sd(gps_error_m: Optional[float], gps_dop: Optional[float]) -> Tuple[float, str]:
    """(1-sd horizontal position error in metres, source)."""
    lo, hi = POSITION_SD_RANGE
    if gps_error_m is not None and gps_error_m > 0:
        return min(max(gps_error_m, lo), hi), "exif_error"
    if gps_dop is not None and gps_dop > 0:
        return min(max(M_PER_DOP * gps_dop, lo), hi), "exif_dop"
    return DEFAULT_POSITION_SD_M, "default"


def parse_time(value) -> Optional[datetime]:
    """ISO 8601 from the importer; the UTC offset is dropped so all photos compare on local time
    (photos from one phone on one day share it)."""
    if value in (None, "") or str(value) == "NULL":
        return None
    try:
        return datetime.fromisoformat(str(value)[:19])
    except ValueError:
        return None


@dataclass(frozen=True)
class PhotoInfo:
    key: object
    make: Optional[str]
    model: Optional[str]
    time: Optional[datetime]
    heading_exif: Optional[float]
    heading_source: Optional[str]


def heading_offset(corrected_true: float, heading_exif: float) -> float:
    """Correction minus compass, wrapped to [-180, 180)."""
    return (corrected_true - heading_exif + 180.0) % 360.0 - 180.0


def neighbours(source: PhotoInfo, photos: Iterable[PhotoInfo],
               window_min: float = INFERRED_WINDOW_MIN) -> List[PhotoInfo]:
    """Photos that should take the source's compass offset: same make and model, within
    window_min minutes, with a compass heading of their own, and not corrected or set by hand."""
    if source.time is None:
        return []
    out = []
    for p in photos:
        if p.key == source.key or p.time is None or p.heading_exif is None:
            continue
        if (p.make, p.model) != (source.make, source.model):
            continue
        if p.heading_source not in ("exif", "inferred"):
            continue
        if abs((p.time - source.time).total_seconds()) <= window_min * 60.0:
            out.append(p)
    return out


def inferred_sd(gap_s: float) -> float:
    """1-sd heading uncertainty of a correction carried over to a photo gap_s seconds away."""
    return INFERRED_SD_BASE + INFERRED_SD_PER_S * abs(gap_s)


def inferred_heading(p: PhotoInfo, offset: float, source_time=None) -> Tuple[float, str, float]:
    """(heading, source, heading_sd) for a neighbour taking the offset. The sd grows with the time
    between the two photos; without times, the value for a full window is used."""
    gap = (abs((p.time - source_time).total_seconds()) if p.time is not None and source_time is not None
           else INFERRED_WINDOW_MIN * 60.0)
    return (p.heading_exif + offset) % 360.0, "inferred", round(inferred_sd(gap), 2)


def propagate(sources: Iterable[Tuple[PhotoInfo, float]], photos: Iterable[PhotoInfo],
              window_min: float = INFERRED_WINDOW_MIN):
    """Carry compass offsets from corrected photos to their uncorrected neighbours.

    sources: (photo, offset) for each corrected photo. Each neighbour (see `neighbours`) takes the
    offset of the source nearest to it in time. Returns {key: (heading, "inferred", heading_sd)}.
    """
    photos = list(photos)
    sources = list(sources)
    taken = {s.key for s, _ in sources}
    best = {}
    for src, offset in sources:
        for p in neighbours(src, photos, window_min):
            if p.key in taken:
                continue
            gap = abs((p.time - src.time).total_seconds())
            if p.key not in best or gap < best[p.key][0]:
                best[p.key] = (gap, inferred_heading(p, offset, src.time))
    return {k: v for k, (_, v) in best.items()}
