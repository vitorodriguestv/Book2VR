"""The new Book2VR window (Kit2VR look): a web page on top of the classic window.

The classic MainWindow is built as before but never shown: it stays the engine (shelf = its list of waiting books,
queue, history, options, preview). This class only shows its state in the page and passes the page's clicks to it, so
both windows behave the same. `python app.py --classic` opens the old look.
"""
from __future__ import annotations

import base64
import collections
import copy
import json
import os
import sys
import time
import webbrowser
from html.parser import HTMLParser

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog

from Book2VR.core import VERSION, db, engine, errlog, paths, updater
from Book2VR.ui import kitprefs

from . import main_window as mw
from .settings_dialog import open_folder

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")  # code, not data
PAGES = ("shelf", "options", "queue", "history", "shelf")        # the classic tabs, in order (the log is a panel)

# the classic widget behind each option: setting it runs the classic code (and its autosave)
OPTION_WIDGETS = {
    "flavor": "cb_flavor", "image_links": "cb_img_links", "attachments_folder": "ed_attach",
    "image_format": "cb_img_fmt", "image_quality": "sp_img_q", "image_max_width": "sp_img_maxw",
    "extract_images": "chk_images", "extract_cover": "chk_cover", "include_frontmatter": "chk_fm",
    "custom_tags": "ed_custom_tags", "custom_yaml": "ed_custom_yaml", "corrections_file": "ed_corrections",
    "include_toc": "chk_toc", "split_chapters": "chk_split", "obsidian_callouts": "chk_callouts",
    "auto_link_refs": "chk_autolink", "preserve_math": "chk_math", "preserve_footnotes": "chk_footnotes",
    "ocr_mode": "cb_ocr", "ocr_langs": "ed_ocr_langs", "pdf_header_footer_crop": "sp_hf_crop",
    "extract_scanned_figures": "chk_scanned_figs", "ocr_preprocess": "chk_ocr_prep", "pdf_cleanup": "chk_pdf_clean",
    "pdf_page_breaks": "chk_page_breaks", "overwrite_policy": "cb_overwrite", "group_folder": "cb_group",
    "filename_template": "tpl_builder", "wrap_lines": "cb_wrap", "extra_pandoc_args": "ed_extra_pandoc",
    "save_report": "chk_report", "claude_manifest": "chk_manifest",
}
SETTING_TYPES = {"output_dir": str, "mobi_engine": str, "calibre_path": str, "parallel": int,
                 "auto_retry_failed": bool, "notify": bool, "update_check_mode": str, "update_check_days": int}
TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "span", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th",
        "td", "blockquote", "pre", "code", "em", "strong", "b", "i", "a", "img", "br", "hr", "sup", "sub", "s", "del"}
VOID = {"br", "hr", "img", "meta", "link", "input"}
DROPPED = {"script", "style", "head", "title", "iframe", "object"}      # their text goes too


def _set_widget(box, value):
    if hasattr(box, "findData"):
        if box.findData(value) >= 0:
            box.setCurrentIndex(box.findData(value))
    elif hasattr(box, "setPlainText"):
        box.setPlainText(str(value))
    elif hasattr(box, "setChecked"):
        box.setChecked(bool(value))
    elif hasattr(box, "setValue"):
        box.setValue(int(value))
    else:
        box.setText(str(value))


class _Tree(HTMLParser):
    """The preview's HTML as a tree the page builds piece by piece: the book's own HTML never reaches the page."""

    def __init__(self, pictures):
        super().__init__(convert_charrefs=True)
        self.pictures = pictures            # only these file addresses may be shown
        self.root = ["div", {}, []]
        self.stack = [("", self.root)]
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in DROPPED:
            self.skip += 1
            return
        if self.skip or tag not in TAGS:
            return
        a, out = dict(attrs), {}
        style = a.get("style") or ""
        if "border-left:4px" in style:
            out["class"] = "k-call"
        elif "background:#f8f7fc" in style:
            out["class"] = "k-props"
        href = a.get("href") or ""
        if tag == "a":
            if href.startswith(("http://", "https://")):
                out["href"] = href
            elif href.startswith("inspect://missing/"):
                out["class"] = "k-missing"
            if href in self.pictures:
                out["title"] = self.pictures[href]
        if tag == "img":
            src = a.get("src") or ""
            if src not in self.pictures:
                return
            out.update(src=src, title=self.pictures[src])
            for k in ("width", "height"):
                if str(a.get(k) or "").isdigit():
                    out[k] = a[k]
        node = [tag, out, []]
        self.stack[-1][1][2].append(node)
        if tag not in VOID:
            self.stack.append((tag, node))

    def handle_endtag(self, tag):
        if tag in DROPPED:
            self.skip = max(0, self.skip - 1)
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if not self.skip:
            self.stack[-1][1][2].append(data)


