"""Several cases per person ("My cases"): owner tokens, account sessions, listing, restore, delete, no leaks."""

from app import auth
from app.integrations import clickhouse, vonage

ANMELDUNG = "I moved from Bonn to Berlin. How do I register?"
KINDERGELD = "I just had a baby and want to apply for child benefit."


def new_case(client, message=ANMELDUNG):
    r = client.post("/api/ask", json={"message": message})
    assert r.status_code == 200
    body = r.json()
    assert body["owner_token"], "the creating browser gets an owner token"
    return body["case_id"], body["owner_token"]


def register(client, case_id, username="mia_cases", password="l" + "ong-password-1", phone="+4915100000077"):
    """Create an account through the existing flow (case verify with credentials) -> account session."""
    rid = client.post("/api/verify/start", json={"case_id": case_id, "username": username, "password": password,
                                                 "phone": phone}).json()["request_id"]
    r = client.post("/api/verify/check", json={"request_id": rid, "code": vonage.STUB_CODE}).json()
    assert r["verified"] and r["account_token"] and r["username"] == username
    return r["account_token"]


def acct(token):
    return {"X-Account-Session": token}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_tokens_are_domain_separated():
    owner = auth.issue_owner("abc123")
    sms = auth.issue("abc123")
    assert auth.valid_owner("abc123", owner) and not auth.valid("abc123", owner)   # owner != SMS token
    assert auth.valid("abc123", sms) and not auth.valid_owner("abc123", sms)
    assert not auth.valid_owner("other1", owner)
    sess = auth.issue_account("mia.x")
    assert auth.account_of(sess) == "mia.x"
    assert auth.account_of(sess.replace("mia.x", "eve")) is None                 # forged username
    assert auth.account_of(auth.issue_account("mia", now=1.0)) is None            # expired
    assert auth.account_of(owner) is None and auth.account_of(None) is None


def test_me_cases_needs_an_account_session(client):
    assert client.get("/api/me/cases").status_code == 401
    assert client.get("/api/me/cases", headers=acct("acct.9999999999.deadbeef.mia")).status_code == 401
    case_id, owner = new_case(client)
    assert client.get("/api/me/cases", headers=bearer(owner)).status_code == 401   # a case token is no session


def test_account_lists_all_its_cases_newest_first(client):
    c1, o1 = new_case(client, ANMELDUNG)
    session = register(client, c1)                      # account created on case 1: case 1 is attached
    c2, o2 = new_case(client, KINDERGELD)
    assert client.post("/api/me/cases", json={"case_id": c2, "token": o2}, headers=acct(session)).status_code == 200
    client.patch(f"/api/cases/{c2}/meta", json={"goal": "Kindergeld for my baby", "cur": 3, "total": 7},
                 headers=bearer(o2))

    r = client.get("/api/me/cases", headers=acct(session)).json()
    assert r["username"] == "mia_cases"
    assert [c["case_id"] for c in r["cases"]] == [c2, c1]
    k = r["cases"][0]
    assert k["goal"] == "Kindergeld for my baby" and k["service"] == "kindergeld"
    assert k["progress"] == {"done": 3, "total": 7, "label": "3 of 7 done"}
    assert r["cases"][1]["city"] == "Berlin" and r["cases"][1]["service"] == "anmeldung"


def test_login_on_a_fresh_device_lists_cases_and_opens_them(client):
    c1, _ = new_case(client)
    register(client, c1, username="lena_dev", phone="+4915100000078")
    # fresh browser: only username + password + SMS code
    assert client.post("/api/account/login", json={"username": "lena_dev", "password": "w" + "rong-pass-0"}
                       ).status_code == 401
    assert client.post("/api/account/login", json={"username": "nobody_x", "password": "l" + "ong-password-1"}
                       ).status_code == 401
    start = client.post("/api/account/login", json={"username": "lena_dev", "password": "l" + "ong-password-1"}).json()
    assert "+49" not in start["phone_hint"]
    assert client.post("/api/account/verify", json={"request_id": start["request_id"], "code": "000000"}
                       ).json() == {"verified": False}
    ok = client.post("/api/account/verify", json={"request_id": start["request_id"], "code": vonage.STUB_CODE}).json()
    assert ok["verified"] and ok["username"] == "lena_dev"
    session = ok["account_token"]
    # the request id is single-use
    assert client.post("/api/account/verify", json={"request_id": start["request_id"], "code": vonage.STUB_CODE}
                       ).json() == {"verified": False}

    cases = client.get("/api/me/cases", headers=acct(session)).json()["cases"]
    assert [c["case_id"] for c in cases] == [c1]
    st = client.get(f"/api/cases/{c1}/state", headers=acct(session)).json()
    assert st["checklist"] and st["situation"]["to_city"] == "Berlin"
    # the account hands out an SMS-grade token: the case page works with it on the new device
    assert client.get(f"/api/cases/{c1}", headers=bearer(st["token"])).status_code == 200


def test_unknown_login_request_never_reaches_vonage(client, monkeypatch):
    called = []
    monkeypatch.setattr(vonage, "check_verify", lambda *a: called.append(a) or True)
    assert client.post("/api/account/verify", json={"request_id": "made-up-id", "code": "1234"}
                       ).json() == {"verified": False}
    assert called == []


