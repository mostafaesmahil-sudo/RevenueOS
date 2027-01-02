"""Phase 8: who may do every action, sign-in limits, upload limits, card numbers, and requests that did not come from the screens."""
import io, json, random, re, uuid, zipfile
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos import __main__ as cli
from revenueos.api import app as web
from revenueos.api.app import UPLOADS, create
from revenueos.core import config
from revenueos.core.db import work
from revenueos.exceptions import service as cases
from revenueos.identity import service as identity
from revenueos.identity.permissions import ROLES
from revenueos.imports import values
from revenueos.tests.conftest import PASSWORD
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import go, small

NO = "00000000-0000-4000-8000-000000000000"
PAN = "4111111111111111"  # the public test number of the card networks
RULE = {"keys": ["batch"], "basis": "net"}
WHY = {"reason": "r"}
# every action: what it needs, and a body that is correct, so the refusal can only come from the role
DAYS = {"date_from": "2026-03-01", "date_to": "2026-03-02"}
WANT = {
    ("GET", "/api/me"): None, ("POST", "/api/password"): None,
    ("POST", "/api/users"): ("user.manage", {"email": "x@y.test", "name": "N", "password": "five odd words here", "role": "auditor"}),
    ("POST", "/api/users/{user}"): ("user.manage", {"active": False}), ("POST", "/api/users/{user}/companies"): ("user.manage", {"companies": None}), ("POST", "/api/audit/check"): "audit.read", ("POST", "/api/runs/{run}/choose"): ("recon.run", WHY), ("POST", "/api/runs/{run}/check"): "recon.read",
    ("POST", "/api/users/{user}/password"): ("user.manage", {"password": "five odd words here"}),
    ("GET", "/api/audit"): "audit.read",
    ("GET", "/api/connections"): "reference.read", ("POST", "/api/connections"): ("reference.write", {"source_id": NO, "system": "odoo", "settings": {}}), ("POST", "/api/connections/{connection}"): ("reference.write", {"active": False}), ("POST", "/api/connections/{connection}/test"): "reference.write",
    ("POST", "/api/connections/{connection}/bring"): ("import.run", {"date_from": "2026-03-01", "date_to": "2026-03-02"}), ("POST", "/api/connections/{connection}/every-day"): ("import.run", {"days": 3}),
    ("POST", "/api/imports/preview"): "import.run", ("POST", "/api/imports/recognise"): "import.run", ("POST", "/api/imports/source"): ("source.add", {"entity_id": NO, "kind": "pos", "name": "N"}), ("POST", "/api/imports"): "import.run",
    ("POST", "/api/imports/{batch}/take-back"): ("import.run", WHY), ("GET", "/api/imports"): "ledger.read", ("GET", "/api/imports/{batch}"): "ledger.read", ("GET", "/api/imports/{batch}/rows"): "ledger.read", ("GET", "/api/records/{record}"): "ledger.read",
    ("POST", "/api/runs"): ("recon.run", {"entity_id": NO, "date_from": "2026-03-01", "date_to": "2026-03-02"}),
    **{("GET", p): "recon.read" for p in ("/api/runs", "/api/covers", "/api/runs/{run}", "/api/runs/{run}/matches", "/api/runs/{run}/open", "/api/settlement-rules", "/api/fee-contracts", "/api/runs/{run}/fees", "/api/runs/{run}/fees/checks", "/api/fee-claims", "/api/runs/{run}/settlements", "/api/runs/{run}/dashboard", "/api/runs/{run}/settlements/{settlement}", "/api/exchange-rates", "/api/runs/{run}/exchange", "/api/overview", "/api/group", "/api/group.xlsx")},
    ("POST", "/api/settlement-rules/simulate"): ("recon.run", {"entity_id": NO, "provider_id": NO, "date_from": "2026-03-01", "date_to": "2026-03-02", "params": RULE}),
    ("POST", "/api/settlement-rules"): ("decision.propose", {"entity_id": NO, "provider_id": NO, "params": RULE}), ("POST", "/api/settlement-rules/{rule}/approve"): "decision.approve",
    ("POST", "/api/fee-contracts"): ("decision.propose", {"entity_id": NO, "provider_id": NO, "currency": "SAR", "valid_from": "2026-01-01", "document": "d", "rules": [{"name": "a", "rate": "1"}]}), ("POST", "/api/fee-contracts/{contract}/approve"): "decision.approve",
    ("POST", "/api/fee-claims"): ("decision.propose", {"run_id": NO, "outcome": "explained", **WHY}), ("POST", "/api/fee-claims/{claim}/decide"): ("decision.approve", {"approved": True}),
    ("GET", "/api/cases"): "exception.read", ("GET", "/api/cases/summary"): "exception.read", ("GET", "/api/cases/{case}"): "exception.read", ("GET", "/api/evidence/{file}"): "exception.read", ("GET", "/api/decisions"): "exception.read",
    ("POST", "/api/cases/{case}/steps"): ("exception.work", {"kind": "note", "note": "n"}), ("POST", "/api/evidence"): "exception.work",
    ("POST", "/api/decisions"): ("decision.propose", {"run_id": NO, "kind": "write_off", "step": 1, "transactions": [1], **WHY}), ("POST", "/api/decisions/{decision}/decide"): ("decision.approve", {"approved": True}), ("POST", "/api/decisions/{decision}/undo"): ("decision.propose", WHY),
    ("POST", "/api/exchange-rates"): ("decision.propose", {"entity_id": NO, "source": "USD", "target": "SAR", "rate": "3.75", "valid_from": "2026-01-01", "document": "d"}), ("POST", "/api/exchange-rates/{rate}/approve"): "decision.approve",
    ("GET", "/api/people"): "reference.read", ("GET", "/api/runs/{run}/report.xlsx"): "report.read", ("GET", "/api/runs/{run}/formulas.xlsx"): "report.read", ("POST", "/api/compare"): "recon.read", ("POST", "/api/compare.xlsx"): "report.read",
    ("POST", "/api/account-checks"): ("recon.run", {"account_id": NO, **DAYS}), ("POST", "/api/bank-runs"): ("recon.run", {"account_id": NO, **DAYS}),
    **{("GET", p): "recon.read" for p in ("/api/account-checks", "/api/account-checks/{check}", "/api/account-checks/{check}/lines", "/api/account-checks/{check}/entries", "/api/bank-runs", "/api/bank-runs/{run}", "/api/bank-runs/{run}/open", "/api/bank-runs/{run}/matches", "/api/bank-runs/{run}/entries", "/api/ledger-decisions")},
    ("GET", "/api/bank-runs/{run}/entries/{kind}"): "report.read", ("GET", "/api/account-checks/{check}/entries/{kind}"): "report.read", ("GET", "/api/ledger-codes"): "reference.read", ("GET", "/api/month"): "recon.read", ("GET", "/api/month/report.xlsx"): "report.read",
    ("POST", "/api/ledger-decisions"): ("decision.propose", {"run_id": NO, "entries": [1], **WHY}), ("POST", "/api/ledger-decisions/{decision}/decide"): ("decision.approve", {"approved": True}),
    ("POST", "/api/month"): ("decision.propose", {"entity_id": NO, "month": "2026-03-01", "kind": "close"}), ("POST", "/api/month/{ask}/decide"): ("decision.approve", {"approved": True}),
    ("POST", "/api/ai-mode"): ("user.manage", {"mode": "off"}), ("GET", "/api/runs/{run}/ai-sheet"): "report.read", ("POST", "/api/runs/{run}/ask"): ("report.read", {"question": "why?", "address": "http://127.0.0.1:9/v1", "model": "m"}), ("GET", "/api/month-requests"): "recon.read",
    ("GET", "/api/runs/{run}/dashboard.xlsx"): "report.read", ("GET", "/api/runs/{run}/open.xlsx"): "report.read",
    ("GET", "/api/statement"): "recon.read", ("GET", "/api/statement.xlsx"): "report.read",
    ("GET", "/api/storage"): "user.manage", ("POST", "/api/lists/{name}/{item}"): ("reference.write", {"active": False}),
}
PUBLIC = {"/api/health", "/api/start", "/api/sign-in", "/api/sign-out", "/api/demo-sign-in"}


