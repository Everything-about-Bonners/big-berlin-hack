// Case page (case.html) "where am I" view: the same path map as the main page (shapes, done / now / next), at-a-glance
// cards, a calendar of the days left, progress by area, a deadline strip, steps table, papers, reminders, form fill.
// Uses buildSteps() + service() from path.js and el/$/api/state from app.js. Entry: window.bcCasePage.render(c).
// Pure helpers are exported for tests/test_casepage.py (run in Node).

const CP_DAY = 86400000;

// "2026-12-13" -> whole days from `today` (local midnight); null when not a date.
function cpDaysUntil(iso, today = new Date()) {
  if (!iso) return null;
  const d = new Date(`${String(iso).slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return null;
  const t = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((d - t) / CP_DAY);
}

function cpWhen(days, locale = "en") {
  if (days === null || days === undefined) return "";
  if (!/^en/i.test(locale) && typeof Intl !== "undefined" && Intl.RelativeTimeFormat) {   // "in 14 Tagen", "вчера"
    try { return new Intl.RelativeTimeFormat(locale, { numeric: "auto" }).format(days, "day"); } catch (_) { /* en */ }
  }
  if (days < 0) return `${-days} day${days === -1 ? "" : "s"} overdue`;
  if (days === 0) return "today";
  if (days === 1) return "tomorrow";
  return `in ${days} days`;
}

// Status of map step i for the saved position `cur` (same rule as the main map: before cur done, cur = now).
function cpStatus(i, cur) { return i < cur ? "done" : i === cur ? "cur" : "up"; }

// Checklist items of a map step (a stack holds several), so deadlines and papers follow the map's done state.
function cpItemsOf(n) {
  const out = [];
  if (n.item) out.push(n.item);
  for (const m of n.members || []) if (m.item && !out.includes(m.item)) out.push(m.item);
  return out;
}

// Everything the page shows, derived once from the case + the map steps.
function cpModel(c, steps, cur, today = new Date()) {
  const total = steps.length;
  const done = Math.min(cur, total);
  const withStatus = steps.map((n, i) => ({ n, i, st: cpStatus(i, cur), items: cpItemsOf(n) }));
  const shown = new Set(withStatus.flatMap((s) => s.items));
  const orphans = (c.checklist || []).filter((it) => !shown.has(it));
  const end = withStatus.find((s) => s.n.id === "end") || withStatus[withStatus.length - 1];
  if (end && orphans.length) end.items = [...end.items, ...orphans];
  const deadlines = [];
  withStatus.forEach((s) => s.items.forEach((it) => {
    const days = cpDaysUntil(it.due, today);
    if (days !== null) deadlines.push({ step: s, item: it, days, due: it.due });
  }));
  deadlines.sort((a, b) => a.days - b.days);
  const open = deadlines.filter((d) => d.step.st !== "done");
  const next = open.find((d) => d.days >= 0) || null;
  const overdue = open.filter((d) => d.days < 0);
  const papers = [];
  withStatus.forEach((s) => s.items.forEach((it) => (it.documents || []).forEach((p) => {
    const have = papers.find((x) => x.name.toLowerCase() === p.toLowerCase());
    if (have) { if (!have.steps.includes(s)) have.steps.push(s); } else papers.push({ name: p, steps: [s] });
  })));
  const fields = (c.preview && c.preview.fields) || [];
  const count = (st) => fields.filter((f) => f.status === st).length;
  const form = fields.length ? { total: fields.length, filled: count("filled"), missing: count("missing"),
    secure: count("secure_link"), signature: count("signature") } : null;
  return { total, done, pct: total ? Math.round((100 * done) / total) : 0, steps: withStatus,
    current: withStatus[Math.min(cur, total - 1)] || null, finished: cur >= total, deadlines, next, overdue, papers, form };
}

// Days from today to the deadline as calendar weeks (Mon..Sun rows), capped at `maxDays`. Each day:
// {iso, day, offset, weekend, today, deadline, reminder}; days before today in the first week are null.
function cpCalendar(today, deadlineDays, reminderIsos = [], maxDays = 42) {
  const t = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const span = Math.max(0, Math.min(deadlineDays ?? 13, maxDays - 1));
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const rem = new Set(reminderIsos.map((x) => String(x).slice(0, 10)));
  const lead = (t.getDay() + 6) % 7;            // Monday = 0
  const cells = Array(lead).fill(null);
  let working = 0;
  for (let k = 0; k <= span; k++) {
    const d = new Date(t.getFullYear(), t.getMonth(), t.getDate() + k);
    const weekend = d.getDay() === 0 || d.getDay() === 6;
    if (!weekend && k < span) working++;        // days you can still go to an office before the deadline day
    cells.push({ iso: iso(d), day: d.getDate(), month: d.getMonth(), offset: k, weekend, today: k === 0,
      deadline: deadlineDays !== null && deadlineDays !== undefined && k === deadlineDays, reminder: rem.has(iso(d)) });
  }
  while (cells.length % 7) cells.push(null);
  const weeks = [];
  for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
  return { weeks, working, days: span, capped: deadlineDays !== null && deadlineDays !== undefined && deadlineDays > maxDays - 1 };
}

// ISO date n months after `today` (day clamped to the month's end): the time-frame chips ("in 3 months").
function cpAddMonths(today, n) {
  const y = today.getFullYear(), m = today.getMonth() + n;
  const last = new Date(y, m + 1, 0).getDate();
  const d = new Date(y, m, Math.min(today.getDate(), last));
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// Months from this month to the last mark (at least `min`, at most `max`), each with the marks that fall in it:
// marks = [{iso, kind: "arrival" | "deadline" | "sms", title}]. For plans months ahead, where a day grid is too long.
function cpMonths(today, marks, min = 3, max = 24) {
  const start = new Date(today.getFullYear(), today.getMonth(), 1);
  const idx = (iso) => { const d = new Date(`${String(iso).slice(0, 10)}T12:00:00`);
    return (d.getFullYear() - start.getFullYear()) * 12 + d.getMonth() - start.getMonth(); };
  const valid = marks.filter((x) => x && x.iso && !Number.isNaN(idx(x.iso)) && idx(x.iso) >= 0);
  const n = Math.min(max, Math.max(min, ...valid.map((x) => idx(x.iso) + 1)));
  const months = Array.from({ length: n }, (_, k) => {
    const d = new Date(start.getFullYear(), start.getMonth() + k, 1);
    return { y: d.getFullYear(), m: d.getMonth(), now: k === 0, marks: [] };
  });
  valid.forEach((x) => {
    const k = idx(x.iso), day = Number(String(x.iso).slice(8, 10));
    if (k >= n) return;
    const same = months[k].marks.find((y) => y.kind === x.kind && y.day === day);   // one mark per day and kind
    if (same) same.title += `; ${x.title}`; else months[k].marks.push({ ...x, day });
  });
  months.forEach((mo) => mo.marks.sort((a, b) => a.day - b.day));
  return months;
}

// Progress per area (same 0-100 % scale): steps, papers ready, form fields, signatures. Areas with nothing are left out.
function cpAreas(m) {
  const out = [{ key: "steps", label: "Steps", done: m.done, total: m.total }];
  if (m.papers.length) out.push({ key: "papers", label: "Papers ready", total: m.papers.length,
    done: m.papers.filter((p) => p.steps.every((s) => s.st === "done")).length });
  if (m.form) {
    out.push({ key: "fields", label: "Form fields filled", done: m.form.filled, total: m.form.total - m.form.secure - m.form.signature });
    if (m.form.signature) out.push({ key: "sign", label: "Signatures", done: m.finished ? m.form.signature : 0, total: m.form.signature });
  }
  return out.filter((a) => a.total > 0).map((a) => ({ ...a, pct: Math.round((100 * Math.min(a.done, a.total)) / a.total) }));
}

// Break a label into lines of at most `max` characters (words kept whole; a long word is cut).
function cpWrap(text, max, lines = 3) {
  const words = String(text || "").split(/\s+/).filter(Boolean);
  const out = [];
  let line = "";
  for (const w of words) {
    const word = w.length > max ? `${w.slice(0, max - 1)}…` : w;
    if (!line) line = word;
    else if ((line + " " + word).length <= max) line += " " + word;
    else { out.push(line); line = word; }
  }
  if (line) out.push(line);
  if (out.length > lines) { out.length = lines; out[lines - 1] = `${out[lines - 1].replace(/…$/, "").slice(0, max - 1)}…`; }
  return out;
}

if (typeof module !== "undefined") {
  module.exports = { cpDaysUntil, cpWhen, cpStatus, cpItemsOf, cpModel, cpWrap, cpCalendar, cpAreas, cpAddMonths, cpMonths };
}

// ---------------------------------------------------------------- browser
if (typeof document !== "undefined" && document.getElementById("case-content")) (function () {
  const NS = "http://www.w3.org/2000/svg";
  const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const S = (tag, attrs = {}, ...kids) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) n.setAttribute(k, v);
    n.bcAppend(...kids.filter((k) => k !== null && k !== undefined && k !== false));
    return n;
  };
  const H = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") n.className = v; else n.setAttribute(k, v === true ? "" : v);
    }
    n.bcAppend(...kids.filter((k) => k !== null && k !== undefined && k !== false));
    return n;
  };
  const loc = () => document.documentElement.lang || "en-GB";   // the interface language (web/i18n.js)
  const tt = (x) => (window.bcT ? window.bcT(x) : x);           // fixed phrases ("Fill the form") in that language
  const fmt = (iso, opts = { day: "numeric", month: "short" }) =>
    new Date(`${String(iso).slice(0, 10)}T12:00:00`).toLocaleDateString(loc(), opts);
  const STATUS_TEXT = { done: "Done", cur: "Now", up: "Next" };
  let last = null;   // { c, steps, cur } for re-layout on resize

  // ---------- shapes (same vocabulary as the main map, web/path.css) ----------
  // Returns an SVG group centred at 0,0. size: 1 = map, smaller for icons.
  function shape(type, st, k = 1, opts = {}) {
    const g = S("g", { class: `cp-shape t-${type} s-${st}` });
    const R = { step: 26, document: 24, form: 0, secure: 25, appointment: 21, goal: 34 }[type] ?? 26;
    const body = (extra = {}) => {
      if (type === "document") return S("rect", { x: -24 * k, y: -24 * k, width: 48 * k, height: 48 * k, rx: 10 * k, ...extra });
      if (type === "secure") return S("rect", { x: -25 * k, y: -25 * k, width: 50 * k, height: 50 * k, rx: 16 * k, class: "cp-dash", ...extra });
      if (type === "appointment") return S("rect", { x: -21 * k, y: -21 * k, width: 42 * k, height: 42 * k, rx: 7 * k, transform: "rotate(45)", ...extra });
      if (type === "form") {
        const w = 21 * k, h = 27 * k, f = 9 * k;
        return S("path", { d: `M${-w},${-h} H${w - f} L${w},${-h + f} V${h} H${-w} Z`, ...extra });
      }
      return S("circle", { r: R * k, ...extra });
    };
    if (opts.stack) {   // a pile of papers: two sheets behind
      g.bcAppend(body({ class: "cp-sheet", transform: `translate(${10 * k},${-10 * k})` }),
        body({ class: "cp-sheet", transform: `translate(${5 * k},${-5 * k})` }));
    }
    if (type === "goal") g.bcAppend(S("circle", { r: (R + 6) * k, class: "cp-ring" }));
    g.bcAppend(body({ class: `cp-body${type === "secure" ? " cp-dash" : ""}` }));
    if (type === "form") {
      const w = 21 * k, h = 27 * k, f = 9 * k;
      g.bcAppend(S("path", { d: `M${w - f},${-h} V${-h + f} H${w}`, class: "cp-fold" }));
    }
    if (opts.glyph !== undefined) {
      const t = S("text", { class: "cp-glyph", "text-anchor": "middle", dy: "0.35em", "font-size": (type === "goal" ? 10 : 15) * k });
      t.textContent = opts.glyph;
      g.bcAppend(t);
    }
    if (opts.count) {
      g.bcAppend(S("g", { class: "cp-count", transform: `translate(${22 * k},${-30 * k})` },
        S("rect", { x: -13, y: -9, width: 26, height: 18, rx: 9 }),
        Object.assign(S("text", { "text-anchor": "middle", dy: "0.35em" }), { textContent: `×${opts.count}` })));
    }
    return g;
  }
  const icon = (type, st = "up", size = 28) => {
    const svg = S("svg", { class: "cp-icon", width: size, height: size, viewBox: "-32 -32 64 64", "aria-hidden": "true" });
    svg.bcAppend(shape(type, st, type === "goal" ? 0.78 : 0.95));
    return svg;
  };

  // ---------- the map ----------
  function drawMap(box, steps, cur) {
    const W = Math.max(300, box.clientWidth || 900);
    const phone = W < 640;
    const L = new Set(steps.map((n) => n.t)).size;
    const maxK = Math.max(...steps.map((n) => n.k || 1));
    const rows = Math.max(...steps.map((n) => n.tn)) || 1;
    let Hh = phone ? 70 + (L - 1) * 150 + 120 : Math.min(720, Math.max(360, 175 * maxK + 190));
    const top = 64, bottom = phone ? 110 : 96;
    const pos = {};
    steps.forEach((n) => {
      const x = phone ? 56 + n.nx * (W - 112) : 70 + n.t * (W - 140);
      const y = phone ? top + (n.tn / rows) * (Hh - top - bottom) : top + n.wy * (Hh - top - bottom) - (maxK > 1 ? 0 : 10);
      pos[n.id] = { x, y, r: n.r * 0.8 };
    });
    // Crop to the drawing: the top shape sits 40px below the edge, the lowest label ends 24px above it.
    const ys = Object.values(pos);
    const shift = Math.min(...ys.map((p) => p.y - p.r)) - 40;
    ys.forEach((p) => { p.y -= shift; });
    Hh = Math.max(...ys.map((p) => p.y + p.r)) + 26 + 3 * 17 + 18 + 24;
    const colGap = L > 1 ? (W - 140) / (L - 1) : W;
    // Characters per label line: the room to the next shape (columns on wide screens, siblings in a row on phones).
    const charsFor = (n) => (phone ? (n.k > 1 ? Math.max(9, Math.floor(((W - 112) * Math.min(0.46, 0.9 / n.k)) / 7.4)) : 22)
      : Math.max(11, Math.min(22, Math.floor(colGap / 7.4))));

    const svg = S("svg", { class: "cp-map-svg", viewBox: `0 0 ${W} ${Hh}`, width: W, height: Hh, role: "img",
      "aria-label": `Your path: ${Math.min(cur, steps.length)} of ${steps.length} steps done. Now: ${steps[cur]?.title || "all done"}.` });
    svg.bcAppend(S("defs", {},
      S("marker", { id: "cp-arrow-ink", viewBox: "0 0 10 10", refX: 8, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
        S("path", { d: "M0,0 L10,5 L0,10 z", class: "cp-ah-ink" })),
      S("marker", { id: "cp-arrow-mut", viewBox: "0 0 10 10", refX: 8, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
        S("path", { d: "M0,0 L10,5 L0,10 z", class: "cp-ah-mut" }))));

    const idx = (id) => steps.findIndex((n) => n.id === id);
    const edges = S("g", { class: "cp-edges" });
    steps.forEach((n) => n.deps.forEach((a) => {
      const A = pos[a], B = pos[n.id];
      if (!A || !B) return;
      const ra = A.r + 10, rb = B.r + 14;
      let Sx, Sy, Ex, Ey;
      if (phone) {
        const side = Math.abs(B.x - A.x) < A.r * 2 ? 0 : Math.sign(B.x - A.x);
        [Sx, Sy] = side ? [A.x + side * ra, A.y] : [A.x, A.y + ra + 58];
        [Ex, Ey] = [B.x, B.y - rb];
      } else {
        [Sx, Sy, Ex, Ey] = [A.x + ra, A.y, B.x - rb, B.y];
      }
      const dx = Ex - Sx, dy = Ey - Sy, len = Math.hypot(dx, dy) || 1, up = dx >= 0 ? 1 : -1, k = 0.1 * Math.abs(dx);
      const Cx = (Sx + Ex) / 2 + (up * dy / len) * k, Cy = (Sy + Ey) / 2 - (up * dx / len) * k;
      const doneEdge = idx(a) < cur;
      edges.bcAppend(S("path", { d: `M${Sx},${Sy} Q${Cx},${Cy} ${Ex},${Ey}`, class: doneEdge ? "done" : "",
        "marker-end": `url(#cp-arrow-${doneEdge ? "ink" : "mut"})` }));
    }));
    svg.bcAppend(edges);
    // Moving from abroad: divider between the steps before entering Germany and those after arrival.
    const phase = (n) => cpItemsOf(n)[0]?.phase || null;
    const pb = steps.filter((n) => phase(n) === "before_entry").map((n) => pos[n.id]);
    const pa = steps.filter((n) => phase(n) === "after_entry").map((n) => pos[n.id]);
    if (pb.length && pa.length) {
      const g = S("g", { class: "cp-entry" });
      if (!phone) {
        const l = Math.max(...pb.map((p) => p.x)), r = Math.min(...pa.map((p) => p.x)), x = (l + r) / 2;
        if (l < r) g.bcAppend(S("line", { x1: x, x2: x, y1: 14, y2: Hh - 14 }),
          Object.assign(S("text", { x: x + 8, y: 26 }), { textContent: "You enter Germany" }));
      } else {
        const t = Math.max(...pb.map((p) => p.y)), b = Math.min(...pa.map((p) => p.y));
        const y = b - Math.min(...pa.map((p) => p.r)) - 24;
        if (t < b) g.bcAppend(S("line", { x1: 8, x2: W - 8, y1: y, y2: y }),
          Object.assign(S("text", { x: 10, y: y - 6 }), { textContent: "You enter Germany" }));
      }
      svg.bcAppend(g);
    }

    const nodes = S("g", { class: "cp-nodes" });
    steps.forEach((n, i) => {
      const p = pos[n.id], st = cpStatus(i, cur);
      const g = S("g", { class: `cp-node s-${st}`, transform: `translate(${p.x},${p.y})` });
      g.style.setProperty("--d", `${Math.min(i, 10) * 70}ms`);
      g.bcAppend(S("title", {}, `${n.title}${n.sub ? ` (${n.sub})` : ""}: ${STATUS_TEXT[st]}`));
      if (st === "cur") g.bcAppend(S("circle", { r: p.r + 16, class: "cp-halo" }));
      const stack = (n.members || []).length >= 2;
      g.bcAppend(shape(n.type, st, 1, { glyph: st === "done" ? "✓" : n.type === "goal" ? "GOAL" : String(i),
        stack, count: stack ? n.members.length : 0 }));
      const chars = charsFor(n);
      const label = S("text", { class: "cp-label", "text-anchor": "middle", y: p.r + 26 });
      cpWrap(tt(n.title), chars, 3).forEach((line, j) => label.bcAppend(Object.assign(S("tspan", { x: 0, dy: j ? "1.2em" : 0 }), { textContent: line })));
      g.bcAppend(label);
      if (n.sub) {
        const item = cpItemsOf(n)[0];
        const days = item ? cpDaysUntil(item.due) : null;
        const urgent = st !== "done" && days !== null && days <= 3;
        const lines = Math.min(3, cpWrap(tt(n.title), chars, 3).length);
        const sub = S("text", { class: `cp-sub${urgent ? " is-urgent" : ""}`, "text-anchor": "middle", y: p.r + 26 + lines * 17 + 2 });
        sub.textContent = cpWrap(tt(n.sub), chars + 4, 1)[0] || "";
        g.bcAppend(sub);
      }
      nodes.bcAppend(g);
    });
    svg.bcAppend(nodes);
    box.replaceChildren(svg);
    if (!RM) box.classList.add("cp-animate");
  }

  // ---------- at-a-glance cards ----------
  function ring(pct, size = 76) {
    const r = size / 2 - 6, C = 2 * Math.PI * r;
    return S("svg", { class: "cp-ring-svg", width: size, height: size, viewBox: `0 0 ${size} ${size}`, "aria-hidden": "true" },
      S("circle", { cx: size / 2, cy: size / 2, r, class: "cp-ring-bg" }),
      S("circle", { cx: size / 2, cy: size / 2, r, class: "cp-ring-fg", "stroke-dasharray": `${(C * pct) / 100} ${C}`,
        transform: `rotate(-90 ${size / 2} ${size / 2})` }));
  }

  function glance(m, caseId) {
    const cards = [];
    // 1. progress
    cards.push(H("div", { class: "cp-tile" },
      H("div", { class: "bc-label" }, "PROGRESS"),
      H("div", { class: "cp-tile-row" }, ring(m.pct),
        H("div", {}, H("div", { class: "cp-big" }, H("span", { "data-no-i18n": "1" }, `${m.done}`), H("small", { "data-no-i18n": "1" }, ` / ${m.total}`)),
          H("div", { class: "bc-faint-text" }, "steps done")))));
    // 2. now
    const cur = m.current;
    cards.push(H("div", { class: `cp-tile cp-tile-now${m.finished ? " is-done" : ""}` },
      H("div", { class: "bc-label" }, m.finished ? "ALL DONE" : "DO THIS NOW"),
      m.finished ? H("div", { class: "cp-tile-title" }, "Every step is done.")
        : H("div", { class: "cp-tile-row" }, icon(cur.n.type, "cur", 40),
          H("div", { class: "cp-tile-text" }, H("div", { class: "cp-tile-title", "data-no-i18n": "1" }, tt(cur.n.title)),
            cur.n.sub ? H("div", { class: "bc-faint-text bc-mono", "data-no-i18n": "1" }, tt(cur.n.sub)) : null)),
      H("a", { class: "cp-tile-link", href: `/?case=${encodeURIComponent(caseId)}` }, m.finished ? "Open the map" : "Work on it", " →")));
    // 3. next deadline
    const nx = m.next, od = m.overdue[0];
    const dl = od || nx;
    const urgent = dl && dl.days <= 3;
    cards.push(H("div", { class: `cp-tile cp-tile-deadline${od ? " is-overdue" : urgent ? " is-urgent" : ""}` },
      H("div", { class: "bc-label" }, od ? "OVERDUE" : "NEXT DEADLINE"),
      dl ? H("div", { class: "cp-tile-row" },
        H("div", { class: "cp-cal", "aria-hidden": "true" },
          H("span", { class: "cp-cal-m", "data-no-i18n": "1" }, fmt(dl.due, { month: "short" })),
          H("span", { class: "cp-cal-d", "data-no-i18n": "1" }, fmt(dl.due, { day: "numeric" }))),
        H("div", { class: "cp-tile-text" },
          H("div", { class: "cp-tile-title", "data-no-i18n": "1" }, cpWhen(dl.days, loc())),
          H("div", { class: "bc-faint-text", "data-no-i18n": "1" }, dl.item.title)))
        : H("div", { class: "cp-tile-title" }, "No fixed date yet")));
    // 4. form + papers
    const f = m.form;
    const fpct = f ? Math.round((100 * f.filled) / f.total) : 0;
    cards.push(H("div", { class: "cp-tile" },
      H("div", { class: "bc-label" }, "FORM & PAPERS"),
      f ? H("div", {},
        H("div", { class: "cp-tile-title" }, H("span", { "data-no-i18n": "1" }, `${f.filled} of ${f.total}`), " ", H("span", {}, "fields filled")),
        H("div", { class: "cp-bar", role: "img", "aria-label": `${fpct}% of the form filled` }, H("span", { style: `width:${fpct}%` })))
        : H("div", { class: "cp-tile-title" }, "Form not started"),
      H("div", { class: "cp-papers-mini" }, ...m.papers.slice(0, 6).map((p) => icon("document", p.steps.every((s) => s.st === "done") ? "done" : "up", 18)),
        H("span", { class: "bc-faint-text" }, H("span", { "data-no-i18n": "1" }, `${m.papers.length}`), " ", H("span", {}, m.papers.length === 1 ? "paper to bring" : "papers to bring")))));
    return cards;
  }

  // ---------- deadline strip ----------
  function timeline(box, m) {
    const list = m.deadlines;
    if (!list.length) { box.replaceChildren(); box.hidden = true; return; }
    box.hidden = false;
    const W = Math.max(300, box.clientWidth || 800), Hh = 132, padL = 34, padR = 34, axis = 70;
    const minD = Math.min(0, ...list.map((d) => d.days)), maxD = Math.max(14, ...list.map((d) => d.days)) + 2;
    const x = (d) => padL + ((d - minD) / (maxD - minD)) * (W - padL - padR);
    const svg = S("svg", { class: "cp-tl-svg", viewBox: `0 0 ${W} ${Hh}`, width: W, height: Hh, role: "img",
      "aria-label": `Deadlines: ${list.map((d) => `${d.item.title}, ${fmt(d.due)}`).join("; ")}` });
    svg.bcAppend(S("line", { x1: padL, x2: W - padR, y1: axis, y2: axis, class: "cp-tl-axis" }));
    if (maxD - minD <= 70) {          // weeks for short plans, month starts for long ones
      for (let d = Math.ceil(minD / 7) * 7; d <= maxD; d += 7) {
        svg.bcAppend(S("line", { x1: x(d), x2: x(d), y1: axis - 4, y2: axis + 4, class: "cp-tl-tick" }));
      }
    } else {
      const t = new Date(); t.setHours(0, 0, 0, 0);
      for (let k = 0; k < 40; k++) {
        const first = new Date(t.getFullYear(), t.getMonth() + k, 1);
        const d = Math.round((first - t) / CP_DAY);
        if (d > maxD) break;
        if (d > minD) svg.bcAppend(S("line", { x1: x(d), x2: x(d), y1: axis - 4, y2: axis + 4, class: "cp-tl-tick" }));
      }
    }
    if (minD < 0) svg.bcAppend(S("rect", { x: x(minD), y: axis - 3, width: x(0) - x(minD), height: 6, class: "cp-tl-late" }));
    const nx = m.next ? x(m.next.days) : x(0);
    svg.bcAppend(S("rect", { x: x(0), y: axis - 3, width: Math.max(0, nx - x(0)), height: 6, rx: 3, class: "cp-tl-run" }));
    // today
    svg.bcAppend(S("g", { transform: `translate(${x(0)},${axis})`, class: "cp-tl-today" },
      S("circle", { r: 6 }), Object.assign(S("text", { y: 30, "text-anchor": "middle" }), { textContent: "Today" })));
    // one marker per date (several steps can share a deadline); labels alternate above/below when close,
    // and hug the edges instead of running out of the box
    const groups = [];
    list.forEach((d) => {
      const g = groups.find((x) => x.due === d.due);
      if (g) g.items.push(d); else groups.push({ due: d.due, days: d.days, items: [d] });
    });
    let lastX = -1e9, flip = false;
    groups.forEach((grp) => {
      const px = x(grp.days);
      if (px - lastX < 120) flip = !flip; else flip = false;
      lastX = px;
      const open = grp.items.filter((d) => d.step.st !== "done");
      const lead = open[0] || grp.items[0];
      const st = lead.step.st, late = st !== "done" && grp.days < 0;
      const g = S("g", { transform: `translate(${px},${axis})`, class: `cp-tl-mark s-${st}${late ? " is-late" : ""}` });
      g.bcAppend(shape(lead.step.n.type === "goal" ? "step" : lead.step.n.type, st, 0.42));
      const anchor = px > W - 80 ? "end" : px < 80 ? "start" : "middle";
      const ly = flip ? 36 : -24;
      const t1 = S("text", { y: ly, "text-anchor": anchor, class: "cp-tl-date" });
      t1.textContent = `${fmt(grp.due)}${late ? " · late" : ""}`;
      const t2 = S("text", { y: ly + (flip ? 14 : -14), "text-anchor": anchor, class: "cp-tl-title" });
      t2.textContent = grp.items.length > 1 ? `${grp.items.length} steps due` : cpWrap(lead.item.title, 20, 1)[0];
      g.bcAppend(t1, t2, S("title", {}, grp.items.map((d) => `${d.item.title}: ${fmt(d.due)} (${cpWhen(d.days, loc())})`).join("\n")));
      svg.bcAppend(g);
    });
    box.replaceChildren(svg);
  }

  // ---------- steps table ----------
  function stepsTable(table, m) {
    const head = H("thead", {}, H("tr", {}, H("th", { scope: "col" }, ""), H("th", { scope: "col" }, "Step"),
      H("th", { scope: "col" }, "When"), H("th", { scope: "col" }, "Status")));
    const rows = m.steps.filter((s) => s.n.id !== "goal").map((s) => {
      const it = s.items[0];
      const days = it ? cpDaysUntil(it.due) : null;
      const urgent = s.st !== "done" && days !== null && days <= 3;
      const titleCell = H("td", { class: "cp-step-cell" });
      const details = [];
      s.items.forEach((x) => {
        if (s.items.length > 1) details.push(H("div", { class: "cp-member", "data-no-i18n": "1" }, `• ${x.title}`));
        if (x.detail) details.push(H("p", { class: "cp-detail", "data-no-i18n": "1" }, x.detail));
        if ((x.sources || []).length) {
          details.push(H("div", { class: "source-chips" }, ...x.sources.map((src) =>
            H("a", { class: "source-chip", href: src.url, target: "_blank", rel: "noopener" },
              H("span", { class: "source-title", "data-no-i18n": "1" }, src.title),
              H("span", { class: "source-date" }, `as of ${src.as_of}`)))));
        }
      });
      if (details.length) {
        titleCell.bcAppend(H("details", {}, H("summary", { "data-no-i18n": "1" }, tt(s.n.title)), ...details));
      } else titleCell.bcAppend(H("span", { class: "cp-step-title", "data-no-i18n": "1" }, tt(s.n.title)));
      const when = it && it.due ? H("span", {}, H("span", { class: "bc-mono", "data-no-i18n": "1" }, fmt(it.due)),
        s.st !== "done" ? H("span", { class: `cp-when${urgent ? " is-urgent" : ""}`, "data-no-i18n": "1" }, cpWhen(days, loc())) : null)
        : H("span", { class: "bc-mono bc-faint", "data-no-i18n": "1" }, tt(s.n.sub) || "—");
      return H("tr", { class: `s-${s.st}` },
        H("td", { class: "cp-shape-cell" }, icon(s.n.type, s.st, 30)),
        titleCell, H("td", { class: "cp-when-cell" }, when),
        H("td", {}, H("span", { class: `cp-chip s-${s.st}` }, s.n.id === "end" && s.st !== "done" ? "Goal" : STATUS_TEXT[s.st])));
    });
    // divider row where the steps after arrival in Germany start
    const shown = m.steps.filter((s) => s.n.id !== "goal");
    const k = shown.findIndex((s) => s.items[0]?.phase === "after_entry");
    if (k > 0 && shown.slice(0, k).some((s) => s.items[0]?.phase === "before_entry")) {
      rows.splice(k, 0, H("tr", { class: "cp-entry-row" }, H("td", { colspan: "4" }, H("span", {}, "You enter Germany"))));
    }
    table.replaceChildren(head, H("tbody", {}, ...rows));
  }

  function papersList(ul, m) {
    if (!m.papers.length) { ul.replaceChildren(H("li", { class: "bc-faint-text" }, "No papers listed for this case.")); return; }
    ul.replaceChildren(...m.papers.map((p) => {
      const ready = p.steps.every((s) => s.st === "done");
      return H("li", { class: `cp-paper${ready ? " is-done" : ""}` }, icon("document", ready ? "done" : "up", 24),
        H("div", {}, H("div", { class: "cp-paper-name", "data-no-i18n": "1" }, p.name),
          H("div", { class: "bc-faint-text" }, H("span", {}, "for step"), " ",
            H("span", { "data-no-i18n": "1" }, p.steps.map((s) => s.i).join(", ")))));
    }));
  }

  function reminders(ul, list) {
    if (!(list || []).length) { ul.replaceChildren(H("li", { class: "bc-faint-text" }, "No reminders. Verify your phone to get an SMS before each deadline.")); return; }
    ul.replaceChildren(...list.map((r) => {
      const d = new Date(r.send_at);
      return H("li", { class: `cp-rem s-${r.status}` },
        H("span", { class: "cp-rem-dot", "aria-hidden": "true" }),
        H("div", {}, H("div", { class: "bc-mono cp-rem-when", "data-no-i18n": "1" },
          d.toLocaleDateString(loc(), { day: "numeric", month: "short" }), " · ",
          d.toLocaleTimeString(loc(), { hour: "2-digit", minute: "2-digit" })),
        H("div", { class: "cp-rem-text", "data-no-i18n": "1" }, r.text)),
        H("span", { class: `cp-chip s-${r.status === "sent" ? "done" : r.status === "failed" ? "late" : "up"}` }, r.status));
    }));
  }

  function formBlock(m, c) {
    const meta = $("cp-form-meta"), bar = $("cp-formbar"), table = $("case-preview"), det = $("cp-form-details");
    const sum = $("case-status-summary");
    const f = m.form;
    if (!f) {
      meta.textContent = "";
      bar.replaceChildren(H("p", { class: "bc-faint-text" }, c.form_id ? "Not started yet. Open the map and fill the form step: we pre-fill what you told us."
        : "This case has no form we can fill for you."));
      det.hidden = true;
      if (sum) sum.textContent = "";
      return;
    }
    det.hidden = false;
    if (sum) {
      sum.textContent = `${f.filled} filled · ${f.secure} wait for secure link · ${f.signature} need your signature`;
    }
    meta.replaceChildren(H("span", { class: "bc-mono", "data-no-i18n": "1" }, `${Math.round((100 * f.filled) / f.total)}%`));
    const seg = (n, cls, label) => (n ? H("span", { class: `cp-seg ${cls}`, style: `flex:${n}`, title: `${n} ${label}` }) : null);
    bar.replaceChildren(
      H("div", { class: "cp-stack-bar", role: "img", "aria-label": `${f.filled} filled, ${f.missing} missing, ${f.secure} secure, ${f.signature} to sign` },
        seg(f.filled, "is-filled", "filled"), seg(f.secure, "is-secure", "secure"), seg(f.signature, "is-sign", "to sign"), seg(f.missing, "is-missing", "missing")),
      H("ul", { class: "cp-key" },
        H("li", {}, H("i", { class: "is-filled" }), H("b", { "data-no-i18n": "1" }, String(f.filled)), " ", H("span", {}, "filled")),
        H("li", {}, H("i", { class: "is-secure" }), H("b", { "data-no-i18n": "1" }, String(f.secure)), " ", H("span", {}, "secure (SMS)")),
        H("li", {}, H("i", { class: "is-sign" }), H("b", { "data-no-i18n": "1" }, String(f.signature)), " ", H("span", {}, "sign by hand")),
        H("li", {}, H("i", { class: "is-missing" }), H("b", { "data-no-i18n": "1" }, String(f.missing)), " ", H("span", {}, "missing"))));
    const order = { missing: 0, secure_link: 1, signature: 2, filled: 3 };
    const label = { missing: "missing", secure_link: "secure", signature: "sign", filled: "filled" };
    const fields = [...c.preview.fields].sort((a, b) => order[a.status] - order[b.status]);
    table.replaceChildren(
      H("thead", {}, H("tr", {}, H("th", { scope: "col" }, "Field"), H("th", { scope: "col" }, "Value"), H("th", { scope: "col" }, "Status"))),
      H("tbody", {}, ...fields.map((fl) => H("tr", { class: `f-${fl.status}` },
        H("td", {}, H("span", { "data-no-i18n": "1" }, fl.label_de), fl.label && fl.label !== fl.label_de ? H("small", { "data-no-i18n": "1" }, fl.label) : null),
        H("td", { class: "cp-val", "data-no-i18n": "1" }, fl.value || "—"),
        H("td", {}, H("span", { class: `cp-chip f-${fl.status}` }, label[fl.status] || fl.status))))));
    det.querySelector("summary").replaceChildren(H("span", {}, "Show all fields"), " ", H("span", { class: "bc-mono", "data-no-i18n": "1" }, `(${f.total})`));
  }

  // ---------- where you stand: calendar of the days left + progress by area ----------
  // weekday and month names in the interface language (Intl), recomputed on every render
  let WEEKDAYS = [], MONTHS = [];
  const names = () => {
    const wd = new Intl.DateTimeFormat(loc(), { weekday: "short" }), mo = new Intl.DateTimeFormat(loc(), { month: "short" });
    WEEKDAYS = Array.from({ length: 7 }, (_, k) => wd.format(new Date(2026, 0, 5 + k)));   // 5 Jan 2026 is a Monday
    MONTHS = Array.from({ length: 12 }, (_, k) => mo.format(new Date(2026, k, 15)));
  };

  function calendarBlock(m, c) {
    const dl = m.overdue[0] || m.next;
    const box = H("div", { class: "cp-cal-block" });
    if (dl && dl.days < 0) {   // overdue: no countdown, say it plainly
      box.bcAppend(H("div", { class: "cp-count-head is-overdue" },
        H("div", { class: "cp-count-big", "data-no-i18n": "1" }, `${-dl.days}`),
        H("div", {}, H("div", { class: "cp-count-unit" }, -dl.days === 1 ? "day overdue" : "days overdue"),
          H("div", { class: "bc-faint-text", "data-no-i18n": "1" }, `${dl.item.title} · ${fmt(dl.due)}`))));
      return box;
    }
    if (dl && dl.days > 42) return monthsBlock(m, c, box, dl);
    const cal = cpCalendar(new Date(), dl ? dl.days : null, (c.reminders || []).map((r) => r.send_at));
    box.bcAppend(H("div", { class: `cp-count-head${dl && dl.days <= 3 ? " is-urgent" : ""}` },
      H("div", { class: "cp-count-big", "data-no-i18n": "1" }, dl ? String(dl.days) : "—"),
      H("div", {},
        H("div", { class: "cp-count-unit" }, dl ? (dl.days === 1 ? "day left" : "days left") : "No fixed deadline yet"),
        dl ? H("div", { class: "bc-faint-text" }, H("span", { "data-no-i18n": "1" }, `${cal.working}`), " ",
          H("span", {}, cal.working === 1 ? "working day before the deadline" : "working days before the deadline"),
          H("span", { "data-no-i18n": "1" }, ` · ${dl.item.title}`)) : null)));
    const grid = H("div", { class: "cp-cal-grid", role: "img", "aria-label": dl
      ? `${dl.days} days until ${fmt(dl.due)}, ${cal.working} of them working days. Offices are closed at weekends.`
      : "The next two weeks." });
    grid.bcAppend(...WEEKDAYS.map((w, i) => H("div", { class: `cp-wd${i > 4 ? " is-weekend" : ""}`, "aria-hidden": "true" }, w)));
    cal.weeks.forEach((week) => week.forEach((d) => {
      if (!d) { grid.bcAppend(H("div", { class: "cp-day is-empty", "aria-hidden": "true" })); return; }
      const cls = ["cp-day", d.weekend && "is-weekend", d.today && "is-today", d.deadline && "is-deadline", d.reminder && "has-reminder"]
        .filter(Boolean).join(" ");
      const tip = [`${d.day} ${MONTHS[d.month]}`, d.today && "today", d.deadline && `deadline: ${dl.item.title}`,
        d.reminder && "SMS reminder", d.weekend && !d.deadline && "offices closed"].filter(Boolean).join(" · ");
      grid.bcAppend(H("div", { class: cls, title: tip, "aria-hidden": "true" },
        H("span", { "data-no-i18n": "1" }, d.day === 1 || d.today ? `${d.day} ${MONTHS[d.month]}` : String(d.day)),
        d.reminder ? H("i", { class: "cp-sms" }, "SMS") : null));
    }));
    box.bcAppend(...[grid,
      H("ul", { class: "cp-cal-key" },
        H("li", {}, H("i", { class: "k-today" }), "Today"),
        H("li", {}, H("i", { class: "k-work" }), "Working day"),
        H("li", {}, H("i", { class: "k-weekend" }), "Weekend, offices closed"),
        dl ? H("li", {}, H("i", { class: "k-deadline" }), "Deadline") : null,
        (c.reminders || []).length ? H("li", {}, H("i", { class: "k-sms" }), "SMS reminder") : null),
      cal.capped ? H("p", { class: "bc-faint-text" }, "Showing the next 6 weeks.") : null].filter(Boolean));
    return box;
  }

  // Plans months ahead ("I arrive in 8 months"): one cell per month with the arrival, deadlines and SMS reminders.
  function monthsBlock(m, c, box, dl) {
    const sit = c.situation || {};
    const marks = [];
    if (sit.move_in_date && cpDaysUntil(sit.move_in_date) >= 0) marks.push({ iso: sit.move_in_date, kind: "arrival", title: "You arrive" });
    m.deadlines.filter((d) => d.step.st !== "done" && d.days >= 0)
      .forEach((d) => marks.push({ iso: d.due, kind: "deadline", title: d.item.title }));
    (c.reminders || []).filter((r) => r.status === "scheduled").forEach((r) => marks.push({ iso: r.send_at, kind: "sms", title: r.text }));
    const months = cpMonths(new Date(), marks);
    const calm = dl.days > 60;
    box.bcAppend(H("div", { class: `cp-count-head${calm ? " is-calm" : ""}` },
      H("div", { class: "cp-count-big", "data-no-i18n": "1" }, String(dl.days)),
      H("div", {},
        H("div", { class: "cp-count-unit" }, "days left"),
        H("div", { class: "bc-faint-text" }, calm ? H("span", {}, sit.move_in_date && !sit.birth_date
          ? "Plenty of time. Start early with what takes weeks, like a visa." : "Plenty of time.") : null,
          H("span", { "data-no-i18n": "1" }, `${calm ? " · " : ""}${dl.item.title} · ${fmt(dl.due)}`)))));
    const grid = H("div", { class: "cp-months", role: "img", "aria-label": marks.filter((x) => x.kind !== "sms")
      .map((x) => `${x.title}: ${fmt(x.iso, { day: "numeric", month: "short", year: "numeric" })}`).join("; ") || "No dates yet" });
    months.forEach((mo) => {
      const has = (k) => mo.marks.some((x) => x.kind === k);
      grid.bcAppend(H("div", { class: ["cp-month", mo.now && "is-now", has("arrival") && "has-arrival", has("deadline") && "has-deadline"].filter(Boolean).join(" "),
        title: mo.marks.map((x) => `${x.day} ${MONTHS[mo.m]}: ${x.title}`).join("\n") || "" },
        H("div", { class: "cp-month-name", "data-no-i18n": "1" }, `${MONTHS[mo.m]}${mo.m === 0 || mo.now ? ` ${mo.y}` : ""}`),
        H("div", { class: "cp-month-marks" }, ...mo.marks.map((x) => H("span", { class: `cp-mark k-${x.kind}`, "data-no-i18n": "1" },
          x.kind === "sms" ? "SMS" : String(x.day))))));
    });
    box.bcAppend(grid, H("ul", { class: "cp-cal-key" },
      H("li", {}, H("i", { class: "k-today" }), "This month"),
      marks.some((x) => x.kind === "arrival") ? H("li", {}, H("i", { class: "k-arrival" }), "You arrive") : H("li", { hidden: true }),
      H("li", {}, H("i", { class: "k-deadline" }), "Deadline"),
      marks.some((x) => x.kind === "sms") ? H("li", {}, H("i", { class: "k-sms" }), "SMS reminder") : H("li", { hidden: true })));
    return box;
  }

  // The person's own time frame -> PATCH /api/cases/{id}/timeline -> dates + SMS reminders. A newborn case asks for
  // the child's birthday (Standesamt, Elterngeld, Kindergeld deadlines), every other case for the arrival day.
  function timeframeBlock(c) {
    const sit = c.situation || {};
    const text = `${sit.service} ${sit.case_type || ""} ${(c.checklist || []).map((i) => i.title).join(" ")}`;
    const newborn = Boolean(sit.birth_date) || /kindergeld|elterngeld/i.test(text);
    const key = newborn ? "birth_date" : "move_in_date";
    const cur = sit[key] || "";
    const days = cur ? cpDaysUntil(cur) : null;
    const now = new Date();
    const long = (iso) => fmt(iso, { day: "numeric", month: "long", year: "numeric" });
    const status = H("p", { class: "cp-tf-status", "aria-live": "polite" });
    // words in their own spans (translated), the date and countdown in the interface language (Intl)
    const D = (t) => H("span", { "data-no-i18n": "1" }, t);
    const dot = (t) => (/[.!?]$/.test(t) ? "" : ".");      // "29 ноября 2026 г." already ends with a dot
    const said = newborn
      ? (cur ? [H("span", {}, "Born on"), " ", D(long(cur)), dot(long(cur))] : [H("span", {}, "Tell us the birthday to see your deadlines.")])
      : cur && days > 0 ? [H("span", {}, "You arrive on"), " ", D(long(cur)), " ", D(`(${cpWhen(days, loc())})`), "."]
        : cur ? [H("span", {}, "You moved in on"), " ", D(long(cur)), dot(long(cur))]
          : [H("span", {}, "You are already here, or you have not told us yet.")];
    const save = async (value) => {
      status.textContent = "Saving…"; status.classList.remove("bc-error");
      box.querySelectorAll("button, input").forEach((x) => { x.disabled = true; });
      try {
        const page = await api(`/api/cases/${encodeURIComponent(c.case_id)}/timeline`, { method: "PATCH",
          body: JSON.stringify({ [key]: value || null }) });
        render(page, last ? last.cur : 1);
        $("cp-stand").querySelector(".cp-tf-status").textContent = "Saved. Dates and SMS reminders now follow your time frame.";
      } catch (e) {
        status.textContent = e.message || "Could not save."; status.classList.add("bc-error");
        box.querySelectorAll("button, input").forEach((x) => { x.disabled = false; });
      }
    };
    const chip = (label, value) => {
      const on = (value || "") === cur;
      const b = H("button", { type: "button", class: `cp-tf-chip${on ? " is-on" : ""}`, "aria-pressed": String(on) }, label);
      b.addEventListener("click", () => save(value));
      return b;
    };
    const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const ago = (n) => iso(new Date(now.getFullYear(), now.getMonth(), now.getDate() - n));
    const date = H("input", { type: "date", class: "cp-tf-date", value: cur,
      "aria-label": newborn ? "Your child's birthday" : "Arrival or move-in date",
      min: cpAddMonths(now, -12), max: newborn ? cpAddMonths(now, 9) : cpAddMonths(now, 36) });
    date.addEventListener("change", () => { if (date.value) save(date.value); });
    const chips = newborn
      ? [chip("Today", ago(0)), chip("1 week ago", ago(7)), chip("1 month ago", cpAddMonths(now, -1))]
      : [chip("Already here", ""), chip("In 1 month", cpAddMonths(now, 1)), chip("In 3 months", cpAddMonths(now, 3)),
        chip("In 6 months", cpAddMonths(now, 6)), chip("In 1 year", cpAddMonths(now, 12))];
    const box = H("div", { class: "cp-tf" },
      H("div", { class: "cp-tf-head" }, H("div", { class: "bc-label" }, "YOUR TIME FRAME"),
        H("div", { class: "cp-tf-q" }, newborn ? "When was your child born?" : "When do you arrive or move in?"),
        H("p", { class: "bc-faint-text" }, ...said)),
      H("div", { class: "cp-tf-chips" }, ...chips, H("label", { class: "cp-tf-pick" }, H("span", {}, "or pick a date"), date)),
      status);
    return box;
  }

  function areasBlock(m) {
    const rows = cpAreas(m);
    return H("div", { class: "cp-areas" },
      H("div", { class: "bc-label" }, "PROGRESS BY AREA"),
      ...rows.map((a) => H("div", { class: `cp-area a-${a.key}`, title: `${a.label}: ${a.done} of ${a.total} (${a.pct}%)` },
        H("div", { class: "cp-area-top" }, H("span", { class: "cp-area-label" }, a.label),
          H("span", { class: "cp-area-val", "data-no-i18n": "1" }, H("b", {}, String(a.done)), ` / ${a.total}`)),
        H("div", { class: "cp-area-bar", role: "img", "aria-label": `${a.label}: ${a.pct}%` },
          H("span", { style: `width:${a.pct}%` })))),
      H("div", { class: "cp-area-scale", "aria-hidden": "true" }, H("span", {}, "0%"), H("span", {}, "50%"), H("span", {}, "100%")));
  }

  function standPanel(m, c) {
    $("cp-stand").replaceChildren(timeframeBlock(c), calendarBlock(m, c), areasBlock(m));
  }

  // ---------- entry ----------
  function render(c, cur) {
    names();
    const sit = c.situation || {};
    window.bcFollowLang?.(sit.language);
    const r = { situation: sit, checklist: c.checklist || [], form_id: c.form_id || c.preview?.form_id || null };
    const steps = buildSteps(r);
    const formNode = steps.find((n) => n.id === "form");
    if (formNode && c.preview) formNode.sub = `${c.preview.fields.filter((f) => f.status === "filled").length} of ${c.preview.fields.length} filled`;
    cur = Math.max(1, Math.min(cur || 1, steps.length));
    const m = cpModel(c, steps, cur);
    last = { c, steps, cur, m };

    const svc = service(sit, c.checklist);
    $("cp-title").textContent = tt(svc.title);
    const route = sit.from_city && sit.to_city ? `${sit.from_city} → ${sit.to_city}` : (sit.to_city || sit.current_city || "");
    $("case-situation").replaceChildren(...[
      H("span", { "data-no-i18n": "1" }, tt(svc.procedure)),
      route ? H("span", { "data-no-i18n": "1" }, route) : null,
      sit.move_in_date ? H("span", {}, H("span", {}, "moving"), " ", H("span", { "data-no-i18n": "1" }, fmt(sit.move_in_date, { day: "numeric", month: "short", year: "numeric" }))) : null,
      sit.people ? H("span", {}, H("span", { "data-no-i18n": "1" }, String(sit.people)), " ", H("span", {}, sit.people === 1 ? "person" : "people")) : null,
    ].filter(Boolean));
    $("cp-continue").href = `/?case=${encodeURIComponent(c.case_id)}`;
    $("cp-map-meta").replaceChildren(...[H("span", { "data-no-i18n": "1" }, `${m.done} / ${m.total}`), " ", H("span", {}, "done"),
      m.next ? H("span", {}, " · ", H("span", {}, "next deadline"), " ", H("span", { "data-no-i18n": "1" }, fmt(m.next.due))) : null].filter(Boolean));

    drawMap($("cp-map"), steps, cur);
    $("cp-glance").replaceChildren(...glance(m, c.case_id));
    timeline($("cp-timeline"), m);
    stepsTable($("cp-steps"), m);
    papersList($("cp-papers"), m);
    reminders($("case-reminders"), c.reminders);
    formBlock(m, c);
    standPanel(m, c);
  }

  document.addEventListener("bc-langchange", () => { if (last) render(last.c, last.cur); });   // dates follow the language
  let rt = 0;
  addEventListener("resize", () => {
    clearTimeout(rt);
    rt = setTimeout(() => { if (last) { drawMap($("cp-map"), last.steps, last.cur); timeline($("cp-timeline"), last.m); } }, 150);
  });

  window.bcCasePage = { render };
})();
