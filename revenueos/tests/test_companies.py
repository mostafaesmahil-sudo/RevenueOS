"""A person sees and changes only the companies an administrator gave them, on every page, by every address, and in the database itself."""
import json, re
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos.api.app import create
from revenueos.core.db import metadata, work
from revenueos.exceptions import service as ex
from revenueos.identity import service as identity
from revenueos.imports import check as ch, service as imports
from revenueos.matching import service as matching
from revenueos.reference import service as reference
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import CARD, bring, go, small, write

A, Z = date(2026, 3, 1), date(2026, 3, 31)
POS = ["Date", "Amount", "Reference", "Branch"]


@pytest.fixture
def world(app_db, org, tmp_path):
    """Company one with a run, and company two with its own branch, file and run. The preparer, reviewer and auditor get company two only."""
    small(app_db, org, tmp_path)
    org.run1 = go(app_db, org, as_of=Z)["id"]
    add = lambda what, **v: str(reference.add(app_db, org.admin, what, v)["id"])
    org.two = add("entities", code="E2", name="Second", country="SA", currency="SAR")
    org.branch2 = add("branches", entity_id=org.two, code="B2", name="Second branch")
    org.source2 = add("sources", kind="pos", name="Second sales", entity_id=org.two, currency="SAR")
    bring(app_db, org, org.source2, write(tmp_path / "two.csv", POS, ["2026-03-01", 70, "800001", "Second branch"]))
    org.run2 = matching.run(app_db, org.preparer, org.two, A, Z, as_of=Z)["id"]
    org.case1 = ex.cases(app_db, org.auditor, entity=org.entity)[0]["id"]
    org.site = create(app_db)
    for who in (org.preparer, org.reviewer, org.auditor):
        identity.set_companies(app_db, org.admin, who.user_id, [org.two])
    return org


def of_one(app_db, o):
    """For every table that says its company or its run: does this person still see something of company one?"""
    seen = {}
    with work(app_db, o.id, o.auditor.user_id) as c:
        for n, t in metadata.tables.items():
            if "entity_id" in t.c and n != "membership_entity":
                seen[n] = c.execute(text(f"select count(*) from {n} where entity_id = :e"), {"e": o.entity}).scalar()
            elif "run_id" in t.c and n not in ("ledger_match", "ledger_match_line", "ledger_open"):
                seen[n] = c.execute(text(f"select count(*) from {n} where cast(run_id as text) = :r"), {"r": str(o.run1)}).scalar()
        for n in ("txn_component", "txn_source"):
            seen[n] = c.execute(text(f"select count(*) from {n} x where not exists (select 1 from txn t where t.id = x.txn_id)")).scalar()
        seen["rows"] = c.execute(text("select count(*) from source_row where cast(cells as text) like '%70000%'")).scalar()
        seen["history"] = c.execute(text("select count(*) from audit_log where user_id <> :u and coalesce(after, before)->>'entity_id' = :e"), {"u": o.auditor.user_id, "e": o.entity}).scalar()
    return {k: v for k, v in seen.items() if v}


def test_the_database_shows_only_the_companies_of_the_person(app_db, world):
    o = world
    assert of_one(app_db, o) == {}
    with work(app_db, o.id, o.auditor.user_id) as c:
        assert [str(i) for i in c.execute(text("select id from legal_entity")).scalars()] == [o.two]
        assert c.execute(text("select count(*) from txn")).scalar() == 1 and c.execute(text("select count(*) from source_row")).scalar() == 1
    with work(app_db, o.id, o.admin.user_id) as c:  # the administrator sees both
        assert c.execute(text("select count(distinct entity_id) from txn")).scalar() == 2
    with pytest.raises(DBAPIError, match="row-level security"):  # and nothing can be written into the other company
        with work(app_db, o.id, o.preparer.user_id) as c:
            c.execute(text("insert into recon_run(org_id, entity_id, date_from, date_to, engine, limits, inputs, rules, input_print, created_by) values (:o, :e, :a, :a, 'x', '{}', '[]', '[]', 'x', :u)"), {"o": o.id, "e": o.entity, "a": A, "u": o.preparer.user_id})


