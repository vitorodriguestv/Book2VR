"""Settings dialog for Book2VR v0.20."""
import os
import subprocess
import sys
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)
from Book2VR.core import APP_NAME, VERSION, engine, paths, updater
from .styles import apply_dark_titlebar


def open_folder(path):
    if not path or not os.path.exists(path):
        return
    if paths.IS_WIN:
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class SettingsDialog(QDialog):
    run_tools_now = Signal()
    download_calibre_now = Signal()
    backup_imported = Signal()

    def __init__(self, settings, db_conn, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(720, 680)
        apply_dark_titlebar(self)
        self.settings, self.db = settings, db_conn
        self._out_presets = dict(settings.get("output_presets") or {"Desktops (Default)": settings.get("output_dir", paths.DEFAULT_OUTPUT_DIR)})

        outer = QVBoxLayout(self)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        inner = QWidget(); lay = QVBoxLayout(inner)

        # ---- Output & Vault Folder Presets ----
        g_eng = QGroupBox("Output Destinations && Local Conversion Engines")
        f_eng = QFormLayout(g_eng)
        out_row = QHBoxLayout()
        out_val = settings.get("output_dir", paths.DEFAULT_OUTPUT_DIR)
        self.ed_out = QLineEdit(out_val)
        self.ed_out.setToolTip(out_val)
        self.ed_out.textChanged.connect(lambda t: self.ed_out.setToolTip(t))
        b_out, b_open = QPushButton("Browse..."), QPushButton("Open")
        b_out.clicked.connect(self._pick_out)
        b_open.clicked.connect(lambda: open_folder(self.ed_out.text().strip()))
        out_row.addWidget(self.ed_out, 1)
        out_row.addWidget(b_out)
        out_row.addWidget(b_open)
        f_eng.addRow("Active output folder:", out_row)

        # Named output folder presets (e.g. Obsidian Books, Desktops)
        vp_box = QVBoxLayout()
        self.lst_presets = QListWidget()
        self.lst_presets.setMaximumHeight(88)
        self._reload_out_preset_list()
        vp_box.addWidget(self.lst_presets)
        vp_btns = QHBoxLayout()
        b_add_vp = QPushButton("+ Save Current as Preset...")
        b_rem_vp = QPushButton("Remove Selected")
        b_add_vp.clicked.connect(self._add_out_preset)
        b_rem_vp.clicked.connect(self._rem_out_preset)
        vp_btns.addWidget(b_add_vp)
        vp_btns.addWidget(b_rem_vp)
        vp_btns.addStretch()
        vp_box.addLayout(vp_btns)
        f_eng.addRow("Output folder presets:", vp_box)

        self.cb_mobi = QComboBox()
        self.cb_mobi.addItem("Built-in mobi unpacker + Pandoc (no install needed)", "mobi")
        self.cb_mobi.addItem("Calibre ebook-convert + Pandoc (if installed)", "calibre")
        idx = self.cb_mobi.findData(settings.get("mobi_engine", "mobi"))
        if idx >= 0:
            self.cb_mobi.setCurrentIndex(idx)
        f_eng.addRow("MOBI / AZW3 engine:", self.cb_mobi)

        cal_row = QHBoxLayout()
        cal_val = settings.get("calibre_path", "")
        self.ed_calibre = QLineEdit(cal_val)
        self.ed_calibre.setPlaceholderText("Optional path to ebook-convert.exe (auto-detected if portable)")
        self.ed_calibre.setToolTip(cal_val or "Auto-detects bin/calibre/ or system Calibre")
        self.ed_calibre.textChanged.connect(lambda t: self.ed_calibre.setToolTip(t))
        b_cal_dl = QPushButton("Download Portable Calibre")
        b_cal_dl.clicked.connect(self.download_calibre_now.emit)
        cal_row.addWidget(self.ed_calibre, 1)
        cal_row.addWidget(b_cal_dl)
        f_eng.addRow("Calibre path:", cal_row)

        self.sp_parallel = QSpinBox()
        self.sp_parallel.setRange(1, 8)
        self.sp_parallel.setValue(int(settings.get("parallel", 2)))
        f_eng.addRow("Parallel conversions:", self.sp_parallel)

        self.chk_retry = QCheckBox("Auto-retry failed conversions once")
        self.chk_retry.setChecked(bool(settings.get("auto_retry_failed", True)))
        f_eng.addRow(self.chk_retry)

        self.chk_notify = QCheckBox("Show Windows notification when batch finishes")
        self.chk_notify.setChecked(bool(settings.get("notify", True)))
        f_eng.addRow(self.chk_notify)
        lay.addWidget(g_eng)

        # ---- Portable Tools & Cache ----
        g_tools = QGroupBox("Self-Sufficient Portable Tools (bin/ && .venv) && Preview Cache")
        f_tools = QFormLayout(g_tools)
        self.cb_upd_mode = QComboBox()
        self.cb_upd_mode.addItem("Check every N days (recommended)", "interval")
        self.cb_upd_mode.addItem("Check on every startup", "every_launch")
        self.cb_upd_mode.addItem("Never on startup (manual only)", "manual")
        u_idx = self.cb_upd_mode.findData(settings.get("update_check_mode", "interval"))
        if u_idx >= 0:
            self.cb_upd_mode.setCurrentIndex(u_idx)
        f_tools.addRow("Startup tool check:", self.cb_upd_mode)

        self.sp_days = QSpinBox()
        self.sp_days.setRange(1, 365)
        self.sp_days.setValue(int(settings.get("update_check_days", 30)))
        self.sp_days.setSuffix(" days")
        f_tools.addRow("Check interval:", self.sp_days)

        p_ver = engine.tool_version(updater.pandoc_path())
        s_ver = "portable ready" if updater.sumatra_path() else "missing (click Download)"
        o_ver = updater.ocr_status_text()
        c_found = engine.calibre_path(settings)
        c_ver = "portable ready" if updater.portable_calibre_exe() else ("installed" if c_found else "not installed (optional)")
        det_txt = f"Pandoc: {p_ver}  |  SumatraPDF: {s_ver}  |  OCR: {o_ver}  |  Calibre: {c_ver}"
        lbl_t = QLabel(det_txt)
        lbl_t.setProperty("muted", True)
        lbl_t.setWordWrap(True)
        lbl_t.setToolTip(det_txt)
        f_tools.addRow("Detected:", lbl_t)

        t_btns = QHBoxLayout()
        b_dl = QPushButton("Download / Update Tools Now")
        b_dl.setProperty("accent", True)
        b_dl.clicked.connect(self.run_tools_now.emit)
        b_app = QPushButton("Open App Folder")
        b_app.clicked.connect(lambda: open_folder(paths.APP))
        t_btns.addWidget(b_dl)
        t_btns.addWidget(b_app)
        t_btns.addStretch()
        f_tools.addRow(t_btns)

        cache_row = QHBoxLayout()
        self.lbl_cache = QLabel()
        self.lbl_cache.setProperty("muted", True)
        self._refresh_cache_label()
        b_clr_cache = QPushButton("Clear Preview Cache")
        b_clr_cache.clicked.connect(self._clear_cache)
        cache_row.addWidget(self.lbl_cache, 1)
        cache_row.addWidget(b_clr_cache)
        f_tools.addRow("Preview cache:", cache_row)
        lay.addWidget(g_tools)

        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine)
        lay.addWidget(line)

        b_row = QHBoxLayout()
        b_exp, b_imp = QPushButton("Export Backup (JSON)..."), QPushButton("Import Backup (JSON)...")
        b_exp.clicked.connect(self._export_backup)
        b_imp.clicked.connect(self._import_backup)
        b_row.addWidget(b_exp)
        b_row.addWidget(b_imp)
        b_row.addStretch()
        lbl_ver = QLabel(f"App Version: v{VERSION} (Portable)")
        lbl_ver.setProperty("muted", True)
        b_row.addWidget(lbl_ver)
        lay.addLayout(b_row)
        lay.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)

        foot = QHBoxLayout()
        foot.addStretch()
        b_cancel, b_save = QPushButton("Cancel"), QPushButton("Save Settings")
        b_save.setProperty("accent", True)
        b_cancel.clicked.connect(self.reject)
        b_save.clicked.connect(self._save)
        foot.addWidget(b_cancel)
        foot.addWidget(b_save)
        outer.addLayout(foot)

    def _reload_out_preset_list(self):
        self.lst_presets.clear()
        for name, path in self._out_presets.items():
            self.lst_presets.addItem(f"{name}  ->  {path}")

    def _add_out_preset(self):
        path = self.ed_out.text().strip()
        if not path:
            return
        name, ok = QInputDialog.getText(self, "Save Output Preset", "Destination label (e.g. Obsidian Books):")
        if ok and name.strip():
            self._out_presets[name.strip()] = path
            self._reload_out_preset_list()

    def _rem_out_preset(self):
        row = self.lst_presets.currentRow()
        if row >= 0 and len(self._out_presets) > 1:
            key = list(self._out_presets.keys())[row]
            del self._out_presets[key]
            self._reload_out_preset_list()

    def _refresh_cache_label(self):
        cnt, mb = updater.preview_cache_stats()
        self.lbl_cache.setText(f"{cnt} item(s)  ·  {mb:.1f} MB in cache/previews/")

    def _clear_cache(self):
        updater.sweep_preview_cache()
        self._refresh_cache_label()

    def _pick_out(self):
        d = QFileDialog.getExistingDirectory(self, "Choose Output Folder", self.ed_out.text().strip() or paths.APP)
        if d:
            self.ed_out.setText(os.path.normpath(d))

    def _export_backup(self):
        dest, _ = QFileDialog.getSaveFileName(self, "Export Book2VR Backup", "book2vr_backup.json", "JSON (*.json)")
        if dest:
            self.db.export_backup_json(dest)
            QMessageBox.information(self, APP_NAME, f"Backup exported to:\n{dest}")

    def _import_backup(self):
        src, _ = QFileDialog.getOpenFileName(self, "Import Book2VR Backup", "", "JSON (*.json)")
        if src:
            try:
                self.db.import_backup_json(src)
            except Exception as e:
                QMessageBox.warning(self, APP_NAME, f"The backup could not be imported: {e}")
                return
            fresh = self.db.load_settings()          # the window uses this same dict: change it in place
            self.settings.clear()
            self.settings.update(fresh)
            self.backup_imported.emit()
            QMessageBox.information(self, APP_NAME, "Backup imported.")
            self.reject()                            # the fields here still show the old values

    def _save(self):
        self.settings.update({
            "output_dir": self.ed_out.text().strip() or paths.DEFAULT_OUTPUT_DIR,
            "output_presets": self._out_presets,
            "mobi_engine": self.cb_mobi.currentData(),
            "calibre_path": self.ed_calibre.text().strip(),
            "parallel": self.sp_parallel.value(),
            "auto_retry_failed": self.chk_retry.isChecked(),
            "notify": self.chk_notify.isChecked(),
            "update_check_mode": self.cb_upd_mode.currentData(),
            "update_check_days": self.sp_days.value(),
        })
        self.accept()
