// Main page (index.html): goal prompt -> path map -> workspace pane (design handoff "3a").
// Uses the shared helpers in app.js ($, el, api, state, renderModes, token + PDF helpers).

const SAVE_KEY = "bureaucat:case";
const DRAFT_KEY = "bureaucat:draft";
const TERMS_KEY = "bureaucat:terms";
const LEGACY_TERMS_KEY = "bc-agreed";
const ALT_TERMS_KEY = "bureaucat:agreed";
const APPOINTMENT_URL = "https://service.berlin.de/terminvereinbarung/";

function hasAgreedToTerms(storage = (typeof localStorage !== "undefined" ? localStorage : null)) {
  try {
    return storage?.getItem(TERMS_KEY) === "true" ||
      storage?.getItem(LEGACY_TERMS_KEY) === "1" ||
      storage?.getItem(ALT_TERMS_KEY) === "true";
  } catch (e) {
    return false;
  }
}

function setAgreedToTerms(value, storage = (typeof localStorage !== "undefined" ? localStorage : null)) {
  try {
    if (value) {
      storage?.setItem(TERMS_KEY, "true");
      storage?.setItem(LEGACY_TERMS_KEY, "1");
      storage?.setItem(ALT_TERMS_KEY, "true");
    } else {
      storage?.removeItem(TERMS_KEY);
      storage?.removeItem(LEGACY_TERMS_KEY);
      storage?.removeItem(ALT_TERMS_KEY);
    }
  } catch (e) {
    // catch exceptions silently
  }
}

function hasAgreed(storage = (typeof localStorage !== "undefined" ? localStorage : null)) {
  return hasAgreedToTerms(storage);
}

function setAgreed(storage = (typeof localStorage !== "undefined" ? localStorage : null)) {
  setAgreedToTerms(true, storage);
}

function resetAgreed(storage = (typeof localStorage !== "undefined" ? localStorage : null)) {
  setAgreedToTerms(false, storage);
}

const TYPE_LABEL = { step: "STEP", document: "DOCUMENT", form: "FORM", secure: "SECURE", appointment: "APPOINTMENT", goal: "GOAL", letter: "LETTER" };
const RADIUS = { step: 32, document: 30, form: 34, secure: 30, appointment: 38, goal: 46, letter: 36 };

const SERVICES = {
  anmeldung: (s) => ({
    goal: `Register in ${s.to_city || "Germany"}`, title: `Your path to registering in ${s.to_city || "Germany"}`,
    procedure: "Anmeldung — residence registration", end: ["Meldebescheinigung", "You're registered"],
    outcome: "You'll get your registration certificate (Meldebescheinigung) at the counter, the same day.",
  }),
  kindergeld: () => ({
    goal: "Kindergeld", title: "Your path to Kindergeld", procedure: "Kindergeld — child benefit",
    end: ["Kindergeld", "Application ready to submit"], outcome: "Send the signed application to the Familienkasse yourself. They reply by post.",
  }),
  wohngeld: () => ({
    goal: "Wohngeld", title: "Your path to Wohngeld", procedure: "Wohngeld — housing benefit",
    end: ["Wohngeld", "Application ready to submit"], outcome: "Send the signed application to your Wohngeld office yourself. They reply by post.",
  }),
  letter: (s) => ({  // a case started from a snapped letter (web/letters.js, app/letters.py)
    goal: s.topic || "Your letter", title: "Your plan for this letter", procedure: s.topic || "Letter from an office",
    end: ["Letter handled", "Done in time"], outcome: "You've handled the letter. Keep it with your papers.",
  }),
};
// A newborn path usually covers Kindergeld AND Elterngeld: then the title names both (not just the first one).
const BOTH_BENEFITS = {
  goal: "Kindergeld + Elterngeld", title: "Your path to Kindergeld and Elterngeld",
  procedure: "Kindergeld and Elterngeld after the birth", end: ["Kindergeld + Elterngeld", "Applications ready to submit"],
  outcome: "Send each signed application yourself. The offices reply by post.",
};
const service = (s, items = null) => {
  const text = (items || []).map((i) => `${i.title} ${i.detail || ""}`).join(" ");
  if (/kindergeld/i.test(`${s.service} ${s.case_type || ""} ${text}`) && /elterngeld/i.test(text)) return BOTH_BENEFITS;
  return baseService(s);
};
const baseService = (s) => (SERVICES[s.service] || (() => ({
  goal: s.topic || "Your goal", title: "Your path", procedure: s.topic || s.service,
  end: ["Goal reached", "All steps done"], outcome: "You've worked through every step.",
})))(s);

// The API returns a checklist, not typed steps: derive type and order here (no contract change).
// Layers = columns of the map; nodes in one layer can be done in parallel.
function buildSteps(r) {
  const s = r.situation || {};
  const svc = service(s, r.checklist);
  const flag = (n) => typeof window === "undefined" || !window.bcFlag || window.bcFlag(n); // admin feature flags (web/config.js)
  const hasForm = Boolean(r.form_id && r.form_id !== "not-supported") && flag("form_filling");
  const online = Boolean(r._online); // official online application: nothing to sign, nothing secure to merge
  const typeOf = (i) => {
    if (i.kind === "letter") return "letter"; // a snapped letter: its own node with the deadline chip
    const t = `${i.id} ${i.title}`;
    if (/appoint|termin|book/i.test(t)) return "appointment";
    if (/landlord|wohnungsgeber|passport|\bid\b|document|bring|unterlagen|certificate|bescheinigung/i.test(t)) return "document";
    return "step";
  };
  const route = s.from_city && s.to_city ? `${s.from_city} → ${s.to_city}` : (s.to_city || svc.goal);
  const layers = [[{ id: "goal", type: "step", title: "Your goal", sub: route }]];
  const regItem = (r.checklist || []).find((i) => s.service === "anmeldung" && i.id === "register");
  const own = hasForm ? [
    { id: "form", type: "form", title: "Fill the form", sub: "we pre-fill what you told us" + (regItem?.due_label ? ` · ${regItem.due_label}` : ""), due_label: regItem?.due_label },
    { id: "secure", type: "secure", title: "Secure fields", sub: "SMS code" },
    online ? { id: "review", type: "step", title: "Apply online", sub: "official site, copy your answers" }
      : { id: "review", type: "step", title: "Review & sign", sub: "Print, sign by hand" },
  ].filter((n) => n.id !== "secure" || (flag("sms_verify") && !online)) : [];
  // Each node lists the ids it depends on (deps). With the agent's depends_on we draw its real branches; without
  // it (older or cached answers) we keep the list order and only run consecutive documents in parallel.
  const nodes = [layers[0][0]];
  nodes[0].deps = [];
  const items = (r.checklist || []).filter((i) => !(hasForm && s.service === "anmeldung" && i.id === "register")); // the form step is the registration
  const hasDeps = items.some((i) => (i.depends_on || []).length);
  const byItem = new Map(), post = new Set(), seen = new Set(["goal"]);
  let group = ["goal"], last = null, chainEnd = null;
  const uid = (id) => { while (seen.has(id)) id += "_"; seen.add(id); return id; }; // edges and positions are keyed by id
  const sinks = (list) => list.filter((n) => n.id !== "goal" && !list.some((m) => m.deps.includes(n.id))).map((n) => n.id);
  const placeOwn = () => {
    let deps = hasDeps ? (sinks(nodes).length ? sinks(nodes) : ["goal"]) : group;
    own.forEach((n) => { nodes.push({ ...n, deps }); post.add(n.id); deps = [n.id]; });
    chainEnd = deps[0] === "goal" ? null : deps[0];
    group = deps; last = null;
  };
  for (const item of items) {
    const type = typeOf(item);
    // Fill in and sign before the step that USES the form: with depends_on that is applying / submitting / going there
    // (booking can run in parallel); without it, before the appointment as before.
    const usesForm = hasDeps ? /apply|submit|antrag|einreich|application|bring|hand in/i.test(`${item.id} ${item.title}`)
      || /on the day/i.test(item.due_label || "") : type === "appointment";
    const letter = Boolean(item.kind); // a snapped letter's branch: from the goal, never tied to the form chain
    if (hasForm && !chainEnd && usesForm && !letter) placeOwn();
    const node = { id: uid(`c-${item.id}`), type, title: item.title, sub: item.due_label, item };
    if (letter) {
      node.deps = [...new Set((item.depends_on || []).map((d) => byItem.get(d)).filter(Boolean))];
      if (!node.deps.length) node.deps = ["goal"];
      byItem.set(item.id, node.id); nodes.push(node);
      continue;
    } else if (hasDeps) {
      node.deps = [...new Set((item.depends_on || []).map((d) => byItem.get(d)).filter(Boolean))];
      if (chainEnd && !node.deps.some((d) => post.has(d))) node.deps.push(chainEnd); // after the form chain
      if (!node.deps.length) node.deps = ["goal"];
    } else if (type === "document" && last?.type === "document" && last.item) {
      node.deps = last.deps; group.push(node.id);     // consecutive documents: same column
    } else {
      node.deps = group; group = [node.id];
    }
    if (chainEnd) post.add(node.id);
    byItem.set(item.id, node.id);
    nodes.push(node); last = node;
  }
  if (hasForm && !chainEnd) placeOwn();
  // An appointment agreed on a "Call the Amt" call (web/call.js): the appointment node shows it; without one, a new
  // appointment node joins the path before the goal.
  if (r.appointment && r.appointment.date) {
    const a = r.appointment, when = `${a.date}${a.time ? ` ${a.time}` : ""}`;
    const appt = nodes.find((n) => n.type === "appointment");
    if (appt) { appt.sub = when; appt.booked = a; }
    else {
      const deps = sinks(nodes);
      nodes.push({ id: "booked", type: "appointment", title: "Appointment booked", sub: when, booked: a,
        item: { id: "booked", title: "Appointment booked", detail: [a.place, a.reference && `Ref. ${a.reference}`,
          (a.bring || []).length && `Bring: ${a.bring.join(", ")}`].filter(Boolean).join(" · "), sources: [] },
        deps: deps.length ? deps : ["goal"] });
    }
  }
  const endDeps = sinks(nodes);
  nodes.push({ id: "end", type: "goal", title: svc.end[0], sub: svc.end[1], deps: endDeps.length ? endDeps : ["goal"] });

  // Column = 1 + the deepest dependency (nodes come in dependency order).
  const depth = {};
  nodes.forEach((n) => { depth[n.id] = n.deps.length ? 1 + Math.max(...n.deps.map((d) => depth[d] ?? 0)) : 0; });
  // Documents that can be gathered together (same column, same prerequisites) fold into one stack node,
  // and so does a single step that names 2+ papers. The map fans a stack out into one node per paper.
  const merged = new Map();     // member node id -> stack node id
  const cols = [];
  nodes.forEach((n) => {
    if (n.deps.some((d) => merged.has(d))) n.deps = [...new Set(n.deps.map((d) => merged.get(d) || d))];
    const col = (cols[depth[n.id]] = cols[depth[n.id]] || []);
    const key = n.deps.join("|");
    // Only plain paper steps merge; a step that lists its own papers (e.g. "Register", "Apply") is an action and
    // keeps its own node (and its own fan-out), so parallel actions stay separate branches.
    const plain = (x) => x.item && x.type === "document" && (x.item.documents || []).length < 2;
    const twin = plain(n) && col.find((m) => plain(m) && m.deps.join("|") === key);
    if (twin) {
      if (!twin.merged) { twin.merged = true; twin.members = [{ title: twin.item.title, item: twin.item }]; } // one member per step
      twin.members.push({ title: n.item.title, item: n.item });
      twin.title = "Gather documents";
      twin.sub = `${twin.members.length} papers`;
      merged.set(n.id, twin.id);
      return;
    }
    if (n.item && (n.item.documents || []).length >= 2) {
      n.members = n.item.documents.map((d, j) => ({ title: d, item: n.item, note: n.item.document_notes?.[j] }));
      n.sub = `${n.members.length} papers`;
    }
    col.push(n);
  });
  layers.length = 0;
  cols.filter(Boolean).forEach((c) => layers.push(c));
  // Drop arrows already implied by another dependency (a -> b -> c makes a -> c redundant): fewer, clearer edges.
  const anc = {};
  layers.flat().forEach((n) => {
    n.deps = n.deps.filter((d) => !n.deps.some((e) => e !== d && anc[e]?.has(d)));
    anc[n.id] = new Set(n.deps.flatMap((d) => [d, ...(anc[d] || [])]));
  });

  // Order each column by the average height of its prerequisites (barycenter), so parallel paths run side by
  // side instead of criss-crossing. A stable sort keeps the list order on ties.
  const h = {};
  layers.forEach((layer, li) => {
    const bary = (n) => (n.deps.length ? n.deps.reduce((sum, d) => sum + (h[d] ?? 0), 0) / n.deps.length : 0);
    if (li) layer.sort((a, b) => bary(a) - bary(b));
    layer.forEach((n, j) => { h[n.id] = layer.length > 1 ? j / (layer.length - 1) - 0.5 : 0; });
  });

  const L = layers.length;
  const steps = [];
  // Narrow layouts (strip, phone): the gap below a row of parallel steps is 1.6x, so their labels have room.
  const cum = [0];
  for (let li = 1; li < L; li++) cum.push(cum[li - 1] + (layers[li - 1].length > 1 ? 1.6 : 1));
  // Narrow strip: a single step criss-crosses left/right; right before or after a parallel row it is centred
  // instead, so it never lands in the same column as a branch (its label would sit on the node below or above).
  let side = 0;
  const single = (li) => {
    if (li === 0 || li === L - 1) return 0.5;
    side = layers[li - 1].length > 1 || layers[li + 1].length > 1 ? 0 : side === 0.28 ? 0.72 : 0.28;
    return side || 0.5;
  };
  layers.forEach((layer, li) => { const sx = layer.length === 1 ? single(li) : 0; layer.forEach((n, j) => {
    const k = layer.length, off = j - (k - 1) / 2;
    const zig = k === 1 && li > 0 && li < L - 1 ? (li % 2 ? -0.12 : 0.12) : 0; // gentle zig-zag: near-straight edges clear the labels
    steps.push({ ...n, k, r: RADIUS[n.type], t: li / (L - 1), tn: cum[li] / cum[L - 1], wy: 0.5 + zig + off * Math.min(0.4, 0.8 / k),
      nx: k === 1 ? sx : 0.5 + off * Math.min(0.46, 0.9 / k) });
  }); });
  return steps;
}

