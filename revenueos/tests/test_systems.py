"""A sales system and an accounting system that are read directly: the same check as a file, whole days or nothing, and no key anywhere it does not belong."""
import json, os
from datetime import date, datetime
from decimal import Decimal as D

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos.core import config, keys
from revenueos.core.db import work
from revenueos.identity import service as identity
from revenueos.imports import check, service as imports
from revenueos.systems import netsuite, service as systems, web, wire
from revenueos.tests import systems as fake
from revenueos.tests.conftest import PASSWORD

A, Z = date(2026, 3, 1), date(2026, 3, 31)


@pytest.fixture(autouse=True)
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FILE", tmp_path / "connection.json")
    return tmp_path / "keys"


def ledger(app_db, o):
    with work(app_db, o.id, o.admin.user_id) as c:
        return str(c.execute(text("insert into data_source(org_id, kind, name, entity_id, currency) values (:o, 'ledger', 'Books', :e, 'SAR') returning id"), {"o": o.id, "e": o.entity}).scalar())


def ask(app_db, o, sql, **k):
    with work(app_db, o.id, o.admin.user_id) as c:
        return c.execute(text(sql), k).all()


def bring(app_db, o, i, a=A, z=Z):
    systems.bring(app_db, o.preparer, i, a, z, wait=True)
    p = next(x for x in systems.listing(app_db, o.preparer) if str(x["id"]) == i)["pulls"][0]
    return p["answer"], p["rows_read"], p["said"]


OLD = {"way": "old", "database": "shop", "login": "reader@example.test"}


@pytest.mark.parametrize("way", ["19", "old"])
def test_the_ledger_of_odoo(app_db, org, way, monkeypatch):
    monkeypatch.setattr("revenueos.systems.odoo.PAGE", 3)  # so the pages are tried
    with fake.odoo(fake.books(), way=way) as s:
        i = systems.add(app_db, org.admin, ledger(app_db, org), "odoo", {"address": s.url, "way": way, **(OLD if way == "old" else {})}, {"key": "odoo-key-1"})["id"]
        assert systems.test(app_db, org.admin, i)["company"] == "Invented Shops"
        assert bring(app_db, org, i) == ("saved", 7, "")
        assert bring(app_db, org, i) == ("nothing new", 7, "")
    got = ask(app_db, org, "select account_code, entry_date, amount, document, description, currency from ledger_entry order by id")
    assert len(got) == 7 and got[0] == ("120100", date(2026, 3, 10), D("100.1"), "INV/00001", "Sales; day 1 | card", "SAR")  # no draft, no other company, no other month
    assert sum(r.amount for r in got) == D("2352.65")
    [(titles, cells, name)] = ask(app_db, org, "select b.titles, r.cells, b.file_name from import_batch b join source_row r on r.batch_id = b.id where r.row_no = 2")
    assert dict(zip(titles, cells))["Debit"] == "100.1" and name == "Odoo, Books, 2026-03-01 to 2026-03-31"  # the original row is kept, as from a file


def test_a_changed_record_is_never_counted_twice(app_db, org):
    t = fake.books()
    with fake.odoo(t) as s:
        i = systems.add(app_db, org.admin, ledger(app_db, org), "odoo", {"address": s.url, "way": "19"}, {"key": "odoo-key-1"})["id"]
        assert bring(app_db, org, i)[0] == "saved"
        t["account.move.line"].append({**t["account.move.line"][0], "id": 90, "move_name": "INV/00090", "debit": 40.0})
        assert bring(app_db, org, i)[:2] == ("saved", 8)  # only the new one is added
        assert ask(app_db, org, "select count(*), sum(amount) from ledger_entry")[0] == (8, D("2392.65"))
        t["account.move.line"][1]["debit"] = 999.0
        answer, n, said = bring(app_db, org, i)
        assert answer == "refused" and said.startswith("1 records that were saved before") and ask(app_db, org, "select count(*) from ledger_entry") == [(8,)]
        for (b,) in ask(app_db, org, "select id from import_batch where status = 'finished' order by created_at desc"):  # the newest first: an older file cannot be taken back while a newer one repeats its rows
            imports.take_back(app_db, org.preparer, str(b), "changed in the system")
        assert bring(app_db, org, i)[:2] == ("saved", 8)
    with work(app_db, org.id, org.admin.user_id) as c:
        assert c.execute(text("select sum(e.amount) from ledger_entry e join source_row r on r.id = e.source_row_id join import_batch b on b.id = r.batch_id where b.status = 'finished'")).scalar() == D("3191.45")


