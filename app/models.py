"""API contract models. These mirror docs/ARCHITECTURE.md "Contracts".
Changing a model = contract change = its own PR reviewed by core + experience."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator


class Source(BaseModel):
    title: str
    url: str
    as_of: str = Field(description="ISO date the page was fetched/checked, e.g. 2026-11-28")
    official: bool = Field(default=True, description="False for non-government sources (shown with a label)")


class ChecklistItem(BaseModel):
    id: str
    title: str
    detail: str
    due: str | None = Field(None, description="ISO date or null")
    due_label: str = Field(description='Human label: "by 12 Dec", "now", "on the day"')
    sources: list[Source]
    depends_on: list[str] = Field(default_factory=list,
                                  description="ids of EARLIER items this step needs first; [] = can start right away")
    documents: list[str] = Field(default_factory=list,
                                 description="papers to gather or bring for this step, one per entry; [] = none")
    document_notes: list[str] = Field(default_factory=list,
                                      description="one note per entry of documents, same order: what the paper is "
                                                  "and where to get it; may be shorter than documents")
    kind: str | None = Field(None, description='"letter" (a snapped letter) or "letter_step"; None = normal step '
                                               '(additive, Snap a letter)')
    letter_id: str | None = Field(None, description="the case letter this step belongs to (additive)")
    phase: Literal["before_entry", "after_entry"] | None = Field(
        None, description="moving from abroad: done before entering Germany or after arrival (additive; None = "
                          "not a move from abroad). The map draws a divider between the two")


class Situation(BaseModel):
    service: Literal["anmeldung", "bank_account", "kindergeld", "wohngeld", "other", "out_of_scope",
                     "letter"] = "anmeldung"   # letter: a case started from a snapped letter (app/letters.py)
    topic: str | None = None  # the user's actual goal in a few English words
    from_city: str | None = None
    from_country: str | None = None
    to_city: str | None = None
    city_assumed: bool = False
    move_in_date: str | None = None
    people: int = 1
    language: str = "en"
    search_queries: list[str] = []  # German search queries for the real goal (understand step), one per part
    current_city: str | None = None  # German city the user lives in now (e.g. when leaving Germany)
    needs_registration: bool | None = None  # goal needs a registered address (move, arrival, bank, benefits)
    needs_city: bool = True  # False for nationwide topics (citizenship, health insurance, tax ID, Rundfunkbeitrag)
    parts: list[str] = []  # the parts of a multi-part goal, a few English words each
    birth_date: str | None = None  # newborn cases: the child's birthday (case page time frame), ISO date
    # Case type id (app/case_types.py, configured in the admin dashboard): the legacy service ids above, or a
    # configured type answered as service "other" (e.g. residence_permit). None = no type matched.
    case_type: str | None = None


class AskRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    move_in_date: str | None = Field(None, description="optional ISO date if the UI already knows it")
    language: str | None = Field(None, max_length=5, description="UI-picked answer language; None = detect")
    clarify: bool = False
    destination_city: str | None = Field(None, min_length=1, max_length=100)
    city_unknown: bool = Field(False, description="answer to the city question: not decided yet -> nationwide plan")


class CaseTypeTest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    case_types: list | None = None        # unsaved types from the admin dashboard; None = the saved configuration


class SearchTransparency(BaseModel):
    query: str
    pages: list[Source]


class AskResponse(BaseModel):
    case_id: str
    situation: Situation
    answer: str = Field(description="Short plain-language summary shown above the checklist")
    checklist: list[ChecklistItem]
    form_id: str | None = None
    mode: dict[str, str] = Field(description='per integration: "live" or "stub (...)"')
    search_transparency: list[SearchTransparency] | None = None
    clarification: Literal["destination_city"] | None = None
    owner_token: str | None = Field(None, description="proof for the creating browser's case list (My cases); "
                                    "not an SMS token")


class FollowUpRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    context: str | None = Field(None, max_length=500, description="UI state context, e.g. which pane is open")


class FollowUpResponse(BaseModel):
    answer: str
    new_checklist_items: list[ChecklistItem]


class FormField(BaseModel):
    key: str
    label: str
    label_de: str
    section: str
    type: Literal["text", "date", "select", "postcode"] = "text"
    required: bool = False
    sensitive: bool = Field(False, description="never sent to the LLM; entered only on the verified case page")
    signature: bool = False
    options: list[str] | None = None
    hint: str | None = Field(None, description="what to enter, e.g. '11 digits, on your tax letters' (additive)")
    target: str | None = Field(None, description="official PDF field this value goes into (library forms, additive)")


class FormSchema(BaseModel):
    form_id: str
    title: str
    title_de: str
    source_url: str
    as_of: str
    note: str = ""
    fields: list[FormField]
    kind: Literal["acroform", "flat", "link"] | None = Field(
        None, description="library forms: filled PDF (acroform/flat) or official online application (link); additive")
    apply_url: str | None = Field(None, description="kind link: the official online application to open (additive)")
    source_domain: str | None = Field(None, description="library forms: domain of source_url (additive)")


FieldValues = Annotated[dict[Annotated[str, Field(max_length=80)], Annotated[str, Field(max_length=500)]],
                        Field(max_length=200)]   # bounded: values end up in ClickHouse and in the PDF


class FormSubmit(BaseModel):
    fields: FieldValues


FieldStatus = Literal["filled", "missing", "secure_link", "signature"]


class PreviewField(BaseModel):
    key: str
    label: str
    label_de: str
    value: str | None
    status: FieldStatus


class NextStep(BaseModel):
    title: str
    detail: str
    url: str | None = None
    source: Source | None = None


class OfficialDocument(BaseModel):
    """One official PDF of a case (main form first, then e.g. the landlord confirmation). Additive (forms library)."""
    form_id: str
    title: str
    title_de: str
    audience: Literal["you", "landlord"] = "you"
    pdf_url: str
    source_url: str
    source_domain: str
    stand: str | None = Field(None, description="version date printed on the form, if any")
    label: str = Field(description='e.g. "Official form from berlin.de, version 2016-11-02"')
    thumbnail_url: str
    kind: Literal["pdf", "link"] = Field("pdf", description="link = official online application, no PDF (additive)")
    apply_url: str | None = Field(None, description="kind link: official application URL (additive)")
    summary: str | None = Field(None, description="kind link: the answers to copy into the online form (additive)")


class FormPreview(BaseModel):
    case_id: str
    form_id: str
    fields: list[PreviewField]
    missing: list[str]
    pdf_url: str
    appointment_url: str
    next_steps: list[NextStep]
    documents: list[OfficialDocument] = Field(default_factory=list,
                                              description="official PDFs to download; empty for demo forms")


CASE_ID = r"^[A-Za-z0-9_-]{1,64}$"


class VerifyStart(BaseModel):
    case_id: str = Field(pattern=CASE_ID)
    username: str | None = Field(default=None, min_length=3, max_length=50)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    phone: str = Field(min_length=6, max_length=20, pattern=r"^\+?[0-9 ()/.-]{6,20}$",
                       description="E.164, e.g. +4915112345678")

    @model_validator(mode="after")
    def validate_credentials(self) -> Self:
        if (self.username is None) ^ (self.password is None):
            raise ValueError("both username and password must be provided if either is present")
        return self


class VerifyStartResponse(BaseModel):
    request_id: str
    mode: str


class VerifyCheck(BaseModel):
    request_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")   # Vonage UUID or stub-<hex>; goes into a Vonage URL
    code: str = Field(min_length=4, max_length=10)


class VerifyCheckResponse(BaseModel):
    verified: bool
    token: str | None = None
    account_token: str | None = None   # account session when this check created or logged in to an account
    username: str | None = None


class SecureFields(BaseModel):
    fields: FieldValues


class Reminder(BaseModel):
    send_at: str
    text: str
    status: Literal["scheduled", "sent", "failed"] = "scheduled"


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    timestamp: str
    context: str | None = None  # the step the question was asked on (step chat), None on the case page


class HistoryResponse(BaseModel):
    """GET /api/cases/{id}/history: the case's one conversation (step chat + case page Q&A), oldest first."""
    case_id: str
    history: list[HistoryMessage]


