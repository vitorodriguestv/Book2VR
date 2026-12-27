"""Book2VR v0.23 Main Window — Single-Flight Cancellable PreviewThread (No Progress Bar Jumping),
Live PDF/OCR Preview Logging, Compact '# / $$$ + Full' Preview Control, and Incremental Page Caching."""
import copy
import datetime
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid

from PySide6.QtCore import QByteArray, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSpinBox, QSplitter, QStatusBar, QTableWidget, QTabWidget, QVBoxLayout,
    QWidget,
)

from Book2VR.core import APP_NAME, db, engine, paths, postprocess, updater
from .settings_dialog import SettingsDialog
from .styles import ERR, OK, WARN, apply_dark_titlebar, build_palette, build_stylesheet
from .widgets import (
    ChapterPickerDialog, DropTableWidget, FindBar, InspectableTextBrowser,
    PerBookOptionsDialog, ReportDialog, SumatraPreviewWidget,
    VisualTemplateBuilder, configure_flexible_table, elide_path,
    export_header_state, make_cell,
)
from Book2VR.core import errlog


def open_path(path):
    if not path or not os.path.exists(path):
        return
    if paths.IS_WIN:
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


_LEFT_RUNNING = []      # threads that did not stop in time at closing: Qt must not destroy them


class ToolSetupThread(QThread):
    log_msg = Signal(str)
    finished_tools = Signal(dict)

    def __init__(self, settings, langs, force=False):
        super().__init__()
        self.settings, self.langs, self.force = copy.deepcopy(settings), langs, force

    def run(self):
        try:
            updater.ensure_all_tools(self.settings, self.langs, lambda m: self.log_msg.emit(m), force=self.force)
            engine.reset_ocr_cache()
        except Exception as e:
            self.log_msg.emit(f"Tool setup note: {e}")
        self.finished_tools.emit({k: self.settings[k] for k in ("pandoc_tag", "tools_last_checked") if k in self.settings})


class CalibreDownloadThread(QThread):
    log_msg = Signal(str)
    finished_calibre = Signal(str)

    def run(self):
        found = ""
        try:
            found = updater.download_calibre_portable(lambda m: self.log_msg.emit(m)) or ""
        except Exception as e:
            self.log_msg.emit(f"Calibre Portable download error: {e}")
        self.finished_calibre.emit(found)


class InspectThread(QThread):
    done = Signal(dict)

    def __init__(self, path):
        super().__init__()
        self.path = path

    def run(self):
        try:
            self.done.emit(engine.inspect_file(self.path))
        except Exception as e:
            errlog.log("ui/main_window.py:InspectThread.run", e)


class PreviewThread(QThread):
    progress = Signal(int, int, str)    # req_id, pct, msg
    done = Signal(int, dict)            # req_id, res
    failed = Signal(int, str)           # req_id, err
    cancelled = Signal(int)             # req_id
    log_msg = Signal(int, str)          # req_id, text

    def __init__(self, req_id, src_path, opts, settings, preview_range, page_cache=None, reuse_dir=None):
        super().__init__()
        self.req_id = req_id
        self.src_path, self.opts, self.settings, self.preview_range = src_path, copy.deepcopy(opts), copy.deepcopy(settings), preview_range
        self.page_cache, self.reuse_dir = page_cache, reuse_dir
        self.cancel_ev = threading.Event()

    def stop(self):
        self.cancel_ev.set()

    def run(self):
        try:
            res = engine.preview_document(
                self.src_path, self.opts, self.settings,
                preview_range=self.preview_range,
                log=lambda m: self.log_msg.emit(self.req_id, "[Preview] " + m),
                progress_cb=lambda pct, msg: self.progress.emit(self.req_id, pct, msg),
                cancel_ev=self.cancel_ev,
                page_cache=self.page_cache,
                reuse_dir=self.reuse_dir,
            )
            if self.cancel_ev.is_set():
                self.cancelled.emit(self.req_id)
            else:
                self.done.emit(self.req_id, res)
        except InterruptedError:
            self.cancelled.emit(self.req_id)
        except Exception as e:
            if self.cancel_ev.is_set():
                self.cancelled.emit(self.req_id)
            else:
                self.failed.emit(self.req_id, str(e))


