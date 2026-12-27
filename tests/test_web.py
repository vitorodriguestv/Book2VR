"""The new window (ui/web_window.py): what the page asks for is what the classic window does. Own temp folder,
never the real data.
Run: .venv\\Scripts\\python.exe tests\\test_web.py [folder for pictures]"""
import json
import os
import sys
import time

from PySide6 import QtWebEngineWidgets  # noqa: F401 - must be imported before the QApplication that test_fixes makes

import test_fixes as tf
from test_fixes import app, db, mw, opts, paths, pump

os.environ.pop("QT_QPA_PLATFORM", None)
from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDropEvent  # noqa: E402

from Book2VR.core import errlog  # noqa: E402
from Book2VR.ui import web_window as ww  # noqa: E402

assert paths.DB_PATH.startswith(tf.TMP)
mw.MainWindow._update_taskbar_title = lambda self: None
ERRORS = []
errlog.log = lambda where, e=None: ERRORS.append(f"{where}: {e}")

w = ww.WebWindow(standalone=False)
w.setWindowTitle("Book2VR test")
assert w.db.db_path.startswith(tf.TMP)
assert os.environ["KIT_PREFS"] == tf.TMP
w.settings["output_dir"] = os.path.join(tf.TMP, "out")
w.settings["output_presets"] = {"Books": w.settings["output_dir"]}
w.settings["notify"] = False
w.resize(1360, 860)
w.show()


def js(code, secs=8):
    got = []
    w.page_.runJavaScript(code, 0, got.append)
    pump(lambda: bool(got), secs)
    return got[0] if got else None


def shown(code, secs=15):
    end = time.time() + secs
    while time.time() < end:
        if js(code):
            return True
        pump(lambda: False, 0.1)
    raise AssertionError(f"not shown: {code}\n{ERRORS}\n{js('document.body.innerText')}")


def shot(name):
    if len(sys.argv) > 1:
        pump(lambda: False, 0.8)
        assert w.view.grab().save(f"{sys.argv[1]}/{name}.png")


def act(name, **args):
    """As the page does it: through the bridge."""
    w.bridge_web.act(name, json.dumps(args))
    pump(lambda: False, 0.2)


def go(title):
    js(f"[...document.querySelectorAll('.nav')].find(b => b.title === '{title}').click()")


def dialog_button(label):
    js(f"[...document.querySelectorAll('.dlg footer button')].find(b => b.textContent === '{label}').click()")
    pump(lambda: False, 0.4)


assert pump(lambda: w._ready, 30), ERRORS
shown("document.querySelector('.empty h2')?.textContent === 'The shelf is empty'")

# books dropped from Explorer reach the shelf
pdf, epub = tf.make_pdf("Night <b>trains</b>.pdf".replace("<", "(").replace(">", ")").replace("/", "")), tf.make_epub()
second = tf.make_pdf("Rivers and Law.pdf", pages=12)
mime = QMimeData()
mime.setUrls([QUrl.fromLocalFile(p) for p in (pdf, epub, second)])
for kind in (QDragEnterEvent, QDropEvent):
    app.sendEvent(w.windowHandle(), kind(QPoint(600, 300), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                         Qt.KeyboardModifier.NoModifier))
assert len(w.staged) == 3, w.staged
shown("document.querySelectorAll('.k-spine').length === 3")
js("[...document.querySelectorAll('.k-spine')].find(b => b.title === 'two figs').click()")
shown("document.querySelector('.k-under')?.textContent.includes('A B')")
shot("shelf")

# the open book: the page as a picture, the note built piece by piece
act("open", path=epub)
shown("document.querySelector('.k-right h1')?.textContent.includes('Chapter 1')")
shown("!!document.querySelector('.k-right img') && document.querySelector('.k-right img').naturalWidth > 0")
assert not js("!!document.querySelector('.k-missing')")
shot("book-epub")
act("open", path=pdf)
shown("document.querySelector('.k-right')?.textContent.includes('normal sentence')")
shown("document.querySelector('.k-left img')?.naturalWidth > 0")
shown("document.querySelector('.k-turn')?.textContent.includes('Page 1 of 5')")
js("[...document.querySelectorAll('.k-turn button')].find(b => b.textContent === 'Next page').click()")
shown("document.querySelector('.k-turn')?.textContent.includes('Page 2 of 5')")
assert not js("!!document.querySelector('.k-missing')"), "a picture of the book is shown as missing"
assert js("document.querySelector('.k-turn').getBoundingClientRect().bottom <= innerHeight"), "the page turner is off the screen"
shot("book-pdf")
act("web_is_not_an_action")
assert any("unknown action" in e for e in ERRORS)
ERRORS.clear()

