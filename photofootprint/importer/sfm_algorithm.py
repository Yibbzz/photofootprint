"""Processing algorithm: take photo positions and directions from an OpenSfM or COLMAP reconstruction."""

import math

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsField, QgsFields,
    QgsGeometry, QgsPointXY, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource, QgsProcessingParameterFile,
)

from .. import compat
from ..compat import FAST_INSERT
from ..camera.correct import HEADING_SD
from ..geo import true_north_offset
from . import sfm

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
GEOREF_POSITION_SD = 3.0     # metres, 1 sd: assumed for a model OpenSfM fitted to GPS itself
MIN_POSITION_SD = 2.0
FIELDS = [("sfm_note", compat.STRING)]


class ApplySfmPosesAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, MODEL, MOVE, OUTPUT = "PHOTOS", "MODEL", "MOVE", "OUTPUT"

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
                "Updated photos get heading_source 'sfm'; the compass value stays in heading_exif. With "
                "'Also move photos', positions come from the model too (position_source 'sfm').\n\n"
                "The output is a copy of the photo layer; sfm_note says what happened to each photo.")

    def createInstance(self):
        return ApplySfmPosesAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer", [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterFile(
            self.MODEL, "Reconstruction (OpenSfM reconstruction.json or COLMAP images.txt)",
            fileFilter="Reconstructions (*.json *.txt);;All files (*.*)"))
        self.addParameter(QgsProcessingParameterBoolean(self.MOVE, "Also move photos to the reconstructed positions",
                                                        defaultValue=True))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Photos with reconstructed directions",
                                                            type=compat.SOURCE_POINT))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        if source is None:
            raise QgsProcessingException("A photo layer is required.")
        crs = source.sourceCrs()
        if not crs.isValid() or crs.isGeographic():
            raise QgsProcessingException("The photo layer must be in a projected CRS in metres.")
        move = self.parameterAsBool(parameters, self.MOVE, context)
        try:
            recon = sfm.read_model(self.parameterAsFile(parameters, self.MODEL, context))
        except (OSError, ValueError, KeyError) as e:
            raise QgsProcessingException(f"Could not read the reconstruction: {e}")
        feedback.pushInfo(f"{recon.source} model with {len(recon.cameras)} photos"
                          f"{', georeferenced' if recon.georeferenced else ''}.")

        feats = list(source.getFeatures())
        by_key = {}
        for f in feats:
            if not f.geometry().isEmpty():
                by_key.setdefault(sfm.match_key(f["path"] or ""), f)
        tctx = context.transformContext()

        poses = {}                                  # key -> (x, y, true heading, pitch, roll, heading_sd, pos_sd, cam)
        if recon.georeferenced:
            to_layer = QgsCoordinateTransform(WGS84, crs, tctx)
            for c in recon.cameras:
                lat, lon, _ = sfm.enu_to_lla(c.x, c.y, c.z, recon.reference)
                h, p, r = sfm.matrix_to_angles(sfm.enu_matrix_at(c.matrix, c.x, c.y, recon.reference))
                pt = to_layer.transform(QgsPointXY(lon, lat))
                poses[sfm.match_key(c.name)] = (pt.x(), pt.y(), h, p, r, HEADING_SD["sfm"], GEOREF_POSITION_SD, c)
        else:
            gps = {k: (f.geometry().asPoint().x(), f.geometry().asPoint().y(), _num(f["z"]))
                   for k, f in by_key.items()}
            try:
                placed, fit = sfm.align(recon, gps)
            except ValueError as e:
                raise QgsProcessingException(f"Could not place the model on the map: {e}")
            feedback.pushInfo(f"Placed from {fit.used} GPS positions: scale {fit.scale:.4g}, GPS fit "
                              f"{fit.rms_m:.1f} m rms, turn uncertainty {fit.heading_sd:.1f} deg (1 sd).")
            if fit.left_out:
                feedback.pushWarning(f"{len(fit.left_out)} photos' GPS disagreed with the rest and was not used "
                                     f"to place the model: {', '.join(sorted(fit.left_out)[:10])}")
            hsd = max(HEADING_SD["sfm"], fit.heading_sd)
            psd = max(MIN_POSITION_SD, fit.rms_m / math.sqrt(fit.used))
            for c in placed:
                h, p, r = c.angles()                # relative to grid north of the layer CRS
                h = (h - true_north_offset(QgsPointXY(c.x, c.y), crs, crs, tctx)) % 360.0
                poses[sfm.match_key(c.name)] = (c.x, c.y, h, p, r, hsd, psd, c)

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
            sink.addFeature(f, FAST_INSERT)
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
