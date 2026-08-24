from __future__ import annotations

import sqlite3
import tempfile
import unittest
import datetime as dt
from pathlib import Path

from app.database.connection import DatabaseManager


class DatabaseMigrationTests(unittest.TestCase):
    def test_workbook_column_is_added_without_changing_existing_document_data(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "legacy.db"
            connection = sqlite3.connect(db_path)
            connection.executescript(
                """
                CREATE TABLE parts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    customer TEXT NOT NULL,
                    project TEXT NOT NULL,
                    part_number TEXT NOT NULL,
                    ipn TEXT,
                    customer_pn TEXT,
                    folder_path TEXT NOT NULL,
                    description TEXT,
                    packaging_instruction TEXT,
                    pfmea_path TEXT,
                    flow_path TEXT,
                    ipn_setup_sheet_path TEXT,
                    ipn_setup_folder_path TEXT,
                    is_manual INTEGER DEFAULT 0,
                    created_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    modified_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    created_by TEXT,
                    modified_by TEXT,
                    UNIQUE(customer, project, part_number)
                );
                """
            )
            connection.execute(
                """
                INSERT INTO parts (
                    customer, project, part_number, ipn, folder_path,
                    packaging_instruction, pfmea_path, flow_path,
                    ipn_setup_sheet_path, ipn_setup_folder_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Customer",
                    "Project",
                    "Part",
                    "12345-6",
                    "C:/CAD",
                    '{"12345": {"folder": "C:/PI"}}',
                    "C:/Docs/pfmea.xlsx",
                    "C:/Docs/flow.xlsx",
                    "C:/Setup/setup.xlsx",
                    "C:/Setup",
                ),
            )
            connection.commit()
            connection.close()

            database = DatabaseManager(db_path)
            try:
                part = database.search_parts(limit=-1)[0]
                self.assertIn("workbook_path", part)
                self.assertIsNone(part["workbook_path"])
                self.assertEqual(part["pfmea_path"], "C:/Docs/pfmea.xlsx")
                self.assertEqual(part["flow_path"], "C:/Docs/flow.xlsx")
                self.assertEqual(part["ipn_setup_sheet_path"], "C:/Setup/setup.xlsx")
                self.assertEqual(database.conn.execute("PRAGMA user_version").fetchone()[0], 2)
            finally:
                database.close()

    def test_database_update_timestamp_can_be_recorded_and_cleared(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = DatabaseManager(Path(temp_dir) / "test.db")
            completed_at = dt.datetime(2026, 8, 10, 9, 30).astimezone()
            try:
                self.assertIsNone(database.get_last_database_update())
                database.record_database_update(completed_at)
                self.assertEqual(database.get_last_database_update(), completed_at)
                database.reset_index()
                self.assertIsNone(database.get_last_database_update())
            finally:
                database.close()

    def test_scan_history_is_used_for_seed_database_update_date(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = DatabaseManager(Path(temp_dir) / "test.db")
            try:
                database.conn.execute(
                    "INSERT INTO scan_history (scan_path, timestamp) VALUES (?, ?)",
                    ("M:/CAD", "2026-08-24 13:45:50"),
                )
                database.conn.commit()
                self.assertEqual(
                    database.get_last_database_update(),
                    dt.datetime(2026, 8, 24, 13, 45, 50),
                )
            finally:
                database.close()


if __name__ == "__main__":
    unittest.main()
