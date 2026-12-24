"""Reusable PySide6 widgets, flexible tables, flash-free embedded SumatraPDF with page sync,
FindBar, hover-inspectable preview browser, and expanded Per-Book Options dialog."""
import copy
import os
import subprocess

from PySide6.QtCore import QByteArray, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication, QTextDocument
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem,
    QTextBrowser, QToolTip, QVBoxLayout, QWidget,
)

from Book2VR.core import db, paths, postprocess, updater
from .styles import apply_dark_titlebar
from Book2VR.core import errlog


def elide_path(full_path, max_len=52):
    if not full_path:
        return ""
    norm = os.path.normpath(full_path)
    if len(norm) <= max_len:
        return norm
    drive, rest = os.path.splitdrive(norm)
    parts = [p for p in rest.replace("\\", "/").split("/") if p]
    if len(parts) <= 2:
        return norm
    tail = os.sep.join(parts[-3:])
    if len(drive) + 5 + len(tail) > max_len and len(parts) >= 2:
        tail = os.sep.join(parts[-2:])
    sep = os.sep if drive else ""
    return f"{drive}{sep}...{os.sep}{tail}"


def make_cell(text, tooltip=None):
    it = QTableWidgetItem(str(text))
    it.setToolTip(str(tooltip if tooltip is not None else text))
    return it


def configure_flexible_table(table, default_widths=None, saved_state_b64=None):
    hdr = table.horizontalHeader()
    hdr.setSectionsMovable(True)
    hdr.setSectionsClickable(True)
    hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    hdr.setStretchLastSection(True)
    hdr.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    if default_widths:
        for col, w in default_widths.items():
            table.setColumnWidth(col, w)

    if saved_state_b64:
        try:
            hdr.restoreState(QByteArray.fromBase64(saved_state_b64.encode("ascii")))
        except Exception as _e:
            errlog.log("ui/widgets.py:configure_flexible_table", _e)

    def _on_header_menu(pos):
        menu = QMenu(table)
        for col in range(table.columnCount()):
            h_item = table.horizontalHeaderItem(col)
            label = h_item.text() if h_item else f"Column {col + 1}"
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(not table.isColumnHidden(col))
            act.triggered.connect(lambda checked, c=col: _toggle_col(c, checked))
            menu.addAction(act)
        menu.addSeparator()
        reset_act = QAction("Show All Columns", menu)
        reset_act.triggered.connect(lambda: [table.setColumnHidden(c, False) for c in range(table.columnCount())])
        menu.addAction(reset_act)
        menu.exec(hdr.mapToGlobal(pos))

    def _toggle_col(col, visible):
        visible_cols = [c for c in range(table.columnCount()) if not table.isColumnHidden(c)]
        if not visible and len(visible_cols) <= 1:
            return
        table.setColumnHidden(col, not visible)

    hdr.customContextMenuRequested.connect(_on_header_menu)


def export_header_state(table):
    try:
        return bytes(table.horizontalHeader().saveState().toBase64()).decode("ascii")
    except Exception:
        return ""


class FindBar(QWidget):
    """Compact Ctrl+F search bar for QTextBrowser and QPlainTextEdit widgets."""
    def __init__(self, target_provider, parent=None):
        super().__init__(parent)
        self.target_provider = target_provider
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(4)
        lay.addWidget(QLabel("Find:"))
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Search text...")
        self.edit.returnPressed.connect(lambda: self.find_match(backward=False))
        lay.addWidget(self.edit, 1)
        b_prev = QPushButton("▲ Prev")
        b_next = QPushButton("▼ Next")
        b_close = QPushButton("✕")
        b_close.setFixedWidth(28)
        b_prev.clicked.connect(lambda: self.find_match(backward=True))
        b_next.clicked.connect(lambda: self.find_match(backward=False))
        b_close.clicked.connect(self.hide)
        lay.addWidget(b_prev)
        lay.addWidget(b_next)
        lay.addWidget(b_close)
        self.setVisible(False)

    def activate(self):
        self.setVisible(True)
        self.edit.setFocus()
        self.edit.selectAll()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def find_match(self, backward=False):
        q = self.edit.text()
        w = self.target_provider()
        if not q or w is None or not hasattr(w, "find"):
            return
        flags = QTextDocument.FindFlag.FindBackward if backward else QTextDocument.FindFlag(0)
        if not w.find(q, flags):
            # Wrap around
            cur = w.textCursor()
            cur.movePosition(cur.MoveOperation.End if backward else cur.MoveOperation.Start)
            w.setTextCursor(cur)
            w.find(q, flags)


