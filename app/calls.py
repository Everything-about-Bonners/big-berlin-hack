""""Call the Amt for me": the agent phones an office (only allowlisted numbers) in German while the user follows a
translated live transcript. Owner: lane:core (API + bridge) + lane:experience (web/call.js).

Flow (docs/ARCHITECTURE.md "Call the Amt"):
  POST /api/calls            user confirms goal/facts/dates -> Vonage Voice creates the call, NCCO connect -> our WS
  WS   /api/calls/ws/{id}    Vonage <-> bridge: caller audio -> Gradium STT (streaming, VAD end of turn) -> Gemini
                             (next German sentence + translations) -> Gradium TTS (streaming pcm_16000) -> Vonage
  GET  /api/calls/{id}       live view: status, timer, transcript (German + UI language)   [X-Call-Token]
  POST /api/calls/{id}/hangup                                                              [X-Call-Token]
  POST /api/calls/{id}/confirm   user-confirmed outcome -> appointment in the case (+ SMS)  [X-Call-Token]
  POST /api/calls/vonage/events  Vonage call status webhook;  GET/POST /api/calls/vonage/answer (fallback NCCO)

State lives in the shared store (Redis), so the bridge, the live view and the webhook may run in different workers.
Keys: call:{id} (written by start, then only by the bridge), callst:{id} (webhook status), callhup:{id} (hang-up
request), calluuid:{uuid} -> id. No audio is stored; the transcript is stored with the case like the chat."""

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import auth, call_audio, call_brain, call_policy, live_config, metrics, store
from app.config import env
from app.guard import client_ip
from app.integrations import clickhouse, gradium, gradium_stream, vonage, vonage_voice
from app.models import CASE_ID

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/calls")

REC_TTL_S = 6 * 3600
VAD_END = 0.6                 # Gradium inactivity probability (2 s horizon) that ends the clerk's turn ...
VAD_STEPS = 2                 # ... on this many 80 ms steps in a row (one high step mid-sentence is a pause)
FLUSH_WAIT_S = 1.2            # max wait for the STT's last words after the end of a turn
FIRST_WAIT_S = 3.0            # the clerk usually speaks first ("Bürgeramt, guten Tag"); else we start
FIRST_WAIT_MAX_S = 9.0        # ... but while they are still talking we keep waiting up to this long
SILENCE_PROMPT_S = 14.0       # no answer for this long: ask once whether they are still there
SILENCE_END_S = 30.0
NOISE_TRACK = 2.0             # packets below 2x the floor update the noise floor estimate
NOISE_MARGIN = 3.0            # voice = 3x louder than the line's own hiss (and above VOICE_RMS)
VOICE_RMS = 600               # 16-bit RMS above which a 20 ms packet counts as voice (phone line)
MERGE_WAIT_S = 15.0           # max wait for the rest of a sentence the clerk paused in (while they keep talking)
MERGE_LOUD_FRAMES = 25        # >= 500 ms of voice after their turn may be more speech (STT words lag ~1 s); the VAD
                              # fires ~0.3 s before the last syllable ends, so a shorter tail is the same word ...
MERGE_NO_WORDS_S = 1.2        # ... but if no recognised word follows within this, it was line noise/echo: answer
BARGE_IN_WORDS = 2            # the clerk talks over us: stop our audio after this many recognised words
CALL_LANGS = ("en", "de", "uk", "ar", "ru", "tr", "es", "fr")
DEBUG = bool(env("CALL_DEBUG"))   # timing trace on stdout (no transcript text, no numbers)
TERMINAL = {"completed", "failed", "rejected", "busy", "unanswered", "timeout", "cancelled"}

# Seams for tests (fake STT/TTS/brain/Vonage); production uses the real modules.
STT_FACTORY = gradium_stream.STT
TTS = gradium_stream.tts_stream
BRAIN = call_brain


# ---------------------------------------------------------------- models

class CallStart(BaseModel):
    case_id: str = Field(pattern=CASE_ID)
    number_index: int = Field(0, ge=0, le=20)
    name: str = Field(min_length=1, max_length=80)
    goal: str = Field(min_length=3, max_length=300)
    preferred_dates: str = Field("", max_length=200)
    notes: str = Field("", max_length=600)
    needs: str = Field("", max_length=300)
    language: str = Field("en", max_length=5)
    consent: bool = False