@pytest.fixture(scope="module")
def site(app_db):
    return create(app_db)


def fresh(app_db, **k):
    return create(app_db, **k)


def test_every_action_for_every_role(site, org):
    deaf = [(r.path, x.name, x.alias) for r in site.routes if getattr(r, "dependant", None) for x in r.dependant.query_params if x.name != x.alias]
    assert not deaf  # every parameter listens to its own name
    actions = {(m, r.path) for r in site.routes if getattr(r, "path", "").startswith("/api") for m in r.methods - {"HEAD"}}
    lists = {f"/api/{n}" for n in web.FORMS}
    assert {a for a in actions if a[1] not in PUBLIC | lists} == set(WANT)  # a new action without a line here stops the tests
    want = {**WANT, **{(m, p): "reference.read" if m == "GET" else "reference.write" for m, p in actions if p in lists}}
    wrong, tried = [], 0
    for role in ROLES:
        c = signed_in(site, getattr(org, role))
        for (m, p), need in want.items():
            if need is None:
                continue
            need, body = need if isinstance(need, tuple) else (need, {})
            p = p.replace("{name}", "branches")
            url = re.sub(r"\{(case|record|settlement)\}", "999999999", re.sub(r"\{(?!case|record|settlement)\w+\}", NO, p))
            url += "?quality=accepted" if p.endswith("/rows") else f"?entity={NO}&date_from=2026-03-01&date_to=2026-03-31" if p.startswith("/api/statement") else f"?source={NO}" if p.startswith("/api/imports") and m == "POST" else f"?run={NO}" if p.startswith("/api/compare") else "?case=999999999" if p == "/api/evidence" else ""
            h = {"Content-Type": "application/octet-stream" if p in UPLOADS else "application/json", "X-File-Name": "a.csv"}
            code = c.request(m, url, content=b"a,b" if p in UPLOADS else json.dumps(body), headers=h).status_code
            may = need in ROLES[role]
            tried += 1
            if (code == 403) == may or code in (401, 500, 415, 413):
                # a list is checked for its fields before the role: an empty body is refused either way
                if not (p in lists and m == "POST" and code == 422):
                    wrong.append((role, m, p, code, "may" if may else "may not"))
    assert not wrong, wrong
    print(f"\n{tried} pairs of role and action")


