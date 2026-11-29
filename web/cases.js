// "My cases": several cases per person (Anmeldung + Kindergeld + Wohngeld …) and switching between them.
// - This device: a list of the cases it started (id + owner token, SMS token once verified, goal, city, progress)
//   in localStorage ("bureaucat:cases"), so My cases works across tabs and reloads without an account.
// - Account (existing username + password + SMS code): GET /api/me/cases lists the cases on every device; cases
//   started while logged in (and this device's cases at login) are attached to it.
// Opening a case: GET /api/cases/{id}/state -> written into this tab's saved case (sessionStorage) -> reload, so the
// main page restores map, progress, form values and chat through its normal restore path.
// Pure helpers are exported for tests/test_cases_ui.py (run in Node).

const CASES_KEY = "bureaucat:cases";
const ACCOUNT_KEY = "bureaucat:account";
const CASES_MAX = 50;
const SNAP_PREFIX = "bureaucat:snap:";   // per tab: unsent form values of a case you switched away from

const _ls = () => (typeof localStorage !== "undefined" ? localStorage : null);

function loadCases(storage = _ls()) {
  try {
    const list = JSON.parse((storage && storage.getItem(CASES_KEY)) || "[]");
    return Array.isArray(list) ? list.filter((c) => c && typeof c.id === "string" && c.id) : [];
  } catch (_) { return []; }
}

function saveCases(list, storage = _ls()) {
  try { if (storage) storage.setItem(CASES_KEY, JSON.stringify(sortCases(list).slice(0, CASES_MAX))); } catch (_) { /* full */ }
}

// Newest first (by creation; a case without a date goes last).
function sortCases(list) {
  return [...list].sort((a, b) => String(b.created || "").localeCompare(String(a.created || "")));
}

// Insert or update one case by id. Tokens and fields that are not given are kept; "updated" moves to now.
function upsertCase(list, entry, now = new Date().toISOString()) {
  const out = list.filter((c) => c.id !== entry.id);
  const old = list.find((c) => c.id === entry.id) || {};
  const clean = Object.fromEntries(Object.entries(entry).filter(([, v]) => v !== undefined && v !== null && v !== ""));
  out.push({ ...old, ...clean, created: old.created || clean.created || now, updated: clean.updated || now });
  return sortCases(out);
}

function removeCase(list, id) { return list.filter((c) => c.id !== id); }

// The strongest proof this device holds for a case: the SMS token (full access) before the owner token.
function tokenFor(entry) { return (entry && (entry.smsToken || entry.ownerToken)) || null; }

// Server summaries (GET /api/me/cases or POST /api/cases/lookup) + this device's list -> one list.
// The server's goal/city/progress/updated win; local tokens are kept. `valid` = ids the lookup confirmed: other local
// cases that had a token are dropped (expired, deleted elsewhere). Cases only the account knows are added.
function mergeCases(local, server, valid = null) {
  const byId = new Map(local.map((c) => [c.id, { ...c }]));
  if (valid) for (const c of local) if (!valid.has(c.id) && !server.some((s) => s.case_id === c.id)) byId.delete(c.id);
  for (const s of server) {
    const c = byId.get(s.case_id) || { id: s.case_id };
    byId.set(s.case_id, { ...c, goal: s.goal || c.goal, service: s.service, city: s.city || c.city,
      created: s.created_at || c.created, updated: s.updated_at || c.updated,
      cur: s.progress ? s.progress.done : c.cur, total: s.progress ? s.progress.total : c.total,
      account: s.account || c.account, phoneBound: s.phone_bound });
  }
  return sortCases([...byId.values()]);
}

// "3/7" (the words around it are separate, translatable strings).
function progressText(c) {
  const total = Math.max(1, Number(c.total) || 0), done = Math.max(0, Math.min(Number(c.cur) || 0, total));
  return c.total ? `${done}/${total}` : "";
}

// "5 minutes ago" in the UI language, without translation tables (Intl).
function timeAgo(iso, lang = "en", now = Date.now()) {
  const t = Date.parse(iso || "");
  if (Number.isNaN(t)) return "";
  const s = Math.round((t - now) / 1000), abs = Math.abs(s);
  const [v, unit] = abs < 60 ? [s, "second"] : abs < 3600 ? [Math.round(s / 60), "minute"]
    : abs < 86400 ? [Math.round(s / 3600), "hour"] : [Math.round(s / 86400), "day"];
  try { return new Intl.RelativeTimeFormat(lang, { numeric: "auto" }).format(v, unit); } catch (_) {
    return new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(v, unit);
  }
}

