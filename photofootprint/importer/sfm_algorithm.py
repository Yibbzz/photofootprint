"""Processing algorithm: take photo positions and directions from an OpenSfM or COLMAP reconstruction."""

import math

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields,
    QgsGeometry, QgsPointXY, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource, QgsProcessingParameterFile,
)

from .. import compat
from ..camera.correct import HEADING_SD
from ..geo import true_north_offset
from . import sfm

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
GEOREF_POSITION_SD = 3.0     # metres, 1 sd: assumed for a model OpenSfM fitted to GPS itself
MIN_POSITION_SD = 2.0
# anchors: photos whose position and heading were corrected precisely. egenioussBench, 412 photos placed on 13
# mesh auto-correct anchors: 0.58 m and 0.34 deg median (bench/RESULTS-ideas.md section 10)
ANCHOR_HEADING = ("corrected_1", "corrected_2", "skyline", "auto_mesh")
ANCHOR_POSITION = ("corrected", "surveyed")
ANCHORED_HEADING_SD = 0.75
ANCHORED_POSITION_SD = 0.75
MAX_GPS_TURN_SD = 2.0      # a smaller model placed from GPS with a vaguer turn than this is not used (a
                           # 150-photo Mapillary walk: such models made headings worse than the compass)
FIELDS = [("sfm_note", compat.STRING)]


class ApplySfmPosesAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, MODEL, MOVE, ANCHORS, OUTPUT = "PHOTOS", "MODEL", "MOVE", "ANCHORS", "OUTPUT"

    def name(self):
        return "applysfmposes"

    def displayName(self):
        return "Take directions from a 3D reconstruction (OpenSfM, COLMAP)"

    def shortHelpString(self):
        return ("Structure-from-motion software (OpenSfM, COLMAP, and the tools built on them) works out where "
                "each photo was taken and which way it pointed from what overlapping photos have in common. "
                "Its directions are much better than a phone compass. This tool copies them into the photo "
                "layer, matching photos by file name.\n\n"
                "Model: an OpenSfM reconstruction.json, or the images.txt of a COLMAP model exported as "
                "text (cameras.txt must be beside it).\n\n"
                "An OpenSfM model with a reference_lla is already on the globe. Any other model is placed "
                "from the photos' GPS: 'up' is taken as the cameras' average up direction (photos are "
                "held roughly level on average) and the model is scaled, turned and shifted to fit the GPS "
                "positions. At least 3 matched photos are needed, a few metres apart; more photos and a "
                "longer walk give a better turn. GPS fixes that disagree with the rest are left out.\n\n"
                "Anchors: phone GPS is often off by several metres in the same direction for a whole walk, and "
                "fitting to it cannot remove that. With 'Place on corrected photos', a model with 3 or more photos "
                "whose position was corrected (clicked points with 5+ points, the mesh auto-correct, a survey: "
                "position_source 'corrected' or 'surveyed') is placed on those instead; 5 or more, spread along the "
                "walk, are better. Photos with a trusted heading also set its turn. Anchors keep their own pose.\n\n"
                "Updated photos get heading_source 'sfm'; the compass value stays in heading_exif. With "
                "'Also move photos', positions come from the model too (position_source 'sfm').\n\n"
                "The output is a copy of the photo layer; sfm_note says what happened to each photo.")

    def createInstance(self):
        return ApplySfmPosesAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer", [compat.SOURCE_POINT]))
        self._model_parameter()
        self.addParameter(QgsProcessingParameterBoolean(self.MOVE, "Also move photos to the reconstructed positions",
                                                        defaultValue=True))
        self.addParameter(QgsProcessingParameterBoolean(
            self.ANCHORS, "Place on corrected photos (anchors) when there are 3 or more", defaultValue=True))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Photos with reconstructed directions",
                                                            type=compat.SOURCE_POINT))

    def _model_parameter(self):
        self.addParameter(QgsProcessingParameterFile(
            self.MODEL, "Reconstruction (OpenSfM reconstruction.json or COLMAP images.txt)",
            fileFilter="Reconstructions (*.json *.txt);;All files (*.*)"))

    def _reconstruction(self, parameters, context, feedback, feats):
        try:
            return sfm.read_model(self.parameterAsFile(parameters, self.MODEL, context))
        except (OSError, ValueError, KeyError) as e:
            raise QgsProcessingException(f"Could not read the reconstruction: {e}")

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        if source is None:
            raise QgsProcessingException("A photo layer is required.")
        crs = source.sourceCrs()
        if not crs.isValid() or crs.isGeographic():
            raise QgsProcessingException("The photo layer must be in a projected CRS in metres.")
        move = self.parameterAsBool(parameters, self.MOVE, context)
        use_anchors = self.parameterAsBool(parameters, self.ANCHORS, context)
        feats = list(source.getFeatures())
        recons = self._reconstruction(parameters, context, feedback, feats)
        if not isinstance(recons, list):
            recons = [recons]
        for recon in recons[:1]:
            feedback.pushInfo(f"{recon.source} model with {len(recon.cameras)} photos"
                              f"{', georeferenced' if recon.georeferenced else ''}"
                              f"{f' (and {len(recons) - 1} smaller models)' if len(recons) > 1 else ''}.")
        by_key = {}
        for f in feats:
            if not f.geometry().isEmpty():
                by_key.setdefault(sfm.match_key(f["path"] or ""), f)
        tctx = context.transformContext()

        poses = {}                                  # key -> (x, y, true heading, pitch, roll, heading_sd, pos_sd, cam)
        anchors, heads, keep = {}, {}, set()
        if use_anchors and not recons[0].georeferenced:
            for k, f in by_key.items():
                pt = f.geometry().asPoint()
                h = _num(f["heading"]) if "heading" in f.fields().names() else None
                trusted = str(f["heading_source"]) in ANCHOR_HEADING if "heading_source" in f.fields().names() else False
                if trusted and h is not None:
                    heads[k] = (h + true_north_offset(pt, crs, crs, tctx)) % 360.0     # true -> grid
                if "position_source" in f.fields().names() and str(f["position_source"]) in ANCHOR_POSITION:
                    anchors[k] = (pt.x(), pt.y())
        failed = []
        for mi, recon in enumerate(recons):
            if len(recons) > 1:
                feedback.pushInfo(f"Model {mi + 1} of {len(recons)}: {len(recon.cameras)} photos.")
            model_keys = {sfm.match_key(c.name) for c in recon.cameras}
            n_anc = len(set(anchors) & model_keys)
            if recon.georeferenced:
                to_layer = QgsCoordinateTransform(WGS84, crs, tctx)
                for c in recon.cameras:
                    lat, lon, _ = sfm.enu_to_lla(c.x, c.y, c.z, recon.reference)
                    h, p, r = sfm.matrix_to_angles(sfm.enu_matrix_at(c.matrix, c.x, c.y, recon.reference))
                    pt = to_layer.transform(QgsPointXY(lon, lat))
                    poses[sfm.match_key(c.name)] = (pt.x(), pt.y(), h, p, r, HEADING_SD["sfm"], GEOREF_POSITION_SD, c)
            elif n_anc >= sfm.MIN_ANCHORS:
                try:
                    placed, fit = sfm.align_to_anchors(recon, anchors, heads)
                except ValueError as e:
                    failed.append(f"model {mi + 1} ({len(recon.cameras)} photos): {e}")
                    continue
                feedback.pushInfo(f"Placed on {fit.used} corrected photos (anchors): fit {fit.rms_m:.2f} m rms"
                                  f"{'; turn from ' + str(len(set(heads) & model_keys)) + ' trusted headings' if len(set(heads) & model_keys) >= sfm.MIN_ANCHORS else ''}.")
                if fit.used < 5:
                    feedback.pushWarning("Fewer than 5 anchors: the placement can be a metre or more off at the ends of "
                                         "the walk. Correct a few more photos, spread along it, for a firmer fit.")
                if fit.left_out:
                    feedback.pushWarning(f"{len(fit.left_out)} anchors disagreed with the rest and were not used: "
                                         f"{', '.join(sorted(fit.left_out)[:10])}. Check their corrections.")
                keep |= set(anchors) & model_keys
                psd = max(ANCHORED_POSITION_SD, fit.rms_m)
                for c in placed:
                    h, p, r = c.angles()
                    h = (h - true_north_offset(QgsPointXY(c.x, c.y), crs, crs, tctx)) % 360.0
                    poses[sfm.match_key(c.name)] = (c.x, c.y, h, p, r, ANCHORED_HEADING_SD, psd, c)
            else:
                if use_anchors and n_anc:
                    feedback.pushWarning(f"Only {n_anc} corrected photos (anchors) in the model; 3 are needed. Placing "
                                         "from GPS, which may be off by several metres for the whole walk.")
                gps = {k: (f.geometry().asPoint().x(), f.geometry().asPoint().y(), _num(f["z"]))
                       for k, f in by_key.items()}
                try:
                    placed, fit = sfm.align(recon, gps)
                except ValueError as e:
                    failed.append(f"model {mi + 1} ({len(recon.cameras)} photos): {e}")
                    continue
                feedback.pushInfo(f"Placed from {fit.used} GPS positions: scale {fit.scale:.4g}, GPS fit "
                                  f"{fit.rms_m:.1f} m rms, turn uncertainty {fit.heading_sd:.1f} deg (1 sd).")
                if len(recons) > 1 and fit.heading_sd > MAX_GPS_TURN_SD:
                    feedback.pushWarning(f"Model {mi + 1} is too short to turn reliably from GPS (+-{fit.heading_sd:.1f} deg): "
                                         "its photos are left as they were. Correct 3 of them to anchor it.")
                    continue
                if fit.left_out:
                    feedback.pushWarning(f"{len(fit.left_out)} photos' GPS disagreed with the rest and was not used "
                                         f"to place the model: {', '.join(sorted(fit.left_out)[:10])}")
                hsd = max(HEADING_SD["sfm"], fit.heading_sd)
                psd = max(MIN_POSITION_SD, fit.rms_m / math.sqrt(fit.used))
                for c in placed:
                    h, p, r = c.angles()                # relative to grid north of the layer CRS
                    h = (h - true_north_offset(QgsPointXY(c.x, c.y), crs, crs, tctx)) % 360.0
                    poses[sfm.match_key(c.name)] = (c.x, c.y, h, p, r, hsd, psd, c)
        for msg in failed:
            feedback.pushWarning(f"Could not place {msg}")
        if not poses:
            raise QgsProcessingException("Could not place the model on the map: " + "; ".join(failed))


        fields = QgsFields(source.fields())
        for n, t in FIELDS:
            if fields.indexOf(n) < 0:
                fields.append(QgsField(n, t))
        names = [f.name() for f in fields]
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, source.wkbType(), crs)
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        matched = 0
        for i, feat in enumerate(feats):
            if feedback.isCanceled():
                break
            out = {f.name(): feat[f.name()] for f in source.fields()}
            geom = feat.geometry()
            key = sfm.match_key(out.get("path") or "")
            pose, owner = poses.get(key), by_key.get(key)
            if pose is None or owner is None:
                out["sfm_note"] = "not in the reconstruction"
            elif owner.id() != feat.id():
                out["sfm_note"] = "another photo in the layer has the same file name: not updated"
            elif key in keep:
                out["sfm_note"] = "anchor: kept its corrected pose"
            else:
                x, y, h, p, r, hsd, psd, cam = pose
                if "heading_exif" in names and _num(out.get("heading_exif")) is None:
                    out["heading_exif"] = out.get("heading")
                out.update(heading=round(h, 2), heading_source="sfm", heading_sd=round(hsd, 2),
                           pitch=round(p, 2), pitch_source="sfm", roll=round(r, 2))
                if cam.hfov and not cam.is_360:
                    out.update(hfov=round(cam.hfov, 3), fov_source="sfm")
                    w, hh = _num(out.get("width")), _num(out.get("height"))
                    if w and hh:
                        f_px = (w / 2.0) / math.tan(math.radians(cam.hfov / 2.0))
                        out.update(vfov=round(math.degrees(2 * math.atan(hh / 2.0 / f_px)), 3),
                                   focal_px=round(f_px, 1))
                note = "direction from the reconstruction"
                if move:
                    moved = math.hypot(x - geom.asPoint().x(), y - geom.asPoint().y())
                    geom = QgsGeometry.fromPointXY(QgsPointXY(x, y))
                    out.update(x=x, y=y, position_sd=round(psd, 2), position_source="sfm")
                    note += f", moved {moved:.1f} m"
                if out.get("status") == "no_heading":
                    out["status"] = "ok"
                out["sfm_note"] = note
                matched += 1
            f = QgsFeature(fields)
            f.setGeometry(geom)
            f.setAttributes([out.get(n) for n in names])
            sink.addFeature(f, QgsFeatureSink.FastInsert)
            feedback.setProgress(100.0 * (i + 1) / max(len(feats), 1))
        unmatched = len(feats) - matched
        feedback.pushInfo(f"{matched} photos updated from the reconstruction, {unmatched} not in it.")
        return {self.OUTPUT: dest, "MATCHED": matched, "UNMATCHED": unmatched}


def _num(v):
    try:
        v = float(v)
        return v if v == v else None
    except (TypeError, ValueError):
        return None
