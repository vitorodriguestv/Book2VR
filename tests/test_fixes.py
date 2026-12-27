"""Tests for the problems found in the review of 23/12/2026. No network, own temp folder, never the real data.
Run: .venv\\Scripts\\python.exe tests\\test_fixes.py"""
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import warnings
import zipfile

warnings.filterwarnings("ignore")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
TMP = tempfile.mkdtemp(prefix="book2vr test-")          # a space on purpose
os.environ["KIT_PREFS"] = TMP                           # the window's own settings file: never the real one
from Book2VR.core import paths  # noqa: E402

paths.CACHE = os.path.join(TMP, "cache")
paths.PREVIEW_CACHE = os.path.join(TMP, "cache", "previews")
paths.LOGS = os.path.join(TMP, "logs")
paths.DB_PATH = os.path.join(TMP, "t.db")
from Book2VR.core import errlog  # noqa: E402

for _n in ("_DIR", "_FILE"):
    if hasattr(errlog, _n):
        setattr(errlog, _n, paths.LOGS if _n == "_DIR" else os.path.join(paths.LOGS, "silent-errors.log"))
from PIL import Image  # noqa: E402
from PySide6.QtCore import QThread, QUrl  # noqa: E402
from PySide6.QtGui import QTextDocument  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from Book2VR.core import db, engine, postprocess as pp, updater  # noqa: E402
from Book2VR.ui import main_window as mw, settings_dialog as sd  # noqa: E402

os.makedirs(paths.PREVIEW_CACHE, exist_ok=True)
db.AppDatabase.__init__.__defaults__ = (paths.DB_PATH,)
app = QApplication([])
mw.MainWindow._startup = lambda self: None
_load_reader = mw.SumatraPreviewWidget.load_file
mw.SumatraPreviewWidget.load_file = lambda self, p: None
_notify = updater.notify
updater.notify = lambda *a: None
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)


def pump(until, secs=30):
    end = time.time() + secs
    while time.time() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


def png(colour, size=(120, 90)):
    b = io.BytesIO()
    Image.new("RGB", size, colour).save(b, "PNG")
    return b.getvalue()


def make_pdf(name="a book (1).pdf", pages=5):
    import fitz
    path = os.path.join(TMP, name)
    noise = io.BytesIO()
    Image.effect_noise((200, 200), 80).convert("RGB").save(noise, "PNG")
    doc = fitz.open()
    for n in range(pages):
        p = doc.new_page()
        p.insert_text((60, 40), "The Running Header")
        for i in range(10):
            p.insert_text((60, 90 + 14 * i), f"Line {i} of page {n} is a normal sentence of the book.")
        p.insert_image(fitz.Rect(60, 280, 300, 520), stream=noise.getvalue())
    doc.save(path)
    return path


