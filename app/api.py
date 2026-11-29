"""HTTP API. Every endpoint here is listed in docs/ARCHITECTURE.md "Contracts"."""

import asyncio
import base64
import contextvars
import hashlib
import hmac
import html
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse

from app import actions, agent, auth, cases, config, forms, live_config, metrics, safety, store, timeline
from app.domains import official_domains
from app.forms import filler
from app.forms import preview as fp
from app.forms import secure as secure_values
from app.integrations import clickhouse, gemini, gradium, vonage, vonage_voice
from app.models import (
    AskRequest,
    AskResponse,
    CasePage,
    CaseTypeTest,
    ChecklistItem,
    CityActions,
    ClarifyQuestion,
    ClarifyRequest,
    ClarifyResponse,
    FollowUpRequest,
    FollowUpResponse,
    FormPreview,
    FormSchema,
    FormSubmit,
    FunnelMetrics,
    HealthResponse,
    HistoryResponse,
    InsightsMetrics,
    NextStep,
    OfficialDocument,
    Situation,
    Source,
    TimelineIn,
    VerifyCheck,
    VerifyCheckResponse,
    VerifyStart,
    VerifyStartResponse,
    VoiceSTTResponse,
    VoiceTTSRequest,
)
from app.models import SecureFields as SecureFieldsIn

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")
APPOINTMENT_URL = "https://service.berlin.de/terminvereinbarung/"
CASE_WRITE_RETRIES = 24       # x 0.5 s: the case is written in the background right after the answer
DRAIN_FILE = os.environ.get("DRAIN_FILE", "/tmp/bureaucat-draining")


def _case(case_id: str) -> dict:
    case = clickhouse.get_case(case_id)
    # The case is written right after the answer is sent: if the next click is faster, wait for it briefly.
    for _ in range(CASE_WRITE_RETRIES if case is None and clickhouse.mode() == "live" else 0):
        time.sleep(0.5)
        case = clickhouse.get_case(case_id)
        if case is not None:
            break
    if case is None or case.get("deleted"):   # deleted by its owner (My cases): a tombstone
        raise HTTPException(404, "case not found")
    return case


def _token(authorization: str | None) -> str | None:
    return authorization.removeprefix("Bearer ").strip() if authorization else None


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        integrations={**agent.integration_modes(), "vonage": vonage.mode(), "gradium": gradium.mode()},
        config={**config.readiness(), "calls": vonage_voice.mode()},   # "Call the Amt" (off = not set up)
        gemini_model=gemini.answer_model(),
    )


@router.get("/ready")
def ready() -> JSONResponse:
    """Load-balancer readiness (Caddy active health check). 409 while draining for a blue/green deploy,
    so Caddy moves traffic away before the container stops (4xx on purpose: it is expected, not an error)."""
    streams = metrics.open_streams()  # scripts/deploy.sh waits for 0 before stopping a draining container
    if os.path.exists(DRAIN_FILE):
        return JSONResponse({"ready": False, "detail": "draining for deploy", "open_streams": streams}, status_code=409)
    return JSONResponse({"ready": True, "open_streams": streams})


@router.get("/metrics/funnel", response_model=FunnelMetrics)
def funnel_metrics() -> FunnelMetrics:
    metrics = clickhouse.get_funnel_metrics()
    return FunnelMetrics(**metrics)


# Answers run on a bounded pool per worker (not one raw thread per request, not Starlette's shared pool of 40):
# a full pool queues the request and the stream tells the user so instead of failing.
ASK_THREADS = int(os.environ.get("ASK_THREADS", "32"))   # x 5 workers
_ask_pool = ThreadPoolExecutor(max_workers=ASK_THREADS, thread_name_prefix="ask")
_ask_active = 0
_ask_mu = threading.Lock()


def _check_length(req: AskRequest) -> None:
    if len(req.message) > safety.max_chars():
        raise HTTPException(413, safety.too_long())


PLANNED = {"X-Planned-Unavailable": "1"}   # app/main.py logs these 503s as info, not errors (brain error watch)