class TimelineIn(BaseModel):
    """PATCH /api/cases/{id}/timeline: the person's arrival / move-in day. null = already here."""
    move_in_date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    birth_date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$",
                                   description="newborn cases: the child's birthday (sent instead of move_in_date)")


class CasePage(BaseModel):
    case_id: str
    situation: Situation
    checklist: list[ChecklistItem]
    preview: FormPreview | None
    secure_fields_set: list[str]
    secure_masked: dict[str, str] = Field(default_factory=dict,
                                          description="saved secure values, masked ('•••• •••• 901'); additive")
    reminders: list[Reminder]
    history: list[HistoryMessage] = Field(default_factory=list)
    updated_at: str
    # Additive (case page map): the fillable form even before it was first saved, and the map progress
    # ({"done", "total", "label"}, same as GET /api/me/cases) so the page shows where the person is.
    form_id: str | None = None
    progress: dict[str, int | str] | None = None


class HealthResponse(BaseModel):
    status: str
    integrations: dict[str, str]
    config: dict[str, str | bool]
    gemini_model: str


class VoiceTTSRequest(BaseModel):
    text: str = Field(max_length=20000)   # gradium.tts reads the first MAX_TTS_CHARS
    language: str | None = None  # e.g. "de", "en"; guessed from the text when missing


class VoiceSTTResponse(BaseModel):
    text: str


class FunnelMetrics(BaseModel):
    total_cases: int
    forms_started: int
    verified_users: int

class InsightsMetrics(BaseModel):
    questions_per_service: dict[str, int]
    questions_per_city: dict[str, int]
    median_answer_time_ms: int
    top_missing_documents: dict[str, int]


class ClarifyRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    language: str | None = Field(None, max_length=5)


class ClarifyQuestion(BaseModel):
    id: str
    question: str
    options: list[str] = []


class ClarifyResponse(BaseModel):
    questions: list[ClarifyQuestion] = []


ActionKind = Literal["online_service", "account", "booking", "phone", "address", "hours"]
ActionStep = Literal["register", "form", "appointment", "account"]


class CityAction(BaseModel):
    """One direct action found on an official page of the city (GET /api/actions). Every value literally appears
    on its source page; URLs are on the official-domain allowlist. Nothing is ever booked or submitted for the user."""
    kind: ActionKind
    label: str = Field(description='Short label, e.g. "Book an appointment at the Bürgeramt"')
    value: str = Field(description="URL (online_service, account, booking), phone number, address or opening hours")
    step: ActionStep = Field(description="Which step of the path the action belongs to")
    source: Source


class CityActions(BaseModel):
    city: str
    service: str
    actions: list[CityAction] = Field(default_factory=list)
    mode: str = Field(description='"live", "live (cached)", "stub (...)", "off" or "failed (...)"')
