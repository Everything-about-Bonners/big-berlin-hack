""""Call the Amt for me" (app/calls.py): allowlist, limits, sensitive-field exclusion, NCCO/JWT, resampling, outcome
schema, flag off, and a loopback run of the audio bridge with a fake phone line, fake STT/TTS and a scripted brain."""

import asyncio
import base64
import json
import time

import pytest

from app import auth, call_audio, call_brain, call_policy, calls, live_config, store
from app.integrations import clickhouse, vonage_voice

NUM_A, NUM_B = "+4915112345678", "+4930111222333"


@pytest.fixture(scope="module")
def keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    return key, pem


@pytest.fixture
def no_call_env(monkeypatch):
    for k in ("VONAGE_APPLICATION_ID", "VONAGE_PRIVATE_KEY_B64", "VONAGE_VOICE_FROM", "CALL_ALLOWED_NUMBERS",
              "GRADIUM_API_KEY", "PUBLIC_BASE_URL"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def configured(monkeypatch, keypair, no_call_env, tmp_path):
    """Calling fully configured and the flag on; Vonage create/hangup are fakes that record what they got."""
    monkeypatch.setenv("VONAGE_APPLICATION_ID", "app-123")
    monkeypatch.setenv("VONAGE_PRIVATE_KEY_B64", base64.b64encode(keypair[1]).decode())
    monkeypatch.setenv("VONAGE_VOICE_FROM", "+4930999888777")
    monkeypatch.setenv("CALL_ALLOWED_NUMBERS", f"{NUM_A}, {NUM_B}")
    monkeypatch.setenv("GRADIUM_API_KEY", "test")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bc.example")
    flag_on(tmp_path)
    sent = []

    def fake_post(path, json=None, headers=None):
        sent.append({"path": path, "json": json, "headers": headers})

        class R:
            status_code = 201

            @staticmethod
            def json():
                return {"uuid": "uuid-1", "status": "started"}
        return R()

    class FakeHttp:
        post = staticmethod(fake_post)

        @staticmethod
        def put(*a, **k):
            class R:
                status_code = 204
            return R()

    monkeypatch.setattr(vonage_voice, "_http", lambda: FakeHttp)
    return sent


def flag_on(tmp_path, on=True):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"flags": {"call_amt": on}}))
    live_config.reset_cache()


def make_case(case_id="case-1", **extra):
    clickhouse.create_case({"situation": {"service": "anmeldung", "to_city": "Berlin", "from_city": "Bonn"},
                            "checklist": [], **extra}, case_id=case_id)
    return case_id, auth.issue_owner(case_id)


def start_body(**kw):
    b = {"case_id": "case-1", "number_index": 0, "name": "Alex Muster", "goal": "Book a Bürgeramt appointment",
         "preferred_dates": "next Tuesday morning", "notes": "", "language": "en", "consent": True}
    b.update(kw)
    return b


# ---------------------------------------------------------------- allowlist

def test_normalize_and_allowlist(monkeypatch):
    assert call_policy.normalize("+49 151 1234-5678") == NUM_A
    assert call_policy.normalize("0049 151 12345678") == NUM_A
    assert call_policy.normalize("030 123456") == ""            # not E.164
    monkeypatch.setenv("CALL_ALLOWED_NUMBERS", f"{NUM_A},junk,{NUM_A}, {NUM_B}")
    assert call_policy.allowed_numbers() == [NUM_A, NUM_B]
    assert call_policy.is_allowed("+49 151 12345678") and not call_policy.is_allowed("+4930115")
    assert call_policy.number_at(1) == NUM_B and call_policy.number_at(2) is None
    assert call_policy.mask(NUM_A) == "+49 ••• ••• 678"
    assert all(NUM_A not in c["label"] for c in call_policy.number_choices())


def test_empty_allowlist_disables_calling(configured, monkeypatch):
    monkeypatch.setenv("CALL_ALLOWED_NUMBERS", "")
    assert "CALL_ALLOWED_NUMBERS" in vonage_voice.missing()
    assert calls.availability()["available"] is False


def test_create_call_refuses_numbers_off_the_allowlist(configured):
    with pytest.raises(vonage_voice.VoiceError):
        vonage_voice.create_call("+4930115", "wss://x/ws", "https://x/ev", "c1", 240)
    assert configured == []      # nothing reached Vonage


