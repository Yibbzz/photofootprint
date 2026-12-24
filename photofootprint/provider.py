from qgis.core import QgsProcessingProvider

from .auto.algorithm import AutoCorrectAlgorithm
from .auto.facade_algorithm import CalibrateDepthScaleAlgorithm, FitToBuildingsAlgorithm
from .auto.photos_algorithm import AutoCorrectPhotosAlgorithm
from .auto.sfm_set_algorithm import CorrectPhotoSetAlgorithm
from .camera.skyline_algorithm import SkylineCheckAlgorithm
from .footprint.algorithm import GenerateFootprintsAlgorithm
from .footprint.overlap import FootprintOverlapAlgorithm
from .footprint.probable_algorithm import ProbableFootprintsAlgorithm
from .importer.algorithm import ImportPhotosAlgorithm
from .importer.mapillary_algorithm import ImportMapillaryAlgorithm
from .importer.sfm_algorithm import ApplySfmPosesAlgorithm
from .lookup.algorithm import FindPhotosAlgorithm
from .terrain.lod1_algorithm import BuildingHeightsAlgorithm


class PhotoFootprintProvider(QgsProcessingProvider):
    def id(self):
        return "photofootprint"

    def name(self):
        return "PhotoFootprint"

    def longName(self):
        return "PhotoFootprint: site photo footprints"

    def loadAlgorithms(self):
        self.addAlgorithm(ImportPhotosAlgorithm())
        self.addAlgorithm(GenerateFootprintsAlgorithm())
        self.addAlgorithm(ProbableFootprintsAlgorithm())
        self.addAlgorithm(FindPhotosAlgorithm())
        self.addAlgorithm(FootprintOverlapAlgorithm())
        self.addAlgorithm(SkylineCheckAlgorithm())
        self.addAlgorithm(ImportMapillaryAlgorithm())
        self.addAlgorithm(ApplySfmPosesAlgorithm())
        self.addAlgorithm(AutoCorrectAlgorithm())
        self.addAlgorithm(AutoCorrectPhotosAlgorithm())
        self.addAlgorithm(CorrectPhotoSetAlgorithm())
        self.addAlgorithm(FitToBuildingsAlgorithm())
        self.addAlgorithm(CalibrateDepthScaleAlgorithm())
        self.addAlgorithm(BuildingHeightsAlgorithm())
