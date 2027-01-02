"""The web interface to the platform. It checks who is asking, and holds no financial logic."""
import json, logging, os, re, tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote, unquote
from uuid import UUID

import psycopg
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Query, Request, Response, encoders
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError
from starlette.background import BackgroundTask
from starlette.staticfiles import StaticFiles

from .. import __version__, assistant
from ..audit import tables as history
from ..audit.tables import audit_log
from ..books import close as closing, journal, service as books, statement
from ..core import config, keys
from ..core.db import check_role, connect, work
from ..exceptions import service as exceptions
from ..fees import service as fees
from ..identity import service as identity
from ..identity.permissions import ROLES, Refused
from ..imports import check, files, service as imports
from ..imports.values import holds_card
from ..matching import deposits, service as matching
from ..reporting import compare, excel, formulas, service as reporting, views
from ..reference import service as reference
from ..systems import service as systems, wire

encoders.ENCODERS_BY_TYPE[Decimal] = lambda d: format(d, "f")  # money leaves as exact text. The default is a float: 1843.11 became 1843.1099999
WEB = Path(__file__).resolve().parents[1] / "web"
Find = Annotated[str | None, Query(max_length=100)]  # a type, never one shared Query(...) as a default: then every parameter listens to the name of the first
log, COOKIE = logging.getLogger("revenueos"), "revenueos_session"
UPLOADS = ("/api/compare", "/api/compare.xlsx", "/api/imports", "/api/imports/preview", "/api/imports/recognise", "/api/evidence")


MAX_BODY = 1_000_000  # everything except files
NO_CARD = "This text holds what looks like a full card number. Keep only the last four digits."


class Guard:
    """Stands before everything else, for every answer, also the refused ones."""
    def __init__(self, app, hosts=None, https=False):
        self.app, self.hosts, self.https = app, hosts, https

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, head = scope["path"], {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}

        async def answer(message):
            if message["type"] == "http.response.start":
                source = "'none'" if path.startswith("/api") else "'self'"  # the screens load nothing from anywhere else
                h = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin", "Cross-Origin-Opener-Policy": "same-origin",
                     "Permissions-Policy": "camera=(), microphone=(), geolocation=()", "Content-Security-Policy": f"default-src {source}; img-src {source} data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"}
                if self.https:
                    h["Strict-Transport-Security"] = "max-age=31536000"
                new = {k.lower().encode() for k in h}
                message = {**message, "headers": [x for x in message.get("headers", []) if x[0].lower() not in new] + [(k.lower().encode(), v.encode()) for k, v in h.items()]}
            await send(message)
        no = self.refusal(scope["method"], path, head)
        await (JSONResponse({"detail": no[1]}, no[0]) if no else self.app)(scope, receive, answer)

    def refusal(self, method, path, head):
        if self.hosts and re.sub(r":\d+$", "", head.get("host", "").lower()) not in self.hosts:
            return 421, "This name does not belong to RevenueOS"  # another site cannot pretend to be this one
        size = head.get("content-length", "0")
        if path not in UPLOADS and ("transfer-encoding" in head or not size.isdigit() or int(size) > MAX_BODY):
            return 413, "This request is too large"  # before anybody is asked to sign in
        if method not in ("GET", "HEAD"):
            # The cookie is never sent by another site; asking for JSON closes the door to plain forms as well.
            if head.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
                return 403, "This request came from another site"
            wants = "application/octet-stream" if path in UPLOADS else "application/json"
            if head.get("content-type", "").split(";")[0] != wants:
                return 415, f"Send {wants}"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("note", "reason", "evidence", "document", check_fields=False)
    @classmethod
    def no_card(cls, v):
        if holds_card(v):
            raise ValueError(NO_CARD)
        return v


Short, Id = Field(min_length=1, max_length=120), Field(pattern=r"^[0-9a-f-]{36}$")
Id_ = Annotated[str, Field(pattern=r"^[0-9a-f-]{36}$")]


class SignIn(Body):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)  # a password is used exactly as it was typed
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class DemoRole(Body):
    role: str = Short


class NewUser(Body):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$", max_length=200)
    name: str = Field(pattern=r"\S", max_length=120)
    password: str = Field(min_length=identity.MIN_PASSWORD, max_length=200)
    role: Literal["admin", "preparer", "reviewer", "auditor"]
    companies: list[Id_] | None = Field(None, min_length=1, max_length=500)


class Companies(Body):
    """None: every company, also the ones that are added later."""
    companies: list[Id_] | None = Field(min_length=1, max_length=500)


class OwnPassword(Body):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    current: str = Field(max_length=200)
    new: str = Field(min_length=identity.MIN_PASSWORD, max_length=200)


class FirstPassword(Body):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    password: str = Field(min_length=identity.MIN_PASSWORD, max_length=200)


class ChangePerson(Body):
    role: Literal["admin", "preparer", "reviewer", "auditor"] | None = None
    active: bool | None = None


class Entity(Body):
    code: str = Short
    name: str = Short
    country: str = Field(pattern="^[A-Z]{2}$")
    currency: str = Field(pattern="^[A-Z]{3}$")


class Branch(Body):
    entity_id: str = Id
    code: str = Short
    name: str = Short


class Provider(Body):
    code: str = Short
    name: str = Short
    kind: Literal["provider", "acquirer", "both", "gateway"]


class Calendar(Body):
    name: str = Short
    weekend: list[int] = Field(max_length=6)


class Holiday(Body):
    calendar_id: str = Id
    day: date
    name: str = Short


class Method(Body):
    code: str = Short
    name: str = Short
    family: Literal["card", "cash", "wallet", "delivery", "other"]


class Account(Body):
    entity_id: str = Id
    bank_name: str = Short
    number: str = Short
    currency: str = Field(pattern="^[A-Z]{3}$")


class Terminal(Body):
    provider_id: str = Id
    branch_id: str = Id
    code: str = Short