def test_start_call_dials_only_the_chosen_allowlisted_number(configured, client):
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(number_index=1), headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["to"] == "+49 ••• ••• 333" and NUM_B not in r.text
    req = configured[0]
    assert req["path"] == "/v1/calls"
    assert req["json"]["to"] == [{"type": "phone", "number": NUM_B.lstrip("+")}]
    assert req["json"]["length_timer"] == call_policy.MAX_CALL_S
    ws = req["json"]["ncco"][0]["endpoint"][0]
    assert ws["uri"].startswith(f"wss://bc.example/api/calls/ws/{body['call_id']}?k=")
    assert ws["content-type"] == "audio/l16;rate=16000"
    # the browser can follow the call only with its view token
    assert client.get(f"/api/calls/{body['call_id']}").status_code == 403
    v = client.get(f"/api/calls/{body['call_id']}", headers={"X-Call-Token": body["view_token"]}).json()
    assert v["status"] == "dialing" and v["transcript"] == []


def test_start_call_rejections(configured, client):
    cid, tok = make_case()
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post("/api/calls", json=start_body(number_index=5), headers=h).status_code == 403
    assert client.post("/api/calls", json=start_body(consent=False), headers=h).status_code == 400
    bad = {"Authorization": "Bearer nope-nope-nope"}
    assert client.post("/api/calls", json=start_body(), headers=bad).status_code == 401
    assert client.post("/api/calls", json=start_body(case_id="missing"), headers=h).status_code == 404
    assert configured == []


# ---------------------------------------------------------------- flag off

def test_flag_is_off_by_default(no_call_env, client):
    assert live_config.flag("call_amt") is False
    assert client.get("/api/config").json()["flags"]["call_amt"] is False
    assert client.get("/api/calls/config").json()["available"] is False


def test_flag_off_blocks_calls_even_when_configured(configured, client, tmp_path):
    flag_on(tmp_path, False)
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(), headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 503
    assert client.get("/api/calls/config").json() == {"available": False, "flag": False, "configured": True,
                                                       "numbers": [], "max_s": 240}
    assert configured == []


def test_config_lists_masked_numbers_only(configured, client):
    c = client.get("/api/calls/config").json()
    assert c["available"] is True
    assert [n["label"] for n in c["numbers"]] == ["+49 ••• ••• 678", "+49 ••• ••• 333"]
    assert NUM_A not in json.dumps(c)


# ---------------------------------------------------------------- limits

def test_one_call_at_a_time_and_hourly_limits(configured, client, monkeypatch):
    cid, tok = make_case()
    h = {"Authorization": f"Bearer {tok}"}
    first = client.post("/api/calls", json=start_body(), headers=h)
    assert first.status_code == 200
    busy = client.post("/api/calls", json=start_body(), headers=h)
    assert busy.status_code == 429 and "Another call" in busy.json()["detail"]
    call_policy.release_slot(first.json()["call_id"])
    # per IP: 3 per hour (the test client counts as one IP)
    monkeypatch.setattr("app.calls.client_ip", lambda scope: "203.0.113.9")
    for _ in range(call_policy.MAX_CALLS_PER_IP_HOUR):
        r = client.post("/api/calls", json=start_body(), headers=h)
        assert r.status_code == 200, r.text
        call_policy.release_slot(r.json()["call_id"])
    r = client.post("/api/calls", json=start_body(), headers=h)
    assert r.status_code == 429 and "per hour" in r.json()["detail"]
    # overall: 5 per hour (1 + 3 so far, the 5th from another IP is still fine)
    monkeypatch.setattr("app.calls.client_ip", lambda scope: "198.51.100.7")
    r = client.post("/api/calls", json=start_body(), headers=h)
    assert r.status_code == 200, r.text
    call_policy.release_slot(r.json()["call_id"])
    r = client.post("/api/calls", json=start_body(), headers=h)
    assert r.status_code == 429 and f"{call_policy.MAX_CALLS_PER_HOUR} calls per hour" in r.json()["detail"]


