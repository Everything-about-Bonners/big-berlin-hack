// BureauCat admin dashboard (admin/server.py). No inline handlers (strict CSP): buttons carry data-click="fn"
// and an optional data-arg / data-confirm; one delegated listener dispatches them.
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");

async function api(path, body) {
  const r = await fetch("/admin/api/" + path, body
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), credentials: "same-origin" }
    : { cache: "no-store", credentials: "same-origin" });
  let j = {};
  try { j = await r.json(); } catch (_) { /* empty body */ }
  if (r.status === 401 && path !== "login") { showLogin(); throw new Error("login required"); }
  if (!r.ok) throw new Error(j.error || "HTTP " + r.status);
  return j;
}
let toastT;
function toast(msg, err) {
  const t = $("toast"); t.textContent = msg; t.className = "show" + (err ? " err" : "");
  clearTimeout(toastT); toastT = setTimeout(() => (t.className = ""), err ? 6000 : 3000);
}
function confirmBox(text) {
  return new Promise((ok) => {
    const d = $("dlg"); $("dlg-t").textContent = text; d.showModal();
    $("dlg-yes").onclick = () => { d.close(); ok(true); };
    $("dlg-no").onclick = () => { d.close(); ok(false); };
  });
}
const ago = (s) => {
  if (!s) return "–";
  const d = Math.max(0, Date.now() / 1000 - s);
  return d < 90 ? Math.round(d) + " s ago" : d < 5400 ? Math.round(d / 60) + " min ago" : Math.round(d / 3600) + " h ago";
};
const pill = (txt, cls) => `<span class="pill ${cls || ""}">${esc(txt)}</span>`;
const modePill = (m) => pill(m || "–", m === "live" || m === "login on" ? "ok" : /stub|missing|off/.test(m || "") ? "warn" : "");
const kpi = (v, l) => `<div class="kpi"><b title="${esc(v)}">${esc(v)}</b><span>${esc(l)}</span></div>`;

// ---------- login ----------
function showLogin() { $("app").hidden = true; $("login").hidden = false; $("login-token").focus(); }
$("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("login-err").textContent = "";
  try {
    const r = await api("login", { token: $("login-token").value, name: $("login-name").value.trim() || "admin" });
    $("login-token").value = "";
    start(r.user);
  } catch (err) { $("login-err").textContent = err.message; }
});
async function logout() { try { await api("logout", {}); } catch (_) { /* ignore */ } location.reload(); }

