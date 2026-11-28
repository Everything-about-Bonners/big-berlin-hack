// Amtshelfer frontend (lane:experience). Talks only to the /api contract in docs/ARCHITECTURE.md.
const $ = (id) => document.getElementById(id);
const state = { caseId: null, formId: null, schema: null, requestId: null, token: null };

async function api(path, opts = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 30000); // the live demo must not hang
  opts = { ...opts, signal: ctrl.signal };
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(path, { ...opts, headers }).finally(() => clearTimeout(timer));
  if (!res.ok) throw new Error(`${res.status}: ${(await res.text()).slice(0, 200)}`);
  return res.json();
}
const el = (tag, attrs = {}, text = "") => {
  const e = document.createElement(tag);
  Object.entries(attrs).forEach(([k, v]) => e.setAttribute(k, v));
  if (text) e.textContent = text;
  return e;
};
const show = (id) => $(id).classList.remove("hidden");
const guarded = (fn) => async (ev) => {
  ev.preventDefault();
  try { await fn(ev); } catch (e) { $("secure-status").textContent = `Error: ${e.message}`; }
};

function renderModes(modes) {
  $("modes").replaceChildren(...Object.entries(modes).map(([k, v]) =>
    el("span", { class: v === "live" ? "live" : "stub", title: v }, `${k}: ${v === "live" ? "live" : "stub"}`)));
}

$("ask-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = { message: $("message").value, move_in_date: $("move-in").value || null };
  try {
    const r = await api("/api/ask", { method: "POST", body: JSON.stringify(body) });
    state.caseId = r.case_id; state.formId = r.form_id;
    renderModes(r.mode);
    $("answer").textContent = r.answer;
    $("checklist").replaceChildren(...r.checklist.map((item) => {
      const li = el("li");
      li.append(el("span", { class: "due" }, item.due_label), el("strong", {}, item.title), el("div", {}, item.detail));
      const src = el("div", { class: "src" }, "Source: ");
      item.sources.forEach((s, i) => {
        if (i) src.append(" · ");
        src.append(el("a", { href: s.url, target: "_blank", rel: "noopener" }, s.title), ` (as of ${s.as_of})`);
      });
      li.append(src);
      return li;
    }));
    show("step-checklist");
    await loadForm();
  } catch (e) { alert(e.message); }
});

async function loadForm() {
  state.schema = await api(`/api/forms/${state.formId}`);
  const form = $("anmeldung-form");
  form.replaceChildren();
  const sections = {};
  state.schema.fields.filter((f) => !f.sensitive && !f.signature).forEach((f) => {
    if (!sections[f.section]) {
      sections[f.section] = el("fieldset");
      sections[f.section].append(el("legend", {}, f.section.replace("_", " ")));
      form.append(sections[f.section]);
    }
    const label = el("label", {}, `${f.label} (${f.label_de})${f.required ? " *" : ""}`);
    let input;
    if (f.type === "select") {
      input = el("select", { name: f.key });
      input.append(el("option", { value: "" }, "-"), ...f.options.map((o) => el("option", { value: o }, o)));
    } else {
      input = el("input", { name: f.key, type: f.type === "date" ? "date" : "text" });
    }
    label.append(input);
    sections[f.section].append(label);
  });
  const btn = el("button", { type: "submit" }, "Prepare for review");
  form.append(btn);
  show("step-form");
}

$("anmeldung-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const fields = Object.fromEntries([...new FormData(ev.target)].filter(([, v]) => v));
  try {
    const p = await api(`/api/cases/${state.caseId}/form`, { method: "POST", body: JSON.stringify({ fields }) });
    $("preview").replaceChildren(...p.fields.map((f) => {
      const tr = el("tr");
      tr.append(el("td", {}, f.label_de), el("td", { class: f.status }, f.value || "missing"));
      return tr;
    }));
    $("pdf-link").href = p.pdf_url;
    $("appt-link").href = p.appointment_url;
    $("next-steps").replaceChildren(...p.next_steps.map((s) => el("li", {}, `${s.title}: ${s.detail}`)));
    show("step-preview"); show("step-secure");
  } catch (e) { alert(e.message); }
});

$("verify-start").addEventListener("submit", guarded(async (ev) => {
  const r = await api("/api/verify/start", { method: "POST", body: JSON.stringify({ case_id: state.caseId, phone: $("phone").value }) });
  state.requestId = r.request_id;
  $("secure-status").textContent = r.mode === "live" ? "Code sent by SMS." : "Stub mode: use code 123456.";
  show("verify-check");
}));

$("verify-check").addEventListener("submit", guarded(async (ev) => {
  const r = await api("/api/verify/check", { method: "POST", body: JSON.stringify({ request_id: state.requestId, code: $("code").value }) });
  if (!r.verified) { $("secure-status").textContent = "Wrong code."; return; }
  state.token = r.token;
  const form = $("secure-form");
  form.replaceChildren(...state.schema.fields.filter((f) => f.sensitive).map((f) => {
    const label = el("label", {}, `${f.label} (${f.label_de})`);
    label.append(el("input", { name: f.key, autocomplete: "off" }));
    return label;
  }), el("button", { type: "submit" }, "Save securely"));
  show("secure-form");
  $("secure-status").textContent = "Unlocked.";
}));

$("secure-form").addEventListener("submit", guarded(async (ev) => {
  const fields = Object.fromEntries([...new FormData(ev.target)].filter(([, v]) => v));
  const r = await api(`/api/cases/${state.caseId}/secure-fields`, { method: "POST", body: JSON.stringify({ fields }) });
  $("secure-status").textContent = `Saved: ${r.secure_fields_set.join(", ")}. Not sent to the AI.`;
}));

api("/api/health").then((h) => renderModes(h.integrations)).catch(() => {});
