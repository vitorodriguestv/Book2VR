"""Obsidian Markdown post-processing for Book2VR."""
import collections
import datetime
import os
import re
import urllib.parse
from . import errlog

INVALID_FS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# Target: <in angle brackets>, or plain, with spaces and one pair of brackets inside allowed.
IMG_MD_RE = re.compile(r'!\[([^\]]*)\]\(\s*(<[^>\n]+>|(?:[^()\n"]|\([^()\n"]*\))+?)(?:\s+"([^"]*)")?\s*\)(?:\{[^}]*\})?')
PAGE_MARK = "\ue000page\ue000"      # between PDF pages while the text is cleaned; never written to a note
RESERVED_RE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?=\.|$)", re.I)
IMG_HTML_RE = re.compile(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\'][^>]*>', re.I)
ALT_ATTR_RE = re.compile(r'\balt=["\']([^"\']*)["\']', re.I)
HEADING_RE = re.compile(r'^(#{1,6})\s+(.+?)\s*$', re.MULTILINE)
PANDOC_ATTR_RE = re.compile(r'\s*\{[#.][^}]*\}')
PANDOC_FENCED_DIV_RE = re.compile(r'^:{3,}.*$\n?', re.MULTILINE)
HTML_WRAPPER_RE = re.compile(r'</?(?:span|div|section|article|header|footer|font|mbp:pagebreak)[^>]*>', re.I)
LIGATURES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "ft", "\ufb06": "st"}
GLUED_HEADING_RE = re.compile(
    r'^(#{1,6}\s+(?:PART|CHAPTER|SECTION|BOOK|UNIT|APPENDIX|CAP[ÍI]TULO|PARTE|SEC[ÇC][ÃA]O)\s+(?:[IVXLCDM]+|\d+))(?=[A-ZÁÉÍÓÚÀÂÊÔÃÕÇ])',
    re.MULTILINE,
)


def sanitize_filename(name, fallback="Untitled"):
    name = INVALID_FS_RE.sub("", str(name or ""))
    name = re.sub(r"\s+", " ", name).strip(" .")[:120].strip(" .")
    if RESERVED_RE.match(name):         # names Windows keeps for itself
        name = "_" + name
    return name or fallback


def format_book_name(meta, template="{title}", src_format=""):
    title = meta.get("title") or "Untitled"
    author = meta.get("author") or "Unknown"
    year = ""
    m = re.search(r"\b(19|20)\d{2}\b", str(meta.get("published") or ""))
    if m:
        year = m.group(0)
    today = datetime.date.today().strftime("%d-%m-%y")
    fmt = (src_format or meta.get("format") or "").upper()
    try:
        rendered = (template or "{title}").format(title=title, author=author, year=year, format=fmt, date=today)
    except Exception:
        rendered = title
    rendered = re.sub(r"^\s*[-_]\s*|\s*[-_]\s*$", "", rendered).strip()
    return sanitize_filename(rendered, fallback=sanitize_filename(title))


def resolve_output_path(path, policy="suffix"):
    if not os.path.exists(path):
        return path, False
    if policy == "overwrite":
        return path, False
    if policy == "skip":
        return path, True
    base, ext = os.path.splitext(path)
    idx = 1
    while True:
        cand = f"{base} ({idx}){ext}"
        if not os.path.exists(cand):
            return cand, False
        idx += 1


