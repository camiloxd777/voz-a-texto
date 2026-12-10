"""Shared Qt entry point for original + CUDA + AMD builds."""

from __future__ import annotations

import sys
import traceback

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.audio import cleanup_residual_temp_files
from core.logging_setup import get_logger, setup_logging
from core.version import APP_VERSION
from gui import icon_path
from gui.simple_window import SimpleWindow


def main() -> int:
    setup_logging()
    cleanup_residual_temp_files()
    log = get_logger("gui")
    log.info("App iniciando (versión %s)", APP_VERSION)

    def excepthook(exc_type, exc_value, exc_tb):
        log.error(
            "Excepción no capturada:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )

    sys.excepthook = excepthook

    app = QApplication(sys.argv)
    app.setApplicationName("Subtítulos automáticos")

    icon = icon_path()
    if icon:
        app.setWindowIcon(QIcon(icon))

    window = SimpleWindow()
    if icon:
        window.setWindowIcon(QIcon(icon))
    window.show()

    return app.exec()
