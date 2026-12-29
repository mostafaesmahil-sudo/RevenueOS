import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from revenueos.tests.conftest import PASSWORD
from revenueos.api.app import COOKIE, FORMS, UPLOADS, create
from revenueos.core.db import work
from revenueos.identity import service as identity
from revenueos.identity.permissions import ROLES, Refused, need, need_second_person


@pytest.fixture(scope="module")
def site(app_db):
    return create(app_db)


def signed_in(site, person, password=PASSWORD):
    c = TestClient(site)
    r = c.post("/api/sign-in", json={"email": person.email, "password": password})
    assert r.status_code == 200, r.text
    return c


def test_roles_keep_duties_apart():
    can = lambda a: {r for r, x in ROLES.items() if a in x}
    assert can("decision.propose") == {"preparer"} and can("decision.approve") == {"reviewer"}
    assert can("user.manage") == can("reference.write") == {"admin"}
    assert ROLES["auditor"] <= {a for a in ROLES["auditor"] if a.endswith(".read")}
    with pytest.raises(Refused):
        need("nobody", "reference.read")
    with pytest.raises(Refused):
        need_second_person("u1", "u1")
    need_second_person("u1", "u2")


def test_every_page_needs_a_sign_in(site):
    c = TestClient(site)
    open_ = {"/api/health", "/api/sign-in", "/api/sign-out", "/api/start"}
    paths = [(m, r.path) for r in site.routes if getattr(r, "path", "").startswith("/api") for m in r.methods]
    assert len(paths) > 20
    for m, p in paths:
        if p not in open_:
            h = {"Content-Type": "application/octet-stream" if p in UPLOADS else "application/json"}
            assert c.request(m, p, content=b"{}", headers=h).status_code in (401, 422), (m, p)
            assert c.request(m, p, content=b"{}", headers=h, cookies={COOKIE: "made-up"}).status_code in (401, 422), (m, p)
    assert set(c.get("/api/start").json()) == {"demo", "version"} and c.get("/api/start").json()["demo"] is None
    assert c.get("/api/health").json()["ok"] and c.get("/docs").status_code == 404 and c.get("/api/me").status_code == 401


def test_who_may_change_the_lists(site, org):
    body = {"code": "P9", "name": "Provider 9", "kind": "both"}
    for role in ROLES:
        c = signed_in(site, getattr(org, role))
        assert c.get("/api/providers").status_code == 200
        assert c.post("/api/providers", json=body).status_code == (201 if role == "admin" else 403), role
        assert c.get("/api/audit").status_code == (403 if role == "preparer" else 200), role
        assert c.post("/api/users", json={"email": f"{role}2@{org.tag}.test", "name": "N", "password": "long enough 123", "role": "auditor"}).status_code == (201 if role == "admin" else 403)
    log = signed_in(site, org.auditor).get("/api/audit").json()
    assert sum(x["action"] == "refused" for x in log) == 7 and any(x["action"] == "sign_in" for x in log)


def test_all_lists_work_from_end_to_end(site, org):
    c = signed_in(site, org.admin)
    cal = c.post("/api/calendars", json={"name": "KSA", "weekend": [5, 6]}).json()["id"]
    send = {"entities": {"code": "E2", "name": "Two", "country": "SA", "currency": "SAR"}, "branches": {"entity_id": org.entity, "code": "B2", "name": "Two"}, "providers": {"code": "P2", "name": "Two", "kind": "acquirer"}, "holidays": {"calendar_id": cal, "day": "2026-03-08", "name": "Holiday"},
            "methods": {"code": "MADA", "name": "mada", "family": "card"}, "accounts": {"entity_id": org.entity, "bank_name": "Bank", "number": "2002", "currency": "SAR"}, "terminals": {"provider_id": org.provider, "branch_id": org.branch, "code": "T1"}, "sources": {"kind": "provider", "name": "Card file 2", "provider_id": org.provider, "entity_id": org.entity, "currency": "SAR"},
            "channels": {"provider_id": org.provider, "code": "900100", "channel": "Shops"}, "ledger-accounts": {"entity_id": org.entity, "code": "1201", "name": "Card sales", "role": "clearing", "channel": "Shops"}}
    assert set(send) | {"calendars"} == set(FORMS)
    for name, body in send.items():
        r = c.post(f"/api/{name}", json=body)
        assert r.status_code == 201, (name, r.text)
        assert any(all(str(x[k]) == str(v) for k, v in body.items()) for x in c.get(f"/api/{name}").json()), name
        again = c.post(f"/api/{name}", json=body)
        assert (again.status_code, again.json()["detail"]) == (409, "This already exists"), name
    assert c.post("/api/branches", json={"entity_id": org.branch, "code": "B3", "name": "x"}).json()["detail"] == "A linked record was not found"
    assert c.post("/api/sources", json={"kind": "bank", "name": "No account"}).status_code == 409
    assert c.post("/api/sources", json={"kind": "pos", "name": "No currency"}).status_code == 422
    assert c.post("/api/providers", json={"code": "P3", "name": "x", "kind": "both", "org_id": org.id}).status_code == 422  # unknown fields are refused