def _check_maintenance() -> None:
    """Maintenance mode (admin dashboard): new questions get a friendly 503 with the team's message."""
    msg = live_config.maintenance()
    if msg:
        raise HTTPException(503, msg, headers=PLANNED)


def _require_flag(name: str, what: str) -> None:
    if not live_config.flag(name):
        raise HTTPException(503, f"{what} is turned off right now.", headers=PLANNED)


@router.get("/config")
def public_config() -> JSONResponse:
    """Public, non-secret UI settings from the admin dashboard: feature flags, enabled languages, banners."""
    return JSONResponse(live_config.public(), headers={"Cache-Control": "no-cache"})


@router.post("/ask", response_model=AskResponse)
def ask(req: AskRequest, background: BackgroundTasks) -> AskResponse:
    # MissingKey -> 503 via the handler in app/main.py. The case is written to ClickHouse after the response.
    _check_maintenance()
    _check_length(req)
    return _with_owner(agent.ask(req, defer=background.add_task))


def _with_owner(res: AskResponse) -> AskResponse:
    """Hand the creating browser an owner token for its "My cases" list (app/cases.py)."""
    if res.case_id and res.checklist:
        res.owner_token = auth.issue_owner(res.case_id)
    return res


LANG_NAMES = {"en": "English", "de": "German", "uk": "Ukrainian", "ar": "Arabic", "ru": "Russian", "tr": "Turkish",
              "es": "Spanish", "fr": "French"}


@router.post("/clarify", response_model=ClarifyResponse)
def clarify(req: ClarifyRequest) -> ClarifyResponse:
    """Up to 3 follow-up questions when the goal misses facts that change the answer (nationality, length of stay…).
    Empty list = answer right away. Never fails: on any problem the UI just asks /ask directly."""
    if live_config.maintenance() or not live_config.flag("clarify"):
        return ClarifyResponse(questions=[])
    if len(req.message) > safety.max_chars():
        raise HTTPException(413, safety.too_long())
    code = (req.language or "").lower()[:2]
    qs, _, _ = agent.clarify_questions(req.message.strip(), code if code in LANG_NAMES else None)
    return ClarifyResponse(questions=[ClarifyQuestion(id=i, question=q, options=list(o)) for i, q, o in qs])


@router.post("/ask/stream")
async def ask_stream(req: AskRequest):
    """Same as /ask, but streams the agent's steps as server-sent events, then the final result.
    Fully async on the event loop: the agent runs on the ask pool and hands events over an asyncio.Queue."""
    global _ask_active
    _check_maintenance()
    _check_length(req)
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def put(item) -> None:
        loop.call_soon_threadsafe(q.put_nowait, item)

    deferred: list = []

    def run():
        global _ask_active
        try:
            res = _with_owner(agent.ask(
                req,
                progress=lambda kind, text: put({"type": "step", "kind": kind, "text": text}),
                on_item=lambda item: put({"type": "item", "data": item.model_dump()}),
                defer=deferred.append,
            ))
            put({"type": "result", "data": res.model_dump()})
        except HTTPException as e:
            put({"type": "error", "status": e.status_code, "detail": str(e.detail)})
        except Exception:
            log.exception("ask stream failed")
            put({"type": "error", "status": 500, "detail": "Something went wrong while answering. Please try again."})
        finally:
            put(None)
            for fn in deferred:  # case write after the answer is out (never blocks it)
                fn()
            with _ask_mu:
                _ask_active -= 1

    with _ask_mu:
        _ask_active += 1
        queued = max(0, _ask_active - ASK_THREADS)
    if queued:
        metrics.inc("bbh_provider_queued_total", provider="ask_pool")
        q.put_nowait(
            {
                "type": "step",
                "kind": "queue",
                "text": f"High demand right now: your answer starts in about {max(2, queued * 4 // 3)} s…",
            }
        )
    _ask_pool.submit(contextvars.copy_context().run, run)
    start = time.perf_counter()

    async def events():
        metrics.stream_opened()
        content = False
        try:
            while True:
                item = await q.get()
                if item is None:
                    return
                if item["type"] in ("item", "result") and not content:
                    content = True
                    metrics.observe("bbh_ask_seconds", time.perf_counter() - start, phase="first_content")
                if item["type"] == "result":
                    metrics.observe("bbh_ask_seconds", time.perf_counter() - start, phase="answer")
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
        finally:
            metrics.stream_closed()

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


