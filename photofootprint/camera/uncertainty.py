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

from .correct import HEADING_SD

DEFAULT_POSITION_SD_M = 8.0
M_PER_DOP = 5.0          # rough horizontal error per unit of DOP for phone GNSS
POSITION_SD_RANGE = (1.0, 100.0)
INFERRED_WINDOW_MIN = 10.0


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


def inferred_heading(p: PhotoInfo, offset: float) -> Tuple[float, str, float]:
    """(heading, source, heading_sd) for a neighbour taking the offset."""
    return (p.heading_exif + offset) % 360.0, "inferred", HEADING_SD["inferred"]