def test_another_organisation_is_invisible(site, two):
    a, b = two
    c = signed_in(site, a.admin)
    assert b.branch not in c.get("/api/branches").text and b.tag not in c.get("/api/audit").text
    assert c.post("/api/branches", json={"entity_id": b.entity, "code": "X", "name": "X"}).status_code == 409


def test_wrong_passwords_lock_the_account(site, org, owner):
    c = TestClient(site)
    bad = {"email": org.preparer.email, "password": "wrong password!"}
    first = c.post("/api/sign-in", json=bad)
    unknown = c.post("/api/sign-in", json={"email": "nobody@nowhere.test", "password": "wrong password!"})
    assert first.status_code == unknown.status_code == 401 and first.json() == unknown.json()
    for _ in range(identity.TRIES - 1):
        c.post("/api/sign-in", json=bad)
    good = {"email": org.preparer.email, "password": PASSWORD}
    assert c.post("/api/sign-in", json=good).status_code == 401  # locked, even with the right password
    with owner.begin() as d:
        d.execute(text("update app_user set locked_until = now() - interval '1 second' where id = :u"), {"u": org.preparer.user_id})
    assert c.post("/api/sign-in", json=good).status_code == 200


def test_sessions_end(site, org, owner):
    c = signed_in(site, org.preparer)
    assert c.get("/api/me").json()["role"] == "preparer"
    token = c.cookies[COOKIE]
    with owner.connect() as d:
        assert not d.execute(text("select count(*) from user_session where token_hash = :t"), {"t": token}).scalar()  # only the fingerprint is stored
    c.post("/api/sign-out", json={})
    assert TestClient(site, cookies={COOKIE: token}).get("/api/me").status_code == 401
    for change in ("update user_session set expires_at = now() where user_id = :u", "update app_user set active = false where id = :u", "delete from membership where user_id = :u"):
        c = signed_in(site, org.reviewer) if "active" not in change else signed_in(site, org.auditor)
        u = org.reviewer.user_id if "active" not in change else org.auditor.user_id
        with owner.begin() as d:
            d.execute(text(change), {"u": u})
        assert c.get("/api/me").status_code == 401, change


def test_requests_from_plain_forms_are_refused(site, org):
    c = signed_in(site, org.admin)
    assert c.post("/api/providers", data={"code": "x"}).status_code == 415
    r = c.get("/api/me")
    assert r.headers["X-Frame-Options"] == "DENY" and "no-store" in r.headers["Cache-Control"]
    cookie = TestClient(site).post("/api/sign-in", json={"email": org.admin.email, "password": PASSWORD}).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_passwords():
    h = identity.hash_password("a long password")
    assert identity.check_password("a long password", h) and not identity.check_password("a long passworD", h) and h != identity.hash_password("a long password")
    with pytest.raises(ValueError):
        identity.hash_password("short")


def test_the_setup_command(server, tmp_path, monkeypatch, capsys, urls):
    """The command the owner will run: a wrong password changes nothing, and nothing existing is replaced."""
    from revenueos import __main__ as cli
    from revenueos.core import config
    monkeypatch.setattr(config, "FILE", tmp_path / "c" / "connection.json")
    monkeypatch.setenv("PGHOST", server.host), monkeypatch.setenv("PGPORT", str(server.port))
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_: "wrong")
    with pytest.raises(SystemExit, match="did not accept this password"):
        cli.main(["setup"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_: server.password)
    with pytest.raises(SystemExit, match="already exists"):
        cli.main(["setup"])
    assert not config.FILE.exists()
    with pytest.raises(config.NotSetUp):
        config.url("app")


def test_the_program_starts_as_the_owner_will_start_it(server, urls, tmp_path, monkeypatch, capsys):
    """setup is done; now `admin`, `upgrade` and `serve`, with a real browser request."""
    import json, os, socket, subprocess, sys, time, urllib.request
    from pathlib import Path
    from revenueos import __main__ as cli
    from revenueos.core import config
    f = tmp_path / "connection.json"
    f.write_text(json.dumps(urls))
    monkeypatch.setattr(config, "FILE", f)
    answers = iter(["Demo Retail", "sar", "first@demo.test", "First Person"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_: PASSWORD)
    cli.main(["admin"])
    cli.main(["upgrade"])
    assert "You can sign in" in capsys.readouterr().out
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([sys.executable, "-m", "revenueos", "serve"], cwd=Path(__file__).resolve().parents[2], env={**os.environ, "REVENUEOS_CONFIG": str(f), "REVENUEOS_PORT": str(port)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                assert json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2))["ok"]
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("the program did not start")
        q = urllib.request.Request(f"http://127.0.0.1:{port}/api/sign-in", json.dumps({"email": "First@Demo.test", "password": PASSWORD}).encode(), {"Content-Type": "application/json"})
        assert "revenueos_session=" in urllib.request.urlopen(q, timeout=10).headers["Set-Cookie"]
    finally:
        p.kill()
        p.wait()
