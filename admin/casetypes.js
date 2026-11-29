// Admin dashboard section "Case types" (app/case_types.py, admin/server.py /api/case-types). Uses the helpers of
// admin.js ($, esc, api, toast, confirmBox, pill, loadAudit). Edits happen on a local copy; "Save" validates on the
// server and writes the live settings file (the app picks it up within ~10 s); "Test" runs understand + clarify in
// the app with the local (unsaved) copy.
"use strict";
let CT = null;          // payload from GET /api/case-types
let TYPES = [];         // local working copy
let EDIT = -1;          // index being edited, -1 = none
let DIRTY = false;
const LANG_LABEL = { en: "English", de: "Deutsch", uk: "Українська", ar: "العربية", ru: "Русский", tr: "Türkçe", es: "Español", fr: "Français" };
const lines = (v) => String(v || "").split("\n").map((x) => x.trim()).filter(Boolean);
const triOpt = (v) => ["auto", "yes", "no"].map((o) => {
  const val = o === "yes" ? true : o === "no" ? false : "auto";
  return `<option value="${o}" ${v === val ? "selected" : ""}>${o === "auto" ? "auto (Gemini decides)" : o}</option>`;
}).join("");
const triVal = (s) => (s === "yes" ? true : s === "no" ? false : "auto");

async function loadCaseTypes() {
  try { CT = await api("case-types"); } catch (e) { $("cts").textContent = e.message; return; }
  TYPES = JSON.parse(JSON.stringify(CT.case_types)); EDIT = -1; DIRTY = false;
  renderCaseTypes();
}

function setDirty(v = true) { DIRTY = v; const d = $("ct-dirty"); if (d) d.hidden = !DIRTY; }

function renderCaseTypes() {
  const legacy = new Set(CT.legacy);
  const rows = TYPES.map((t, i) => {
    const forms = t.form_ids === null ? '<span class="mut small">auto</span>' : esc(t.form_ids.length);
    return `<tr${i === EDIT ? ' style="background:#10201e"' : ""}>
      <td style="width:34px"><input type="checkbox" class="ct-on" data-i="${i}" ${t.enabled ? "checked" : ""} aria-label="enabled" style="width:20px;height:20px;accent-color:var(--acc)"></td>
      <td><b>${esc(t.names.en)}</b><div class="mut small"><code>${esc(t.id)}</code>${legacy.has(t.id) ? " · built-in" : ""}${t.enabled ? "" : " · off"}</div></td>
      <td class="small" style="white-space:nowrap">${forms} <span class="mut">forms</span></td>
      <td>${t.quick_start.enabled ? pill("quick start", "ok") : ""}${t.clarify_questions.length ? " " + pill(t.clarify_questions.length + " q") : ""}</td>
      <td style="white-space:nowrap;text-align:right"><button class="ghost small" data-click="ctEdit" data-arg="${i}">Edit</button>
        <button class="ghost small" data-click="ctDup" data-arg="${i}" title="Duplicate">⧉</button>
        ${legacy.has(t.id) ? "" : `<button class="danger small" data-click="ctDel" data-arg="${i}" title="Delete">✕</button>`}</td></tr>`;
  }).join("");
  $("cts").innerHTML = `
    ${CT.problem ? `<div class="pill bad" style="white-space:normal;margin-bottom:8px">${esc(CT.problem)}</div>` : ""}
    <div class="mut small">${TYPES.filter((t) => t.enabled).length} of ${TYPES.length} on · ${CT.custom ? "custom list" : "built-in defaults"} · the question is sorted into one of these, else "other".</div>
    <div style="overflow-x:auto"><table id="ct-table">${rows}</table></div>
    <div class="row" style="margin-top:10px"><button data-click="ctSave">Save case types</button><button class="ghost" data-click="ctAdd">＋ Add</button>
      <button class="ghost" data-click="ctReload">Discard changes</button><button class="ghost" data-click="ctDefaults">Restore defaults</button>
      <span id="ct-dirty" class="pill warn" ${DIRTY ? "" : "hidden"}>unsaved changes</span></div>
    <div id="ct-err" class="small" style="color:var(--bad);margin-top:6px"></div>
    <div id="ct-editor">${EDIT >= 0 ? editorHtml(TYPES[EDIT]) : ""}</div>
    <h3>Test</h3>
    <div class="mut small">Runs understand + follow-up questions in the app with the list above (also unsaved changes). Creates no case.</div>
    <div class="row" style="margin-top:6px"><input id="ct-q" placeholder="Example question, e.g. How do I extend my residence permit in Leipzig?" style="flex:1;min-width:200px" maxlength="1000">
      <button data-click="ctTest">Test</button></div>
    <div id="ct-res" style="margin-top:8px"></div>`;
  document.querySelectorAll(".ct-on").forEach((cb) => cb.addEventListener("change", () => {
    TYPES[Number(cb.dataset.i)].enabled = cb.checked; setDirty(); renderCaseTypes();
  }));
  if (EDIT >= 0) $("ct-editor").scrollIntoView({ block: "nearest" });
}

