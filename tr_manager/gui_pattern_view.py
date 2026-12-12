"""Pattern sequencer layout and step-grid rendering."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .format_t8k_t6k import TR6S_PADS, TR8S_PADS
from .format_t8p_t6p import MAX_STEPS_PER_VARIATION, VARIATION_IDS
from .gui_theme import GUI_THEMES, hardware_pad_color


class PatternViewMixin:
    def _build_pattern_editor(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("PATTERN SEQUENCER")
        title.setObjectName("sectionTitle")
        top.addWidget(title)
        self.pattern_machine_label = QLabel(self.pattern.machine)
        self.pattern_machine_label.setObjectName("memoryLabel")
        self.pattern_machine_label.setToolTip("Pattern target machine")
        top.addWidget(self.pattern_machine_label)
        new_btn = QPushButton("New")
        new_btn.clicked.connect(self.new_pattern)
        open_btn = QPushButton("Open")
        open_btn.clicked.connect(self.open_pattern)
        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self.save_pattern)
        top.addStretch()
        top.addWidget(new_btn)
        top.addWidget(open_btn)
        top.addWidget(save_btn)
        layout.addLayout(top)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        controls.addWidget(QLabel("Name"))
        self.pattern_name = QLineEdit(self.pattern.name)
        self.pattern_name.setMaxLength(16)
        self.pattern_name.setMaximumWidth(190)
        self.pattern_name.textChanged.connect(self._pattern_name_changed)
        controls.addWidget(self.pattern_name)
        controls.addWidget(QLabel("BPM"))
        self.pattern_bpm = QSpinBox()
        self.pattern_bpm.setRange(40, 240)
        self.pattern_bpm.setFixedWidth(70)
        self.pattern_bpm.setValue(int(self.pattern.bpm))
        self.pattern_bpm.valueChanged.connect(self._pattern_bpm_changed)
        controls.addWidget(self.pattern_bpm)

        controls.addWidget(QLabel("Variation"))
        self.pattern_variation = QComboBox()
        self.pattern_variation.addItems(list(VARIATION_IDS))
        self.pattern_variation.setAccessibleName("Pattern variation")
        self.pattern_variation.currentIndexChanged.connect(self._refresh_pattern_table)
        self.pattern_variation.setFixedWidth(64)
        controls.addWidget(self.pattern_variation)

        controls.addWidget(QLabel("Steps"))
        self.pattern_length = QSpinBox()
        self.pattern_length.setRange(1, MAX_STEPS_PER_VARIATION)
        self.pattern_length.setValue(16)
        self.pattern_length.setAccessibleName("Pattern length")
        self.pattern_length.valueChanged.connect(self._pattern_length_changed)
        self.pattern_length.setFixedWidth(70)
        controls.addWidget(self.pattern_length)

        clear_steps = QPushButton("Clear Variation")
        clear_steps.clicked.connect(self.clear_pattern_variation)
        controls.addStretch()
        controls.addWidget(clear_steps)
        layout.addLayout(controls)
        self.clear_pattern_button = clear_steps

        self.pattern_table = QTableWidget()
        self.pattern_table.setAccessibleName("Pattern step grid")
        self.pattern_table.setSelectionBehavior(QTableWidget.SelectItems)
        self.pattern_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.pattern_table.verticalHeader().setVisible(True)
        self.pattern_table.verticalHeader().setDefaultSectionSize(42)
        self.pattern_table.horizontalHeader().setDefaultSectionSize(44)
        self.pattern_table.horizontalHeader().setMinimumSectionSize(38)
        self.pattern_table.setHorizontalScrollMode(QTableWidget.ScrollPerPixel)
        self.pattern_table.setVerticalScrollMode(QTableWidget.ScrollPerPixel)
        self.pattern_table.setAlternatingRowColors(False)
        pads = TR6S_PADS if self.pattern.machine == "TR-6S" else TR8S_PADS
        self.pattern_table.setRowCount(len(pads))
        self.pattern_table.setColumnCount(MAX_STEPS_PER_VARIATION)
        self.pattern_table.setVerticalHeaderLabels(
            [f"{pad[0]}  {pad[1]}" for pad in pads]
        )
        self.pattern_table.setHorizontalHeaderLabels(
            [str(i + 1) for i in range(MAX_STEPS_PER_VARIATION)]
        )
        for row in range(len(pads)):
            for col in range(MAX_STEPS_PER_VARIATION):
                item = QTableWidgetItem("")
                item.setTextAlignment(Qt.AlignCenter)
                item.setToolTip(f"Pad row {row + 1}, step {col + 1}")
                self.pattern_table.setItem(row, col, item)
        self.pattern_table.itemChanged.connect(self._pattern_item_changed)
        self.pattern_table.itemClicked.connect(self._toggle_pattern_step)
        layout.addWidget(self.pattern_table)
        return page

    def _refresh_pattern_table(self) -> None:
        if not hasattr(self, "pattern_table"):
            return
        palette = GUI_THEMES.get(
            str(self.settings.get("theme", "ASCII Dark")),
            GUI_THEMES["ASCII Dark"],
        )
        pads = TR6S_PADS if self.pattern.machine == "TR-6S" else TR8S_PADS
        self.pattern_machine_label.setText(self.pattern.machine)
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

        self.pattern_table.blockSignals(True)
        for row, pad in enumerate(pads):
            for col in range(MAX_STEPS_PER_VARIATION):
                active = False
                step = None
                if (
                    variation
                    and pad[0] in variation.tracks
                    and col < len(variation.tracks[pad[0]])
                ):
                    step = variation.tracks[pad[0]][col]
                    active = step.trigger
                item = self.pattern_table.item(row, col)
                if item is None:
                    item = QTableWidgetItem()
                    item.setTextAlignment(Qt.AlignCenter)
                    self.pattern_table.setItem(row, col, item)
                if active:
                    item.setText(
                        "◆"
                        if step and step.flam
                        else ("▲" if step and step.accent else "●")
                    )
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
                kit_slot = next(
                    (slot for slot in self.kit.slots if slot.pad_id == pad[0]),
                    None,
                )
                color = hardware_pad_color(
                    kit_slot.color if kit_slot is not None else pad[4],
                    pad[4],
                )
                if col >= length:
                    item.setBackground(QBrush(QColor(palette["window"])))
                    item.setForeground(QBrush(QColor(palette["border"])))
                    item.setText("")
                    continue
                if active:
                    item.setBackground(QBrush(QColor(color)))
                    item.setForeground(QBrush(QColor("#FFFFFF")))
                else:
                    beat = col % 4 == 0
                    item.setBackground(
                        QBrush(QColor(palette["header"] if beat else palette["panel"]))
                    )
                    item.setForeground(QBrush(QColor(palette["muted"])))
                item.setTextAlignment(Qt.AlignCenter)
        self.pattern_table.blockSignals(False)
        if hasattr(self, "clear_pattern_button"):
            has_active_steps = bool(
                variation
                and any(
                    step.trigger
                    for steps in variation.tracks.values()
                    for step in steps[:length]
                )
            )
            self.clear_pattern_button.setEnabled(has_active_steps)