ACTIONS_BUDGET_S = 20.0
_actions_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="actions")


@router.get("/actions", response_model=CityActions)
def city_actions(city: str = Query(min_length=1, max_length=80),
                 service: str = Query(min_length=1, max_length=30, pattern=r"^[a-z_]+$")) -> CityActions:
    """Direct actions for a city + service (booking page, online service, account step, phone, address, hours),
    each found on an official page of the city. No case id, no personal data. Never fails with 5xx: any problem
    returns an empty list (the UI then shows the steps exactly as before)."""
    if not live_config.flag("direct_actions"):
        return CityActions(city=city, service=service, actions=[], mode="off")
    fut = _actions_pool.submit(contextvars.copy_context().run, actions.discover, city, service)
    try:
        return fut.result(timeout=ACTIONS_BUDGET_S)
    except FutureTimeout:   # the lookup keeps running and fills the cache for the next request
        return CityActions(city=city, service=service, actions=[], mode="failed (timeout)")
    except Exception as e:
        log.warning("direct actions failed: %s", type(e).__name__)
        return CityActions(city=city, service=service, actions=[], mode=f"failed ({type(e).__name__})")


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics() -> PlainTextResponse:
    """Prometheus text format: latency histograms per route and integration, cache hits, coalesced and
    rate-limited requests, provider errors. Aggregated over all workers and containers via Redis."""
    return PlainTextResponse(metrics.prometheus_text(), media_type="text/plain; version=0.0.4")


@router.get("/metrics/summary")
def metrics_summary() -> JSONResponse:
    """Key numbers as JSON for the brain dashboard (see docs/ARCHITECTURE.md)."""
    return JSONResponse(metrics.summary(), headers={"Cache-Control": "no-cache"})


@router.get("/forms/{form_id}", response_model=FormSchema)
def get_form(form_id: str) -> FormSchema:
    try:
        return forms.load_schema(form_id)
    except KeyError as e:
        raise HTTPException(404, "unknown form") from e