// ---------- overview ----------
async function loadOverview() {
  let d;
  try { d = await api("overview"); } catch (e) { $("ov").textContent = e.message; return; }
  const h = d.health || {}, m = d.metrics || {}, f = d.funnel || {}, g = d.git || {}, a = m.ask || {}, q = m.quota_today || {};
  $("ov-time").textContent = "auto-refresh 15 s · " + new Date().toLocaleTimeString();
  const behind = g.behind == null ? "?" : g.behind;
  const pr = m.providers || {};
  $("ov").innerHTML = `
    <div class="row" style="margin-bottom:8px">${h.status === "ok" ? pill("App healthy", "ok") : pill("App: " + (h.error || "down"), "bad")}
      ${d.public_ready === 200 ? pill("Public URL ready", "ok") : pill("Public URL HTTP " + d.public_ready, "bad")}
      ${pill("Redis " + (d.redis ? "up" : "DOWN"), d.redis ? "ok" : "bad")}
      ${d.deploy_running ? pill("deploy running…", "warn") : ""}${d.rolled_back ? pill("rolled back " + d.rolled_back.at.slice(11, 16) + " UTC", "warn") : ""}</div>
    <h3>Integrations</h3><div class="row">${Object.entries(h.integrations || {}).map(([k, v]) => `<span class="small">${esc(k)} ${modePill(v)}</span>`).join(" ")}
      <span class="small">model ${pill(h.gemini_model || "–")}</span></div>
    <h3>Deploy</h3>
    <div class="kpis">${kpi((g.deployed || "").slice(0, 7) || "–", "deployed sha · " + ago(g.deployed_at))}${kpi((g.main || "").slice(0, 7), "origin/main")}
      ${kpi(behind === 0 ? "up to date" : behind + " behind", "commits not live")}${kpi(d.image || "–", "image · " + (d.image_created || "").replace("T", " "))}</div>
    ${g.pending && g.pending.length ? `<div class="mut small" style="margin-top:6px">Not live yet:<br>${g.pending.map(esc).join("<br>")}</div>` : ""}
    <div class="mut small" style="margin-top:6px">Checkout: ${esc(g.checkout_subject)}</div>
    <h3>Traffic & quality</h3>
    <div class="kpis">${kpi(m.requests ?? "–", "requests (since metrics start)")}${kpi(m.error_rate_5xx != null ? (m.error_rate_5xx * 100).toFixed(2) + " %" : "–", "5xx error rate")}
      ${kpi(a.first_content_p95_s != null ? a.first_content_p95_s + " s" : "–", "first content p95")}${kpi(a.answer_p95_s != null ? a.answer_p95_s + " s" : "–", "answer p95")}
      ${kpi(m.cache_hit_rate ? Math.round((m.cache_hit_rate.answer || 0) * 100) + " %" : "–", "answer cache hits")}${kpi(a.streams ?? "–", "answer streams")}
      ${kpi(m.rate_limited ? m.rate_limited.ip + m.rate_limited.global : "–", "rate-limited")}${kpi(m.blocked_messages ?? "–", "blocked (injection)")}</div>
    <h3>Funnel (all time) & today</h3>
    <div class="kpis">${kpi(f.total_cases ?? "–", "cases")}${kpi(f.forms_started ?? "–", "forms started")}${kpi(f.verified_users ?? "–", "verified users")}
      ${kpi(q.gemini ? q.gemini.used + " / " + q.gemini.cap : "–", "Gemini calls today")}${kpi(q.tavily ? q.tavily.used + " / " + q.tavily.cap : "–", "Tavily calls today")}
      ${kpi(m.gemini_tokens ?? "–", "Gemini tokens")}</div>
    <div class="mut small" style="margin-top:6px">${Object.entries(pr).map(([k, v]) => `${esc(k)}: ${esc(v.calls)} calls, ${esc(v.errors)} errors, p95 ${esc(v.p95_s)}s${v.degraded ? " DEGRADED" : ""}`).join(" · ")}
      ${m.circuits && Object.values(m.circuits).some(Boolean) ? " · " + pill("circuit open", "bad") : ""}</div>
    <h3>Containers</h3><table>${(d.containers || []).map((c) => `<tr><td>${esc(c.name)}</td><td>${pill(c.state, c.state === "running" ? "ok" : "bad")}</td><td class="mut">${esc(c.status)}</td></tr>`).join("")}</table>`;
  if (d.job && d.job.running && !jobPoll) pollJob();
}

