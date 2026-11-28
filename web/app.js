// BureauCat frontend (lane:experience). Talks only to the /api contract in docs/ARCHITECTURE.md.
const $ = (id) => document.getElementById(id);
const state = { caseId: null, formId: null, schema: null, requestId: null, token: null };

// Streams the agent's steps into the loading card (like a chat that shows its work), then returns the result.
// Checklist items arrive one by one ("item" events) and are shown immediately; the final "result" replaces them
// with the complete, authoritative checklist.
async function askStreaming(body) {
  const streamed = [];
  const showItem = (item) => {
    streamed.push(item);
    const list = $("checklist");
    if (!list) return;
    if (streamed.length === 1) {
      $("answer").textContent = "Writing your checklist… every step links to its official source.";
      list.classList.add("journey-graph");
      list.replaceChildren();
      show("step-checklist");
    }
    renderJourneyNodes([item], streamed.length - 1).forEach((node) => list.appendChild(node));
  };
  const list = $("live-steps");
  const add = (text, cls = "running") => {
    if (!list) return;
    list.querySelectorAll(".live-step.running").forEach((li) => li.classList.replace("running", "done"));
    const li = document.createElement("li"); li.className = `live-step ${cls}`; li.textContent = text; list.append(li);
  };
  if (list) list.replaceChildren();
  let res;
  try {
    res = await fetch("/api/ask/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch (_) { res = null; }
  if (res && (res.status === 429 || res.status === 413)) throw new Error(await friendlyError(res));
  if (!res || !res.ok || !res.body) return api("/api/ask", { method: "POST", body: JSON.stringify(body) });
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const line = buf.slice(0, i).replace(/^data: /, ""); buf = buf.slice(i + 2);
      if (!line.trim()) continue;
      const ev = JSON.parse(line);
      if (ev.type === "step") add(ev.text, ev.kind === "done" ? "done" : "running");
      else if (ev.type === "item") showItem(ev.data);
      else if (ev.type === "result") { add("Showing your checklist", "done"); return ev.data; }
      else if (ev.type === "error") throw new Error(`${ev.status}: ${ev.detail}`);
    }
  }
  throw new Error("The connection closed before the answer arrived. Please try again.");
}

// 429 (rate limit) / 413 (too long): show the server's plain-language detail, not raw JSON.
async function friendlyError(res) {
  try { const j = await res.json(); if (typeof j.detail === "string") return j.detail; } catch (_) { /* not JSON */ }
  return res.status === 429 ? "Too many questions right now. Please wait a minute and try again." : `Error ${res.status}`;
}

async function api(path, opts = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 90000); // backend answers within ~60 s; never hang forever
  opts = { ...opts, signal: ctrl.signal };
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;

  const doFetch = () => fetch(path, { ...opts, headers });
  
  let res;
  let isNetworkError = false;
  try {
    res = await doFetch();
  } catch (e) {
    isNetworkError = true;
  }

  const method = opts.method || "GET";
  const isRetryable = isNetworkError || (res && [502, 503, 504].includes(res.status));
  const canRetryMethod = ["GET", "POST"].includes(method.toUpperCase());

  if (isRetryable && canRetryMethod) {
    await new Promise(r => setTimeout(r, 1500));
    isNetworkError = false;
    try {
      res = await doFetch();
    } catch (e) {
      isNetworkError = true;
    }
  }

  clearTimeout(timer);

  if (isNetworkError) {
    throw new Error("The app is updating, please try again in a few seconds");
  }

  if (res.status === 429 || res.status === 413) throw new Error(await friendlyError(res));
  
  if (!res.ok) {
    const errorId = res.headers.get("x-request-id");
    const errorIdText = errorId ? ` (Error id: ${errorId})` : "";
    if ([502, 503, 504].includes(res.status)) {
      throw new Error(`The app is updating, please try again in a few seconds${errorIdText}`);
    }
    const text = await res.text();
    const cleanText = text.slice(0, 200).trim();
    const errorDetail = cleanText || `Request failed`;
    throw new Error(`Error ${res.status}: ${errorDetail}${errorIdText}`);
  }
  return res.json();
}
const el = (tag, attrs = {}, text = "") => {
  const e = document.createElement(tag);
  Object.entries(attrs).forEach(([k, v]) => e.setAttribute(k, v));
  if (text) e.textContent = text;
  return e;
};
const show = (id) => $(id).classList.remove("hidden");
window.showError = (msg, contextNode) => {
  if (!contextNode) contextNode = document.querySelector("main");
  let errBox = contextNode.querySelector(".error-box");
  if (!errBox) {
    errBox = el("div", { class: "error-box" });
    contextNode.append(errBox);
  }
  errBox.textContent = msg;
};
window.clearError = (contextNode) => {
  if (!contextNode) contextNode = document.querySelector("main");
  const errBox = contextNode.querySelector(".error-box");
  if (errBox) errBox.remove();
};
const guarded = (fn) => async (ev) => {
  ev.preventDefault();
  try { await fn(ev); } catch (e) { 
    const errEl = $("secure-status") || $("case-secure-status") || $("case-save-status");
    if (errEl) errEl.textContent = `Error: ${e.message}`; 
  }
};