class MainWindow(QMainWindow):
    def __init__(self, standalone: bool = True):
        super().__init__()
        # standalone=False: shown as a page inside Hub2VR, which owns the window.
        self.standalone = standalone
        self._shut_down = False
        self.setWindowTitle(APP_NAME)
        # On this window, not the application, so other apps keep their own look.
        self.setPalette(build_palette())
        self.setStyleSheet(build_stylesheet())
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        if standalone:
            apply_dark_titlebar(self)

        updater.CANCEL.clear()
        updater.sweep_preview_cache()
        self._threads = set()           # every running thread, until Qt says it has finished

        self.db = db.AppDatabase()
        self.settings = self.db.load_settings()
        self.presets = self.db.load_presets()
        self.items = self.db.load_queue()
        self.history = self.db.load_history()
        self.ui_state = self.db.load_ui_state()

        self.staged = []
        self._visible_staged_indices = []
        self.workers = {}
        self._batch_start_ts = None
        self._syncing_ui = False
        self._preview_tmp = self._preview_data = self._preview_thread = self._tools_thread = self._calibre_thread = self._inspect_thread = None
        self._preview_req_id = 0
        self._preview_cache_sig = None
        self._preview_page_cache = {}

        self._opt_save_timer = QTimer(self)
        self._opt_save_timer.setSingleShot(True)
        self._opt_save_timer.setInterval(400)
        self._opt_save_timer.timeout.connect(self._autosave_options)

        self._build_ui()
        if standalone:
            self._restore_window_geometry()
        self._setup_shortcuts()
        self._load_options_into_ui(self.settings["options"])
        self._wire_option_autosave()
        self._refresh_preset_combos()
        self._refresh_output_dest_combo()
        self._restore_staged_workspace()
        self.refresh_queue()
        self.refresh_history()
        self._update_pause_btn()
        QTimer.singleShot(250, self._startup)

    def _restore_window_geometry(self):
        geom_b64 = self.ui_state.get("geometry_b64")
        restored = False
        if geom_b64:
            try:
                restored = self.restoreGeometry(QByteArray.fromBase64(geom_b64.encode("ascii")))
            except Exception:
                restored = False
        if not restored:
            self.resize(self.ui_state.get("w", 1280), self.ui_state.get("h", 800))

        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            w = min(self.width(), avail.width() - 16)
            h = min(self.height(), avail.height() - 16)
            self.resize(w, h)
            x = self.x() if restored else avail.x() + max(0, (avail.width() - w) // 2)
            y = self.y() if restored else avail.y() + max(0, (avail.height() - h) // 2)
            x = max(avail.x(), min(x, avail.x() + avail.width() - w))
            y = max(avail.y(), min(y, avail.y() + avail.height() - h))
            self.move(x, y)

        if self.ui_state.get("maximized"):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _save_staged_state(self):
        saved = [
            {
                "path": s["path"],
                "opts_override": s.get("opts_override"),
                "selected_chapters": s.get("selected_chapters"),
            }
            for s in self.staged
            if os.path.isfile(s["path"])
        ]
        self.ui_state["staged_items"] = saved
        self.db.save_ui_state(self.ui_state)

    def _restore_staged_workspace(self):
        saved = self.ui_state.get("staged_items") or []
        restored = 0
        existing = set()
        for entry in saved:
            p = entry.get("path", "")
            if p and os.path.isfile(p) and p not in existing:
                existing.add(p)
                self._append_staged(p)
                self.staged[-1]["opts_override"] = entry.get("opts_override")
                self.staged[-1]["selected_chapters"] = entry.get("selected_chapters")
                restored += 1
        if not restored:
            last_dir = (self.settings.get("last_add_folder") or "").strip()
            if last_dir and os.path.isdir(last_dir):
                self._add_staged_paths([last_dir], persist=False)
                return
        if restored:
            self._refresh_staged_table()

    def set_status(self, text):
        self.status_bar.showMessage(text)
        self.status_bar.setToolTip(text)

    # ================================================================ UI Build
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 6)
        root.setSpacing(6)

        top = QHBoxLayout()
        logo_lbl = QLabel()
        ico_png = paths.asset("app_icon.png")
        if os.path.isfile(ico_png):
            logo_lbl.setPixmap(QPixmap(ico_png).scaled(28, 28, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        top.addWidget(logo_lbl)
        title_lbl = QLabel(f"<b>{APP_NAME}</b>")
        title_lbl.setStyleSheet("font-size: 13pt;")
        top.addWidget(title_lbl)
        sub_lbl = QLabel("PDF · EPUB · MOBI → Obsidian Markdown (Zero AI)")
        sub_lbl.setProperty("muted", True)
        top.addWidget(sub_lbl)
        top.addStretch()
        b_settings = QPushButton("Settings")
        b_settings.clicked.connect(self.open_settings)
        top.addWidget(b_settings)
        root.addLayout(top)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.t_work, self.t_opts, self.t_queue, self.t_hist, self.t_log = QWidget(), QWidget(), QWidget(), QWidget(), QWidget()
        for w, name in ((self.t_work, "Workspace"), (self.t_opts, "Options"), (self.t_queue, "Queue (0)"), (self.t_hist, "History"), (self.t_log, "Log")):
            self.tabs.addTab(w, name)

        self._build_workspace()
        self._build_options()
        self._build_queue()
        self._build_history()
        self._build_log()

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.set_status("Ready. Drag and drop PDF, EPUB, or MOBI files into Workspace.")

    def _setup_shortcuts(self):
        def add(keys, slot):
            # Only while Book2VR (or something in it) has the focus, so keys never reach other apps.
            QShortcut(QKeySequence(keys), self, slot, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

        add("Ctrl+O", self.add_files_dialog)
        add("F5", self.run_preview)
        add("Ctrl+F", self._activate_find_bar)
        # Parented to the table: inactive whenever the table is hidden (other tab or other app).
        QShortcut(QKeySequence("Delete"), self.staged_table, self.remove_selected_staged)
        add("Ctrl+Return", lambda: self.queue_staged(start=True))

    def _activate_find_bar(self):
        cur_tab = self.tabs.currentWidget()
        if cur_tab is self.t_log:
            self.log_find_bar.activate()
        elif cur_tab is self.t_work:
            self.prev_find_bar.activate()

    # ---------------------------------------------------------------- Workspace
    def _build_workspace(self):
        lay = QVBoxLayout(self.t_work)
        lay.setContentsMargins(6, 6, 6, 6)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(self.splitter, 1)

        left = QWidget()
        llay = QVBoxLayout(left)
        llay.setContentsMargins(0, 0, 4, 0)

        bar = QHBoxLayout()
        for text, fn, accent in (
            ("Add Files...", self.add_files_dialog, False),
            ("Add Folder...", self.add_folder_dialog, False),
            ("Inspect", self.inspect_selected, False),
            ("Live Preview →", self.preview_selected, True),
        ):
            b = QPushButton(text)
            if accent:
                b.setProperty("accent", True)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch()
        b_clr, b_rem = QPushButton("Clear"), QPushButton("Remove")
        b_clr.clicked.connect(self.clear_staged)
        b_rem.clicked.connect(self.remove_selected_staged)
        bar.addWidget(b_clr)
        bar.addWidget(b_rem)
        llay.addLayout(bar)

        flt_row = QHBoxLayout()
        self.ed_work_search = QLineEdit()
        self.ed_work_search.setPlaceholderText("Filter books by title or path...")
        self.ed_work_search.setClearButtonEnabled(True)
        self.ed_work_search.textChanged.connect(self._refresh_staged_table)
        flt_row.addWidget(self.ed_work_search, 1)

        flt_row.addWidget(QLabel("Format:"))
        self.cb_fmt_filter = QComboBox()
        self.cb_fmt_filter.addItem("All", "ALL")
        self.cb_fmt_filter.addItem("PDF", "PDF")
        self.cb_fmt_filter.addItem("EPUB", "EPUB")
        self.cb_fmt_filter.addItem("MOBI / AZW", "MOBI")
        saved_flt = self.ui_state.get("fmt_filter", "ALL")
        f_idx = self.cb_fmt_filter.findData(saved_flt)
        if f_idx >= 0:
            self.cb_fmt_filter.setCurrentIndex(f_idx)
        self.cb_fmt_filter.currentIndexChanged.connect(self._refresh_staged_table)
        flt_row.addWidget(self.cb_fmt_filter)
        llay.addLayout(flt_row)

        self.staged_table = DropTableWidget(0, 6)
        self.staged_table.setHorizontalHeaderLabels(["Book", "Fmt", "Size", "Status / Notes", "⚙", "Path"])
        configure_flexible_table(
            self.staged_table,
            default_widths={0: 210, 1: 55, 2: 72, 3: 135, 4: 38, 5: 220},
            saved_state_b64=self.ui_state.get("hdr_staged"),
        )
        self.staged_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.staged_table.customContextMenuRequested.connect(self._staged_context_menu)
        self.staged_table.files_dropped.connect(self._add_staged_paths)
        self.staged_table.enter_pressed.connect(self.preview_selected)
        self.staged_table.cellDoubleClicked.connect(self._on_staged_double_click)
        llay.addWidget(self.staged_table, 1)

        self.inspect_lbl = QLabel("")
        self.inspect_lbl.setProperty("muted", True)
        self.inspect_lbl.setWordWrap(True)
        llay.addWidget(self.inspect_lbl)

        foot1 = QHBoxLayout()
        foot1.addWidget(QLabel("Preset:"))
        self.cb_preset_main = QComboBox()
        self.cb_preset_main.setMinimumWidth(180)
        self.cb_preset_main.currentTextChanged.connect(self._on_preset_selected)
        foot1.addWidget(self.cb_preset_main, 1)

        foot1.addWidget(QLabel("Output:"))
        self.cb_out_dest = QComboBox()
        self.cb_out_dest.setMinimumWidth(140)
        self.cb_out_dest.currentIndexChanged.connect(self._on_output_dest_changed)
        foot1.addWidget(self.cb_out_dest)

        b_q, b_go = QPushButton("Add to Queue"), QPushButton("Add && Convert")
        b_go.setProperty("accent", True)
        b_q.clicked.connect(lambda: self.queue_staged(start=False))
        b_go.clicked.connect(lambda: self.queue_staged(start=True))
        foot1.addWidget(b_q)
        foot1.addWidget(b_go)
        llay.addLayout(foot1)

        # ---- Right Pane: Docked Live Preview ----
        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(4, 0, 0, 0)

        p_top = QHBoxLayout()
        self.ed_prev_file = QLineEdit()
        self.ed_prev_file.setReadOnly(True)
        self.ed_prev_file.setPlaceholderText("Select a book and press Enter or click Live Preview...")
        p_top.addWidget(self.ed_prev_file, 1)

        self.sp_prev_pages = QSpinBox()
        self.sp_prev_pages.setRange(1, 99999)
        self.sp_prev_pages.setValue(6)
        self.sp_prev_pages.setFixedWidth(72)
        self.sp_prev_pages.setToolTip("Number of pages/chapters from page 1 to preview")
        p_top.addWidget(self.sp_prev_pages)

        self.lbl_prev_total = QLabel("/ ?")
        self.lbl_prev_total.setProperty("muted", True)
        self.lbl_prev_total.setToolTip("Total pages/sections in book")
        p_top.addWidget(self.lbl_prev_total)

        self.chk_prev_full = QCheckBox("Full")
        self.chk_prev_full.setToolTip("Preview the entire book")
        self.chk_prev_full.toggled.connect(lambda checked: self.sp_prev_pages.setEnabled(not checked))
        p_top.addWidget(self.chk_prev_full)

        self.b_refresh_prev = QPushButton("↻ Refresh")
        self.b_refresh_prev.setProperty("accent", True)
        self.b_refresh_prev.clicked.connect(self.run_preview)
        p_top.addWidget(self.b_refresh_prev)
        rlay.addLayout(p_top)

        q_bar = QHBoxLayout()
        q_bar.addWidget(QLabel("OCR:"))
        self.q_ocr = QComboBox()
        for l, k in (("Auto", "auto"), ("Force", "force"), ("Off", "off")):
            self.q_ocr.addItem(l, k)
        self.q_ocr.currentIndexChanged.connect(self._sync_quick_to_options)
        q_bar.addWidget(self.q_ocr)

        self.q_figs = QCheckBox("Figures")
        self.q_figs.setToolTip("Extract figures/diagrams from scanned PDFs")
        self.q_fm = QCheckBox("Frontmatter")
        self.q_split = QCheckBox("Split Ch.")
        for chk in (self.q_figs, self.q_fm, self.q_split):
            chk.toggled.connect(self._sync_quick_to_options)
            q_bar.addWidget(chk)

        q_bar.addStretch()
        b_ext_sum = QPushButton("External Reader")
        b_ext_sum.clicked.connect(self.open_external_sumatra)
        b_copy_md = QPushButton("Copy .md")
        b_copy_md.clicked.connect(self.copy_preview_md)
        b_exp_one = QPushButton("Export This")
        b_exp_one.clicked.connect(self.export_current_preview_book)
        b_pick_ch = QPushButton("Pick Chapters")
        b_pick_ch.clicked.connect(self.pick_chapters_for_preview)
        for b in (b_ext_sum, b_copy_md, b_exp_one, b_pick_ch):
            q_bar.addWidget(b)
        rlay.addLayout(q_bar)

        self.prev_progress = QProgressBar()
        self.prev_progress.setRange(0, 100)
        self.prev_progress.setValue(0)
        self.prev_progress.setTextVisible(True)
        self.prev_progress.setFixedHeight(18)
        self.prev_progress.setVisible(False)
        rlay.addWidget(self.prev_progress)

        self.prev_status = QLabel("Live Preview ready. Press Enter on any book to open in SumatraPDF + Obsidian Preview (Ctrl+F to search).")
        self.prev_status.setProperty("muted", True)
        self.prev_status.setToolTip(self.prev_status.text())
        rlay.addWidget(self.prev_status)

        self.prev_tabs = QTabWidget()
        light_page_style = "background-color: #ffffff; color: #1a1a1a; border: 1px solid #3a3d44;"

        self.sumatra_view = SumatraPreviewWidget()
        self.sumatra_view.download_requested.connect(lambda: self._run_tools(force=True))

        self.obs_browser = InspectableTextBrowser()
        self.obs_browser.setOpenExternalLinks(True)
        self.obs_browser.setStyleSheet(f"QTextBrowser {{ {light_page_style} }}")

        self.raw_edit = QPlainTextEdit()
        self.raw_edit.setReadOnly(True)
        self.raw_edit.setStyleSheet(f"QPlainTextEdit {{ {light_page_style} font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 9.5pt; }}")

        self.rep_edit = QPlainTextEdit()
        self.rep_edit.setReadOnly(True)

        self.prev_tabs.addTab(self.sumatra_view, "Original (SumatraPDF)")
        self.prev_tabs.addTab(self.obs_browser, "Obsidian Preview")
        self.prev_tabs.addTab(self.raw_edit, "Raw Markdown")
        self.prev_tabs.addTab(self.rep_edit, "Conversion Report")
        rlay.addWidget(self.prev_tabs, 1)

        self.prev_find_bar = FindBar(self._active_preview_text_widget)
        rlay.addWidget(self.prev_find_bar)

        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setSizes(self.ui_state.get("splitter", [600, 660]))

    def _launch(self, thread):
        self._threads.add(thread)
        thread.finished.connect(lambda t=thread: self._thread_finished(t))
        thread.start()

    def _thread_finished(self, thread):
        self._threads.discard(thread)
        folder = getattr(thread, "drop_dir", "")
        if folder:
            shutil.rmtree(folder, ignore_errors=True)

    def _active_preview_text_widget(self):
        w = self.prev_tabs.currentWidget()
        if w in (self.obs_browser, self.raw_edit, self.rep_edit):
            return w
        return self.obs_browser

    def _preview_opts_signature(self, path, opts):
        relevant = {
            k: opts.get(k) for k in (
                "ocr_mode", "ocr_langs", "ocr_preprocess", "pdf_header_footer_crop",
                "extract_images", "extract_scanned_figures", "pdf_page_breaks", "pdf_cleanup",
                "flavor", "image_links", "extract_cover", "include_frontmatter", "include_toc",
            )
        }
        return (os.path.normcase(os.path.abspath(path)), json.dumps(relevant, sort_keys=True))

    def _sync_quick_to_options(self):
        if self._syncing_ui:
            return
        self._syncing_ui = True
        try:
            idx = self.cb_ocr.findData(self.q_ocr.currentData())
            if idx >= 0:
                self.cb_ocr.setCurrentIndex(idx)
            self.chk_scanned_figs.setChecked(self.q_figs.isChecked())
            self.chk_fm.setChecked(self.q_fm.isChecked())
            self.chk_split.setChecked(self.q_split.isChecked())
        finally:
            self._syncing_ui = False
        self._schedule_opt_autosave()

    def _sync_options_to_quick(self):
        if self._syncing_ui:
            return
        self._syncing_ui = True
        try:
            idx = self.q_ocr.findData(self.cb_ocr.currentData())
            if idx >= 0:
                self.q_ocr.setCurrentIndex(idx)
            self.q_figs.setChecked(self.chk_scanned_figs.isChecked())
            self.q_fm.setChecked(self.chk_fm.isChecked())
            self.q_split.setChecked(self.chk_split.isChecked())
        finally:
            self._syncing_ui = False

    def _staged_context_menu(self, pos):
        idx = self._selected_staged_idx()
        if idx < 0:
            return
        s = self.staged[idx]
        menu = QMenu(self.staged_table)
        for entry in (
            ("Live Preview", self.preview_selected),
            ("Inspect Metadata", self.inspect_selected),
            ("Book Options (⚙)...", lambda: self._edit_staged_opts(idx)),
            None,
            ("Open Source File", lambda: open_path(s["path"])),
            ("Open Source Folder", lambda: open_path(os.path.dirname(s["path"]))),
            None,
            ("Export This Book Only", lambda: self._queue_single_staged(idx)),
            ("Remove from Workspace", self.remove_selected_staged),
        ):
            if entry is None:
                menu.addSeparator()
            else:
                act = QAction(entry[0], menu)
                act.triggered.connect(entry[1])
                menu.addAction(act)
        menu.exec(self.staged_table.viewport().mapToGlobal(pos))

    def _queue_single_staged(self, s_idx):
        if 0 <= s_idx < len(self.staged):
            s = self.staged[s_idx]
            opts = s["opts_override"] or self.get_options()
            self.items.append(self.new_item(s["path"], opts, selected_chapters=s["selected_chapters"]))
            self.refresh_queue(); self.db.save_queue(self.items)
            self.tabs.setCurrentWidget(self.t_queue)
            if not self.settings.get("queue_paused", False):
                self.schedule()

    # ---------------------------------------------------------------- Options Tab
    def _build_options(self):
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        inner = QWidget(); lay = QVBoxLayout(inner)

        g_pre = QGroupBox("Presets")
        p_row = QHBoxLayout(g_pre)
        self.cb_preset_opt = QComboBox()
        self.cb_preset_opt.currentTextChanged.connect(self._on_preset_selected)
        p_row.addWidget(self.cb_preset_opt, 1)
        for text, fn in (("Save As...", self.preset_save_as), ("Update", self.preset_update), ("Delete", self.preset_delete)):
            b = QPushButton(text); b.clicked.connect(fn); p_row.addWidget(b)
        lay.addWidget(g_pre)

        g_md = QGroupBox("Obsidian && Markdown Output")
        f_md = QFormLayout(g_md)
        self.cb_flavor = QComboBox()
        for l, k in (("Obsidian Markdown", "obsidian"), ("GitHub Flavored (GFM)", "gfm"), ("Plain Markdown", "plain")):
            self.cb_flavor.addItem(l, k)
        f_md.addRow("Markdown flavor:", self.cb_flavor)

        self.cb_img_links = QComboBox()
        self.cb_img_links.addItem("Obsidian Wikilink (![[attachments/...]])", "wikilink")
        self.cb_img_links.addItem("Standard Relative (![caption](...))", "markdown")
        f_md.addRow("Image link style:", self.cb_img_links)

        self.ed_attach = QLineEdit("attachments")
        f_md.addRow("Attachments folder:", self.ed_attach)

        img_opt_row = QHBoxLayout()
        self.cb_img_fmt = QComboBox()
        for l, k in (("Original (PNG/JPG)", "original"), ("WebP (compact)", "webp"), ("JPEG", "jpg")):
            self.cb_img_fmt.addItem(l, k)
        self.sp_img_q = QSpinBox(); self.sp_img_q.setRange(30, 100); self.sp_img_q.setValue(85); self.sp_img_q.setPrefix("Q ")
        self.sp_img_maxw = QSpinBox(); self.sp_img_maxw.setRange(0, 4000); self.sp_img_maxw.setSingleStep(100); self.sp_img_maxw.setSpecialValueText("Original width"); self.sp_img_maxw.setSuffix(" px")
        img_opt_row.addWidget(self.cb_img_fmt); img_opt_row.addWidget(self.sp_img_q); img_opt_row.addWidget(self.sp_img_maxw)
        f_md.addRow("Image optimization:", img_opt_row)

        self.chk_images = QCheckBox("Extract embedded images && preserve captions")
        self.chk_cover = QCheckBox("Extract book cover && add cover field to YAML frontmatter")
        self.chk_fm = QCheckBox("Include YAML metadata frontmatter")
        self.ed_custom_tags = QLineEdit(); self.ed_custom_tags.setPlaceholderText("Extra tags, comma-separated (e.g. reading, marketing)")
        self.ed_custom_yaml = QPlainTextEdit(); self.ed_custom_yaml.setMaximumHeight(58); self.ed_custom_yaml.setPlaceholderText("Optional extra YAML lines (e.g. status: unread)")
        self.chk_toc = QCheckBox("Include Table of Contents")
        self.chk_split = QCheckBox("Split by chapter (numbered chapter .md files + MOC Index)")
        self.chk_callouts = QCheckBox("Normalize Obsidian callouts (> [!note]) && [^1] footnotes")
        self.chk_autolink = QCheckBox("Auto-link internal chapter references (e.g. 'see Chapter 3')")
        self.chk_math = QCheckBox("Preserve LaTeX math ($...$ / $$...$$)")
        self.chk_footnotes = QCheckBox("Preserve footnotes && endnotes")

        f_md.addRow(self.chk_images); f_md.addRow(self.chk_cover); f_md.addRow(self.chk_fm)
        f_md.addRow("Custom tags:", self.ed_custom_tags); f_md.addRow("Custom YAML:", self.ed_custom_yaml)
        self.ed_corrections = QLineEdit()
        self.ed_corrections.setPlaceholderText('Optional file with lines like "wrong => right", applied to every book')
        f_md.addRow("Corrections file:", self.ed_corrections)
        for c in (self.chk_toc, self.chk_split, self.chk_callouts, self.chk_autolink, self.chk_math, self.chk_footnotes):
            f_md.addRow(c)
        lay.addWidget(g_md)

        g_pdf = QGroupBox("PDF && Offline RapidOCR Latin (Zero AI)")
        f_pdf = QFormLayout(g_pdf)
        self.cb_ocr = QComboBox()
        for l, k in (("Auto-detect scanned/image pages", "auto"), ("Force OCR on all PDF pages", "force"), ("Off (text-based PDFs only)", "off")):
            self.cb_ocr.addItem(l, k)
        f_pdf.addRow("OCR mode:", self.cb_ocr)
        self.ed_ocr_langs = QLineEdit("eng+por")
        f_pdf.addRow("OCR languages:", self.ed_ocr_langs)
        self.sp_hf_crop = QSpinBox(); self.sp_hf_crop.setRange(0, 20); self.sp_hf_crop.setValue(5); self.sp_hf_crop.setSuffix(" %")
        f_pdf.addRow("Header/footer margin crop:", self.sp_hf_crop)

        self.chk_scanned_figs = QCheckBox("Extract figures/diagrams from scanned PDFs (shaded-page safe)")
        self.chk_ocr_prep = QCheckBox("Auto-contrast && sharpen before OCR (recommended for old scans)")
        self.chk_pdf_clean = QCheckBox("PDF artifact cleanup (hyphens, page numbers, headers, ligatures)")
        self.chk_page_breaks = QCheckBox("Insert horizontal rules (---) between PDF pages")
        for c in (self.chk_scanned_figs, self.chk_ocr_prep, self.chk_pdf_clean, self.chk_page_breaks):
            f_pdf.addRow(c)
        lay.addWidget(g_pdf)

        g_file = QGroupBox("Files, Filename Builder, Overwrite Protection && Reports")
        f_file = QFormLayout(g_file)
        self.cb_overwrite = QComboBox()
        for l, k in (("Auto-rename: Book (1).md (Never overwrite)", "suffix"), ("Skip if file already exists", "skip"), ("Replace existing file", "overwrite")):
            self.cb_overwrite.addItem(l, k)
        f_file.addRow("Overwrite protection:", self.cb_overwrite)
        self.cb_group = QComboBox()
        for l, k in (("Auto (subfolder when splitting or saving reports)", "auto"), ("Always create a folder per book", "always"), ("Save directly into output folder", "never")):
            self.cb_group.addItem(l, k)
        f_file.addRow("Book subfolder:", self.cb_group)
        self.tpl_builder = VisualTemplateBuilder("{title}")
        f_file.addRow("Filename template:", self.tpl_builder)
        self.cb_wrap = QComboBox()
        for l, k in (("None (recommended for Obsidian)", "none"), ("80 columns", "80"), ("100 columns", "100")):
            self.cb_wrap.addItem(l, k)
        f_file.addRow("Line wrapping:", self.cb_wrap)
        self.ed_extra_pandoc = QLineEdit()
        f_file.addRow("Extra Pandoc args:", self.ed_extra_pandoc)
        self.chk_report = QCheckBox("Save Conversion Report (_conversion_report.md)")
        self.chk_manifest = QCheckBox("Export Claude Image Manifest (_claude_image_tasks.md)")
        f_file.addRow(self.chk_report); f_file.addRow(self.chk_manifest)
        lay.addWidget(g_file)
        lay.addStretch()
        scroll.setWidget(inner)
        outer = QVBoxLayout(self.t_opts); outer.setContentsMargins(4, 4, 4, 4); outer.addWidget(scroll)

    def _wire_option_autosave(self):
        for cb in (self.cb_flavor, self.cb_img_links, self.cb_img_fmt, self.cb_ocr, self.cb_overwrite, self.cb_group, self.cb_wrap):
            cb.currentIndexChanged.connect(self._on_opt_widget_changed)
        for sp in (self.sp_img_q, self.sp_img_maxw, self.sp_hf_crop):
            sp.valueChanged.connect(self._on_opt_widget_changed)
        for ed in (self.ed_attach, self.ed_custom_tags, self.ed_ocr_langs, self.ed_extra_pandoc, self.ed_corrections):
            ed.textChanged.connect(self._on_opt_widget_changed)
        self.ed_custom_yaml.textChanged.connect(self._on_opt_widget_changed)
        self.tpl_builder.template_changed.connect(self._on_opt_widget_changed)
        for chk in (self.chk_images, self.chk_cover, self.chk_fm, self.chk_toc, self.chk_split, self.chk_callouts, self.chk_autolink, self.chk_math, self.chk_footnotes, self.chk_scanned_figs, self.chk_ocr_prep, self.chk_pdf_clean, self.chk_page_breaks, self.chk_report, self.chk_manifest):
            chk.toggled.connect(self._on_opt_widget_changed)

    def _on_opt_widget_changed(self, *_):
        if not self._syncing_ui:
            self._sync_options_to_quick()
            self._schedule_opt_autosave()

    def _schedule_opt_autosave(self):
        self._opt_save_timer.start()

    def _autosave_options(self):
        self.settings["options"] = self.get_options()
        self.db.save_settings(self.settings)

    # ---------------------------------------------------------------- Queue Tab
    def _build_queue(self):
        lay = QVBoxLayout(self.t_queue)
        bar = QHBoxLayout()
        b_start = QPushButton("Start Queue"); b_start.setProperty("accent", True); b_start.clicked.connect(self.start_queue)
        self.b_pause = QPushButton("Pause Queue"); self.b_pause.clicked.connect(self.toggle_pause_queue)
        bar.addWidget(b_start); bar.addWidget(self.b_pause)
        for text, fn in (
            ("Stop All", self.stop_all), ("▲ Up", lambda: self.q_move(-1)), ("▼ Down", lambda: self.q_move(1)),
            ("Retry", self.q_retry), ("Retry Failed", self.q_retry_all_failed),
            ("View Report", self.q_view_report), ("Open .md", self.q_open_file),
            ("Open Folder", self.q_open_folder), ("Copy Prompt && Open Attachments", self.q_copy_claude),
        ):
            b = QPushButton(text); b.clicked.connect(fn); bar.addWidget(b)
        bar.addStretch()
        b_clr, b_rem = QPushButton("Clear Done"), QPushButton("Remove")
        b_clr.clicked.connect(self.q_clear_done); b_rem.clicked.connect(self.q_remove)
        bar.addWidget(b_clr); bar.addWidget(b_rem)
        lay.addLayout(bar)

        self.q_eta_lbl = QLabel(""); self.q_eta_lbl.setProperty("muted", True)
        lay.addWidget(self.q_eta_lbl)

        self.q_table = QTableWidget(0, 6)
        self.q_table.setHorizontalHeaderLabels(["Book", "Fmt", "Progress", "Status", "Warnings", "⚙"])
        self.q_table.setAlternatingRowColors(True)
        self.q_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.q_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.q_table.verticalHeader().setVisible(False)
        configure_flexible_table(self.q_table, default_widths={0: 320, 1: 60, 2: 90, 3: 240, 4: 80, 5: 38}, saved_state_b64=self.ui_state.get("hdr_queue"))
        lay.addWidget(self.q_table, 1)

    # ---------------------------------------------------------------- History Tab
    def _build_history(self):
        lay = QVBoxLayout(self.t_hist)
        bar = QHBoxLayout()
        for text, fn in (("Convert Again", self.h_retry), ("View Report", self.h_view_report), ("Open .md", self.h_open_file), ("Open Folder", self.h_open_folder), ("Copy Prompt && Open Attachments", self.h_copy_claude)):
            b = QPushButton(text); b.clicked.connect(fn); bar.addWidget(b)
        bar.addStretch()
        b_clr = QPushButton("Clear History"); b_clr.clicked.connect(self.h_clear); bar.addWidget(b_clr)
        lay.addLayout(bar)

        self.h_table = QTableWidget(0, 5)
        self.h_table.setHorizontalHeaderLabels(["Date", "Book", "Fmt", "Result", "Output"])
        self.h_table.setAlternatingRowColors(True)
        self.h_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.h_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.h_table.verticalHeader().setVisible(False)
        configure_flexible_table(self.h_table, default_widths={0: 130, 1: 280, 2: 60, 3: 90, 4: 380}, saved_state_b64=self.ui_state.get("hdr_history"))
        lay.addWidget(self.h_table, 1)

    # ---------------------------------------------------------------- Log Tab
    def _build_log(self):
        lay = QVBoxLayout(self.t_log)
        bar = QHBoxLayout()
        b_exp, b_clr = QPushButton("Export Log..."), QPushButton("Clear")
        b_exp.clicked.connect(self.export_log); b_clr.clicked.connect(lambda: self.log_edit.clear())
        bar.addWidget(b_exp); bar.addWidget(b_clr); bar.addStretch()
        lay.addLayout(bar)
        self.log_edit = QPlainTextEdit(); self.log_edit.setReadOnly(True)
        lay.addWidget(self.log_edit, 1)
        self.log_find_bar = FindBar(lambda: self.log_edit)
        lay.addWidget(self.log_find_bar)

    # ================================================================ Options & Output Presets Sync
    def get_options(self):
        return {
            "flavor": self.cb_flavor.currentData(), "image_links": self.cb_img_links.currentData(),
            "extract_images": self.chk_images.isChecked(), "extract_cover": self.chk_cover.isChecked(),
            "extract_scanned_figures": self.chk_scanned_figs.isChecked(),
            "attachments_folder": self.ed_attach.text().strip() or "attachments",
            "image_format": self.cb_img_fmt.currentData(), "image_quality": self.sp_img_q.value(),
            "image_max_width": self.sp_img_maxw.value(), "include_frontmatter": self.chk_fm.isChecked(),
            "custom_yaml": self.ed_custom_yaml.toPlainText().strip(), "custom_tags": self.ed_custom_tags.text().strip(),
            "include_toc": self.chk_toc.isChecked(), "split_chapters": self.chk_split.isChecked(),
            "obsidian_callouts": self.chk_callouts.isChecked(), "auto_link_refs": self.chk_autolink.isChecked(),
            "preserve_math": self.chk_math.isChecked(), "preserve_footnotes": self.chk_footnotes.isChecked(),
            "ocr_mode": self.cb_ocr.currentData(), "ocr_langs": self.ed_ocr_langs.text().strip() or "eng+por",
            "ocr_preprocess": self.chk_ocr_prep.isChecked(), "pdf_header_footer_crop": self.sp_hf_crop.value(),
            "page_range": "", "pdf_cleanup": self.chk_pdf_clean.isChecked(),
            "corrections_file": self.ed_corrections.text().strip().strip('"'),
            "pdf_page_breaks": self.chk_page_breaks.isChecked(), "overwrite_policy": self.cb_overwrite.currentData(),
            "group_folder": self.cb_group.currentData(), "filename_template": self.tpl_builder.text(),
            "wrap_lines": self.cb_wrap.currentData(), "extra_pandoc_args": self.ed_extra_pandoc.text(),
            "save_report": self.chk_report.isChecked(), "claude_manifest": self.chk_manifest.isChecked(),
            "meta_override": {},
        }

    def _load_options_into_ui(self, opts):
        self._syncing_ui = True
        try:
            o = copy.deepcopy(db.DEFAULT_OPTIONS); o.update(opts or {})
            for cb, val in (
                (self.cb_flavor, o["flavor"]), (self.cb_img_links, o["image_links"]),
                (self.cb_img_fmt, o.get("image_format", "original")), (self.cb_ocr, o["ocr_mode"]),
                (self.cb_overwrite, o["overwrite_policy"]), (self.cb_group, o["group_folder"]),
                (self.cb_wrap, o["wrap_lines"]),
            ):
                idx = cb.findData(val)
                if idx >= 0: cb.setCurrentIndex(idx)
            self.ed_attach.setText(o["attachments_folder"])
            self.sp_img_q.setValue(int(o.get("image_quality", 85)))
            self.sp_img_maxw.setValue(int(o.get("image_max_width", 0)))
            self.chk_images.setChecked(bool(o["extract_images"]))
            self.chk_cover.setChecked(bool(o["extract_cover"]))
            self.chk_scanned_figs.setChecked(bool(o.get("extract_scanned_figures", True)))
            self.chk_fm.setChecked(bool(o["include_frontmatter"]))
            self.ed_custom_tags.setText(o.get("custom_tags", ""))
            self.ed_corrections.setText(o.get("corrections_file", ""))
            self.ed_custom_yaml.setPlainText(o.get("custom_yaml", ""))
            self.chk_toc.setChecked(bool(o["include_toc"]))
            self.chk_split.setChecked(bool(o["split_chapters"]))
            self.chk_callouts.setChecked(bool(o["obsidian_callouts"]))
            self.chk_autolink.setChecked(bool(o.get("auto_link_refs", False)))
            self.chk_math.setChecked(bool(o["preserve_math"]))
            self.chk_footnotes.setChecked(bool(o["preserve_footnotes"]))
            self.ed_ocr_langs.setText(o["ocr_langs"])
            self.chk_ocr_prep.setChecked(bool(o.get("ocr_preprocess", True)))
            self.sp_hf_crop.setValue(int(o.get("pdf_header_footer_crop", 5)))
            self.chk_pdf_clean.setChecked(bool(o["pdf_cleanup"]))
            self.chk_page_breaks.setChecked(bool(o["pdf_page_breaks"]))
            self.tpl_builder.setText(o["filename_template"])
            self.ed_extra_pandoc.setText(o["extra_pandoc_args"])
            self.chk_report.setChecked(bool(o["save_report"]))
            self.chk_manifest.setChecked(bool(o["claude_manifest"]))
        finally:
            self._syncing_ui = False
        self._sync_options_to_quick()

    def _refresh_output_dest_combo(self):
        presets = self.settings.get("output_presets") or {"Desktops (Default)": self.settings.get("output_dir", paths.DEFAULT_OUTPUT_DIR)}
        cur_dir = os.path.normcase(os.path.normpath(self.settings.get("output_dir", paths.DEFAULT_OUTPUT_DIR)))
        self.cb_out_dest.blockSignals(True); self.cb_out_dest.clear(); sel_idx = 0
        for i, (name, path) in enumerate(presets.items()):
            self.cb_out_dest.addItem(name, path)
            self.cb_out_dest.setItemData(i, path, Qt.ItemDataRole.ToolTipRole)
            if os.path.normcase(os.path.normpath(path)) == cur_dir: sel_idx = i
        self.cb_out_dest.setCurrentIndex(sel_idx)
        self.cb_out_dest.setToolTip(self.cb_out_dest.currentData() or "")
        self.cb_out_dest.blockSignals(False)

    def _on_output_dest_changed(self):
        dest = self.cb_out_dest.currentData()
        if dest:
            self.settings["output_dir"] = dest; self.cb_out_dest.setToolTip(dest)
            self.db.save_settings(self.settings); self.set_status(f"Output destination: {dest}")

    def _refresh_preset_combos(self):
        names, cur = list(self.presets.keys()), self.settings.get("preset", "")
        for cb in (self.cb_preset_main, self.cb_preset_opt):
            cb.blockSignals(True); cb.clear(); cb.addItems(names)
            if cur in names: cb.setCurrentText(cur)
            cb.blockSignals(False)

    def _on_preset_selected(self, name):
        if name in self.presets:
            self.settings["preset"] = name
            self._load_options_into_ui(self.presets[name])
            for cb in (self.cb_preset_main, self.cb_preset_opt):
                if cb.currentText() != name:
                    cb.blockSignals(True); cb.setCurrentText(name); cb.blockSignals(False)
            self._schedule_opt_autosave(); self.set_status(f"Applied preset: {name}")

    def preset_save_as(self):
        name, ok = QInputDialog.getText(self, "Save Preset", "Preset name:", text=self.settings.get("preset", ""))
        if ok and name.strip():
            name = name.strip(); opts = self.get_options()
            self.presets[name] = opts; self.db.save_preset(name, opts)
            self.settings["preset"] = name; self._refresh_preset_combos()

    def preset_update(self):
        name = self.cb_preset_opt.currentText().strip()
        if not name: return self.preset_save_as()
        opts = self.get_options(); self.presets[name] = opts; self.db.save_preset(name, opts)
        self.set_status(f"Updated preset: {name}")

    def preset_delete(self):
        name = self.cb_preset_opt.currentText().strip()
        if name in self.presets and QMessageBox.question(self, APP_NAME, f"Delete preset '{name}'?") == QMessageBox.StandardButton.Yes:
            del self.presets[name]; self.db.delete_preset(name); self.settings["preset"] = ""; self._refresh_preset_combos()

    # ================================================================ Staged Books + Search/Filter
    def _add_staged_paths(self, file_list, persist=True):
        existing = {s["path"] for s in self.staged}
        added = 0
        for p in file_list:
            p = os.path.normpath(p)
            if os.path.isdir(p):
                for root, _, files in os.walk(p):
                    for fn in sorted(files):
                        if fn.lower().endswith(db.SUPPORTED_EXTS):
                            full = os.path.join(root, fn)
                            if full not in existing:
                                existing.add(full); self._append_staged(full); added += 1
            elif os.path.isfile(p) and p.lower().endswith(db.SUPPORTED_EXTS) and p not in existing:
                existing.add(p); self._append_staged(p); added += 1
        if added:
            self._refresh_staged_table()
            if persist: self._save_staged_state()
            self.set_status(f"Added {added} book(s).")

    def _append_staged(self, path):
        self.staged.append({
            "path": path, "title": os.path.splitext(os.path.basename(path))[0],
            "fmt": os.path.splitext(path)[1].lstrip(".").upper(),
            "size_mb": os.path.getsize(path) / (1024 * 1024),
            "opts_override": None, "selected_chapters": None,
            "prev_conv": self.db.find_previous_conversion(path),
        })

    def _matches_filters(self, s):
        flt = self.cb_fmt_filter.currentData()
        if flt and flt != "ALL":
            if flt == "MOBI":
                if s["fmt"] not in ("MOBI", "AZW", "AZW3"): return False
            elif s["fmt"] != flt: return False
        q = self.ed_work_search.text().strip().lower()
        if q and q not in s["title"].lower() and q not in s["path"].lower(): return False
        return True

    def _refresh_staged_table(self):
        self._visible_staged_indices = [i for i, s in enumerate(self.staged) if self._matches_filters(s)]
        self.staged_table.setRowCount(len(self._visible_staged_indices))
        for r, s_idx in enumerate(self._visible_staged_indices):
            s = self.staged[s_idx]
            self.staged_table.setItem(r, 0, make_cell(s["title"], s["title"]))
            self.staged_table.setItem(r, 1, make_cell(s["fmt"], f"Format: {s['fmt']}"))
            size_str = f"{s['size_mb']:.1f} MB"
            self.staged_table.setItem(r, 2, make_cell(size_str, f"File size: {size_str}"))
            notes = []
            if s["opts_override"]:
                notes.append("Custom ⚙")
                if s["opts_override"].get("page_range"): notes.append(f"p.{s['opts_override']['page_range']}")
            if s["selected_chapters"] is not None: notes.append(f"{len(s['selected_chapters'])} ch")
            if s["prev_conv"]: notes.append(f"Converted {s['prev_conv']['when']}")
            note_txt = " · ".join(notes) if notes else "Ready"
            tip_txt = note_txt + ("\nDouble-click this cell to open previously converted .md file." if s["prev_conv"] else "")
            st_it = make_cell(note_txt, tip_txt)
            if s["prev_conv"]: st_it.setForeground(QColor(WARN))
            self.staged_table.setItem(r, 3, st_it)
            b_g = QPushButton("⚙"); b_g.setToolTip(f"Per-book option overrides for {s['title']}")
            b_g.clicked.connect(lambda _=False, idx=s_idx: self._edit_staged_opts(idx))
            self.staged_table.setCellWidget(r, 4, b_g)
            self.staged_table.setItem(r, 5, make_cell(elide_path(s["path"]), s["path"]))

    def _edit_staged_opts(self, s_idx):
        if s_idx >= len(self.staged): return
        s = self.staged[s_idx]
        dlg = PerBookOptionsDialog(s["title"], s["opts_override"] or self.get_options(), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            s["opts_override"] = dlg.get_options(); self._refresh_staged_table(); self._save_staged_state()

    def _on_staged_double_click(self, row, col):
        if row < len(self._visible_staged_indices):
            s = self.staged[self._visible_staged_indices[row]]
            prev = s.get("prev_conv")
            if col == 3 and prev and prev.get("main_file") and os.path.isfile(prev["main_file"]):
                open_path(prev["main_file"])
            else:
                self.preview_selected()

    def _resolve_start_dir(self, primary_key, fallback_key):
        for k in (primary_key, fallback_key):
            cand = (self.settings.get(k) or "").strip()
            if cand and os.path.isdir(cand): return cand
            if cand:
                parent = os.path.dirname(cand)
                if parent and os.path.isdir(parent): return parent
        return ""

    def add_files_dialog(self):
        start_dir = self._resolve_start_dir("last_add_files_dir", "last_add_folder")
        files, _ = QFileDialog.getOpenFileNames(self, "Select Books", start_dir, "Books & PDFs (*.pdf *.epub *.mobi *.azw *.azw3);;All Files (*.*)")
        if files:
            self.settings["last_add_files_dir"] = os.path.dirname(os.path.normpath(files[0]))
            self.db.save_settings(self.settings); self._add_staged_paths(files)

    def add_folder_dialog(self):
        start_dir = self._resolve_start_dir("last_add_folder", "last_add_files_dir")
        folder = QFileDialog.getExistingDirectory(self, "Select Folder Containing Books", start_dir)
        if folder:
            norm = os.path.normpath(folder)
            self.settings["last_add_folder"] = norm
            self.db.save_settings(self.settings); self._add_staged_paths([norm])

    def remove_selected_staged(self):
        rows = sorted({idx.row() for idx in self.staged_table.selectedIndexes()}, reverse=True)
        for s_idx in sorted({self._visible_staged_indices[r] for r in rows if 0 <= r < len(self._visible_staged_indices)}, reverse=True):
            self.staged.pop(s_idx)
        self._refresh_staged_table(); self._save_staged_state()

    def clear_staged(self):
        self.staged.clear(); self._refresh_staged_table()
        self.inspect_lbl.setText(""); self.inspect_lbl.setToolTip(""); self._save_staged_state()

    def _selected_staged_idx(self):
        rows = sorted({idx.row() for idx in self.staged_table.selectedIndexes()})
        if rows and rows[0] < len(self._visible_staged_indices): return self._visible_staged_indices[rows[0]]
        return self._visible_staged_indices[0] if self._visible_staged_indices else -1

    def inspect_selected(self):
        idx = self._selected_staged_idx()
        if idx < 0: return
        self.inspect_lbl.setText("Inspecting file metadata...")
        self._inspect_thread = InspectThread(self.staged[idx]["path"])
        self._inspect_thread.done.connect(self._on_inspect_done)
        self._launch(self._inspect_thread)

    def _on_inspect_done(self, info):
        if self._shut_down: return
        parts = [f"Title: {info['title']}"]
        if info.get("author"): parts.append(f"Author: {info['author']}")
        if info.get("units"):
            parts.append(f"{info['units']} {info['unit_label']}")
            if getattr(self, "_current_preview_path", "") == info.get("path"):
                self.lbl_prev_total.setText(f"/ {info['units']}")
                self.sp_prev_pages.setMaximum(max(1, int(info["units"])))
        if info.get("scanned_hint"): parts.append("⚠ Scanned PDF detected (RapidOCR Latin ready)")
        txt = "  ·  ".join(parts)
        self.inspect_lbl.setText(txt); self.inspect_lbl.setToolTip(txt)

    # ================================================================ Single-Flight Live Preview
    def _cancel_active_preview(self):
        old = self._preview_thread
        if old is not None:
            old.stop()
            for sig in (old.progress, old.done, old.failed, old.cancelled, old.log_msg):
                try:
                    sig.disconnect()
                except Exception as _e:
                    errlog.log("ui/main_window.py:MainWindow._cancel_active_preview", _e)
            if old in self._threads and not old.isFinished() and self._preview_tmp:
                old.drop_dir = self._preview_tmp       # it may still write there: a new preview starts in a new folder
                self._preview_tmp, self._preview_page_cache = None, {}
            self._preview_thread = None

    def preview_selected(self):
        idx = self._selected_staged_idx()
        if idx >= 0:
            p = self.staged[idx]["path"]
            self.ed_prev_file.setText(elide_path(p, 65))
            self.ed_prev_file.setToolTip(p)
            self._current_preview_path = p
            self.lbl_prev_total.setText("/ ...")
            self.run_preview()

    def open_external_sumatra(self):
        p = getattr(self, "_current_preview_path", "") or ""
        if not p or not os.path.isfile(p):
            idx = self._selected_staged_idx()
            if idx >= 0: p = self.staged[idx]["path"]
        if p and os.path.isfile(p):
            if not self.sumatra_view.open_external(p):
                open_path(p)

    def copy_preview_md(self):
        if self._preview_data and self._preview_data.get("markdown"):
            QApplication.clipboard().setText(self._preview_data["markdown"])
            self.set_status("Copied preview Markdown to clipboard.")

    def export_current_preview_book(self):
        p = getattr(self, "_current_preview_path", "") or ""
        if not p or not os.path.isfile(p): return
        for i, s in enumerate(self.staged):
            if s["path"] == p:
                self._queue_single_staged(i); return
        self.items.append(self.new_item(p, self.get_options()))
        self.refresh_queue(); self.db.save_queue(self.items)
        self.tabs.setCurrentWidget(self.t_queue)
        if not self.settings.get("queue_paused", False): self.schedule()

    def run_preview(self):
        p = getattr(self, "_current_preview_path", "") or ""
        if not p or not os.path.isfile(p):
            idx = self._selected_staged_idx()
            if idx < 0: return
            p = self.staged[idx]["path"]
            self._current_preview_path = p
            self.ed_prev_file.setText(elide_path(p, 65))
            self.ed_prev_file.setToolTip(p)

        # Cancel & disconnect any in-flight preview so progress bars never fight
        self._cancel_active_preview()
        self._preview_req_id += 1
        req_id = self._preview_req_id

        if getattr(self.sumatra_view, "_current_file", "") != p:
            self.sumatra_view.load_file(p)

        opts = next((s["opts_override"] for s in self.staged if s["path"] == p and s["opts_override"]), self.get_options())
        prange = None if self.chk_prev_full.isChecked() else (1, self.sp_prev_pages.value())

        sig = self._preview_opts_signature(p, opts)
        if sig != self._preview_cache_sig:
            if self._preview_tmp and os.path.isdir(self._preview_tmp):
                shutil.rmtree(self._preview_tmp, ignore_errors=True)
            self._preview_tmp = None
            self._preview_page_cache = {}
            self._preview_cache_sig = sig
        elif self._preview_tmp and not os.path.isdir(self._preview_tmp):     # "Clear previews" took its pictures
            self._preview_tmp, self._preview_page_cache = None, {}

        self.prev_progress.setValue(5)
        self.prev_progress.setFormat("Generating Markdown Preview... %p%")
        self.prev_progress.setVisible(True)
        cached_n = len(self._preview_page_cache)
        hint = f" (reusing {cached_n} cached page(s))" if cached_n else ""
        self.prev_status.setText(f"Generating Markdown preview{hint}...")
        self.prev_status.setToolTip(self.prev_status.text())

        t = PreviewThread(
            req_id, p, opts, self.settings, prange,
            page_cache=dict(self._preview_page_cache),      # its own copy, taken over only when the preview is shown
            reuse_dir=self._preview_tmp,
        )
        t.log_msg.connect(self._on_preview_log)
        t.progress.connect(self._on_preview_progress)
        t.done.connect(self._render_preview)
        t.failed.connect(self._preview_failed)
        t.cancelled.connect(self._on_preview_cancelled)
        self._preview_thread = t
        self._launch(t)

    def _on_preview_log(self, req_id, msg):
        if req_id == self._preview_req_id:
            self.log(msg)

    def _on_preview_progress(self, req_id, pct, msg):
        if req_id != self._preview_req_id:
            return
        self.prev_progress.setValue(max(0, min(100, int(pct))))
        self.prev_progress.setFormat(f"{msg} (%p%)")
        self.prev_status.setText(f"Generating Markdown preview: {msg}")
        self.prev_status.setToolTip(f"Generating Markdown preview: {msg}")

    def _on_preview_cancelled(self, req_id):
        if req_id == self._preview_req_id:
            self.prev_progress.setVisible(False)
            self.prev_status.setText("Preview cancelled.")

    def _preview_failed(self, req_id, err):
        if req_id != self._preview_req_id:
            return
        self.prev_progress.setVisible(False)
        msg = f"Markdown preview failed: {err}"
        self.prev_status.setText(msg); self.prev_status.setToolTip(msg); self.log(msg)

    def _resolve_preview_image(self, raw_ref, attach_dir, element_info, raw_tag_kind):
        raw_ref = (raw_ref or "").strip()
        if raw_ref.startswith("<") and raw_ref.endswith(">"):
            raw_ref = raw_ref[1:-1]
        decoded = urllib.parse.unquote(raw_ref).strip()
        base = os.path.basename(decoded.replace("\\", "/"))
        found = None                    # only by name, and only in this book's own folder
        if base and os.path.isdir(attach_dir):
            low = base.lower()
            for f in os.listdir(attach_dir):
                if f.lower() == low and os.path.isfile(os.path.join(attach_dir, f)):
                    found = os.path.join(attach_dir, f); break
        if found:
            display_path, dims, size_attrs = found, "", ""
            ready = ((self._preview_data or {}).get("trimmed") or {}).get(os.path.normcase(found))
            if ready:
                display_path, iw, ih, real_w, real_h = ready
                dims = f" ({real_w}x{real_h}px)"
                pane_w = max(520, self.obs_browser.viewport().width() - 44)
                scale = min(1.0, pane_w / max(1, iw))
                size_attrs = f' width="{max(1, int(round(iw * scale)))}" height="{max(1, int(round(ih * scale)))}"'
            url = QUrl.fromLocalFile(os.path.abspath(display_path)).toString()
            element_info[url] = f"Element: Image ({raw_tag_kind})\nFile: {os.path.basename(found)}{dims}\nStatus: Loaded OK\nPath: {found}"
            return f'<div style="line-height:100%; margin:4px 0 2px 0;"><img src="{url}"{size_attrs} /></div>'
        key = f"inspect://missing/{urllib.parse.quote(raw_ref)}"
        element_info[key] = f"Element: Missing Image ({raw_tag_kind})\nReference: {raw_ref}\nChecked: {attach_dir}"
        return f'<p><a href="{key}" style="display:inline-block;padding:6px 10px;border:1px dashed #d97706;background:#fef3c7;color:#92400e;border-radius:4px;text-decoration:none;font-size:9pt;">⚠ Missing image: {html_lib.escape(base or raw_ref)}</a></p>'

    def _build_obsidian_preview_html(self, md_text, attach_dir):
        element_info = {}
        text, fm_html = md_text, ""
        fm_match = re.match(r"^---\n(.*?)\n---\n*", text, re.DOTALL)
        if fm_match:
            fm_raw = fm_match.group(1); text = text[fm_match.end():]
            rows = [f"<tr><td style='color:#6b7280;padding:3px 10px 3px 0;'><b>{html_lib.escape(ln.split(':',1)[0].strip())}</b></td><td style='color:#111827;'>{html_lib.escape(ln.split(':',1)[1].strip())}</td></tr>" for ln in fm_raw.splitlines() if ":" in ln]
            fm_html = f"<div style='background:#f8f7fc;border:1px solid #d8d4e8;border-radius:6px;padding:10px 12px;margin-bottom:12px;'><div style='color:#374151;font-size:9pt;margin-bottom:4px;'><b>PROPERTIES (YAML Frontmatter)</b></div><table>{''.join(rows)}</table></div>"

        # the book's own <img> first: the two below write <img> themselves, and theirs must not be looked up again
        text = re.sub(r'<img\s+[^>]*src=["\']([^"\']+)["\'][^>]*>', lambda m: self._resolve_preview_image(m.group(1), attach_dir, element_info, "Raw HTML <img>"), text, flags=re.IGNORECASE)
        text = re.sub(r"!\[\[(.+?)\]\]", lambda m: self._resolve_preview_image(m.group(1), attach_dir, element_info, "Obsidian wikilink"), text)
        text = postprocess.IMG_MD_RE.sub(lambda m: self._resolve_preview_image(m.group(2), attach_dir, element_info, f"Markdown image alt='{html_lib.escape(m.group(1))}'"), text)

        def _wiki_link(m):
            inner = m.group(1); label = inner.split("|")[-1]
            key = f"inspect://wikilink/{urllib.parse.quote(inner)}"
            element_info[key] = f"Element: Obsidian Wikilink\nTarget: [[{inner}]]"
            return f'<a href="{key}" style="color:#1f2937;background:#f3f4f6;padding:1px 6px;border-radius:3px;text-decoration:none;">{html_lib.escape(label)}</a>'
        text = re.sub(r"(?<!!)\[\[([^\]]+)\]\]", _wiki_link, text)

        try:
            import markdown as md_lib
            html_body = md_lib.markdown(text, extensions=["tables", "fenced_code", "footnotes"])
        except Exception:
            html_body = f"<pre>{html_lib.escape(text)}</pre>"

        html_body = re.sub(
            r"<blockquote>\s*<p>\[!([a-zA-Z]+)\]\s*(.*?)</p>\s*</blockquote>",
            lambda m: f"<div style='border-left:4px solid #7c5cf0;background:#f5f3ff;padding:8px 12px;border-radius:4px;margin:8px 0;'><div style='color:#111827;font-weight:bold;margin-bottom:4px;'>{html_lib.escape(m.group(1).upper())}</div><div style='color:#1f2937;'>{m.group(2)}</div></div>",
            html_body, flags=re.DOTALL,
        )
        html_body = re.sub(r"(</div>)(?:\s*<p>\s*(?:<br\s*/?>)?\s*</p>)+", r"\1", html_body, flags=re.I)

        css = (
            "body{background:#ffffff;color:#111827;font-family:'Segoe UI',sans-serif;padding:14px 18px;}"
            "p,li,blockquote,td{line-height:1.5;} p{margin:3px 0 7px 0;}"
            "h1{color:#111827;font-size:19pt;border-bottom:1px solid #e5e7eb;padding-bottom:4px;margin:12px 0 6px 0;}"
            "h2{color:#111827;font-size:14.5pt;margin:10px 0 5px 0;} h3{color:#1f2937;font-size:12pt;margin:8px 0 4px 0;}"
            "blockquote{border-left:3px solid #7c5cf0;padding:4px 10px;margin:6px 0;color:#374151;background:#f9fafb;}"
            "code,pre{background:#f3f4f6;color:#111827;padding:2px 5px;border-radius:3px;font-family:Consolas,monospace;}"
            "table{border-collapse:collapse;width:100%;margin:6px 0;} th,td{border:1px solid #d1d5db;padding:6px;} a{color:#2563eb;}"
        )
        return f"<html><head><style>{css}</style></head><body>{fm_html}{html_body}</body></html>", element_info

    def _render_preview(self, req_id, res):
        if req_id != self._preview_req_id or self._shut_down:
            return
        new_tmp = res.get("temp_dir")
        if self._preview_thread is not None and self._preview_thread.req_id == req_id:
            self._preview_page_cache = self._preview_thread.page_cache
        if self._preview_tmp and self._preview_tmp != new_tmp and os.path.isdir(self._preview_tmp):
            shutil.rmtree(self._preview_tmp, ignore_errors=True)
        self._preview_tmp, self._preview_data = new_tmp, res
        self.prev_progress.setValue(100)
        self.prev_progress.setVisible(False)
        st = res.get("stats", {})
        tot = st.get("total_units")
        if tot:
            self.lbl_prev_total.setText(f"/ {tot}")
            self.sp_prev_pages.setMaximum(max(1, int(tot)))
        else:
            self.lbl_prev_total.setText("/ All")
        conf_str = f"  ·  OCR conf: {st['ocr_avg_conf']:.0f}%" if st.get("ocr_avg_conf") is not None else ""
        status_txt = f"Engine: {st.get('engine')}  ·  Images: {st.get('images', 0)}  ·  OCR pages: {st.get('ocr_pages', 0)}{conf_str}  ·  Warnings: {len(res.get('warnings', []))}"
        self.prev_status.setText(status_txt)
        self.prev_status.setToolTip(status_txt)
        self.raw_edit.setPlainText(res["markdown"])
        self.rep_edit.setPlainText(res["report_md"])

        attach_dir = res.get("attach_dir", "")
        self.obs_browser.set_folder(new_tmp)

        obs_html, obs_info = self._build_obsidian_preview_html(res["markdown"], attach_dir)
        self.obs_browser.set_element_info(obs_info)
        self.obs_browser.setHtml(obs_html)

    def pick_chapters_for_preview(self):
        if not self._preview_data:
            QMessageBox.information(self, APP_NAME, "Tick 'Full' and run a preview first to detect all chapters.")
            return
        chs = self._preview_data.get("detected_chapters") or []
        if len(chs) < 2:
            QMessageBox.information(self, APP_NAME, "Fewer than 2 chapters detected. Try ticking 'Full' and refreshing preview.")
            return
        dlg = ChapterPickerDialog(chs, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            chosen = dlg.selected_chapters()
            p = getattr(self, "_current_preview_path", "")
            for s in self.staged:
                if s["path"] == p: s["selected_chapters"] = chosen; break
            self._refresh_staged_table(); self._save_staged_state()
            self.set_status(f"Selected {len(chosen)} chapter(s) for export.")

    # ================================================================ Queue, In-Place Updates, Priority & ETA
    def new_item(self, path, opts, selected_chapters=None):
        return {
            "id": uuid.uuid4().hex[:10], "path": path,
            "title": os.path.splitext(os.path.basename(path))[0],
            "format": os.path.splitext(path)[1].lstrip(".").upper(),
            "status": "queued", "progress": 0, "msg": "Queued",
            "opts": copy.deepcopy(opts), "output_dir": self.settings.get("output_dir", paths.DEFAULT_OUTPUT_DIR),
            "main_file": "", "attach_dir": "", "report_md": "", "manifest_path": "", "warnings": [],
            "selected_chapters": selected_chapters, "retries": 0,
        }

    def queue_staged(self, start=True):
        if not self.staged:
            QMessageBox.information(self, APP_NAME, "Add at least one PDF, EPUB, or MOBI file first.")
            return
        g_opts = self.get_options()
        for s in self.staged:
            self.items.append(self.new_item(s["path"], s["opts_override"] or g_opts, selected_chapters=s["selected_chapters"]))
        self.clear_staged(); self.refresh_queue(); self.db.save_queue(self.items)
        self.tabs.setCurrentWidget(self.t_queue)
        if start and not self.settings.get("queue_paused", False): self.schedule()

    def toggle_pause_queue(self):
        self.settings["queue_paused"] = not bool(self.settings.get("queue_paused", False))
        self.db.save_settings(self.settings); self._update_pause_btn()
        if not self.settings["queue_paused"]: self.schedule()

    def _update_pause_btn(self):
        paused = bool(self.settings.get("queue_paused", False))
        self.b_pause.setText("Resume Queue (Paused)" if paused else "Pause Queue")
        self.b_pause.setProperty("danger", paused)
        self.b_pause.style().unpolish(self.b_pause); self.b_pause.style().polish(self.b_pause)

    def _unpause(self):
        self.settings["queue_paused"] = False
        self.db.save_settings(self.settings); self._update_pause_btn()

    def start_queue(self):
        self._unpause()
        for it in self.items:
            if it["status"] == "cancelled": it["status"], it["msg"] = "queued", "Queued"
        self.schedule()

    def stop_all(self):
        self.settings["queue_paused"] = True; self.db.save_settings(self.settings); self._update_pause_btn()
        for it in self.items:
            if it["status"] == "queued": it["status"], it["msg"] = "cancelled", "Cancelled"
            elif it["status"] == "converting": it["msg"] = "Stopping..."
        for w in list(self.workers.values()): w.stop()
        self._batch_start_ts = None; self.refresh_queue(); self.db.save_queue(self.items); self._update_taskbar_title()
        self.set_status("Stopped all queued and active conversions.")

    def q_move(self, delta):
        rows = sorted({idx.row() for idx in self.q_table.selectedIndexes()})
        if not rows: return
        r, nr = rows[0], rows[0] + delta
        if 0 <= nr < len(self.items):
            self.items[r], self.items[nr] = self.items[nr], self.items[r]
            self.refresh_queue(); self.q_table.selectRow(nr); self.db.save_queue(self.items)

    def q_retry_all_failed(self):
        changed = False
        for it in self.items:
            if it["status"] in ("error", "cancelled") and it["id"] not in self.workers:
                it["status"], it["progress"], it["msg"], it["retries"] = "queued", 0, "Queued", 0; changed = True
        if changed:
            self._unpause(); self.schedule()

    def schedule(self):
        if self.settings.get("queue_paused", False):
            self.refresh_queue(); self._update_taskbar_title(); return
        if self._shut_down: return
        limit = max(1, int(self.settings.get("parallel", 2)))
        started_any = False
        for it in self.items:
            if len(self.workers) >= limit: break
            if it["status"] == "queued": self._start_item(it); started_any = True
        if started_any and self._batch_start_ts is None: self._batch_start_ts = time.time()
        if not self.workers: self._batch_start_ts = None
        self.refresh_queue(); self._update_taskbar_title()

    def _start_item(self, it):
        it["status"], it["progress"], it["msg"] = "converting", 5, "Starting..."
        w = engine.ConvertWorker(it["id"], it["path"], it["output_dir"], copy.deepcopy(it["opts"]), copy.deepcopy(self.settings), selected_chapters=it.get("selected_chapters"))
        w.progress.connect(self._on_progress)
        w.log_msg.connect(lambda _id, m: self.log(f"[{it['title']}] {m}"))
        w.finished_ok.connect(self._on_done); w.failed.connect(self._on_failed); w.cancelled.connect(self._on_cancelled)
        self.workers[it["id"]] = w; self._launch(w)
        self.log(f"Converting {os.path.basename(it['path'])} ({it['format']})...")

    def _find_idx(self, iid):
        for i, it in enumerate(self.items):
            if it["id"] == iid: return i, it
        return -1, None

    def _on_progress(self, iid, pct, msg):
        row, it = self._find_idx(iid)
        if it is not None:
            it["progress"], it["msg"] = pct, msg
            if 0 <= row < self.q_table.rowCount():
                p_it, s_it = self.q_table.item(row, 2), self.q_table.item(row, 3)
                if p_it: p_it.setText(f"{pct}%"); p_it.setToolTip(f"{pct}%")
                if s_it: s_it.setText(msg); s_it.setToolTip(msg)
            self._update_taskbar_title()

    def _on_done(self, iid, res):
        if self._shut_down: return
        self.workers.pop(iid, None); _, it = self._find_idx(iid)
        if it:
            it.update({
                "status": "done", "progress": 100, "main_file": res.get("main_file", ""),
                "result_dir": res.get("output_dir", ""), "attach_dir": res.get("attach_dir", ""),
                "report_md": res.get("report_md", ""), "manifest_path": res.get("manifest_path", ""),
                "warnings": res.get("warnings", []),
                "msg": "Skipped (exists)" if res.get("skipped") else f"Done ({len(res.get('files', []))} file(s))",
            })
            self.log(f"Finished {it['title']} -> {it['main_file'] or it['result_dir']}")
            self.db.add_history(it); self.history = self.db.load_history(); self.refresh_history(); self.db.save_queue(self.items)
            if not self.workers and self.settings.get("notify", True):
                updater.notify(APP_NAME, f"Finished converting {it['title']}.")
        self.schedule()

    def _on_failed(self, iid, err):
        if self._shut_down: return
        self.workers.pop(iid, None); _, it = self._find_idx(iid)
        if it:
            if self.settings.get("auto_retry_failed", True) and it.get("retries", 0) < 1 and not self.settings.get("queue_paused", False):
                it["retries"] = it.get("retries", 0) + 1
                it["status"], it["progress"], it["msg"] = "queued", 0, "Auto-retrying..."
                self.log(f"Retrying [{it['title']}] after error: {err}")
            else:
                it["status"], it["msg"] = "error", f"Error: {err[:90]}"
                self.log(f"ERROR [{it['title']}]: {err}")
                self.db.add_history(it); self.history = self.db.load_history(); self.refresh_history()
            self.db.save_queue(self.items)
        self.schedule()

    def _on_cancelled(self, iid):
        if self._shut_down: return
        self.workers.pop(iid, None); _, it = self._find_idx(iid)
        if it: it["status"], it["msg"] = "cancelled", "Cancelled"; self.db.save_queue(self.items)
        self.schedule()

    def _update_taskbar_title(self):
        active = [it for it in self.items if it["status"] in ("converting", "queued")]
        if self.workers and active:
            avg = int(sum(it.get("progress", 0) for it in active) / len(active))
            eta_txt = ""
            if self._batch_start_ts and avg > 5:
                elapsed = max(1.0, time.time() - self._batch_start_ts)
                mm, ss = divmod(int(elapsed * (100 - avg) / avg), 60)
                eta_txt = f"  ·  ETA {mm:02d}:{ss:02d}"
            self.setWindowTitle(f"{APP_NAME} - {avg}% Converting")
            self.q_eta_lbl.setText(f"Active: {len(self.workers)}  ·  Remaining: {len(active)}  ·  Overall: {avg}%{eta_txt}")
        else:
            self.setWindowTitle(APP_NAME); self.q_eta_lbl.setText("")

    def refresh_queue(self):
        self.q_table.setRowCount(len(self.items))
        for r, it in enumerate(self.items):
            self.q_table.setItem(r, 0, make_cell(it["title"], f"{it['title']}\n{it['path']}"))
            self.q_table.setItem(r, 1, make_cell(it["format"]))
            self.q_table.setItem(r, 2, make_cell(f"{it.get('progress', 0)}%"))
            st_it = make_cell(it.get("msg", it["status"]))
            if it["status"] == "done": st_it.setForeground(QColor(OK))
            elif it["status"] == "error": st_it.setForeground(QColor(ERR))
            self.q_table.setItem(r, 3, st_it)
            warns = it.get("warnings") or []
            self.q_table.setItem(r, 4, make_cell(str(len(warns)), "\n".join(warns) if warns else "No warnings"))
            b_g = QPushButton("⚙"); b_g.setToolTip(f"Per-book option overrides for {it['title']}")
            b_g.clicked.connect(lambda _=False, iid=it["id"]: self._edit_queue_opts(iid))
            self.q_table.setCellWidget(r, 5, b_g)
        self.tabs.setTabText(2, f"Queue ({sum(1 for it in self.items if it['status'] in ('queued', 'converting'))})")

    def _edit_queue_opts(self, iid):
        _, it = self._find_idx(iid)
        if not it or iid in self.workers: return
        dlg = PerBookOptionsDialog(it["title"], it["opts"], self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            it["opts"] = dlg.get_options(); self.db.save_queue(self.items)

    def _selected_q_items(self):
        return [self.items[r] for r in sorted({idx.row() for idx in self.q_table.selectedIndexes()}) if 0 <= r < len(self.items)]

    def q_retry(self):
        for it in self._selected_q_items():
            if it["id"] not in self.workers:
                it["status"], it["progress"], it["msg"], it["retries"] = "queued", 0, "Queued", 0
        self._unpause(); self.schedule()

    def q_remove(self):
        rem_ids = {it["id"] for it in self._selected_q_items() if it["id"] not in self.workers}
        self.items = [it for it in self.items if it["id"] not in rem_ids]; self.refresh_queue(); self.db.save_queue(self.items)

    def q_clear_done(self):
        self.items = [it for it in self.items if it["status"] != "done"]; self.refresh_queue(); self.db.save_queue(self.items)

    def q_open_file(self):
        for it in self._selected_q_items():
            if it.get("main_file"): open_path(it["main_file"]); break

    def q_open_folder(self):
        for it in self._selected_q_items(): open_path(it.get("result_dir") or it.get("output_dir")); break

    def q_view_report(self):
        for it in self._selected_q_items():
            dlg = ReportDialog(it["title"], it.get("report_md", ""), show_ocr_btn=(it["format"] == "PDF"), parent=self)
            dlg.rerun_ocr_requested.connect(lambda item=it: self._rerun_with_ocr(item["path"], item["opts"]))
            dlg.exec(); break

    def _rerun_with_ocr(self, src_path, base_opts):
        if not os.path.isfile(src_path): return
        opts = copy.deepcopy(base_opts or self.get_options()); opts["ocr_mode"] = "force"
        self.items.append(self.new_item(src_path, opts)); self.refresh_queue(); self.db.save_queue(self.items)
        self.tabs.setCurrentWidget(self.t_queue); self._unpause(); self.schedule()

    def _copy_claude_and_open(self, manifest_path, attach_dir):
        prompt = "For each image attached from this folder, write a concise 1-3 sentence visual description suitable for Obsidian search. Return a Markdown list matching each ![[...]] filename."
        if manifest_path and os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as f: prompt = f.read()
            except OSError as _e:
                errlog.log("ui/main_window.py:MainWindow._copy_claude_and_open", _e)
        QApplication.clipboard().setText(prompt)
        if attach_dir and os.path.isdir(attach_dir): open_path(attach_dir)
        self.set_status("Copied Claude image prompt to clipboard and opened attachments folder.")

    def q_copy_claude(self):
        for it in self._selected_q_items():
            self._copy_claude_and_open(it.get("manifest_path", ""), it.get("attach_dir", "")); break

    # ================================================================ History
    def refresh_history(self):
        self.h_table.setRowCount(len(self.history))
        for r, h in enumerate(self.history):
            self.h_table.setItem(r, 0, make_cell(h["when"]))
            self.h_table.setItem(r, 1, make_cell(h["title"]))
            self.h_table.setItem(r, 2, make_cell(h["format"]))
            st_it = make_cell(h["status"]); st_it.setForeground(QColor(OK if h["status"] == "done" else ERR))
            self.h_table.setItem(r, 3, st_it)
            out_full = h["main_file"] or h["output_dir"]
            self.h_table.setItem(r, 4, make_cell(elide_path(out_full), out_full))

    def _selected_h_items(self):
        return [self.history[r] for r in sorted({idx.row() for idx in self.h_table.selectedIndexes()}) if 0 <= r < len(self.history)]

    def h_retry(self):
        added = False
        for h in self._selected_h_items():
            if os.path.isfile(h["path"]):
                self.items.append(self.new_item(h["path"], h.get("opts") or self.get_options())); added = True
        if added:
            self.refresh_queue(); self.db.save_queue(self.items); self.tabs.setCurrentWidget(self.t_queue)
            self._unpause(); self.schedule()

    def h_open_file(self):
        for h in self._selected_h_items():
            if h.get("main_file"): open_path(h["main_file"]); break

    def h_open_folder(self):
        for h in self._selected_h_items(): open_path(h.get("output_dir")); break

    def h_view_report(self):
        for h in self._selected_h_items():
            dlg = ReportDialog(h["title"], h.get("report_md", ""), show_ocr_btn=(h["format"] == "PDF"), parent=self)
            dlg.rerun_ocr_requested.connect(lambda item=h: self._rerun_with_ocr(item["path"], item.get("opts")))
            dlg.exec(); break

    def h_copy_claude(self):
        for h in self._selected_h_items():
            self._copy_claude_and_open(h.get("manifest_path", ""), h.get("attach_dir", "")); break

    def h_clear(self):
        if QMessageBox.question(self, APP_NAME, "Clear conversion history?") == QMessageBox.StandardButton.Yes:
            self.db.clear_history(); self.history.clear(); self.refresh_history()

    # ================================================================ Settings, Tools & Lifecycle
    def open_settings(self):
        dlg = SettingsDialog(self.settings, self.db, self)
        dlg.run_tools_now.connect(lambda: self._run_tools(force=True))
        dlg.download_calibre_now.connect(self._download_calibre)
        dlg.backup_imported.connect(self._on_backup_imported)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.db.save_settings(self.settings); self._refresh_output_dest_combo(); self.set_status("Settings saved.")

    def _on_backup_imported(self):
        self._opt_save_timer.stop()
        self.presets = self.db.load_presets()
        self._refresh_preset_combos()
        self._load_options_into_ui(self.settings["options"])
        self._refresh_output_dest_combo(); self._update_pause_btn()

    def _download_calibre(self):
        if self._calibre_thread and self._calibre_thread.isRunning(): return
        self.set_status("Downloading Calibre Portable into bin/calibre/ (check Log tab for progress)...")
        self._calibre_thread = CalibreDownloadThread()
        self._calibre_thread.log_msg.connect(self.log); self._calibre_thread.finished_calibre.connect(self._on_calibre_done)
        self._launch(self._calibre_thread)

    def _on_calibre_done(self, found_path):
        if self._shut_down: return
        if found_path:
            self.settings["calibre_path"] = found_path; self.db.save_settings(self.settings)
            self.set_status(f"Calibre Portable ready: {found_path}")
        else:
            self.set_status("Calibre Portable download finished (see Log tab for details).")

    def log(self, text):
        line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {text}"
        self.log_edit.appendPlainText(line)
        try:
            os.makedirs(paths.LOGS, exist_ok=True)
            with open(os.path.join(paths.LOGS, f"{datetime.date.today().strftime('%d-%m-%y')}.log"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError as _e:
            errlog.log("ui/main_window.py:MainWindow.log", _e)

    def export_log(self):
        dest, _ = QFileDialog.getSaveFileName(self, "Export Log", "book2vr.log", "Log (*.log);;Text (*.txt)")
        if dest:
            with open(dest, "w", encoding="utf-8") as f: f.write(self.log_edit.toPlainText())

    def _startup(self):
        det_p, rec_p, _ = updater.latin_ocr_paths()
        if updater.should_check_on_startup(self.settings) or not updater.sumatra_path() or not (det_p and rec_p):
            self._run_tools(force=False)
        elif not self.settings.get("queue_paused", False) and self.settings.get("auto_resume", True):
            self.schedule()

    def _run_tools(self, force=False):
        if self._tools_thread and self._tools_thread.isRunning(): return
        self.set_status("Checking portable tools (Pandoc, SumatraPDF & RapidOCR Latin PP-OCRv5)...")
        self._tools_thread = ToolSetupThread(self.settings, self.ed_ocr_langs.text().strip() or "eng+por", force=force)
        self._tools_thread.log_msg.connect(self.log); self._tools_thread.finished_tools.connect(self._on_tools_done)
        self._launch(self._tools_thread)

    def _on_tools_done(self, found):
        if self._shut_down: return
        self.settings.update(found)
        self.db.save_settings(self.settings)
        self.set_status("Portable tools ready (Pandoc, SumatraPDF & RapidOCR Latin PP-OCRv5).")
        p = getattr(self, "_current_preview_path", "")
        if p and os.path.isfile(p): self.sumatra_view.load_file(p)
        if not self.settings.get("queue_paused", False) and self.settings.get("auto_resume", True): self.schedule()

    def showEvent(self, event):
        super().showEvent(event)
        focus = QApplication.focusWidget()
        if focus is None or not (focus is self or self.isAncestorOf(focus)):
            self.setFocus()

    def is_busy(self):
        return bool(self.workers)

    def show_settings(self):
        self.open_settings()

    def closeEvent(self, event):
        if self.shutdown():
            event.accept()
        else:
            event.ignore()

    def shutdown(self, confirm: bool = True) -> bool:
        """Stop work and save. False if the user chose not to quit."""
        if self._shut_down:
            return True
        if self.workers:
            if confirm and QMessageBox.question(self, APP_NAME, "Conversions are running. Stop them and quit?") != QMessageBox.StandardButton.Yes:
                return False
            for w in list(self.workers.values()): w.stop()
            for it in self.items:
                if it["status"] == "converting": it["status"] = "queued"
        self._opt_save_timer.stop()
        self._cancel_active_preview()
        updater.CANCEL.set()
        end = time.time() + 12              # all of them together
        for t in list(self._threads):
            if not t.wait(max(1, int((end - time.time()) * 1000))):
                _LEFT_RUNNING.append(t)
        self.sumatra_view.stop_reader()
        if self._preview_tmp and os.path.isdir(self._preview_tmp):
            shutil.rmtree(self._preview_tmp, ignore_errors=True)
        self.settings["options"] = self.get_options()
        self.db.save_settings(self.settings); self.db.save_queue(self.items)

        if self.standalone:
            geom_b64 = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.ui_state.update({
                "geometry_b64": geom_b64, "maximized": self.isMaximized(),
                "w": self.normalGeometry().width(), "h": self.normalGeometry().height(),
            })
        self.ui_state.update({
            "splitter": self.splitter.sizes(), "fmt_filter": self.cb_fmt_filter.currentData(),
            "hdr_staged": export_header_state(self.staged_table),
            "hdr_queue": export_header_state(self.q_table),
            "hdr_history": export_header_state(self.h_table),
            "staged_items": [
                {"path": s["path"], "opts_override": s.get("opts_override"), "selected_chapters": s.get("selected_chapters")}
                for s in self.staged if os.path.isfile(s["path"])
            ],
        })
        self.db.save_ui_state(self.ui_state); self.db.close()
        self._shut_down = True
        return True
