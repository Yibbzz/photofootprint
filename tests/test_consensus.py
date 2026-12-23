"""Walk consensus and check (photofootprint.auto.consensus): hand-built walks, and agreement with the research code."""
import math

import numpy as np
import pytest

from photofootprint.auto import consensus as cs


def walk(n_windows=6, per_window=8, wrong=None, shift=(12.0, 0.0), noise=0.0, rng=None):
    """Windows of ``per_window`` cameras on a straight line, each sharing half with the next.

    Every window gets a right candidate (truth plus noise) and a wrong one (truth + shift). ``wrong`` lists windows
    whose wrong candidate scores best (comes first). Wrong shifts turn by 70 deg from window to window.
    """
    rng = rng or np.random.default_rng(0)
    step = per_window // 2
    truth = {k: (2.0 * k, 0.0) for k in range(step * (n_windows + 1))}
    wins = []
    for w in range(n_windows):
        keys = range(w * step, w * step + per_window)
        right = cs.Candidate({k: (truth[k][0] + rng.normal(0, noise), truth[k][1] + rng.normal(0, noise)) for k in keys}, 0.6)
        a = math.radians(70 * w)   # wrong candidates differ between windows (incoherent, as Proposition 2 assumes)
        sx, sy = shift[0] * math.cos(a) - shift[1] * math.sin(a), shift[0] * math.sin(a) + shift[1] * math.cos(a)
        bad = cs.Candidate({k: (truth[k][0] + sx, truth[k][1] + sy) for k in keys}, 0.5)
        right.extra["right"], bad.extra["right"] = True, False
        cands = [bad, right] if w in (wrong or ()) else [right, bad]
        if w not in (wrong or ()):
            bad.score = 0.7
        wins.append(cs.Window(cands, id=w))
    return wins


def test_disagreement_median_and_min_shared():
    a = cs.Candidate({1: (0, 0), 2: (0, 0), 3: (0, 0), 4: (0, 0)})
    b = cs.Candidate({2: (3, 4), 3: (0, 1), 4: (0, 2), 9: (50, 50)})
    assert cs.disagreement(a, b) == pytest.approx(2.0)          # distances 5, 1, 2 -> median 2
    assert cs.disagreement(a, cs.Candidate({1: (0, 0), 2: (0, 0)})) is None


def test_consensus_overrides_wrong_best_scores():
    wins = walk(wrong=[2, 3])                                     # windows 2 and 3 score the parallel wall best
    pick = cs.choose(wins)
    assert all(wins[w].candidates[p].extra["right"] for w, p in enumerate(pick))
    assert all(c.accepted for c in cs.check(wins, pick))


def test_check_rejects_disagreeing_neighbours():
    wins = walk(noise=0.0)
    pick = [0, 0, 1, 0, 0, 0]                                     # force window 2 onto the wrong wall
    res = cs.check(wins, pick)
    assert not res[2].accepted and not res[1].accepted and not res[3].accepted
    assert res[0].accepted and res[5].accepted
    assert "disagrees" in res[2].reason


def test_seed_spreads_at_most_to_its_run():
    # window 3 has only the wrong candidate (a seed): consensus must be wrong there, and the check must refuse it
    wins = walk()
    wins[3].candidates = [c for c in wins[3].candidates if not c.extra["right"]]
    res = cs.consensus(wins)
    assert not wins[3].candidates[res[3].index].extra["right"] and not res[3].accepted
    assert sum(not wins[w].candidates[c.index].extra["right"] for w, c in enumerate(res)) <= 2


def test_cap_bounds_a_link():
    wins = walk(n_windows=2, shift=(400.0, 0.0))
    a, b = wins[0].candidates[0], wins[1].candidates[1]
    assert cs.disagreement(a, b) > 100
    assert cs.choose(wins) == [0, 0]


def test_unlinked_windows_and_single_window():
    w1 = cs.Window([cs.Candidate({1: (0, 0), 2: (1, 0), 3: (2, 0)}, 0.5), cs.Candidate({1: (9, 0), 2: (10, 0), 3: (11, 0)}, 0.6)])
    w2 = cs.Window([cs.Candidate({7: (0, 0), 8: (1, 0), 9: (2, 0)}, 0.5)])
    assert cs.choose([w1, w2]) == [0, 0]                          # no shared cameras: best score, no evidence
    res = cs.check([w1, w2], [0, 0])
    assert not res[0].accepted and "no neighbour" in res[0].reason
    assert cs.choose([w1]) == [0] and cs.choose([]) == []


