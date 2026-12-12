"""USB MIDI and diagnostics GUI behavior."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .qt_components import UsbTransferWorker
from .usb_midi import TRHardwareError, list_midi_ports


class UsbGuiMixin:
    def _build_usb_panel(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        page_title = QLabel("USB HARDWARE TRANSFER")
        page_title.setObjectName("sectionTitle")
        layout.addWidget(page_title)

        connection_panel = QFrame()
        connection_panel.setObjectName("sectionPanel")
        connection_layout = QVBoxLayout(connection_panel)
        connection_layout.setContentsMargins(12, 10, 12, 10)
        connection_layout.setSpacing(8)
        ports_header = QHBoxLayout()
        ports_title = QLabel("MIDI CONNECTION")
        ports_title.setObjectName("sectionTitle")
        ports_header.addWidget(ports_title)
        ports_header.addStretch()
        refresh_ports = QPushButton("Refresh Ports")
        refresh_ports.clicked.connect(self.refresh_midi_ports)
        ports_header.addWidget(refresh_ports)
        connection_layout.addLayout(ports_header)

        self.midi_inputs_label = QLabel()
        self.midi_inputs_label.setObjectName("sampleName")
        self.midi_outputs_label = QLabel()
        self.midi_outputs_label.setObjectName("sampleName")
        connection_layout.addWidget(self.midi_inputs_label)
        connection_layout.addWidget(self.midi_outputs_label)
        self.refresh_midi_ports()
        layout.addWidget(connection_panel)

        transfer_panel = QFrame()
        transfer_panel.setObjectName("sectionPanel")
        transfer_layout = QVBoxLayout(transfer_panel)
        transfer_layout.setContentsMargins(12, 10, 12, 10)
        transfer_layout.setSpacing(8)
        transfer_title = QLabel("KIT TRANSFER")
        transfer_title.setObjectName("sectionTitle")
        transfer_layout.addWidget(transfer_title)
        slot_layout = QHBoxLayout()
        slot_layout.addWidget(QLabel("Destination Slot"))
        self.usb_slot = QSpinBox()
        self.usb_slot.setRange(1, 128)
        self.usb_slot.setValue(1)
        slot_layout.addWidget(self.usb_slot)
        self.usb_preflight_button = QPushButton("Preflight")
        self.usb_preflight_button.clicked.connect(self.usb_preflight)
        self.usb_send_button = QPushButton("Send Kit")
        self.usb_send_button.setObjectName("primaryButton")
        self.usb_send_button.clicked.connect(self.usb_send)
        self.usb_cancel_button = QPushButton("Cancel Transfer")
        self.usb_cancel_button.clicked.connect(self.cancel_usb_transfer)
        self.usb_cancel_button.setEnabled(False)
        slot_layout.addWidget(self.usb_preflight_button)
        slot_layout.addWidget(self.usb_send_button)
        slot_layout.addWidget(self.usb_cancel_button)
        slot_layout.addStretch()
        transfer_layout.addLayout(slot_layout)

        self.usb_progress = QProgressBar()
        self.usb_progress.setRange(0, 100)
        self.usb_progress.setValue(0)
        self.usb_progress.setTextVisible(True)
        transfer_layout.addWidget(self.usb_progress)
        layout.addWidget(transfer_panel)

        log_title = QLabel("TRANSFER LOG")
        log_title.setObjectName("sectionTitle")
        layout.addWidget(log_title)
        self.usb_log = QTextEdit()
        self.usb_log.setReadOnly(True)
        self.usb_log.setPlaceholderText(
            "Run Preflight to inspect capacity, then send the current kit."
        )
        self.usb_log.setAccessibleName("USB and diagnostics log")
        layout.addWidget(self.usb_log)

        diag_btn = QPushButton("Open Full Diagnostics")
        diag_btn.clicked.connect(self.open_diagnostics)
        layout.addWidget(diag_btn)
        return page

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
            ready = bool(plan["sufficient_memory"]) and bool(
                plan["sufficient_tone_slots"]
            )
            self.usb_progress.setValue(0)
            self.status.showMessage(
                "USB preflight passed" if ready else "USB preflight needs attention"
            )
        except Exception as exc:
            QMessageBox.critical(self, "USB Preflight Error", str(exc))

    def cancel_usb_transfer(self) -> None:
        if self.usb_worker is None or not self.usb_worker.isRunning():
            self.status.showMessage("No USB transfer is running")
            return
        self.usb_worker.cancel()
        self.usb_log.append("USB transfer cancellation requested.")

    def usb_send(self) -> None:
        if self.usb_worker is not None and self.usb_worker.isRunning():
            self.status.showMessage("A USB transfer is already running")
            return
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
        self.usb_progress.setValue(0)
        self.usb_preflight_button.setEnabled(False)
        self.usb_send_button.setEnabled(False)
        self.usb_cancel_button.setEnabled(True)
        worker.status_changed.connect(lambda message: self.usb_log.append(message))
        worker.progress_changed.connect(self.usb_progress.setValue)

        def completed(result: object) -> None:
            self.usb_log.append(
                f"Uploaded: {result['uploaded_samples']} sample(s); "
                f"reused: {result['reused_samples']} sample(s)"
            )
            self.usb_progress.setValue(100)
            self.status.showMessage("USB transfer completed")
            self._usb_transfer_finished()

        def failed(exc: BaseException) -> None:
            if (
                isinstance(exc, TRHardwareError)
                and str(exc) == "USB transfer cancelled."
            ):
                self.usb_log.append("USB transfer cancelled.")
                self.status.showMessage("USB transfer cancelled")
            else:
                QMessageBox.critical(self, "USB Transfer Error", str(exc))
            self._usb_transfer_finished()

        worker.finished_result.connect(completed)
        worker.failed.connect(failed)
        worker.start()

    def _usb_transfer_finished(self) -> None:
        self.usb_preflight_button.setEnabled(True)
        self.usb_send_button.setEnabled(True)
        self.usb_cancel_button.setEnabled(False)
        self._refresh_pad_buttons()

    def refresh_midi_ports(self) -> None:
        ports = list_midi_ports()
        self.midi_inputs_label.setText(
            "MIDI Inputs: " + (", ".join(ports["inputs"]) or "None detected")
        )
        self.midi_outputs_label.setText(
            "MIDI Outputs: " + (", ".join(ports["outputs"]) or "None detected")
        )
