"""Sample library browser and preview GUI behavior."""

from __future__ import annotations

import os

from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import QFileDialog, QMessageBox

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
        folder = os.path.abspath(folder)
        roots = [folder]
        self.library_items = []
        self.filter_library()
        self.settings["library_roots"] = roots
        self.app_settings = self.settings_service.update(
            self.app_settings,
            {"library_roots": roots},
        )
        self.settings = self.app_settings.to_dict()
        if self.library_worker is not None and self.library_worker.isRunning():
            self._pending_library_root = folder
            self.library_worker.requestInterruption()
            self.library_cancel_button.setEnabled(False)
            self.library_scan_label.setText("Switching to selected library folder…")
            self.library_scan_label.show()
            self.status.showMessage(
                "Cancelling previous index before switching folders"
            )
            return
        self.rescan_library()

    def clear_library_view(self) -> None:
        self.library_items = []
        self.filter_library()
        if self.library_worker is None or not self.library_worker.isRunning():
            self.library_scan_label.hide()
        self.status.showMessage("Library window cleared")

    def rescan_library(self) -> None:
        if self.library_worker is not None and self.library_worker.isRunning():
            self.status.showMessage("A library scan is already running")
            return
        configured_roots = [
            str(path)
            for path in self.settings.get("library_roots", [])
            if isinstance(path, str) and path
        ]
        root = os.path.abspath(configured_roots[-1]) if configured_roots else ""
        if not root or not os.path.exists(root):
            self.library_items = []
            self.filter_library()
            self.library_scan_label.hide()
            self.status.showMessage("Library has no configured folders")
            return
        roots = [root]
        self._library_refresh_mode = False
        self._unavailable_library_paths = []
        self.library_scan_label.setToolTip("")
        self.library_cancel_button.setEnabled(True)
        self.library_cancel_button.show()
        self._library_scan_progress("discover", 0, 0, "")
        self.status.showMessage("Library indexing started…")
        tags_by_path = {
            os.path.normcase(os.path.abspath(path)): list(tags)
            for path, tags in self.settings.get("library_tags", {}).items()
        }
        for favorite in self.settings.get("favorite_samples", []):
            key = os.path.normcase(os.path.abspath(str(favorite)))
            tags_by_path.setdefault(key, []).append("favorite")
        self.library_worker = LibraryScanWorker(roots, tags_by_path)
        self.library_worker.progress.connect(self._library_scan_progress)
        self.library_worker.finished_items.connect(self._library_scan_finished)
        self.library_worker.cancelled.connect(self._library_scan_cancelled)
        self.library_worker.failed.connect(self._library_scan_failed)
        self.library_worker.start()

    def refresh_library(self) -> None:
        """Scan only the selected root and add paths not already in the library."""
        if self.library_worker is not None and self.library_worker.isRunning():
            self.status.showMessage("A library scan is already running")
            return
        configured_roots = [
            str(path)
            for path in self.settings.get("library_roots", [])
            if isinstance(path, str) and path
        ]
        root = os.path.abspath(configured_roots[-1]) if configured_roots else ""
        if not root or not os.path.exists(root):
            self.library_items = []
            self.filter_library()
            self.library_scan_label.hide()
            self.status.showMessage("Choose a library folder first")
            return
        roots = [root]
        self._library_refresh_mode = True
        self._unavailable_library_paths = []
        self.library_scan_label.setToolTip("")
        self.library_cancel_button.setEnabled(True)
        self.library_cancel_button.show()
        self._library_scan_progress("discover", 0, 0, "")
        self.status.showMessage("Checking for new library files…")
        tags_by_path = {
            os.path.normcase(os.path.abspath(path)): list(tags)
            for path, tags in self.settings.get("library_tags", {}).items()
        }
        for favorite in self.settings.get("favorite_samples", []):
            key = os.path.normcase(os.path.abspath(str(favorite)))
            tags_by_path.setdefault(key, []).append("favorite")
        self.library_worker = LibraryScanWorker(roots, tags_by_path)
        self.library_worker.progress.connect(self._library_scan_progress)
        self.library_worker.finished_items.connect(self._library_scan_finished)
        self.library_worker.cancelled.connect(self._library_scan_cancelled)
        self.library_worker.failed.connect(self._library_scan_failed)
        self.library_worker.start()

    def cancel_library_scan(self) -> None:
        if self.library_worker is not None and self.library_worker.isRunning():
            self.library_worker.requestInterruption()
            self.library_cancel_button.setEnabled(False)
            self.library_scan_label.setText("Cancelling library indexing…")
            self.library_scan_label.setToolTip("")

    def _library_scan_progress(
        self, phase: str, done: int, total: int, path: str
    ) -> None:
        if not self.library_cancel_button.isEnabled():
            return
        if phase == "unavailable":
            self._unavailable_library_paths.append(path)
            return
        self.library_scan_label.show()
        self.library_scan_progress.show()
        if phase == "discover":
            self.library_scan_progress.setRange(0, 0)
            text = (
                f"Finding samples and kits… {done:,} found"
                if path
                else "Starting library indexing…"
            )
        elif phase == "index":
            self.library_scan_progress.setRange(0, max(1, total))
            self.library_scan_progress.setValue(done)
            text = f"Indexing library… {done:,} / {total:,}"
        else:
            self.library_scan_progress.setRange(0, 0)
            self.library_cancel_button.setEnabled(False)
            text = "Saving library index…"
        self.library_scan_label.setText(text)
        self.library_scan_label.setToolTip(path)

    def _library_scan_finished(self, items: object) -> None:
        scanned_items = items if isinstance(items, list) else []
        refresh_mode = getattr(self, "_library_refresh_mode", False)
        if refresh_mode:
            configured_roots = [
                os.path.abspath(str(path))
                for path in self.settings.get("library_roots", [])
                if isinstance(path, str) and path
            ]
            root = configured_roots[-1] if configured_roots else ""
            root_prefix = os.path.normcase(root + os.sep)

            def in_selected_root(path: str) -> bool:
                if not root:
                    return False
                normalized = os.path.normcase(os.path.abspath(path))
                return normalized == os.path.normcase(root) or normalized.startswith(
                    root_prefix
                )

            existing = [
                item
                for item in self.library_items
                if in_selected_root(item.path)
            ]
            existing_paths = {
                os.path.normcase(os.path.abspath(item.path))
                for item in existing
            }
            new_items = [
                item
                for item in scanned_items
                if os.path.normcase(os.path.abspath(item.path))
                not in existing_paths
            ]
            self.library_items = existing + new_items
            new_count = len(new_items)
            self._library_refresh_mode = False
        else:
            self.library_items = scanned_items
            new_count = len(scanned_items)
        self._previewed_waveform_path = None
        self.filter_library()
        self.library_scan_progress.hide()
        self.library_cancel_button.hide()
        unavailable_paths = getattr(self, "_unavailable_library_paths", [])
        count = len(unavailable_paths)
        if refresh_mode:
            text = f"Refresh complete · {new_count:,} new items · {len(self.library_items):,} total"
        else:
            text = f"Indexing complete · {len(self.library_items):,} items"
        if count:
            text += f" · {count:,} inaccessible paths"
        self.library_scan_label.setText(text)
        self.library_scan_label.setToolTip("\n".join(unavailable_paths))
        self.status.showMessage(text)

    def _library_scan_cancelled(self) -> None:
        self._library_refresh_mode = False
        self.library_scan_progress.hide()
        self.library_cancel_button.hide()
        self.library_scan_label.setText("Library indexing cancelled")
        self.library_scan_label.setToolTip("")
        self.status.showMessage("Library indexing cancelled")
        pending_root = getattr(self, "_pending_library_root", "")
        if pending_root:
            self._pending_library_root = ""
            self.rescan_library()

    def _library_scan_failed(self, exc: object) -> None:
        self._library_refresh_mode = False
        self.library_scan_progress.hide()
        self.library_cancel_button.hide()
        self.library_scan_label.setText("Library indexing failed")
        self.library_scan_label.setToolTip(str(exc))
        self._update_library_actions()
        QMessageBox.critical(self, "Library Scan Error", str(exc))

    def filter_library(self) -> None:
        if not hasattr(self, "library_model"):
            return
        self.library_filter_timer.stop()
        query = self.library_search.text().strip().casefold()
        category = self.library_category.currentText()
        if category == "Duplicates":
            candidates = self.library_service.duplicates(self.library_items)
        else:
            candidates = self.library_items
        if category == "Favorites":
            candidates = [item for item in candidates if "favorite" in item.tags]
        elif category not in ("All", "Duplicates"):
            candidates = [
                item for item in candidates if item.category_label == category
            ]

        filtered = [
            item
            for item in candidates
            if not query
            or query in item.name.casefold()
            or query in item.category_label.casefold()
        ]
        self.library_model.set_items(filtered)
        self.library_count_label.setText(
            f"{len(filtered):,}/{len(self.library_items):,} items"
        )
        self.fill_library_button.setEnabled(
            any(not item.is_kit_file for item in self.library_items)
        )
        self._update_library_actions()

    def _update_library_actions(self) -> None:
        if not hasattr(self, "fill_library_button"):
            return
        item = self.library_model.item_at(self.library_list.currentIndex())
        self.preview_library_button.setEnabled(
            item is not None and not item.is_kit_file
        )
        self.load_library_button.setEnabled(item is not None)

    def load_library_item(self, index: QModelIndex) -> None:
        item = self.library_model.item_at(index)
        if item is not None:
            if item.is_kit_file:
                self.open_initial_path(item.path)
            else:
                self.load_pad(self._selected_pad_index(), item.path)

    def preview_library_selection(self) -> None:
        self.preview_library_item(self.library_list.currentIndex())

    def _library_current_changed(
        self, current: QModelIndex, previous: QModelIndex
    ) -> None:
        self._update_library_actions()
        if current.isValid() and current.row() != previous.row():
            self.preview_library_waveform(current)
            self.preview_library_selection()

    def preview_library_waveform(self, index: QModelIndex) -> None:
        item = self.library_model.item_at(index)
        if item is None or item.is_kit_file:
            return
        path = item.path
        if self._waveform_mode == "library" and path == getattr(
            self, "_previewed_waveform_path", None
        ):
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
        except Exception as exc:
            self.status.showMessage(f"Waveform preview unavailable: {exc}")

    def load_library_selection(self) -> None:
        self.load_library_item(self.library_list.currentIndex())

    def preview_library_item(self, index: QModelIndex) -> None:
        item = self.library_model.item_at(index)
        if item is None or item.is_kit_file:
            return
        path = item.path
        try:
            if self._waveform_mode == "library" and path == getattr(
                self, "_previewed_waveform_path", None
            ):
                arr, sr = self.waveform.audio, self.waveform.sample_rate
            else:
                arr, sr = _load_audio_file(path, STANDARD_RATE)
            pcm, out_sr = process_sample_audio(arr, sr, SampleEditParams())
            self.preview_player.play(pcm, out_sr)
            self.status.showMessage(f"Previewing {os.path.basename(path)}")
        except Exception as exc:
            self.status.showMessage(f"Sample preview unavailable: {exc}")
