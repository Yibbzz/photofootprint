"""Fitting a walk of photos to LoD2 building footprints from their facade depth (paper K2's method).

Each photo gives facade points: metric depth at the pixels a segmenter labels as building, lifted with the photo's
recorded rotation to horizontal offsets from its camera. A window of consecutive photos is then moved as one rigid
block, by a turn about its centre and a shift, so that its points fall on the outer walls of the footprints. The score
is the mean truncated distance of the points to the walls (outside a footprint: distance to it; inside: depth behind
the wall, more than ``INSIDE_MISS_M`` counts as a full miss). The block's turn and shift are searched on a grid; the
window keeps its K best separated minima as candidates, and ``consensus`` picks one per window along the walk and checks
it against its neighbours (see consensus.py). A rejected window keeps the recorded poses and is reported as unsure.

The score alone cannot tell the right wall from a parallel wrong one: that is what the consensus is for.

Pure numpy (scipy used for the distance transform when present). The helper supplies depth and labels; this module
does not import torch.
"""
import math
import re
from dataclasses import dataclass
from typing import Dict, Hashable, List, Optional, Sequence

import numpy as np

from . import consensus as cons

TRUNC_M = 2.0              # distance truncation of the wall field
INSIDE_MISS_M = 0.7        # deeper than this behind a wall counts as a full miss
CELL_M = 0.2               # wall field resolution
MARGIN_M = 40.0            # field extent beyond the cameras: search shift + point range
COARSE_TURNS = np.arange(-6.0, 6.0 + 1e-9, 0.5)
COARSE_SHIFTS = np.arange(-9.0, 9.0 + 1e-9, 0.5)
FINE_TURN, FINE_TURN_STEP = 0.5, 0.1
FINE_SHIFT, FINE_SHIFT_STEP = 0.6, 0.1
K = 4                      # candidates per window
MIN_SEP_M = 3.0            # candidates at least this far apart (shift)
SEG = 40                   # photos per window; windows step by SEG // 2
PTS_PER_PHOTO = 60
MIN_DEPTH_M, MAX_DEPTH_M = 2.0, 50.0
MAX_HEIGHT_M = 12.0        # points higher than this above the camera are dropped (roofs, sky errors)
MIN_PTS_PHOTO = 10         # photos with fewer facade points do not take part
BUILDING_CLASSES = ("wall", "building", "house", "skyscraper", "tower")   # ADE20K names


# ---------------------------------------------------------------- footprints and the wall field