def make_epub():
    path = os.path.join(TMP, "two figs.epub")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="O/c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("O/c.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="i"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Two Figs</dc:title><dc:creator>A B</dc:creator><dc:identifier id="i">1</dc:identifier><dc:language>en</dc:language></metadata><manifest><item id="a" href="c1/a.xhtml" media-type="application/xhtml+xml"/><item id="b" href="c2/b.xhtml" media-type="application/xhtml+xml"/><item id="p" href="c1/fig 1.png" media-type="image/png"/><item id="q" href="c2/fig 1.png" media-type="image/png"/></manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
        for n, c in ((1, "red"), (2, "blue")):
            z.writestr(f"O/c{n}/{'ab'[n - 1]}.xhtml", f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body><h1>Chapter {n}</h1><p>Text {n}</p><p><img src="fig%201.png" alt="Picture {n}"/></p></body></html>')
            z.writestr(f"O/c{n}/fig 1.png", png(c))
    return path


def opts(**kw):
    o = copy.deepcopy(db.DEFAULT_OPTIONS)
    o.update({"ocr_mode": "off", "group_folder": "always"}, **kw)
    return o


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def test_notify_command_has_no_title():
    seen, real = {}, subprocess.Popen
    updater.subprocess.Popen = lambda a, **k: seen.update(a=a, k=k)
    try:
        _notify("Book2VR", "x\u2019); calc; '")
    finally:
        updater.subprocess.Popen = real
    assert "calc" not in " ".join(seen["a"]) and "calc" in seen["k"]["env"]["BOOK2VR_MSG"]


def test_reader_needs_a_real_window():
    from Book2VR.ui import widgets
    started, real, where = [], subprocess.Popen, updater.sumatra_path
    widgets.subprocess.Popen = lambda *a, **k: started.append(a)     # a stand-in: nothing may really start
    updater.sumatra_path = lambda: "SumatraPDF.exe"
    try:
        reader = widgets.SumatraPreviewWidget()
        _load_reader(reader, make_pdf("reader.pdf", pages=1))        # offscreen here: there is no window
    finally:
        widgets.subprocess.Popen, updater.sumatra_path = real, where
    assert not started and reader._proc is None, started
    assert not widgets.is_real_window(0)


def test_only_https_and_own_temp_names():
    for bad in ("http://example.invalid/a.zip", "file:///C:/Windows/win.ini"):
        try:
            updater.download(bad, os.path.join(TMP, "x"))
        except ValueError:
            continue
        raise AssertionError(bad)
    t = updater._temp_file(".zip")
    assert os.path.basename(t).startswith("book2vr_")
    os.remove(t)


def test_two_downloads_same_file():
    body = os.urandom(900_000)

    class R(io.BytesIO):
        headers = {"Content-Length": str(len(body))}
        def geturl(self): return "https://x.invalid/a"
        def read(self, n=-1):
            time.sleep(0.01)
            return super().read(n)
    real = updater.urllib.request.urlopen
    updater.urllib.request.urlopen = lambda *a, **k: R(body)
    dest, bad = os.path.join(TMP, "dl", "m.onnx"), []

    def go():
        try:
            updater.download("https://x.invalid/a", dest)
        except Exception as e:
            bad.append(e)
    try:
        ts = [threading.Thread(target=go) for _ in range(3)]
        [t.start() for t in ts]; [t.join() for t in ts]
    finally:
        updater.urllib.request.urlopen = real
    assert open(dest, "rb").read() == body and os.listdir(os.path.dirname(dest)) == ["m.onnx"] and not bad, bad


def test_closing_stops_the_tool_setup():
    asked = []
    real, real_run = updater.urllib.request.urlopen, updater.subprocess.Popen
    updater.urllib.request.urlopen = lambda *a, **k: (asked.append(1), updater.CANCEL.set(), 1 / 0)
    updater.subprocess.Popen = lambda *a, **k: asked.append("installer")
    s = {}
    try:
        for f in (lambda: updater.ensure_all_tools(s, [], lambda m: None, force=True),
                  lambda: updater.ensure_sumatra(lambda m: None, force=True),
                  lambda: updater.ensure_rapidocr(lambda m: None, force=True)):
            n = len(asked)
            try:
                f()
            except (InterruptedError, ZeroDivisionError):
                assert len(asked) <= n + 1 and "installer" not in asked
                continue
            raise AssertionError("went on after closing")
    finally:
        updater.urllib.request.urlopen, updater.subprocess.Popen = real, real_run
        updater.CANCEL.clear()
    assert not s


def test_page_breaks_do_not_hide_the_header():
    page = "The Header\n\nBody {n}\n\nmore {n}\n\nend {n}\n\nlast {n}"
    parts = [("" if n == 1 else f"\n---\n<!-- Page {n} -->\n\n") + page.replace("{n}", str(n)) for n in range(1, 7)]
    out = pp.clean_markdown(f"\n\n{pp.PAGE_MARK}\n\n".join(parts), is_pdf=True)
    assert "The Header" not in out and "<!-- Page 4 -->" in out and "Body 4" in out


def test_embedded_example_in_the_text():
    import pymupdf4llm
    css = "background: url(data:image/png;base64,iVBORw0KGgo=) and ![x](data:image/png;base64,abc)"
    pic = f"![p](data:image/png;base64,{engine.base64.b64encode(png('red')).decode()})"
    d = os.path.join(TMP, "emb"); os.makedirs(d)
    real = pymupdf4llm.to_markdown
    try:
        pymupdf4llm.to_markdown = lambda doc, pages=None, write_images=0, embed_images=0, image_format="", dpi=0, show_progress=0: css + pic
        assert engine._pdf_page_markdown(None, 0, {"extract_images": False, "ocr_mode": "off"}, os.path.join(d, "none"), "b") == css + pic
        assert engine._pdf_page_markdown(None, 0, {"ocr_mode": "off"}, d, "b") == css + "![p](b-0001-01.png)"
    finally:
        pymupdf4llm.to_markdown = real
    assert os.listdir(d) == ["b-0001-01.png"]


def test_file_names():
    s = pp.sanitize_filename
    assert s("CON") == "_CON" and s("aux.txt") == "_aux.txt" and s("Console") == "Console"
    assert s("a" * 119 + " . b") == "a" * 119 and s("Title. ") == "Title" and s("...") == s("")


def test_image_links():
    m = {"my fig (1).png": "my fig (1).png", "b.png": "b.png"}
    out, refs = pp.rewrite_images('![One](<img/my fig (1).png>) ![Two](img/my fig (1).png "T") ![](b.png){width=3}', m, "attachments", opts())
    assert len(refs) == 3 and "](" not in out and "{width" not in out, out


def test_cleanup_keeps_text():
    page = "The Header\n\nBody {n}\n\nYes.\n\nmore {n}\n\nend {n}\n\nlast {n}\n\n```\nx = 1\n12\n```\n\nafter {n}\n\ntail {n}\n\n{n}"
    out = pp.clean_markdown(f"\n\n{pp.PAGE_MARK}\n\n".join(page.replace("{n}", str(n)) for n in range(1, 7)), is_pdf=True)
    assert "The Header" not in out and out.count("Yes.") == 6 and out.count("```") == 12 and out.count("x = 1\n12") == 6
    assert pp.PAGE_MARK not in out and "\n3\n" not in out
    code = "```\na\n```\n\n```\nb\n```\n\n```\nc\n```\n"
    assert pp.clean_markdown(code, is_pdf=True) == code


def pdf(*pages):
    return pp.clean_markdown(f"\n\n{pp.PAGE_MARK}\n\n".join(pages), is_pdf=True)


def test_paragraph_cut_by_the_page():
    a = "The company sold its first machine in the spring. Nobody had expected that the"
    assert pdf(a, "price would hold.\n\nNext one.") == f"{a} price would hold.\n\nNext one.\n"
    assert pdf(a, "CEO of the bank would come.") == f"{a} CEO of the bank would come.\n"
    assert pdf(a + " rest of it was found by _inter-_", "_national_ experts.").endswith("found by _international_ experts.\n")
    out = pdf(a + "\n\n![](x.png)\n\n**Fig. 4.2** The first machine", "price would hold.")
    assert out == f"{a} price would hold.\n\n![](x.png)\n\n**Fig. 4.2** The first machine\n", out
    end = "It was sold in the spring. " * 7 + "The buyers were mostly small workshops and family firms"
    assert pdf(end, "Another firm then bought four more of them, and by the summer the shelves were empty.").count("\n\n") == 0


def test_paragraphs_that_must_stay_apart():
    a = "The company sold its first machine in the spring, before the others could"
    for b in ("# react to it", "- Apples are sold", "a) first point", "| a | b |", "```\nreact()\n```", "> react", "www.site.pt", "1. first"):
        assert f"{a}\n\n{b}" in pdf(a + "\n\n" + b), b
    assert "Contents\n\napples" in pdf("Contents\n\napples")
    assert "could.\n\nreact" in pdf(a + ".\n\nreact")
    items = "- the price of the machine in the first of the years\n\n- the price of the paper in the second"
    assert items in pdf(items)


def test_headers_with_the_page_number():
    pages = [f"**{n}     J. Writer**\n\nText of page {n} is here.\n\nMore words {n}.\n\nLast {n}." for n in range(14, 20)]
    pages[3] = "Chapter opening text.\n\nMore.\n\nLast.\n\n**17**"
    out = pdf(*pages)
    assert "J. Writer" not in out and "17" not in out and "Text of page 18 is here." in out
    chapters = [f"Chapter {n}\n\nText {n * 7}.\n\nMore.\n\nWords {n}." if n % 2 else "Only text.\n\nMore of it." for n in range(1, 9)]
    assert pdf(*chapters).count("Chapter") == 4


def test_columns_keep_every_line():
    lines = [{"x0": x, "x1": x + 440, "y0": 100 + i * 20, "y1": 115 + i * 20, "text": f"{x}-{i}"} for x in (40, 520) for i in range(8)]
    lines += [{"x0": 470, "x1": 530, "y0": 300, "y1": 315, "text": "mid"}, {"x0": 440, "x1": 540, "y0": 330, "y1": 345, "text": "mid2"}]
    got = [l["text"] for l in engine._sort_lines_reading_order(list(lines), 1000)]
    assert sorted(got) == sorted(l["text"] for l in lines), got


def test_pdf_pictures_in_a_folder_with_spaces():
    out = os.path.join(TMP, "out one")
    r = engine.convert_document(make_pdf(), out, opts(), {}, log=lambda *_: None)
    pics = [f for f in os.listdir(r["attach_dir"]) if f != "cover.png"]
    assert len(pics) == 5 and not [w for w in r["warnings"] if "fallback" in w], (pics, r["warnings"])
    t = read(r["main_file"])
    assert all(p in t for p in pics) and "base64" not in t and "The Running Header" not in t and "Line 3 of page 4" in t


def test_epub_same_picture_name():
    out = os.path.join(TMP, "out epub")
    r = engine.convert_document(make_epub(), out, opts(extract_cover=False), {}, log=lambda *_: None)
    t = read(r["main_file"])
    pics = [f for f in os.listdir(r["attach_dir"])]
    assert len(pics) == 2 and all(p in t for p in pics), (pics, t)
    first = t[t.index("# Chapter 1"):t.index("# Chapter 2")] if "# Chapter 1" in t else t
    red = next(p for p in pics if Image.open(os.path.join(r["attach_dir"], p)).convert("RGB").getpixel((5, 5))[0] > 200)
    assert red in first, first


def test_policies():
    src, out = make_epub(), os.path.join(TMP, "out pol")
    a = engine.convert_document(src, out, opts(extract_cover=False), {}, log=lambda *_: None)
    keep = os.path.join(a["attach_dir"], os.listdir(a["attach_dir"])[0])
    with open(keep, "wb") as f:
        f.write(png("green"))
    before = {p: open(p, "rb").read() for p in (keep, a["main_file"], a["report_path"])}
    s = engine.convert_document(src, out, opts(extract_cover=False, overwrite_policy="skip"), {}, log=lambda *_: None)
    assert s["skipped"] and s["main_file"] == a["main_file"]
    b = engine.convert_document(src, out, opts(extract_cover=False, image_format="webp"), {}, log=lambda *_: None)
    assert b["main_file"] != a["main_file"] and b["attach_dir"] != a["attach_dir"]
    assert os.path.basename(b["attach_dir"]) in read(b["main_file"])
    assert all(open(p, "rb").read() == v for p, v in before.items())
    x = engine.convert_document(src, out + "2", opts(extract_cover=False, split_chapters=True, overwrite_policy="skip"), {}, log=lambda *_: None)
    n = sorted(os.listdir(x["output_dir"]))
    y = engine.convert_document(src, out + "2", opts(extract_cover=False, split_chapters=True, overwrite_policy="skip"), {}, log=lambda *_: None)
    assert not x["skipped"] and y["skipped"] and sorted(os.listdir(x["output_dir"])) == n


def test_split_book_keeps_its_pictures():
    src, out = make_epub(), os.path.join(TMP, "out split")
    o = dict(extract_cover=False, split_chapters=True, group_folder="never")
    a = engine.convert_document(src, out, opts(**o), {}, log=lambda *_: None)
    pics = {p: open(os.path.join(a["attach_dir"], p), "rb").read() for p in os.listdir(a["attach_dir"])}
    b = engine.convert_document(src, out, opts(**o, image_format="webp"), {}, log=lambda *_: None)
    assert pics and b["attach_dir"] != a["attach_dir"]
    assert pics == {p: open(os.path.join(a["attach_dir"], p), "rb").read() for p in os.listdir(a["attach_dir"])}


def test_second_split_links_to_its_own_files():
    src, out = make_epub(), os.path.join(TMP, "out split twice")
    o = opts(extract_cover=False, split_chapters=True)
    engine.convert_document(src, out, o, {}, log=lambda *_: None)
    b = engine.convert_document(src, out, o, {}, log=lambda *_: None)
    names = [os.path.splitext(os.path.basename(p))[0] for p in b["files"]]
    assert all(n.endswith("(1)") for n in names), names
    index, one, two = (read(p) for p in b["files"][:3])
    assert f"[[{names[1]}|" in index and f"[[{names[0]}|Index]]" in one and f"[[{names[1]}|Previous]]" in two


def test_picture_files_never_collide():
    d = os.path.join(TMP, "optim"); os.makedirs(d)
    for name, colour in (("fig.png", "red"), ("fig.gif.png", "green")):
        open(os.path.join(d, name), "wb").write(png(colour))
    Image.new("RGB", (120, 90), "blue").save(os.path.join(d, "fig.JPG"), "JPEG")
    Image.new("RGBA", (120, 90), (0, 0, 0, 0)).save(os.path.join(d, "clear.png"))
    m = engine._optimize_extracted_images(d, {n: n for n in os.listdir(d)}, {"image_format": "jpg"})
    at = lambda n: Image.open(os.path.join(d, m[n])).convert("RGB").getpixel((5, 5))  # noqa: E731
    assert at("fig.png")[0] > 200 and at("fig.JPG")[2] > 200 and at("clear.png")[0] > 200, m
    before = open(os.path.join(d, "fig.JPG"), "rb").read()
    engine._optimize_extracted_images(d, {}, {"image_format": "original", "image_max_width": 500})
    assert open(os.path.join(d, "fig.JPG"), "rb").read() == before      # narrow enough: not saved again


def test_tables_formulas_and_far_pictures():
    t = pp.clean_markdown("| a | b |\n| --- | --- |\n| one<br>two | 3 |\n\nx<br>y\n\n$$\na \\\\\nb\n$$\n\nend\\\nnext\n", is_pdf=True)
    assert "| one<br>two | 3 |" in t and "x\ny" in t and "a \\\\\nb" in t and "end\nnext" in t, t
    out, used = pp.rewrite_images("![A](https://example.com/p/a.png) ![B](b.png)", {}, "att", {"flavor": "obsidian"})
    assert "![A](https://example.com/p/a.png)" in out and "![[att/b.png]]" in out and len(used) == 1, out
    assert 'title: "A \\\\ B"' in pp.build_frontmatter({"title": "A \\ B"}, "x.pdf")


def test_pandoc_words_and_tool_check():
    seen = {}
    run, engine._run_cancellable = engine._run_cancellable, lambda cmd, **k: (seen.update(cmd=cmd), (0, b"", b""))[1]
    try:
        engine._run_pandoc(make_epub(), None, opts(extra_pandoc_args='--lua-filter=C:\\a\\b.lua --metadata "x=1 2"'), lambda *_: None)
    finally:
        engine._run_cancellable = run
    assert seen["cmd"][-3:] == ["--lua-filter=C:\\a\\b.lua", "--metadata", "x=1 2"], seen
    done, names, kept = [], ("ensure_pandoc", "ensure_sumatra", "ensure_rapidocr", "ensure_latin_ocr_models"), {}
    updater.CANCEL.clear()
    for n in names:
        kept[n] = getattr(updater, n)
        setattr(updater, n, lambda *a, _n=n, **k: done.append(_n))

    def offline(*a, **k):
        raise OSError("no internet")
    updater.ensure_pandoc = offline
    s = {}
    try:
        updater.ensure_all_tools(s, "eng", lambda *_: None)
    finally:
        for n in names:
            setattr(updater, n, kept[n])
    assert done == list(names[1:]) and not s


def test_trim_finds_names_with_spaces():
    d = os.path.join(TMP, "trim"); os.makedirs(d)
    open(os.path.join(d, "fig 1.png"), "wb").write(png("red"))
    got = engine._trim_preview_images({"attach_dir": d, "markdown": "![](attachments/fig%201.png)"}, os.path.join(TMP, "trim out"))
    assert len(got) == 1


def test_queue_saved_whole():
    d = db.AppDatabase(os.path.join(TMP, "q.db"))
    it = {"id": "1", "path": "a.pdf", "title": "a", "format": "PDF", "status": "done", "output_dir": "O", "result_dir": "O/a"}
    d.save_queue([it])
    try:
        d.save_queue([dict(it, id="2"), {"id": "3"}])
    except KeyError:
        pass
    d.set_kv("x", 1)
    got = d.load_queue()
    d.close()
    assert [g["id"] for g in got] == ["1"] and got[0]["output_dir"] == "O" and got[0]["result_dir"] == "O/a"
    db.AppDatabase(os.path.join(TMP, "q.db")).close()       # opening again changes nothing


def test_backup_import():
    w = mw.MainWindow()
    dlg = sd.SettingsDialog(w.settings, w.db, w)
    dlg.backup_imported.connect(w._on_backup_imported)
    b = os.path.join(TMP, "b.json")
    json.dump({"settings": {"parallel": 7, "output_dir": "Z:/new"}, "presets": {"Mine": {"flavor": "gfm"}}}, open(b, "w"))
    sd.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (b, ""))
    fn = next(getattr(dlg, n) for n in dir(dlg) if "import" in n.lower() and callable(getattr(dlg, n)) and n != "backup_imported")
    fn()
    assert w.settings["parallel"] == 7 and "Mine" in w.presets
    w.shutdown(confirm=False)
    d = db.AppDatabase()
    assert d.load_settings()["parallel"] == 7 and d.load_settings()["output_dir"] == "Z:/new"
    d.close()


