// BureauCat UI language picker. Translates the static and dynamic UI text in place (no framework):
// exact matches from web/i18n/<lang>.json, re-applied to new DOM content, and sets lang/dir (RTL for Arabic).
// The chosen language is also sent with questions so the answer comes back in it ("Auto" = the question's language).
(function () {
  const LANGS = [["auto", "Auto"], ["en", "English"], ["de", "Deutsch"], ["uk", "Українська"],
                 ["ar", "العربية"], ["ru", "Русский"], ["tr", "Türkçe"],
                 ["es", "Español"], ["fr", "Français"]];
  const RTL = new Set(["ar"]);
  const ATTRS = ["placeholder", "aria-label", "title", "alt"];
  const DYNAMIC_PREFIXES = new Set(["as of", "First page of", "Your path to registering in", "Register in"]);
  const origText = new WeakMap();   // text node -> English original
  const written = new WeakMap();    // text node -> the value we wrote (so our own writes are not taken as new source text)
  let dict = {}, uiLang = "en", applying = false;
  let followed = null;   // "Auto": the language the person writes in, once an answer has told us (bcFollowLang)

  // Languages the team enabled in the admin dashboard (web/config.js); English always works.
  const enabled = (c) => c === "auto" || c === "en" || !window.bcConfig || (window.bcConfig.languages || []).includes(c);
  const stored = () => {
    let v = "auto";
    try { v = localStorage.getItem("bc-lang") || "auto"; } catch (_) { /* private mode */ }
    return enabled(v) ? v : "auto";
  };
  const browserLang = () => {
    const b = (navigator.language || "en").slice(0, 2).toLowerCase();
    return LANGS.some(([c]) => c === b) && enabled(b) ? b : "en";
  };
  // What the backend should answer in: null = follow the question's language.
  window.bcLang = () => (stored() === "auto" ? null : stored());
  // "Auto" means the language the person writes in: when an answer comes back in Russian, the whole interface
  // (headings, labels, buttons) switches to Russian too. A language picked by hand always wins.
  window.bcFollowLang = (code) => {
    const c = String(code || "").slice(0, 2).toLowerCase();
    if (stored() !== "auto" || !LANGS.some(([x]) => x === c) || !enabled(c) || c === uiLang) return;
    followed = c;
    try { sessionStorage.setItem("bc-lang-followed", c); } catch (_) { /* private mode */ }
    useLang(c);
  };
  try { followed = sessionStorage.getItem("bc-lang-followed") || null; } catch (_) { /* private mode */ }

  // A fixed interface phrase translated by code before it is drawn (map labels are wrapped into SVG lines, so the
  // page-wide text matching cannot see the whole phrase). Unknown text (the person's own steps) comes back unchanged.
  window.bcT = (s) => { const t = dict[String(s || "").trim()]; return uiLang !== "en" && t ? t : s; };
  function tr(s) {
    if (!s || uiLang === "en") return null;
    const t = s.trim();
    if (dict[t]) return s.replace(t, dict[t]);
    for (const k in dict) {                       // prefixes like "PDF failed:" / "Goal ·" / "as of "
      if (((k.endsWith(":") || k.endsWith("(") || k.endsWith("·")) && t.startsWith(k)) || (DYNAMIC_PREFIXES.has(k) && t.startsWith(k + " "))) {
        return s.replace(k, dict[k]);
      }
    }
    return null;
  }

  function apply(root) {
    applying = true;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const p = n.parentElement;
      if (!p || /^(SCRIPT|STYLE|TEXTAREA)$/.test(p.tagName) || p.closest("[data-no-i18n]")) continue;
      if (!origText.has(n)) origText.set(n, n.nodeValue);
      const src = origText.get(n), out = tr(src) ?? src;
      if (n.nodeValue !== out) n.nodeValue = out;
      written.set(n, out);
    }
    const els = root.querySelectorAll ? [root, ...root.querySelectorAll("*")] : [];
    for (const el of els) {
      if (!el.getAttribute) continue;
      for (const a of ATTRS) {
        if (!el.hasAttribute(a)) continue;
        const key = "i18nSrc" + a.replace(/-(.)/g, (_, c) => c.toUpperCase()).replace(/^./, c => c.toUpperCase());
        if (!(key in el.dataset)) el.dataset[key] = el.getAttribute(a);
        const src = el.dataset[key], out = tr(src) ?? src;
        if (el.getAttribute(a) !== out) el.setAttribute(a, out);
      }
    }
    applying = false;
  }

  async function setLang(code) {
    try { localStorage.setItem("bc-lang", code); } catch (_) { /* private mode */ }
    if (code !== "auto") followed = null;
    await useLang(code === "auto" ? (followed || browserLang()) : code);
  }
  async function useLang(code) {
    uiLang = code;
    dict = {};
    document.documentElement.lang = uiLang;     // set first: pages format dates with it (Intl) while the file loads
    document.documentElement.dir = RTL.has(uiLang) ? "rtl" : "ltr";
    if (uiLang !== "en") {
      try { dict = await (await fetch(`i18n/${uiLang}.json`)).json(); } catch (_) { dict = {}; }
    }
    if (uiLang !== code) return;                // a newer switch won the race
    apply(document.body);
    document.dispatchEvent(new CustomEvent("bc-langchange", { detail: uiLang }));   // re-render date texts
  }

  function picker() {
    const sel = document.createElement("select");
    sel.id = "lang-picker"; sel.className = "bc-lang"; sel.setAttribute("aria-label", "Language");
    sel.dataset.noI18n = "1";
    if (window.bcFlag && !window.bcFlag("language_picker")) return;
    for (const [c, label] of LANGS.filter(([c]) => enabled(c))) { const o = document.createElement("option"); o.value = c; o.textContent = label; sel.appendChild(o); }
    sel.value = stored();
    sel.addEventListener("change", () => setLang(sel.value));
    const nav = document.querySelector(".bc-nav") || document.querySelector("header") || document.body;
    nav.insertBefore(sel, nav.firstChild);
  }

  document.addEventListener("DOMContentLoaded", () => {
    setLang(stored());
    (window.bcConfigReady || Promise.resolve()).then(() => {   // picker + languages follow the admin settings
      picker();
      const want = stored() === "auto" ? (followed || browserLang()) : stored();
      if (want !== uiLang) setLang(stored());
    });
    new MutationObserver((muts) => {
      if (applying) return;
      for (const m of muts) {
        if (m.type === "characterData") {
          if (m.target.nodeValue === written.get(m.target)) continue;   // our own translation, not new app text
          origText.delete(m.target);
        }
        for (const n of m.addedNodes || []) apply(n.nodeType === 3 ? n.parentElement || document.body : n);
        if (m.type === "characterData" && m.target.parentElement) apply(m.target.parentElement);
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
  });
})();
