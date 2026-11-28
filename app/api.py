"""HTTP API. Every endpoint here is listed in docs/ARCHITECTURE.md "Contracts"."""

import logging
import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app import agent, auth, config, forms
from app.forms import filler
from app.forms import preview as fp
from app.integrations import clickhouse, gemini, gradium, vonage
from app.models import (
    AskRequest,
    AskResponse,
    CasePage,
    ChecklistItem,
    FollowUpRequest,
    FollowUpResponse,
    FormPreview,
    FormSchema,
    FormSubmit,
    FunnelMetrics,
    HealthResponse,
    NextStep,
    OfficialDocument,
    Situation,
    Source,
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
CASE_WRITE_RETRIES = 10
DRAIN_FILE = os.environ.get("DRAIN_FILE", "/tmp/bureaucat-draining")


def _case(case_id: str) -> dict:
    case = clickhouse.get_case(case_id)
    # The case is written right after the answer is sent: if the next click is faster, wait for it briefly.
    for _ in range(CASE_WRITE_RETRIES if case is None and clickhouse.mode() == "live" else 0):
        time.sleep(0.5)
        case = clickhouse.get_case(case_id)
        if case is not None:
            break
    if case is None:
        raise HTTPException(404, "case not found")
    return case


def _token(authorization: str | None) -> str | None:
    return authorization.removeprefix("Bearer ").strip() if authorization else None


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        integrations={**agent.integration_modes(), "vonage": vonage.mode()},
        config=config.readiness(),
        gemini_model=gemini.MODEL,
    )


@router.get("/ready")
def ready() -> JSONResponse:
    """Load-balancer readiness (Caddy active health check). 409 while draining for a blue/green deploy,
    so Caddy moves traffic away before the container stops (4xx on purpose: it is expected, not an error)."""
    if os.path.exists(DRAIN_FILE):
        return JSONResponse({"ready": False, "detail": "draining for deploy"}, status_code=409)
    return JSONResponse({"ready": True})


@router.get("/metrics/funnel", response_model=FunnelMetrics)
def funnel_metrics() -> FunnelMetrics:
    metrics = clickhouse.get_funnel_metrics()
    return FunnelMetrics(**metrics)


@router.post("/ask", response_model=AskResponse)
def ask(req: AskRequest, background: BackgroundTasks) -> AskResponse:
    # MissingKey -> 503 via the handler in app/main.py. The case is written to ClickHouse after the response.
    return agent.ask(req, defer=background.add_task)


@router.post("/ask/stream")
def ask_stream(req: AskRequest):
    """Same as /ask, but streams the agent's steps as server-sent events, then the final result."""
    import json as _json
    import queue
    import threading

    from fastapi.responses import StreamingResponse

    q: queue.Queue = queue.Queue()

    deferred: list = []

    def run():
        try:
            res = agent.ask(req, progress=lambda kind, text: q.put({"type": "step", "kind": kind, "text": text}),
                            on_item=lambda item: q.put({"type": "item", "data": item.model_dump()}),
                            defer=deferred.append)
            q.put({"type": "result", "data": res.model_dump()})
        except HTTPException as e:
            q.put({"type": "error", "status": e.status_code, "detail": str(e.detail)})
        except Exception as e:  # noqa: BLE001 - surfaced to the UI, logged by the middleware
            logging.getLogger(__name__).exception("ask stream failed")
            q.put({"type": "error", "status": 500, "detail": str(e)[:300]})
        finally:
            q.put(None)
            for fn in deferred:     # case write after the answer is out (never blocks it)
                fn()

    threading.Thread(target=run, daemon=True).start()

    def events():
        while True:
            item = q.get()
            if item is None:
                return
            yield f"data: {_json.dumps(item, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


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
        meta = filler.get(fid).meta
        url = f"/api/cases/{case['case_id']}/pdf" + ("" if fid == form_id else f"?doc={fid}")
        out.append(OfficialDocument(
            form_id=fid, title=f"{meta['title_en']} ({meta['city']})", title_de=meta["title_de"],
            audience="landlord" if meta["service"] == "wohnungsgeber" else "you", pdf_url=url,
            source_url=meta["source_url"], source_domain=forms.source_domain(fid), stand=meta.get("stand"),
            label=forms.official_label(fid), thumbnail_url=f"/api/forms/{fid}/thumbnail.png"))
    return out


def _appointment(form_id: str) -> str:
    """Berlin has a central booking page; other cities get their official portal (no invented deep links)."""
    if form_id not in filler.library() or filler.get(form_id).meta["city_key"] == "berlin":
        return APPOINTMENT_URL
    domains = agent.CITY_DOMAINS.get(agent.city_key(filler.get(form_id).meta["city"]), [])
    return f"https://{domains[0]}/" if domains else filler.get(form_id).meta["source_url"]