def read_footprints(paths: Sequence[str], bbox=None) -> List[np.ndarray]:
    """Ground-surface rings (N x 2, map CRS) of every building in CityGML files; optionally only those touching bbox
    (xmin, ymin, xmax, ymax)."""
    rings = []
    for p in paths:
        with open(p, encoding="utf-8", errors="ignore") as f:
            txt = f.read()
        for m in re.finditer(r"<bldg:GroundSurface\b.*?</bldg:GroundSurface>", txt, re.S):
            for attrs, pl in re.findall(r"<gml:posList([^>]*)>([^<]+)</gml:posList>", m.group(0)):
                dim = re.search(r'srsDimension="(\d)"', attrs)
                v = np.array(pl.split(), float)
                d = int(dim.group(1)) if dim else (3 if len(v) % 3 == 0 else 2)
                v = v[: len(v) // d * d].reshape(-1, d)[:, :2]
                if len(v) < 3:
                    continue
                if bbox is not None and (v[:, 0].max() < bbox[0] or v[:, 0].min() > bbox[2]
                                         or v[:, 1].max() < bbox[1] or v[:, 1].min() > bbox[3]):
                    continue
                rings.append(v)
    return rings


def _fill(mask, ring, x0, y1, cell):
    """Even-odd fill of one ring into mask (cell centres), OR-ed with what is there."""
    j = (ring[:, 0] - x0) / cell - 0.5
    i = (y1 - ring[:, 1]) / cell - 0.5
    i0, i1 = max(int(math.floor(i.min())), 0), min(int(math.ceil(i.max())) + 1, mask.shape[0])
    j0, j1 = max(int(math.floor(j.min())), 0), min(int(math.ceil(j.max())) + 1, mask.shape[1])
    if i0 >= i1 or j0 >= j1:
        return
    I = np.arange(i0, i1, dtype=float)[:, None]
    J = np.arange(j0, j1, dtype=float)[None, :]
    inside = np.zeros((i1 - i0, j1 - j0), bool)
    ia, ja = i, j
    ib, jb = np.roll(i, -1), np.roll(j, -1)
    for a_i, a_j, b_i, b_j in zip(ia, ja, ib, jb):
        if a_i == b_i:
            continue
        cross = (a_i > I) != (b_i > I)                              # rows the edge spans
        jx = a_j + (I - a_i) * (b_j - a_j) / (b_i - a_i)
        inside ^= cross & (J < jx)
    mask[i0:i1, j0:j1] |= inside


def _shift_min(a, r, fill):
    """Grey erosion with a (2r+1)^2 square (min over shifts); edges padded with ``fill``."""
    p = np.pad(a, r, constant_values=fill)
    out = a.copy()
    for di in range(-r, r + 1):
        for dj in range(-r, r + 1):
            np.minimum(out, p[r + di:r + di + a.shape[0], r + dj:r + dj + a.shape[1]], out=out)
    return out


def _edt(mask, cell, limit):
    """Distance (m) from each False cell to the nearest True cell, exact up to ``limit`` (then >= limit)."""
    try:
        from scipy.ndimage import distance_transform_edt
        return distance_transform_edt(~mask) * cell
    except ImportError:
        r = int(math.ceil(limit / cell))
        d = np.where(mask, 0.0, np.inf)
        p = np.pad(d, r, constant_values=np.inf)
        out = d.copy()
        for di in range(-r, r + 1):
            for dj in range(-r, r + 1):
                np.minimum(out, p[r + di:r + di + d.shape[0], r + dj:r + dj + d.shape[1]] + math.hypot(di, dj) * cell,
                           out=out)
        return np.minimum(out, limit + cell)


@dataclass
class WallField:
    """Truncated distance to the outer walls on a grid: 0 on a wall, rising to ``trunc`` away from it."""
    d: np.ndarray
    x0: float
    y1: float
    cell: float
    trunc: float

    @classmethod
    def from_rings(cls, rings, bbox, cell=CELL_M, trunc=TRUNC_M, inside_miss=INSIDE_MISS_M):
        x0, y0, x1, y1 = bbox
        shape = (int(math.ceil((y1 - y0) / cell)) + 1, int(math.ceil((x1 - x0) / cell)) + 1)
        mask = np.zeros(shape, bool)
        for r in rings:
            _fill(mask, r, x0, y1, cell)
        k = max(1, int(round(0.2 / cell)))                     # close slivers between touching buildings
        mask = _close(mask, k)
        dout = _edt(mask, cell, trunc)
        din = _edt(~mask, cell, inside_miss)
        d = np.where(mask, np.where(din > inside_miss, trunc, din), np.minimum(dout, trunc)).astype(np.float32)
        return cls(d, x0, y1, cell, trunc)

    def __call__(self, px, py):
        j = np.floor((np.asarray(px) - self.x0) / self.cell).astype(np.int64)
        i = np.floor((self.y1 - np.asarray(py)) / self.cell).astype(np.int64)
        ok = (i >= 0) & (i < self.d.shape[0]) & (j >= 0) & (j < self.d.shape[1])
        v = self.d[np.clip(i, 0, self.d.shape[0] - 1), np.clip(j, 0, self.d.shape[1] - 1)]
        return np.where(ok, v, self.trunc)


def _close(mask, k):
    """Binary closing with a (2k+1)^2 square: dilate then erode."""
    dil = ~_shift_min(~mask, k, True)
    return _shift_min(dil, k, True)


# ---------------------------------------------------------------- facade points

def facade_offsets(depth, labels, building_ids, focal_px, cx, cy, R, n=PTS_PER_PHOTO, rng=None, stride=8, slack=1.0):
    """Horizontal offsets (n x 2, world frame) from the camera to facade points of one photo.

    With ``slack`` > 1 (depth scale not yet known) the depth and height limits are widened by that factor and the
    points are returned with their height (n x 3), for ``rescale`` to apply the scale and the limits later.

    depth: H x W z-depth in metres (along the optical axis); labels: H x W class ids at the same size; R: the photo's
    recorded camera-to-world rotation (camera x right, y forward, z up). Pixels are sampled on a ``stride`` grid.
    """
    H, W = depth.shape
    v, u = np.mgrid[stride // 2:H:stride, stride // 2:W:stride]
    u, v = u.ravel(), v.ravel()
    lab = np.isin(labels[v, u], list(building_ids))
    dep = depth[v, u].astype(float)
    ray = np.stack([(u + 0.5 - cx) / focal_px, np.ones(len(u)), (cy - v - 0.5) / focal_px], -1)
    P = (ray * dep[:, None]) @ np.asarray(R).T
    ok = (lab & np.isfinite(dep) & (dep > MIN_DEPTH_M / slack) & (dep < MAX_DEPTH_M * slack)
          & (P[:, 2] < MAX_HEIGHT_M * slack))
    P = P[ok] if slack > 1 else P[ok, :2]
    if len(P) > n:
        P = P[(rng or np.random.default_rng(0)).choice(len(P), n, replace=False)]
    return P


def rescale(P, scale, n=PTS_PER_PHOTO, rng=None):
    """Points from ``facade_offsets(..., slack > 1)`` at a depth scale: the limits applied, at most n kept (x, y)."""
    P = np.asarray(P, float) * scale
    if len(P) == 0:
        return P[:, :2]
    h = np.hypot(P[:, 0], P[:, 1])
    P = P[(h > MIN_DEPTH_M) & (h < MAX_DEPTH_M) & (P[:, 2] < MAX_HEIGHT_M), :2]
    if len(P) > n:
        P = P[(rng or np.random.default_rng(0)).choice(len(P), n, replace=False)]
    return P


# ---------------------------------------------------------------- the window search

def rot2(deg):
    """2 x 2 matrix turning world vectors clockwise by ``deg`` (a heading increase)."""
    a = -math.radians(deg)
    return np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])


