from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any


PART_COLUMNS = {
    "customer",
    "project",
    "part_number",
    "ipn",
    "customer_pn",
    "folder_path",
    "description",
    "packaging_instruction",
    "workbook_path",
    "pfmea_path",
    "flow_path",
    "ipn_setup_sheet_path",
    "ipn_setup_folder_path",
    "is_manual",
}


class DatabaseManager:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.init_database()

    def init_database(self) -> None:
        with self.lock:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS parts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    customer TEXT NOT NULL,
                    project TEXT NOT NULL,
                    part_number TEXT NOT NULL,
                    ipn TEXT,
                    customer_pn TEXT,
                    folder_path TEXT NOT NULL,
                    description TEXT,
                    packaging_instruction TEXT,
                    workbook_path TEXT,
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
                CREATE TABLE IF NOT EXISTS scan_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_path TEXT NOT NULL,
                    parts_found INTEGER DEFAULT 0,
                    parts_added INTEGER DEFAULT 0,
                    parts_updated INTEGER DEFAULT 0,
                    parts_deleted INTEGER DEFAULT 0,
                    scan_duration REAL,
                    user TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    user TEXT,
                    action TEXT,
                    table_name TEXT,
                    record_id INTEGER,
                    old_values TEXT,
                    new_values TEXT
                );
                CREATE TABLE IF NOT EXISTS app_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_parts_customer ON parts(customer);
                CREATE INDEX IF NOT EXISTS idx_parts_project ON parts(project);
                CREATE INDEX IF NOT EXISTS idx_parts_part_number ON parts(part_number);
                CREATE INDEX IF NOT EXISTS idx_parts_ipn ON parts(ipn);
                CREATE INDEX IF NOT EXISTS idx_parts_customer_pn ON parts(customer_pn);
                CREATE INDEX IF NOT EXISTS idx_audit_log_timestamp ON audit_log(timestamp DESC);
                """
            )
            self.conn.commit()
            for column, column_type in {
                "packaging_instruction": "TEXT",
                "workbook_path": "TEXT",
                "pfmea_path": "TEXT",
                "flow_path": "TEXT",
                "ipn_setup_sheet_path": "TEXT",
                "ipn_setup_folder_path": "TEXT",
                "is_manual": "INTEGER DEFAULT 0",
            }.items():
                self._add_column_if_missing("parts", column, column_type)
            self._add_column_if_missing("scan_history", "parts_deleted", "INTEGER DEFAULT 0")
            current_version = int(self.conn.execute("PRAGMA user_version").fetchone()[0])
            if current_version < 2:
                self.conn.execute("PRAGMA user_version = 2")
                self.conn.commit()

    def get_last_database_update(self) -> dt.datetime | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM app_metadata WHERE key = 'last_database_update'"
            ).fetchone()
            value = row[0] if row else None
            if not value:
                history = self.conn.execute("SELECT MAX(timestamp) FROM scan_history").fetchone()
                value = history[0] if history else None
        if not value:
            return None
        try:
            return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            logging.warning("Ignoring invalid last database update timestamp: %s", value)
            return None

    def record_database_update(self, when: dt.datetime | None = None) -> dt.datetime:
        completed_at = when or dt.datetime.now().astimezone()
        value = completed_at.isoformat(timespec="seconds")
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO app_metadata (key, value) VALUES ('last_database_update', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (value,),
            )
            self.conn.commit()
        return completed_at

    def _add_column_if_missing(self, table: str, column: str, column_type: str) -> None:
        with self.lock:
            existing = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")
                self.conn.commit()

    def get_part_by_id(self, part_id: int) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM parts WHERE id = ?", (part_id,)).fetchone()
            return dict(row) if row else None

    def search_parts(
        self,
        search_term: str = "",
        customer: str = "",
        project: str = "",
        limit: int = -1,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM parts WHERE 1=1"
        params: list[Any] = []

        if search_term:
            search_conditions: list[str] = []
            search_params: list[Any] = []
            like_pattern = f"%{search_term}%"
            search_conditions.append("(part_number LIKE ? OR ipn LIKE ? OR customer_pn LIKE ?)")
            search_params.extend([like_pattern] * 3)
            try:
                search_num = int(search_term)
                for num_offset in [-1, 1]:
                    adj_pattern = f"%{search_num + num_offset}%"
                    search_conditions.append("(part_number LIKE ? OR ipn LIKE ? OR customer_pn LIKE ?)")
                    search_params.extend([adj_pattern] * 3)
            except ValueError:
                pass
            query += " AND (" + " OR ".join(search_conditions) + ")"
            params.extend(search_params)

        if customer and customer != "All":
            query += " AND customer = ?"
            params.append(customer)
        if project and project != "All":
            query += " AND project = ?"
            params.append(project)

        if search_term:
            exact_match_pattern = f"%{search_term}%"
            query += (
                " ORDER BY CASE WHEN (part_number LIKE ? OR ipn LIKE ? OR customer_pn LIKE ?) "
                "THEN 0 ELSE 1 END, customer, project, part_number"
            )
            params.extend([exact_match_pattern] * 3)
        else:
            query += " ORDER BY customer, project, part_number"

        if limit > 0:
            query += " LIMIT ?"
            params.append(limit)

        with self.lock:
            return [dict(row) for row in self.conn.execute(query, params).fetchall()]

    def add_part(self, part_data: dict[str, Any], user: str = "System") -> bool:
        try:
            data = {key: part_data.get(key, "") for key in PART_COLUMNS}
            data["is_manual"] = int(bool(part_data.get("is_manual") or part_data.get("_manual_add")))
            with self.lock:
                cursor = self.conn.execute(
                """
                INSERT INTO parts (
                    customer, project, part_number, ipn, customer_pn, folder_path,
                        description, packaging_instruction, workbook_path, pfmea_path, flow_path,
                        ipn_setup_sheet_path, ipn_setup_folder_path, is_manual, created_by, modified_by
                )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        data["customer"],
                        data["project"],
                        data["part_number"],
                        data["ipn"],
                        data["customer_pn"],
                        data["folder_path"],
                        data["description"],
                        data["packaging_instruction"],
                        data["workbook_path"],
                        data["pfmea_path"],
                        data["flow_path"],
                        data["ipn_setup_sheet_path"],
                        data["ipn_setup_folder_path"],
                        data["is_manual"],
                        user,
                        user,
                    ),
                )
                self.conn.commit()
                record_id = cursor.lastrowid
            self.log_action(user, "INSERT", "parts", record_id, None, json.dumps(part_data))
            return True
        except sqlite3.IntegrityError:
            return False
        except Exception:
            logging.exception("Error adding part")
            return False

    def update_part(self, part_id: int, updates: dict[str, Any], user: str = "System") -> bool:
        old_values = self.get_part_by_id(part_id)
        if not old_values:
            return False

        changed = {
            key: value
            for key, value in updates.items()
            if key in PART_COLUMNS and old_values.get(key) != value
        }
        if not changed:
            return False

        set_clause = ", ".join(f"{key} = ?" for key in changed)
        values = list(changed.values()) + [user, part_id]
        with self.lock:
            self.conn.execute(
                f"UPDATE parts SET {set_clause}, modified_date = CURRENT_TIMESTAMP, modified_by = ? WHERE id = ?",
                values,
            )
            self.conn.commit()
        old_subset = {key: old_values.get(key) for key in changed}
        self.log_action(user, "UPDATE", "parts", part_id, json.dumps(old_subset), json.dumps(changed))
        return True

    def get_part_id_by_details(self, customer: str, project: str, part_number: str) -> int | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT id FROM parts WHERE customer = ? AND project = ? AND part_number = ?",
                (customer, project, part_number),
            ).fetchone()
            return int(row["id"]) if row else None

    def get_unique_values(
        self, column: str, filter_column: str | None = None, filter_value: str | None = None
    ) -> list[str]:
        if column not in {"customer", "project", "part_number", "ipn", "customer_pn"}:
            raise ValueError(f"Unsupported column: {column}")
        query = f"SELECT DISTINCT {column} FROM parts WHERE {column} IS NOT NULL AND {column} != ''"
        params: list[Any] = []
        if filter_column and filter_value and filter_value != "All":
            if filter_column not in {"customer", "project"}:
                raise ValueError(f"Unsupported filter column: {filter_column}")
            query += f" AND {filter_column} = ?"
            params.append(filter_value)
        query += f" ORDER BY {column}"
        with self.lock:
            return [row[0] for row in self.conn.execute(query, params).fetchall()]

    def scan_directory(
        self,
        root_path: str,
        user: str = "System",
        progress_callback=None,
        should_cancel=None,
    ) -> dict[str, Any]:
        start_time = dt.datetime.now()
        parts_found = parts_added = parts_updated = parts_deleted = 0
        inaccessible_dirs = 0
        root_path_obj = Path(root_path)

        if not root_path_obj.is_dir():
            return {"error": f"Path is not a directory or cannot be reached: {root_path}"}

        class DirectoryScanCancelled(Exception):
            pass

        def raise_if_cancelled() -> None:
            if should_cancel and should_cancel():
                raise DirectoryScanCancelled()

        def iter_child_dirs(path: str):
            nonlocal inaccessible_dirs
            raise_if_cancelled()
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        raise_if_cancelled()
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                yield entry
                        except OSError as exc:
                            inaccessible_dirs += 1
                            logging.warning("Could not inspect directory entry %s: %s", entry.path, exc)
            except OSError as exc:
                inaccessible_dirs += 1
                logging.warning("Could not scan directory %s: %s", path, exc)

        def iter_current_folders(customer_root: str):
            stack = [customer_root]
            while stack:
                raise_if_cancelled()
                current_path = stack.pop()
                for entry in iter_child_dirs(current_path):
                    if entry.name.lower() == "current":
                        yield Path(entry.path)
                    else:
                        stack.append(entry.path)

        found_ids: set[int] = set()
        try:
            for customer_entry in iter_child_dirs(str(root_path_obj)):
                raise_if_cancelled()
                customer_path = Path(customer_entry.path)
                customer_name = customer_entry.name
                customer_parts_found = 0

                for current_folder in iter_current_folders(customer_entry.path):
                    raise_if_cancelled()
                    try:
                        parts_found += 1
                        customer_parts_found += 1
                        path_parts = list(current_folder.relative_to(customer_path).parts[:-1])
                        if not path_parts:
                            continue

                        part_number = path_parts[-1]
                        is_no_ipn = "NO IPN" in [part.upper() for part in path_parts]
                        project = " / ".join(
                            part for part in path_parts[:-1] if part.upper() != "NO IPN"
                        ) or "N/A"

                        if is_no_ipn:
                            ipn, customer_pn = "N/A", part_number
                        elif " - " in part_number:
                            ipn, customer_pn = [part.strip() for part in part_number.split(" - ", 1)]
                        else:
                            ipn, customer_pn = "", part_number

                        existing_id = self.get_part_id_by_details(customer_name, project, part_number)
                        part_data = {
                            "ipn": ipn,
                            "customer_pn": customer_pn,
                            "folder_path": str(current_folder),
                        }

                        if existing_id:
                            if self.update_part(existing_id, part_data, user):
                                parts_updated += 1
                            found_ids.add(existing_id)
                        else:
                            full_part_data = {
                                **part_data,
                                "customer": customer_name,
                                "project": project,
                                "part_number": part_number,
                            }
                            if self.add_part(full_part_data, user):
                                parts_added += 1
                                new_id = self.get_part_id_by_details(customer_name, project, part_number)
                                if new_id:
                                    found_ids.add(new_id)

                        if progress_callback:
                            progress_callback(
                                {
                                    "found": parts_found,
                                    "added": parts_added,
                                    "updated": parts_updated,
                                    "item": str(current_folder),
                                }
                            )
                    except DirectoryScanCancelled:
                        raise
                    except Exception:
                        logging.exception("Error processing folder %s", current_folder)

                if not customer_parts_found:
                    logging.warning("No 'current' folders found in %s", customer_name)

            raise_if_cancelled()
            if inaccessible_dirs == 0:
                like_pattern = f"{root_path_obj}%"
                with self.lock:
                    existing_under_root = {
                        row[0]
                        for row in self.conn.execute(
                            "SELECT id FROM parts WHERE folder_path LIKE ? AND IFNULL(is_manual,0) = 0",
                            (like_pattern,),
                        ).fetchall()
                    }
                to_delete = list(existing_under_root - found_ids)
                if to_delete:
                    with self.lock:
                        self.conn.executemany("DELETE FROM parts WHERE id = ?", [(pid,) for pid in to_delete])
                        self.conn.commit()
                    parts_deleted = len(to_delete)
            else:
                logging.warning(
                    "Skipped pruning for %s because %s directories could not be scanned.",
                    root_path,
                    inaccessible_dirs,
                )
        except DirectoryScanCancelled:
            return {
                "cancelled": True,
                "parts_found": parts_found,
                "parts_added": parts_added,
                "parts_updated": parts_updated,
                "parts_deleted": parts_deleted,
                "inaccessible_dirs": inaccessible_dirs,
                "prune_skipped": True,
            }
        except Exception as exc:
            logging.exception("Error during directory scan")
            return {"error": f"Scan failed: {exc}"}

        duration = (dt.datetime.now() - start_time).total_seconds()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO scan_history
                    (scan_path, parts_found, parts_added, parts_updated, parts_deleted, scan_duration, user)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (str(root_path), parts_found, parts_added, parts_updated, parts_deleted, duration, user),
            )
            self.conn.commit()
        return {
            "parts_found": parts_found,
            "parts_added": parts_added,
            "parts_updated": parts_updated,
            "parts_deleted": parts_deleted,
            "inaccessible_dirs": inaccessible_dirs,
            "prune_skipped": inaccessible_dirs > 0,
            "duration": duration,
        }

    def log_action(
        self,
        user: str,
        action: str,
        table_name: str,
        record_id: int,
        old_values: str | None = None,
        new_values: str | None = None,
    ) -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO audit_log (user, action, table_name, record_id, old_values, new_values)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user, action, table_name, record_id, old_values, new_values),
            )
            self.conn.commit()

    def statistics(self) -> dict[str, int]:
        with self.lock:
            row = self.conn.execute(
                """
                SELECT
                    COUNT(*) AS total_parts,
                    COUNT(DISTINCT customer) AS customers,
                    COUNT(DISTINCT project) AS projects
                FROM parts
                """
            ).fetchone()
            return dict(row)

    def reset_index(self) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM parts")
            self.conn.execute("DELETE FROM scan_history")
            self.conn.execute("DELETE FROM app_metadata WHERE key = 'last_database_update'")
            self.conn.commit()

    def close(self) -> None:
        with self.lock:
            self.conn.close()