def test_preview_stays_in_its_folder():
    w = mw.MainWindow()
    secret = os.path.join(TMP, "secret.png")
    open(secret, "wb").write(png("red"))
    att = os.path.join(TMP, "att"); os.makedirs(att)
    open(os.path.join(att, "ok.png"), "wb").write(png("blue"))
    html, _ = w._build_obsidian_preview_html(f"![[{secret}]]\n\n![x](<{secret}>)\n\n![[attachments/ok.png]]\n\n![y](<attachments/ok.png>)", att)
    assert html.count("<img") == 2 and "secret.png" in html and html.count("Missing image") == 2 and "ok.png" in html
    b = w.obs_browser
    b.set_folder(att)
    kind = QTextDocument.ResourceType.ImageResource.value
    assert b.loadResource(kind, QUrl.fromLocalFile(secret)) is None
    css = os.path.join(att, "a.css"); open(css, "w").write("p{}")
    assert b.loadResource(QTextDocument.ResourceType.StyleSheetResource.value, QUrl.fromLocalFile(css)) is None
    assert b.loadResource(kind, QUrl("//server/share/a.png")) is None and b.loadResource(kind, QUrl("https://x.invalid/a.png")) is None
    assert b.loadResource(kind, QUrl.fromLocalFile(os.path.join(att, "ok.png"))) is not None
    w.shutdown(confirm=False)


