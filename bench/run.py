"""Test harness, synthetic set: how well does each pose-correction method recover the true pose?

For each random true pose (bench.poses) a synthetic photo is rendered (bench.render). The 'phone' then
reports the pose with realistic errors: position N(0, GPS_SD) per axis, heading N(0, HEADING_SD), pitch and
roll unknown (reported 0). Methods, all started from the reported pose:
  exif        no correction
  skyline     photofootprint.camera.skyline.check on the rendered image (heading and pitch), result used
              only when trusted (as in the plugin)
  points_k    photofootprint.camera.correct.solve with k = 1, 2, 3 matched points: true image pixel + N(0,
              CLICK_PX) px, true world point + N(0, MAP_M) m horizontally; position solved for k >= 2
Errors: heading and pitch (deg, absolute, wrapped), horizontal position (m). One JSON line per photo and
method. Usage: python -m bench.run DSM DTM OUT.jsonl N SEED [GPS_SD HEADING_SD]"""
import json, math, sys, time
import numpy as np
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera, Pose
from photofootprint.camera import skyline, correct
from bench.render import render
from bench.poses import random_poses

dsm_p, dtm_p, out = sys.argv[1:4]; N = int(sys.argv[4]); SEED = int(sys.argv[5])
GPS_SD = float(sys.argv[6]) if len(sys.argv) > 6 else 5.0
HEADING_SD = float(sys.argv[7]) if len(sys.argv) > 7 else 10.0
CLICK_PX, MAP_M, MIN_DIST = 2.0, 0.5, 25.0
D, T = Dem(dsm_p), Dem(dtm_p)
rng = np.random.default_rng(SEED)
cx, cy = 471400.0, 173300.0
poses = random_poses(D, T, (cx - 900, cy - 900, cx + 900, cy + 900), N, rng)
cam = PinholeCamera(640, 480, 640 / 2 / math.tan(math.radians(32.5)))
wrap = lambda a: (a + 180.0) % 360.0 - 180.0
f = open(out, 'w')
for i, tp in enumerate(poses):
    win = D.window(tp.x, tp.y, 700)
    t0 = time.time(); r = render(win, cam, tp, seed=i); rt = time.time() - t0
    rx, ry = tp.x + rng.normal(0, GPS_SD), tp.y + rng.normal(0, GPS_SD)
    rp = Pose(rx, ry, tp.z, (tp.heading + rng.normal(0, HEADING_SD)) % 360, 0.0, 0.0)
    base = dict(i=i, seed=SEED, gps_sd=GPS_SD, heading_sd=HEADING_SD, sky=float(np.isnan(r.dist).mean()), render_s=round(rt, 2))
    def emit(method, h, p, x, y, **kw):
        f.write(json.dumps(dict(base, method=method, err_heading=abs(wrap(h - tp.heading)), err_pitch=abs(p - tp.pitch),
                                err_pos=math.hypot(x - tp.x, y - tp.y), **kw)) + '\n')
    emit('exif', rp.heading, rp.pitch, rx, ry)
    # skyline
    try:
        s = skyline.check(D.window(rx, ry, 700), cam, rp, r.image)
    except Exception as e:
        s = None
    if s is not None and s.trusted:
        emit('skyline', rp.heading + s.heading_offset_deg, rp.pitch + s.pitch_offset_deg, rx, ry, applied=True)
    else:
        emit('skyline', rp.heading, rp.pitch, rx, ry, applied=False, answered=s is not None)
    # matched points: pixels whose hit is at least MIN_DIST away, spread across the frame
    ok = np.argwhere(np.isfinite(r.dist) & (r.dist > MIN_DIST))
    for k in (1, 2, 3):
        if len(ok) < 50:
            emit(f'points_{k}', rp.heading, rp.pitch, rx, ry, applied=False); continue
        sel = ok[rng.choice(len(ok), size=k, replace=False)]
        pairs = []
        for (row, col) in sel:
            X = r.hit[row, col]
            pairs.append((col + 0.5 + rng.normal(0, CLICK_PX), row + 0.5 + rng.normal(0, CLICK_PX),
                          X[0] + rng.normal(0, MAP_M), X[1] + rng.normal(0, MAP_M), X[2]))
        try:
            c = correct.solve(cam, (rx, ry, tp.z), rp.heading, rp.pitch, rp.roll, pairs,
                              position_sd=GPS_SD if k >= 2 else None)
            emit(f'points_{k}', c.heading, c.pitch, c.x if c.x is not None else rx, c.y if c.y is not None else ry,
                 applied=True, rms=c.rms_deg)
        except Exception as e:
            emit(f'points_{k}', rp.heading, rp.pitch, rx, ry, applied=False, error=str(e)[:80])
    f.flush()
    print(i, f'{rt:.1f}s', flush=True)
