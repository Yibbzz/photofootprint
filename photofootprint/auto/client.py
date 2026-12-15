"""Plugin side of auto-correct: build the helper's request, run the helper, turn its answer into a Correction.
No PyTorch and no QGIS imports here; the panel runs run_helper() in a background task.

The helper command is set once by the person (Settings in the panel), e.g. on Windows with the helper in WSL:
    wsl.exe -u USER -- env PYTHONPATH=/path/to/photofootprint /path/to/env/bin/python -m photofootprint.auto.helper
or with a local Python that has torch and romatch:
    /path/to/python -m photofootprint.auto.helper
"""
import json
import os
import shlex
import subprocess
import threading

from ..camera.correct import Correction

METHOD = "auto_mesh"
TIMEOUT_S = 900


def photo_request(photo_id, path, camera, centre, heading, pitch, roll, position_sd, heading_sd, distortion=None):
    """One photo for the helper. centre and heading are in the mesh/elevation model's CRS (heading on its grid)."""
    if not hasattr(camera, "focal_px"):
        raise ValueError("auto-correct works on ordinary (pinhole) photos, not 360 photos")
    r = dict(id=photo_id, path=path,
             camera=dict(width=camera.width, height=camera.height, focal_px=camera.focal_px, cx=camera.cx, cy=camera.cy),
             x=float(centre[0]), y=float(centre[1]), z=float(centre[2]),
             heading=None if heading is None else float(heading), pitch=float(pitch or 0.0), roll=float(roll or 0.0),
             position_sd=float(position_sd), heading_sd=None if heading_sd is None else float(heading_sd))
    if distortion:
        r["distortion"] = [float(v) for v in distortion]
    return r


def request(mesh_folder, photos, offset=None):
    return dict(mesh=mesh_folder, offset=list(offset) if offset else [0.0, 0.0, 0.0], photos=list(photos))


def _argv(command):
    if isinstance(command, (list, tuple)):
        return list(command)
    return command if os.name == "nt" else shlex.split(command)   # Windows: CreateProcess parses the string


def run_helper(command, req, on_progress=None, timeout=TIMEOUT_S, cancelled=None):
    """Runs the helper; returns its answer (dict). on_progress(line) gets each stderr line as it comes.
    cancelled(): optional, polled; returning True stops the helper."""
    if not command or not str(command).strip():
        raise RuntimeError("no helper command set: set it in the auto-correct settings")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    p = subprocess.Popen(_argv(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace", creationflags=flags)
    out, err_tail = [], []

    def read_out():
        out.append(p.stdout.read())

    def read_err():
        for line in p.stderr:
            line = line.rstrip()
            if not line:
                continue
            err_tail.append(line)
            del err_tail[:-20]
            if on_progress:
                on_progress(line)

    threads = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
    for t in threads:
        t.start()
    try:
        p.stdin.write(json.dumps(req))
        p.stdin.close()
    except OSError:
        pass   # the helper died early; its stderr says why
    waited = 0.0
    while p.poll() is None:
        try:
            p.wait(0.5)
        except subprocess.TimeoutExpired:
            waited += 0.5
            if (cancelled and cancelled()) or waited > timeout:
                p.kill()
                raise RuntimeError("auto-correct stopped" if waited <= timeout else "the helper took too long")
    for t in threads:
        t.join(5)
    for f in (p.stdout, p.stderr):
        f.close()
    text = (out[0] if out else "").strip()
    if p.returncode != 0 or not text:
        tail = " | ".join(err_tail[-3:]) or f"exit code {p.returncode}"
        raise RuntimeError(f"the helper failed: {tail}")
    try:
        return json.loads(text.splitlines()[-1])
    except ValueError:
        raise RuntimeError(f"the helper's answer is not JSON: {text[:200]}")


def to_correction(result):
    """A Correction (method auto_mesh) from one helper result, or None when it failed."""
    if result.get("verdict") not in ("confident", "unsure") or result.get("heading") is None:
        return None
    return Correction(heading=float(result["heading"]) % 360.0, pitch=float(result["pitch"]), roll=float(result["roll"]),
                      n_points=int(result.get("n_inliers", 0)), rms_deg=float(result.get("rms_deg", 0.0)),
                      max_deg=float(result.get("max_deg", 0.0)), solved=tuple(result.get("solved") or ()),
                      heading_change=float(result.get("heading_change", 0.0)), x=result.get("x"), y=result.get("y"),
                      moved_m=float(result.get("moved_m", 0.0)), position_sd=result.get("position_sd"), method=METHOD)


def describe(result):
    """One sentence for the panel."""
    v = result.get("verdict")
    if v == "confident":
        return (f"Auto-corrected against the mesh ({result.get('reason')}): heading changed "
                f"{result.get('heading_change', 0):+.1f}°, camera moved {result.get('moved_m', 0):.1f} m. Save to keep it.")
    if v == "unsure":
        return (f"Unsure auto-correction: {result.get('reason')}. The sliders show it; Save only if the footprint "
                "matches the photo, or reselect the photo to discard it.")
    return f"Auto-correct found no reliable pose ({result.get('reason') or 'no reason given'}); the photo is unchanged."