def test_call_length_limits():
    assert call_policy.MAX_CALL_S == 240 and call_policy.WRAP_UP_S < call_policy.MAX_CALL_S
    n = vonage_voice.ncco("wss://x/ws/1?k=s", "1", call_policy.MAX_CALL_S)
    assert n[0]["limit"] == 240


# ---------------------------------------------------------------- sensitive values

SECRET_TEXT = ("My tax ID is 12 345 678 901, IBAN DE89 3704 0044 0532 0130 00, passport C01X00T47, "
               "I am römisch-katholisch. Steuer-ID: 98765432109")


def test_safe_facts_drop_sensitive_keys_and_values():
    f = call_policy.safe_facts({"name": "Alex", "tax_id": "12345678901", "iban": "DE89370400440532013000",
                                "passport_number": "C01X00T47", "religion": "katholisch", "notes": SECRET_TEXT,
                                "city": "Berlin"})
    assert set(f) == {"name", "notes", "city"}
    for bad in ("12 345 678 901", "DE89", "C01X00T47", "katholisch", "98765432109", "0532"):
        assert bad not in json.dumps(f, ensure_ascii=False)


def test_prompts_never_contain_sensitive_values():
    facts = {"name": "Alex", "notes": SECRET_TEXT, "iban": "DE89370400440532013000", "goal": "Anmeldung"}
    payload = json.dumps(call_brain.turn_payload(facts, [{"who": "clerk", "de": "Guten Tag"}], "en"),
                         ensure_ascii=False)
    for bad in ("12 345 678 901", "DE89", "C01X00T47", "katholisch", "98765432109"):
        assert bad not in payload
    assert "Alex" in payload and "Anmeldung" in payload


def test_start_call_stores_only_safe_facts(configured, client):
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(notes=SECRET_TEXT), headers={"Authorization": f"Bearer {tok}"})
    rec = store.get(f"call:{r.json()['call_id']}")
    assert "DE89" not in json.dumps(rec) and "katholisch" not in json.dumps(rec, ensure_ascii=False)
    assert rec["facts"]["city"] == "Berlin" and rec["facts"]["from_city"] == "Bonn"


def test_greeting_discloses_ai_and_principal():
    g = call_brain.greeting({"name": "Alex Muster"})
    assert "KI-Assistent" in g and "im Auftrag von Alex Muster" in g


# ---------------------------------------------------------------- NCCO, JWT

def test_ncco_and_jwt(keypair):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    n = vonage_voice.ncco("wss://h/api/calls/ws/abc?k=s", "abc", 240)
    assert n == [{"action": "connect", "limit": 240, "endpoint": [{
        "type": "websocket", "uri": "wss://h/api/calls/ws/abc?k=s", "content-type": "audio/l16;rate=16000",
        "headers": {"call_id": "abc"}}]}]
    tok = vonage_voice.jwt("app-1", keypair[1], ttl_s=300, now=1_800_000_000)
    h, c, s = tok.split(".")
    pad = lambda x: base64.urlsafe_b64decode(x + "=" * (-len(x) % 4))   # noqa: E731
    assert json.loads(pad(h)) == {"alg": "RS256", "typ": "JWT"}
    claims = json.loads(pad(c))
    assert claims["application_id"] == "app-1" and claims["exp"] - claims["iat"] == 300 and claims["jti"]
    keypair[0].public_key().verify(pad(s), f"{h}.{c}".encode(), padding.PKCS1v15(), hashes.SHA256())


# ---------------------------------------------------------------- audio

def test_resample_keeps_duration_and_pitch():
    src = call_audio.tone(440, 1.0, rate=48000)
    out = call_audio.resample(src, 48000, 16000)
    assert abs(call_audio.duration_s(out) - 1.0) < 0.01
    s = call_audio._samples(out)
    crossings = sum(1 for a, b in zip(s, s[1:], strict=False) if (a < 0) != (b < 0))
    assert 860 <= crossings <= 900            # 440 Hz -> ~880 zero crossings per second
    assert call_audio.resample(src, 16000, 16000) == src
    up = call_audio.resample(call_audio.tone(300, 0.5, rate=8000), 8000, 16000)
    assert abs(call_audio.duration_s(up) - 0.5) < 0.01


