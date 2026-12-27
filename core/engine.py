"""Zero-AI conversion engine for Book2VR v0.23:
- Verified PP-OCRv5 Latin RapidOCR (det.onnx + latin/rec.onnx + latin/dict.txt) for Portuguese ç, ~, accents & spaces
- Incremental PDF page cache for Live Preview (extending 1-6 -> 1-15 only processes pages 7-15)
- Cancellable preview pipeline + concise PDF/OCR logging
- Smart shaded-page figure detector, header/footer crop, two-column reading order, and responsive cancellation.
"""
import base64
import hashlib
import inspect
import io
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile

from PySide6.QtCore import QThread, Signal

from . import paths, postprocess, updater
from . import errlog

NO_WINDOW = subprocess.CREATE_NO_WINDOW if paths.IS_WIN else 0
IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg")

NO_CHAPTERS = "No chapters to convert: none is chosen. Open Pick Chapters and tick at least one."
_RAPID_OCR_LOCK = threading.Lock()
_RAPID_OCR_INSTANCE = None
_RAPID_OCR_IS_LATIN = False


def reset_ocr_cache():
    global _RAPID_OCR_INSTANCE, _RAPID_OCR_IS_LATIN
    with _RAPID_OCR_LOCK:
        _RAPID_OCR_INSTANCE = None
        _RAPID_OCR_IS_LATIN = False


def _get_rapidocr(log=None):
    global _RAPID_OCR_INSTANCE, _RAPID_OCR_IS_LATIN
    with _RAPID_OCR_LOCK:
        det_p, rec_p, dict_p = updater.latin_ocr_paths()
        if _RAPID_OCR_INSTANCE is not None and (_RAPID_OCR_IS_LATIN or not rec_p):
            return _RAPID_OCR_INSTANCE, _RAPID_OCR_IS_LATIN
        if not updater.rapidocr_available():
            updater.ensure_rapidocr(log or (lambda *_: None), force=False)
        if not (det_p and rec_p and dict_p):
            updater.ensure_latin_ocr_models(log or (lambda *_: None), force=False)
            det_p, rec_p, dict_p = updater.latin_ocr_paths()
        if updater.rapidocr_available():
            from rapidocr_onnxruntime import RapidOCR
            if det_p and rec_p and dict_p:
                try:
                    _RAPID_OCR_INSTANCE = RapidOCR(
                        det_model_path=det_p,
                        rec_model_path=rec_p,
                        rec_keys_path=dict_p,
                    )
                    _RAPID_OCR_IS_LATIN = True
                    return _RAPID_OCR_INSTANCE, True
                except Exception as e:
                    if log:
                        log(f"Latin OCR model load fallback: {e}")
            _RAPID_OCR_INSTANCE = RapidOCR()
            _RAPID_OCR_IS_LATIN = False
            return _RAPID_OCR_INSTANCE, False
    return None, False


def child_env():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if os.path.isdir(paths.TESSDATA_DIR):
        env["TESSDATA_PREFIX"] = paths.TESSDATA_DIR
    return env


def _run_cancellable(cmd, cwd=None, env=None, cancel_ev=None):
    p = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=cwd, env=env, creationflags=NO_WINDOW,
    )
    while True:
        if cancel_ev and cancel_ev.is_set():
            try:
                p.terminate()
                p.wait(timeout=1.5)
            except Exception:
                try:
                    p.kill()
                except Exception as _e:
                    errlog.log("core/engine.py:_run_cancellable", _e)
            raise InterruptedError("Cancelled by user")
        try:
            out, err = p.communicate(timeout=0.2)
            return p.returncode, out, err
        except subprocess.TimeoutExpired:
            continue


