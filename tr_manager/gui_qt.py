"""PySide6 graphical interface for the TR-8S/TR-6S Sample & Kits Manager.

This is the single Qt entry point for the application.
"""

from __future__ import annotations

import os
import sys

try:
    from PySide6.QtGui import QAction, QIcon, QKeySequence
    from PySide6.QtWidgets import (
        QApplication,
        QFileDialog,
        QMainWindow,
        QStatusBar,
        QTabWidget,
    )
except ImportError as exc:
    raise RuntimeError("PySide6 is required for the Qt interface") from exc

import numpy as np

from .app_state import ProjectState
from .audio import (
    AudioPreviewPlayer,
    SampleEditParams,
    load_audio_file,
)
from .format_t8k_t6k import KitData
from .format_t8p_t6p import PatternData
from .gui_app import AppGuiMixin
from .gui_pattern import PatternGuiMixin
from .gui_theme import (
    GUI_THEMES,
    HARDWARE_PAD_COLORS,
    GuiThemeMixin,
    hardware_pad_color,
    hardware_pan_text,
)
from .gui_usb import UsbGuiMixin
from .gui_workstation import WorkstationGuiMixin
from .library import LibraryItem
from .qt_components import (
    LibraryScanWorker,
    PadButton,
    UsbTransferWorker,
)
from .services import (
    KitService,
    LibraryService,
    PatternService,
    SettingsService,
    UsbService,
)

__all__ = [
    "GUI_THEMES",
    "HARDWARE_PAD_COLORS",
    "QFileDialog",
    "TRQtMainWindow",
    "hardware_pad_color",
    "hardware_pan_text",
    "launch_qt",
    "load_audio_file",
]


def _get_asset_path(filename: str) -> str:
    base_dir = getattr(sys, "_MEIPASS", None)
    if base_dir:
        candidates = (
            os.path.join(base_dir, "tr_manager", "assets", filename),
            os.path.join(base_dir, "assets", filename),
        )
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "assets",
        filename,
    )


class TRQtMainWindow(
    AppGuiMixin,
    WorkstationGuiMixin,
    PatternGuiMixin,
    UsbGuiMixin,
    GuiThemeMixin,
    QMainWindow,
):
    def __init__(self, initial_file: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Roland TR-8S & TR-6S Sample & Kits Manager")
        self.resize(1280, 820)
        self.setMinimumSize(900, 640)
        icon_path = _get_asset_path("tr_manager.png")
        if os.path.isfile(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.settings_service = SettingsService()
        self.app_settings = self.settings_service.load()
        self.settings = self.app_settings.to_dict()
        self.kit_service = KitService()
        self.pattern_service = PatternService()
        self.library_service = LibraryService()
        self.usb_service = UsbService()
        machine = str(self.settings.get("machine", "TR-8S"))
        self.kit = KitData(machine=machine, name="USER KIT")
        self.pattern = PatternData(machine=machine, name="USER PTN")
        self.project_state = ProjectState(
            kit=self.kit,
            pattern=self.pattern,
        )
        self.library_items: list[LibraryItem] = []
        self.pad_buttons: list[PadButton] = []
        self.library_worker: LibraryScanWorker | None = None
        self.usb_worker: UsbTransferWorker | None = None
        self._pending_library_root = ""
        self._qt_ab_source: np.ndarray | None = None
        self._qt_ab_params = SampleEditParams()
        self.preview_player = AudioPreviewPlayer()
        self._waveform_sources: dict[int, tuple[np.ndarray, int]] = {}
        self._pad_dsp_params: dict[int, SampleEditParams] = {}
        self._previewed_waveform_path: str | None = None
        self._waveform_mode = "pad"
        self.setAcceptDrops(True)
        self._build_menu()
        self._build_ui()
        self._apply_accessible_theme()
        scale_factor = int(self.settings.get("interface_scale", 100)) / 100.0
        font = QApplication.instance().font()
        font.setPointSizeF(max(8.0, 10.0 * scale_factor))
        QApplication.instance().setFont(font)
        if bool(self.settings.get("high_contrast", False)):
            self.setStyleSheet(
                """
                QWidget { background: #000000; color: #FFFFFF; font-size: 12pt; }
                QPushButton { background: #FFFFFF; color: #000000; border: 2px solid #FFFF00; min-height: 32px; }
                QPushButton:focus { border: 3px solid #00FFFF; }
                """
            )
        if bool(self.settings.get("auto_rescan", True)):
            self.rescan_library()
        if initial_file:
            self.open_initial_path(initial_file)
        self._update_window_title()

    def _build_menu(self) -> None:
        menu = self.menuBar()
        file_menu = menu.addMenu("&File")
        file_menu.addAction(self._action("New Kit", "Ctrl+N", self.new_kit))
        file_menu.addAction(
            self._action("New Pattern", "Ctrl+Shift+N", self.new_pattern)
        )
        file_menu.addAction(self._action("Open Kit", "Ctrl+O", self.open_kit))
        file_menu.addAction(
            self._action("Open Pattern", "Ctrl+Shift+O", self.open_pattern)
        )
        self.save_kit_action = self._action("Save Kit", "Ctrl+S", self.save_kit)
        self.save_kit_as_action = self._action(
            "Save Kit As...", "Ctrl+Shift+S", self.save_kit_as
        )
        file_menu.addAction(self.save_kit_action)
        file_menu.addAction(self.save_kit_as_action)
        file_menu.addAction(
            self._action("Save Pattern", "Ctrl+Alt+S", self.save_pattern)
        )
        file_menu.addSeparator()
        file_menu.addAction(self._action("Settings", "Ctrl+,", self.open_settings))

        view_menu = menu.addMenu("&View")
        view_menu.addAction(self._action("Diagnostics", "F1", self.open_diagnostics))
        view_menu.addAction(
            self._action("Refresh Library", "F5", self.refresh_library)
        )

    def _action(self, name: str, shortcut: str, callback) -> QAction:
        action = QAction(name, self)
        action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(callback)
        return action

    def _build_ui(self) -> None:
        tabs = QTabWidget()
        tabs.setTabPosition(QTabWidget.North)
        tabs.setAccessibleName("Main application sections")
        tabs.addTab(self._build_workstation(), "Workstation")
        tabs.addTab(self._build_pattern_editor(), "Patterns")
        tabs.addTab(self._build_usb_panel(), "USB / Diagnostics")
        tabs.setObjectName("mainTabs")
        tabs.currentChanged.connect(self._tab_changed)
        self.main_tabs = tabs
        self.setCentralWidget(tabs)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("Ready")
        self._refresh_pad_buttons()
        self._update_library_actions()


def launch_qt(initial_file: str | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = TRQtMainWindow(initial_file=initial_file)
    window.show()
    return app.exec()