function editorHtml(t) {
  const legacy = CT.legacy.includes(t.id);
  const isNew = !CT.case_types.some((x) => x.id === t.id) || t._new;
  const auto = t.form_ids === null;
  const forms = CT.forms.map((f) => `<label style="display:flex;gap:8px;align-items:flex-start;padding:3px 0;font-size:13px">
      <input type="checkbox" class="ct-form" value="${esc(f.form_id)}" ${!auto && t.form_ids.includes(f.form_id) ? "checked" : ""} ${auto ? "disabled" : ""}>
      <span><code>${esc(f.form_id)}</code> <span class="mut">${esc(f.title)} · ${esc(f.scope)}${f.where ? " " + esc(f.where) : ""}</span></span></label>`).join("");
  const q = [0, 1, 2].map((k) => {
    const c = t.clarify_questions[k] || { id: "", question: "", options: [] };
    return `<div style="border:1px solid var(--line);border-radius:10px;padding:8px;margin-top:6px">
      <div class="row"><input class="ct-cq-id" placeholder="id (e.g. citizenship)" value="${esc(c.id)}" style="width:160px" maxlength="40">
      <input class="ct-cq-q" placeholder="Question ${k + 1} (empty = none)" value="${esc(c.question)}" style="flex:1;min-width:180px" maxlength="200"></div>
      <input class="ct-cq-o" placeholder="2–5 options, separated by ;" value="${esc(c.options.join("; "))}" style="width:100%;margin-top:6px"></div>`;
  }).join("");
  const langInputs = (cls, obj, max, ph) => CT.languages.map((l) => `<div class="field" style="grid-template-columns:90px 1fr"><span class="mut small">${esc(LANG_LABEL[l] || l)}${l === "en" ? " *" : ""}</span>
      <input class="${cls}" data-lang="${l}" value="${esc(obj[l] || "")}" maxlength="${max}" placeholder="${l === "en" ? esc(ph) : "optional"}"></div>`).join("");
  return `<div class="card" style="margin-top:12px;background:#111a19">
    <div class="shead"><h2>${isNew ? "New case type" : "Edit: " + esc(t.names.en)}</h2><span class="mut small">${legacy ? "built-in: can be switched off, not deleted" : ""}</span></div>
    <div class="field" style="grid-template-columns:140px 1fr"><span>Id</span><input id="ct-id" value="${esc(t.id)}" ${isNew ? "" : "readonly"} maxlength="40" placeholder="lowercase_slug"></div>
    <label class="sw"><input type="checkbox" id="ct-enabled" ${t.enabled ? "checked" : ""}> Enabled</label>
    <h3>Name</h3>${langInputs("ct-name", t.names, 80, "Name shown to the team")}
    <h3>Recognition</h3>
    <div class="mut small">Description (what belongs to this type; goes into the understand prompt)</div>
    <textarea id="ct-desc" maxlength="300" style="min-height:60px">${esc(t.description)}</textarea>
    <div class="mut small">2–5 example questions, one per line</div>
    <textarea id="ct-ex" style="min-height:80px">${esc(t.examples.join("\n"))}</textarea>
    <h3>Search</h3>
    <div class="mut small">German search queries, one per line, max 3; <code>{city}</code> = the user's city (empty for nationwide topics)</div>
    <textarea id="ct-sq" style="min-height:60px">${esc(t.search_queries.join("\n"))}</textarea>
    <div class="mut small">Preferred domains, one per line (must be on the official allowlist in App config → Sources)</div>
    <textarea id="ct-dom" style="min-height:50px">${esc(t.preferred_domains.join("\n"))}</textarea>
    <h3>Answer</h3>
    <div class="mut small">Must include: words every plan must contain, one per line (alternatives with |, e.g. Ausländerbehörde|Botschaft). Missing → one rewrite.</div>
    <textarea id="ct-must" style="min-height:50px">${esc(t.must_include.join("\n"))}</textarea>
    <div class="mut small">Checklist notes: short extra rules for the writer, one per line</div>
    <textarea id="ct-notes" style="min-height:60px">${esc(t.checklist_notes.join("\n"))}</textarea>
    <div class="field" style="grid-template-columns:1fr 200px"><span>Needs address registration first</span><select id="ct-reg">${triOpt(t.needs_registration)}</select></div>
    <div class="field" style="grid-template-columns:1fr 200px"><span>Needs a city (local office)</span><select id="ct-city">${triOpt(t.needs_city)}</select></div>
    <h3>Follow-up questions (0–3, asked before answering, English)</h3>${q}
    <h3>Forms</h3>
    <label class="sw"><input type="checkbox" id="ct-auto" ${auto ? "checked" : ""}> Automatic (the form the engine picks today: city form, else Land, else federal)</label>
    <div id="ct-forms" style="max-height:220px;overflow:auto">${forms}</div>
    <h3>Quick start pill on the intro</h3>
    <label class="sw"><input type="checkbox" id="ct-qs" ${t.quick_start.enabled ? "checked" : ""}> Show as a pill</label>
    ${langInputs("ct-qlabel", t.quick_start.label, 40, "Pill label (empty = name)").replace(/<div class="field"/g, '<div class="field ct-ql"')}
    <div class="mut small" style="margin-top:6px">Prompt the pill puts into the question box</div>
    ${langInputs("ct-qprompt", t.quick_start.prompt, 300, "e.g. How do I get a Kita place?")}
    <div class="row" style="margin-top:12px"><button data-click="ctApply">Apply</button><button class="ghost" data-click="ctCancel">Close</button>
      <span class="mut small">Apply checks the type; "Save case types" makes it live.</span></div>
    <div id="ct-eerr" class="small" style="color:var(--bad);margin-top:6px"></div></div>`;
}

