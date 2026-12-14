"""Random true camera poses on open ground: DSM within OPEN_M of the DTM for every cell within CLEAR_M of
the camera (street, park or yard, not under a tree or inside a building). Eye height 1.6 m above the DTM."""
import numpy as np
from photofootprint.camera.model import Pose

OPEN_M, CLEAR_M = 0.3, 3.0


def open_ground(dsm_win, dtm_win, x, y):
    r, c = dsm_win.cell_of(x, y)
    n = int(np.ceil(CLEAR_M / dsm_win.res))
    a = dsm_win.z[max(r - n, 0):r + n + 1, max(c - n, 0):c + n + 1]
    r2, c2 = dtm_win.cell_of(x, y)
    b = dtm_win.z[max(r2 - n, 0):r2 + n + 1, max(c2 - n, 0):c2 + n + 1]
    if a.shape != b.shape or a.size == 0 or np.isnan(a).any() or np.isnan(b).any():
        return None
    return float(b[n, n]) if np.max(a - b) < OPEN_M else None


def random_poses(dsm, dtm, box, k, rng, pitch_sd=4.0, roll_sd=1.5, tries=20000):
    """k poses inside box (x0, y0, x1, y1), uniform heading, pitch ~ N(0, pitch_sd), roll ~ N(0, roll_sd)."""
    out = []
    for _ in range(tries):
        if len(out) == k:
            break
        x, y = rng.uniform(box[0], box[2]), rng.uniform(box[1], box[3])
        g = open_ground(dsm.window(x, y, 6), dtm.window(x, y, 6), x, y)
        if g is None:
            continue
        out.append(Pose(x, y, g + 1.6, float(rng.uniform(0, 360)), float(rng.normal(0, pitch_sd)),
                        float(rng.normal(0, roll_sd))))
    return out