def test_frames_are_20ms_packets():
    f = call_audio.frames(bytes(1500))
    assert [len(x) for x in f] == [640, 640, 640]
    assert call_audio.rms(bytes(640)) == 0 and call_audio.rms(call_audio.tone(300, 0.02)) > calls.VOICE_RMS


# ---------------------------------------------------------------- outcome

def test_outcome_schema():
    o = call_brain.clean_outcome({"result": "appointment", "date": "2026-12-03", "time": "10:30",
                                  "place": "Bürgeramt Mitte, Raum 2", "reference": "A-77",
                                  "bring": ["Ausweis", "Wohnungsgeberbestätigung"] + ["x"] * 20,
                                  "summary": "Termin am Donnerstag. IBAN DE89 3704 0044 0532 0130 00"})
    assert o["result"] == "appointment" and o["date"] == "2026-12-03" and o["time"] == "10:30"
    assert len(o["bring"]) == 10 and "DE89" not in o["summary"]
    assert call_brain.clean_outcome({"result": "appointment", "date": "next Tuesday"})["result"] == "info"
    assert call_brain.clean_outcome({"result": "maybe", "time": "25h"}) == {**call_brain.NO_RESULT}
    assert call_brain.clean_outcome(None)["result"] == "none"
    assert call_brain.extract_outcome([{"who": "agent", "de": "Hallo"}])["result"] == "none"


def test_confirm_appointment_lands_in_case_and_sms(configured, client, monkeypatch):
    cid, owner = make_case(phone="+491700000000")
    h = {"Authorization": f"Bearer {owner}"}
    assert client.post("/api/calls", json=start_body(), headers=h).status_code == 401   # phone-bound: SMS token
    tok = auth.issue(cid)
    r = client.post("/api/calls", json=start_body(), headers={"Authorization": f"Bearer {tok}"}).json()
    vt = {"X-Call-Token": r["view_token"]}
    out = {"result": "appointment", "date": "2026-12-03", "time": "10:30", "place": "Bürgeramt Mitte",
           "reference": "A-77", "bring": ["Ausweis"], "summary": "Booked."}
    assert client.post(f"/api/calls/{r['call_id']}/confirm", json=out, headers=vt).status_code == 409   # still live
    rec = store.get(f"call:{r['call_id']}")
    rec.update(status="ended", answered_at=time.time() - 60, ended_at=time.time(),
               transcript=[{"who": "clerk", "de": "Bürgeramt", "tr": "Citizens office", "t": 0}])
    store.put(f"call:{r['call_id']}", rec, 600)
    sms = []
    monkeypatch.setattr("app.calls.vonage.send_sms", lambda phone, text: sms.append(text) or True)
    res = client.post(f"/api/calls/{r['call_id']}/confirm", json=out, headers=vt).json()
    assert res["sms"] == "sent" and "2026-12-03 10:30" in sms[0] and "A-77" in sms[0]
    case = clickhouse.get_case(cid)
    assert case["appointment"]["date"] == "2026-12-03" and case["appointment"]["source"] == "call"
    assert case["calls"][-1]["transcript"][0]["de"] == "Bürgeramt" and case["calls"][-1]["confirmed"]
    state = client.get(f"/api/cases/{cid}/state", headers={"Authorization": f"Bearer {tok}"}).json()
    assert state["appointment"]["time"] == "10:30" and state["calls"][-1]["id"] == r["call_id"]


def test_vonage_status_webhook_frees_slot_when_unanswered(configured, client):
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(), headers={"Authorization": f"Bearer {tok}"}).json()
    assert store.get("calls:active")
    client.post("/api/calls/vonage/events", json={"uuid": "uuid-1", "status": "unanswered"})
    assert store.get("calls:active") is None
    v = client.get(f"/api/calls/{r['call_id']}", headers={"X-Call-Token": r["view_token"]}).json()
    assert v["status"] == "ended" and v["end_reason"] == "no answer"
    assert client.post("/api/calls/vonage/events", json={"uuid": "unknown", "status": "answered"}).json()["ok"]


def test_websocket_needs_the_call_key(configured, client):
    from starlette.websockets import WebSocketDisconnect
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(), headers={"Authorization": f"Bearer {tok}"}).json()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/calls/ws/{r['call_id']}?k=wrong") as ws:
            ws.receive_text()


