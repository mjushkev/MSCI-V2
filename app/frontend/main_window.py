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
    QMenu,
    QSizePolicy,
    QScrollArea,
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
        if self.config.theme_mode not in {"dark", "light"}:
            self.config.theme_mode = "dark"
        if self.config.theme_mode == "light":
            self.apply_theme_mode_palette()

        self._build_actions()
        self._build_ui()
        self.update_appearance_controls()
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
        appearance_layout = QVBoxLayout(appearance)
        appearance_label_width = 105
        theme_row = QHBoxLayout()
        theme_label = QLabel("App Theme")
        theme_label.setFixedWidth(appearance_label_width)
        theme_row.addWidget(theme_label)
        self.dark_theme_button = QPushButton("Dark")
        self.dark_theme_button.setCheckable(True)
        self.dark_theme_button.clicked.connect(lambda: self.set_theme_mode("dark"))
        self.light_theme_button = QPushButton("Light")
        self.light_theme_button.setCheckable(True)
        self.light_theme_button.clicked.connect(lambda: self.set_theme_mode("light"))
        theme_row.addWidget(self.dark_theme_button)
        theme_row.addWidget(self.light_theme_button)
        theme_row.addStretch()
        appearance_layout.addLayout(theme_row)

        color_row = QHBoxLayout()
        color_label = QLabel("Change Color")
        color_label.setFixedWidth(appearance_label_width)
        color_row.addWidget(color_label)
        self.primary_color = self._color_button("Primary", self.config.theme.primary)
        self.primary_color.clicked.connect(lambda: self.choose_color("primary"))
        self.bg_color = self._color_button("Background", self.config.theme.background)
        self.bg_color.clicked.connect(lambda: self.choose_color("background"))
        self.panel_color = self._color_button("Panel", self.config.theme.panel)
        self.panel_color.clicked.connect(lambda: self.choose_color("panel"))
        for button in (self.primary_color, self.bg_color, self.panel_color):
            color_row.addWidget(button)
        color_row.addStretch()
        appearance_layout.addLayout(color_row)

        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        font_label = QLabel("Font Size")
        font_label.setFixedWidth(appearance_label_width)
        font_layout.addWidget(font_label)
        self.font_size_buttons: dict[int, QPushButton] = {}
        for size in (9, 10, 11, 12, 13, 14):
            button = QPushButton(str(size))
            button.setCheckable(True)
            button.setFixedWidth(42)
            button.clicked.connect(lambda _, point_size=size: self.set_font_size(point_size))
            self.font_size_buttons[size] = button
            font_layout.addWidget(button)
        font_layout.addStretch()
        appearance_layout.addWidget(font_row)

        reset_appearance_button = QPushButton("Reset Appearance")
        reset_appearance_button.clicked.connect(self.reset_appearance)
        reset_row = QHBoxLayout()
        reset_row.addWidget(reset_appearance_button)
        reset_row.addStretch()
        appearance_layout.addLayout(reset_row)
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

    def _color_button(self, label: str, color: str) -> QPushButton:
        button = QPushButton(label)
        button.setToolTip(color)
        button.setMinimumWidth(120)
        button.setProperty("colorLabel", label)
        button.setStyleSheet(f"background: {color}; color: {self._button_text_color(color)};")
        return button

    @staticmethod
    def _button_text_color(color: str) -> str:
        try:
            value = color.lstrip("#")
            red = int(value[0:2], 16)
            green = int(value[2:4], 16)
            blue = int(value[4:6], 16)
        except Exception:
            return "#ffffff"
        return "#000000" if (red * 299 + green * 587 + blue * 114) / 1000 > 150 else "#ffffff"

    def apply_theme(self) -> None:
        was_maximized = self.isMaximized()
        previous_geometry = self.geometry()
        self.config.app_scale = 1.15
        scale = 1.15
        font_px = max(8, int(self.config.font_size * scale))
        theme = self.config.theme
        border_color = "#c9c9c9" if self.config.theme_mode == "light" else "#454545"
        disabled_background = "#dddddd" if self.config.theme_mode == "light" else "#3a3a3a"
        disabled_text = "#7a7a7a" if self.config.theme_mode == "light" else "#8a8a8a"
        alternate_row = "#f7f7f7" if self.config.theme_mode == "light" else "#3a3a3a"
        grid_color = "#d0d0d0" if self.config.theme_mode == "light" else "#363636"
        footer_text = "#6f6f6f" if self.config.theme_mode == "light" else "#b8b8b8"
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
                border: 1px solid {border_color};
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
                border: 1px solid {border_color};
                padding: {int(6 * scale)}px {int(10 * scale)}px;
            }}
            QPushButton:hover {{ background: {theme.hover}; color: white; }}
            QPushButton:disabled {{
                background: {disabled_background};
                color: {disabled_text};
                border: 1px solid {border_color};
                font-weight: 400;
            }}
            QPushButton:checked {{
                background: {theme.primary};
                color: white;
                border: 1px solid {theme.hover};
                font-weight: 600;
            }}
            QPushButton[variant="primary"] {{
                background: {theme.primary};
                color: white;
                border: 1px solid {theme.hover};
                font-weight: 600;
            }}
            QPushButton[variant="primary"]:hover {{ background: {theme.hover}; }}
            QPushButton[variant="primary"]:disabled {{
                background: {disabled_background};
                color: {disabled_text};
                border: 1px solid {border_color};
                font-weight: 400;
            }}
            QTabWidget::pane {{
                border: 1px solid {border_color};
                top: -1px;
            }}
            QTabBar::tab {{
                background: {theme.panel};
                color: {theme.accent};
                border: 1px solid {border_color};
                padding: 6px 14px;
                min-width: 72px;
            }}
            QTabBar::tab:selected {{
                background: {theme.primary};
                color: white;
                border: 1px solid {theme.hover};
                font-weight: 600;
            }}
            QTabBar::tab:!selected:hover {{
                background: {theme.hover};
                color: white;
            }}
            QHeaderView::section {{
                background: {theme.background};
                color: {theme.accent};
                padding: 7px;
                border: 0;
            }}
            QTableView {{
                alternate-background-color: {alternate_row};
                gridline-color: {grid_color};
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
                border: 1px solid {border_color};
                height: 10px;
            }}
            QProgressBar::chunk {{
                background: {theme.primary};
            }}
            QStatusBar {{
                background: {theme.background};
                color: {footer_text};
                min-height: 28px;
                max-height: 30px;
                font-size: 10pt;
            }}
            QStatusBar QLabel {{
                background: transparent;
                color: {footer_text};
                font-size: 10pt;
            }}
            QScrollBar:horizontal {{
                background: {theme.panel};
                height: 17px;
                margin: 0;
                border: 1px solid {border_color};
            }}
            QScrollBar:vertical {{
                background: {theme.panel};
                width: 17px;
                margin: 0;
                border: 1px solid {border_color};
            }}
            QScrollBar::handle:horizontal, QScrollBar::handle:vertical {{
                background: {theme.primary};
                border-radius: 5px;
                min-width: 36px;
                min-height: 36px;
            }}
            QScrollBar::handle:horizontal:hover, QScrollBar::handle:vertical:hover {{
                background: {theme.hover};
            }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                width: 0;
                height: 0;
                border: 0;
            }}
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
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

    def on_theme_mode_changed(self, checked: bool) -> None:
        self.set_theme_mode("light" if checked else "dark")

    def set_theme_mode(self, mode: str) -> None:
        self.config.theme_mode = "light" if mode == "light" else "dark"
        self.apply_theme_mode_palette()
        self.update_appearance_controls()
        self.config.save()
        self.apply_theme()

    def apply_theme_mode_palette(self) -> None:
        self.config.theme.primary = "#c73c23"
        self.config.theme.hover = "#e85f4a"
        if self.config.theme_mode == "light":
            self.config.theme.background = "#ffffff"
            self.config.theme.panel = "#f1f1f1"
            self.config.theme.accent = "#000000"
        else:
            self.config.theme.background = "#1f1f1f"
            self.config.theme.panel = "#2d2d2d"
            self.config.theme.accent = "#ffffff"

    def update_appearance_controls(self) -> None:
        color_controls = [
            (self.primary_color, "primary", "Primary"),
            (self.bg_color, "background", "Background"),
            (self.panel_color, "panel", "Panel"),
        ]
        for button, target, label in color_controls:
            color = getattr(self.config.theme, target)
            button.setText(label)
            button.setToolTip(color)
            button.setStyleSheet(f"background: {color}; color: {self._button_text_color(color)};")
        if hasattr(self, "dark_theme_button") and hasattr(self, "light_theme_button"):
            self.dark_theme_button.blockSignals(True)
            self.light_theme_button.blockSignals(True)
            self.dark_theme_button.setChecked(self.config.theme_mode == "dark")
            self.light_theme_button.setChecked(self.config.theme_mode == "light")
            self.dark_theme_button.blockSignals(False)
            self.light_theme_button.blockSignals(False)
        if hasattr(self, "font_size_buttons"):
            for size, button in self.font_size_buttons.items():
                button.setChecked(size == self.config.font_size)

    def on_scale_changed(self, value: int) -> None:
        self.config.app_scale = 1.15
        self.config.save()
        self.apply_theme()

    def reset_scale(self) -> None:
        self.config.app_scale = 1.15
        self.config.save()
        self.apply_theme()

    def reset_appearance(self) -> None:
        self.config.theme_mode = "dark"
        self.config.theme = type(self.config.theme)()
        self.config.app_scale = 1.15
        self.config.font_family = "Segoe UI"
        self.config.font_size = 12
        self.update_appearance_controls()
        self.config.save()
        self.apply_theme()

    def adjust_font_size(self, delta: int) -> None:
        self.set_font_size(self.config.font_size + delta)

    def set_font_size(self, value: int) -> None:
        value = max(9, min(14, value))
        self.config.font_size = value
        self.update_appearance_controls()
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
        if key == "folder_path":
            button_holder = self._cad_folder_widget(self.part.get(key), button_label)
        else:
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

    def _cad_folder_widget(self, path: str | None, button_label: str) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)

        open_button = QPushButton(button_label if path else "Not Found")
        open_button.setEnabled(bool(path))
        if path:
            open_button.clicked.connect(lambda _, p=path: open_local_path(p))
            open_button.setToolTip(path)
        layout.addWidget(open_button)

        files_button = QPushButton("CAD/GD&&T Files")
        files_button.setEnabled(bool(path and Path(path).is_dir()))
        menu = QMenu(files_button)
        files_button.setMenu(menu)
        if path:
            menu.aboutToShow.connect(lambda p=path, m=menu: self._populate_cad_file_menu(m, p))
        layout.addWidget(files_button)
        layout.addStretch()
        return row

    def _populate_cad_file_menu(self, menu: QMenu, folder_path: str) -> None:
        menu.clear()
        root = Path(folder_path)
        if not root.is_dir():
            menu.addAction("Folder not found").setEnabled(False)
            return

        grouped_files: dict[str, list[Path]] = {}
        try:
            for file_path in root.rglob("*"):
                if not file_path.is_file():
                    continue
                try:
                    relative_parent = file_path.parent.relative_to(root)
                except ValueError:
                    relative_parent = Path()
                group_name = "Current Folder" if str(relative_parent) == "." else str(relative_parent)
                grouped_files.setdefault(group_name, []).append(file_path)
        except OSError as exc:
            menu.addAction(f"Unable to read folder: {exc}").setEnabled(False)
            return

        if not grouped_files:
            menu.addAction("No files found").setEnabled(False)
            return

        for group_name in sorted(grouped_files, key=lambda value: (value != "Current Folder", value.lower())):
            group_menu = menu.addMenu(group_name)
            for file_path in sorted(grouped_files[group_name], key=lambda value: value.name.lower()):
                action = QAction(file_path.name, group_menu)
                action.setToolTip(str(file_path))
                action.triggered.connect(lambda _, p=str(file_path): open_local_path(p))
                group_menu.addAction(action)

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

