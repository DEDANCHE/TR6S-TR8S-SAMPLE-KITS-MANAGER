"""PySide6 graphical interface for the TR-8S/TR-6S Sample & Kits Manager.

This is the single Qt entry point for the application.
"""

from __future__ import annotations

import os
import sys
from dataclasses import replace
from typing import Optional

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAction, QColor, QBrush, QKeySequence
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFileDialog,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMessageBox,
        QSlider,
        QPushButton,
        QSizePolicy,
        QSpinBox,
        QStatusBar,
        QTabWidget,
        QTableWidget,
        QTableWidgetItem,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:
    raise RuntimeError("PySide6 is required for the Qt interface") from exc

import numpy as np

from .audio import (
    STANDARD_RATE,
    AudioPreviewPlayer,
    SampleEditParams,
    load_audio_file,
    process_sample_audio,
)
from .diagnostics import diagnostics_summary, get_diagnostics_dir, log_exception
from .format_t8k_t6k import (
    COLORS,
    CATEGORIES,
    KitData,
    PadSlot,
    TR6S_PADS,
    TR8S_PADS,
)
from .format_t8p_t6p import (
    PatternData,
    VARIATION_IDS,
)
from .library import (
    LibraryItem,
    UI_FILTER_CATEGORIES,
)
from .usb_midi import list_midi_ports
from .services import (
    KitService,
    LibraryService,
    PatternService,
    SettingsService,
    UsbService,
)
from .app_state import ProjectState
from .qt_components import (
    LibraryScanWorker,
    PadButton,
    SampleWaveform,
    UsbTransferWorker,
)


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


GUI_THEMES = {
    "ASCII Dark": {
        "window": "#111318",
        "panel": "#171B24",
        "header": "#252A34",
        "control": "#252A34",
        "control_hover": "#343B49",
        "border": "#454C5A",
        "text": "#F2F4F8",
        "muted": "#AAB3C2",
        "accent": "#FF7A1A",
        "signal": "#00E5A8",
    },
    "TR-8S Machine": {
        "window": "#15171A",
        "panel": "#202326",
        "header": "#2B2E32",
        "control": "#34373B",
        "control_hover": "#45494E",
        "border": "#646A70",
        "text": "#F4F1E8",
        "muted": "#BBBDB8",
        "accent": "#FF4B1F",
        "signal": "#FFB000",
    },
    "TR-6S Machine": {
        "window": "#12171C",
        "panel": "#1B252C",
        "header": "#26343C",
        "control": "#2C3B44",
        "control_hover": "#3B4E58",
        "border": "#566B76",
        "text": "#F5F7F8",
        "muted": "#BAC7CC",
        "accent": "#00AFCB",
        "signal": "#FF6A45",
    },
}

HARDWARE_PAD_COLORS = [
    "#FF2538", "#FF7900", "#FFD400", "#A5FF00",
    "#00C864", "#00CBE6", "#67B7FF", "#3568FF",
    "#8747FF", "#E000FF", "#FF55A5", "#F5F7F8",
]


def hardware_pad_color(color_index: int, fallback: int = 0) -> str:
    index = max(0, min(11, int(color_index if color_index is not None else fallback)))
    return HARDWARE_PAD_COLORS[index]


def hardware_pan_text(pan: int) -> str:
    pan = max(0, min(127, int(pan)))
    if pan < 64:
        return f"L{64 - pan}"
    if pan > 64:
        return f"R{pan - 64}"
    return "C"