// /api/health reports every integration; /api/ask only some (no vonage). Merge updates into
// the last known modes so a partial update can never flip the badge to "Live Mode" wrongly.
let currentModes = {};
function renderModes(modes) {
  currentModes = { ...currentModes, ...(modes || {}) };
  // "cached" means a live answer served from the cache: still live, not a stub.
  const stubs = Object.entries(currentModes).filter(([, v]) => v !== "live" && v !== "cached").map(([k]) => k);
  const isStub = stubs.length > 0;
  const cached = Object.values(currentModes).includes("cached");
  const details = Object.entries(currentModes).map(([k, v]) => `${k}: ${v}`).join("\n");
  const badge = el("span", { class: isStub ? "badge stub" : "badge live", title: details },
    isStub ? "Stub Mode" : (cached ? "Live Mode · cached answer" : "Live Mode"));
  const children = [badge];
  if (isStub) children.push(el("span", { class: "stub-list" }, `Stub: ${stubs.join(", ")}`));
  $("modes").replaceChildren(...children);
}

function renderJourneyNodes(items, startIndex = 0) {
  return items.map((item, i) => {
    const isCompleted = item.status === 'completed' || item.status === 'done';
    const actorClass = item.actor === 'system' ? 'system' : 'user';
    const statusClass = isCompleted ? 'completed' : 'upcoming';
    
    const li = el("li", { class: `journey-node ${actorClass} ${statusClass}` });
    li.style.setProperty("--journey-delay", `${Math.min(i, 5) * 45}ms`);
    const icon = el("div", { class: `journey-icon ${actorClass}` }, isCompleted ? '✓' : (startIndex + i + 1));
    const content = el("div", { class: "journey-content" });
    
    const labelText = [];
    if (isCompleted) labelText.push('Completed');
    if (item.actor) labelText.push(item.actor === 'system' ? 'System Action' : 'Your Action');
    
    if (labelText.length > 0) {
       content.append(el("div", { class: "journey-actor-label" }, labelText.join(' • ')));
    }

    const titleDiv = el("div", { class: "journey-title" });
    if (item.due_label && !isCompleted) {
       titleDiv.append(el("span", { class: "due badge" }, item.due_label));
    }
    titleDiv.append(el("strong", {}, item.title));
    
    content.append(titleDiv);
    content.append(el("div", { class: "journey-detail detail" }, item.detail));
    
    if (item.sources && item.sources.length > 0) {
      const src = el("div", { class: "source-chips" });
      item.sources.forEach((s) => {
        const chip = el("a", { class: "source-chip", href: s.url, target: "_blank", rel: "noopener" });
        chip.append(el("span", { class: "source-title" }, s.title), el("span", { class: "source-date" }, `as of ${s.as_of}`));
        if (s.official === false) chip.append(el("span", { class: "source-date" }, " · not an official site"));
        src.append(chip);
      });
      content.append(src);
    }
    
    li.append(icon, content);
    return li;
  });
}