class Channel(Body):
    provider_id: str = Id
    code: str = Short
    channel: str = Short


class Source(Body):
    kind: Literal["pos", "provider", "bank", "ledger"]
    name: str = Short
    provider_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    bank_account_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    entity_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    currency: str | None = Field(None, pattern="^[A-Z]{3}$")
    channel: str = Field("", max_length=100)

    @model_validator(mode="after")
    def complete(self):
        """A bank source takes its company and currency from the account. The others must say them."""
        if (self.kind == "bank") == bool(self.entity_id or self.currency) or (self.kind != "bank" and not (self.entity_id and self.currency)):
            raise ValueError("A POS or provider source needs a company and a currency. A bank source takes them from its account.")
        return self


class LedgerAccount(Body):
    entity_id: str = Id
    code: str = Short
    name: str = Short
    role: Literal["bank", "clearing", "fees", "vat", "loss", "other"]
    bank_account_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    channel: str = Field("", max_length=100)
    provider_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    cash: bool = False
    words: str = Field("", max_length=500)

    @model_validator(mode="after")
    def fits(self):
        if (self.role == "bank") != (self.bank_account_id is not None):
            raise ValueError("A bank account in the ledger needs its bank account, and only that kind has one")
        if self.role != "clearing" and (self.channel or self.provider_id or self.cash or self.words):
            raise ValueError("Only a sales account has a channel, a provider or cash")
        if self.cash and not [w for w in self.words.split(",") if len(w.strip()) > 2]:
            raise ValueError("Write the words the bank uses for a cash deposit")
        return self


class Change(Body):
    name: str | None = Field(None, min_length=1, max_length=200)
    channel: str | None = Field(None, min_length=1, max_length=100)
    active: bool | None = None


Amount20 = Field(None, max_digits=17, decimal_places=3)


class NewCheck(Body):
    account_id: str = Id
    date_from: date
    date_to: date
    balance: Decimal | None = Amount20


class NewBankRun(NewCheck):
    bank_balance: Decimal | None = Amount20


class LedgerMatch(Body):
    run_id: str = Id
    entries: list[int] = Field([], max_length=2000)
    lines: list[int] = Field([], max_length=2000)
    reason: str = Field(min_length=1, max_length=1000)


class CloseMonth(Body):
    entity_id: str = Id
    month: date
    kind: Literal["close", "reopen"]
    note: str = Field("", max_length=2000)

    @model_validator(mode="after")
    def why(self):
        if self.kind == "reopen" and not self.note:
            raise ValueError("Say why the month is opened again")
        return self


class Mapping(Body):
    columns: dict[str, str | None] | None = None
    day_first: bool | None = None
    decimal_comma: bool | None = None
    fee_includes_vat: bool | None = None
    title_row: list[str | int] | None = Field(None, min_length=2, max_length=2)  # the sheet and the row


class NewSource(Body):
    entity_id: str = Id
    kind: Literal["pos", "provider", "bank", "ledger"]
    name: str = Short
    bank: str = Field("", max_length=100)
    number: str = Field("", max_length=60)


class NewConnection(Body):
    source_id: str = Id
    system: Literal["odoo", "netsuite", "web"]
    settings: dict[Annotated[str, Field(max_length=30)], Annotated[str, Field(max_length=1000)] | bool | dict[Annotated[str, Field(max_length=30)], Annotated[str, Field(max_length=200)]] | None] = Field(max_length=30)
    key: dict[Literal["key", "consumer_key", "consumer_secret", "token", "token_secret"], SecretStr] = {}

    def plain(self):
        return {k: v.get_secret_value() for k, v in (self.key or {}).items()}


class ChangeConnection(NewConnection):
    source_id: None = None
    system: None = None
    settings: NewConnection.__annotations__["settings"] | None = None
    active: bool | None = None
    new_certificate: bool = False


class Days(Body):
    date_from: date
    date_to: date


class EveryDay(Body):
    days: int | None = Field(None, ge=1, le=31)
    hour: int = Field(6, ge=0, le=23)


class AiMode(Body):
    mode: Literal[assistant.MODES]


class Why(Body):
    reason: str = Field(min_length=1, max_length=1000)


class AiQuestion(Body):
    question: str = Field(min_length=3, max_length=2000)
    address: str = Field(min_length=8, max_length=300)
    model: str = Short
    key: SecretStr = SecretStr("")

    @field_validator("question")
    @classmethod
    def no_card_here(cls, v):
        return cls.no_card(v)


class CardRule(Body):
    keys: list[Literal["terminal", "batch", "merchant", "scheme"]] = Field(max_length=2)
    basis: Literal["net", "gross"]
    schedule: Literal[tuple(deposits.SCHEDULES)] = "day"


class Route(CardRule):
    """Where one merchant number, terminal or channel is paid, from a day on."""
    by: Literal["", "merchant", "terminal", "channel"] = ""
    value: str = Field("", max_length=100)
    start: date | None = Field(None, alias="from")
    account: str = Id

    @model_validator(mode="after")
    def named(self):
        if bool(self.by) != bool(self.value):
            raise ValueError("Say which merchant number, terminal or channel this part is for")
        return self


class PayRule(CardRule):
    routes: list[Route] = Field([], max_length=80)
    words: list[str] = Field([], max_length=5)                    # what every deposit of this provider says on the statement
    cards: dict[str, CardRule] = Field({}, max_length=10)
    account: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    days: int | None = Field(None, ge=0, le=60)                    # working days after the sale; without it, the settlement date of the provider's file is used
    cutoff: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    calendar: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")

    @model_validator(mode="after")
    def cut(self):
        if self.cutoff and self.days is None:
            raise ValueError("A cut-off needs the number of working days")
        return self


class NewRule(Body):
    entity_id: str = Id
    provider_id: str = Id
    params: PayRule