def score_grid(field, cam_xy, off, centre, turns, sx, sy, chunk=256):
    """Mean wall distance for every (turn, shift): array (len(turns), len(sx) * len(sy)), shifts ``ij``-flattened."""
    GX, GY = np.meshgrid(sx, sy, indexing="ij")
    GX, GY = GX.ravel(), GY.ravel()
    out = np.empty((len(turns), len(GX)), np.float32)
    for t, r in enumerate(turns):
        R = rot2(r)
        base = (cam_xy - centre) @ R.T + centre + off @ R.T
        for k in range(0, len(GX), chunk):
            out[t, k:k + chunk] = field(base[None, :, 0] + GX[k:k + chunk, None],
                                        base[None, :, 1] + GY[k:k + chunk, None]).mean(1)
    return out, GX, GY


@dataclass
class Placement:
    turn: float
    dx: float
    dy: float
    score: float          # mean wall distance (m), plus the GPS rule if used


def window_candidates(field, cam_xy, off, centre, k=K, prior_w=cons.GPS_WEIGHT) -> List[Placement]:
    """The ``k`` best separated minima of the coarse search, each refined on the fine grid."""
    sc, GX, GY = score_grid(field, cam_xy, off, centre, COARSE_TURNS, COARSE_SHIFTS, COARSE_SHIFTS)
    env, arg = sc.min(0), COARSE_TURNS[sc.argmin(0)]
    env = env + (cons.gps_penalty(GX, GY, prior_w) if prior_w else 0.0)
    out = []
    for j in cons.separated_minima(env, GX, GY, k, MIN_SEP_M):
        turns = np.arange(arg[j] - FINE_TURN, arg[j] + FINE_TURN + 1e-9, FINE_TURN_STEP)
        sx = np.arange(GX[j] - FINE_SHIFT, GX[j] + FINE_SHIFT + 1e-9, FINE_SHIFT_STEP)
        sy = np.arange(GY[j] - FINE_SHIFT, GY[j] + FINE_SHIFT + 1e-9, FINE_SHIFT_STEP)
        f, fx, fy = score_grid(field, cam_xy, off, centre, turns, sx, sy)
        f = f + (cons.gps_penalty(fx, fy, prior_w)[None, :] if prior_w else 0.0)
        t, s = np.unravel_index(int(f.argmin()), f.shape)
        out.append(Placement(float(turns[t]), float(fx[s]), float(fy[s]), float(f[t, s])))
    return sorted(out, key=lambda p: p.score)


