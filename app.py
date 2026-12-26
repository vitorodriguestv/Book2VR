"""Book2VR portable entry point."""
import os
import sys
import traceback

from PySide6 import QtWebEngineWidgets  # noqa: F401 - must be imported before the QApplication
from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox

APPS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APPS_DIR not in sys.path:
    sys.path.insert(0, APPS_DIR)

from Book2VR.core import APP_NAME, paths
from Book2VR.ui.main_window import MainWindow
from Book2VR.ui.styles import build_palette
from Book2VR.core import errlog


class NoWheelComboFilter(QObject):
    """Block mouse-wheel scrolling on all QComboBox widgets to prevent accidental changes."""
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and isinstance(obj, QComboBox):
            event.ignore()
            return True
        return super().eventFilter(obj, event)


def main():
    paths.ensure_dirs()
    if paths.IS_WIN:
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("vr.book2vr.app")
        except Exception as _e:
            errlog.log("app.py:main", _e)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setPalette(build_palette())

    wheel_filter = NoWheelComboFilter(app)
    app.installEventFilter(wheel_filter)

    icon_path = paths.asset("app_icon.ico") if paths.IS_WIN else paths.asset("app_icon.png")
    if os.path.isfile(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    if "--classic" in sys.argv:
        win = MainWindow()
    else:
        from Book2VR.ui.web_window import WebWindow, title_bar
        win = WebWindow()
        title_bar(win, win.theme() == "dark")
    win.show()
    from Book2VR.ui import titleline
    lines = titleline.start(app, win, "#8f70ff")  # noqa: F841 - the bright line on the title bars (Kit2VR)
    sys.exit(app.exec())


if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        os.makedirs(paths.LOGS, exist_ok=True)
        log_path = os.path.join(paths.LOGS, "crash.log")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(err + "\n")
        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(None, APP_NAME, f"Book2VR startup error:\n\n{err[-1200:]}\n\nSaved to: {log_path}")
        sys.exit(1)