class Period(Body):
    entity_id: str = Id
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def order(self):
        if not 0 <= (self.date_to - self.date_from).days <= 366:
            raise ValueError("The period must start before it ends, and be no longer than one year")
        return self


class NewRun(Period):
    as_of: date | None = None


class Simulation(Period):
    provider_id: str = Id
    params: PayRule | None = None



class FeeRule(Body):
    name: str = Short
    applies: Literal["sale", "refund", "reversal", "chargeback", "month"] = "sale"
    scheme: Literal["", *(k for k, _ in check.SCHEMES if k not in check.NOT_CARD)] = ""
    category: Literal["", *(k for k, _ in check.CATEGORIES)] = ""
    branch_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    rate: Decimal = Field(Decimal(0), ge=-100, le=100, decimal_places=6)
    fixed: Decimal = Field(Decimal(0), ge=0, max_digits=17)
    minimum: Decimal | None = Field(None, ge=0, max_digits=17)
    maximum: Decimal | None = Field(None, ge=0, max_digits=17)
    vat_rate: Decimal = Field(Decimal(15), ge=0, le=100, decimal_places=3)

    @model_validator(mode="after")
    def sense(self):
        if self.rate < 0 and self.applies in ("sale", "month"):
            raise ValueError("Only a refund, reversal or chargeback can give a fee back")
        if self.applies == "month" and (self.rate or not self.fixed or self.scheme or self.category or self.branch_id):
            raise ValueError("A monthly fee is one fixed amount for the whole company")
        return self


class NewContract(Body):
    entity_id: str = Id
    provider_id: str = Id
    currency: str = Field(pattern="^[A-Z]{3}$")
    valid_from: date
    valid_to: date | None = None
    level: Literal["sale", "settlement"] = "sale"
    rounding: Literal["half_up", "half_even", "down", "up"] = "half_up"
    tolerance: Decimal = Field(Decimal(0), ge=0, le=1)
    document: str = Field(min_length=1, max_length=500)
    rules: list[FeeRule] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def order(self):
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("The contract must start before it ends")
        if len({r.name for r in self.rules}) != len(self.rules):
            raise ValueError("Each rule needs its own name")
        return self


class NewClaim(Body):
    run_id: str = Id
    outcome: Literal["overcharge", "explained"]
    reason: str = Field(min_length=1, max_length=1000)
    evidence: str = Field("", max_length=1000)
    ids: list[int] | None = Field(None, max_length=10000)

    @model_validator(mode="after")
    def proof(self):
        if self.outcome == "overcharge" and not self.evidence:
            raise ValueError("An overcharge needs evidence, such as the contract page and the provider's report")
        return self


class Step(Body):
    kind: Literal[exceptions.ACTIONS]
    note: str = Field("", max_length=2000)
    owner_id: str | None = Field(None, pattern=r"^[0-9a-f-]{36}$")
    priority: Literal["low", "normal", "high"] | None = None

    @model_validator(mode="after")
    def needed(self):
        if self.kind in ("note", "resolve", "send_back", "reopen") and not self.note:
            raise ValueError("This step needs a note")
        if (self.kind == "priority") != (self.priority is not None):
            raise ValueError("Say the priority, and only for this step")
        return self


class NewDecision(Body):
    run_id: str = Id
    kind: Literal["manual_match", "write_off", "exchange"]
    step: Literal[1, 3]
    transactions: list[int] = Field([], max_length=2000)
    settlements: list[int] = Field([], max_length=200)
    reason: str = Field(min_length=1, max_length=1000)
    case_id: int | None = None


class Undo(Body):
    reason: str = Field(min_length=1, max_length=1000)


class NewRate(Body):
    entity_id: str = Id
    source: str = Field(pattern="^[A-Z]{3}$")
    target: str = Field(pattern="^[A-Z]{3}$")
    rate: Decimal = Field(gt=0, max_digits=18, decimal_places=8)
    valid_from: date
    valid_to: date | None = None
    document: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def order(self):
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("The rate must start before it ends")
        return self


class Decision(Body):
    approved: bool
    note: str = Field("", max_length=1000)

    @model_validator(mode="after")
    def why(self):
        if not self.approved and not self.note:
            raise ValueError("Say why it is refused")
        return self


FORMS = {"entities": Entity, "branches": Branch, "providers": Provider, "calendars": Calendar, "holidays": Holiday, "methods": Method, "accounts": Account, "terminals": Terminal, "sources": Source, "channels": Channel, "ledger-accounts": LedgerAccount}


