"""Application-wide window, keyboard, drop, settings, and diagnostics behavior."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTextEdit,
    QVBoxLayout,
)

from .diagnostics import diagnostics_summary, get_diagnostics_dir, log_exception
from .gui_theme import GUI_THEMES


class AppGuiMixin:
    def _kit_name_changed(self, text: str) -> None:
        self.kit.name = text[:16]
        self.project_state.kit = self.kit
        self._mark_kit_dirty()

    def _tab_changed(self, index: int) -> None:
        if index == 0:
            self.status.showMessage("Workstation — keys 1–0 and - audition pads")
        elif index == 1:
            self.status.showMessage(
                "Pattern editor — click steps to add or remove triggers"
            )
        elif index == 2:
            self.refresh_midi_ports()
            self.status.showMessage("USB / Diagnostics — preflight before sending")

    def _update_window_title(self) -> None:
        kit_marker = " *" if self.project_state.kit_dirty else ""
        pattern_marker = " *" if self.project_state.pattern_dirty else ""
        self.setWindowTitle(
            f"{self.kit.name or 'Untitled'}{kit_marker} — "
            f"{self.pattern.name or 'Untitled pattern'}{pattern_marker} — "
            "TR-8S & TR-6S Sample & Kits Manager"
        )

    def _mark_kit_dirty(self) -> None:
        self.project_state.kit = self.kit
        self.project_state.kit_dirty = True
        self._update_window_title()

    def _mark_pattern_dirty(self) -> None:
        self.project_state.pattern = self.pattern
        self.project_state.pattern_dirty = True
        self._update_window_title()

    def closeEvent(self, event) -> None:
        if self.library_worker is not None and self.library_worker.isRunning():
            self.status.showMessage(
                "Wait for the library scan to finish before closing"
            )
            event.ignore()
            return
        if self.usb_worker is not None and self.usb_worker.isRunning():
            self.status.showMessage("Cancel and finish the USB transfer before closing")
            event.ignore()
            return
        if self.project_state.kit_dirty or self.project_state.pattern_dirty:
            answer = QMessageBox.warning(
                self,
                "Unsaved Changes",
                "Save all unsaved kit and pattern changes before closing?",
                QMessageBox.SaveAll | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer == QMessageBox.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.SaveAll:
                if self.project_state.kit_dirty and not self.save_kit():
                    event.ignore()
                    return
                if self.project_state.pattern_dirty and not self.save_pattern():
                    event.ignore()
                    return
        self.preview_player.stop()
        super().closeEvent(event)

    def _confirm_discard_kit(self, action: str) -> bool:
        if not self.project_state.kit_dirty:
            return True
        answer = QMessageBox.warning(
            self,
            "Unsaved Kit",
            f"The current kit has unsaved changes. Save it before you {action}?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if answer == QMessageBox.Cancel:
            return False
        return answer == QMessageBox.Discard or self.save_kit()

    def keyPressEvent(self, event) -> None:
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QComboBox, QSpinBox)):
            super().keyPressEvent(event)
            return
        if (
            event.key() == Qt.Key_Space
            and isinstance(focus, QTableWidget)
            and self.main_tabs.currentIndex() == 1
        ):
            item = focus.currentItem()
            if item is not None:
                self._toggle_pattern_step(item)
                event.accept()
                return
        key_to_pad = {
            ord("1"): 0,
            ord("2"): 1,
            ord("3"): 2,
            ord("4"): 3,
            ord("5"): 4,
            ord("6"): 5,
            ord("7"): 6,
            ord("8"): 7,
            ord("9"): 8,
            ord("0"): 9,
            ord("-"): 10,
        }
        index = key_to_pad.get(event.key())
        if index is not None and index < self.kit.pad_count:
            self.select_pad(index)
            event.accept()
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event) -> None:
        paths = [
            url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()
        ]
        supported_extensions = (
            ".wav",
            ".aif",
            ".aiff",
            ".flac",
            ".mp3",
            ".ogg",
            ".opus",
            ".m4a",
            ".aac",
            ".wma",
            ".t8k",
            ".t6k",
            ".t8p",
            ".t6p",
        )
        if paths and all(
            os.path.isdir(path)
            or os.path.splitext(path)[1].lower() in supported_extensions
            for path in paths
        ):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event) -> None:
        paths = [
            url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()
        ]
        if not paths:
            event.ignore()
            return
        kits = [path for path in paths if path.lower().endswith((".t8k", ".t6k"))]
        patterns = [path for path in paths if path.lower().endswith((".t8p", ".t6p"))]
        audio_paths = [
            path
            for path in paths
            if os.path.splitext(path)[1].lower()
            in (
                ".wav",
                ".aif",
                ".aiff",
                ".flac",
                ".mp3",
                ".ogg",
                ".opus",
                ".m4a",
                ".aac",
                ".wma",
            )
        ]
        for folder in (path for path in paths if os.path.isdir(path)):
            audio_paths.extend(
                item.path
                for item in self.library_service.scan([folder])
                if not item.is_kit_file
            )
        if kits:
            self.open_kit(kits[0])
        elif patterns:
            self.open_pattern(patterns[0])
        elif audio_paths:
            mapping = self.library_service.smart_assign(audio_paths, self.kit.machine)
            if not mapping:
                self.load_pad(self._selected_pad_index(), audio_paths[0])
            else:
                for index, path in sorted(mapping.items()):
                    self.load_pad(index, path)
            self.status.showMessage(
                f"Loaded {len(mapping) or 1} sample(s) from dropped files"
            )
        event.acceptProposedAction()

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

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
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
