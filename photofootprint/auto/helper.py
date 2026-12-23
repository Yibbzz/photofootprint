"""The auto-correct helper: the program the plugin runs, in a Python that has PyTorch and RoMa (romatch).

    python -m photofootprint.auto.helper  < request.json  > answer.json

Request: {"mesh": folder of textured OBJ tiles, "offset": [dx, dy, dz] (optional),
          "photos": [{"id", "path", "camera": {"width", "height", "focal_px", "cx", "cy"},
                      "distortion": [k1, k2, p1, p2, k3] (optional, OpenCV order, full-size pixels),
                      "x", "y", "z" (camera centre, mesh CRS), "heading" (grid), "pitch", "roll",
                      "position_sd" (m), "heading_sd" (deg, null = unknown)}]}
Answer:  {"results": [{"id", "verdict": confident|unsure|failed, "reason", "heading", "pitch", "roll", "x", "y",
                       "moved_m", "rms_deg", "position_sd", "n_matches", "n_inliers", "inlier_share",
                       "seconds"}], "device": "cuda"|"cpu"}
From earlier photos instead of a mesh: {"references": [photo dicts with trusted "heading", "pitch", "roll"],
          "photos": [...], "dsm": elevation model (optional)} (no "mesh"). Without "dsm" the answer has
          heading/pitch/roll only; with it (and x, y, z in its CRS, headings on its grid) also position (photos.py).
Fitting a walk to LoD2 building footprints from facade depth: {"lod2": {"citygml": [...], "photos": [...]}}, see
          lod2_helper.py (needs transformers: UperNet and ZoeDepth; no mesh). Depth-scale calibration from wall
          photos at known distances: {"lod2_scale": {"photos": [...]}}.
Progress goes to stderr, one line per step. Windows paths (C:\\..., \\\\wsl$\\Distro\\...) are translated when the
helper runs under Linux/WSL, so a Windows QGIS can call a helper in WSL.

Per photo: render the mesh from the phone's pose (and from 5 more headings if the compass is unknown or poor),
match photo <-> render with RoMa, lift matches to 3D with the render, robust solve, do-no-harm verdict (gate).
"""
import json
import os
import re
import sys
import time

MAX_SIDE = 640           # photos are matched at this size (long side); the bench used 480 x 640
N_SAMPLES = 1500         # RoMa matches sampled per pair


def to_local_path(p):
    """A path as the helper's OS sees it."""
    if not p or os.name == "nt":
        return p
    m = re.match(r"^\\\\wsl(?:\$|\.localhost)\\[^\\]+\\(.*)$", p, re.I)
    if m:
        return "/" + m.group(1).replace("\\", "/")
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if m:
        return f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/")
    return p


def log(*a):
    print(*a, file=sys.stderr, flush=True)


class Matcher:
    def __init__(self, dev):
        import torch  # noqa: F401
        from romatch import roma_outdoor
        self.dev = dev
        self.roma = roma_outdoor(device=dev, coarse_res=420, upsample_res=(640, 480), use_custom_corr=False)

    def __call__(self, a, b):
        """a, b: HxWx3 uint8, same size. Matched pixel coordinates in a and in b."""
        import torch
        from PIL import Image
        self.roma.upsample_res = (a.shape[0], a.shape[1])
        with torch.no_grad():
            warp, cert = self.roma.match(Image.fromarray(a), Image.fromarray(b), device=self.dev)
            m, _ = self.roma.sample(warp, cert, num=N_SAMPLES)
            ka, kb = self.roma.to_pixel_coordinates(m, a.shape[0], a.shape[1], b.shape[0], b.shape[1])
        return ka.cpu().numpy(), kb.cpu().numpy()


def load_photo(path, cam, distortion=None):
    """(image at matching size, camera scaled to it)."""
    import cv2
    import numpy as np
    from PIL import Image, ImageOps
    from ..camera.model import PinholeCamera
    im = np.asarray(ImageOps.exif_transpose(Image.open(path)).convert("RGB"))
    H, W = im.shape[:2]
    if (W > H) != (cam["width"] > cam["height"]) and W != H:
        raise ValueError(f"photo is {W}x{H} but the layer's camera is {cam['width']}x{cam['height']}")
    sx, sy = W / cam["width"], H / cam["height"]
    f, cx, cy = cam["focal_px"] * sx, cam.get("cx", cam["width"] / 2) * sx, cam.get("cy", cam["height"] / 2) * sy
    if distortion:
        K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1]])
        im = cv2.undistort(im, K, np.asarray(distortion, float))
    s = MAX_SIDE / max(W, H)
    w, h = int(round(W * s)), int(round(H * s))
    im = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(im), PinholeCamera(w, h, f * s, cx * s, cy * s)


