"""Building heights from open elevation models: a home-made LoD1 (flat-roofed blocks) from any outline layer.

For each outline, ground = median terrain (DTM) and height = median of surface minus terrain (DSM - DTM) over the
cells inside it. That is how the K4 tests built LoD1 from OSM outlines and open lidar (median height, flat roof). On
the egenioussBench photos it placed single photos within 5 m and 10 deg 6.6 points less often than official LoD2. For
walks only the outlines matter.
"""
import math

MIN_HEIGHT = 2.0          # lower outlines are sheds, walls or bad cells: no height is given
MIN_CELLS = 4


def median(values):
    v = sorted(x for x in values if x is not None and math.isfinite(x))
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


def block_height(dsm_cells, dtm_cells, min_height=MIN_HEIGHT, min_cells=MIN_CELLS):
    """(ground, height) from paired DSM and DTM cell values inside one outline, or (None, None) when there are too few
    valid cells or the block is lower than min_height. Cells with either value missing are skipped."""
    pairs = [(s, t) for s, t in zip(dsm_cells, dtm_cells)
             if s is not None and t is not None and math.isfinite(s) and math.isfinite(t)]
    if len(pairs) < min_cells:
        return None, None
    ground = median([t for _, t in pairs])
    height = median([s - t for s, t in pairs])
    if height is None or height < min_height:
        return None, None
    return ground, height