def _preview(case: dict) -> FormPreview:
    form_id = _require_supported_form(case)
    fields = fp.build_fields(form_id, case["form"], set(case["secure"]))
    as_of = forms.load_schema(form_id).as_of
    appointment_url = _appointment(form_id)
    src = (Source(title="Termin buchen – Service Berlin", url=APPOINTMENT_URL, as_of=as_of)
           if appointment_url == APPOINTMENT_URL else Source(title="Official city portal", url=appointment_url,
                                                              as_of=as_of))
    documents = _documents(case, form_id)
    steps = [
        NextStep(title="Review the form", detail="Check every field. We never submit anything for you."),
        NextStep(title="Enter passport/ID number on the secure page",
                 detail="Unlocked by an SMS code; this number never goes to the AI."),
        NextStep(title="Book a Bürgeramt appointment", detail="Or call 115.", url=appointment_url, source=src),
        NextStep(title="Bring passport/ID, the signed form and the landlord confirmation",
                 detail="Sign the form by hand. ID numbers and religion stay blank in the PDF: write them in by hand."),
    ]
    if any(d.audience == "landlord" for d in documents):
        steps.insert(1, NextStep(title="Give the landlord confirmation to your landlord",
                                 detail="We pre-filled the official form; your landlord checks, completes "
                                        "and signs it."))
    return FormPreview(case_id=case["case_id"], form_id=form_id, fields=fields,
                       missing=fp.missing_required(form_id, fields),
                       pdf_url=f"/api/cases/{case['case_id']}/pdf", appointment_url=appointment_url,
                       next_steps=steps, documents=documents)


@router.post("/cases/{case_id}/form", response_model=FormPreview)
def submit_form(case_id: str, body: FormSubmit, authorization: str | None = Header(None)) -> FormPreview:
    case = _case(case_id)
    if case.get("phone") and not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    form_id = _require_supported_form(case)
    leaked = set(body.fields) & forms.sensitive_keys(form_id)
    if leaked:
        raise HTTPException(422, f"sensitive fields must use the secure page: {sorted(leaked)}")
    known = {f.key for f in forms.load_schema(form_id).fields}
    merged = {**case["form"], **{k: v for k, v in body.fields.items() if k in known}}
    case = clickhouse.update_case(case_id, form={k: v for k, v in merged.items() if v})
    return _preview(case)


@router.get("/cases/{case_id}/pdf")
def pdf(case_id: str, doc: str | None = None, authorization: str | None = Header(None)) -> Response:
    """The case's official PDF, filled. `doc` picks a second document of the case (e.g. the landlord confirmation)."""
    case = _case(case_id)
    if case.get("phone") and not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    form_id = _require_supported_form(case)
    if doc and doc != form_id:
        if doc not in forms.documents_for(form_id, case["form"]):
            raise HTTPException(404, "no such document for this case")
        form_id = doc
    try:
        data = fp.render_pdf(form_id, case["form"])
    except filler.FormIntegrityError as e:
        log.error("official form integrity check failed: %s", e)
        raise HTTPException(503, "the official form file failed its integrity check; please try again later") from e
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{form_id}-{case_id}.pdf"'})


@router.post("/verify/start", response_model=VerifyStartResponse)
def verify_start(body: VerifyStart) -> VerifyStartResponse:
    case = _case(body.case_id)
    if case.get("phone") and case["phone"] != body.phone:
        raise HTTPException(409, "this case is already bound to another phone number")
    request_id = vonage.start_verify(body.phone)
    clickhouse.update_case(body.case_id, phone=body.phone, verify_request=request_id)
    mode = "stub (fallback)" if request_id.startswith("stub-") else vonage.mode()
    return VerifyStartResponse(request_id=request_id, mode=mode)


@router.post("/verify/check", response_model=VerifyCheckResponse)
def verify_check(body: VerifyCheck) -> VerifyCheckResponse:
    if not vonage.check_verify(body.request_id, body.code):
        return VerifyCheckResponse(verified=False)
    case_id = clickhouse.find_by_verify_request(body.request_id)
    if case_id is None:
        return VerifyCheckResponse(verified=False)
    clickhouse.update_case(case_id, phone_verified=True)
    return VerifyCheckResponse(verified=True, token=auth.issue(case_id))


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
    clickhouse.update_case(case_id, secure={**case["secure"], **body.fields})
    return {"ok": True, "secure_fields_set": sorted({**case["secure"], **body.fields})}


@router.get("/cases/{case_id}", response_model=CasePage)
def case_page(case_id: str, authorization: str | None = Header(None)) -> CasePage:
    if not auth.valid(case_id, _token(authorization)):
        raise HTTPException(401, "verify by SMS code first")
    case = _case(case_id)
    form_id = case.get("form_id")
    has_form = forms.is_fillable(form_id)
    return CasePage(case_id=case_id, situation=Situation(**case["situation"]),
                    checklist=[ChecklistItem(**i) for i in case["checklist"]],
                    preview=_preview(case) if (has_form and case["form"]) else None,
                    secure_fields_set=sorted(case["secure"]), reminders=case["reminders"],
                    history=case.get("history", []),
                    updated_at=case["updated_at"])


@router.post("/cases/{case_id}/followup", response_model=FollowUpResponse)
def followup(case_id: str, body: FollowUpRequest) -> FollowUpResponse:
    asked_at = datetime.now(timezone.utc).isoformat()
    result = agent.handle_followup(_case(case_id), body.message)
    history = [{"role": "user", "text": body.message, "timestamp": asked_at},
               {"role": "assistant", "text": result.answer,
                "timestamp": datetime.now(timezone.utc).isoformat()}]
    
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
    audio = await request.body()
    try:
        text = gradium.stt(audio)
    except Exception as e:
        msg = f"Gradium STT is not available: {e}" if str(e) else "Gradium STT is not available"
        raise HTTPException(503, msg) from e
    return VoiceSTTResponse(text=text)


@router.post("/voice/tts")
def voice_tts(body: VoiceTTSRequest) -> Response:
    try:
        audio = gradium.tts(body.text)
    except Exception as e:
        msg = f"Gradium TTS is not available: {e}" if str(e) else "Gradium TTS is not available"
        raise HTTPException(503, msg) from e
    return Response(audio, media_type="audio/wav")