# ---------------------------------------------------------------- loopback: the whole bridge with a fake phone

CLERK_LINES = ["Bürgeramt Mitte, guten Tag.",
               "Ja, nächsten Dienstag um zehn Uhr dreißig, Raum zwei. Ihre Nummer ist A 77."]


class FakeSTT:
    """Hears 'speech' as loud packets; after speech followed by silence it emits the next scripted clerk line,
    word by word, then high inactivity (VAD). Answers flush with flushed."""
    instances: list = []

    def __init__(self, language):
        self.q: asyncio.Queue = asyncio.Queue()
        self.loud = 0
        self.lines = list(CLERK_LINES)
        self.audio_bytes = 0
        FakeSTT.instances.append(self)

    async def start(self):
        pass

    async def send(self, pcm):
        self.audio_bytes += len(pcm)
        if call_audio.rms(pcm) > 3000:          # speech (tests send 8000-amplitude tones); quieter = line noise
            self.loud += 1
        elif self.loud >= 5 and self.lines:
            self.loud = 0
            for w in self.lines.pop(0).split():
                await self.q.put(("text", w))
            await self.q.put(("vad", 0.95))     # Gradium sends a VAD step every 80 ms
            await self.q.put(("vad", 0.97))

    async def flush(self, flush_id):
        await self.q.put(("flushed", flush_id))

    async def events(self):
        while True:
            item = await self.q.get()
            if item is None:
                return
            yield item

    async def close(self):
        await self.q.put(None)


async def fake_tts(text):
    for _ in range(3):
        yield call_audio.tone(220, 0.1)       # 3200 bytes per chunk: not a multiple of 640 on purpose
        await asyncio.sleep(0)


class FakeBrain:
    greeting = staticmethod(call_brain.greeting)
    clean_outcome = staticmethod(call_brain.clean_outcome)
    seen: list = []

    @staticmethod
    def warm():
        pass

    @staticmethod
    def translate(text, lang):
        return f"[{lang}] {text[:20]}"

    @staticmethod
    def next_turn(facts, transcript, lang):
        FakeBrain.seen.append(json.dumps(facts, ensure_ascii=False))
        clerk = [t for t in transcript if t["who"] == "clerk"]
        if len(clerk) < 2:
            return {"say": "Ich möchte bitte einen Termin für eine Anmeldung.",
                    "say_translation": "I'd like an appointment.",
                    "clerk_translation": "Citizens office Mitte, hello.", "done": False}
        return {"say": "Dienstag um zehn Uhr dreißig, Raum zwei, Nummer A 77. Vielen Dank, auf Wiederhören!",
                "say_translation": "Tuesday 10:30, room 2. Thanks, bye!", "clerk_translation": "Yes, Tuesday 10:30.",
                "done": True}

    @staticmethod
    def extract_outcome(transcript, lang):
        return call_brain.clean_outcome({"result": "appointment", "date": "2026-12-01", "time": "10:30",
                                         "place": "Raum 2", "reference": "A 77", "summary": "Booked Tuesday 10:30."})


def wait_ended(call_id):
    for _ in range(100):
        rec = store.get(f"call:{call_id}")
        if rec["status"] == "ended":
            return rec
        time.sleep(0.05)
    return rec


