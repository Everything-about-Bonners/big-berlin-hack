// Live UI settings from the team's admin dashboard (GET /api/config): feature flags, enabled languages,
// announcement + maintenance banners. Loaded before the other scripts; they read window.bcFlag(name) and
// window.bcConfig. If the endpoint fails, everything stays on (the defaults below).
(function () {
  const DEFAULTS = {
    flags: { clarify: true, voice: true, language_picker: true, form_filling: true, sms_verify: true, direct_actions: true, snap_letter: true },
    languages: ["en", "de", "uk", "ar", "ru", "tr", "es", "fr"],
    maintenance: false, maintenance_message: "", announcement: "",
  };
  const merge = (c) => ({ ...DEFAULTS, ...(c || {}), flags: { ...DEFAULTS.flags, ...((c && c.flags) || {}) } });
  window.bcConfig = merge(null);
  window.bcFlag = (name) => window.bcConfig.flags[name] !== false;

  const load = () => fetch("/api/config", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null)).catch(() => null)
    .then((c) => { window.bcConfig = merge(c); return window.bcConfig; });
  window.bcConfigReady = load();

  const hide = (id, off) => { const el = document.getElementById(id); if (el) el.style.display = off ? "none" : ""; };

  function banner(c) {
    let el = document.getElementById("bc-banner");
    const text = c.maintenance ? c.maintenance_message : c.announcement;
    if (!text) { if (el) el.remove(); return; }
    if (!el) {
      el = document.createElement("div");
      el.id = "bc-banner"; el.setAttribute("role", "status");
      el.style.cssText = "position:fixed;left:50%;bottom:96px;transform:translateX(-50%);z-index:1000;max-width:min(92vw,640px);"
        + "padding:10px 16px;border-radius:12px;font:500 14px/1.4 system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.18)";
      document.body.appendChild(el);
    }
    el.style.background = c.maintenance ? "#b3261e" : "#1c1b19";
    el.style.color = "#fff";
    el.textContent = text;
  }

  function apply(c) {
    banner(c);
    hide("voice-input-btn", !window.bcFlag("voice"));
    hide("voice-read-btn", !window.bcFlag("voice"));
    document.documentElement.dataset.maintenance = c.maintenance ? "1" : "";
    const msg = document.getElementById("message");
    if (msg && c.max_message_chars) msg.maxLength = c.max_message_chars;
  }

  document.addEventListener("DOMContentLoaded", () => {
    // Maintenance: stop new questions before they are sent (the server answers 503 anyway).
    const form = document.getElementById("ask-form");
    if (form) form.addEventListener("submit", (e) => {
      if (!window.bcConfig.maintenance) return;
      e.preventDefault(); e.stopImmediatePropagation();
      const note = document.getElementById("ask-note");
      if (note) { note.hidden = false; note.textContent = window.bcConfig.maintenance_message; note.classList.add("bc-error"); }
    }, true);
    window.bcConfigReady.then(apply);
    setInterval(() => load().then(apply), 60000);   // banners and flags follow the admin within a minute
  });
})();
