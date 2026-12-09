"""Shared pytest fixtures for room_editor tests."""

from __future__ import annotations

import gc
import os
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["-platform", "offscreen"])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(scope="session", autouse=True)
def _cleanup_qt_widgets_before_exit() -> Iterator[None]:
    """Ensure all Qt widgets and reference cycles are freed before QApplication teardown."""
    yield
    app = QApplication.instance()
    if app is not None:
        app.closeAllWindows()
        app.processEvents()
        for w in list(app.topLevelWidgets()):
            w.deleteLater()
        app.processEvents()
        gc.collect()
        app.processEvents()
