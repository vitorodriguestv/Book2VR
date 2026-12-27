"""Self-sufficient portable tool manager: Pandoc, SumatraPDF, RapidOCR + PP-OCRv5 Latin model (monkt/paddleocr-onnx), optional Calibre, and cache cleanup."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile

from . import paths
from . import errlog

NO_WINDOW = subprocess.CREATE_NO_WINDOW if paths.IS_WIN else 0
UA = {"User-Agent": "Book2VR-ToolManager/0.22"}

RAPIDOCR_PACKAGE = "rapidocr-onnxruntime==1.4.4"      # the same as Setup.bat
PANDOC_API = "https://api.github.com/repos/jgm/pandoc/releases/latest"
CALIBRE_API = "https://api.github.com/repos/kovidgoyal/calibre/releases/latest"
SUMATRA_DL_PAGE = "https://www.sumatrapdfreader.org/download-free-pdf-viewer"
SUMATRA_FALLBACK_URLS = [
    "https://www.sumatrapdfreader.org/dl/rel/3.6.1/SumatraPDF-3.6.1-64.zip",
    "https://www.sumatrapdfreader.org/dl/rel/3.6/SumatraPDF-3.6-64.zip",
    "https://www.sumatrapdfreader.org/dl/rel/3.5.2/SumatraPDF-3.5.2-64.zip",
]

# Verified PP-OCRv5 Latin ONNX trio (matching det + rec + dict from monkt/paddleocr-onnx)
LATIN_DET_URLS = [
    "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/detection/v5/det.onnx",
    "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/detection/v3/det.onnx",
]
LATIN_REC_URLS = [
    "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/languages/latin/rec.onnx",
]
LATIN_DICT_URLS = [
    "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/languages/latin/dict.txt",
]


CANCEL = threading.Event()          # set when the window closes: downloads and installers stop
_MODELS_LOCK = threading.Lock()


def _temp_file(suffix):
    """A new local file name for a download. Never a name that came from the internet."""
    fd, path = tempfile.mkstemp(prefix="book2vr_", suffix=suffix)
    os.close(fd)
    return path


def _stop_if_closing():
    if CANCEL.is_set():
        raise InterruptedError("stopped")


def _run_tool(args, timeout):
    """Run an installer; closing the window ends it. Returns its exit code."""
    _stop_if_closing()
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    end = time.time() + timeout
    while p.poll() is None:
        if CANCEL.is_set() or time.time() > end:
            p.kill()
            p.wait()
            raise InterruptedError("stopped" if CANCEL.is_set() else "took too long")
        time.sleep(0.2)
    return p.returncode


def _get_json(url, timeout=30):
    req = urllib.request.Request(url, headers={**UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, dest, progress=None, label=""):
    if urllib.parse.urlparse(url).scheme != "https":
        raise ValueError("only https downloads are allowed")
    _stop_if_closing()
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = f"{dest}.{os.getpid()}-{threading.get_ident()}.part"      # two downloads never share a file
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            if urllib.parse.urlparse(r.geturl()).scheme != "https":
                raise ValueError("the download was sent to an address without https")
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if CANCEL.is_set():
                    raise InterruptedError("stopped")
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(label, done, total)
        if total and done < total:
            raise OSError("the download stopped before the end")
        for wait in (0.1, 0.3, 0.6, None):              # Windows refuses while another download puts the same file there
            try:
                os.replace(tmp, dest)
                break
            except PermissionError:
                if wait is None:
                    raise
                time.sleep(wait)
    finally:
        if os.path.isfile(tmp):
            os.remove(tmp)
    return dest


def pandoc_path():
    local = os.path.join(paths.BIN, paths.exe("pandoc"))
    if os.path.isfile(local):
        return local
    return shutil.which("pandoc")


def rapidocr_available():
    return importlib.util.find_spec("rapidocr_onnxruntime") is not None


def latin_ocr_paths():
    """Return (det_onnx, rec_onnx, dict_txt) for the matched PP-OCRv5 Latin trio in bin/ocr/."""
    det = os.path.join(paths.OCR_MODELS_DIR, "v5_det.onnx")
    rec = os.path.join(paths.OCR_MODELS_DIR, "v5_latin_rec.onnx")
    dct = os.path.join(paths.OCR_MODELS_DIR, "v5_latin_dict.txt")
    if (
        os.path.isfile(det) and os.path.getsize(det) > 500_000
        and os.path.isfile(rec) and os.path.getsize(rec) > 500_000
        and os.path.isfile(dct) and os.path.getsize(dct) > 100
    ):
        return det, rec, dct
    return None, None, None


def tesseract_path():
    local = os.path.join(paths.TESSERACT_DIR, paths.exe("tesseract"))
    if os.path.isfile(local):
        return local
    for cand in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ):
        if os.path.isfile(cand):
            return cand
    return shutil.which("tesseract")


def ocr_status_text():
    if rapidocr_available():
        det, rec, dct = latin_ocr_paths()
        return "RapidOCR Latin PP-OCRv5 (ready)" if (det and rec and dct) else "RapidOCR (click Download for Latin pack)"
    if tesseract_path():
        return "Tesseract OCR (ready)"
    return "missing (click Download)"


def sumatra_path():
    local = os.path.join(paths.SUMATRA_DIR, "SumatraPDF.exe")
    if os.path.isfile(local):
        return local
    if os.path.isdir(paths.SUMATRA_DIR):
        for fn in os.listdir(paths.SUMATRA_DIR):
            if fn.lower().startswith("sumatrapdf") and fn.lower().endswith(".exe"):
                return os.path.join(paths.SUMATRA_DIR, fn)
    for cand in (
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "SumatraPDF", "SumatraPDF.exe"),
        r"C:\Program Files\SumatraPDF\SumatraPDF.exe",
        r"C:\Program Files (x86)\SumatraPDF\SumatraPDF.exe",
    ):
        if cand and os.path.isfile(cand):
            return cand
    return shutil.which("SumatraPDF")


def portable_calibre_exe():
    for rel in (
        os.path.join("Calibre", paths.exe("ebook-convert")),
        os.path.join("Calibre Portable", "Calibre", paths.exe("ebook-convert")),
        paths.exe("ebook-convert"),
    ):
        cand = os.path.join(paths.CALIBRE_DIR, rel)
        if os.path.isfile(cand):
            return cand
    return None


def should_check_on_startup(settings):
    mode = settings.get("update_check_mode", "interval")
    if mode == "manual":
        return False
    if mode == "every_launch":
        return True
    days = max(1, int(settings.get("update_check_days", 30) or 30))
    last = float(settings.get("tools_last_checked", 0) or 0)
    return (time.time() - last) >= (days * 86400)


def ensure_rapidocr(log, force=False):
    if rapidocr_available() and not force:
        return False
    py_exe = sys.executable
    if py_exe.lower().endswith("pythonw.exe"):
        cand = py_exe[:-11] + "python.exe"
        if os.path.isfile(cand):
            py_exe = cand
    log("Installing portable RapidOCR engine into local .venv...")
    try:
        # it says "Python below 3.13" but works on 3.14; what it needs comes from requirements.txt
        code = _run_tool([py_exe, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                          "--no-deps", "--ignore-requires-python", RAPIDOCR_PACKAGE], 240)
        importlib.invalidate_caches()
        if code == 0 and rapidocr_available():
            log("Portable RapidOCR engine ready.")
            return True
        log(f"RapidOCR could not be installed (pip ended with code {code}). Run Setup.bat.")
    except Exception as e:
        _stop_if_closing()
        log(f"RapidOCR install note: {e}")
    return rapidocr_available()


def ensure_latin_ocr_models(log, progress=None, force=False):
    with _MODELS_LOCK:                  # the tool check and a preview may both ask at the first start
        return _ensure_latin_ocr_models(log, progress, force)


def _ensure_latin_ocr_models(log, progress=None, force=False):
    """Download matched PP-OCRv5 Latin detection + recognition ONNX models & dictionary into bin/ocr/."""
    os.makedirs(paths.OCR_MODELS_DIR, exist_ok=True)
    # Remove any legacy mismatched v0.20/v0.21 files so rec.onnx and dict.txt always match
    for legacy in ("latin_rec.onnx", "latin_dict.txt"):
        lp = os.path.join(paths.OCR_MODELS_DIR, legacy)
        if os.path.isfile(lp):
            try:
                os.remove(lp)
            except OSError as _e:
                errlog.log("core/updater.py:ensure_latin_ocr_models", _e)

    det_dest = os.path.join(paths.OCR_MODELS_DIR, "v5_det.onnx")
    rec_dest = os.path.join(paths.OCR_MODELS_DIR, "v5_latin_rec.onnx")
    dict_dest = os.path.join(paths.OCR_MODELS_DIR, "v5_latin_dict.txt")

    if latin_ocr_paths()[0] is not None and not force:
        return False

    def _fetch(urls, dest, min_bytes, label):
        if os.path.isfile(dest) and os.path.getsize(dest) >= min_bytes and not force:
            return True
        for idx, url in enumerate(urls):
            try:
                log(f"Downloading {label}...")
                download(url, dest, progress, label)
                if os.path.isfile(dest) and os.path.getsize(dest) >= min_bytes:
                    if idx > 0 and "/detection/v3/" in url:
                        log("Warning: the PP-OCRv5 detection model could not be downloaded, so the older v3 "
                            "detection model is in use (saved as v5_det.onnx). OCR still works; run the OCR "
                            "model update later to get v5.")
                    return True
            except Exception as e:
                _stop_if_closing()
                log(f"{label} download note: {e}")
        return os.path.isfile(dest) and os.path.getsize(dest) >= min_bytes

    ok_det = _fetch(LATIN_DET_URLS, det_dest, 500_000, "PP-OCRv5 Detection Model")
    ok_rec = _fetch(LATIN_REC_URLS, rec_dest, 500_000, "PP-OCRv5 Latin Recognition Model")
    ok_dct = _fetch(LATIN_DICT_URLS, dict_dest, 100, "PP-OCRv5 Latin Dictionary")

    if ok_det and ok_rec and ok_dct:
        log("PP-OCRv5 Latin OCR models ready in bin/ocr/ (supports Portuguese ç, ã, õ, á, é, spaces).")
        return True
    log("Warning: One or more Latin OCR model files could not be downloaded.")
    return False


def ensure_pandoc(settings, log, progress=None, force=False):
    exe = os.path.join(paths.BIN, paths.exe("pandoc"))
    if not paths.IS_WIN:
        if not pandoc_path():
            log("Pandoc not found on PATH.")
        return False
    missing = not os.path.isfile(exe)
    if not (missing or force) and settings.get("update_check_mode") == "manual":
        return False
    log("Checking latest Pandoc release...")
    rel = _get_json(PANDOC_API)
    tag = rel.get("tag_name", "")
    if not missing and not force and (not tag or tag == settings.get("pandoc_tag")):
        return False
    asset = next((a for a in rel.get("assets", []) if a.get("name", "").lower().endswith("windows-x86_64.zip")), None)
    if not asset:
        log("Could not find Windows x64 Pandoc zip.")
        return False
    zpath = _temp_file(".zip")
    log(f"Downloading Pandoc {tag}...")
    try:
        download(asset["browser_download_url"], zpath, progress, f"Pandoc {tag}")
        with zipfile.ZipFile(zpath, "r") as z:
            member = next((m for m in z.namelist() if m.lower().endswith("/pandoc.exe") or m.lower() == "pandoc.exe"), None)
            if not member:
                raise RuntimeError("pandoc.exe not found in archive")
            os.makedirs(paths.BIN, exist_ok=True)
            with z.open(member) as src, open(exe + ".new", "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.replace(exe + ".new", exe)
    finally:
        try:
            os.remove(zpath)
        except OSError as _e:
            errlog.log("core/updater.py:ensure_pandoc", _e)
    settings["pandoc_tag"] = tag
    log(f"Pandoc {tag} ready in bin/.")
    return True


def _write_sumatra_settings():
    os.makedirs(paths.SUMATRA_DIR, exist_ok=True)
    cfg = os.path.join(paths.SUMATRA_DIR, "SumatraPDF-settings.txt")
    if not os.path.isfile(cfg):
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(
                "UseTabs = false\n"
                "RememberOpenedFiles = false\n"
                "RememberStatePerDocument = false\n"
                "ShowToolbar = true\n"
                "ShowToc = false\n"
                "CheckForUpdates = false\n"
                "Theme = Light\n"
                "FixedPageUI [\n"
                "    TextColor = #000000\n"
                "    BackgroundColor = #ffffff\n"
                "]\n"
                "EbookUI [\n"
                "    FontName = Georgia\n"
                "    FontSize = 12.5\n"
                "    TextColor = #1a1a1a\n"
                "    BackgroundColor = #ffffff\n"
                "    UseFixedPageUI = false\n"
                "]\n"
            )


def ensure_sumatra(log, progress=None, force=False):
    if not paths.IS_WIN:
        return False
    dest_exe = os.path.join(paths.SUMATRA_DIR, "SumatraPDF.exe")
    if os.path.isfile(dest_exe) and not force:
        _write_sumatra_settings()
        return False
    os.makedirs(paths.SUMATRA_DIR, exist_ok=True)
    urls = []
    try:
        req = urllib.request.Request(SUMATRA_DL_PAGE, headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            html = r.read().decode("utf-8", "replace")
        m = re.search(r'(/dl/rel/[^"\']+SumatraPDF-[^"\']+-64\.zip)', html, re.I)
        if m:
            urls.append("https://www.sumatrapdfreader.org" + m.group(1))
    except Exception as _e:
        errlog.log("core/updater.py:ensure_sumatra", _e)
    urls.extend(SUMATRA_FALLBACK_URLS)

    seen = set()
    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        zpath = _temp_file(".zip")
        try:
            log(f"Downloading portable SumatraPDF ({os.path.basename(url)})...")
            download(url, zpath, progress, "SumatraPDF")
            with zipfile.ZipFile(zpath, "r") as z:
                exe_member = next((m for m in z.namelist() if m.lower().endswith(".exe")), None)
                if not exe_member:
                    raise RuntimeError("SumatraPDF executable not found in zip")
                with z.open(exe_member) as src, open(dest_exe + ".new", "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(dest_exe + ".new", dest_exe)
            _write_sumatra_settings()
            log("Portable SumatraPDF ready in bin/sumatrapdf/.")
            return True
        except Exception as e:
            _stop_if_closing()
            log(f"SumatraPDF download attempt failed ({os.path.basename(url)}): {e}")
        finally:
            try:
                if os.path.isfile(zpath):
                    os.remove(zpath)
            except OSError as _e:
                errlog.log("core/updater.py:ensure_sumatra", _e)
    return os.path.isfile(dest_exe)


def download_calibre_portable(log, progress=None):
    if not paths.IS_WIN:
        log("Portable Calibre auto-download is only supported on Windows.")
        return None
    log("Checking latest Calibre Portable release...")
    rel = _get_json(CALIBRE_API)
    tag = rel.get("tag_name", "")
    asset = next(
        (a for a in rel.get("assets", [])
         if "portable" in a.get("name", "").lower() and a.get("name", "").lower().endswith(".exe")),
        None,
    )
    if not asset:
        log("Could not find Calibre Portable installer in latest GitHub release.")
        return None
    installer = _temp_file("-portable.exe")
    os.makedirs(paths.CALIBRE_DIR, exist_ok=True)
    try:
        log(f"Downloading Calibre Portable {tag} ({asset['name']})... This may take a minute.")
        download(asset["browser_download_url"], installer, progress, f"Calibre {tag}")
        log("Extracting Calibre Portable into bin/calibre/...")
        _run_tool([installer, os.path.abspath(paths.CALIBRE_DIR)], 300)
        found = portable_calibre_exe()
        if found:
            log(f"Calibre Portable {tag} ready at {found}")
            return found
        log("Calibre Portable finished running, but ebook-convert.exe was not found in bin/calibre/.")
        return None
    finally:
        try:
            if os.path.isfile(installer):
                os.remove(installer)
        except OSError as _e:
            errlog.log("core/updater.py:download_calibre_portable", _e)


def sweep_preview_cache():
    removed = 0
    if os.path.isdir(paths.PREVIEW_CACHE):
        for name in os.listdir(paths.PREVIEW_CACHE):
            full = os.path.join(paths.PREVIEW_CACHE, name)
            try:
                if os.path.isdir(full):
                    shutil.rmtree(full, ignore_errors=True)
                    removed += 1
                elif os.path.isfile(full):
                    os.remove(full)
                    removed += 1
            except OSError as _e:
                errlog.log("core/updater.py:sweep_preview_cache", _e)
    return removed


def preview_cache_stats():
    if not os.path.isdir(paths.PREVIEW_CACHE):
        return 0, 0.0
    total_bytes, items = 0, 0
    for root, dirs, files in os.walk(paths.PREVIEW_CACHE):
        if root == paths.PREVIEW_CACHE:
            items = len(dirs) + len(files)
        for f in files:
            try:
                total_bytes += os.path.getsize(os.path.join(root, f))
            except OSError as _e:
                errlog.log("core/updater.py:preview_cache_stats", _e)
    return items, total_bytes / (1024 * 1024)


def ensure_all_tools(settings, langs, log, progress=None, force=False):
    failed = False
    for name, step in (("Pandoc", lambda: ensure_pandoc(settings, log, progress=progress, force=force)),
                       ("SumatraPDF", lambda: ensure_sumatra(log, progress=progress, force=force)),
                       ("RapidOCR", lambda: ensure_rapidocr(log, force=force)),
                       ("OCR models", lambda: ensure_latin_ocr_models(log, progress=progress, force=force))):
        try:                                            # one that cannot be reached does not hold up the others
            step()
        except Exception as e:
            _stop_if_closing()
            failed = True
            log(f"{name} could not be checked: {e}")
    _stop_if_closing()
    if not failed:
        settings["tools_last_checked"] = time.time()


def notify(title, message):
    if not paths.IS_WIN:
        return
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$x=$t.GetElementsByTagName('text');"
        f"$x.Item(0).AppendChild($t.CreateTextNode($env:BOOK2VR_TITLE))|Out-Null;"
        f"$x.Item(1).AppendChild($t.CreateTextNode($env:BOOK2VR_MSG))|Out-Null;"
        "$n=[Windows.UI.Notifications.ToastNotification]::new($t);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($n)"
    )
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], creationflags=NO_WINDOW,
                         env={**os.environ, "BOOK2VR_TITLE": str(title), "BOOK2VR_MSG": str(message)})   # a book title is never part of the command
    except Exception as _e:
        errlog.log("core/updater.py:notify", _e)
