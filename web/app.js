// BureauCat shared frontend helpers + case page (lane:experience). Main page flow: path.js.
// Talks only to the /api contract in docs/ARCHITECTURE.md.

const bcAppendNodes = function(...args) {
  for (const a of args) {
    this.appendChild(a instanceof Node ? a : document.createTextNode(String(a)));
  }
};
if (typeof Element !== "undefined") Element.prototype.bcAppend = bcAppendNodes;
if (typeof DocumentFragment !== "undefined") DocumentFragment.prototype.bcAppend = bcAppendNodes;

const $ = (id) => document.getElementById(id);
const state = { caseId: null, formId: null, schema: null, requestId: null, token: null };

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

async function checkPdfRes(res) {
  if (res.ok) return;
  let msg = `${res.status}`;
  try {
    const data = await res.json();
    if (data && data.detail) msg = data.detail;
  } catch (e) {}
  throw new Error(`PDF failed: ${msg}`);
}

const el = (tag, attrs = {}, text = "") => {
  const e = document.createElement(tag);
  Object.entries(attrs).forEach(([k, v]) => e.setAttribute(k, v));
  if (text instanceof Node) e.appendChild(text);
  else if (text) e.textContent = text;
  return e;
};
const show = (id) => $(id).classList.remove("hidden");
window.showError = (msg, contextNode) => {
  if (!contextNode) contextNode = document.querySelector("main");
  let errBox = contextNode.querySelector(".error-box");
  if (!errBox) {
    errBox = el("div", { class: "error-box" });
    contextNode.appendChild(errBox);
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
    if (errEl) {
      errEl.textContent = `Error: ${e.message}`;
      if (errEl.id === "case-secure-status") {
        const container = $("case-secure-status-container");
        if (container) {
          container.className = "error";
          container.classList.remove("hidden");
        }
      }
      if (errEl.id === "secure-status") {
        const container = $("secure-status-container");
        if (container) {
          container.className = "error";
          container.classList.remove("hidden");
        }
      }
    }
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
       content.appendChild(el("div", { class: "journey-actor-label" }, labelText.join(' • ')));
    }

    const titleDiv = el("div", { class: "journey-title" });
    if (item.due_label && !isCompleted) {
       titleDiv.appendChild(el("span", { class: "due badge" }, item.due_label));
    }
    titleDiv.appendChild(el("strong", {}, item.title));
    
    content.appendChild(titleDiv);
    content.appendChild(el("div", { class: "journey-detail detail" }, item.detail));
    
    if (item.sources && item.sources.length > 0) {
      const src = el("div", { class: "source-chips" });
      item.sources.forEach((s) => {
        const chip = el("a", { class: "source-chip", href: s.url, target: "_blank", rel: "noopener" });
        chip.appendChild(el("span", { class: "source-title" }, s.title)); chip.appendChild(el("span", { class: "source-date" }, `as of ${s.as_of}`));
        if (s.official === false) chip.appendChild(el("span", { class: "source-date" }, " · not an official site"));
        src.appendChild(chip);
      });
      content.appendChild(src);
    }
    
    li.appendChild(icon); li.appendChild(content);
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
      await checkPdfRes(res);
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = `official-anmeldung-${state.caseId}.pdf`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(objUrl);
    } catch (e) { showError(e.message, btn.closest('.bc-p, .bc-lock-box')); } finally { clearTimeout(timer); btn.textContent = originalText; btn.disabled = false; }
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
    await checkPdfRes(res);
    const objUrl = URL.createObjectURL(await res.blob());
    const a = el("a", { href: objUrl, download: filename });
    document.body.appendChild(a); a.click(); a.remove();
    URL.revokeObjectURL(objUrl);
  } catch (e) { showError(e.message, btn.closest(".bc-p, .bc-lock-box")); } finally {
    clearTimeout(timer); btn.textContent = original; btn.disabled = false;
  }
}

// An official ONLINE application (no PDF exists or it is filed online): link + the answers to copy into it.
function officialLinkCard(d) {
  const card = el("div", { class: "official-doc official-link" });
  const info = el("div", { class: "official-doc-info" });
  const a = el("a", { href: d.apply_url || d.source_url, target: "_blank", rel: "noopener", class: "bc-link" }, `${d.title_de} ↗`);
  info.append(el("span", { class: "bc-faint-text" }, "Official application"), a,
    el("div", { class: "official-source" }, `online, on ${d.source_domain}${d.stand ? ` · ${d.stand}` : ""}`));
  if (d.summary) info.append(copyBlock(d.summary));
  card.append(info);
  return card;
}