def test_a_person_changes_their_own_password(app_db, org, owner):
    site = fresh(app_db)
    here, there = signed_in(site, org.preparer), signed_in(site, org.preparer)
    ask = lambda current, new: here.post("/api/password", json={"current": current, "new": new})
    assert ask("not the password", "another long phrase").status_code == 422 and ask(PASSWORD, PASSWORD).status_code == 422
    assert ask(PASSWORD, "short").status_code == 422 and ask(PASSWORD, "aaaaaaaaaaaaaaa").status_code == 422
    assert there.get("/api/me").status_code == 200
    assert ask(PASSWORD, "another long phrase").status_code == 200
    assert here.get("/api/me").status_code == 200 and there.get("/api/me").status_code == 401  # the other session ended
    assert here.post("/api/sign-in", json={"email": org.preparer.email, "password": PASSWORD}).status_code == 401
    signed_in(site, org.preparer, "another long phrase")
    log = signed_in(site, org.auditor).get("/api/audit").text
    assert '"password":"changed"' in log and "another long phrase" not in log and "scrypt" not in log


def test_the_first_password_is_replaced_by_the_person(app_db, org):
    site = fresh(app_db)
    boss = signed_in(site, org.admin)
    mail = f"new@{org.tag}.test"
    u = boss.post("/api/users", json={"email": mail, "name": "New", "password": "given by the boss", "role": "preparer"}).json()["id"]
    c = TestClient(site)
    assert c.post("/api/sign-in", json={"email": mail, "password": "given by the boss"}).status_code == 200
    assert c.get("/api/me").json()["must_change"] and c.get("/api/runs").status_code == 403 and c.post("/api/runs", json={}).status_code == 403
    assert c.post("/api/password", json={"current": "given by the boss", "new": "only mine from now"}).status_code == 200
    assert not c.get("/api/me").json()["must_change"] and c.get("/api/runs").status_code == 200
    assert boss.post(f"/api/users/{u}/password", json={"password": "given once more"}).status_code == 200
    assert c.get("/api/me").status_code == 401 and TestClient(site).post("/api/sign-in", json={"email": mail, "password": "only mine from now"}).status_code == 401


