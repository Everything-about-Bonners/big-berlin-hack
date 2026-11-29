""""Tell it once": one profile per person, built from all of their cases. Owner: lane:core.

Every official form uses the same canonical field keys (app/forms/schemas/fields.json: persons, address, move-in date,
children, landlord, bank). The profile is the merge of the form values of every case the caller can prove is theirs
(the account's cases, or the cases whose owner/SMS token this browser holds; see app/cases.py). It is not a second
copy of the data: filling any form updates its case, and so the profile; deleting a case removes its values.

Precedence (most important first):
1. the case's own value (what the user typed or confirmed for this form),
2. the case whose form was saved most recently ("form_at", else "updated_at"),
3. older cases,
4. derived values: the new address of a move becomes the current address (street/postcode/city) of later
   applications, the move-in date becomes the tenancy start.

Sensitive values (tax IDs, IBAN, ID numbers, religion) are never part of the profile values: they stay in each
case's "secure" store and only go into PDFs server-side (app/packet.py), for cases opened with full access
(SMS token or the owning account). Nothing here goes to the AI.

Kill switch: live config flag "tell_it_once" (admin dashboard). Off = no profile, no packet; forms work as before."""

from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app import cases, forms, live_config
from app.cases import CaseRef
from app.forms import filler
from app.integrations import clickhouse
from app.models import CASE_ID

router = APIRouter(prefix="/api")
FLAG = "tell_it_once"
MAX_CASES = 50
# Keys that describe one application, not the person: never copied into another case.
NOT_PERSONAL = {"signature"}
# Derived keys: (target, source). Only used when the target is not known from any case.
DERIVED = (("postcode", "new_postcode"), ("city", "new_city"), ("tenancy_start", "move_in_date"))


class ProfileRequest(BaseModel):
    cases: list[CaseRef] = Field(default_factory=list, max_length=MAX_CASES)
    case_id: str | None = Field(None, pattern=CASE_ID, description="the case whose form is being filled")


def enabled() -> bool:
    return live_config.flag(FLAG)


def owned_cases(refs: list[CaseRef], username: str | None) -> tuple[list[tuple[dict, str]], int]:
    """(case, access level) for every case the caller proves is theirs, plus the number of cases left out because
    they are phone-bound and only the owner token was shown (same rule as /state, /form and /pdf)."""
    out: dict[str, tuple[dict, str]] = {}
    locked = 0
    if username:
        for c in clickhouse.list_account_cases(username):
            out[c["case_id"]] = (c, "full")
    for ref in refs:
        if ref.case_id in out and out[ref.case_id][1] == "full":
            continue
        case = clickhouse.get_case(ref.case_id)
        if case is None or case.get("deleted"):
            continue
        level = cases.access(case, ref.token, username)
        if level is None:
            continue
        if level == "owner" and case.get("phone"):
            locked += 1
            continue
        out[ref.case_id] = (case, level)
    return list(out.values()), locked


def _form_time(case: dict) -> str:
    return case.get("form_at") or case.get("updated_at") or ""


def _derive(values: dict[str, str]) -> dict[str, str]:
    out = dict(values)
    if not out.get("street") and out.get("new_street"):
        street, no = out["new_street"].strip(), (out.get("new_house_no") or "").strip()
        out["street"] = f"{street} {no}" if no and not street.endswith(no) else street
    for target, source in DERIVED:
        if not out.get(target) and out.get(source):
            out[target] = out[source]
    return out


def merge(owned: list[dict], exclude: str | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Profile values (never sensitive, never signatures) and, per key, the case id it came from.
    Later form saves win over earlier ones."""
    secret = filler.sensitive_keys()
    values: dict[str, str] = {}
    source: dict[str, str] = {}
    for case in sorted(owned, key=_form_time):
        if case["case_id"] == exclude:
            continue
        for k, v in (case.get("form") or {}).items():
            v = str(v or "").strip()
            if v and k not in secret and k not in NOT_PERSONAL:
                values[k] = v
                source[k] = case["case_id"]
    derived = _derive(values)
    for k in derived.keys() - values.keys():
        source[k] = "derived"
    return derived, source


def merge_secure(owned: list[tuple[dict, str]]) -> dict[str, str]:
    """Secure values of the cases opened with full access only (SMS token or owning account), newest wins."""
    out: dict[str, str] = {}
    for case, level in sorted(owned, key=lambda x: _form_time(x[0])):
        if level == "full":
            out.update({k: v for k, v in (case.get("secure") or {}).items() if v})
    return out


def editable(form_id: str) -> list:
    return [f for f in forms.load_schema(form_id).fields if not f.sensitive and not f.signature]


def prefill(form_id: str, own: dict[str, str], profile: dict[str, str]) -> dict[str, str]:
    """Profile values for the fields of this form that the case has not filled itself."""
    out = {}
    for f in editable(form_id):
        v = profile.get(f.key)
        if not v or (own.get(f.key) or "").strip():
            continue
        if f.type == "select" and f.options and v not in f.options:
            continue
        out[f.key] = v
    return out


def missing(form_id: str, values: dict[str, str]) -> list[str]:
    """Required questions of this form still unanswered (the "2 more questions" count)."""
    return [f.key for f in editable(form_id) if f.required and not (values.get(f.key) or "").strip()]


@router.post("/profile")
def profile(body: ProfileRequest, authorization: str | None = Header(None),
            x_account_session: str | None = Header(None)) -> dict[str, Any]:
    """Prefill for one case's form from the person's other cases (or the whole profile without case_id).
    Proof: the account session and/or the tokens this browser holds; nothing is listed without them."""
    if not enabled():
        return {"enabled": False, "values": {}, "missing": [], "from_cases": []}
    username = cases.account_from(authorization, x_account_session)
    owned, _ = owned_cases(body.cases, username)
    if not owned:
        raise HTTPException(401, "no proof that any of these cases is yours")
    by_id = {c["case_id"]: c for c, _ in owned}
    if body.case_id and body.case_id not in by_id:
        raise HTTPException(403, "no proof that this case is yours")
    profile_values, source = merge([c for c, _ in owned], exclude=body.case_id)
    target = by_id.get(body.case_id) if body.case_id else None
    form_id = target.get("form_id") if target else None
    if target is None or not forms.is_fillable(form_id):
        values = profile_values if target is None else {}
        return {"enabled": True, "values": values, "missing": [], "from_cases": _from(by_id, source, values),
                "form_id": form_id}
    own = target.get("form") or {}
    add = prefill(form_id, own, profile_values)
    return {"enabled": True, "form_id": form_id, "values": add, "missing": missing(form_id, {**own, **add}),
            "from_cases": _from(by_id, source, add)}


def _from(by_id: dict[str, dict], source: dict[str, str], values: dict[str, str]) -> list[dict]:
    """The cases the given values came from (id + goal), for "from your Anmeldung case"."""
    ids = []
    for k in values:
        cid = source.get(k)
        if cid in by_id and cid not in ids:
            ids.append(cid)
    return [{"case_id": cid, "goal": cases.summary(by_id[cid]).goal, "service": cases.summary(by_id[cid]).service}
            for cid in ids]