// Once a phone is bound, /pdf needs the Bearer token, which a plain link can't send.
function protectDownloadBtn(id) {
  const btn = $(id);
  if (!btn) return;
  btn.addEventListener("click", async (ev) => {
    if (!state.caseId) return;
    ev.preventDefault();
    const originalText = btn.textContent;
    btn.textContent = "Downloading...";
    btn.disabled = true;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 30000);
    try {
      const url = `/api/cases/${state.caseId}/pdf?type=official`;
      const headers = {};
      if (state.token) headers.Authorization = `Bearer ${state.token}`;
      const res = await fetch(url, { headers, signal: ctrl.signal });
      if (!res.ok) throw new Error(`PDF failed: ${res.status}`);
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = `official-anmeldung-${state.caseId}.pdf`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(objUrl);
    } catch (e) { showError(e.message, btn.closest('.card')); } finally { clearTimeout(timer); btn.textContent = originalText; btn.disabled = false; }
  });
}

// Official library forms: one card per document (main form, landlord confirmation, ...) with its source and version.
async function downloadPdf(url, filename, btn) {
  const original = btn.textContent;
  btn.textContent = "Downloading..."; btn.disabled = true;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 30000);
  try {
    const headers = state.token ? { Authorization: `Bearer ${state.token}` } : {};
    const res = await fetch(url, { headers, signal: ctrl.signal });
    if (!res.ok) throw new Error(`PDF failed: ${res.status}`);
    const objUrl = URL.createObjectURL(await res.blob());
    const a = el("a", { href: objUrl, download: filename });
    document.body.append(a); a.click(); a.remove();
    URL.revokeObjectURL(objUrl);
  } catch (e) { showError(e.message, btn.closest(".card")); } finally {
    clearTimeout(timer); btn.textContent = original; btn.disabled = false;
  }
}

function renderOfficialDocs(containerId, legacyBtnId, docs) {
  const box = $(containerId);
  if (!box) return;
  docs = docs || [];
  box.replaceChildren(...docs.map((d) => {
    const card = el("div", { class: "official-doc" });
    const img = el("img", { src: d.thumbnail_url, alt: `First page of ${d.title_de}`, loading: "lazy", width: "90" });
    const info = el("div", { class: "official-doc-info" });
    info.append(el("strong", {}, d.title_de),
      el("div", { class: "hint" }, d.audience === "landlord" ? `${d.title} · for your landlord to check and sign` : d.title),
      el("div", { class: "official-source" }, d.label));
    const src = el("a", { href: d.source_url, target: "_blank", rel: "noopener" }, "original");
    info.append(src);
    const btn = el("button", { type: "button", class: "btn-secondary" }, "Download filled PDF");
    btn.addEventListener("click", () => downloadPdf(d.pdf_url, `${d.form_id}-${state.caseId}.pdf`, btn));
    info.append(btn);
    card.append(img, info);
    return card;
  }));
  const legacy = $(legacyBtnId);
  if (legacy) legacy.parentElement.classList.toggle("hidden", docs.length > 0);
}

function protectPdfLink(id) {
  const link = $(id);
  if (!link) return;
  link.addEventListener("click", async (ev) => {
    if (!state.token) return;
    ev.preventDefault();
    const win = window.open("", "_blank");
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 30000);
    try {
      const res = await fetch(link.href, { headers: { Authorization: `Bearer ${state.token}` }, signal: ctrl.signal });
      if (!res.ok) throw new Error(`PDF failed: ${res.status}`);
      win.location = URL.createObjectURL(await res.blob());
    } catch (e) { win?.close(); showError(e.message, link.closest('.card')); } finally { clearTimeout(timer); }
  });
}