def is_real_window(hwnd):
    """SumatraPDF shows an error box of its own when it is given anything else to sit in."""
    if not hwnd or QGuiApplication.platformName() != "windows":      # offscreen (tests) numbers are not windows
        return False
    import ctypes
    return bool(ctypes.windll.user32.IsWindow(ctypes.c_void_p(hwnd)))


class SumatraPreviewWidget(QWidget):
    """Embeds portable SumatraPDF.exe inside a Qt container without popup flash, supporting -page jumps."""
    download_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc = None
        self._hwnd = 0              # the window the running SumatraPDF sits in
        self._current_file = ""
        self._poll_count = 0
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(80)
        self._poll_timer.timeout.connect(self._poll_attach)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.host = QWidget(self)
        self.host.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.host.setStyleSheet("background-color: #ffffff;")
        lay.addWidget(self.host, 1)

        self.placeholder = QWidget(self)
        self.placeholder.setStyleSheet("background-color: #ffffff; color: #1f2937;")
        pl = QVBoxLayout(self.placeholder)
        pl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_msg = QLabel("Select a PDF, EPUB, or MOBI book and press Enter to open it in SumatraPDF.")
        self.lbl_msg.setStyleSheet("color: #374151; font-size: 10.5pt;")
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pl.addWidget(self.lbl_msg)

        self.btn_dl = QPushButton("Download Portable SumatraPDF Now")
        self.btn_dl.setProperty("accent", True)
        self.btn_dl.clicked.connect(self.download_requested.emit)
        self.btn_dl.setVisible(False)
        pl.addWidget(self.btn_dl, 0, Qt.AlignmentFlag.AlignCenter)

        lay.addWidget(self.placeholder, 1)
        self.host.setVisible(False)

    def load_file(self, filepath, page=None):
        self.stop_reader()
        self._current_file = filepath or ""
        if not filepath or not os.path.isfile(filepath):
            self._show_placeholder("Select a valid PDF, EPUB, or MOBI book to preview.", show_dl=False)
            return
        if not paths.IS_WIN:
            self._show_placeholder("Embedded SumatraPDF is available on Windows.", show_dl=False)
            return
        exe = updater.sumatra_path()
        if not exe:
            self._show_placeholder(
                "Portable SumatraPDF is not downloaded yet.\nClick below (or Settings -> Download / Update Tools Now) to install it into bin/sumatrapdf/.",
                show_dl=True,
            )
            return

        self.placeholder.setVisible(False)
        self.host.setVisible(True)
        hwnd = int(self.host.winId())
        if not is_real_window(hwnd):
            self._show_placeholder("SumatraPDF cannot be shown here. Use Open in SumatraPDF.", show_dl=False)
            return
        self._hwnd = hwnd
        cmd = [exe, "-plugin", str(hwnd), "-appdata", paths.SUMATRA_DIR]
        if page and int(page) > 1:
            cmd += ["-page", str(int(page))]
        cmd.append(os.path.abspath(filepath))
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            self._proc = subprocess.Popen(cmd, cwd=paths.SUMATRA_DIR, startupinfo=si)
            self._poll_count = 0
            self._poll_timer.start()
        except Exception as e:
            self._show_placeholder(f"Could not start SumatraPDF:\n{e}", show_dl=False)

    def open_external(self, filepath, page=None):
        exe = updater.sumatra_path()
        if not exe or not filepath or not os.path.isfile(filepath):
            return False
        cmd = [exe, "-appdata", paths.SUMATRA_DIR]
        if page and int(page) > 1:
            cmd += ["-page", str(int(page))]
        cmd.append(os.path.abspath(filepath))
        try:
            subprocess.Popen(cmd, cwd=paths.SUMATRA_DIR)
            return True
        except Exception:
            return False

    def _show_placeholder(self, text, show_dl=False):
        self.host.setVisible(False)
        self.placeholder.setVisible(True)
        self.lbl_msg.setText(text)
        self.btn_dl.setVisible(show_dl)

    def _poll_attach(self):
        self._poll_count += 1
        if self._sync_child_geometry(reveal=True) or self._poll_count > 40:
            self._poll_timer.stop()

    def _sync_child_geometry(self, reveal=False):
        if not paths.IS_WIN or not self._proc or self._proc.poll() is not None or not self.host.isVisible():
            return False
        found = [False]
        try:
            import ctypes
            user32 = ctypes.windll.user32
            parent_hwnd = int(self.host.winId())
            w = max(1, int(self.host.width() * self.devicePixelRatioF()))
            h = max(1, int(self.host.height() * self.devicePixelRatioF()))
            EnumChildProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def _cb(child_hwnd, _lparam):
                user32.MoveWindow(child_hwnd, 0, 0, w, h, True)
                if reveal:
                    user32.ShowWindow(child_hwnd, 5)
                found[0] = True
                return False

            user32.EnumChildWindows(parent_hwnd, EnumChildProc(_cb), 0)
        except Exception as _e:
            errlog.log("ui/widgets.py:SumatraPreviewWidget._sync_child_geometry", _e)
        return found[0]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_child_geometry(reveal=False)

    def stop_reader(self):
        self._poll_timer.stop()
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    try:
                        self._proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        self._proc.kill()
            except Exception as _e:
                errlog.log("ui/widgets.py:SumatraPreviewWidget.stop_reader", _e)
            self._proc = None


