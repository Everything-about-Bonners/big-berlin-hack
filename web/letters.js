// Snap a letter: photo / upload / PDF of a letter from an office -> black out ID / tax / bank numbers ON THE DEVICE
// -> POST /api/letters -> explanation + deadline, and the letter grows a new branch on the path map (path.js hook
// window.bcLetterAdded). Owner: lane:experience. Privacy rule (docs/DECISIONS.md "Snap a letter"): the black boxes
// are painted into the pixels before the image is encoded, so the covered parts never leave the browser; the server
// never stores the image. Flag: snap_letter (admin dashboard).
const LETTER_MAX_EDGE = 1600;      // px, longest side after downscaling
const LETTER_JPEG_Q = 0.8;
const LETTER_MAX_PDF = 6 * 1024 * 1024;
const LETTER_SAMPLES = [
  { id: "rundfunk", src: "samples/rundfunkbeitrag-zahlungsaufforderung.jpg", thumb: "samples/rundfunkbeitrag-zahlungsaufforderung-thumb.jpg",
    label: "Rundfunkbeitrag: Zahlungsaufforderung" },
  { id: "lea", src: "samples/auslaenderbehoerde-unterlagen.jpg", thumb: "samples/auslaenderbehoerde-unterlagen-thumb.jpg",
    label: "Ausländerbehörde: Bitte um Unterlagen" },
];

// Fit (w, h) into a box of max edge m, never upscaling. Pure: tested in tests/test_letters_ui.py.
function fitSize(w, h, m = LETTER_MAX_EDGE) {
  const k = Math.min(1, m / Math.max(w, h));
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
}

// A rectangle from two drag points, clamped to the canvas; null when too small to be meant.
function normRect(x0, y0, x1, y1, W, H, min = 6) {
  const cl = (v, hi) => Math.max(0, Math.min(hi, v));
  const x = cl(Math.min(x0, x1), W), y = cl(Math.min(y0, y1), H);
  const w = cl(Math.max(x0, x1), W) - x, h = cl(Math.max(y0, y1), H) - y;
  return w < min || h < min ? null : { x, y, w, h };
}

// "2026-12-12" -> "12 Dec" (UI language when Intl knows it).
function shortDate(iso, lang = "en") {
  if (!iso) return "";
  const d = new Date(`${iso.slice(0, 10)}T12:00:00`);
  try { return d.toLocaleDateString(lang, { day: "numeric", month: "short" }); } catch (_) { return iso.slice(0, 10); }
}

// What must happen by the deadline (exact strings, translated by web/i18n.js).
const ACTION_TEXT = { pay: "Pay", send_documents: "Send documents", reply: "Reply", widerspruch: "Object (Widerspruch)",
  appear: "Appointment", other: "Act", none: "For your information" };

const SMS_TEXT = {
  sent: "Confirmation SMS sent to your verified phone. Reminders: 3 days and 1 day before.",
  not_verified: "Your phone is not verified, so no SMS was sent. Verify it on the Secure fields step to get reminders.",
  rate_limited: "Reminders are set. No extra confirmation SMS (limit for today reached).",
  failed: "Reminders are set, but the confirmation SMS could not be sent right now.",
  no_phone: "Add and verify your phone (Secure fields step) to get SMS reminders before the deadline.",
};

if (typeof module !== "undefined") module.exports = { fitSize, normRect, shortDate, SMS_TEXT, LETTER_SAMPLES };

