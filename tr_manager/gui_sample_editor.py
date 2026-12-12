"""Pad sample and DSP editor GUI behavior."""

from __future__ import annotations

import os
from dataclasses import replace

import numpy as np
from PySide6.QtWidgets import QFileDialog, QMessageBox

from .audio import STANDARD_RATE, SampleEditParams, process_sample_audio


def _load_audio_file(path: str, target_rate: int):
    from .gui_qt import load_audio_file

    return load_audio_file(path, target_rate=target_rate)


class SampleEditorGuiMixin:
    def _selected_pad_index(self) -> int:
        return getattr(self, "_selected_pad", 0)

    def select_pad(self, index: int) -> None:
        if not 0 <= index < self.kit.pad_count:
            return
        self._selected_pad = index
        self.project_state.selected_pad = index
        self._waveform_mode = "pad"
        self._set_pad_edit_context(index)
        self._refresh_pad_buttons()
        slot = self.kit.slots[index]
        if slot.audio is not None and slot.audio.size:
            self.preview_selected_pad()
        else:
            self.status.showMessage(
                f"Selected pad {slot.pad_id} — use ↥ to load a sample"
            )

    def load_pad(self, index: int, path: str | None = None) -> None:
        self._selected_pad = index
        self._refresh_pad_buttons()
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Load Sample",
                "",
                "Audio (*.wav *.aif *.aiff *.flac *.mp3 *.ogg *.opus *.m4a *.aac *.wma)",
            )
            if not path:
                return
        try:
            arr, sr = _load_audio_file(path, STANDARD_RATE)
            params = SampleEditParams()
            pcm, out_sr = process_sample_audio(arr, sr, params)
            self._qt_ab_source = arr
            self._qt_ab_params = params
            self._waveform_sources[index] = (arr.copy(), sr)
            self._pad_dsp_params[index] = params
            slot = self.kit.slots[index]
            slot.name = os.path.splitext(os.path.basename(path))[0][:16]
            slot.audio = pcm
            slot.sample_rate = out_sr
            self._waveform_mode = "pad"
            self._sync_dsp_controls(params)
            self._refresh_pad_buttons()
            self.waveform.set_markers(0.0, 1.0)
            self._mark_kit_dirty()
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
            params = replace(
                self._params_from_dsp_controls(),
                trim_start=start,
                trim_end=end,
            )
            pcm, out_sr = process_sample_audio(arr, sr, params)
            self.preview_player.play(pcm, out_sr)
        else:
            self.preview_player.play(slot.audio, slot.sample_rate)
        self.status.showMessage(
            f"Previewing {slot.name or slot.pad_id} "
            f"[{int(start * 100)}–{int(end * 100)}%]"
        )

    def _waveform_selection_changed(self, start: float, end: float) -> None:
        start_pct = round(start * 100)
        end_pct = round(end * 100)
        for control, value in (
            (self.qt_trim_start, start_pct),
            (self.qt_trim_end, end_pct),
        ):
            control.blockSignals(True)
            control.setValue(value)
            control.blockSignals(False)
        for slider, value in (
            (self.qt_trim_start_slider, start_pct),
            (self.qt_trim_end_slider, end_pct),
        ):
            slider.blockSignals(True)
            slider.setValue(value)
            slider.blockSignals(False)
        self.status.showMessage(f"Trim selection: {start_pct}%–{end_pct}%")

    def apply_waveform_trim(self) -> None:
        index = self._selected_pad_index()
        slot = self.kit.slots[index]
        source = self._waveform_sources.get(index)
        if slot.audio is None or source is None:
            self.status.showMessage("Load a sample before trimming")
            return
        start_pct = round(self.waveform.start_marker * 100)
        end_pct = round(self.waveform.end_marker * 100)
        params = replace(
            self._params_from_dsp_controls(),
            trim_start=self.waveform.start_marker,
            trim_end=self.waveform.end_marker,
        )
        self._commit_dsp_params(index, params)
        self.status.showMessage(f"Trim applied to {slot.name}: {start_pct}–{end_pct}%")

    def reset_waveform_trim(self) -> None:
        index = self._selected_pad_index()
        slot = self.kit.slots[index]
        source = self._waveform_sources.get(index)
        if source is None:
            self.waveform.set_markers(0.0, 1.0)
            self.status.showMessage("No editable sample source")
            return
        self.qt_trim_start.setValue(0)
        self.qt_trim_end.setValue(100)
        self._commit_dsp_params(index, self._params_from_dsp_controls())
        self.status.showMessage(f"Trim reset for {slot.name}")

    def clear_selected_pad(self) -> None:
        index = self._selected_pad_index()
        slot = self.kit.slots[index]
        slot.audio = None
        slot.name = ""
        self._waveform_sources.pop(index, None)
        self._pad_dsp_params.pop(index, None)
        self._qt_ab_source = None
        self._waveform_mode = "pad"
        self._refresh_pad_buttons()
        self._mark_kit_dirty()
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
        index = self._selected_pad_index()
        if index in self._waveform_sources:
            self._commit_dsp_params(index, SampleEditParams())
            self.status.showMessage("DSP reset to the original sample")
        else:
            self.status.showMessage("DSP controls reset")

    def preview_ab(self, mode: str) -> None:
        index = self._selected_pad_index()
        source = self._sample_source(index)
        if source is None:
            self.status.showMessage("Load a sample before applying DSP")
            return
        try:
            if mode == "A":
                params = SampleEditParams()
            else:
                params = self._params_from_dsp_controls()
                self._qt_ab_params = params
            arr, sr = source
            pcm, out_sr = process_sample_audio(arr, sr, params)
            self.preview_player.play(pcm, out_sr)
            self.status.showMessage(f"DSP preview: {mode}")
        except Exception as exc:
            QMessageBox.critical(self, "DSP Preview Error", str(exc))

    def apply_dsp(self) -> None:
        index = self._selected_pad_index()
        if self._sample_source(index) is None:
            self.status.showMessage("Load a sample before applying DSP")
            return
        try:
            self._commit_dsp_params(index, self._params_from_dsp_controls())
            self.status.showMessage("DSP applied to the selected pad")
        except Exception as exc:
            QMessageBox.critical(self, "DSP Apply Error", str(exc))

    def _sample_source(self, index: int) -> tuple[np.ndarray, int] | None:
        if index in self._waveform_sources:
            return self._waveform_sources[index]
        if not 0 <= index < len(self.kit.slots):
            return None
        slot = self.kit.slots[index]
        if slot.audio is None or slot.audio.size == 0:
            return None
        source = (slot.audio.copy(), slot.sample_rate)
        self._waveform_sources[index] = source
        return source

    def _set_pad_edit_context(self, index: int) -> None:
        source = self._sample_source(index)
        self._qt_ab_source = source[0] if source is not None else None
        params = self._pad_dsp_params.setdefault(index, SampleEditParams())
        self._qt_ab_params = params
        self._sync_dsp_controls(params)

    def _sync_dsp_controls(self, params: SampleEditParams) -> None:
        controls = (
            (self.qt_mono, params.mono),
            (self.qt_normalize, params.normalize),
            (self.qt_fit, params.fit_one_block),
            (self.qt_reverse, params.reverse),
        )
        for control, value in controls:
            control.blockSignals(True)
            control.setChecked(value)
            control.blockSignals(False)
        values = (
            (self.qt_pitch, round(params.pitch_semitones)),
            (self.qt_trim_start, round(params.trim_start * 100)),
            (self.qt_trim_end, round(params.trim_end * 100)),
            (self.qt_fade_in, round(params.fade_in_ms)),
            (self.qt_fade_out, round(params.fade_out_ms)),
            (self.qt_hpf, round(params.hpf_hz)),
            (self.qt_lpf, round(params.lpf_hz)),
            (self.qt_gain, round(params.gain_db)),
        )
        for control, value in values:
            control.blockSignals(True)
            control.setValue(value)
            control.blockSignals(False)
        slider_values = (
            ("qt_pitch_slider", round(params.pitch_semitones)),
            ("qt_trim_start_slider", round(params.trim_start * 100)),
            ("qt_trim_end_slider", round(params.trim_end * 100)),
            ("qt_fade_in_slider", round(params.fade_in_ms)),
            ("qt_fade_out_slider", round(params.fade_out_ms)),
            ("qt_hpf_slider", round(params.hpf_hz)),
            ("qt_lpf_slider", round(params.lpf_hz)),
            ("qt_gain_slider", round(params.gain_db)),
        )
        for name, value in slider_values:
            slider = getattr(self, name, None)
            if slider is not None:
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
        if hasattr(self, "waveform"):
            self.waveform.set_markers(params.trim_start, params.trim_end)

    def _params_from_dsp_controls(self) -> SampleEditParams:
        return SampleEditParams(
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

    def _commit_dsp_params(
        self, index: int, params: SampleEditParams
    ) -> tuple[np.ndarray, int]:
        source = self._sample_source(index)
        if source is None:
            raise ValueError("No source sample is available for the selected pad")
        pcm, out_sr = process_sample_audio(source[0], source[1], params)
        slot = self.kit.slots[index]
        slot.audio = pcm
        slot.sample_rate = out_sr
        self._pad_dsp_params[index] = params
        self._qt_ab_params = params
        self._sync_dsp_controls(params)
        self._refresh_pad_buttons()
        self._mark_kit_dirty()
        return pcm, out_sr
