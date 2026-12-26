"""A bright line on the top edge of every window of an app, so dark title bars can be told apart.

Windows 10 does not let a program colour its title bar. The line is a thin window of its own that lies on the
top edge and belongs to the window under it: it moves, hides and closes with it, and clicks go through it.
The title bar stays the one of Windows (drag, snap, double click). No event filter: the web view does not like them.

The master is Kit2VR/kit/titleline.py: change it there, then copy it to the apps.
"""
import ctypes, sys
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

HEIGHT = 3
F = Qt.WindowType
WIN = sys.platform == "win32"
if WIN:
    from ctypes import wintypes as w         # Windows only: importing it elsewhere fails
    _u, _d = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")
    _u.SetWindowPos.argtypes = [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]
    _d.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]


def edges(hwnd):
    """What the eye sees of a window, in real pixels (Windows adds invisible borders)."""
    r = w.RECT()
    return r if _d.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) == 0 else None


class _Line(QWidget):
    def __init__(self, win, color):
        top = F.WindowStaysOnTopHint if win.flags() & F.WindowStaysOnTopHint else F.Widget
        super().__init__(None, F.Tool | F.FramelessWindowHint | F.WindowTransparentForInput | F.WindowDoesNotAcceptFocus | F.NoDropShadowWindowHint | top)
        self.win = win
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setMinimumSize(1, 1)
        self.color = QColor(color)
        self.winId(); self.windowHandle().setTransientParent(win)
        for s in (win.xChanged, win.yChanged, win.widthChanged, win.heightChanged, win.visibleChanged, win.windowStateChanged):
            s.connect(self.follow)
        self.late = QTimer(self); self.late.setSingleShot(True); self.late.setInterval(60); self.late.timeout.connect(self.place)
        self.follow()

    def paintEvent(self, _):                    # painted by hand: a style sheet of the app cannot change the colour
        QPainter(self).fillRect(self.rect(), self.color)

    def follow(self, *_):
        self.place(); self.late.start()          # once more when Windows has finished moving it

    def place(self):
        if not isValid(self.win): return
        if not self.win.isVisible() or self.win.windowState() in (Qt.WindowState.WindowMinimized, Qt.WindowState.WindowFullScreen):
            self.hide(); return
        r = edges(int(self.win.winId()))
        if r is None or r.right <= r.left: return
        if not self.isVisible(): self.show()
        _u.SetWindowPos(int(self.winId()), None, r.left, r.top, r.right - r.left, max(2, round(HEIGHT * self.win.devicePixelRatio())), 0x14)   # no focus, same depth


class TitleLines(QObject):
    """Gives a line to the main window at once and to each dialog when it opens."""
    def __init__(self, app, color):
        super().__init__(app)
        self.color, self.lines = color, []
        app.focusWindowChanged.connect(self.look)

    def look(self, win):
        if win is None or win.type() not in (F.Window, F.Dialog) or win.flags() & F.FramelessWindowHint: return
        self.add(win)

    def add(self, win):
        for l in self.lines[:]:
            if not isValid(l): self.lines.remove(l)
            elif not isValid(l.win): self.lines.remove(l); l.deleteLater()
        if not any(l.win == win for l in self.lines): self.lines.append(_Line(win, self.color))


def start(app, window, color):
    """After window.show(). A problem here must never stop the app."""
    if not WIN or app.platformName() != "windows": return None
    try:
        t = TitleLines(app, color); t.add(window.windowHandle()); return t
    except Exception as e:
        print("titleline:", e, file=sys.stderr); return None