def test_preview_convert_retry_close():
    w = mw.MainWindow()
    src = make_pdf("live.pdf", 3)
    w.settings["output_dir"] = os.path.join(TMP, "live out")
    w.settings["queue_paused"] = False
    w._load_options_into_ui(opts())
    w._current_preview_path = src
    w.run_preview()
    w.run_preview()                                   # the first one is cancelled and must not disturb the second
    assert pump(lambda: w._preview_data and not w._threads), w.prev_status.text()
    att = w._preview_data["attach_dir"]
    assert w._preview_data["trimmed"] and not [f for f in os.listdir(att) if "trim" in f] and len(w._preview_page_cache) == 3
    w.items = [w.new_item(src, opts())]
    w.schedule()
    assert pump(lambda: w.items[0]["status"] in ("done", "error"), 60) and w.items[0]["status"] == "done", w.items[0]["msg"]
    it = w.items[0]
    first = it["result_dir"]
    assert it["output_dir"] == w.settings["output_dir"] and w.history[0]["output_dir"] == first
    it["status"] = "queued"
    w.schedule()
    assert pump(lambda: it["status"] == "done", 60) and it["result_dir"] == first, it["result_dir"]
    it["status"] = "queued"
    w.schedule()
    w.run_preview()
    assert w.shutdown(confirm=False)
    assert not [t for t in w._threads if isinstance(t, QThread) and t.isRunning()] or mw._LEFT_RUNNING
    pump(lambda: False, 0.3)                          # late signals must not touch the closed database
    d = db.AppDatabase()
    assert d.load_queue()[0]["status"] == "queued"
    d.close()


