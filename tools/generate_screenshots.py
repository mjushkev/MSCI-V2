from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VENDOR_DIR = PROJECT_ROOT / "vendor"
if VENDOR_DIR.is_dir():
    sys.path.insert(0, str(VENDOR_DIR))
sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication

import app.config.settings as settings_module
from app.config.settings import AppConfig
from app.database.connection import DatabaseManager
from app.frontend.main_window import MainWindow, PartDetailsDialog


def capture(widget, output_path: Path) -> None:
    QApplication.processEvents()
    image = widget.grab()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(output_path), "PNG"):
        raise RuntimeError(f"Could not save screenshot: {output_path}")


def main() -> int:
    output_dir = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else PROJECT_ROOT / "docs" / "screenshots"
    application = QApplication.instance() or QApplication([])

    with tempfile.TemporaryDirectory() as temp_dir_name:
        temp_dir = Path(temp_dir_name)
        settings_module.CONFIG_PATH = temp_dir / "config.json"
        workbook_dir = temp_dir / "workbooks"
        packaging_dir = temp_dir / "packaging" / "12345"
        setup_dir = temp_dir / "setup" / "12345"
        cad_dir = temp_dir / "cad" / "Current"
        for directory in (workbook_dir, packaging_dir, setup_dir, cad_dir):
            directory.mkdir(parents=True)

        workbook = workbook_dir / "12345-6.xlsx"
        standard_pack = packaging_dir / "standard pack.pdf"
        setup_sheet = setup_dir / "12345 setup.xlsm"
        for file_path in (workbook, standard_pack, setup_sheet):
            file_path.touch()

        config = AppConfig(
            database_relative_path=str(temp_dir / "demo.db"),
            scan_paths=["X:/Engineering/CAD"],
            packaging_instructions_path="X:/Engineering/Packaging Instructions",
            ipn_setup_folder_roots=["X:/Engineering/IPN Setup"],
            workbook_path="X:/Engineering/Workbooks",
            window_width=1450,
            window_height=900,
        )
        database = DatabaseManager(config.database_path)
        sample_parts = [
            {
                "customer": "Northstar Automotive",
                "project": "Orion Platform",
                "part_number": "12345-6 - NS-44021",
                "ipn": "12345-6",
                "customer_pn": "NS-44021",
                "folder_path": str(cad_dir),
                "workbook_path": str(workbook),
                "packaging_instruction": json.dumps(
                    {"12345": {"folder": str(packaging_dir), "standard": str(standard_pack)}}
                ),
                "pfmea_path": str(cad_dir / "PFMEA.xlsx"),
                "flow_path": str(cad_dir / "Process Flow.xlsx"),
                "ipn_setup_sheet_path": str(setup_sheet),
                "ipn_setup_folder_path": str(setup_dir),
            },
            {
                "customer": "Northstar Automotive",
                "project": "Orion Platform",
                "part_number": "22340 - NS-44200",
                "ipn": "22340",
                "customer_pn": "NS-44200",
                "folder_path": str(cad_dir),
            },
            {
                "customer": "Apex Mobility",
                "project": "Atlas EV",
                "part_number": "78120-2 - AM-7718",
                "ipn": "78120-2",
                "customer_pn": "AM-7718",
                "folder_path": str(cad_dir),
            },
        ]
        for part in sample_parts:
            database.add_part(part, "Documentation")

        window = MainWindow(config, database)
        window.resize(1450, 900)
        window.show()
        window.refresh_parts(autofit=True)
        capture(window, output_dir / "parts-page.png")

        window.scan_panel.setVisible(True)
        window.update_database_button.setEnabled(False)
        window.parts_export_button.setEnabled(False)
        window.on_scan_progress(
            {
                "phase": "Scanning related documents",
                "phase_index": 2,
                "phase_count": 2,
                "current": 2,
                "total": 3,
                "overall": 82,
                "item": "12345-6 - NS-44021",
                "status": "Matching workbooks and fallback documents",
            }
        )
        capture(window, output_dir / "database-update-progress.png")

        window.scan_panel.setVisible(False)
        window.update_database_button.setEnabled(True)
        window.parts_export_button.setEnabled(True)
        window.set_footer_message("Configuration ready")
        window.tabs.setCurrentIndex(1)
        capture(window, output_dir / "settings-workbook-path.png")

        part = database.search_parts(search_term="12345-6", limit=1)[0]
        dialog = PartDetailsDialog(window, part, config)
        dialog.resize(980, 720)
        dialog.show()
        capture(dialog, output_dir / "part-details-workbook.png")
        dialog.close()
        window.close()

    del application
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