// Plain-text answers with a Copy button (for official online forms we cannot fill for the user).
function copyBlock(text) {
  const wrap = el("div", { class: "copy-block" });
  const pre = el("pre", { class: "copy-text" }, text);
  const btn = el("button", { type: "button", class: "bc-ghost" }, "Copy your answers");
  btn.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(text); btn.textContent = "Copied ✓"; }
    catch (_) { const r = document.createRange(); r.selectNodeContents(pre); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); btn.textContent = "Selected: press Ctrl+C"; }
    setTimeout(() => { btn.textContent = "Copy your answers"; }, 2500);
  });
  wrap.append(pre, btn);
  return wrap;
}

function renderOfficialDocs(containerId, legacyBtnId, docs) {
  const box = $(containerId);
  if (!box) return;
  docs = docs || [];
  box.replaceChildren(...docs.map((d) => {
    if (d.kind === "link") return officialLinkCard(d);
    const card = el("div", { class: "official-doc" });
    const img = el("img", { src: d.thumbnail_url, alt: `First page of ${d.title_de}`, loading: "lazy", width: "90" });
    const info = el("div", { class: "official-doc-info" });
    info.appendChild(el("strong", {}, d.title_de));
    info.appendChild(el("div", { class: "bc-faint-text" }, d.audience === "landlord" ? `${d.title} · for your landlord to check and sign` : d.title));
    info.appendChild(el("div", { class: "official-source" }, d.label));
    const src = el("a", { href: d.source_url, target: "_blank", rel: "noopener" }, "original");
    info.appendChild(src);
    const btn = el("button", { type: "button", class: "bc-ghost" }, "Download filled PDF");
    btn.addEventListener("click", () => downloadPdf(d.pdf_url, `${d.form_id}-${state.caseId}.pdf`, btn));
    info.appendChild(btn);
    card.appendChild(img); card.appendChild(info);
    return card;
  }));
  const legacy = $(legacyBtnId);
  if (legacy) legacy.parentElement.classList.toggle("hidden", docs.length > 0);
}

function renderNextSteps(containerId, steps) {
  const container = $(containerId);
  if (!container) return;
  if (!steps || steps.length === 0) {
    container.replaceChildren();
    return;
  }
  
  const title = el("h3", { style: "margin-top: 1.5rem; margin-bottom: 0.5rem;" }, "Next Steps");
  const ul = el("ul", { class: "journey-graph", style: "margin-top: 0; padding-left: 0;" });
  
  steps.forEach((step, i) => {
    const li = el("li", { class: "journey-node upcoming" });
    const icon = el("div", { class: "journey-icon" }, i + 1);
    const content = el("div", { class: "journey-content" });
    
    const titleDiv = el("div", { class: "journey-title" });
    titleDiv.appendChild(el("strong", {}, step.title));
    content.appendChild(titleDiv);
    
    content.appendChild(el("div", { class: "journey-detail detail" }, step.detail));
    
    if (step.url) {
      const link = el("a", { href: step.url, target: "_blank", rel: "noopener", class: "bc-link" }, "Open link ↗");
      content.appendChild(el("div", { style: "margin-top: 0.5rem;" }, link));
    }
    
    if (step.source) {
       const src = el("div", { class: "source-chips", style: "margin-top: 0.5rem;" });
       const chip = el("a", { class: "source-chip", href: step.source.url, target: "_blank", rel: "noopener" });
       chip.appendChild(el("span", { class: "source-title" }, step.source.title));
       chip.appendChild(el("span", { class: "source-date" }, `as of ${step.source.as_of}`));
       if (step.source.official === false) chip.appendChild(el("span", { class: "source-date" }, " · not an official site"));
       src.appendChild(chip);
       content.appendChild(src);
    }
    
    li.appendChild(icon);
    li.appendChild(content);
    ul.appendChild(li);
  });
  
  container.replaceChildren(title, ul);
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
      await checkPdfRes(res);
      win.location = URL.createObjectURL(await res.blob());
    } catch (e) { win?.close(); showError(e.message, link.closest('.bc-p, .bc-lock-box')); } finally { clearTimeout(timer); }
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
    await checkPdfRes(res);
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