def test_the_till_of_odoo_in_the_time_of_the_shop(app_db, org):
    sales = [("2026-02-28 20:59:59", 5.0, "r0", 5), ("2026-02-28 21:00:00", 50.0, "r1", 5), ("2026-03-31 20:59:59", 60.25, "r2", 5), ("2026-03-31 21:00:00", 7.0, "r3", 5), ("2026-03-05 10:00:00", 8.0, "r4", 6), ("2026-03-06 09:30:00", -20.0, "r5", 5), ("2026-03-07 09:30:00", 12.0, False, 5), ("2026-03-07 09:30:00", 12.0, False, 5)]
    with fake.odoo(fake.till(sales)) as s:
        i = systems.add(app_db, org.admin, org.source, "odoo", {"address": s.url, "way": "19", "what": "till"}, {"key": "odoo-key-1"})["id"]
        assert bring(app_db, org, i) == ("saved", 5, "")
        assert bring(app_db, org, i) == ("nothing new", 5, "")  # also the two payments without a reference are known again
        got = ask(app_db, org, "select txn_date, txn_time::text, amount, reference, kind, scheme, branch_id is not null from txn order by txn_date, reference, id")
        assert [(str(r[0]), r[1], r[2], r[3], r[4]) for r in got] == [("2026-03-01", "00:00:00", D("50"), "R1", "sale"), ("2026-03-06", "12:30:00", D("-20"), "R5", "refund"), ("2026-03-07", "12:30:00", D("12"), "", "sale"), ("2026-03-07", "12:30:00", D("12"), "", "sale"), ("2026-03-31", "23:59:59", D("60.25"), "R2", "sale")]
        assert all(r[5] == "visa" and r[6] for r in got)


def test_several_companies_are_never_mixed(app_db, org):
    t = fake.books()
    t["res.company"].append({"id": 2, "name": "Other", "currency_id": [1, "USD"]})
    with fake.odoo(t) as s:
        i = systems.add(app_db, org.admin, ledger(app_db, org), "odoo", {"address": s.url, "way": "19"}, {"key": "odoo-key-1"})["id"]
        with pytest.raises(wire.Trouble, match="several companies") as e:
            systems.test(app_db, org.admin, i)
        assert e.value.theirs == "1: Invented Shops, 2: Other"
        assert bring(app_db, org, i)[0] == "refused"
        systems.change(app_db, org.admin, i, {"address": s.url, "way": "19", "company": "2"})  # the same address: the key stays
        with pytest.raises(wire.Trouble, match="currency"):
            systems.test(app_db, org.admin, i)
        systems.change(app_db, org.admin, i, {"address": s.url, "way": "19", "company": "1", "accounts": "110200"})
        assert bring(app_db, org, i)[:2] == ("saved", 1)


LINES = [("2026-03-02", 1, 10.5, 4)] + [(f"2026-03-{1 + n % 28:02}", 1 + n % 3, (-1) ** n * (n + 0.25), 4) for n in range(2, 2300)] + [("2026-04-05", 1, 66.0, 4), ("2026-04-05", 1, 65.0, 4), ("2026-03-05", 1, 77.0, 5)]