def scanned(boxes):
    """One scanned page whose reader "sees" these invented lines: (x0, y0, text, width)."""
    import fitz
    found = [([[x, y], [x + w, y], [x + w, y + 30], [x, y + 30]], t, 0.99) for x, y, t, w in boxes]
    real, engine._get_rapidocr = engine._get_rapidocr, lambda log=None: (lambda img: (found, 0), True)
    try:
        with fitz.open() as doc:
            md, _, _, err = engine._ocr_page_with_rapidocr(doc.new_page(), 1, os.path.join(TMP, "ocr"), {"ocr_preprocess": False}, lambda *_: None)
    finally:
        engine._get_rapidocr = real
    assert err is None, err
    return md.split("\n\n")


def test_scanned_columns_are_read_one_after_the_other():
    # the page is 1736 points of picture wide: left column at 100, right column at 950
    boxes = []
    for i, y in enumerate((300, 500, 700, 900)):
        boxes += [(100, y, f"Left {i}.", 600), (950, y + 20, f"Right {i}.", 600)]
    got = scanned(boxes)
    assert got == [f"Left {i}." for i in range(4)] + [f"Right {i}." for i in range(4)], got
    # a heading across the page splits it: both columns above, the heading, both columns below
    boxes += [(200, 1100, "A wide heading", 1300)]
    for i, y in enumerate((1300, 1500, 1700, 1900), start=4):
        boxes += [(100, y, f"Left {i}.", 600), (950, y, f"Right {i}.", 600)]
    got = scanned(boxes)
    want = ([f"Left {i}." for i in range(4)] + [f"Right {i}." for i in range(4)] + ["A wide heading"]
            + [f"Left {i}." for i in range(4, 8)] + [f"Right {i}." for i in range(4, 8)])
    assert got == want, got
    # a sentence that runs from the foot of one column to the top of the next stays one paragraph
    boxes = [(100, y, t, 600) for y, t in ((300, "One."), (500, "Two."), (700, "Three."), (900, "The sentence goes"))]
    boxes += [(950, y, t, 600) for y, t in ((300, "on over here."), (500, "Five."), (700, "Six."), (900, "Seven."))]
    got = scanned(boxes)
    assert got[3] == "The sentence goes on over here." and got[0] == "One." and got[-1] == "Seven.", got