// ---------- config ----------
let CFG = null;
async function loadConfig() {
  try { CFG = await api("config"); } catch (e) { $("cfg").textContent = e.message; return; }
  const s = CFG.settings;
  $("cfg-upd").textContent = "file saved " + ago(CFG.updated);
  $("cfg").innerHTML = `
    <h3>Content</h3>
    <label class="sw"><input type="checkbox" id="c-maint" ${s.content.maintenance ? "checked" : ""}> <b>Maintenance mode</b> <span class="mut">(banner on the app, new questions get 503)</span></label>
    <input id="c-maintmsg" placeholder="Maintenance message (default: short friendly text)" value="${esc(s.content.maintenance_message)}" style="width:100%;margin-top:6px" maxlength="500">
    <input id="c-ann" placeholder="Announcement banner (empty = none)" value="${esc(s.content.announcement)}" style="width:100%;margin-top:6px" maxlength="500">
    <h3>Feature flags</h3>
    ${Object.entries(CFG.flags).map(([k, l]) => `<label class="sw"><input type="checkbox" id="f-${esc(k)}" ${s.flags[k] ? "checked" : ""}> ${esc(l)}</label>`).join("")}
    <div class="mut small" style="margin-top:8px">UI languages (English always on):</div>
    <div class="langs" style="margin-top:4px">${CFG.languages.map((l) => `<label><input type="checkbox" class="lang" value="${esc(l)}" ${s.languages.includes(l) ? "checked" : ""} ${l === "en" ? "disabled" : ""}>${esc(l)}</label>`).join("")}</div>
    <h3>Limits</h3>
    ${Object.entries(CFG.limits).map(([k, d]) => `<div class="field"><span>${esc(d.label)} <span class="mut small">(${esc(d.min)}–${esc(d.max)})</span></span><input type="number" id="l-${esc(k)}" min="${esc(d.min)}" max="${esc(d.max)}" value="${esc(s.limits[k])}"></div>`).join("")}
    <h3>Models & cache</h3>
    ${["answer", "understand"].map((k) => `<div class="field"><span>Gemini model for ${k === "answer" ? "answers" : "understanding the question"}</span><select id="m-${k}">${CFG.models.map((m) => `<option ${m === s.models[k] ? "selected" : ""}>${esc(m)}</option>`).join("")}</select></div>`).join("")}
    <div class="field"><span>Answer cache TTL (seconds, 0 = off)</span><input type="number" id="c-ttl" min="0" max="604800" value="${esc(s.cache.answer_ttl_s)}"></div>
    <h3 id="sources">Sources</h3>
    <div class="mut small">Official domains, one per line (${s.official_domains.length}${s.custom_domains ? ", custom list" : ", default list"})</div>
    <textarea id="s-doms" style="min-height:160px;font:13px ui-monospace,monospace">${esc(s.official_domains.join("\n"))}</textarea>
    <label class="sw"><input type="checkbox" id="s-fb" ${s.web_fallback ? "checked" : ""}> Web fallback when too few official sources</label>
    <div class="field"><span>Min official sources before fallback (0–10)</span><input type="number" id="s-min" min="0" max="10" value="${esc(s.min_official)}"></div>
    <div class="row" style="margin-top:12px"><button data-click="saveConfig">Save config</button><button class="ghost" data-click="loadConfig">Reset form</button><span class="mut small">Applies within ~10 s.</span></div>`;
}
async function saveConfig() {
  const num = (id) => Number($(id).value);
  const settings = {
    official_domains: $("s-doms").value.split(/[\n,]+/).map((x) => x.trim()).filter(Boolean),
    web_fallback: $("s-fb").checked, min_official: num("s-min"),
    flags: Object.fromEntries(Object.keys(CFG.flags).map((k) => [k, $("f-" + k).checked])),
    languages: ["en", ...[...document.querySelectorAll(".lang:checked")].map((x) => x.value).filter((x) => x !== "en")],
    limits: Object.fromEntries(Object.keys(CFG.limits).map((k) => [k, num("l-" + k)])),
    models: { answer: $("m-answer").value, understand: $("m-understand").value },
    cache: { answer_ttl_s: num("c-ttl") },
    content: { maintenance: $("c-maint").checked, maintenance_message: $("c-maintmsg").value, announcement: $("c-ann").value },
  };
  if (settings.content.maintenance && !CFG.settings.content.maintenance
      && !(await confirmBox("Turn on maintenance mode? Users cannot ask questions until you turn it off."))) return;
  try {
    const r = await api("config", { settings });
    toast(r.changes.length ? "✓ Saved: " + r.changes.length + " change(s), live in ~10 s" : "No changes");
    loadConfig(); loadAudit();
  } catch (e) { toast(e.message, true); }
}

