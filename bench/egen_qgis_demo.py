"""A QGIS demo kit from egenioussBench (CC BY-NC-SA 4.0: research use; keep the output out of the repo).

Writes OUT/photos/*.jpg: validation photos undistorted (their Pix4D lens model) at full size, with the Android
phone's recorded pose as EXIF, as a phone would write it: GPS position, compass heading as a true bearing (dataset
heading offset removed; UTM grid convergence added), 35 mm equivalent focal length 28 mm (diagonal), no tilt.
OUT/truth.csv holds their ground-truth poses (EPSG:25832, grid heading) to check the results against.
Usage: python -m bench.egen_qgis_demo POSES.json IMGDIR OUT N"""
import csv, math, os, sys
import cv2
import numpy as np
from osgeo import gdal, osr

gdal.UseExceptions()
poses_p, imgdir, OUT, N = sys.argv[1:5]
N = int(N)
os.makedirs(f'{OUT}/photos', exist_ok=True)
wrap = lambda a: (a + 180) % 360 - 180
PXMM = 960 / 25.39996800000000121145
K = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])
import json
rows = [r for r in json.load(open(poses_p)) if 'android' in r]
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
pick = [rows[i] for i in np.linspace(0, len(rows) - 1, N).astype(int)]
utm = osr.SpatialReference(); utm.ImportFromEPSG(25832)
wgs = osr.SpatialReference(); wgs.ImportFromEPSG(4326); wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
to_wgs = osr.CoordinateTransformation(utm, wgs)
to_utm = osr.CoordinateTransformation(wgs, utm)


def dms(v):
    v = abs(v); d = int(v); m = int((v - d) * 60); s = (v - d - m / 60) * 3600
    return f'({d}) ({m}) ({s:.4f})'


with open(f'{OUT}/truth.csv', 'w', newline='') as fh:
    w = csv.writer(fh)
    w.writerow(['photo', 'x', 'y', 'z', 'heading_grid', 'pitch', 'roll', 'phone_x', 'phone_y', 'phone_heading_grid'])
    for i, r in enumerate(pick):
        an, g = r['android'], r['gt']
        img = cv2.undistort(cv2.imread(os.path.join(imgdir, r['image'])), K, DIST)
        lon, lat, _ = to_wgs.TransformPoint(an['x'], an['y'])
        nx, ny, _ = to_utm.TransformPoint(lon, lat + 1e-4)                  # true north, seen on the grid
        conv = math.degrees(math.atan2(nx - an['x'], ny - an['y']))          # grid bearing of true north
        hg = (an['heading'] - OFF) % 360
        true_bearing = (hg - conv) % 360
        name = f'egen_{i:03d}.jpg'
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        m = gdal.GetDriverByName('MEM').Create('', rgb.shape[1], rgb.shape[0], 3, gdal.GDT_Byte)
        for b in range(3):
            m.GetRasterBand(b + 1).WriteArray(rgb[..., b])
        m.SetMetadata({'EXIF_GPSLatitude': dms(lat), 'EXIF_GPSLatitudeRef': 'N' if lat >= 0 else 'S',
                       'EXIF_GPSLongitude': dms(lon), 'EXIF_GPSLongitudeRef': 'E' if lon >= 0 else 'W',
                       'EXIF_GPSImgDirection': f'({true_bearing:.2f})', 'EXIF_GPSImgDirectionRef': 'T',
                       'EXIF_FocalLengthIn35mmFilm': '28', 'EXIF_Make': 'egenioussBench', 'EXIF_Model': 'validation',
                       'EXIF_DateTimeOriginal': f'2026:12:15 12:{i // 60:02d}:{i % 60:02d}',
                       'EXIF_PixelXDimension': str(rgb.shape[1]), 'EXIF_PixelYDimension': str(rgb.shape[0])})
        gdal.GetDriverByName('JPEG').CreateCopy(f'{OUT}/photos/{name}', m,
                                                options=['QUALITY=92', 'WRITE_EXIF_METADATA=YES'])
        w.writerow([name, g['x'], g['y'], g['z'], g['heading'], g['pitch'], g['roll'], an['x'], an['y'], hg])
        print(name, round(conv, 2), flush=True)
print('heading offset removed', round(OFF, 1))