def parse_page_range_str(spec):
    s = (spec or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return (min(a, b), max(a, b))
    if s.isdigit():
        v = int(s)
        return (v, v)
    return None


def calibre_path(settings=None):
    custom = (settings or {}).get("calibre_path", "").strip()
    if custom and os.path.isfile(custom):
        return custom
    portable = updater.portable_calibre_exe()
    if portable:
        return portable
    for cand in (r"C:\Program Files\Calibre2\ebook-convert.exe", r"C:\Program Files (x86)\Calibre2\ebook-convert.exe"):
        if os.path.isfile(cand):
            return cand
    return shutil.which("ebook-convert")


def tool_version(cmd, args=("--version",)):
    if not cmd:
        return "missing"
    try:
        p = subprocess.run([cmd, *args], capture_output=True, timeout=15, env=child_env(), creationflags=NO_WINDOW)
        out = (p.stdout + p.stderr).decode("utf-8", "replace").strip().splitlines()
        return out[0][:60] if out else "installed"
    except Exception:
        return "installed"


def _parse_opf_bytes(opf_bytes):
    meta = {}
    try:
        root = ET.fromstring(opf_bytes)
        for el in root.iter():
            tag = el.tag.split("}")[-1].lower()
            val = (el.text or "").strip()
            if not val:
                continue
            if tag == "title" and "title" not in meta:
                meta["title"] = val
            elif tag == "creator" and "author" not in meta:
                meta["author"] = val
            elif tag == "publisher" and "publisher" not in meta:
                meta["publisher"] = val
            elif tag == "date" and "published" not in meta:
                meta["published"] = val[:10]
            elif tag == "language" and "language" not in meta:
                meta["language"] = val
            elif tag == "identifier" and "isbn" not in meta and ("isbn" in val.lower() or len(re.sub(r"\D", "", val)) in (10, 13)):
                meta["isbn"] = val
    except Exception as _e:
        errlog.log("core/engine.py:_parse_opf_bytes", _e)
    return meta


def read_epub_metadata(epub_path):
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            opf_name = next((n for n in z.namelist() if n.lower().endswith(".opf")), None)
            if opf_name:
                return _parse_opf_bytes(z.read(opf_name))
    except Exception as _e:
        errlog.log("core/engine.py:read_epub_metadata", _e)
    return {}


def _read_dir_opf_metadata(folder):
    for root, _, files in os.walk(folder):
        for fn in files:
            if fn.lower().endswith(".opf"):
                try:
                    with open(os.path.join(root, fn), "rb") as f:
                        return _parse_opf_bytes(f.read())
                except Exception as _e:
                    errlog.log("core/engine.py:_read_dir_opf_metadata", _e)
    return {}


def _promote_html_visual_headings(html_path):
    try:
        with open(html_path, "r", encoding="utf-8", errors="replace") as f:
            html = f.read()
    except OSError:
        return html_path

    def _clean_inner(s):
        s = re.sub(r"<br\s*/?>", " — ", s, flags=re.I)
        s = re.sub(r"</(?:span|div|p|b|strong)>\s*<(?:span|div|p|b|strong)\b[^>]*>", " ", s, flags=re.I)
        s = re.sub(r"<[^>]+>", "", s)
        return re.sub(r"\s+", " ", s).strip()

    html = re.sub(
        r"<(h[1-6])\b[^>]*>(.*?)</\1>",
        lambda m: f"<{m.group(1)}>{_clean_inner(m.group(2))}</{m.group(1)}>",
        html, flags=re.I | re.S,
    )

    def _p_font_repl(m):
        size = int(m.group(1))
        plain = _clean_inner(m.group(2))
        if not plain or len(plain) > 140:
            return m.group(0)
        tag = "h1" if size >= 6 else "h2"
        return f"<{tag}>{plain}</{tag}>"

    html = re.sub(r'<p\b[^>]*>\s*(?:<a\b[^>]*>\s*)?<font\b[^>]*\bsize=["\']?([567])["\']?[^>]*>(.*?)</font>(?:\s*</a>)?\s*</p>', _p_font_repl, html, flags=re.I | re.S)
    html = re.sub(r'<p\b[^>]*>\s*<(?:b|strong)>\s*<font\b[^>]*\bsize=["\']?([567])["\']?[^>]*>(.*?)</font>\s*</(?:b|strong)>\s*</p>', _p_font_repl, html, flags=re.I | re.S)
    html = re.sub(r'<p\b[^>]*>\s*<font\b[^>]*\bsize=["\']?([567])["\']?[^>]*>\s*<(?:b|strong)>(.*?)</(?:b|strong)>\s*</font>\s*</p>', _p_font_repl, html, flags=re.I | re.S)
    html = re.sub(r"<mbp:pagebreak\s*/?>", "", html, flags=re.I)
    html = re.sub(r"<p\b[^>]*>(?:\s|&nbsp;|<br\s*/?>)*</p>", "", html, flags=re.I)

    out_path = html_path + ".promoted.html"
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(html)
        return out_path
    except OSError:
        return html_path


def extract_cover_image(src_path, dest_attach_dir):
    ext = os.path.splitext(src_path)[1].lower()
    os.makedirs(dest_attach_dir, exist_ok=True)
    out_cover = os.path.join(dest_attach_dir, "cover.png")
    try:
        if ext == ".pdf":
            import fitz
            with fitz.open(src_path) as doc:
                if len(doc) > 0:
                    doc[0].get_pixmap(dpi=120).save(out_cover)
                    return "cover.png"
        elif ext == ".epub":
            from PIL import Image
            with zipfile.ZipFile(src_path, "r") as z:
                imgs = [n for n in z.namelist() if n.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
                cand = next((n for n in imgs if "cover" in os.path.basename(n).lower()), imgs[0] if imgs else None)
                if cand:
                    Image.open(io.BytesIO(z.read(cand))).save(out_cover, "PNG")
                    return "cover.png"
    except Exception as _e:
        errlog.log("core/engine.py:extract_cover_image", _e)
    return ""


def _optimize_extracted_images(attach_dir, image_map, opts):
    fmt = (opts.get("image_format") or "original").lower()
    quality = max(30, min(100, int(opts.get("image_quality", 85) or 85)))
    max_w = max(0, int(opts.get("image_max_width", 0) or 0))
    if fmt == "original" and max_w <= 0:
        return image_map
    if not attach_dir or not os.path.isdir(attach_dir):
        return image_map
    try:
        from PIL import Image
        renamed = {}
        names = sorted(os.listdir(attach_dir))
        taken = {n.lower() for n in names}

        def _free(fn, ext):
            """fig.png and fig.jpg both become a .webp: each keeps its own file."""
            base = os.path.splitext(fn)[0]
            if (base + ext).lower() == fn.lower():
                return fn
            cand, n = base + ext, 1
            while cand.lower() in taken:
                cand, n = f"{base}_{n}{ext}", n + 1
            taken.add(cand.lower())
            return cand

        for fn in names:
            if not fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                continue
            src = os.path.join(attach_dir, fn)
            try:
                with Image.open(src) as im:
                    out_im = im
                    if max_w > 0 and im.width > max_w:
                        new_h = max(1, int(round(im.height * (max_w / im.width))))
                        if im.mode == "P":
                            out_im = im.convert("RGBA" if "transparency" in im.info else "RGB")
                        out_im = out_im.resize((max_w, new_h), Image.Resampling.LANCZOS)
                    if fmt == "webp":
                        dest_fn = _free(fn, ".webp")
                        out_im.save(os.path.join(attach_dir, dest_fn), "WEBP", quality=quality)
                    elif fmt == "jpg":
                        dest_fn = _free(fn, ".jpg")
                        if out_im.mode in ("RGBA", "LA") or "transparency" in out_im.info:      # JPEG has none: white, not black
                            rgba = out_im.convert("RGBA")
                            out_im = Image.alpha_composite(Image.new("RGBA", rgba.size, (255, 255, 255, 255)), rgba)
                        out_im.convert("RGB").save(os.path.join(attach_dir, dest_fn), "JPEG", quality=quality, optimize=True)
                    else:
                        dest_fn = fn
                        if out_im is not im:
                            out_im.save(src, quality=quality)
                if dest_fn != fn:
                    try:
                        os.remove(src)
                    except OSError as _e:
                        errlog.log("core/engine.py:_optimize_extracted_images", _e)
                    renamed[fn] = renamed[fn.lower()] = dest_fn
            except Exception as _e:
                errlog.log("core/engine.py:_optimize_extracted_images", _e)
        if renamed:
            new_map = {k: renamed.get(v, renamed.get(v.lower(), v)) for k, v in image_map.items()}
            for old_n, new_n in renamed.items():
                new_map[old_n] = new_map[new_n] = new_n
            return new_map
    except Exception as _e:
        errlog.log("core/engine.py:_optimize_extracted_images", _e)
    return image_map


def inspect_file(path):
    ext = os.path.splitext(path)[1].lower()
    info = {
        "path": path, "format": ext.lstrip(".").upper(),
        "title": os.path.splitext(os.path.basename(path))[0],
        "author": "", "published": "", "units": 0,
        "unit_label": "pages" if ext == ".pdf" else "sections",
        "scanned_hint": False, "warnings": [],
    }
    if ext == ".epub":
        info.update({k: v for k, v in read_epub_metadata(path).items() if v})
        try:
            with zipfile.ZipFile(path, "r") as z:
                info["units"] = len([n for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))])
        except Exception as e:
            info["warnings"].append(f"Could not read EPUB archive: {e}")
    elif ext == ".pdf":
        try:
            import fitz
            with fitz.open(path) as doc:
                info["units"] = len(doc)
                md = doc.metadata or {}
                if md.get("title"): info["title"] = md["title"].strip()
                if md.get("author"): info["author"] = md["author"].strip()
                if md.get("creationDate"):
                    m = re.search(r"(19|20)\d{2}", md["creationDate"])
                    if m: info["published"] = m.group(0)
                sample_n = min(5, len(doc))
                low_text = sum(1 for i in range(sample_n) if len(doc[i].get_text("text").strip()) < 30 and doc[i].get_images())
                if sample_n > 0 and low_text >= max(1, sample_n // 2):
                    info["scanned_hint"] = True
                    info["warnings"].append("Detected scanned/image-only PDF pages — built-in RapidOCR Latin will extract text automatically.")
        except Exception as e:
            info["warnings"].append(f"PDF inspection error: {e}")
    elif ext in (".mobi", ".azw", ".azw3"):
        info["unit_label"] = "ebook"
    return info


def _run_pandoc(input_file, media_dir, opts, log, input_format=None, resource_dir=None, cancel_ev=None):
    pandoc = updater.pandoc_path()
    if not pandoc:
        raise RuntimeError("Pandoc is not installed. Go to Settings -> Download / Update Tools Now.")
    flavor = opts.get("flavor", "obsidian")
    to_fmt = "gfm+tex_math_dollars+footnotes" if flavor in ("obsidian", "gfm") else "markdown"
    if not opts.get("preserve_math", True):
        to_fmt = to_fmt.replace("+tex_math_dollars", "")
    if not opts.get("preserve_footnotes", True):
        to_fmt = to_fmt.replace("+footnotes", "")
    cmd = [pandoc, os.path.abspath(input_file), "-t", to_fmt]
    if input_format:
        cmd += ["-f", input_format]
    res_dir = resource_dir or os.path.dirname(os.path.abspath(input_file))
    if res_dir and os.path.isdir(res_dir):
        cmd += [f"--resource-path={res_dir}"]
    wrap = str(opts.get("wrap_lines", "none"))
    cmd += ["--wrap=none"] if wrap == "none" else ["--wrap=auto", f"--columns={wrap}"]
    if opts.get("extract_images", True) and media_dir:
        os.makedirs(media_dir, exist_ok=True)
        cmd += [f"--extract-media={os.path.abspath(media_dir)}"]
    extra = (opts.get("extra_pandoc_args") or "").strip()
    if extra:
        words = shlex.shlex(extra, posix=True, punctuation_chars=False)
        words.whitespace_split, words.escape, words.commenters = True, "", ""       # C:\\folder keeps its backslashes
        cmd += list(words)
    log("Running Pandoc...")
    rc, out, err = _run_cancellable(cmd, cwd=res_dir if os.path.isdir(res_dir) else None, env=child_env(), cancel_ev=cancel_ev)
    if rc != 0:
        raise RuntimeError(f"Pandoc failed ({rc}): {err.decode('utf-8', 'replace')[:600]}")
    return out.decode("utf-8", "replace")


def _collect_media_files(source_dirs, dest_attach_dir):
    image_map = {}
    if isinstance(source_dirs, str):
        source_dirs = [source_dirs]
    os.makedirs(dest_attach_dir, exist_ok=True)
    used, count, copies = set(), 0, {}
    for media_dir in source_dirs:
        if not media_dir or not os.path.isdir(media_dir):
            continue
        for root, _, files in os.walk(media_dir):
            for f in sorted(files):
                if not f.lower().endswith(IMG_EXTS):
                    continue
                src = os.path.join(root, f)
                rel_from_media = os.path.relpath(src, media_dir).replace("\\", "/")
                src_key = os.path.abspath(src).replace("\\", "/")
                with open(src, "rb") as fh:
                    same = (f.lower(), hashlib.sha256(fh.read()).hexdigest())
                if same in copies:                      # the same picture again, from another folder
                    image_map[src.replace("\\", "/")] = image_map[src_key] = copies[same]
                    image_map.setdefault(rel_from_media, copies[same])
                    continue
                stem, ext = os.path.splitext(f)
                base = postprocess.sanitize_filename(stem, fallback=f"img_{count+1}")
                ext = postprocess.INVALID_FS_RE.sub("", ext)
                cand, n = base + ext, 1
                while cand.lower() in used:
                    cand = f"{base}_{n}{ext}"
                    n += 1
                used.add(cand.lower())
                shutil.copy2(src, os.path.join(dest_attach_dir, cand))
                copies[same] = image_map[src.replace("\\", "/")] = image_map[src_key] = cand
                for short in (rel_from_media, f, f.lower()):   # two chapters may both have a "fig1.png": the full path decides
                    image_map.setdefault(short, cand)
                count += 1
    return image_map, count


def _slice_markdown_chapters(md, chapter_range):
    if not chapter_range:
        return md
    start_ch, end_ch = chapter_range
    matches = list(re.finditer(r"^#{1,2}\s+", md, re.MULTILINE))
    if not matches:
        paras = re.split(r"\n{2,}", md)
        limit = max(25, (end_ch - start_ch + 1) * 18)
        if len(paras) > limit:
            return "\n\n".join(paras[:limit]).strip() + f"\n\n*[Preview showing first {limit} blocks — tick Full for all content]*\n"
        return md
    s_idx = max(0, min(len(matches) - 1, start_ch - 1))
    e_idx = min(len(matches), end_ch)
    start_pos = matches[s_idx].start() if start_ch > 1 else 0
    end_pos = matches[e_idx].start() if e_idx < len(matches) else len(md)
    sliced = md[start_pos:end_pos].strip()
    if e_idx < len(matches) or start_ch > 1:
        sliced += f"\n\n*[Preview showing chapters {start_ch}–{end_ch} of {len(matches)}]*\n"
    return sliced


def _convert_epub(src_path, opts, attach_dir, log, chapter_range=None, progress_cb=None, cancel_ev=None):
    warnings = []
    meta = read_epub_metadata(src_path)
    meta.setdefault("title", os.path.splitext(os.path.basename(src_path))[0])
    tmp_media = tempfile.mkdtemp(prefix="book2vr_media_")
    if progress_cb:
        progress_cb(35, "Running Pandoc on EPUB...")
    try:
        md = _run_pandoc(src_path, tmp_media if opts.get("extract_images", True) else None, opts, log, input_format="epub", cancel_ev=cancel_ev)
        if cancel_ev and cancel_ev.is_set():
            raise InterruptedError("Cancelled by user")
        if progress_cb:
            progress_cb(70, "Collecting EPUB images...")
        image_map, img_count = _collect_media_files([tmp_media], attach_dir) if opts.get("extract_images", True) else ({}, 0)
    finally:
        shutil.rmtree(tmp_media, ignore_errors=True)
    total_ch = len(re.findall(r"^#{1,2}\s+", md, re.MULTILINE))
    md = _slice_markdown_chapters(md, chapter_range)
    if not meta.get("author"):
        warnings.append("EPUB metadata: Author field was missing.")
    return md, meta, image_map, {"format": "EPUB", "engine": "Pandoc", "units": "Full EPUB", "total_units": total_ch or None, "ocr_pages": 0, "images": img_count}, warnings


def _convert_mobi(src_path, opts, settings, attach_dir, log, chapter_range=None, progress_cb=None, cancel_ev=None):
    warnings, tmp_dir, engine_used = [], tempfile.mkdtemp(prefix="book2vr_mobi_"), "mobi + Pandoc"
    try:
        if cancel_ev and cancel_ev.is_set():
            raise InterruptedError("Cancelled by user")
        if settings.get("mobi_engine") == "calibre" and calibre_path(settings):
            engine_used = "Calibre ebook-convert + Pandoc"
            out_epub = os.path.join(tmp_dir, "converted.epub")
            if progress_cb:
                progress_cb(25, "Converting MOBI via Calibre...")
            rc, _out, err = _run_cancellable([calibre_path(settings), src_path, out_epub], env=child_env(), cancel_ev=cancel_ev)
            if rc != 0:
                raise RuntimeError(f"Calibre failed: {err.decode('utf-8', 'replace')[:400]}")
            md, meta, image_map, stats, w = _convert_epub(out_epub, opts, attach_dir, log, chapter_range=chapter_range, progress_cb=progress_cb, cancel_ev=cancel_ev)
            stats["format"], stats["engine"] = os.path.splitext(src_path)[1].lstrip(".").upper(), engine_used
            return md, meta, image_map, stats, warnings + w

        import mobi as mobi_lib
        if progress_cb:
            progress_cb(25, "Unpacking MOBI/AZW archive...")
        unpacked_dir, filepath = mobi_lib.extract(src_path)
        try:
            if cancel_ev and cancel_ev.is_set():
                raise InterruptedError("Cancelled by user")
            if os.path.splitext(filepath)[1].lower() == ".epub":
                md, meta, image_map, stats, w = _convert_epub(filepath, opts, attach_dir, log, chapter_range=chapter_range, progress_cb=progress_cb, cancel_ev=cancel_ev)
                stats["format"], stats["engine"] = os.path.splitext(src_path)[1].lstrip(".").upper(), engine_used
                return md, meta, image_map, stats, warnings + w

            meta = _read_dir_opf_metadata(unpacked_dir)
            meta.setdefault("title", os.path.splitext(os.path.basename(src_path))[0])
            html_dir = os.path.dirname(os.path.abspath(filepath))
            promoted_html = _promote_html_visual_headings(filepath)
            tmp_media = tempfile.mkdtemp(prefix="book2vr_media_")
            if progress_cb:
                progress_cb(45, "Running Pandoc on unpacked MOBI HTML...")
            try:
                md = _run_pandoc(promoted_html, tmp_media if opts.get("extract_images", True) else None, opts, log, input_format="html", resource_dir=html_dir, cancel_ev=cancel_ev)
                if cancel_ev and cancel_ev.is_set():
                    raise InterruptedError("Cancelled by user")
                if progress_cb:
                    progress_cb(72, "Collecting MOBI images...")
                image_map, img_count = _collect_media_files([tmp_media, html_dir, unpacked_dir], attach_dir) if opts.get("extract_images", True) else ({}, 0)
            finally:
                shutil.rmtree(tmp_media, ignore_errors=True)
            total_ch = len(re.findall(r"^#{1,2}\s+", md, re.MULTILINE))
            md = _slice_markdown_chapters(md, chapter_range)
            return md, meta, image_map, {"format": os.path.splitext(src_path)[1].lstrip(".").upper(), "engine": engine_used, "units": "Full ebook", "total_units": total_ch or None, "ocr_pages": 0, "images": img_count}, warnings
        finally:
            shutil.rmtree(unpacked_dir, ignore_errors=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _dominant_bg_color(small_img):
    sw, sh = small_img.size
    px = small_img.load()
    rs, gs, bs = [], [], []
    for y in range(int(sh * 0.08), int(sh * 0.92), max(1, sh // 25)):
        for x in range(int(sw * 0.10), int(sw * 0.90), max(1, sw // 25)):
            r, g, b = px[x, y]
            rs.append(r); gs.append(g); bs.append(b)
    if not rs:
        return (255, 255, 255)
    rs.sort(); gs.sort(); bs.sort()
    mid = len(rs) // 2
    return (rs[mid], gs[mid], bs[mid])


def _extract_scanned_figures(pil_img, text_boxes, page_no, attach_dir):
    if not attach_dir:
        return []
    try:
        from PIL import Image, ImageDraw
        w, h = pil_img.size
        if w < 100 or h < 100:
            return []
        rgb = pil_img.convert("RGB")
        sw, sh = 200, max(60, int(200 * h / w))
        bg_r, bg_g, bg_b = _dominant_bg_color(rgb.resize((sw, sh), Image.Resampling.BILINEAR))

        masked = rgb.copy()
        draw = ImageDraw.Draw(masked)
        mx, my = int(w * 0.07), int(h * 0.04)
        draw.rectangle([0, 0, mx, h], fill=(bg_r, bg_g, bg_b))
        draw.rectangle([w - mx, 0, w, h], fill=(bg_r, bg_g, bg_b))
        draw.rectangle([0, 0, w, my], fill=(bg_r, bg_g, bg_b))
        draw.rectangle([0, h - my, w, h], fill=(bg_r, bg_g, bg_b))
        for (x0, y0, x1, y1) in text_boxes:
            draw.rectangle([max(0, x0 - 8), max(0, y0 - 6), min(w, x1 + 8), min(h, y1 + 6)], fill=(bg_r, bg_g, bg_b))

        small = masked.resize((sw, sh), Image.Resampling.BILINEAR)
        px = small.load()
        tol = 36
        row_ink = [sum(1 for x in range(sw) if abs(px[x, y][0] - bg_r) > tol or abs(px[x, y][1] - bg_g) > tol or abs(px[x, y][2] - bg_b) > tol) for y in range(sh)]

        bands, in_band, b_start = [], False, 0
        min_cols = int(sw * 0.07)
        for y, cnt in enumerate(row_ink):
            if cnt >= min_cols and not in_band:
                in_band, b_start = True, y
            elif cnt < min_cols and in_band:
                in_band = False
                if (y - b_start) >= max(20, int(sh * 0.12)):
                    bands.append((b_start, y))
        if in_band and (sh - b_start) >= max(20, int(sh * 0.12)):
            bands.append((b_start, sh))

        figures = []
        os.makedirs(attach_dir, exist_ok=True)
        for fig_idx, (by0, by1) in enumerate(bands, start=1):
            y0, y1 = max(0, int(by0 * h / sh) - 8), min(h, int(by1 * h / sh) + 8)
            x_min, x_max = sw, 0
            for y in range(by0, by1):
                for x in range(sw):
                    if abs(px[x, y][0] - bg_r) > tol or abs(px[x, y][1] - bg_g) > tol or abs(px[x, y][2] - bg_b) > tol:
                        if x < x_min: x_min = x
                        if x > x_max: x_max = x
            if x_max <= x_min:
                continue
            x0, x1 = max(0, int(x_min * w / sw) - 10), min(w, int((x_max + 1) * w / sw) + 10)
            cand_w, cand_h = x1 - x0, y1 - y0
            if cand_w < w * 0.16 or cand_h < h * 0.11:
                continue
            overlap_area = sum(max(0.0, min(x1, tx1) - max(x0, tx0)) * max(0.0, min(y1, ty1) - max(y0, ty0)) for (tx0, ty0, tx1, ty1) in text_boxes)
            if overlap_area / max(1.0, float(cand_w * cand_h)) > 0.25:
                continue
            fname = f"page_{page_no:03d}_fig_{fig_idx}.png"
            rgb.crop((x0, y0, x1, y1)).save(os.path.join(attach_dir, fname), "PNG")
            figures.append({"y": y0, "x0": x0, "x1": x1, "file": fname})
        return figures
    except Exception:
        return []


def _sort_lines_reading_order(lines, page_w):
    """Lines in the order a person reads them. l["part"] changes where the reading jumps (next column, full-width line)."""
    for l in lines:
        l["part"] = 0
    if len(lines) < 6:
        lines.sort(key=lambda l: (round(l["y0"] / 14.0), l["x0"]))
        return lines
    mid = page_w * 0.5
    left, right, crossing = [], [], []          # every line goes to exactly one group
    for l in lines:
        if l["x0"] < mid - page_w * 0.05 and l["x1"] > mid + page_w * 0.05:
            crossing.append(l)
        else:
            (left if (l["x0"] + l["x1"]) / 2 < mid else right).append(l)
    if len(left) >= 4 and len(right) >= 4 and len(crossing) <= len(lines) * 0.15:
        left.sort(key=lambda l: (round(l["y0"] / 14.0), l["x0"]))
        right.sort(key=lambda l: (round(l["y0"] / 14.0), l["x0"]))
        crossing.sort(key=lambda l: (round(l["y0"] / 14.0), l["x0"]))
        ordered, part = [], 0
        for cross in crossing + [None]:          # a full-width line ends both columns above it
            limit = cross["y0"] if cross else float("inf")
            for column in (left, right):
                part += 1
                while column and column[0]["y0"] < limit:
                    ordered.append(column.pop(0))
                    ordered[-1]["part"] = part
            if cross:
                part += 1
                cross["part"] = part
                ordered.append(cross)
        # full-width lines that follow each other are one block of text
        for a, b in zip(ordered, ordered[1:]):
            if a in crossing and b in crossing:
                b["part"] = a["part"]
        return ordered
    lines.sort(key=lambda l: (round(l["y0"] / 14.0), l["x0"]))
    return lines


def _ocr_page_with_rapidocr(page, page_no, attach_dir, opts, log):
    ocr, is_latin = _get_rapidocr(log)
    if ocr is None:
        return None, None, None, "RapidOCR not installed"
    try:
        from PIL import Image, ImageFilter, ImageOps
        crop_pct = max(0, min(20, int(opts.get("pdf_header_footer_crop", 5) or 0)))
        rect = page.rect
        clip = None
        if crop_pct > 0 and page_no > 1:
            dy = rect.height * (crop_pct / 100.0)
            clip = type(rect)(rect.x0, rect.y0 + dy, rect.x1, rect.y1 - dy)

        pix = page.get_pixmap(dpi=210, clip=clip)
        raw_img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        ocr_img = raw_img
        if opts.get("ocr_preprocess", True):
            ocr_img = ImageOps.autocontrast(raw_img, cutoff=1).filter(ImageFilter.SHARPEN)

        result, _ = ocr(ocr_img)
        if not result:
            return "", "RapidOCR Latin PP-OCRv5" if is_latin else "RapidOCR", None, None

        lines, text_boxes, scores = [], [], []
        for item in result:
            box, txt, score = item[0], (item[1] or "").strip(), float(item[2] or 0.0)
            if not txt:
                continue
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            text_boxes.append((x0, y0, x1, y1))
            scores.append(score * 100.0)
            lines.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "h": max(1.0, y1 - y0), "text": txt})

        avg_conf = (sum(scores) / len(scores)) if scores else None
        ordered = _sort_lines_reading_order(lines, raw_img.width)

        merged_lines = []
        for ln in ordered:
            if merged_lines and ln["part"] == merged_lines[-1]["part"] and abs(ln["y0"] - merged_lines[-1]["y0"]) <= max(ln["h"], merged_lines[-1]["h"]) * 0.6 and ln["x0"] >= merged_lines[-1]["x0"]:
                merged_lines[-1]["text"] += " " + ln["text"]
                merged_lines[-1]["x1"] = max(merged_lines[-1]["x1"], ln["x1"])
                merged_lines[-1]["y1"] = max(merged_lines[-1]["y1"], ln["y1"])
            else:
                merged_lines.append(dict(ln))

        figures = []
        if opts.get("extract_images", True) and opts.get("extract_scanned_figures", True) and page_no > 1:
            figures = _extract_scanned_figures(raw_img, text_boxes, page_no, attach_dir)

        elements, cur_para, prev_y1, prev_part = [], [], None, None
        median_h = sorted(l["h"] for l in merged_lines)[len(merged_lines) // 2] if merged_lines else 20.0
        para_box = None                     # [x0, y0, x1] of the paragraph being read

        def _flush_para():
            if not cur_para:
                return
            joined = "\n".join(cur_para)
            joined = re.sub(r"([A-Za-zÀ-ÖØ-öø-ÿ])-\n([a-zà-öø-ÿ])", r"\1\2", joined)
            joined = re.sub(r"\n", " ", joined)
            elements.append((para_box, joined.strip()))
            cur_para.clear()

        for ln in merged_lines:
            if prev_part is not None and ln["part"] != prev_part:
                # next column: one paragraph only when the sentence plainly goes on
                if not (cur_para and cur_para[-1].rstrip()[-1:] not in ".!?:;" and ln["text"][:1].islower()):
                    _flush_para()
            elif prev_y1 is not None and (ln["y0"] - prev_y1) > median_h * 0.95:
                _flush_para()
            if not cur_para:
                para_box = [ln["x0"], ln["y0"], ln["x1"]]
            para_box[0], para_box[2] = min(para_box[0], ln["x0"]), max(para_box[2], ln["x1"])
            cur_para.append(ln["text"])
            prev_y1, prev_part = ln["y1"], ln["part"]
        _flush_para()

        for fig in figures:                 # before the first text under it in its own column; the text keeps its order
            same = [i for i, (b, _) in enumerate(elements) if b and min(b[2], fig["x1"]) > max(b[0], fig["x0"])]
            if same:
                at = next((i for i in same if elements[i][0][1] > fig["y"]), same[-1] + 1)
            else:
                at = next((i for i, (b, _) in enumerate(elements) if b and b[1] > fig["y"]), len(elements))
            elements.insert(at, ([fig["x0"], fig["y"], fig["x1"]], f"![]({fig['file']})"))

        md = "\n\n".join(txt for _, txt in elements if txt)
        eng_label = "RapidOCR Latin PP-OCRv5" if is_latin else "RapidOCR"
        return md.strip(), eng_label, avg_conf, None
    except Exception as e:
        return None, None, None, f"RapidOCR failed: {e}"


def _ocr_page_with_tesseract(page, langs):
    tess = updater.tesseract_path()
    if not tess:
        return None, None, None, "Tesseract OCR not found"
    try:
        import pytesseract
        from PIL import Image
        pytesseract.pytesseract.tesseract_cmd = tess
        img = Image.open(io.BytesIO(page.get_pixmap(dpi=250).tobytes("png")))
        cfg = f'--tessdata-dir "{paths.TESSDATA_DIR}"' if os.path.isdir(paths.TESSDATA_DIR) else ""
        return pytesseract.image_to_string(img, lang=langs or "eng", config=cfg).strip(), "Tesseract OCR", None, None
    except Exception as e:
        return None, None, None, f"Tesseract OCR failed: {e}"


def _ocr_page(page, page_no, opts, attach_dir, log):
    text, eng, conf, err = _ocr_page_with_rapidocr(page, page_no, attach_dir, opts, log)
    if text is not None:
        return text, eng, conf, None
    t_text, t_eng, t_conf, t_err = _ocr_page_with_tesseract(page, opts.get("ocr_langs", "eng+por"))
    if t_text is not None:
        return t_text, t_eng, t_conf, None
    return None, None, None, f"{err}; {t_err}"


def _extract_pdf_tables_md(page):
    try:
        tabs = page.find_tables()
        if not tabs or not tabs.tables:
            return ""
        out = []
        for tbl in tabs.tables:
            rows = tbl.extract()
            if not rows or len(rows) < 2:
                continue
            header = [str(c or "").replace("\n", " ").strip() for c in rows[0]]
            out.append("| " + " | ".join(header) + " |")
            out.append("| " + " | ".join(["---"] * len(header)) + " |")
            for r in rows[1:]:
                cells = [str(c or "").replace("\n", " ").strip() for c in r]
                while len(cells) < len(header):
                    cells.append("")
                out.append("| " + " | ".join(cells[:len(header)]) + " |")
            out.append("")
        return "\n".join(out).strip()
    except Exception:
        return ""


_EMBEDDED_RE = re.compile(r"(!\[[^\]]*\])\(data:image/([a-z+]+);base64,([A-Za-z0-9+/=\s]+)\)")


def _pdf_page_markdown(doc, idx, opts, attach_dir, name):
    """One page as Markdown. The library gives the pictures inside the text and we save them: when it saves them itself
    it changes the spaces in the folder's path, fails, and the page loses its pictures and layout."""
    import pymupdf4llm
    extract = opts.get("extract_images", True)
    args = {"pages": [idx], "write_images": False, "embed_images": extract, "image_format": "png", "dpi": 150, "show_progress": False}
    params = inspect.signature(pymupdf4llm.to_markdown).parameters
    has_ocr = "use_ocr" in params or any(p.kind is p.VAR_KEYWORD for p in params.values())      # older versions have none
    if has_ocr and opts.get("ocr_mode") == "off":
        args["use_ocr"] = False
    try:
        md = pymupdf4llm.to_markdown(doc, **args)
    except TypeError:                                  # its own OCR fails on a picture without any text
        if not has_ocr or args.get("use_ocr") is False:
            raise
        md = pymupdf4llm.to_markdown(doc, **{**args, "use_ocr": False})
    if not extract:
        return md
    n = 0

    def _save(m):
        nonlocal n
        try:
            data = base64.b64decode(m.group(3))
        except ValueError:                             # an example in the book's own text, not a picture
            return m.group(0)
        n += 1
        fname = f"{name}-{idx + 1:04d}-{n:02d}.{'jpg' if m.group(2) in ('jpeg', 'jpg') else 'png'}"
        with open(os.path.join(attach_dir, fname), "wb") as f:
            f.write(data)
        return f"{m.group(1)}({fname})"
    return _EMBEDDED_RE.sub(_save, md)


def _convert_pdf(src_path, opts, attach_dir, log, progress_cb=None, cancel_ev=None, page_range=None, page_cache=None):
    import fitz
    img_name = re.sub(r"[\s()\[\]#^|]+", "-", postprocess.sanitize_filename(os.path.splitext(os.path.basename(src_path))[0]))[:60].strip("-") or "book"
    warnings, image_map, img_count, ocr_pages = [], {}, 0, 0
    ocr_engine_used = ""
    conf_scores = []
    ocr_mode = opts.get("ocr_mode", "auto")
    extract_imgs, page_breaks = opts.get("extract_images", True), opts.get("pdf_page_breaks", False)

    effective_range = page_range or parse_page_range_str(opts.get("page_range", ""))

    with fitz.open(src_path) as doc:
        total = len(doc)
        p_start, p_end = (max(1, min(total, int(effective_range[0]))), max(1, min(total, int(effective_range[1])))) if effective_range else (1, total)
        p_end = max(p_start, p_end)
        indices = list(range(p_start - 1, p_end))
        raw_meta = doc.metadata or {}
        meta = {
            "title": (raw_meta.get("title") or "").strip() or os.path.splitext(os.path.basename(src_path))[0],
            "author": (raw_meta.get("author") or "").strip(),
        }                                               # "producer" is the program that made the PDF, not the publisher
        if raw_meta.get("creationDate"):
            m = re.search(r"(19|20)\d{2}", raw_meta["creationDate"])
            if m:
                meta["published"] = m.group(0)
        if extract_imgs:
            os.makedirs(attach_dir, exist_ok=True)

        chunks = []
        to_process = [idx for idx in indices if not (page_cache is not None and (idx + 1) in page_cache)]
        cached_count = len(indices) - len(to_process)
        done_new = 0
        total_new = max(1, len(to_process))

        log(
            f"PDF {os.path.basename(src_path)}: pages {p_start}-{p_end}/{total} "
            f"(new: {len(to_process)}, cached: {cached_count}, OCR: {ocr_mode})"
        )
        logged_ocr_eng = False

        for idx in indices:
            if cancel_ev and cancel_ev.is_set():
                raise InterruptedError("Cancelled by user")
            page_no = idx + 1
            if page_cache is not None and page_no in page_cache:
                cached = page_cache[page_no]
                page_md = cached["md"]
                if cached.get("ocr"):
                    ocr_pages += 1
                    ocr_engine_used = cached.get("eng") or ocr_engine_used
                if cached.get("conf") is not None:
                    conf_scores.append(cached["conf"])
                warnings.extend(cached.get("warnings") or [])
                if page_md.strip():
                    chunks.append(f"\n---\n<!-- Page {page_no} -->\n\n{page_md.strip()}" if page_breaks and chunks else page_md.strip())
                continue

            page = doc[idx]
            raw_text = page.get_text("text").strip()
            is_scanned = len(raw_text) < 30 and bool(page.get_images(full=True))
            p_warns, p_ocr, p_eng, p_conf = [], False, "", None
            if ocr_mode == "force" or (ocr_mode == "auto" and is_scanned):
                if progress_cb:
                    progress_cb(10 + int(done_new * 72 / total_new), f"OCR Page {page_no}/{p_end}")
                ocr_text, eng_name, conf, err = _ocr_page(page, page_no, opts, attach_dir, log)
                if ocr_text is not None:
                    page_md = ocr_text
                    if eng_name and not logged_ocr_eng:
                        log(f"Using OCR engine: {eng_name}")
                        logged_ocr_eng = True
                    if ocr_text.strip():
                        p_ocr = True
                        p_eng = eng_name or ""
                        ocr_pages += 1
                        ocr_engine_used = p_eng or ocr_engine_used
                        if conf is not None:
                            p_conf = conf
                            conf_scores.append(conf)
                            if conf < 75.0:
                                p_warns.append(f"Page {page_no}: low OCR confidence ({conf:.0f}%) — consider spot-checking.")
                else:
                    p_warns.append(f"Page {page_no}: scanned/image page could not be OCR'd ({err}).")
                    log(f"Page {page_no} OCR failed: {err}")
                    page_md = raw_text
            else:
                if is_scanned:
                    p_warns.append(f"Page {page_no}: appears to be scanned/image-only (OCR is off).")
                try:
                    page_md = _pdf_page_markdown(doc, idx, opts, attach_dir, img_name)
                except Exception as e:
                    p_warns.append(f"Page {page_no}: layout parser fallback ({e}).")
                    tbl_md = _extract_pdf_tables_md(page)
                    page_md = (raw_text + ("\n\n" + tbl_md if tbl_md else "")).strip()
            if not page_md.strip():
                if not is_scanned:
                    p_warns.append(f"Page {page_no}: no extractable text found.")
            else:
                chunks.append(f"\n---\n<!-- Page {page_no} -->\n\n{page_md.strip()}" if page_breaks and chunks else page_md.strip())
            warnings.extend(p_warns)
            if page_cache is not None:
                page_cache[page_no] = {"md": page_md, "ocr": p_ocr, "eng": p_eng, "conf": p_conf, "warnings": p_warns}
            done_new += 1
            if progress_cb:
                progress_cb(10 + int(done_new * 72 / total_new), f"Page {page_no}/{p_end}")

        if extract_imgs and os.path.isdir(attach_dir):
            for f in sorted(os.listdir(attach_dir)):
                if f.lower().endswith(IMG_EXTS):
                    image_map[f] = image_map[f.lower()] = f
                    img_count += 1
    md = f"\n\n{postprocess.PAGE_MARK}\n\n".join(c for c in chunks if c)
    if page_range and (p_start > 1 or p_end < total):
        md += f"\n\n*[Preview showing pages {p_start}–{p_end} of {total}]*\n"
    engine_label = f"PyMuPDF4LLM + {ocr_engine_used}" if ocr_pages else "PyMuPDF4LLM"
    avg_conf = (sum(conf_scores) / len(conf_scores)) if conf_scores else None
    conf_note = f", avg conf {avg_conf:.0f}%" if avg_conf is not None else ""
    log(f"PDF done: {len(indices)} pages ({ocr_pages} OCR'd{conf_note}), {img_count} images, {len(warnings)} warnings.")
    stats = {
        "format": "PDF", "engine": engine_label, "units": f"{len(indices)}/{total} pages",
        "total_units": total, "ocr_pages": ocr_pages, "ocr_avg_conf": avg_conf, "images": img_count,
    }
    return md, meta, image_map, stats, warnings


def convert_document(src_path, output_dir, opts, settings, log=print, progress_cb=None, cancel_ev=None, preview_range=None, selected_chapters=None, page_cache=None, preview=False):
    if cancel_ev and cancel_ev.is_set():
        raise InterruptedError("Cancelled by user")
    ext = os.path.splitext(src_path)[1].lower()
    if ext not in (".pdf", ".epub", ".mobi", ".azw", ".azw3"):
        raise ValueError(f"Unsupported format: {ext}")
    if selected_chapters is not None and not selected_chapters:
        raise ValueError(NO_CHAPTERS)
    info = inspect_file(src_path)
    meta_ov = opts.get("meta_override") or {}
    for k in ("title", "author", "published"):
        if (meta_ov.get(k) or "").strip():
            info[k] = meta_ov[k].strip()

    book_slug = postprocess.format_book_name(info, opts.get("filename_template", "{title}"), src_format=info["format"])
    group_mode, split = opts.get("group_folder", "auto"), bool(opts.get("split_chapters", False))
    use_book_dir = (group_mode == "always") or (group_mode == "auto" and (split or opts.get("claude_manifest") or opts.get("save_report")))
    target_dir = os.path.join(output_dir, book_slug) if use_book_dir else output_dir
    policy = opts.get("overwrite_policy", "suffix")
    single = os.path.join(target_dir, f"{book_slug}.md")
    if policy == "skip" and not split and not preview and os.path.exists(single):
        note = f"Skipped existing file (overwrite protection): {single}"
        log(note)
        return {
            "main_file": single, "files": [], "output_dir": target_dir, "attach_dir": "", "markdown": "", "report_md": "", "report_path": "",
            "manifest_path": "", "warnings": [note], "meta": info, "stats": {"format": info["format"], "output_files": 0}, "skipped": True,
            "detected_chapters": [],
        }
    made_dir = not os.path.isdir(target_dir)
    os.makedirs(target_dir, exist_ok=True)
    attach_base = opts.get("attachments_folder", "attachments").strip() or "attachments"
    attach_rel = f"{attach_base}/{book_slug}" if not use_book_dir else attach_base
    own_attach = False
    has_notes = any(f.lower().endswith(".md") for f in os.listdir(target_dir)) if use_book_dir else (
        os.path.exists(single) or os.path.exists(os.path.join(target_dir, f"00 - {book_slug} (Index).md")))
    if policy != "overwrite" and not preview and has_notes:           # an earlier conversion keeps its pictures: this one gets a new folder
        base_rel, n = attach_rel, 0
        while os.path.isdir(os.path.join(target_dir, attach_rel)) and os.listdir(os.path.join(target_dir, attach_rel)):
            n += 1
            attach_rel = f"{base_rel} ({n})"
        own_attach = not os.path.isdir(os.path.join(target_dir, attach_rel))
    attach_abs = os.path.join(target_dir, attach_rel)
    had_attach = os.path.isdir(attach_abs)
    if progress_cb:
        progress_cb(10, "Extracting content...")
    if ext == ".pdf":
        raw_md, meta, image_map, stats, warnings = _convert_pdf(src_path, opts, attach_abs, log, progress_cb=progress_cb, cancel_ev=cancel_ev, page_range=preview_range, page_cache=page_cache)
    elif ext == ".epub":
        raw_md, meta, image_map, stats, warnings = _convert_epub(src_path, opts, attach_abs, log, chapter_range=preview_range, progress_cb=progress_cb, cancel_ev=cancel_ev)
    else:
        raw_md, meta, image_map, stats, warnings = _convert_mobi(src_path, opts, settings, attach_abs, log, chapter_range=preview_range, progress_cb=progress_cb, cancel_ev=cancel_ev)
    if cancel_ev and cancel_ev.is_set():
        raise InterruptedError("Cancelled by user")

    for k in ("title", "author", "published"):
        if (meta_ov.get(k) or "").strip():
            meta[k] = meta_ov[k].strip()

    cover_rel = ""
    if opts.get("extract_cover", True) and opts.get("extract_images", True):
        cover_file = extract_cover_image(src_path, attach_abs)
        if not cover_file and os.path.isdir(attach_abs):
            cand = next((f for f in sorted(os.listdir(attach_abs)) if "cover" in f.lower() and f.lower().endswith(IMG_EXTS)), "")
            cover_file = cand
        if cover_file:
            image_map[cover_file] = cover_file
            cover_rel = f"{attach_rel}/{cover_file}".replace("\\", "/").lstrip("/")

    if opts.get("extract_images", True) and not preview:     # a preview keeps the originals: its saved pages point to them
        image_map = _optimize_extracted_images(attach_abs, image_map, opts)
        if cover_rel:
            cb = os.path.basename(cover_rel)
            new_cb = image_map.get(cb, image_map.get(cb.lower(), cb))
            cover_rel = f"{attach_rel}/{new_cb}".replace("\\", "/").lstrip("/")

    if progress_cb:
        progress_cb(85, "Formatting Obsidian Markdown...")
    cleaned = postprocess.clean_markdown(
        raw_md, is_pdf=(ext == ".pdf"), pdf_cleanup=bool(opts.get("pdf_cleanup", True)),
        obsidian_callouts=bool(opts.get("obsidian_callouts", True)) and opts.get("flavor") == "obsidian",
        auto_link_refs=bool(opts.get("auto_link_refs", False)),
    )
    cleaned = postprocess.apply_corrections(cleaned, (opts.get("corrections_file") or "").strip())
    body, referenced_images = postprocess.rewrite_images(cleaned, image_map, attach_rel, opts)
    frontmatter = postprocess.build_frontmatter(
        meta, src_path, cover_rel_path=cover_rel,
        custom_yaml=opts.get("custom_yaml", ""), custom_tags=opts.get("custom_tags", ""),
    ) if opts.get("include_frontmatter", True) else ""
    detected_chapters = postprocess.split_into_chapters(body, meta.get("title") or book_slug)
    chapters = []
    if selected_chapters is not None and detected_chapters:
        chapters = postprocess.split_into_chapters(body, meta.get("title") or book_slug, selected_chapters=selected_chapters)
        if not chapters:                                # never the whole book instead of none of it
            if not had_attach:                          # only what this run made; folders others use are not empty
                shutil.rmtree(attach_abs, ignore_errors=True)
                for folder in [os.path.dirname(attach_abs)] + ([target_dir] if made_dir else []):
                    if folder != target_dir or made_dir:
                        try:
                            os.rmdir(folder)                    # fails, rightly, when it is not empty
                        except OSError as _e:
                            errlog.log("core/engine.py:convert_document", _e)
            raise ValueError(NO_CHAPTERS)
    elif detected_chapters:
        chapters = detected_chapters
    elif selected_chapters is not None:
        warnings.append("Chapters were picked, but fewer than 2 chapter headings were found; the whole book was saved.")
    if selected_chapters is not None and chapters and not split:
        body = postprocess.join_chapters(chapters, detected_chapters)
    toc = postprocess.build_toc(body, flavor=opts.get("flavor", "obsidian")) if opts.get("include_toc", True) else ""

    cover_embed = ""
    if cover_rel and os.path.basename(cover_rel) not in body[:600]:
        if opts.get("flavor", "obsidian") == "obsidian" and opts.get("image_links", "wikilink") == "wikilink":
            cover_embed = f"![[{cover_rel}]]\n\n"
        else:
            cover_embed = f"![Cover]({cover_rel.replace(' ', '%20')})\n\n"

    final_single_md = frontmatter + cover_embed + toc + body
    written_files, skipped = [], False
    if split:
        if chapters:
            index_path, skip_idx = postprocess.resolve_output_path(os.path.join(target_dir, f"00 - {book_slug} (Index).md"), policy)
            places = [postprocess.resolve_output_path(os.path.join(target_dir, ch["filename"]), policy) for ch in chapters]
            for ch, (ch_path, _skip) in zip(chapters, places):      # "01 - Intro (1).md" when the first one is kept: the links say so too
                ch["filename"] = os.path.basename(ch_path)
            index_name = os.path.splitext(os.path.basename(index_path))[0]
            if not skip_idx:
                with open(index_path, "w", encoding="utf-8") as f:
                    f.write(postprocess.build_moc_index(meta.get("title") or book_slug, frontmatter + cover_embed, chapters))
                written_files.append(index_path)
            for i, ch in enumerate(chapters):
                ch_path, skip_ch = places[i]
                if skip_ch:
                    continue
                nav = []
                if i > 0:
                    nav.append(f"← [[{os.path.splitext(chapters[i - 1]['filename'])[0]}|Previous]]")
                nav.append(f"[[{index_name}|Index]]")
                if i + 1 < len(chapters):
                    nav.append(f"[[{os.path.splitext(chapters[i + 1]['filename'])[0]}|Next]] →")
                nav_bar = " · ".join(nav)
                with open(ch_path, "w", encoding="utf-8") as f:
                    f.write(f"{nav_bar}\n\n{ch['content']}\n---\n{nav_bar}\n")
                written_files.append(ch_path)
        else:
            warnings.append("Split by chapter requested, but fewer than 2 chapter headings were found; saved as single file.")
            split = False
    if not split:
        md_path, skipped = postprocess.resolve_output_path(os.path.join(target_dir, f"{book_slug}.md"), policy)
        if skipped:
            warnings.append(f"Skipped existing file (overwrite protection): {md_path}")
        else:
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(final_single_md)
            written_files.append(md_path)
    stats["output_files"] = len(written_files)
    report_md = postprocess.build_conversion_report(src_path, meta, stats, warnings)
    report_path = ""
    if opts.get("save_report", True) and not preview_range:
        report_path, keep = postprocess.resolve_output_path(os.path.join(target_dir, f"{book_slug}_conversion_report.md"), policy)
        if not keep:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(report_md)
    manifest_path = ""
    if opts.get("claude_manifest", False) and referenced_images and not preview_range:
        manifest_path, keep = postprocess.resolve_output_path(os.path.join(target_dir, f"{book_slug}_claude_image_tasks.md"), policy)
        if not keep:
            with open(manifest_path, "w", encoding="utf-8") as f:
                f.write(postprocess.build_claude_manifest(meta.get("title") or book_slug, body, referenced_images, attach_abs))
    if split and not written_files:
        skipped = True
        warnings.append(f"Skipped existing files (overwrite protection): {target_dir}")
    if own_attach and not written_files:                # every file was already there: no loose pictures left behind
        shutil.rmtree(attach_abs, ignore_errors=True)
    if progress_cb:
        progress_cb(100, "Done")
    return {
        "main_file": written_files[0] if written_files else "", "files": written_files,
        "output_dir": target_dir, "attach_dir": attach_abs, "markdown": final_single_md,
        "report_md": report_md, "report_path": report_path, "manifest_path": manifest_path,
        "warnings": warnings, "meta": meta, "stats": stats, "skipped": skipped,
        "detected_chapters": [{"index": c["index"], "title": c["title"]} for c in detected_chapters],
    }


def preview_document(src_path, opts, settings, preview_range=(1, 6), log=lambda *_: None, progress_cb=None, cancel_ev=None, page_cache=None, reuse_dir=None):
    os.makedirs(paths.PREVIEW_CACHE, exist_ok=True)
    tmp_out = reuse_dir if (reuse_dir and os.path.isdir(reuse_dir)) else tempfile.mkdtemp(prefix="preview_", dir=paths.PREVIEW_CACHE)
    res = convert_document(
        src_path, tmp_out, opts, settings, log=log, progress_cb=progress_cb,
        cancel_ev=cancel_ev, preview_range=preview_range, page_cache=page_cache, preview=True,
    )
    res["temp_dir"] = tmp_out
    res["trimmed"] = _trim_preview_images(res, os.path.join(tmp_out, "_trim"), cancel_ev)
    return res


def _trim_preview_images(res, trim_dir, cancel_ev=None):
    """White borders cut for the preview only. {picture path: (path to show, width, height, real width, real height)}"""
    out, attach = {}, res.get("attach_dir", "")
    if not os.path.isdir(attach):
        return out
    from PIL import Image, ImageChops
    os.makedirs(trim_dir, exist_ok=True)
    for fn in os.listdir(attach):
        if cancel_ev and cancel_ev.is_set():
            break
        src = os.path.join(attach, fn)
        md = res.get("markdown", "")
        if not fn.lower().endswith(IMG_EXTS) or (fn not in md and fn.replace(" ", "%20") not in md):
            continue
        try:
            with Image.open(src) as im:
                iw, ih = im.width, im.height
                show, w, h = src, iw, ih
                if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                    rgba = im.convert("RGBA")
                    rgb = Image.alpha_composite(Image.new("RGBA", rgba.size, (255, 255, 255, 255)), rgba).convert("RGB")
                else:
                    rgb = im.convert("RGB")
            diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, (255, 255, 255))).convert("L")
            bbox = diff.point(lambda v: 255 if v > 12 else 0).getbbox()
            if bbox and (bbox[3] - bbox[1]) < ih - 16:
                pad = 6
                cut = rgb.crop((max(0, bbox[0] - pad), max(0, bbox[1] - pad), min(iw, bbox[2] + pad), min(ih, bbox[3] + pad)))
                show, w, h = os.path.join(trim_dir, fn + ".png"), cut.width, cut.height
                cut.save(show, "PNG")
            out[os.path.normcase(src)] = (show, w, h, iw, ih)
        except Exception as _e:
            errlog.log("core/engine.py:_trim_preview_images", _e)
    return out


class ConvertWorker(QThread):
    progress = Signal(str, int, str)
    log_msg = Signal(str, str)
    finished_ok = Signal(str, dict)
    failed = Signal(str, str)
    cancelled = Signal(str)

    def __init__(self, item_id, src_path, output_dir, opts, settings, selected_chapters=None):
        super().__init__()
        self.item_id, self.src_path, self.output_dir = item_id, src_path, output_dir
        self.opts, self.settings, self.selected_chapters = opts, settings, selected_chapters
        self.cancel_ev = threading.Event()

    def stop(self):
        self.cancel_ev.set()

    def run(self):
        try:
            res = convert_document(
                self.src_path, self.output_dir, self.opts, self.settings,
                log=lambda m: self.log_msg.emit(self.item_id, m),
                progress_cb=lambda pct, msg: self.progress.emit(self.item_id, pct, msg),
                cancel_ev=self.cancel_ev, selected_chapters=self.selected_chapters,
            )
            self.finished_ok.emit(self.item_id, res)
        except InterruptedError:
            self.cancelled.emit(self.item_id)
        except Exception as e:
            self.failed.emit(self.item_id, str(e))
