"""Several cases per person ("My cases"). Owner: lane:core (API) + lane:experience (web/cases.js).

Proof of ownership, one of:
- the case's SMS token (auth.issue, after Vonage Verify on that case),
- the owner token the creating browser got with the answer (auth.issue_owner, POST /api/ask),
- an account session (auth.issue_account, after password + SMS code) for a case attached to that account.

Nothing here lists cases without one of these proofs, and a summary never contains another person's case id:
GET /api/me/cases only returns cases whose stored "account" is the session's username, and POST /api/cases/lookup
only returns cases whose token the caller already holds.

Opening a case on a new device: GET /api/cases/{id}/state with the account session returns the case plus a fresh
SMS-grade case token (the account login already passed the SMS second factor), so every existing case endpoint
(form, pdf, secure fields, history, case page) works unchanged with it."""

import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app import auth, store
from app.integrations import clickhouse, vonage
from app.models import CASE_ID

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

LOGIN_TTL_S = 600            # an account login code request is valid for 10 minutes
LOOKUP_MAX = 50              # cases one browser may ask about at once
HISTORY_KEEP = 80


# ---------------------------------------------------------------- models

class AccountLogin(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=8, max_length=128)


class AccountVerify(BaseModel):
    request_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")
    code: str = Field(min_length=4, max_length=10)


class CaseRef(BaseModel):
    case_id: str = Field(pattern=CASE_ID)
    token: str = Field(min_length=10, max_length=300)


class CaseLookup(BaseModel):
    cases: list[CaseRef] = Field(max_length=LOOKUP_MAX)


class CaseMeta(BaseModel):
    goal: str | None = Field(None, max_length=300)
    answer: str | None = Field(None, max_length=2000)
    cur: int | None = Field(None, ge=0, le=200)
    total: int | None = Field(None, ge=1, le=200)


class CaseProgress(BaseModel):
    done: int
    total: int
    label: str


class CaseSummary(BaseModel):
    case_id: str
    goal: str
    service: str
    city: str | None = None
    created_at: str
    updated_at: str
    progress: CaseProgress
    phone_bound: bool = False
    account: bool = False


class CaseList(BaseModel):
    username: str | None = None
    cases: list[CaseSummary]


# ---------------------------------------------------------------- helpers

def _bearer(value: str | None) -> str | None:
    return value.removeprefix("Bearer ").strip() if value else None


def account_from(authorization: str | None, x_account: str | None) -> str | None:
    """Username of a valid account session in X-Account-Session or Authorization, else None."""
    return auth.account_of(_bearer(x_account)) or auth.account_of(_bearer(authorization))


def _get(case_id: str) -> dict:
    case = clickhouse.get_case(case_id)
    for _ in range(24 if case is None and clickhouse.mode() == "live" else 0):
        time.sleep(0.5)
        case = clickhouse.get_case(case_id)
        if case is not None:
            break
    if case is None or case.get("deleted"):
        raise HTTPException(404, "case not found")
    return case


def access(case: dict, token: str | None, username: str | None) -> str | None:
    """"full" (SMS token, or the owning account), "owner" (owner token of the creating browser) or None."""
    cid = case["case_id"]
    if auth.valid(cid, token) or (username and case.get("account") == username):
        return "full"
    if auth.valid_owner(cid, token):
        return "owner"
    return None


def progress(case: dict) -> CaseProgress:
    meta = case.get("progress") or {}
    total = int(meta.get("total") or 0) or len(case.get("checklist") or []) or 1
    done = max(0, min(int(meta.get("cur") or 1), total))
    return CaseProgress(done=done, total=total, label=f"{done} of {total} done")


def summary(case: dict) -> CaseSummary:
    sit = case.get("situation") or {}
    goal = (case.get("goal") or sit.get("topic") or sit.get("service") or "Case").strip()
    return CaseSummary(
        case_id=case["case_id"],
        goal=goal[:140],
        service=sit.get("service") or "other",
        city=sit.get("to_city") or sit.get("current_city"),
        created_at=case.get("created_at") or case.get("updated_at") or "",
        updated_at=case.get("updated_at") or "",
        progress=progress(case),
        phone_bound=bool(case.get("phone")),
        account=bool(case.get("account")),
    )


def attach(case_id: str, username: str) -> None:
    """Attach a case to an account. 409 if it already belongs to a different account."""
    case = _get(case_id)
    owner = case.get("account")
    if owner and owner != username:
        raise HTTPException(409, "this case belongs to another account")
    if owner != username:
        clickhouse.update_case(case_id, account=username)


# ---------------------------------------------------------------- account login (no case needed)

@router.post("/account/login")
def account_login(body: AccountLogin) -> dict:
    """Step 1 of logging in on any device: password, then an SMS code to the account's phone."""
    account = clickhouse.get_account(body.username)
    if not account or not auth.verify_password(body.password, account["password_hash"]):
        raise HTTPException(401, "invalid username or password")
    request_id = vonage.start_verify(account["phone"])
    if vonage.is_fallback(request_id):   # Vonage down: never let the stub code replace the second factor
        raise HTTPException(503, "SMS verification is temporarily unavailable. Please try again in a few minutes.")
    store.put(f"acctlogin:{request_id}", {"username": body.username}, LOGIN_TTL_S)
    phone = account["phone"]
    mode = "stub (fallback)" if request_id.startswith("stub-") else vonage.mode()
    return {"request_id": request_id, "mode": mode, "phone_hint": f"••• {phone[-3:]}" if len(phone) > 3 else "•••"}