class CallOutcome(BaseModel):
    result: str = Field("none", max_length=20)
    date: str = Field("", max_length=10)
    time: str = Field("", max_length=5)
    place: str = Field("", max_length=200)
    reference: str = Field("", max_length=80)
    bring: list[str] = Field(default_factory=list, max_length=10)
    summary: str = Field("", max_length=500)


# ---------------------------------------------------------------- helpers

def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def enabled() -> bool:
    return live_config.flag("call_amt")


def availability() -> dict:
    """What the UI needs to show the button: only when the flag is on AND calling is fully configured."""
    missing = vonage_voice.missing()
    if gradium.mode() != "live":
        missing.append("GRADIUM_API_KEY")
    if not env("PUBLIC_BASE_URL"):
        missing.append("PUBLIC_BASE_URL")
    ok = enabled() and not missing
    return {"available": ok, "flag": enabled(), "configured": not missing,
            "numbers": call_policy.number_choices() if ok else [], "max_s": call_policy.MAX_CALL_S}


def _rec(call_id: str) -> dict:
    rec = store.get(f"call:{call_id}")
    if not isinstance(rec, dict):
        raise HTTPException(404, "call not found")
    return rec


def _check_view(rec: dict, token: str | None) -> None:
    if not token or not hmac.compare_digest(rec.get("view_hash", ""), _sha(token)):
        raise HTTPException(403, "not your call")


def _save(rec: dict) -> None:
    store.put(f"call:{rec['id']}", rec, REC_TTL_S)


def view(rec: dict) -> dict:
    """The live view (never the number, never the keys)."""
    st = store.get(f"callst:{rec['id']}") or {}
    status = rec.get("status", "dialing")
    if status in ("dialing", "ringing") and st.get("status"):
        vs = st["status"]
        status = "ended" if vs in TERMINAL else ("ringing" if vs in ("started", "ringing") else
                                                  "connecting" if vs == "answered" else status)
        if status == "ended" and not rec.get("end_reason"):
            rec = {**rec, "end_reason": {"busy": "busy", "unanswered": "no answer", "timeout": "no answer",
                                         "rejected": "rejected", "failed": "failed"}.get(vs, vs)}
    now = time.time()
    started = rec.get("answered_at")
    elapsed = int((rec.get("ended_at") or now) - started) if started else 0
    return {"call_id": rec["id"], "status": status, "to": rec.get("to_label"), "elapsed_s": max(0, elapsed),
            "max_s": call_policy.MAX_CALL_S, "transcript": rec.get("transcript", []),
            "end_reason": rec.get("end_reason") or "", "outcome": rec.get("outcome"),
            "outcome_confirmed": bool(rec.get("confirmed")), "latency_ms": rec.get("latency_ms", []),
            "language": rec.get("lang", "en")}


def build_facts(body: CallStart, case: dict) -> dict:
    sit = case.get("situation") or {}
    return call_policy.safe_facts({
        "name": body.name, "goal": body.goal, "service": sit.get("topic") or sit.get("service"),
        "city": sit.get("to_city") or sit.get("current_city"), "from_city": sit.get("from_city"),
        "move_in_date": sit.get("move_in_date"), "preferred_dates": body.preferred_dates, "needs": body.needs,
        "notes": body.notes,
    })


# ---------------------------------------------------------------- HTTP endpoints

@router.get("/config")
def call_config() -> JSONResponse:
    return JSONResponse(availability(), headers={"Cache-Control": "no-cache"})


class AdminTestCall(BaseModel):
    number_index: int = Field(0, ge=0, le=20)
    name: str = Field("Alex Muster", min_length=1, max_length=80)
    goal: str = Field("Einen Termin für die Anmeldung (Wohnsitz) im Bürgeramt vereinbaren", max_length=300)
    preferred_dates: str = Field("nächste Woche vormittags", max_length=200)
    city: str = Field("Berlin", max_length=80)
    language: str = Field("en", max_length=5)


def _configured_or_503() -> None:
    a = availability()
    if not a["configured"]:
        raise HTTPException(503, "Calling is not set up on this server.", headers={"X-Planned-Unavailable": "1"})