def test_gps_penalty_and_separated_minima():
    assert cs.gps_penalty(3.0, 4.0) == pytest.approx(0.02)
    xs, ys = np.meshgrid(np.arange(-9, 9.01, 0.5), np.arange(-9, 9.01, 0.5), indexing="ij")
    sc = np.minimum(np.hypot(xs - 6, ys), np.hypot(xs + 6, ys) + 0.1)    # two pits 12 m apart
    idx = cs.separated_minima(sc, xs, ys, k=4)
    assert len(idx) == 4 and (xs.ravel()[idx[0]], ys.ravel()[idx[0]]) == (6.0, 0.0)
    assert (xs.ravel()[idx[1]], ys.ravel()[idx[1]]) == (-6.0, 0.0)
    pts = [(xs.ravel()[i], ys.ravel()[i]) for i in idx]
    assert all(math.dist(p, q) >= 3 for p in pts for q in pts if p != q)
    pen = sc.ravel() + cs.gps_penalty(xs.ravel(), ys.ravel(), weight=1.0)
    assert xs.ravel()[cs.separated_minima(pen, xs, ys, k=1)[0]] == 6.0   # symmetric pits: penalty leaves the order


# --- agreement with the research implementation (pf-data/tools/ms_corr.py, consensus and check), transcribed ------
def _ref(ch, cap=5.0):
    def sd(a, ka, b, kb):
        pa = {k: i for i, k in enumerate(ka)}
        sh = [(pa[k], j) for j, k in enumerate(kb) if k in pa]
        if len(sh) < 3:
            return None
        A, B = np.array(a), np.array(b)
        return float(np.median([np.linalg.norm(A[i] - B[j]) for i, j in sh]))
    cost = [np.zeros(len(ch[0]["cands"]))]; back = []
    for w in range(1, len(ch)):
        P = np.array([[min(sd(a["cams"], ch[w - 1]["keys"], b["cams"], ch[w]["keys"]) or 0.0, cap)
                       for a in ch[w - 1]["cands"]] for b in ch[w]["cands"]])
        t = P + cost[-1][None]; back.append(t.argmin(1)); cost.append(t.min(1))
    j = int(cost[-1].argmin()); pick = [j]
    for b in reversed(back):
        j = int(b[j]); pick.append(j)
    pick = pick[::-1]
    acc = []
    for w, r in enumerate(ch):
        c = r["cands"][pick[w]]
        nd = [sd(c["cams"], r["keys"], ch[w2]["cands"][pick[w2]]["cams"], ch[w2]["keys"]) for w2 in (w - 1, w + 1) if 0 <= w2 < len(ch)]
        nd = [d for d in nd if d is not None]
        acc.append(bool(nd and max(nd) < 1))
    return pick, acc


@pytest.mark.parametrize("seed", range(25))
def test_matches_research_code(seed):
    rng = np.random.default_rng(seed)
    n, per, k = int(rng.integers(2, 9)), 10, 4
    truth = rng.normal(0, 30, (per // 2 * (n + 1), 2))
    ch, wins = [], []
    for w in range(n):
        keys = list(range(w * per // 2, w * per // 2 + per))
        cands = []
        for _ in range(k):
            off = rng.normal(0, 4, 2) if rng.random() < 0.6 else np.zeros(2)
            cands.append([truth[i] + off + rng.normal(0, 0.4, 2) for i in keys])
        ch.append({"keys": keys, "cands": [{"cams": c} for c in cands]})
        wins.append(cs.Window([cs.Candidate({kk: tuple(p) for kk, p in zip(keys, c)}) for c in cands]))
    pick_ref, acc_ref = _ref(ch)
    res = cs.consensus(wins)
    assert [c.index for c in res] == pick_ref
    assert [c.accepted for c in res] == acc_ref


def test_coherent_wrong_chain_follows_a_seed():
    # The limit of Proposition 2: if every wrong candidate repeats the same offset (wrong neighbours agree as well as
    # right ones), a single seed can pull the whole walk onto the wrong wall. The check cannot see it either.
    wins = walk(n_windows=5)
    for w in wins:                                    # make all wrong candidates share one offset
        bad = [c for c in w.candidates if not c.extra["right"]][0]
        right = [c for c in w.candidates if c.extra["right"]][0]
        bad.cameras = {k: (p[0] + 12.0, p[1]) for k, p in right.cameras.items()}
    wins[2].candidates = [c for c in wins[2].candidates if not c.extra["right"]]
    res = cs.consensus(wins)
    assert all(not wins[w].candidates[c.index].extra["right"] for w, c in enumerate(res))
    assert all(c.accepted for c in res)
