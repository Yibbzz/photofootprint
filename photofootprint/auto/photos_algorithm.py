"""Processing algorithm: correct headings from earlier photos of the same place (no mesh), in one helper run."""
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields,
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource, QgsProcessingParameterString, QgsSettings,
)

from .. import compat
from ..camera.attrs import camera_from_attributes
from ..camera.correct import HEADING_SD
from ..camera.model import PinholeCamera
from ..paths import resolve_photo_path
from . import client
from .algorithm import COMMAND_KEY, _num, _round

TRUSTED = ("corrected_1", "corrected_2", "skyline", "sfm", "auto_mesh")   # never auto_photos: no chains of guesses
FIELDS = [("auto_verdict", compat.STRING), ("auto_reason", compat.STRING), ("auto_inliers", compat.INT),
          ("auto_share", compat.DOUBLE), ("auto_heading_change", compat.DOUBLE), ("auto_reference_m", compat.DOUBLE)]


class AutoCorrectPhotosAlgorithm(QgsProcessingAlgorithm):
    PHOTOS, COMMAND, APPLY, UNSURE, OUTPUT = "PHOTOS", "COMMAND", "APPLY", "UNSURE", "OUTPUT"

    def name(self):
        return "autocorrectphotos"

    def displayName(self):
        return "Correct headings from earlier photos"

    def shortHelpString(self):
        return ("Corrects the heading, pitch and roll of photos by matching each to earlier photos of the same place "
                "whose heading is already trusted: corrected by clicked points, a skyline check, structure from "
                "motion or a mesh (heading_source corrected_1, corrected_2, skyline, sfm or auto_mesh). No mesh is "
                "needed. Position is not changed.\n\n"
                "Each photo is compared with up to three trusted photos within 30 m that face within 60 degrees of "
                "its heading. 'confident' needs the two strongest to give the same heading (within 2 degrees), or else one "
                "within 10 m with 80 % of matches agreeing. Across seasons (autumn references, spring photos) "
                "this kept half of the photos, at 1 degree median, with none wrong in 97. The "
                "rest are 'unsure' or 'failed' and stay unchanged unless you tick 'Also apply unsure'.\n\n"
                "Corrected photos get heading_source 'auto_photos'; they are not used as references in later runs. "
                "Uses the same helper program as the mesh auto-correct (docs/AUTO-CORRECT.md).")

    def createInstance(self):
        return AutoCorrectPhotosAlgorithm()

    def initAlgorithm(self, config=None):
        s = QgsSettings()
        self.addParameter(QgsProcessingParameterFeatureSource(self.PHOTOS, "Photo layer", [compat.SOURCE_POINT]))
        self.addParameter(QgsProcessingParameterString(self.COMMAND, "Helper command",
                                                       defaultValue=str(s.value(COMMAND_KEY, "") or "")))
        self.addParameter(QgsProcessingParameterBoolean(self.APPLY, "Apply confident corrections", defaultValue=True))
        self.addParameter(QgsProcessingParameterBoolean(self.UNSURE, "Also apply unsure corrections",
                                                        defaultValue=False))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Photos with corrected headings",
                                                            type=compat.SOURCE_POINT))

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.PHOTOS, context)
        layer = self.parameterAsVectorLayer(parameters, self.PHOTOS, context)
        command = self.parameterAsString(parameters, self.COMMAND, context).strip()
        apply = self.parameterAsBool(parameters, self.APPLY, context)
        apply_unsure = apply and self.parameterAsBool(parameters, self.UNSURE, context)
        if source is None:
            raise QgsProcessingException("A photo layer is required.")
        if not command:
            raise QgsProcessingException("Give the helper command (see docs/AUTO-CORRECT.md).")
        layer_source = layer.source() if layer is not None else ""
        to_local = self._local_transform(source, context)

        rows, refs, photos = [], [], []
        for feat in source.getFeatures():
            attrs = {f.name(): feat[f.name()] for f in source.fields()}
            note, req, trusted = self._request(feat, attrs, to_local, layer_source)
            rows.append((feat, attrs, note if not trusted else "reference (trusted heading)"))
            if req is None:
                continue
            (refs if trusted else photos).append(req)
        if not refs:
            raise QgsProcessingException("No photo in the layer has a trusted heading (heading_source corrected_1, "
                                         "corrected_2, skyline, sfm or auto_mesh). Correct a few first, by clicking "
                                         "points or with the mesh auto-correct.")
        results = {}
        if photos:
            feedback.pushInfo(f"Sending {len(photos)} photos and {len(refs)} trusted photos to the helper.")
            n = len(photos)

            def progress(line):
                feedback.pushInfo(line)
                if line.startswith("photo ") and "/" in line:
                    try:
                        feedback.setProgress(100.0 * (int(line.split()[1].split("/")[0]) - 1) / n)
                    except ValueError:
                        pass

            try:
                ans = client.run_helper(command, client.request_photos(refs, photos), on_progress=progress,
                                        timeout=max(client.TIMEOUT_S, 120 * n), cancelled=feedback.isCanceled)
            except RuntimeError as e:
                raise QgsProcessingException(str(e))
            results = {r.get("id"): r for r in ans.get("results", [])}

        fields = QgsFields(source.fields())
        for n_, t in FIELDS:
            if fields.indexOf(n_) < 0:
                fields.append(QgsField(n_, t))
        names = [f.name() for f in fields]
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, source.wkbType(),
                                          source.sourceCrs())
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        stats = {"confident": 0, "unsure": 0, "failed": 0, "skipped": 0, "applied": 0}
        for feat, attrs, note in rows:
            out = dict(attrs)
            r = results.get(feat.id())
            if r is None:
                out.update(auto_verdict="skipped", auto_reason=note or "not sent")
                stats["skipped"] += 1
            else:
                v = r.get("verdict", "failed")
                stats[v if v in stats else "failed"] += 1
                out.update(auto_verdict=v, auto_reason=r.get("reason"), auto_inliers=r.get("n_inliers"),
                           auto_share=r.get("inlier_share"), auto_heading_change=_round(r.get("heading_change")),
                           auto_reference_m=_round(r.get("reference_m"), 1))
                c = client.to_correction(r, client.METHOD_PHOTOS)
                if c is not None and apply and (v == "confident" or apply_unsure):
                    if "heading_exif" in names and attrs.get("heading_exif") in (None, "", "NULL") \
                            and _num(attrs.get("heading")) is not None:
                        out["heading_exif"] = attrs.get("heading")
                    out["heading"] = round(c.heading % 360, 2)          # true bearings in and out: no grid here
                    out["pitch"] = round(c.pitch, 2)
                    out["roll"] = round(c.roll, 2)
                    out["heading_source"] = client.METHOD_PHOTOS
                    for k, val in (("pitch_source", client.METHOD_PHOTOS), ("heading_sd", HEADING_SD[client.METHOD_PHOTOS])):
                        if k in names:
                            out[k] = val
                    stats["applied"] += 1
            f = QgsFeature(fields)
            f.setGeometry(feat.geometry())
            f.setAttributes([out.get(n_) for n_ in names])
            sink.addFeature(f, QgsFeatureSink.FastInsert)
        feedback.pushInfo(f"From earlier photos: {stats['confident']} confident, {stats['unsure']} unsure, "
                          f"{stats['failed']} failed, {stats['skipped']} skipped or references; {stats['applied']} "
                          f"applied, of {source.featureCount()}.")
        return {self.OUTPUT: dest, **{k.upper(): v for k, v in stats.items()}}

    @staticmethod
    def _local_transform(source, context):
        """Layer CRS -> a local transverse Mercator in metres centred on the photos (distances only)."""
        e = source.sourceExtent()
        to_geo = QgsCoordinateTransform(source.sourceCrs(), QgsCoordinateReferenceSystem("EPSG:4326"),
                                        context.transformContext())
        c = to_geo.transform(e.center())
        local = QgsCoordinateReferenceSystem.fromProj(
            f"+proj=tmerc +lat_0={c.y():.6f} +lon_0={c.x():.6f} +k=1 +x_0=0 +y_0=0 +ellps=WGS84 +units=m +no_defs")
        return QgsCoordinateTransform(source.sourceCrs(), local, context.transformContext())

    @staticmethod
    def _request(feat, attrs, to_local, layer_source):
        """(note, request or None, trusted). Never raises."""
        try:
            setup = camera_from_attributes(attrs)
            if not isinstance(setup.camera, PinholeCamera):
                return "360 photo: not corrected", None, False
            if feat.geometry().isEmpty():
                return "no location", None, False
            trusted = str(attrs.get("heading_source")) in TRUSTED
            if trusted and setup.heading is None:
                return "trusted source but no heading", None, False
            pt = to_local.transform(feat.geometry().asPoint())
            path = resolve_photo_path(str(attrs.get("path") or ""), layer_source)
            req = client.photo_request(feat.id(), path, setup.camera, (pt.x(), pt.y(), 0.0), setup.heading,
                                       setup.pitch, setup.roll, 0.0, None)
            return "", req, trusted
        except Exception as e:
            return f"error: {e}", None, False
