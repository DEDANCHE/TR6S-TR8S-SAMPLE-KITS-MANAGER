"""Pad, memory, waveform, and selected-pad rendering."""

from __future__ import annotations

from .format_t8k_t6k import CATEGORIES, COLORS, TR6S_PADS, TR8S_PADS, PadSlot
from .gui_theme import GUI_THEMES, hardware_pad_color, hardware_pan_text


class PadViewMixin:
    def _refresh_pad_buttons(self) -> None:
        defs = TR6S_PADS if self.kit.machine == "TR-6S" else TR8S_PADS
        palette = GUI_THEMES.get(
            str(self.settings.get("theme", "ASCII Dark")),
            GUI_THEMES["ASCII Dark"],
        )
        has_selected_sample = False
        index = self._selected_pad_index()
        if 0 <= index < len(self.kit.slots):
            has_selected_sample = self.kit.slots[index].audio is not None
        can_edit_sample = has_selected_sample and self._waveform_mode == "pad"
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
                control.setEnabled(can_edit_sample)
        for slider_name in (
            "qt_pitch_slider",
            "qt_trim_start_slider",
            "qt_trim_end_slider",
            "qt_fade_in_slider",
            "qt_fade_out_slider",
            "qt_hpf_slider",
            "qt_lpf_slider",
            "qt_gain_slider",
        ):
            slider = getattr(self, slider_name, None)
            if slider is not None:
                slider.setEnabled(can_edit_sample)
        for button in (
            getattr(self, "clear_pad_button", None),
            getattr(self, "pad_preview_button", None),
            getattr(self, "ab_original_button", None),
            getattr(self, "ab_processed_button", None),
            getattr(self, "reset_dsp_button", None),
            getattr(self, "apply_dsp_button", None),
            getattr(self, "reset_trim_button", None),
            getattr(self, "apply_trim_button", None),
        ):
            if button is not None:
                button.setEnabled(can_edit_sample)
        for i, button in enumerate(self.pad_buttons[: len(defs)]):
            slot = (
                self.kit.slots[i]
                if i < len(self.kit.slots)
                else PadSlot(pad_id=defs[i][0])
            )
            button.setText(
                f"{defs[i][0]}\n{slot.name if slot.is_user_sample else '(empty)'}"
            )
            pan_text = hardware_pan_text(slot.pan)
            color_name = COLORS[max(0, min(11, int(slot.color)))]
            category_name = CATEGORIES[
                max(0, min(len(CATEGORIES) - 1, int(slot.category)))
            ]
            button.setAccessibleDescription(
                f"Pad {i + 1}, {defs[i][1]}, {color_name}, "
                f"Level {slot.level}, Pan {pan_text}, Category {category_name}, "
                f"{'sample loaded' if slot.is_user_sample else 'empty'}"
            )
            button.setToolTip(
                f"{defs[i][0]} — {defs[i][1]}\n"
                f"LED: {color_name} | Level: {slot.level} | Pan: {pan_text} | Category: {category_name}"
            )
            color = hardware_pad_color(slot.color, defs[i][4])
            selected = i == self._selected_pad_index()
            border = palette["accent"] if selected else palette["border"]
            button.load_button.setToolTip(f"Load audio into pad {i + 1}: {defs[i][0]}")
            button.setStyleSheet(
                f"""
                QPushButton {{
                    background: {palette["panel"]};
                    border: 2px solid {border};
                    border-top: 5px solid {color};
                    color: {palette["text"]};
                    text-align: left;
                    padding: 7px;
                    font-weight: 700;
                }}
                QPushButton:hover {{ background: {palette["control_hover"]}; }}
                QPushButton:focus {{
                    border: 2px solid {palette["accent"]};
                    outline: none;
                }}
                """
            )

        loaded_slots = [
            slot for slot in self.kit.slots[: self.kit.pad_count] if slot.is_user_sample
        ]
        memory_bytes = sum(int(slot.allocated_bytes) for slot in loaded_slots)
        if hasattr(self, "memory_label"):
            self.memory_label.setText(
                f"Samples: {len(loaded_slots)}/{self.kit.pad_count}  ·  "
                f"Memory blocks: {memory_bytes / (128 * 1024):.1f}"
            )
            self.memory_label.setToolTip(
                f"{memory_bytes / 1024:.0f} KiB allocated across "
                f"{len(loaded_slots)} sample pad(s)"
            )
        is_complete = self.kit.is_complete
        for action in (
            getattr(self, "save_kit_action", None),
            getattr(self, "save_kit_as_action", None),
        ):
            if action is not None:
                action.setEnabled(is_complete)
        for button in (
            getattr(self, "save_kit_bottom_button", None),
        ):
            if button is not None:
                button.setEnabled(is_complete)
        for button in (
            getattr(self, "send_usb_button", None),
            getattr(self, "usb_preflight_button", None),
            getattr(self, "usb_send_button", None),
        ):
            if button is not None:
                button.setEnabled(is_complete)

        index = self._selected_pad_index()
        if index < len(defs):
            slot = self.kit.slots[index]
            if hasattr(self, "selected_pad_label"):
                pan_text = hardware_pan_text(slot.pan)
                color_name = COLORS[max(0, min(11, int(slot.color)))]
                self.selected_pad_label.setText(f"PAD {index + 1} · {defs[index][0]}")
                self.selected_pad_label.setToolTip(
                    f"{defs[index][1]} · LED {color_name} · "
                    f"Level {slot.level} · Pan {pan_text}"
                )
            if hasattr(self, "sample_name_label"):
                self.sample_name_label.setText(
                    f"{slot.name} · "
                    f"{CATEGORIES[max(0, min(len(CATEGORIES) - 1, int(slot.category)))]}"
                    if slot.is_user_sample
                    else f"{defs[index][1]} · No sample loaded"
                )
            if hasattr(self, "waveform") and self._waveform_mode == "pad":
                if slot.audio is not None:
                    self.editor_panel.setMinimumHeight(470)
                    self.waveform_wrapper.setVisible(True)
                    self.waveform.set_audio(slot.audio, slot.sample_rate, slot.name)
                    self.waveform.setVisible(True)
                    self.reset_trim_button.setVisible(True)
                    self.apply_trim_button.setVisible(True)
                else:
                    self.editor_panel.setMinimumHeight(300)
                    self.waveform_wrapper.setVisible(False)
                    self.waveform.clear()
                    self.waveform.setVisible(False)
                    self.reset_trim_button.setVisible(False)
                    self.apply_trim_button.setVisible(False)
