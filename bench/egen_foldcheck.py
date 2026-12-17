"""LoD2 as a check on false joins (after Heinly et al.'s conflicting observations): fold a leg of the correctly placed
egenioussBench block (turn it about its first camera) and test whether sliding windows of W photos flag it. Per
window: the gain of the best local turn + shift on the facade-depth score (bench.egen_depthblock). Threshold = 95th
percentile of the unfolded windows (5 % false alarms). Usage: python -m bench.egen_foldcheck OUT.json  env W"""
import json, math, os, sys
OUTF = sys.argv[1]; sys.argv = [sys.argv[0], "/dev/null"]
src = open(os.path.join(os.path.dirname(__file__), "egen_depthblock.py"), encoding="utf-8").read()
exec(src[:src.index("\nt0 = time.time()\ns0 = ")])
W = int(os.environ.get("W", "20"))
order = np.argsort([c.name for c in fit]); rank = np.empty(len(fit), int); rank[order] = np.arange(len(fit))
seq = rank[pid]                                                  # position of each point's photo along the walk
steps = [math.hypot(fit[order[i + 1]].x - fit[order[i]].x, fit[order[i + 1]].y - fit[order[i]].y) for i in range(len(fit) - 1)]
print(f"walk: median step {np.median(steps):.2f} m, p95 {np.percentile(steps, 95):.2f} m", flush=True)
# 1) place the block correctly (whole-block fit), as the starting state
b = search(np.arange(-6, 6.01, 0.5), np.arange(-8, 8.01, 0.5), np.arange(-8, 8.01, 0.5))
Rm = rotm(b[1]); C0b = C0.copy()
CAM = (Rm @ (cam_xy - C0b).T).T + C0b + (b[2], b[3]); OFF = (Rm @ offsets.T).T
print(f"block placed: turn {b[1]:+.1f}, shift ({b[2]:+.1f}, {b[3]:+.1f}), score {b[0]:.3f}", flush=True)


def wscore(cx, of, r=0.0, sx=0.0, sy=0.0, c0=None):
    R = rotm(r); c0 = cx.mean(0) if c0 is None else c0
    P = (R @ (cx - c0).T).T + c0 + (R @ of.T).T + (sx, sy)
    return dfield(P[:, 0], P[:, 1]).mean()


def local_gain(cx, of):
    c0 = cx.mean(0); s0 = wscore(cx, of, c0=c0); best = s0
    GX, GY = np.meshgrid(np.arange(-8, 8.01, 1.0), np.arange(-8, 8.01, 1.0)); GX, GY = GX.ravel(), GY.ravel()
    for r in np.arange(-180, 180, 5.0):
        R = rotm(r); base = (R @ (cx - c0).T).T + c0 + (R @ of.T).T
        sc = dfield(base[None, :, 0] + GX[:, None], base[None, :, 1] + GY[:, None]).mean(1)
        best = min(best, sc.min())
    return s0, s0 - best


def windows(cam, off, stride=10):
    out = []
    for a in range(0, len(fit) - W + 1, stride):
        m = (seq >= a) & (seq < a + W)
        out.append((int(a), *map(float, local_gain(cam[m], off[m]))))
    return out


base = windows(CAM, OFF)
s_thr = np.percentile([w[1] for w in base], 95); g_thr = np.percentile([w[2] for w in base], 95)
print(f"unfolded: {len(base)} windows; window score median {np.median([w[1] for w in base]):.3f} (95th {s_thr:.3f}); "
      f"local gain median {np.median([w[2] for w in base]):.3f} (95th {g_thr:.3f})", flush=True)
res = []
for L in (20, 40):
    for th in (5, 10, 20, 45, 90, 180):
        hit_s, hit_g = [], []
        for start in np.linspace(20, len(fit) - L - 20, 5).astype(int):
            leg = (seq >= start) & (seq < start + L)
            piv = CAM[leg][np.argmin(seq[leg])]; R = rotm(th)
            cam = CAM.copy(); off = OFF.copy()
            cam[leg] = (R @ (CAM[leg] - piv).T).T + piv; off[leg] = (R @ OFF[leg].T).T
            # the window centred on the leg
            a = start + max(0, (L - W) // 2); m = (seq >= a) & (seq < a + W)
            s0, g = local_gain(cam[m], off[m])
            hit_s.append(s0 > s_thr); hit_g.append(g > g_thr)
        res.append(dict(leg=L, turn=th, flagged_by_score=float(np.mean(hit_s)), flagged_by_gain=float(np.mean(hit_g))))
        print(f"leg {L} photos, folded {th:3d} deg: flagged by window score {np.mean(hit_s) * 100:3.0f} %, by local gain {np.mean(hit_g) * 100:3.0f} %", flush=True)
json.dump(dict(W=W, base=base, thresholds=[float(s_thr), float(g_thr)], folds=res), open(OUTF, "w"), indent=1)
