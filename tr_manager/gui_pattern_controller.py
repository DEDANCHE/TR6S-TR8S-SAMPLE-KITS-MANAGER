"""Pattern document and interaction coordination."""

from __future__ import annotations

import os

from PySide6.QtWidgets import QFileDialog, QMessageBox, QTableWidgetItem

from .format_t8k_t6k import TR6S_PADS, TR8S_PADS
from .format_t8p_t6p import MAX_STEPS_PER_VARIATION, VARIATION_IDS, PatternData


class PatternControllerMixin:
    def new_pattern(self) -> None:
        if not self._confirm_discard_pattern("create a new pattern"):
            return
        machine = self.kit.machine
        self.pattern = PatternData(machine=machine, name="USER PTN")
        self.project_state.pattern = self.pattern
        self.project_state.active_pattern_path = None
        self.project_state.pattern_dirty = True
        self.pattern_name.blockSignals(True)
        self.pattern_name.setText("USER PTN")
        self.pattern_name.blockSignals(False)
        self.pattern_bpm.setValue(120)
        self.pattern_variation.setCurrentIndex(0)
        self.pattern_length.setValue(16)
        self._refresh_pattern_table()
        self._update_window_title()
        self.status.showMessage("New pattern created")

    def open_pattern(self, path: str | None = None) -> None:
        if not self._confirm_discard_pattern("open another pattern"):
            return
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
            self.pattern_name.blockSignals(True)
            self.pattern_name.setText(self.pattern.name)
            self.pattern_name.blockSignals(False)
            self.pattern_bpm.blockSignals(True)
            self.pattern_bpm.setValue(round(self.pattern.bpm))
            self.pattern_bpm.blockSignals(False)
            self._refresh_pattern_table()
            self.project_state.pattern = self.pattern
            self.project_state.active_pattern_path = path
            self.project_state.pattern_dirty = False
            self._update_window_title()
            self.main_tabs.setCurrentIndex(1)
            self.status.showMessage(f"Opened {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Open Pattern Error", str(exc))

    def save_pattern(self) -> bool:
        path = self.project_state.active_pattern_path
        if path:
            return self._save_pattern_to(path)
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Save Pattern",
            f"{self.pattern.name.replace(' ', '_')}{self.pattern.extension}",
            "TR Patterns (*.t8p *.t6p)",
        )
        if not selected:
            return False
        if not selected.lower().endswith(self.pattern.extension):
            selected = os.path.splitext(selected)[0] + self.pattern.extension
        return self._save_pattern_to(selected)

    def _save_pattern_to(self, selected: str) -> bool:
        try:
            saved_path, _ = self.pattern_service.save(selected, self.pattern)
            self.project_state.active_pattern_path = saved_path
            self.project_state.pattern_dirty = False
            self._update_window_title()
            self.status.showMessage(f"Saved {selected}")
            return True
        except Exception as exc:
            QMessageBox.critical(self, "Save Pattern Error", str(exc))
            return False

    def _pattern_name_changed(self, text: str) -> None:
        self.pattern.name = text[:16]
        self._mark_pattern_dirty()

    def _pattern_bpm_changed(self, value: int) -> None:
        self.pattern.bpm = float(value)
        self._mark_pattern_dirty()

    def _confirm_discard_pattern(self, action: str) -> bool:
        if not self.project_state.pattern_dirty:
            return True
        answer = QMessageBox.warning(
            self,
            "Unsaved Pattern",
            f"The current pattern has unsaved changes. Save it before you {action}?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if answer == QMessageBox.Cancel:
            return False
        return answer == QMessageBox.Discard or self.save_pattern()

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
        self._mark_pattern_dirty()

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
        self._mark_pattern_dirty()
        self.status.showMessage(f"Cleared variation {VARIATION_IDS[index]}")

    def _pattern_item_changed(self, item: QTableWidgetItem) -> None:
        if not getattr(self, "pattern", None) or not self.pattern.variations:
            return
        pads = TR6S_PADS if self.pattern.machine == "TR-6S" else TR8S_PADS
        row = item.row()
        col = item.column()
        if not (0 <= row < len(pads) and 0 <= col < MAX_STEPS_PER_VARIATION):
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
        self._mark_pattern_dirty()
