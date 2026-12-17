"""Textureless LoD2 renderer for render-and-match tests (research). CityGML Wall/Roof surfaces are triangulated (ear
clipping in each polygon's plane) and drawn through MeshScene's GPU point splatting, flat-shaded by surface type and
the angle to a fixed light, so walls facing different ways get different greys (the cue a matcher can use against
a textureless model, as in Loeper et al. 2026). A flat ground plane at the camera's ground height is added, so the
road/building contact line is visible. Returns (image HxWx3 uint8, hit HxWx3 world points) like MeshScene.render."""
import glob, math, os, re
import numpy as np
import torch
from bench.meshrender import MeshScene, RANGE


def _earclip(P2):
    """Triangles (index triples) of a simple 2D polygon (no repeated closing vertex)."""
    n = len(P2)
    if n < 3: return []
    idx = list(range(n))
    area = 0.5 * sum(P2[i][0] * P2[(i + 1) % n][1] - P2[(i + 1) % n][0] * P2[i][1] for i in range(n))
    if area < 0: idx.reverse()
    cross = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    out, guard = [], 0
    while len(idx) > 3 and guard < 10 * n:
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = P2[i0], P2[i1], P2[i2]
            if cross(a, b, c) <= 1e-12: continue
            if any(cross(a, b, P2[j]) >= 0 and cross(b, c, P2[j]) >= 0 and cross(c, a, P2[j]) >= 0
                   for j in idx if j not in (i0, i1, i2)):
                continue
            out.append((i0, i1, i2)); idx.pop(k); break
        else:
            break
    if len(idx) == 3: out.append(tuple(idx))
    return out


def load_lod2(gml_paths, centre, radius=400.0):
    """Triangles (N,3,3) and class per triangle (0 wall, 1 roof) within radius of centre (x, y)."""
    tris, cls = [], []
    for p in gml_paths:
        txt = open(p, encoding='utf-8').read()
        for m in re.finditer(r'<bldg:(Wall|Roof)Surface\b.*?</bldg:\1Surface>', txt, re.S):
            c = 0 if m.group(1) == 'Wall' else 1
            for pl in re.findall(r'<gml:posList[^>]*>([^<]+)</gml:posList>', m.group(0)):
                v = np.array(pl.split(), float).reshape(-1, 3)
                if np.allclose(v[0], v[-1]): v = v[:-1]
                if len(v) < 3 or np.hypot(*(v[:, :2].mean(0) - centre)) > radius: continue
                q = v - v.mean(0)
                _, _, Vt = np.linalg.svd(q, full_matrices=False)
                P2 = (q @ Vt[:2].T).tolist()
                for t in _earclip(P2):
                    tris.append(v[list(t)]); cls.append(c)
    return np.array(tris), np.array(cls)


def subdivide(tri, cls, max_edge=1.0):
    """Split triangles 1 -> 4 at edge midpoints until the longest edge is below max_edge (the splatter caps points
    per triangle, so big LoD2 faces must be cut up to render without holes)."""
    done_t, done_c = [], []
    while len(tri):
        e = np.max(np.linalg.norm(tri - np.roll(tri, 1, axis=1), axis=2), axis=1)
        ok = e < max_edge
        done_t.append(tri[ok]); done_c.append(cls[ok]); t, c = tri[~ok], cls[~ok]
        if not len(t): break
        a, b, cc = t[:, 0], t[:, 1], t[:, 2]; ab, bc, ca = (a + b) / 2, (b + cc) / 2, (cc + a) / 2
        tri = np.concatenate([np.stack(x, 1) for x in ((a, ab, ca), (ab, b, bc), (ca, bc, cc), (ab, bc, ca))])
        cls = np.tile(c, 4)
    return np.concatenate(done_t), np.concatenate(done_c)


def ground_grid(x, y, z, r=120.0, cell=1.0):
    g = np.arange(-r, r, cell); X, Y = np.meshgrid(g + x, g + y); X, Y = X.ravel(), Y.ravel()
    p00 = np.c_[X, Y, np.full_like(X, z)]; p10 = p00 + (cell, 0, 0); p11 = p00 + (cell, cell, 0); p01 = p00 + (0, cell, 0)
    return np.concatenate([np.stack([p00, p10, p11], 1), np.stack([p00, p11, p01], 1)])