def cleanup_pdf_artifacts(md_text):
    text = md_text
    for lig, rep in LIGATURES.items():
        text = text.replace(lig, rep)
    text = re.sub(r"([a-zà-öø-ÿ])-\n([a-zà-öø-ÿ])", r"\1\2", text)
    # Headers and footers: the same short line at the top or bottom of 4 or more pages. The same words inside a page stay.
    pages = [p.split("\n") for p in text.split(PAGE_MARK)]
    edges, fenced = [], []
    for lines in pages:
        inside, code = False, set()
        for i, ln in enumerate(lines):
            mark = ln.lstrip().startswith(("```", "~~~"))
            if mark or inside:
                code.add(i)
            if mark:
                inside = not inside
        # The page-break lines we add ourselves are not part of the page.
        used = [i for i, ln in enumerate(lines) if ln.strip() and not re.fullmatch(r"---|<!--\s*Page\s+\d+\s*-->", ln.strip())]
        edges.append({
            i for i in used[:2] + used[-2:]
            if i not in code and 3 <= len(lines[i].strip()) <= 70 and not lines[i].strip().startswith(("#", "-", "*", ">", "|", "!"))
        })
        fenced.append(code)
    counts = collections.Counter(s for lines, e in zip(pages, edges) for s in {lines[i].strip() for i in e})
    repeated = {s for s, c in counts.items() if c >= 4}
    out = []
    for lines, e, code in zip(pages, edges, fenced):
        out.append("\n".join(
            ln for i, ln in enumerate(lines)
            if i in code or not (
                re.fullmatch(r"(?:[-–—]\s*)?(?:page\s+)?\d{1,4}(?:\s*[-–—])?", ln.strip(), re.I)
                or (i in e and ln.strip() in repeated)
            )
        ))
    return "".join(out)


def normalize_obsidian_callouts_and_footnotes(md_text):
    def _callout_repl(m):
        return f"> [!{m.group(1).lower()}]\n> {m.group(2).strip()}"
    text = re.sub(
        r"^(?:\*\*)?(Note|Tip|Warning|Important|Caution)(?:\*\*)?:\s+(.+)$",
        _callout_repl, md_text, flags=re.MULTILINE | re.IGNORECASE,
    )
    defs = set(re.findall(r"^\[\^?(\d+)\]:", text, re.MULTILINE))
    if defs:
        text = re.sub(r"^\[(\d+)\]:", r"[^\1]:", text, flags=re.MULTILINE)
        for num in defs:
            text = re.sub(rf"(?<!\[)\[{num}\](?!\(|:)", f"[^{num}]", text)
    # Also convert standalone superscript digits at end of sentence when footnote definitions exist
    sup_map = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
    if defs:
        def _sup_repl(m):
            n = m.group(1).translate(sup_map)
            return f"[^{n}]" if n in defs else m.group(0)
        text = re.sub(r"([⁰¹²³⁴⁵⁶⁷⁸⁹]+)", _sup_repl, text)
    return text


def auto_link_cross_references(md_text):
    """Link internal chapter/figure references like 'see Figure 12' or 'veja figura 3' to matching headings/captions."""
    headings = [re.sub(r"[*_`\[\]]", "", t).strip() for _, t in HEADING_RE.findall(md_text)]
    if not headings:
        return md_text
    # Index chapter numbers
    ch_map = {}
    for h in headings:
        m = re.search(r"(?:chapter|cap[íi]tulo)\s+(\d+)", h, re.I)
        if m:
            ch_map[m.group(1)] = h

    def _link_ch(m):
        num = m.group(2)
        if num in ch_map:
            return f"{m.group(1)}[[#{ch_map[num]}|{m.group(0).strip()}]]"
        return m.group(0)

    if ch_map:
        md_text = re.sub(r"(\b(?:see|veja)\s+)(?:chapter|cap[íi]tulo)\s+(\d+)\b", _link_ch, md_text, flags=re.I)
    return md_text


