"""Textured mesh renderer (GPU point splatting) for the egenioussBench mesh. Research test only.

Tiles (OBJ + one diffuse JPEG each) are parsed once into a cache. Per view: triangles within RANGE m of the
camera are sampled with random barycentric points at a spacing that gives about one point per pixel at their
distance (denser near the camera), coloured from the texture, projected with PhotoFootprint's camera model and
z-buffered on the GPU with a small splat. Returns an image (H, W, 3) uint8 and per-pixel 3D points (H, W, 3).
"""
import glob, math, os
import numpy as np
import torch
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
RANGE = 250.0


def _parse(obj):
    V, T, F, FT = [], [], [], []
    with open(obj) as fh:
        for line in fh:
            if line.startswith('v '): V.append(line.split()[1:4])
            elif line.startswith('vt '): T.append(line.split()[1:3])
            elif line.startswith('f '):
                p = [t.split('/') for t in line.split()[1:4]]
                F.append([int(a[0]) for a in p]); FT.append([int(a[1]) for a in p])
    return np.array(V, np.float64), np.array(T, np.float32), np.array(F, np.int64) - 1, np.array(FT, np.int64) - 1


class MeshScene:
    def __init__(self, mesh_dir, cache_dir, device):
        self.dev = device
        os.makedirs(cache_dir, exist_ok=True)
        self.tiles = []
        for obj in sorted(glob.glob(os.path.join(mesh_dir, '*.obj'))):
            name = os.path.basename(obj)[:-4]
            c = os.path.join(cache_dir, name + '.npz')
            if not os.path.exists(c):
                V, T, F, FT = _parse(obj)
                tri = V[F]; uv = T[FT]
                np.savez(c, tri=tri.astype(np.float64), uv=uv.astype(np.float32))
            d = np.load(c)
            tex = np.asarray(Image.open(os.path.join(mesh_dir, name + '_00000_Diffuse.jpg')).convert('RGB'))
            tri = d['tri']
            self.tiles.append(dict(tri=tri, uv=d['uv'], tex=tex, cen=tri.mean(axis=1),
                                   lo=tri.reshape(-1, 3).min(0), hi=tri.reshape(-1, 3).max(0)))

    def render(self, camera, pose, max_points=12_000_000, splat=1):
        dev = self.dev
        c = np.array([pose.x, pose.y, pose.z])
        f = camera.focal_px
        img = torch.zeros(camera.height * camera.width, 3, dtype=torch.uint8, device=dev)
        hit = torch.full((camera.height * camera.width, 3), float('nan'), dtype=torch.float64, device=dev)
        R = torch.tensor(pose.matrix.T, dtype=torch.float64, device=dev)           # world -> camera
        cc = torch.tensor(c, dtype=torch.float64, device=dev)
        pts_all, col_all = [], []
        budget = max_points
        for t in self.tiles:
            if np.any(c[:2] < t['lo'][:2] - RANGE) or np.any(c[:2] > t['hi'][:2] + RANGE): continue
            d = np.linalg.norm(t['cen'] - c, axis=1)
            m = d < RANGE
            if not m.any(): continue
            tri, uv, d = t['tri'][m], t['uv'][m], d[m]
            area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
            spacing = np.clip(d / f * 1.2, 0.02, 2.0)
            n = np.minimum(np.ceil(area / spacing ** 2).astype(np.int64), 400) + 1
            if n.sum() > budget:
                n = np.maximum(1, (n * budget / n.sum()).astype(np.int64))
            budget -= int(n.sum())
            idx = np.repeat(np.arange(len(tri)), n)
            r1, r2 = np.random.rand(len(idx)), np.random.rand(len(idx))
            s = np.sqrt(r1); w0, w1, w2 = 1 - s, s * (1 - r2), s * r2
            P = w0[:, None] * tri[idx, 0] + w1[:, None] * tri[idx, 1] + w2[:, None] * tri[idx, 2]
            UV = w0[:, None] * uv[idx, 0] + w1[:, None] * uv[idx, 1] + w2[:, None] * uv[idx, 2]
            H, W = t['tex'].shape[:2]
            tu = np.clip((UV[:, 0] % 1.0) * W, 0, W - 1).astype(np.int64)
            tv = np.clip((1 - UV[:, 1] % 1.0) * H, 0, H - 1).astype(np.int64)
            pts_all.append(torch.from_numpy(P).to(dev)); col_all.append(torch.from_numpy(t['tex'][tv, tu]).to(dev))
            if budget <= 0: break
        if not pts_all:
            return img.reshape(camera.height, camera.width, 3).cpu().numpy(), hit.reshape(camera.height, camera.width, 3).cpu().numpy()
        P = torch.cat(pts_all); C = torch.cat(col_all)
        q = (P - cc) @ R.T                                                        # camera frame (x right, y fwd, z up)
        ok = q[:, 1] > 0.5
        P, C, q = P[ok], C[ok], q[ok]
        u = camera.cx + f * q[:, 0] / q[:, 1]; v = camera.cy - f * q[:, 2] / q[:, 1]
        depth = q[:, 1]
        Hh, Ww = camera.height, camera.width
        zbuf = torch.full((Hh * Ww,), float('inf'), dtype=torch.float64, device=dev)
        entries = []
        for du in range(-splat, splat + 1):
            for dv in range(-splat, splat + 1):
                if (du or dv) and True:
                    near = depth < 25.0                                          # splat only near points
                else:
                    near = torch.ones_like(depth, dtype=torch.bool)
                ui = (u[near] + du).long(); vi = (v[near] + dv).long()
                inside = (ui >= 0) & (ui < Ww) & (vi >= 0) & (vi < Hh)
                pix = vi[inside] * Ww + ui[inside]
                sel = torch.nonzero(near).squeeze(1)[inside]
                entries.append((pix, sel))
                zbuf.scatter_reduce_(0, pix, depth[sel], reduce='amin')
        for pix, sel in entries:
            win = depth[sel] <= zbuf[pix] + 1e-6
            img[pix[win]] = C[sel[win]]; hit[pix[win]] = P[sel[win]]
        sky = torch.isinf(zbuf)
        img[sky] = torch.tensor([170, 190, 215], dtype=torch.uint8, device=dev)
        return img.reshape(Hh, Ww, 3).cpu().numpy(), hit.reshape(Hh, Ww, 3).cpu().numpy()
