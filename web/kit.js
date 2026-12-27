"use strict";
/* Kit2VR: the shared parts. Text always goes in as text, never as HTML (only K.art draws from fixed strings). */
const K = (() => {
  const NS = "http://www.w3.org/2000/svg";
  const ICONS = {
    star:"M12 3l2.6 5.6 6 .7-4.5 4.1 1.2 6L12 16.4 6.7 19.4l1.2-6L3.4 9.3l6-.7z", today:"M5 5h14v15H5zM5 9h14M9 3v4M15 3v4", later:"M6 4h12v17l-6-4-6 4z",
    clock:"M12 7v5l3 2M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16", tabs:"M4 8h13v12H4zM8 4h12v12", list:"M4 6h16M4 12h16M4 18h16", folder:"M3 6h6l2 2h10v11H3z", board:"M5 4h14v16H5zM9 4v16",
    find:"M10 4a6 6 0 1 1 0 12 6 6 0 0 1 0-12M15 15l5 5", theme:"M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10",
    gear:"M12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1",
    plus:"M12 5v14M5 12h14", check:"M5 12l5 5 9-10", refresh:"M20 11a8 8 0 1 0-2 6M20 4v7h-7", back:"M15 5l-7 7 7 7", mail:"M4 6h16v12H4zM4 7l8 6 8-6",
    doc:"M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5", quote:"M5 7h5v6c0 2-1 3-4 4M14 7h5v6c0 2-1 3-4 4", play:"M8 5l11 7-11 7z", pause:"M8 5v14M16 5v14", stop:"M6 6h12v12H6z",
    down:"M12 4v11M7 11l5 5 5-5M5 20h14", up:"M12 20V9M7 13l5-5 5 5M5 4h14", x:"M6 6l12 12M18 6L6 18", more:"M5 11.2a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6M12 11.2a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6M19 11.2a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6", link:"M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
    people:"M9 5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7M3 20c0-4 2.500-6 6-6s6 2 6 6M16 5.500a3.500 3.500 0 0 1 0 6.500M17.500 14.500c2.300.8 3.500 2.700 3.500 5.500", sliders:"M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4", log:"M4 5h16v14H4zM7 9l3 3-3 3M12 15h5",
    mic:"M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3M6 11a6 6 0 0 0 12 0M12 17v4", book:"M12 6c-2-1.500-5-2-8-2v14c3 0 6 .500 8 2 2-1.500 5-2 8-2V4c-3 0-6 .500-8 2zM12 6v14", shelf:"M4 20h16M6 20V5h3v15M9 20V8h4v12M14.500 20l-1-13 3-.500 1.500 13.500", image:"M4 5h16v14H4zM4 16l5-5 4 4 2-2 5 5M15 8.500h.01",
    wand:"M5 19L15 9M17 7l2-2M14 4v2M20 10h-2M18 13l1 1M11 5l-1-1", pen:"M5 19l1-4L16 5l3 3L9 18zM4 21h16", undo:"M9 7L4 12l5 5M4 12h10a5 5 0 0 1 0 10", news:"M4 5h13v14H6a2 2 0 0 1-2-2zM17 9h3v8a2 2 0 0 1-2 2M7 9h7M7 13h7", copy:"M8 8h11v12H8zM5 16V4h11", heart:"M12 20C5 15 4 11 4 9a4 4 0 0 1 8-1 4 4 0 0 1 8 1c0 2-1 6-8 11z", no:"M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16M6.500 6.500l11 11", sign:"M12 5a3.500 3.500 0 1 1 0 7 3.500 3.500 0 0 1 0-7M5 20c0-4 3-6 7-6s7 2 7 6", grid:"M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"
  };
  function h(sel, ...kids) {
    const [tag, ...cls] = sel.split("."); const e = document.createElement(tag || "div"); if (cls.length) e.className = cls.join(" ");
    const p = kids[0]; if (p && typeof p === "object" && !Array.isArray(p) && !(p instanceof Node)) { kids.shift();
      for (const [k, v] of Object.entries(p)) { if (v === undefined || v === null || v === false) continue;
        if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (k === "style") e.style.cssText = v; else if (k === "value" || k === "checked") e[k] = v; else e.setAttribute(k, v === true ? "" : v); } }
    for (const c of kids.flat(3)) if (c !== null && c !== undefined && c !== false) e.append(c); return e;
  }
  const fill = (box, ...kids) => { box.replaceChildren(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false)); return box; };
  const icon = name => { const s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "i"); s.setAttribute("aria-hidden", "true"); p.setAttribute("d", ICONS[name]); s.append(p); return s; };
  const art = svg => { const d = h("div.art"); d.innerHTML = svg; return d; };
  const btn = (label, fn, o = {}) => h("button.b" + (o.kind ? "." + o.kind.split(" ").join(".") : "") + (label ? "" : ".only"), { type:"button", onclick:ev => { ev.stopPropagation(); fn && fn(ev); }, title:o.title || (label ? null : o.name), "aria-label":label ? null : o.name, disabled:o.off }, o.icon && icon(o.icon), label, o.key && h("kbd", o.key));
  const seg = (opts, value, fn, name) => { const box = h("div.seg", { role:"group", "aria-label":name }); opts.forEach(o => { const [v, t] = Array.isArray(o) ? o : [o, o]; const b = h("button", { type:"button", "aria-pressed":String(v === value), onclick:() => { [...box.children].forEach(x => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", String(x === b)); }); fn && fn(v); } }, t); if (v === value) b.className = "on"; box.append(b); }); return box; };
  const sw = (label, on, fn, title) => h("label.sw", { title }, h("input", { type:"checkbox", role:"switch", checked:!!on, "aria-label":label ? null : title, onchange:e => fn && fn(e.target.checked) }), h("i"), label);
  const tick = (on, fn, name) => h("input.tick", { type:"checkbox", checked:!!on, "aria-label":name, onclick:e => e.stopPropagation(), onchange:e => fn && fn(e.target.checked) });
  const input = (value, o = {}) => h((o.rows ? "textarea" : "input") + ".in" + (o.cls ? "." + o.cls : ""), { type:o.type, rows:o.rows, min:o.min, max:o.max, value:value ?? "", placeholder:o.hint, "aria-label":o.name || o.hint, oninput:e => o.on && o.on(e.target.value, e), onkeydown:e => { if (e.key === "Enter" && o.enter) o.enter(e.target.value); } });
  const pick = (opts, value, fn, name) => h("select.in", { "aria-label":name, onchange:e => fn && fn(e.target.value) }, opts.map(o => { const x = h("option", o); if (o === value) x.selected = true; return x; }));
  const find = (hint, fn) => input("", { type:"search", hint, cls:"find", on:fn });
  const bar = p => h("div.bar", { role:"progressbar", "aria-valuenow":Math.round(p), "aria-valuemin":0, "aria-valuemax":100 }, h("i", { style:`width:${p}%` }));
  const field = (label, control, hint) => h("div.f", h("span", label), control, hint && h("span.hint", hint));
  /* settings page from a list: [title, [[label, type, value, hint], …]] */
  function settings(groups) {
    const box = h("div.set"), jump = h("div.jump");
    groups.forEach(([title, rows]) => { const s = h("section", h("h2", title), rows.map(([label, type, v, hint]) => {
      if (type === "sw") return h("div.f", h("span", label), sw("", v, null, label), hint && h("span.hint", hint));
      if (type === "btns") return field(label, h("div.line", v.map(t => btn(t, () => toast(t + ": done")))), hint);
      if (type === "text") return field(label, h("span.soft", v), hint);
      if (type === "seg") return field(label, h("div", seg(v, v[0], null, label)), hint);
      if (type === "pick") return field(label, pick(v, v[0], null, label), hint);
      if (type === "range") return field(label, h("div.line", rangeOf(v, label)), hint);
      if (type === "folder") return field(label, h("div.line", h("div.grow", input(v, { name:label })), btn("Browse", () => toast("Choose a folder")), btn("Open", () => toast("Folder opened"))), hint);
      return field(label, input(String(v), { type:type === "num" ? "number" : "text", name:label }), hint);
    })); box.append(s); jump.append(btn(title, () => s.scrollIntoView({ behavior:"smooth" }), { kind:"quiet" })); });
    return h("div", jump, box);
  }
  function rangeOf([min, max, v, unit], name, fn) { const out = h("span.num.small", v + (unit || "")); return [h("input", { type:"range", min, max, value:v, "aria-label":name, oninput:e => { out.textContent = e.target.value + (unit || ""); fn && fn(+e.target.value); } }), out]; }
  function table(cols, rows, o = {}) { return h("table.tbl", h("thead", h("tr", cols.map(c => h("th" + (c.r ? ".r" : ""), { style:c.w ? `width:${c.w}` : null }, typeof c === "string" ? c : c.t)))), h("tbody", rows.map((r, i) => h("tr", { ondblclick:() => o.open && o.open(i), oncontextmenu:e => { if (o.menu) menu(e, o.menu(i)); } }, r.map((c, j) => h("td" + (cols[j] && cols[j].r ? ".r" : ""), c)))))); }
  const empty = (title, text, action) => h("div.empty", h("h2", title), h("p.soft", text), action);

  let back = null;
  function trap(box, close) { box.addEventListener("keydown", e => { if (e.key === "Escape") { e.stopPropagation(); close(); } if (e.key !== "Tab") return; const f = [...box.querySelectorAll("button,input,select,textarea")].filter(x => !x.disabled); if (e.shiftKey && (document.activeElement === f[0] || document.activeElement === box)) { e.preventDefault(); f.at(-1).focus(); } else if (!e.shiftKey && document.activeElement === f.at(-1)) { e.preventDefault(); f[0].focus(); } }); }
  function dialog(title, body, buttons) {
    const from = document.activeElement, veil = h("div.veil"), close = () => { veil.remove(); if (from && from.isConnected) from.focus(); };
    const box = h("div.dlg", { role:"dialog", tabindex:"-1", "aria-modal":"true", "aria-label":title }, h("header", h("h2.grow", title), btn("", close, { icon:"x", name:"Close", kind:"quiet" })), h("div.in-dlg", body),
      h("footer", (buttons || [["Close"]]).map(([t, fn, kind]) => btn(t, () => { if (!fn || fn() !== false) close(); }, { kind }))));
    veil.addEventListener("mousedown", e => { if (e.target === veil) close(); }); trap(box, close); veil.append(box); host().append(veil); (box.querySelector(".in-dlg input,.in-dlg textarea") || box.querySelector("footer button")).focus(); return close;
  }
  function menu(ev, items) {
    ev.preventDefault(); ev.stopPropagation(); closeMenu(); const from = document.activeElement;
    back = h("div.menu", { role:"menu", tabindex:"-1" }, items.map(it => it ? h("button", { role:"menuitem", onmousemove:e => mark(e.currentTarget), onclick:() => { closeMenu(); it[1] ? it[1]() : toast(it[0] + ": done"); } }, it[0], it[2] && h("span.soft", it[2])) : h("hr")));
    host().append(back); const r = back.getBoundingClientRect(), t = ev.currentTarget && ev.type === "click" ? ev.currentTarget.getBoundingClientRect() : { left:ev.clientX, bottom:ev.clientY };
    back.style.left = Math.max(8, Math.min(t.left, innerWidth - r.width - 8)) + "px"; back.style.top = Math.max(8, Math.min(t.bottom + 4, innerHeight - r.height - 8)) + "px";
    const b = back.querySelectorAll("button"); const mark = x => { b.forEach(o => o.classList.toggle("at", o === x)); x.focus({ preventScroll:true }); };
    if (ev.type === "contextmenu") back.focus(); else mark(b[0]);
    back.addEventListener("keydown", e => { const i = [...b].indexOf(document.activeElement); if (e.key === "ArrowDown") { e.preventDefault(); mark(b[(i + 1) % b.length]); } if (e.key === "ArrowUp") { e.preventDefault(); mark(b[((i < 0 ? 0 : i) - 1 + b.length) % b.length]); } if (e.key === "Escape") { e.stopPropagation(); closeMenu(); from && from.focus(); } });
  }
  const closeMenu = () => { if (back) back.remove(); back = null; }; addEventListener("mousedown", e => { if (back && !back.contains(e.target)) closeMenu(); });
  let toastEl, toastT; function toast(text, undo) { toastEl && toastEl.remove(); clearTimeout(toastT); toastEl = h("div.toast", { role:"status" }, h("span", text), undo && h("button", { onclick:() => { toastEl.remove(); undo(); } }, "Undo")); host().append(toastEl); toastT = setTimeout(() => toastEl.remove(), undo ? 7000 : 2800); }
  const host = () => document.querySelector(".app") || document.body;
  const copy = async text => { try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Could not copy. Select the text and press Ctrl+C."); } };

  /* what the window remembers: K.prefs(channel.objects.kit) (kitprefs.py). Width of the menu, the page it opens on, the closed groups of the menu. */
  let store = null, saved = {}, applyPrefs = null, opened = false;
  const NORMAL = 236, width = w => Math.max(160, Math.min(480, Math.round(w)));
  function keep(key, value) { saved[key] = value; if (store) store.keep(key, JSON.stringify(value)); }
  const good = d => { const o = {}; if (!d || typeof d !== "object") return o; if (Number.isFinite(d.width) && d.width > 0) o.width = d.width; if (typeof d.start === "string" && d.start) o.start = d.start; if (Array.isArray(d.closed)) o.closed = d.closed.filter(t => typeof t === "string"); return o; };   // a damaged or odd value: the normal one
  function prefs(object) { store = object || null; try { saved = good(JSON.parse(store.saved)); } catch { saved = {}; } if (applyPrefs) applyPrefs(); }

  /* the frame: app = { id, name, logo, nav:[["Section",[[id,label,icon,count]]]], pages:{ id:(ctx)=>nodes }, keys, log } */
  function frame(app, root) {
    let timers = [], now, main; const every = (ms, fn) => timers.push(setInterval(fn, ms));
    const count = c => typeof c === "function" ? c() : c;
    const side = h("nav.side", { "aria-label":"Menu" });
    const places = app.nav.flatMap(([, rows]) => rows), first = places[0][0], normal = places.some(([id]) => id === app.start) ? app.start : first;
    const shut = title => !!title && Array.isArray(saved.closed) && saved.closed.includes(title);
    const startOn = (id, label) => { keep("start", id); toast("The app opens on: " + label); };
    const drawSide = () => side.replaceChildren(h("div.brand", h("img", { src:app.logo, alt:"" }), h("span.t", app.name)),
      ...app.nav.flatMap(([title, rows]) => [title && h("button.sec", { type:"button", "aria-expanded":String(!shut(title)), title:shut(title) ? "Open" : "Close", onclick:() => { keep("closed", shut(title) ? saved.closed.filter(t => t !== title) : [...(saved.closed || []), title]); drawSide(); } }, title), ...rows.map(([id, label, ic, c]) => h("button.nav" + (id === now ? ".on" : shut(title) ? ".shut" : ""), { title:label, "aria-current":id === now ? "page" : null, onclick:() => go(id), oncontextmenu:e => menu(e, [["Open the app on this page", () => startOn(id, label)]]) }, icon(ic), h("span.t.grow.cut", label), count(c) > 0 && h("span.n", String(count(c)))))]).filter(Boolean),
      h("div.end", h("button.nav", { title:"Start page", onclick:e => menu(e, places.map(([id, label]) => [label, () => startOn(id, label), id === (wanted() || normal) ? "now" : ""])) }, icon("today"), h("span.t.grow", "Start page")), h("button.nav", { title:"Activity log", onclick:log }, icon("log"), h("span.t.grow", "Activity log")), h("button.nav", { title:"Light or dark", onclick:() => { const r = document.documentElement; r.dataset.theme = r.dataset.theme === "dark" ? "light" : "dark"; app.onTheme && app.onTheme(r.dataset.theme); } }, icon("theme"), h("span.t.grow", "Light or dark"))));
    function log() { if (app.showLog) return app.showLog(main); const old = main.querySelector(".log"); if (old) return old.remove(); const list = h("ol", (app.log || []).map(([t, x, c]) => h("li", h("time", t), h("span" + (c ? "." + c : ""), x))));
      main.append(h("div.log", h("header", h("h3.grow", "Activity log"), sw("Errors only", false, on => [...list.children].forEach(li => li.hidden = on && !li.querySelector(".bad"))), btn("Copy", () => copy(list.innerText), { kind:"quiet" }), btn("Clear", () => list.replaceChildren(), { kind:"quiet" }), btn("Open logs folder", () => toast("Folder opened"), { kind:"quiet" }), btn("", () => main.querySelector(".log").remove(), { icon:"x", name:"Close", kind:"quiet" })), list)); }
    const ctx = { go, every, refresh:() => drawSide(), top:(title, ...tools) => h("header.top", h("h1", title), h("div.tools", tools)), page:(...k) => h("div.page", k), data:null, main:() => main };
    function go(id, data) { timers.forEach(clearInterval); timers = []; closeMenu(); now = id; ctx.data = data; drawSide(); main.replaceChildren(...[app.pages[id](ctx)].flat()); }
    main = h("main.main"); root.dataset.app = app.id;
    const setW = w => side.style.setProperty("--side-w", width(w) + "px"); let drag = false;
    const stop = () => { if (!drag) return; drag = false; grip.classList.remove("on"); keep("width", side.offsetWidth); };
    const grip = h("div.grip", { role:"separator", "aria-orientation":"vertical", "aria-label":"Width of the menu", title:"Drag to change the width. Double-click: normal width", tabindex:"0",
      onpointerdown:e => { if (e.button) return; e.preventDefault(); drag = true; grip.setPointerCapture(e.pointerId); grip.classList.add("on"); }, onpointermove:e => { if (drag) setW(e.clientX - side.getBoundingClientRect().left); }, onpointerup:stop, onpointercancel:stop,
      ondblclick:() => { setW(NORMAL); keep("width", NORMAL); }, onkeydown:e => { if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return; e.preventDefault(); e.stopPropagation(); setW(side.offsetWidth + (e.key === "ArrowRight" ? 16 : -16)); keep("width", side.offsetWidth); } });
    root.replaceChildren(side, grip, main);
    const wanted = () => places.some(([id]) => id === saved.start) ? saved.start : null;
    const onkey = e => { const at = e.target; if (e.altKey || e.metaKey || at.isContentEditable || /INPUT|TEXTAREA|SELECT/.test(at.tagName) || document.querySelector(".veil,.menu")) return; if (/^(Enter| )$/.test(e.key) && /^(BUTTON|A|SUMMARY)$/.test(at.tagName) && !("keys" in at.dataset)) return; const k = (e.ctrlKey ? "Ctrl+" : "") + (e.shiftKey && e.key.length === 1 ? "Shift+" : "") + (e.key.length === 1 ? e.key.toUpperCase() : e.key); const f = app.keys && app.keys[now] && app.keys[now][k]; if (f) { e.preventDefault(); f(ctx); } };
    addEventListener("keydown", onkey); const begin = !opened && wanted() || app.start || first; opened = true; if (saved.width) setW(saved.width); go(begin);
    applyPrefs = () => { if (saved.width) setW(saved.width); if (wanted() && now === normal && wanted() !== now) go(wanted()); else drawSide(); };
    return { go, refresh:drawSide, end() { timers.forEach(clearInterval); removeEventListener("keydown", onkey); } };
  }
  return { h, fill, icon, art, btn, seg, sw, tick, input, pick, find, bar, field, settings, rangeOf, table, empty, dialog, menu, toast, copy, prefs, frame };
})();
