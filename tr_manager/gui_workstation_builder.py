"""Workstation widget construction."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .format_t8k_t6k import TR6S_PADS, TR8S_PADS
from .library import UI_FILTER_CATEGORIES
from .qt_components import LibraryTableModel, PadButton, SampleWaveform


class WorkstationBuilderMixin:
    def _build_workstation(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget()
        header.setObjectName("workstationHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 8, 16, 8)
        header_layout.setSpacing(12)

        title = QLabel("TR-8S / TR-6S KIT - SAMPLE MANAGER")
        title.setObjectName("appTitle")
        header_layout.addWidget(title)

        self.machine_combo = QComboBox()
        self.machine_combo.setFixedWidth(88)
        self.machine_combo.addItems(["TR-8S", "TR-6S"])
        self.machine_combo.setCurrentText(self.kit.machine)
        self.machine_combo.setAccessibleName("Target machine")
        self.machine_combo.setToolTip(
            "Convert the current kit and pattern to the selected machine"
        )
        self.machine_combo.currentTextChanged.connect(self.change_machine)
        header_layout.addWidget(self.machine_combo)

        self.kit_name = QLineEdit(self.kit.name)
        self.kit_name.setMaxLength(16)
        self.kit_name.setMaximumWidth(180)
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
        pads_layout.setContentsMargins(12, 6, 12, 6)
        self.pads_layout = pads_layout
        pads_layout.setSpacing(6)
        pads_layout.setAlignment(Qt.AlignLeft)
        defs = TR6S_PADS if self.kit.machine == "TR-6S" else TR8S_PADS
        self.pad_buttons = []
        for i, pad in enumerate(defs):
            button = PadButton(pad[0], pad[1], i)
            button.clicked.connect(
                lambda checked=False, index=i: self.select_pad(index)
            )
            button.loadRequested.connect(
                lambda index, pad_index=i: self.load_pad(pad_index)
            )
            pads_layout.addWidget(button, 0, i)
            self.pad_buttons.append(button)
        pads_scroll = QScrollArea()
        pads_scroll.setObjectName("padsScroll")
        pads_scroll.setWidgetResizable(True)
        pads_scroll.setFixedHeight(114)
        pads_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        pads_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        pads_scroll.setWidget(pads_widget)
        layout.addWidget(pads_scroll)

        main = QHBoxLayout()
        main.setContentsMargins(16, 10, 16, 10)
        main.setSpacing(16)

        editor = QWidget()
        self.editor_panel = editor
        editor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(6)

        editor_header = QHBoxLayout()
        identity = QVBoxLayout()
        identity.setSpacing(1)
        self.selected_pad_label = QLabel("PAD 1: BD (Bass Drum)")
        self.selected_pad_label.setObjectName("sectionTitle")
        self.selected_pad_label.setMinimumWidth(150)
        self.sample_name_label = QLabel("No sample loaded")
        self.sample_name_label.setObjectName("sampleName")
        self.sample_name_label.setMinimumWidth(190)
        identity.addWidget(self.selected_pad_label)
        identity.addWidget(self.sample_name_label)
        editor_header.addLayout(identity)
        editor_header.addStretch()

        clear_btn = QPushButton("Clear Selected Pad")
        clear_btn.clicked.connect(self.clear_selected_pad)
        preview_btn = QPushButton("Preview")
        preview_btn.clicked.connect(self.preview_selected_pad)
        editor_header.addWidget(clear_btn)
        editor_header.addWidget(preview_btn)
        self.clear_pad_button = clear_btn
        self.pad_preview_button = preview_btn
        editor_layout.addLayout(editor_header)

        self.waveform = SampleWaveform()
        self.waveform.setObjectName("waveform")
        self.waveform.setMaximumWidth(760)
        self.waveform.setToolTip(
            "Drag the trim markers. A/B buttons audition without modifying the pad."
        )
        self.waveform.selectionChanged.connect(self._waveform_selection_changed)
        waveform_wrapper = QWidget()
        self.waveform_wrapper = waveform_wrapper
        waveform_wrapper.setFixedHeight(150)
        waveform_wrapper_layout = QHBoxLayout(waveform_wrapper)
        waveform_wrapper_layout.setContentsMargins(12, 0, 12, 0)
        waveform_wrapper_layout.setSpacing(0)
        waveform_wrapper_layout.addWidget(self.waveform, alignment=Qt.AlignHCenter)
        editor_layout.insertWidget(1, waveform_wrapper, 0)

        dsp_container = QWidget()
        dsp_container.setObjectName("controlPanel")
        dsp_container_layout = QVBoxLayout(dsp_container)
        dsp_container_layout.setContentsMargins(10, 8, 10, 8)
        dsp_container_layout.setSpacing(6)
        dsp = QGridLayout()
        dsp.setContentsMargins(0, 0, 0, 0)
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
        apply_dsp = QPushButton("Apply DSP")
        apply_dsp.clicked.connect(self.apply_dsp)
        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        for button in (
            ab_original,
            ab_processed,
            reset_dsp,
            reset_trim,
            apply_trim,
        ):
            action_row.addWidget(button)
        action_row.addStretch(1)
        action_row.addWidget(apply_dsp)
        apply_dsp.setObjectName("primaryButton")
        dsp_container_layout.addLayout(dsp)
        dsp_container_layout.addLayout(action_row)
        self.reset_trim_button = reset_trim
        self.apply_trim_button = apply_trim
        self.ab_original_button = ab_original
        self.ab_processed_button = ab_processed
        self.reset_dsp_button = reset_dsp
        self.apply_dsp_button = apply_dsp
        dsp_widget = dsp_container
        dsp_widget.setFixedHeight(176)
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
        editor_scroll = QScrollArea()
        self.editor_scroll = editor_scroll
        editor_scroll.setObjectName("editorScroll")
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setFrameShape(QScrollArea.NoFrame)
        editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        editor_scroll.setWidget(editor)
        main.addWidget(editor_scroll, 55)

        library = QWidget()
        library.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        library_layout = QVBoxLayout(library)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.setSpacing(6)

        library_header = QHBoxLayout()
        library_title = QLabel("SAMPLE LIBRARY")
        library_title.setObjectName("sectionTitle")
        library_header.addWidget(library_title)
        self.library_count_label = QLabel("0 items")
        self.library_count_label.setObjectName("sampleName")
        library_header.addWidget(self.library_count_label)
        library_header.addStretch()
        refresh = QPushButton("Refresh")
        refresh.setToolTip("Scan the selected folder and add only newly discovered files")
        refresh.clicked.connect(self.refresh_library)
        add_folder = QPushButton("Choose Folder")
        add_folder.clicked.connect(self.add_library_folder)
        clear_library = QPushButton("Clear")
        clear_library.setToolTip(
            "Clear the library window without changing the selected folder"
        )
        clear_library.clicked.connect(self.clear_library_view)
        library_header.addWidget(refresh)
        library_header.addWidget(add_folder)
        library_header.addWidget(clear_library)
        library_layout.addLayout(library_header)

        self.library_scan_label = QLabel()
        self.library_scan_label.setWordWrap(True)
        self.library_scan_label.hide()
        library_layout.addWidget(self.library_scan_label)
        self.library_scan_progress = QProgressBar()
        self.library_scan_progress.setAccessibleName("Library indexing progress")
        self.library_scan_progress.hide()
        self.library_cancel_button = QPushButton("Cancel Indexing")
        self.library_cancel_button.clicked.connect(self.cancel_library_scan)
        self.library_cancel_button.hide()
        scan_controls = QHBoxLayout()
        scan_controls.addWidget(self.library_scan_progress, 1)
        scan_controls.addWidget(self.library_cancel_button)
        library_layout.addLayout(scan_controls)

        self.library_search = QLineEdit()
        self.library_search.setPlaceholderText("Search library")
        self.library_search.setAccessibleName("Search sample library")
        self.library_filter_timer = QTimer(self)
        self.library_filter_timer.setSingleShot(True)
        self.library_filter_timer.setInterval(150)
        self.library_filter_timer.timeout.connect(self.filter_library)
        self.library_search.textChanged.connect(
            lambda: self.library_filter_timer.start()
        )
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

        self.library_list = QTableView()
        self.library_model = LibraryTableModel(self.library_list)
        self.library_list.setModel(self.library_model)
        self.library_list.setAccessibleName("Sample and kit library")
        self.library_list.setSelectionBehavior(QTableView.SelectRows)
        self.library_list.setSelectionMode(QTableView.SingleSelection)
        self.library_list.setEditTriggers(QTableView.NoEditTriggers)
        self.library_list.verticalHeader().setVisible(False)
        self.library_list.setAlternatingRowColors(True)
        self.library_list.setSortingEnabled(True)
        self.library_list.sortByColumn(0, Qt.AscendingOrder)
        for column, width in enumerate((220, 92, 72, 58)):
            self.library_list.setColumnWidth(column, width)
        self.library_list.horizontalHeader().setStretchLastSection(True)
        self.library_list.selectionModel().currentChanged.connect(
            self._library_current_changed
        )
        self.library_list.clicked.connect(self.preview_library_waveform)
        self.library_list.doubleClicked.connect(self.load_library_item)
        library_layout.addWidget(self.library_list, 1)

        library_actions = QHBoxLayout()
        fill_btn = QPushButton("Fill Empty Pads")
        fill_btn.clicked.connect(self.fill_empty_pads)
        preview_library = QPushButton("Preview")
        preview_library.clicked.connect(self.preview_library_selection)
        load_library = QPushButton("Load to Pad")
        load_library.clicked.connect(self.load_library_selection)
        self.fill_library_button = fill_btn
        self.preview_library_button = preview_library
        self.load_library_button = load_library
        library_actions.addWidget(fill_btn)
        library_actions.addStretch()
        library_actions.addWidget(preview_library)
        library_actions.addWidget(load_library)
        library_layout.addLayout(library_actions)
        main.addWidget(library, 45)

        layout.addLayout(main, 1)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(16, 4, 16, 12)
        bottom.setSpacing(8)
        open_kit_bottom = QPushButton("Open .t8k / .t6k...")
        open_kit_bottom.clicked.connect(self.open_kit)
        save_kit_bottom = QPushButton("Save .t8k / .t6k...")
        save_kit_bottom.clicked.connect(self.save_kit)
        convert_btn = QPushButton("Convert Kit...")
        convert_btn.clicked.connect(self.convert_kit)
        self.save_kit_bottom_button = save_kit_bottom
        self.convert_kit_bottom_button = convert_btn
        bottom.addWidget(open_kit_bottom)
        bottom.addWidget(save_kit_bottom)
        bottom.addWidget(convert_btn)
        bottom.addStretch()
        usb_btn = QPushButton("Send Kit via USB...")
        usb_btn.setObjectName("usbButton")
        usb_btn.clicked.connect(lambda: self.main_tabs.setCurrentIndex(2))
        manager_btn = QPushButton("USB Hardware Manager...")
        manager_btn.clicked.connect(lambda: self.main_tabs.setCurrentIndex(2))
        self.send_usb_button = usb_btn
        bottom.addWidget(usb_btn)
        bottom.addWidget(manager_btn)
        layout.addLayout(bottom)

        self._refresh_pad_buttons()
        return page
