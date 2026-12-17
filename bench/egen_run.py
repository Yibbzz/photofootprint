"""Real photos: egenioussBench validation images against the untextured DSM built by bench.egen_prep.

Per photo: undistort (their Pix4D lens model) and halve to 480x640; start from the Android pose (position,
pitch, roll as recorded; heading minus the dataset-wide median offset, a convention difference in their export,
so the remaining heading error is the photo-to-photo compass error); camera height = lowest DSM within 2 m
+ 1.5 m. Render the DSM from that pose, match photo <-> render (MATCHER=roma|lightglue), lift matches to 3D
with the render, RANSAC + correct.solve with a 5 m GPS prior. Error against their ground truth.
Usage: python -m bench.egen_run DSM POSES.json IMGDIR OUT.jsonl N [overlay_dir]"""
import json, math, os, sys, time
import numpy as np
from osgeo import gdal  # noqa: F401  (before torch)
import cv2
import torch
from PIL import Image
from photofootprint.terrain.dem import Dem
from photofootprint.camera.model import PinholeCamera, Pose
from photofootprint.camera import correct
from bench.render import render

dsm_p, poses_p, imgdir, out, N = sys.argv[1:6]; N = int(N)
overlay = sys.argv[6] if len(sys.argv) > 6 else None
MATCHER = os.environ.get('MATCHER', 'roma')
GPS_SD = 5.0
MULTI = os.environ.get('MULTI', '0') == '1'          # search all headings (as for a bad compass) or refine only
MAX_TURN = float(os.environ.get('MAX_TURN', '45'))   # RANSAC hypotheses further than this from the start are dropped
HEAD_SD = float(os.environ.get('HEAD_SD', '0'))       # extra compass error added to the start heading (deg, 1 sd)
SWEEP = [0.0] if os.environ.get('SWEEP', '0') != '1' else [0.0, 60.0, -60.0, 120.0, -120.0, 180.0]
wrap = lambda x: (x + 180) % 360 - 180
rng = np.random.default_rng(1)
dev = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
# camera: 960x1280, sensor 25.4 x 33.87 mm, f 27.505 mm, Pix4D radial/tangential distortion
PXMM = 960 / 25.39996800000000121145
K = np.array([[27.505 * PXMM, 0, 12.7008 * PXMM], [0, 27.505 * PXMM, 16.8111 * PXMM], [0, 0, 1]])
DIST = np.array([0.0920696, -0.1442057, 0.00071974, 0.00030026, 0.0911841])   # k1 k2 p1 p2 k3 (OpenCV order)
S = 0.5
cam = PinholeCamera(480, 640, K[0, 0] * S, K[0, 2] * S, K[1, 2] * S)

if MATCHER in ('roma', 'minima'):
    from romatch import roma_outdoor
    _w = None
    if MATCHER == 'minima':   # MINIMA-RoMa: RoMa trained on synthetic cross-modal pairs (Ren et al.)
        _w = torch.load(os.path.expanduser('~/opt/minima/MINIMA/weights/minima_roma.pth'), map_location='cpu', weights_only=False)
        _w = _w.get('state_dict', _w)
    try: roma = roma_outdoor(device=dev, weights=_w, coarse_res=420, upsample_res=(640, 480), use_custom_corr=False)
    except TypeError: roma = roma_outdoor(device=dev, weights=_w, coarse_res=420, upsample_res=(640, 480))   # MINIMA's older fork
else:
    from lightglue import LightGlue, ALIKED
    from lightglue.utils import rbd
    ext = ALIKED(max_num_keypoints=2048).eval().to(dev); mat = LightGlue(features='aliked').eval().to(dev)


def match(a, b):   # a, b: HxWx3 uint8
    with torch.no_grad():
        if MATCHER in ('roma', 'minima'):
            warp, cert = roma.match(Image.fromarray(a), Image.fromarray(b), device=dev)
            m, c = roma.sample(warp, cert, num=1500)
            ka, kb = roma.to_pixel_coordinates(m, a.shape[0], a.shape[1], b.shape[0], b.shape[1])
            return ka.cpu().numpy(), kb.cpu().numpy()
        t = lambda im: torch.from_numpy(np.moveaxis(im, -1, 0).astype(np.float32) / 255).to(dev)
        f0, f1 = ext.extract(t(a)), ext.extract(t(b)); m = mat({'image0': f0, 'image1': f1})
        f0, f1, m = [rbd(x) for x in (f0, f1, m)]; idx = m['matches'].cpu().numpy()
        return f0['keypoints'].cpu().numpy()[idx[:, 0]], f1['keypoints'].cpu().numpy()[idx[:, 1]]