def correct_photo(req, scene, matcher, rng):
    import numpy as np
    from ..camera.model import Pose
    from . import gate
    t0 = time.time()
    img, cam = load_photo(to_local_path(req["path"]), req["camera"], req.get("distortion"))
    x, y, z = float(req["x"]), float(req["y"]), float(req["z"])
    if not scene.covers(x, y, margin=50.0):
        return gate.AutoResult("failed", "the photo is outside the mesh").to_json()
    h0 = float(req.get("heading") or 0.0)
    pitch, roll = float(req.get("pitch") or 0.0), float(req.get("roll") or 0.0)
    psd = float(req.get("position_sd") or 5.0)
    known = req.get("heading") is not None
    offsets = gate.sweep_directions(req.get("heading_sd") if known else None)
    cands = []

    def try_start(dh):
        start = Pose(x, y, z, (h0 + dh) % 360.0, pitch, roll)
        ref, hit = scene.render(cam, start)
        ka, kb = matcher(img, ref)
        P = []
        for (u0, v0), (u1, v1) in zip(ka, kb):
            X = hit[min(int(v1), cam.height - 1), min(int(u1), cam.width - 1)]
            if np.all(np.isfinite(X)):
                P.append((u0, v0, *X))
        P = np.array(P).reshape(-1, 5)
        c, inl = gate.robust_solve(cam, start.centre, start.heading, pitch, roll, P, psd, rng=rng)
        cands.append((start.heading, c, inl, len(P)))
        log(f"  start {start.heading:.0f}: {len(P)} matches, {len(inl)} agree")

    for dh in offsets:
        try_start(dh)
    r = gate.judge(cands, phone_heading=h0 if known else None)
    # a usable compass that found nothing confident may be one of the common gross errors: try +-90 and 180 too
    if offsets == [0.0] and r.verdict != "confident" and req.get("gross_sweep", True):
        for dh in gate.GROSS_DIRECTIONS:
            try_start(dh)
        r = gate.judge(cands, phone_heading=h0)
    out = r.to_json()
    out["seconds"] = round(time.time() - t0, 1)
    return out


MIN_MODEL = 8              # smaller models are not returned
EXHAUSTIVE_MAX = 150         # photo sets up to this size: every pair is matched; larger: neighbours in time order


