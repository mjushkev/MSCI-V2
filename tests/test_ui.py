from __future__ import annotations

import os
import tempfile
import unittest
import datetime as dt
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from app.config.settings import AppConfig
from app.database.connection import DatabaseManager
from app.frontend.main_window import MainWindow, PartDetailsDialog


class WorkbookDetailsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_path_patch = patch(
            "app.config.settings.CONFIG_PATH",
            Path(self.temp_dir.name) / "config.json",
        )
        self.config_path_patch.start()
        self.database = DatabaseManager(Path(self.temp_dir.name) / "test.db")
        self.config = AppConfig(database_relative_path=str(Path(self.temp_dir.name) / "test.db"))
        self.window = MainWindow(self.config, self.database)

    def tearDown(self) -> None:
        self.window.close()
        self.config_path_patch.stop()
        self.temp_dir.cleanup()

    def part(self, workbook_path: str | None) -> dict[str, object]:
        return {
            "id": 1,
            "customer": "Customer",
            "project": "Project",
            "part_number": "Part",
            "ipn": "12345-6",
            "customer_pn": "CPN",
            "folder_path": self.temp_dir.name,
            "workbook_path": workbook_path,
            "pfmea_path": "C:/fallback/pfmea.xlsx",
            "flow_path": "C:/fallback/flow.xlsx",
        }

    def test_valid_workbook_hides_process_fallback(self) -> None:
        workbook = Path(self.temp_dir.name) / "12345-6.xlsx"
        workbook.touch()
        dialog = PartDetailsDialog(self.window, self.part(str(workbook)), self.config)
        try:
            self.assertFalse(dialog.workbook_box.isHidden())
            self.assertTrue(dialog.process_box.isHidden())
        finally:
            dialog.close()

    def test_missing_workbook_shows_process_fallback(self) -> None:
        dialog = PartDetailsDialog(self.window, self.part(None), self.config)
        try:
            self.assertTrue(dialog.workbook_box.isHidden())
            self.assertFalse(dialog.process_box.isHidden())
        finally:
            dialog.close()

    def test_inaccessible_stored_workbook_shows_button_and_fallback(self) -> None:
        missing = str(Path(self.temp_dir.name) / "missing.xlsx")
        dialog = PartDetailsDialog(self.window, self.part(missing), self.config)
        try:
            self.assertFalse(dialog.workbook_box.isHidden())
            self.assertFalse(dialog.process_box.isHidden())
        finally:
            dialog.close()

    def test_unavailable_path_can_start_full_database_update(self) -> None:
        self.window.update_database = Mock(return_value=True)
        with patch("app.frontend.main_window.open_local_path", return_value=False), patch.object(
            QMessageBox, "question", return_value=QMessageBox.Yes
        ):
            opened = self.window.open_path_or_offer_update("C:/missing.xlsx")

        self.assertFalse(opened)
        self.window.update_database.assert_called_once_with()

    def test_parts_header_actions_fit_at_minimum_window_width(self) -> None:
        self.window.resize(720, 520)
        self.window.show()
        QApplication.processEvents()

        export_right = self.window.parts_export_button.mapTo(self.window, self.window.parts_export_button.rect().bottomRight()).x()

        self.assertLessEqual(export_right, self.window.width())

    def test_update_reminder_appears_when_last_update_is_fourteen_days_old(self) -> None:
        today = dt.date(2026, 8, 24)
        self.database.record_database_update(dt.datetime(2026, 8, 10, 12, 0))

        self.window.refresh_database_update_status(today=today)

        self.assertEqual(
            self.window.last_database_update_label.text(),
            "Last database update: Aug 10, 2026",
        )
        self.assertFalse(self.window.database_update_reminder_label.isHidden())
        self.assertIn("press Update Database", self.window.database_update_reminder_label.text())

    def test_recent_update_hides_reminder(self) -> None:
        today = dt.date(2026, 8, 24)
        self.database.record_database_update(dt.datetime(2026, 8, 11, 12, 0))

        self.window.refresh_database_update_status(today=today)

        self.assertTrue(self.window.database_update_reminder_label.isHidden())

    def test_finished_scan_hides_progress_panel_and_restores_actions(self) -> None:
        self.window.scan_panel.setVisible(True)
        self.window.update_database_button.setEnabled(False)
        self.window.parts_export_button.setEnabled(False)

        self.window._finish_scan_session()

        self.assertTrue(self.window.scan_panel.isHidden())
        self.assertTrue(self.window.update_database_button.isEnabled())
        self.assertTrue(self.window.parts_export_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