// /api/cases/{id}/state -> the main page's saved case (path.js SAVE_KEY format) + the chat in pane format.
function savedFromState(st, snap = null) {
  const r = { case_id: st.case_id, situation: st.situation || {}, checklist: st.checklist || [], form_id: st.form_id,
    answer: st.answer || "", mode: st.mode || {}, appointment: st.appointment || null };
  const formValues = { ...(st.form || {}), ...((snap && snap.formValues) || {}) };
  const chat = (st.history || []).map((m) => [m.role === "user" ? "user" : "ai", m.text]).slice(-40);
  return { saved: { goal: st.goal || (st.summary && st.summary.goal) || "", r, cur: Number(st.cur) || 1, formValues,
    total: st.summary ? st.summary.progress.total : undefined }, chat };
}

function loadAccount(storage = _ls()) {
  try { const a = JSON.parse((storage && storage.getItem(ACCOUNT_KEY)) || "null"); return a && a.token ? a : null; } catch (_) { return null; }
}
function saveAccount(a, storage = _ls()) {
  try { if (!storage) return; if (a) storage.setItem(ACCOUNT_KEY, JSON.stringify(a)); else storage.removeItem(ACCOUNT_KEY); } catch (_) { /* ignore */ }
}

// "Tell it once": the proofs this device holds (one per case, strongest first). `current` = this tab's case and its
// token (the SMS token from sessionStorage beats the stored owner token). At most 50, like /api/cases/lookup.
function packetRefs(list, current = null) {
  const refs = new Map();
  for (const c of list) { const t = tokenFor(c); if (t) refs.set(c.id, t); }
  if (current && current.id && current.token) refs.set(current.id, current.token);
  return [...refs].slice(0, 50).map(([case_id, token]) => ({ case_id, token }));
}

// Profile values from the person's other cases -> this form. Never overwrites what is already filled.
function applyPrefill(values, add) {
  const out = { ...(values || {}) }, added = [];
  for (const [k, v] of Object.entries(add || {})) {
    if (v && !String(out[k] || "").trim()) { out[k] = v; added.push(k); }
  }
  return { values: out, added };
}

// 'attachment; filename="BureauCat-documents-2026-11-29.zip"' -> the file name (fallback when missing/odd).
function filenameFrom(disposition, fallback) {
  const m = /filename="([A-Za-z0-9][A-Za-z0-9._-]*)"/.exec(disposition || "");
  return m ? m[1] : fallback;
}

if (typeof module !== "undefined") {
  module.exports = { loadCases, saveCases, sortCases, upsertCase, removeCase, tokenFor, mergeCases, progressText,
    timeAgo, savedFromState, loadAccount, saveAccount, packetRefs, applyPrefill, filenameFrom, CASES_KEY, ACCOUNT_KEY };
}