def place(xy, centre, p: Placement):
    """Camera position(s) after a window placement."""
    return (np.asarray(xy, float) - centre) @ rot2(p.turn).T + centre + (p.dx, p.dy)


SCALES = np.geomspace(0.4, 2.5, 25)      # depth scale factors tried for a walk (about 8 % apart)
SCALE_WINDOWS = 6                       # windows (spread along the walk) used to estimate it


def _stack(ids, cam_xy, offsets, members, scale=1.0):
    cxy = np.concatenate([np.repeat(cam_xy[i][None], len(offsets[ids[i]]), 0) for i in members])
    off = np.concatenate([offsets[ids[i]] for i in members]) * scale
    return cxy, off, cam_xy[members].mean(0)


def estimate_scale(ids, cam_xy, offsets, field, seg=SEG, scales=SCALES, n_windows=SCALE_WINDOWS, log=lambda *a: None):
    """One depth scale for a walk: the factor whose facade points sit best on the walls (coarse search, best score
    summed over ``n_windows`` windows spread along the walk), refined by a parabola through its neighbours.

    Monocular depth models that do not know the camera's focal length are off by a steady factor (ZoeDepth on phone
    photos: about 1.9); left uncorrected, the walls the points fit are wrong ones that agree with each other, so the
    consensus check cannot catch them.
    """
    ids = list(ids)
    use = [i for i, a in enumerate(ids) if a in offsets and len(offsets[a]) >= MIN_PTS_PHOTO]
    wins = windows_of(len(use), seg)
    pick = [wins[int(k)] for k in np.unique(np.linspace(0, len(wins) - 1, min(n_windows, len(wins))).round())]
    total = np.zeros(len(scales))
    for s, e in pick:
        members = use[s:e]
        cxy, off, centre = _stack(ids, cam_xy, offsets, members)
        for k, sc in enumerate(scales):
            g, _, _ = score_grid(field, cxy, off * sc, centre, COARSE_TURNS[::2], COARSE_SHIFTS[::2], COARSE_SHIFTS[::2])
            total[k] += g.min()
    k = int(total.argmin())
    best = float(scales[k])
    if 0 < k < len(scales) - 1:                                  # parabola in log-scale through the three points
        y0, y1, y2 = total[k - 1:k + 2]
        den = y0 - 2 * y1 + y2
        if den > 0:
            step = math.log(scales[k + 1] / scales[k])
            best = float(scales[k] * math.exp(0.5 * (y0 - y2) / den * step))
    log(f"depth scale {best:.3f} (from {len(pick)} windows; score {total[k] / len(pick):.3f} vs "
        f"{total[len(scales) // 2] / len(pick):.3f} at scale {scales[len(scales) // 2]:.2f})")
    return best, total / max(len(pick), 1)


# ---------------------------------------------------------------- a walk

