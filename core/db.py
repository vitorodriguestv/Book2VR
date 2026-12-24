"""Single WAL-mode SQLite database for Book2VR (settings, presets, queue, history, UI state)."""
import copy
import datetime
import json
import os
import sqlite3
import time

from . import errlog, paths

SUPPORTED_EXTS = (".pdf", ".epub", ".mobi", ".azw", ".azw3")

DEFAULT_OPTIONS = {
    "flavor": "obsidian",
    "image_links": "wikilink",
    "extract_images": True,
    "extract_cover": True,
    "extract_scanned_figures": True,
    "attachments_folder": "attachments",
    "image_format": "original",     # original | webp | jpg
    "image_quality": 85,
    "image_max_width": 0,           # 0 = original
    "include_frontmatter": True,
    "custom_yaml": "",              # extra YAML lines e.g. status: unread
    "custom_tags": "",              # comma-separated extra tags
    "include_toc": True,
    "split_chapters": False,
    "ocr_mode": "auto",             # auto | force | off
    "ocr_langs": "eng+por",
    "ocr_preprocess": True,         # autocontrast / deskew before OCR
    "pdf_header_footer_crop": 5,    # % top & bottom margin to ignore on PDFs
    "page_range": "",               # optional e.g. "15-305"
    "pdf_page_breaks": False,
    "pdf_cleanup": True,
    "corrections_file": "",         # "wrong => right" lines, applied to every converted text
    "obsidian_callouts": True,
    "auto_link_refs": False,
    "preserve_math": True,
    "preserve_footnotes": True,
    "save_report": True,
    "claude_manifest": False,
    "overwrite_policy": "suffix",
    "group_folder": "auto",
    "filename_template": "{title}",
    "wrap_lines": "none",
    "extra_pandoc_args": "",
    "meta_override": {},            # optional {title, author, published}
}

DEFAULT_SETTINGS = {
    "output_dir": paths.DEFAULT_OUTPUT_DIR,
    "output_presets": {
        "Desktops (Default)": paths.DEFAULT_OUTPUT_DIR,
    },
    "mobi_engine": "mobi",
    "calibre_path": "",
    "update_check_mode": "interval",
    "update_check_days": 30,
    "tools_last_checked": 0,
    "pandoc_tag": "",
    "auto_resume": True,
    "auto_retry_failed": True,
    "queue_paused": False,
    "parallel": 2,
    "notify": True,
    "preset": "Obsidian Book (single file + attachments)",
    "options": copy.deepcopy(DEFAULT_OPTIONS),
}


def _preset(**kw):
    o = copy.deepcopy(DEFAULT_OPTIONS)
    o.update(kw)
    return o


BUILTIN_PRESETS = {
    "Obsidian Book (single file + attachments)": _preset(
        flavor="obsidian", image_links="wikilink", extract_images=True, extract_cover=True,
        include_frontmatter=True, include_toc=True, split_chapters=False,
        ocr_mode="auto", save_report=True, claude_manifest=False,
    ),
    "Obsidian Chapters (split by chapter + MOC)": _preset(
        flavor="obsidian", image_links="wikilink", extract_images=True, extract_cover=True,
        include_frontmatter=True, include_toc=True, split_chapters=True,
        ocr_mode="auto", save_report=True, claude_manifest=False,
    ),
    "Obsidian + Claude Image Manifest": _preset(
        flavor="obsidian", image_links="wikilink", extract_images=True, extract_cover=True,
        include_frontmatter=True, include_toc=True, split_chapters=False,
        ocr_mode="auto", save_report=True, claude_manifest=True,
    ),
    "Scanned PDF (OCR + Obsidian)": _preset(
        flavor="obsidian", image_links="wikilink", extract_images=True, extract_cover=True,
        extract_scanned_figures=True, include_frontmatter=True, include_toc=True,
        split_chapters=False, ocr_mode="force", ocr_langs="eng+por",
        pdf_page_breaks=False, save_report=True,
    ),
    "Clean GitHub Markdown (GFM)": _preset(
        flavor="gfm", image_links="markdown", extract_images=True, extract_cover=False,
        include_frontmatter=False, include_toc=True, split_chapters=False,
        ocr_mode="auto", save_report=True, claude_manifest=False,
    ),
    "Text Only (no images)": _preset(
        flavor="obsidian", extract_images=False, extract_cover=False, extract_scanned_figures=False,
        include_frontmatter=True, include_toc=True, split_chapters=False,
        ocr_mode="auto", save_report=True,
    ),
}