def test_a_person_who_leaves(app_db, org, two):
    site = fresh(app_db)
    boss, gone = signed_in(site, org.admin), signed_in(site, org.preparer)
    act = lambda who, **k: boss.post(f"/api/users/{who.user_id}", json=k).status_code
    assert act(org.preparer, active=False) == 200 and gone.get("/api/me").status_code == 401
    assert TestClient(site).post("/api/sign-in", json={"email": org.preparer.email, "password": PASSWORD}).status_code == 401
    assert act(org.preparer, active=True) == 200 and signed_in(site, org.preparer).get("/api/me").json()["role"] == "preparer"
    assert act(org.preparer, role="auditor") == 200 and signed_in(site, org.preparer).get("/api/me").json()["role"] == "auditor"
    assert act(org.admin, active=False) != 200 and act(org.admin, role="auditor") != 200 and boss.get("/api/me").json()["role"] == "admin"  # one administrator always stays
    assert act(two[1].preparer, active=False) != 200 and signed_in(site, two[1].preparer)  # another organisation is out of reach
    assert boss.post(f"/api/users/{two[1].preparer.user_id}/password", json={"password": "five odd words here"}).status_code != 200


def test_the_database_itself_refuses(app_db, org):
    """The same rules hold when somebody gets past the program."""
    h = identity.hash_password("a stolen account")
    for who, q in ((org.preparer, "select password_set(:a, :h, null)"), (org.preparer, "select person_change(:p, 'admin', true)"), (org.preparer, "select person_change(:a, 'auditor', null)"), (org.admin, "select person_change(:a, 'reviewer', null)"),
                   (org.admin, "update membership set role = 'reviewer' where user_id = :a"), (org.admin, "delete from membership where user_id = :p"), (org.admin, "select password_hash from app_user"), (org.admin, "update app_user set active = true"), (org.preparer, "select * from user_session")):
        try:
            with work(app_db, who.org_id, who.user_id) as c:
                c.execute(text(q), {k: v for k, v in {"a": org.admin.user_id, "p": org.preparer.user_id, "h": h}.items() if f":{k}" in q})
        except DBAPIError:
            continue
        pytest.fail(f"The database allowed: {q}")


def test_a_session_ends_when_nobody_works(app_db, org, owner):
    c = signed_in(fresh(app_db), org.reviewer)
    def seen(minutes):
        with owner.begin() as d:
            d.execute(text("update user_session set seen_at = now() - make_interval(mins => :m) where user_id = :u"), {"m": minutes, "u": org.reviewer.user_id})
    seen(identity.IDLE_MINUTES - 5)
    assert c.get("/api/me").status_code == 200
    with owner.connect() as d:
        assert d.execute(text("select max(seen_at) > now() - interval '1 minute' from user_session where user_id = :u"), {"u": org.reviewer.user_id}).scalar()  # work keeps it open
    seen(identity.IDLE_MINUTES + 1)
    assert c.get("/api/me").status_code == 401


def test_guessing_many_accounts_is_slowed_down(app_db, org):
    site = fresh(app_db)
    c = TestClient(site)
    codes = [c.post("/api/sign-in", json={"email": f"n{i}@nowhere.test", "password": "a guess at random"}).status_code for i in range(identity.ADDRESS_TRIES + 2)]
    assert codes == [401] * identity.ADDRESS_TRIES + [429, 429]
    assert c.post("/api/sign-in", json={"email": org.admin.email, "password": PASSWORD}).status_code == 429
    d = identity.Door()
    d.wrong["old"].append(-1e9)
    d.check("old")
    assert "old" not in d.wrong  # old attempts are forgotten


def test_only_a_few_passwords_are_checked_at_once():
    d = identity.Door()
    d.places.acquire(), d.places.acquire(), d.places.acquire(), d.places.acquire()
    keep, d.places.acquire = d.places.acquire, lambda timeout: keep(timeout=0.01)
    with pytest.raises(identity.TooMany), d:
        pass


