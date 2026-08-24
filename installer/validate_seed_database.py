from __future__ import annotations

import sqlite3
import sys
from pathlib import Path


REQUIRED_TABLES = {"parts", "scan_history", "audit_log"}
REQUIRED_PART_COLUMNS = {
    "id",
    "customer",
    "project",
    "part_number",
    "folder_path",
}


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: validate_seed_database.py DATABASE_PATH", file=sys.stderr)
        return 2

    database_path = Path(sys.argv[1]).resolve()
    connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")

        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        missing_tables = REQUIRED_TABLES - tables
        if missing_tables:
            raise RuntimeError(f"Missing required tables: {sorted(missing_tables)}")

        columns = {row[1] for row in connection.execute("PRAGMA table_info(parts)")}
        missing_columns = REQUIRED_PART_COLUMNS - columns
        if missing_columns:
            raise RuntimeError(f"Missing required parts columns: {sorted(missing_columns)}")

        part_count = connection.execute("SELECT COUNT(*) FROM parts").fetchone()[0]
        scan_count = connection.execute("SELECT COUNT(*) FROM scan_history").fetchone()[0]
        last_scan = connection.execute("SELECT MAX(timestamp) FROM scan_history").fetchone()[0]
        print(f"Seed database: {database_path}")
        print(f"Integrity: ok; parts: {part_count}; scans: {scan_count}; last scan: {last_scan}")
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
