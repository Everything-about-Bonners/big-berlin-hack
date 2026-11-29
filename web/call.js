// "Call the Amt for me" (app/calls.py): the agent phones the office in German, the user follows a translated live
// transcript, then confirms the result; an appointment lands on the path map (path.js window.bcAppointment) and by
// SMS. Shown only when the admin flag call_amt is on AND the server has an allowlist + Vonage Voice set up
// (GET /api/calls/config). The browser never sends a phone number: it picks one of the masked allowlisted numbers.
/* global bcFlag */
"use strict";

const CALL_TEXT = {
  en: { btn: "📞 Call for me", title: "Call the office for me", start: "Start the call", hang: "Hang up",
    live: "Call in progress", ended: "Call ended", dialing: "Calling…", ringing: "Ringing…", connecting: "Connecting…",
    agent: "BureauCat (AI)", clerk: "Office", confirm: "Add to my plan", none: "No appointment was agreed.",
    saved: "Saved to your case.", sms: "We sent you the details by SMS." },
  de: { btn: "📞 Für mich anrufen", title: "Das Amt für mich anrufen", start: "Anruf starten", hang: "Auflegen",
    live: "Anruf läuft", ended: "Anruf beendet", dialing: "Wählt…", ringing: "Es klingelt…", connecting: "Verbinde…",
    agent: "BureauCat (KI)", clerk: "Amt", confirm: "In meinen Plan übernehmen", none: "Es wurde kein Termin vereinbart.",
    saved: "Im Fall gespeichert.", sms: "Die Details kamen per SMS." },
  uk: { btn: "📞 Зателефонувати за мене", title: "Зателефонувати до установи за мене", start: "Почати дзвінок",
    hang: "Покласти слухавку", live: "Триває дзвінок", ended: "Дзвінок завершено", dialing: "Набираємо…",
    ringing: "Дзвонить…", connecting: "З'єднуємо…", agent: "BureauCat (ШІ)", clerk: "Установа",
    confirm: "Додати до мого плану", none: "Про запис не домовилися.", saved: "Збережено у справі.",
    sms: "Деталі надіслано SMS." },
  ar: { btn: "📞 اتصل نيابةً عني", title: "اتصل بالمكتب نيابةً عني", start: "ابدأ المكالمة", hang: "إنهاء المكالمة",
    live: "المكالمة جارية", ended: "انتهت المكالمة", dialing: "جارٍ الاتصال…", ringing: "يرن…", connecting: "جارٍ الربط…",
    agent: "BureauCat (ذكاء اصطناعي)", clerk: "المكتب", confirm: "أضِف إلى خطتي", none: "لم يتم الاتفاق على موعد.",
    saved: "حُفظ في ملفك.", sms: "أرسلنا التفاصيل برسالة SMS." },
  ru: { btn: "📞 Позвонить за меня", title: "Позвонить в ведомство за меня", start: "Начать звонок", hang: "Положить трубку",
    live: "Идёт звонок", ended: "Звонок завершён", dialing: "Набираем…", ringing: "Идут гудки…", connecting: "Соединяем…",
    agent: "BureauCat (ИИ)", clerk: "Ведомство", confirm: "Добавить в мой план", none: "О записи не договорились.",
    saved: "Сохранено в деле.", sms: "Детали отправлены по SMS." },
  tr: { btn: "📞 Benim yerime ara", title: "Daireyi benim yerime ara", start: "Aramayı başlat", hang: "Kapat",
    live: "Arama sürüyor", ended: "Arama bitti", dialing: "Aranıyor…", ringing: "Çalıyor…", connecting: "Bağlanıyor…",
    agent: "BureauCat (YZ)", clerk: "Daire", confirm: "Planıma ekle", none: "Randevu üzerinde anlaşılmadı.",
    saved: "Dosyana kaydedildi.", sms: "Ayrıntılar SMS ile gönderildi." },
  es: { btn: "📞 Llamar por mí", title: "Llamar a la oficina por mí", start: "Iniciar llamada", hang: "Colgar",
    live: "Llamada en curso", ended: "Llamada terminada", dialing: "Llamando…", ringing: "Sonando…", connecting: "Conectando…",
    agent: "BureauCat (IA)", clerk: "Oficina", confirm: "Añadir a mi plan", none: "No se acordó ninguna cita.",
    saved: "Guardado en tu caso.", sms: "Te enviamos los detalles por SMS." },
  fr: { btn: "📞 Appeler pour moi", title: "Appeler l'administration pour moi", start: "Lancer l'appel", hang: "Raccrocher",
    live: "Appel en cours", ended: "Appel terminé", dialing: "Appel…", ringing: "Ça sonne…", connecting: "Connexion…",
    agent: "BureauCat (IA)", clerk: "Administration", confirm: "Ajouter à mon plan", none: "Aucun rendez-vous convenu.",
    saved: "Enregistré dans ton dossier.", sms: "Les détails ont été envoyés par SMS." },
};