// The iframe can't send the Bearer token either, so once verified load the PDF as a blob.
async function loadPdfFrame(url) {
  const frame = $("pdf-frame");
  const loading = $("pdf-loading");
  if (!frame) return;

  if (loading) {
    loading.classList.remove("hidden");
  }

  let done = false;
  let fallback = null;
  const hideLoading = () => {
    if (done) return;
    done = true;
    if (fallback) clearTimeout(fallback);
    if (loading) loading.classList.add("hidden");
  };

  frame.onload = hideLoading;
  frame.onerror = hideLoading;

  if (!state.token) {
    // PDF rendering in Chromium/Safari often does not fire iframe onload.
    // Ensure the loading indicator is dismissed once loaded or via fallback.
    fallback = setTimeout(hideLoading, 1500);
    frame.src = url;
    return;
  }

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 30000);
  try {
    const res = await fetch(url, { headers: { Authorization: `Bearer ${state.token}` }, signal: ctrl.signal });
    if (!res.ok) throw new Error(`PDF failed: ${res.status}`);
    frame.src = URL.createObjectURL(await res.blob());
    hideLoading();
  } catch (e) {
    hideLoading();
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

// Unlock token is per case, so a token from an earlier case never "unlocks" another case page.
const caseTokenKey = (caseId) => `caseToken:${caseId}`;
function saveCaseToken(caseId, token) { if (caseId && token) sessionStorage.setItem(caseTokenKey(caseId), token); }
function loadCaseToken(caseId) { return caseId ? sessionStorage.getItem(caseTokenKey(caseId)) : null; }
function clearCaseToken(caseId) { if (caseId) sessionStorage.removeItem(caseTokenKey(caseId)); }

async function loadForm() {
  if (!state.formId || state.formId === "not-supported") return;
  state.schema = await api(`/api/forms/${state.formId}`);
  const form = $("anmeldung-form");
  state.formValues = state.formValues || {};
  
  const sectionsData = {};
  state.schema.fields.filter((f) => !f.sensitive && !f.signature).forEach((f) => {
    if (!sectionsData[f.section]) sectionsData[f.section] = [];
    sectionsData[f.section].push(f);
  });
  const sectionKeys = Object.keys(sectionsData);
  if (sectionKeys.length === 0) return;
  let currentIdx = 0;

  const renderSection = () => {
    form.replaceChildren();
    const secKey = sectionKeys[currentIdx];
    const fieldset = el("fieldset");
    const sectionName = secKey.replace(/_/g, " ");
    fieldset.append(el("legend", {}, sectionName.charAt(0).toUpperCase() + sectionName.slice(1)));

    sectionsData[secKey].forEach((f) => {
      const label = el("label", {});
      label.append(el("span", {}, `${f.label} (${f.label_de})`));
      if (f.required) label.append(el("span", { class: "required-indicator", title: "Required field" }, " *"));
      const attrs = { name: f.key };
      if (f.required) attrs.required = "required";
      let input;
      if (f.type === "select") {
        input = el("select", attrs);
        input.append(el("option", { value: "" }, "-"), ...f.options.map((o) => el("option", { value: o }, o)));
        if (state.formValues[f.key]) input.value = state.formValues[f.key];
      } else {
        input = el("input", { ...attrs, type: f.type === "date" ? "date" : "text" });
        if (state.formValues[f.key]) input.value = state.formValues[f.key];
      }
      label.append(input);
      fieldset.append(label);
    });
    form.append(fieldset);

    const controls = el("div", { style: "display: flex; gap: 1rem; margin-top: 1rem;" });
    if (currentIdx > 0) {
      const prevBtn = el("button", { type: "button", class: "secondary-btn" }, "Previous");
      prevBtn.addEventListener("click", () => {
        Object.assign(state.formValues, Object.fromEntries([...new FormData(form)]));
        currentIdx--;
        renderSection();
      });
      controls.append(prevBtn);
    }
    
    if (currentIdx < sectionKeys.length - 1) {
      const nextBtn = el("button", { type: "button" }, "Next");
      nextBtn.addEventListener("click", async () => {
        if (!form.reportValidity()) return;
        Object.assign(state.formValues, Object.fromEntries([...new FormData(form)]));
        nextBtn.disabled = true;
        const originalText = nextBtn.textContent;
        nextBtn.textContent = "Saving...";
        clearError(form.closest('.card'));
        try {
          const fields = Object.fromEntries([...new FormData(form)].filter(([, v]) => v));
          await api(`/api/cases/${state.caseId}/form`, { method: "POST", body: JSON.stringify({ fields }) });
          currentIdx++;
          renderSection();
        } catch (e) {
          nextBtn.disabled = false;
          nextBtn.textContent = originalText;
          showError(e.message, form.closest('.card'));
        }
      });
      controls.append(nextBtn);
    } else {
      const submitBtn = el("button", { type: "submit" }, "Prepare for review");
      controls.append(submitBtn);
    }
    form.append(controls);
  };
  
  // Re-render hook for "Fill demo case": the wizard shows one section at a time, so the
  // demo values go into state.formValues and the current section is redrawn from them.
  state.renderSection = renderSection;
  renderSection();
  show("step-form");
}

document.querySelectorAll(".preset-pill").forEach(btn => {
  btn.addEventListener("click", () => {
    const msg = $("message");
    if (msg) {
      msg.value = btn.dataset.prompt;
      // Focus the textarea so the user sees the update clearly
      msg.focus();
    }
  });
});

if ($("ask-form")) {
  $("ask-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = { message: $("message").value, move_in_date: null };  // the agent reads the date from the message
    const inputs = [$("ask-btn"), $("message"), $("move-in")];
    const setBusy = (busy) => inputs.forEach((i) => { if (i) i.disabled = busy; });
    clearError($("step-ask"));
    try {
      setBusy(true);
      ["step-checklist", "step-form", "step-preview", "step-next"].forEach((id) => $(id).classList.add("hidden"));
      show("step-loading");
      const r = await askStreaming(body);
      $("step-loading").classList.add("hidden");
      state.caseId = r.case_id; state.formId = r.form_id;
      // Same tab on purpose: sessionStorage (the unlock token) is per-tab and is not copied into a noopener/_blank tab.
      if ($("case-page-link")) {
        $("case-page-link").href = `case.html?id=${encodeURIComponent(state.caseId)}`;
        $("case-page-link-wrap").classList.remove("hidden");
      }
      if ($("case-page-btn")) {
        $("case-page-btn").onclick = () => window.location.href = `case.html?id=${encodeURIComponent(state.caseId)}`;
      }
      // Carry what the user already told us into the form so they don't type it twice.
      const sit = r.situation || {};
      state.formValues = state.formValues || {};
      [["move_in_date", sit.move_in_date], ["new_city", sit.to_city], ["prev_city", sit.from_city]]
        .forEach(([k, v]) => { if (v && !state.formValues[k]) state.formValues[k] = v; });
      renderModes(r.mode);
      $("answer").textContent = r.answer;
      if (!r.form_id) {                       // out of scope: just the explanation, no checklist or form
        $("checklist").replaceChildren();
        show("step-checklist");
        return;
      }
      $("checklist").classList.add("journey-graph");
      $("checklist").replaceChildren(...renderJourneyNodes(r.checklist));
      show("step-checklist");
      if (r.form_id && r.form_id !== "not-supported") {
        await loadForm();
      }
    } catch (e) {
      $("step-loading").classList.add("hidden");
      showError(e.message, $("step-ask"));
    } finally {
      setBusy(false);
    }
  });

  $("anmeldung-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearError($("step-form"));
    const btn = ev.target.querySelector('button[type="submit"]');
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Saving...";
    }
    const fields = Object.fromEntries([...new FormData(ev.target)].filter(([, v]) => v));
    try {
      const p = await api(`/api/cases/${state.caseId}/form`, { method: "POST", body: JSON.stringify({ fields }) });
      $("preview").replaceChildren(...p.fields.map((f) => {
        const tr = el("tr");
        tr.append(el("td", {}, f.label_de), el("td", { class: f.status }, f.value || "missing"));
        return tr;
      }));
      $("pdf-link").href = p.pdf_url;
      renderOfficialDocs("official-docs", "official-pdf-btn", p.documents);
      loadPdfFrame(p.pdf_url).catch((e) => console.warn("PDF frame:", e)); // never block the preview
      $("appt-link").href = p.appointment_url;
      $("next-steps").replaceChildren(...p.next_steps.map((s) => el("li", {}, `${s.title}: ${s.detail}`)));
      show("step-preview"); show("step-next");
    } catch (e) {
      showError(e.message, $("step-form"));
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Prepare for review";
      }
    }
  });

  protectPdfLink("pdf-link");
  protectDownloadBtn("official-pdf-btn");

}

