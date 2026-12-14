"""Demo set for trying the plugin by hand: synthetic photos with phone-like EXIF, the true poses, and DSM/DTM clips.
Writes OUT/photos/*.jpg (EXIF: GPS position with error, compass heading with error, 35 mm focal length, no tilt),
OUT/truth.gpkg (true camera points with heading, pitch, roll and the errors given to each photo),
OUT/dsm.tif and OUT/dtm.tif (clips around the photos, EPSG:27700).
Usage: python -m bench.make_demo DSM DTM OUT N SEED [GPS_SD HEADING_SD]"""
import math, os, sys
import numpy as np
from osgeo import gdal, ogr, osr
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera
from bench.render import render
from bench.poses import random_poses
gdal.UseExceptions()

dsm_p, dtm_p, OUT = sys.argv[1:4]; N = int(sys.argv[4]); SEED = int(sys.argv[5])
GPS_SD = float(sys.argv[6]) if len(sys.argv) > 6 else 5.0
HEADING_SD = float(sys.argv[7]) if len(sys.argv) > 7 else 10.0
os.makedirs(f'{OUT}/photos', exist_ok=True)
D, T = Dem(dsm_p), Dem(dtm_p)
rng = np.random.default_rng(SEED)
cx, cy, R = 471400.0, 173300.0, 450.0
poses = random_poses(D, T, (cx - R, cy - R, cx + R, cy + R), N, rng)
W, H = 1024, 768
F35 = 28.0                                         # 35 mm equivalent focal length
cam = PinholeCamera(W, H, W / 36.0 * F35)          # 36 mm frame width
bng = osr.SpatialReference(); bng.ImportFromEPSG(27700)
wgs = osr.SpatialReference(); wgs.ImportFromEPSG(4326); wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
to_wgs = osr.CoordinateTransformation(bng, wgs)

def dms(v):
    v = abs(v); d = int(v); m = int((v - d) * 60); s = (v - d - m / 60) * 3600
    return f'({d}) ({m}) ({s:.4f})'

drv = ogr.GetDriverByName('GPKG')
if os.path.exists(f'{OUT}/truth.gpkg'): drv.DeleteDataSource(f'{OUT}/truth.gpkg')
ds = drv.CreateDataSource(f'{OUT}/truth.gpkg')
lyr = ds.CreateLayer('true_poses', bng, ogr.wkbPoint)
for name, t in (('photo', ogr.OFTString), ('heading', ogr.OFTReal), ('pitch', ogr.OFTReal), ('roll', ogr.OFTReal),
                ('exif_heading', ogr.OFTReal), ('heading_err', ogr.OFTReal), ('gps_err_m', ogr.OFTReal)):
    lyr.CreateField(ogr.FieldDefn(name, t))
for i, tp in enumerate(poses):
    r = render(D.window(tp.x, tp.y, 700), cam, tp, seed=i)
    ex, ey = tp.x + rng.normal(0, GPS_SD), tp.y + rng.normal(0, GPS_SD)
    eh = (tp.heading + rng.normal(0, HEADING_SD)) % 360
    lon, lat, _ = to_wgs.TransformPoint(ex, ey)
    name = f'demo_{i:03d}.jpg'
    m = gdal.GetDriverByName('MEM').Create('', W, H, 3, gdal.GDT_Byte)
    for b in range(3): m.GetRasterBand(b + 1).WriteArray(r.image[b])
    md = {'EXIF_GPSLatitude': dms(lat), 'EXIF_GPSLatitudeRef': 'N' if lat >= 0 else 'S',
          'EXIF_GPSLongitude': dms(lon), 'EXIF_GPSLongitudeRef': 'E' if lon >= 0 else 'W',
          'EXIF_GPSImgDirection': f'({eh:.2f})', 'EXIF_GPSImgDirectionRef': 'T',
          'EXIF_FocalLengthIn35mmFilm': str(int(F35)), 'EXIF_Make': 'Synthetic', 'EXIF_Model': 'Harness',
          'EXIF_DateTimeOriginal': f'2026:12:14 12:{i // 60:02d}:{i % 60:02d}',
          'EXIF_PixelXDimension': str(W), 'EXIF_PixelYDimension': str(H)}
    m.SetMetadata(md)
    gdal.GetDriverByName('JPEG').CreateCopy(f'{OUT}/photos/{name}', m, options=['QUALITY=90', 'WRITE_EXIF_METADATA=YES'])
    f = ogr.Feature(lyr.GetLayerDefn())
    for k, v in (('photo', name), ('heading', tp.heading), ('pitch', tp.pitch), ('roll', tp.roll),
                 ('exif_heading', eh), ('heading_err', ((eh - tp.heading + 180) % 360) - 180),
                 ('gps_err_m', math.hypot(ex - tp.x, ey - tp.y))):
        f.SetField(k, v)
    f.SetGeometry(ogr.CreateGeometryFromWkt(f'POINT ({tp.x} {tp.y})')); lyr.CreateFeature(f)
    print(name, flush=True)
ds = None
pad = R + 800
for src, dst in ((dsm_p, 'dsm.tif'), (dtm_p, 'dtm.tif')):
    gdal.Translate(f'{OUT}/{dst}', src, projWin=[cx - pad, cy + pad, cx + pad, cy - pad], outputSRS='EPSG:27700',
                   creationOptions=['COMPRESS=DEFLATE', 'TILED=YES'])
print('done', len(poses))