if ($("case-app")) {
  const urlParams = new URLSearchParams(window.location.search);
  state.caseId = urlParams.get('id');
  if (!state.caseId) {
    if (typeof setCaseSecureStatus === "function") setCaseSecureStatus("Error: No case ID in URL (?id=...).", "error"); else $("case-secure-status").textContent = "Error: No case ID in URL (?id=...).";
  }

  protectPdfLink("case-pdf-link");
  protectDownloadBtn("case-official-pdf-btn");

  // Any of your cases (by id): this tab's token, the token in My cases (web/cases.js), or one from your account.
  const savedToken = loadCaseToken(state.caseId) || window.bcCases?.smsTokenFor(state.caseId);
  if (savedToken && state.caseId) unlockWith(savedToken);
  else if (state.caseId && window.bcCases) window.bcCases.caseToken(state.caseId).then((t) => { if (t) unlockWith(t); });

  function unlockWith(savedToken) {
    state.token = savedToken;
    saveCaseToken(state.caseId, savedToken);
    setCaseSecureStatus("Unlocked.", "success");
    show("case-content");
    $("case-lock").classList.add("hidden");
    if ($("case-packet") && window.bcCases?.packetBox) {   // "📦 Download everything" (all of your cases)
      $("case-packet").replaceChildren(window.bcCases.packetBox("case-packet-box", { id: state.caseId, token: savedToken }));
    }
    loadCaseDetails().catch(e => {
      clearCaseToken(state.caseId);
      state.token = null;
      $("case-content").classList.add("hidden");
      $("case-lock").classList.remove("hidden");
      setCaseSecureStatus("Session expired, please unlock again.", "error");
    });
  }


  function caseCodeBoxes(len) {
    const boxes = Array.from({ length: len }, (_, k) => el("input", { class: "bc-code", inputmode: "numeric",
      autocomplete: k ? "off" : "one-time-code", "aria-label": `Digit ${k + 1} of ${len}` }));
    const sync = () => {
      $("case-code").value = boxes.map((b) => b.value).join("");
      boxes.forEach((b) => b.classList.toggle("filled", Boolean(b.value)));
      if ($("case-code").value.length === len) $("case-verify-check").requestSubmit();
    };
    boxes.forEach((b, k) => {
      b.addEventListener("input", () => {
        const digits = b.value.replace(/\D/g, "");
        if (digits.length > 1) {
          digits.slice(0, len - k).split("").forEach((d, j) => { boxes[k + j].value = d; });
          boxes[Math.min(len, k + digits.length) - 1].focus();
        } else { b.value = digits; if (digits && k < len - 1) boxes[k + 1].focus(); }
        sync();
      });
      b.addEventListener("keydown", (e) => { if (e.key === "Backspace" && !b.value && k) boxes[k - 1].focus(); });
    });
    $("case-code-boxes").replaceChildren(...boxes);
    boxes[0].focus();
  }


  function setCaseSecureStatus(text, type = "info") {
    const container = $("case-secure-status-container");
    const status = $("case-secure-status");
    if (!text) {
      container.classList.add("hidden");
      status.textContent = "";
      return;
    }
    container.className = type;
    container.classList.remove("hidden");
    status.textContent = text;
  }

  const btnCaseVerifyBack = $("btn-case-verify-back");
  if (btnCaseVerifyBack) {
    btnCaseVerifyBack.addEventListener("click", () => {
      $("case-verify-check").classList.add("hidden");
      $("case-verify-start").classList.remove("hidden");
      setCaseSecureStatus("", "info");
    });
  }

  $("case-verify-start").addEventListener("submit", guarded(async (ev) => {
    if (!state.caseId) throw new Error("No case ID");
    const btn = $("btn-case-verify-start");
    btn.textContent = "Sending…";
    btn.disabled = true;
    try {
      const username = $("case-username").value.trim();
      const password = $("case-password").value;
      const phone = $("case-phone").value.trim();
      const r = await api("/api/verify/start", { method: "POST", body: JSON.stringify({ case_id: state.caseId, username, password, phone }) });
      state.requestId = r.request_id;
      $("case-code-sent-to").textContent = r.mode === "live" ? `SMS sent to ${phone}` : "Stub mode: use code 123456";
      $("case-verify-start").classList.add("hidden");
      $("case-verify-check").classList.remove("hidden");
      caseCodeBoxes(r.mode === "live" ? 4 : 6);
    } finally {
      btn.textContent = "Create / Log in";
      btn.disabled = false;
    }
  }));

  $("case-verify-check").addEventListener("submit", guarded(async (ev) => {
    const btn = $("btn-case-verify-check");
    btn.textContent = "Verifying…";
    btn.disabled = true;
    try {
      const r = await api("/api/verify/check", { method: "POST", body: JSON.stringify({ request_id: state.requestId, code: $("case-code").value }) });
      if (!r.verified) { 
        setCaseSecureStatus("Wrong code.", "error");
        $("case-lock").classList.remove("denied");
        void $("case-lock").offsetWidth;
        $("case-lock").classList.add("denied");
        return; 
      }
      state.token = r.token;
      saveCaseToken(state.caseId, r.token);
      window.bcCases?.verified(state.caseId, r);
      $("case-lock").classList.remove("denied");
      $("case-lock").classList.add("granted");
      setTimeout(async () => {
        show("case-content");
        $("case-lock").classList.add("hidden");
        await loadCaseDetails();
      }, 500);
    } finally {
      btn.textContent = "Unlock";
      btn.disabled = false;
    }
  }));
  
  const caseBackStart = $("case-back-to-graphs-start");
  if (caseBackStart) caseBackStart.addEventListener("click", () => { window.location.href = "/"; });
  const caseBackCheck = $("case-back-to-graphs-check");
  if (caseBackCheck) caseBackCheck.addEventListener("click", () => { window.location.href = "/"; });

  $("case-secure-form").addEventListener("submit", guarded(async (ev) => {
    const btn = ev.target.querySelector('button[type="submit"]');
    if (btn) btn.disabled = true;
    try {
      const fields = Object.fromEntries([...new FormData(ev.target)].filter(([, v]) => v));
      const r = await api(`/api/cases/${state.caseId}/secure-fields`, { method: "POST", body: JSON.stringify({ fields }) });
      $("case-save-status").textContent = r.message || "Added to your official form. Download the filled PDF above.";
      await loadCaseDetails();
    } finally {
      if (btn) btn.disabled = false;
    }
  }));

  const qaInput = $("case-qa-input");
  const qaBtn = $("case-qa-btn");
  if (qaInput && qaBtn) {
    qaInput.addEventListener("input", () => {
      qaBtn.disabled = !qaInput.value.trim();
    });
  }

  $("case-qa-form").addEventListener("submit", guarded(async (ev) => {
    const input = $("case-qa-input");
    const question = input.value.trim();
    if (!question) return;
    const btn = $("case-qa-btn");
    btn.disabled = true;

    const widget = $("case-qa-widget");
    if (widget) widget.classList.add("expanded");

    const hist = $("case-qa-history");
    const qEl = el("div", { class: "bc-chat-msg user" }, question);
    const aEl = el("div", { class: "bc-chat-msg ai qa-loading" });
    const spinner = el("div", { class: "inline-spinner" });
    const thinking = el("span", { style: "color: var(--muted); font-size: 14px;" }, "Agent is thinking...");
    aEl.appendChild(spinner);
    aEl.appendChild(thinking);
    hist.appendChild(qEl);
    hist.appendChild(aEl);
    hist.scrollTop = hist.scrollHeight;

    try {
      const r = await api(`/api/cases/${state.caseId}/followup`, {
        method: "POST",
        body: JSON.stringify({ message: question }),
      });
      aEl.classList.remove("qa-loading");
      aEl.textContent = r.answer;
      input.value = ""; // only clear on success so a failed question isn't lost
      input.dispatchEvent(new Event("input"));
      hist.scrollTop = hist.scrollHeight;

      const items = r.new_checklist_items || [];
      const list = $("case-checklist");
      list.classList.add("journey-graph");
      renderJourneyNodes(items, list.children.length).forEach(node => list.appendChild(node));
    } catch (e) {
      // guarded() writes to #case-secure-status, which is hidden once unlocked; show the error inline.
      aEl.classList.remove("qa-loading");
      aEl.textContent = `Error: ${e.message}`;
    } finally {
      btn.disabled = false;
    }
  }));

  async function loadCaseDetails() {
    const c = await api(`/api/cases/${state.caseId}`);
    const sit = c.situation;
    $("case-situation").textContent = `Service: ${sit.service}. Moving ${sit.from_city ? 'from ' + sit.from_city : ''} to ${sit.to_city || ''} ${sit.move_in_date ? 'on ' + sit.move_in_date : ''}. People: ${sit.people}`;
    // Step progress from the path map: this tab's saved case, else My cases (stored with the case on the server).
    try {
      const saved = JSON.parse(sessionStorage.getItem("bureaucat:case") || "null");
      const mine = window.bcCases?.progressOf(state.caseId);
      const p = saved?.r?.case_id === state.caseId && saved.total ? saved : mine?.total ? mine : null;
      if (p) $("case-situation").textContent += ` · Path: ${Math.min(p.cur, p.total)} of ${p.total} steps done.`;
    } catch (_) { /* no saved progress */ }
    
    $("case-checklist").classList.add("journey-graph");
    $("case-checklist").replaceChildren(...renderJourneyNodes(c.checklist));

    const hist = $("case-qa-history");
    const widget = $("case-qa-widget");
    if (hist) {
      const msgs = c.history || [];
      hist.replaceChildren(...msgs.map(msg => {
        if (msg.role === 'user') {
          return el("div", { class: "bc-chat-msg user" }, msg.text);
        } else {
          return el("div", { class: "bc-chat-msg ai" }, msg.text);
        }
      }));
      if (msgs.length > 0 && widget) {
        widget.classList.add("expanded");
      }
      hist.scrollTop = hist.scrollHeight;
    }

    $("case-reminders").className = "reminder-list";
    $("case-reminders").replaceChildren(...c.reminders.map((r) => {
      const dateStr = new Date(r.send_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
      
      const icon = el("span", { class: "reminder-sms-icon" }, "SMS");
      const dateEl = el("span", { class: "reminder-date" });
      dateEl.appendChild(icon); dateEl.appendChild(document.createTextNode(" " + dateStr));
      
      const statusBadge = el("span", { class: `badge status-${r.status.toLowerCase()}` }, r.status);
      const header = el("div", { class: "reminder-header" });
      header.appendChild(dateEl); header.appendChild(statusBadge);
      
      const body = el("div", { class: "reminder-body" }, `"${r.text}"`);
      
      const li = el("li", { class: "reminder-card" });
      li.appendChild(header); li.appendChild(body);
      return li;
    }));

    if (c.preview) {
      state.formId = c.preview.form_id;
      $("case-preview").replaceChildren(...c.preview.fields.map((f) => {
        const tr = el("tr");
        tr.appendChild(el("td", {}, f.label_de)); tr.appendChild(el("td", { class: f.status }, f.value || "missing"));
        return tr;
      }));
      $("case-pdf-link").href = c.preview.pdf_url;
      renderOfficialDocs("case-official-docs", "case-official-pdf-btn", c.preview.documents);
      renderNextSteps("case-next-steps", c.preview.next_steps);
      $("case-appt-link").href = c.preview.appointment_url || "#";
      $("case-appt-link").style.display = c.preview.appointment_url ? "" : "none";
      if ($("case-appt-sep")) {
        $("case-appt-sep").style.display = c.preview.appointment_url ? "" : "none";
      }
      
      if (!state.schema) {
        state.schema = await api(`/api/forms/${state.formId}`);
      }
      
      const form = $("case-secure-form");
      const grid = el("div", { class: "bc-grid" });
      grid.bcAppend(...state.schema.fields.filter((f) => f.sensitive).map((f) => {
        const label = el("label", { class: "bc-field" });
        const input = el("input", { name: f.key, autocomplete: "off", class: "bc-secure-input" });
        const masked = (c.secure_masked || {})[f.key];
        input.placeholder = masked ? `saved: ${masked} (type to replace)` : (f.hint || "");
        label.bcAppend(el("span", { class: "bc-secure-label" }, `${f.label} · ${f.label_de}`));
        if (f.target) label.bcAppend(el("span", { class: "bc-secure-target" }, `Goes into: ${f.target}`));
        label.bcAppend(input);
        return label;
      }));
      const actions = el("div");
      actions.bcAppend(el("button", { type: "submit", class: "bc-pill" }, "Save securely"));
      form.replaceChildren(grid, actions);
    } else {
      $("case-preview").replaceChildren(el("tr", {}, el("td", {colspan: 2}, "Form not started yet.")));
      $("case-secure-form").replaceChildren(el("p", { class: "bc-faint-text" }, "Form not started yet."));
    }
  }
}

api("/api/health").then((h) => renderModes(h.integrations)).catch(() => {});

$("case-print-checklist-btn")?.addEventListener("click", () => {
  window.print();
});



// "Any questions on this part?" chat under each step: real answers from the follow-up API (no page reload).
(function wireChatToggles() {
  if (typeof document === "undefined") return;
  const init = () => document.querySelectorAll(".bc-chat-toggle").forEach((button) => {
    button.addEventListener("click", () => {
      const widget = button.closest(".bc-chat-widget");
      const closed = widget.classList.toggle("chat-closed");
      button.setAttribute("aria-expanded", String(!closed));
      button.textContent = closed ? "Open chat" : "Close chat";
    });
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();

(function wirePaneChat() {
  if (typeof document === "undefined") return;
  const init = () => {
    const form = document.getElementById("pane-chat-form");
    if (!form || form.dataset.wired) return;
    form.dataset.wired = "1";
    const input = document.getElementById("pane-chat-input");
    const btn = document.getElementById("pane-chat-btn");
    const hist = document.getElementById("pane-chat-history");
    const add = (cls, text) => {
      const d = document.createElement("div"); d.className = `bc-chat-msg ${cls}`; d.textContent = text;
      hist.bcAppend(d); d.scrollIntoView({ block: "nearest" }); return d;
    };
    // Keep the conversation across refreshes (per tab and case, like the saved case itself).
    const KEY = "bc-pane-chat";
    const load = () => { try { return JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (_) { return null; } };
    const remember = (cls, text) => {
      if (!state.caseId) return;
      const cur = load(); const msgs = cur && cur.caseId === state.caseId ? cur.msgs : [];
      msgs.push([cls, text]);
      try { sessionStorage.setItem(KEY, JSON.stringify({ caseId: state.caseId, msgs: msgs.slice(-40) })); } catch (_) { /* full */ }
    };
    let tries = 0;
    const restore = setInterval(() => {      // the case id is restored asynchronously by path.js
      if (++tries > 40 || hist.childElementCount) { clearInterval(restore); return; }
      if (!state.caseId) return;
      clearInterval(restore);
      const cur = load();
      if (cur && cur.caseId === state.caseId && cur.msgs.length) {   // instant: this tab's copy
        cur.msgs.forEach(([cls, text]) => add(cls, text));
        document.getElementById("pane-chat-widget")?.classList.add("expanded");
      }
      // The server keeps one conversation per case (step chat + case page Q&A): after the SMS check it follows
      // the user to new tabs and devices. Without a case token the endpoint says 401 and the tab copy stays.
      if (state.token) {
        const caseId = state.caseId;
        api(`/api/cases/${caseId}/history`).then((r) => {
          const msgs = (r.history || []).map((m) => [m.role === "user" ? "user" : "ai", m.text]);
          if (!msgs.length || state.caseId !== caseId) return;
          hist.replaceChildren();
          msgs.forEach(([cls, text]) => add(cls, text));
          try { sessionStorage.setItem(KEY, JSON.stringify({ caseId, msgs: msgs.slice(-40) })); } catch (_) { /* full */ }
          document.getElementById("pane-chat-widget")?.classList.add("expanded");
        }).catch(() => { /* keep the tab copy */ });
      }
    }, 250);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q || btn.disabled) return;
      if (!state.caseId) { add("ai", "Ask your goal first, then I can answer questions about each step."); return; }
      const step = (document.getElementById("pane-title")?.textContent || "").trim();
      document.getElementById("pane-chat-widget")?.classList.add("expanded"); // history is collapsed unless expanded
      add("user", q); input.value = ""; btn.disabled = true;
      const wait = add("ai", "…");
      try {
        const r = await api(`/api/cases/${state.caseId}/followup`, { method: "POST",
          body: JSON.stringify({ message: q, context: step ? `the step "${step}"` : null }) });
        wait.textContent = r.answer || "Sorry, I have no answer to that.";
        remember("user", q); remember("ai", wait.textContent);
      } catch (err) {
        wait.textContent = `Sorry, that did not work: ${err.message || err}`; wait.classList.add("bc-error");
      } finally { btn.disabled = false; input.focus(); }
    });
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
