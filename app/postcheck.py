"""Answer post-checks after the checklist is written (two small, best-effort flash-lite calls that run in parallel):
- citations: every step's cited page must be about that step (re-cite from the other given pages, or drop a source);
- language: strings that came back in the wrong language are translated once into the user's language.
Both keep the answer unchanged when Gemini is unavailable or slow: the answer never fails because of a check."""

import logging
import re
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from app import i18n
from app.integrations import gemini
from app.integrations.tavily import Page
from app.models import ChecklistItem

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="postcheck")
CHECK_TIMEOUT_S = 7.0


def _key() -> str | None:
    try:
        return gemini.require("GEMINI_API_KEY", "Gemini", gemini.IMPLEMENTED)
    except Exception:  # noqa: BLE001 - missing key without stubs: no check
        return None


def translate_texts(texts: list[str], code: str, timeout: float = CHECK_TIMEOUT_S) -> list[str] | None:
    """Translate texts into the language code; None when unavailable."""
    key = _key()
    if not key or not texts:
        return None
    name = i18n.language_name(code)
    schema = {"type": "OBJECT", "properties": {"texts": {"type": "ARRAY", "items": {"type": "STRING"}}},
              "required": ["texts"]}
    rules = (f"Translate every string of the JSON list into {name}. Keep official German terms (office names, "
             "form names, laws such as 'Anmeldung', 'Ausländerbehörde', '§ 24 AufenthG') in German, optionally "
             f"followed by a short {name} explanation in brackets. Keep numbers, dates, URLs and euro amounts. "
             "Do not add or drop information. Return exactly as many strings as given, in the same order.")
    payload = {"contents": [{"parts": [{"text": gemini.json.dumps(texts, ensure_ascii=False)}]}],
               "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema},
               "systemInstruction": {"parts": [{"text": rules}]}}
    try:
        # the main model: the lite model garbles umlauts in German terms ('Bürgerbüro' -> 'B3rgerb3ro')
        out = gemini._call_gemini(key, payload, budget=timeout, models=(gemini.answer_model(),))
    except HTTPException as e:
        log.warning("translate failed: %s", str(e.detail)[:120])
        return None
    res = out.get("texts") if isinstance(out, dict) else None
    if not isinstance(res, list) or len(res) != len(texts) or not all(isinstance(x, str) and x for x in res):
        return None
    return res


def fix_language(summary: str, items: list[ChecklistItem], code: str) -> tuple[str, list[ChecklistItem]]:
    """Translate the summary paragraphs, titles, details and due labels that are not in the user's language."""
    paras = summary.split("\n\n")
    slots: list[tuple[str, int, str]] = [("p", i, p) for i, p in enumerate(paras)]
    for i, it in enumerate(items):
        slots += [("title", i, it.title), ("detail", i, it.detail), ("due_label", i, it.due_label)]
    bad = i18n.wrong_language([s[2] for s in slots], code)
    if not bad:
        return summary, items
    fixed = translate_texts([slots[i][2] for i in bad], code)
    if not fixed:
        return summary, items
    items = [it.model_copy(deep=True) for it in items]
    for idx, new in zip(bad, fixed, strict=True):
        kind, i, _ = slots[idx]
        if kind == "p":
            paras[i] = new
        else:
            setattr(items[i], kind, new)
    return "\n\n".join(paras), items


def check_citations(items: list[ChecklistItem], pages: list[Page],
                    timeout: float = CHECK_TIMEOUT_S) -> list[ChecklistItem]:
    """Each step keeps only cited pages that are about it; pages from the given set may be re-cited instead."""
    key = _key()
    if not key or not items or not pages:
        return items
    by_url = {p.url: p for p in pages}
    page_txt = "\n".join(f"[{p.url}] {p.title}: {re.sub(r'\s+', ' ', p.content)[:350]}" for p in pages)
    step_txt = "\n".join(f"{i}. {it.title} | {it.detail[:160]} | cited: {', '.join(s.url for s in it.sources)}"
                         for i, it in enumerate(items))
    schema = {"type": "OBJECT", "properties": {"steps": {"type": "ARRAY", "items": {
        "type": "OBJECT", "properties": {"i": {"type": "INTEGER"},
                                         "urls": {"type": "ARRAY", "items": {"type": "STRING"}}},
        "required": ["i", "urls"]}}}, "required": ["steps"]}
    rules = ("You check citations of a checklist. For every step, list the URLs of the given pages whose content "
             "is about that step (the same procedure, office or document) and supports it. Keep a step's cited "
             "page when it supports the step; replace it with a better given page when it does not. Use only the "
             "given URLs, at most 2 per step; an empty list when no page fits.")
    payload = {"contents": [{"parts": [{"text": f"PAGES:\n{page_txt}\n\nSTEPS:\n{step_txt}"}]}],
               "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema},
               "systemInstruction": {"parts": [{"text": rules}]}}
    try:
        out = gemini._call_gemini(key, payload, budget=timeout,
                                  models=(gemini.understand_model(), gemini.answer_model()))
    except HTTPException as e:
        log.warning("citation check failed: %s", str(e.detail)[:120])
        return items
    verdict: dict[int, list[str]] = {}
    for s in (out.get("steps") or []) if isinstance(out, dict) else []:
        if isinstance(s, dict) and isinstance(s.get("i"), int):
            verdict[s["i"]] = [u for u in (s.get("urls") or []) if isinstance(u, str) and u in by_url][:2]
    res = []
    for i, it in enumerate(items):
        urls = verdict.get(i)
        if urls:                                  # empty/missing verdict: keep the writer's citations
            it = it.model_copy(deep=True)
            current = [s for s in it.sources if s.url in urls]
            it.sources = current + [gemini._src(by_url[u]) for u in urls if u not in {s.url for s in current}]
        res.append(it)
    return res


def run(summary: str, items: list[ChecklistItem], pages: list[Page], code: str,
        citations: bool = True) -> tuple[str, list[ChecklistItem]]:
    """Citation check and language fix in parallel; the language fix only touches texts, citations only sources."""
    cit = _pool.submit(check_citations, items, pages) if citations else None
    new_summary, translated = fix_language(summary, items, code)
    cited = cit.result() if cit else items
    if len(cited) == len(translated):
        for t, c in zip(translated, cited, strict=True):
            t.sources = c.sources
    return new_summary, translated
