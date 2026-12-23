"""The helper's LoD2 facade fit: photos -> depth and building labels -> facade points -> lod2fit.fit_walk.

Request (inside the helper's JSON): {"lod2": {"citygml": [CityGML files in the photos' CRS], or instead
    "footprints": [building outlines as rings [[x, y], ...] in the photos' CRS, e.g. from OS OpenMap Local or OSM],
    "photos": [photo dicts as for the mesh correction, in walk order: "id", "path", "camera", "distortion" (optional),
               "x", "y", "heading", "pitch", "roll"],
    "seg": photos per window (default 40), "gps_rule": true (default) | false,
    "depth_scale": factor for the depth model on this camera (required; "auto" = lod2fit.estimate_scale, experimental:
                   on egenioussBench it chose 0.76 where 0.53 is right, and the fit then chose wrong walls)}}
Depth-scale calibration: {"lod2_scale": {"photos": [{"path", "camera", "distortion" (optional),
    "distance": metres from the camera to a flat wall, photographed square-on}]}} (at least three shots, e.g. two each at
    5, 10 and 15 m). Answer: {"depth_scale", "spread", "ok", "shots": [...]}; use depth_scale only if ok (all shots within
    10 % of it).
Answer: {"results": [{"id", "verdict": confident|unsure|failed, "reason", "x", "y", "heading", "moved_m",
                      "turn_deg", "window", "axis_deg", "axis_ratio", "gap_m", "certified", "wall_share"}], "windows": n,
                      "models": {...}, "device"}
certified (Proposition 4): the window's choice is its best fit by more than lod2fit.CERT_GAP and at least
lod2fit.WALL_FLOOR of its points lie on walls. In tests certified windows were wrong about 3 % of the time, others
44 %; the certificate is exact only where the depth is adequate, which a user cannot check.
axis_deg: the bearing (grid, 0-180) along which a confident photo's position is least certain (Proposition 1: a
straight street front fixes the position across the street, not along it); axis_ratio near 0 means one wall direction
dominates the window, near 1 walls of all directions.
A confident photo's position and heading are corrected; an unsure one keeps its recorded pose.

Models, both permissively licensed (the plugin ships nothing else):
  segmentation  openmmlab/upernet-convnext-small (MIT; ADE20K classes), via transformers
  depth         Intel/zoedepth-nyu-kitti (ZoeDepth, MIT; metric depth), via transformers
Weights are downloaded by transformers on first use. (Metric3D v2, MoGe-2 and SegFormer, used in the research, have
non-commercial terms and are not used here.)
"""
import time

import numpy as np

from . import consensus as cons
from . import lod2fit as lf

SEG_MODEL = "openmmlab/upernet-convnext-small"
DEPTH_MODEL = "Intel/zoedepth-nyu-kitti"
SLACK = 2.5                 # depth/height limits widened by this before the depth scale is known (lod2fit.SCALES)


class FacadeModels:
    """Segmenter and depth model, loaded once."""

    def __init__(self, dev, log):
        import torch
        from transformers import AutoImageProcessor, UperNetForSemanticSegmentation
        self.torch, self.dev = torch, dev
        log(f"loading segmentation model {SEG_MODEL}")
        self.proc = AutoImageProcessor.from_pretrained(SEG_MODEL)
        self.seg = UperNetForSemanticSegmentation.from_pretrained(SEG_MODEL).eval().to(dev)
        lab = {k.lower(): int(v) for k, v in self.seg.config.label2id.items()}
        self.building = {lab[k] for k in lf.BUILDING_CLASSES if k in lab}
        log(f"loading depth model {DEPTH_MODEL}")
        from transformers import ZoeDepthForDepthEstimation
        self.dproc = AutoImageProcessor.from_pretrained(DEPTH_MODEL)
        self.depth = ZoeDepthForDepthEstimation.from_pretrained(DEPTH_MODEL).eval().to(dev)

    def labels(self, im):
        t = self.torch
        with t.no_grad():
            x = self.proc(images=im, return_tensors="pt").to(self.dev)
            o = self.seg(**x).logits
            o = t.nn.functional.interpolate(o, size=im.shape[:2], mode="bilinear", align_corners=False)
        return o.argmax(1)[0].cpu().numpy()

    def metric_depth(self, im, cam):
        """z-depth (m) at the image's size."""
        t = self.torch
        with t.no_grad():
            x = self.dproc(images=im, return_tensors="pt").to(self.dev)
            out = self.depth(**x)
            d = self.dproc.post_process_depth_estimation(out, source_sizes=[im.shape[:2]])[0]["predicted_depth"]
        return d.float().cpu().numpy()