@pytest.mark.parametrize("way", ["m2m", "tba"])
def test_the_ledger_of_netsuite(app_db, org, way, monkeypatch):
    secret = {"consumer_key": "ck-1234", "consumer_secret": "cs-1234", "token": "tk-1234", "token_secret": "ts-1234"} if way == "tba" else None
    n = fake.Netsuite(LINES, lambda: ask(app_db, org, "select settings ->> 'certificate' from connection")[0][0], secret, no_reference=way == "tba")
    with fake.Site(n.answer) as s:
        monkeypatch.setattr(netsuite, "host", lambda x: s.url)
        mine = {"account": "1234567_SB1", "way": way, "client": "client-1", "subsidiary": "4"}
        i = systems.add(app_db, org.admin, ledger(app_db, org), "netsuite", mine, secret or {})["id"]
        if way == "m2m":
            assert not systems.listing(app_db, org.admin)[0]["ready"]
            with pytest.raises(wire.Trouble, match="certificate"):
                systems.test(app_db, org.admin, i)
            systems.change(app_db, org.admin, i, {**mine, "certificate_id": "cert-7"})
        assert systems.test(app_db, org.admin, i)["company"] == "Invented Shops"
        wanted = [x for x in LINES if x[3] == 4 and x[0] < "2026-04"]
        assert bring(app_db, org, i) == ("saved", len(wanted), "")
    assert ask(app_db, org, "select count(*), sum(amount) from ledger_entry")[0] == (len(wanted), sum(D(str(x[2])) for x in wanted))
    assert {r[0] for r in ask(app_db, org, "select distinct account_code from ledger_entry")} == {"120100", "110200", "3"}
    assert len([a for a in s.asked if b"rownum <= 1000" in a[3]]) == 3 and (len(n.tokens) == 2 if way == "m2m" else not n.tokens)


def test_the_signature_of_the_older_way_is_the_standard_one():
    """The example of the standard itself (RFC 5849 rules) worked out by hand with another program: HMAC-SHA256 over the sorted, encoded parts."""
    import base64, hashlib, hmac
    k = {"consumer_key": "a b", "consumer_secret": "s&1", "token": "t/2", "token_secret": "z=3"}
    got = netsuite.oauth1({"account": "12_sb1"}, k, "POST", "https://x.test/q", {"limit": 5}, 1700000000, "abc")
    base = "POST&https%3A%2F%2Fx.test%2Fq&limit%3D5%26oauth_consumer_key%3Da%2520b%26oauth_nonce%3Dabc%26oauth_signature_method%3DHMAC-SHA256%26oauth_timestamp%3D1700000000%26oauth_token%3Dt%252F2%26oauth_version%3D1.0"
    want = base64.b64encode(hmac.new(b"s%261&z%3D3", base.encode(), hashlib.sha256).digest()).decode()
    assert f'oauth_signature="{want.replace("+", "%2B").replace("/", "%2F").replace("=", "%3D")}"' in got and 'realm="12_SB1"' in got


ORDERS = [{"id": n, "paid_at": f"2026-03-{n:02}T22:30:00Z", "store": {"name": "Branch"}, "payments": [{"amount": 1050 + n, "rrn": f"90{n}", "type": "visa"}] + ([{"amount": 500, "rrn": "", "type": "cash"}] if n == 2 else [])} for n in range(1, 8)]
WEB = {"sign": "bearer", "rows": "data", "each": "payments", "small": True}
FIELDS = {"date": "paid_at", "amount": "payments.amount", "reference": "payments.rrn", "method": "payments.type", "branch": "store.name"}