def load_corrections(path):
    """Pairs from a text or Markdown file, one "wrong => right" per line. Lines starting with > are ignored."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except (OSError, UnicodeError) as e:
        errlog.log("core/postprocess.py:load_corrections", e)
        return []
    if text.startswith("---"):
        text = text.split("\n---\n", 1)[-1]
    found = (re.match(r"^\s*(?:[-*]\s*)?`?(.+?)`?\s*=>\s*`?(.*?)`?\s*$", ln)
             for ln in text.splitlines() if not ln.lstrip().startswith(">"))
    return [(m.group(1), m.group(2)) for m in found if m]


def apply_corrections(text, path):
    for wrong, right in (load_corrections(path) if path else []):
        text = text.replace(wrong, right)
    return text


def clean_markdown(md_text, is_pdf=False, pdf_cleanup=True, obsidian_callouts=True, auto_link_refs=False):
    text = md_text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("&nbsp;", " ").replace("\u200b", "").replace("\ufeff", "")
    text = PANDOC_FENCED_DIV_RE.sub("", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = HTML_WRAPPER_RE.sub("", text)
    text = PANDOC_ATTR_RE.sub("", text)
    text = re.sub(r"\\\s*\n", "\n", text)
    text = re.sub(r"\\(['\"-])", r"\1", text)
    text = GLUED_HEADING_RE.sub(r"\1 — ", text)
    text = "\n".join(ln.rstrip() for ln in text.splitlines())
    text = re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", text)
    text = re.sub(r"(?:^---\s*$\n+){2,}", "---\n\n", text, flags=re.MULTILINE)
    if is_pdf and pdf_cleanup:
        text = cleanup_pdf_artifacts(text)
    text = text.replace(PAGE_MARK, "")
    if obsidian_callouts:
        text = normalize_obsidian_callouts_and_footnotes(text)
    if auto_link_refs:
        text = auto_link_cross_references(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def _lookup_image(raw_target, image_map):
    raw_target = (raw_target or "").strip()
    if raw_target.startswith("<") and raw_target.endswith(">"):
        raw_target = raw_target[1:-1]
    decoded = urllib.parse.unquote(raw_target).strip().replace("\\", "/")
    base = os.path.basename(decoded)
    return (
        image_map.get(raw_target)
        or image_map.get(decoded)
        or image_map.get(base)
        or image_map.get(base.lower())
        or base
    )


def rewrite_images(md_text, image_map, rel_prefix, opts):
    style = opts.get("image_links", "wikilink") if opts.get("flavor") == "obsidian" else "markdown"
    extract = opts.get("extract_images", True)
    referenced = []

    def _format_embed(raw_target, caption):
        if not extract:
            return f"*[Image omitted: {caption}]*" if caption else ""
        final_name = _lookup_image(raw_target, image_map)
        rel_path = f"{rel_prefix}/{final_name}".replace("\\", "/").lstrip("/")
        referenced.append({"file": final_name, "rel_path": rel_path, "caption": caption})
        if style == "wikilink":
            embed = f"![[{rel_path}]]"
            if caption and caption.lower() != os.path.splitext(final_name)[0].lower():
                return f"{embed}\n*{caption}*"
            return embed
        return f"![{caption}]({rel_path.replace(' ', '%20')})"

    def _repl_md(m):
        return _format_embed((m.group(2) or "").strip(), (m.group(1) or "").strip() or (m.group(3) or "").strip())

    def _repl_html(m):
        tag = m.group(0)
        alt_m = ALT_ATTR_RE.search(tag)
        return _format_embed((m.group(1) or "").strip(), (alt_m.group(1) or "").strip() if alt_m else "")

    out = IMG_MD_RE.sub(_repl_md, md_text)
    out = IMG_HTML_RE.sub(_repl_html, out)
    out = re.sub(
        r"(!\[\[[^\]]+\]\]|!\[[^\]]*\]\([^)]+\))\n{2,}(?=(?:\*\*|\*)?(?:FIGURE|FIG\.|TABLE|CHART|DIAGRAM|SOURCE|FIGURA|TABELA)\b)",
        r"\1\n", out, flags=re.I,
    )
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out, referenced


def build_frontmatter(meta, source_path, cover_rel_path="", custom_yaml="", custom_tags=""):
    def _yaml_val(v):
        s = str(v).replace('"', '\\"').replace("\n", " ").strip()
        return f'"{s}"'
    lines = ["---"]
    fields = [
        ("title", meta.get("title") or os.path.splitext(os.path.basename(source_path))[0]),
        ("author", meta.get("author", "")),
        ("published", meta.get("published", "")),
        ("publisher", meta.get("publisher", "")),
        ("isbn", meta.get("isbn", "")),
        ("language", meta.get("language", "")),
        ("cover", f"[[{cover_rel_path}]]" if cover_rel_path else ""),
        ("source_file", os.path.basename(source_path)),
        ("source_format", os.path.splitext(source_path)[1].lstrip(".").upper()),
        ("converted_at", datetime.date.today().strftime("%d-%m-%y")),
    ]
    for k, v in fields:
        if v:
            lines.append(f"{k}: {_yaml_val(v)}")
    if custom_yaml:
        for ln in custom_yaml.splitlines():
            s = ln.strip()
            if s and ":" in s and not s.startswith("---"):
                lines.append(s)
    tags = ["book", "book2vr"]
    if custom_tags:
        for t in re.split(r"[,;\s]+", custom_tags.strip()):
            t = t.lstrip("#").strip()
            if t and t not in tags:
                tags.append(t)
    lines.append("tags:")
    for t in tags:
        lines.append(f"  - {t}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def build_toc(md_text, flavor="obsidian"):
    headings = HEADING_RE.findall(md_text)
    if len(headings) < 2:
        return ""
    min_level = min(len(h[0]) for h in headings)
    lines = ["## Table of Contents", ""]
    for hashes, title in headings:
        clean_title = re.sub(r"[*_`\[\]]", "", title).strip()
        indent = "  " * (len(hashes) - min_level)
        if flavor == "obsidian":
            lines.append(f"{indent}- [[#{clean_title}]]")
        else:
            anchor = re.sub(r"\s+", "-", re.sub(r"[^a-z0-9\s-]", "", clean_title.lower()).strip())
            lines.append(f"{indent}- [{clean_title}](#{anchor})")
    return "\n".join(lines) + "\n\n---\n\n"


def split_into_chapters(md_text, book_title, selected_chapters=None):
    h1 = list(re.finditer(r"^#\s+(.+?)$", md_text, re.MULTILINE))
    matches = h1 if len(h1) >= 2 else list(re.finditer(r"^##\s+(.+?)$", md_text, re.MULTILINE))
    if len(matches) < 2:
        return []
    chapters = []
    preamble = md_text[:matches[0].start()].strip()
    if preamble:
        chapters.append({"index": 0, "title": "Front Matter", "filename": "00 - Front Matter.md", "content": preamble + "\n"})
    for idx, m in enumerate(matches, start=1):
        start = m.start()
        end = matches[idx].start() if idx < len(matches) else len(md_text)
        ch_title = re.sub(r"[*_`\[\]]", "", m.group(1)).strip()
        safe = sanitize_filename(ch_title, fallback=f"Chapter {idx}")
        chapters.append({"index": idx, "title": ch_title, "filename": f"{idx:02d} - {safe}.md", "content": md_text[start:end].strip() + "\n"})
    if selected_chapters is not None:
        sel_map = {int(c["index"]): c.get("title") for c in selected_chapters}
        filtered = []
        for ch in chapters:
            if ch["index"] in sel_map:
                new_title = (sel_map[ch["index"]] or ch["title"]).strip()
                ch_idx = ch["index"]
                ch["title"] = new_title
                ch["filename"] = f"{ch_idx:02d} - {sanitize_filename(new_title, fallback=f'Chapter {ch_idx}')}.md"
                filtered.append(ch)
        return filtered
    return chapters


def build_moc_index(book_title, frontmatter, chapters):
    lines = [frontmatter.strip(), "", f"# {book_title}", "", "## Chapters", ""]
    for ch in chapters:
        lines.append(f"- [[{os.path.splitext(ch['filename'])[0]}|{ch['title']}]]")
    lines.append("")
    return "\n".join(lines)


def build_conversion_report(source_path, meta, stats, warnings):
    high, info = [], []
    for w in warnings:
        if any(k in w.lower() for k in ("scanned", "ocr", "failed", "no extractable text", "error", "confidence")):
            high.append(w)
        else:
            info.append(w)
    lines = [
        f"# Conversion Report: {os.path.basename(source_path)}", "",
        f"- **Date:** {datetime.datetime.now().strftime('%d-%m-%y %H:%M')}",
        f"- **Source:** `{source_path}`",
        f"- **Format:** {stats.get('format', 'Unknown')}",
        f"- **Engine:** {stats.get('engine', 'Unknown')}",
        f"- **Title:** {meta.get('title') or '(not found)'}",
        f"- **Author:** {meta.get('author') or '(not found)'}",
        f"- **Pages / Chapters:** {stats.get('units', 'N/A')}",
        f"- **OCR Pages Processed:** {stats.get('ocr_pages', 0)}",
    ]
    if stats.get("ocr_avg_conf") is not None:
        lines.append(f"- **Average OCR Confidence:** {stats['ocr_avg_conf']:.1f}%")
    lines += [
        f"- **Images Extracted:** {stats.get('images', 0)}",
        f"- **Output Files:** {stats.get('output_files', 1)}", "",
        "## Warnings & Actionable Diagnostics", "",
    ]
    if not high and not info:
        lines.append("No issues detected. All pages and elements were extracted cleanly.")
    else:
        if high:
            lines.append("### High Priority (OCR / Extraction)")
            for w in high:
                lines.append(f"- **[ACTION]** {w}")
            lines.append("")
        if info:
            lines.append("### Info / Metadata Notes")
            for w in info:
                lines.append(f"- {w}")
    lines.append("")
    return "\n".join(lines)


def build_claude_manifest(book_title, md_text, referenced_images, attachments_abs_dir):
    lines = [
        f"# Claude Image Description Manifest — {book_title}", "",
        "## Minimal Prompt (paste with the attached images)", "",
        "> For each image listed below, write a concise 1-3 sentence visual description",
        "> (charts, diagrams, tables, or key labels) suitable for Obsidian search.",
        "> Return a Markdown list matching each `![[...]]` filename.", "",
        f"**Attachments folder:** `{attachments_abs_dir}`",
        f"**Total images:** {len(referenced_images)}", "", "---", "",
    ]
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", md_text) if p.strip()]
    cur_h, h_by_p = "(Start of book)", []
    for p in paragraphs:
        hm = re.match(r"^#{1,3}\s+(.+)$", p)
        if hm:
            cur_h = hm.group(1).strip()
        h_by_p.append(cur_h)
    for idx, item in enumerate(referenced_images, start=1):
        fname, rel, cap = item["file"], item["rel_path"], item.get("caption") or "(none)"
        dims = "unknown"
        img_abs = os.path.join(attachments_abs_dir, fname)
        if os.path.isfile(img_abs):
            try:
                from PIL import Image
                with Image.open(img_abs) as im:
                    dims = f"{im.width}x{im.height}px"
            except Exception as _e:
                errlog.log("core/postprocess.py:build_claude_manifest", _e)
        ctx, section = "", "(Unknown section)"
        for pi, para in enumerate(paragraphs):
            if fname in para:
                section = h_by_p[pi]
                before = paragraphs[pi - 1] if pi > 0 else ""
                after = paragraphs[pi + 1] if pi + 1 < len(paragraphs) else ""
                ctx = (before[:220] + " ... " + after[:220]).strip(" .")
                break
        lines += [f"### {idx}. `{fname}` ({dims})", f"- **Section:** {section}", f"- **Obsidian embed:** `![[{rel}]]`", f"- **Caption:** {cap}", f"- **Context:** {ctx or '(no surrounding text)'}", ""]
    return "\n".join(lines)