class AppDatabase:
    def __init__(self, db_path=paths.DB_PATH):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.conn = sqlite3.connect(db_path, timeout=60.0, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout=60000")
        # OneDrive guard (from TL2VR): WAL files synced mid-write can be damaged or
        # duplicated as conflict copies, so cloud-synced paths use DELETE.
        p = os.path.abspath(db_path).lower()
        cloud = any(k in p for k in ("onedrive", "dropbox", "icloud", "google drive"))
        try:
            self.conn.execute("PRAGMA journal_mode=DELETE" if cloud else "PRAGMA journal_mode=WAL")
            # FULL in cloud folders: each commit reaches the disk before OneDrive reads it.
            self.conn.execute("PRAGMA synchronous=FULL" if cloud else "PRAGMA synchronous=NORMAL")
        except sqlite3.Error as e:
            errlog.log("core/db.py:AppDatabase.__init__", e)
        self._init_schema()

    def _exec(self, sql, params=()):
        for attempt in range(5):
            try:
                cur = self.conn.execute(sql, params)
                self.conn.commit()
                return cur
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() or "busy" in str(e).lower():
                    time.sleep(0.05 * (attempt + 1))
                else:
                    raise
            finally:
                if self.conn.in_transaction:      # failed half way: nothing stays open for the next write
                    self.conn.rollback()
        raise sqlite3.OperationalError("SQLite database busy after retries")

    def _transaction(self, fn):
        """Run several writes as one: all of them, or none."""
        for attempt in range(5):
            try:
                with self.conn:
                    return fn()
            except sqlite3.OperationalError as e:
                if "locked" not in str(e).lower() and "busy" not in str(e).lower():
                    raise
                time.sleep(0.05 * (attempt + 1))
        raise sqlite3.OperationalError("SQLite database busy after retries")

    def _read(self, sql, params=()):
        """SELECT with the same retry on "database is locked" that writes have."""
        for attempt in range(5):
            try:
                return self.conn.execute(sql, params)
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() or "busy" in str(e).lower():
                    time.sleep(0.05 * (attempt + 1))
                else:
                    raise
        raise sqlite3.OperationalError("SQLite database busy after retries")

    def _init_schema(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS kv_store (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS presets (name TEXT PRIMARY KEY, options_json TEXT NOT NULL, is_builtin INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS queue_items (
                id TEXT PRIMARY KEY, sort_order INTEGER NOT NULL, path TEXT NOT NULL,
                title TEXT NOT NULL, fmt TEXT NOT NULL, status TEXT NOT NULL,
                progress INTEGER DEFAULT 0, msg TEXT DEFAULT '', opts_json TEXT NOT NULL,
                output_dir TEXT NOT NULL, main_file TEXT DEFAULT '', attach_dir TEXT DEFAULT '',
                report_md TEXT DEFAULT '', manifest_path TEXT DEFAULT '',
                warnings_json TEXT DEFAULT '[]', selected_chapters_json TEXT DEFAULT 'null'
            );
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, converted_at TEXT NOT NULL,
                src_path TEXT NOT NULL, src_norm TEXT NOT NULL, title TEXT NOT NULL,
                fmt TEXT NOT NULL, status TEXT NOT NULL, main_file TEXT DEFAULT '',
                output_dir TEXT DEFAULT '', attach_dir TEXT DEFAULT '',
                manifest_path TEXT DEFAULT '', report_md TEXT DEFAULT '', opts_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_history_src_norm ON history(src_norm);
        """)
        self.conn.commit()
        if "result_dir" not in {r[1] for r in self._read("PRAGMA table_info(queue_items)")}:
            self._exec("ALTER TABLE queue_items ADD COLUMN result_dir TEXT DEFAULT ''")
        if not self.get_kv("builtins_seeded"):
            for name, opts in BUILTIN_PRESETS.items():
                self._exec("INSERT OR IGNORE INTO presets(name, options_json, is_builtin) VALUES (?, ?, 1)",
                           (name, json.dumps(opts, ensure_ascii=False)))
            self.set_kv("builtins_seeded", "1")

    def get_kv(self, key, default=None):
        row = self._read("SELECT value FROM kv_store WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_kv(self, key, value):
        self._exec("INSERT OR REPLACE INTO kv_store(key, value) VALUES (?, ?)", (key, str(value)))

    def load_settings(self):
        s = copy.deepcopy(DEFAULT_SETTINGS)
        raw = self.get_kv("settings_json")
        if raw:
            try:
                s.update(json.loads(raw))
            except Exception as _e:
                errlog.log("core/db.py:AppDatabase.load_settings", _e)
        opts = copy.deepcopy(DEFAULT_OPTIONS)
        opts.update(s.get("options") or {})
        s["options"] = opts
        if not isinstance(s.get("output_presets"), dict) or not s["output_presets"]:
            s["output_presets"] = {"Desktops (Default)": s.get("output_dir") or paths.DEFAULT_OUTPUT_DIR}
        return s

    def save_settings(self, settings):
        self.set_kv("settings_json", json.dumps(settings, ensure_ascii=False))

    def load_ui_state(self):
        raw = self.get_kv("ui_state_json")
        if raw:
            try:
                return json.loads(raw)
            except Exception as _e:
                errlog.log("core/db.py:AppDatabase.load_ui_state", _e)
        return {}

    def save_ui_state(self, state):
        self.set_kv("ui_state_json", json.dumps(state, ensure_ascii=False))

    def load_presets(self):
        rows = self._read("SELECT name, options_json FROM presets ORDER BY is_builtin DESC, name ASC").fetchall()
        out = {}
        for r in rows:
            o = copy.deepcopy(DEFAULT_OPTIONS)
            try:
                o.update(json.loads(r["options_json"]))
            except Exception as _e:
                errlog.log("core/db.py:AppDatabase.load_presets", _e)
            out[r["name"]] = o
        return out

    def save_preset(self, name, opts):
        self._exec(
            "INSERT OR REPLACE INTO presets(name, options_json, is_builtin) VALUES (?, ?, COALESCE((SELECT is_builtin FROM presets WHERE name=?), 0))",
            (name, json.dumps(opts, ensure_ascii=False), name),
        )

    def delete_preset(self, name):
        self._exec("DELETE FROM presets WHERE name=?", (name,))

    def load_queue(self):
        rows = self._read("SELECT * FROM queue_items ORDER BY sort_order ASC").fetchall()
        items = []
        for r in rows:
            status = "queued" if r["status"] == "converting" else r["status"]
            o = copy.deepcopy(DEFAULT_OPTIONS)
            try:
                o.update(json.loads(r["opts_json"]))
            except Exception as _e:
                errlog.log("core/db.py:AppDatabase.load_queue", _e)
            items.append({
                "id": r["id"], "path": r["path"], "title": r["title"], "format": r["fmt"],
                "status": status, "progress": r["progress"],
                "msg": "Queued" if status == "queued" and r["status"] == "converting" else r["msg"],
                "opts": o, "output_dir": r["output_dir"], "result_dir": r["result_dir"] or "",
                "main_file": r["main_file"], "attach_dir": r["attach_dir"],
                "report_md": r["report_md"], "manifest_path": r["manifest_path"],
                "warnings": json.loads(r["warnings_json"] or "[]"),
                "selected_chapters": json.loads(r["selected_chapters_json"] or "null"),
                "retries": 0,
            })
        return items

    def save_queue(self, items):
        self._transaction(lambda: self._write_queue(items))

    def _write_queue(self, items):
        self.conn.execute("DELETE FROM queue_items")
        for idx, it in enumerate(items):
            self.conn.execute(
                """INSERT INTO queue_items(
                    id, sort_order, path, title, fmt, status, progress, msg,
                    opts_json, output_dir, main_file, attach_dir, report_md,
                    manifest_path, warnings_json, selected_chapters_json, result_dir
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    it["id"], idx, it["path"], it["title"], it["format"], it["status"],
                    int(it.get("progress", 0)), it.get("msg", ""),
                    json.dumps(it.get("opts") or DEFAULT_OPTIONS, ensure_ascii=False),
                    it.get("output_dir", ""), it.get("main_file", ""), it.get("attach_dir", ""),
                    it.get("report_md", ""), it.get("manifest_path", ""),
                    json.dumps(it.get("warnings") or [], ensure_ascii=False),
                    json.dumps(it.get("selected_chapters"), ensure_ascii=False),
                    it.get("result_dir", ""),
                ),
            )

    def add_history(self, it):
        now_str = datetime.datetime.now().strftime("%d-%m-%y %H:%M")
        norm = os.path.normcase(os.path.abspath(it["path"]))
        self._exec(
            """INSERT INTO history(
                converted_at, src_path, src_norm, title, fmt, status,
                main_file, output_dir, attach_dir, manifest_path, report_md, opts_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                now_str, it["path"], norm, it["title"], it["format"], it["status"],
                it.get("main_file", ""), it.get("result_dir") or it.get("output_dir", ""), it.get("attach_dir", ""),
                it.get("manifest_path", ""), it.get("report_md", ""),
                json.dumps(it.get("opts") or DEFAULT_OPTIONS, ensure_ascii=False),
            ),
        )

    def load_history(self, limit=500):
        rows = self._read("SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "id": r["id"], "when": r["converted_at"], "path": r["src_path"], "title": r["title"],
                "format": r["fmt"], "status": r["status"], "main_file": r["main_file"],
                "output_dir": r["output_dir"], "attach_dir": r["attach_dir"],
                "manifest_path": r["manifest_path"], "report_md": r["report_md"],
                "opts": json.loads(r["opts_json"] or "{}"),
            }
            for r in rows
        ]

    def find_previous_conversion(self, src_path):
        norm = os.path.normcase(os.path.abspath(src_path))
        row = self._read(
            "SELECT converted_at, main_file, output_dir FROM history WHERE src_norm=? AND status='done' ORDER BY id DESC LIMIT 1",
            (norm,),
        ).fetchone()
        if row:
            return {"when": row["converted_at"], "main_file": row["main_file"], "output_dir": row["output_dir"]}
        return None

    def clear_history(self):
        self._exec("DELETE FROM history")

    def export_backup_json(self, dest_path):
        payload = {
            "app": "Book2VR",
            "exported_at": datetime.datetime.now().strftime("%d-%m-%y %H:%M"),
            "settings": self.load_settings(),
            "presets": self.load_presets(),
        }
        with open(dest_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    def import_backup_json(self, src_path):
        with open(src_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict) or not (isinstance(payload.get("settings"), dict) or isinstance(payload.get("presets"), dict)):
            raise ValueError("this file is not a Book2VR backup")
        if "settings" in payload and isinstance(payload["settings"], dict):
            cur = self.load_settings()
            cur.update(payload["settings"])
            self.save_settings(cur)
        if "presets" in payload and isinstance(payload["presets"], dict):
            for name, opts in payload["presets"].items():
                if isinstance(opts, dict):
                    self.save_preset(name, opts)

    def close(self):
        try:
            self.conn.close()
        except Exception as _e:
            errlog.log("core/db.py:AppDatabase.close", _e)
