"""Theme constants, colors, and GUI stylesheet helpers."""

from __future__ import annotations

GUI_THEMES = {
    "ASCII Dark": {
        "window": "#111318",
        "panel": "#171B24",
        "header": "#252A34",
        "control": "#252A34",
        "control_hover": "#343B49",
        "border": "#454C5A",
        "text": "#F2F4F8",
        "muted": "#AAB3C2",
        "accent": "#FF7A1A",
        "signal": "#00E5A8",
    },
    "TR-8S Machine": {
        "window": "#15171A",
        "panel": "#202326",
        "header": "#2B2E32",
        "control": "#34373B",
        "control_hover": "#45494E",
        "border": "#646A70",
        "text": "#F4F1E8",
        "muted": "#BBBDB8",
        "accent": "#FF4B1F",
        "signal": "#FFB000",
    },
    "TR-6S Machine": {
        "window": "#12171C",
        "panel": "#1B252C",
        "header": "#26343C",
        "control": "#2C3B44",
        "control_hover": "#3B4E58",
        "border": "#566B76",
        "text": "#F5F7F8",
        "muted": "#BAC7CC",
        "accent": "#00AFCB",
        "signal": "#FF6A45",
    },
}

HARDWARE_PAD_COLORS = [
    "#FF2538",
    "#FF7900",
    "#FFD400",
    "#A5FF00",
    "#00C864",
    "#00CBE6",
    "#67B7FF",
    "#3568FF",
    "#8747FF",
    "#E000FF",
    "#FF55A5",
    "#F5F7F8",
]


def hardware_pad_color(color_index: int, fallback: int = 0) -> str:
    index = max(0, min(11, int(color_index if color_index is not None else fallback)))
    return HARDWARE_PAD_COLORS[index]


def hardware_pan_text(pan: int) -> str:
    pan = max(0, min(127, int(pan)))
    if pan < 64:
        return f"L{64 - pan}"
    if pan > 64:
        return f"R{pan - 64}"
    return "C"


class GuiThemeMixin:
    def _apply_accessible_theme(self) -> None:
        theme_name = str(self.settings.get("theme", "ASCII Dark"))
        palette = GUI_THEMES.get(theme_name, GUI_THEMES["ASCII Dark"])
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget {{ background: {palette["window"]}; color: {palette["text"]}; }}
            #workstationHeader {{ background: {palette["header"]}; border-bottom: 1px solid {palette["border"]}; }}
            #appTitle {{ color: {palette["text"]}; font-size: 12pt; font-weight: 700; letter-spacing: 0.3px; }}
            #memoryLabel {{ color: {palette["signal"]}; font-weight: 700; }}
            #padsSection {{ background: {palette["panel"]}; }}
            #sectionTitle {{ color: {palette["text"]}; font-size: 11pt; font-weight: 700; }}
            #sampleName {{ color: {palette["muted"]}; }}
            #waveform {{ border: 1px solid {palette["border"]}; }}
            #controlPanel, #sectionPanel {{ background: {palette["panel"]}; border: 1px solid {palette["border"]}; border-radius: 4px; }}
            #padsScroll {{ background: {palette["panel"]}; border: 0; }}
            #editorScroll {{ background: transparent; border: 0; }}
            #primaryButton {{ background: {palette["accent"]}; color: #111111; border-color: {palette["accent"]}; font-weight: 700; }}
            #primaryButton:disabled {{ background: {palette["panel"]}; color: {palette["muted"]}; border-color: {palette["border"]}; }}
            QPushButton {{ background: {palette["control"]}; border: 1px solid {palette["border"]}; padding: 4px 9px; min-height: 26px; border-radius: 3px; }}
            QPushButton:hover {{ background: {palette["control_hover"]}; border-color: {palette["text"]}; }}
            QPushButton:pressed {{ background: #1B202A; }}
            QPushButton:focus {{ border: 2px solid {palette["accent"]}; }}
            QPushButton:disabled {{ color: {palette["muted"]}; border-color: {palette["border"]}; background: {palette["panel"]}; }}
            QPushButton:hover:disabled {{ background: {palette["panel"]}; border-color: {palette["border"]}; }}
            QCheckBox {{ spacing: 7px; }}
            QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid {palette["border"]}; background: {palette["panel"]}; }}
            QCheckBox::indicator:checked {{ background: {palette["accent"]}; border-color: {palette["accent"]}; }}
            #usbButton {{ background: #9E3023; border: 1px solid #D34B3A; }}
            #usbButton:disabled {{ background: {palette["panel"]}; border-color: {palette["border"]}; }}
            QLineEdit, QComboBox, QSpinBox, QListWidget, QTableWidget, QTextEdit {{
                background: {palette["panel"]}; color: {palette["text"]}; border: 1px solid {palette["border"]};
            }}
            QLineEdit, QComboBox, QSpinBox {{ min-height: 26px; padding-left: 6px; padding-right: 6px; }}
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 2px solid {palette["accent"]}; }}
            QTableWidget {{ alternate-background-color: {palette["window"]}; }}
            QTableWidget {{ gridline-color: {palette["border"]}; }}
            QTabWidget::pane {{ border: 0; }}
            QTabBar::tab {{
                background: {palette["panel"]}; color: {palette["muted"]}; border: 1px solid {palette["border"]};
                padding: 7px 16px; margin-right: 2px;
            }}
            QTabBar::tab:selected {{ background: {palette["header"]}; color: {palette["text"]}; border-bottom: 2px solid {palette["accent"]}; }}
            QTableWidget::item:selected, QListWidget::item:selected {{
                background: {palette["accent"]}; color: #111111;
            }}
            QHeaderView::section {{ background: {palette["header"]}; color: {palette["text"]}; }}
            QStatusBar {{ border-top: 1px solid {palette["border"]}; color: {palette["muted"]}; padding-left: 8px; }}
            QProgressBar {{ border: 1px solid {palette["border"]}; background: {palette["panel"]}; text-align: center; min-height: 22px; }}
            QProgressBar::chunk {{ background: {palette["accent"]}; }}
            QScrollBar::handle {{ background: {palette["border"]}; min-width: 28px; min-height: 28px; }}
            """
        )