def robust(P, centre, h0, p0, iters=200, tol=1.5):
    best = None
    for _ in range(iters):
        s = rng.choice(len(P), 4, replace=False)
        try: c = correct.solve(cam, centre, h0, p0, 0.0, P[s], position_sd=GPS_SD, multistart=MULTI)
        except Exception: continue
        if abs(wrap(c.heading - h0)) > MAX_TURN or c.moved_m > 4 * GPS_SD: continue
        e = correct.angular_errors(cam, (c.x, c.y, centre[2]), c.heading, c.pitch, c.roll, P)
        inl = np.nonzero(e < tol)[0]
        if best is None or len(inl) > len(best): best = inl
    return best


D = Dem(dsm_p)
TEXTURED = os.environ.get('TEXTURED', '0') == '1'
if TEXTURED:
    from bench.meshrender import MeshScene
    E = os.path.dirname(os.path.dirname(imgdir.rstrip('/')))
    scene = MeshScene(os.path.join(E, 'meshes'), os.path.join(os.path.dirname(dsm_p), 'meshcache'), dev)


LOD2 = os.environ.get('LOD2')   # glob of CityGML LoD2 tiles: textureless shaded render (bench.lod2render)
if LOD2:
    import glob as _glob
    from bench.lod2render import LoD2Scene
    _rows = [r for r in json.load(open(poses_p)) if 'android' in r]
    scene = LoD2Scene(sorted(_glob.glob(os.path.expanduser(LOD2))), (np.mean([r['android']['x'] for r in _rows]),
                      np.mean([r['android']['y'] for r in _rows])), dev)
DRAPED = os.environ.get('DRAPED', '0') == '1'
if DRAPED:   # aerial-style orthophoto draped over the DSM (bench.egen_ortho)
    _o = gdal.Open(os.path.join(os.path.dirname(dsm_p), 'ortho.tif'))
    OGT = _o.GetGeoTransform(); ORTHO = np.dstack([_o.GetRasterBand(b).ReadAsArray() for b in (1, 2, 3)]); _o = None


def view(win, pose, seed):
    """(image HxWx3 uint8, hit HxWx3): textured mesh splats, orthophoto-draped DSM, or the untextured DSM."""
    if TEXTURED or LOD2:
        return scene.render(cam, pose)
    rr = render(win, cam, pose, seed=seed)
    if DRAPED:
        im = np.moveaxis(rr.image, 0, -1).copy()
        ok = np.all(np.isfinite(rr.hit), axis=2)
        hx, hy, hz = rr.hit[..., 0][ok], rr.hit[..., 1][ok], rr.hit[..., 2][ok]
        cf = (hx - OGT[0]) / OGT[1] - 0.5; rf = (hy - OGT[3]) / OGT[5] - 0.5   # bilinear lookup
        c0 = np.clip(np.floor(cf).astype(int), 0, ORTHO.shape[1] - 2); r0 = np.clip(np.floor(rf).astype(int), 0, ORTHO.shape[0] - 2)
        fc, fr = np.clip(cf - c0, 0, 1)[:, None], np.clip(rf - r0, 0, 1)[:, None]
        O = ORTHO.astype(np.float32)
        col = ((1 - fr) * ((1 - fc) * O[r0, c0] + fc * O[r0, c0 + 1]) + fr * ((1 - fc) * O[r0 + 1, c0] + fc * O[r0 + 1, c0 + 1]))
        # walls: the DSM top at this point is well above the hit, so the photo from above never saw it
        top = np.array([v if (v := win.value_at(x, y)) is not None else z for x, y, z in zip(hx, hy, hz)])
        wall = top > hz + 1.0
        col[wall] = 128.0
        im[ok] = col.astype(np.uint8)
        return im, rr.hit
    return np.ascontiguousarray(np.moveaxis(rr.image, 0, -1)), rr.hit