def run_lod2(req, dev, models_cache, log):
    from ..camera.model import rotation
    from .helper import load_photo, to_local_path
    t0 = time.time()
    photos = req.get("photos") or []
    gml = [to_local_path(p) for p in req.get("citygml") or []]
    given = [np.asarray(r, float)[:, :2] for r in req.get("footprints") or [] if len(r) >= 3]
    if not photos or not (gml or given):
        raise ValueError("the facade fit needs photos and building outlines (CityGML files or footprint rings)")
    xy = np.array([[float(p["x"]), float(p["y"])] for p in photos])
    lo, hi = xy.min(0) - lf.MARGIN_M, xy.max(0) + lf.MARGIN_M
    bbox = (lo[0], lo[1], hi[0], hi[1])
    rings = lf.read_footprints(gml, bbox) if gml else []
    for r in given:
        if (r[:, 0].max() >= bbox[0] and r[:, 0].min() <= bbox[2] and r[:, 1].max() >= bbox[1]
                and r[:, 1].min() <= bbox[3]):
            rings.append(r)
    log(f"{len(rings)} building footprints near the {len(photos)} photos")
    if not rings:
        raise ValueError("no building outlines near the photos (wrong CRS or area?)")
    field = lf.WallField.from_rings(rings, bbox)
    if "facade" not in models_cache:
        models_cache["facade"] = FacadeModels(dev, log)
    m = models_cache["facade"]
    rng = np.random.default_rng(0)
    scale = req.get("depth_scale")
    if scale is None:
        raise ValueError("the LoD2 fit needs the depth scale for this camera (depth_scale): a wrong scale makes the fit "
                         "choose wrong walls that the neighbour check cannot catch")
    offsets, failed = {}, {}
    for i, p in enumerate(photos):
        try:
            im, cam = load_photo(to_local_path(p["path"]), p["camera"], p.get("distortion"))
            R = rotation(float(p["heading"]), float(p.get("pitch") or 0.0), float(p.get("roll") or 0.0))
            offsets[p["id"]] = lf.facade_offsets(m.metric_depth(im, cam), m.labels(im), m.building,
                                                 cam.focal_px, cam.cx, cam.cy, R, n=3 * lf.PTS_PER_PHOTO, rng=rng,
                                                 slack=SLACK)
        except Exception as e:
            failed[p["id"]] = f"error: {e}"
        if (i + 1) % 20 == 0 or i + 1 == len(photos):
            log(f"facade points: {i + 1}/{len(photos)} photos")
    ids = [p["id"] for p in photos]
    if scale == "auto":
        flat = {a: np.asarray(P, float)[:, :2] for a, P in offsets.items()}   # limits come after the scale
        flat = {a: P[np.random.default_rng(1).choice(len(P), min(len(P), lf.PTS_PER_PHOTO), replace=False)]
                for a, P in flat.items()}
        scale, _ = lf.estimate_scale(ids, xy, {a: P for a, P in flat.items()}, field, log=log)
    scale = float(scale)
    offsets = {a: lf.rescale(P, scale, rng=rng) for a, P in offsets.items()}
    fits = lf.fit_walk([p["id"] for p in photos], xy, offsets, field, seg=int(req.get("seg") or lf.SEG),
                       prior_w=cons.GPS_WEIGHT if req.get("gps_rule", True) else 0.0, log=log)
    results = []
    for p, f in zip(photos, fits):
        r = dict(id=p["id"], verdict=f.verdict, reason=f.reason, window=f.window)
        if p["id"] in failed:
            r.update(verdict="failed", reason=failed[p["id"]])
        elif f.verdict == "confident":
            r.update(x=f.x, y=f.y, heading=(float(p["heading"]) + f.turn) % 360.0, turn_deg=f.turn,
                     moved_m=f.moved_m, axis_deg=f.axis_deg, axis_ratio=f.axis_ratio, gap_m=f.gap_m,
                     certified=f.certified, wall_share=f.wall_share)
        results.append(r)
    n_conf = sum(r["verdict"] == "confident" for r in results)
    log(f"LoD2 fit: {n_conf} of {len(results)} photos confident ({time.time() - t0:.0f} s)")
    return dict(results=results, windows=len({f.window for f in fits if f.window is not None}),
                models=dict(segmentation=SEG_MODEL, depth=DEPTH_MODEL), depth_scale=scale, device=str(dev))


def run_scale(req, dev, models_cache, log):
    """Depth scale for one camera from square-on photos of a flat wall at measured distances (lod2fit.calibrate_scale)."""
    from .helper import load_photo, to_local_path
    photos = req.get("photos") or []
    if len(photos) < 3:
        raise ValueError("the depth-scale calibration needs at least three wall photos with their distances")
    if "facade" not in models_cache:
        models_cache["facade"] = FacadeModels(dev, log)
    m = models_cache["facade"]
    shots = []
    for p in photos:
        im, cam = load_photo(to_local_path(p["path"]), p["camera"], p.get("distortion"))
        d = lf.wall_depth(m.metric_depth(im, cam), m.labels(im), m.building)
        shots.append(dict(path=p["path"], distance=float(p["distance"]), depth=d,
                          scale=float(p["distance"]) / d if d and d > 0 else None))
        log(f"wall at {float(p['distance']):.1f} m: depth model says {d:.2f} m")
    s, spread, ok = lf.calibrate_scale([(x["depth"], x["distance"]) for x in shots])
    log(f"depth scale {s:.3f}, largest disagreement {spread * 100:.0f} % -> {'usable' if ok else 'NOT usable (shots disagree)'}")
    return dict(depth_scale=s, spread=spread, ok=ok, shots=shots, models=dict(segmentation=SEG_MODEL, depth=DEPTH_MODEL))