// ---------- keys ----------
async function loadKeys() {
  let d;
  try { d = await api("keys"); } catch (e) { $("ks").textContent = e.message; return; }
  $("ks").innerHTML = `<table>${d.keys.map((k) => `<tr><td><code style="font-size:12px;word-break:break-all">${esc(k.name)}</code>${k.expected ? "" : ' <span class="mut small">(extra)</span>'}
      <div style="margin-top:3px">${k.set ? pill("set", "ok") : pill("missing", k.expected && k.integration ? "bad" : "warn")}
      ${k.integration ? '<span class="mut small">' + esc(k.integration) + "</span> " + modePill(k.mode) : ""}</div></td>
      <td style="white-space:nowrap;text-align:right;vertical-align:middle"><button class="ghost small" data-click="keyEdit" data-arg="${esc(k.name)}">${k.set ? "Replace" : "Set"}</button>
      ${k.in_file && k.name !== "ADMIN_TOKEN" ? `<button class="danger small" data-click="keyRemove" data-arg="${esc(k.name)}">✕</button>` : ""}</td></tr>`).join("")}</table>`;
  $("ks-note").textContent = `Writes ${d.file} atomically (backup kept), then restarts the app blue/green without downtime. Key file changed ${ago(d.updated)}.`;
}
function keyEdit(n) { $("k-name").value = n; $("k-val").value = ""; $("k-val").focus(); }
async function keySave() {
  const name = $("k-name").value.trim().toUpperCase(), value = $("k-val").value;
  if (!name || !value) return toast("Name and value please", true);
  if (!(await confirmBox(name === "ADMIN_TOKEN" ? "Change the admin token? Everyone has to log in again with the new one." : `Save ${name} and restart the app (no downtime)?`))) return;
  try {
    const r = await api("key", { name, value });
    $("k-val").value = "";
    toast(r.note || `✓ ${name} saved, restarting app…`, !!r.note && name !== "ADMIN_TOKEN");
    if (name === "ADMIN_TOKEN") return setTimeout(() => location.reload(), 1500);
    loadKeys(); pollJob(); loadAudit();
  } catch (e) { toast(e.message, true); }
}
async function keyRemove(name) {
  if (!(await confirmBox(`Remove ${name} from the key file and restart the app? The integration falls back to its stub.`))) return;
  try {
    const r = await api("key", { name, remove: true });
    toast(r.note || `✓ ${name} removed, restarting app…`, !!r.note); loadKeys(); pollJob(); loadAudit();
  } catch (e) { toast(e.message, true); }
}

// ---------- ops ----------
let jobPoll = null, jobLog = [], jobId = null;
async function act(action) {
  try {
    const r = await api("action", { action, confirm: true });
    if (action === "clear_cache") { toast(`✓ Cleared ${r.deleted} cached answers`); loadContent(); loadAudit(); return; }
    toast("✓ Started"); pollJob(); loadAudit();
  } catch (e) { toast(e.message, true); }
}
async function pollJob() {
  clearTimeout(jobPoll);
  let j;
  try { j = await api("job?since=" + (jobId ? jobLog.length : 0)); } catch (e) { return; }
  if (j.id !== jobId) { jobId = j.id; jobLog = []; if (j.log_len !== j.log.length) j = await api("job?since=0"); }
  jobLog.push(...j.log);
  if (!j.kind) { $("job").textContent = "No action run since the admin service started."; return; }
  const state = j.running ? pill("running…", "warn") : j.ok ? pill("passed", "ok") : pill("failed", "bad");
  const box = $("job-log"), stick = !box || box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  $("job").innerHTML = `<div class="row"><b>${esc(j.kind)}</b> ${state} <span class="mut small">by ${esc(j.login)} · ${esc((j.started || "").slice(11, 19))} UTC${j.finished ? " → " + esc(j.finished.slice(11, 19)) : ""}</span></div>
    ${j.steps.length ? `<div class="steps" style="margin-top:6px">${j.steps.map((s) => `<div>${s.ok ? "✓" : "✕"} <b>${esc(s.name)}</b> <span class="mut">${esc(s.detail)}${s.ms != null ? " · " + esc(s.ms) + " ms" : ""}</span></div>`).join("")}</div>` : ""}
    ${jobLog.length ? `<pre id="job-log">${esc(jobLog.join("\n"))}</pre>` : ""}`;
  const nb = $("job-log");
  if (nb && stick) nb.scrollTop = nb.scrollHeight;
  if (j.running) jobPoll = setTimeout(pollJob, 1500);
  else {
    jobPoll = null;
    if (j.finished && Date.now() - Date.parse(j.finished) < 10000) { toast(j.kind + (j.ok ? " ✓ done" : " failed"), !j.ok); loadOverview(); loadAudit(); }
  }
}