def test_every_new_table_with_a_company_is_limited(app_db, owner):
    """A table that is added later cannot be forgotten."""
    with owner.connect() as c:
        limited = {r[0] for r in c.execute(text("select tablename from pg_policies where policyname = 'own_company'"))}
    need = {n for n, t in metadata.tables.items() if {"entity_id", "run_id", "decision_id", "case_id", "txn_id", "contract_id", "rule_id", "claim_id", "rate_id", "check_id", "close_id", "ledger_account_id"} & set(t.c.keys())} - {"membership_entity"}
    assert need <= limited, need - limited


def test_every_address_of_the_other_company_is_not_found(app_db, world):
    o = world
    boss, c = signed_in(o.site, o.admin), signed_in(o.site, o.auditor)
    batch1 = next(b["id"] for b in boss.get("/api/imports").json() if b["file"] == "pos.csv")
    with work(app_db, o.id, o.admin.user_id) as k:
        txn, group = k.execute(text("select min(id) from txn where entity_id = :e"), {"e": o.entity}).scalar(), k.execute(text("select min(id) from settlement where run_id = :r"), {"r": o.run1}).scalar()
    ids = {"run": o.run1, "batch": batch1, "case": o.case1, "record": txn, "settlement": group}
    tried = leaked = 0
    for r in o.site.routes:
        p = getattr(r, "path", "")
        if p.startswith("/api") and "GET" in r.methods and (names := re.findall(r"\{(\w+)\}", p)) and set(names) <= set(ids) and "bank-runs" not in p and "ai" not in p:
            url = re.sub(r"\{(\w+)\}", lambda m: str(ids[m[1]]), p) + ("?quality=accepted" if p.endswith("/rows") else "")
            mine, theirs = c.get(url), boss.get(url)
            tried += 1
            empty = mine.status_code == 404 or mine.json() in ([], {}) or not re.search("70000|Entity", mine.text)
            assert mine.status_code in (200, 404) and empty, (url, mine.text[:300])
            leaked += theirs.status_code == 200
    assert tried >= 12 and leaked >= 10  # the same addresses do answer to the administrator
    for path in ("/api/overview", "/api/group", "/api/runs", "/api/cases", "/api/cases/summary", "/api/imports", "/api/entities", "/api/branches", "/api/sources", "/api/decisions", "/api/fee-claims", "/api/audit"):
        a = c.get(path)
        assert a.status_code == 200 and o.entity not in a.text and str(o.run1) not in a.text, path
    g, all_ = c.get("/api/group").json(), boss.get("/api/group").json()
    assert g["limited"] and not all_["limited"]
    assert [x["name"] for x in g["currencies"][0]["companies"]] == ["Second"] and len(all_["currencies"][0]["companies"]) == 2
    assert c.get("/api/me").json()["companies"] == [o.two] and boss.get("/api/me").json()["companies"] is None


def test_nothing_of_the_other_company_can_be_done(app_db, world, tmp_path):
    o = world
    c = signed_in(o.site, o.preparer)
    assert c.post("/api/runs", json={"entity_id": o.entity, "date_from": "2026-03-01", "date_to": "2026-03-31"}).status_code >= 400
    assert c.post(f"/api/runs/{o.run1}/choose", json={"reason": "x"}).status_code == 404 and c.post(f"/api/runs/{o.run1}/check", json={}).status_code == 404
    assert c.post(f"/api/cases/{o.case1}", json={"action": "note", "note": "x"}).status_code >= 400
    with pytest.raises(Exception):
        bring(app_db, o, o.source, write(tmp_path / "x.csv", POS, ["2026-03-05", 9, "700100", "Branch"]))
    # a file of my company with a row of the other one is refused whole, and says so
    with pytest.raises(ch.Refused, match="1 rows of this file belong to a company that you do not work for"):
        bring(app_db, o, o.source2, write(tmp_path / "mix.csv", POS, ["2026-03-05", 9, "800100", "Second branch"], ["2026-03-05", 9, "700100", "Branch"]))
    bring(app_db, o, o.source2, write(tmp_path / "mine.csv", POS, ["2026-03-05", 9, "800100", "Second branch"]))
    assert matching.run(app_db, o.preparer, o.two, A, Z, as_of=Z)["totals"]["SAR"]["pos"]["total"]["count"] == 2


