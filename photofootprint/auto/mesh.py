"""Textured mesh renderer (GPU point splatting, CPU fallback). Needs PyTorch; never imported by QGIS.

A mesh is a folder of Wavefront OBJ files in the same projected CRS as the photos' elevation model (x east,
y north, z up, metres), each with an .mtl whose materials name a diffuse texture (map_Kd). An optional offset
is added to every vertex, for exports in local coordinates (e.g. a drone survey's SRS origin).

Tiles are parsed once into a cache (~/.cache/photofootprint/mesh). Per view: triangles within RANGE_M of the
camera are sampled with random barycentric points, about one per pixel at their distance, coloured from the
texture, projected with PhotoFootprint's camera model and z-buffered with a small splat near the camera.
render() returns an image (H, W, 3) uint8 and the 3D point seen at each pixel (H, W, 3), NaN where nothing is.
"""
import glob
import hashlib
import os

import numpy as np
import torch
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
RANGE_M = 250.0
SKY_RGB = (170, 190, 215)
NO_TEXTURE_RGB = (128, 128, 128)
CACHE_VERSION = 1
MAX_PER_TRIANGLE = 20000   # large flat triangles near a ground-level camera (e.g. a car park) need many points


def _parse_obj(path):
    """(triangles (n,3,3) float64, uv (n,3,2) float32, material index per triangle, material names, mtl files)."""
    V, T = [], []
    tri_v, tri_t, tri_m = [], [], []
    mats, mtllibs = [], []
    cur = -1
    with open(path, errors="replace") as fh:
        for line in fh:
            if line.startswith("v "):
                V.append(line.split()[1:4])
            elif line.startswith("vt "):
                T.append(line.split()[1:3])
            elif line.startswith("f "):
                p = [t.split("/") for t in line.split()[1:]]
                vi = [int(a[0]) for a in p]
                ti = [int(a[1]) if len(a) > 1 and a[1] else 0 for a in p]
                for k in range(1, len(vi) - 1):          # fan-triangulate polygons
                    tri_v.append((vi[0], vi[k], vi[k + 1]))
                    tri_t.append((ti[0], ti[k], ti[k + 1]))
                    tri_m.append(cur)
            elif line.startswith("usemtl"):
                name = line.split(maxsplit=1)[1].strip() if len(line.split()) > 1 else ""
                if name not in mats:
                    mats.append(name)
                cur = mats.index(name)
            elif line.startswith("mtllib"):
                mtllibs += line.split()[1:]
    if not mats:                       # no usemtl: every face uses the .mtl's first material
        mats = [None]
        tri_m = [0] * len(tri_m)
    V = np.array(V, np.float64)
    T = np.array(T, np.float32) if T else np.zeros((1, 2), np.float32)
    fv = np.array(tri_v, np.int64)
    ft = np.array(tri_t, np.int64)
    fv = np.where(fv < 0, len(V) + fv + 1, fv) - 1                  # OBJ indices: 1-based, negative = relative
    ft = np.where(ft < 0, len(T) + ft + 1, ft) - 1
    ft = np.clip(ft, 0, len(T) - 1)
    return V[fv], T[ft], np.array(tri_m, np.int64), mats, mtllibs