function callFmt(s) {
  const m = Math.floor(Math.max(0, s) / 60), r = Math.max(0, s) % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

if (typeof module !== "undefined") module.exports = { callFmt, CALL_TEXT };

if (typeof document !== "undefined" && typeof window !== "undefined") (function () {
  const mk = (tag, attrs = {}, text) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const lang = () => ((window.bcLang && window.bcLang()) || "en").slice(0, 2);
  const T = (k) => (CALL_TEXT[lang()] || CALL_TEXT.en)[k] || CALL_TEXT.en[k];
  let cfg = null;
  let dlg = null;
  const C = { id: null, token: null, timer: 0, ctx: null, view: null };

  async function loadConfig() {
    if (window.bcConfigReady) await window.bcConfigReady.catch(() => null);
    if (typeof bcFlag === "function" && !bcFlag("call_amt")) return;   // flag off: no request, no button
    try {
      const r = await fetch("/api/calls/config", { cache: "no-store" });
      cfg = r.ok ? await r.json() : null;
    } catch (_) { cfg = null; }
  }
  loadConfig();

  function button(ctx) {
    if (!cfg || !cfg.available || !(cfg.numbers || []).length || !window.bcCaseRef || !window.bcCaseRef()) return null;
    const b = mk("button", { type: "button", class: "bc-ghost bc-ink bc-call-btn" }, T("btn"));
    b.addEventListener("click", () => open(ctx));
    return b;
  }

  // ---------- dialog ----------
  function build() {
    dlg = mk("dialog", { class: "bc-letter bc-call", id: "call-dialog", "aria-labelledby": "call-title" });
    dlg.innerHTML = `
      <div class="bc-letter-head">
        <h2 id="call-title"></h2>
        <button type="button" class="bc-close" id="call-close" aria-label="Close">×</button>
      </div>
      <section data-step="setup">
        <p class="bc-text">BureauCat calls in German and says at the start that it is an AI assistant calling for you.
          You follow the call here, translated. Nothing is recorded; the transcript is saved with your case.</p>
        <label class="bc-field"><span>Your name (the assistant says it)</span><input id="call-name" maxlength="80" autocomplete="name"></label>
        <label class="bc-field"><span>Goal of the call</span><input id="call-goal" maxlength="300"></label>
        <label class="bc-field"><span>Preferred dates and times</span><input id="call-dates" maxlength="200" placeholder="e.g. next week, mornings"></label>
        <label class="bc-field"><span>What the assistant may also say (optional)</span><textarea id="call-notes" rows="2" maxlength="600"></textarea></label>
        <label class="bc-field"><span>Number to call</span><select id="call-number"></select></label>
        <p class="bc-faint-text">Never shared on the call: tax ID, passport/ID numbers, IBAN, religion. Max 4 minutes.</p>
        <label class="bc-agree-label"><input type="checkbox" id="call-consent"> <span>Yes, the AI assistant may make this call on my behalf.</span></label>
        <div class="bc-error-box" id="call-error" hidden></div>
        <div class="bc-row"><span></span><button type="button" class="bc-pill" id="call-start" disabled></button></div>
      </section>
      <section data-step="live" hidden>
        <div class="bc-call-bar">
          <span class="bc-call-dot" aria-hidden="true"></span>
          <strong id="call-status"></strong>
          <span class="bc-mono" id="call-timer">0:00</span>
          <span class="bc-faint-text" id="call-to"></span>
          <button type="button" class="bc-pill bc-call-hang" id="call-hang"></button>
        </div>
        <ol class="bc-call-transcript" id="call-transcript" aria-live="polite"></ol>
        <div id="call-outcome" hidden></div>
      </section>`;
    document.body.appendChild(dlg);
    const $ = (id) => dlg.querySelector(`#${id}`);
    $("call-close").addEventListener("click", () => close());
    dlg.addEventListener("cancel", (e) => { if (C.id && !C.ended) e.preventDefault(); });
    $("call-consent").addEventListener("change", (e) => { $("call-start").disabled = !e.target.checked; });
    $("call-start").addEventListener("click", start);
    $("call-hang").addEventListener("click", hangup);
  }
  const q = (id) => dlg.querySelector(`#${id}`);
  const step = (name) => dlg.querySelectorAll("section[data-step]").forEach((s) => { s.hidden = s.dataset.step !== name; });

  function open(ctx) {
    if (!dlg) build();
    C.ctx = ctx; C.id = null; C.ended = false;
    q("call-title").textContent = T("title");
    q("call-start").textContent = T("start");
    q("call-hang").textContent = T("hang");
    q("call-name").value = ctx.name || "";
    q("call-goal").value = `${ctx.stepTitle || "Book an appointment"}${ctx.city ? ` (${ctx.city})` : ""}`;
    q("call-dates").value = "";
    q("call-notes").value = ctx.goal ? `About: ${ctx.goal}` : "";
    q("call-number").replaceChildren(...cfg.numbers.map((n) => mk("option", { value: n.index }, n.label)));
    q("call-consent").checked = false; q("call-start").disabled = true;
    q("call-error").hidden = true;
    q("call-transcript").replaceChildren(); q("call-outcome").hidden = true;
    step("setup");
    dlg.showModal();
  }

  function close() {
    if (C.id && !C.ended && !confirm("The call is still running. Hang up?")) return;
    if (C.id && !C.ended) hangup();
    clearInterval(C.timer); C.timer = 0;
    dlg.close();
  }

  function err(text) { const e = q("call-error"); e.textContent = text; e.hidden = !text; }

  async function start() {
    const ref = window.bcCaseRef && window.bcCaseRef();
    if (!ref) { err("Open your case first."); return; }
    const body = { case_id: ref.caseId, number_index: Number(q("call-number").value) || 0,
      name: q("call-name").value.trim(), goal: q("call-goal").value.trim(), preferred_dates: q("call-dates").value.trim(),
      notes: q("call-notes").value.trim(), needs: C.ctx.stepTitle || "", language: lang(), consent: q("call-consent").checked };
    if (!body.name) { err("Please enter your name: the assistant says on whose behalf it calls."); return; }
    if (body.goal.length < 3) { err("Please say what the call is for."); return; }
    q("call-start").disabled = true; err("");
    try {
      const r = await fetch("/api/calls", { method: "POST", headers: { "Content-Type": "application/json",
        Authorization: `Bearer ${ref.token}` }, body: JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `Error ${r.status}`);
      C.id = d.call_id; C.token = d.view_token;
      q("call-to").textContent = d.to || "";
      step("live");
      render({ status: "dialing", transcript: [], elapsed_s: 0 });
      C.timer = setInterval(poll, 700);
    } catch (e) {
      err(e.message); q("call-start").disabled = false;
    }
  }

  async function poll() {
    if (!C.id) return;
    try {
      const r = await fetch(`/api/calls/${encodeURIComponent(C.id)}`, { headers: { "X-Call-Token": C.token }, cache: "no-store" });
      if (!r.ok) return;
      const v = await r.json();
      render(v);
      if (v.status === "ended" && v.outcome) { clearInterval(C.timer); C.timer = 0; C.ended = true; showOutcome(v); }
    } catch (_) { /* next tick */ }
  }

  async function hangup() {
    if (!C.id) return;
    q("call-hang").disabled = true;
    try { await fetch(`/api/calls/${encodeURIComponent(C.id)}/hangup`, { method: "POST", headers: { "X-Call-Token": C.token } }); } catch (_) { /* poll shows the state */ }
  }

  function render(v) {
    C.view = v;
    const st = v.status;
    const label = st === "live" ? T("live") : st === "ended" || st === "ending" ? `${T("ended")}${v.end_reason ? ` · ${v.end_reason}` : ""}` : T(st) || st;
    q("call-status").textContent = label;
    dlg.classList.toggle("is-live", st === "live");
    q("call-timer").textContent = `${callFmt(v.elapsed_s || 0)} / ${callFmt(v.max_s || 240)}`;
    q("call-hang").hidden = st === "ended" || st === "ending";
    const list = q("call-transcript");
    const rows = v.transcript || [];
    while (list.children.length > rows.length) list.lastChild.remove();
    rows.forEach((t, i) => {
      let li = list.children[i];
      if (!li) {
        li = mk("li", { class: `bc-call-line w-${t.who}` });
        li.append(mk("span", { class: "bc-call-who" }), mk("span", { class: "bc-call-de", lang: "de" }), mk("span", { class: "bc-call-tr" }));
        list.appendChild(li);
        li.scrollIntoView({ block: "nearest" });
      }
      li.children[0].textContent = `${t.who === "agent" ? T("agent") : T("clerk")} · ${callFmt(t.t || 0)}${t.interrupted ? " · interrupted" : ""}`;
      li.children[1].textContent = t.de;
      li.children[2].textContent = lang() === "de" ? "" : (t.tr || "…");
    });
  }

  function showOutcome(v) {
    const o = v.outcome || {}, box = q("call-outcome");
    box.hidden = false;
    box.className = "bc-call-outcome";
    if (v.outcome_confirmed) { box.replaceChildren(mk("p", { class: "bc-text" }, T("saved"))); return; }
    const f = (key, label, val, type = "text") => {
      const l = mk("label", { class: "bc-field" });
      l.append(mk("span", {}, label));
      const i = mk("input", { id: `call-o-${key}`, type, value: val || "" });
      l.append(i);
      return l;
    };
    box.replaceChildren(
      mk("div", { class: "bc-mono bc-label" }, "RESULT OF THE CALL · PLEASE CHECK"),
      mk("p", { class: "bc-text" }, o.summary || (o.result === "appointment" ? "" : T("none"))),
      f("date", "Date", o.date, "date"), f("time", "Time", o.time, "time"), f("place", "Place", o.place),
      f("reference", "Reference", o.reference), f("bring", "What to bring", (o.bring || []).join(", ")));
    const btn = mk("button", { type: "button", class: "bc-pill" }, T("confirm"));
    const note = mk("p", { class: "bc-faint-text", "aria-live": "polite" });
    btn.addEventListener("click", async () => {
      const val = (k) => (q(`call-o-${k}`)?.value || "").trim();
      const body = { result: val("date") ? "appointment" : (o.result === "none" ? "none" : "info"), date: val("date"),
        time: val("time"), place: val("place"), reference: val("reference"),
        bring: val("bring").split(",").map((s) => s.trim()).filter(Boolean), summary: o.summary || "" };
      btn.disabled = true;
      try {
        const r = await fetch(`/api/calls/${encodeURIComponent(C.id)}/confirm`, { method: "POST",
          headers: { "Content-Type": "application/json", "X-Call-Token": C.token }, body: JSON.stringify(body) });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || `Error ${r.status}`);
        note.textContent = `${T("saved")}${d.sms === "sent" ? ` ${T("sms")}` : ""}`;
        if (d.appointment && window.bcAppointment) window.bcAppointment(d.appointment);
        setTimeout(close, 900);   // let the user see "Saved" for a moment, then show the updated map
      } catch (e) { note.textContent = e.message; btn.disabled = false; }
    });
    box.append(btn, note);
  }

  window.bcCall = { button, reload: loadConfig };
})();