@router.post("/admin-test")
def admin_test_call(body: AdminTestCall, request: Request, authorization: str = Header("")) -> dict:
    """The first real end-to-end test call while the public flag is still OFF: admin token only, same allowlist,
    limits and safety rules, no case (the transcript is only kept in the call record)."""
    from app.api import _admin_ok
    if not _admin_ok(authorization):
        raise HTTPException(401, "admin token required")
    _configured_or_503()
    facts = call_policy.safe_facts({"name": body.name, "goal": body.goal, "city": body.city,
                                    "preferred_dates": body.preferred_dates})
    return _dial(request, "admin-test", body.number_index, facts, body.language)


@router.post("")
def start_call(body: CallStart, request: Request, authorization: str | None = Header(None)) -> dict:
    if not enabled():
        raise HTTPException(503, "Calling is turned off right now.", headers={"X-Planned-Unavailable": "1"})
    av = availability()
    if not av["available"]:
        raise HTTPException(503, "Calling is not set up on this server.", headers={"X-Planned-Unavailable": "1"})
    if not body.consent:
        raise HTTPException(400, "Please confirm that the assistant may call for you.")
    case = clickhouse.get_case(body.case_id)
    if case is None or case.get("deleted"):
        raise HTTPException(404, "case not found")
    token = authorization.removeprefix("Bearer ").strip() if authorization else None
    full = auth.valid(body.case_id, token)
    if not full and not auth.valid_owner(body.case_id, token):
        raise HTTPException(401, "not your case")
    if not full and case.get("phone"):       # same rule as /state, /form, /pdf: a phone-bound case needs the SMS token
        raise HTTPException(401, "verify by SMS code first")
    lang = body.language[:2] if body.language[:2] in CALL_LANGS else "en"
    return _dial(request, body.case_id, body.number_index, build_facts(body, case), lang)


def _dial(request: Request, case_id: str, number_index: int, facts: dict, lang: str) -> dict:
    number = call_policy.number_at(number_index)
    if not number or not call_policy.is_allowed(number):
        raise HTTPException(403, "This number is not on the call allowlist.")
    lang = lang[:2] if lang[:2] in CALL_LANGS else "en"
    ip = client_ip(request.scope) or "internal"
    call_id = secrets.token_urlsafe(12)
    reason = call_policy.take_slot(ip, call_id)
    if reason:
        raise HTTPException(429, reason)
    view_token, ws_key = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    rec = {"id": call_id, "case_id": case_id, "status": "dialing", "created_at": time.time(),
           "view_hash": _sha(view_token), "ws_hash": _sha(ws_key), "to_label": call_policy.mask(number),
           "facts": facts, "lang": lang, "transcript": [], "latency_ms": []}
    _save(rec)
    base = env("PUBLIC_BASE_URL").rstrip("/")
    ws_uri = re.sub(r"^http", "ws", base) + f"/api/calls/ws/{call_id}?k={ws_key}"
    try:
        uuid = vonage_voice.create_call(number, ws_uri, f"{base}/api/calls/vonage/events", call_id,
                                        call_policy.MAX_CALL_S)
    except vonage_voice.VoiceError as e:
        call_policy.release_slot(call_id)
        rec.update(status="ended", end_reason="failed", error=str(e))
        _save(rec)
        raise HTTPException(502, f"The call could not start: {e}") from e
    rec["uuid"] = uuid
    store.put(f"calluuid:{uuid}", call_id, REC_TTL_S)
    _save(rec)
    metrics.inc("bbh_calls_total", event="started")
    log.info("call %s started for case %s", call_id, case_id)
    return {"call_id": call_id, "view_token": view_token, "to": rec["to_label"], "max_s": call_policy.MAX_CALL_S}


@router.get("/{call_id}")
def call_view(call_id: str, x_call_token: str | None = Header(None)) -> JSONResponse:
    rec = _rec(call_id)
    _check_view(rec, x_call_token)
    return JSONResponse(view(rec), headers={"Cache-Control": "no-store"})


@router.post("/{call_id}/hangup")
def call_hangup(call_id: str, x_call_token: str | None = Header(None)) -> dict:
    rec = _rec(call_id)
    _check_view(rec, x_call_token)
    store.put(f"callhup:{call_id}", True, 600)       # the bridge sees it within half a second
    if rec.get("uuid") and rec.get("status") in ("dialing", "ringing"):   # not bridged yet: end the ringing leg
        vonage_voice.hangup(rec["uuid"])
    return {"ok": True}