def test_failed_sign_ins_are_in_the_history(app_db, org):
    site = fresh(app_db)
    for _ in range(identity.TRIES):
        TestClient(site).post("/api/sign-in", json={"email": org.preparer.email, "password": "a wrong password"})
    log = [x["action"] for x in signed_in(site, org.auditor).get("/api/audit").json()]
    assert log.count("sign_in_failed") == identity.TRIES - 1 and log.count("account_locked") == 1


def test_easy_passwords_are_refused():
    for p in ("password12345", "Password2026!", "qwertyuiop12", "123456789012", "abababababab", "my-camellia-2026"):
        with pytest.raises(ValueError):
            identity.good_password(p, "camellia@x.test")
    assert identity.good_password("three green chairs", "camellia@x.test")


def test_requests_that_did_not_come_from_the_screens(app_db, org):
    c = TestClient(fresh(app_db, hosts=config.HERE, secure_cookie=True), base_url="http://localhost:5720")
    ok = c.get("/api/health")
    assert ok.status_code == 200 and "max-age" in ok.headers["Strict-Transport-Security"] and "frame-ancestors 'none'" in ok.headers["Content-Security-Policy"]
    for name in ("evil.test", "localhost.evil.test", "127.0.0.1.evil.test:5720", ""):
        assert c.get("/api/health", headers={"Host": name}).status_code == 421, name  # a page that points its own name at this computer
    body = {"email": org.admin.email, "password": PASSWORD}
    for h, code in (({"Sec-Fetch-Site": "cross-site"}, 403), ({"Sec-Fetch-Site": "same-site"}, 403), ({"Content-Type": "text/plain"}, 415)):
        r = c.post("/api/sign-in", content=json.dumps(body), headers={"Content-Type": "application/json", **h})
        assert r.status_code == code and r.headers["X-Content-Type-Options"] == "nosniff"  # refused answers are protected too
    assert "secure" in c.post("/api/sign-in", json=body).headers["set-cookie"].lower()
    assert c.get("/openapi.json").status_code == 404


def test_a_refusal_never_repeats_what_was_typed(app_db):
    r = TestClient(fresh(app_db)).post("/api/sign-in", json={"email": "a@b.test", "password": "my secret words" * 20})
    assert r.status_code == 422 and "my secret" not in r.text and "password" in r.text


def test_upload_limits(app_db, org, tmp_path, monkeypatch):
    site = fresh(app_db)
    c = signed_in(site, org.preparer)
    assert TestClient(site).post("/api/runs", content=b" " * (web.MAX_BODY + 1), headers={"Content-Type": "application/json"}).status_code == 413  # before the sign-in is looked at
    assert c.post("/api/runs", content=iter([b"{}"]), headers={"Content-Type": "application/json"}).status_code == 413  # a body of unknown length
    monkeypatch.setattr(web.files, "MAX_FILE", 1000)
    monkeypatch.setattr(cases, "MAX_FILE", 1000)
    h = {"Content-Type": "application/octet-stream", "X-File-Name": "a.csv"}
    assert c.post(f"/api/imports?source={org.source}", content=b"x" * 1001, headers=h).status_code == 413
    assert c.post("/api/evidence?case=1", content=b"x" * 1001, headers=h).status_code == 413


def test_strange_values_never_break_the_program(app_db, org):
    c = signed_in(create(app_db), org.preparer)
    for find in ("\x00", "%", "'; drop table txn; --", "\\", "‮", "a" * 5000):
        assert c.get(f"/api/runs/{NO}/matches", params={"find": find}).status_code in (200, 404, 422), repr(find[:9])
    for p in ("/api/cases/99999999999999999999999", "/api/records/99999999999999999999999", f"/api/runs/{NO}/open?after=99999999999999999999", "/api/cases?before=-99999999999999999999", "/../../etc/passwd", "/assets/..%2f..%2fcore/config.py", "/%2e%2e/setup.py"):
        r = c.get(p)
        assert r.status_code in (200, 404, 422) and "import " not in r.text[:300] and "root:" not in r.text, p
    for body in (b"{", b"[]", b"null", b'{"entity_id":"' + b"\\u0000" * 36 + b'"}', b"[" * 5000, b"\xff\xfe"):
        assert c.post("/api/runs", content=body, headers={"Content-Type": "application/json"}).status_code in (400, 422), body[:20]


