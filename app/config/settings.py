from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.paths import app_path


CONFIG_PATH = app_path("config.json")

DEFAULT_CAD_SEARCH_ROOTS = (
    "M:/02. Business Development & Engineering/02. 3. Engineering/"
    "Public/Current Release Math and GD&T/OEM",
    "M:/02. Business Development & Engineering/02. 3. Engineering/"
    "Public/Current Release Math and GD&T/TIER 2",
)
DEFAULT_PACKAGING_ROOT = "M:/LeanMfg/ME Packaging/Packaging Instructions"
DEFAULT_IPN_SETUP_ROOT = (
    "M:/02. Business Development & Engineering/02. 3. Engineering/"
    "Public/Eng Common/Maple IPN Setup Sheets"
)
DEFAULT_WORKBOOK_ROOT = (
    "M:/02. Business Development & Engineering/02. 3. Engineering/Public/"
    "Manufacturing Process Audit IATF fixes/Maple/WIP (Master Workbooks)"
)


@dataclass
class Theme:
    primary: str = "#c73c23"
    accent: str = "#ffffff"
    background: str = "#1f1f1f"
    panel: str = "#2d2d2d"
    hover: str = "#e85f4a"


@dataclass
class AppConfig:
    database_relative_path: str = "data/msci_index.db"
    scan_paths: list[str] = field(default_factory=lambda: list(DEFAULT_CAD_SEARCH_ROOTS))
    packaging_instructions_path: str = DEFAULT_PACKAGING_ROOT
    ipn_setup_folder_roots: list[str] = field(default_factory=lambda: [DEFAULT_IPN_SETUP_ROOT])
    workbook_path: str = DEFAULT_WORKBOOK_ROOT
    app_scale: float = 1.15
    font_family: str = "Segoe UI"
    font_size: int = 12
    theme_mode: str = "dark"
    theme: Theme = field(default_factory=Theme)
    window_width: int = 1280
    window_height: int = 820

    @property
    def database_path(self) -> Path:
        path = Path(self.database_relative_path)
        if path.is_absolute():
            return path
        return app_path(*path.parts)

    @classmethod
    def load(cls) -> "AppConfig":
        if not CONFIG_PATH.exists():
            config = cls()
            config.save()
            return config

        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        theme = Theme(**raw.get("theme", {}))
        data: dict[str, Any] = {k: v for k, v in raw.items() if k != "theme"}
        data.pop("ipn_setup_file_roots", None)
        return cls(**data, theme=theme)

    def save(self) -> None:
        CONFIG_PATH.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