// ---------------------------------------------------------------- browser
if (typeof document !== "undefined" && typeof window !== "undefined") (function () {
  const SAVE = "bureaucat:case", CHAT = "bc-pane-chat";
  const ss = (fn) => { try { return fn(sessionStorage); } catch (_) { return null; } };
  const mk = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) { if (k === "class") n.className = v; else n.setAttribute(k, v); }
    for (const k of kids) {
      if (k !== null && k !== undefined) {
        n.appendChild(typeof k === "object" && "nodeType" in k ? k : document.createTextNode(String(k)));
      }
    }
    return n;
  };
  const lang = () => document.documentElement.lang || "en";

  async function call(path, { method = "GET", body, token, account } = {}) {
    const headers = { "Content-Type": "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    if (account) headers["X-Account-Session"] = account;
    const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), 20000);
    try {
      const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined, signal: ctrl.signal });
      let data = null; try { data = await res.json(); } catch (_) { /* empty */ }
      if (!res.ok) { const e = new Error((data && typeof data.detail === "string" && data.detail) || `Error ${res.status}`); e.status = res.status; throw e; }
      return data;
    } finally { clearTimeout(timer); }
  }

  const acctToken = () => (loadAccount() || {}).token || null;
  let list = loadCases();
  const persist = () => { saveCases(list); renderBadge(); if (drawer && !drawer.hidden) renderList(); };

  // ----- called by path.js / app.js -----
  const pending = new Map();   // case id -> debounce timer for PATCH meta
  function track(info) {
    if (!info || !info.caseId) return;
    const before = list.find((c) => c.id === info.caseId);
    const sit = info.situation || {};
    list = upsertCase(list, { id: info.caseId, ownerToken: info.ownerToken, goal: info.goal, service: sit.service,
      city: sit.to_city || sit.current_city, cur: info.cur, total: info.total });
    persist();
    const entry = list.find((c) => c.id === info.caseId);
    const tok = tokenFor(entry), acct = acctToken();
    if (!before && acct && entry.ownerToken) {   // new case while logged in: attach it to the account
      call("/api/me/cases", { method: "POST", account: acct, body: { case_id: entry.id, token: entry.ownerToken } })
        .then(() => { list = upsertCase(list, { id: entry.id, account: true }); persist(); }).catch(() => {});
    }
    if (!tok && !acct) return;
    clearTimeout(pending.get(entry.id));
    pending.set(entry.id, setTimeout(() => {
      const body = { cur: info.cur, total: info.total };
      if (!before || !before.goalSent) { body.goal = (info.goal || "").slice(0, 300); body.answer = (info.answer || "").slice(0, 2000); }
      call(`/api/cases/${encodeURIComponent(entry.id)}/meta`, { method: "PATCH", body, token: tok, account: acct })
        .then(() => { list = upsertCase(list, { id: entry.id, goalSent: true }, entry.updated); saveCases(list); })
        .catch(() => { /* the case write may still be in flight: next save retries */ });
    }, before ? 600 : 2500));
  }

  function verified(caseId, r) {   // after an SMS check: keep the SMS token (and the account session, if any)
    if (!caseId || !r || !r.verified) return;
    list = upsertCase(list, { id: caseId, smsToken: r.token, phoneBound: true, account: r.account_token ? true : undefined });
    persist();
    if (r.account_token) loggedIn({ username: r.username, token: r.account_token });
  }

  function smsTokenFor(caseId) { const c = list.find((x) => x.id === caseId); return (c && c.smsToken) || null; }

  // Case page (case.html): a token for this case from the device list, or from the account (state endpoint).
  async function caseToken(caseId) {
    const c = list.find((x) => x.id === caseId);
    if (c && c.smsToken) return c.smsToken;
    const acct = acctToken();
    if (!acct && !(c && c.ownerToken)) return null;
    try {
      const st = await call(`/api/cases/${encodeURIComponent(caseId)}/state`, { token: c && c.ownerToken, account: acct });
      if (st.token) { list = upsertCase(list, { id: caseId, smsToken: st.token }, c && c.updated); saveCases(list); }
      return st.token || null;
    } catch (_) { return null; }
  }

  function progressOf(caseId) { return list.find((x) => x.id === caseId) || null; }

  // ----- open / new / delete -----
  const currentId = () => ss((s) => (JSON.parse(s.getItem(SAVE) || "null") || {}).r?.case_id) || null;

  async function openCase(id) {
    const c = list.find((x) => x.id === id) || { id };
    if (id === currentId() && location.pathname !== "/case.html") { close(); return; }
    setStatus("Opening…");
    const cur = ss((s) => JSON.parse(s.getItem(SAVE) || "null"));
    if (cur?.r?.case_id) ss((s) => s.setItem(SNAP_PREFIX + cur.r.case_id, JSON.stringify({ formValues: cur.formValues || {} })));
    try {
      const st = await call(`/api/cases/${encodeURIComponent(id)}/state`, { token: tokenFor(c), account: acctToken() });
      const snap = ss((s) => JSON.parse(s.getItem(SNAP_PREFIX + id) || "null"));
      const { saved, chat } = savedFromState(st, snap);
      saved.r.owner_token = c.ownerToken;
      ss((s) => {
        s.setItem(SAVE, JSON.stringify(saved));
        s.setItem(CHAT, JSON.stringify({ caseId: id, msgs: chat }));
        const sms = st.token || c.smsToken;
        if (sms) s.setItem(`caseToken:${id}`, sms);
      });
      if (st.token) list = upsertCase(list, { id, smsToken: st.token }, c.updated);
      list = mergeCases(list, [st.summary]); saveCases(list);
      location.assign("/");
    } catch (e) {
      setStatus(e.status === 401 ? "This case is protected. Verify by SMS or log in to open it." :
        e.status === 404 ? "This case no longer exists." : "Could not open this case.", true);
      if (e.status === 404) { list = removeCase(list, id); persist(); }
    }
  }

  async function deleteCase(id) {
    const c = list.find((x) => x.id === id) || { id };
    try {
      await call(`/api/cases/${encodeURIComponent(id)}`, { method: "DELETE", token: tokenFor(c), account: acctToken() });
    } catch (e) {
      if (e.status !== 404) { setStatus(e.status === 401 ? "This case is protected. Verify by SMS or log in to open it." : e.message, true); return; }
    }
    list = removeCase(list, id); persist();
    ss((s) => { s.removeItem(SNAP_PREFIX + id); s.removeItem(`caseToken:${id}`); });
    if (currentId() === id) {   // the open case is gone: back to a fresh goal
      ss((s) => { s.removeItem(SAVE); s.removeItem(CHAT); });
      location.assign("/");
      return;
    }
    setStatus("Case deleted.");
  }

  // ----- account -----
  async function loggedIn(a) {
    saveAccount(a);
    // this device's cases join the account (each with its own proof); errors (other account, expired) are skipped
    await Promise.all(list.filter((c) => !c.account && tokenFor(c)).map((c) =>
      call("/api/me/cases", { method: "POST", account: a.token, body: { case_id: c.id, token: tokenFor(c) } })
        .then(() => { c.account = true; }).catch(() => {})));
    saveCases(list);
    await refresh();
  }

  async function refresh() {
    const acct = acctToken();
    try {
      if (acct) {
        const r = await call("/api/me/cases", { account: acct });
        list = mergeCases(list, r.cases);
      } else {
        const refs = list.filter(tokenFor).slice(0, 50).map((c) => ({ case_id: c.id, token: tokenFor(c) }));
        if (!refs.length) { renderBadge(); return; }
        const r = await call("/api/cases/lookup", { method: "POST", body: { cases: refs } });
        // a case from the last 2 minutes may not be stored yet (the case write follows the answer): keep it
        const valid = new Set(r.cases.map((x) => x.case_id));
        list.forEach((c) => { if (Date.now() - Date.parse(c.created || 0) < 120000) valid.add(c.id); });
        list = mergeCases(list, r.cases, valid);
      }
      saveCases(list);
    } catch (e) {
      if (e.status === 401 && acct) saveAccount(null);   // session expired
    }
    renderBadge(); if (drawer && !drawer.hidden) renderList();
  }

  // ----- tell it once: profile prefill + the packet (POST /api/profile, POST /api/packet) -----
  const onceOn = () => !window.bcFlag || (window.bcFlag("tell_it_once") && window.bcFlag("form_filling"));
  function refs(current = null) {   // current: { id, token } of the page's case (case.html), else this tab's case
    const id = (current && current.id) || currentId();
    const tok = (current && current.token) || (id && ss((s) => s.getItem(`caseToken:${id}`)));
    return packetRefs(list, tok ? { id, token: tok } : null);
  }
  // Do we know of any case besides this one (device list or account)? Otherwise there is nothing to prefill from.
  const hasOthers = (caseId) => Boolean(acctToken()) || list.some((c) => c.id !== caseId && tokenFor(c));
  async function profileFor(caseId) {
    if (!onceOn() || !caseId || !hasOthers(caseId)) return null;
    try {
      return await call("/api/profile", { method: "POST", account: acctToken(), body: { cases: refs(), case_id: caseId } });
    } catch (_) { return null; }   // prefill is a convenience: the form works without it
  }
  const canPacket = () => onceOn() && (Boolean(acctToken()) || refs().length > 0);
  async function downloadPacket(format = "zip", current = null) {
    const headers = { "Content-Type": "application/json" };
    const acct = acctToken();
    if (acct) headers["X-Account-Session"] = acct;
    const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), 90000);
    try {
      const res = await fetch("/api/packet", { method: "POST", headers, signal: ctrl.signal,
        body: JSON.stringify({ cases: refs(current), format }) });
      if (!res.ok) {
        let d = null; try { d = await res.json(); } catch (_) { /* not JSON */ }
        const e = new Error((d && typeof d.detail === "string" && d.detail) || `Error ${res.status}`); e.status = res.status; throw e;
      }
      const url = URL.createObjectURL(await res.blob());
      const a = mk("a", { href: url, download: filenameFrom(res.headers.get("content-disposition"), `BureauCat-documents.${format}`) });
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      return Number(res.headers.get("x-packet-files")) || 0;
    } finally { clearTimeout(timer); }
  }
  // "📦 Download everything" + "as one PDF" + status line, for the drawer, the review step and the case page.
  function packetBox(id, current = null) {
    const box = mk("div", { class: "bc-packet", id });
    const btn = mk("button", { type: "button", class: "bc-pill bc-packet-btn" }, mk("span", { "aria-hidden": "true" }, "📦 "), "Download everything");
    const pdf = mk("button", { type: "button", class: "bc-link bc-packet-pdf" }, "as one PDF");
    const note = mk("p", { class: "bc-faint-text" }, "All filled official forms of your cases, plus what to bring, in one ZIP.");
    const st = mk("p", { class: "bc-faint-text bc-packet-status", "aria-live": "polite" }); st.hidden = true;
    const go = async (format) => {
      btn.disabled = pdf.disabled = true; st.hidden = false; st.classList.remove("bc-error");
      st.textContent = "Filling your forms…";
      try { await downloadPacket(format, current); st.textContent = "Downloaded. Check every form, then sign by hand."; } catch (e) {
        st.classList.add("bc-error");
        st.textContent = e.status === 401 ? "This case is protected. Verify by SMS or log in to open it." :
          e.status === 429 ? "Too many downloads in a short time. Please wait a minute." : "Could not build the download. Please try again.";
      } finally { btn.disabled = pdf.disabled = false; }
    };
    btn.addEventListener("click", () => go("zip"));
    pdf.addEventListener("click", () => go("pdf"));
    box.appendChild(mk("div", { class: "bc-case-actions" }, btn, pdf));
    box.appendChild(note); box.appendChild(st);
    box.hidden = !onceOn() || (!(current && current.token) && !canPacket());
    return box;
  }

  // ----- UI -----
  let drawer = null, statusEl = null, listEl = null, acctEl = null, packetEl = null;
  function renderBadge() {
    const b = document.getElementById("my-cases-count");
    if (b) { b.textContent = String(list.length); b.hidden = !list.length; }
  }
  function setStatus(text, err) {
    if (!statusEl) return;
    statusEl.textContent = text || ""; statusEl.hidden = !text; statusEl.classList.toggle("bc-error", Boolean(err));
  }

  function build() {
    drawer = mk("aside", { class: "bc-cases", id: "cases-drawer", role: "dialog", "aria-modal": "true", "aria-labelledby": "cases-title" });
    drawer.hidden = true;
    const scrim = mk("div", { class: "bc-cases-scrim", id: "cases-scrim" }); scrim.hidden = true;
    scrim.addEventListener("click", close);
    const closeBtn = mk("button", { type: "button", class: "bc-link", id: "cases-close" }, "Close");
    closeBtn.addEventListener("click", close);
    const newBtn = mk("button", { type: "button", class: "bc-pill bc-cases-new", id: "cases-new" }, mk("span", { "aria-hidden": "true" }, "＋ "), "New case");
    newBtn.addEventListener("click", () => {
      close();
      const so = document.getElementById("start-over-btn");
      if (so) so.click(); else location.assign("/");
    });
    statusEl = mk("p", { class: "bc-cases-status", "aria-live": "polite" }); statusEl.hidden = true;
    listEl = mk("ol", { class: "bc-cases-list", id: "cases-list" });
    acctEl = mk("div", { class: "bc-cases-acct", id: "cases-account" });
    packetEl = packetBox("cases-packet");
    drawer.appendChild(mk("div", { class: "bc-cases-head" }, mk("div", { class: "bc-mono bc-label", id: "cases-title" }, "My cases"), closeBtn));
    drawer.appendChild(newBtn);
    drawer.appendChild(statusEl);
    drawer.appendChild(listEl);
    drawer.appendChild(packetEl);
    drawer.appendChild(acctEl);
    document.body.appendChild(scrim);
    document.body.appendChild(drawer);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !drawer.hidden) close(); });
  }

  function renderList() {
    const cur = currentId();
    const had = document.activeElement && listEl.contains(document.activeElement)
      ? [document.activeElement.closest("li")?.dataset.case, document.activeElement.className] : null;
    listEl.replaceChildren(...(list.length ? list.map((c) => {
      const li = mk("li", { class: `bc-case${c.id === cur ? " is-current" : ""}`, "data-case": c.id });
      const goal = mk("div", { class: "bc-case-goal", "data-no-i18n": "1" }, c.goal || c.service || "Case");
      const meta = mk("div", { class: "bc-case-meta bc-mono" });
      if (c.city) meta.appendChild(mk("span", { "data-no-i18n": "1" }, c.city));
      const p = progressText(c);
      if (p) meta.appendChild(mk("span", { class: "bc-case-prog" }, mk("b", { "data-no-i18n": "1" }, p), " ", mk("span", {}, "steps done")));
      if (c.updated) meta.appendChild(mk("span", {}, mk("span", {}, "Updated"), " ", mk("span", { "data-no-i18n": "1" }, timeAgo(c.updated, lang()))));
      const bar = mk("div", { class: "bc-case-bar" }, mk("div"));
      if (c.total) bar.firstChild.style.width = `${Math.round(100 * Math.min(c.cur || 0, c.total) / c.total)}%`;
      const open = mk("button", { type: "button", class: c.id === cur ? "bc-ghost" : "bc-pill", "data-open": c.id }, c.id === cur ? "Current" : "Open");
      open.addEventListener("click", () => openCase(c.id));
      const del = mk("button", { type: "button", class: "bc-link bc-case-del", "data-del": c.id }, "Delete");
      del.addEventListener("click", () => confirmDelete(li, c));
      const page = mk("a", { class: "bc-link", href: `case.html?id=${encodeURIComponent(c.id)}` }, "Case page");
      li.appendChild(goal);
      li.appendChild(meta);
      li.appendChild(bar);
      li.appendChild(mk("div", { class: "bc-case-actions" }, open, page, del));
      return li;
    }) : [mk("li", { class: "bc-case-empty" }, "No cases yet. Ask your first goal to start one.")]));
    if (had) {   // a background refresh re-rendered the list: keep keyboard focus where it was
      const li = [...listEl.children].find((x) => x.dataset.case === had[0]);
      (li?.querySelector(`button[class="${had[1]}"]`) || li?.querySelector("button"))?.focus();
    }
    if (packetEl) packetEl.hidden = !list.length || !canPacket();
    renderAccount();
  }

  function confirmDelete(li, c) {
    li.querySelector(".bc-case-confirm")?.remove();
    const yes = mk("button", { type: "button", class: "bc-pill bc-danger", "data-confirm-del": c.id }, "Delete");
    const no = mk("button", { type: "button", class: "bc-ghost" }, "Keep");
    const box = mk("div", { class: "bc-case-confirm", role: "alertdialog" },
      mk("p", {}, "Delete this case? Its steps, form values and chat are removed. This cannot be undone."), mk("div", { class: "bc-case-actions" }, yes, no));
    yes.addEventListener("click", () => deleteCase(c.id));
    no.addEventListener("click", () => box.remove());
    li.appendChild(box); no.focus();
  }

  function field(label, attrs) {
    const input = mk("input", attrs);
    return [mk("label", { class: "bc-field" }, mk("span", {}, label), input), input];
  }

  function renderAccount() {
    const a = loadAccount();
    if (a) {
      const out = mk("button", { type: "button", class: "bc-link", id: "cases-logout" }, "Log out");
      out.addEventListener("click", () => { saveAccount(null); renderList(); });
      acctEl.replaceChildren(mk("p", { class: "bc-faint-text" }, mk("span", {}, "Logged in as"), " ", mk("b", { "data-no-i18n": "1" }, a.username || "")),
        mk("p", { class: "bc-faint-text" }, "Your cases are saved to your account."), out);
      return;
    }
    const nudge = mk("p", { class: "bc-faint-text" }, "Kept on this device only. Create an account to keep your cases on every device.");
    const loginBtn = mk("button", { type: "button", class: "bc-ghost", id: "cases-login-open" }, "Log in");
    const createBtn = mk("button", { type: "button", class: "bc-ghost", id: "cases-create-open" }, "Create account");
    loginBtn.addEventListener("click", () => accountForm(false));
    createBtn.addEventListener("click", () => accountForm(true));
    if (!list.some(tokenFor)) createBtn.hidden = true;   // an account starts from one of your cases
    acctEl.replaceChildren(nudge, mk("div", { class: "bc-case-actions" }, loginBtn, createBtn));
  }

  function accountForm(create) {
    const [uL, u] = field("Username", { id: "cases-username", autocomplete: "username", minlength: "3", maxlength: "50", required: "" });
    const [pL, p] = field("Password", { id: "cases-password", type: "password", autocomplete: create ? "new-password" : "current-password", minlength: "8", maxlength: "128", required: "" });
    const [phL, ph] = field("Mobile number (for 2FA)", { id: "cases-phone", type: "tel", autocomplete: "tel", inputmode: "tel", placeholder: "+49…", required: "" });
    const send = mk("button", { type: "submit", class: "bc-pill", id: "cases-send-code" }, "Send code");
    const back = mk("button", { type: "button", class: "bc-link" }, "Back");
    back.addEventListener("click", renderAccount);
    const form = mk("form", { class: "bc-form bc-cases-form", id: "cases-login-form" }, uL, pL, create ? phL : null, mk("div", { class: "bc-case-actions" }, send, back));
    if (!create) ph.removeAttribute("required");
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); send.disabled = true; setStatus("");
      try {
        let r, caseId = null;
        if (create) {   // the existing account flow: SMS check on one of your cases, with a username + password
          const base = list.find((c) => c.id === currentId() && tokenFor(c)) || list.find(tokenFor);
          caseId = base.id;
          r = await call("/api/verify/start", { method: "POST", body: { case_id: caseId, username: u.value.trim(), password: p.value, phone: ph.value.trim() } });
        } else {
          r = await call("/api/account/login", { method: "POST", body: { username: u.value.trim(), password: p.value } });
        }
        codeForm(r, caseId);
      } catch (err) { setStatus(err.message, true); } finally { send.disabled = false; }
    });
    acctEl.replaceChildren(form); u.focus();
  }

  function codeForm(start, caseId) {
    const live = start.mode === "live";
    const [cL, code] = field("Code", { id: "cases-code", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "10", required: "" });
    const hint = mk("p", { class: "bc-faint-text" }, live ? "Enter the code from the SMS." : "Stub mode: use code 123456.");
    const go = mk("button", { type: "submit", class: "bc-pill", id: "cases-verify" }, "Verify");
    const form = mk("form", { class: "bc-form bc-cases-form", id: "cases-code-form" }, hint, cL, mk("div", { class: "bc-case-actions" }, go));
    form.addEventListener("submit", async (e) => {
      e.preventDefault(); go.disabled = true;
      try {
        if (caseId) {
          const r = await call("/api/verify/check", { method: "POST", body: { request_id: start.request_id, code: code.value.trim() } });
          if (!r.verified) { setStatus("Wrong code.", true); return; }
          ss((s) => s.setItem(`caseToken:${caseId}`, r.token));
          verified(caseId, r);
        } else {
          const r = await call("/api/account/verify", { method: "POST", body: { request_id: start.request_id, code: code.value.trim() } });
          if (!r.verified) { setStatus("Wrong code.", true); return; }
          await loggedIn({ username: r.username, token: r.account_token });
        }
        setStatus("Saved to your account");
        renderList();
      } catch (err) { setStatus(err.message, true); } finally { go.disabled = false; }
    });
    acctEl.replaceChildren(form); code.focus();
  }

  let lastFocus = null;
  function open() {
    if (!drawer) build();
    lastFocus = document.activeElement;
    setStatus(""); renderList();
    drawer.hidden = false; document.getElementById("cases-scrim").hidden = false;
    document.getElementById("my-cases-btn")?.setAttribute("aria-expanded", "true");
    (drawer.querySelector(".bc-case.is-current button") || drawer.querySelector("#cases-new")).focus();
    refresh();
  }
  function close() {
    if (!drawer || drawer.hidden) return;
    drawer.hidden = true; document.getElementById("cases-scrim").hidden = true;
    document.getElementById("my-cases-btn")?.setAttribute("aria-expanded", "false");
    lastFocus?.focus?.();
  }

  window.bcCases = { track, verified, smsTokenFor, caseToken, progressOf, open, close, refresh, openCase,
    list: () => list.slice(), account: loadAccount, refs, profileFor, downloadPacket, packetBox, canPacket };

  const init = () => {
    const btn = document.getElementById("my-cases-btn");
    if (btn) btn.addEventListener("click", () => (drawer && !drawer.hidden ? close() : open()));
    renderBadge();
    refresh();
    const q = new URLSearchParams(location.search);
    if (q.get("case")) { history.replaceState(null, "", location.pathname); openCase(q.get("case")); }
    else if (q.has("cases")) { history.replaceState(null, "", location.pathname); open(); }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