def test_card_numbers_in_text():
    for s in (PAN, "card 4111 1111 1111 1111 paid", "4111-1111-1111-1111", "٤١١١١١١١١١١١١١١١", "5555555555554444,", "378282246310005", "(4111111111111111)", "6011000990139424",
              "5000 4111 1111 1111 1111", f"{PAN}\n5123456789012340\n5123456789012341", "SA03 8000 0000 6080 1016 7519 4111 1111 1111 1111"):
        assert values.holds_card(s), s
    for s in ("411111******1111", "1111", "RRN 700000000001", "4111111111111112", "SA0380000000608010167519", "41111111111111110000", "12.4111111111111111", "2026-03-01 1,250.00"):
        assert not values.holds_card(s), s


def test_an_account_number_is_not_a_card():
    rnd = random.Random(8)
    for bank in ("80", "10", "20", "30", "45", "55", "60", "65"):
        for _ in range(500):
            rest = bank + "".join(rnd.choices("0123456789", k=18))
            iban = f"SA{98 - int(rest + '281000') % 97:02}{rest}"
            for s in (iban, " ".join(iban[i:i + 4] for i in range(0, 24, 4))):
                assert not values.holds_card(f"Paid to {s}, thank you"), s


def test_a_long_list_of_references_is_not_refused_by_chance():
    rnd = random.Random(8)
    refs = "\n".join("4" + "".join(rnd.choices("0123456789", k=15)) for _ in range(400))
    assert not values.holds_card(refs)


def test_two_administrators_cannot_stop_each_other(app_db, org):
    import threading
    from revenueos.identity import service as identity
    one = org.admin
    mail = f"second-{uuid.uuid4().hex[:8]}@example.test"
    two = identity.Person(identity.add_user(app_db, one, mail, "Second", PASSWORD, "admin", first=False), one.org_id, "admin", "Second", mail)
    done, gate = [], threading.Barrier(2)

    def stop(me, other):
        gate.wait()
        try:
            identity.change_person(app_db, me, other.user_id, active=False)
            done.append(me)
        except Exception as e:
            assert "administrator" in str(e)
    both = [threading.Thread(target=stop, args=x) for x in ((one, two), (two, one))]
    [t.start() for t in both], [t.join() for t in both]
    assert len(done) == 1


def test_a_sign_in_cannot_outlive_a_new_password(app_db, org):
    from revenueos.identity import service as identity
    with work(app_db) as c:
        old = c.execute(text("select password_hash from auth_lookup(:e)"), {"e": org.preparer.email}).scalar()
    assert identity.open_session(app_db, org.id, org.preparer.user_id, old)
    identity.reset_password(app_db, org.admin, org.preparer.user_id, "another long first word")
    with pytest.raises(identity.SignInError):
        identity.open_session(app_db, org.id, org.preparer.user_id, old)


def office(name, body):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(name, body)
    return b.getvalue()


def mail(body, kind="plain", file=None, name="list.xlsx"):
    m = EmailMessage()
    m["Subject"] = "Invented"
    m.set_content(body, subtype=kind, cte="base64")
    if file:
        m.add_attachment(file, maintype="application", subtype="octet-stream", filename=name)
    return m.as_bytes()