class Bridge(QObject):
    """The only door between the page and Python."""
    push = Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    @Slot(str, str)
    def act(self, name: str, args: str):
        # after the page's call has returned: some actions open a question and wait for the answer
        QTimer.singleShot(0, lambda: self.window.web_call(name, args))


class _Page(QWebEnginePage):
    """The page never navigates away."""

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        return url.isLocalFile() and url.toLocalFile().replace("\\", "/").endswith("/web/index.html")

    def javaScriptConsoleMessage(self, level, message, line, source):
        errlog.log(f"web/{source.rsplit('/', 1)[-1] or 'app.js'}:{line}", message)


class _View(QWebEngineView):
    """Books dropped from Explorer: the page is not told where a file is, so the window takes them."""

    def __init__(self, on_files, parent=None):
        super().__init__(parent)
        self.on_files = on_files

    @staticmethod
    def _files(event):
        return [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]

    def dragEnterEvent(self, event):
        if self._files(event):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if self._files(event):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        files = self._files(event)
        if files:
            event.acceptProposedAction()
            self.on_files(files)
        else:
            super().dropEvent(event)


class WebWindow(mw.MainWindow):
    # ------------------------------------------------------------------ building
    def _build_ui(self):
        self.web_log = collections.deque(maxlen=400)
        self.web_undo_stack: list = []
        self.web_info: dict = {}           # path -> what Inspect found
        self.web_status = ""
        self._ready = False
        self._last: dict = {}
        self._reader_file = ""             # the book SumatraPDF should show when its place is on screen
        self._reader_on = False
        self._detected = None
        self.bridge_web = None
        super()._build_ui()
        # the classic window saves these from its (never shown) widgets: keep what it had
        sizes = self.ui_state.get("splitter", [600, 660])
        self.splitter.sizes = lambda: sizes
        old = self.takeCentralWidget()     # the classic widgets: kept, never shown
        old.setParent(self)
        old.hide()
        self.statusBar().hide()

        self.view = _View(self._add_staged_paths, self)
        self.view.setAcceptDrops(True)
        self.page_ = _Page(self.view)
        self.page_.setBackgroundColor(QColor("#121315" if self.theme() == "dark" else "#ffffff"))
        self.view.setPage(self.page_)
        self.page_.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.bridge_web = Bridge(self)
        self.channel_web = QWebChannel(self.page_)
        self.channel_web.registerObject("bridge", self.bridge_web); kitprefs.start(self.channel_web, os.path.join(paths.APP, "data"))
        self.page_.setWebChannel(self.channel_web)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.view.load(QUrl.fromLocalFile(os.path.join(WEB_DIR, "index.html")))
        self.setCentralWidget(self.view)

        # SumatraPDF sits on top of the page, in the place the page gives it
        reader = self.sumatra_view
        reader.setParent(self.view)
        reader.hide()
        self._reader_load = reader.load_file
        reader.load_file = self._want_reader

        self.tabs.currentChanged.connect(lambda i: self._send("go", page=PAGES[i]))
        self._push_timer = QTimer(self)
        self._push_timer.setInterval(400)
        self._push_timer.timeout.connect(self._push)
        self._push_timer.start()

    def _want_reader(self, path, page=None):
        self._reader_file = path
        if self._reader_on and (self.sumatra_view._current_file != path or not self._reader_running()):
            self._reader_load(path, page)

    def _reader_running(self) -> bool:
        reader = self.sumatra_view                   # running, and in the window that is there now
        proc = reader._proc
        return proc is not None and proc.poll() is None and reader._hwnd == int(reader.host.winId())

    def theme(self) -> str:
        return self.ui_state.get("web_theme") or "light"

    def shutdown(self, confirm: bool = True) -> bool:
        done = super().shutdown(confirm)
        if done:
            self._push_timer.stop()
        return done

    # ------------------------------------------------------------------ what the classic window says
    def set_status(self, text):
        self.web_status = text
        super().set_status(text)

    def log(self, text):
        super().log(text)
        self.web_log.append([time.strftime("%H:%M:%S"), text, text.startswith("ERROR") or "failed" in text.lower()])

    def _activate_find_bar(self):
        self._send("find")

    def _on_inspect_done(self, info):
        if self._shut_down:
            return
        super()._on_inspect_done(info)
        self.web_info[info.get("path")] = info

    def _render_preview(self, req_id, res):
        super()._render_preview(req_id, res)
        if req_id == self._preview_req_id and not self._shut_down:
            self._detected = self._current_preview_path
            self._send_preview()

    def _send_preview(self):
        res = self._preview_data
        if not res:
            return
        html, info = self._build_obsidian_preview_html(res["markdown"], res.get("attach_dir", ""))
        tree = _Tree(info)
        tree.feed(html.replace("PROPERTIES (YAML Frontmatter)", "Details"))
        tree.close()
        self._send("preview", path=self._detected, tree=tree.root, md=res["markdown"], report=res.get("report_md", ""),
                   warnings=res.get("warnings", []))

    # ------------------------------------------------------------------ sending
    def _send(self, kind: str, **data):
        if self.bridge_web is not None:
            self.bridge_web.push.emit(json.dumps({"kind": kind, **data}, ensure_ascii=False, default=str))

    def toast(self, text: str, undo: bool = False):
        self._send("toast", text=text, undo=undo)

    def _push(self):
        """Each part is sent only when it has changed."""
        if not self._ready or self._shut_down:
            return
        for kind, build in (("state", self._state), ("history", self._history), ("opts", self._opts),
                            ("sets", self._sets)):
            data = json.dumps({"kind": kind, **build()}, ensure_ascii=False, default=str)
            if data != self._last.get(kind):
                self._last[kind] = data
                self.bridge_web.push.emit(data)

    def _state(self) -> dict:
        books = []
        for s in self.staged:
            prev = s.get("prev_conv") or {}
            info = self.web_info.get(s["path"]) or {}
            books.append({
                "path": s["path"], "title": s["title"], "fmt": s["fmt"], "mb": round(s["size_mb"], 1),
                "done": prev.get("when", ""), "note": bool(prev.get("main_file")),
                "own": bool(s["opts_override"]), "range": (s["opts_override"] or {}).get("page_range", ""),
                "chapters": None if s["selected_chapters"] is None else len(s["selected_chapters"]),
                "author": info.get("author", ""), "units": info.get("units", 0),
                "unit": info.get("unit_label", ""), "scanned": bool(info.get("scanned_hint")),
            })
        queue = [{"id": it["id"], "title": it["title"], "fmt": it["format"], "status": it["status"],
                  "pct": it.get("progress", 0), "msg": it.get("msg", ""), "warnings": it.get("warnings") or [],
                  "note": bool(it.get("main_file")), "manifest": bool(it.get("manifest_path")),
                  "running": it["id"] in self.workers} for it in self.items]
        preset_dirs = self.settings.get("output_presets") or {}
        return {
            "theme": self.theme(), "books": books, "queue": queue, "eta": self.q_eta_lbl.text(),
            "paused": bool(self.settings.get("queue_paused")),
            "preset": self.settings.get("preset", ""), "presets": list(self.presets),
            "dest": self.settings.get("output_dir", ""), "dests": preset_dirs,
            "ocr": self.cb_ocr.currentData(), "fm": self.chk_fm.isChecked(), "split": self.chk_split.isChecked(),
            "figs": self.chk_scanned_figs.isChecked(),
            "current": getattr(self, "_current_preview_path", ""),
            "busy": not self.prev_progress.isHidden(), "pct": self.prev_progress.value(),
            "prevText": self.prev_status.text(), "pages": self.sp_prev_pages.value(),
            "full": self.chk_prev_full.isChecked(), "status": self.web_status, "log": list(self.web_log),
        }

    def _history(self) -> dict:
        return {"rows": [{"id": h["id"], "title": h["title"], "fmt": h["format"], "status": h["status"],
                          "when": h["when"], "out": h["main_file"] or h["output_dir"],
                          "manifest": bool(h.get("manifest_path"))} for h in self.history]}

    def _opts(self) -> dict:
        return {"values": self.get_options(), "preset": self.settings.get("preset", ""), "presets": list(self.presets)}

    def _sets(self) -> dict:
        values = {k: self.settings.get(k, db.DEFAULT_SETTINGS[k]) for k in SETTING_TYPES}
        return {"values": values, "dests": self.settings.get("output_presets") or {}, "version": VERSION}

    def _send_tools(self):
        found = engine.calibre_path(self.settings)
        calibre = "portable ready" if updater.portable_calibre_exe() else ("installed" if found else "not installed (optional)")
        count, mb = updater.preview_cache_stats()
        self._send("tools", found=f"Pandoc: {engine.tool_version(updater.pandoc_path())}\n"
                                  f"SumatraPDF: {'ready' if updater.sumatra_path() else 'missing'}\n"
                                  f"OCR: {updater.ocr_status_text()}\nCalibre: {calibre}",
                   cache=f"{count} item(s), {mb:.1f} MB")

    # ------------------------------------------------------------------ choosing rows for the classic actions
    def _pick_book(self, path: str) -> int:
        """Select this book in the classic list, so the classic actions act on it."""
        if self.ed_work_search.text():
            self.ed_work_search.setText("")
        if self.cb_fmt_filter.currentData() != "ALL":
            self.cb_fmt_filter.setCurrentIndex(0)
        for i, s in enumerate(self.staged):
            if s["path"] == path:
                self._refresh_staged_table()
                self.staged_table.clearSelection()
                self.staged_table.selectRow(i)
                return i
        return -1

    def _pick_rows(self, table, rows, ids):
        table.clearSelection()
        model = table.selectionModel()
        flags = model.SelectionFlag.Select | model.SelectionFlag.Rows
        for r, row in enumerate(rows):
            if row["id"] in ids:
                model.select(table.model().index(r, 0), flags)

    def _undoable(self, text, undo):
        self.web_undo_stack.append(undo)
        del self.web_undo_stack[:-20]
        self.toast(text, undo=True)

    def _restore_staged(self, before):
        known = {s["path"] for s in before}
        self.staged[:] = before + [s for s in self.staged if s["path"] not in known]     # plus what was added since
        self._refresh_staged_table()
        self._save_staged_state()

    def _restore_queue(self, before):
        now = {it["id"]: it for it in self.items}
        kept = {it["id"] for it in before}
        self.items = [now.get(it["id"], it) for it in before] + [it for it in self.items if it["id"] not in kept]
        self.refresh_queue()
        self.db.save_queue(self.items)

    def _take_off(self, paths_):
        before = list(self.staged)
        self.staged[:] = [s for s in self.staged if s["path"] not in paths_]
        gone = len(before) - len(self.staged)
        if gone:
            self._refresh_staged_table()
            self._save_staged_state()
            self._undoable("Shelf cleared" if not self.staged and gone > 1 else f"Taken off the shelf: {gone}",
                           lambda: self._restore_staged(before))

    # ------------------------------------------------------------------ what the page asks for
    def web_call(self, name: str, args: str):
        if self._shut_down:
            return
        try:
            handler = getattr(self, "web_" + name, None)
            if handler is None:
                errlog.log("ui/web_window.py:web_call", f"unknown action {name}")
                return
            handler(**json.loads(args or "{}"))
        except Exception as e:
            errlog.log(f"ui/web_window.py:web_{name}", e)
            self.toast(f"That did not work: {e}")
        self._push()

    def web_ready(self):
        self._ready = True
        self._last = {}
        self._push()
        self._send_preview()

    def web_theme(self, value):
        self.ui_state["web_theme"] = "dark" if value == "dark" else "light"
        self.db.save_ui_state(self.ui_state)
        if self.standalone:
            title_bar(self, value == "dark")

    def web_undo(self):
        if self.web_undo_stack:
            self.web_undo_stack.pop()()

    # shelf
    def web_add(self):
        self.add_files_dialog()

    def web_add_folder(self):
        self.add_folder_dialog()

    def web_select(self, path):
        if self._pick_book(path) >= 0 and path not in self.web_info:
            self.web_info[path] = {}
            self.inspect_selected()

    def web_open(self, path):
        if self._pick_book(path) >= 0:
            self.preview_selected()
            self.web_select(path)
            self._send("go", page="book")

    def web_take_off(self, paths):
        self._take_off(set(paths))

    def web_convert(self, path):
        i = self._pick_book(path)
        if i >= 0:
            self._queue_single_staged(i)
        elif path == getattr(self, "_current_preview_path", ""):
            self.export_current_preview_book()

    def web_convert_all(self, start):
        self.queue_staged(start=start)

    def web_source(self, path, folder):
        mw.open_path(os.path.dirname(path) if folder else path)

    def web_note(self, path):
        note = next(((s.get("prev_conv") or {}).get("main_file") for s in self.staged if s["path"] == path), "")
        if note and os.path.isfile(note):
            mw.open_path(note)
        else:
            self.toast("The note is not where it was saved.")

    def web_preset(self, name):
        self._on_preset_selected(name)

    def web_dest(self, path):
        self.settings["output_dir"] = path
        self.db.save_settings(self.settings)
        self._refresh_output_dest_combo()
        self.set_status(f"Output destination: {path}")

    def web_browse_dest(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose Output Folder", self.settings.get("output_dir") or paths.APP)
        if folder:
            self.web_dest(os.path.normpath(folder))

    def web_open_dest(self):
        open_folder(self.settings.get("output_dir", ""))

    # open book
    def web_quick(self, key, value):
        box = {"ocr": self.q_ocr, "fm": self.q_fm, "split": self.q_split, "figs": self.q_figs}[key]
        _set_widget(box, value)

    def web_range(self, pages, full):
        self.sp_prev_pages.setValue(int(pages))
        self.chk_prev_full.setChecked(bool(full))
        self.run_preview()

    def web_refresh(self):
        self.run_preview()

    def web_external(self):
        self.open_external_sumatra()

    def web_copy(self):
        if self._preview_data and self._detected == getattr(self, "_current_preview_path", ""):
            self.copy_preview_md()
            self.toast("Copied the Markdown")
        else:
            self.toast("There is nothing to copy yet.")

    def web_find(self, text, back=False):
        flag = QWebEnginePage.FindFlag.FindBackward if back else QWebEnginePage.FindFlag(0)
        self.page_.findText(text, flag)

    def web_link(self, url):
        if url.startswith(("http://", "https://")):
            webbrowser.open(url)

    def web_page_image(self, path, n):
        """A picture of one page of the book, for the left side."""
        if path not in {s["path"] for s in self.staged} and path != getattr(self, "_current_preview_path", ""):
            return
        url, total = "", 0
        try:
            import fitz
            with fitz.open(path) as doc:
                total = len(doc)
                n = max(1, min(int(n), total))
                page = doc[n - 1]
                zoom = min(2.0, 900 / max(1.0, page.rect.width))
                png = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).tobytes("png")
                url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        except Exception as e:
            errlog.log("ui/web_window.py:web_page_image", e)
        self._send("pageimg", path=path, n=int(n), total=total, url=url)

    def web_reader(self, rect=None):
        """Show SumatraPDF over this part of the page, or hide it."""
        self._reader_on = bool(rect)
        if not rect:
            self.sumatra_view.hide()
            return
        self.sumatra_view.show()
        self.sumatra_view.setGeometry(*[int(v) for v in rect])
        self.sumatra_view.raise_()
        current = getattr(self, "_current_preview_path", "")
        if current and (self.sumatra_view._current_file != current or not self._reader_running()):
            self._reader_load(current)
        else:
            self.sumatra_view._sync_child_geometry()

    def web_chapters_ask(self):
        found = (self._preview_data or {}).get("detected_chapters") or []
        if len(found) < 2 or self._detected != getattr(self, "_current_preview_path", ""):
            self.toast("Fewer than 2 chapters found. Tick Whole book and read it again.")
            return
        chosen = next((s["selected_chapters"] for s in self.staged if s["path"] == self._detected), None)
        names = None if chosen is None else {c["index"]: c["title"] for c in chosen}
        self._send("chapters", path=self._detected, rows=[
            {"index": c["index"], "title": (names or {}).get(c["index"], c["title"]),
             "on": names is None or c["index"] in names} for c in found])

    def web_chapters_save(self, path, rows):
        chosen = [{"index": r["index"], "title": str(r["title"]).strip()} for r in rows]
        for s in self.staged:
            if s["path"] == path:
                s["selected_chapters"] = chosen
                break
        self._refresh_staged_table()
        self._save_staged_state()
        self.toast(f"{len(chosen)} chapter(s) chosen")

    # options for one book
    def _own_target(self, key):
        where, ident = key
        if where == "book":
            return next((s for s in self.staged if s["path"] == ident), None)
        it = self._find_idx(ident)[1]
        return None if ident in self.workers else it

    def web_own_ask(self, key):
        target = self._own_target(key)
        if target is None:
            self.toast("This book is converting now: stop it first.")
            return
        base = target["opts_override"] if key[0] == "book" else target["opts"]
        opts = copy.deepcopy(db.DEFAULT_OPTIONS)
        opts.update(base or self.get_options())
        self._send("own", key=key, title=target["title"], values=opts, meta=opts.get("meta_override") or {})

    def web_own_save(self, key, values, meta):
        target = self._own_target(key)
        if target is None:
            self.toast("This book is converting now: nothing was changed.")
            return
        opts = copy.deepcopy(db.DEFAULT_OPTIONS)
        opts.update((target["opts_override"] if key[0] == "book" else target["opts"]) or self.get_options())
        opts.update({k: v for k, v in values.items() if k in db.DEFAULT_OPTIONS})
        opts["filename_template"] = str(opts.get("filename_template") or "").strip() or "{title}"
        opts["meta_override"] = {k: str(v).strip() for k, v in meta.items()
                                 if k in ("title", "author", "published") and str(v).strip()}
        if key[0] == "book":
            target["opts_override"] = opts
            self._refresh_staged_table()
            self._save_staged_state()
        else:
            target["opts"] = opts
            self.db.save_queue(self.items)
        self.toast("Saved for this book")

    # queue and history
    def web_queue(self, what, ids=()):
        ids = set(ids)
        if what == "start":
            self.start_queue()
        elif what == "pause":
            self.toggle_pause_queue()
        elif what == "stop":
            self.stop_all()
        elif what == "retry_failed":
            self.q_retry_all_failed()
        elif what in ("remove", "clear_done"):
            before = list(self.items)
            if what == "remove":
                self._pick_rows(self.q_table, self.items, ids)
                self.q_remove()
            else:
                self.q_clear_done()
            gone = len(before) - len(self.items)
            if gone:
                self._undoable(f"Removed from the queue: {gone}", lambda: self._restore_queue(before))
            elif what == "remove":
                self.toast("A book that is converting stays. Use Stop all first.")
        else:
            self._pick_rows(self.q_table, self.items, ids)
            if what == "up":
                self.q_move(-1)
            elif what == "down":
                self.q_move(1)
            else:
                {"retry": self.q_retry, "open": self.q_open_file, "folder": self.q_open_folder,
                 "prompt": self.q_copy_claude}[what]()

    def web_reorder(self, ident, before):
        row, it = self._find_idx(ident)
        if it is None or ident == before:
            return
        self.items.pop(row)
        to = self._find_idx(before)[0]
        self.items.insert(to if to >= 0 else len(self.items), it)
        self.refresh_queue()
        self.db.save_queue(self.items)

    def web_history(self, what, ids=()):
        if what == "clear":
            self.h_clear()
            return
        self._pick_rows(self.h_table, self.history, set(ids))
        {"again": self.h_retry, "open": self.h_open_file, "folder": self.h_open_folder,
         "prompt": self.h_copy_claude}[what]()

    def _row(self, where, ident):
        rows = self.items if where == "queue" else self.history
        return next((r for r in rows if r["id"] == ident), None)

    def web_report(self, where, id):
        row = self._row(where, id)
        if row:
            self._send("report", where=where, id=id, title=row["title"], text=row.get("report_md", ""),
                       ocr=row["format"] == "PDF")

    def web_rerun_ocr(self, where, id):
        row = self._row(where, id)
        if row:
            self._rerun_with_ocr(row["path"], row.get("opts"))

    # options and settings
    def web_option(self, key, value):
        _set_widget(getattr(self, OPTION_WIDGETS[key]), value)

    def web_preset_edit(self, what):
        {"save": self.preset_save_as, "update": self.preset_update, "delete": self.preset_delete}[what]()

    def web_setting(self, key, value):
        kind = SETTING_TYPES[key]
        if kind is int:
            top = {"parallel": 8, "update_check_days": 365}[key]
            value = max(1, min(top, int(value)))
        value = kind(value)
        if key == "output_dir":
            value = value.strip() or paths.DEFAULT_OUTPUT_DIR
        self.settings[key] = value
        self.db.save_settings(self.settings)
        if key == "output_dir":
            self._refresh_output_dest_combo()

    def web_place(self, what, name=""):
        places = dict(self.settings.get("output_presets") or {})
        if what == "add":
            name, ok = QInputDialog.getText(self, "Save this place", "Name (for example Obsidian Books):")
            if not ok or not name.strip():
                return
            places[name.strip()] = self.settings.get("output_dir", paths.DEFAULT_OUTPUT_DIR)
        elif what == "remove":
            if len(places) <= 1 or name not in places:
                self.toast("One saved place stays.")
                return
            before = dict(places)
            del places[name]
            self._undoable(f"Place removed: {name}. The folder itself stays.", lambda: self._set_places(before))
        self._set_places(places)

    def _set_places(self, places):
        self.settings["output_presets"] = places
        self.db.save_settings(self.settings)
        self._refresh_output_dest_combo()

    def web_page(self, name):
        self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(PAGES.index(name) if name in PAGES else 0)
        self.tabs.blockSignals(False)
        if name == "settings":
            self._send_tools()

    def web_cmd(self, what):
        if what == "tools":
            self._run_tools(force=True)
        elif what == "calibre":
            self._download_calibre()
        elif what == "app_folder":
            open_folder(paths.APP)
        elif what == "clear_previews":
            updater.sweep_preview_cache()
            self._send_tools()
        elif what == "pick_calibre":
            found, _ = QFileDialog.getOpenFileName(self, "ebook-convert", "", "Programs (*.exe);;All files (*.*)")
            if found:
                self.web_setting("calibre_path", os.path.normpath(found))
        elif what == "export":
            dest, _ = QFileDialog.getSaveFileName(self, "Export Book2VR Backup", "book2vr_backup.json", "JSON (*.json)")
            if dest:
                self.db.export_backup_json(dest)
                self.toast("Backup saved")
        elif what == "import":
            src, _ = QFileDialog.getOpenFileName(self, "Import Book2VR Backup", "", "JSON (*.json)")
            if src:
                self._import_backup(src)
        elif what == "export_log":
            self.export_log()
        elif what == "open_logs":
            open_folder(paths.LOGS)
        elif what == "clear_log":
            self.log_edit.clear()
            self.web_log.clear()

    def _import_backup(self, src):
        try:
            self.db.import_backup_json(src)
        except Exception as e:
            self.toast(f"The backup could not be imported: {e}")
            return
        fresh = self.db.load_settings()
        self.settings.clear()
        self.settings.update(fresh)
        self._on_backup_imported()
        self.toast("Backup imported")


def title_bar(window, dark: bool):
    """The Windows title bar, light or dark like the page."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(int(window.winId()), attr, ctypes.byref(value),
                                                          ctypes.sizeof(value)) == 0:
                break
    except Exception as e:
        errlog.log("ui/web_window.py:title_bar", e)
