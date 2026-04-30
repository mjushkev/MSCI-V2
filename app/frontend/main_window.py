from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Qt, Signal, QEvent, QTimer
from PySide6.QtGui import QAction, QColor, QCursor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QHeaderView,
    QSizePolicy,
    QScrollArea,
    QSlider,
    QTabWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
    QListWidget,
)

from app.backend.excel_exporter import export_parts_to_excel
from app.backend.indexer import IndexingService
from app.config.settings import AppConfig
from app.database.connection import DatabaseManager
from app.frontend.part_table_model import PartTableModel
from app.frontend.widgets import open_local_path
from app.paths import resource_path


class Worker(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(object)

    def __init__(self, job: Callable[[], Any]) -> None:
        super().__init__()
        self.job = job

    def run(self) -> None:
        try:
            self.finished.emit(self.job(self.progress.emit))
        except Exception as exc:
            logging.exception("Background job failed")
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, database: DatabaseManager):
        super().__init__()
        self.config = config
        self.db = database
        self.indexing = IndexingService(config, database)
        self.model = PartTableModel()
        self.background_threads: list[QThread] = []
        self.background_workers: list[Worker] = []
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(225)
        self.search_timer.timeout.connect(self.refresh_parts)

        self.setWindowTitle("MSCI V2")
        self.setWindowIcon(QIcon(str(resource_path("msci_icon.ico"))))
        self.setMinimumSize(720, 520)
        self.resize(config.window_width, config.window_height)

        self._build_actions()
        self._build_ui()
        self.apply_theme()
        self.refresh_filters()
        self.refresh_parts(autofit=True)

    def _build_actions(self) -> None:
        self.menuBar().hide()

    def _build_ui(self) -> None:
        tabs = QTabWidget()
        tabs.addTab(self._build_parts_tab(), "Parts")
        tabs.addTab(self._build_settings_tab(), "Settings")
        self.setCentralWidget(tabs)
        self.installEventFilter(self)
        tabs.installEventFilter(self)
        self.statusBar().setSizeGripEnabled(False)
        self.scan_progress_label = QLabel("Ready")
        self.scan_progress_label.setObjectName("footerStatus")
        self.scan_progress = QProgressBar()
        self.scan_progress.setFixedWidth(240)
        self.scan_progress.setTextVisible(False)
        self.scan_progress.setVisible(False)
        self.statusBar().addWidget(self.scan_progress_label)
        self.statusBar().addWidget(self.scan_progress)
        self.credit_label = QLabel("MSCI V2 - Created by mjushkev")
        self.credit_label.setObjectName("footerCredit")
        self.credit_label.setStyleSheet("color: #8a8a8a;")
        self.statusBar().addPermanentWidget(self.credit_label)
        self.set_footer_message("Ready")

    def _build_parts_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)

        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QPixmap(str(resource_path("msci_logo.png"))))
        logo.setScaledContents(True)
        logo.setFixedSize(260, 72)
        header.addWidget(logo)
        header.addStretch()
        layout.addLayout(header)

        filters = QGroupBox("Search & Filter")
        filter_layout = QFormLayout(filters)
        filter_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("largeFilter")
        self.search_edit.setMinimumHeight(30)
        self.search_edit.setPlaceholderText("Search part number, IPN, or customer PN")
        self.search_edit.textChanged.connect(self.schedule_refresh_parts)
        self.customer_combo = QComboBox()
        self.customer_combo.setObjectName("largeFilter")
        self.customer_combo.setMinimumHeight(30)
        self.customer_combo.currentTextChanged.connect(lambda: self.on_customer_changed())
        self.project_combo = QComboBox()
        self.project_combo.setObjectName("largeFilter")
        self.project_combo.setMinimumHeight(30)
        self.project_combo.currentTextChanged.connect(lambda: self.refresh_parts())
        filter_layout.addRow(self._field_label("Search"), self.search_edit)
        filter_layout.addRow(self._field_label("Customer"), self.customer_combo)
        filter_layout.addRow(self._field_label("Project"), self.project_combo)
        layout.addWidget(filters)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.selectionModel().selectionChanged.connect(self.update_selection_actions)
        self.table.installEventFilter(self)
        self.table.doubleClicked.connect(self.open_selected_or_details)
        self.table.clicked.connect(self.open_path_cell)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.horizontalScrollBar().setSingleStep(24)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        add_button = QPushButton("Add Part")
        add_button.setProperty("variant", "primary")
        add_button.clicked.connect(self.add_part)
        refresh_button = QPushButton("Refresh")
        refresh_button.setProperty("variant", "primary")
        refresh_button.clicked.connect(lambda: self.refresh_parts(autofit=True))
        self.details_button = QPushButton("View Details")
        self.details_button.setProperty("variant", "primary")
        self.details_button.setEnabled(False)
        self.details_button.clicked.connect(self.show_details)
        buttons.addWidget(add_button)
        buttons.addWidget(refresh_button)
        buttons.addWidget(self.details_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        return root

    def _clear_table_selection_if_outside(self, global_pos) -> None:
        clicked_widget = QApplication.widgetAt(global_pos)
        clicked_table = False
        while clicked_widget is not None:
            if clicked_widget is getattr(self, "table", None):
                clicked_table = True
                break
            clicked_widget = clicked_widget.parentWidget()
        if hasattr(self, "table") and not clicked_table:
            self.table.clearSelection()
            self.table.clearFocus()
            self.update_selection_actions()

    def mousePressEvent(self, event) -> None:
        self._clear_table_selection_if_outside(event.globalPosition().toPoint())
        super().mousePressEvent(event)

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "table", None) and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.selected_part():
                self.show_details()
                return True
        if event.type() == QEvent.MouseButtonPress and watched is not getattr(self, "table", None):
            self._clear_table_selection_if_outside(event.globalPosition().toPoint())
        return super().eventFilter(watched, event)

    def _build_settings_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)

        paths_box = QGroupBox("Primary Search Directories")
        paths_layout = QVBoxLayout(paths_box)
        self.scan_paths_list = self._multi_path_group(paths_layout, "CAD search roots", self.config.scan_paths)
        self.packaging_path = self._path_row(paths_layout, "Packaging instructions root", self.config.packaging_instructions_path)
        self.ipn_folder_roots_list = self._multi_path_group(paths_layout, "IPN setup folder roots", self.config.ipn_setup_folder_roots)
        layout.addWidget(paths_box)

        appearance = QGroupBox("Appearance")
        form = QFormLayout(appearance)
        self.primary_color = self._color_button(self.config.theme.primary)
        self.primary_color.clicked.connect(lambda: self.choose_color("primary"))
        self.bg_color = self._color_button(self.config.theme.background)
        self.bg_color.clicked.connect(lambda: self.choose_color("background"))
        self.panel_color = self._color_button(self.config.theme.panel)
        self.panel_color.clicked.connect(lambda: self.choose_color("panel"))
        self.scale_slider = QSlider(Qt.Horizontal)
        self.scale_slider.setRange(80, 175)
        self.scale_slider.setTickPosition(QSlider.TicksBelow)
        self.scale_slider.setTickInterval(5)
        self.scale_slider.setValue(int(self.config.app_scale * 100))
        self.scale_slider.valueChanged.connect(self.on_scale_changed)
        self.scale_value_label = QLabel(f"{int(self.config.app_scale * 100)}%")
        reset_scale_button = QPushButton("Reset")
        reset_scale_button.clicked.connect(self.reset_scale)
        scale_row = QWidget()
        scale_layout = QHBoxLayout(scale_row)
        scale_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout.addWidget(self.scale_slider, 1)
        scale_layout.addWidget(self.scale_value_label)
        scale_layout.addWidget(reset_scale_button)
        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        self.font_size_label = QLabel(f"{self.config.font_size} pt")
        self.font_size_label.setMinimumWidth(self.font_size_label.fontMetrics().horizontalAdvance("0000") + 18)
        font_up_button = QPushButton("▲")
        font_up_button.setFixedSize(30, 26)
        font_up_button.setToolTip("Increase font size")
        font_up_button.clicked.connect(lambda: self.adjust_font_size(1))
        font_down_button = QPushButton("▼")
        font_down_button.setFixedSize(30, 26)
        font_down_button.setToolTip("Decrease font size")
        font_down_button.clicked.connect(lambda: self.adjust_font_size(-1))
        font_layout.addWidget(self.font_size_label)
        font_layout.addWidget(font_up_button)
        font_layout.addWidget(font_down_button)
        font_layout.addStretch()
        form.addRow("Primary color", self.primary_color)
        form.addRow("Background color", self.bg_color)
        form.addRow("Panel color", self.panel_color)
        form.addRow("App scale", scale_row)
        form.addRow("Font size", font_row)
        reset_appearance_button = QPushButton("Reset Appearance")
        reset_appearance_button.clicked.connect(self.reset_appearance)
        form.addRow("", reset_appearance_button)
        layout.addWidget(appearance)
        data_box = QGroupBox("Data")
        data_layout = QHBoxLayout(data_box)
        scan_button = QPushButton("Scan Configured Folders")
        scan_button.setProperty("variant", "primary")
        scan_button.clicked.connect(self.scan_now)
        reset_db_button = QPushButton("Reset Database")
        reset_db_button.setProperty("variant", "primary")
        reset_db_button.clicked.connect(self.reset_database)
        export_button = QPushButton("Export to Excel")
        export_button.clicked.connect(self.export_database)
        scan_docs_button = QPushButton("Scan All Related Documents")
        scan_docs_button.setProperty("variant", "primary")
        scan_docs_button.clicked.connect(self.scan_all_documents)
        data_layout.addWidget(scan_button)
        data_layout.addWidget(scan_docs_button)
        data_layout.addWidget(reset_db_button)
        data_layout.addWidget(export_button)
        data_layout.addStretch()
        layout.addWidget(data_box)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidget(root)
        scroll.setWidgetResizable(True)
        scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        return scroll

    def _multi_path_group(self, parent: QVBoxLayout, label: str, values: list[str]) -> QListWidget:
        group = QGroupBox(label)
        layout = QVBoxLayout(group)
        paths = QListWidget()
        paths.setMinimumHeight(96)
        paths.addItems(values)
        controls = QHBoxLayout()
        add_button = QPushButton("Add Folder")
        add_button.clicked.connect(lambda: self.add_path_to_list(paths))
        remove_button = QPushButton("Remove Selected")
        remove_button.clicked.connect(lambda: self.remove_selected_path(paths))
        controls.addWidget(add_button)
        controls.addWidget(remove_button)
        controls.addStretch()
        layout.addWidget(paths)
        layout.addLayout(controls)
        parent.addWidget(group)
        return paths

    def _field_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        label.setMinimumHeight(30)
        return label

    def _path_row(self, parent: QVBoxLayout, label: str, value: str) -> QLineEdit:
        row = QHBoxLayout()
        edit = QLineEdit(value)
        edit.textChanged.connect(self.save_settings_from_ui)
        browse = QPushButton("Browse")
        browse.clicked.connect(lambda: self.browse_directory(edit))
        row.addWidget(QLabel(label))
        row.addWidget(edit, 1)
        row.addWidget(browse)
        parent.addLayout(row)
        return edit

    def _color_button(self, color: str) -> QPushButton:
        button = QPushButton(color)
        button.setStyleSheet(f"background: {color}; color: #ffffff;")
        return button

    def apply_theme(self) -> None:
        was_maximized = self.isMaximized()
        previous_geometry = self.geometry()
        scale = self.config.app_scale
        font_px = max(8, int(self.config.font_size * scale))
        theme = self.config.theme
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget {{
                background: {theme.background};
                color: {theme.accent};
                font-family: "{self.config.font_family}";
                font-size: {font_px}pt;
            }}
            QGroupBox {{
                border: 1px solid {theme.panel};
                margin-top: 18px;
                padding: 18px 12px 12px 12px;
            }}
            QGroupBox::title {{
                color: {theme.primary};
                font-weight: bold;
                font-size: {font_px + 1}pt;
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 6px;
                left: 8px;
            }}
            QLineEdit, QComboBox, QTableView, QListWidget {{
                background: {theme.panel};
                color: {theme.accent};
                border: 1px solid #454545;
                selection-background-color: {theme.primary};
            }}
            QLineEdit#largeFilter, QComboBox#largeFilter {{
                min-height: {int(30 * scale)}px;
                padding: 3px 9px;
            }}
            QListWidget::item {{
                padding: 6px;
            }}
            QListWidget::item:selected {{
                background: {theme.primary};
                color: white;
                border: 1px solid {theme.hover};
            }}
            QPushButton {{
                background: {theme.panel};
                color: {theme.accent};
                border: 1px solid #545454;
                padding: {int(6 * scale)}px {int(10 * scale)}px;
            }}
            QPushButton:hover {{ background: {theme.hover}; color: white; }}
            QPushButton:disabled {{
                background: #3a3a3a;
                color: #8a8a8a;
                border: 1px solid #4a4a4a;
                font-weight: 400;
            }}
            QPushButton[variant="primary"] {{
                background: {theme.primary};
                color: white;
                border: 1px solid {theme.hover};
                font-weight: 600;
            }}
            QPushButton[variant="primary"]:hover {{ background: {theme.hover}; }}
            QPushButton[variant="primary"]:disabled {{
                background: #3a3a3a;
                color: #8a8a8a;
                border: 1px solid #4a4a4a;
                font-weight: 400;
            }}
            QHeaderView::section {{
                background: {theme.background};
                color: {theme.accent};
                padding: 7px;
                border: 0;
            }}
            QTableView {{
                alternate-background-color: #242424;
                gridline-color: #363636;
            }}
            QTableView::item:hover {{ background: {theme.hover}; }}
            QTableView::item:selected {{
                background: {theme.primary};
                color: white;
            }}
            QTableView::item:selected:!active {{
                background: {theme.primary};
                color: white;
            }}
            QProgressBar {{
                background: {theme.panel};
                border: 1px solid #454545;
                height: 10px;
            }}
            QProgressBar::chunk {{
                background: {theme.primary};
            }}
            QStatusBar {{
                background: {theme.background};
                color: #b8b8b8;
                min-height: 28px;
                max-height: 30px;
                font-size: 10pt;
            }}
            QStatusBar QLabel {{
                background: transparent;
                color: #b8b8b8;
                font-size: 10pt;
            }}
            QLabel#footerCredit {{
                color: #8a8a8a;
            }}
            QMenuBar, QMenu {{ background: {theme.panel}; color: {theme.accent}; }}
            QMenuBar::item:selected, QMenu::item:selected {{ background: {theme.primary}; }}
            a {{ color: #4aa3ff; }}
            """
        )
        self.ensure_footer_visible()
        self.keep_window_on_screen(was_maximized, previous_geometry)
        if self.isVisible():
            QTimer.singleShot(0, lambda: self.keep_window_on_screen(was_maximized, previous_geometry))

    def set_footer_message(self, message: str) -> None:
        if hasattr(self, "scan_progress_label"):
            self.statusBar().clearMessage()
            self.scan_progress_label.setText(message)
            self.ensure_footer_visible()

    def center_windowed_on_screen(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowMaximized & ~Qt.WindowFullScreen)
        screen = QApplication.screenAt(QCursor.pos()) or self.screen() or QApplication.primaryScreen()
        if not screen:
            return

        available = screen.availableGeometry()
        frame_extra_width = max(0, self.frameGeometry().width() - self.width())
        frame_extra_height = max(0, self.frameGeometry().height() - self.height())
        max_width = max(240, available.width() - 40 - frame_extra_width)
        max_height = max(240, available.height() - 40 - frame_extra_height)
        max_width = min(max_width, available.width())
        max_height = min(max_height, available.height())
        min_width = min(720, available.width(), max_width)
        min_height = min(520, available.height(), max_height)
        width = min(1600, max(min_width, int(available.width() * 0.92)), max_width)
        height = min(980, max(min_height, int(available.height() * 0.92)), max_height)

        self.setMinimumSize(min_width, min_height)
        self.setMaximumSize(16777215, 16777215)
        self.resize(width, height)

        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        if frame.width() >= available.width():
            frame_x = available.left()
        else:
            frame_x = min(max(frame.x(), available.left()), available.right() - frame.width() + 1)
        if frame.height() >= available.height():
            frame_y = available.top()
        else:
            frame_y = min(max(frame.y(), available.top()), available.bottom() - frame.height() + 1)
        client_x = frame_x + (self.geometry().x() - self.frameGeometry().x())
        client_y = frame_y + (self.geometry().y() - self.frameGeometry().y())
        self.move(client_x, client_y)
        self.ensure_footer_visible()

    def show_windowed_centered(self) -> None:
        self.center_windowed_on_screen()
        self.showNormal()
        QApplication.processEvents()
        self.center_windowed_on_screen()
        QTimer.singleShot(50, self.center_windowed_on_screen)

    def keep_window_on_screen(self, was_maximized: bool | None = None, previous_geometry=None) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if not screen:
            return
        available = screen.availableGeometry()
        self.setMinimumSize(min(720, available.width()), min(520, available.height()))
        self.setMaximumSize(16777215, 16777215)
        if was_maximized:
            self.showMaximized()
            return

        target = previous_geometry if previous_geometry is not None and previous_geometry.isValid() else self.geometry()
        width = min(target.width(), available.width())
        height = min(target.height(), available.height())
        x = min(max(target.x(), available.left()), available.right() - width + 1)
        y = min(max(target.y(), available.top()), available.bottom() - height + 1)
        self.setGeometry(x, y, width, height)

    def ensure_footer_visible(self) -> None:
        if not hasattr(self, "scan_progress_label"):
            return
        self.statusBar().setFixedHeight(30)
        self.statusBar().show()
        self.scan_progress_label.show()
        self.credit_label.show()
        self.statusBar().updateGeometry()
        self.centralWidget().updateGeometry()

    def refresh_filters(self) -> None:
        current_customer = self.customer_combo.currentText() or "All"
        self.customer_combo.blockSignals(True)
        self.customer_combo.clear()
        self.customer_combo.addItems(["All"] + self.db.get_unique_values("customer"))
        self.customer_combo.setCurrentText(current_customer if current_customer else "All")
        self.customer_combo.blockSignals(False)
        self.on_customer_changed()

    def on_customer_changed(self) -> None:
        customer = self.customer_combo.currentText()
        current_project = self.project_combo.currentText() or "All"
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        self.project_combo.addItems(["All"] + self.db.get_unique_values("project", "customer", customer))
        self.project_combo.setCurrentText(current_project if current_project else "All")
        self.project_combo.blockSignals(False)
        self.refresh_parts()

    def schedule_refresh_parts(self) -> None:
        self.search_timer.start()

    def refresh_parts(self, autofit: bool = False) -> None:
        parts = self.db.search_parts(
            search_term=self.search_edit.text().strip(),
            customer=self.customer_combo.currentText(),
            project=self.project_combo.currentText(),
            limit=1000,
        )
        self.model.set_parts(parts)
        if autofit:
            self.autofit_table_columns()
        self.update_selection_actions()
        self.set_footer_message(f"Showing {len(parts)} parts")

    def autofit_table_columns(self) -> None:
        self.table.resizeColumnsToContents()
        header = self.table.horizontalHeader()
        extra_space = 34
        for column in range(self.model.columnCount()):
            header.resizeSection(column, header.sectionSize(column) + extra_space)

    def update_selection_actions(self) -> None:
        if hasattr(self, "details_button"):
            self.details_button.setEnabled(self.selected_part() is not None)

    def selected_part(self) -> dict[str, Any] | None:
        index = self.table.currentIndex()
        if not index.isValid() or not self.table.selectionModel().hasSelection():
            return None
        source_index = self.table.model().index(index.row(), 0)
        return source_index.data(Qt.UserRole)

    def open_path_cell(self, index) -> None:
        if self.model.columns[index.column()][0] == "folder_path":
            part = index.data(Qt.UserRole)
            open_local_path(part.get("folder_path", ""))

    def open_selected_or_details(self, index) -> None:
        if self.model.columns[index.column()][0] == "folder_path":
            self.open_path_cell(index)
        else:
            self.show_details()

    def show_details(self) -> None:
        part = self.selected_part()
        if not part:
            QMessageBox.information(self, "No Selection", "Select a part first.")
            return
        dialog = PartDetailsDialog(self, part, self.config)
        dialog.exec()

    def add_part(self) -> None:
        dialog = PartEditDialog(self)
        if dialog.exec() == QDialog.Accepted:
            if self.db.add_part({**dialog.values(), "_manual_add": True}, "User"):
                self.refresh_filters()
                self.refresh_parts()
            else:
                QMessageBox.warning(self, "Duplicate Part", "That customer/project/part number already exists.")

    def edit_part(self) -> None:
        part = self.selected_part()
        if not part:
            QMessageBox.information(self, "No Selection", "Select a part first.")
            return
        dialog = PartEditDialog(self, part)
        if dialog.exec() == QDialog.Accepted:
            self.db.update_part(part["id"], dialog.values(), "User")
            self.refresh_filters()
            self.refresh_parts()

    def export_database(self) -> None:
        filepath, _ = QFileDialog.getSaveFileName(self, "Export database to Excel", "", "Excel files (*.xlsx)")
        if not filepath:
            return
        parts = self.db.search_parts(
            search_term=self.search_edit.text().strip(),
            customer=self.customer_combo.currentText(),
            project=self.project_combo.currentText(),
            limit=-1,
        )
        export_parts_to_excel(filepath, parts)
        QMessageBox.information(self, "Export Complete", f"Database exported to:\n{filepath}")

    def scan_now(self) -> None:
        self.save_settings_from_ui()
        if not self.config.scan_paths:
            QMessageBox.information(self, "No CAD Search Roots", "Add at least one CAD search root in Settings first.")
            return
        self.run_worker(
            lambda progress: self.indexing.scan_cad_roots(progress_callback=self._progress_adapter(progress)),
            lambda result: self.on_scan_finished(result, True),
            visible=True,
            label="Scanning CAD folders...",
        )

    def scan_all_documents(self) -> None:
        self.save_settings_from_ui()
        if not self.db.search_parts(limit=1):
            QMessageBox.information(self, "No Parts", "Scan configured folders before scanning related documents.")
            return
        self.run_worker(
            lambda progress: self.indexing.update_document_links(progress_callback=self._progress_adapter(progress)),
            lambda result: self.on_document_scan_finished(result, True),
            visible=True,
            label="Scanning related documents...",
        )

    @staticmethod
    def _progress_adapter(progress: Callable[[object], None]) -> Callable[..., None]:
        return lambda *values: progress(values[0] if len(values) == 1 else values)

    def run_worker(
        self,
        job: Callable[[Callable[[object], None]], Any],
        done: Callable[[Any], None],
        visible: bool,
        label: str = "Scanning...",
    ) -> None:
        thread = QThread(self)
        worker = Worker(job)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self.on_scan_progress)
        worker.finished.connect(done)
        worker.failed.connect(self.on_scan_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda: self.background_threads.remove(thread) if thread in self.background_threads else None)
        thread.finished.connect(lambda: self.background_workers.remove(worker) if worker in self.background_workers else None)
        self.background_threads.append(thread)
        self.background_workers.append(worker)
        self.scan_progress.setRange(0, 0)
        self.scan_progress.setVisible(True)
        self.set_footer_message(label)
        self.scan_progress_label.show()
        self.scan_progress.show()
        self.statusBar().repaint()
        QApplication.processEvents()
        thread.start()

    def on_scan_progress(self, payload: object) -> None:
        if isinstance(payload, dict):
            phase = str(payload.get("phase") or "Scanning")
            current = payload.get("current")
            total = payload.get("total")
            updated = payload.get("updated")
            if current is not None and total:
                self.set_footer_message(f"{phase}... {current}/{total}, updated {updated or 0}")
            else:
                self.set_footer_message(f"{phase}...")
            return
        try:
            found, added, updated = payload
            self.set_footer_message(f"Scanning CAD folders... found {found}, added {added}, updated {updated}")
        except Exception:
            self.set_footer_message("Scanning...")

    def on_scan_failed(self, message: str) -> None:
        self.scan_progress.setVisible(False)
        self.set_footer_message(f"Scan failed: {message}")

    def on_scan_finished(self, result: Any, show_message: bool = False) -> None:
        self.refresh_filters()
        self.refresh_parts(autofit=True)
        self.scan_progress.setVisible(False)
        if isinstance(result, dict) and result.get("errors"):
            self.set_footer_message(f"Scan finished with {len(result['errors'])} errors")
        else:
            self.set_footer_message("Database update complete")
        if show_message:
            if not isinstance(result, dict):
                QMessageBox.information(self, "Scan Complete", "Scan finished.")
                return
            message = (
                f"CAD parts found: {result.get('cad_parts_found', 0)}\n"
                f"New parts added: {result.get('cad_parts_added', 0)}\n"
                f"Existing parts updated: {result.get('cad_parts_updated', 0)}\n"
                f"Parts removed from index: {result.get('cad_parts_deleted', 0)}\n"
                f"Inaccessible folders skipped: {result.get('inaccessible_dirs', 0)}"
            )
            if result.get("cad_parts_found", 0) == 0 and not result.get("errors"):
                message += (
                    "\n\nNo CAD parts were found. The scanner expects the prototype folder structure: "
                    "each configured root contains customer folders, and part folders are discovered by "
                    "recursive folders named 'current'."
                )
            if result.get("prune_skipped"):
                message += "\n\nIndex cleanup was skipped because one or more network folders could not be scanned."
            if result.get("errors"):
                message += "\n\nErrors:\n" + "\n".join(str(error) for error in result["errors"][:5])
                QMessageBox.warning(self, "Scan Complete with Errors", message)
            else:
                QMessageBox.information(self, "Scan Complete", message)

    def on_document_scan_finished(self, result: Any, show_message: bool = False) -> None:
        self.refresh_parts()
        self.scan_progress.setVisible(False)
        if isinstance(result, dict) and result.get("errors"):
            self.set_footer_message(f"Document scan finished with {len(result['errors'])} errors")
        else:
            self.set_footer_message("Related document index updated")
        if show_message:
            if not isinstance(result, dict):
                QMessageBox.information(self, "Document Scan Complete", "Related document scan finished.")
                return
            message = (
                f"Parts scanned: {result.get('scanned', 0)}\n"
                f"Parts updated: {result.get('updated', 0)}"
            )
            if result.get("errors"):
                message += "\n\nErrors:\n" + "\n".join(str(error) for error in result["errors"][:5])
                QMessageBox.warning(self, "Document Scan Complete with Errors", message)
            else:
                QMessageBox.information(self, "Document Scan Complete", message)

    def browse_directory(self, edit: QLineEdit) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose directory", edit.text())
        if path:
            edit.setText(path)

    def add_path_to_list(self, paths: QListWidget) -> None:
        path = QFileDialog.getExistingDirectory(self, "Add search root")
        if not path:
            return
        existing = {paths.item(row).text() for row in range(paths.count())}
        if path not in existing:
            paths.addItem(path)
            self.save_settings_from_ui()

    def remove_selected_path(self, paths: QListWidget) -> None:
        for item in paths.selectedItems():
            paths.takeItem(paths.row(item))
        self.save_settings_from_ui()

    def _list_values(self, paths: QListWidget) -> list[str]:
        return [paths.item(row).text() for row in range(paths.count())]

    def save_settings_from_ui(self) -> None:
        if not hasattr(self, "scan_paths_list"):
            return
        self.config.scan_paths = self._list_values(self.scan_paths_list)
        self.config.packaging_instructions_path = self.packaging_path.text().strip()
        self.config.ipn_setup_folder_roots = self._list_values(self.ipn_folder_roots_list)
        self.config.save()

    def reset_database(self) -> None:
        answer = QMessageBox.warning(
            self,
            "Reset Database",
            "This will remove all indexed parts and scan history from the local database.\n\n"
            "Your CAD/document files will not be changed.\n\nContinue?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.db.reset_index()
        self.refresh_filters()
        self.refresh_parts()
        QMessageBox.information(self, "Database Reset", "The local indexed database has been reset.")

    def choose_color(self, target: str) -> None:
        current = getattr(self.config.theme, target)
        color = QColorDialog.getColor(QColor(current), self, "Choose color")
        if not color.isValid():
            return
        value = color.name()
        setattr(self.config.theme, target, value)
        self.update_appearance_controls()
        self.config.save()
        self.apply_theme()

    def update_appearance_controls(self) -> None:
        self.primary_color.setText(self.config.theme.primary)
        self.primary_color.setStyleSheet(f"background: {self.config.theme.primary}; color: #ffffff;")
        self.bg_color.setText(self.config.theme.background)
        self.bg_color.setStyleSheet(f"background: {self.config.theme.background}; color: #ffffff;")
        self.panel_color.setText(self.config.theme.panel)
        self.panel_color.setStyleSheet(f"background: {self.config.theme.panel}; color: #ffffff;")
        if hasattr(self, "scale_value_label"):
            self.scale_value_label.setText(f"{int(self.config.app_scale * 100)}%")
        if hasattr(self, "font_size_label"):
            self.font_size_label.setText(f"{self.config.font_size} pt")

    def on_scale_changed(self, value: int) -> None:
        self.config.app_scale = value / 100
        if hasattr(self, "scale_value_label"):
            self.scale_value_label.setText(f"{value}%")
        self.config.save()
        self.apply_theme()

    def reset_scale(self) -> None:
        self.scale_slider.setValue(115)

    def reset_appearance(self) -> None:
        self.config.theme = type(self.config.theme)()
        self.config.app_scale = 1.15
        self.config.font_family = "Segoe UI"
        self.config.font_size = 12
        if hasattr(self, "scale_slider"):
            self.scale_slider.blockSignals(True)
            self.scale_slider.setValue(115)
            self.scale_slider.blockSignals(False)
        self.update_appearance_controls()
        self.config.save()
        self.apply_theme()

    def adjust_font_size(self, delta: int) -> None:
        self.set_font_size(self.config.font_size + delta)

    def set_font_size(self, value: int) -> None:
        value = max(8, min(18, value))
        self.config.font_size = value
        if hasattr(self, "font_size_label"):
            self.font_size_label.setText(f"{value} pt")
        self.config.save()
        self.apply_theme()

    @staticmethod
    def _lines(text: str) -> list[str]:
        return [line.strip() for line in text.splitlines() if line.strip()]

    def closeEvent(self, event) -> None:
        if not self.isMaximized() and not self.isFullScreen():
            self.config.window_width = self.width()
            self.config.window_height = self.height()
        self.config.save()
        self.db.close()
        super().closeEvent(event)


class PartDetailsDialog(QDialog):
    def __init__(self, parent: MainWindow, part: dict[str, Any], config: AppConfig):
        super().__init__(parent)
        self.parent_window = parent
        self.part = part
        self.config = config
        self.edit_widgets: dict[str, QLineEdit] = {}
        self.value_labels: dict[str, QWidget] = {}
        self.document_scan_buttons: dict[str, QPushButton] = {}
        self.document_scan_running = False
        self.document_scan_cancelled = False
        self.edit_mode = False
        self.setWindowTitle(f"Part Details - {part.get('part_number', '')}")
        self.resize(980, 640)
        layout = QVBoxLayout(self)

        info_box = QGroupBox("Part Information")
        form = QFormLayout(info_box)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for label, key in [
            ("Customer:", "customer"),
            ("Project:", "project"),
            ("Part Number:", "part_number"),
            ("IPN:", "ipn"),
            ("Customer PN:", "customer_pn"),
        ]:
            row = self._editable_value(key)
            form.addRow(label, row)
        form.addRow("Current CAD/GD&&T:", self._editable_path("folder_path", "Open Current CAD/GD&&T"))
        layout.addWidget(info_box)

        docs = QGroupBox("Document Links")
        self.docs_layout = QVBoxLayout(docs)

        self.pi_box = QGroupBox("Packaging Instructions")
        self.pi_layout = QVBoxLayout(self.pi_box)
        self.docs_layout.addWidget(self.pi_box)

        self.process_box = QGroupBox("Process Documents")
        self.process_form = QFormLayout(self.process_box)
        self.process_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.docs_layout.addWidget(self.process_box)

        self.ipn_box = QGroupBox("IPN Setup Documents")
        self.ipn_form = QFormLayout(self.ipn_box)
        self.ipn_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.docs_layout.addWidget(self.ipn_box)

        self.refresh_document_sections()

        layout.addWidget(docs)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.edit_button = QPushButton("Edit Part")
        self.edit_button.setProperty("variant", "primary")
        self.edit_button.clicked.connect(self.toggle_edit_mode)
        buttons.addButton(self.edit_button, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def refresh_document_sections(self) -> None:
        self.document_scan_buttons.clear()
        self._populate_packaging_section()
        self._populate_process_section()
        self._populate_ipn_setup_section()

    def _clear_form(self, form: QFormLayout) -> None:
        while form.rowCount():
            form.removeRow(0)

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget:
                widget.deleteLater()
            elif child_layout:
                self._clear_layout(child_layout)

    def _packaging_files(self) -> dict[str, dict[str, str]]:
        if not self.part.get("packaging_instruction"):
            return {}
        try:
            value = json.loads(self.part["packaging_instruction"])
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    def _populate_packaging_section(self) -> None:
        self._clear_layout(self.pi_layout)
        pi_files = self._packaging_files()
        if pi_files:
            sorted_items = sorted(pi_files.items())
            if len(sorted_items) == 1:
                _, files = sorted_items[0]
                self.pi_layout.addWidget(self._packaging_form(files, include_variant=False))
            else:
                variants_row = QHBoxLayout()
                for variant, files in sorted_items:
                    variant_box = QGroupBox(variant)
                    variant_layout = QVBoxLayout(variant_box)
                    variant_layout.addWidget(self._packaging_form(files, include_variant=False))
                    variants_row.addWidget(variant_box)
                variants_row.addStretch()
                self.pi_layout.addLayout(variants_row)
        else:
            self.pi_layout.addWidget(self._missing_label())
        self.pi_layout.addWidget(self._document_scan_button("Scan for Packaging Instructions", "packaging"))

    def _packaging_form(self, files: dict[str, str], include_variant: bool = False) -> QWidget:
        holder = QWidget()
        form = QFormLayout(holder)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        suffix = " IPN" if include_variant else ""
        form.addRow(f"Folder{suffix}:", self._path_button("Open Folder", files.get("folder")))
        form.addRow(f"Standard Pack{suffix}:", self._path_button("Open Standard Pack", files.get("standard")))
        form.addRow(f"Expendable Pack{suffix}:", self._path_button("Open Expendable Pack", files.get("expendable")))
        return holder

    def _populate_process_section(self) -> None:
        self._clear_form(self.process_form)
        self.process_form.addRow("PFMEA:", self._path_button("Open PFMEA", self.part.get("pfmea_path")))
        self.process_form.addRow("Process Flow:", self._path_button("Open Process Flow", self.part.get("flow_path")))
        self.process_form.addRow(self._document_scan_button("Scan for Process Documents", "process"))

    def _populate_ipn_setup_section(self) -> None:
        self._clear_form(self.ipn_form)
        self.ipn_form.addRow("Setup Sheet:", self._path_button("Open Setup Sheet", self.part.get("ipn_setup_sheet_path")))
        self.ipn_form.addRow("Setup Folder:", self._path_button("Open Setup Folder", self.part.get("ipn_setup_folder_path")))
        self.ipn_form.addRow(self._document_scan_button("Scan for IPN Setup Documents", "ipn_setup"))

    def _document_scan_button(self, label: str, document_type: str) -> QPushButton:
        button = QPushButton(label)
        button.setProperty("variant", "primary")
        button.setProperty("scanLabel", label)
        button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        button.clicked.connect(lambda _, doc_type=document_type: self.scan_document_type(doc_type))
        self.document_scan_buttons[document_type] = button
        return button

    def scan_document_type(self, document_type: str) -> None:
        if self.document_scan_running:
            self.stop_document_scan()
            return

        labels = {
            "packaging": "packaging instructions",
            "process": "process documents",
            "ipn_setup": "IPN setup documents",
        }
        self.document_scan_running = True
        self.document_scan_cancelled = False
        self.set_document_scan_buttons_stopping(True)

        self.parent_window.run_worker(
            lambda progress: self.parent_window.indexing.update_document_links_for_part(
                self.part["id"],
                {document_type},
                progress_callback=self.parent_window._progress_adapter(progress),
                should_cancel=lambda: self.document_scan_cancelled,
            ),
            lambda result, doc_type=document_type: self.on_document_scan_finished(result, doc_type),
            visible=True,
            label=f"Scanning {labels.get(document_type, 'documents')}...",
        )

    def stop_document_scan(self) -> None:
        if not self.document_scan_running:
            return
        self.document_scan_cancelled = True
        self.parent_window.set_footer_message("Stopping document scan...")
        for button in self.document_scan_buttons.values():
            button.setEnabled(False)
            button.setText("Stopping...")

    def set_document_scan_buttons_stopping(self, scanning: bool) -> None:
        for button in self.document_scan_buttons.values():
            if scanning:
                button.setEnabled(True)
                button.setText("Stop Scan")
            else:
                button.setEnabled(True)
                button.setText(str(button.property("scanLabel") or button.text()))

    def on_document_scan_finished(self, result: Any, document_type: str) -> None:
        self.document_scan_running = False
        self.document_scan_cancelled = False
        self.set_document_scan_buttons_stopping(False)
        self.parent_window.scan_progress.setVisible(False)
        if isinstance(result, dict) and result.get("cancelled"):
            self.parent_window.set_footer_message("Document scan cancelled")
            return
        self.parent_window.set_footer_message("Related document index updated")
        if isinstance(result, dict) and result.get("part"):
            self.part = result["part"]
            self.refresh_document_sections()
            self.parent_window.refresh_parts()
        if isinstance(result, dict) and result.get("errors"):
            QMessageBox.warning(
                self,
                "Document Scan Error",
                "\n".join(str(error) for error in result["errors"][:5]),
            )

    def reject(self) -> None:
        self.stop_document_scan()
        super().reject()

    def closeEvent(self, event) -> None:
        self.stop_document_scan()
        super().closeEvent(event)

    def _editable_value(self, key: str) -> QWidget:
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel(str(self.part.get(key) or ""))
        label.setWordWrap(True)
        edit = QLineEdit(str(self.part.get(key) or ""))
        edit.setVisible(False)
        self.value_labels[key] = label
        self.edit_widgets[key] = edit
        layout.addWidget(label, 1)
        layout.addWidget(edit, 1)
        return holder

    def _editable_path(self, key: str, button_label: str) -> QWidget:
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        button_holder = self._path_button(button_label, self.part.get(key))
        edit = QLineEdit(str(self.part.get(key) or ""))
        browse = QPushButton("Browse")
        browse.clicked.connect(lambda: self._browse_path(edit))
        edit.setVisible(False)
        browse.setVisible(False)
        self.value_labels[key] = button_holder
        self.edit_widgets[key] = edit
        layout.addWidget(button_holder, 1)
        layout.addWidget(edit, 1)
        layout.addWidget(browse)
        self.value_labels[f"{key}_browse"] = browse
        return holder

    def _browse_path(self, edit: QLineEdit) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose part folder", edit.text())
        if path:
            edit.setText(path)

    def toggle_edit_mode(self) -> None:
        if not self.edit_mode:
            self.edit_mode = True
            self.edit_button.setText("Save Changes")
            for key, edit in self.edit_widgets.items():
                edit.setVisible(True)
                widget = self.value_labels.get(key)
                if widget:
                    widget.setVisible(False)
                browse = self.value_labels.get(f"{key}_browse")
                if browse:
                    browse.setVisible(True)
            return

        updates = {key: edit.text().strip() for key, edit in self.edit_widgets.items()}
        if self.parent_window.db.update_part(self.part["id"], updates, "User"):
            self.part.update(updates)
            self.parent_window.refresh_filters()
            self.parent_window.refresh_parts()
        self.accept()

    def _path_button(self, label: str, path: str | None) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        button = QPushButton(label if path else "Not Found")
        button.setEnabled(bool(path))
        if path:
            button.clicked.connect(lambda _, p=path: open_local_path(p))
            button.setToolTip(path)
        layout.addWidget(button)
        layout.addStretch()
        return row

    def _missing_label(self) -> QLabel:
        label = QLabel("Not found")
        label.setEnabled(False)
        return label


class PartEditDialog(QDialog):
    fields = [
        ("customer", "Customer"),
        ("project", "Project"),
        ("part_number", "Part Number"),
        ("ipn", "IPN"),
        ("customer_pn", "Customer PN"),
        ("description", "Description"),
        ("folder_path", "Folder Path"),
    ]

    def __init__(self, parent: QWidget, part: dict[str, Any] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit Part" if part else "Add Part")
        self.edits: dict[str, QLineEdit] = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        for key, label in self.fields:
            edit = QLineEdit(str((part or {}).get(key) or ""))
            self.edits[key] = edit
            if key == "folder_path":
                row = QHBoxLayout()
                row.addWidget(edit, 1)
                browse = QPushButton("Browse")
                browse.clicked.connect(lambda _, e=edit: self.browse(e))
                row.addWidget(browse)
                holder = QWidget()
                holder.setLayout(row)
                form.addRow(label, holder)
            else:
                form.addRow(label, edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def browse(self, edit: QLineEdit) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose part folder", edit.text())
        if path:
            edit.setText(path)

    def values(self) -> dict[str, str]:
        return {key: edit.text().strip() for key, edit in self.edits.items()}