function readEditor() {
  const byLang = (cls) => Object.fromEntries([...document.querySelectorAll("." + cls)].map((i) => [i.dataset.lang, i.value.trim()]).filter(([, v]) => v));
  const ids = [...document.querySelectorAll(".ct-cq-id")], qs = [...document.querySelectorAll(".ct-cq-q")], os = [...document.querySelectorAll(".ct-cq-o")];
  const clarify = qs.map((q, k) => ({ id: ids[k].value.trim() || "q" + (k + 1), question: q.value.trim(),
    options: os[k].value.split(";").map((x) => x.trim()).filter(Boolean) })).filter((c) => c.question);
  return {
    id: $("ct-id").value.trim(), enabled: $("ct-enabled").checked, names: byLang("ct-name"),
    description: $("ct-desc").value.trim(), examples: lines($("ct-ex").value),
    form_ids: $("ct-auto").checked ? null : [...document.querySelectorAll(".ct-form:checked")].map((x) => x.value),
    search_queries: lines($("ct-sq").value), preferred_domains: lines($("ct-dom").value),
    must_include: lines($("ct-must").value), clarify_questions: clarify, checklist_notes: lines($("ct-notes").value),
    needs_registration: triVal($("ct-reg").value), needs_city: triVal($("ct-city").value),
    quick_start: { enabled: $("ct-qs").checked, label: byLang("ct-qlabel"), prompt: byLang("ct-qprompt") },
  };
}

document.addEventListener("change", (e) => {
  if (e.target.id === "ct-auto") document.querySelectorAll(".ct-form").forEach((x) => (x.disabled = e.target.checked));
});