def test_page_reader_installs_the_pinned_version():
    seen, state = [], {"there": False}

    def pip(args, timeout):
        seen.append(args)
        state["there"] = True
        return 0
    real = updater._run_tool, updater.rapidocr_available
    updater._run_tool, updater.rapidocr_available = pip, lambda: state["there"]
    try:
        assert updater.ensure_rapidocr(lambda m: None) is True
    finally:
        updater._run_tool, updater.rapidocr_available = real
    assert {"--no-deps", "--ignore-requires-python", "rapidocr-onnxruntime==1.4.4"} <= set(seen[0]), seen
    with open(os.path.join(paths.APP, "Setup.bat"), encoding="utf-8") as f:
        assert "rapidocr-onnxruntime==1.4.4" in f.read()          # the two installers ask for the same one


def test_pandoc_is_updated_when_there_is_a_new_one():
    folder, asked, loaded = os.path.join(TMP, "pandoc bin"), [], []
    os.makedirs(folder, exist_ok=True)
    exe = os.path.join(folder, paths.exe("pandoc"))
    with open(exe, "wb") as f:
        f.write(b"old")

    def release(url, *a, **k):
        asked.append(url)
        return {"tag_name": "9.9", "assets": [{"name": "pandoc-9.9-windows-x86_64.zip", "browser_download_url": "https://x.invalid/p.zip"}]}

    def fetch(url, dest, *a, **k):
        loaded.append(url)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("pandoc-9.9/pandoc.exe", b"new")
    real = paths.BIN, updater._get_json, updater.download
    paths.BIN, updater._get_json, updater.download = folder, release, fetch
    try:
        s = {"pandoc_tag": "9.9"}
        assert updater.ensure_pandoc(s, lambda m: None) is False and asked and not loaded      # same version: no download
        asked.clear()
        assert updater.ensure_pandoc({"update_check_mode": "manual"}, lambda m: None) is False and not asked
        s = {"pandoc_tag": "9.8"}
        assert updater.ensure_pandoc(s, lambda m: None) is True and s["pandoc_tag"] == "9.9" and loaded
        assert read(exe) == "new"
    finally:
        paths.BIN, updater._get_json, updater.download = real