def weak_axis(field, pts, near=1.0):
    """Proposition 1's weak direction for points placed on the wall field: the information I = sum n n^T over the unit
    wall normals at points within ``near`` m of a wall. Returns (bearing of the weak axis in degrees clockwise from the
    grid's +y, 0-180; ratio lambda_min / lambda_max, 0 = one wall direction only, 1 = walls of all directions), or
    (None, None) when fewer than 10 points lie near walls. The position is least certain along that bearing."""
    pts = np.asarray(pts, float)
    if len(pts) == 0:
        return None, None
    h = field.cell
    near_pts = pts[field(pts[:, 0], pts[:, 1]) < near]
    if len(near_pts) < 10:
        return None, None
    I = np.zeros((2, 2)); used = 0
    for t in np.linspace(0, 2 * math.pi, 8, endpoint=False):     # the field is flat on the wall itself: probe 0.5 m off
        q = near_pts + 0.5 * np.array([math.cos(t), math.sin(t)])
        gx = (field(q[:, 0] + h, q[:, 1]) - field(q[:, 0] - h, q[:, 1])) / (2 * h)
        gy = (field(q[:, 0], q[:, 1] + h) - field(q[:, 0], q[:, 1] - h)) / (2 * h)
        g = np.c_[gx, gy]; m = np.linalg.norm(g, axis=1); k = m > 0.5
        n = g[k] / m[k, None]; I += n.T @ n; used += int(k.sum())
    if used < 10:
        return None, None
    n = None
    lam, U = np.linalg.eigh(I)
    u = U[:, 0]
    return float(math.degrees(math.atan2(u[0], u[1])) % 180.0), float(lam[0] / max(lam[1], 1e-9))


CERT_GAP = 0.05        # Proposition 4: a window is certified if its choice is its best fit by more than this (m)
WALL_FLOOR = 0.05      # below this share of points within 0.5 m of a wall the fit has nothing real to hold (indoors)


def wall_share(field, pts, near=0.5):
    """Share of placed facade points within ``near`` m of a wall."""
    pts = np.asarray(pts, float)
    return float(np.mean(field(pts[:, 0], pts[:, 1]) < near)) if len(pts) else 0.0


SCALE_TOL = 0.10           # calibration shots must agree within this (relative) to be used


def wall_depth(depth, labels=None, building_ids=(), box=0.4):
    """Median depth of a square-on wall photo: the central box (share `box` of width and height), building pixels only
    when labels are given and at least a quarter of the box is building."""
    h, w = depth.shape
    y0, y1 = int(h * (1 - box) / 2), int(h * (1 + box) / 2); x0, x1 = int(w * (1 - box) / 2), int(w * (1 + box) / 2)
    d = depth[y0:y1, x0:x1]
    if labels is not None and len(building_ids):
        m = np.isin(labels[y0:y1, x0:x1], list(building_ids))
        if m.mean() >= 0.25:
            d = d[m]
    d = d[np.isfinite(d) & (d > 0)]
    return float(np.median(d)) if d.size else float("nan")


def calibrate_scale(shots, tol=SCALE_TOL):
    """shots: [(measured median depth, true distance to the wall in m)]. The depth scale is the median of true/measured;
    it is usable only if every shot lies within `tol` of it. Returns (scale, spread, ok)."""
    r = np.array([t / m for m, t in shots if m and np.isfinite(m) and m > 0 and t > 0])
    if len(r) < 3:
        return float("nan"), float("nan"), False
    s = float(np.median(r)); spread = float(np.max(np.abs(r / s - 1)))
    return s, spread, spread <= tol


@dataclass
class PhotoFit:
    id: Hashable
    verdict: str                  # confident | unsure | failed
    reason: str
    x: Optional[float] = None
    y: Optional[float] = None
    turn: Optional[float] = None  # heading change, degrees (clockwise)
    moved_m: Optional[float] = None
    window: Optional[int] = None
    axis_deg: Optional[float] = None    # weak_axis of the window at its fitted pose: least certain along this bearing
    axis_ratio: Optional[float] = None
    gap_m: Optional[float] = None       # second-best minus best fit of the window (Proposition 4)
    certified: Optional[bool] = None    # choice is the best fit, gap > CERT_GAP, and enough points on walls
    wall_share: Optional[float] = None  # share of the window's points within 0.5 m of a wall at the fitted pose