def test_bridge_loopback(configured, client, monkeypatch):
    monkeypatch.setattr(calls, "STT_FACTORY", FakeSTT)
    monkeypatch.setattr(calls, "TTS", fake_tts)
    monkeypatch.setattr(calls, "BRAIN", FakeBrain)
    monkeypatch.setattr(calls, "FIRST_WAIT_S", 2.0)
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(notes=SECRET_TEXT), headers={"Authorization": f"Bearer {tok}"}).json()
    rec = store.get(f"call:{r['call_id']}")
    key = configured[0]["json"]["ncco"][0]["endpoint"][0]["uri"].split("k=")[1]
    speech, silence = call_audio.tone(300, 0.02), bytes(640)
    got_audio, notifies = 0, 0
    with client.websocket_connect(f"/api/calls/ws/{rec['id']}?k={key}") as ws:
        ws.send_text(json.dumps({"event": "websocket:connected", "content-type": "audio/l16;rate=16000",
                                 "call_id": rec["id"]}))
        clerk_turn = 0

        def say_line():
            for _ in range(8):
                ws.send_bytes(speech)
            for _ in range(3):
                ws.send_bytes(silence)

        say_line()                       # the clerk answers the phone first
        clerk_turn = 1
        while True:
            try:
                msg = ws.receive()
            except Exception:
                break
            if msg.get("type") == "websocket.close":
                break
            if msg.get("bytes"):
                assert len(msg["bytes"]) == call_audio.FRAME_BYTES
                got_audio += 1
            elif msg.get("text"):
                cmd = json.loads(msg["text"])
                if cmd.get("action") == "notify":      # playback finished on the "phone"
                    notifies += 1
                    ws.send_text(json.dumps({"event": "websocket:notify", "payload": cmd["payload"]}))
                    if notifies == 2 and clerk_turn == 1:   # after greeting + opener: the clerk offers a date
                        say_line()
                        clerk_turn = 2
        rec = wait_ended(rec["id"])
    assert rec["status"] == "ended" and rec["end_reason"] == "completed"
    who = [t["who"] for t in rec["transcript"]]
    assert who == ["clerk", "agent", "agent", "clerk", "agent"]
    assert "KI-Assistent" in rec["transcript"][1]["de"] and rec["transcript"][1]["tr"].startswith("[en]")
    assert rec["transcript"][0]["tr"] == "[en] Bürgeramt Mitte, gut"
    assert rec["transcript"][3]["de"] == CLERK_LINES[1] and rec["transcript"][3]["tr"] == "Yes, Tuesday 10:30."
    assert got_audio >= 3 * 15 and notifies == 3
    assert len(rec["latency_ms"]) == 1 and 0 <= rec["latency_ms"][0] < 2500
    assert rec["outcome"]["date"] == "2026-12-01"
    assert all("DE89" not in s and "katholisch" not in s for s in FakeBrain.seen)
    assert store.get("calls:active") is None                       # slot released
    case = clickhouse.get_case(cid)
    assert case["calls"][-1]["transcript"][0]["de"] == CLERK_LINES[0] and not case["calls"][-1]["confirmed"]
    v = client.get(f"/api/calls/{rec['id']}", headers={"X-Call-Token": r["view_token"]}).json()
    assert v["status"] == "ended" and v["outcome"]["result"] == "appointment" and v["elapsed_s"] >= 0


def test_bridge_hangup_button(configured, client, monkeypatch):
    monkeypatch.setattr(calls, "STT_FACTORY", FakeSTT)
    monkeypatch.setattr(calls, "TTS", fake_tts)
    monkeypatch.setattr(calls, "BRAIN", FakeBrain)
    monkeypatch.setattr(calls, "FIRST_WAIT_S", 0.2)
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(), headers={"Authorization": f"Bearer {tok}"}).json()
    key = configured[0]["json"]["ncco"][0]["endpoint"][0]["uri"].split("k=")[1]
    closed = False
    with client.websocket_connect(f"/api/calls/ws/{r['call_id']}?k={key}") as ws:
        ws.send_text(json.dumps({"event": "websocket:connected"}))
        ws.receive()                                     # the greeting starts
        assert client.post(f"/api/calls/{r['call_id']}/hangup", headers={"X-Call-Token": r["view_token"]}).json()["ok"]
        for _ in range(500):
            msg = ws.receive()
            if msg.get("type") == "websocket.close":
                closed = True
                break
        rec = wait_ended(r["call_id"])
    assert closed
    assert rec["status"] == "ended" and rec["end_reason"] == "hung up by you"


