from __future__ import annotations

import logging
import logging.handlers

from app.paths import app_path


def setup_logging() -> None:
    log_dir = app_path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "msci_cad_index.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)-7s] %(message)s (%(filename)s:%(lineno)d)",
        handlers=[
            logging.handlers.RotatingFileHandler(
                log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
            ),
            logging.StreamHandler(),
        ],
    )
    logging.info("--- MSCI V2 session started ---")