# text from a book never becomes HTML in the page
tree = ww._Tree({})
tree.feed('<p onclick="x()">a<script>bad()</script><img src="file:///C:/secret.png"><a href="javascript:x">y</a></p>')
flat = json.dumps(tree.root)
assert not any(bad in flat for bad in ("onclick", "bad()", "secret", "javascript")), flat

# pick chapters, and options for one book
act("chapters_save", path=epub, rows=[{"index": 1, "title": "First"}])
assert next(s for s in w.staged if s["path"] == epub)["selected_chapters"] == [{"index": 1, "title": "First"}]
act("own_ask", key=["book", pdf])
shown("!!document.querySelector('.dlg')")
shot("own-options")
js("document.querySelector('.dlg input').value = 'Better title'; document.querySelector('.dlg input').dispatchEvent(new Event('input'))")
dialog_button("Save")
assert next(s for s in w.staged if s["path"] == pdf)["opts_override"]["meta_override"] == {"title": "Better title"}, w.staged

# the shelf: take off and undo, clear and undo
act("take_off", paths=[epub])
assert len(w.staged) == 2
act("undo")
assert [s["path"] for s in w.staged] == [pdf, epub, second]
act("take_off", paths=[pdf, epub, second])
assert not w.staged
act("undo")
assert len(w.staged) == 3

# options and settings reach the classic widgets and the database
act("option", key="split_chapters", value=True)
act("option", key="custom_yaml", value="status: unread")
act("option", key="ocr_mode", value="off")
act("option", key="filename_template", value="{title} - {author}")
got = w.get_options()
assert (got["split_chapters"], got["custom_yaml"], got["ocr_mode"], got["filename_template"]) == \
    (True, "status: unread", "off", "{title} - {author}"), got
act("quick", key="split", value=False)
assert not w.get_options()["split_chapters"]
act("setting", key="parallel", value=99)
assert w.db.load_settings()["parallel"] == 8
act("setting", key="parallel", value=1)
act("theme", value="dark")
assert w.db.load_ui_state()["web_theme"] == "dark"
act("theme", value="light")

# queue: convert, report, reorder, remove with undo; history
w.staged[:] = [s for s in w.staged]
act("option", key="group_folder", value="always")
act("convert_all", start=False)
assert not w.staged and len(w.items) == 3, w.items
shown("document.querySelectorAll('.item').length === 3")
ids = [i["id"] for i in w.items]
act("reorder", ident=ids[2], before=ids[0])
assert [i["id"] for i in w.items] == [ids[2], ids[0], ids[1]]
act("queue", what="up", ids=[ids[1]])
assert [i["id"] for i in w.items] == [ids[2], ids[1], ids[0]]
act("queue", what="remove", ids=[ids[2], ids[1]])
assert [i["id"] for i in w.items] == [ids[0]]
act("undo")
assert [i["id"] for i in w.items] == [ids[2], ids[1], ids[0]]
act("queue", what="start")
assert pump(lambda: not w.workers and all(i["status"] in ("done", "error") for i in w.items), 90), w.items
assert all(i["status"] == "done" for i in w.items), [i["msg"] for i in w.items]
assert all(i["main_file"].startswith(tf.TMP) for i in w.items), w.items
shown("[...document.querySelectorAll('.item')].every(x => x.textContent.includes('Done'))")
shot("queue")
act("report", where="queue", id=ids[0])
shown("!!document.querySelector('.b-report')")
dialog_button("Close")
act("queue", what="clear_done")
assert not w.items
act("undo")
assert len(w.items) == 3
go("History")
shown("document.querySelectorAll('.tbl tbody tr').length === 3")
shot("history")
go("Shelf")
pump(lambda: False, 0.4)
assert w.tabs.currentIndex() == 0, "the hidden tabs did not follow the page"
act("history", what="again", ids=[w.history[0]["id"]])
shown("document.querySelector('.top h1').textContent === 'Queue'")
go("History")
assert len(w.items) == 4
pump(lambda: not w.workers, 60)
act("history", what="clear")
assert not w.history

for name in ("Options", "Settings", "Shelf", "Open book", "Queue"):
    go(name)
    pump(lambda: False, 1.5 if name == "Settings" else 0.5)
    shot(name.lower().replace(" ", "-") + "-page")
go("Settings")
shown("document.body.textContent.includes('Pandoc:')")
go("Options")
shown("document.querySelectorAll('.set section').length === 4")
assert js("document.querySelector('.log') === null")
js("[...document.querySelectorAll('.nav')].find(b => b.title === 'Activity log').click()")
shown("document.querySelectorAll('.log li').length > 0")
shot("log")
js("document.documentElement.dataset.theme = 'dark'")
go("Shelf")
shot("shelf-dark")

bad = [e for e in ERRORS if e.startswith(("web/", "ui/web_window"))]
assert not bad, bad
assert w.shutdown(confirm=False)
print("web window: all checks passed")
sys.stdout.flush()
import ctypes  # noqa: E402

ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)