rows = json.load(open(poses_p))
rows = [r for r in rows if 'android' in r]
wrap = lambda x: (x + 180) % 360 - 180
OFF = float(np.median([wrap(r['android']['heading'] - r['gt']['heading']) for r in rows]))
print('android heading offset removed', round(OFF, 1), flush=True)
pick = rows if N >= len(rows) else [rows[i] for i in np.linspace(0, len(rows) - 1, N).astype(int)]
f = open(out, 'w')
for k, r in enumerate(pick):
    t0 = time.time(); g, an = r['gt'], r['android']
    img = cv2.cvtColor(cv2.imread(os.path.join(imgdir, r['image'])), cv2.COLOR_BGR2RGB)
    img = cv2.resize(cv2.undistort(img, K, DIST), (480, 640), interpolation=cv2.INTER_AREA)
    try:
        win = D.window(an['x'], an['y'], 500)
        zg = win.value_at(an['x'], an['y'])
        ring = [win.value_at(an['x'] + dx, an['y'] + dy) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
        ring = [z for z in ring if z is not None and np.isfinite(z)]
        z = (min(ring) if ring else zg) + 1.5
    except Exception as e:
        f.write(json.dumps(dict(image=r['image'], error=str(e)[:80])) + '\n'); continue
    h_start = (an['heading'] - OFF + rng.normal(0, HEAD_SD)) % 360 if HEAD_SD > 0 else (an['heading'] - OFF) % 360
    start = Pose(an['x'], an['y'], z, h_start, an['pitch'], an['roll'])
    truth = Pose(g['x'], g['y'], g['z'], g['heading'], g['pitch'], g['roll'])
    row = dict(image=r['image'], err_heading_start=abs(wrap(start.heading - g['heading'])),
               err_pos_start=math.hypot(an['x'] - g['x'], an['y'] - g['y']), z_err=z - g['z'])
    if overlay and k < 4:
        os.makedirs(overlay, exist_ok=True)
        im_t, _ = view(D.window(g['x'], g['y'], 500), truth, k)
        edges = cv2.Canny(cv2.cvtColor(im_t, cv2.COLOR_RGB2GRAY), 30, 90)
        blend = img.copy(); blend[edges > 0] = (255, 0, 0)
        cv2.imwrite(os.path.join(overlay, f'overlay_{k}.jpg'),
                    cv2.cvtColor(np.hstack([img, im_t, blend]), cv2.COLOR_RGB2BGR))
    best = None   # (inliers, correction, candidate heading, n_matches)
    for dh in SWEEP:
        cand = Pose(start.x, start.y, start.z, (start.heading + dh) % 360, start.pitch, start.roll)
        ref_img, ref_hit = view(win, cand, k)
        ka, kb = match(img, ref_img)
        P = []
        for (u0, v0), (u1, v1) in zip(ka, kb):
            X = ref_hit[min(int(v1), 639), min(int(u1), 479)]
            if np.all(np.isfinite(X)): P.append((u0, v0, *X))
        if len(P) < 8: continue
        P = np.array(P); inl = robust(P, cand.centre, cand.heading, cand.pitch)
        if inl is None or len(inl) < 8: continue
        c = correct.solve(cam, cand.centre, cand.heading, cand.pitch, cand.roll, P[inl], position_sd=GPS_SD,
                          multistart=MULTI)
        if abs(wrap(c.heading - cand.heading)) > MAX_TURN or c.moved_m > 4 * GPS_SD: continue   # do no harm
        if best is None or len(inl) > best[0]:
            best = (len(inl), c, dh, len(P))
    if best is None:
        row.update(rejected=True, err_heading=row['err_heading_start'], err_pos=row['err_pos_start'],
                   err_pitch=abs(start.pitch - g['pitch']), n_inliers=0)
    else:
        n_in, c, dh, n_p = best
        row.update(n_inliers=int(n_in), inlier_share=n_in / n_p, sweep=dh, err_heading=abs(wrap(c.heading - g['heading'])),
                   err_pitch=abs(c.pitch - g['pitch']), err_pos=math.hypot(c.x - g['x'], c.y - g['y']), rms=c.rms_deg)
    f.write(json.dumps(row) + '\n'); f.flush()
    print(k, f"{time.time() - t0:.1f}s", row.get('n_inliers'), round(row['err_heading_start'], 1),
          round(row.get('err_heading', -1), 2), flush=True)