if ($("case-app")) {
  const urlParams = new URLSearchParams(window.location.search);
  state.caseId = urlParams.get('id');
  if (!state.caseId) {
    $("case-secure-status").textContent = "Error: No case ID in URL (?id=...).";
  }

  protectPdfLink("case-pdf-link");
  protectDownloadBtn("case-official-pdf-btn");

  const savedToken = loadCaseToken(state.caseId);
  if (savedToken && state.caseId) {
    state.token = savedToken;
    $("case-secure-status").textContent = "Unlocked.";
    show("case-content");
    $("case-lock").classList.add("hidden");
    loadCaseDetails().catch(e => {
      clearCaseToken(state.caseId);
      state.token = null;
      $("case-content").classList.add("hidden");
      $("case-lock").classList.remove("hidden");
      $("case-secure-status").textContent = "Session expired, please unlock again.";
    });
  }

  $("case-verify-start").addEventListener("submit", guarded(async (ev) => {
    if (!state.caseId) throw new Error("No case ID");
    const r = await api("/api/verify/start", { method: "POST", body: JSON.stringify({ case_id: state.caseId, phone: $("case-phone").value }) });
    state.requestId = r.request_id;
    $("case-secure-status").textContent = r.mode === "live" ? "Code sent by SMS." : "Stub mode: use code 123456.";
    show("case-verify-check");
  }));

  $("case-verify-check").addEventListener("submit", guarded(async (ev) => {
    const r = await api("/api/verify/check", { method: "POST", body: JSON.stringify({ request_id: state.requestId, code: $("case-code").value }) });
    if (!r.verified) { $("case-secure-status").textContent = "Wrong code."; return; }
    state.token = r.token;
    saveCaseToken(state.caseId, r.token);
    $("case-secure-status").textContent = "Unlocked.";
    show("case-content");
    $("case-lock").classList.add("hidden");
    await loadCaseDetails();
  }));
  
  $("case-secure-form").addEventListener("submit", guarded(async (ev) => {
    const btn = ev.target.querySelector('button[type="submit"]');
    if (btn) btn.disabled = true;
    try {
      const fields = Object.fromEntries([...new FormData(ev.target)].filter(([, v]) => v));
      const r = await api(`/api/cases/${state.caseId}/secure-fields`, { method: "POST", body: JSON.stringify({ fields }) });
      $("case-save-status").textContent = `Saved: ${r.secure_fields_set.join(", ")}. Not sent to the AI.`;
      await loadCaseDetails();
    } finally {
      if (btn) btn.disabled = false;
    }
  }));

  $("case-qa-form").addEventListener("submit", guarded(async (ev) => {
    const input = $("case-qa-input");
    const question = input.value.trim();
    if (!question) return;
    const btn = $("case-qa-btn");
    btn.disabled = true;

    const hist = $("case-qa-history");
    const qEl = el("div", { style: "margin-bottom: 0.5rem;" }, `Q: ${question}`);
    const aEl = el("div", { class: "hint qa-loading", style: "margin-bottom: 1rem;" });
    const spinner = el("div", { class: "inline-spinner" });
    const thinking = el("span", {}, "Agent is thinking...");
    aEl.appendChild(spinner);
    aEl.appendChild(thinking);
    hist.appendChild(qEl);
    hist.appendChild(aEl);

    try {
      const r = await api(`/api/cases/${state.caseId}/followup`, {
        method: "POST",
        body: JSON.stringify({ message: question }),
      });
      aEl.classList.remove("hint", "qa-loading");
      aEl.textContent = `A: ${r.answer}`;
      input.value = ""; // only clear on success so a failed question isn't lost

      const items = r.new_checklist_items || [];
      const list = $("case-checklist");
      list.classList.add("journey-graph");
      renderJourneyNodes(items, list.children.length).forEach(node => list.appendChild(node));
    } catch (e) {
      // guarded() writes to #case-secure-status, which is hidden once unlocked; show the error inline.
      aEl.classList.remove("hint", "qa-loading");
      aEl.textContent = `Error: ${e.message}`;
    } finally {
      btn.disabled = false;
    }
  }));

  async function loadCaseDetails() {
    const c = await api(`/api/cases/${state.caseId}`);
    const sit = c.situation;
    $("case-situation").textContent = `Service: ${sit.service}. Moving ${sit.from_city ? 'from ' + sit.from_city : ''} to ${sit.to_city || ''} ${sit.move_in_date ? 'on ' + sit.move_in_date : ''}. People: ${sit.people}`;
    
    $("case-checklist").classList.add("journey-graph");
    $("case-checklist").replaceChildren(...renderJourneyNodes(c.checklist));

    const hist = $("case-qa-history");
    if (hist) {
      hist.replaceChildren(...(c.history || []).map(msg => {
        if (msg.role === 'user') {
          return el("div", { style: "margin-bottom: 0.5rem;" }, `Q: ${msg.text}`);
        } else {
          return el("div", { style: "margin-bottom: 1rem;" }, `A: ${msg.text}`);
        }
      }));
    }

    $("case-reminders").className = "reminder-list";
    $("case-reminders").replaceChildren(...c.reminders.map((r) => {
      const dateStr = new Date(r.send_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
      
      const icon = el("span", { class: "reminder-sms-icon" }, "SMS");
      const dateEl = el("span", { class: "reminder-date" });
      dateEl.append(icon, " " + dateStr);
      
      const statusBadge = el("span", { class: `badge status-${r.status.toLowerCase()}` }, r.status);
      const header = el("div", { class: "reminder-header" });
      header.append(dateEl, statusBadge);
      
      const body = el("div", { class: "reminder-body" }, `"${r.text}"`);
      
      const li = el("li", { class: "reminder-card" });
      li.append(header, body);
      return li;
    }));

    if (c.preview) {
      state.formId = c.preview.form_id;
      $("case-preview").replaceChildren(...c.preview.fields.map((f) => {
        const tr = el("tr");
        tr.append(el("td", {}, f.label_de), el("td", { class: f.status }, f.value || "missing"));
        return tr;
      }));
      $("case-pdf-link").href = c.preview.pdf_url;
      renderOfficialDocs("case-official-docs", "case-official-pdf-btn", c.preview.documents);
      $("case-appt-link").href = c.preview.appointment_url;
      
      if (!state.schema) {
        state.schema = await api(`/api/forms/${state.formId}`);
      }
      
      const form = $("case-secure-form");
      form.replaceChildren(...state.schema.fields.filter((f) => f.sensitive).map((f) => {
        const label = el("label", {}, `${f.label} (${f.label_de})`);
        const input = el("input", { name: f.key, autocomplete: "off" });
        if (c.secure_fields_set.includes(f.key)) {
          input.placeholder = "(already saved, enter to update)";
        }
        label.append(input);
        return label;
      }), el("button", { type: "submit" }, "Save securely"));
    } else {
      $("case-preview").replaceChildren(el("tr", {}, el("td", {colspan: 2}, "Form not started yet.")));
    }
  }
}

api("/api/health").then((h) => renderModes(h.integrations)).catch(() => {});

$("fill-demo-case")?.addEventListener("click", async () => {
  clearError($("step-form"));
  try {
    let demoFileName = "demo_case.json";
    if (state.formId === "kg1") {
      demoFileName = "demo_case_kg1.json";
    } else if (state.formId === "wohngeld") {
      demoFileName = "demo_case_wohngeld.json";
    }
    const demoData = await api(`/${demoFileName}`);
    if (demoData && demoData.fields) {
      const typed = Object.fromEntries([...new FormData($("anmeldung-form"))]);
      state.formValues = { ...(state.formValues || {}), ...typed, ...demoData.fields };
      if (state.renderSection) state.renderSection();
    }
  } catch (e) {
    showError("Could not load demo case: " + e.message, $("step-form"));
  }
});

$("print-checklist-btn")?.addEventListener("click", () => {
  window.print();
});
$("case-print-checklist-btn")?.addEventListener("click", () => {
  window.print();
});

$("start-over-btn")?.addEventListener("click", () => {
  if (state.caseId) {
    clearCaseToken(state.caseId);
  }
  state.caseId = null;
  state.formId = null;
  state.schema = null;
  state.requestId = null;
  state.token = null;
  state.formValues = null;
  state.renderSection = null;

  // Reset ask step
  if ($("message")) {
    $("message").value = "I moved from Bonn to Berlin. How do I register?";
    $("message").disabled = false;
  }
  if ($("move-in")) {
    $("move-in").value = "";
    $("move-in").disabled = false;
  }
  if ($("ask-btn")) {
    $("ask-btn").disabled = false;
  }
  if ($("voice-read-btn")) {
    $("voice-read-btn").disabled = false;
    $("voice-read-btn").textContent = "🔊 Read Aloud";
  }
  if ($("voice-input-btn")) {
    $("voice-input-btn").classList.remove("recording");
    $("voice-input-btn").textContent = "🎤";
  }
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }

  // Reset checklist step
  if ($("answer")) $("answer").textContent = "";
  if ($("checklist")) {
    $("checklist").replaceChildren();
    $("checklist").classList.remove("journey-graph");
  }
  if ($("case-page-link-wrap")) $("case-page-link-wrap").classList.add("hidden");
  if ($("case-page-link")) $("case-page-link").removeAttribute("href");
  if ($("case-page-btn")) $("case-page-btn").onclick = null;

  // Reset form step
  if ($("anmeldung-form")) $("anmeldung-form").replaceChildren();

  // Reset preview step
  if ($("preview")) $("preview").replaceChildren();
  if ($("official-docs")) $("official-docs").replaceChildren();
  if ($("pdf-link")) $("pdf-link").removeAttribute("href");
  if ($("appt-link")) $("appt-link").removeAttribute("href");
  if ($("next-steps")) $("next-steps").replaceChildren();
  if ($("pdf-loading")) $("pdf-loading").classList.add("hidden");
  if ($("pdf-frame")) $("pdf-frame").removeAttribute("src");


  // Hide later steps and show initial ask step
  ["step-loading", "step-checklist", "step-form", "step-preview", "step-next"].forEach((id) => {
    if ($(id)) $(id).classList.add("hidden");
  });
  if ($("step-ask")) $("step-ask").classList.remove("hidden");

  if (typeof window.scrollTo === "function") {
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
});
