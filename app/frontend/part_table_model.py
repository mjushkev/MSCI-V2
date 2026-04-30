from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QBrush


class PartTableModel(QAbstractTableModel):
    columns = [
        ("customer", "Customer"),
        ("project", "Project"),
        ("ipn", "IPN"),
        ("customer_pn", "Customer PN"),
        ("part_number", "Part Number"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[dict[str, Any]] = []

    def set_parts(self, parts: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self.parts = parts
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.parts)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        key, _ = self.columns[index.column()]
        value = self.parts[index.row()].get(key, "")

        if role == Qt.DisplayRole:
            return value or ""
        if role == Qt.ToolTipRole and key.endswith("path"):
            return value or ""
        if role == Qt.BackgroundRole and index.row() % 2:
            return QBrush(QColor("#242424"))
        if role == Qt.ForegroundRole and key.endswith("path") and value:
            return QBrush(QColor("#d9d9d9"))
        if role == Qt.UserRole:
            return self.parts[index.row()]
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return self.columns[section][1]
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.AscendingOrder) -> None:
        key, _ = self.columns[column]
        self.layoutAboutToBeChanged.emit()
        self.parts.sort(
            key=lambda part: str(part.get(key, "") or "").lower(),
            reverse=order == Qt.DescendingOrder,
        )
        self.layoutChanged.emit()

    def part_at(self, row: int) -> dict[str, Any] | None:
        if 0 <= row < len(self.parts):
            return self.parts[row]
        return None
