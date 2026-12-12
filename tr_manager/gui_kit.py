"""Kit lifecycle and machine conversion GUI behavior."""

from __future__ import annotations

import os

from PySide6.QtWidgets import QFileDialog, QMessageBox

from .format_t8k_t6k import TR6S_PADS, TR8S_PADS, KitData
from .qt_components import PadButton


class KitGuiMixin:
    def change_machine(self, machine: str) -> None:
        if machine == self.kit.machine:
            return
        if not self._confirm_machine_conversion(machine):
            self.machine_combo.blockSignals(True)
            self.machine_combo.setCurrentText(self.kit.machine)
            self.machine_combo.blockSignals(False)
            return
        try:
            self.kit = self.kit_service.convert(self.kit, machine, allow_partial=True)
            self.pattern = self.pattern_service.convert(self.pattern, machine)
            self._replace_pad_buttons()
            self._waveform_sources.clear()
            self._pad_dsp_params.clear()
            self.project_state.active_kit_path = None
            self.project_state.active_pattern_path = None
            self.project_state.active_project_path = None
            self._selected_pad = 0
            self._set_pad_edit_context(0)
            self._refresh_pad_buttons()
            self._refresh_pattern_table()
            self._mark_kit_dirty()
            self._mark_pattern_dirty()
            self.app_settings = self.settings_service.update(
                self.app_settings, {"machine": machine}
            )
            self.settings = self.app_settings.to_dict()
            self.status.showMessage(f"Converted kit and pattern to {machine}")
        except Exception as exc:
            self.machine_combo.blockSignals(True)
            self.machine_combo.setCurrentText(self.kit.machine)
            self.machine_combo.blockSignals(False)
            QMessageBox.critical(self, "Machine Conversion Error", str(exc))

    def _replace_pad_buttons(self) -> None:
        defs = TR6S_PADS if self.kit.machine == "TR-6S" else TR8S_PADS
        for button in self.pad_buttons:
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

    def _confirm_machine_conversion(
        self, target: str, include_kit: bool = True
    ) -> bool:
        target_ids = {pad[0] for pad in (TR6S_PADS if target == "TR-6S" else TR8S_PADS)}
        omitted_samples = (
            sum(
                1
                for slot in self.kit.slots[: self.kit.pad_count]
                if slot.is_user_sample and slot.pad_id not in target_ids
            )
            if include_kit
            else 0
        )
        omitted_steps = 0
        if self.pattern.machine != target:
            for variation in self.pattern.variations:
                for pad_id, steps in variation.tracks.items():
                    if pad_id not in target_ids:
                        omitted_steps += sum(1 for step in steps if step.trigger)
        if omitted_samples == 0 and omitted_steps == 0:
            return True
        details = []
        if omitted_samples:
            details.append(f"{omitted_samples} sample pad(s)")
        if omitted_steps:
            details.append(f"{omitted_steps} active pattern step(s)")
        return (
            QMessageBox.question(
                self,
                "Confirm Machine Conversion",
                f"Converting to {target} will omit {' and '.join(details)} "
                "that do not exist on the target machine. Continue?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def new_kit(self) -> None:
        if not self._confirm_discard_kit("create a new kit"):
            return
        self.kit = KitData(machine=self.kit.machine, name="USER KIT")
        self.project_state.kit = self.kit
        self.project_state.active_kit_path = None
        self.project_state.active_project_path = None
        self.project_state.kit_dirty = True
        self._waveform_sources.clear()
        self._pad_dsp_params.clear()
        self.kit_name.setText("USER KIT")
        self._selected_pad = 0
        self._waveform_mode = "pad"
        self._set_pad_edit_context(0)
        self._refresh_pad_buttons()
        self._update_window_title()
        self.status.showMessage("New kit created")

    def convert_kit(self) -> None:
        target = "TR-6S" if self.kit.machine == "TR-8S" else "TR-8S"
        if not self._confirm_machine_conversion(target):
            self.status.showMessage("Kit conversion cancelled")
            return
        try:
            self.kit = self.kit_service.convert(self.kit, target, allow_partial=True)
            self.machine_combo.blockSignals(True)
            self.machine_combo.setCurrentText(target)
            self.machine_combo.blockSignals(False)
            self.kit_name.setText(self.kit.name)
            self.pattern = self.pattern_service.convert(self.pattern, target)
            self.project_state.active_kit_path = None
            self.project_state.active_pattern_path = None
            self.project_state.active_project_path = None
            self._replace_pad_buttons()
            self._waveform_sources.clear()
            self._pad_dsp_params.clear()
            self._selected_pad = 0
            self._set_pad_edit_context(0)
            self._refresh_pad_buttons()
            self._refresh_pattern_table()
            self._mark_kit_dirty()
            self._mark_pattern_dirty()
            self.app_settings = self.settings_service.update(
                self.app_settings, {"machine": target}
            )
            self.settings = self.app_settings.to_dict()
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

    def open_kit(self, path: str | None = None) -> None:
        if not self._confirm_discard_kit("open another kit"):
            return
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
            opened_kit = self.kit_service.open(selected)
            pattern_will_change = self.pattern.machine != opened_kit.machine
            if pattern_will_change and not self._confirm_machine_conversion(
                opened_kit.machine, include_kit=False
            ):
                return
            self.kit = opened_kit
            if pattern_will_change:
                self.pattern = self.pattern_service.convert(
                    self.pattern, self.kit.machine
                )
            self.machine_combo.blockSignals(True)
            self.machine_combo.setCurrentText(self.kit.machine)
            self.machine_combo.blockSignals(False)
            self.kit_name.blockSignals(True)
            self.kit_name.setText(self.kit.name)
            self.kit_name.blockSignals(False)
            self._replace_pad_buttons()
            self._waveform_sources.clear()
            self._pad_dsp_params.clear()
            self._selected_pad = 0
            self._waveform_mode = "pad"
            self._set_pad_edit_context(0)
            self._refresh_pad_buttons()
            self._refresh_pattern_table()
            self.project_state.kit = self.kit
            self.project_state.pattern = self.pattern
            self.project_state.active_kit_path = selected
            self.project_state.active_project_path = selected
            self.project_state.kit_dirty = False
            if pattern_will_change:
                self._mark_pattern_dirty()
            self._update_window_title()
            self.status.showMessage(f"Opened {selected}")
        except Exception as exc:
            QMessageBox.critical(self, "Open Kit Error", str(exc))

    def save_kit(self) -> bool:
        path = self.project_state.active_kit_path
        if not path:
            return self.save_kit_as()
        return self._save_kit_to(path)

    def save_kit_as(self) -> bool:
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Save Kit",
            f"{self.kit.name.replace(' ', '_')}{self.kit.extension}",
            "Roland Kits (*.t8k *.t6k)",
        )
        if not selected:
            return False
        if not selected.lower().endswith(self.kit.extension):
            selected = os.path.splitext(selected)[0] + self.kit.extension
        return self._save_kit_to(selected)

    def _save_kit_to(self, selected: str) -> bool:
        try:
            saved_path, _ = self.kit_service.save(selected, self.kit)
            self.project_state.active_kit_path = saved_path
            self.project_state.active_project_path = saved_path
            self.project_state.kit_dirty = False
            self._update_window_title()
            self.status.showMessage(f"Saved {selected}")
            return True
        except Exception as exc:
            QMessageBox.critical(self, "Save Kit Error", str(exc))
            return False
