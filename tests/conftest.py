"""Shared fixtures. QGIS is started once per test session."""

import os
import sys

import pytest


@pytest.fixture(scope="session")
def qgis_app():
    pytest.importorskip("qgis.core")
    from qgis.core import QgsApplication
    for p in ("/usr/share/qgis/python/plugins", "/usr/lib/qgis/python/plugins"):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.append(p)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QgsApplication([], True)
    app.initQgis()
    from processing.core.Processing import Processing
    Processing.initialize()
    from photofootprint.provider import PhotoFootprintProvider
    provider = PhotoFootprintProvider()
    QgsApplication.processingRegistry().addProvider(provider)
    yield app
    QgsApplication.processingRegistry().removeProvider(provider)
    # Destroy leftover widgets (map canvases, docks) while QGIS is still alive;
    # otherwise Python's shutdown can segfault after all tests have passed.
    import gc
    from qgis.PyQt.QtWidgets import QApplication
    for w in QApplication.topLevelWidgets():
        w.deleteLater()
    QApplication.processEvents()
    gc.collect()
    app.exitQgis()
    _STATE["qgis_started"] = True


_STATE = {"qgis_started": False, "status": 0}


def pytest_sessionfinish(session, exitstatus):
    _STATE["status"] = int(exitstatus)


def pytest_unconfigure(config):
    # QGIS 3.34 can still segfault in Python's own shutdown (Qt objects freed in the wrong order) after
    # every test has passed and QGIS has exited. Once the run is over, leave without that teardown,
    # keeping pytest's real exit status.
    if _STATE["qgis_started"]:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(_STATE["status"])
