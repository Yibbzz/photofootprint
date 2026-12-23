"""Choosing and checking window fits along a walk by agreement with their neighbours.

A walk of photos is fitted in overlapping windows (consecutive photos, each window sharing about half its cameras
with the next). Each window keeps K candidate placements: the best separated minima of its own fit, best score first.
The fit's own score cannot tell the right wall from a parallel wrong one (both can leave the same residuals), but
neighbouring windows can: where they share cameras, right candidates place those cameras in the same spot.

``choose`` picks one candidate per window along the walk, minimising the summed disagreement between neighbours on
their shared cameras (median distance, capped), with no score term: hidden-Markov map matching with a transition cost
only, solved exactly by Viterbi. ``check`` then accepts a window only if every neighbour it shares cameras with places
them within ``accept_m``; a rejected window should keep the photos' recorded poses and be reported as unsure.

Consensus can only fail through windows that have no right candidate, unless wrong candidates agree with each other as
well as right ones (paper K2, Propositions 2 and 3). ``gps_penalty`` is the optional prior that lowers such windows: add
it to each grid point's score before the K candidates are taken.

Pure numpy, no QGIS: the helper or a bench script calls it with the window fits' candidate placements.
"""
from dataclasses import dataclass, field
from typing import Dict, Hashable, List, Optional, Sequence, Tuple

import numpy as np

CAP_M = 5.0          # disagreement cap: beyond this two placements are simply "different walls"
ACCEPT_M = 1.0       # the check: neighbours must place the shared cameras within this
MIN_SHARED = 3       # fewer shared cameras than this: the link carries no evidence
GPS_WEIGHT = 0.02    # the GPS rule, w * (shift / GPS_SCALE_M)^2, in the fit score's units (mean truncated distance, m)
GPS_SCALE_M = 5.0


@dataclass
class Candidate:
    """One placement of a window: camera id -> corrected horizontal position (x, y), and the fit's score."""
    cameras: Dict[Hashable, Tuple[float, float]]
    score: float = 0.0
    extra: dict = field(default_factory=dict)      # caller's data (turn, shift, scale, ...), passed through


@dataclass
class Window:
    """A window and its candidates, best score first (ties in the consensus go to the earlier candidate)."""
    candidates: List[Candidate]
    id: Optional[Hashable] = None


@dataclass
class Choice:
    """The consensus pick for one window and the check's verdict."""
    window: Optional[Hashable]
    index: int                     # index of the chosen candidate
    accepted: bool                 # the check passed
    neighbour_m: List[float]       # disagreement with each neighbour that shares cameras (uncapped)
    reason: str


def disagreement(a: Candidate, b: Candidate, min_shared: int = MIN_SHARED) -> Optional[float]:
    """Median distance between two placements of the cameras they share; None if fewer than ``min_shared``."""
    shared = [k for k in a.cameras if k in b.cameras]
    if len(shared) < min_shared:
        return None
    pa = np.array([a.cameras[k] for k in shared], float)
    pb = np.array([b.cameras[k] for k in shared], float)
    return float(np.median(np.hypot(*(pa - pb).T)))


def choose(windows: Sequence[Window], cap_m: float = CAP_M, min_shared: int = MIN_SHARED) -> List[int]:
    """One candidate per window, in walk order, minimising the summed capped disagreement between neighbours.

    Links whose windows share too few cameras cost nothing, so the walk splits there into independent parts.
    """
    if not windows:
        return []
    if any(not w.candidates for w in windows):
        raise ValueError("every window needs at least one candidate")
    cost = np.zeros(len(windows[0].candidates))
    back = []
    for prev, cur in zip(windows[:-1], windows[1:]):
        link = np.zeros((len(cur.candidates), len(prev.candidates)))
        for i, b in enumerate(cur.candidates):
            for j, a in enumerate(prev.candidates):
                d = disagreement(a, b, min_shared)
                link[i, j] = 0.0 if d is None else min(d, cap_m)
        total = link + cost[None, :]
        back.append(total.argmin(1))
        cost = total.min(1)
    j = int(cost.argmin())
    pick = [j]
    for b in reversed(back):
        j = int(b[j])
        pick.append(j)
    return pick[::-1]


def check(windows: Sequence[Window], pick: Sequence[int], accept_m: float = ACCEPT_M,
          min_shared: int = MIN_SHARED) -> List[Choice]:
    """Accept a window if every neighbour sharing cameras with it places them within ``accept_m``.

    A window with no neighbour that shares cameras cannot be checked and is not accepted.
    """
    out = []
    for w, win in enumerate(windows):
        c = win.candidates[pick[w]]
        nd = []
        for w2 in (w - 1, w + 1):
            if 0 <= w2 < len(windows):
                d = disagreement(c, windows[w2].candidates[pick[w2]], min_shared)
                if d is not None:
                    nd.append(d)
        if not nd:
            ok, why = False, "no neighbour shares cameras with this window"
        elif max(nd) < accept_m:
            ok, why = True, f"neighbours agree within {max(nd):.2f} m"
        else:
            ok, why = False, f"a neighbour disagrees by {max(nd):.2f} m (limit {accept_m:g} m)"
        out.append(Choice(win.id, int(pick[w]), ok, nd, why))
    return out


def consensus(windows: Sequence[Window], cap_m: float = CAP_M, accept_m: float = ACCEPT_M,
              min_shared: int = MIN_SHARED) -> List[Choice]:
    """``choose`` then ``check``."""
    return check(windows, choose(windows, cap_m, min_shared), accept_m, min_shared)


def gps_penalty(dx, dy, weight: float = GPS_WEIGHT, scale_m: float = GPS_SCALE_M):
    """The GPS rule: weight * (shift / scale)^2 for a shift (dx, dy) from the start, in metres (arrays allowed)."""
    return weight * (np.asarray(dx, float) ** 2 + np.asarray(dy, float) ** 2) / scale_m ** 2


def separated_minima(scores, xs, ys, k: int = 4, min_sep_m: float = 3.0) -> List[int]:
    """Indices of the ``k`` best grid points at least ``min_sep_m`` apart (greedy, best first): a window's candidates.

    ``scores``, ``xs``, ``ys`` are flat arrays over the search grid (already including ``gps_penalty`` if used).
    """
    scores, xs, ys = (np.asarray(a, float).ravel() for a in (scores, xs, ys))
    out: List[int] = []
    for j in np.argsort(scores, kind="stable"):
        if all(np.hypot(xs[j] - xs[i], ys[j] - ys[i]) >= min_sep_m for i in out):
            out.append(int(j))
            if len(out) == k:
                break
    return out