def _textures(obj_path, mats, mtllibs):
    """Texture file per material name, from the OBJ's .mtl files (falls back to <obj>.mtl)."""
    folder = os.path.dirname(obj_path)
    libs = mtllibs or [os.path.splitext(os.path.basename(obj_path))[0] + ".mtl"]
    found, order, name = {}, [], None
    for lib in libs:
        p = os.path.join(folder, lib)
        if not os.path.exists(p):
            continue
        with open(p, errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if s.startswith("newmtl"):
                    name = s.split(maxsplit=1)[1] if len(s.split()) > 1 else ""
                elif s.lower().startswith("map_kd") and name is not None:
                    found[name] = os.path.join(folder, s.split()[-1])
                    order.append(found[name])
    return [order[0] if m is None and order else found.get(m) for m in mats]


def _v_flipped(tex, uv, sample=20000):
    """True if texture v runs bottom-up (the OBJ standard, e.g. Skyline/Pix4D), False if top-down (OpenMVS).
    Exporters disagree; texture atlases pad with black, so the right reading puts fewer triangle centres on black."""
    if len(uv) == 0:
        return True
    c = uv.mean(axis=1)
    if len(c) > sample:
        c = c[np.random.default_rng(0).choice(len(c), sample, replace=False)]
    H, W = tex.shape[:2]
    u = np.clip((c[:, 0] % 1.0) * W, 0, W - 1).astype(np.int64)

    def black(v):
        return float((tex[np.clip(v * H, 0, H - 1).astype(np.int64), u].astype(int).sum(1) < 30).mean())

    return black(1 - c[:, 1] % 1.0) <= black(c[:, 1] % 1.0)


class MeshScene:
    def __init__(self, mesh_dir, offset=(0.0, 0.0, 0.0), device=None, cache_dir=None, log=print):
        self.dev = device or torch.device("cuda" if torch.cuda.is_available() else "cpu")
        cache_dir = cache_dir or os.path.join(os.path.expanduser("~"), ".cache", "photofootprint", "mesh")
        os.makedirs(cache_dir, exist_ok=True)
        objs = sorted(glob.glob(os.path.join(mesh_dir, "*.obj")) + glob.glob(os.path.join(mesh_dir, "*.OBJ")))
        if not objs:
            raise ValueError(f"no .obj files in {mesh_dir}")
        off = np.asarray(offset, np.float64)
        self.tiles, self.untextured = [], 0
        for obj in objs:
            st = os.stat(obj)
            key = hashlib.sha1(f"{CACHE_VERSION}|{os.path.abspath(obj)}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()[:16]
            c = os.path.join(cache_dir, key + ".npz")
            if not os.path.exists(c):
                log(f"reading {os.path.basename(obj)} (once; cached)")
                tri, uv, mi, mats, libs = _parse_obj(obj)
                tex = [t or "" for t in _textures(obj, mats, libs)]
                np.savez(c, tri=tri, uv=uv, mi=mi, tex=np.array("\n".join(tex)))
            d = np.load(c)
            tri = d["tri"] + off
            texfiles = str(d["tex"]).split("\n")
            texs = []
            for t in texfiles:
                if t and os.path.exists(t):
                    texs.append(np.asarray(Image.open(t).convert("RGB")))
                else:
                    texs.append(None)
            if not texs or all(t is None for t in texs):
                self.untextured += 1
            flips = [_v_flipped(tex, d["uv"][d["mi"] == k]) if tex is not None else True for k, tex in enumerate(texs)]
            self.tiles.append(dict(tri=tri, uv=d["uv"], mi=d["mi"], tex=texs, flip=flips, cen=tri.mean(axis=1),
                                   lo=tri.reshape(-1, 3).min(0), hi=tri.reshape(-1, 3).max(0)))
        self.bounds = (min(t["lo"][0] for t in self.tiles), min(t["lo"][1] for t in self.tiles),
                       max(t["hi"][0] for t in self.tiles), max(t["hi"][1] for t in self.tiles))

    def covers(self, x, y, margin=0.0):
        x0, y0, x1, y1 = self.bounds
        return x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin

    def render(self, camera, pose, max_points=12_000_000, splat=1):
        dev = self.dev
        c = np.array([pose.x, pose.y, pose.z])
        f = camera.focal_px
        Hh, Ww = camera.height, camera.width
        img = torch.zeros(Hh * Ww, 3, dtype=torch.uint8, device=dev)
        hit = torch.full((Hh * Ww, 3), float("nan"), dtype=torch.float64, device=dev)
        R = torch.tensor(pose.matrix.T, dtype=torch.float64, device=dev)           # world -> camera
        cc = torch.tensor(c, dtype=torch.float64, device=dev)
        pts_all, col_all = [], []
        budget = max_points
        rng = np.random.default_rng(0)
        for t in self.tiles:
            if np.any(c[:2] < t["lo"][:2] - RANGE_M) or np.any(c[:2] > t["hi"][:2] + RANGE_M):
                continue
            d = np.linalg.norm(t["cen"] - c, axis=1)
            m = d < RANGE_M
            if not m.any():
                continue
            # only triangles in (or straddling) the view: the point budget goes where the camera looks
            idx_m = np.nonzero(m)[0]
            q = (t["cen"][idx_m] - c) @ pose.matrix                    # camera frame (x right, y forward, z up)
            rad = np.linalg.norm(t["tri"][idx_m] - t["cen"][idx_m][:, None], axis=2).max(1)
            th = np.tan(np.radians(min(camera.hfov / 2 + 5, 89)))
            tv_ = np.tan(np.radians(min(camera.vfov / 2 + 5, 89)))
            fwd = np.maximum(q[:, 1], 0)
            inview = ((q[:, 1] > -rad) & (np.abs(q[:, 0]) <= fwd * th + 2 * rad)
                      & (np.abs(q[:, 2]) <= fwd * tv_ + 2 * rad))
            m[idx_m[~inview]] = False
            if not m.any():
                continue
            tri, uv, mi, d = t["tri"][m], t["uv"][m], t["mi"][m], d[m]
            e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
            cr = np.stack([e1[:, 1] * e2[:, 2] - e1[:, 2] * e2[:, 1], e1[:, 2] * e2[:, 0] - e1[:, 0] * e2[:, 2],
                           e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]], axis=1)
            area = 0.5 * np.linalg.norm(cr, axis=1)
            spacing = np.clip(d / f * 1.2, 0.02, 2.0)
            n = np.minimum(np.ceil(area / spacing ** 2).astype(np.int64), MAX_PER_TRIANGLE) + 1
            if n.sum() > budget:
                n = np.maximum(1, (n * budget / n.sum()).astype(np.int64))
            budget -= int(n.sum())
            idx = np.repeat(np.arange(len(tri)), n)
            r1, r2 = rng.random(len(idx)), rng.random(len(idx))
            s = np.sqrt(r1)
            w0, w1, w2 = 1 - s, s * (1 - r2), s * r2
            P = w0[:, None] * tri[idx, 0] + w1[:, None] * tri[idx, 1] + w2[:, None] * tri[idx, 2]
            UV = w0[:, None] * uv[idx, 0] + w1[:, None] * uv[idx, 1] + w2[:, None] * uv[idx, 2]
            col = np.empty((len(idx), 3), np.uint8)
            col[:] = NO_TEXTURE_RGB
            pm = mi[idx]
            for k, tex in enumerate(t["tex"]):
                if tex is None:
                    continue
                sel = pm == k
                if not sel.any():
                    continue
                H, W = tex.shape[:2]
                tu = np.clip((UV[sel, 0] % 1.0) * W, 0, W - 1).astype(np.int64)
                vv = UV[sel, 1] % 1.0
                tv = np.clip(((1 - vv) if t["flip"][k] else vv) * H, 0, H - 1).astype(np.int64)
                col[sel] = tex[tv, tu]
            pts_all.append(torch.from_numpy(P).to(dev))
            col_all.append(torch.from_numpy(col).to(dev))
            if budget <= 0:
                break
        if not pts_all:
            return (img.reshape(Hh, Ww, 3).cpu().numpy(), hit.reshape(Hh, Ww, 3).cpu().numpy())
        P = torch.cat(pts_all)
        C = torch.cat(col_all)
        q = (P - cc) @ R.T                                                        # camera frame (x right, y fwd, z up)
        ok = q[:, 1] > 0.5
        P, C, q = P[ok], C[ok], q[ok]
        u = camera.cx + f * q[:, 0] / q[:, 1]
        v = camera.cy - f * q[:, 2] / q[:, 1]
        depth = q[:, 1]
        zbuf = torch.full((Hh * Ww,), float("inf"), dtype=torch.float64, device=dev)
        entries = []
        for du in range(-splat, splat + 1):
            for dv in range(-splat, splat + 1):
                near = depth < 25.0 if (du or dv) else torch.ones_like(depth, dtype=torch.bool)   # splat only near
                ui = (u[near] + du).long()
                vi = (v[near] + dv).long()
                inside = (ui >= 0) & (ui < Ww) & (vi >= 0) & (vi < Hh)
                pix = vi[inside] * Ww + ui[inside]
                sel = torch.nonzero(near).squeeze(1)[inside]
                entries.append((pix, sel))
                zbuf.scatter_reduce_(0, pix, depth[sel], reduce="amin")
        for pix, sel in entries:
            win = depth[sel] <= zbuf[pix] + 1e-6
            img[pix[win]] = C[sel[win]]
            hit[pix[win]] = P[sel[win]]
        img[torch.isinf(zbuf)] = torch.tensor(SKY_RGB, dtype=torch.uint8, device=dev)
        return img.reshape(Hh, Ww, 3).cpu().numpy(), hit.reshape(Hh, Ww, 3).cpu().numpy()
