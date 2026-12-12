"""Reusable PySide6 widgets and workers."""

from __future__ import annotations

import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QThread, QSize, Signal
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

from .library import LibraryItem, LibraryScanCancelled
from .services import UsbService
from .services import LibraryService


class SampleWaveform(QWidget):
    """Compact stereo/mono waveform viewer for the selected pad sample."""

    selectionChanged = Signal(float, float)

    def __init__(self) -> None:
        super().__init__()
        self.audio = None
        self.sample_rate = 44100
        self.name = ""
        self.channels = 1
        self.start_marker = 0.0
        self.end_marker = 1.0
        self._drag_marker = None
        self.setMinimumHeight(112)
        self.setMaximumHeight(150)
        self.setAccessibleName("Sample waveform")
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)

    def sizeHint(self) -> QSize:
        return QSize(760, 150)

    def minimumSizeHint(self) -> QSize:
        return QSize(1, 112)

    def set_audio(self, audio, sample_rate: int = 44100, name: str = "") -> None:
        self.audio = audio
        self.sample_rate = int(sample_rate)
        self.name = name
        if audio is None:
            arr = None
        else:
            import numpy as np
            arr = np.asarray(audio)
        if arr is not None and arr.ndim == 2:
            self.channels = max(1, int(arr.shape[1]))
        else:
            self.channels = 1
        self.update()

    def clear(self) -> None:
        self.audio = None
        self.name = ""
        self.channels = 1
        self.start_marker = 0.0
        self.end_marker = 1.0
        self.update()

    def set_markers(self, start: float = 0.0, end: float = 1.0) -> None:
        self.start_marker = max(0.0, min(1.0, float(start)))
        self.end_marker = max(self.start_marker, min(1.0, float(end)))
        self.update()

    def _x_to_fraction(self, x: int) -> float:
        if self.width() <= 1:
            return 0.0
        return max(0.0, min(1.0, float(x) / float(self.width())))

    def mousePressEvent(self, event) -> None:
        if self.audio is None:
            return
        fraction = self._x_to_fraction(event.position().x())
        start_x = self.start_marker * self.width()
        end_x = self.end_marker * self.width()
        if abs(fraction * self.width() - start_x) <= abs(fraction * self.width() - end_x):
            self._drag_marker = "start"
        else:
            self._drag_marker = "end"
        self._update_drag_marker(fraction)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_marker is not None:
            self._update_drag_marker(self._x_to_fraction(event.position().x()))

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_marker is not None:
            self.selectionChanged.emit(self.start_marker, self.end_marker)
        self._drag_marker = None

    def _update_drag_marker(self, fraction: float) -> None:
        if self._drag_marker == "start":
            self.start_marker = min(fraction, max(0.0, self.end_marker - 0.01))
        elif self._drag_marker == "end":
            self.end_marker = max(fraction, min(1.0, self.start_marker + 0.01))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0C111B"))

        width = max(1, self.width())
        height = max(1, self.height())
        center = height // 2
        painter.setPen(QPen(QColor("#20283A"), 1))
        painter.drawLine(0, height // 2, width, height // 2)
        for x in range(0, width, max(1, width // 8)):
            painter.drawLine(x, 0, x, height)
        for y in range(0, height, max(1, height // 4)):
            painter.drawLine(0, y, width, y)

        if self.audio is None:
            painter.setPen(QPen(QColor("#69758A"), 1))
            painter.drawText(self.rect(), Qt.AlignCenter, "NO SAMPLE")
            painter.end()
            return

        try:
            import numpy as np

            audio = np.asarray(self.audio)
            if audio.ndim == 2:
                if audio.shape[1] > 1:
                    audio = np.max(np.abs(audio), axis=1) * np.sign(
                        audio[np.arange(audio.shape[0]), np.argmax(np.abs(audio), axis=1)]
                    )
                else:
                    audio = audio[:, 0]
            if audio.size == 0:
                return
            if np.issubdtype(audio.dtype, np.integer):
                audio = audio.astype(np.float32) / 32768.0
            else:
                audio = np.asarray(audio, dtype=np.float32)

            bins = np.linspace(0, audio.size, width + 1, dtype=np.int64)
            lows = np.zeros(width, dtype=np.float32)
            highs = np.zeros(width, dtype=np.float32)
            for x in range(width):
                start = int(bins[x])
                end = max(start + 1, int(bins[x + 1]))
                chunk = audio[start:min(end, audio.size)]
                if chunk.size:
                    lows[x] = float(np.min(chunk))
                    highs[x] = float(np.max(chunk))

            global_peak = max(
                0.0001,
                float(np.max(np.abs(lows))),
                float(np.max(np.abs(highs))),
            )
            scale = (height - 20) / (2.0 * global_peak)

            gradient = QLinearGradient(0, 0, 0, height)
            gradient.setColorAt(0.0, QColor("#F06AFF"))
            gradient.setColorAt(0.5, QColor("#B84CFF"))
            gradient.setColorAt(1.0, QColor("#7C3AED"))
            painter.setPen(Qt.NoPen)
            painter.setBrush(gradient)

            for x in range(width):
                y1 = int(round(center - highs[x] * scale))
                y2 = int(round(center - lows[x] * scale))
                if y2 < y1:
                    y1, y2 = y2, y1
                y1 = max(3, min(height - 3, y1))
                y2 = max(3, min(height - 3, y2))
                painter.drawRect(x, y1, 1, max(1, y2 - y1))

            selection_left = int(round(self.start_marker * width))
            selection_right = int(round(self.end_marker * width))
            if selection_right > selection_left:
                painter.fillRect(
                    selection_left,
                    14,
                    selection_right - selection_left,
                    height - 28,
                    QColor(255, 122, 26, 28),
                )

            painter.setPen(QPen(QColor("#FF9D45"), 2))
            painter.drawLine(selection_left, 12, selection_left, height - 12)
            painter.drawLine(selection_right, 12, selection_right, height - 12)
            painter.fillRect(selection_left - 3, 10, 7, 10, QColor("#FF9D45"))
            painter.fillRect(selection_right - 3, height - 20, 7, 10, QColor("#FF9D45"))

            painter.setPen(QPen(QColor("#E8A7FF"), 1))
            previous = None
            for x in range(0, width, 2):
                y = int(round(center - highs[x] * scale))
                y = max(3, min(height - 3, y))
                if previous is not None:
                    painter.drawLine(previous[0], previous[1], x, y)
                previous = (x, y)

            duration = audio.size / max(1, self.sample_rate)
            peak_db = 20.0 * np.log10(max(global_peak, 1e-6))
            rms = float(np.sqrt(np.mean(audio * audio)))
            rms_db = 20.0 * np.log10(max(rms, 1e-6))
            channel_text = "MONO" if self.channels == 1 else f"{self.channels} CH"
            detail_text = (
                f"{self.name or 'SAMPLE'}  |  "
                f"{duration:.3f}s  |  {self.sample_rate:,} Hz  |  {channel_text}"
            )
            painter.setPen(QPen(QColor("#A9AFC0"), 1))
            painter.drawText(6, 13, detail_text)
            painter.drawText(
                6,
                height - 7,
                f"IN {duration * self.start_marker:.3f}s  OUT {duration * self.end_marker:.3f}s",
            )
            painter.drawText(
                width - 118,
                height - 7,
                f"Peak {peak_db:.1f} dB  RMS {rms_db:.1f}",
            )
        except Exception:
            return
        finally:
            painter.end()


class LibraryTableModel(QAbstractTableModel):
    HEADERS = ("File / Kit Name", "Category", "Duration", "Type")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.items: list[LibraryItem] = []
        self.sort_column = 0
        self.sort_order = Qt.AscendingOrder

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        return super().headerData(section, orientation, role)

    def item_at(self, index: QModelIndex) -> LibraryItem | None:
        return self.items[index.row()] if index.isValid() else None

    @staticmethod
    def _file_type(item: LibraryItem) -> str:
        return "KIT" if item.is_kit_file else os.path.splitext(item.path)[1][1:].upper()

    def data(self, index, role=Qt.DisplayRole):
        item = self.item_at(index)
        if item is None:
            return None
        if role == Qt.ToolTipRole:
            return f"{item.name} [{item.category_label}]\n{item.path}"
        if role == Qt.DisplayRole:
            match index.column():
                case 0:
                    return item.name
                case 1:
                    return item.category_label
                case 2:
                    return f"{item.duration_sec:.2f}s"
                case 3:
                    return self._file_type(item)
        return None

    def _sort_items(self) -> None:
        keys = (
            lambda item: item.name.casefold(),
            lambda item: item.category_label.casefold(),
            lambda item: item.duration_sec,
            self._file_type,
        )
        self.items.sort(
            key=keys[self.sort_column], reverse=self.sort_order == Qt.DescendingOrder
        )

    def set_items(self, items: list[LibraryItem]) -> None:
        self.beginResetModel()
        self.items = items
        self._sort_items()
        self.endResetModel()

    def sort(self, column, order=Qt.AscendingOrder) -> None:
        if not 0 <= column < len(self.HEADERS):
            return
        self.sort_column, self.sort_order = column, order
        self.layoutAboutToBeChanged.emit()
        indexes = self.persistentIndexList()
        old_paths = [self.items[index.row()].path for index in indexes]
        self._sort_items()
        if indexes:
            paths = set(old_paths)
            rows = {
                item.path: row for row, item in enumerate(self.items) if item.path in paths
            }
            new_indexes = [
                self.index(rows[path], index.column())
                for index, path in zip(indexes, old_paths)
            ]
            self.changePersistentIndexList(indexes, new_indexes)
        self.layoutChanged.emit()


class LibraryScanWorker(QThread):
    finished_items = Signal(object)
    cancelled = Signal()
    failed = Signal(object)
    progress = Signal(str, int, int, str)

    def __init__(
        self,
        roots: list[str],
        tags_by_path: dict[str, list[str]] | None = None,
    ) -> None:
        super().__init__()
        self.roots = roots
        self.tags_by_path = tags_by_path or {}

    def run(self) -> None:
        try:
            self.finished_items.emit(
                LibraryService().scan(
                    self.roots,
                    self.tags_by_path,
                    progress=self.progress.emit,
                    is_cancelled=self.isInterruptionRequested,
                )
            )
        except LibraryScanCancelled:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(exc)


class UsbTransferWorker(QThread):
    progress_changed = Signal(int)
    status_changed = Signal(str)
    finished_result = Signal(object)
    failed = Signal(object)

    def __init__(self, kit, slot: int) -> None:
        super().__init__()
        self.kit = kit
        self.slot = slot
        self.cancel_requested = False

    def cancel(self) -> None:
        self.cancel_requested = True

    def run(self) -> None:
        try:
            usb = UsbService()
            plan = usb.preflight(self.kit, self.slot)
            if not plan["sufficient_memory"] or not plan["sufficient_tone_slots"]:
                raise RuntimeError(
                    "Hardware preflight failed: "
                    f"{plan['new_sample_bytes']} bytes requested; "
                    f"{plan['free_bytes']} bytes and "
                    f"{plan['free_tones']} tone slots available."
                )
            result = usb.upload(
                self.kit,
                self.slot,
                status_cb=self.status_changed.emit,
                progress_cb=self.progress_changed.emit,
                cancel_cb=lambda: self.cancel_requested,
            )
            self.finished_result.emit(result)
        except Exception as exc:
            self.failed.emit(exc)


class PadButton(QPushButton):
    loadRequested = Signal(int)

    def __init__(self, pad_id: str, label: str, pad_index: int) -> None:
        super().__init__()
        self.pad_index = pad_index
        self.pad_id = pad_id
        self.setObjectName(f"pad-{pad_id}")
        self.setAccessibleName(f"Pad {pad_index + 1}, {label}")
        self.setAccessibleDescription(f"Load or preview sample for pad {pad_id}")
        self.setMinimumSize(96, 96)
        self.setMaximumSize(96, 96)
        self.setFixedSize(96, 96)
        self.setText(f"{pad_id}\n(empty)")

        self.load_button = QPushButton("↥", self)
        self.load_button.setObjectName("padLoadIcon")
        self.load_button.setAccessibleName(f"Load sample for pad {pad_id}")
        self.load_button.setToolTip(f"Load sample for pad {pad_id}")
        self.load_button.setFixedSize(24, 24)
        self.load_button.setStyleSheet(
            """
            QPushButton {
                background: #45505E;
                color: #FFFFFF;
                border: 1px solid #AAB3C2;
                border-radius: 12px;
                font-size: 12pt;
                font-weight: 700;
                padding: 0;
            }
            QPushButton:hover { background: #647187; border-color: #FFFFFF; }
            """
        )
        self.load_button.clicked.connect(
            lambda checked=False: self.loadRequested.emit(self.pad_index)
        )
        self.load_button.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.load_button.move(max(4, self.width() - 30), 5)
