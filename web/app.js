"use strict";
/* Book2VR page. Python (ui/web_window.py) holds everything; this only shows it and sends the clicks.
   Titles, book text and logs always go in as text (K.h), never as HTML. */
{
const { h, fill, icon, btn, seg, sw, tick, input, find, bar, field, table, dialog, menu, toast, empty } = K;
let bridge = null, S = null, H = [], O = null, P = null, T = null, frame = null, draw = () => {}, now = "shelf";
const act = (name, args) => bridge && bridge.act(name, JSON.stringify(args || {}));
const queueDo = (what, ids) => () => act("queue", { what, ids });
const same = new Map();                                   // redraw a part only when what it shows has changed
const changed = (key, value) => { const s = JSON.stringify(value); if (same.get(key) === s) return false; same.set(key, s); return true; };
const reset = (...keys) => keys.forEach(k => same.delete(k));
const select = (opts, value, fn, name) => h("select.in", { "aria-label":name, onchange:e => { e.target.blur(); fn(e.target.value); } },
  opts.map(([v, t]) => { const o = h("option", { value:v }, t); if (String(v) === String(value)) o.selected = true; return o; }));
const typing = el => el.contains(document.activeElement) && /INPUT|TEXTAREA/.test(document.activeElement.tagName) && !/checkbox|range/.test(document.activeElement.type);
const wide = () => { const d = [...document.querySelectorAll(".dlg")].pop(); d && d.classList.add("wide"); };

/* a book keeps its colour: strong clear ones, taken from its title */
const COLOURS = ["#2f4a7c", "#7a2e2e", "#1f6d86", "#3e6b46", "#26262b", "#52407c", "#8f3b52", "#b4553a", "#20435c", "#6540e0", "#0a766c", "#a52a6a"];
const colour = t => { let n = 0; for (const c of t) n = (n * 31 + c.charCodeAt(0)) >>> 0; return COLOURS[n % COLOURS.length]; };
const chip = (title, small) => h("i.k-chip" + (small ? ".s" : ""), { style:`--c:${colour(title)}` });

/* ---------- shelf ---------- */
let kind = "all", words = "", cur = "";
const KINDS = { all:() => true, PDF:b => b.fmt === "PDF", EPUB:b => b.fmt === "EPUB", MOBI:b => ["MOBI", "AZW", "AZW3"].includes(b.fmt) };
const onShelf = () => S.books.filter(b => KINDS[kind](b) && (b.title + " " + b.path + " " + b.author).toLowerCase().includes(words));
const book = path => S && S.books.find(b => b.path === path);
const about = b => [b.author, b.fmt, b.units ? b.units + " " + b.unit : "", b.mb + " MB", b.scanned ? "scanned" : ""].filter(Boolean).join(", ") + ". " +
  (b.done ? "Converted " + b.done + "." : "Not converted yet.") +
  (b.own ? " Own options" + (b.range ? ", pages " + b.range : "") + "." : "") + (b.chapters !== null ? ` ${b.chapters} chapters chosen.` : "");
const select_ = path => { cur = path; act("select", { path }); reset("shelf"); draw(); };
function bookMenu(e, b) {
  menu(e, [["Open", () => act("open", { path:b.path })], ["Convert this one", () => act("convert", { path:b.path })], ["Options for this book", () => act("own_ask", { key:["book", b.path] })],
    ["Open in SumatraPDF", () => { act("select", { path:b.path }); act("open", { path:b.path }); act("external"); }], b.note ? ["Open the note", () => act("note", { path:b.path })] : null,
    ["Open the file", () => act("source", { path:b.path, folder:false })], ["Open its folder", () => act("source", { path:b.path, folder:true })], null,
    ["Take off the shelf", () => act("take_off", { paths:[b.path] }), "Delete"]].filter((x, i) => x !== null || i > 4));
  cur = b.path; act("select", { path:b.path }); reset("shelf"); draw();     // after: the menu takes its place from the click
}
const shelf = ctx => {
  const room = h("div.k-room"), out = h("div.k-out"); reset("shelf", "out");
  room.addEventListener("dragover", () => room.classList.add("drop")); room.addEventListener("dragleave", () => room.classList.remove("drop"));
  draw = () => {
    if (!S) return;
    const list = onShelf(); if (!list.some(b => b.path === cur)) cur = list.length ? list[0].path : "";
    if (changed("shelf", [list, cur])) {
      const b = book(cur), keep = room.querySelector(".k-shelf"), at = keep ? keep.scrollLeft : 0;
      fill(room, list.length ? h("div.k-shelf", list.map(x => h("button.k-spine" + (x.path === cur ? ".on" : ""), { type:"button", "data-keys":true, title:x.title, "aria-label":`${x.title}, ${x.fmt}`,
          style:`--c:${colour(x.title)};width:${Math.round(36 + Math.min(40, x.mb * 1.5))}px;height:${236 + (x.title.length * 7) % 62}px`,
          onclick:() => select_(x.path), ondblclick:() => act("open", { path:x.path }), oncontextmenu:e => bookMenu(e, x) }, h("span.k-t", x.title), h("span.k-f", x.fmt), x.done && h("span.k-ok", icon("check")))))
        : empty(S.books.length ? "No book fits" : "The shelf is empty", S.books.length ? "Clear the search." : "Drop PDF, EPUB or MOBI files here, or add them.", S.books.length ? null : btn("Add books", () => act("add"), { kind:"main-b" })),
        b && h("div.k-under", h("div.grow", h("h2", b.title), h("p.soft.small", about(b))), btn("Open", () => act("open", { path:b.path }), { icon:"book" }),
          btn("Options", () => act("own_ask", { key:["book", b.path] }), { icon:"sliders" }), btn("Convert this one", () => act("convert", { path:b.path }), { kind:"main-b" })));
      const s = room.querySelector(".k-shelf"); if (s) s.scrollLeft = at;
    }
    if (changed("out", [S.preset, S.presets, S.dest, S.dests, S.books.length])) {
      const places = Object.entries(S.dests), known = places.some(([, p]) => p === S.dest);
      fill(out, field("Preset", select(S.presets.map(p => [p, p]), S.preset, name => act("preset", { name }), "Preset")),
        field("Goes to", h("div.line", select([...(known ? [] : [[S.dest, S.dest]]), ...places.map(([n, p]) => [p, n])], S.dest, path => act("dest", { path }), "Goes to"),
          btn("Browse", () => act("browse_dest")), btn("Open", () => act("open_dest"))), S.dest),
        h("div.line", btn("Convert all", () => act("convert_all", { start:true }), { icon:"down", kind:"main-b", off:!S.books.length }), btn("Add to the queue", () => act("convert_all", { start:false }), { off:!S.books.length }),
          btn("Clear the shelf", () => act("take_off", { paths:S.books.map(b => b.path) }), { off:!S.books.length })));
    }
  };
  draw();
  const box = find("Title or author", t => { words = t.toLowerCase(); draw(); }); box.value = words;
  return [ctx.top("Shelf", seg([["all", "All"], ["PDF", "PDF"], ["EPUB", "EPUB"], ["MOBI", "MOBI"]], kind, v => { kind = v; draw(); }, "Format"), box,
      btn("Add books", () => act("add"), { icon:"plus" }), btn("Add a folder", () => act("add_folder"), { icon:"folder" })), ctx.page(room, out)];
};

/* ---------- open book ---------- */
let view = "Obsidian", left = "Page", pageNo = 1, preview = null, picture = null, asked = "";
const turn = d => { const t = picture && picture.total || 1; pageNo = Math.max(1, Math.min(t, pageNo + d)); reset("left"); draw(); };
function node(n) {                                        // the preview tree Python made, piece by piece
  if (typeof n === "string") return n;
  const [tag, a, kids] = n, e = document.createElement(tag);
  for (const [k, v] of Object.entries(a)) if (k === "href") { e.setAttribute("href", "#"); e.addEventListener("click", ev => { ev.preventDefault(); act("link", { url:v }); }); e.title = v; } else e.setAttribute(k, v);
  for (const c of kids) e.append(node(c));
  return e;
}
function placeReader() {
  const hole = document.querySelector(".k-left.reader"), covered = document.querySelector(".veil,.menu,.log,.toast");
  if (!hole || covered) { if (asked) { asked = ""; act("reader", {}); } return; }
  const r = hole.getBoundingClientRect(), rect = [r.left, r.top, r.width, r.height].map(Math.round), key = rect.join(",") + S.current;
  if (key !== asked) { asked = key; act("reader", { rect }); }
}
function findBox() {
  if (document.querySelector(".dlg")) return;
  const box = input("", { hint:"Words", name:"Words to find", enter:t => act("find", { text:t }) });
  dialog("Find", box, [["Close", () => act("find", { text:"" })], ["Before", () => { act("find", { text:box.value, back:true }); return false; }], ["Next", () => { act("find", { text:box.value }); return false; }, "main-b"]]);
}
const bookPage = ctx => {
  const head = h("div.line.t-bar"), L = h("div.k-left"), R = h("div.k-right"), foot = h("div.line.k-turn"), busy = h("div.stack"), title = h("span"), wrap = h("div.k-book", L, R);
  reset("bookhead", "left", "right", "foot", "busy"); asked = "";
  draw = () => {
    if (!S) return;
    const b = book(S.current), name = b ? b.title : S.current.split(/[\\/]/).pop();
    title.textContent = name || "Open book";
    if (!S.current) { wrap.hidden = true; return fill(head, empty("No book is open", "Choose one on the shelf.", btn("Go to the shelf", () => ctx.go("shelf"), { kind:"main-b" }))); }
    wrap.hidden = false;
    if (!typing(head) && changed("bookhead", [S.ocr, S.fm, S.split, S.figs, S.pages, S.full, view, left])) {
      const pages = input(String(S.pages), { type:"number", min:1, name:"Pages to read", enter:v => act("range", { pages:+v || 1, full:false }) });
      pages.disabled = S.full; pages.onchange = () => act("range", { pages:+pages.value || 1, full:false });
      fill(head, seg([["Page", "Page"], ["SumatraPDF", "SumatraPDF"]], left, v => { left = v; reset("left"); draw(); }, "Left page"),
        seg([["Obsidian", "Obsidian"], ["Markdown", "Markdown"], ["Report", "Report"]], view, v => { view = v; reset("right"); draw(); }, "Right page"),
        h("span.small", "Read scans"), seg([["auto", "Auto"], ["force", "Always"], ["off", "Off"]], S.ocr, v => act("quick", { key:"ocr", value:v }), "Read scans"),
        sw("Details at the top", S.fm, v => act("quick", { key:"fm", value:v })), sw("One file per chapter", S.split, v => act("quick", { key:"split", value:v })),
        sw("Figures from scans", S.figs, v => act("quick", { key:"figs", value:v })), h("span.small", "Pages read"), pages, sw("Whole book", S.full, v => act("range", { pages:S.pages, full:v })));
    }
    if (changed("busy", [S.busy, S.pct, S.prevText])) fill(busy, h("p.small.soft", S.prevText), S.busy && bar(S.pct));
    if (changed("left", [S.current, left, pageNo, picture && picture.n, picture && picture.path])) {
      L.classList.toggle("reader", left === "SumatraPDF");
      if (left === "SumatraPDF") fill(L, h("p.soft.small", "SumatraPDF"));
      else if (!picture || picture.path !== S.current || picture.n !== pageNo) { act("page_image", { path:S.current, n:pageNo }); if (!picture || picture.path !== S.current) fill(L, h("p.soft", "Opening the page")); }
      else fill(L, picture.url ? h("img", { src:picture.url, alt:"Page " + pageNo }) : h("p.soft", "No picture of this page. Choose SumatraPDF above."));
    }
    const mine = preview && preview.path === S.current;
    if (changed("right", [S.current, view, mine ? preview.seq : 0])) {
      if (!mine) fill(R, h("p.soft", S.busy ? "Reading the book" : "Not read yet. Press Read again."));
      else if (view === "Obsidian") fill(R, h("div.md", node(preview.tree)));
      else if (view === "Markdown") fill(R, h("pre", preview.md));
      else fill(R, preview.warnings.map(w => h("p.small.warn", w)), h("pre", preview.report));
      R.scrollTop = 0;
    }
    const total = picture && picture.path === S.current ? picture.total : 0;
    if (!(foot.contains(document.activeElement) && document.activeElement.type === "range") && changed("foot", [total, pageNo, left])) {
      const n = h("span.num.small", total ? `Page ${pageNo} of ${total}` : "");
      fill(foot, left === "Page" && total > 1 && [btn("", () => turn(-1), { icon:"back", name:"Page before" }), n,
          h("input", { type:"range", min:1, max:total, value:pageNo, "aria-label":"Page", oninput:e => { n.textContent = `Page ${e.target.value} of ${total}`; }, onchange:e => { pageNo = +e.target.value; e.target.blur(); reset("left"); draw(); } }),
          btn("Next page", () => turn(1))],
        h("span.grow"), btn("Read again", () => act("refresh"), { icon:"refresh", kind:"quiet" }), btn("Find", findBox, { icon:"find", kind:"quiet" }), btn("Open in SumatraPDF", () => act("external"), { kind:"quiet" }));
    }
    placeReader();
  };
  draw();
  const top = ctx.top("", btn("Shelf", () => ctx.go("shelf"), { icon:"back" }), btn("Pick chapters", () => act("chapters_ask"), { icon:"list" }),
    btn("Options", () => S.current && act("own_ask", { key:["book", S.current] }), { icon:"sliders" }), btn("Copy", () => act("copy"), { icon:"copy" }),
    btn("Convert this one", () => S.current && act("convert", { path:S.current }), { icon:"down", kind:"main-b" }));
  top.querySelector("h1").append(title);
  const body = ctx.page(head, busy, wrap, foot); body.classList.add("k-open");
  return [top, body];
};

/* ---------- queue ---------- */
const picked = { queue:new Set(), history:new Set() }, anchor = {};
function choose(e, page, ids, id) {
  const s = picked[page];
  if (e.shiftKey && anchor[page]) { const a = ids.indexOf(anchor[page]), b = ids.indexOf(id); if (a >= 0) { s.clear(); ids.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(x => s.add(x)); } }
  else if (e.ctrlKey) { s.has(id) ? s.delete(id) : s.add(id); anchor[page] = id; }
  else { const only = s.size === 1 && s.has(id); s.clear(); if (!only) s.add(id); anchor[page] = id; }
}
const prune = (page, ids) => picked[page].forEach(id => ids.includes(id) || picked[page].delete(id));
const chosen = (page, id) => { if (!picked[page].has(id)) { picked[page].clear(); picked[page].add(id); } return [...picked[page]]; };
const report = (where, id) => () => act("report", { where, id });
function queueMenu(e, x) {
  const ids = chosen("queue", x.id);
  menu(e, [["Open note", queueDo("open", ids)], ["Open folder", queueDo("folder", ids)], ["Report", report("queue", x.id)], ["Copy the picture prompt", queueDo("prompt", ids)],
    ["Options for this book", () => act("own_ask", { key:["queue", x.id] })], null, ["Try again", queueDo("retry", ids)], ["Move up", queueDo("up", ids)], ["Move down", queueDo("down", ids)], null,
    ["Remove", queueDo("remove", ids), "Delete"]]);
  reset("queue"); draw();
}
const queue = ctx => {
  const list = h("div"), sum = h("p.soft.small.t-tally"), tools = h("div.line"); reset("queue", "sum", "qtools");
  const words_ = { queued:"Waiting", converting:"", done:"Done", error:"Failed", cancelled:"Stopped" };
  draw = () => {
    if (!S) return;
    const left_ = S.queue.filter(x => x.status === "queued" || x.status === "converting").length;
    if (changed("sum", [S.eta, left_, S.queue.length])) sum.textContent = S.eta || (left_ ? left_ + " waiting" : S.queue.length ? "Nothing is converting" : "");
    if (changed("qtools", S.paused)) fill(tools, btn(S.paused ? "Continue" : "Pause", queueDo("pause"), { icon:S.paused ? "play" : "pause" }), btn("Start", queueDo("start"), { kind:"main-b" }),
      btn("Stop all", queueDo("stop"), { icon:"stop" }), btn("Retry failed", queueDo("retry_failed"), { icon:"refresh" }), btn("Clear done", queueDo("clear_done")));
    const ids = S.queue.map(x => x.id);
    prune("queue", ids);
    if (!changed("queue", [S.queue, [...picked.queue]])) return;
    if (!S.queue.length) return fill(list, empty("Nothing is converting", "Choose a book on the shelf.", btn("Go to the shelf", () => ctx.go("shelf"), { kind:"main-b" })));
    fill(list, S.queue.map(x => h("div.item" + (picked.queue.has(x.id) ? ".on" : ""), { draggable:"true", onclick:e => { choose(e, "queue", ids, x.id); draw(); }, ondblclick:queueDo("open", [x.id]), oncontextmenu:e => queueMenu(e, x),
        ondragstart:e => e.dataTransfer.setData("row", x.id), ondragover:e => e.preventDefault(), ondrop:e => { e.preventDefault(); const moved = e.dataTransfer.getData("row"); if (moved) act("reorder", { ident:moved, before:x.id }); } },
      chip(x.title), h("div.grow.stack", { style:"gap:7px" }, h("div.line", h("b.grow", x.title), h("span.soft.small", x.fmt), h("span.small.num" + (x.status === "error" ? ".bad" : ".soft"), x.status === "converting" ? `${x.pct}%, ${x.msg}` : words_[x.status] || x.status)),
        bar(x.pct), (x.status === "error" || x.msg.startsWith("Skipped")) && h("span.small" + (x.status === "error" ? ".bad" : ".soft"), x.msg), x.warnings.length > 0 && h("span.small.warn", { title:x.warnings.join("\n") }, x.warnings[0] + (x.warnings.length > 1 ? ` (and ${x.warnings.length - 1} more)` : ""))),
      x.status === "done" ? btn("Open note", queueDo("open", [x.id]), { icon:"doc" }) : (x.status === "error" || x.status === "cancelled") && btn("Try again", queueDo("retry", [x.id]), { icon:"refresh" }),
      btn("", e => queueMenu(e, x), { icon:"more", name:"More for " + x.title, kind:"quiet" }))));
  };
  draw();
  return [ctx.top("Queue", tools), ctx.page(sum, list)];
};

/* ---------- history ---------- */
let hWords = "", hSort = ["", false];
const history = ctx => {
  const box = h("div"); reset("history");
  draw = () => {
    prune("history", H.map(x => x.id));
    if (!changed("history", [H, [...picked.history], hWords, hSort])) return;
    let rows = H.filter(x => (x.title + " " + x.out).toLowerCase().includes(hWords));
    const stamp = w => w.replace(/(\d\d)-(\d\d)-(\d\d) (.*)/, "$3$2$1 $4");
    if (hSort[0]) rows = [...rows].sort((a, b) => (hSort[0] === "when" ? stamp(a.when).localeCompare(stamp(b.when)) : String(a[hSort[0]]).localeCompare(String(b[hSort[0]]))) * (hSort[1] ? 1 : -1));
    if (!rows.length) return fill(box, empty("Nothing here", "Converted books appear here."));
    const ids = rows.map(x => x.id);
    const rowMenu = (e, x) => { const list = chosen("history", x.id), run = what => () => act("history", { what, ids:list });
      menu(e, [["Convert again", run("again")], ["Open note", run("open")], ["Open folder", run("folder")], ["Report", report("history", x.id)], ["Copy the picture prompt", run("prompt")]]); reset("history"); draw(); };
    const t = table(["Book", "Format", "Result", "Date", "Where", { t:"", w:"130px" }], rows.map(x => [h("span.line", { style:"flex-wrap:nowrap" }, chip(x.title, true), x.title), x.fmt, h("span" + (x.status === "done" ? "" : ".bad"), x.status === "done" ? "Done" : "Failed"), x.when,
      h("span.soft.small", { title:x.out }, x.out), btn("Open note", () => act("history", { what:"open", ids:[x.id] }))]));
    ["title", "fmt", "status", "when", "out"].forEach((key, n) => { const th = t.querySelectorAll("th")[n]; th.classList.add("sortable"); if (hSort[0] === key) th.append(hSort[1] ? " ▲" : " ▼"); th.onclick = () => { hSort = [key, hSort[0] === key ? !hSort[1] : key !== "when"]; draw(); }; });
    t.querySelectorAll("tbody tr").forEach((tr, n) => { const x = rows[n]; if (picked.history.has(x.id)) tr.classList.add("on");
      tr.onclick = e => { if (e.target.closest("button")) return; choose(e, "history", ids, x.id); draw(); };
      tr.ondblclick = () => act("history", { what:"open", ids:[x.id] }); tr.oncontextmenu = e => rowMenu(e, x); });
    fill(box, t);
  };
  draw();
  const search = find("Search history", t => { hWords = t.toLowerCase(); draw(); }); search.value = hWords;
  return [ctx.top("History", search, btn("Convert again", () => picked.history.size && act("history", { what:"again", ids:[...picked.history] }), { icon:"refresh" }),
      btn("Clear", () => act("history", { what:"clear" }), { kind:"danger" })), ctx.page(box)];
};

/* ---------- options: the same rows for the app and for one book ---------- */
const OPTS = [
  ["Markdown", [["flavor", "Kind", "seg", [["obsidian", "Obsidian"], ["gfm", "GitHub"], ["plain", "Plain"]]], ["image_links", "Picture links", "seg", [["wikilink", "Obsidian"], ["markdown", "Standard"]]],
    ["attachments_folder", "Pictures folder", "text"], ["extract_images", "Pictures", "sw", null, "With their captions."], ["image_format", "Picture files", "seg", [["original", "As they are"], ["webp", "WebP"], ["jpg", "JPEG"]]],
    ["image_quality", "Picture quality", "num", [30, 100]], ["image_max_width", "Widest picture", "num", [0, 4000], "In pixels. 0 keeps the width."], ["extract_cover", "Cover", "sw"]]],
  ["In the note", [["include_frontmatter", "Details at the top", "sw"], ["custom_tags", "Extra tags", "text", null, "With commas."], ["custom_yaml", "Extra lines", "lines", null, "For example status: unread"],
    ["corrections_file", "Corrections file", "text", null, 'A file with lines like "wrong => right", used on every book.'], ["include_toc", "Table of contents", "sw"], ["split_chapters", "One file per chapter, with an index", "sw"],
    ["obsidian_callouts", "Callouts and footnotes", "sw"], ["auto_link_refs", "Links between chapters", "sw"], ["preserve_math", "Formulas", "sw"], ["preserve_footnotes", "Footnotes and endnotes", "sw"]]],
  ["PDF and scans", [["ocr_mode", "Read scans", "seg", [["auto", "Auto"], ["force", "Always"], ["off", "Off"]]], ["ocr_langs", "Languages", "text"], ["pdf_header_footer_crop", "Cut top and bottom (%)", "num", [0, 20]],
    ["extract_scanned_figures", "Figures from scans", "sw"], ["ocr_preprocess", "Sharpen old scans first", "sw"], ["pdf_cleanup", "Clean up", "sw", null, "Hyphens, page numbers, headers."], ["pdf_page_breaks", "Line between pages", "sw"]]],
  ["Files", [["overwrite_policy", "If the file exists", "seg", [["suffix", "Keep both"], ["skip", "Skip"], ["overwrite", "Replace"]]], ["group_folder", "Folder per book", "seg", [["auto", "When needed"], ["always", "Always"], ["never", "Never"]]],
    ["filename_template", "File name", "name"], ["wrap_lines", "Wrap lines", "seg", [["none", "No"], ["80", "At 80"], ["100", "At 100"]]], ["extra_pandoc_args", "Extra Pandoc arguments", "text"],
    ["save_report", "Save the report", "sw"], ["claude_manifest", "Picture list for Claude", "sw"]]],
];
const ONE_BOOK = ["flavor", "ocr_mode", "page_range", "pdf_header_footer_crop", "overwrite_policy", "filename_template", "include_frontmatter", "include_toc", "extract_images", "extract_cover", "extract_scanned_figures", "split_chapters", "pdf_cleanup", "obsidian_callouts", "claude_manifest"];
function control(row, value, set) {
  const [key, label, type, extra] = row;
  if (type === "sw") return sw("", value, v => set(key, v), label);
  if (type === "seg") return h("div", seg(extra, value, v => set(key, v), label));
  if (type === "num") return input(String(value), { type:"number", min:extra[0], max:extra[1], name:label, on:v => v !== "" && +v >= extra[0] && +v <= extra[1] && set(key, +v) });
  if (type === "lines") return input(value, { rows:3, name:label, on:v => set(key, v) });
  const box = input(value, { name:label, on:v => set(key, v) });
  if (type !== "name") return box;
  return h("div.stack", { style:"gap:6px" }, box, h("div.line", [["{title}", "Title"], ["{author}", "Author"], ["{year}", "Year"], ["{format}", "Format"], ["{date}", "Date"]].map(([token, name]) =>
    btn("+ " + name, () => { box.value += (box.value && !/[ _-]$/.test(box.value) ? " - " : "") + token; set(key, box.value); }, { kind:"quiet" }))));
}
const rowsOf = (rows, values, set) => rows.map(r => field(r[1], control(r, values[r[0]], set), r[4]));

const options = ctx => {
  const box = h("div.set"), top = h("div.line.t-bar"); reset("optform", "optbar");
  draw = () => {
    if (!O) return;
    if (changed("optbar", [O.presets, O.preset])) fill(top, h("span.small", "Preset"), select(O.presets.map(p => [p, p]), O.preset, name => act("preset", { name }), "Preset"),
      btn("Save as new", () => act("preset_edit", { what:"save" })), btn("Update", () => act("preset_edit", { what:"update" })), btn("Delete", () => act("preset_edit", { what:"delete" }), { kind:"danger" }));
    if (!typing(box) && changed("optform", O.values)) fill(box, OPTS.map(([title, rows]) => h("section", h("h2", title), rowsOf(rows, O.values, (key, value) => act("option", { key, value })))));
  };
  draw();
  return [ctx.top("Options"), ctx.page(top, box)];
};

/* ---------- settings ---------- */
const settingsPage = ctx => {
  const box = h("div.set"), tools = h("div.set"); reset("setform", "settools");
  const set = (key, value) => act("setting", { key, value }), cmd = what => () => act("cmd", { what });
  draw = () => {
    if (!P) return; const v = P.values;
    if (!typing(box) && changed("setform", P)) {
      const places = Object.entries(P.dests); let place = (places.find(([, p]) => p === v.output_dir) || places[0] || [""])[0];
      const text = (key, name, hint) => input(v[key], { name, hint, on:x => set(key, x) });
      fill(box,
        h("section", h("h2", "Where books go"), field("Folder", h("div.line", { style:"flex-wrap:nowrap" }, h("div.grow", text("output_dir", "Folder")), btn("Browse", () => act("browse_dest")), btn("Open", () => act("open_dest")))),
          field("Saved places", h("div.line", select(places.map(([n, p]) => [n, n + ": " + p]), place, n => { place = n; act("dest", { path:P.dests[n] }); }, "Saved places"),
            btn("Save this place", () => act("place", { what:"add" })), btn("Remove", () => act("place", { what:"remove", name:place }))))),
        h("section", h("h2", "Conversion"),
          field("MOBI and AZW", h("div", seg([["mobi", "Built in"], ["calibre", "Calibre"]], v.mobi_engine, x => set("mobi_engine", x), "MOBI and AZW"))),
          field("Calibre", h("div.line", { style:"flex-wrap:nowrap" }, h("div.grow", text("calibre_path", "Calibre", "Found by itself when empty")), btn("Browse", cmd("pick_calibre")), btn("Download Calibre", cmd("calibre")))),
          field("At the same time", control(["parallel", "At the same time", "num", [1, 8]], v.parallel, set)),
          field("Try again once if it fails", control(["auto_retry_failed", "Try again once if it fails", "sw"], v.auto_retry_failed, set)),
          field("Windows message at the end", control(["notify", "Windows message at the end", "sw"], v.notify, set))));
    }
    if (!typing(tools) && changed("settools", [T, v.update_check_mode, v.update_check_days, P.version])) fill(tools,
      h("section", h("h2", "Tools"), field("Check tools", h("div", seg([["interval", "Every few days"], ["every_launch", "At every start"], ["manual", "By hand"]], v.update_check_mode, x => set("update_check_mode", x), "Check tools"))),
        field("Days between checks", control(["update_check_days", "Days between checks", "num", [1, 365]], v.update_check_days, set)),
        field("Found", h("span.soft.pre", { style:"white-space:pre-wrap" }, T ? T.found : "Looking")), field("", h("div.line", btn("Update tools now", cmd("tools")), btn("Open app folder", cmd("app_folder")))),
        field("Previews kept", h("span.soft", T ? T.cache : "Looking")), field("", h("div.line", btn("Clear previews", cmd("clear_previews"))))),
      h("section", h("h2", "Safety copy"), field("Settings and presets", h("div.line", btn("Export", cmd("export")), btn("Import", cmd("import")))), field("Version", h("span.soft", P.version))));
  };
  draw();
  return [ctx.top("Settings"), ctx.page(box, tools)];
};

/* ---------- questions Python asks for ---------- */
function ownOptions(m) {
  const values = {}, meta = { title:"", author:"", published:"", ...m.meta }, set = (k, v) => values[k] = v;
  const name = (key, label, hint) => field(label, input(meta[key], { name:label, hint, on:v => meta[key] = v }));
  const rows = OPTS.flatMap(g => g[1]).filter(r => ONE_BOOK.includes(r[0]));
  rows.splice(rows.findIndex(r => r[0] === "ocr_mode") + 1, 0, ["page_range", "Pages", "text", null, "All, or for example 15-305."]);
  dialog("Options for " + m.title, h("div", h("h3", "Details in the note"), name("title", "Title"), name("author", "Author"), name("published", "Year", "For example 2021"),
      h("h3", { style:"margin-top:14px" }, "Conversion"), rowsOf(rows, m.values, set)),
    [["Cancel"], ["Save", () => act("own_save", { key:m.key, values:{ ...m.values, ...values }, meta }), "main-b"]]); wide();
}
function chapters(m) {
  const rows = m.rows.map(r => ({ ...r })), box = h("div.stack");
  const paint = () => fill(box, rows.map((r, i) => h("div.line", tick(r.on, v => r.on = v, "Use " + r.title), h("div.grow", input(r.title, { name:"Chapter " + (i + 1), on:v => r.title = v })))));
  const all = on => () => { rows.forEach(r => r.on = on); paint(); };
  dialog("Pick chapters", h("div.stack", h("p.soft.small", "Take out the pages you do not want. Change a name by typing."), h("div.line", btn("All", all(true)), btn("None", all(false))), box),
    [["Cancel"], ["Use these chapters", () => act("chapters_save", { path:m.path, rows:rows.filter(r => r.on) }), "main-b"]]); paint(); wide();
}
const showReport = m => { dialog("Report: " + m.title, h("div.b-report", m.text || "No report for this book."),
  [...(m.ocr ? [["Read the scan again, all pages", () => act("rerun_ocr", { where:m.where, id:m.id })]] : []), ["Close"]]); wide(); };

/* ---------- activity log ---------- */
let errorsOnly = false;
function paintLog() {
  const list = document.querySelector(".log ol"); if (!list || !S || !changed("log", [S.log.length, S.log.at(-1), errorsOnly])) return;
  const low = list.scrollTop + list.clientHeight >= list.scrollHeight - 8;
  fill(list, S.log.filter(x => !errorsOnly || x[2]).map(([t, x, bad]) => h("li", h("time", t), h("span" + (bad ? ".bad" : ""), x))));
  if (low) list.scrollTop = list.scrollHeight;
}
function showLog(main) {
  const old = main.querySelector(".log"); if (old) { old.remove(); return draw(); }
  reset("log");
  main.append(h("div.log", h("header", h("h3.grow.cut", "Activity log"), sw("Errors only", errorsOnly, on => { errorsOnly = on; paintLog(); }),
      btn("Clear", () => act("cmd", { what:"clear_log" }), { kind:"quiet" }), btn("Export", () => act("cmd", { what:"export_log" }), { kind:"quiet" }), btn("Open logs folder", () => act("cmd", { what:"open_logs" }), { kind:"quiet" }),
      btn("", () => { main.querySelector(".log").remove(); draw(); }, { icon:"x", name:"Close", kind:"quiet" })), h("ol")));
  paintLog(); const list = main.querySelector(".log ol"); list.scrollTop = list.scrollHeight; draw();
}

/* ---------- the frame and what Python sends ---------- */
const statusEl = h("div.k-status.soft.small.cut");
function statusLine() { const main = document.querySelector(".main"); if (main && statusEl.parentNode !== main) main.append(statusEl); if (S && statusEl.textContent !== S.status) statusEl.textContent = S.status; }
const page = (name, build) => ctx => { now = name; act("page", { name }); if (name !== "book") { asked = ""; act("reader", {}); } setTimeout(statusLine, 0); return build(ctx); };
const APP = { id:"book", name:"Book2VR", logo:"../assets/app_icon.png", showLog, onTheme:value => act("theme", { value }),
  nav:[["", [["shelf", "Shelf", "shelf", () => S ? S.books.filter(b => !b.done).length : 0], ["book", "Open book", "book"], ["queue", "Queue", "list", () => S ? S.queue.filter(x => x.status === "queued" || x.status === "converting").length : 0], ["history", "History", "clock"]]], ["Set up", [["options", "Options", "sliders"], ["settings", "Settings", "gear"]]]],
  pages:{ shelf:page("shelf", shelf), book:page("book", bookPage), queue:page("queue", queue), history:page("history", history), options:page("options", options), settings:page("settings", settingsPage) },
  keys:{ shelf:{ Enter:() => cur && act("open", { path:cur }), Delete:() => cur && act("take_off", { paths:[cur] }), "Ctrl+Z":() => act("undo"),
      ArrowRight:() => step(1), ArrowLeft:() => step(-1) },
    book:{ ArrowRight:() => turn(1), ArrowLeft:() => turn(-1) },
    queue:{ Delete:() => picked.queue.size && act("queue", { what:"remove", ids:[...picked.queue] }), "Ctrl+Z":() => act("undo"), "Ctrl+A":() => { S.queue.forEach(x => picked.queue.add(x.id)); draw(); } } } };
function step(d) { const list = onShelf(); if (!list.length) return; const i = Math.max(0, list.findIndex(b => b.path === cur)); select_(list[Math.max(0, Math.min(list.length - 1, i + d))].path); }
let seq = 0;
function receive(json) {
  const m = JSON.parse(json);
  if (m.kind === "state") {
    if (!S) document.documentElement.dataset.theme = m.theme;
    if (!S || S.current !== m.current) { pageNo = 1; if (m.current) cur = m.current; }
    S = m; draw(); paintLog(); statusLine();
    if (changed("nav", APP.nav[0][1].map(r => r[3] && r[3]()))) frame.refresh();
  }
  else if (m.kind === "history") { H = m.rows; if (now === "history") draw(); }
  else if (m.kind === "opts") { O = m; if (now === "options") draw(); }
  else if (m.kind === "sets") { P = m; if (now === "settings") draw(); }
  else if (m.kind === "tools") { T = m; if (now === "settings") draw(); }
  else if (m.kind === "preview") { preview = { ...m, seq:++seq }; if (now === "book") draw(); }
  else if (m.kind === "pageimg") { picture = m; if (m.path === S.current) pageNo = m.n; reset("left", "foot"); if (now === "book") draw(); }
  else if (m.kind === "own") ownOptions(m);
  else if (m.kind === "chapters") chapters(m);
  else if (m.kind === "report") showReport(m);
  else if (m.kind === "find") findBox();
  else if (m.kind === "toast") toast(m.text, m.undo ? () => act("undo") : null);
  else if (m.kind === "go") { const to = m.page; if (to !== now && !(to === "shelf" && now === "book")) frame.go(to); }
}
/* SumatraPDF is a window of its own on top of the page: it steps aside for anything the page puts over it */
new MutationObserver(() => S && placeReader()).observe(document.getElementById("app"), { childList:true, subtree:true });
addEventListener("resize", () => S && placeReader());
document.addEventListener("scroll", () => S && placeReader(), true);
addEventListener("dragover", e => e.preventDefault()); addEventListener("drop", e => e.preventDefault());
frame = K.frame(APP, document.getElementById("app"));
new QWebChannel(qt.webChannelTransport, channel => { K.prefs(channel.objects.kit); bridge = channel.objects.bridge; bridge.push.connect(receive); act("ready"); });
}