def test_bridge_time_limit_says_goodbye(configured, client, monkeypatch):
    monkeypatch.setattr(calls, "STT_FACTORY", FakeSTT)
    monkeypatch.setattr(calls, "TTS", fake_tts)
    monkeypatch.setattr(calls, "BRAIN", FakeBrain)
    monkeypatch.setattr(calls, "FIRST_WAIT_S", 0.1)
    monkeypatch.setattr(call_policy, "WRAP_UP_S", 1)
    monkeypatch.setattr(call_policy, "MAX_CALL_S", 4)
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(), headers={"Authorization": f"Bearer {tok}"}).json()
    key = configured[0]["json"]["ncco"][0]["endpoint"][0]["uri"].split("k=")[1]
    with client.websocket_connect(f"/api/calls/ws/{r['call_id']}?k={key}") as ws:
        ws.send_text(json.dumps({"event": "websocket:connected"}))
        while True:
            msg = ws.receive()
            if msg.get("type") == "websocket.close":
                break
            if msg.get("text") and json.loads(msg["text"]).get("action") == "notify":
                ws.send_text(json.dumps({"event": "websocket:notify", "payload": json.loads(msg["text"])["payload"]}))
        rec = wait_ended(r["call_id"])
    assert rec["end_reason"] == "time limit"
    assert rec["transcript"][-1]["de"] == call_brain.TIME_UP


# ---------------------------------------------------------------- path map: the booked appointment

def test_path_map_shows_booked_appointment():
    import shutil
    if not shutil.which("node"):
        pytest.skip("node not installed")
    from tests.test_path_steps import ANMELDUNG, build, item
    appt = {"date": "2026-12-01", "time": "10:30", "place": "Rathaus Tiergarten", "reference": "B741", "bring": []}
    steps = build({**ANMELDUNG, "appointment": appt})
    node = next(s for s in steps if s["id"] == "c-appointment")
    assert node["sub"] == "📅 2026-12-01 10:30" and node["booked"]["reference"] == "B741"
    # no appointment step in the plan: a new appointment node before the goal
    plain = {"situation": {"service": "other", "topic": "Kita"}, "checklist": [item("apply", "Apply for a Kita place")],
             "appointment": appt}
    ids = [s["id"] for s in build(plain)]
    assert ids[-2:] == ["booked", "end"]
    assert [s["id"] for s in build({**plain, "appointment": None})] == ["goal", "c-apply", "end"]


