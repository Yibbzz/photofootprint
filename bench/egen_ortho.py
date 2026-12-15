"""Make a 0.25 m true orthophoto from the egenioussBench textured mesh (colour of the highest surface in each
cell), aligned to EPSG:25832 - a stand-in for aerial imagery draped over LiDAR. Uses bench.meshrender's cache.
Usage: python -m bench.egen_ortho MESH_DIR CACHE_DIR OUT.tif"""
import glob, math, os, sys
import numpy as np
from osgeo import gdal, osr
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
mesh_dir, cache, out = sys.argv[1:4]
RES = 0.25
tiles = sorted(glob.glob(os.path.join(cache, '*.npz')))
lo = np.array([np.inf, np.inf]); hi = -lo
for t in tiles:
    tri = np.load(t)['tri']; lo = np.minimum(lo, tri[..., :2].reshape(-1, 2).min(0)); hi = np.maximum(hi, tri[..., :2].reshape(-1, 2).max(0))
x0, y1 = math.floor(lo[0]), math.ceil(hi[1]); nx, ny = int((math.ceil(hi[0]) - x0) / RES), int((y1 - math.floor(lo[1])) / RES)
z = np.full(nx * ny, -np.inf, np.float32); rgb = np.zeros((nx * ny, 3), np.uint8)
for t in tiles:
    d = np.load(t); tri, uv = d['tri'], d['uv']
    tex = np.asarray(Image.open(os.path.join(mesh_dir, os.path.basename(t)[:-4] + '_00000_Diffuse.jpg')).convert('RGB'))
    H, W = tex.shape[:2]
    a, b = tri[:, 1, :2] - tri[:, 0, :2], tri[:, 2, :2] - tri[:, 0, :2]
    area = 0.5 * np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])   # plan area
    n = np.minimum(np.ceil(area / (RES / 2) ** 2).astype(np.int64), 200) + 1
    for s in range(0, len(tri), 200000):
        sl = slice(s, s + 200000); idx = np.repeat(np.arange(len(tri))[sl], n[sl])
        r1, r2 = np.random.rand(len(idx)), np.random.rand(len(idx)); q = np.sqrt(r1)
        w = np.stack([1 - q, q * (1 - r2), q * r2], 1)
        P = np.einsum('nk,nkd->nd', w, tri[idx]); UV = np.einsum('nk,nkd->nd', w, uv[idx])
        c = ((P[:, 0] - x0) / RES).astype(np.int64); r = ((y1 - P[:, 1]) / RES).astype(np.int64)
        ok = (c >= 0) & (c < nx) & (r >= 0) & (r < ny); cell = r[ok] * nx + c[ok]; pz = P[ok, 2].astype(np.float32)
        col = tex[np.clip(((1 - UV[ok, 1] % 1) * H).astype(int), 0, H - 1), np.clip(((UV[ok, 0] % 1) * W).astype(int), 0, W - 1)]
        np.maximum.at(z, cell, pz)
        top = pz >= z[cell] - 1e-4
        rgb[cell[top]] = col[top]
    print(os.path.basename(t), flush=True)
rgb = rgb.reshape(ny, nx, 3)
ds = gdal.GetDriverByName('GTiff').Create(out, nx, ny, 3, gdal.GDT_Byte, ['COMPRESS=JPEG', 'TILED=YES', 'PHOTOMETRIC=YCBCR'])
ds.SetGeoTransform((x0, RES, 0, y1, 0, -RES))
s = osr.SpatialReference(); s.ImportFromEPSG(25832); ds.SetProjection(s.ExportToWkt())
for b in range(3): ds.GetRasterBand(b + 1).WriteArray(rgb[..., b])
ds = None
print('ortho', nx, ny)
