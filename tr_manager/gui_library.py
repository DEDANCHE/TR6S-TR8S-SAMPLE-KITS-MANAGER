"""Sample library browser and preview GUI behavior."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QTableWidgetItem

from .audio import STANDARD_RATE, SampleEditParams, process_sample_audio
from .qt_components import LibraryScanWorker


def _load_audio_file(path: str, target_rate: int):
    from .gui_qt import load_audio_file

    return load_audio_file(path, target_rate=target_rate)


class LibraryGuiMixin:
    def fill_empty_pads(self) -> None:
        if not self.library_items:
            QMessageBox.information(
                self, "Fill Empty Pads", "Scan a library folder first."
            )
            return
        audio_items = [item for item in self.library_items if not item.is_kit_file]
        if not audio_items:
            QMessageBox.information(
                self,
                "Fill Empty Pads",
                "No audio samples are available in the library.",
            )
            return
        mapping = self.library_service.smart_assign(
            [item.path for item in audio_items], self.kit.machine
        )
        empty_indices = [
            i
            for i, slot in enumerate(self.kit.slots[: self.kit.pad_count])
            if not slot.is_user_sample
        ]
        filled = 0
        used: set[str] = set()
        for index in list(empty_indices):
            path = mapping.get(index)
            if path:
                self.load_pad(index, path)
                used.add(path)
                filled += 1
                empty_indices.remove(index)
        available = [item.path for item in audio_items if item.path not in used]
        available += [item.path for item in audio_items]
        for index, path in zip(empty_indices, available):
            self.load_pad(index, path)
            filled += 1
        self._mark_kit_dirty()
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
        if self.library_worker is not None and self.library_worker.isRunning():
            self.status.showMessage("A library scan is already running")
            return
        roots = [p for p in self.settings.get("library_roots", []) if os.path.exists(p)]
        if not roots:
            self.library_items = []
            self.filter_library()
            self.status.showMessage("Library has no configured folders")
            return
        self.status.showMessage("Scanning library...")
        tags_by_path = {
            os.path.normcase(os.path.abspath(path)): list(tags)
            for path, tags in self.settings.get("library_tags", {}).items()
        }
        for favorite in self.settings.get("favorite_samples", []):
            key = os.path.normcase(os.path.abspath(str(favorite)))
            tags_by_path.setdefault(key, []).append("favorite")
        self.library_worker = LibraryScanWorker(roots, tags_by_path)
        self.library_worker.finished_items.connect(self._library_scan_finished)
        self.library_worker.failed.connect(self._library_scan_failed)
        self.library_worker.start()

    def _library_scan_finished(self, items: object) -> None:
        self.library_items = list(items) if isinstance(items, list) else []
        self.filter_library()
        self.status.showMessage(
            f"Library scan complete: {len(self.library_items)} item(s)"
        )

    def _library_scan_failed(self, exc: object) -> None:
        self._update_library_actions()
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
        duplicate_paths = {
            item.path for item in self.library_service.duplicates(self.library_items)
        }
        self.library_list.setSortingEnabled(False)
        self.library_list.setRowCount(0)
        for item in self.library_items:
            if (
                query
                and query not in item.name.lower()
                and query not in item.category_label.lower()
            ):
                continue
            if category != "All":
                if category == "Favorites" and "favorite" not in item.tags:
                    continue
                if category == "Kits (.t8k/.t6k)" and not item.is_kit_file:
                    continue
                if category == "Duplicates" and item.path not in duplicate_paths:
                    continue
                if (
                    category not in ("Favorites", "Kits (.t8k/.t6k)", "Duplicates")
                    and item.category_label != category
                ):
                    continue

            row = self.library_list.rowCount()
            self.library_list.insertRow(row)
            name_item = QTableWidgetItem(item.name)
            name_item.setData(Qt.UserRole, item.path)
            name_item.setToolTip(f"{item.name} [{item.category_label}]\n{item.path}")
            category_item = QTableWidgetItem(item.category_label)
            duration_item = QTableWidgetItem(f"{item.duration_sec:.2f}s")
            duration_item.setData(Qt.UserRole, item.duration_sec)
            file_type = (
                "KIT"
                if item.is_kit_file
                else os.path.splitext(item.path)[1].upper().lstrip(".")
            )
            type_item = QTableWidgetItem(file_type)
            self.library_list.setItem(row, 0, name_item)
            self.library_list.setItem(row, 1, category_item)
            self.library_list.setItem(row, 2, duration_item)
            self.library_list.setItem(row, 3, type_item)
        self.library_list.resizeColumnsToContents()
        self.library_list.setColumnWidth(0, max(220, self.library_list.columnWidth(0)))
        self.library_list.setColumnWidth(1, max(92, self.library_list.columnWidth(1)))
        self.library_list.setColumnWidth(2, 72)
        self.library_list.setColumnWidth(3, 58)
        self.library_list.setSortingEnabled(True)
        self.library_count_label.setText(
            f"{self.library_list.rowCount()}/{len(self.library_items)} items"
        )
        self._update_library_actions()

    def _update_library_actions(self) -> None:
        if not hasattr(self, "fill_library_button"):
            return
        has_audio = any(not item.is_kit_file for item in self.library_items)
        selected_row = self.library_list.currentRow()
        self.fill_library_button.setEnabled(has_audio)
        can_preview_load = (
            selected_row >= 0 and self.library_list.item(selected_row, 0) is not None
        )
        selected_path = (
            self._library_item_path(self.library_list.item(selected_row, 0))
            if selected_row >= 0
            else None
        )
        self.preview_library_button.setEnabled(
            bool(
                selected_path
                and selected_path.lower().endswith((".wav", ".aif", ".aiff", ".flac"))
            )
        )
        self.load_library_button.setEnabled(can_preview_load)

    def _library_item_path(self, item: QTableWidgetItem) -> str | None:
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
            arr, sr = _load_audio_file(path, STANDARD_RATE)
            self.waveform.set_audio(arr, sr, os.path.basename(path))
            self.waveform.set_markers(0.0, 1.0)
            self.waveform_wrapper.setVisible(True)
            self.waveform.setVisible(True)
            self._waveform_mode = "library"
            self._refresh_pad_buttons()
            self.editor_panel.setMinimumHeight(470)
            if hasattr(self, "reset_trim_button"):
                self.reset_trim_button.setVisible(False)
                self.apply_trim_button.setVisible(False)
            self.sample_name_label.setText(f"WAVEFORM: {os.path.basename(path)}")
            self._previewed_waveform_path = path
            self.status.showMessage(
                f"Library waveform: {os.path.basename(path)} — use Preview to audition"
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
            self.preview_player.stop()
            self._previewed_library_path = None
            self.status.showMessage("Preview stopped")
            return
        try:
            arr, sr = _load_audio_file(path, STANDARD_RATE)
            pcm, out_sr = process_sample_audio(arr, sr, SampleEditParams())
            self.preview_player.play(pcm, out_sr)
            self._previewed_library_path = path
            self.status.showMessage(f"Previewing {os.path.basename(path)}")
        except Exception as exc:
            QMessageBox.critical(self, "Sample Preview Error", str(exc))
