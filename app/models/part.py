from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class Part:
    customer: str
    project: str
    part_number: str
    folder_path: str
    ipn: str = ""
    customer_pn: str = ""
    description: str = ""
    packaging_instruction: str | None = None
    workbook_path: str | None = None
    pfmea_path: str | None = None
    flow_path: str | None = None
    ipn_setup_sheet_path: str | None = None
    ipn_setup_folder_path: str | None = None