class LoD2Scene(MeshScene):
    def __init__(self, gml_paths, centre, device, ground_z=None, radius=400.0):
        self.dev = device
        tri, cls = load_lod2(gml_paths, np.asarray(centre, float), radius)
        tri, cls = subdivide(tri, cls, max_edge=4.0)
        nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12
        light = np.array([0.45, -0.35, 0.82]); light /= np.linalg.norm(light)
        lam = np.abs(nrm @ light)                                  # two-sided
        base = np.where(cls == 0, 200.0, 150.0)                    # walls lighter than roofs
        grey = np.clip(40 + base * (0.25 + 0.75 * lam), 0, 255)
        col = np.stack([grey, grey, grey], 1)
        col[cls == 1] *= np.array([1.0, 0.82, 0.75])               # warm roofs
        self.col = col.astype(np.uint8); self.ground_z = ground_z
        # MeshScene.render samples a texture by uv; give each triangle a 1-pixel texture row instead
        self.tiles = [dict(tri=tri, uv=np.repeat(((np.arange(len(tri)) + 0.5) / len(tri))[:, None, None] * np.array([1.0, 0.0]), 3, 1).astype(np.float32),
                           tex=self.col[None], cen=tri.mean(axis=1), lo=tri.reshape(-1, 3).min(0), hi=tri.reshape(-1, 3).max(0))]
        print(f'LoD2 scene: {len(tri)} triangles ({(cls == 0).sum()} wall, {(cls == 1).sum()} roof)', flush=True)

    def render(self, camera, pose, max_points=25_000_000, splat=1):
        """Own sampler: points per triangle from its area and distance (about 2 per pixel), no per-triangle cap."""
        dev = self.dev; f = camera.focal_px; c = np.array([pose.x, pose.y, pose.z])
        gz = self.ground_z if self.ground_z is not None else pose.z - 1.5
        g = ground_grid(pose.x, pose.y, gz, r=150.0, cell=2.0)
        t0 = self.tiles[0]
        d = np.linalg.norm(t0['cen'] - c, axis=1); m = d < RANGE
        tri = np.concatenate([t0['tri'][m], g]); col = np.concatenate([self.col[m], np.full((len(g), 3), 95, np.uint8)])
        d = np.linalg.norm(tri.mean(1) - c, axis=1)
        area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
        spacing = np.clip(np.maximum(d, 1.0) / f * 0.7, 0.005, 2.0)
        n = np.ceil(area / spacing ** 2).astype(np.int64) + 1
        if n.sum() > max_points: n = np.maximum(1, (n * max_points / n.sum()).astype(np.int64))
        T = torch.from_numpy(tri).to(dev); Cc = torch.from_numpy(col).to(dev)
        idx = torch.repeat_interleave(torch.arange(len(tri), device=dev), torch.from_numpy(n).to(dev))
        r1, r2 = torch.rand(len(idx), device=dev, dtype=torch.float64), torch.rand(len(idx), device=dev, dtype=torch.float64)
        sq = torch.sqrt(r1); w0, w1, w2 = 1 - sq, sq * (1 - r2), sq * r2
        P = w0[:, None] * T[idx, 0] + w1[:, None] * T[idx, 1] + w2[:, None] * T[idx, 2]; C = Cc[idx]
        R = torch.tensor(pose.matrix.T, dtype=torch.float64, device=dev); cc = torch.tensor(c, dtype=torch.float64, device=dev)
        q = (P - cc) @ R.T
        ok = q[:, 1] > 0.3; P, C, q = P[ok], C[ok], q[ok]
        u = camera.cx + f * q[:, 0] / q[:, 1]; v = camera.cy - f * q[:, 2] / q[:, 1]; depth = q[:, 1]
        Hh, Ww = camera.height, camera.width
        ui, vi = u.long(), v.long(); inside = (ui >= 0) & (ui < Ww) & (vi >= 0) & (vi < Hh)
        pix = vi[inside] * Ww + ui[inside]; sel = torch.nonzero(inside).squeeze(1)
        zbuf = torch.full((Hh * Ww,), float('inf'), dtype=torch.float64, device=dev)
        zbuf.scatter_reduce_(0, pix, depth[sel], reduce='amin')
        img = torch.zeros(Hh * Ww, 3, dtype=torch.uint8, device=dev)
        hit = torch.full((Hh * Ww, 3), float('nan'), dtype=torch.float64, device=dev)
        win = depth[sel] <= zbuf[pix] + 1e-6
        img[pix[win]] = C[sel[win]]; hit[pix[win]] = P[sel[win]]
        sky = torch.isinf(zbuf); img[sky] = torch.tensor([170, 190, 215], dtype=torch.uint8, device=dev)
        im = img.reshape(Hh, Ww, 3).cpu().numpy(); hp = hit.reshape(Hh, Ww, 3).cpu().numpy()
        # fill pinholes: sky pixels mostly surrounded by surface take the surface colour (image only; hits stay NaN)
        import cv2
        holes = sky.reshape(Hh, Ww).cpu().numpy().astype(np.uint8)
        solid = cv2.blur((1 - holes).astype(np.float32), (3, 3)) > 0.6
        fill = (holes > 0) & solid
        if fill.any(): im = cv2.inpaint(im, fill.astype(np.uint8), 2, cv2.INPAINT_TELEA)
        return im, hp