// ---------- logs ----------
let LOGS = [];
async function loadLogs() {
  try {
    const d = await api("logs?n=200");
    LOGS = d.lines;
    $("lmeta").textContent = `last ${d.lines.length} lines · container ${d.container || "–"} (:${d.port || "–"}) · secrets, phone numbers, emails and IPs redacted`;
    renderLogs();
  } catch (e) { $("lg").textContent = e.message; }
}
function renderLogs() {
  const f = $("lf").value.toLowerCase(), eo = $("lerr").checked;
  const rows = LOGS.filter((l) => (!eo || l.err) && (!f || l.text.toLowerCase().includes(f)));
  $("lg").innerHTML = rows.length ? rows.map((l) => `<div class="${l.err ? "e" : ""}"><span class="mut">${esc(l.t.slice(11, 19))}</span> ${esc(l.text)}</div>`).join("") : '<span class="mut">no lines</span>';
  $("lg").scrollTop = $("lg").scrollHeight;
}
$("lf").addEventListener("input", renderLogs);
$("lerr").addEventListener("change", renderLogs);

// ---------- content ----------
async function loadContent() {
  let d;
  try { d = await api("content"); } catch (e) { $("ct").textContent = e.message; return; }
  $("ct").innerHTML = `<div class="kpis">${kpi(d.forms.length, "official forms")}${kpi(d.cached_answers, "cached answers (Redis)")}${kpi(d.demo_questions.length, "demo questions")}</div>
    <div class="row" style="margin-top:10px"><button data-click="act" data-arg="warm">Warm cache for demo questions</button><button class="ghost" data-click="loadContent">Refresh</button></div>
    <div class="mut small" style="margin-top:6px">${d.demo_questions.map(esc).join("<br>")}</div>
    <h3>Official form library</h3><table><tr><th>City</th><th>Form</th><th>Version</th></tr>
    ${d.forms.map((f) => `<tr><td>${esc(f.city)}</td><td><a href="${esc(safeUrl(f.source_url))}" target="_blank" rel="noopener">${esc(f.title_de)}</a><div class="mut small">${esc(f.title_en)} · ${esc(f.form_id)}</div></td>
      <td>${esc(f.stand || "–")}<div class="mut small">${f.source_verified ? "✓ verified" : "unverified"} · got ${esc(f.retrieved || "–")}</div></td></tr>`).join("")}</table>`;
}

// ---------- audit ----------
async function loadAudit() {
  let d;
  try { d = await api("audit"); } catch (e) { $("au").textContent = e.message; return; }
  $("au").innerHTML = d.entries.length ? `<table>${d.entries.map((e) => `<tr><td class="mut small" style="white-space:nowrap">${esc(String(e.time).slice(5, 16).replace("T", " "))}</td><td><b>${esc(e.login)}</b></td><td>${esc(e.action)}<div class="mut small">${esc(e.summary)}</div></td></tr>`).join("")}</table>` : '<div class="mut">No admin changes yet.</div>';
}

// ---------- dispatch ----------
const HANDLERS = { act, keyEdit, keySave, keyRemove, saveConfig, loadConfig, loadLogs, loadContent, loadAudit, logout };
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-click]");
  if (!el || !HANDLERS[el.dataset.click]) return;
  e.preventDefault();
  if (el.dataset.confirm && !(await confirmBox(el.dataset.confirm))) return;
  HANDLERS[el.dataset.click](el.dataset.arg);
});

let started = false;
function start(user) {
  $("login").hidden = true; $("app").hidden = false;
  $("who").textContent = "Signed in as " + user;
  if (started) return;
  started = true;
  loadOverview(); loadConfig(); loadKeys(); pollJob(); loadLogs(); loadContent(); loadAudit();
  if (typeof loadCaseTypes === "function") loadCaseTypes();   // admin/casetypes.js
  setInterval(() => { if (!document.hidden) loadOverview(); }, 15000);
}
(async () => {
  const r = await fetch("/admin/api/me", { cache: "no-store", credentials: "same-origin" });
  if (r.ok) start((await r.json()).user); else showLogin();
})();