def run_sfm(req):
    """Structure from motion with COLMAP on a photo set. req: photos [{path}], in time order; colmap: the program.
    Returns the largest model as COLMAP text (cameras_txt, images_txt) plus counts. Needs no GPU, but SIFT is
    much faster with one."""
    import shutil
    import subprocess
    import tempfile
    colmap = req.get("colmap") or "colmap"
    photos = req.get("photos") or []
    if len(photos) < 3:
        raise ValueError("structure from motion needs at least 3 photos")
    work = tempfile.mkdtemp(prefix="pf_sfm_")
    try:
        img = os.path.join(work, "images")
        os.makedirs(img)
        seen = set()
        for p in photos:
            src = to_local_path(p["path"])
            name = os.path.basename(src)
            if name.lower() in seen or not os.path.exists(src):
                continue
            seen.add(name.lower())
            os.symlink(os.path.abspath(src), os.path.join(img, name))
        db = os.path.join(work, "db.db")

        def step(label, args):
            log(f"{label}")
            r = subprocess.run([colmap] + args, capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(f"COLMAP {args[0]} failed: {(r.stderr or r.stdout)[-600:]}")

        step(f"finding features in {len(seen)} photos",
             ["feature_extractor", "--database_path", db, "--image_path", img,
              "--ImageReader.camera_model", "SIMPLE_RADIAL", "--ImageReader.single_camera_per_folder", "1"])
        if len(seen) <= EXHAUSTIVE_MAX:
            step("matching every pair", ["exhaustive_matcher", "--database_path", db])
        else:
            step("matching neighbours in time order", ["sequential_matcher", "--database_path", db,
                                                       "--SequentialMatching.overlap", "20",
                                                       "--SequentialMatching.quadratic_overlap", "1"])
        out = os.path.join(work, "sparse")
        os.makedirs(out)
        step("reconstructing (the longest step)", ["mapper", "--database_path", db, "--image_path", img,
                                                   "--output_path", out])
        models = [os.path.join(out, m) for m in sorted(os.listdir(out))]
        if not models:
            raise ValueError("COLMAP could not reconstruct these photos: do they overlap?")
        best, best_n, sizes = None, -1, []
        for m in models:
            t = m + "_txt"
            os.makedirs(t)
            step(f"exporting model {os.path.basename(m)}", ["model_converter", "--input_path", m, "--output_path", t,
                                                            "--output_type", "TXT"])
            with open(os.path.join(t, "images.txt")) as fh:
                n = sum(1 for ln in fh if ln.strip() and not ln.startswith("#")) // 2
            sizes.append(n)
            if n > best_n:
                best, best_n = t, n
        with open(os.path.join(best, "cameras.txt")) as fc, open(os.path.join(best, "images.txt")) as fi:
            ans = dict(cameras_txt=fc.read(), images_txt=fi.read(), registered=best_n, photos=len(seen),
                       models=sorted(sizes, reverse=True))
        # every model big enough to place on its own (largest first): walks often split at corners
        extra = []
        for m, n in sorted(zip(models, sizes), key=lambda t: -t[1]):
            t = m + "_txt"
            if t == best or n < MIN_MODEL:
                continue
            with open(os.path.join(t, "cameras.txt")) as fc, open(os.path.join(t, "images.txt")) as fi:
                extra.append(dict(cameras_txt=fc.read(), images_txt=fi.read(), registered=n))
        ans["more_models"] = extra
        log(f"model with {best_n} of {len(seen)} photos" + (f" (other models: {sorted(sizes, reverse=True)[1:]})"
                                                             if len(sizes) > 1 else ""))
        return ans
    finally:
        shutil.rmtree(work, ignore_errors=True)


class Service:
    """Holds the matcher and the meshes between requests (serve mode keeps one alive)."""

    def __init__(self):
        import numpy as np
        from osgeo import gdal  # noqa: F401  (import GDAL before torch: their libjpeg builds clash)
        import torch
        self.dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.matcher = None
        self.scenes = {}
        self.models = {}                             # LoD2 fit: segmenter and depth model (lod2_helper.py)
        self.rng = np.random.default_rng(0)

    def scene(self, mesh, offset):
        from .mesh import MeshScene
        key = (mesh, tuple(float(v) for v in offset))
        if key not in self.scenes:
            log(f"loading mesh ({self.dev})")
            self.scenes.clear()                      # one mesh in memory at a time
            s = MeshScene(to_local_path(mesh), key[1], self.dev, log=log)
            if s.untextured == len(s.tiles):
                log("warning: the mesh has no textures; automatic matching needs wall textures and will likely fail")
            self.scenes[key] = s
        return self.scenes[key]

    def answer(self, req):
        if "sfm" in req:
            return run_sfm(req["sfm"])
        if "lod2_scale" in req:
            from .lod2_helper import run_scale
            return run_scale(req["lod2_scale"], self.dev, self.models, log)
        if "lod2" in req:
            from .lod2_helper import run_lod2
            return run_lod2(req["lod2"], self.dev, self.models, log)
        if "references" in req:
            return self.answer_photos(req)
        t0 = time.time()
        scene = self.scene(req["mesh"], req.get("offset") or (0, 0, 0))
        if self.matcher is None:
            log("loading matcher")
            self.matcher = Matcher(self.dev)
        log(f"ready in {time.time() - t0:.0f} s")
        results = []
        photos = req.get("photos") or []
        for i, p in enumerate(photos):
            log(f"photo {i + 1}/{len(photos)}: {p.get('id')}")
            try:
                r = correct_photo(p, scene, self.matcher, self.rng)
            except Exception as e:
                r = dict(verdict="failed", reason=f"error: {e}")
            r["id"] = p.get("id")
            results.append(r)
            log(f"  {r['verdict']}: {r.get('reason', '')}")
        return dict(results=results, device=str(self.dev))

    def answer_photos(self, req):
        """Heading from earlier photos (no mesh): see photos.py."""
        from .photos import correct_from_photos
        if self.matcher is None:
            log("loading matcher")
            self.matcher = Matcher(self.dev)
        cache = {}

        def load(p):
            key = p.get("path")
            if key not in cache:
                if len(cache) > 60:
                    cache.pop(next(iter(cache)))
                cache[key] = load_photo(to_local_path(key), p["camera"], p.get("distortion"))
            return cache[key]

        refs = req.get("references") or []
        photos = req.get("photos") or []
        dem = None
        if req.get("dsm"):
            from ..terrain.dem import Dem
            dem = Dem(to_local_path(req["dsm"]))
        log(f"{len(photos)} photos, {len(refs)} earlier photos as references"
            + ("; position from the elevation model" if dem else "; heading only"))
        results = []
        for i, p in enumerate(photos):
            log(f"photo {i + 1}/{len(photos)}: {p.get('id')}")
            t0 = time.time()
            try:
                win = dem.window(float(p["x"]), float(p["y"]), 180.0) if dem is not None else None
                r = correct_from_photos(p, refs, load, self.matcher, win)
            except Exception as e:
                r = dict(verdict="failed", reason=f"error: {e}")
            r["id"] = p.get("id")
            r["seconds"] = round(time.time() - t0, 1)
            results.append(r)
            log(f"  {r['verdict']}: {r.get('reason', '')}")
        return dict(results=results, device=str(self.dev))


def main():
    """One request from stdin to EOF; or with --serve, one JSON request per line, one answer line each."""
    service = Service()
    if "--serve" not in sys.argv[1:]:
        json.dump(service.answer(json.load(sys.stdin)), sys.stdout)
        sys.stdout.write("\n")
        return
    log("serving")
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            ans = service.answer(json.loads(line))
        except Exception as e:
            ans = dict(error=str(e))
        sys.stdout.write(json.dumps(ans) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