@router.post("/account/verify")
def account_verify(body: AccountVerify) -> dict:
    pending = store.get(f"acctlogin:{body.request_id}")
    if not pending:   # unknown request: never reaches Vonage
        return {"verified": False}
    if not vonage.check_verify(body.request_id, body.code):
        return {"verified": False}
    store.delete(f"acctlogin:{body.request_id}")
    username = pending["username"]
    return {"verified": True, "username": username, "account_token": auth.issue_account(username)}


# ---------------------------------------------------------------- listing

@router.get("/me/cases", response_model=CaseList)
def my_cases(authorization: str | None = Header(None), x_account_session: str | None = Header(None)) -> CaseList:
    """All cases of the logged-in account, newest first. Needs the account session (password + SMS)."""
    username = account_from(authorization, x_account_session)
    if not username:
        raise HTTPException(401, "log in first")
    return CaseList(username=username, cases=[summary(c) for c in clickhouse.list_account_cases(username)])


@router.post("/me/cases")
def attach_case(body: CaseRef, authorization: str | None = Header(None),
                x_account_session: str | None = Header(None)) -> dict:
    """Attach a case this browser holds a token for (owner or SMS token) to the logged-in account."""
    username = account_from(authorization, x_account_session)
    if not username:
        raise HTTPException(401, "log in first")
    case = _get(body.case_id)
    if access(case, body.token, None) is None:
        raise HTTPException(403, "no proof that this case is yours")
    attach(body.case_id, username)
    return {"ok": True, "case_id": body.case_id, "username": username}


@router.post("/cases/lookup", response_model=CaseList)
def lookup(body: CaseLookup) -> CaseList:
    """Summaries of the cases this browser keeps in its list (no account). Only cases whose token is valid are
    returned; others (expired, deleted, forged) are left out, so the browser can drop them."""
    out: list[CaseSummary] = []
    for ref in body.cases:
        case = clickhouse.get_case(ref.case_id)
        if case is None or case.get("deleted") or access(case, ref.token, None) is None:
            continue
        out.append(summary(case))
    out.sort(key=lambda s: s.created_at, reverse=True)
    return CaseList(cases=out)


# ---------------------------------------------------------------- one case

@router.get("/cases/{case_id}/state")
def case_state(case_id: str, authorization: str | None = Header(None),
               x_account_session: str | None = Header(None)) -> dict[str, Any]:
    """Everything the main page needs to reopen a case: map (situation + checklist), progress, form values, chat.
    A phone-bound case needs the SMS token or the owning account (same rule as /form, /pdf, /followup)."""
    case = _get(case_id)
    level = access(case, _bearer(authorization), account_from(authorization, x_account_session))
    if level is None or (level == "owner" and case.get("phone")):
        raise HTTPException(401, "verify by SMS code or log in first")
    out: dict[str, Any] = {
        "case_id": case_id,
        "situation": case.get("situation") or {},
        "checklist": case.get("checklist") or [],
        "form_id": case.get("form_id"),
        "answer": case.get("answer") or "",
        "goal": case.get("goal") or "",
        "form": case.get("form") or {},
        "history": (case.get("history") or [])[-HISTORY_KEEP:],
        "summary": summary(case).model_dump(),
        "cur": (case.get("progress") or {}).get("cur") or 1,
        "appointment": case.get("appointment"),     # agreed on a "Call the Amt" call (app/calls.py)
        "calls": [{k: c.get(k) for k in ("id", "at", "duration_s", "end_reason", "outcome", "confirmed", "transcript")}
                  for c in (case.get("calls") or [])][-5:],
        "mode": {"clickhouse": clickhouse.mode()},
    }
    if level == "full":   # SMS token or the owning account: hand out an SMS-grade token for the other endpoints
        out["token"] = auth.issue(case_id)
    return out


@router.patch("/cases/{case_id}/meta")
def case_meta(case_id: str, body: CaseMeta, authorization: str | None = Header(None),
              x_account_session: str | None = Header(None)) -> dict:
    """Store the goal text, the short answer and the map progress, so the list and other devices can show them."""
    case = _get(case_id)
    if access(case, _bearer(authorization), account_from(authorization, x_account_session)) is None:
        raise HTTPException(401, "not your case")
    changes: dict[str, Any] = {}
    if body.goal is not None:
        changes["goal"] = body.goal.strip()
    if body.answer is not None:
        changes["answer"] = body.answer.strip()
    if body.cur is not None or body.total is not None:
        prog = dict(case.get("progress") or {})
        if body.cur is not None:
            prog["cur"] = body.cur
        if body.total is not None:
            prog["total"] = body.total
        prog["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        changes["progress"] = prog
    if changes:
        case = clickhouse.update_case(case_id, **changes)
    return summary(case).model_dump()


@router.delete("/cases/{case_id}")
def delete_case(case_id: str, authorization: str | None = Header(None),
                x_account_session: str | None = Header(None)) -> dict:
    """Explicit delete (the UI asks for confirmation first). Wipes the case data; reminders stop."""
    case = _get(case_id)
    level = access(case, _bearer(authorization), account_from(authorization, x_account_session))
    if level is None or (level == "owner" and case.get("phone")):
        raise HTTPException(401, "not your case")
    clickhouse.delete_case(case_id)
    log.info("case deleted by its owner")
    return {"ok": True, "case_id": case_id}