@router.post("/{call_id}/confirm")
def call_confirm(call_id: str, body: CallOutcome, x_call_token: str | None = Header(None)) -> dict:
    """The user checked (and maybe corrected) the outcome: store it with the case; an appointment becomes a node on
    the path map and an SMS to the case's verified phone."""
    rec = _rec(call_id)
    _check_view(rec, x_call_token)
    if rec.get("status") != "ended":
        raise HTTPException(409, "the call is still running")
    outcome = BRAIN.clean_outcome(body.model_dump())
    appt = None
    sms = "no_phone"
    case = clickhouse.get_case(rec["case_id"]) or {}
    if outcome["result"] == "appointment":
        appt = {k: outcome[k] for k in ("date", "time", "place", "reference", "bring")}
        appt.update(source="call", call_id=call_id, confirmed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    calls = [c for c in (case.get("calls") or []) if c.get("id") != call_id]
    calls.append(_case_entry(rec, outcome, confirmed=True))
    changes: dict[str, Any] = {"calls": calls[-5:]}
    if appt:
        changes["appointment"] = appt
    try:
        clickhouse.update_case(rec["case_id"], **changes)
    except KeyError as e:
        raise HTTPException(404, "case not found") from e
    if appt and case.get("phone"):
        sms = "sent" if vonage.send_sms(case["phone"], sms_text(appt)) else "failed"
    rec.update(outcome=outcome, confirmed=True)
    _save(rec)
    return {"ok": True, "outcome": outcome, "appointment": appt, "sms": sms}


def sms_text(appt: dict) -> str:
    when = appt["date"] + (f" {appt['time']}" if appt.get("time") else "")
    parts = [f"BureauCat: Termin {when}"]
    if appt.get("place"):
        parts.append(appt["place"])
    if appt.get("reference"):
        parts.append(f"Ref. {appt['reference']}")
    if appt.get("bring"):
        parts.append("Mitbringen: " + ", ".join(appt["bring"][:5]))
    return ". ".join(parts)[:300]


def _case_entry(rec: dict, outcome: dict | None, confirmed: bool = False) -> dict:
    return {"id": rec["id"], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(rec.get("created_at", 0))),
            "to": rec.get("to_label"), "duration_s": int((rec.get("ended_at") or 0) - (rec.get("answered_at") or 0))
            if rec.get("answered_at") else 0, "end_reason": rec.get("end_reason", ""),
            "transcript": rec.get("transcript", [])[-60:], "outcome": outcome, "confirmed": confirmed}


@router.post("/vonage/events")
async def vonage_events(request: Request) -> dict:
    """Vonage call status webhook. Only known call uuids are used; the body is never logged (it has numbers)."""
    try:
        ev = await request.json()
    except ValueError:
        return {"ok": True}
    uuid, status = str(ev.get("uuid") or ""), str(ev.get("status") or "")
    call_id = store.get(f"calluuid:{uuid}") if uuid else None
    if call_id and status:
        await asyncio.to_thread(store.put, f"callst:{call_id}", {"status": status, "t": time.time()}, REC_TTL_S)
        if status in TERMINAL:
            rec = store.get(f"call:{call_id}") or {}
            if rec.get("status") in ("dialing", "ringing", None):   # never bridged: free the slot here
                call_policy.release_slot(call_id)
    return {"ok": True}


@router.api_route("/vonage/answer", methods=["GET", "POST"])
def vonage_answer() -> list:
    """Only used if a call reaches the Application without our inline NCCO (e.g. someone calls the number)."""
    return [{"action": "talk", "language": "de-DE",
             "text": "Hier ist BureauCat. Diese Nummer nimmt keine Anrufe entgegen. Auf Wiederhören."}]


# ---------------------------------------------------------------- the audio bridge

@router.websocket("/ws/{call_id}")
async def call_socket(ws: WebSocket, call_id: str, k: str = "") -> None:
    rec = await asyncio.to_thread(store.get, f"call:{call_id}")
    if not isinstance(rec, dict) or not k or not hmac.compare_digest(rec.get("ws_hash", ""), _sha(k)) \
            or rec.get("status") not in ("dialing", "ringing"):
        await ws.close(code=4403)
        return
    await ws.accept()
    metrics.stream_opened()     # a deploy waits for open calls (scripts/deploy.sh)
    try:
        await Bridge(ws, rec).run()
    finally:
        metrics.stream_closed()


