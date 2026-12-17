"""Why does the LoD2 block fit stop at ~0.8 m? Score the correction that best fits the surveyed truth (turn + shift,
least squares) with the facade-depth score, against the fitted correction; map the score surface around both."""
import json, math, os, sys
sys.argv = [sys.argv[0], "/dev/null"]
src = open(os.path.join(os.path.dirname(__file__), "egen_depthblock.py"), encoding="utf-8").read()
exec(src[:src.index("\nt0 = time.time()\ns0 = ")])
# truth correction: rotation about C0 + shift minimising camera position error (2D Procrustes, no scale)
A = np.array([[c.x, c.y] for c in cams]) - C0
B = np.array([[poses[sfm.match_key(c.name)]["gt"]["x"], poses[sfm.match_key(c.name)]["gt"]["y"]] for c in cams]) - C0
mA, mB = A.mean(0), B.mean(0); Hm = (A - mA).T @ (B - mB); U, S_, Vt = np.linalg.svd(Hm); R = Vt.T @ U.T
phi = math.atan2(R[1, 0], R[0, 0]); rot_t = -math.degrees(phi); sh_t = mB - R @ mA
print(f"truth correction: turn {rot_t:+.2f} deg, shift ({sh_t[0]:+.2f}, {sh_t[1]:+.2f}) m", flush=True)
s_t = search([rot_t], np.array([sh_t[0]]), np.array([sh_t[1]]))
b = search(np.arange(rot_t - 3, rot_t + 3.01, 0.1), np.arange(sh_t[0] - 3, sh_t[0] + 3.01, 0.1), np.arange(sh_t[1] - 3, sh_t[1] + 3.01, 0.1))
print(f"depth score at the truth correction {s_t[0]:.4f}; best {b[0]:.4f} at turn {b[1]:+.2f}, shift ({b[2]:+.2f}, {b[3]:+.2f}): "
      f"{math.hypot(b[2] - sh_t[0], b[3] - sh_t[1]):.2f} m and {b[1] - rot_t:+.2f} deg from the truth correction", flush=True)
# per-photo: residual from the truth correction (block internal error) and per-photo best local shift at the truth correction
Rt = rotm(rot_t)
P = (Rt @ (cam_xy - C0).T).T + C0 + sh_t + (Rt @ offsets.T).T
d = dfield(P[:, 0], P[:, 1]); print(f"at the truth correction: {np.mean(d < 0.5) * 100:.0f} % of points within 0.5 m of a wall, mean {d.mean():.3f}")
# where are points relative to walls: in front (outside) or behind (inside)?
jj = ((P[:, 0] - X0) / G).astype(int); ii = ((Y1 - P[:, 1]) / G).astype(int)
inside = mask[np.clip(ii, 0, mask.shape[0] - 1), np.clip(jj, 0, mask.shape[1] - 1)] > 0
near = d < TRUNC
print(f"points near a wall (< {TRUNC} m): {np.mean(near) * 100:.0f} %; of those behind the facade {np.mean(inside[near]) * 100:.0f} %, "
      f"median distance in front {np.median(DOUT[np.clip(ii, 0, mask.shape[0]-1), np.clip(jj, 0, mask.shape[1]-1)][near & ~inside]):.2f} m")
def evaluate(rot, sx, sy):
    eh, ep = [], []
    for c in cams:
        g = poses[sfm.match_key(c.name)]["gt"]
        p = rotm(rot) @ (np.array([c.x, c.y]) - C0) + C0 + (sx, sy)
        eh.append(abs(wrap(c.angles()[0] + rot - g["heading"]))); ep.append(math.hypot(p[0] - g["x"], p[1] - g["y"]))
    return np.array(eh), np.array(ep)



