"""Synthetic photos with exact poses, for the test harness. NumPy + GDAL, no QGIS; not shipped in the plugin.

A pinhole camera at a known pose looks at a DSM window. Every pixel ray is marched across the bilinear
surface (the same surface the plugin's raycast uses) and refined by bisection, giving per pixel: the world
point hit (or sky), its distance, and a shaded grey/RGB image. The image is deliberately simple: sky is
bright and bluish, surfaces are Lambert-shaded with distance haze and a little texture, so the plugin's own
skyline detector can read it. Truth is exact by construction: hit points project back to their pixels.
"""

import math
from dataclasses import dataclass

import numpy as np

from photofootprint.camera.model import PinholeCamera, Pose, pixel_to_ray
from photofootprint.terrain.raycast import sample

SUN = np.array([-0.5, 0.35, 0.79])          # from the south-west, about 52 deg high
SUN = SUN / np.linalg.norm(SUN)


@dataclass
class Render:
    image: np.ndarray        # (3, H, W) uint8 RGB
    hit: np.ndarray          # (H, W, 3) world point per pixel, NaN for sky
    dist: np.ndarray         # (H, W) horizontal distance to the hit, NaN for sky


def _normals(win, x, y, h=0.5):
    zx = (sample(win, x + h, y) - sample(win, x - h, y)) / (2 * h)
    zy = (sample(win, x, y + h) - sample(win, x, y - h)) / (2 * h)
    n = np.stack([-zx, -zy, np.ones_like(zx)], axis=-1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


def render(win, cam: PinholeCamera, pose: Pose, max_range: float = 600.0, seed: int = 0,
           chunk: int = 20000) -> Render:
    H, W = cam.height, cam.width
    u, v = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
    d = pixel_to_ray(cam, pose, u.ravel(), v.ravel())            # (N, 3)
    o = pose.centre
    n = d.shape[0]
    hit = np.full((n, 3), np.nan)
    step = 0.5 * win.res
    horiz = np.hypot(d[:, 0], d[:, 1])
    tmax = np.minimum(max_range / np.maximum(horiz, 1e-9), 2 * max_range + 100.0)
    for s in range(0, n, chunk):
        dd, tm = d[s:s + chunk], tmax[s:s + chunk]
        m = dd.shape[0]
        lo = np.zeros(m); hi = np.full(m, np.nan)
        t = step; prev = np.zeros(m)
        active = np.ones(m, bool)
        while active.any() and t <= tm.max() + step:
            idx = np.nonzero(active)[0]
            p = o + t * dd[idx]
            above = p[:, 2] - sample(win, p[:, 0], p[:, 1])
            got = above <= 0                                        # NaN never hits
            hi[idx[got]] = t; lo[idx[got]] = t - step
            done = got | (t >= tm[idx]) | np.isnan(above) & (t > 2 * win.res * 3)
            active[idx[done]] = False
            t += step
        ok = np.isfinite(hi)
        a, b = lo[ok], hi[ok]; dk = dd[ok]
        for _ in range(25):
            mid = 0.5 * (a + b)
            p = o + mid[:, None] * dk
            up = p[:, 2] - sample(win, p[:, 0], p[:, 1]) > 0
            a = np.where(up, mid, a); b = np.where(up, b, mid)
        hit[s:s + chunk][ok] = o + b[:, None] * dk
    hit = hit.reshape(H, W, 3)
    sky = np.isnan(hit[..., 0])
    dist = np.hypot(hit[..., 0] - o[0], hit[..., 1] - o[1])
    rng = np.random.default_rng(seed)
    img = np.empty((3, H, W))
    # sky: bluish gradient
    rowf = (np.arange(H)[:, None] / H) * np.ones((1, W))
    sky_rgb = np.stack([170 + 40 * rowf, 195 + 35 * rowf, 235 + 15 * rowf])
    xs, ys = np.where(sky, o[0], hit[..., 0]), np.where(sky, o[1], hit[..., 1])
    nrm = _normals(win, xs, ys)
    shade = np.clip(nrm @ SUN, 0, 1) * 0.75 + 0.15
    haze = 1 - np.exp(-np.nan_to_num(dist) / 900.0)
    base = np.stack([95.0, 100.0, 80.0])[:, None, None] * shade[None] * (1 + 0.08 * rng.standard_normal((1, H, W)))
    ground = base * (1 - haze) + np.array([150.0, 160.0, 175.0])[:, None, None] * haze * 0.8
    img = np.where(sky[None], sky_rgb, ground)
    return Render(np.clip(img, 0, 255).astype(np.uint8), hit, np.where(sky, np.nan, dist))