def test_card_numbers_never_enter_a_case(app_db, org, owner, tmp_path):
    small(app_db, org, tmp_path)
    go(app_db, org)
    c = signed_in(create(app_db), org.preparer)
    case = c.get("/api/cases").json()
    case = (case["rows"] if isinstance(case, dict) else case)[0]["id"]
    split = f"<w:p><w:r><w:t>{PAN[:8]}</w:t></w:r><w:r><w:t>{PAN[8:]}</w:t></w:r></w:p>"  # Word cuts numbers into pieces
    send = lambda name, body, note="": c.post(f"/api/evidence?case={case}", content=body, headers={"Content-Type": "application/octet-stream", "X-File-Name": name, "X-Note": note})
    for name, body in (("a.csv", f"n\n{PAN}".encode()), ("a.txt", f"card {PAN}".encode()), ("a.docx", office("word/document.xml", split)), ("a.xlsx", office("xl/sharedStrings.xml", f"<si><t>{PAN}</t></si>")), (f"{PAN}.txt", b"x"),
                       ("b.docx", office("word/document.xml", f"<w:p><w:r><w:t>{PAN}</w:t><w:tab/><w:t>250.00</w:t></w:r></w:p>")),
                       ("a.eml", mail(f"بطاقة {PAN}")), ("b.eml", mail(f"<table><tr><td>{PAN}</td><td>250</td></tr></table>", "html")), ("c.eml", mail("see the file", file=office("xl/sharedStrings.xml", f"<si><t>{PAN}</t></si>")))):
        r = send(name, body)
        assert r.status_code == 422 and "last four" in r.json()["detail"] and PAN not in r.text, name
    assert send("a.txt", b"x", PAN).status_code == 422
    for kind in ("utf-16", "utf-16-le"):  # text with two bytes for each letter is not accepted at all, but it is searched inside an e-mail
        assert send("b.txt", f"card {PAN}".encode(kind)).status_code == 422
        assert cases._holds_card("d.eml", mail("see the file", file=f"n\t{PAN}\t5".encode(kind), name="list.csv"))
    assert send("a.docx", b"PK\x03\x04 broken").status_code == 422 and send("page.html", b"<script>").status_code == 422 and send("a.pdf", b"<script>").status_code == 422
    r = c.post(f"/api/cases/{case}/steps", json={"kind": "note", "note": f"card {PAN}"})
    assert r.status_code == 422 and PAN not in r.text  # the refusal does not repeat the number
    r = c.post(f"/api/imports?source={org.source}", content=b"Date,Amount,Reference\n2026-03-09,5,1\n", headers={"Content-Type": "application/octet-stream", "X-File-Name": f"{PAN}.csv"})
    assert r.status_code == 422 and PAN not in r.text
    good = send("a.txt", b"last four 1111")
    assert good.status_code == 201, good.text
    r = c.get(f"/api/evidence/{good.json()['id']}")
    assert r.headers["Content-Disposition"].startswith("attachment") and r.headers["Content-Type"] == "application/octet-stream"
    with owner.connect() as d:
        for t in ("audit_log", "exception_action", "evidence_file", "import_batch"):
            assert not d.execute(text(f"select count(*) from {t} x where x::text like :p"), {"p": f"%{PAN}%"}).scalar(), t


def test_it_never_opens_to_a_network_by_accident(monkeypatch):
    def ask(**k):
        for n in ("HOST", "NETWORK", "NAMES"):
            monkeypatch.delenv(f"REVENUEOS_{n}", raising=False)
        for n, v in k.items():
            monkeypatch.setenv(f"REVENUEOS_{n}", v)
        return config.network()
    assert ask() == ("127.0.0.1", config.HERE, False)
    for bad in ({"HOST": "0.0.0.0"}, {"HOST": "192.168.1.5"}, {"NETWORK": "https"}, {"NETWORK": "yes"}, {"NAMES": "a.test"}):
        with pytest.raises(config.NotSetUp):
            ask(**bad)
    assert ask(NETWORK="https", NAMES="Recon.Shop.test") == ("127.0.0.1", (*config.HERE, "recon.shop.test"), True)


def test_the_connection_file_is_private(tmp_path, monkeypatch):
    import os, subprocess
    monkeypatch.setattr(config, "FILE", tmp_path / "c" / "connection.json")
    config.save({"app": "one"})
    config.save({"app": "two"})
    assert config.url("app") == "two"
    if os.name == "nt":
        rules = [x for x in subprocess.run(["icacls", str(config.FILE)], capture_output=True, text=True).stdout.splitlines() if ":(" in x]
        assert len(rules) == 1 and "(I)" not in rules[0], rules
    else:
        assert config.FILE.stat().st_mode & 0o077 == 0
