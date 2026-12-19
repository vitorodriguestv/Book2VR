"""Fusion dark theme, Windows DWM dark title bar, and custom asset styling for Book2VR."""
import sys
from PySide6.QtGui import QColor, QPalette
from Book2VR.core import paths
from Book2VR.core import errlog

BG, PANEL, FIELD, BORDER = "#1b1c1f", "#24262b", "#2d3036", "#3a3d44"
FG, MUTED, ACCENT, ACCENT_HI, SELECT = "#e8e9ec", "#9aa0aa", "#7c5cf0", "#9b82ff", "#3d4a63"
OK, WARN, ERR = "#46a758", "#f5a524", "#f87171"


def apply_dark_titlebar(widget):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        val = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception as _e:
        errlog.log("ui/styles.py:apply_dark_titlebar", _e)


def _url(asset_name):
    return paths.asset(asset_name).replace("\\", "/")


def build_palette():
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(BG))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(FG))
    pal.setColor(QPalette.ColorRole.Base, QColor(PANEL))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#272a30"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(PANEL))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(FG))
    pal.setColor(QPalette.ColorRole.Text, QColor(FG))
    pal.setColor(QPalette.ColorRole.Button, QColor(FIELD))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(FG))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(SELECT))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(FG))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(MUTED))
    return pal


def build_stylesheet():
    return f"""
    QWidget {{ background-color: {BG}; color: {FG}; font-family: "Segoe UI", "DejaVu Sans", sans-serif; font-size: 10pt; }}
    QDialog {{ background-color: {BG}; }}
    QGroupBox {{ border: 1px solid {BORDER}; border-radius: 5px; margin-top: 10px; padding: 10px 8px 8px 8px; font-weight: bold; color: {ACCENT_HI}; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 5px; }}
    QLabel[muted="true"] {{ color: {MUTED}; }}
    QPushButton {{ background-color: {FIELD}; color: {FG}; border: 1px solid {BORDER}; border-radius: 4px; padding: 5px 12px; }}
    QPushButton:hover {{ background-color: #383c44; }}
    QPushButton:pressed {{ background-color: {SELECT}; }}
    QPushButton:disabled {{ background-color: {PANEL}; color: {MUTED}; }}
    QPushButton[accent="true"] {{ background-color: {ACCENT}; border-color: {ACCENT}; color: #ffffff; font-weight: bold; }}
    QPushButton[accent="true"]:hover {{ background-color: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
    QPushButton[danger="true"] {{ background-color: #b91c1c; border-color: #b91c1c; color: #ffffff; font-weight: bold; }}
    QLineEdit, QPlainTextEdit, QTextBrowser, QComboBox, QSpinBox {{ background-color: {FIELD}; color: {FG}; border: 1px solid {BORDER}; border-radius: 4px; padding: 4px 6px; selection-background-color: {SELECT}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox::down-arrow {{ image: url("{_url("chevron_down.png")}"); width: 10px; height: 6px; }}
    QComboBox QAbstractItemView {{ background-color: {PANEL}; color: {FG}; border: 1px solid {BORDER}; selection-background-color: {SELECT}; outline: 0; }}
    QSpinBox {{ padding-right: 20px; }}
    QSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 18px; border-left: 1px solid {BORDER}; background-color: {FIELD}; }}
    QSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 18px; border-left: 1px solid {BORDER}; background-color: {FIELD}; }}
    QSpinBox::up-arrow {{ image: url("{_url("arrow_up.png")}"); width: 8px; height: 5px; }}
    QSpinBox::down-arrow {{ image: url("{_url("arrow_down.png")}"); width: 8px; height: 5px; }}
    QCheckBox {{ spacing: 7px; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #5a5f69; border-radius: 3px; background-color: {FIELD}; }}
    QCheckBox::indicator:checked {{ background-color: {ACCENT}; border-color: {ACCENT}; image: url("{_url("tick_black.png")}"); }}
    QTabWidget::pane {{ border: 1px solid {BORDER}; background-color: {BG}; }}
    QTabBar::tab {{ background-color: {PANEL}; color: {MUTED}; border: 1px solid {BORDER}; border-bottom: none; padding: 6px 14px; margin-right: 2px; }}
    QTabBar::tab:selected {{ background-color: {BG}; color: {FG}; font-weight: bold; }}
    QTableWidget {{ background-color: {PANEL}; alternate-background-color: #272a30; gridline-color: {BORDER}; border: 1px solid {BORDER}; selection-background-color: {SELECT}; selection-color: {FG}; }}
    QHeaderView::section {{ background-color: {FIELD}; color: {FG}; padding: 5px 8px; border: 1px solid {BORDER}; font-weight: bold; }}
    QSplitter::handle {{ background-color: {BORDER}; width: 2px; height: 2px; }}
    QSplitter::handle:hover {{ background-color: {ACCENT}; }}
    QScrollBar:vertical {{ background: {PANEL}; width: 11px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: #454a53; min-height: 24px; border-radius: 4px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar:horizontal {{ background: {PANEL}; height: 11px; margin: 0; }}
    QScrollBar::handle:horizontal {{ background: #454a53; min-width: 24px; border-radius: 4px; }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
    """
