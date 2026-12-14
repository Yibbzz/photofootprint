"""Smoke test of the renderer: one synthetic photo in Reading; checks hit points project back to their pixels
and writes a PNG for eyeballing. Usage: python -m bench.smoke DSM.vrt DTM.vrt OUT.png"""
import sys, time, numpy as np
from osgeo import gdal
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera, Pose, point_to_pixel
from bench.render import render
from bench.poses import random_poses

dsm, dtm, out = sys.argv[1:4]
D, T = Dem(dsm), Dem(dtm)
x, y = 471400.0, 173300.0                     # central Reading
pose = random_poses(D, T, (x - 600, y - 600, x + 600, y + 600), 1, np.random.default_rng(int(sys.argv[4]) if len(sys.argv) > 4 else 1))[0]
x, y = pose.x, pose.y
win = D.window(x, y, 650)

cam = PinholeCamera(480, 360, 480 / 2 / np.tan(np.radians(32.5)))   # about 65 deg wide

t0 = time.time(); r = render(win, cam, pose); print(f'render {time.time() - t0:.1f} s; sky share {np.isnan(r.dist).mean():.2f}')
ok = ~np.isnan(r.hit[..., 0])
uu, vv, inside = point_to_pixel(cam, pose, r.hit[ok])
ju, jv = np.nonzero(ok)[1] + 0.5, np.nonzero(ok)[0] + 0.5
print('reprojection error px: max %.4f' % np.nanmax(np.hypot(uu - ju, vv - jv)))
ds = gdal.GetDriverByName('MEM').Create('', cam.width, cam.height, 3, gdal.GDT_Byte)
for b in range(3): ds.GetRasterBand(b + 1).WriteArray(r.image[b])
gdal.GetDriverByName('PNG').CreateCopy(out, ds)