for lab, (r, sx, sy) in (("truth correction", (rot_t, *sh_t)), ("fitted", b[1:]), ("fitted turn, truth shift", (b[1], *sh_t)), ("truth turn, fitted shift", (rot_t, b[2], b[3]))):
    eh, ep = evaluate(r, sx, sy)
    print(f"{lab:26s}: position median {np.median(ep):.2f} p90 {np.percentile(ep, 90):.2f} m, heading {np.median(eh):.2f} deg")
ext = np.hypot(*(np.array([[c.x, c.y] for c in cams]) - C0).T)
print(f"block radius: median {np.median(ext):.0f} m, max {ext.max():.0f} m")
# similarity to truth (with scale): the floor
sc_t = S_.sum() / ((A - mA) ** 2).sum()
print(f"truth similarity scale {sc_t:.4f}")
def ev_s(r, sx, sy, s):
    ep = []
    for c in cams:
        g = poses[sfm.match_key(c.name)]["gt"]; p = s * (rotm(r) @ (np.array([c.x, c.y]) - C0)) + C0 + (sx, sy)
        ep.append(math.hypot(p[0] - g["x"], p[1] - g["y"]))
    return np.array(ep)
print(f"truth similarity (turn + shift + scale): position median {np.median(ev_s(rot_t, *(mB - sc_t * R @ mA), sc_t)):.2f} m")
# LoD2 depth fit with scale: camera positions scaled about C0, depth offsets metric (unscaled)
best = (np.inf,)
for s in np.arange(0.94, 1.0601, 0.005):
    cx = C0 + s * (cam_xy - C0)
    for r in np.arange(b[1] - 0.6, b[1] + 0.61, 0.1):
        Rm = rotm(r); base = (Rm @ (cx - C0).T).T + C0 + (Rm @ offsets.T).T
        GX, GY = np.meshgrid(np.arange(b[2] - 1, b[2] + 1.01, 0.1), np.arange(b[3] - 1, b[3] + 1.01, 0.1)); GX, GY = GX.ravel(), GY.ravel()
        scs = np.array([dfield(base[:, 0] + gx, base[:, 1] + gy).mean() for gx, gy in zip(GX, GY)])
        j = int(np.argmin(scs))
        if scs[j] < best[0]:
            best = (float(scs[j]), float(s), float(r), float(GX[j]), float(GY[j]))
ep = ev_s(best[2], best[3], best[4], best[1])
print(f"LoD2 depth fit with scale: scale {best[1]:.3f}, turn {best[2]:+.2f}, score {best[0]:.4f} -> position median {np.median(ep):.2f} p90 {np.percentile(ep, 90):.2f} m, within 1 m {np.mean(ep < 1) * 100:.0f} %")
# joint: block scale s (camera positions about C0) and depth scale k (facade offsets)
res = []
for k in (1.0, 1.05, 1.1):
    bestk = (np.inf,)
    for s in np.arange(0.97, 1.0601, 0.005):
        cx = C0 + s * (cam_xy - C0)
        for r in np.arange(b[1] - 0.5, b[1] + 0.51, 0.1):
            Rm = rotm(r); base = (Rm @ (cx - C0).T).T + C0 + k * (Rm @ offsets.T).T
            GX, GY = np.meshgrid(np.arange(b[2] - 1, b[2] + 1.01, 0.1), np.arange(b[3] - 1, b[3] + 1.01, 0.1)); GX, GY = GX.ravel(), GY.ravel()
            scs = np.array([dfield(base[:, 0] + gx, base[:, 1] + gy).mean() for gx, gy in zip(GX, GY)])
            j = int(np.argmin(scs))
            if scs[j] < bestk[0]:
                bestk = (float(scs[j]), float(s), float(r), float(GX[j]), float(GY[j]))
    ep = ev_s(bestk[2], bestk[3], bestk[4], bestk[1])
    print(f"depth scale {k:.2f}: block scale {bestk[1]:.3f}, score {bestk[0]:.4f} -> position median {np.median(ep):.2f} p90 {np.percentile(ep, 90):.2f} m, within 1 m {np.mean(ep < 1) * 100:.0f} %", flush=True)