def chapter_book(folder, chosen, **o):
    """A book of invented chapters, converted with these chapters picked."""
    text = "Opening words.\n\n# Alpha\n\nalpha text\n\n# Beta\n\nbeta text\n\n# Gamma\n\ngamma text\n"
    real = engine._convert_epub
    engine._convert_epub = lambda *a, **k: (text, {"title": "Chapters"}, {}, {"format": "EPUB"}, [])
    try:
        return engine.convert_document(make_epub(), os.path.join(TMP, folder), opts(extract_cover=False, **o), {},
                                       log=lambda *_: None, selected_chapters=chosen)
    finally:
        engine._convert_epub = real


def test_left_out_chapters_stay_out_of_a_one_file_book():
    r = chapter_book("picked", [{"index": 1, "title": "Alpha"}, {"index": 3, "title": "Third one"}])
    note = read(r["main_file"])
    assert "alpha text" in note and "gamma text" in note and "# Third one" in note, note
    assert not any(x in note for x in ("beta", "Beta", "Opening words", "# Gamma")), note
    assert [c["index"] for c in r["detected_chapters"]] == [0, 1, 2, 3]          # the list to pick from stays whole
    whole = read(chapter_book("not picked", None)["main_file"])
    assert "Opening words" in whole and "beta text" in whole