function ctEdit(i) { EDIT = Number(i); renderCaseTypes(); }
function ctCancel() { if (EDIT >= 0 && TYPES[EDIT]._new) TYPES.splice(EDIT, 1); EDIT = -1; renderCaseTypes(); }
function ctAdd() {
  TYPES.push({ _new: true, id: "", enabled: true, names: { en: "" }, description: "", examples: [], form_ids: [], search_queries: [],
    preferred_domains: [], must_include: [], clarify_questions: [], checklist_notes: [], needs_registration: "auto",
    needs_city: "auto", quick_start: { enabled: false, label: {}, prompt: {} } });
  EDIT = TYPES.length - 1; renderCaseTypes(); $("ct-id").focus();
}
function ctDup(i) {
  const src = TYPES[Number(i)], copy = JSON.parse(JSON.stringify(src));
  let n = 2; while (TYPES.some((t) => t.id === `${src.id}_${n}`)) n++;
  Object.assign(copy, { _new: true, id: `${src.id}_${n}`.slice(0, 40), enabled: false });
  copy.names.en = copy.names.en + " (copy)"; copy.quick_start.enabled = false;
  TYPES.splice(Number(i) + 1, 0, copy); EDIT = Number(i) + 1; setDirty(); renderCaseTypes();
}
async function ctDel(i) {
  const t = TYPES[Number(i)];
  if (!(await confirmBox(`Delete the case type "${t.names.en}" (${t.id})? Questions of this type then go to "other". Takes effect when you save.`))) return;
  TYPES.splice(Number(i), 1); EDIT = -1; setDirty(); renderCaseTypes();
}
const clean = () => TYPES.map(({ _new, ...t }) => t);   // eslint-disable-line no-unused-vars
async function ctApply() {
  const t = readEditor(), list = clean();
  list[EDIT] = t;
  try {
    await api("case-types", { case_types: list, dry_run: true });
    TYPES[EDIT] = t; EDIT = -1; setDirty(); renderCaseTypes(); toast("✓ Applied (not saved yet)");
  } catch (e) { $("ct-eerr").textContent = e.message; }
}
async function ctSave() {
  if (EDIT >= 0) { $("ct-err").textContent = "Apply or close the open editor first."; return; }
  try {
    const r = await api("case-types", { case_types: clean() });
    CT = r; TYPES = JSON.parse(JSON.stringify(r.case_types)); setDirty(false); renderCaseTypes(); loadAudit();
    toast(r.changes.length ? `✓ Saved: ${r.changes.join("; ").slice(0, 120)} · live in ~10 s` : "No changes");
  } catch (e) { $("ct-err").textContent = e.message; toast("Not saved: " + e.message, true); }
}
async function ctReload() {
  if (DIRTY && !(await confirmBox("Discard your unsaved case type changes?"))) return;
  loadCaseTypes();
}
async function ctDefaults() {
  if (!(await confirmBox("Replace the list with the built-in defaults? Custom types are removed when you save."))) return;
  TYPES = JSON.parse(JSON.stringify(CT.defaults)); EDIT = -1; setDirty(); renderCaseTypes();
}
async function ctTest() {
  const message = $("ct-q").value.trim();
  if (!message) return toast("Type an example question", true);
  $("ct-res").innerHTML = '<span class="mut">Testing…</span>';
  try {
    const r = await api("case-types/test", { message, case_types: EDIT >= 0 ? null : clean() });
    const name = r.case_type ? `${esc(r.name || r.case_type)} <code>${esc(r.case_type)}</code>` : '<b>other</b> <span class="mut">(no type matched)</span>';
    $("ct-res").innerHTML = `<div class="kpis">${kpi(r.case_type || "other", "case type")}${kpi(r.service, "engine service")}${kpi(r.city || "–", "city")}${kpi(r.language || "–", "language")}${kpi(r.ms + " ms", "understand + clarify")}</div>
      <div style="margin-top:6px">Chosen: ${name} · topic <i>${esc(r.topic || "")}</i>${r.gemini !== "live" ? " " + pill("Gemini " + r.gemini, "warn") : ""}</div>
      <div class="mut small" style="margin-top:4px">Follow-up questions (${esc(r.clarify_source)}):</div>
      ${r.questions.length ? `<ul style="margin:4px 0 0 18px;padding:0">${r.questions.map((q) => `<li>${esc(q.question)} <span class="mut small">${esc(q.options.join(" · "))}</span></li>`).join("")}</ul>` : '<div class="mut small">none: answers right away</div>'}`;
  } catch (e) { $("ct-res").innerHTML = `<span style="color:var(--bad)">${esc(e.message)}</span>`; }
}
Object.assign(HANDLERS, { ctEdit, ctCancel, ctAdd, ctDup, ctDel, ctApply, ctSave, ctReload, ctDefaults, ctTest });
