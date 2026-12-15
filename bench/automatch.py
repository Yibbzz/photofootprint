"""Prototype: automatic control points by matching the photo to a render of the surface model.

1. Render the DSM from the phone's (wrong) pose: an image plus, per pixel, the 3D point it shows.
2. Match photo <-> render with ALIKED + LightGlue (Apache-2.0 / BSD-3), no user clicks.
3. Each match gives (photo pixel, world point from the render) -> correct.solve with the GPS prior,
   after a RANSAC-style outlier pass (random minimal subsets, keep the largest consistent set).
Plumbing check only on synthetic photos: photo and render come from the same model, so matching is easier
than on real photos (different lighting/textures). Real photos are the real test.
Usage: python -m bench.automatch DSM DTM OUT.jsonl N SEED CX CY R"""
import json, math, sys, time
import numpy as np
from osgeo import gdal  # noqa: F401  (load GDAL's libjpeg/libtiff before torch's)
import torch
from lightglue import LightGlue, ALIKED
from lightglue.utils import rbd
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera, Pose
from photofootprint.camera import correct
from bench.render import render
from bench.poses import random_poses

a = sys.argv
dsm_p, dtm_p, out = a[1:4]; N, SEED = int(a[4]), int(a[5]); CX, CY, R = float(a[6]), float(a[7]), float(a[8])
GPS_SD, HEADING_SD = 5.0, 15.0
import os
from PIL import Image
MATCHER = os.environ.get('MATCHER', 'lightglue')   # lightglue | roma
dev = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
if MATCHER == 'roma':
    from romatch import roma_outdoor
    roma = roma_outdoor(device=dev, coarse_res=420, upsample_res=(480, 640),
                        use_custom_corr=False)   # the CUDA kernel is optional; plain torch version   # sized for a 6 GB GPU
else:
    ext = ALIKED(max_num_keypoints=1024).eval().to(dev)
    mat = LightGlue(features='aliked').eval().to(dev)
D, T = Dem(dsm_p), Dem(dtm_p)
rng = np.random.default_rng(SEED)
poses = random_poses(D, T, (CX - R, CY - R, CX + R, CY + R), N, rng)
cam = PinholeCamera(640, 480, 640 / 2 / math.tan(math.radians(32.5)))
wrap = lambda x: (x + 180.0) % 360.0 - 180.0
tens = lambda img: torch.from_numpy(img.astype(np.float32) / 255.0).to(dev)   # (3,H,W)


def match(img0, img1):
    if MATCHER == 'roma':
        pil = lambda im: Image.fromarray(np.moveaxis(im, 0, -1))
        with torch.no_grad():
            warp, cert = roma.match(pil(img0), pil(img1), device=dev)
            m, _ = roma.sample(warp, cert, num=1000)
            ka, kb = roma.to_pixel_coordinates(m, img0.shape[1], img0.shape[2], img1.shape[1], img1.shape[2])
        return ka.cpu().numpy(), kb.cpu().numpy()
    with torch.no_grad():
        f0, f1 = ext.extract(tens(img0)), ext.extract(tens(img1))
        m = mat({'image0': f0, 'image1': f1})
    f0, f1, m = [rbd(x) for x in (f0, f1, m)]
    idx = m['matches'].cpu().numpy()
    return f0['keypoints'].cpu().numpy()[idx[:, 0]], f1['keypoints'].cpu().numpy()[idx[:, 1]]


def robust(pairs, centre, h0, iters=60, tol=1.0):
    """Largest set of matches consistent (within tol deg) with a pose solved from 4 random ones."""
    best = None
    P = np.asarray(pairs)
    for _ in range(iters):
        s = rng.choice(len(P), 4, replace=False)
        try: c = correct.solve(cam, centre, h0, 0.0, 0.0, P[s], position_sd=GPS_SD)
        except Exception: continue
        e = correct.angular_errors(cam, (c.x, c.y, centre[2]), c.heading, c.pitch, c.roll, P)
        inl = np.nonzero(e < tol)[0]
        if best is None or len(inl) > len(best): best = inl
    return best


f = open(out, 'w')
for i, tp in enumerate(poses):
    t0 = time.time()
    win = D.window(tp.x, tp.y, 700)
    photo = render(win, cam, tp, seed=i)
    rx, ry = tp.x + rng.normal(0, GPS_SD), tp.y + rng.normal(0, GPS_SD)
    rp = Pose(rx, ry, tp.z, (tp.heading + rng.normal(0, HEADING_SD)) % 360, 0.0, 0.0)
    ref = render(D.window(rx, ry, 700), cam, rp, seed=i + 100000)
    k0, k1 = match(photo.image, ref.image)
    pairs = []
    for (u0, v0), (u1, v1) in zip(k0, k1):
        X = ref.hit[min(int(v1), 479), min(int(u1), 639)]
        if np.all(np.isfinite(X)): pairs.append((u0, v0, *X))
    row = dict(i=i, n_matches=len(k0), n_ground=len(pairs), err_heading_exif=abs(wrap(rp.heading - tp.heading)),
               err_pos_exif=math.hypot(rx - tp.x, ry - tp.y))
    if len(pairs) >= 6:
        inl = robust(pairs, (rx, ry, tp.z), rp.heading)
        if inl is not None and len(inl) >= 6:
            c = correct.solve(cam, (rx, ry, tp.z), rp.heading, 0.0, 0.0, [pairs[j] for j in inl], position_sd=GPS_SD)
            row.update(n_inliers=len(inl), err_heading=abs(wrap(c.heading - tp.heading)),
                       err_pos=math.hypot(c.x - tp.x, c.y - tp.y), rms=c.rms_deg)
    f.write(json.dumps(row) + '\n'); f.flush()
    print(i, f'{time.time() - t0:.1f}s', row.get('n_inliers'), flush=True)