@pytest.mark.parametrize("next_", ["links.next", ""])
def test_any_other_system(app_db, org, next_):
    with fake.shop(ORDERS) as s:
        mine = {**WEB, "address": s.url + "/orders?from={from}&to={to}" + ("" if next_ else "&page={page}"), "next": next_}
        i = systems.add(app_db, org.admin, org.source, "web", mine, {"key": "web-key-1"})["id"]
        assert not systems.listing(app_db, org.admin)[0]["ready"] and bring(app_db, org, i)[0] == "refused"
        i7 = lambda: web.test({**mine}, {"key": "web-key-1"}, "pos", "SAR", systems.ZoneInfo("Asia/Riyadh"), A, Z)
        assert {"name": "payments.rrn", "value": "901"} in i7()["fields"]
        systems.change(app_db, org.admin, i, {**mine, "fields": FIELDS})
        assert bring(app_db, org, i, date(2026, 3, 3), date(2026, 3, 6))[:2] == ("saved", 5)  # 22:30 in UTC is the next day in the shop
        got = ask(app_db, org, "select txn_date, txn_time::text, amount, reference from txn order by txn_date, reference")
        assert (got[0].txn_date, got[0].txn_time, got[0].amount, got[1].reference) == (date(2026, 3, 3), "01:30:00", D("5"), "902") and {r.txn_date.day for r in got} == {3, 4, 5, 6}
        assert bring(app_db, org, i)[:2] == ("saved", 8) and ask(app_db, org, "select count(*) from txn") == [(8,)]


def test_a_next_page_somewhere_else_never_gets_the_key(app_db, org):
    with fake.Site(lambda *a: (200, {"data": [{"d": "2026-03-01"}]})) as other, fake.Site(lambda *a: (200, {"data": [{"d": "2026-03-01"}], "next": other.url + "/x"})) as s:
        i = systems.add(app_db, org.admin, org.source, "web", {"sign": "bearer", "address": s.url + "/{from}", "rows": "data", "next": "next", "fields": {"date": "d", "amount": "d"}}, {"key": "web-key-1"})["id"]
        assert "another address" in bring(app_db, org, i)[2] and not other.asked
    with fake.Site(lambda *a: (302, b"", {"Location": other.url})) as s:
        with pytest.raises(wire.Trouble, match="leads to another"):
            wire.Line(s.url).ask("GET", "/", None, {"Authorization": "x"})
        assert not other.asked


def test_the_key_is_nowhere_but_in_its_own_place(app_db, org, owner, place):
    with fake.odoo(fake.books(), key="very-secret-77") as s:
        i = systems.add(app_db, org.admin, ledger(app_db, org), "odoo", {"address": s.url, "way": "19"}, {"key": "very-secret-77"})["id"]
        assert bring(app_db, org, i)[0] == "saved"
        kept = (place / i).read_bytes()
        assert (b"very-secret" in kept) == (os.name != "nt") and keys.load(i)["key"] == "very-secret-77"
        with owner.connect() as c:
            for (t,) in c.execute(text("select tablename from pg_tables where schemaname = 'public'")).all():
                assert not c.execute(text(f"select count(*) from {t} x where cast(x.* as text) like '%very-secret%'")).scalar(), t
        assert "very-secret" not in str(systems.listing(app_db, org.admin)) and systems.listing(app_db, org.preparer)[0]["settings"] is None
        with pytest.raises(wire.Trouble, match="write the key again"):  # another place does not get the old key
            systems.change(app_db, org.admin, i, {"address": s.url.replace("127.0.0.1", "localhost"), "way": "19"})
        with work(app_db, org.id, org.admin.user_id) as c:  # also when somebody changes the database behind the program
            c.execute(text("""update connection set settings = settings || '{"address": "http://127.0.0.1:9"}' where id = :i"""), {"i": i})
        assert "write the key again" in bring(app_db, org, i)[2]
        systems.change(app_db, org.admin, i, active=False)
        assert not (place / i).exists()
        with pytest.raises(check.Refused):
            systems.bring(app_db, org.preparer, i, A, Z, wait=True)
    with fake.Site(lambda *a: (500, {"message": "the key very-secret-77 is wrong"})) as s, wire.Line(s.url, ["very-secret-77"]) as line, pytest.raises(wire.Trouble) as e:
        line.ask("GET", "/")
    assert e.value.theirs == "the key *** is wrong"