// "Do it directly" (GET /api/actions): which map node shows which action. appointment -> the appointment node;
// register/form/account -> the form node. No such node -> the first checklist step (never lost, never doubled).
function actionsFor(steps, actions) {
  const out = {};
  const first = (steps || []).find((n) => n.item && n.type === "step") || (steps || []).find((n) => n.item);
  const appt = (steps || []).find((n) => n.type === "appointment");
  const form = (steps || []).find((n) => n.id === "form");
  for (const a of actions || []) {
    const node = (a.step === "appointment" ? appt : form) || first;
    if (node) (out[node.id] = out[node.id] || []).push(a);
  }
  return out;
}

// tel: link from a phone number as written on the page ("(030) 115" -> "tel:030115").
const telHref = (v) => `tel:${String(v).replace(/(?!^\+)[^\d]/g, "")}`;

if (typeof module !== "undefined") {
  module.exports = { buildSteps, actionsFor, telHref, hasAgreedToTerms, setAgreedToTerms, hasAgreed, setAgreed, resetAgreed }; // for tests/test_path_steps.py
}

if (typeof document !== "undefined" && $("stage")) {
  if (new URLSearchParams(window.location.search).has("reset_terms")) {
    setAgreedToTerms(false);
  }

  const RM = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const anim = (node, frames, opts) => (RM || !node?.animate ? null : node.animate(frames, opts));
  const P = { phase: "intro", goal: "", r: null, steps: [], cur: 1, active: 0, open: false, o: 0, raf: 0, preview: null };
  const isPhone = () => innerWidth < 760;
  const paneFrac = () => (isPhone() ? 1 : 0.64);
  // dates in the interface language ("13 груд."); the language is set before the map is drawn (bcFollowLang)
  const fmtDate = (iso) => new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString(document.documentElement.lang || "en-GB",
    { day: "numeric", month: "short" });
  // a line of words and values: each word its own text node, so the page translation (web/i18n.js) finds it
  const words = (...parts) => parts.filter((x) => x !== null && x !== undefined && x !== false).map((x) => {
    if (typeof x !== "object") return document.createTextNode(String(x));
    const s = document.createElement("span"); s.textContent = x.t; if (x.raw) s.dataset.noI18n = "1"; return s;
  });

  const save = () => {
    try {
      sessionStorage.setItem(SAVE_KEY, JSON.stringify({ goal: P.goal, r: P.r, cur: P.cur, formValues: state.formValues,
        total: P.steps.length }));
    } catch (_) { /* private mode: the case still lives on the server */ } // per tab: no personal data left on shared laptops
    // My cases (web/cases.js): this device's case list + goal/progress on the server (no form values there)
    window.bcCases?.track({ caseId: P.r?.case_id, ownerToken: P.r?.owner_token, goal: P.goal, answer: P.r?.answer,
      situation: P.r?.situation, cur: P.cur, total: P.steps.length });
  };
  const restart = (draft = "") => {
    try { sessionStorage.removeItem("bc-pane-chat"); } catch (_) {}
    try { sessionStorage.removeItem(SAVE_KEY); sessionStorage.setItem(DRAFT_KEY, draft); } catch (_) { /* ignore */ }
    if (state.caseId) clearCaseToken(state.caseId);
    state.caseId = null; state.token = null; state.formValues = null; // full reset is the reload below
    location.assign(location.pathname);
  };

  // ---------- Stage 1: goal prompt ----------
  const msg = $("message");
  // Preset prompt pills: the case types with "quick start" on (admin dashboard, GET /api/config quick_start);
  // the pills in index.html stay when the config has none or cannot be loaded.
  const pills = document.querySelector(".preset-pills");
  pills?.addEventListener("click", (e) => {
    const btn = e.target.closest(".preset-pill");
    if (btn && msg) {
      setAgreedToTerms(false);
      msg.value = btn.dataset.prompt;
      msg.focus();
      syncAsk();
    }
  });
  const renderPills = (c) => {
    const qs = (c && Array.isArray(c.quick_start)) ? c.quick_start : [];
    if (!pills || !qs.length) return;
    const lang = (window.bcLang && window.bcLang()) || "en";
    pills.replaceChildren(...qs.map((q) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "preset-pill"; b.dataset.caseType = q.id;
      b.dataset.prompt = (q.prompt && (q.prompt[lang] || q.prompt.en)) || "";
      b.textContent = (q.label && (q.label[lang] || q.label.en)) || q.id;
      return b;
    }));
  };
  window.bcConfigReady?.then(renderPills);
  const syncAsk = () => { $("ask-btn").disabled = !msg.value.trim(); };
  msg.addEventListener("input", syncAsk);
  msg.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (msg.value.trim()) $("ask-form").requestSubmit(); }
  });
  $("ask-form").addEventListener("submit", (e) => { e.preventDefault(); if (msg.value.trim()) ask(msg.value.trim()); });
  const clarification = $("clarify-form");
  const cityInput = $("clarify-city");
  clarification.addEventListener("submit", (e) => {
    e.preventDefault();
    if (cityInput.value.trim()) ask(P.goal, cityInput.value.trim());
  });
  // "I don't know yet": a nationwide plan instead of an assumed city
  $("clarify-unknown")?.addEventListener("click", () => ask(P.goal, CITY_UNKNOWN));
  $("clarify-edit").addEventListener("click", () => {
    clarification.classList.add("hidden");
    cityInput.value = "";
    $("ask-form").classList.remove("hidden");
    msg.focus();
  });
  $("start-over-btn").addEventListener("click", () => restart());
  $("edit-goal").addEventListener("click", () => restart(P.goal));

  const agreeStep = $("step-agree");
  if (agreeStep) {
    const cb = agreeStep.querySelector("input[type=\"checkbox\"]");
    const btn = agreeStep.querySelector("#agree-continue-btn") || agreeStep.querySelector("button");
    if (cb && btn) {
      cb.addEventListener("change", (e) => { btn.disabled = !e.target.checked; });
      btn.addEventListener("click", () => {
        setAgreedToTerms(true);
        agreeStep.classList.add("hidden");
        showGraph(true);
      });
    }
  }

  const showNote = (text, isError, retry = null) => {
    const n = $("ask-note");
    n.hidden = !text; n.textContent = text || ""; n.classList.toggle("bc-error", Boolean(isError));
    if (text && retry) {   // a failed question: one click sends it again (the goal and the answers are kept)
      const b = el("button", { type: "button", class: "bc-ghost bc-retry", id: "ask-retry" }, "Try again");
      b.addEventListener("click", () => { showNote(""); retry(); });
      n.bcAppend(" ", b);
    }
  };

  // ---------- Follow-up questions before answering (nationality, length of stay…) ----------
  async function fetchClarify(goal) {
    if (window.bcFlag && !window.bcFlag("clarify")) return []; // turned off in the admin dashboard
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 6000); // never hold up the answer for long
    try {
      const res = await fetch("/api/clarify", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: goal, language: window.bcLang ? window.bcLang() : null }), signal: ctrl.signal });
      return res.ok ? ((await res.json()).questions || []) : [];
    } catch (_) { return []; } finally { clearTimeout(timer); }
  }

  function showClarify(goal, qs) {
    $("clarify")?.remove();
    const card = document.createElement("div");
    card.id = "clarify"; card.className = "bc-clarify"; card.setAttribute("aria-live", "polite");
    const head = document.createElement("div"); head.className = "bc-clarify-head";
    const img = document.createElement("img"); img.src = "logo.svg"; img.alt = ""; img.width = 28; img.height = 28;
    const t = document.createElement("span"); t.textContent = "A few quick questions so your answer fits you";
    head.bcAppend(img, t); card.bcAppend(head);
    const answers = qs.map((q) => {
      const box = document.createElement("div"); box.className = "bc-clarify-q";
      const label = document.createElement("div"); label.className = "bc-clarify-label"; label.textContent = q.question;
      label.dataset.noI18n = "1";
      const chips = document.createElement("div"); chips.className = "bc-clarify-chips";
      const other = document.createElement("input"); other.type = "text"; other.maxLength = 120;
      other.className = "bc-clarify-other"; other.placeholder = "Or type your own answer";
      const a = { q: q.question, value: "" };
      for (const opt of q.options || []) {
        const b = document.createElement("button"); b.type = "button"; b.className = "bc-chip-btn"; b.textContent = opt;
        b.dataset.noI18n = "1"; b.setAttribute("aria-pressed", "false");
        b.addEventListener("click", () => {
          const on = b.getAttribute("aria-pressed") !== "true";
          chips.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", "false"));
          b.setAttribute("aria-pressed", String(on)); a.value = on ? opt : ""; if (on) other.value = "";
        });
        chips.bcAppend(b);
      }
      other.addEventListener("input", () => {
        a.value = other.value.trim();
        chips.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", "false"));
      });
      box.bcAppend(label, chips, other); card.bcAppend(box);
      return a;
    });
    const row = document.createElement("div"); row.className = "bc-chat-row";
    const skip = document.createElement("button"); skip.type = "button"; skip.className = "bc-link"; skip.textContent = "Skip";
    const go = document.createElement("button"); go.type = "button"; go.className = "bc-pill"; go.textContent = "Get my answer";
    row.bcAppend(skip, go); card.bcAppend(row);
    const done = (extra) => { card.remove(); ask(goal, { extra }); };
    skip.addEventListener("click", () => done(""));
    go.addEventListener("click", () => done(answers.filter((a) => a.value).map((a) => `- ${a.q} ${a.value}`).join("\n")));
    $("ask-form").after(card);
    card.querySelector("button")?.focus();
  }

  const CITY_UNKNOWN = "\u0000unknown-city";   // sentinel: the person has not chosen a city yet
  async function ask(goal, clarified = null, destinationCity = null) {
    if (typeof clarified === "string") {
      destinationCity = clarified;
      clarified = null;
    }
    if (P.phase !== "intro") return; // double click / Enter+click would create two cases
    try { sessionStorage.removeItem("bc-pane-chat"); } catch (_) {}
    document.getElementById("pane-chat-history")?.replaceChildren();
    document.getElementById("pane-chat-widget")?.classList.remove("expanded");
    if (!clarified && !destinationCity) {
      P.phase = "clarify"; $("ask-btn").disabled = true; $("clarify")?.remove();
      const qs = await fetchClarify(goal);
      P.phase = "intro"; syncAsk();
      if (qs.length) { showClarify(goal, qs); return; }
    }
    if (clarified?.extra) P.clarifiedExtra = clarified.extra;
    const extra = clarified?.extra || (destinationCity ? P.clarifiedExtra : null);
    const message = extra ? `${goal}\n\nAbout me:\n${extra}` : goal;
    P.phase = "loading"; $("ask-btn").disabled = true;
    P.goal = goal; showNote("");
    const intro = $("intro");
    await anim($("step-ask"), [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(-28px)" }],
      { duration: 420, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards" })?.finished;
    intro.classList.add("hidden");
    const think = $("step-loading");
    $("thinking-goal").textContent = `“${goal}”`; $("live-step").textContent = "";
    think.classList.remove("hidden");
    anim(think, [{ opacity: 0, transform: "translateY(16px)" }, { opacity: 1, transform: "none" }], { duration: 420, easing: "ease-out" });
    const bar = $("thinking-bar"); bar.style.transition = "none"; bar.style.width = "0";
    requestAnimationFrame(() => { bar.style.transition = "width 12s cubic-bezier(.1,.6,.3,1)"; bar.style.width = "88%"; });
    try {
      const [r] = await Promise.all([askStreaming({ message, clarify: true, language: window.bcLang ? window.bcLang() : null,
        ...(destinationCity === CITY_UNKNOWN ? { city_unknown: true } : { destination_city: destinationCity }) }), new Promise((ok) => setTimeout(ok, RM ? 0 : 900))]);
      if (r.clarification === "destination_city") {
        think.classList.add("hidden");
        backToIntro(goal);
        $("ask-form").classList.add("hidden");
        clarification.classList.remove("hidden");
        showNote(`“${goal}”`);
        cityInput.focus();
        return;
      }
      if (!r.checklist?.length) { // out of scope: the answer is all there is
        think.classList.add("hidden"); backToIntro(goal); showNote(r.answer); return;
      }
      await loadCase(r);
      bar.style.transition = "width .25s ease-out"; bar.style.width = "100%";
      await new Promise((ok) => setTimeout(ok, RM ? 0 : 280));
      think.classList.add("hidden");
      save();
      const agreeStep = $("step-agree");
      if (agreeStep && !hasAgreedToTerms()) {
        P.phase = "agree";
        agreeStep.classList.remove("hidden");
      } else {
        showGraph(true);
      }
    } catch (e) {
      think.classList.add("hidden"); backToIntro(goal);
      const again = clarified || destinationCity ? () => ask(goal, clarified, destinationCity) : () => ask(goal, { extra: P.clarifiedExtra || "" });
      showNote(e.message, true, e.status === 429 || e.status === 413 ? null : again);
    }
  }
  function backToIntro(goal) {
    P.phase = "intro";
    $("intro").classList.remove("hidden");
    $("step-ask").getAnimations?.().forEach((a) => a.cancel());
    msg.value = goal; syncAsk();
  }

  // Streams the agent's progress into the loading view, then returns the final result.
  async function askStreaming(body) {
    let res;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 90000); // like api(): the loading view must never hang
    try {
      res = await fetch("/api/ask/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: ctrl.signal });
    } catch (_) { res = null; }
    try { return await readStream(res, body); } catch (e) {
      if (ctrl.signal.aborted) throw new Error("The answer took too long. Please try again.");
      // the connection dropped while the answer was streaming: the browser says "network error"; say it plainly
      if (e instanceof TypeError) throw new Error("Could not reach BureauCat. Check your connection and try again.");
      throw e;
    } finally { clearTimeout(timer); }
  }
  async function readStream(res, body) {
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
        if (ev.type === "step") $("live-step").textContent = ev.text;
        else if (ev.type === "result") return ev.data;
        else if (ev.type === "error") throw new Error(`${ev.status}: ${ev.detail}`);
      }
    }
    throw new Error("The connection closed before the answer arrived. Please try again.");
  }

  // ---------- Snap a letter (web/letters.js) ----------
  // The case the letter joins: the open case (SMS token first, else the creating browser's owner token), or none.
  window.bcCaseRef = () => (P.r?.case_id && P.phase !== "intro" && P.phase !== "loading"
    ? { caseId: P.r.case_id, token: state.token || loadCaseToken(P.r.case_id) || P.r.owner_token } : null);
  // A letter was read: outside a case it starts a new one; inside, its branch grows on the map. Progress keeps the
  // nodes that were done (index-based: the first not-done node stays the current step).
  window.bcLetterAdded = async (res) => {
    P.newIds = new Set((res.new_item_ids || []).map((id) => `c-${id}`));
    if (res.new_case || !P.r || P.r.case_id !== res.case_id) {
      const r = { case_id: res.case_id, situation: res.situation, answer: res.answer, checklist: res.checklist,
        form_id: null, mode: res.mode, owner_token: res.owner_token };
      P.goal = res.situation?.topic || "Your letter";
      await loadCase(r, {});
      $("intro").classList.add("hidden"); $("step-loading").classList.add("hidden");
      save(); P.pendingShow = true;
      return;
    }
    const done = new Set(P.steps.slice(0, P.cur).map((n) => n.id));
    P.r.checklist = res.checklist;
    P.steps = buildSteps(P.r);
    const first = P.steps.findIndex((n, i) => i > 0 && !done.has(n.id));
    P.cur = first < 0 ? P.steps.length : Math.max(1, first);
    save(); P.pendingShow = true;
  };
  // "Call the Amt": the user confirmed an appointment agreed on the phone. It lands on the map (progress kept).
  window.bcAppointment = (appt) => {
    if (!P.r || !appt) return;
    const done = new Set(P.steps.slice(0, P.cur).map((n) => n.id));
    P.r.appointment = appt;
    P.steps = buildSteps(P.r);
    const first = P.steps.findIndex((n, i) => i > 0 && !done.has(n.id));
    P.cur = first < 0 ? P.steps.length : Math.max(1, first);
    save();
    if (P.phase === "graph") {
      const id = P.steps[P.active]?.id;
      showGraph(false);
      const i = P.steps.findIndex((n) => n.booked);
      if (i >= 0) { P.steps[i].el?.classList.add("is-new"); if (P.open) openStep(i); }
      else if (P.open && id) openStep(Math.max(0, P.steps.findIndex((n) => n.id === id)));
    }
  };
  window.bcLetterShow = () => {
    if (!P.pendingShow) return;
    P.pendingShow = false;
    if (P.open) closePane();
    if (!hasAgreedToTerms() && $("step-agree")) { P.phase = "agree"; $("step-agree").classList.remove("hidden"); return; }
    showGraph(true);
    requestAnimationFrame(() => P.steps.forEach((n) => { if (P.newIds?.has(n.id)) n.el?.classList.add("is-new"); }));
  };

  async function loadCase(r, saved = {}) {
    P.r = r; state.caseId = r.case_id; state.formId = r.form_id;
    window.bcFollowLang?.(r.situation?.language);   // "Auto": the whole interface speaks the person's language
    state.token = loadCaseToken(r.case_id);
    state.secureMasked = null;
    state.once = null; state.onceP = null;
    renderModes(r.mode);
    // Carry what the user already told us into the form so they don't type it twice.
    const sit = r.situation || {};
    state.formValues = saved.formValues || {};
    [["move_in_date", sit.move_in_date], ["new_city", sit.to_city], ["prev_city", sit.from_city]]
      .forEach(([k, v]) => { if (v && !state.formValues[k]) state.formValues[k] = v; });
    state.schema = r.form_id && r.form_id !== "not-supported" ? await api(`/api/forms/${r.form_id}`) : null;
    r._online = Boolean(state.schema && state.schema.apply_url);
    P.steps = buildSteps(r);
    const form = P.steps.find((n) => n.id === "form");
    if (form && state.schema) {
      form.sub = `${editableFields().length} fields · we pre-fill`;
      if (form.due_label) form.sub += ` · ${form.due_label}`;
    }
    P.cur = Math.min(saved.cur ?? 1, P.steps.length);
  }

  // ---------- Stage 2: path map ----------
  const graph = $("graph"), stage = $("stage"), pane = $("pane"), svg = $("edges");
  const NS = "http://www.w3.org/2000/svg";

  function showGraph(animateIn) {
    P.phase = "graph";
    const sit = P.r.situation || {}, svc = service(sit, P.r.checklist);
    const due = (P.r.checklist || []).map((i) => i.due).filter(Boolean).sort()[0];
    $("map-title").textContent = svc.title;
    $("map-meta").replaceChildren(...words({ t: String(P.steps.length), raw: 1 }, " ", { t: "steps" },
      ...(due ? [" · ", { t: "first deadline" }, " ", { t: fmtDate(due), raw: 1 }] : [])));
    $("goal-pill").replaceChildren(...words({ t: "Goal ·" }, " ", { t: svc.goal }));
    P.due = due || null;
    $("goalbar").classList.remove("hidden");
    const link = `case.html?id=${encodeURIComponent(state.caseId)}`;
    $("case-page-link").href = link;

    $("nodes").replaceChildren(...P.steps.map((n, i) => {
      // A stack (2+ papers) is a group: its shape button opens the step, its member buttons fan out on hover/focus/tap.
      const stack = (n.members || []).length >= 2;
      const b = el(stack ? "div" : "button", { class: `bc-node t-${n.type}${stack ? " is-stack" : ""}${n.k > 1 ? " in-row" : ""}${n.k > 2 ? " in-row3" : ""}`, "data-id": n.id, title: n.title });
      if (!stack) b.type = "button";
      const inner = el("span", { class: "bc-node-in" });
      const wrap = el(stack ? "button" : "span", { class: "bc-shape-wrap" });
      const shape = el("span", { class: "bc-shape" });
      shape.bcAppend(el("span", { class: "bc-glyph" }));
      wrap.bcAppend(shape);
      if (stack) wrap.bcAppend(el("span", { class: "bc-count", "aria-hidden": "true" }, `×${n.members.length}`));
      const label = el("span", { class: "bc-nlabel" });
      label.style.top = `${n.r + 12}px`;
      label.bcAppend(el("span", { class: "bc-title" }, n.title), el("span", { class: "bc-sub" }, n.sub || ""));
      inner.bcAppend(wrap, label);
      if (stack) inner.bcAppend(fanOut(n, i, b));
      b.bcAppend(inner);
      b.addEventListener("click", (e) => { // whole node: touch targeting may resolve a tap to an inner element
        // Touch has no hover: the first tap fans the stack out, the second opens it.
        if (stack && noHover && !b.classList.contains("fanned")) { e.stopPropagation(); fanned(b); return; }
        openStep(i);
      });
      n.el = b; n.btn = stack ? wrap : b;
      return b;
    }));
    svg.querySelectorAll("path[data-a]").forEach((p) => p.remove());
    P.steps.forEach((n) => n.deps.forEach((a) => {
      const p = document.createElementNS(NS, "path");
      p.dataset.a = a; p.dataset.b = n.id;
      svg.bcAppend(p);
    }));
    // Moving from abroad: a divider between the steps before entering Germany and those after arrival.
    svg.querySelector("#entry-divider")?.remove();
    if (P.steps.some((n) => phaseOf(n) === "before_entry") && P.steps.some((n) => phaseOf(n) === "after_entry")) {
      const g = document.createElementNS(NS, "g"); g.id = "entry-divider";
      const line = document.createElementNS(NS, "line");
      const label = document.createElementNS(NS, "text"); label.textContent = "You enter Germany";
      g.bcAppend(line, label); svg.bcAppend(g);
    }
    graph.classList.remove("hidden");
    paint(); layout(P.o);
    if (animateIn) enter();
    loadActions();
  }

  // ---------- "Do it directly": direct actions for the city (lazy, never blocks the map) ----------
  const directFor = (n) => (n && P.r?._actions ? actionsFor(P.steps, P.r._actions.list)[n.id] || [] : []);

  async function loadActions() {
    const sit = P.r?.situation || {};
    if (!sit.to_city || !sit.service || P.r._actions || P.r === P.actionsFor) return;
    P.actionsFor = P.r; // one request per case
    if (window.bcConfigReady) await window.bcConfigReady.catch(() => null);
    if (window.bcFlag && !window.bcFlag("direct_actions")) return; // turned off in the admin dashboard
    const r = P.r, ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 25000);
    try {
      const q = new URLSearchParams({ city: sit.to_city, service: sit.service });
      const res = await fetch(`/api/actions?${q}`, { signal: ctrl.signal });
      if (!res.ok) return;
      const data = await res.json();
      if (P.r !== r || !Array.isArray(data.actions)) return; // a new question was asked meanwhile
      r._actions = { list: data.actions, mode: data.mode };
      save();
      if (P.open) { const n = P.steps[P.active]; renderDirect($(n.id === "form" ? "form-direct" : "item-direct"), directFor(n)); if (n.type === "appointment") fillItem(n); }
    } catch (_) { /* slow or failed: the panes stay exactly as before */ } finally { clearTimeout(timer); }
  }

  function renderDirect(box, list) {
    if (!box) return;
    const safe = (list || []).filter((a) => {
      if (!["online_service", "account", "booking"].includes(a.kind)) return Boolean(a.value);
      try { return new URL(a.value).protocol === "https:"; } catch (_) { return false; }
    });
    box.hidden = !safe.length;
    if (!safe.length) { box.replaceChildren(); return; }
    const rows = safe.map((a) => {
      const row = el("li", { class: `bc-direct-item k-${a.kind}` });
      let main;
      if (["online_service", "account", "booking"].includes(a.kind)) {
        main = el("a", { class: "bc-ghost bc-ink bc-direct-btn", href: a.value, target: "_blank", rel: "noopener noreferrer" }, `${a.label} ↗`);
      } else if (a.kind === "phone") {
        main = el("span", { class: "bc-direct-text" });
        main.bcAppend(el("span", { class: "bc-direct-k" }, `${a.label}: `), el("a", { class: "bc-link", href: telHref(a.value) }, a.value));
      } else {
        main = el("span", { class: "bc-direct-text" });
        main.bcAppend(el("span", { class: "bc-direct-k" }, `${a.label}: `), el("span", {}, a.value));
      }
      main.dataset.noI18n = "1";
      let host = "";
      try { host = new URL(a.source.url).host.replace(/^www\./, ""); } catch (_) { /* keep empty */ }
      const src = el("a", { class: "bc-direct-src", href: a.source.url, target: "_blank", rel: "noopener" });
      src.bcAppend(`found on ${host} · `, el("span", {}, `as of ${a.source.as_of}`));
      row.bcAppend(main, src);
      return row;
    });
    const list_ = el("ul", { class: "bc-direct-list" });
    list_.bcAppend(...rows);
    box.replaceChildren(el("div", { class: "bc-mono bc-label" }, "DO IT DIRECTLY"), list_,
      el("p", { class: "bc-faint-text" }, "Links, numbers and addresses copied from the official pages. We never book or submit anything for you."));
  }

  const noHover = matchMedia("(hover: none)").matches;
  const fanned = (b) => { graph.querySelectorAll(".bc-node.fanned").forEach((x) => x !== b && x.classList.remove("fanned")); b?.classList.add("fanned"); };
  graph.addEventListener("click", (e) => { if (!e.target.closest(".is-stack")) fanned(null); });
  // The papers of a stack: collapsed they sit on top of each other (small offsets), fanned they spread into a
  // column of separate nodes beside the stack, each one opening the step at that paper.
  function fanOut(n, i, b) {
    const m = n.members.length, gap = 58;
    const fan = el("span", { class: "bc-fan" });
    const hit = el("span", { class: "bc-fan-hit" });       // keeps hover alive between the spread-out nodes
    hit.style.height = `${m * gap + 28}px`;
    fan.bcAppend(hit);
    n.members.forEach((mem, j) => {
      const mb = el("button", { type: "button", class: "bc-member", title: mem.title });
      mb.style.setProperty("--sx", `${j * 4}px`); mb.style.setProperty("--sy", `${-j * 4}px`);
      mb.style.setProperty("--fy", `${(j - (m - 1) / 2) * gap}px`);
      mb.style.setProperty("--d", `${j * 45}ms`);
      mb.bcAppend(el("span", { class: "bc-mshape" }, String(j + 1)), el("span", { class: "bc-mlabel" }, mem.title));
      mb.addEventListener("click", (e) => { e.stopPropagation(); P.focusMember = j; mb.blur(); fanned(null); openStep(i); });
      mb.addEventListener("focus", () => fanned(b));
      fan.bcAppend(mb);
    });
    return fan;
  }

  const status = (i) => (i < P.cur ? "done" : i === P.cur ? "cur" : "up");
  // before_entry / after_entry (moving from abroad, app/plan_rules.py); a stack takes its first paper's phase
  const phaseOf = (n) => (n.item || n.members?.[0]?.item)?.phase || null;
  const idx = (id) => P.steps.findIndex((n) => n.id === id);

  function paint() {
    P.steps.forEach((n, i) => {
      const b = n.el;
      const st = status(i);
      b.classList.remove("done", "cur", "up"); b.classList.add(st);
      b.querySelector(".bc-glyph").textContent = st === "done" ? "✓" : n.type === "goal" ? "GOAL" : String(i);
      n.btn.setAttribute("aria-label", `${n.title}${n.members?.length >= 2 ? ` (${n.members.length} papers)` : ""}. Step ${i}, ${st === "done" ? "done" : st === "cur" ? "current step" : "upcoming"}. Open.`);
    });
    svg.querySelectorAll("path[data-a]").forEach((p) => {
      const done = idx(p.dataset.a) < P.cur;
      p.setAttribute("class", done ? "done" : "");
      p.setAttribute("marker-end", `url(#bc-${done ? "ink" : "mut"})`);
    });
    const n = Math.min(P.cur, P.steps.length);
    $("progress-text").replaceChildren(...words({ t: String(n), raw: 1 }, " ", { t: "of" }, " ",
      { t: String(P.steps.length), raw: 1 }, " ", { t: "done" }, ...(P.due ? [" · ", { t: "due" }, " ", { t: fmtDate(P.due), raw: 1 }] : [])));
    $("continue-label").textContent = P.cur < P.steps.length ? (isPhone() ? "Continue" : `Continue · ${P.steps[P.cur].title}`) : (isPhone() ? "Review" : "Review your case");
  }

  function layout(o) {
    const W = stage.offsetWidth, pf = paneFrac(), phone = isPhone();
    // Phones: a vertical list that scrolls (150px per row) instead of squeezing every step on one screen.
    const H = phone ? Math.max(stage.clientHeight, 150 + (P.steps.length - 1) * 174 + 164) : stage.offsetHeight;
    graph.style.height = phone ? `${H}px` : "";
    const gw = W * (1 - o * pf), s = 1 - o * 0.24, mix = (a, b) => a + (b - a) * o;
    const [y0, y1] = phone ? [150 / H, 1 - 164 / H] : [0.15, 0.83];
    graph.style.width = `${gw}px`;
    pane.style.width = `${pf * 100}%`;
    pane.style.transform = `translateX(${(1 - o) * 102}%)`;
    pane.style.visibility = o > 0 ? "visible" : "hidden"; // no shadow peeking in while closed
    const pos = {};
    P.steps.forEach((n, idx) => {
      let nx = n.nx, ny = y0 + (y1 - y0) * n.tn;
      if (phone) {
        nx = 0.5; // center horizontally
        ny = y0 + (y1 - y0) * (idx / Math.max(1, P.steps.length - 1)); // space evenly
      }
      
      const wx = phone ? nx : 0.08 + 0.84 * n.t, wy = phone ? ny : n.wy; // phones only use the vertical layout
      const inset = Math.min(gw / 2, phone ? 104 : 82);
      pos[n.id] = { x: Math.min(gw - inset, Math.max(inset, mix(wx, nx) * gw)), y: mix(wy, ny) * H, r: n.r * s };
    });
    P.steps.forEach((n) => { const p = pos[n.id]; n.el.style.transform = `translate(${p.x}px,${p.y}px) scale(${s})`; });
    graph.querySelectorAll(".bc-sub").forEach((e) => { e.style.opacity = Math.max(0, 1 - o * 2); });
    graph.querySelectorAll("[data-fade]").forEach((e) => {
      e.style.opacity = Math.max(0, 1 - o * 2.5); e.style.pointerEvents = o > 0.1 ? "none" : "";
    });
    svg.querySelectorAll("path[data-a]").forEach((p) => {
      const A = pos[p.dataset.a], B = pos[p.dataset.b], ra = A.r + 6, rb = B.r + 8;
      const vertical = phone ? 1 : o; // edge direction follows the layout
      const m = (a, b) => [a[0] + (b[0] - a[0]) * vertical, a[1] + (b[1] - a[1]) * vertical];
      const wS = [A.x + ra, A.y], wE = [B.x - rb, B.y], nE = [B.x, B.y - rb];
      // Narrow: same column -> leave below the label; otherwise leave from the side facing the target, enter its top.
      const side = Math.abs(B.x - A.x) < A.r * 2 ? 0 : Math.sign(B.x - A.x);
      const nS = side ? [A.x + side * ra, A.y] : [A.x, A.y + ra + (phone ? 78 : 24) * s];
      const S = m(wS, nS), E = m(wE, nE);
      // Near-straight line with a slight upward bow (away from the labels under the shapes); straight when vertical.
      const dx = E[0] - S[0], dy = E[1] - S[1], len = Math.hypot(dx, dy) || 1;
      const up = dx >= 0 ? 1 : -1, k = 0.1 * Math.abs(dx);
      const C = [(S[0] + E[0]) / 2 + (up * dy / len) * k, (S[1] + E[1]) / 2 - (up * dx / len) * k];
      p.setAttribute("d", `M${S[0]},${S[1]} Q${C[0]},${C[1]} ${E[0]},${E[1]}`);
    });
    const div = svg.querySelector("#entry-divider");
    if (div) {
      const pb = P.steps.filter((n) => phaseOf(n) === "before_entry").map((n) => pos[n.id]);
      const pa = P.steps.filter((n) => phaseOf(n) === "after_entry").map((n) => pos[n.id]);
      const [line, label] = div.children;
      const set = (el, a) => Object.entries(a).forEach(([k, v]) => el.setAttribute(k, v));
      if (!phone && o < 0.5) {      // steps side by side: a vertical line between the two groups of columns
        const l = Math.max(...pb.map((p) => p.x)), r = Math.min(...pa.map((p) => p.x)), x = (l + r) / 2;
        set(line, { x1: x, x2: x, y1: H * 0.1, y2: H * 0.9 });
        set(label, { x: x + 8, y: H * 0.1 + 12, "text-anchor": "start" });
        div.style.opacity = l < r ? String(1 - o * 2) : "0";
      } else {                      // one column (phone, pane open): a horizontal line between the rows
        const t = Math.max(...pb.map((p) => p.y)), b = Math.min(...pa.map((p) => p.y));
        const y = b - Math.min(...pa.map((p) => p.r)) - 22;
        set(line, { x1: 12, x2: gw - 12, y1: y, y2: y });
        set(label, { x: 14, y: y - 6, "text-anchor": "start" });
        div.style.opacity = t < b ? "1" : "0";
      }
    }
    const place = (node, id, pad, op) => {
      const p = id && pos[id];
      if (!p) { node.style.opacity = 0; return; }
      const d = (p.r + pad) * 2;
      node.style.width = node.style.height = `${d}px`;
      node.style.transform = `translate(${p.x - d / 2}px,${p.y - d / 2}px)`;
      node.style.opacity = op;
    };
    place($("halo"), P.steps[P.cur]?.id, 0, 1);
    place($("ring"), P.steps[P.active]?.id, 8, o);
  }

  function enter() {
    const ease = "cubic-bezier(.3,1.35,.5,1)";
    graph.querySelectorAll(".bc-node-in").forEach((e, i) => anim(e, [{ opacity: 0, transform: "scale(.4)" }, { opacity: 1, transform: "scale(1)" }],
      { duration: 560, delay: 140 + i * 120, easing: ease, fill: "backwards" }));
    svg.querySelectorAll("path[data-a]").forEach((p) => {
      p.setAttribute("pathLength", "1"); p.style.strokeDasharray = "1";
      const a = anim(p, [{ strokeDashoffset: 1, opacity: 0 }, { strokeDashoffset: 0, opacity: 1 }],
        { duration: 520, delay: 260 + idx(p.dataset.a) * 120, easing: "ease-out", fill: "backwards" });
      const restore = () => { p.removeAttribute("pathLength"); p.style.strokeDasharray = ""; };
      if (a) a.onfinish = restore; else restore();
    });
    graph.querySelectorAll("[data-fade]").forEach((e, i) => anim(e, [{ opacity: 0, translate: "0 12px" }, { opacity: 1, translate: "0 0" }],
      { duration: 500, delay: i === 0 ? 0 : 1200, easing: "ease-out", fill: "backwards" }));
    anim($("halo"), [{ opacity: 0 }, { opacity: 1 }], { duration: 400, delay: 1300, fill: "backwards" });
  }

  function tween(target) {
    cancelAnimationFrame(P.raf);
    const from = P.o, t0 = performance.now(), D = RM ? 1 : 780;
    const e = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
    const step = (now) => {
      const k = Math.min(1, (now - t0) / D);
      P.o = from + (target - from) * e(k); layout(P.o);
      if (k < 1) P.raf = requestAnimationFrame(step);
    };
    P.raf = requestAnimationFrame(step);
  }

  addEventListener("resize", () => { if (P.phase === "graph") layout(P.o); });
  $("continue-btn").addEventListener("click", () => openStep(Math.min(P.cur, P.steps.length - 1)));
  $("pane-close").addEventListener("click", closePane);
  $("pane-back").addEventListener("click", closePane);
  addEventListener("keydown", (e) => { if (e.key === "Escape" && P.open) closePane(); });

  // ---------- Workspace pane ----------
  function openStep(i) {
    const switching = P.open && P.active !== i;
    P.active = i;
    renderPane();
    if (switching) anim($("pane-body"), [{ opacity: 0, transform: "translateX(18px)" }, { opacity: 1, transform: "none" }], { duration: 300, easing: "cubic-bezier(.2,.8,.2,1)" });
    if (!P.open) { P.opener = document.activeElement; P.open = true; pane.inert = false; graph.inert = isPhone(); stage.classList.add("is-open"); stage.scrollTop = 0; tween(1); $("pane-close").focus({ preventScroll: true }); }
    layout(P.o);
  }
  function closePane() {
    if (!P.open) return;
    P.open = false; pane.inert = true; graph.inert = false; stage.classList.remove("is-open"); tween(0);
    if (pane.contains(document.activeElement) || document.activeElement === document.body) P.opener?.focus?.({ preventScroll: true });
  }

  // 401: a phone is bound to the case but this tab has no token. 404: the case is gone on the server.
  function caseError(e) {
    const body = $("pane-body");
    const fix = (text, label, fn) => {
      showError(text, body);
      const b = el("button", { type: "button", class: "bc-link" }, label);
      b.addEventListener("click", fn);
      body.querySelector(".error-box").bcAppend(" ", b);
    };
    const code = e.status || Number((/^Error (\d+)/.exec(e.message) || [])[1]);
    if (code === 401 && idx("secure") >= 0) fix("Unlock this case with the SMS code first.", "Go to Secure fields", () => openStep(idx("secure")));
    else if (code === 404) fix("This case has expired.", "Start over", () => restart(P.goal));
    else showError(e.message, body);
  }

  function renderPane() {
    const i = P.active, n = P.steps[i], st = status(i), last = P.steps.length - 1;
    const kind = n.type === "step" ? "" : TYPE_LABEL[n.type] || "";   // "STEP 03" (not "STEP 03 · STEP")
    $("pane-tag").textContent = `STEP ${String(i).padStart(2, "0")}${kind ? ` · ${kind}` : ""}`;
    const chip = $("pane-status");
    chip.className = `bc-chip s-${st}`;
    chip.textContent = st === "done" ? "Done" : st === "cur" ? "Current step" : "Upcoming";
    $("pane-title").textContent = n.title;
    clearError($("pane-body"));
    const which = n.item ? "item" : n.id;
    document.querySelectorAll("[data-pane]").forEach((p) => { p.hidden = p.dataset.pane !== which; });
    ({ goal: fillGoal, item: () => fillItem(n), form: fillForm, secure: fillSecure, review: fillReview, end: fillEnd })[which]();
    $("pane-body").scrollTop = 0;

    const btn = $("pane-primary");
    if (st === "done") btn.textContent = i < last ? `Next: ${P.steps[i + 1].title} →` : "Back to map";
    else if (st === "cur") btn.textContent = i === last ? "Finish" : `Mark done · Next: ${P.steps[i + 1].title}`;
    else btn.textContent = `Go to current: ${P.steps[P.cur].title}`;
  }

  $("pane-primary").addEventListener("click", async () => {
    const i = P.active, st = status(i), last = P.steps.length - 1, btn = $("pane-primary");
    if (st === "up") return openStep(P.cur);
    if (st === "done") return i < last ? openStep(i + 1) : closePane();
    if (P.steps[i].id === "secure" && state.requestId && !state.token) { // the number is already bound to the case
      setSecureStatus("Enter the SMS code first: your number is now linked to this case.", "info");
      return;
    }
    if (P.steps[i].id === "form") { // keep what was typed: save before moving on
      btn.disabled = true;
      try { await saveForm(); } catch (e) { caseError(e); return; } finally { btn.disabled = false; }
    }
    P.cur = i + 1; save(); paint();
    if (i === last) { closePane(); layout(P.o); } else openStep(i + 1);
  });

  function fillGoal() {
    const sit = P.r.situation || {}, svc = service(sit, P.r.checklist);
    $("goal-quote").textContent = `“${P.goal}”`;
    $("answer").textContent = P.r.answer || "";
    const due = (P.r.checklist || []).find((c) => c.due);
    const rows = [["Procedure", svc.procedure], ["Where", sit.to_city && (sit.city_assumed ? `${sit.to_city} (assumed — say if not)` : sit.to_city)], ["Moving", sit.from_city && `${sit.from_city} → ${sit.to_city || "?"}`],
      ["Moving in", sit.move_in_date && fmtDate(sit.move_in_date)], ["First deadline", due && `${due.title}: ${due.due_label}`]];
    $("understood").replaceChildren(...rows.filter(([, v]) => v).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
    $("voice-read-btn").dataset.text = [P.r.answer, ...P.steps.slice(1).map((s, k) => `${k + 1}. ${s.title}`)].join("\n");
    $("voice-read-btn").dataset.lang = sit.language || navigator.language || 'en-US';

    const searchTrans = P.r.search_transparency;
    const trans = P.r.transparency;
    if (searchTrans && searchTrans.length > 0) {
      $("transparency-box").classList.remove("hidden");
      const queries = searchTrans.map(st => st.query).filter(Boolean);
      $("transparency-queries").replaceChildren(...queries.map(q => el("li", {}, q)));
      const seenUrls = new Set();
      const sources = [];
      for (const st of searchTrans) {
        for (const p of (st.pages || [])) {
          if (!seenUrls.has(p.url)) {
            seenUrls.add(p.url);
            sources.push(p);
          }
        }
      }
      $("transparency-sources").replaceChildren(...sources.map(s => {
        const a = el("a", { class: "source-chip", href: s.url, target: "_blank", rel: "noopener" });
        a.bcAppend(el("span", { class: "source-title" }, s.title), el("span", { class: "source-date" }, `as of ${s.as_of}`));
        if (s.official === false) a.bcAppend(el("span", { class: "source-date" }, "· not an official site"));
        return a;
      }));
    } else if (trans) {
      $("transparency-box").classList.remove("hidden");
      $("transparency-queries").replaceChildren(...(trans.queries || []).map(q => el("li", {}, q)));
      $("transparency-sources").replaceChildren(...(trans.sources || []).map(s => {
        const a = el("a", { class: "source-chip", href: s.url, target: "_blank", rel: "noopener" });
        a.bcAppend(el("span", { class: "source-title" }, s.title), el("span", { class: "source-date" }, `as of ${s.as_of}`));
        if (s.official === false) a.bcAppend(el("span", { class: "source-date" }, "· not an official site"));
        return a;
      }));
    } else {
      const box = $("transparency-box");
      if (box) box.classList.add("hidden");
    }
  }

  function fillItem(n) {
    const item = n.item;
    $("item-due").textContent = item.due_label ? `Due · ${item.due_label}` : "";
    $("item-due").hidden = !item.due_label;
    $("item-detail").textContent = n.merged ? "" : item.detail;
    $("item-detail").classList.toggle("bc-pre", Boolean(item.kind)); // letter texts keep their paragraphs
    // Papers of a stack, numbered like the fanned-out nodes; the one that was clicked is highlighted.
    const docs = n.members?.length >= 2 ? n.members : [];
    // Each paper opens (one at a time, native <details name>) to say what it is and where to get it.
    const entries = docs.map((m, j) => {
      const d = el("details", { class: "bc-doc", name: "papers" });
      d.open = P.focusMember === j;
      const sum = el("summary");
      sum.bcAppend(el("span", { class: "bc-mshape" }, String(j + 1)), el("strong", {}, m.title), el("span", { class: "bc-doc-chev", "aria-hidden": "true" }, "›"));
      const note = (n.merged ? m.item.detail : m.note) || `Needed for: ${item.title}.`;
      d.bcAppend(sum, el("p", { class: "bc-text bc-doc-note" }, note));
      return d;
    });
    $("item-docs").replaceChildren(...(docs.length ? [el("div", { class: "bc-mono bc-label" }, "PAPERS TO GATHER · TAP ONE FOR DETAILS"), ...entries] : []));
    const hl = entries[P.focusMember];
    P.focusMember = null;
    if (hl) requestAnimationFrame(() => hl.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    const actions = [];
    if (n.type === "appointment") {
      // A verified booking page from "Do it directly" replaces the generic link (it is shown in the block below).
      if (!directFor(n).some((a) => a.kind === "booking")) {
        let url = APPOINTMENT_URL;
        try { url = new URL(item.sources?.[0]?.url || APPOINTMENT_URL).href; } catch (_) { /* AI-provided url: fall back */ }
        actions.push(el("a", { class: "bc-ghost bc-ink", href: url, target: "_blank", rel: "noopener" }, `Book on ${new URL(url).host} ↗`),
          el("span", { class: "bc-faint-text" }, "We never book for you."));
      }
    }
    if (n.booked) {
      const a = n.booked;
      actions.unshift(el("span", { class: "bc-call-booked" }, `Booked by phone: ${a.date}${a.time ? ` ${a.time}` : ""}`
        + `${a.place ? ` · ${a.place}` : ""}${a.reference ? ` · Ref. ${a.reference}` : ""}`));
    } else if (n.type === "appointment" && window.bcCall) {   // "Call the Amt for me" (flag call_amt + allowlist)
      const fv = state.formValues || {};
      const btn = window.bcCall.button({ stepTitle: n.title, goal: P.goal, city: (P.r.situation || {}).to_city,
        name: [fv.first_names, fv.family_name].filter(Boolean).join(" ") });
      if (btn) actions.push(btn);
    }
    $("item-actions").replaceChildren(...actions);
    renderDirect($("item-direct"), directFor(n));
    const srcs = [...new Map((n.merged ? docs.flatMap((m) => m.item.sources || []) : item.sources || []).map((x) => [x.url, x])).values()];
    $("item-sources").replaceChildren(...srcs.map((s) => {
      const a = el("a", { class: "source-chip", href: s.url, target: "_blank", rel: "noopener" });
      a.bcAppend(el("span", { class: "source-title" }, s.title), el("span", { class: "source-date" }, `as of ${s.as_of}`));
      if (s.official === false) a.bcAppend(el("span", { class: "source-date" }, "· not an official site"));
      return a;
    }));
  }

  // ----- form -----
  const editableFields = () => (state.schema?.fields || []).filter((f) => !f.sensitive && !f.signature);
  function fillForm() {
    const form = $("anmeldung-form");
    if (!form.dataset.case || form.dataset.case !== state.caseId) {
      form.dataset.case = state.caseId;
      const groups = {};
      editableFields().forEach((f) => { (groups[f.section] = groups[f.section] || []).push(f); });
      form.replaceChildren(...Object.entries(groups).map(([sec, fields]) => {
        const g = el("fieldset", { class: "bc-group" });
        const name = sec.replace(/_/g, " ");
        g.bcAppend(el("legend", {}, name.charAt(0).toUpperCase() + name.slice(1)));
        const grid = el("div", { class: "bc-grid" });
        fields.forEach((f) => {
          const label = el("label", { class: "bc-field", "data-key": f.key, "data-required": f.required ? "1" : "" });
          const cap = el("span", {}, `${f.label} · ${f.label_de}`);
          let input;
          if (f.type === "select") {
            input = el("select", { name: f.key });
            input.bcAppend(el("option", { value: "" }, "Select…"), ...(f.options || []).map((o) => el("option", { value: o }, o)));
          } else input = el("input", { name: f.key, type: f.type === "date" ? "date" : "text", autocomplete: "off" });
          input.value = state.formValues[f.key] || "";
          label.bcAppend(cap, input);
          grid.bcAppend(label);
        });
        g.bcAppend(grid);
        return g;
      }));
    }
    syncForm();
    renderFormOfficial();
    renderDirect($("form-direct"), directFor(P.steps[P.active]));
    prefillFromProfile().then(() => { renderOnce(); onceVisibility(); }).catch(() => {});
  }
  // ----- tell it once: answers from the person's other cases (POST /api/profile via web/cases.js) -----
  // Fetched once per case, when the form or review step first needs it (the case is stored by then). Fills only
  // empty fields; the user's own values always win. No other case on this device/account = no request at all.
  function prefillFromProfile() {
    if (state.onceP) return state.onceP;
    const caseId = state.caseId;
    state.onceP = (window.bcCases?.profileFor ? window.bcCases.profileFor(caseId) : Promise.resolve(null)).then((p) => {
      if (!p || !p.enabled || state.caseId !== caseId) return;
      const keys = new Set(editableFields().map((f) => f.key));
      const added = Object.entries(p.values || {}).filter(([k, v]) => v && keys.has(k) && !String(state.formValues[k] || "").trim());
      added.forEach(([k, v]) => { state.formValues[k] = v; });
      if (!added.length) return;
      state.once = { added: added.length, from: p.from_cases || [], onlyMissing: true,
        hide: new Set(editableFields().filter((f) => String(state.formValues[f.key] || "").trim()).map((f) => f.key)) };
      $("anmeldung-form").querySelectorAll("[name]").forEach((i) => { if (keys.has(i.name)) i.value = state.formValues[i.name] || ""; });
      syncForm(); save();
    });
    return state.onceP;
  }
  function renderOnce() {
    const box = $("form-once"), o = state.once;
    if (!box) return;
    if (!o) { box.hidden = true; box.replaceChildren(); return; }
    const need = editableFields().filter((f) => f.required && !String(state.formValues[f.key] || "").trim()).length;
    const from = o.from.map((c) => c.goal).filter(Boolean).slice(0, 2).join(" · ");
    const l1 = el("p", { class: "bc-once-line" });
    l1.bcAppend(el("span", { class: "bc-once-ok", "aria-hidden": "true" }, "✓"), " ", el("b", { "data-no-i18n": "1" }, String(o.added)), " ",
      el("span", {}, "answers filled in from your other cases"));
    if (from) l1.bcAppend(" ", el("span", { class: "bc-faint", "data-no-i18n": "1" }, `(${from})`));
    const l2 = el("p", { class: "bc-once-need" });
    if (need) {
      l2.bcAppend(el("b", { "data-no-i18n": "1" }, String(need)), " ",
        el("span", {}, need === 1 ? "more question for your form" : "more questions for your form"), " ",
        el("strong", { "data-no-i18n": "1" }, state.schema?.title_de || ""));
    } else l2.bcAppend(el("span", {}, "Nothing else is needed for this form. Check it on the Review step."));
    const toggle = el("button", { type: "button", class: "bc-link", id: "form-once-toggle" }, o.onlyMissing ? "Show all questions" : "Show only the missing questions");
    toggle.addEventListener("click", () => { o.onlyMissing = !o.onlyMissing; renderOnce(); onceVisibility(); });
    box.replaceChildren(l1, l2, toggle);
    box.hidden = false;
  }
  function onceVisibility() {
    const o = state.once, form = $("anmeldung-form");
    form.querySelectorAll(".bc-field").forEach((l) => { l.hidden = Boolean(o && o.onlyMissing && o.hide.has(l.dataset.key)); });
    form.querySelectorAll("fieldset").forEach((g) => { g.hidden = ![...g.querySelectorAll(".bc-field")].some((l) => !l.hidden); });
  }
  // Which real form we fill: official title, source site and printed version (from the form library).
  function renderFormOfficial() {
    const box = $("form-official");
    if (!box) return;
    const sc = state.schema;
    const m = /^(Official form from .+?)\.\s/.exec(sc?.note || "");
    $("form-preview-link").hidden = Boolean(sc?.apply_url);
    if (sc?.apply_url) { // no PDF: the official online application, plus what we would put into it
      const a = el("a", { href: sc.apply_url, target: "_blank", rel: "noopener", class: "bc-link" }, `${sc.title_de} ↗`);
      box.replaceChildren(el("span", {}, "Official application:"), a, el("span", { class: "bc-official-line" }, `(online, on ${sc.source_domain})`));
      const text = editableFields().filter((f) => state.formValues[f.key]).map((f) => `${f.label_de}: ${state.formValues[f.key]}`).join("\n");
      if (text) box.append(copyBlock(text));
      box.hidden = false;
      return;
    }
    if (!sc || !m) { box.replaceChildren(); box.hidden = true; return; }
    const link = el("a", { href: sc.source_url, target: "_blank", rel: "noopener", class: "bc-link" }, "original ↗");
    box.replaceChildren(el("strong", {}, sc.title_de), el("span", { class: "bc-official-line" }, m[1]), link);
    box.hidden = false;
  }
  function syncForm() {
    const fields = editableFields();
    const filled = fields.filter((f) => state.formValues[f.key]).length;
    $("form-progress").textContent = `${filled} of ${fields.length}`;
    $("form-progress-fill").style.width = `${fields.length ? (100 * filled) / fields.length : 0}%`;
    if (state.once) renderOnce();
    $("anmeldung-form").querySelectorAll(".bc-field").forEach((l) => {
      const missing = l.dataset.required && !state.formValues[l.dataset.key];
      l.classList.toggle("missing", Boolean(missing));
      l.firstChild.textContent = l.firstChild.textContent.replace(/ · needed$/, "") + (missing ? " · needed" : "");
    });
  }
  $("anmeldung-form").addEventListener("input", (e) => {
    if (!e.target.name) return;
    state.formValues[e.target.name] = e.target.value;
    syncForm(); save();
    if (state.schema?.apply_url) renderFormOfficial();
  });
  async function saveForm() {
    try { await prefillFromProfile(); } catch (_) { /* prefill is optional */ }
    const fields = Object.fromEntries(Object.entries(state.formValues || {}).filter(([k, v]) => v && editableFields().some((f) => f.key === k)));
    P.preview = await api(`/api/cases/${state.caseId}/form`, { method: "POST", body: JSON.stringify({ fields }) });
    return P.preview;
  }
  $("form-preview-link").addEventListener("click", async (e) => {
    e.preventDefault();
    const win = window.open("", "_blank");
    if (!win) { showError("Allow pop-ups to preview the PDF, or download it on the Review step.", $("pane-body")); return; }
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 30000);
    try {
      const p = await saveForm();
      if (!state.token) { win.location = p.pdf_url; return; }
      const res = await fetch(p.pdf_url, { headers: { Authorization: `Bearer ${state.token}` }, signal: ctrl.signal });
      if (!res.ok) throw new Error(`PDF failed: ${res.status}`);
      win.location = URL.createObjectURL(await res.blob());
    } catch (err) { win.close(); caseError(err); } finally { clearTimeout(timer); }
  });
  $("fill-demo-case").addEventListener("click", async () => {
    clearError($("pane-body"));
    const file = { kg1: "demo_case_kg1.json", wohngeld: "demo_case_wohngeld.json", "not-supported": "demo_case_bank.json" }[state.formId]
      || (/^wohngeld-/.test(state.formId || "") ? "demo_case_wohngeld.json" : "demo_case.json");
    try {
      const demo = await api(`/${file}`);
      state.formValues = { ...state.formValues, ...demo.fields };
      $("anmeldung-form").querySelectorAll("[name]").forEach((i) => { i.value = state.formValues[i.name] || ""; });
      syncForm(); save();
    } catch (e) { showError(`Could not load demo case: ${e.message}`, $("pane-body")); }
  });

  // ----- secure fields (SMS) -----
  let resendTimer = 0;
  function fillSecure() {
    const unlocked = Boolean(state.token);
    if (unlocked) {
      window.location.href = `/case.html?id=${state.caseId}`;
      return;
    }
    $("verify-start").classList.toggle("hidden", !$("verify-check").classList.contains("hidden"));
  }
  function codeBoxes(len) {
    const boxes = Array.from({ length: len }, (_, k) => el("input", { class: "bc-code", inputmode: "numeric",
      autocomplete: k ? "off" : "one-time-code", "aria-label": `Digit ${k + 1} of ${len}` }));
    const sync = () => {
      $("code").value = boxes.map((b) => b.value).join("");
      boxes.forEach((b) => b.classList.toggle("filled", Boolean(b.value)));
      if ($("code").value.length === len) $("verify-check").requestSubmit();
    };
    boxes.forEach((b, k) => {
      b.addEventListener("input", () => {
        const digits = b.value.replace(/\D/g, "");
        if (digits.length > 1) { // pasted or autofilled code
          digits.slice(0, len - k).split("").forEach((d, j) => { boxes[k + j].value = d; });
          boxes[Math.min(len, k + digits.length) - 1].focus();
        } else { b.value = digits; if (digits && k < len - 1) boxes[k + 1].focus(); }
        sync();
      });
      b.addEventListener("keydown", (e) => { if (e.key === "Backspace" && !b.value && k) boxes[k - 1].focus(); });
    });
    $("code-boxes").replaceChildren(...boxes);
    boxes[0].focus();
  }
  function startResend() {
    clearInterval(resendTimer);
    let left = 30;
    const tick = () => {
      if (left <= 0) {
        clearInterval(resendTimer);
        const b = el("button", { type: "button", class: "bc-link" }, "Resend code");
        b.addEventListener("click", () => $("verify-start").requestSubmit());
        $("resend").replaceChildren(b);
        return;
      }
      $("resend").textContent = `Resend in 0:${String(left--).padStart(2, "0")}`;
    };
    tick(); resendTimer = setInterval(tick, 1000);
  }
  function setSecureStatus(text, type = "info") {
    const container = $("secure-status-container");
    const status = $("secure-status");
    if (!text) {
      container.classList.add("hidden");
      status.textContent = "";
      return;
    }
    container.className = type;
    container.classList.remove("hidden");
    status.textContent = text;
  }

  const btnVerifyBack = $("btn-verify-back");
  if (btnVerifyBack) {
    btnVerifyBack.addEventListener("click", () => {
      clearInterval(resendTimer);
      $("verify-check").classList.add("hidden");
      $("verify-start").classList.remove("hidden");
      setSecureStatus("", "info");
    });
  }

  $("verify-start").addEventListener("submit", guarded(async (ev) => {
    ev.preventDefault();
    const btn = $("btn-verify-start");
    btn.textContent = "Sending…";
    btn.disabled = true;
    try {
      const phone = $("phone").value.trim();
      const username = $("username").value.trim();
      const password = $("password").value;
      const r = await api("/api/verify/start", { method: "POST", body: JSON.stringify({ case_id: state.caseId, phone, username, password }) });
      state.requestId = r.request_id;
      const live = r.mode === "live";
      $("code-sent-to").textContent = `Code sent to ${phone.slice(0, 3)} ••• ••• ${phone.slice(-4)}`;
      if (!live) setSecureStatus("Stub mode: use code 123456.", "info");
      else setSecureStatus("", "info");
      $("verify-start").classList.add("hidden");
      $("verify-check").classList.remove("hidden");
      codeBoxes(live ? 4 : 6); // Vonage Verify sends 4 digits; the stub accepts 123456
      startResend();
    } catch (err) {
      setSecureStatus(err.message, "error");
      throw err;
    } finally {
      btn.textContent = "Create / Log in";
      btn.disabled = false;
    }
  }));
  $("verify-check").addEventListener("submit", guarded(async () => {
    const btn = $("btn-verify-check");
    btn.textContent = "Verifying…";
    btn.disabled = true;
    try {
      const r = await api("/api/verify/check", { method: "POST", body: JSON.stringify({ request_id: state.requestId, code: $("code").value }) });
      const lockBox = $("lock-box");
      if (!r.verified) {
        setSecureStatus("Wrong code. Try again.", "error");
        lockBox.classList.remove("denied"); // Reset animation
        void lockBox.offsetWidth; // Trigger reflow
        lockBox.classList.add("denied");
        $("code-boxes").querySelectorAll("input").forEach((b) => { b.value = ""; b.classList.remove("filled"); });
        $("code-boxes").querySelector("input")?.focus();
        return;
      }
      clearInterval(resendTimer);
      state.token = r.token;
      saveCaseToken(state.caseId, r.token);
      window.bcCases?.verified(state.caseId, r); // My cases: SMS token (+ account session if one was created)
      window.location.href = `/case.html?id=${state.caseId}`;
      return;
    } finally {
      btn.textContent = "Unlock";
      btn.disabled = false;
    }
  }));

  const backStart = $("back-to-graphs-start");
  if (backStart) backStart.addEventListener("click", closePane);
  const backCheck = $("back-to-graphs-check");
  if (backCheck) backCheck.addEventListener("click", closePane);

  // Secure fields: labelled inputs that say which official form field they fill and why they are secure.
  // Saved values come back masked ("•••• •••• 901") with an Edit option; they are merged into the official PDF
  // on the server when you download it (never through the AI).
  const secureFields = () => (state.schema?.fields || []).filter((f) => {
    if (!f.sensitive) return false;
    const child = /^child_(\d)_/.exec(f.key);
    if (child) return Boolean(state.formValues?.[`child_${child[1]}_first_name`] || state.formValues?.[`child_${child[1]}_birth_date`]) || child[1] === "1";
    if (f.key.startsWith("p2_")) return Boolean(state.formValues?.p2_family_name || state.formValues?.p2_first_names);
    return true;
  });
  async function loadSecureMasked() {
    if (state.secureMasked || !state.token) return;
    try { state.secureMasked = (await api(`/api/cases/${state.caseId}`)).secure_masked || {}; } catch (_) { state.secureMasked = {}; }
  }
  function secureRow(f) {
    const masked = state.secureMasked?.[f.key];
    const row = el("div", { class: `bc-secure-row${masked ? " is-saved" : ""}`, "data-key": f.key });
    const head = el("div", { class: "bc-secure-head" });
    head.bcAppend(el("label", { class: "bc-secure-label", for: `sec-${f.key}` }, f.label),
      el("span", { class: "bc-secure-de" }, f.label_de));
    row.bcAppend(head);
    if (f.target) row.bcAppend(el("div", { class: "bc-secure-target" }, `Goes into: ${f.target}`));
    if (masked) {
      const saved = el("div", { class: "bc-secure-saved" });
      const edit = el("button", { type: "button", class: "bc-link" }, "Edit");
      edit.addEventListener("click", async () => {
        delete state.secureMasked[f.key];
        await showSecureForm();
        document.getElementById(`sec-${f.key}`)?.focus();
      });
      saved.bcAppend(el("span", { class: "bc-secure-mask bc-mono" }, masked), el("span", { class: "bc-secure-ok" }, "✓ saved"), edit);
      row.bcAppend(saved);
    } else {
      const input = el("input", { id: `sec-${f.key}`, name: f.key, class: "bc-secure-input", autocomplete: "off", spellcheck: "false",
        inputmode: /tax_id/.test(f.key) ? "numeric" : "text",
        placeholder: /tax_id/.test(f.key) ? "11 digits" : "" });
      row.bcAppend(input);
      if (f.hint) row.bcAppend(el("div", { class: "bc-faint-text" }, f.hint));
    }
    return row;
  }
  async function showSecureForm() {
    const form = $("secure-form");
    await loadSecureMasked();
    const fields = secureFields();
    const intro = el("div", { class: "bc-secure-intro" });
    intro.bcAppend(el("strong", {}, `For your official form: ${state.schema?.title_de || "the form"}`),
      el("p", { class: "bc-text" }, "These numbers never go to the AI. They are stored only for your case, unlocked by your SMS code, and written into the official PDF on our server when you download it."));
    const list = el("div", { class: "bc-secure-list" });
    list.bcAppend(...fields.map(secureRow));
    const actions = el("div", { class: "bc-row" });
    const pending = fields.some((f) => !state.secureMasked?.[f.key]);
    if (pending) actions.bcAppend(el("button", { type: "submit", class: "bc-pill" }, "Save securely"));
    const next = el("button", { type: "button", class: pending ? "bc-ghost" : "bc-pill" }, "Next: review & download PDF →");
    next.addEventListener("click", () => openStep(idx("review")));
    actions.bcAppend(next);
    form.replaceChildren(intro, list, actions);
    form.classList.remove("hidden");
  }
  $("secure-form").addEventListener("submit", guarded(async (ev) => {
    const btn = ev.target.querySelector("button[type=submit]");
    if (btn) btn.disabled = true;
    try {
      const fields = Object.fromEntries([...new FormData(ev.target)].map(([k, v]) => [k, String(v).trim()]).filter(([, v]) => v));
      if (!Object.keys(fields).length) { setSecureStatus("Type at least one value, then save.", "error"); return; }
      const r = await api(`/api/cases/${state.caseId}/secure-fields`, { method: "POST", body: JSON.stringify({ fields }) });
      state.secureMasked = r.masked || {};
      await showSecureForm();
      setSecureStatus(r.message || "Added to your official form. Download the filled PDF in the next step.", "success");
    } catch (err) {
      setSecureStatus(String(err.message || err).replace(/^Error \d+:\s*/, ""), "error");
    } finally { if (btn) btn.disabled = false; }
  }));

  // ----- review -----
  async function fillReview() {
    const rows = $("review-rows");
    rows.replaceChildren(el("div", { class: "bc-faint-text" }, "Preparing your form…"));
    try {
      const p = await saveForm();
      const count = (s) => p.fields.filter((f) => f.status === s).length;
      const row = (k, v, cls = "") => { const d = el("div", { class: `bc-status-row ${cls}` }); d.bcAppend(el("span", {}, k), v); return d; };
      const missing = p.fields.filter((f) => p.missing.includes(f.key)); // required only; optional blanks are fine
      rows.replaceChildren(
        row("Filled", el("span", { class: "bc-mono bc-ok" }, String(count("filled")))),
        ...(state.schema?.apply_url ? [row("Where", el("span", { class: "bc-faint" }, `online, on ${state.schema.source_domain}`))] : [
          row("Secure fields", el("span", { class: "bc-mono bc-faint" }, String(count("secure_link")))),
          row("Signature", el("span", { class: "bc-faint" }, "By hand"))]),
        ...missing.map((f) => {
          const fix = el("button", { type: "button", class: "bc-link bc-warn" }, "Fix");
          fix.addEventListener("click", () => openStep(idx("form")));
          return row(`${f.label} missing`, fix, "bc-warn");
        }),
      );
      const online = Boolean(state.schema?.apply_url);
      document.querySelector("[data-pane=review] .bc-sheet").hidden = online;
      $("pdf-link").hidden = online;
      $("pdf-link").href = p.pdf_url;
      renderOfficialDocs("official-docs", "official-pdf-btn", p.documents); // real government PDFs, if any
      renderNextSteps("review-next-steps", p.next_steps);
      const rp = $("review-packet");   // "Download everything": all forms of all your cases + what to bring
      if (rp && window.bcCases?.packetBox) rp.replaceChildren(window.bcCases.packetBox("review-packet-box"));
      const apptBtn = $("review-appt-link");
      if (apptBtn) {
        apptBtn.href = p.appointment_url || "#";
        apptBtn.classList.toggle("hidden", !p.appointment_url);
      }
      if (!online) loadPdfFrame(p.pdf_url).catch((e) => console.warn("PDF frame:", e)); // never block the review
    } catch (e) { rows.replaceChildren(); caseError(e); }
  }
  protectPdfLink("pdf-link");
  protectDownloadBtn("official-pdf-btn");

  function fillEnd() { $("end-outcome").textContent = service(P.r.situation || {}, P.r.checklist).outcome; }

  // ---------- boot: restore a saved case, or prefill a draft ----------
  (async () => {
    const urlParams = new URLSearchParams(window.location.search);
    const scenario = urlParams.get("scenario");
    const DEMO_SCENARIOS = {
      bank: "I moved from Uzbekistan to Berlin. How do I open a bank account?",
      anmeldung: "I moved from Bonn to Berlin. How do I register?",
      kindergeld: "I have a new baby, how do I get kindergeld?",
      wohngeld: "I need help with rent."
    };

    if (scenario && DEMO_SCENARIOS[scenario]) {
      try { sessionStorage.removeItem(SAVE_KEY); } catch (_) { /* ignore */ }
      msg.value = DEMO_SCENARIOS[scenario];
      syncAsk();
      ask(DEMO_SCENARIOS[scenario]);
      return;
    }

    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(SAVE_KEY) || "null"); } catch (_) { /* ignore */ }
    let draft = "";
    try { draft = sessionStorage.getItem(DRAFT_KEY) || ""; sessionStorage.removeItem(DRAFT_KEY); } catch (_) { /* ignore */ }
    if (saved?.r?.case_id) {
      try {
        P.goal = saved.goal;
        await loadCase(saved.r, saved);
        $("intro").classList.add("hidden");
        showGraph(true);
        return;
      } catch (e) { console.warn("Could not restore the saved case:", e); }
    }
    msg.value = draft; syncAsk();
    msg.focus({ preventScroll: true });
  })();
}