def create(engine=None, secure_cookie=False, demo=None, hosts=None):
    """demo: {role: person} of an organisation with invented data. Only python -m revenueos try passes it.
    hosts: the names it answers to. Only the tests leave it empty."""
    engine = engine or connect(config.url("app"))
    check_role(engine)
    app = FastAPI(title="RevenueOS", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Guard, hosts=hosts, https=secure_cookie)
    door = identity.Door()

    def me(request: Request, token: str | None = Cookie(None, alias=COOKIE)):
        p = identity.who(engine, token)
        if not p:
            raise HTTPException(401, "Please sign in")
        if p.must_change and request.url.path not in ("/api/me", "/api/password"):
            raise HTTPException(403, "Choose your own password first")
        return p

    @app.exception_handler(Refused)
    def refused(request, e):
        p = identity.who(engine, request.cookies.get(COOKIE))
        if p:
            with work(engine, p.org_id, p.user_id) as c:
                c.execute(text("select audit_event('refused', jsonb_build_object('path', cast(:p as text), 'method', cast(:m as text)))"), {"p": request.url.path, "m": request.method})
        return JSONResponse({"detail": str(e)}, 403)

    @app.exception_handler(IntegrityError)
    def conflict(request, e):
        kind = getattr(e.orig, "sqlstate", "")
        said = {"23505": "This already exists", "23503": "A linked record was not found", "23514": "A value is not allowed", "23001": e.orig.diag.message_primary}.get(kind, "This could not be saved")
        return JSONResponse({"detail": said}, 409)

    @app.exception_handler(RequestValidationError)
    def not_valid(request, e):  # says what is wrong, and never repeats the value: it could be a password or a card number
        return JSONResponse({"detail": [{"loc": [str(x) for x in d["loc"]], "msg": d["msg"], "type": d["type"]} for d in e.errors()]}, 422)

    @app.exception_handler(psycopg.errors.RestrictViolation)
    def protected(request, e):  # the bulk writes speak to psycopg directly
        return JSONResponse({"detail": e.diag.message_primary}, 409)

    @app.exception_handler(DataError)
    def not_readable(request, e):
        return JSONResponse({"detail": "A value is not valid"}, 422)

    @app.exception_handler(identity.TooMany)
    def too_many(request, e):
        return JSONResponse({"detail": str(e)}, 429, {"Retry-After": "300"})

    @app.exception_handler(DBAPIError)
    def database(request, e):
        log.error("Database error %s on %s", getattr(e.orig, "sqlstate", "?"), request.url.path)  # no values: they may be financial data
        return JSONResponse({"detail": "Something went wrong. Nothing was saved."}, 500)

    @app.get("/api/health")
    def health():
        with engine.connect() as c:
            return {"ok": c.execute(text("select 1")).scalar() == 1, "version": __version__}

    @app.post("/api/sign-in")
    def sign_in(body: SignIn, request: Request, response: Response):
        address = request.client.host if request.client else ""
        door.check(address)
        try:
            with door:
                token = identity.sign_in(engine, body.email, body.password)
        except identity.SignInError as e:
            door.failed(address)
            raise HTTPException(401, str(e)) from None
        response.set_cookie(COOKIE, token, max_age=identity.HOURS * 3600, httponly=True, samesite="strict", secure=secure_cookie)
        return {"ok": True}

    @app.post("/api/sign-out")
    def sign_out(response: Response, token: str | None = Cookie(None, alias=COOKIE)):
        identity.sign_out(engine, token)
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/start")
    def start():
        """What the sign-in page needs to know."""
        return {"demo": list(demo) if demo else None, "version": __version__}

    if demo:
        @app.post("/api/demo-sign-in")
        def demo_sign_in(body: DemoRole, response: Response):
            who = demo.get(body.role)
            if not who:
                raise HTTPException(404, "This role was not found")
            response.set_cookie(COOKIE, identity.open_session(engine, who.org_id, who.user_id), max_age=identity.HOURS * 3600, httponly=True, samesite="strict")
            return {"ok": True}

    @app.get("/api/me")
    def about_me(p=Depends(me)):
        return {"id": p.user_id, "name": p.name, "email": p.email, "role": p.role, "may": sorted(ROLES[p.role]), "must_change": p.must_change, "companies": identity.companies(engine, p), "ai": assistant.mode(engine, p)}

    @app.post("/api/users", status_code=201)
    def new_user(body: NewUser, p=Depends(me)):
        p.need("user.manage")
        try:
            with door:
                return {"id": identity.add_user(engine, p, body.email, body.name, body.password, body.role, companies=body.companies)}
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @app.post("/api/password")
    def own_password(body: OwnPassword, request: Request, token: str | None = Cookie(None, alias=COOKIE), p=Depends(me)):
        if demo:
            raise HTTPException(422, "There are no passwords in the trial")
        door.check(request.client.host if request.client else "")
        try:
            with door:
                identity.change_password(engine, p, token, body.current, body.new)
        except identity.SignInError:
            door.failed(request.client.host if request.client else "")
            raise HTTPException(422, "The current password is not correct, or the account is locked for a while.") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return {"ok": True}

    @app.post("/api/users/{user}")
    def change_person(user: UUID, body: ChangePerson, p=Depends(me)):
        identity.change_person(engine, p, str(user), body.role, body.active)
        return {"ok": True}

    @app.post("/api/users/{user}/companies")
    def person_companies(user: UUID, body: Companies, p=Depends(me)):
        identity.set_companies(engine, p, str(user), body.companies)
        return {"ok": True}

    @app.post("/api/users/{user}/password")
    def first_password(user: UUID, body: FirstPassword, p=Depends(me)):
        p.need("user.manage")
        try:
            with door:
                identity.reset_password(engine, p, str(user), body.password)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return {"ok": True}

    @app.get("/api/audit")
    def audit(before: int | None = None, p=Depends(me)):
        p.need("audit.read")
        q = select(audit_log).order_by(audit_log.c.id.desc()).limit(100)
        with work(engine, p.org_id, p.user_id) as c:
            return [dict(r) for r in c.execute(q.where(audit_log.c.id < before) if before else q).mappings()]

    @app.post("/api/audit/check")
    def check_history(p=Depends(me)):
        return history.check(engine, p)

    @app.exception_handler(check.Refused)
    @app.exception_handler(files.ReadError)
    def not_imported(request, e):
        return JSONResponse({"detail": str(e)}, 422)

    async def upload(request, person, mapping, use):
        """The file goes to a temporary place, and is removed whatever happens."""
        person.need("import.run")
        try:
            chosen = Mapping.model_validate_json(unquote(mapping)).model_dump() if mapping else None
        except ValidationError:
            raise HTTPException(422, "The column choices could not be read") from None
        return await receive(request, lambda path: use(path, chosen))

    async def receive(request, use):
        fd, path = tempfile.mkstemp(prefix="revenueos-upload-")
        try:
            size = 0
            with os.fdopen(fd, "wb") as f:
                async for part in request.stream():
                    size += len(part)
                    if size > files.MAX_FILE:
                        raise HTTPException(413, "This file is larger than 100 MB. Split it into smaller files.")
                    f.write(part)
            return await run_in_threadpool(use, path)
        finally:
            os.unlink(path)

    def sheets_of(header):
        """The names of the sheets that are read, when a workbook holds several files."""
        try:
            got = json.loads(unquote(header)) if header else None
        except ValueError:
            got = [None]
        if got is not None and not (isinstance(got, list) and got and all(isinstance(s, str) for s in got)):
            raise HTTPException(422, "The names of the sheets could not be read")
        return got

    @app.post("/api/imports/recognise")
    async def recognise(request: Request, x_file_name: str = Header("file", max_length=600), x_sheets: str | None = Header(None, max_length=6000), p=Depends(me)):
        only = sheets_of(x_sheets)
        return await upload(request, p, None, lambda path, m: imports.recognise(engine, p, path, unquote(x_file_name)[:200], only))

    @app.post("/api/imports/source", status_code=201)
    def new_source(body: NewSource, p=Depends(me)):
        return imports.add_source(engine, p, body.entity_id, body.kind, body.name, body.bank, body.number)

    @app.post("/api/imports/preview")
    async def preview(request: Request, source: UUID, x_mapping: str | None = Header(None), x_sheets: str | None = Header(None, max_length=6000), p=Depends(me)):
        only = sheets_of(x_sheets)
        return await upload(request, p, x_mapping, lambda path, m: imports.preview(engine, p, str(source), path, m, only))

    @app.post("/api/imports", status_code=201)
    async def bring(request: Request, source: UUID, x_file_name: str = Header(max_length=1000), x_mapping: str | None = Header(None), x_sheets: str | None = Header(None, max_length=6000), p=Depends(me)):
        only = sheets_of(x_sheets)
        return await upload(request, p, x_mapping, lambda path, m: imports.bring(engine, p, str(source), path, unquote(x_file_name), m, only))

    @app.get("/api/imports")
    def all_imports(p=Depends(me)):
        return imports.listing(engine, p)

    @app.get("/api/imports/{batch}")
    def one_import(batch: UUID, p=Depends(me)):
        r = imports.report(engine, p, str(batch))
        if not r:
            raise HTTPException(404, "This import was not found")
        return r

    @app.post("/api/imports/{batch}/take-back")
    def take_back(batch: UUID, body: Why, p=Depends(me)):
        return found(imports.take_back(engine, p, str(batch), body.reason))

    @app.get("/api/imports/{batch}/rows")
    def import_rows(batch: UUID, quality: Literal["accepted", "warned", "rejected", "ignored"], after: int = 0, p=Depends(me)):
        return imports.rows(engine, p, str(batch), quality, after)

    @app.exception_handler(wire.Trouble)
    @app.exception_handler(keys.NoKey)
    def no_system(request, e):
        return JSONResponse({"detail": str(e), "theirs": getattr(e, "theirs", "")}, 422)

    @app.get("/api/connections")
    def connections(p=Depends(me)):
        return systems.listing(engine, p)

    @app.post("/api/connections", status_code=201)
    def new_connection(body: NewConnection, p=Depends(me)):
        return systems.add(engine, p, body.source_id, body.system, body.settings, body.plain())

    @app.post("/api/connections/{connection}")
    def change_connection(connection: UUID, body: ChangeConnection, p=Depends(me)):
        return systems.change(engine, p, str(connection), body.settings, body.plain(), body.active, body.new_certificate)

    @app.post("/api/connections/{connection}/test")
    def test_connection(connection: UUID, p=Depends(me)):
        return systems.test(engine, p, str(connection))

    @app.post("/api/connections/{connection}/bring", status_code=202)
    def bring_connection(connection: UUID, body: Days, p=Depends(me)):
        return systems.bring(engine, p, str(connection), body.date_from, body.date_to)

    @app.post("/api/connections/{connection}/every-day")
    def connection_every_day(connection: UUID, body: EveryDay, p=Depends(me)):
        return systems.every_day(engine, p, str(connection), body.days, body.hour)

    @app.exception_handler(matching.CannotRun)
    def cannot_run(request, e):
        return JSONResponse({"detail": str(e)}, 422)

    @app.post("/api/runs", status_code=201)
    def new_run(body: NewRun, p=Depends(me)):
        return matching.run(engine, p, body.entity_id, body.date_from, body.date_to, body.as_of)

    @app.get("/api/runs")
    def all_runs(p=Depends(me)):
        return matching.runs(engine, p)

    @app.get("/api/covers")
    def covers(p=Depends(me)):
        return matching.covers(engine, p)

    @app.get("/api/runs/{run}")
    def one_run(run: UUID, p=Depends(me)):
        r = matching.report(engine, p, str(run))
        if not r:
            raise HTTPException(404, "This run was not found")
        return r

    @app.post("/api/runs/{run}/choose", status_code=201)
    def choose_run(run: UUID, body: Why, p=Depends(me)):
        return found(matching.choose(engine, p, str(run), body.reason), "This run was not found")

    @app.post("/api/runs/{run}/check", status_code=201)
    def check_run(run: UUID, p=Depends(me)):
        return found(matching.check_again(engine, p, str(run)), "This run was not found")

    @app.get("/api/runs/{run}/matches")
    def run_matches(run: UUID, final: bool | None = None, step: int | None = None, after: int = 0, find: Find = None, p=Depends(me)):
        return matching.matches(engine, p, str(run), final, step, after, find or None)

    @app.get("/api/runs/{run}/open")
    def run_open(run: UUID, kind: str | None = None, step: int | None = None, after: int = 0, find: Find = None, side: str | None = None, day: date | None = None, branch: str | None = None, provider: str | None = None, channel: str | None = None, p=Depends(me)):
        return matching.open_items(engine, p, str(run), kind, step, after, find or None, side, day, branch, provider, channel)

    @app.get("/api/settlement-rules")
    def all_rules(p=Depends(me)):
        return matching.rules(engine, p)

    @app.post("/api/settlement-rules/simulate")
    def simulate_rule(body: Simulation, p=Depends(me)):
        return matching.simulate(engine, p, body.entity_id, body.provider_id, body.date_from, body.date_to, body.params and body.params.model_dump(mode="json", by_alias=True))

    @app.post("/api/settlement-rules", status_code=201)
    def new_rule(body: NewRule, p=Depends(me)):
        return matching.propose_rule(engine, p, body.entity_id, body.provider_id, body.params.model_dump(mode="json", by_alias=True))

    @app.post("/api/settlement-rules/{rule}/approve")
    def approve(rule: UUID, p=Depends(me)):
        matching.approve_rule(engine, p, str(rule))
        return {"ok": True}

    @app.exception_handler(fees.Unclear)
    def unclear(request, e):
        return JSONResponse({"detail": str(e)}, 422)

    @app.get("/api/fee-contracts")
    def all_contracts(p=Depends(me)):
        return fees.contracts(engine, p)

    @app.post("/api/fee-contracts", status_code=201)
    def new_contract(body: NewContract, p=Depends(me)):
        return fees.propose_contract(engine, p, body.entity_id, body.provider_id, body.model_dump())

    @app.post("/api/fee-contracts/{contract}/approve")
    def approve_contract(contract: UUID, p=Depends(me)):
        fees.approve_contract(engine, p, str(contract))
        return {"ok": True}

    @app.get("/api/runs/{run}/fees")
    def run_fees(run: UUID, by: Literal[tuple(fees.GROUPS)] = "scheme", p=Depends(me)):
        return fees.summary(engine, p, str(run), by)

    @app.get("/api/runs/{run}/fees/checks")
    def run_fee_checks(run: UUID, kind: str | None = None, after: int = 0, p=Depends(me)):
        return fees.rows(engine, p, str(run), kind, after)

    @app.get("/api/fee-claims")
    def all_claims(p=Depends(me)):
        return fees.claims(engine, p)

    @app.post("/api/fee-claims", status_code=201)
    def new_claim(body: NewClaim, p=Depends(me)):
        return fees.claim(engine, p, body.run_id, body.outcome, body.reason, body.evidence, body.ids)

    @app.post("/api/fee-claims/{claim}/decide")
    def decide_claim(claim: UUID, body: Decision, p=Depends(me)):
        fees.decide(engine, p, str(claim), body.approved, body.note)
        return {"ok": True}

    @app.exception_handler(exceptions.NotPossible)
    def not_possible(request, e):
        return JSONResponse({"detail": str(e)}, 422)

    @app.get("/api/cases")
    def all_cases(status: Literal["open", "new", "investigating", "waiting", "resolved", "reviewed", "closed"] | None = None, owner: UUID | None = None, kind: str | None = None, before: int | None = None, entity: UUID | None = None, p=Depends(me)):
        return exceptions.cases(engine, p, status, owner and str(owner), kind, before, entity and str(entity))

    @app.get("/api/cases/summary")
    def case_summary(p=Depends(me)):
        return exceptions.summary(engine, p)

    @app.get("/api/cases/{case}")
    def one_case(case: int, p=Depends(me)):
        r = exceptions.case(engine, p, case)
        if not r:
            raise HTTPException(404, "This case was not found")
        return r

    @app.post("/api/cases/{case}/steps", status_code=201)
    def case_step(case: int, body: Step, p=Depends(me)):
        exceptions.act(engine, p, case, body.kind, body.note, body.owner_id, body.priority)
        return {"ok": True}

    @app.post("/api/evidence", status_code=201)
    async def new_evidence(request: Request, case: int, x_file_name: str = Header(max_length=1000), x_note: str = Header("", max_length=2000), p=Depends(me)):
        if holds_card(unquote(x_note)):
            raise HTTPException(422, NO_CARD)
        p.need("exception.work")
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > exceptions.MAX_FILE:
                raise HTTPException(413, "An evidence file can be up to 10 MB")
        return await run_in_threadpool(exceptions.add_file, engine, p, case, unquote(x_file_name), bytes(body), unquote(x_note))

    @app.get("/api/evidence/{file}")
    def read_evidence(file: UUID, p=Depends(me)):
        r = exceptions.file(engine, p, str(file))
        if not r:
            raise HTTPException(404, "This file was not found")
        return Response(r[1], media_type="application/octet-stream", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(r[0], safe='')}"})  # saved, never opened inside the page

    @app.get("/api/decisions")
    def all_decisions(status: Literal["waiting", "approved", "refused", "taken back"] | None = None, p=Depends(me)):
        return exceptions.decisions(engine, p, status)

    @app.post("/api/decisions", status_code=201)
    def new_decision(body: NewDecision, p=Depends(me)):
        return exceptions.propose(engine, p, body.run_id, body.kind, body.step, body.transactions, body.settlements, body.reason, body.case_id)

    @app.post("/api/decisions/{decision}/decide")
    def decide(decision: UUID, body: Decision, p=Depends(me)):
        exceptions.decide(engine, p, str(decision), body.approved, body.note)
        return {"ok": True}

    @app.post("/api/decisions/{decision}/undo", status_code=201)
    def take_back(decision: UUID, body: Undo, p=Depends(me)):
        return exceptions.undo(engine, p, str(decision), body.reason)

    @app.get("/api/exchange-rates")
    def all_rates(p=Depends(me)):
        return exceptions.rates(engine, p)

    @app.post("/api/exchange-rates", status_code=201)
    def new_rate(body: NewRate, p=Depends(me)):
        return exceptions.propose_rate(engine, p, body.entity_id, body.source, body.target, body.rate, body.valid_from, body.valid_to, body.document)

    @app.post("/api/exchange-rates/{rate}/approve")
    def approve_rate(rate: UUID, p=Depends(me)):
        exceptions.approve_rate(engine, p, str(rate))
        return {"ok": True}

    @app.get("/api/runs/{run}/exchange")
    def run_exchange(run: UUID, p=Depends(me)):
        return exceptions.exchanges(engine, p, str(run))

    @app.get("/api/people")
    def people(p=Depends(me)):
        return reporting.people(engine, p)

    @app.get("/api/overview")
    def overview(p=Depends(me)):
        return reporting.overview(engine, p)

    @app.get("/api/group")
    def group(date_from: date | None = None, date_to: date | None = None, channel: Find = None, p=Depends(me)):
        return reporting.group(engine, p, date_from, date_to, channel or None)

    @app.get("/api/group.xlsx")
    def group_file(date_from: date | None = None, date_to: date | None = None, channel: Find = None, p=Depends(me)):
        return workbook(lambda path: views.group(engine, p, path, date_from, date_to, channel))

    @app.get("/api/records/{record}")
    def one_record(record: int, p=Depends(me)):
        r = reporting.record(engine, p, record)
        if not r:
            raise HTTPException(404, "This record was not found")
        return r

    @app.get("/api/runs/{run}/dashboard")
    def dashboard(run: UUID, branch: Find = None, channel: Find = None, provider: Find = None, p=Depends(me)):
        r = reporting.dashboard(engine, p, str(run), branch, channel, provider)
        if not r:
            raise HTTPException(404, "This run was not found")
        return r

    @app.get("/api/runs/{run}/settlements")
    def run_settlements(run: UUID, state: str | None = None, after: int = 0, provider: str | None = None, p=Depends(me)):
        return reporting.settlements(engine, p, str(run), state, after, provider)

    @app.get("/api/runs/{run}/settlements/{settlement}")
    def one_settlement(run: UUID, settlement: int, after: int = 0, p=Depends(me)):
        return reporting.settlement(engine, p, str(run), settlement, after)

    @app.get("/api/runs/{run}/report.xlsx")
    def run_report(run: UUID, p=Depends(me)):
        return workbook(lambda path: excel.write(engine, p, str(run), path))

    @app.get("/api/runs/{run}/formulas.xlsx")
    def run_formulas(run: UUID, p=Depends(me)):
        return workbook(lambda path: formulas.write(engine, p, str(run), path))

    def chosen_columns(header):
        try:
            got = json.loads(unquote(header)) if header else None
        except ValueError:
            got = []
        if got is not None and not (isinstance(got, dict) and all(k in ("reference", "amount", "found") and (v is None or isinstance(v, str)) for k, v in got.items())):
            raise HTTPException(422, "The column choices could not be read")
        return got

    @app.post("/api/compare")
    async def compared(request: Request, run: UUID, x_sheets: str | None = Header(None, max_length=600), x_columns: str | None = Header(None, max_length=2000), p=Depends(me)):
        p.need("recon.read")
        sheet, use = sheets_of(x_sheets), chosen_columns(x_columns)
        return found(await receive(request, lambda path: compare.compare(engine, p, str(run), path, sheet and sheet[0], use)), "This run was not found")

    @app.post("/api/compare.xlsx")
    async def compared_file(request: Request, run: UUID, x_sheets: str | None = Header(None, max_length=600), x_columns: str | None = Header(None, max_length=2000), p=Depends(me)):
        p.need("report.read")
        sheet, use = sheets_of(x_sheets), chosen_columns(x_columns)
        return await receive(request, lambda path: workbook(lambda out: compare.write(engine, p, str(run), path, out, sheet and sheet[0], use)))

    @app.exception_handler(compare.Unclear)
    @app.exception_handler(formulas.TooLarge)
    def too_large(request, e):
        return JSONResponse({"detail": str(e)}, 422)

    @app.exception_handler(books.NotPossible)
    def not_in_books(request, e):
        return JSONResponse({"detail": str(e)}, 422)

    def found(x, what="This was not found"):
        if x is None:
            raise HTTPException(404, what)
        return x

    @app.post("/api/account-checks", status_code=201)
    def new_check(body: NewCheck, p=Depends(me)):
        return books.check_account(engine, p, body.account_id, body.date_from, body.date_to, body.balance)

    @app.get("/api/account-checks")
    def all_checks(entity: UUID | None = None, p=Depends(me)):
        return books.checks(engine, p, entity and str(entity))

    @app.get("/api/statement")
    def sales_statement(entity: UUID, date_from: date, date_to: date, currency: Find = None, show: Literal["all", "open", "collected", "before"] = "all", find: Find = None, channel: Find = None, after: int = Query(0, ge=0), p=Depends(me)):
        return found(statement.page(engine, p, str(entity), date_from, date_to, currency or None, show, find or None, channel or None, after))

    @app.get("/api/statement.xlsx")
    def sales_statement_file(entity: UUID, date_from: date, date_to: date, channel: Find = None, p=Depends(me)):
        return workbook(lambda path: statement.workbook(engine, p, str(entity), date_from, date_to, path, channel or None))

    @app.get("/api/account-checks/{check}")
    def one_check(check: UUID, p=Depends(me)):
        return found(books.check(engine, p, str(check)))

    @app.get("/api/account-checks/{check}/lines")
    def check_lines(check: UUID, after: int = 0, p=Depends(me)):
        return books.check_lines(engine, p, str(check), after)

    @app.post("/api/bank-runs", status_code=201)
    def new_bank_run(body: NewBankRun, p=Depends(me)):
        return books.compare_bank(engine, p, body.account_id, body.date_from, body.date_to, body.balance, body.bank_balance)

    @app.get("/api/bank-runs")
    def all_bank_runs(entity: UUID | None = None, p=Depends(me)):
        return books.bank_runs(engine, p, entity and str(entity))

    @app.get("/api/bank-runs/{run}")
    def one_bank_run(run: UUID, p=Depends(me)):
        return found(books.bank_run(engine, p, str(run)))

    @app.get("/api/bank-runs/{run}/open")
    def bank_run_open(run: UUID, after: int = 0, kind: Find = None, side: Literal["bank", "ledger"] | None = None, p=Depends(me)):
        return books.bank_open(engine, p, str(run), after, kind, side)

    @app.get("/api/bank-runs/{run}/matches")
    def bank_run_matches(run: UUID, after: int = 0, final: bool | None = None, p=Depends(me)):
        return books.bank_matches(engine, p, str(run), after, final)

    @app.get("/api/bank-runs/{run}/entries")
    def bank_run_entries(run: UUID, p=Depends(me)):
        return found(journal.entries(engine, p, str(run)))

    def entries_as(got, kind, p):
        p.need("report.read")
        name = f"Entries {found(got)['company']} {got['date_from']} to {got['date_to']} {kind}.csv"
        return Response(journal.write(got, kind), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})

    @app.get("/api/bank-runs/{run}/entries/{kind}")
    def entries_file(run: UUID, kind: Literal[tuple(journal.FORMATS)], p=Depends(me)):
        return entries_as(journal.entries(engine, p, str(run)), kind, p)

    @app.get("/api/account-checks/{check}/entries")
    def check_entries(check: UUID, p=Depends(me)):
        return found(journal.of_account(engine, p, str(check)))

    @app.get("/api/account-checks/{check}/entries/{kind}")
    def check_entries_file(check: UUID, kind: Literal[tuple(journal.FORMATS)], p=Depends(me)):
        return entries_as(journal.of_account(engine, p, str(check)), kind, p)

    @app.get("/api/ledger-decisions")
    def ledger_decisions(p=Depends(me)):
        return books.decisions(engine, p)

    @app.post("/api/ledger-decisions", status_code=201)
    def new_ledger_decision(body: LedgerMatch, p=Depends(me)):
        return books.propose_match(engine, p, body.run_id, body.entries, body.lines, body.reason)

    @app.post("/api/ledger-decisions/{decision}/decide")
    def decide_ledger(decision: UUID, body: Decision, p=Depends(me)):
        books.decide_match(engine, p, str(decision), body.approved, body.note)
        return {"ok": True}

    @app.get("/api/ledger-codes")
    def ledger_codes(p=Depends(me)):
        return books.accounts_seen(engine, p)

    @app.get("/api/month")
    def month(entity: UUID, month: date, p=Depends(me)):
        return closing.month(engine, p, str(entity), month)

    @app.post("/api/month", status_code=201)
    def ask_to_close(body: CloseMonth, p=Depends(me)):
        return closing.ask(engine, p, body.entity_id, body.month, body.kind, body.note)

    @app.post("/api/month/{ask}/decide")
    def close_month(ask: UUID, body: Decision, p=Depends(me)):
        closing.answer(engine, p, str(ask), body.approved, body.note)
        return {"ok": True}

    def workbook(make):
        fd, path = tempfile.mkstemp(prefix="revenueos-report-", suffix=".xlsx")
        os.close(fd)
        try:
            name = found(make(path), "This run was not found")
        except BaseException:
            Path(path).unlink(missing_ok=True)
            raise
        return FileResponse(path, filename=name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", background=BackgroundTask(os.unlink, path))

    @app.get("/api/runs/{run}/dashboard.xlsx")
    def dashboard_file(run: UUID, branch: Find = None, channel: Find = None, provider: Find = None, p=Depends(me)):
        return workbook(lambda path: views.dashboard(engine, p, str(run), path, branch, channel, provider))

    @app.get("/api/runs/{run}/open.xlsx")
    def open_file(run: UUID, kind: str | None = None, step: int | None = None, find: Find = None, side: str | None = None, day: date | None = None, branch: str | None = None, provider: str | None = None, channel: str | None = None, p=Depends(me)):
        return workbook(lambda path: views.open_items(engine, p, str(run), path, kind or None, step, find or None, side or None, day, branch or None, provider or None, channel or None))

    @app.get("/api/month/report.xlsx")
    def month_report(entity: UUID, month: date, p=Depends(me)):
        return workbook(lambda path: closing.report(engine, p, str(entity), month, path))

    @app.exception_handler(assistant.NotPossible)
    def no_answer(request, e):
        return JSONResponse({"detail": str(e)}, 422)

    @app.post("/api/ai-mode")
    def ai_mode(body: AiMode, p=Depends(me)):
        assistant.allow(engine, p, body.mode)
        return {"mode": body.mode}

    @app.get("/api/runs/{run}/ai-sheet")
    def ai_sheet(run: UUID, p=Depends(me)):
        return {"text": found(assistant.sheet(engine, p, str(run)))}

    @app.post("/api/runs/{run}/ask")
    def ai_ask(run: UUID, body: AiQuestion, p=Depends(me)):
        return found(assistant.ask(engine, p, str(run), body.question, body.address, body.model, body.key.get_secret_value()))

    @app.get("/api/month-requests")
    def month_requests(p=Depends(me)):
        return closing.requests(engine, p)

    @app.get("/api/storage")
    def storage(p=Depends(me)):
        return reference.storage(engine, p)

    @app.post("/api/lists/{name}/{item}")
    def change_item(name: Literal[tuple(FORMS)], item: UUID, body: Change, p=Depends(me)):
        try:
            return found(reference.change(engine, p, name, str(item), body.model_dump()))
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    def listing(name, form):
        @app.get(f"/api/{name}", name=name)
        def read(p=Depends(me)):
            return reference.items(engine, p, name)

        @app.post(f"/api/{name}", status_code=201, name=f"add {name}")
        def write(body: form, p=Depends(me)):
            return reference.add(engine, p, name, body.model_dump())

    for name, form in FORMS.items():
        listing(name, form)
    if (WEB / "index.html").exists():
        app.mount("/", StaticFiles(directory=WEB, html=True))
    return app