class DropTableWidget(QTableWidget):
    files_dropped = Signal(list)
    enter_pressed = Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAcceptDrops(True)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.setMouseTracking(True)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.enter_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            paths_list = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile()]
            if paths_list:
                self.files_dropped.emit(paths_list)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class InspectableTextBrowser(QTextBrowser):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._element_info = {}
        self._folder = ""

    def set_folder(self, folder):
        """Pictures are loaded only from this folder, never from another place a book points to."""
        self._folder = os.path.normcase(os.path.abspath(folder)) if folder else ""

    def loadResource(self, kind, url):
        if kind == QTextDocument.ResourceType.ImageResource.value or kind == QTextDocument.ResourceType.ImageResource:
            path = url.toLocalFile() if url.isLocalFile() else ""
            if not path or path.startswith(("//", "\\\\")) and not self._folder.startswith("\\\\"):
                return None
            if not self._folder or not os.path.normcase(os.path.abspath(path)).startswith(self._folder + os.sep):
                return None
            return super().loadResource(kind, url)
        return None                     # nothing else (style sheets, pages) comes from outside: the preview has its own

    def set_element_info(self, info_map):
        self._element_info = dict(info_map or {})

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        tip = ""
        anchor = self.anchorAt(pos)
        if anchor:
            tip = self._element_info.get(anchor, f"Link: {anchor}")
        else:
            cur = self.cursorForPosition(pos)
            fmt = cur.charFormat()
            if fmt.isImageFormat():
                name = fmt.toImageFormat().name()
                tip = self._element_info.get(name, f"Image element: {name}")
            elif fmt.toolTip():
                tip = fmt.toolTip()
        if tip:
            QToolTip.showText(self.viewport().mapToGlobal(pos), tip, self.viewport())
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)