def test_admin_test_call_works_with_flag_off_and_needs_the_admin_token(configured, client, tmp_path, monkeypatch):
    flag_on(tmp_path, False)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 20)
    assert client.post("/api/calls/admin-test", json={}).status_code == 401
    assert client.post("/api/calls/admin-test", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = client.post("/api/calls/admin-test", json={"number_index": 1, "name": "Alex", "language": "uk"},
                    headers={"Authorization": "Bearer " + "a" * 20})
    assert r.status_code == 200, r.text
    assert configured[0]["json"]["to"][0]["number"] == NUM_B.lstrip("+")
    rec = store.get(f"call:{r.json()['call_id']}")
    assert rec["case_id"] == "admin-test" and rec["lang"] == "uk" and rec["facts"]["name"] == "Alex"
    adm = {"Authorization": "Bearer " + "a" * 20}
    bad = client.post("/api/calls/admin-test", json={"number_index": 7}, headers=adm)
    assert bad.status_code == 403


# ---------------------------------------------------------------- first-turn latency (first real call: 13.2 s)

def test_hedged_turn_uses_the_fallback_when_the_fast_model_is_slow(monkeypatch):
    calls_made = []

    def fake_generate(payload, model_name, timeout):
        calls_made.append(model_name)
        if model_name == call_brain.TURN_MODEL:
            time.sleep(3.0)                       # stuck / queued
            return {"say": "slow"}
        return {"say": "fast"}

    monkeypatch.setattr(call_brain, "_generate", fake_generate)
    t0 = time.monotonic()
    out, used = call_brain.hedged({}, (call_brain.TURN_MODEL, call_brain.FALLBACK_MODEL), budget=6, hedge_after=0.3)
    assert out == {"say": "fast"} and used == call_brain.FALLBACK_MODEL
    assert time.monotonic() - t0 < 1.5


def test_hedged_turn_fails_over_at_once_and_has_a_hard_budget(monkeypatch):
    def failing_fast(payload, model_name, timeout):
        if model_name == call_brain.TURN_MODEL:
            raise RuntimeError("HTTP 503")
        return {"say": "ok"}

    monkeypatch.setattr(call_brain, "_generate", failing_fast)
    t0 = time.monotonic()
    assert call_brain.hedged({}, (call_brain.TURN_MODEL, "x"), budget=5, hedge_after=2)[1] == "x"
    assert time.monotonic() - t0 < 0.5            # no waiting for hedge_after after a failure

    monkeypatch.setattr(call_brain, "_generate", lambda p, m, t: time.sleep(2) or {})
    t0 = time.monotonic()
    with pytest.raises(RuntimeError):
        call_brain.hedged({}, ("a", "b"), budget=0.6, hedge_after=0.2)
    assert time.monotonic() - t0 < 1.0
    # next_turn never raises: a polite filler instead
    monkeypatch.setattr(call_brain, "TURN_BUDGET_S", 0.5)
    r = call_brain.next_turn({"name": "A"}, [{"who": "clerk", "de": "Hallo?"}])
    assert r["error"] and "wiederholen" in r["say"]


def test_fast_model_answers_without_a_hedge(monkeypatch):
    seen = []
    monkeypatch.setattr(call_brain, "_generate", lambda p, m, t: seen.append(m) or {"say": "hi"})
    assert call_brain.hedged({}, ("a", "b"), budget=5, hedge_after=1)[1] == "a" and seen == ["a"]


def test_first_turn_hallo_with_line_noise_is_answered_quickly(configured, client, monkeypatch):
    """The first real call: the clerk says "Hallo?" after our intro, the line stays noisy (loud, but no words).
    The reply must not wait for 'more speech' (old code: until the noise stopped, ~10 s)."""
    monkeypatch.setattr(calls, "STT_FACTORY", FakeSTT)
    monkeypatch.setattr(calls, "TTS", fake_tts)
    monkeypatch.setattr(calls, "BRAIN", FakeBrain)
    monkeypatch.setattr(calls, "FIRST_WAIT_S", 0.3)
    monkeypatch.setattr("tests.test_calls.CLERK_LINES", ["Hallo?", CLERK_LINES[1]])
    cid, tok = make_case()
    r = client.post("/api/calls", json=start_body(), headers={"Authorization": f"Bearer {tok}"}).json()
    key = configured[0]["json"]["ncco"][0]["endpoint"][0]["uri"].split("k=")[1]
    speech, noise = call_audio.tone(300, 0.02), call_audio.tone(50, 0.02, amp=1200)   # noise: loud, not speech
    notifies, said_hallo = 0, False
    with client.websocket_connect(f"/api/calls/ws/{r['call_id']}?k={key}") as ws:
        ws.send_text(json.dumps({"event": "websocket:connected"}))
        while True:
            msg = ws.receive()
            if msg.get("type") == "websocket.close":
                break
            if msg.get("text") and json.loads(msg["text"]).get("action") == "notify":
                notifies += 1
                ws.send_text(json.dumps({"event": "websocket:notify", "payload": json.loads(msg["text"])["payload"]}))
                if notifies == 2 and not said_hallo:          # intro done: "Hallo?", then a noisy line
                    said_hallo = True
                    for _ in range(8):
                        ws.send_bytes(speech)
                    ws.send_bytes(bytes(640))
                    for _ in range(150):                       # 3 s of loud line noise without words
                        ws.send_bytes(noise)
                if notifies == 3:
                    ws.close()
                    break
        rec = wait_ended(r["call_id"])
    assert [t["who"] for t in rec["transcript"]][:4] == ["agent", "agent", "clerk", "agent"]
    assert rec["transcript"][2]["de"] == "Hallo?"
    assert rec["latency_ms"][0] < 3000, rec.get("timing")
    assert rec["timing"][0]["merge"] <= 1600


def test_noise_floor_keeps_line_hiss_from_counting_as_voice():
    b = calls.Bridge.__new__(calls.Bridge)
    b.noise_floor = None
    assert not any(b.is_voice(r) for r in [800, 760, 900, 820, 870] * 20)    # hiss above VOICE_RMS: not voice
    assert b.is_voice(4000)                                                   # speech on that line
    b.noise_floor = None
    b.is_voice(5000)                                                          # starts while someone talks
    for _ in range(30):
        b.is_voice(300)                                                       # then quiet: the floor follows
    assert b.noise_floor < 600 and b.is_voice(2500)
    b.noise_floor = None
    assert [b.is_voice(r) for r in (0, 0, 0, 700)] == [False, False, False, True]   # digital silence: VOICE_RMS
