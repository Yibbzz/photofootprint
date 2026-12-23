"""Robust solve from automatic matches, and the do-no-harm verdict. NumPy only.

Matches are (u, v, x, y, z): a pixel in the photo and the 3D point the reference render shows at the matching
pixel. Many are wrong, so: RANSAC over 4-point solves (each anchored to the GPS fix), keep the hypothesis with
the most points within TOL_DEG, re-solve from those, then judge.

Verdicts:
  confident  apply it: enough inliers, at least MIN_SHARE of all matches agree, small turn and move.
  unsure     it passed the do-no-harm limits but few matches agree: show it, let the person decide.
  failed     no hypothesis passed: keep the phone's pose.
On real photos (bench/RESULTS-egenioussBench.md, compass test) the share gate cut wrong corrections to 0-1 in
40 while keeping about 80 % of the good ones.
"""
import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from ..camera import correct

TOL_DEG = 1.5          # a match within this angle of the hypothesis counts as an inlier
ITERATIONS = 200
MIN_INLIERS = 12
MIN_SHARE = 0.5        # share of all matches that must agree for 'confident'
MAX_TURN_DEG = 45.0    # do no harm: never turn the photo further than this from where the search started
MAX_MOVE_SD = 4.0      # ... or move it further than this many GPS standard deviations
RIVAL_DEG = 5.0        # search all round: a direction whose pose differs from the winner's by more than this...
RIVAL_RATIO = 1.5      # ...must have fewer than winner/RIVAL_RATIO agreeing matches (60 no-heading photos: the one
                       # wrong confident result had a rival at 1.28x; 1.5 stopped it, costing 2 of 59 good ones)
COMPASS_SD = 14.0       # deg: the shipped probable-footprint model for phone compasses (Paper G)
COMPASS_GROSS = 0.10    # share of compasses that are off by anything (G: 8-45 % beyond 45 deg by city)
PRIOR_INLIERS = 2.0     # agreeing matches per nat of compass prior: a direction the compass makes unlikely
                        # (log ratio about -4.5 for a gross one) must find about 9 more agreeing matches to win.
                        # K2 test 34: searching all round with this prior recovers grossly wrong compasses at no
                        # cost to good ones; searching all round without it picks wrong headings for good ones.
MIN_POSITION_SD = 1.0  # m: floor for the reported 1-sd position after an automatic fix (bench p90 1.45 m)


def wrap(a):
    return (a + 180.0) % 360.0 - 180.0


@dataclass
class AutoResult:
    verdict: str                       # confident | unsure | failed
    reason: str
    correction: Optional[correct.Correction] = None
    n_matches: int = 0
    n_inliers: int = 0
    start_heading: float = None        # heading the winning search started from (sweep)
    extra: dict = field(default_factory=dict)

    @property
    def inlier_share(self):
        return self.n_inliers / self.n_matches if self.n_matches else 0.0

    def to_json(self):
        c = self.correction
        out = dict(verdict=self.verdict, reason=self.reason, n_matches=self.n_matches, n_inliers=self.n_inliers,
                   inlier_share=round(self.inlier_share, 3), start_heading=self.start_heading, **self.extra)
        if c is not None:
            out.update(heading=c.heading, pitch=c.pitch, roll=c.roll, x=c.x, y=c.y, moved_m=c.moved_m,
                       rms_deg=c.rms_deg, max_deg=c.max_deg, heading_change=c.heading_change,
                       position_sd=max(MIN_POSITION_SD, c.position_sd or 0.0), solved=list(c.solved))
        return out


def robust_solve(camera, centre, heading, pitch, roll, matches, position_sd, rng=None,
                 iterations=ITERATIONS, tol_deg=TOL_DEG):
    """(correction, inlier indices) or (None, empty). Hypotheses that break the do-no-harm limits are skipped."""
    P = np.asarray(matches, float).reshape(-1, 5)
    if len(P) < MIN_INLIERS:
        return None, np.array([], int)
    rng = rng or np.random.default_rng(0)
    best = np.array([], int)
    for _ in range(iterations):
        s = rng.choice(len(P), 4, replace=False)
        try:
            c = correct.solve(camera, centre, heading, pitch, roll, P[s], position_sd=position_sd, multistart=False)
        except Exception:
            continue
        if not _harmless(c, heading, position_sd):
            continue
        e = correct.angular_errors(camera, (c.x, c.y, centre[2]), c.heading, c.pitch, c.roll, P)
        inl = np.nonzero(e < tol_deg)[0]
        if len(inl) > len(best):
            best = inl
    if len(best) < MIN_INLIERS:
        return None, best
    c = correct.solve(camera, centre, heading, pitch, roll, P[best], position_sd=position_sd, multistart=False)
    # one refit on the final model's inliers (the 4-point hypothesis is noisy)
    e = correct.angular_errors(camera, (c.x, c.y, centre[2]), c.heading, c.pitch, c.roll, P)
    inl = np.nonzero(e < tol_deg)[0]
    if len(inl) >= MIN_INLIERS:
        c = correct.solve(camera, centre, heading, pitch, roll, P[inl], position_sd=position_sd, multistart=False)
        best = inl
    if not _harmless(c, heading, position_sd):
        return None, best
    return c, best


