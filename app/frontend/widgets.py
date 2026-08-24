from __future__ import annotations

import html
import os
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel


def open_local_path(path: str) -> bool:
    if path.startswith("file:"):
        path = QUrl(path).toLocalFile()
    try:
        if path and Path(path).exists():
            return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
    except OSError:
        return False
    return False


class PathLink(QLabel):
    def __init__(self, path: str = "", empty_text: str = "Not found") -> None:
        super().__init__()
        self.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.setOpenExternalLinks(False)
        self.linkActivated.connect(open_local_path)
        self.setWordWrap(True)
        self.set_path(path, empty_text)

    def set_path(self, path: str | None, empty_text: str = "Not found") -> None:
        if path:
            display = html.escape(path)
            url = QUrl.fromLocalFile(os.path.abspath(path)).toString()
            self.setText(f'<a href="{url}">{display}</a>')
        else:
            self.setText(html.escape(empty_text))
