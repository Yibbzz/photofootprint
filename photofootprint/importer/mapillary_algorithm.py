"""Processing algorithm: import Mapillary photos for an area into a photo layer."""

import json
import math
import os

from qgis.core import (
    QgsApplication, QgsAuthMethodConfig, QgsBlockingNetworkRequest, QgsCoordinateReferenceSystem,
    QgsCoordinateTransform, QgsFeature, QgsGeometry, QgsPointXY, QgsProcessingAlgorithm,
    QgsProcessingException, QgsProcessingParameterAuthConfig, QgsProcessingParameterCrs,
    QgsProcessingParameterExtent, QgsProcessingParameterFeatureSink, QgsProcessingParameterFile,
    QgsProcessingParameterNumber, QgsProcessingOutputNumber, QgsProcessingUtils,
)
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

from .. import compat
from ..compat import FAST_INSERT
from ..camera.correct import HEADING_SD
from . import mapillary
from .algorithm import PHOTO_FIELDS, photo_fields, stored_path, utm_crs

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
SFM_POSITION_SD = 3.0       # metres, 1 sd: assumed for Mapillary's reconstructed positions
GPS_POSITION_SD = 5.0       # uploader's GPS, no accuracy given


class MapillaryError(Exception):
    pass


def _token(authcfg: str) -> str:
    """The Mapillary access token from a QGIS authentication configuration (stored encrypted by QGIS).
    Basic authentication: the token in the password box. API header: the token as any header's value."""
    if not authcfg:
        raise MapillaryError("choose the authentication configuration that holds your Mapillary token")
    cfg = QgsAuthMethodConfig()
    if not QgsApplication.authManager().loadAuthenticationConfig(authcfg, cfg, True):
        raise MapillaryError("could not open the authentication configuration (is the master password set?)")
    values = cfg.configMap()
    token = values.get("password") or next((v for v in values.values() if str(v).startswith("MLY|")), "")
    if not token:
        raise MapillaryError("the authentication configuration has no token: put it in the password box")
    return token.split(" ", 1)[1] if token.lower().startswith("oauth ") else token


def _get(url: str, headers=None) -> bytes:
    """GET through QGIS's network settings (proxy, SSL)."""
    req = QNetworkRequest(QUrl(url))
    for k, v in (headers or {}).items():
        req.setRawHeader(k.encode(), v.encode())
    blocking = QgsBlockingNetworkRequest()
    err = blocking.get(req, forceRefresh=True)
    reply = blocking.reply()
    if err != compat.enum(QgsBlockingNetworkRequest, "ErrorCode", "NoError"):
        status = reply.attribute(compat.enum(QNetworkRequest, "Attribute", "HttpStatusCodeAttribute")) if reply else None
        if status in (401, 403):
            raise MapillaryError("Mapillary refused the token (check it at mapillary.com/dashboard/developers)")
        raise MapillaryError(blocking.errorMessage() or f"network error {err}")
    return bytes(reply.content())


def _get_json(url: str, token: str) -> dict:
    return json.loads(_get(url, {"Authorization": f"OAuth {token}"}).decode("utf-8"))


def _get_bytes(url: str) -> bytes:
    return _get(url)