def windows_of(n, seg=SEG):
    """Index ranges of overlapping windows over n photos in walk order (step seg // 2; the last one ends at n)."""
    if n <= seg:
        return [(0, n)]
    step = max(1, seg // 2)
    starts = list(range(0, n - seg + 1, step))
    if starts[-1] + seg < n:
        starts.append(n - seg)
    return [(s, s + seg) for s in starts]


def fit_walk(ids, cam_xy, offsets: Dict[Hashable, np.ndarray], field, seg=SEG, k=K, prior_w=cons.GPS_WEIGHT,
             log=lambda *a: None) -> List[PhotoFit]:
    """Fit a walk: ids and cam_xy (recorded positions) in walk order; offsets per id from ``facade_offsets``.

    Returns one PhotoFit per id. A photo's result comes from the accepted window whose centre is nearest it; photos in
    no accepted window keep their recorded pose (unsure).
    """
    ids = list(ids)
    cam_xy = np.asarray(cam_xy, float)
    use = [i for i, a in enumerate(ids) if a in offsets and len(offsets[a]) >= MIN_PTS_PHOTO]
    res = {a: PhotoFit(a, "unsure", "too few facade points to take part") for a in ids}
    if len(use) < 3:
        return [res[a] for a in ids]
    wins, meta = [], []
    for w, (s, e) in enumerate(windows_of(len(use), seg)):
        members = use[s:e]
        cxy, off, centre = _stack(ids, cam_xy, offsets, members)
        cands = window_candidates(field, cxy, off, centre, k, prior_w)
        log(f"window {w + 1}: {len(members)} photos, best score {cands[0].score:.3f}, "
            f"turn {cands[0].turn:+.1f} deg, shift {cands[0].dx:+.1f}, {cands[0].dy:+.1f} m")
        wins.append(cons.Window([cons.Candidate({ids[i]: tuple(place(cam_xy[i], centre, p)) for i in members}, p.score,
                                                dict(placement=p)) for p in cands], w))
        meta.append((members, centre))
    choices = cons.consensus(wins)
    best = {}
    for w, (ch, (members, centre)) in enumerate(zip(choices, meta)):
        p = wins[w].candidates[ch.index].extra["placement"]
        axis, cert = (None, None), (None, None, None)
        if ch.accepted:
            cxy, off, _ = _stack(ids, cam_xy, offsets, members)
            Rm = rot2(p.turn)
            placed = (cxy - centre) @ Rm.T + centre + off @ Rm.T + (p.dx, p.dy)
            axis = weak_axis(field, placed)
            sc = sorted(c.score for c in wins[w].candidates)
            gap = float(sc[1] - sc[0]) if len(sc) > 1 else None
            ws = wall_share(field, placed)
            is_best = wins[w].candidates[ch.index].score <= sc[0] + 1e-12
            cert = (gap, bool(is_best and gap is not None and gap > CERT_GAP and ws >= WALL_FLOOR), ws)
        for i in members:
            d = float(np.hypot(*(cam_xy[i] - centre)))
            if ch.accepted and (ids[i] not in best or d < best[ids[i]][0]):
                x, y = place(cam_xy[i], centre, p)
                best[ids[i]] = (d, PhotoFit(ids[i], "confident", ch.reason, float(x), float(y), p.turn,
                                            float(np.hypot(x - cam_xy[i][0], y - cam_xy[i][1])), w, *axis, *cert))
            elif ids[i] not in best:
                res[ids[i]] = PhotoFit(ids[i], "unsure", f"window {w + 1}: {ch.reason}; recorded pose kept", window=w)
    for a, (_, f) in best.items():
        res[a] = f
    return [res[a] for a in ids]