def test_a_file_with_two_companies(app_db, org, tmp_path):
    """Its rows are seen by their own company, its counts only by those who see all of it, and only they can take it back."""
    add = lambda what, **v: str(reference.add(app_db, org.admin, what, v)["id"])
    two = add("entities", code="E2", name="Second", country="SA", currency="SAR")
    add("branches", entity_id=two, code="B2", name="Second branch")
    b = bring(app_db, org, org.source, write(tmp_path / "both.csv", POS, ["2026-03-01", 100, "700001", "Branch"], ["2026-03-01", 70, "800001", "Second branch"]))["id"]
    org.colleague = identity.Person(identity.add_user(app_db, org.admin, f"p2@{org.tag}.test", "Two", "five odd words here", "preparer"), org.id, "preparer", "Two", "x")
    identity.set_companies(app_db, org.admin, org.preparer.user_id, [two])
    x, = imports.listing(app_db, org.preparer)
    assert x["shared"] and x["rows_read"] is x["totals"] is None
    got = imports.rows(app_db, org.preparer, b, "accepted")
    assert "800001" in str(got) and "700001" not in str(got)
    # the figures of my company do not depend on who runs them, although the file came through the source of the other company
    mine, whole = (matching.run(app_db, who, two, A, Z, as_of=Z) for who in (org.preparer, org.colleague))
    assert mine["totals"]["SAR"]["pos"]["total"] == {"count": 1, "amount": "70.000"} and (mine["input_print"], mine["result_print"]) == (whole["input_print"], whole["result_print"])
    with pytest.raises((DBAPIError, ValueError), match="do not work for"):
        imports.take_back(app_db, org.preparer, b, "wrong file")
    assert not imports.listing(app_db, org.reviewer)[0]["shared"] and imports.listing(app_db, org.reviewer)[0]["rows_read"] == 2


def test_access_changes_at_once_and_only_by_an_administrator(app_db, world):
    o = world
    boss, c = signed_in(o.site, o.admin), signed_in(o.site, o.preparer)
    set_ = lambda who, ids, by=boss: by.post(f"/api/users/{who.user_id}/companies", json={"companies": ids})
    assert c.get(f"/api/runs/{o.run2}").status_code == 200 and c.get(f"/api/runs/{o.run1}").status_code == 404
    assert set_(o.preparer, [o.entity]).status_code == 200  # while the person is signed in
    assert c.get(f"/api/runs/{o.run2}").status_code == 404 and c.get(f"/api/runs/{o.run1}").status_code == 200
    assert set_(o.preparer, None).status_code == 200 and c.get(f"/api/runs/{o.run2}").status_code == c.get(f"/api/runs/{o.run1}").status_code == 200
    assert set_(o.preparer, [o.two], c).status_code == 403
    assert set_(o.preparer, []).status_code == 422 and set_(o.preparer, ["00000000-0000-0000-0000-000000000000"]).status_code == 409 and set_(o.admin, [o.two]).status_code == 409
    with pytest.raises(DBAPIError):  # nor directly in the database
        with work(app_db, o.id, o.preparer.user_id) as k:
            k.execute(text("select person_companies(:u, true, '{}')"), {"u": o.preparer.user_id})
    with pytest.raises(DBAPIError):
        with work(app_db, o.id, o.admin.user_id) as k:
            k.execute(text("delete from membership_entity"))
    log = boss.get("/api/audit").text
    assert "membership_entity" in log
    people = {p["name"]: p["companies"] for p in boss.get("/api/people").json()}
    assert people["preparer"] is None and people["reviewer"] == [o.two] and people["Admin"] is None
    assert "companies" not in signed_in(o.site, o.reviewer).get("/api/people").json()[0]


def test_a_new_person_and_a_case(app_db, world):
    o = world
    identity.set_companies(app_db, o.admin, o.reviewer.user_id, None)
    u = identity.add_user(app_db, o.admin, f"n@{o.tag}.test", "New", "five odd words here", "preparer", companies=[o.two])
    with pytest.raises(ex.NotPossible, match="does not work for this company"):
        ex.act(app_db, o.reviewer, o.case1, "assign", owner=u)
    with pytest.raises(DBAPIError):
        identity.add_user(app_db, o.admin, f"m@{o.tag}.test", "New", "five odd words here", "preparer", companies=[])


def test_evidence_follows_its_case(app_db, world):
    o = world
    identity.set_companies(app_db, o.admin, o.preparer.user_id, None)
    ex.add_file(app_db, o.preparer, o.case1, "slip.txt", b"slip")
    with work(app_db, o.id, o.preparer.user_id) as c:
        assert c.execute(text("select count(*) from evidence_file")).scalar() == 1
    with work(app_db, o.id, o.auditor.user_id) as c:
        assert c.execute(text("select count(*) from evidence_file")).scalar() == 0
