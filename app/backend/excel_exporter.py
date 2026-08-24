from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


EXPORT_COLUMNS = [
    ("customer", "Customer"),
    ("project", "Project"),
    ("part_number", "Part Number"),
    ("ipn", "IPN"),
    ("customer_pn", "Customer PN"),
    ("folder_path", "Folder Path"),
    ("packaging_instruction", "Packaging Instruction"),
    ("workbook_path", "Workbook Path"),
    ("pfmea_path", "PFMEA Path"),
    ("flow_path", "Process Flow Path"),
    ("ipn_setup_sheet_path", "IPN Setup Sheet"),
    ("created_date", "Created Date"),
    ("modified_date", "Modified Date"),
]


def sanitize_sheet_name(name: str) -> str:
    cleaned = re.sub(r"[\[\]\*?/:\\]", "_", name or "Untitled")
    return cleaned[:31] or "Untitled"


def export_parts_to_excel(filepath: str | Path, parts: list[dict[str, Any]]) -> None:
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    summary.append(["Export Date", dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
    summary.append(["Total Parts", len(parts)])
    summary.append(["Unique Customers", len({part.get("customer") for part in parts if part.get("customer")})])
    summary.append(["Unique Projects", len({part.get("project") for part in parts if part.get("project")})])
    _style_sheet(summary)

    by_customer: dict[str, list[dict[str, Any]]] = {}
    for part in parts:
        by_customer.setdefault(str(part.get("customer") or "Unassigned"), []).append(part)

    for customer, customer_parts in sorted(by_customer.items()):
        _write_parts_sheet(workbook.create_sheet(sanitize_sheet_name(customer)), customer_parts)

    _write_parts_sheet(workbook.create_sheet("All Parts"), parts)
    workbook.save(filepath)


def _write_parts_sheet(sheet, parts: list[dict[str, Any]]) -> None:
    sheet.append([heading for _, heading in EXPORT_COLUMNS])
    for part in parts:
        sheet.append([part.get(key, "") or "" for key, _ in EXPORT_COLUMNS])
    _style_sheet(sheet)


def _style_sheet(sheet) -> None:
    header_fill = PatternFill("solid", fgColor="C73C23")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = header_font

    for column in sheet.columns:
        max_length = max(len(str(cell.value or "")) for cell in column)
        sheet.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 2, 60)