def test_which_addresses_are_allowed(monkeypatch):
    where = {"out.test": "8.8.8.8", "in.test": "10.0.0.5", "meta.test": "169.254.169.254", "six.test": "::ffff:169.254.169.254"}
    monkeypatch.setattr(wire.socket, "getaddrinfo", lambda h, p, **k: [(0, 0, 0, "", (where[h], p))])
    for bad, why in (("http://out.test", "https"), ("http://in.test", "https"), ("https://meta.test", "not allowed"), ("https://six.test", "not allowed"), ("https://a:b@out.test", "Write the address"), ("file:///c", "Write the address")):
        with pytest.raises(wire.Trouble, match=why):
            wire.place(bad)
    assert wire.place("https://in.test")[2] == "10.0.0.5"  # a system on the company's own network
    monkeypatch.setenv("REVENUEOS_OUTSIDE_ONLY", "1")
    with pytest.raises(wire.Trouble, match="not allowed"):
        wire.place("https://in.test")


def test_a_system_that_fails_leaves_nothing(app_db, org, monkeypatch):
    t = fake.books()
    monkeypatch.setattr("revenueos.systems.odoo.PAGE", 3)
    with fake.odoo(t) as s:
        i = systems.add(app_db, org.admin, ledger(app_db, org), "odoo", {"address": s.url, "way": "19"}, {"key": "wrong-key"})["id"]
        answer, n, said = bring(app_db, org, i)
        assert answer == "refused" and said.startswith("The system refused the key")
        systems.change(app_db, org.admin, i, key={"key": "odoo-key-1"})
        monkeypatch.setattr("revenueos.systems.odoo._ledger", lambda *a, real=__import__("revenueos.systems.odoo", fromlist=["x"])._ledger: (real(*a)[0], lambda: 8))
        assert "changed while they were read" in bring(app_db, org, i)[2]
    assert "did not answer" in bring(app_db, org, i)[2]
    assert ask(app_db, org, "select count(*) from import_batch") == [(0,)] and ask(app_db, org, "select count(*) from connection_pull") == [(3,)]
    busy = []
    with fake.Site(lambda *a: (429, {}, {"Retry-After": "0"}) if len(busy) < 2 and not busy.append(1) else (200, [1])) as s, wire.Line(s.url) as line:
        assert line.ask("GET", "/") == [1] and len(busy) == 2


def test_who_may_do_what(app_db, org, two):
    books, x = ledger(app_db, org), {"address": "http://127.0.0.1:9", "way": "19"}
    for who in (org.preparer, org.reviewer, org.auditor):
        with pytest.raises(PermissionError):
            systems.add(app_db, who, books, "odoo", x, {"key": "k-12345"})
    i = systems.add(app_db, org.admin, books, "odoo", x, {"key": "k-12345"})["id"]
    for who in (org.admin, org.reviewer, org.auditor):
        with pytest.raises(PermissionError):
            systems.bring(app_db, who, i, A, Z, wait=True)
    for source, system in ((org.bank, "odoo"), (org.card, "web"), (org.source, "netsuite")):
        with pytest.raises((check.Refused, wire.Trouble)):
            systems.add(app_db, org.admin, source, system, {**x, "account": "1", "client": "c", "subsidiary": "0"}, {"key": "k-12345"})
        with pytest.raises(DBAPIError), work(app_db, org.id, org.admin.user_id) as c:  # the database says so as well
            c.execute(text("insert into connection(org_id, source_id, system, settings, created_by) values (:o, :s, :y, '{}', :u)"), {"o": org.id, "s": source, "y": system, "u": org.admin.user_id})
    with pytest.raises(DBAPIError):  # one source has one connection
        systems.add(app_db, org.admin, books, "odoo", x, {"key": "k-12345"})
    assert systems.listing(app_db, two[0].admin) == []
    with work(app_db, org.id, org.admin.user_id) as c:
        other = str(c.execute(text("insert into legal_entity(org_id, code, name, country, currency) values (:o, 'E2', 'Second', 'SA', 'SAR') returning id"), {"o": org.id}).scalar())
    identity.set_companies(app_db, org.admin, org.preparer.user_id, [other])
    assert systems.listing(app_db, org.preparer) == []
    with pytest.raises(check.Refused):
        systems.bring(app_db, org.preparer, i, A, Z, wait=True)
    with work(app_db, org.id, org.preparer.user_id) as c:
        assert c.execute(text("select count(*) from connection_pull")).scalar() == 0