class VisualTemplateBuilder(QWidget):
    template_changed = Signal(str)
    TOKENS = [("{title}", "Title"), ("{author}", "Author"), ("{year}", "Year"), ("{format}", "Format"), ("{date}", "Date")]

    def __init__(self, initial_template="{title}", parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        chip_row = QHBoxLayout()
        chip_row.setSpacing(4)
        for token, label in self.TOKENS:
            btn = QPushButton(f"+ {label}")
            btn.setToolTip(f"Insert {token}")
            btn.clicked.connect(lambda _=False, t=token: self._insert_token(t))
            chip_row.addWidget(btn)
        chip_row.addStretch()
        lay.addLayout(chip_row)
        self.edit = QLineEdit(initial_template)
        self.edit.textChanged.connect(self._on_change)
        lay.addWidget(self.edit)
        self.preview_lbl = QLabel()
        self.preview_lbl.setProperty("muted", True)
        lay.addWidget(self.preview_lbl)
        self._update_preview(initial_template)

    def _insert_token(self, token):
        cur = self.edit.text()
        sep = " - " if cur and not cur.endswith((" ", "-", "_")) else ""
        self.edit.setText(cur + sep + token)

    def _on_change(self, txt):
        self._update_preview(txt)
        self.template_changed.emit(txt)

    def _update_preview(self, tpl):
        sample = {"title": "Atomic Habits", "author": "James Clear", "published": "2018", "format": "EPUB"}
        rendered = f"Preview: {postprocess.format_book_name(sample, tpl, src_format='EPUB')}.md"
        self.preview_lbl.setText(rendered)
        self.preview_lbl.setToolTip(rendered)

    def text(self):
        return self.edit.text().strip() or "{title}"

    def setText(self, val):
        self.edit.setText(val or "{title}")


class ChapterPickerDialog(QDialog):
    def __init__(self, chapters, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select && Rename Chapters")
        self.resize(620, 440)
        apply_dark_titlebar(self)
        lay = QVBoxLayout(self)
        intro = QLabel("Uncheck copyright/index pages you want to skip, or double-click a title to rename it:")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.table = QTableWidget(len(chapters), 2)
        self.table.setHorizontalHeaderLabels(["#", "Chapter Title (double-click to edit)"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        for row, ch in enumerate(chapters):
            idx_it = QTableWidgetItem(f"{ch['index']:02d}")
            idx_it.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            idx_it.setCheckState(Qt.CheckState.Checked)
            idx_it.setData(Qt.ItemDataRole.UserRole, ch["index"])
            self.table.setItem(row, 0, idx_it)
            self.table.setItem(row, 1, make_cell(ch["title"]))
        lay.addWidget(self.table)
        bar = QHBoxLayout()
        b_all, b_none = QPushButton("Select All"), QPushButton("Select None")
        b_all.clicked.connect(lambda: self._set_all(True))
        b_none.clicked.connect(lambda: self._set_all(False))
        bar.addWidget(b_all)
        bar.addWidget(b_none)
        bar.addStretch()
        b_cancel, b_ok = QPushButton("Cancel"), QPushButton("Apply Selection")
        b_ok.setProperty("accent", True)
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self.accept)
        bar.addWidget(b_cancel)
        bar.addWidget(b_ok)
        lay.addLayout(bar)

    def _set_all(self, checked):
        st = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(st)

    def selected_chapters(self):
        return [
            {"index": self.table.item(r, 0).data(Qt.ItemDataRole.UserRole), "title": self.table.item(r, 1).text().strip()}
            for r in range(self.table.rowCount())
            if self.table.item(r, 0).checkState() == Qt.CheckState.Checked
        ]


class PerBookOptionsDialog(QDialog):
    """Expanded Per-Book Options dialog: OCR, Page Range, Header/Footer Crop, Figures, Overwrite, Filename, and Metadata Overrides."""
    def __init__(self, book_title, current_opts, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Book Options — {book_title}")
        self.resize(560, 620)
        apply_dark_titlebar(self)
        self.opts = copy.deepcopy(db.DEFAULT_OPTIONS)
        self.opts.update(current_opts or {})
        meta_ov = dict(self.opts.get("meta_override") or {})

        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)

        # ---- Metadata Overrides ----
        g_meta = QGroupBox("Metadata Overrides (optional — leave blank to use book metadata)")
        fm = QFormLayout(g_meta)
        self.ed_title = QLineEdit(meta_ov.get("title", ""))
        self.ed_author = QLineEdit(meta_ov.get("author", ""))
        self.ed_year = QLineEdit(meta_ov.get("published", ""))
        self.ed_year.setPlaceholderText("e.g. 2021")
        fm.addRow("Title:", self.ed_title)
        fm.addRow("Author:", self.ed_author)
        fm.addRow("Year / Date:", self.ed_year)
        lay.addWidget(g_meta)

        # ---- Conversion & PDF/OCR ----
        g_conv = QGroupBox("Conversion, OCR && PDF Settings")
        fc = QFormLayout(g_conv)
        self.cb_flavor = QComboBox()
        self.cb_flavor.addItems(["obsidian", "gfm", "plain"])
        self.cb_flavor.setCurrentText(self.opts["flavor"])
        fc.addRow("Markdown flavor:", self.cb_flavor)

        self.cb_ocr = QComboBox()
        self.cb_ocr.addItems(["auto", "force", "off"])
        self.cb_ocr.setCurrentText(self.opts["ocr_mode"])
        fc.addRow("OCR mode:", self.cb_ocr)

        self.ed_range = QLineEdit(self.opts.get("page_range", ""))
        self.ed_range.setPlaceholderText("All pages (or e.g. 15-305)")
        fc.addRow("PDF page range:", self.ed_range)

        self.sp_crop = QSpinBox()
        self.sp_crop.setRange(0, 20)
        self.sp_crop.setSuffix(" %")
        self.sp_crop.setValue(int(self.opts.get("pdf_header_footer_crop", 5)))
        fc.addRow("Header/footer crop:", self.sp_crop)

        self.cb_overwrite = QComboBox()
        for l, k in (("Auto-rename: Book (1).md", "suffix"), ("Skip if exists", "skip"), ("Overwrite existing", "overwrite")):
            self.cb_overwrite.addItem(l, k)
        ow_i = self.cb_overwrite.findData(self.opts.get("overwrite_policy", "suffix"))
        if ow_i >= 0:
            self.cb_overwrite.setCurrentIndex(ow_i)
        fc.addRow("Overwrite policy:", self.cb_overwrite)

        self.ed_tpl = QLineEdit(self.opts.get("filename_template", "{title}"))
        fc.addRow("Filename template:", self.ed_tpl)

        self.chk_fm = QCheckBox("Include YAML frontmatter")
        self.chk_fm.setChecked(bool(self.opts["include_frontmatter"]))
        self.chk_toc = QCheckBox("Include Table of Contents")
        self.chk_toc.setChecked(bool(self.opts["include_toc"]))
        self.chk_images = QCheckBox("Extract embedded images")
        self.chk_images.setChecked(bool(self.opts["extract_images"]))
        self.chk_cover = QCheckBox("Extract cover && add to frontmatter")
        self.chk_cover.setChecked(bool(self.opts["extract_cover"]))
        self.chk_figs = QCheckBox("Extract figures/diagrams from scanned PDFs")
        self.chk_figs.setChecked(bool(self.opts.get("extract_scanned_figures", True)))
        self.chk_split = QCheckBox("Split by chapter (+ MOC Index)")
        self.chk_split.setChecked(bool(self.opts["split_chapters"]))
        self.chk_cleanup = QCheckBox("PDF artifact cleanup")
        self.chk_cleanup.setChecked(bool(self.opts["pdf_cleanup"]))
        self.chk_callouts = QCheckBox("Obsidian callouts && footnote normalization")
        self.chk_callouts.setChecked(bool(self.opts["obsidian_callouts"]))
        self.chk_manifest = QCheckBox("Export Claude Image Manifest")
        self.chk_manifest.setChecked(bool(self.opts["claude_manifest"]))
        for c in (self.chk_fm, self.chk_toc, self.chk_images, self.chk_cover, self.chk_figs, self.chk_split, self.chk_cleanup, self.chk_callouts, self.chk_manifest):
            fc.addRow(c)
        lay.addWidget(g_conv)
        lay.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)

        bar = QHBoxLayout()
        bar.addStretch()
        b_cancel, b_ok = QPushButton("Cancel"), QPushButton("Save Overrides")
        b_ok.setProperty("accent", True)
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self.accept)
        bar.addWidget(b_cancel)
        bar.addWidget(b_ok)
        outer.addLayout(bar)

    def get_options(self):
        meta_ov = {}
        if self.ed_title.text().strip(): meta_ov["title"] = self.ed_title.text().strip()
        if self.ed_author.text().strip(): meta_ov["author"] = self.ed_author.text().strip()
        if self.ed_year.text().strip(): meta_ov["published"] = self.ed_year.text().strip()
        self.opts.update({
            "flavor": self.cb_flavor.currentText(),
            "ocr_mode": self.cb_ocr.currentText(),
            "page_range": self.ed_range.text().strip(),
            "pdf_header_footer_crop": self.sp_crop.value(),
            "overwrite_policy": self.cb_overwrite.currentData(),
            "filename_template": self.ed_tpl.text().strip() or "{title}",
            "include_frontmatter": self.chk_fm.isChecked(),
            "include_toc": self.chk_toc.isChecked(),
            "extract_images": self.chk_images.isChecked(),
            "extract_cover": self.chk_cover.isChecked(),
            "extract_scanned_figures": self.chk_figs.isChecked(),
            "split_chapters": self.chk_split.isChecked(),
            "pdf_cleanup": self.chk_cleanup.isChecked(),
            "obsidian_callouts": self.chk_callouts.isChecked(),
            "claude_manifest": self.chk_manifest.isChecked(),
            "meta_override": meta_ov,
        })
        return self.opts


class ReportDialog(QDialog):
    rerun_ocr_requested = Signal()

    def __init__(self, title, report_md, show_ocr_btn=True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Conversion Report — {title}")
        self.resize(740, 520)
        apply_dark_titlebar(self)
        lay = QVBoxLayout(self)
        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(report_md or "No conversion report available.")
        lay.addWidget(txt)
        bar = QHBoxLayout()
        if show_ocr_btn:
            b_ocr = QPushButton("Re-run with Force OCR")
            b_ocr.setProperty("accent", True)
            b_ocr.clicked.connect(self._on_rerun)
            bar.addWidget(b_ocr)
        bar.addStretch()
        b_close = QPushButton("Close")
        b_close.clicked.connect(self.accept)
        bar.addWidget(b_close)
        lay.addLayout(bar)

    def _on_rerun(self):
        self.rerun_ocr_requested.emit()
        self.accept()