@router.get("/forms/{form_id}/thumbnail.png")
def form_thumbnail(form_id: str) -> Response:
    """First page of the blank official form (public document), pre-rendered by scripts/forms/thumbnail.py."""
    if form_id not in filler.library():
        raise HTTPException(404, "unknown form")
    png = filler.get(form_id).path / "thumb.png"
    if not png.exists():
        raise HTTPException(404, "no thumbnail")
    return Response(png.read_bytes(), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


def _require_supported_form(case: dict) -> str:
    form_id = case.get("form_id")
    if not forms.is_fillable(form_id):
        raise HTTPException(404, "no form for this case")
    return form_id


def _documents(case: dict, form_id: str) -> list[OfficialDocument]:
    out = []
    for fid in forms.documents_for(form_id, case["form"]):
        lf = filler.get(fid)
        meta = lf.meta
        url = f"/api/cases/{case['case_id']}/pdf" + ("" if fid == form_id else f"?doc={fid}")
        thumb = lf.path / "thumb.png"
        out.append(
            OfficialDocument(
                form_id=fid,
                title=f"{meta['title_en']} ({forms.where(fid)})",
                title_de=meta["title_de"],
                audience="landlord" if meta["service"] == "wohnungsgeber" else "you",
                pdf_url="" if lf.is_link else url,
                source_url=meta["source_url"],
                source_domain=forms.source_domain(fid),
                stand=meta.get("stand"),
                label=forms.official_label(fid),
                thumbnail_url=f"/api/forms/{fid}/thumbnail.png" if thumb.exists() else "",
                kind="link" if lf.is_link else "pdf",
                apply_url=meta["source_url"] if lf.is_link else None,
                summary=forms.summary_text(fid, case["form"]) if lf.is_link else None,
            )
        )
    return out


def _service_steps(form_id: str, documents: list[OfficialDocument]) -> list[NextStep]:
    """Next steps for forms other than the registration (Wohngeld, Elterngeld, ...): no Bürgeramt visit."""
    meta = filler.get(form_id).meta
    src = Source(title=meta["title_de"], url=meta["source_url"], as_of=meta["retrieved"])
    if filler.get(form_id).is_link:
        return [
            NextStep(title="Open the official online application",
                     detail=f"{meta['title_de']} on {forms.source_domain(form_id)}. We never submit anything for you.",
                     url=meta["source_url"], source=src),
            NextStep(title="Copy your answers into it",
                     detail="Use the summary below. Bank details and ID or tax numbers you type only on the "
                            "official site."),
            NextStep(title="Upload or send the proofs it asks for",
                     detail="Keep copies of everything you send."),
        ]
    steps = [NextStep(title="Review the form", detail="Check every field. We never submit anything for you.")]
    if forms.sensitive_keys(form_id):
        steps.append(NextStep(title="Enter tax ID, IBAN and ID numbers on the secure page",
                              detail="Unlocked by an SMS code; these numbers never go to the AI."))
    steps.append(NextStep(title="Sign by hand and send it to the office named on the form",
                          detail="Add the proofs the form asks for (copies). Keep a copy for yourself.",
                          url=meta.get("source_page") or meta["source_url"], source=src))
    return steps


def _appointment(form_id: str) -> str:
    """Berlin has a central booking page; other cities get their official portal (no invented deep links)."""
    if form_id in filler.library() and filler.get(form_id).meta.get("scope") in ("land", "federal"):
        meta = filler.get(form_id).meta
        return meta.get("source_page") or meta["source_url"]
    if form_id not in filler.library() or filler.get(form_id).meta["city_key"] == "berlin":
        return APPOINTMENT_URL
    domains = agent.CITY_DOMAINS.get(agent.city_key(filler.get(form_id).meta["city"]), [])
    return f"https://{domains[0]}/" if domains else filler.get(form_id).meta["source_url"]


def _preview(case: dict) -> FormPreview:
    form_id = _require_supported_form(case)
    fields = fp.build_fields(form_id, case["form"], set(case["secure"]))
    as_of = forms.load_schema(form_id).as_of
    documents = _documents(case, form_id)
    service = filler.get(form_id).service if form_id in filler.library() else ""
    needs_appointment = service in ("", "anmeldung", "wohnungsgeber", "beiblatt")
    appointment_url = _appointment(form_id) if needs_appointment else ""
    src = (
        Source(title="Termin buchen – Service Berlin", url=APPOINTMENT_URL, as_of=as_of)
        if appointment_url == APPOINTMENT_URL
        else Source(title="Official city portal", url=appointment_url, as_of=as_of) if appointment_url else None
    )
    steps = _service_steps(form_id, documents) if not needs_appointment else [
        NextStep(title="Review the form", detail="Check every field. We never submit anything for you."),
        NextStep(
            title="Enter passport/ID number on the secure page",
            detail="Unlocked by an SMS code; this number never goes to the AI.",
        ),
        NextStep(title="Book a Bürgeramt appointment", detail="Or call 115.", url=appointment_url, source=src),
        NextStep(
            title="Bring passport/ID, the signed form and the landlord confirmation",
            detail="Sign the form by hand. ID numbers and religion stay blank in the PDF: write them in by hand.",
        ),
    ]
    if any(d.audience == "landlord" for d in documents) and service in ("anmeldung", "wohnungsgeber", "beiblatt"):
        steps.insert(
            1,
            NextStep(
                title="Give the landlord confirmation to your landlord",
                detail="We pre-filled the official form; your landlord checks, completes " "and signs it.",
            ),
        )
    return FormPreview(
        case_id=case["case_id"],
        form_id=form_id,
        fields=fields,
        missing=fp.missing_required(form_id, fields),
        pdf_url="" if forms.is_link(form_id) else f"/api/cases/{case['case_id']}/pdf",
        appointment_url=appointment_url,
        next_steps=steps,
        documents=documents,
    )


@router.post("/cases/{case_id}/form", response_model=FormPreview)
def submit_form(case_id: str, body: FormSubmit, authorization: str | None = Header(None)) -> FormPreview:
    _require_flag("form_filling", "Form filling")
    case = _case(case_id)
    if case.get("phone") and not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    form_id = _require_supported_form(case)
    leaked = set(body.fields) & forms.sensitive_keys(form_id)
    if leaked:
        raise HTTPException(422, f"sensitive fields must use the secure page: {sorted(leaked)}")
    known = {f.key for f in forms.load_schema(form_id).fields}
    merged = {**case["form"], **{k: v for k, v in body.fields.items() if k in known}}
    missing = fp.missing_required(form_id, fp.build_fields(form_id, merged, set(case["secure"])))
    case = clickhouse.update_case(case_id, form={k: v for k, v in merged.items() if v}, missing_documents=missing,
                                  form_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))   # profile order
    return _preview(case)


