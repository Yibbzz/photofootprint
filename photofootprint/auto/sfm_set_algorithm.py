"""Processing algorithm: correct a whole photo set by structure from motion (COLMAP run by the helper), placed on
corrected photos (anchors) or, failing that, on the photos' GPS."""

from qgis.core import QgsProcessingException, QgsProcessingParameterString, QgsSettings

from ..importer import sfm
from ..importer.sfm_algorithm import ApplySfmPosesAlgorithm
from ..paths import resolve_photo_path
from . import client
from .algorithm import COMMAND_KEY

COLMAP_KEY = "PhotoFootprint/colmap_command"
SECONDS_PER_PHOTO = 20       # generous: features, matching and mapping together (412 photos took 25 min on a GPU)


class CorrectPhotoSetAlgorithm(ApplySfmPosesAlgorithm):
    COMMAND, COLMAP = "COMMAND", "COLMAP"

    def name(self):
        return "correctphotoset"

    def displayName(self):
        return "Correct a photo set (structure from motion)"

    def shortHelpString(self):
        return ("Corrects every photo of an overlapping set at once, with no clicking. COLMAP (run by the helper) "
                "works out how the photos sit relative to each other from what they have in common; the whole set is "
                "then placed on the map.\n\n"
                "Placing it: on photos you have already corrected (anchors: 3 or more with a corrected position, "
                "for example by 5 clicked points or the mesh auto-correct; 5 or more spread along the walk are "
                "better), otherwise on the photos' GPS. Phone GPS is often off by several metres in the same "
                "direction for a whole walk, which fitting to GPS cannot remove; anchors can. On a 412-photo test "
                "walk, 13 mesh auto-correct anchors put every photo within 0.58 m and 0.34 deg (median), from "
                "5.3 m and 1.6 deg.\n\n"
                "The photos must overlap: each sharing about half its view with the next, taken a few metres apart. "
                "Photos that do not join the main reconstruction are left as they were. One camera is assumed for "
                "the whole set.\n\n"
                "Helper command: as for the auto-correct tools. COLMAP: the COLMAP program as the helper sees it "
                "(for a helper in WSL, a Linux path).\n\n"
                "Updated photos get heading_source and position_source 'sfm'; sfm_note says what happened to each.")

    def createInstance(self):
        return CorrectPhotoSetAlgorithm()

    def _model_parameter(self):
        s = QgsSettings()
        self.addParameter(QgsProcessingParameterString(self.COMMAND, "Helper command",
                                                       defaultValue=str(s.value(COMMAND_KEY, "") or "")))
        self.addParameter(QgsProcessingParameterString(self.COLMAP, "COLMAP program",
                                                       defaultValue=str(s.value(COLMAP_KEY, "colmap") or "colmap")))

    def _reconstruction(self, parameters, context, feedback, feats):
        command = self.parameterAsString(parameters, self.COMMAND, context).strip()
        colmap = self.parameterAsString(parameters, self.COLMAP, context).strip() or "colmap"
        if not command:
            raise QgsProcessingException("Give the helper command (see the auto-correct tools).")
        s = QgsSettings()
        s.setValue(COMMAND_KEY, command)
        s.setValue(COLMAP_KEY, colmap)
        layer = self.parameterAsVectorLayer(parameters, self.PHOTOS, context)
        base = layer.source() if layer is not None else ""
        names = feats[0].fields().names() if feats else []
        rows = []
        for f in feats:
            path = resolve_photo_path(str(f["path"] or ""), base) if "path" in names else ""
            if path:
                rows.append((str(f["datetime"] or "") if "datetime" in names else "", path))
        rows.sort()
        if len(rows) < 3:
            raise QgsProcessingException("At least 3 photos with a file path are needed.")
        feedback.pushInfo(f"Running structure from motion on {len(rows)} photos; this can take a while "
                          f"(roughly {len(rows) * 4 // 60 + 1}-{len(rows) * SECONDS_PER_PHOTO // 60 + 1} minutes).")
        req = {"sfm": {"photos": [{"path": p} for _, p in rows], "colmap": colmap}}
        try:
            ans = client.run_helper(command, req, on_progress=feedback.pushInfo,
                                    timeout=max(client.TIMEOUT_S, SECONDS_PER_PHOTO * len(rows) + 600),
                                    cancelled=feedback.isCanceled)
        except RuntimeError as e:
            raise QgsProcessingException(str(e))
        if ans.get("error"):
            raise QgsProcessingException(f"Structure from motion failed: {ans['error']}")
        feedback.pushInfo(f"{ans.get('registered')} of {ans.get('photos')} photos joined the main reconstruction.")
        joined = ans.get("registered", 0) + sum(m.get("registered", 0) for m in ans.get("more_models") or [])
        if joined < 0.5 * ans.get("photos", 1):
            feedback.pushWarning("Fewer than half the photos joined any model: they may not overlap enough (each photo should "
                                 "share about half its view with the next).")
        try:
            out = [sfm.parse_colmap(ans["cameras_txt"], ans["images_txt"])]
            out += [sfm.parse_colmap(m["cameras_txt"], m["images_txt"]) for m in ans.get("more_models") or []]
        except (KeyError, ValueError) as e:
            raise QgsProcessingException(f"Could not read the reconstruction: {e}")
        if len(out) > 1:
            feedback.pushInfo(f"The photos formed {len(out)} separate models of 8 or "
                              f"more photos ({sum(len(r.cameras) for r in out)} photos in all); each is placed on its own.")
        return out