def _dbg(*a) -> None:
    if DEBUG:
        print(f"[call {time.monotonic():.2f}]", *a, flush=True)


class Bridge:
    def __init__(self, ws: WebSocket, rec: dict):
        self.ws, self.rec = ws, rec
        self.facts, self.lang = rec["facts"], rec.get("lang", "en")
        self.stt = None
        self.turns: asyncio.Queue = asyncio.Queue()
        self.words: list[str] = []          # clerk words since the last turn
        self.heard_voice = False
        self.speech_end = 0.0               # when the clerk's current turn ended (VAD)
        self.last_voice = 0.0               # last loud packet from the line: the real end of the clerk's speech
        self.vad_high = 0
        self.loud_after_turn = 0            # loud 20 ms packets since we took their turn (more speech, or noise)
        self.greet_pcm: asyncio.Task | None = None
        self.noise_floor: float | None = None   # running estimate of the line's hiss (RMS)
        self.flush_id = 0
        self.flush_wait: asyncio.Task | None = None
        self.flushed = asyncio.Event()
        self.wrap_task: asyncio.Task | None = None
        self.speaking = False
        self.speak_words = 0                # clerk words while we speak (barge-in)
        self.playback = asyncio.Event()
        self.utt = 0
        self.ended = False
        self.end_reason = ""
        self.last_activity = time.monotonic()

    # ---- record
    async def save(self) -> None:
        await asyncio.to_thread(_save, self.rec)

    def add(self, who: str, de: str, tr: str = "", **extra) -> dict:
        t = int(time.time() - (self.rec.get("answered_at") or time.time()))
        entry = {"who": who, "de": de, "tr": tr, "t": t, **extra}
        self.rec["transcript"].append(entry)
        return entry

    def stop(self, reason: str) -> None:
        """End the call: wakes every wait (playback, next turn)."""
        self.end_reason = self.end_reason or reason
        self.ended = True
        self.playback.set()
        self.turns.put_nowait(("", 0.0))

    # ---- main
    async def run(self) -> None:
        self.rec.update(status="live", answered_at=time.time())
        await self.save()
        tasks: list[asyncio.Task] = []
        try:
            self.stt = STT_FACTORY("de")
            await self.stt.start()
            tasks = [asyncio.create_task(self.read_vonage()), asyncio.create_task(self.read_stt()),
                     asyncio.create_task(self.watch())]
            await self.converse()
            if self.wrap_task is not None:      # the 4-minute goodbye is still being said
                await self.wrap_task
        except (gradium_stream.StreamError, WebSocketDisconnect) as e:
            self.end_reason = self.end_reason or ("hung up" if isinstance(e, WebSocketDisconnect) else "error")
            log.warning("call %s bridge stopped: %s", self.rec["id"], type(e).__name__)
        except Exception:
            if self.ended:      # a send raced the hang-up: normal end
                log.info("call %s ended while sending", self.rec["id"])
            else:
                self.end_reason = self.end_reason or "error"
                log.exception("call %s bridge failed", self.rec["id"])
        finally:
            self.ended = True
            for t in tasks:
                t.cancel()
            if self.stt is not None:
                await self.stt.close()
            try:
                await self.ws.close(code=1000)
            except Exception:
                pass
            if self.rec.get("uuid"):
                await asyncio.to_thread(vonage_voice.hangup, self.rec["uuid"])
            await asyncio.shield(self.finish())     # runs to the end even if the socket task is cancelled

    async def finish(self) -> None:
        self.rec.update(status="ending", ended_at=time.time(), end_reason=self.end_reason or "completed")
        await self.save()
        call_policy.release_slot(self.rec["id"])
        outcome = await asyncio.to_thread(BRAIN.extract_outcome, self.rec["transcript"], self.lang)
        self.rec.update(status="ended", outcome=outcome)
        await self.save()
        if self.rec["case_id"] == "admin-test":
            return
        try:   # transcript with the case right away (confirmed=False until the user checks the outcome)
            case = await asyncio.to_thread(clickhouse.get_case, self.rec["case_id"]) or {}
            calls = [c for c in (case.get("calls") or []) if c.get("id") != self.rec["id"]]
            calls.append(_case_entry(self.rec, outcome))
            await asyncio.to_thread(lambda: clickhouse.update_case(self.rec["case_id"], calls=calls[-5:]))
        except Exception as e:
            log.warning("call transcript not stored with the case: %s", type(e).__name__)
        metrics.inc("bbh_calls_total", event=f"ended_{outcome.get('result', 'none')}")

    async def converse(self) -> None:
        # Warm start, while the clerk says hello: Gemini connections, the fixed disclosure already synthesised, the
        # opening request already written, so the first real turn is as fast as all later ones.
        greet = BRAIN.greeting(self.facts)
        await asyncio.to_thread(BRAIN.warm)
        self.greet_pcm = asyncio.create_task(self.synth(greet))
        opener = asyncio.create_task(asyncio.to_thread(
            BRAIN.next_turn, self.facts, [{"who": "agent", "de": greet}], self.lang))
        g_tr = asyncio.create_task(asyncio.to_thread(BRAIN.translate, greet, self.lang))
        # The clerk usually speaks first; otherwise we start after FIRST_WAIT_S.
        first = None
        t0 = time.monotonic()
        while first is None and time.monotonic() - t0 < FIRST_WAIT_MAX_S:
            try:
                first = await asyncio.wait_for(self.turns.get(), 0.25)
            except asyncio.TimeoutError:
                talking = self.heard_voice or self.words
                if time.monotonic() - t0 >= FIRST_WAIT_S and not talking:
                    break
        if first and not first[0]:      # ended while waiting
            return
        if first:
            self.later(self.add("clerk", first[0]), asyncio.to_thread(BRAIN.translate, first[0], self.lang))
        self.later(self.add("agent", greet), g_tr)        # translations never hold up the call
        ready = self.greet_pcm.done() and not self.greet_pcm.cancelled()
        pcm = self.greet_pcm.result() if ready else None
        if not ready:
            self.greet_pcm.cancel()         # not synthesised yet (the clerk answered at once): stream it instead
        await self.speak(greet, pcm=pcm)
        res = await opener
        self.add("agent", res["say"], res.get("say_translation", ""))
        await self.speak(res["say"])
        if res.get("done"):
            return await self.close_call("completed")
        prompted = False
        while not self.ended:
            try:
                text, timing = await asyncio.wait_for(self.turns.get(), 0.5)
            except asyncio.TimeoutError:
                if self.end_reason:
                    return
                idle = time.monotonic() - self.last_activity
                if not self.speaking and idle > SILENCE_END_S:
                    return await self.close_call("no answer", say=call_brain.GOODBYE)
                if not self.speaking and idle > SILENCE_PROMPT_S and not prompted:
                    prompted = True
                    self.add("agent", "Hallo, sind Sie noch da?", "")
                    await self.speak("Hallo, sind Sie noch da?")
                continue
            if not text:                 # sentinel: the call is ending
                return
            prompted = False
            entry = self.add("clerk", text)
            await self.save()
            merge_ms = 0
            while True:
                res = await asyncio.to_thread(BRAIN.next_turn, self.facts, self.rec["transcript"], self.lang)
                if self.ended or self.end_reason:
                    return
                # The clerk only paused ("Ich ... hätte Dienstag frei"): they kept talking while we were thinking.
                # Drop this reply, wait for the rest of their sentence and answer the whole thing. Only recognised
                # words count as "kept talking": loud audio alone (line noise, echo of our voice) waits at most
                # MERGE_NO_WORDS_S for a word.
                if not (self.words or self.loud_after_turn >= MERGE_LOUD_FRAMES):
                    break
                more, t_wait = None, time.monotonic()
                while more is None and time.monotonic() - t_wait < MERGE_WAIT_S:
                    try:
                        more, timing = await asyncio.wait_for(self.turns.get(), 0.3)
                    except asyncio.TimeoutError:
                        if not self.words and time.monotonic() - t_wait > MERGE_NO_WORDS_S:
                            break           # no further word: answer what we have
                merge_ms += int((time.monotonic() - t_wait) * 1000)
                if more is None:
                    self.loud_after_turn = 0
                    break
                if not more:
                    return
                entry["de"] = f"{entry['de']} {more}"
                self.rec["merged_turns"] = self.rec.get("merged_turns", 0) + 1
            t_llm = time.monotonic()
            entry["tr"] = res.get("clerk_translation", "")
            self.add("agent", res["say"], res.get("say_translation", ""))
            first_audio = await self.speak(res["say"])
            if first_audio:
                voice_end, vad_end, flushed = timing
                ms = lambda a, b: int((b - a) * 1000)   # noqa: E731
                self.rec["latency_ms"].append(ms(voice_end, first_audio))
                tm = {"vad": ms(voice_end, vad_end), "stt": ms(vad_end, flushed), "llm": res.get("llm_ms", 0),
                      "merge": merge_ms, "tts": ms(t_llm, first_audio), "model": res.get("model", "")}
                self.rec.setdefault("timing", []).append(tm)
                log.info("call %s turn %d timing %s total_ms=%d", self.rec["id"], len(self.rec["timing"]),
                         json.dumps(tm), self.rec["latency_ms"][-1])     # no text, no audio, no number
                await self.save()
            if res.get("done"):
                return await self.close_call("completed")

    async def close_call(self, reason: str, say: str | None = None) -> None:
        if say:
            self.add("agent", say, await asyncio.to_thread(BRAIN.translate, say, self.lang))
            await self.speak(say)
        await self.wait_playback()
        self.end_reason = reason

    # ---- speaking
    async def synth(self, text: str) -> bytes | None:
        """Whole utterance as PCM ahead of time (the fixed disclosure while the phone is answered)."""
        try:
            pcm = bytearray()
            async for chunk in TTS(text):
                pcm += chunk
            return bytes(pcm)
        except gradium_stream.StreamError as e:
            log.warning("TTS pre-synthesis failed: %s", e)
            return None

    def later(self, entry: dict, work) -> None:
        """Fill entry["tr"] when the translation arrives, without blocking the call."""
        async def run():
            try:
                entry["tr"] = await work
                await self.save()
            except Exception:
                pass
        asyncio.create_task(run())

    async def speak(self, text: str, pcm: bytes | None = None) -> float | None:
        """Stream TTS audio to Vonage as it is generated (Vonage buffers ~60 s). Returns when the first audio went
        out (monotonic seconds; None if nothing was sent). Playback end is signalled by a Vonage notify event."""
        if self.ended:
            return None
        await self.wait_playback()
        self.utt += 1
        _dbg("speak start utt", self.utt)
        self.speaking, self.speak_words = True, 0
        self.playback.clear()
        first = None
        rest = b""
        async def ready():          # pre-synthesised audio, else streamed from Gradium TTS
            yield pcm

        try:
            async for chunk in (ready() if pcm else TTS(text)):
                if self.ended or not self.speaking:     # hung up or barge-in
                    break
                data = rest + chunk
                cut = len(data) - len(data) % call_audio.FRAME_BYTES
                for f in call_audio.frames(data[:cut]):
                    await self.ws.send_bytes(f)
                rest = data[cut:]
                if first is None and cut:
                    first = time.monotonic()
            if rest and self.speaking and not self.ended:
                for f in call_audio.frames(rest):
                    await self.ws.send_bytes(f)
            if not self.ended:
                await self.ws.send_json({"action": "notify", "payload": {"utt": self.utt}})
        except gradium_stream.StreamError as e:
            log.warning("TTS failed: %s", e)
            self.speaking = False
            self.playback.set()
        await self.save()
        self.last_activity = time.monotonic()
        return first

    async def wait_playback(self, max_s: float = 30.0) -> None:
        if self.speaking:
            _dbg("wait playback utt", self.utt)
            try:
                await asyncio.wait_for(self.playback.wait(), max_s)
            except asyncio.TimeoutError:
                pass
            self.speaking = False
        self.last_activity = time.monotonic()

    # ---- listening
    async def read_vonage(self) -> None:
        while not self.ended:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                self.stop("hung up")
                return
            data = msg.get("bytes")
            if data:
                if self.is_voice(call_audio.rms(data)):
                    self.heard_voice = True
                    self.loud_after_turn += 1
                    self.last_voice = time.monotonic()
                await self.stt.send(data)
            elif msg.get("text"):
                await self.on_vonage_event(msg["text"])

    def is_voice(self, r: float) -> bool:
        """Loud enough to be speech: above VOICE_RMS AND clearly above this line's noise floor. Phone lines hiss;
        on the first real call the hiss alone looked like 'the clerk keeps talking' and held the reply back."""
        if self.noise_floor is None:
            self.noise_floor = r
        elif r < self.noise_floor * NOISE_TRACK:       # quiet packet: follow the floor (fast down, slow up)
            self.noise_floor += (r - self.noise_floor) * (0.2 if r < self.noise_floor else 0.02)
        return r > max(VOICE_RMS, self.noise_floor * NOISE_MARGIN)

    async def on_vonage_event(self, text: str) -> None:
        try:
            ev = json.loads(text)
        except ValueError:
            return
        e = ev.get("event")
        _dbg("vonage event", e, ev.get("payload"), "cur utt", self.utt)
        if e == "websocket:notify" and (ev.get("payload") or {}).get("utt") == self.utt:
            self.speaking = False
            self.playback.set()
            self.last_activity = time.monotonic()
        elif e == "websocket:cleared":
            self.playback.set()

    async def read_stt(self) -> None:
        try:
            await self._read_stt()
        except Exception as e:      # the recogniser died: we can no longer listen, so end the call politely
            log.warning("call %s STT stopped: %s", self.rec["id"], type(e).__name__)
            self.end_reason = self.end_reason or "error"
            self.turns.put_nowait(("", 0.0))

    async def _read_stt(self) -> None:
        async for kind, val in self.stt.events():
            if kind == "text":
                self.words.append(str(val))
                self.last_activity = time.monotonic()
                if self.speaking:
                    self.speak_words += 1
                    if self.speak_words >= BARGE_IN_WORDS:      # the clerk talks over us: stop our audio
                        self.speaking = False
                        self.rec["barge_ins"] = self.rec.get("barge_ins", 0) + 1
                        await self.ws.send_json({"action": "clear"})
                        self.playback.set()
                        for e in reversed(self.rec["transcript"]):
                            if e["who"] == "agent":
                                e["interrupted"] = True
                                break
            elif kind == "vad":
                self.vad_high = self.vad_high + 1 if val > VAD_END else 0
                if self.vad_high >= VAD_STEPS and (self.words or self.heard_voice) and self.flush_wait is None:
                    self.speech_end = time.monotonic()
                    self.flush_wait = asyncio.create_task(self.end_turn())
            elif kind == "flushed":
                if self.flush_wait is not None:
                    self.flushed.set()

    async def end_turn(self) -> None:
        """End of the clerk's turn: flush the recogniser so the last words arrive, then hand the text on."""
        self.flushed.clear()
        self.flush_id += 1
        try:
            await self.stt.flush(self.flush_id)
            await asyncio.wait_for(self.flushed.wait(), FLUSH_WAIT_S)
        except (asyncio.TimeoutError, Exception):
            pass
        text = " ".join(w.strip() for w in self.words if w.strip())
        self.words, self.heard_voice, self.loud_after_turn = [], False, 0
        _dbg("turn end words", len(text.split()), "speaking", self.speaking)
        if text:
            # timing: (end of voice on the line, VAD end of turn, STT flushed)
            self.turns.put_nowait((text, (self.last_voice or self.speech_end, self.speech_end, time.monotonic())))
        self.flush_wait = None

    async def watch(self) -> None:
        """Hang-up button and the 4-minute limit."""
        while not self.ended:
            await asyncio.sleep(0.5)
            if await asyncio.to_thread(store.get, f"callhup:{self.rec['id']}"):
                self.stop("hung up by you")       # run() closes the socket (code 1000) and hangs up
                return
            age = time.time() - self.rec["answered_at"]
            if age > call_policy.WRAP_UP_S and not self.rec.get("wrapping"):
                self.rec["wrapping"] = True
                self.wrap_task = asyncio.create_task(self.time_up())
            if age > call_policy.MAX_CALL_S:
                self.stop("time limit")
                return

    async def time_up(self) -> None:
        self.end_reason = "time limit"     # stops converse() after its current turn
        await self.wait_playback(10)
        self.add("agent", call_brain.TIME_UP, "")
        await self.speak(call_brain.TIME_UP)
        await self.wait_playback(12)
        self.stop("time limit")