PDF_CACHE_TTL_S = 300


def _render_pdf_cached(form_id: str, form: dict) -> bytes:
    """Filling an official PDF costs ~0.2 s of CPU (pypdf parses and clones it) and the UI asks for the same
    PDF several times (preview frame, download, landlord copy). Same form + same values = same bytes, so keep it
    for 5 minutes in the shared store. Sensitive fields are never in these PDFs (they stay blank)."""
    digest = hashlib.sha256(json.dumps([form_id, form], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    key = f"pdf:{digest}"
    cached = store.get(key)
    if cached is not None:
        metrics.inc("bbh_cache_total", cache="pdf", result="hit")
        return base64.b64decode(cached)
    metrics.inc("bbh_cache_total", cache="pdf", result="miss")
    data = fp.render_pdf(form_id, form)
    store.put(key, base64.b64encode(data).decode(), PDF_CACHE_TTL_S)
    return data


@router.get("/cases/{case_id}/pdf")
def pdf(request: Request, case_id: str, doc: str | None = None, authorization: str | None = Header(None)) -> Response:
    """The case's official PDF, filled. `doc` picks a second document of the case (e.g. the landlord confirmation)."""
    _require_flag("form_filling", "Form filling")
    is_fetch = (request.headers.get("sec-fetch-dest") in ("empty", "script") or
                request.query_params.get("type") == "official" or
                bool(authorization))
    try:
        case = _case(case_id)
    except config.IntegrationError as e:
        if is_fetch:
            raise e
        return HTMLResponse(
            "<!DOCTYPE html><html><body style='font-family: sans-serif; padding: 2rem;'>"
            "<h2>Document temporarily unavailable</h2>"
            f"<p>{html.escape(str(e))}</p>"
            "<p>Please try again in a few minutes.</p>"
            "</body></html>",
            status_code=503
        )
    if case.get("phone") and not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    form_id = _require_supported_form(case)
    if doc and doc != form_id:
        if doc not in forms.documents_for(form_id, case["form"]):
            raise HTTPException(404, "no such document for this case")
        form_id = doc
    if forms.is_link(form_id):
        raise HTTPException(404, "this application is filed online on the official site: no PDF")
    # Secure-page values go into the PDF server-side, only for the verified owner (token), and are never cached.
    secure = case.get("secure") if (case.get("secure") and auth.valid(case_id, _token(authorization))) else None
    try:
        data = fp.render_pdf(form_id, case["form"], secure) if secure else _render_pdf_cached(form_id, case["form"])
    except filler.FormIntegrityError as e:
        log.error("official form integrity check failed: %s", e)
        raise HTTPException(503, "the official form file failed its integrity check; please try again later") from e
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{form_id}-{case_id}.pdf"'},
    )


@router.post("/verify/start", response_model=VerifyStartResponse)
def verify_start(body: VerifyStart) -> VerifyStartResponse:
    _require_flag("sms_verify", "SMS verification")
    case = _case(body.case_id)
    if case.get("phone") and case["phone"] != body.phone:
        raise HTTPException(409, "this case is already bound to another phone number")

    pending_account = None
    if body.username and body.password:
        account = clickhouse.get_account(body.username)
        if account:
            if not auth.verify_password(body.password, account["password_hash"]):
                raise HTTPException(401, "invalid username or password")
            if account["phone"] != body.phone:
                raise HTTPException(409, "username is registered with a different phone number")
        else:
            phash = auth.hash_password(body.password)
            pending_account = {"username": body.username, "password_hash": phash, "phone": body.phone}

    request_id = vonage.start_verify(body.phone)
    if vonage.is_fallback(request_id) and (case.get("phone") or (pending_account is None and body.username)):
        # Vonage is down and we would fall back to the stub code. That is fine for binding a phone to a fresh case
        # (whoever has the case id could bind their own phone anyway), but NOT for a case that is already bound to
        # a phone or for logging in to an existing account: the stub code would skip the second factor.
        raise HTTPException(503, "SMS verification is temporarily unavailable. Please try again in a few minutes.")
    update_kwargs = {"phone": body.phone, "verify_request": request_id}
    if pending_account is not None:
        update_kwargs["pending_account"] = pending_account
    else:
        update_kwargs["pending_account"] = None
    # Existing account (password checked above): the case joins it after the code check (My cases).
    update_kwargs["login_account"] = body.username if (body.username and pending_account is None) else None
    clickhouse.update_case(body.case_id, **update_kwargs)
    mode = "stub (fallback)" if request_id.startswith("stub-") else vonage.mode()
    return VerifyStartResponse(request_id=request_id, mode=mode)


@router.post("/verify/check", response_model=VerifyCheckResponse)
def verify_check(body: VerifyCheck) -> VerifyCheckResponse:
    # Look the request up first: an unknown request_id never reaches Vonage (no blind calls with our credentials).
    case_id = clickhouse.find_by_verify_request(body.request_id)
    if case_id is None:
        return VerifyCheckResponse(verified=False)
    if not vonage.check_verify(body.request_id, body.code):
        return VerifyCheckResponse(verified=False)

    case = _case(case_id)
    pending_account = case.get("pending_account")
    username = None
    if pending_account:
        existing = clickhouse.get_account(pending_account["username"])
        if not existing:
            clickhouse.write_account(
                pending_account["username"],
                pending_account["password_hash"],
                pending_account["phone"],
            )
            username = pending_account["username"]
    elif case.get("login_account"):
        username = case["login_account"]
    account_kw = {}
    if username and case.get("account") in (None, username):   # never move a case away from another account
        account_kw["account"] = username

    reminders = list(case.get("reminders", []))
    if not reminders:
        for item in case.get("checklist", []):
            if item.get("due"):
                try:
                    due_date = datetime.fromisoformat(item["due"]).replace(tzinfo=timezone.utc)
                    send_at = (due_date - timedelta(days=3)).replace(hour=9, minute=0, second=0).isoformat()
                    msg = "3 days left to register" if item["id"] == "register" else f"Reminder: '{item['title']}'"
                    reminders.append({
                        "send_at": send_at,
                        "text": msg,
                        "status": "scheduled"
                    })
                    break
                except ValueError:
                    pass
    clickhouse.update_case(case_id, phone_verified=True, pending_account=None, login_account=None,
                           reminders=reminders, **account_kw)
    return VerifyCheckResponse(verified=True, token=auth.issue(case_id),
                               account_token=auth.issue_account(username) if account_kw else None,
                               username=username if account_kw else None)


@router.post("/cases/{case_id}/secure-fields")
def secure_fields(case_id: str, body: SecureFieldsIn, authorization: str | None = Header(None)) -> dict:
    if not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    case = _case(case_id)
    form_id = _require_supported_form(case)
    allowed = forms.sensitive_keys(form_id)
    extra = set(body.fields) - allowed
    if extra:
        raise HTTPException(422, f"not a sensitive field: {sorted(extra)}")
    cleaned = {k: secure_values.normalise(k, v) for k, v in body.fields.items()}
    problems = {k: m for k, v in cleaned.items() if (m := secure_values.validate(k, v))}
    if problems:   # messages never echo the value
        raise HTTPException(422, "; ".join(f"{k}: {m}" for k, m in sorted(problems.items())))
    merged = {k: v for k, v in {**case["secure"], **cleaned}.items() if v}   # empty value = remove
    clickhouse.update_case(case_id, secure=merged)
    return {"ok": True, "secure_fields_set": sorted(merged), "masked": _masked(merged),
            "added_to_pdf": True,
            "message": "Added to your official form. Download the filled PDF in the next step."}


def _masked(secure: dict) -> dict[str, str]:
    return {k: secure_values.mask(v) for k, v in sorted(secure.items())}


@router.get("/cases/{case_id}", response_model=CasePage)
def case_page(case_id: str, authorization: str | None = Header(None)) -> CasePage:
    if not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    case = _case(case_id)
    form_id = case.get("form_id")
    has_form = forms.is_fillable(form_id)
    return CasePage(
        case_id=case_id,
        situation=Situation(**case["situation"]),
        checklist=[ChecklistItem(**i) for i in case["checklist"]],
        preview=_preview(case) if (has_form and case["form"]) else None,
        secure_fields_set=sorted(case["secure"]),
        secure_masked=_masked(case["secure"]),
        reminders=case["reminders"],
        history=case.get("history", []),
        updated_at=case["updated_at"],
        form_id=form_id if has_form else None,
        progress=cases.progress(case).model_dump(),
    )


@router.patch("/cases/{case_id}/timeline", response_model=CasePage)
def case_timeline(case_id: str, body: TimelineIn, authorization: str | None = Header(None)) -> CasePage:
    """The person's time frame: arrival day -> real dates for the steps that depend on it + SMS reminders."""
    if not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    case = _case(case_id)
    today = datetime.now(timezone.utc).date()
    lang = case["situation"].get("language") or "en"
    if body.birth_date:            # newborn: the dates follow from the child's birthday
        try:
            birth = date.fromisoformat(body.birth_date)
        except ValueError as e:
            raise HTTPException(422, "pick the child's birthday") from e
        if not today - timedelta(days=366) <= birth <= today + timedelta(days=300):
            raise HTTPException(422, "pick a birthday within the last year (or the expected one)")
        situation = {**case["situation"], "birth_date": birth.isoformat()}
        checklist = timeline.retime_birth(case["checklist"], birth, lang)
    else:
        try:
            arrival = timeline.parse_arrival(body.move_in_date, today)
        except ValueError as e:
            raise HTTPException(422, "pick a date between a year ago and three years from now") from e
        situation = {**case["situation"], "move_in_date": arrival.isoformat() if arrival else None}
        checklist = timeline.retime(case["checklist"], arrival, today, lang)
    reminders = timeline.plan_reminders(checklist, case.get("reminders", []), datetime.now(timezone.utc))
    clickhouse.update_case(case_id, situation=situation, checklist=checklist, reminders=reminders)
    return case_page(case_id, authorization)


@router.get("/cases/{case_id}/history", response_model=HistoryResponse)
def case_history(case_id: str, authorization: str | None = Header(None)) -> HistoryResponse:
    """The case's conversation (step chat and case page share it), so it survives new tabs and devices.
    Protected like the case page: the case token from the SMS verification."""
    if not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    return HistoryResponse(case_id=case_id, history=_case(case_id).get("history", [])[-HISTORY_KEEP:])


HISTORY_KEEP = 80        # messages returned to the UI
HISTORY_PROMPT = 6       # earlier messages given to the follow-up answer


@router.post("/cases/{case_id}/followup", response_model=FollowUpResponse)
def followup(case_id: str, body: FollowUpRequest, authorization: str | None = Header(None)) -> FollowUpResponse:
    asked_at = datetime.now(timezone.utc).isoformat()
    case = _case(case_id)
    # Same rule as /form and /pdf: once a phone is bound, the case (its form data, its history) needs the token.
    # Without it, anyone holding the case id could read the form back through the answer or change it.
    if case.get("phone") and not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    earlier = [m for m in case.get("history") or [] if isinstance(m, dict)][-HISTORY_PROMPT:]
    result = agent.handle_followup(case, body.message, body.context, history=earlier)
    ctx = (body.context or None) and body.context[:200]
    history = [
        {"role": "user", "text": body.message, "timestamp": asked_at, "context": ctx},
        {"role": "assistant", "text": result.answer, "timestamp": datetime.now(timezone.utc).isoformat(),
         "context": ctx},
    ]
    case = _case(case_id)
    form_id = case.get("form_id")
    form_data = {}
    if form_id and form_id != "not-supported":
        try:
            form_data = gemini.map_fields(body.message, form_id)
        except Exception as e:
            log.warning("map_fields failed for case %s: %s", case_id, type(e).__name__)

    try:
        if form_data:
            known = {f.key for f in forms.load_schema(form_id).fields}
            merged = {**case.get("form", {}), **{k: v for k, v in form_data.items() if k in known}}
            clickhouse.update_case(case_id, append_history=history, form={k: v for k, v in merged.items() if v})
        else:
            clickhouse.update_case(case_id, append_history=history)
    except Exception as e:  # history is best effort: the user still gets the answer
        log.warning("could not store follow-up history for case %s: %s", case_id, type(e).__name__)
    return result


@router.post("/voice/stt", response_model=VoiceSTTResponse)
async def voice_stt(request: Request) -> VoiceSTTResponse:
    _require_flag("voice", "Voice input")
    audio = await request.body()
    if len(audio) > 10 * 1024 * 1024:
        raise HTTPException(413, "Recording too long (max ~1 minute).")
    try:
        text = gradium.stt(audio, request.headers.get("content-type", "audio/wav"))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        # GradiumUnavailable messages are ours (mode / status code, no upstream text); anything else stays in the log
        detail = str(e) if isinstance(e, gradium.GradiumUnavailable) else "error"
        log.warning("Gradium STT failed: %s", e)
        raise HTTPException(503, f"Gradium STT is not available right now ({detail})") from e
    return VoiceSTTResponse(text=text)


@router.post("/voice/tts")
def voice_tts(body: VoiceTTSRequest) -> Response:
    _require_flag("voice", "Read aloud")
    try:
        audio = gradium.tts(body.text, body.language)
    except Exception as e:
        # GradiumUnavailable messages are ours (mode / status code, no upstream text); anything else stays in the log
        detail = str(e) if isinstance(e, gradium.GradiumUnavailable) else "error"
        log.warning("Gradium TTS failed: %s", e)
        raise HTTPException(503, f"Gradium TTS is not available right now ({detail})") from e
    return Response(audio, media_type="audio/wav")


@router.get("/insights", response_model=InsightsMetrics)
def insights() -> InsightsMetrics:
    data = clickhouse.get_insights()
    return InsightsMetrics(**data)


def _admin_ok(authorization: str) -> bool:
    expected = os.environ.get("ADMIN_TOKEN", "")
    given = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
    return len(expected) >= 16 and bool(given) and hmac.compare_digest(given.encode(), expected.encode())


@router.post("/admin/case-types/test")
def case_type_test(req: CaseTypeTest, authorization: str = Header("")) -> dict:
    """Admin dashboard "Test" button (admin/server.py proxies it with Bearer ADMIN_TOKEN): runs understand + clarify
    for an example question and reports which case type was chosen. Never creates a case or an answer."""
    if not _admin_ok(authorization):
        raise HTTPException(401, "admin token required")
    from app import case_types as ct
    token = None
    if req.case_types is not None:
        try:
            types = ct.validate_all(req.case_types, set(filler.library()), set(official_domains()))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        token = live_config.case_types_override.set(types)
    try:
        t0 = time.monotonic()
        situation = gemini.understand(req.message.strip(), today=date.today(), timeout=10.0)
        qs, _, _ = agent.clarify_questions(req.message.strip())
        t = live_config.case_type(situation.case_type)
        own = bool(t and t["clarify_questions"] and (situation.language or "en")[:2] == "en")
        return {"case_type": situation.case_type, "name": t["names"]["en"] if t else None,
                "service": situation.service, "topic": situation.topic, "language": situation.language,
                "city": situation.to_city or situation.current_city, "parts": situation.parts,
                "gemini": gemini.mode(), "ms": int((time.monotonic() - t0) * 1000),
                "clarify_source": "case type" if own else "generic (Gemini)",
                "questions": [{"id": i, "question": q, "options": list(o)} for i, q, o in qs]}
    finally:
        if token is not None:
            live_config.case_types_override.reset(token)