class TRQtMainWindow(QMainWindow):
    def __init__(self, initial_file: Optional[str] = None) -> None:
        super().__init__()
        self.setWindowTitle("Roland TR-8S & TR-6S Sample & Kits Manager")
        self.resize(1280, 820)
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
        self.library_worker: Optional[LibraryScanWorker] = None
        self.usb_worker: Optional[UsbTransferWorker] = None
        self._qt_ab_source: Optional[np.ndarray] = None
        self._qt_ab_params = SampleEditParams()
        self.preview_player = AudioPreviewPlayer()
        self._waveform_sources: dict[int, tuple[np.ndarray, int]] = {}
        self._previewed_waveform_path: Optional[str] = None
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

    def _build_menu(self) -> None:
        menu = self.menuBar()
        file_menu = menu.addMenu("&File")
        file_menu.addAction(self._action("New Kit", "Ctrl+N", self.new_kit))
        file_menu.addAction(self._action("Open Kit", "Ctrl+O", self.open_kit))
        file_menu.addAction(self._action("Save Kit", "Ctrl+S", self.save_kit))
        file_menu.addSeparator()
        file_menu.addAction(self._action("Settings", "Ctrl+,", self.open_settings))

        view_menu = menu.addMenu("&View")
        view_menu.addAction(self._action("Diagnostics", "F1", self.open_diagnostics))
        view_menu.addAction(self._action("Rescan Library", "F5", self.rescan_library))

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
        self.main_tabs = tabs
        self.setCentralWidget(tabs)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("Ready")

    def _build_workstation(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget()
        header.setObjectName("workstationHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 7, 12, 7)
        header_layout.setSpacing(10)

        title = QLabel("TR-8S / TR-6S KIT - SAMPLE MANAGER")
        title.setObjectName("appTitle")
        header_layout.addWidget(title)

        self.machine_combo = QComboBox()
        self.machine_combo.addItems(["TR-8S", "TR-6S"])
        self.machine_combo.setCurrentText(self.kit.machine)
        self.machine_combo.setAccessibleName("Target machine")
        self.machine_combo.currentTextChanged.connect(self.change_machine)
        header_layout.addWidget(self.machine_combo)

        self.kit_name = QLineEdit(self.kit.name)
        self.kit_name.setMaxLength(16)
        self.kit_name.setAccessibleName("Kit name")
        self.kit_name.textChanged.connect(self._kit_name_changed)
        header_layout.addWidget(QLabel("Kit Name"))
        header_layout.addWidget(self.kit_name)
        header_layout.addStretch()

        self.memory_label = QLabel("Samples: 0/11  ·  Memory: 0 KB")
        self.memory_label.setObjectName("memoryLabel")
        header_layout.addWidget(self.memory_label)
        layout.addWidget(header)

        pads_widget = QWidget()
        pads_widget.setObjectName("padsSection")
        pads_widget.setFixedHeight(112)
        pads_layout = QGridLayout(pads_widget)
        pads_layout.setContentsMargins(12, 8, 12, 8)
        self.pads_layout = pads_layout
        pads_layout.setSpacing(6)
        pads_layout.setAlignment(Qt.AlignLeft)
        defs = TR6S_PADS if self.kit.machine == "TR-6S" else TR8S_PADS
        self.pad_buttons = []
        for i, pad in enumerate(defs):
            button = PadButton(pad[0], pad[1], i)
            button.clicked.connect(lambda checked=False, index=i: self.select_pad(index))
            button.loadRequested.connect(
                lambda index, pad_index=i: self.load_pad(pad_index)
            )
            pads_layout.addWidget(button, 0, i)
            self.pad_buttons.append(button)
        layout.addWidget(pads_widget)

        main = QHBoxLayout()
        main.setContentsMargins(12, 8, 12, 8)
        main.setSpacing(12)

        editor = QWidget()
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(6)

        editor_header = QHBoxLayout()
        self.selected_pad_label = QLabel("PAD 1: BD (Bass Drum)")
        self.selected_pad_label.setObjectName("sectionTitle")
        editor_header.addWidget(self.selected_pad_label)
        self.sample_name_label = QLabel("No sample loaded")
        self.sample_name_label.setObjectName("sampleName")
        editor_header.addWidget(self.sample_name_label)
        editor_header.addStretch()

        open_btn = QPushButton("Open Kit")
        open_btn.clicked.connect(self.open_kit)
        save_btn = QPushButton("Save Kit")
        save_btn.clicked.connect(self.save_kit)
        clear_btn = QPushButton("Clear Selected Pad")
        clear_btn.clicked.connect(self.clear_selected_pad)
        preview_btn = QPushButton("Preview")
        preview_btn.clicked.connect(self.preview_selected_pad)
        editor_header.addWidget(open_btn)
        editor_header.addWidget(save_btn)
        editor_header.addWidget(clear_btn)
        editor_header.addWidget(preview_btn)
        editor_layout.addLayout(editor_header)

        self.waveform = SampleWaveform()
        self.waveform.setObjectName("waveform")
        self.waveform.setMaximumWidth(760)
        self.waveform.selectionChanged.connect(self._waveform_selection_changed)
        waveform_wrapper = QWidget()
        waveform_wrapper.setFixedHeight(150)
        waveform_wrapper_layout = QHBoxLayout(waveform_wrapper)
        waveform_wrapper_layout.setContentsMargins(12, 0, 12, 0)
        waveform_wrapper_layout.setSpacing(0)
        waveform_wrapper_layout.addWidget(self.waveform, alignment=Qt.AlignHCenter)
        editor_layout.insertWidget(1, waveform_wrapper, 0)

        dsp = QGridLayout()
        dsp.setContentsMargins(12, 4, 12, 0)
        dsp.setHorizontalSpacing(8)
        dsp.setVerticalSpacing(5)
        self.qt_mono = QCheckBox("Mono")
        self.qt_normalize = QCheckBox("Normalize")
        self.qt_fit = QCheckBox("Fit 1 block")
        self.qt_reverse = QCheckBox("Reverse")
        for control in (self.qt_mono, self.qt_normalize, self.qt_fit, self.qt_reverse):
            control.setAccessibleName(control.text())
        dsp.addWidget(self.qt_mono, 0, 0)
        dsp.addWidget(self.qt_normalize, 0, 1)
        dsp.addWidget(self.qt_fit, 0, 2)
        dsp.addWidget(self.qt_reverse, 0, 3)

        dsp.addWidget(QLabel("Pitch"), 0, 4)
        self.qt_pitch = QSpinBox()
        self.qt_pitch.setRange(-12, 12)
        self.qt_pitch.setSuffix(" st")
        self.qt_pitch.setAccessibleName("Pitch shift")
        dsp.addWidget(self.qt_pitch, 0, 5)

        self.qt_trim_start = QSpinBox()
        self.qt_trim_start.setRange(0, 100)
        self.qt_trim_start.setSuffix(" %")
        self.qt_trim_start.setAccessibleName("Trim start")
        self.qt_trim_end = QSpinBox()
        self.qt_trim_end.setRange(0, 100)
        self.qt_trim_end.setValue(100)
        self.qt_trim_end.setSuffix(" %")
        self.qt_trim_end.setAccessibleName("Trim end")
        self.qt_trim_start.valueChanged.connect(
            lambda value: self.waveform.set_markers(
                value / 100.0,
                self.qt_trim_end.value() / 100.0,
            )
        )
        self.qt_trim_end.valueChanged.connect(
            lambda value: self.waveform.set_markers(
                self.qt_trim_start.value() / 100.0,
                value / 100.0,
            )
        )
        self.qt_fade_in = QSpinBox()
        self.qt_fade_in.setRange(0, 500)
        self.qt_fade_in.setSuffix(" ms")
        self.qt_fade_in.setAccessibleName("Fade in")
        self.qt_fade_out = QSpinBox()
        self.qt_fade_out.setRange(0, 2000)
        self.qt_fade_out.setSuffix(" ms")
        self.qt_fade_out.setAccessibleName("Fade out")
        self.qt_hpf = QSpinBox()
        self.qt_hpf.setRange(0, 2000)
        self.qt_hpf.setSuffix(" Hz")
        self.qt_hpf.setAccessibleName("High-pass filter")
        self.qt_lpf = QSpinBox()
        self.qt_lpf.setRange(200, 20000)
        self.qt_lpf.setValue(20000)
        self.qt_lpf.setSuffix(" Hz")
        self.qt_lpf.setAccessibleName("Low-pass filter")
        self.qt_gain = QSpinBox()
        self.qt_gain.setRange(-12, 12)
        self.qt_gain.setSuffix(" dB")
        self.qt_gain.setAccessibleName("Gain")

        dsp.addWidget(QLabel("Trim Start"), 1, 0)
        dsp.addWidget(self.qt_trim_start, 1, 1)
        dsp.addWidget(QLabel("Trim End"), 1, 2)
        dsp.addWidget(self.qt_trim_end, 1, 3)
        dsp.addWidget(QLabel("Fade In"), 1, 4)
        dsp.addWidget(self.qt_fade_in, 1, 5)
        dsp.addWidget(QLabel("Fade Out"), 2, 0)
        dsp.addWidget(self.qt_fade_out, 2, 1)
        dsp.addWidget(QLabel("HPF"), 2, 2)
        dsp.addWidget(self.qt_hpf, 2, 3)
        dsp.addWidget(QLabel("LPF"), 2, 4)
        dsp.addWidget(self.qt_lpf, 2, 5)
        dsp.addWidget(QLabel("Gain"), 3, 0)
        dsp.addWidget(self.qt_gain, 3, 1)

        ab_original = QPushButton("A · Original")
        ab_original.clicked.connect(lambda: self.preview_ab("A"))
        ab_processed = QPushButton("B · Processed")
        ab_processed.clicked.connect(lambda: self.preview_ab("B"))
        reset_dsp = QPushButton("Reset DSP")
        reset_dsp.clicked.connect(self.reset_dsp_controls)
        reset_trim = QPushButton("Reset Trim")
        reset_trim.clicked.connect(self.reset_waveform_trim)
        apply_trim = QPushButton("Apply Trim")
        apply_trim.clicked.connect(self.apply_waveform_trim)
        reset_trim.setMaximumWidth(88)
        apply_trim.setMaximumWidth(88)
        dsp.addWidget(ab_original, 3, 2)
        dsp.addWidget(ab_processed, 3, 3)
        dsp.addWidget(reset_dsp, 3, 4)
        dsp.addWidget(reset_trim, 3, 5)
        dsp.addWidget(apply_trim, 3, 6)
        self.reset_trim_button = reset_trim
        self.apply_trim_button = apply_trim
        dsp.setColumnStretch(6, 1)
        dsp_widget = QWidget()
        dsp_widget.setLayout(dsp)
        dsp_widget.setFixedHeight(118)
        dsp_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.dsp_widget = dsp_widget
        editor_layout.insertWidget(2, dsp_widget, 0)

        def link_slider(spinbox: QSpinBox, name: str) -> QSlider:
            slider = QSlider(Qt.Horizontal)
            slider.setRange(spinbox.minimum(), spinbox.maximum())
            slider.setValue(spinbox.value())
            slider.setAccessibleName(f"{name} slider")
            slider.setMinimumWidth(90)
            spinbox.valueChanged.connect(slider.setValue)
            slider.valueChanged.connect(spinbox.setValue)
            return slider

        slider_grid = QGridLayout()
        slider_grid.setContentsMargins(12, 3, 12, 0)
        slider_grid.setHorizontalSpacing(8)
        slider_grid.setVerticalSpacing(4)
        slider_specs = [
            ("Trim Start", self.qt_trim_start),
            ("Trim End", self.qt_trim_end),
            ("Fade In", self.qt_fade_in),
            ("Fade Out", self.qt_fade_out),
            ("HPF", self.qt_hpf),
            ("LPF", self.qt_lpf),
            ("Pitch", self.qt_pitch),
            ("Gain", self.qt_gain),
        ]
        for i, (name, spinbox) in enumerate(slider_specs):
            row = i // 4
            col = (i % 4) * 2
            slider = link_slider(spinbox, name)
            setattr(self, f"qt_{name.lower().replace(' ', '_')}_slider", slider)
            slider_grid.addWidget(QLabel(name), row, col)
            slider_grid.addWidget(slider, row, col + 1)
        editor_layout.addLayout(slider_grid)
        editor_layout.addStretch(1)
        main.addWidget(editor, 55)

        library = QWidget()
        library_layout = QVBoxLayout(library)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.setSpacing(6)

        library_header = QHBoxLayout()
        library_title = QLabel("SAMPLE LIBRARY")
        library_title.setObjectName("sectionTitle")
        library_header.addWidget(library_title)
        library_header.addStretch()
        rescan = QPushButton("Rescan")
        rescan.clicked.connect(self.rescan_library)
        add_folder = QPushButton("Add Folder")
        add_folder.clicked.connect(self.add_library_folder)
        clear_library = QPushButton("Clear")
        clear_library.setToolTip("Clear the library window without removing configured folders")
        clear_library.clicked.connect(self.clear_library_view)
        library_header.addWidget(rescan)
        library_header.addWidget(add_folder)
        library_header.addWidget(clear_library)
        library_layout.addLayout(library_header)

        self.library_search = QLineEdit()
        self.library_search.setPlaceholderText("Search library")
        self.library_search.setAccessibleName("Search sample library")
        self.library_search.textChanged.connect(self.filter_library)
        library_layout.addWidget(self.library_search)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter"))
        self.library_category = QComboBox()
        self.library_category.addItems(UI_FILTER_CATEGORIES)
        self.library_category.setAccessibleName("Library category filter")
        self.library_category.currentTextChanged.connect(self.filter_library)
        filter_row.addWidget(self.library_category)
        filter_row.addStretch()
        library_layout.addLayout(filter_row)

        self.library_list = QTableWidget()
        self.library_list.setAccessibleName("Sample and kit library")
        self.library_list.setColumnCount(4)
        self.library_list.setHorizontalHeaderLabels(["File / Kit Name", "Category", "Duration", "Type"])
        self.library_list.setSelectionBehavior(QTableWidget.SelectRows)
        self.library_list.setSelectionMode(QTableWidget.SingleSelection)
        self.library_list.setEditTriggers(QTableWidget.NoEditTriggers)
        self.library_list.verticalHeader().setVisible(False)
        self.library_list.setAlternatingRowColors(True)
        self.library_list.setSortingEnabled(True)
        self.library_list.horizontalHeader().setStretchLastSection(True)
        self.library_list.currentCellChanged.connect(
            lambda row, column, previous_row, previous_column:
            self.preview_library_waveform(row)
        )
        self.library_list.itemClicked.connect(
            lambda item: self.preview_library_waveform(item.row())
        )
        self.library_list.itemDoubleClicked.connect(self.load_library_item)
        library_layout.addWidget(self.library_list, 1)

        library_actions = QHBoxLayout()
        fill_btn = QPushButton("Fill Empty Pads")
        fill_btn.clicked.connect(self.fill_empty_pads)
        preview_library = QPushButton("Preview")
        preview_library.clicked.connect(self.preview_library_selection)
        load_library = QPushButton("Load to Pad")
        load_library.clicked.connect(self.load_library_selection)
        library_actions.addWidget(fill_btn)
        library_actions.addStretch()
        library_actions.addWidget(preview_library)
        library_actions.addWidget(load_library)
        library_layout.addLayout(library_actions)
        main.addWidget(library, 45)

        layout.addLayout(main, 1)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(12, 4, 12, 8)
        bottom.setSpacing(8)
        open_kit_bottom = QPushButton("Open .t8k / .t6k...")
        open_kit_bottom.clicked.connect(self.open_kit)
        save_kit_bottom = QPushButton("Save .t8k / .t6k...")
        save_kit_bottom.clicked.connect(self.save_kit)
        convert_btn = QPushButton("Convert Kit...")
        convert_btn.clicked.connect(self.convert_kit)
        bottom.addWidget(open_kit_bottom)
        bottom.addWidget(save_kit_bottom)
        bottom.addWidget(convert_btn)
        bottom.addStretch()
        usb_btn = QPushButton("Send Kit via USB...")
        usb_btn.setObjectName("usbButton")
        usb_btn.clicked.connect(lambda: self.main_tabs.setCurrentIndex(2))
        manager_btn = QPushButton("USB Hardware Manager...")
        manager_btn.clicked.connect(lambda: self.main_tabs.setCurrentIndex(2))
        bottom.addWidget(usb_btn)
        bottom.addWidget(manager_btn)
        layout.addLayout(bottom)

        self._refresh_pad_buttons()
        return page

    def _build_pattern_editor(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        top = QHBoxLayout()
        title = QLabel("PATTERN SEQUENCER")
        title.setObjectName("sectionTitle")
        top.addWidget(title)
        top.addWidget(QLabel("Name"))
        self.pattern_name = QLineEdit(self.pattern.name)
        self.pattern_name.setMaxLength(16)
        self.pattern_name.textChanged.connect(
            lambda text: setattr(self.pattern, "name", text[:16])
        )
        top.addWidget(self.pattern_name)
        top.addWidget(QLabel("BPM"))
        self.pattern_bpm = QSpinBox()
        self.pattern_bpm.setRange(40, 240)
        self.pattern_bpm.setValue(int(self.pattern.bpm))
        self.pattern_bpm.valueChanged.connect(
            lambda value: setattr(self.pattern, "bpm", float(value))
        )
        top.addWidget(self.pattern_bpm)

        top.addWidget(QLabel("Variation"))
        self.pattern_variation = QComboBox()
        self.pattern_variation.addItems(list(VARIATION_IDS))
        self.pattern_variation.setAccessibleName("Pattern variation")
        self.pattern_variation.currentIndexChanged.connect(self._refresh_pattern_table)
        top.addWidget(self.pattern_variation)

        top.addWidget(QLabel("Steps"))
        self.pattern_length = QSpinBox()
        self.pattern_length.setRange(1, 16)
        self.pattern_length.setValue(16)
        self.pattern_length.setAccessibleName("Pattern length")
        self.pattern_length.valueChanged.connect(self._pattern_length_changed)
        top.addWidget(self.pattern_length)

        new_btn = QPushButton("New")
        new_btn.clicked.connect(self.new_pattern)
        open_btn = QPushButton("Open")
        open_btn.clicked.connect(self.open_pattern)
        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self.save_pattern)
        clear_steps = QPushButton("Clear Variation")
        clear_steps.clicked.connect(self.clear_pattern_variation)
        top.addWidget(new_btn)
        top.addWidget(open_btn)
        top.addWidget(save_btn)
        top.addWidget(clear_steps)
        top.addStretch()
        layout.addLayout(top)

        self.pattern_table = QTableWidget()
        self.pattern_table.setAccessibleName("Pattern step grid")
        self.pattern_table.setSelectionBehavior(QTableWidget.SelectItems)
        self.pattern_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.pattern_table.verticalHeader().setVisible(True)
        self.pattern_table.verticalHeader().setDefaultSectionSize(42)
        self.pattern_table.horizontalHeader().setDefaultSectionSize(50)
        self.pattern_table.setAlternatingRowColors(False)
        pads = TR6S_PADS if self.pattern.machine == "TR-6S" else TR8S_PADS
        self.pattern_table.setRowCount(len(pads))
        self.pattern_table.setColumnCount(16)
        self.pattern_table.setVerticalHeaderLabels(
            [f"{pad[0]}  {pad[1]}" for pad in pads]
        )
        self.pattern_table.setHorizontalHeaderLabels([str(i + 1) for i in range(16)])
        for row in range(len(pads)):
            for col in range(16):
                item = QTableWidgetItem("")
                item.setTextAlignment(Qt.AlignCenter)
                item.setToolTip(f"Pad row {row + 1}, step {col + 1}")
                self.pattern_table.setItem(row, col, item)
        self.pattern_table.itemChanged.connect(self._pattern_item_changed)
        self.pattern_table.itemClicked.connect(self._toggle_pattern_step)
        layout.addWidget(self.pattern_table)
        return page

    def _build_usb_panel(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        ports = list_midi_ports()
        layout.addWidget(QLabel("MIDI Inputs: " + (", ".join(ports["inputs"]) or "None")))
        layout.addWidget(QLabel("MIDI Outputs: " + (", ".join(ports["outputs"]) or "None")))

        slot_layout = QHBoxLayout()
        slot_layout.addWidget(QLabel("Destination Slot"))
        self.usb_slot = QSpinBox()
        self.usb_slot.setRange(1, 128)
        self.usb_slot.setValue(1)
        slot_layout.addWidget(self.usb_slot)
        preflight = QPushButton("Preflight")
        preflight.clicked.connect(self.usb_preflight)
        send = QPushButton("Send Kit")
        send.clicked.connect(self.usb_send)
        cancel = QPushButton("Cancel Transfer")
        cancel.clicked.connect(self.cancel_usb_transfer)
        slot_layout.addWidget(preflight)
        slot_layout.addWidget(send)
        slot_layout.addWidget(cancel)
        slot_layout.addStretch()
        layout.addLayout(slot_layout)

        self.usb_log = QTextEdit()
        self.usb_log.setReadOnly(True)
        self.usb_log.setAccessibleName("USB and diagnostics log")
        layout.addWidget(self.usb_log)

        diag_btn = QPushButton("Open Full Diagnostics")
        diag_btn.clicked.connect(self.open_diagnostics)
        layout.addWidget(diag_btn)
        return page

    def _apply_accessible_theme(self) -> None:
        theme_name = str(self.settings.get("theme", "ASCII Dark"))
        palette = GUI_THEMES.get(theme_name, GUI_THEMES["ASCII Dark"])
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget {{ background: {palette["window"]}; color: {palette["text"]}; font-size: 10pt; }}
            #workstationHeader {{ background: {palette["header"]}; border-bottom: 1px solid {palette["border"]}; }}
            #appTitle {{ color: {palette["text"]}; font-size: 12pt; font-weight: 700; }}
            #memoryLabel {{ color: {palette["signal"]}; font-weight: 700; }}
            #padsSection {{ background: {palette["panel"]}; }}
            #sectionTitle {{ color: {palette["text"]}; font-size: 11pt; font-weight: 700; }}
            #sampleName {{ color: {palette["muted"]}; }}
            #waveform {{ border: 1px solid {palette["border"]}; }}
            QPushButton {{ background: {palette["control"]}; border: 1px solid {palette["border"]}; padding: 5px 9px; min-height: 24px; }}
            QPushButton:hover {{ background: {palette["control_hover"]}; border-color: {palette["text"]}; }}
            QPushButton:pressed {{ background: #1B202A; }}
            QPushButton:focus {{ border: 2px solid {palette["accent"]}; }}
            #usbButton {{ background: #9E3023; border: 1px solid #D34B3A; }}
            QLineEdit, QComboBox, QSpinBox, QListWidget, QTableWidget, QTextEdit {{
                background: {palette["panel"]}; color: {palette["text"]}; border: 1px solid {palette["border"]};
            }}
            QTableWidget {{ alternate-background-color: {palette["window"]}; }}
            QTabWidget::pane {{ border: 0; }}
            QTabBar::tab {{
                background: {palette["panel"]}; color: {palette["muted"]}; border: 1px solid {palette["border"]};
                padding: 7px 16px; margin-right: 2px;
            }}
            QTabBar::tab:selected {{ background: {palette["header"]}; color: {palette["text"]}; border-bottom: 2px solid {palette["accent"]}; }}
            QTableWidget::item:selected, QListWidget::item:selected {{
                background: {palette["accent"]}; color: #111111;
            }}
            QHeaderView::section {{ background: {palette["header"]}; color: {palette["text"]}; }}
            """
        )

    def _kit_name_changed(self, text: str) -> None:
        self.kit.name = text[:16]
        self.project_state.kit = self.kit

    def change_machine(self, machine: str) -> None:
        if machine == self.kit.machine:
            return
        self.kit = KitData(machine=machine, name=self.kit.name)
        self.pattern = self.pattern_service.convert(self.pattern, machine)
        defs = TR6S_PADS if machine == "TR-6S" else TR8S_PADS
        if hasattr(self, "pads_layout"):
            for button in getattr(self, "pad_buttons", []):
                self.pads_layout.removeWidget(button)
                button.deleteLater()
            self.pad_buttons = []
            for i, pad in enumerate(defs):
                button = PadButton(pad[0], pad[1], i)
                button.clicked.connect(
                    lambda checked=False, index=i: self.select_pad(index)
                )
                button.loadRequested.connect(
                    lambda index, pad_index=i: self.load_pad(pad_index)
                )
                self.pads_layout.addWidget(button, 0, i)
                self.pad_buttons.append(button)
        self._selected_pad = 0
        self._refresh_pad_buttons()
        self._refresh_pattern_table()
        self.status.showMessage(f"Switched to {machine}")

    def _refresh_pad_buttons(self) -> None:
        defs = TR6S_PADS if self.kit.machine == "TR-6S" else TR8S_PADS
        has_selected_sample = False
        index = self._selected_pad_index()
        if 0 <= index < len(self.kit.slots):
            has_selected_sample = self.kit.slots[index].audio is not None
        dsp_controls = (
            getattr(self, "qt_mono", None),
            getattr(self, "qt_normalize", None),
            getattr(self, "qt_fit", None),
            getattr(self, "qt_reverse", None),
            getattr(self, "qt_pitch", None),
            getattr(self, "qt_trim_start", None),
            getattr(self, "qt_trim_end", None),
            getattr(self, "qt_fade_in", None),
            getattr(self, "qt_fade_out", None),
            getattr(self, "qt_hpf", None),
            getattr(self, "qt_lpf", None),
            getattr(self, "qt_gain", None),
        )
        for control in dsp_controls:
            if control is not None:
                control.setEnabled(has_selected_sample)
        for i, button in enumerate(self.pad_buttons[: len(defs)]):
            slot = self.kit.slots[i] if i < len(self.kit.slots) else PadSlot(pad_id=defs[i][0])
            button.setText(f"{defs[i][0]}\n{slot.name if slot.is_user_sample else '(empty)'}")
            pan_text = hardware_pan_text(slot.pan)
            color_name = COLORS[max(0, min(11, int(slot.color)))]
            category_name = CATEGORIES[max(0, min(len(CATEGORIES) - 1, int(slot.category)))]
            button.setAccessibleDescription(
                f"Pad {i + 1}, {defs[i][1]}, {color_name}, "
                f"Level {slot.level}, Pan {pan_text}, Category {category_name}, "
                f"{'sample loaded' if slot.is_user_sample else 'empty'}"
            )
            button.setToolTip(
                f"{defs[i][0]} — {defs[i][1]}\\n"
                f"LED: {color_name} | Level: {slot.level} | Pan: {pan_text} | Category: {category_name}"
            )
            color = hardware_pad_color(slot.color, defs[i][4])
            selected = i == self._selected_pad_index()
            border = "#F4F6FA" if selected else "#4A5263"
            button.setStyleSheet(
                f"""
                QPushButton {{
                    background: #171C26;
                    border: 2px solid {border};
                    border-top: 5px solid {color};
                    color: #F2F4F8;
                    text-align: left;
                    padding: 7px;
                    font-weight: 700;
                }}
                QPushButton:hover {{ background: #252B38; }}
                """
            )

        loaded_slots = [slot for slot in self.kit.slots[: self.kit.pad_count] if slot.is_user_sample]
        memory_bytes = sum(
            int(slot.audio.nbytes) for slot in loaded_slots if slot.audio is not None
        )
        if hasattr(self, "memory_label"):
            self.memory_label.setText(
                f"Samples: {len(loaded_slots)}/{self.kit.pad_count}  ·  Memory: {memory_bytes // 1024} KB"
            )

        index = self._selected_pad_index()
        if index < len(defs):
            slot = self.kit.slots[index]
            if hasattr(self, "selected_pad_label"):
                pan_text = hardware_pan_text(slot.pan)
                color_name = COLORS[max(0, min(11, int(slot.color)))]
                self.selected_pad_label.setText(
                    f"PAD {index + 1}: {defs[index][0]} ({defs[index][1]})"
                    f"  ·  LED {color_name}  ·  Level {slot.level}  ·  Pan {pan_text}"
                )
            if hasattr(self, "sample_name_label"):
                self.sample_name_label.setText(
                    f"{slot.name}  ·  {slot.category if hasattr(slot, 'category') else 'USER'}"
                    if slot.is_user_sample else "No sample loaded"
                )
            if hasattr(self, "waveform"):
                if slot.audio is not None:
                    self.waveform.set_audio(slot.audio, slot.sample_rate, slot.name)
                    self.waveform.set_markers(0.0, 1.0)
                    self.waveform.setVisible(True)
                    self.reset_trim_button.setVisible(True)
                    self.apply_trim_button.setVisible(True)
                else:
                    self.waveform.clear()
                    self.waveform.setVisible(False)
                    self.reset_trim_button.setVisible(False)
                    self.apply_trim_button.setVisible(False)

    def new_kit(self) -> None:
        self.kit = KitData(machine=self.kit.machine, name="USER KIT")
        self.kit_name.setText("USER KIT")
        self._refresh_pad_buttons()
        self.status.showMessage("New kit created")

    def convert_kit(self) -> None:
        target = "TR-6S" if self.kit.machine == "TR-8S" else "TR-8S"
        try:
            self.kit = self.kit_service.convert(self.kit, target)
            self.machine_combo.blockSignals(True)
            self.machine_combo.setCurrentText(target)
            self.machine_combo.blockSignals(False)
            self.kit_name.setText(self.kit.name)
            self.pattern = self.pattern_service.convert(self.pattern, target)
            self._refresh_pad_buttons()
            self._refresh_pattern_table()
            self.status.showMessage(f"Converted kit to {target}")
        except Exception as exc:
            QMessageBox.critical(self, "Convert Kit Error", str(exc))

    def open_initial_path(self, path: str) -> None:
        if not os.path.exists(path):
            return
        if path.lower().endswith((".t8k", ".t6k")):
            self.open_kit(path)
        elif path.lower().endswith((".t8p", ".t6p")):
            self.open_pattern(path)
        elif os.path.isfile(path):
            self.load_pad(self._selected_pad_index(), path)

    def open_kit(self, path: Optional[str] = None) -> None:
        if isinstance(path, str) and os.path.isfile(path):
            selected = path
        else:
            selected, _ = QFileDialog.getOpenFileName(
                self,
                "Open Kit",
                "",
                "Roland Kits (*.t8k *.t6k)",
            )
            if not selected:
                return
        try:
            self.kit = self.kit_service.open(selected)
            self.kit_name.setText(self.kit.name)
            self.machine_combo.setCurrentText(self.kit.machine)
            self.pattern = self.pattern_service.convert(self.pattern, self.kit.machine)
            self._refresh_pad_buttons()
            self._refresh_pattern_table()
            self.status.showMessage(f"Opened {selected}")
        except Exception as exc:
            QMessageBox.critical(self, "Open Kit Error", str(exc))

    def save_kit(self) -> None:
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Save Kit",
            f"{self.kit.name.replace(' ', '_')}{self.kit.extension}",
            "Roland Kits (*.t8k *.t6k)",
        )
        if not selected:
            return
        if not selected.lower().endswith((".t8k", ".t6k")):
            selected += self.kit.extension
        try:
            self.kit_service.save(selected, self.kit)
            self.status.showMessage(f"Saved {selected}")
        except Exception as exc:
            QMessageBox.critical(self, "Save Kit Error", str(exc))

    def _selected_pad_index(self) -> int:
        return getattr(self, "_selected_pad", 0)

    def select_pad(self, index: int) -> None:
        defs = TR6S_PADS if self.kit.machine == "TR-6S" else TR8S_PADS
        if not 0 <= index < len(defs):
            return
        self._selected_pad = index
        self._refresh_pad_buttons()
        self.status.showMessage(f"Selected pad {defs[index][0]} — use ↥ to load a sample")

    def load_pad(self, index: int, path: Optional[str] = None) -> None:
        self._selected_pad = index
        self._refresh_pad_buttons()
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Load Sample",
                "",
                "Audio (*.wav *.aif *.aiff *.flac)",
            )
            if not path:
                return
        try:
            arr, sr = load_audio_file(path, target_rate=STANDARD_RATE)
            params = SampleEditParams()
            pcm, out_sr = process_sample_audio(arr, sr, params)
            self._qt_ab_source = arr
            self._qt_ab_params = params
            self._waveform_sources[index] = (arr.copy(), sr)
            slot = self.kit.slots[index]
            slot.name = os.path.splitext(os.path.basename(path))[0][:16]
            slot.audio = pcm
            slot.sample_rate = out_sr
            self._refresh_pad_buttons()
            self.waveform.set_markers(0.0, 1.0)
            self.status.showMessage(f"Loaded {slot.name} on {slot.pad_id}")
        except Exception as exc:
            QMessageBox.critical(self, "Audio Load Error", str(exc))

    def preview_selected_pad(self) -> None:
        slot = self.kit.slots[self._selected_pad_index()]
        if slot.audio is None or slot.audio.size == 0:
            self.status.showMessage("Selected pad has no loaded sample")
            return
        index = self._selected_pad_index()
        source = self._waveform_sources.get(index)
        start = self.waveform.start_marker
        end = self.waveform.end_marker
        if source is not None:
            arr, sr = source
            params = SampleEditParams(trim_start=start, trim_end=end)
            pcm, out_sr = process_sample_audio(arr, sr, params)
            self.preview_player.play(pcm, out_sr)
        else:
            self.preview_player.play(slot.audio, slot.sample_rate)
        self.status.showMessage(
            f"Previewing {slot.name or slot.pad_id} "
            f"[{int(start * 100)}–{int(end * 100)}%]"
        )

    def _waveform_selection_changed(self, start: float, end: float) -> None:
        start_pct = int(round(start * 100))
        end_pct = int(round(end * 100))
        self.status.showMessage(f"Trim selection: {start_pct}%–{end_pct}%")
        self.preview_selected_pad()

    def apply_waveform_trim(self) -> None:
        index = self._selected_pad_index()
        slot = self.kit.slots[index]
        source = self._waveform_sources.get(index)
        if slot.audio is None or source is None:
            self.status.showMessage("Load a sample before trimming")
            return
        arr, sr = source
        start_pct = int(round(self.waveform.start_marker * 100))
        end_pct = int(round(self.waveform.end_marker * 100))
        params = SampleEditParams(
            trim_start=self.waveform.start_marker,
            trim_end=self.waveform.end_marker,
        )
        pcm, out_sr = process_sample_audio(arr, sr, params)
        slot.audio = pcm
        slot.sample_rate = out_sr
        self._refresh_pad_buttons()
        self.waveform.set_markers(0.0, 1.0)
        self.status.showMessage(
            f"Trim applied to {slot.name}: {start_pct}–{end_pct}%"
        )

    def reset_waveform_trim(self) -> None:
        index = self._selected_pad_index()
        slot = self.kit.slots[index]
        source = self._waveform_sources.get(index)
        if source is None:
            self.waveform.set_markers(0.0, 1.0)
            self.status.showMessage("No editable sample source")
            return
        arr, sr = source
        pcm, out_sr = process_sample_audio(arr, sr, SampleEditParams())
        slot.audio = pcm
        slot.sample_rate = out_sr
        self._refresh_pad_buttons()
        self.waveform.set_markers(0.0, 1.0)
        self.status.showMessage(f"Trim reset for {slot.name}")

    def clear_selected_pad(self) -> None:
        index = self._selected_pad_index()
        slot = self.kit.slots[index]
        slot.audio = None
        slot.name = ""
        self._waveform_sources.pop(index, None)
        self._qt_ab_source = None
        self._refresh_pad_buttons()
        self.preview_player.stop()
        self.status.showMessage(f"Cleared pad {slot.pad_id}")

    def reset_dsp_controls(self) -> None:
        for control in (
            self.qt_mono,
            self.qt_normalize,
            self.qt_fit,
            self.qt_reverse,
        ):
            control.setChecked(False)
        self.qt_pitch.setValue(0)
        self.qt_trim_start.setValue(0)
        self.qt_trim_end.setValue(100)
        self.qt_fade_in.setValue(0)
        self.qt_fade_out.setValue(0)
        self.qt_hpf.setValue(0)
        self.qt_lpf.setValue(20000)
        self.qt_gain.setValue(0)
        self.preview_ab("A")

    def preview_ab(self, mode: str) -> None:
        if self._qt_ab_source is None:
            self.status.showMessage("Load a sample before applying DSP")
            return
        index = self._selected_pad_index()
        try:
            if mode == "A":
                params = SampleEditParams()
            else:
                params = replace(
                    self._qt_ab_params,
                    trim_start=float(self.qt_trim_start.value()) / 100.0,
                    trim_end=float(self.qt_trim_end.value()) / 100.0,
                    fade_in_ms=float(self.qt_fade_in.value()),
                    fade_out_ms=float(self.qt_fade_out.value()),
                    hpf_hz=float(self.qt_hpf.value()),
                    lpf_hz=float(self.qt_lpf.value()),
                    gain_db=float(self.qt_gain.value()),
                    mono=self.qt_mono.isChecked(),
                    normalize=self.qt_normalize.isChecked(),
                    fit_one_block=self.qt_fit.isChecked(),
                    pitch_semitones=float(self.qt_pitch.value()),
                    reverse=self.qt_reverse.isChecked(),
                )
                self._qt_ab_params = params
            pcm, out_sr = process_sample_audio(
                self._qt_ab_source,
                STANDARD_RATE,
                params,
            )
            slot = self.kit.slots[index]
            slot.audio = pcm
            slot.sample_rate = out_sr
            self._refresh_pad_buttons()
            self.preview_player.play(pcm, out_sr)
            self.status.showMessage(f"DSP preview: {mode}")
        except Exception as exc:
            QMessageBox.critical(self, "DSP Preview Error", str(exc))

    def fill_empty_pads(self) -> None:
        if not self.library_items:
            QMessageBox.information(self, "Fill Empty Pads", "Scan a library folder first.")
            return
        source = next(
            (item for item in self.library_items if not item.is_kit_file),
            None,
        )
        if source is None:
            return
        filled = 0
        for i, slot in enumerate(self.kit.slots[: self.kit.pad_count]):
            if not slot.is_user_sample:
                self.load_pad(i, source.path)
                filled += 1
        self.status.showMessage(f"Filled {filled} empty pad(s)")

    def add_library_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Add Library Folder")
        if not folder:
            return
        roots = list(self.settings.get("library_roots", []))
        if folder not in roots:
            roots.append(folder)
            self.settings["library_roots"] = roots
            self.app_settings = self.settings_service.update(
                self.app_settings,
                {"library_roots": roots},
            )
            self.settings = self.app_settings.to_dict()
        self.rescan_library()

    def clear_library_view(self) -> None:
        self.library_items = []
        self.filter_library()
        self.status.showMessage("Library window cleared")

    def rescan_library(self) -> None:
        roots = [p for p in self.settings.get("library_roots", []) if os.path.exists(p)]
        if not roots:
            self.library_items = []
            self.filter_library()
            self.status.showMessage("Library has no configured folders")
            return
        self.status.showMessage("Scanning library...")
        self.library_worker = LibraryScanWorker(roots)
        self.library_worker.finished_items.connect(self._library_scan_finished)
        self.library_worker.failed.connect(self._library_scan_failed)
        self.library_worker.start()

    def _library_scan_finished(self, items: object) -> None:
        self.library_items = list(items) if isinstance(items, list) else []
        self.filter_library()
        self.status.showMessage(f"Library scan complete: {len(self.library_items)} item(s)")

    def _library_scan_failed(self, exc: object) -> None:
        QMessageBox.critical(self, "Library Scan Error", str(exc))

    def filter_library(self) -> None:
        if not hasattr(self, "library_list"):
            return
        query = self.library_search.text().strip().lower()
        category = (
            self.library_category.currentText()
            if hasattr(self, "library_category")
            else "All"
        )
        self.library_list.setSortingEnabled(False)
        self.library_list.setRowCount(0)
        for item in self.library_items:
            if query and query not in item.name.lower() and query not in item.category_label.lower():
                continue
            if category != "All":
                if category == "Favorites" and "favorite" not in item.tags:
                    continue
                if category == "Kits (.t8k/.t6k)" and not item.is_kit_file:
                    continue
                if category not in ("Favorites", "Kits (.t8k/.t6k)", "Duplicates") and item.category_label != category:
                    continue

            row = self.library_list.rowCount()
            self.library_list.insertRow(row)
            name_item = QTableWidgetItem(item.name)
            name_item.setData(Qt.UserRole, item.path)
            name_item.setToolTip(f"{item.name} [{item.category_label}]")
            category_item = QTableWidgetItem(item.category_label)
            duration_item = QTableWidgetItem(f"{item.duration_sec:.2f}s")
            duration_item.setData(Qt.UserRole, item.duration_sec)
            file_type = "KIT" if item.is_kit_file else os.path.splitext(item.path)[1].upper().lstrip(".")
            type_item = QTableWidgetItem(file_type)
            self.library_list.setItem(row, 0, name_item)
            self.library_list.setItem(row, 1, category_item)
            self.library_list.setItem(row, 2, duration_item)
            self.library_list.setItem(row, 3, type_item)
        self.library_list.resizeColumnsToContents()
        self.library_list.setColumnWidth(0, max(220, self.library_list.columnWidth(0)))
        self.library_list.setSortingEnabled(True)

    def _library_item_path(self, item: QTableWidgetItem) -> Optional[str]:
        if item is None:
            return None
        row = item.row()
        name_item = self.library_list.item(row, 0)
        return name_item.data(Qt.UserRole) if name_item is not None else None

    def load_library_item(self, item: QTableWidgetItem) -> None:
        path = self._library_item_path(item)
        if path:
            if path.lower().endswith((".wav", ".aif", ".aiff", ".flac")):
                self.load_pad(self._selected_pad_index(), path)
            else:
                self.open_initial_path(path)

    def preview_library_selection(self) -> None:
        row = self.library_list.currentRow()
        if row >= 0:
            item = self.library_list.item(row, 0)
            if item is not None:
                self.preview_library_item(item)

    def preview_library_waveform(self, row: int) -> None:
        if row < 0:
            return
        item = self.library_list.item(row, 0)
        path = self._library_item_path(item)
        if not path or not path.lower().endswith((".wav", ".aif", ".aiff", ".flac")):
            return
        if path == getattr(self, "_previewed_waveform_path", None):
            return
        try:
            arr, sr = load_audio_file(path, target_rate=STANDARD_RATE)
            self.waveform.set_audio(arr, sr, os.path.basename(path))
            self.waveform.set_markers(0.0, 1.0)
            self.waveform.setVisible(True)
            if hasattr(self, "reset_trim_button"):
                self.reset_trim_button.setVisible(False)
                self.apply_trim_button.setVisible(False)
            self.sample_name_label.setText(f"WAVEFORM: {os.path.basename(path)}")
            self._previewed_waveform_path = path
            pcm, out_sr = process_sample_audio(arr, sr, SampleEditParams())
            self.preview_player.play(pcm, out_sr)
            self.status.showMessage(
                f"Live waveform + audio preview: {os.path.basename(path)}"
            )
        except Exception as exc:
            self.status.showMessage(f"Waveform preview unavailable: {exc}")

    def load_library_selection(self) -> None:
        row = self.library_list.currentRow()
        if row >= 0:
            item = self.library_list.item(row, 0)
            path = self._library_item_path(item)
            if path:
                if path.lower().endswith((".wav", ".aif", ".aiff", ".flac")):
                    self.load_pad(self._selected_pad_index(), path)
                else:
                    self.open_initial_path(path)

    def preview_library_item(self, item: QTableWidgetItem) -> None:
        path = self._library_item_path(item)
        if not path or not path.lower().endswith((".wav", ".aif", ".aiff", ".flac")):
            return
        if path == getattr(self, "_previewed_library_path", None):
            return
        try:
            arr, sr = load_audio_file(path, target_rate=STANDARD_RATE)
            pcm, out_sr = process_sample_audio(arr, sr, SampleEditParams())
            self.preview_player.play(pcm, out_sr)
            self._previewed_library_path = path
            self.status.showMessage(f"Previewing {os.path.basename(path)}")
        except Exception as exc:
            QMessageBox.critical(self, "Sample Preview Error", str(exc))

    def closeEvent(self, event) -> None:
        self.preview_player.stop()
        super().closeEvent(event)

    def new_pattern(self) -> None:
        machine = self.kit.machine
        self.pattern = PatternData(machine=machine, name="USER PTN")
        self.pattern_name.setText("USER PTN")
        self.pattern_bpm.setValue(120)
        self.pattern_variation.setCurrentIndex(0)
        self.pattern_length.setValue(16)
        self._refresh_pattern_table()
        self.status.showMessage("New pattern created")

    def open_pattern(self, path: Optional[str] = None) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Open Pattern",
                "",
                "TR Patterns (*.t8p *.t6p)",
            )
            if not path:
                return
        try:
            self.pattern = self.pattern_service.open(path)
            self.pattern_name.setText(self.pattern.name)
            self.pattern_bpm.setValue(int(round(self.pattern.bpm)))
            self._refresh_pattern_table()
            self.status.showMessage(f"Opened {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Open Pattern Error", str(exc))

    def save_pattern(self) -> None:
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Save Pattern",
            f"{self.pattern.name.replace(' ', '_')}{self.pattern.extension}",
            "TR Patterns (*.t8p *.t6p)",
        )
        if not selected:
            return
        if not selected.lower().endswith((".t8p", ".t6p")):
            selected += self.pattern.extension
        try:
            self.pattern_service.save(selected, self.pattern)
            self.status.showMessage(f"Saved {selected}")
        except Exception as exc:
            QMessageBox.critical(self, "Save Pattern Error", str(exc))

    def _refresh_pattern_table(self) -> None:
        if not hasattr(self, "pattern_table"):
            return
        pads = TR6S_PADS if self.pattern.machine == "TR-6S" else TR8S_PADS
        self.pattern_table.setRowCount(len(pads))
        self.pattern_table.setVerticalHeaderLabels(
            [f"{pad[0]}  {pad[1]}" for pad in pads]
        )
        variation_index = (
            self.pattern_variation.currentIndex()
            if hasattr(self, "pattern_variation")
            else 0
        )
        variation_index = max(0, min(7, variation_index))
        variation = (
            self.pattern.variations[variation_index]
            if len(self.pattern.variations) > variation_index
            else None
        )
        length = getattr(variation, "length", 16) if variation else 16
        if hasattr(self, "pattern_length") and self.pattern_length.value() != length:
            self.pattern_length.blockSignals(True)
            self.pattern_length.setValue(length)
            self.pattern_length.blockSignals(False)

        for row, pad in enumerate(pads):
            for col in range(16):
                active = False
                step = None
                if variation and pad[0] in variation.tracks and col < len(variation.tracks[pad[0]]):
                    step = variation.tracks[pad[0]][col]
                    active = step.trigger
                item = self.pattern_table.item(row, col)
                if item is None:
                    item = QTableWidgetItem()
                    item.setTextAlignment(Qt.AlignCenter)
                    self.pattern_table.setItem(row, col, item)
                if active:
                    item.setText("◆" if step and step.flam else ("▲" if step and step.accent else "●"))
                else:
                    item.setText("")
                if step is not None:
                    item.setToolTip(
                        f"Pad {pad[0]} | Step {col + 1}\n"
                        f"Velocity {step.velocity} | Accent {'On' if step.accent else 'Off'} | "
                        f"Flam {'On' if step.flam else 'Off'} | "
                        f"Probability {step.probability}% | Sub-step {step.sub_step}"
                    )
                else:
                    item.setToolTip(f"Pad {pad[0]} | Step {col + 1}")
                kit_slot = self.kit.slots[row] if row < len(self.kit.slots) else None
                color = hardware_pad_color(
                    kit_slot.color if kit_slot is not None else pad[4],
                    pad[4],
                )
                if col >= length:
                    item.setBackground(QBrush(QColor("#0D1016")))
                    item.setForeground(QBrush(QColor("#303643")))
                    item.setText("")
                    continue
                if active:
                    item.setBackground(QBrush(QColor(color)))
                    item.setForeground(QBrush(QColor("#FFFFFF")))
                else:
                    beat = col % 4 == 0
                    item.setBackground(QBrush(QColor("#252D3A" if beat else "#171C26")))
                    item.setForeground(QBrush(QColor("#7F899B")))
                item.setTextAlignment(Qt.AlignCenter)

    def _toggle_pattern_step(self, item: QTableWidgetItem) -> None:
        col = item.column()
        if hasattr(self, "pattern_length") and col >= self.pattern_length.value():
            return
        item.setText("●" if not item.text().strip() else "")

    def _pattern_length_changed(self, length: int) -> None:
        if not getattr(self, "pattern", None) or not self.pattern.variations:
            return
        index = self.pattern_variation.currentIndex()
        if 0 <= index < len(self.pattern.variations):
            self.pattern.variations[index].length = length
        self._refresh_pattern_table()

    def clear_pattern_variation(self) -> None:
        if not getattr(self, "pattern", None) or not self.pattern.variations:
            return
        index = self.pattern_variation.currentIndex()
        if not 0 <= index < len(self.pattern.variations):
            return
        variation = self.pattern.variations[index]
        for steps in variation.tracks.values():
            for step in steps:
                step.trigger = False
                step.accent = False
                step.flam = False
        self._refresh_pattern_table()
        self.status.showMessage(f"Cleared variation {VARIATION_IDS[index]}")

    def _pattern_item_changed(self, item: QTableWidgetItem) -> None:
        if not getattr(self, "pattern", None) or not self.pattern.variations:
            return
        pads = TR6S_PADS if self.pattern.machine == "TR-6S" else TR8S_PADS
        row = item.row()
        col = item.column()
        if not (0 <= row < len(pads) and 0 <= col < 16):
            return
        pad_id = pads[row][0]
        variation_index = self.pattern_variation.currentIndex()
        if not 0 <= variation_index < len(self.pattern.variations):
            return
        variation = self.pattern.variations[variation_index]
        if pad_id not in variation.tracks:
            return
        if col < len(variation.tracks[pad_id]):
            variation.tracks[pad_id][col].trigger = bool(item.text().strip())
        self._refresh_pattern_table()

    def usb_preflight(self) -> None:
        slot = self.usb_slot.value() - 1
        try:
            plan = self.usb_service.preflight(self.kit, slot)
            text = (
                f"Machine: {plan['machine']}\n"
                f"Slot: {plan['slot_number']}\n"
                f"New bytes: {plan['new_sample_bytes']:,}\n"
                f"Free bytes: {plan['free_bytes']:,}\n"
                f"Largest contiguous block: {plan['longest_free']:,}\n"
                f"Free tone slots: {plan['free_tones']}\n"
                f"Sufficient memory: {plan['sufficient_memory']}\n"
                f"Sufficient tone slots: {plan['sufficient_tone_slots']}"
            )
            self.usb_log.setPlainText(text)
        except Exception as exc:
            QMessageBox.critical(self, "USB Preflight Error", str(exc))

    def cancel_usb_transfer(self) -> None:
        if self.usb_worker is not None:
            self.usb_worker.cancel()
        self.usb_log.append("USB transfer cancellation requested.")

    def usb_send(self) -> None:
        slot = self.usb_slot.value() - 1
        if bool(self.settings.get("confirm_usb_transfer", True)):
            answer = QMessageBox.question(
                self,
                "Confirm USB Transfer",
                f"Write '{self.kit.name}' to {self.kit.machine} slot {slot + 1}?",
            )
            if answer != QMessageBox.Yes:
                self.usb_log.append("USB transfer cancelled.")
                return

        worker = UsbTransferWorker(self.kit, slot)
        self.usb_worker = worker
        worker.status_changed.connect(lambda message: self.usb_log.append(message))
        worker.progress_changed.connect(
            lambda percent: self.usb_log.append(f"Progress: {percent}%")
        )

        def completed(result: object) -> None:
            self.usb_log.append(
                f"Uploaded: {result['uploaded_samples']} sample(s); "
                f"reused: {result['reused_samples']} sample(s)"
            )

        def failed(exc: BaseException) -> None:
            if isinstance(exc, TRHardwareError) and str(exc) == "USB transfer cancelled.":
                self.usb_log.append("USB transfer cancelled.")
                return
            QMessageBox.critical(self, "USB Transfer Error", str(exc))

        worker.finished_result.connect(completed)
        worker.failed.connect(failed)
        worker.start()

    def open_settings(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Settings")
        dialog.setAccessibleName("Application settings")
        dialog.resize(520, 300)
        layout = QVBoxLayout(dialog)

        layout.addWidget(QLabel("Interface scale"))
        scale = QSpinBox()
        scale.setRange(75, 150)
        scale.setValue(int(self.settings.get("interface_scale", 100)))
        scale.setSuffix("%")
        scale.setAccessibleName("Interface scale percentage")
        layout.addWidget(scale)

        layout.addWidget(QLabel("Theme"))
        theme = QComboBox()
        theme.addItems(list(GUI_THEMES.keys()))
        theme.setCurrentText(str(self.settings.get("theme", "ASCII Dark")))
        theme.setAccessibleName("Interface theme")
        layout.addWidget(theme)

        high_contrast = QCheckBox("High contrast mode")
        high_contrast.setChecked(bool(self.settings.get("high_contrast", False)))
        high_contrast.setAccessibleName("High contrast mode")
        layout.addWidget(high_contrast)

        confirmations = QCheckBox("Confirm USB transfers")
        confirmations.setChecked(bool(self.settings.get("confirm_usb_transfer", True)))
        confirmations.setAccessibleName("Confirm USB transfers")
        layout.addWidget(confirmations)

        auto_rescan = QCheckBox("Rescan library at startup")
        auto_rescan.setChecked(bool(self.settings.get("auto_rescan", True)))
        auto_rescan.setAccessibleName("Rescan library at startup")
        layout.addWidget(auto_rescan)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel
        )
        layout.addWidget(buttons)

        def save() -> None:
            self.settings["interface_scale"] = scale.value()
            self.settings["theme"] = theme.currentText()
            self.settings["high_contrast"] = high_contrast.isChecked()
            self.settings["confirm_usb_transfer"] = confirmations.isChecked()
            self.settings["auto_rescan"] = auto_rescan.isChecked()
            self.app_settings = self.settings_service.update(
                self.app_settings,
                {
                    "interface_scale": scale.value(),
                    "theme": theme.currentText(),
                    "high_contrast": high_contrast.isChecked(),
                    "confirm_usb_transfer": confirmations.isChecked(),
                    "auto_rescan": auto_rescan.isChecked(),
                },
            )
            self.settings = self.app_settings.to_dict()
            scale_factor = scale.value() / 100.0
            font = QApplication.instance().font()
            font.setPointSizeF(max(8.0, 10.0 * scale_factor))
            QApplication.instance().setFont(font)
            if high_contrast.isChecked():
                self.setStyleSheet(
                    """
                    QWidget { background: #000000; color: #FFFFFF; font-size: 12pt; }
                    QPushButton { background: #FFFFFF; color: #000000; border: 2px solid #FFFF00; min-height: 32px; }
                    QPushButton:focus { border: 3px solid #00FFFF; }
                    QLineEdit, QComboBox, QSpinBox, QListWidget, QTableWidget, QTextEdit {
                        background: #000000; color: #FFFFFF; border: 2px solid #FFFFFF;
                    }
                    QTableWidget::item:selected, QListWidget::item:selected {
                        background: #FFFF00; color: #000000;
                    }
                    """
                )
            else:
                self._apply_accessible_theme()
            dialog.accept()
            self.status.showMessage("Qt settings saved")

        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def open_diagnostics(self) -> None:
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Diagnostics")
        log_path = os.path.join(get_diagnostics_dir(), "tr-manager.log")
        log_text = ""
        if os.path.isfile(log_path):
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
                    log_text = handle.read()[-50000:]
            except (OSError, UnicodeDecodeError) as exc:
                log_text = "Log unavailable"
                log_exception("qt_diagnostics_log_read_failed", exc)
        dialog.setText(diagnostics_summary())
        dialog.setDetailedText(log_text or "No log entries")
        dialog.exec()


def launch_qt(initial_file: Optional[str] = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = TRQtMainWindow(initial_file=initial_file)
    window.show()
    return app.exec()