def test_no_case_ids_of_other_people_leak(client):
    mine, _ = new_case(client)
    session = register(client, mine, username="me_user", phone="+4915100000079")
    theirs, their_owner = new_case(client, KINDERGELD)
    other_session = register(client, theirs, username="them_user", phone="+4915100000080")

    listed = client.get("/api/me/cases", headers=acct(session)).text
    assert theirs not in listed and mine in listed
    assert mine not in client.get("/api/me/cases", headers=acct(other_session)).text

    # cannot open, change, delete or attach somebody else's case without a proof for it
    assert client.get(f"/api/cases/{theirs}/state", headers=acct(session)).status_code == 401
    assert client.patch(f"/api/cases/{theirs}/meta", json={"cur": 5}, headers=acct(session)).status_code == 401
    assert client.delete(f"/api/cases/{theirs}", headers=acct(session)).status_code == 401
    forged = auth.issue_owner(mine)                      # my token, their id
    assert client.post("/api/me/cases", json={"case_id": theirs, "token": forged},
                       headers=acct(session)).status_code == 403
    # even WITH their owner token: a case of another account is not moved over
    assert client.post("/api/me/cases", json={"case_id": theirs, "token": their_owner},
                       headers=acct(session)).status_code == 409


def test_lookup_only_returns_cases_whose_token_the_browser_holds(client):
    a, oa = new_case(client)
    b, ob = new_case(client, KINDERGELD)
    other, _ = new_case(client)
    r = client.post("/api/cases/lookup", json={"cases": [
        {"case_id": a, "token": oa}, {"case_id": b, "token": ob},
        {"case_id": other, "token": oa},                         # wrong token for that id
        {"case_id": "doesnotexist", "token": oa}]}).json()
    ids = [c["case_id"] for c in r["cases"]]
    assert sorted(ids) == sorted([a, b]) and other not in ids
    assert client.post("/api/cases/lookup", json={"cases": []}).json()["cases"] == []


def test_restore_with_owner_token_gives_map_form_and_chat_but_no_sms_token(client):
    cid, owner = new_case(client)
    client.post(f"/api/cases/{cid}/form", json={"fields": {"family_name": "Muster"}})
    client.post(f"/api/cases/{cid}/followup", json={"message": "What does it cost?"})
    client.patch(f"/api/cases/{cid}/meta", json={"goal": ANMELDUNG, "answer": "Register within 14 days.", "cur": 2,
                                                 "total": 8}, headers=bearer(owner))
    st = client.get(f"/api/cases/{cid}/state", headers=bearer(owner)).json()
    assert st["goal"] == ANMELDUNG and st["answer"] == "Register within 14 days." and st["cur"] == 2
    assert st["form"]["family_name"] == "Muster"
    assert [m["role"] for m in st["history"]] == ["user", "assistant"]
    assert "token" not in st                                      # not an SMS unlock
    assert client.get(f"/api/cases/{cid}", headers=bearer(owner)).status_code == 401   # case page still needs SMS
    assert client.get(f"/api/cases/{cid}/history", headers=bearer(owner)).status_code == 401   # history also needs SMS
    assert client.get(f"/api/cases/{cid}/state").status_code == 401


def test_phone_bound_case_needs_sms_token_or_account_to_restore(client):
    cid, owner = new_case(client)
    rid = client.post("/api/verify/start", json={"case_id": cid, "phone": "+4915100000081"}).json()["request_id"]
    assert client.get(f"/api/cases/{cid}/state", headers=bearer(owner)).status_code == 401
    assert client.delete(f"/api/cases/{cid}", headers=bearer(owner)).status_code == 401
    sms = client.post("/api/verify/check", json={"request_id": rid, "code": vonage.STUB_CODE}).json()["token"]
    assert client.get(f"/api/cases/{cid}/state", headers=bearer(sms)).status_code == 200
    # the owner token still lists it (goal, city, progress only)
    assert client.post("/api/cases/lookup", json={"cases": [{"case_id": cid, "token": owner}]}).json()["cases"]


def test_delete_is_explicit_and_wipes_the_case(client):
    cid, owner = new_case(client)
    session = register(client, cid, username="del_user", phone="+4915100000082")
    keep, keep_owner = new_case(client, KINDERGELD)
    client.post("/api/me/cases", json={"case_id": keep, "token": keep_owner}, headers=acct(session))
    assert client.delete(f"/api/cases/{cid}").status_code == 401
    assert client.delete(f"/api/cases/{cid}", headers=acct(session)).status_code == 200
    stored = clickhouse.get_case(cid)
    assert stored["deleted"] and "situation" not in stored and not stored.get("phone") and not stored["reminders"]
    assert client.get(f"/api/cases/{cid}/state", headers=acct(session)).status_code == 404
    assert client.post(f"/api/cases/{cid}/followup", json={"message": "hi"}).status_code == 404
    assert [c["case_id"] for c in client.get("/api/me/cases", headers=acct(session)).json()["cases"]] == [keep]


def test_existing_account_login_on_a_case_attaches_it(client):
    c1, _ = new_case(client)
    register(client, c1, username="old_user", phone="+4915100000083")
    c2, _ = new_case(client, KINDERGELD)
    rid = client.post("/api/verify/start", json={
        "case_id": c2, "username": "old_user", "password": "l" + "ong-password-1", "phone": "+4915100000083"
    }).json()["request_id"]
    r = client.post("/api/verify/check", json={"request_id": rid, "code": vonage.STUB_CODE}).json()
    assert r["account_token"] and r["username"] == "old_user"
    ids = [c["case_id"] for c in client.get("/api/me/cases", headers=acct(r["account_token"])).json()["cases"]]
    assert sorted(ids) == sorted([c1, c2])


def test_meta_validates_input(client):
    cid, owner = new_case(client)
    assert client.patch(f"/api/cases/{cid}/meta", json={"cur": -1}, headers=bearer(owner)).status_code == 422
    assert client.patch(f"/api/cases/{cid}/meta", json={"goal": "x" * 301}, headers=bearer(owner)).status_code == 422
    assert client.patch(f"/api/cases/{cid}/meta", json={"cur": 1}).status_code == 401