if (typeof document !== "undefined" && typeof window !== "undefined") (function () {
  const $ = (id) => document.getElementById(id);
  const mk = (tag, attrs = {}, text) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text != null) n.textContent = text;
    return n;
  };
  const S = { img: null, rects: [], pdf: null, drag: null, busy: false, scale: 1 };
  let dlg = null;

  const flagOn = () => !window.bcFlag || window.bcFlag("snap_letter");
  const uiLang = () => (window.bcLang && window.bcLang()) || document.documentElement.lang || "en";

  // ---------- dialog ----------
  function build() {
    dlg = mk("dialog", { class: "bc-letter", id: "letter-dialog", "aria-labelledby": "letter-title" });
    dlg.innerHTML = `
      <div class="bc-letter-head">
        <h2 id="letter-title">Snap a letter</h2>
        <button type="button" class="bc-close" id="letter-close" aria-label="Close">×</button>
      </div>
      <section data-step="pick">
        <p class="bc-text">Photograph any letter from a German office. We find the deadline, explain it in plain words and put it on your plan.</p>
        <div class="bc-letter-drop" id="letter-drop">
          <label class="bc-pill bc-letter-cam">📷 Take a photo<input type="file" id="letter-camera" accept="image/*" capture="environment" class="sr-only"></label>
          <label class="bc-ghost">Upload image or PDF<input type="file" id="letter-file" accept="image/*,application/pdf" class="sr-only"></label>
          <span class="bc-faint-text bc-letter-droptext">or drop a file here</span>
        </div>
        <div class="bc-mono bc-label">TRY A SAMPLE LETTER</div>
        <div class="bc-letter-samples" id="letter-samples"></div>
        <p class="bc-faint-text">Samples are fictional and marked MUSTER / SAMPLE.</p>
      </section>
      <section data-step="redact" hidden>
        <div class="bc-letter-privacy" role="note">
          <strong>Cover ID / tax / bank numbers before sending</strong>
          <span>Drag over a number to black it out. The covered parts are painted over on your device and never leave it.</span>
        </div>
        <div class="bc-letter-canvaswrap"><canvas id="letter-canvas" aria-label="Your letter. Drag to black out an area."></canvas></div>
        <div class="bc-letter-pdf" id="letter-pdf" hidden>
          <p class="bc-text"><strong id="letter-pdf-name"></strong></p>
          <p class="bc-text">PDFs can't be blacked out on your device, so the file is sent as it is. For full privacy, take a photo or a screenshot of the letter instead.</p>
          <label class="bc-agree-label"><input type="checkbox" id="letter-pdf-ok"> <span>Send this PDF anyway. It is read once and never stored.</span></label>
        </div>
        <div class="bc-row bc-letter-tools" id="letter-tools">
          <button type="button" class="bc-ghost" id="letter-undo">Undo</button>
          <button type="button" class="bc-ghost" id="letter-clear">Clear boxes</button>
          <span class="bc-faint-text" id="letter-count"></span>
        </div>
        <div class="bc-row">
          <button type="button" class="bc-link" id="letter-back">← Choose another</button>
          <button type="button" class="bc-pill" id="letter-send">Send to BureauCat</button>
        </div>
      </section>
      <section data-step="wait" hidden aria-live="polite">
        <div class="bc-mono bc-label">READING YOUR LETTER</div>
        <div class="bc-bar"><div id="letter-bar"></div></div>
        <p class="bc-faint-text" id="letter-wait-text">Gemini reads the letter, then we check the deadline and official sources…</p>
      </section>
      <section data-step="result" hidden>
        <div class="bc-letter-card" id="letter-card"></div>
        <div class="bc-row">
          <button type="button" class="bc-ghost" id="letter-again">Snap another</button>
          <button type="button" class="bc-pill" id="letter-show">See it on your plan →</button>
        </div>
      </section>
      <p class="bc-note bc-error" id="letter-error" hidden></p>`;
    document.body.appendChild(dlg);
    $("letter-close").addEventListener("click", close);
    dlg.addEventListener("cancel", (e) => { if (S.busy) e.preventDefault(); });
    dlg.addEventListener("click", (e) => { if (e.target === dlg && !S.busy) close(); });   // backdrop
    $("letter-camera").addEventListener("change", (e) => pickFile(e.target.files[0]));
    $("letter-file").addEventListener("change", (e) => pickFile(e.target.files[0]));
    const drop = $("letter-drop");
    ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", (e) => pickFile(e.dataTransfer?.files?.[0]));
    $("letter-samples").replaceChildren(...LETTER_SAMPLES.map((s) => {
      const b = mk("button", { type: "button", class: "bc-letter-sample", "data-sample": s.id });
      b.append(mk("img", { src: s.thumb, alt: "", width: "90", height: "120", loading: "lazy" }), mk("span", {}, s.label));
      b.addEventListener("click", () => pickSample(s));
      return b;
    }));
    $("letter-undo").addEventListener("click", () => { S.rects.pop(); draw(); });
    $("letter-clear").addEventListener("click", () => { S.rects = []; draw(); });
    $("letter-back").addEventListener("click", () => step("pick"));
    $("letter-send").addEventListener("click", send);
    $("letter-pdf-ok").addEventListener("change", syncSend);
    $("letter-again").addEventListener("click", () => { reset(); step("pick"); });
    $("letter-show").addEventListener("click", () => { close(); window.bcLetterShow?.(); });
    const cv = $("letter-canvas");
    cv.addEventListener("pointerdown", (e) => {
      if (!S.img) return;
      cv.setPointerCapture(e.pointerId);
      const p = pt(e); S.drag = { x0: p.x, y0: p.y, x1: p.x, y1: p.y };
    });
    cv.addEventListener("pointermove", (e) => { if (S.drag) { const p = pt(e); S.drag.x1 = p.x; S.drag.y1 = p.y; draw(); } });
    const end = () => {
      if (!S.drag) return;
      const r = normRect(S.drag.x0, S.drag.y0, S.drag.x1, S.drag.y1, cv.width, cv.height);
      if (r) S.rects.push(r);
      S.drag = null; draw();
    };
    cv.addEventListener("pointerup", end);
    cv.addEventListener("pointercancel", () => { S.drag = null; draw(); });
  }

  function step(name) {
    dlg.querySelectorAll("[data-step]").forEach((s) => { s.hidden = s.dataset.step !== name; });
    if (name !== "result") err("");
  }
  function err(text) { const e = $("letter-error"); e.hidden = !text; e.textContent = text || ""; }
  function reset() {
    S.img = null; S.rects = []; S.pdf = null; S.drag = null;
    $("letter-camera").value = ""; $("letter-file").value = ""; $("letter-pdf-ok").checked = false;
  }

  function open() {
    if (!flagOn()) return;
    if (!dlg) build();
    reset(); step("pick");
    const where = window.bcCaseRef?.();
    $("letter-title").textContent = where ? "Snap a letter for this case" : "Snap a letter";
    if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
  }
  function close() { if (S.busy) return; if (dlg?.close) dlg.close(); else dlg?.removeAttribute("open"); }
  window.bcLetterOpen = open;

  // ---------- reading the file ----------
  const readDataURL = (blob) => new Promise((ok, no) => {
    const fr = new FileReader();
    fr.onload = () => ok(fr.result); fr.onerror = () => no(new Error("Could not read the file."));
    fr.readAsDataURL(blob);
  });
  const loadImage = (src) => new Promise((ok, no) => {
    const im = new Image();
    im.onload = () => ok(im); im.onerror = () => no(new Error("This image could not be opened. Try a JPEG or PNG."));
    im.src = src;
  });

  async function pickFile(file) {
    if (!file) return;
    err("");
    try {
      if (file.type === "application/pdf" || /\.pdf$/i.test(file.name || "")) {
        if (file.size > LETTER_MAX_PDF) throw new Error("This PDF is too large (max 6 MB). A photo is enough.");
        S.pdf = { name: file.name || "letter.pdf", data: (await readDataURL(file)).split(",")[1] };
        S.img = null; S.rects = [];
        showRedact();
        return;
      }
      if (!/^image\//.test(file.type || "image/")) throw new Error("Please choose a photo (JPEG/PNG) or a PDF of the letter.");
      await useImage(await readDataURL(file));
    } catch (e) { err(e.message); }
  }
  async function pickSample(s) {
    err("");
    try {
      const src = s.id === "lea"
        ? "samples/auslaenderbehoerde-unterlagen.jpg"
        : "samples/rundfunkbeitrag-zahlungsaufforderung.jpg";
      const res = await fetch(src);
      if (!res.ok) throw new Error("The sample could not be loaded.");
      await useImage(await readDataURL(await res.blob()));
    } catch (e) { err(e.message); }
  }
  async function useImage(dataUrl) {
    const im = await loadImage(dataUrl);   // data: URL (the page CSP allows data: images, not blob:)
    const { w, h } = fitSize(im.naturalWidth, im.naturalHeight);
    const base = document.createElement("canvas");
    base.width = w; base.height = h;
    base.getContext("2d").drawImage(im, 0, 0, w, h);
    S.img = base; S.pdf = null; S.rects = [];
    showRedact();
  }

  function showRedact() {
    step("redact");
    const isPdf = Boolean(S.pdf);
    $("letter-pdf").hidden = !isPdf;
    $("letter-tools").hidden = isPdf;
    dlg.querySelector(".bc-letter-canvaswrap").hidden = isPdf;
    dlg.querySelector(".bc-letter-privacy").hidden = isPdf;
    if (isPdf) $("letter-pdf-name").textContent = S.pdf.name;
    else { const cv = $("letter-canvas"); cv.width = S.img.width; cv.height = S.img.height; draw(); }
    syncSend();
    $("letter-send").focus({ preventScroll: true });
  }
  function syncSend() { $("letter-send").disabled = Boolean(S.pdf) && !$("letter-pdf-ok").checked; }

  function pt(e) {
    const cv = $("letter-canvas"), r = cv.getBoundingClientRect();
    return { x: ((e.clientX - r.left) / r.width) * cv.width, y: ((e.clientY - r.top) / r.height) * cv.height };
  }
  function draw() {
    const cv = $("letter-canvas"), g = cv.getContext("2d");
    g.drawImage(S.img, 0, 0);
    g.fillStyle = "#000";
    S.rects.forEach((r) => g.fillRect(r.x, r.y, r.w, r.h));
    if (S.drag) {
      const r = normRect(S.drag.x0, S.drag.y0, S.drag.x1, S.drag.y1, cv.width, cv.height, 1);
      if (r) { g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(r.x, r.y, r.w, r.h); }
    }
    const n = S.rects.length;
    $("letter-count").textContent = n ? `${n} area${n > 1 ? "s" : ""} covered` : "Nothing covered yet";
    $("letter-undo").disabled = $("letter-clear").disabled = !n;
  }

  // The upload: the redacted canvas (boxes burned into the pixels), never the original file.
  function payload() {
    if (S.pdf) return { image: S.pdf.data, mime: "application/pdf" };
    const out = document.createElement("canvas");
    out.width = S.img.width; out.height = S.img.height;
    const g = out.getContext("2d");
    g.drawImage(S.img, 0, 0);
    g.fillStyle = "#000";
    S.rects.forEach((r) => g.fillRect(r.x, r.y, r.w, r.h));
    return { image: out.toDataURL("image/jpeg", LETTER_JPEG_Q).split(",")[1], mime: "image/jpeg" };
  }

  async function send() {
    if (S.busy) return;
    const ref = window.bcCaseRef?.() || null;
    const body = { ...payload(), language: window.bcLang ? window.bcLang() : null };
    if (ref) body.case_id = ref.caseId;
    S.busy = true; step("wait");
    const bar = $("letter-bar"); bar.style.transition = "none"; bar.style.width = "0";
    requestAnimationFrame(() => { bar.style.transition = "width 9s cubic-bezier(.1,.6,.3,1)"; bar.style.width = "90%"; });
    const t0 = performance.now();
    const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(), 45000);
    try {
      const headers = { "Content-Type": "application/json" };
      if (ref?.token) headers.Authorization = `Bearer ${ref.token}`;
      const res = await fetch("/api/letters", { method: "POST", headers, body: JSON.stringify(body), signal: ctrl.signal });
      let data = null;
      try { data = await res.json(); } catch (_) { /* not JSON */ }
      if (!res.ok) {
        const d = data && data.detail;
        if (res.status === 401) throw new Error("Unlock this case with the SMS code first (Secure fields step), then snap the letter again.");
        throw new Error(typeof d === "string" ? d : `Something went wrong (error ${res.status}). Please try again.`);
      }
      data._ms = Math.round(performance.now() - t0);
      bar.style.transition = "width .2s"; bar.style.width = "100%";
      S.busy = false;
      result(data);
      await window.bcLetterAdded?.(data);
    } catch (e) {
      S.busy = false; step("redact");
      err(ctrl.signal.aborted ? "Reading the letter took too long. Please try again." : e.message);
    } finally { clearTimeout(timer); body.image = ""; }
  }

  // ---------- result card ----------
  function result(r) {
    const L = r.letter || {}, card = $("letter-card");
    const lang = uiLang();
    const kids = [];
    const head = mk("div", { class: "bc-letter-top" });
    head.append(mk("span", { class: "bc-mono bc-tag" }, (L.letter_type || "Letter").toUpperCase()), mk("strong", {}, L.sender_office || ""));
    kids.push(head);
    if (L.subject) kids.push(mk("p", { class: "bc-faint-text" }, L.subject));
    if (L.deadline) {
      const chip = mk("div", { class: "bc-letter-deadline" });
      chip.append(mk("span", { class: "bc-mono" }, "DEADLINE"), mk("strong", {}, shortDate(L.deadline, lang)),
        mk("span", {}, ACTION_TEXT[L.deadline_action] || "Act"), mk("span", { class: "bc-faint-text" }, L.deadline));
      kids.push(chip);
      if ((L.deadline_why || []).length) {
        const why = mk("details", { class: "bc-letter-why" });
        why.append(mk("summary", {}, L.deadline_kind === "computed" ? "How we computed this deadline" : "Where this date comes from"));
        (L.deadline_why || []).forEach((w) => why.append(mk("p", { class: "bc-faint-text" }, w)));
        if (L.deadline_quote) why.append(mk("p", { class: "bc-faint-text" }, `“${L.deadline_quote}”`));
        kids.push(why);
      }
    } else {
      kids.push(mk("p", { class: "bc-faint-text" }, "No deadline found in this letter."));
    }
    kids.push(mk("p", { class: "bc-text" }, L.explanation || ""));
    const facts = [...(L.key_facts || [])];
    if (L.amount_eur != null) facts.unshift(`Amount: ${Number(L.amount_eur).toLocaleString(lang, { style: "currency", currency: "EUR" })}`);
    if (L.reference_masked) facts.push(`Reference: ${L.reference_masked}`);
    if (facts.length) {
      const ul = mk("ul", { class: "bc-letter-facts" });
      facts.slice(0, 7).forEach((f) => ul.append(mk("li", {}, f)));
      kids.push(mk("div", { class: "bc-mono bc-label" }, "KEY FACTS"), ul);
    }
    if ((L.next_steps || []).length) {
      const ol = mk("ol", { class: "bc-letter-steps" });
      L.next_steps.forEach((s) => { const li = mk("li"); li.append(mk("strong", {}, s.title), mk("span", {}, s.detail ? ` ${s.detail}` : "")); ol.append(li); });
      kids.push(mk("div", { class: "bc-mono bc-label" }, "NEXT STEPS · ADDED TO YOUR PLAN"), ol);
    }
    if (L.consult_advice) kids.push(mk("p", { class: "bc-letter-advice" }, `💬 ${L.advice_reason || "Consider free advice (Beratungsstelle) before the deadline."}`));
    const srcs = (r.checklist || []).find((i) => i.id === `letter-${L.id}`)?.sources || [];
    if (srcs.length) {
      const box = mk("div", { class: "source-chips" });
      srcs.forEach((s) => {
        let href = "#";
        try { href = new URL(s.url).href; } catch (_) { /* skip */ }
        const a = mk("a", { class: "source-chip", href, target: "_blank", rel: "noopener" });
        a.append(mk("span", { class: "source-title" }, s.title), mk("span", { class: "source-date" }, `as of ${s.as_of}`));
        box.append(a);
      });
      kids.push(mk("div", { class: "bc-mono bc-label" }, "OFFICIAL SOURCES"), box);
    }
    const sms = r.sms || {};
    const smsText = SMS_TEXT[sms.confirmation] || "";
    if (smsText) kids.push(mk("p", { class: `bc-letter-sms${sms.confirmation === "sent" ? " ok" : ""}` }, `📱 ${smsText}`));
    if (r.stub) kids.push(mk("p", { class: "bc-faint-text" }, "Demo mode: the letter reader runs as a stub on this server."));
    kids.push(mk("p", { class: "bc-disclaimer" }, "We never keep the photo. Check the deadline on the letter itself; BureauCat gives no legal advice."));
    card.replaceChildren(...kids);
    step("result");
    $("letter-show").focus({ preventScroll: true });
  }

  // ---------- entry points ----------
  function mountButtons() {
    const intro = $("ask-form");
    if (intro && !$("snap-letter-intro")) {
      const row = mk("div", { class: "bc-letter-entry" });
      const b = mk("button", { type: "button", class: "bc-ghost bc-letter-btn", id: "snap-letter-intro" }, "📷 Snap a letter");
      b.addEventListener("click", open);
      const s = mk("a", { href: "#", class: "bc-link", id: "snap-letter-sample" }, "Try a sample letter");
      s.addEventListener("click", (e) => { e.preventDefault(); open(); dlg.querySelector(".bc-letter-sample")?.focus(); });
      row.append(b, s);
      intro.after(row);
    }
    const nav = document.querySelector(".bc-nav");
    if (nav && !$("snap-letter-btn")) {
      const b = mk("button", { type: "button", class: "bc-link bc-letter-navbtn", id: "snap-letter-btn", title: "Snap a letter", "aria-label": "Snap a letter" });
      b.append(mk("span", { "aria-hidden": "true" }, "📷 "), mk("span", { class: "bc-letter-navtext" }, "Snap a letter"));
      b.addEventListener("click", open);
      nav.insertBefore(b, $("my-cases-btn") || null);
    }
    sync();
  }
  function sync() {
    const on = flagOn();
    ["snap-letter-btn"].forEach((id) => { const b = $(id); if (b) b.hidden = !on; });
    const row = document.querySelector(".bc-letter-entry");
    if (row) row.hidden = !on;
  }
  document.addEventListener("DOMContentLoaded", () => {
    mountButtons();
    (window.bcConfigReady || Promise.resolve()).then(sync);
    setInterval(sync, 60000);
    if (new URLSearchParams(location.search).has("snap")) (window.bcConfigReady || Promise.resolve()).then(() => flagOn() && open());
  });
})();