class ImportMapillaryAlgorithm(QgsProcessingAlgorithm):
    EXTENT, AUTH, FOLDER, MAX_IMAGES, CRS, EYE_HEIGHT, OUTPUT = (
        "EXTENT", "AUTH", "FOLDER", "MAX_IMAGES", "CRS", "EYE_HEIGHT", "OUTPUT")

    def name(self):
        return "importmapillary"

    def displayName(self):
        return "Import Mapillary photos"

    def shortHelpString(self):
        return ("Downloads the Mapillary street photos in an area (2048 pixels wide) and makes a photo layer "
                "from them, ready for footprints and the photo panel.\n\n"
                "Mapillary reconstructs its photos in 3D, so most come with a corrected position and "
                "direction, far better than a phone compass (heading_source 'sfm'). Photos it could not "
                "reconstruct keep the uploader's compass and GPS (heading_source 'exif').\n\n"
                "Token: a free Mapillary client token (mapillary.com/dashboard/developers). Store it in "
                "QGIS's password store: Settings > Options > Authentication > Add, method 'Basic', with "
                "the token in the password box and any user name, then choose that configuration here. "
                "The token is never written to the layer or the log.\n\n"
                "Licence: Mapillary images are CC BY-SA 4.0. If you publish them or work derived from "
                "them, credit Mapillary and its contributors and share alike. Each photo's notes say so.\n\n"
                "Large areas hold many photos: the download stops at the maximum you set, and photos "
                "already in the folder are not downloaded again.")

    def createInstance(self):
        return ImportMapillaryAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterExtent(self.EXTENT, "Area"))
        self.addParameter(QgsProcessingParameterAuthConfig(self.AUTH, "Mapillary token (authentication configuration)"))
        self.addParameter(QgsProcessingParameterFile(self.FOLDER, "Folder to save the photos in",
                                                     behavior=compat.FOLDER))
        self.addParameter(QgsProcessingParameterNumber(self.MAX_IMAGES, "Most photos to download",
                                                       type=compat.NUMBER_INTEGER, defaultValue=500, minValue=1))
        self.addParameter(QgsProcessingParameterCrs(self.CRS, "Projected CRS for the layer (metres)", optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.EYE_HEIGHT, "Camera height above ground (m)",
                                                       type=compat.NUMBER_DOUBLE, defaultValue=2.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Mapillary photos", type=compat.SOURCE_POINT))
        self.addOutput(QgsProcessingOutputNumber("IMPORTED", "Photos imported"))
        self.addOutput(QgsProcessingOutputNumber("SKIPPED", "Photos skipped"))

    def processAlgorithm(self, parameters, context, feedback):
        folder = self.parameterAsFile(parameters, self.FOLDER, context)
        if not folder:
            raise QgsProcessingException("Choose a folder for the photos.")
        os.makedirs(folder, exist_ok=True)
        extent = self.parameterAsExtent(parameters, self.EXTENT, context, WGS84)
        if extent.isEmpty():
            raise QgsProcessingException("Choose an area.")
        bbox = (extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum())
        if (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) > 0.01:
            raise QgsProcessingException("The area is too large (more than about 10 km a side): choose a smaller one.")
        max_images = self.parameterAsInt(parameters, self.MAX_IMAGES, context)
        eye = self.parameterAsDouble(parameters, self.EYE_HEIGHT, context)
        try:
            token = _token(self.parameterAsString(parameters, self.AUTH, context))
            feedback.pushInfo("Asking Mapillary for the photos in the area…")
            images = mapillary.fetch(bbox, lambda url: _get_json(url, token), max_images,
                                     feedback.isCanceled, lambda p: feedback.setProgress(20.0 * p))
        except MapillaryError as e:
            raise QgsProcessingException(f"Mapillary: {e}")
        records, skipped = [], 0
        for d in images:
            r = mapillary.to_record(d)
            if r is None:
                skipped += 1
            else:
                records.append(r)
        if not records:
            raise QgsProcessingException("Mapillary has no photos with a position in that area.")
        feedback.pushInfo(f"{len(records)} photos found; downloading the ones not already in the folder.")

        crs = self.parameterAsCrs(parameters, self.CRS, context)
        if not crs.isValid():
            project_crs = context.project().crs() if context.project() else None
            if project_crs and project_crs.isValid() and not project_crs.isGeographic():
                crs = project_crs
            else:
                crs = utm_crs(sum(r["lon"] for r in records) / len(records),
                              sum(r["lat"] for r in records) / len(records))
        if crs.isGeographic():
            raise QgsProcessingException("Choose a projected CRS in metres, not latitude/longitude.")
        transform = QgsCoordinateTransform(WGS84, crs, context.transformContext())
        sink, dest_id = self.parameterAsSink(parameters, self.OUTPUT, context, photo_fields(), compat.WKB_POINT, crs)
        if sink is None:
            raise QgsProcessingException("Could not create the output layer.")
        output = self.parameterAsOutputLayer(parameters, self.OUTPUT, context) or ""

        imported = 0
        for i, r in enumerate(records):
            if feedback.isCanceled():
                break
            feedback.setProgress(20.0 + 80.0 * i / len(records))
            try:
                mapillary.save_thumb(r, folder, _get_bytes)
            except (MapillaryError, ValueError, OSError) as e:
                feedback.pushWarning(f"Skipped Mapillary image {r['mapillary_id']}: {e}")
                skipped += 1
                continue
            pt = transform.transform(QgsPointXY(r["lon"], r["lat"]))
            sfm_pos = r["position_source"] == "sfm"
            focal_px = None
            if r["hfov"] and r["type"] != "360":
                focal_px = (r["width"] / 2.0) / math.tan(math.radians(r["hfov"] / 2.0))
            values = {
                "photo_id": f"mly_{r['mapillary_id']}", "path": stored_path(r["path"], output), "type": r["type"],
                "datetime": r["datetime"], "x": pt.x(), "y": pt.y(), "z": r["alt"], "height_agl": eye,
                "heading": r["heading"], "heading_ref": "T" if r["heading"] is not None else None,
                "heading_source": r["heading_source"],
                "heading_sd": HEADING_SD.get(r["heading_source"]) if r["heading"] is not None else None,
                "heading_exif": None, "pitch": r["pitch"], "pitch_source": r["pitch_source"], "roll": r["roll"],
                "hfov": r["hfov"], "vfov": r["vfov"], "focal_px": focal_px, "focal_mm": None, "focal_35mm": None,
                "sensor_w_mm": None, "fov_source": r["fov_source"], "width": r["width"], "height": r["height"],
                "gps_error_m": None, "gps_dop": None,
                "position_sd": SFM_POSITION_SD if sfm_pos else GPS_POSITION_SD,
                "position_source": "sfm" if sfm_pos else "default",
                "make": r["make"], "model": r["model"], "status": r["status"], "notes": "; ".join(r["notes"]),
            }
            f = QgsFeature()
            f.setGeometry(QgsGeometry.fromPointXY(pt))
            f.setAttributes([values[name] for name, _ in PHOTO_FIELDS])
            sink.addFeature(f, FAST_INSERT)
            imported += 1
        feedback.pushInfo(f"Imported {imported} Mapillary photos, skipped {skipped}. Images: CC BY-SA 4.0, "
                          "© Mapillary and its contributors.")
        self._results = {self.OUTPUT: dest_id, "IMPORTED": imported, "SKIPPED": skipped}
        return self._results

    def postProcessAlgorithm(self, context, feedback):
        from ..styles import style_photo_layer
        layer = QgsProcessingUtils.mapLayerFromString(self._results[self.OUTPUT], context)
        if layer is not None:
            style_photo_layer(layer)
        return self._results