def test_each_morning_by_itself(app_db, org):
    t = fake.books(day="2026-03-10")
    due = lambda y, m, d, h=7: systems.once(app_db, datetime(y, m, d, h))
    with fake.odoo(t) as s:
        i = systems.add(app_db, org.admin, ledger(app_db, org), "odoo", {"address": s.url, "way": "19"}, {"key": "odoo-key-1"})["id"]
        assert due(2026, 3, 11) == 0  # closed until somebody asks for it
        systems.every_day(app_db, org.preparer, i, 3)
        assert due(2026, 3, 11, 5) == 0 and due(2026, 3, 11) == 1 and due(2026, 3, 11, 9) == 0
        p = systems.listing(app_db, org.admin)[0]["pulls"][0]
        assert (str(p["date_from"]), str(p["date_to"]), p["answer"], p["alone"], p["by"]) == ("2026-03-08", "2026-03-10", "saved", True, "preparer")
        assert due(2026, 3, 20) == 1  # after a holiday, no day is left out
        p = systems.listing(app_db, org.admin)[0]["pulls"][0]
        assert (str(p["date_from"]), str(p["date_to"]), p["answer"]) == ("2026-03-11", "2026-03-19", "nothing new")
        identity.change_person(app_db, org.admin, org.preparer.user_id, None, False)
        assert due(2026, 3, 21) == 0


def test_the_whole_way_through_the_screens(app_db, org):
    from fastapi.testclient import TestClient
    from revenueos.api.app import create
    import time
    site = create(app_db)
    who = lambda p: (c := TestClient(site), c.post("/api/sign-in", json={"email": p.email, "password": PASSWORD}))[0]
    boss, me = who(org.admin), who(org.preparer)
    with fake.odoo(fake.books()) as s:
        r = boss.post("/api/connections", json={"source_id": ledger(app_db, org), "system": "odoo", "settings": {"address": s.url, "way": "19"}, "key": {"key": "bad-key-9"}})
        i = r.json()["id"]
        r = boss.post(f"/api/connections/{i}/test", json={})
        assert r.status_code == 422 and r.json()["theirs"] == "Invalid apikey" and "bad-key-9" not in r.text
        assert boss.post(f"/api/connections/{i}", json={"key": {"key": "odoo-key-1"}}).status_code == 200
        assert boss.post(f"/api/connections/{i}/test", json={}).json()["company"] == "Invented Shops"
        assert me.post(f"/api/connections/{i}/bring", json={"date_from": "2026-03-01", "date_to": "2026-03-31"}).status_code == 202
        for _ in range(100):
            k = me.get("/api/connections").json()[0]
            if k["pulls"]:
                break
            time.sleep(0.1)
        assert k["pulls"][0]["answer"] == "saved" and me.get("/api/imports").json()[0]["id"] == k["pulls"][0]["batch_id"]
        assert me.post(f"/api/connections/{i}/bring", json={"date_from": "2026-01-01", "date_to": "2026-06-30"}).status_code == 422
        assert boss.post("/api/connections", json={"source_id": org.source, "system": "odoo", "settings": {"address": 5}, "key": {"key": "seen-key-5"}}).text.count("seen-key-5") == 0
