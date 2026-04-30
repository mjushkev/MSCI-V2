from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from app.config.settings import AppConfig
from app.database.connection import DatabaseManager
from app.frontend.main_window import MainWindow
from app.logging_setup import setup_logging


def main() -> int:
    setup_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("MSCI V2")
    app.setOrganizationName("MSCI")

    try:
        config = AppConfig.load()
        database = DatabaseManager(config.database_path)
        window = MainWindow(config, database)
        window.show_windowed_centered()
        return app.exec()
    except Exception as exc:
        logging.critical("Application failed to start", exc_info=True)
        QMessageBox.critical(None, "Startup Error", f"MSCI V2 could not start:\n\n{exc}")
        return 1