def _harmless(c, start_heading, position_sd):
    if abs(wrap(c.heading - start_heading)) > MAX_TURN_DEG:
        return False
    return not (position_sd and c.moved_m > MAX_MOVE_SD * position_sd)


def compass_log_prior(dh, sd=COMPASS_SD, gross=COMPASS_GROSS):
    """Log density of a compass error dh (deg): (1 - gross) N(0, sd) + gross uniform over 360 deg."""
    dh = wrap(dh)
    return math.log((1.0 - gross) * math.exp(-0.5 * (dh / sd) ** 2) / (sd * math.sqrt(2.0 * math.pi)) + gross / 360.0)


def _rank(g, phone_heading):
    """Agreeing matches, minus a penalty for headings the compass makes unlikely (none without a compass)."""
    if phone_heading is None or g[1] is None:
        return float(len(g[2]))
    return len(g[2]) + PRIOR_INLIERS * (compass_log_prior(g[1].heading - phone_heading) - compass_log_prior(0.0))


def judge(candidates, phone_heading=None):
    """candidates: [(start_heading, correction or None, inliers, n_matches)], one per search direction.
    Picks the one with most inliers, weighed against the compass's heavy-tailed prior when there is a compass,
    and gives the verdict."""
    good = [c for c in candidates if c[1] is not None]
    n_all = max((c[3] for c in candidates), default=0)
    if not good:
        why = ("too few matches with the reference" if n_all < MIN_INLIERS
               else "no consistent pose among the matches")
        return AutoResult("failed", why, n_matches=n_all)
    h0, c, inl, n = max(good, key=lambda g: _rank(g, phone_heading))
    # the rival: the strongest other direction whose pose is genuinely different (neighbouring starts often
    # converge on the same, right pose; those support the winner rather than compete with it)
    rivals = [len(g[2]) for g in good if g[1] is not c and abs(wrap(g[1].heading - c.heading)) > RIVAL_DEG]
    rival = max(rivals, default=0)
    if phone_heading is not None:   # report the change from the phone's own heading, not the sweep start
        c = _with_change(c, wrap(c.heading - phone_heading))
    r = AutoResult("confident", "", c, n, len(inl), h0,
                   extra=dict(rival_inliers=rival, n_directions=len(candidates),
                              directions=[[round(g[0], 1), None if g[1] is None else round(g[1].heading, 2),
                                           len(g[2]), g[3]] for g in candidates]))
    if len(candidates) > 1 and rival and len(inl) < RIVAL_RATIO * rival:
        r.verdict = "unsure"
        r.reason = (f"searching all round, another direction fits almost as well ({len(inl)} vs {rival} agreeing "
                    f"matches; needs {RIVAL_RATIO:g}x); check the footprint against the photo before saving")
    elif r.inlier_share < MIN_SHARE:
        r.verdict = "unsure"
        r.reason = (f"only {r.inlier_share:.1%} of {n} matches agree (needs {MIN_SHARE:.0%}); "
                    "check the footprint against the photo before saving")
    else:
        r.reason = f"{len(inl)} of {n} matches agree"
    return r


def _with_change(c, change):
    from dataclasses import replace
    return replace(c, heading_change=change)


GROSS_DIRECTIONS = [90.0, -90.0, 180.0]   # phone compasses that are badly wrong cluster here (Mapillary: 36 % of
                                          # errors over 45 deg lie near +-90 or 180)


def sweep_directions(heading_sd):
    """Start headings (offsets) to try: just the phone's for a usable compass, six around for a bad or missing one."""
    if heading_sd is None or not math.isfinite(heading_sd) or heading_sd > 30.0:
        return [0.0, 60.0, -60.0, 120.0, -120.0, 180.0]
    return [0.0]