def test_no_chapters_chosen_is_refused():
    for i, (chosen, split) in enumerate((([], False), ([], True), ([{"index": 9, "title": "gone"}], True), ([{"index": 9, "title": "gone"}], False))):
        try:
            chapter_book(f"none {i}", chosen, split_chapters=split)
            raise AssertionError(f"converted anyway: {chosen} split={split}")
        except ValueError as e:
            assert "chapter" in str(e).lower(), e
        left = [f for _, _, files in os.walk(os.path.join(TMP, f"none {i}")) for f in files if f.endswith(".md")]
        assert not left, left


def test_see_chapter_says_see_once():
    md = "# Chapter 3: Markets\n\nPlease see Chapter 3 now, veja capítulo 3 depois.\n\n# Chapter 4: Other\n\ntext\n"
    out = pp.auto_link_cross_references(md)
    assert "Please see [[#Chapter 3: Markets|Chapter 3]] now, veja [[#Chapter 3: Markets|capítulo 3]] depois." in out, out


def test_tests_never_read_the_real_window_settings():
    from Book2VR.ui import kitprefs
    used = kitprefs.Prefs(os.path.join(paths.APP, "data")).path
    assert used.startswith(TMP), used


if __name__ == "__main__":
    import traceback
    ok, tests = 0, [(n, f) for n, f in list(globals().items()) if n.startswith("test_")]
    for n, f in tests:
        t0 = time.time()
        try:
            f()
            ok += 1
            print(f"ok   {n} {time.time() - t0:.1f}s")
        except Exception:
            print(f"FAIL {n}")
            traceback.print_exc()
    print(f"{ok} of {len(tests)} passed")
    sys.stdout.flush()
    # Ends at once: a normal exit can crash while Windows unloads the OCR and PDF libraries, after every test is done.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0 if ok == len(tests) else 1)
