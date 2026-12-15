"""Correct a photo's heading from earlier photos with trusted poses: no mesh.

For each reference (an earlier photo nearby whose heading was corrected), RoMa matches the two photos, the essential
matrix gives their relative rotation, and the reference's heading, pitch and roll carry over to the new photo.
Position is not changed.

Do-no-harm rule (bench/RESULTS-wriva.md, autumn references and spring photos, 97 queries: 48 confident, median
1.0 deg, none wrong): an answer counts only with at least MIN_SHARE of the matches agreeing. 'confident' needs the
two strongest references to give the same heading (within AGREE_DEG), or else one reference within NEAR_M (GPS
distance) with MIN_SHARE_ONE agreeing. Every other answer is 'unsure' or 'failed'.
"""
import math

import numpy as np

from ..camera.model import rotation

MAX_REFS = 3          # references tried per photo, nearest first
MAX_DIST_M = 30.0     # candidates up to this far (by the layer's positions)
MAX_TURN_DEG = 60.0   # and facing within this of the photo's heading
MIN_SHARE = 0.5       # agreeing matches for an answer to count
AGREE_DEG = 2.0       # two references agree when their headings are this close
NEAR_M = 10.0         # one reference is enough when it is this close and MIN_SHARE_ONE agree
MIN_SHARE_ONE = 0.8
MIN_INLIERS = 100

CV = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)   # OpenCV camera vector -> ours (x right, y fwd, z up)


def wrap(a):
    return (a + 180.0) % 360.0 - 180.0


def to_hpr(R):
    """Heading, pitch, roll of a camera -> world rotation (ours: columns right, forward, up)."""
    f = R[:, 1]
    h = math.degrees(math.atan2(f[0], f[1])) % 360
    p = math.degrees(math.asin(max(-1.0, min(1.0, f[2]))))
    Ry = rotation(h, p, 0.0).T @ R
    return h, p, math.degrees(math.atan2(Ry[0, 2], Ry[0, 0]))


def pick_references(photo, refs):
    """The references to try for one photo: within MAX_DIST_M and MAX_TURN_DEG, nearest first."""
    x, y, h = float(photo["x"]), float(photo["y"]), photo.get("heading")
    out = []
    for r in refs:
        if r.get("id") == photo.get("id"):
            continue
        d = math.hypot(float(r["x"]) - x, float(r["y"]) - y)
        if d > MAX_DIST_M or (h is not None and abs(wrap(float(r["heading"]) - float(h))) > MAX_TURN_DEG):
            continue
        out.append((d, r))
    out.sort(key=lambda t: t[0])
    return out[:MAX_REFS]


def relative_rotation(ka, kb, cam_a, cam_b):
    """R with X_b = R X_a (OpenCV camera frames), agreeing matches; or None."""
    import cv2
    def norm(k, c):
        return np.column_stack([(k[:, 0] - c.cx) / c.focal_px, (k[:, 1] - c.cy) / c.focal_px])
    na, nb = norm(np.asarray(ka, float), cam_a), norm(np.asarray(kb, float), cam_b)
    if len(na) < 8:
        return None
    E, mask = cv2.findEssentialMat(na, nb, np.eye(3), method=cv2.USAC_MAGSAC, prob=0.999,
                                   threshold=1.0 / cam_a.focal_px)
    if E is None or E.shape != (3, 3):
        return None
    n, R, _, _ = cv2.recoverPose(E, na, nb, np.eye(3), mask=mask)
    return R, int(n)


def judge(answers, phone_heading=None):
    """answers: dicts with heading, pitch, roll, n_in, n_all, dist. -> result dict (verdict, reason, angles...)."""
    if not answers:
        return dict(verdict="failed", reason="no earlier photo matched")
    good = [a for a in answers if a["n_in"] >= MIN_INLIERS and a["n_in"] / max(a["n_all"], 1) >= MIN_SHARE]
    good.sort(key=lambda a: -a["n_in"])
    best = max(answers, key=lambda a: a["n_in"])
    out = dict(n_matches=best["n_all"], n_inliers=best["n_in"], inlier_share=round(best["n_in"] / max(best["n_all"], 1), 3),
               n_references=len(answers), reference_m=round(best["dist"], 1))
    if not good:
        out.update(verdict="failed", reason=f"too few matches agree with any earlier photo ({out['inlier_share']:.0%} best)")
        return out
    b = good[0]
    out.update(heading=b["heading"] % 360, pitch=b["pitch"], roll=b["roll"], n_matches=b["n_all"], n_inliers=b["n_in"],
               inlier_share=round(b["n_in"] / max(b["n_all"], 1), 3), reference_m=round(b["dist"], 1))
    if phone_heading is not None:
        out["heading_change"] = round(wrap(b["heading"] - phone_heading), 2)
    if len(good) >= 2:
        spread = abs(wrap(good[0]["heading"] - good[1]["heading"]))
        out["references_agree_deg"] = round(spread, 2)
        if spread <= AGREE_DEG:
            out.update(verdict="confident", reason=f"two earlier photos agree within {spread:.1f} deg")
            return out
    near = [a for a in good if a["dist"] <= NEAR_M and a["n_in"] / max(a["n_all"], 1) >= MIN_SHARE_ONE]
    if near:
        b = near[0]
        share = b["n_in"] / max(b["n_all"], 1)
        out.update(heading=b["heading"] % 360, pitch=b["pitch"], roll=b["roll"], n_matches=b["n_all"],
                   n_inliers=b["n_in"], inlier_share=round(share, 3), reference_m=round(b["dist"], 1),
                   verdict="confident", reason=f"{share:.0%} of matches agree with an earlier photo {b['dist']:.0f} m away")
        if phone_heading is not None:
            out["heading_change"] = round(wrap(b["heading"] - phone_heading), 2)
    elif len(good) >= 2:
        out.update(verdict="unsure", reason=f"two earlier photos disagree by {out['references_agree_deg']:.1f} deg")
    else:
        out.update(verdict="unsure", reason=f"one earlier photo, {b['dist']:.0f} m away, {out['inlier_share']:.0%} agree")
    return out


def correct_from_photos(photo, refs, load, matcher):
    """photo, refs: request dicts (refs carry trusted heading/pitch/roll). load(dict) -> (image, camera)."""
    picked = pick_references(photo, refs)
    if not picked:
        return dict(verdict="failed", reason="no earlier photo within 30 m facing the same way")
    img, cam = load(photo)
    answers = []
    for d, r in picked:
        rimg, rcam = load(r)
        ka, kb = matcher(img, rimg)
        rr = relative_rotation(ka, kb, cam, rcam)
        if rr is None:
            continue
        R, n_in = rr
        Rr = rotation(float(r["heading"]), float(r.get("pitch") or 0), float(r.get("roll") or 0)) @ CV
        h, p, rl = to_hpr(Rr @ R @ CV.T)
        answers.append(dict(heading=h, pitch=p, roll=rl, n_in=n_in, n_all=len(ka), dist=d))
    return judge(answers, photo.get("heading"))
