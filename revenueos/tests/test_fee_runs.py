"""Fees in the database: contracts with two people, one frozen answer per charge, and claims."""
import time
from datetime import date
from decimal import Decimal as D

import psycopg, pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos.api.app import create
from revenueos.core.db import work
from revenueos.fees import service as fees
from revenueos.identity.permissions import Refused
from revenueos.matching import service as matching
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import CARD, SAMPLES, bring, write

A, Z = date(2026, 3, 1), date(2026, 3, 31)
HEAD = [*CARD, "Card Scheme"]


def rule(name="sales", **k):
    return {"name": name, "applies": "sale", "scheme": "", "category": "", "branch_id": None, "rate": D(0), "fixed": D(0), "minimum": None, "maximum": None, "vat_rate": D(15), **k}


def terms(*rules, **k):
    return {"currency": "SAR", "valid_from": date(2026, 1, 1), "valid_to": None, "level": "sale", "rounding": "half_up", "tolerance": D(0), "document": "Agreement 12, page 3", "rules": list(rules), **k}


def agree(app_db, o, *rules, **k):
    c = fees.propose_contract(app_db, o.preparer, o.entity, o.provider, terms(*rules, **k))
    fees.approve_contract(app_db, o.reviewer, c["id"])
    return c


def go(app_db, o, a=A, z=Z):
    return matching.run(app_db, o.preparer, o.entity, a, z, z)


def cards(app_db, o, tmp, name="c.csv", first=700001):
    """2% is agreed: one right, one 1.00 too high, one 0.50 too low."""
    bring(app_db, o, o.card, write(tmp / name, HEAD, *[["2026-03-10", "2026-03-11", 100, f, v, round(100 - f - v, 2), first + i, "4401", "VISA"] for i, (f, v) in enumerate(((2, .30), (3, .45), (1.5, .23)))]))


def classes(r):
    return {x["class"]: x["checks"] for x in r["fees"]}


def test_a_contract_needs_two_people(app_db, org, tmp_path):
    cards(app_db, org, tmp_path)
    assert classes(go(app_db, org)) == {"cannot assess": 3}
    c = fees.propose_contract(app_db, org.preparer, org.entity, org.provider, terms(rule(rate=D(2))))
    before = go(app_db, org)
    assert classes(before) == {"cannot assess": 3}  # proposed is not enough
    with pytest.raises(Refused):
        fees.approve_contract(app_db, org.preparer, c["id"])
    with pytest.raises(DBAPIError, match="second person"):
        with work(app_db, org.id, org.preparer.user_id) as k:
            k.execute(text("insert into fee_contract_approval(contract_id, org_id, approved_by) values (:c, :o, :u)"), {"c": c["id"], "o": org.id, "u": org.preparer.user_id})
    with pytest.raises(DBAPIError, match="carries the name"):  # nor by writing it under another name
        with work(app_db, org.id, org.reviewer.user_id) as k:
            k.execute(text("insert into fee_contract(org_id, entity_id, provider_id, version, currency, places, valid_from, level, rounding, tolerance, document, created_by) values (:o, :e, :p, 9, 'SAR', 2, '2026-01-01', 'sale', 'half_up', 0, 'x', :u)"), {"o": org.id, "e": org.entity, "p": org.provider, "u": org.preparer.user_id})
    fees.approve_contract(app_db, org.reviewer, c["id"])
    with pytest.raises(DBAPIError, match="new version"):
        with work(app_db, org.id, org.preparer.user_id) as k:
            k.execute(text("insert into fee_rule(org_id, contract_id, name, applies, rate, fixed, vat_rate, scheme) values (:o, :c, 'x', 'sale', 1, 0, 15, 'visa')"), {"o": org.id, "c": c["id"]})
    r, again = go(app_db, org), go(app_db, org)
    assert classes(r) == {"as agreed": 1, "proposed overcharge": 1, "undercharge": 1} and r["contracts"] == [{"id": str(c["id"]), "provider": org.provider, "version": 1}]
    assert (r["input_print"], r["result_print"]) == (again["input_print"], again["result_print"]) != (before["input_print"], before["result_print"])
    assert {**matching.report(app_db, org.auditor, before["id"]), "counts": before["counts"]} == before  # the old run keeps its own answer
    x = fees.rows(app_db, org.auditor, r["id"], "proposed overcharge")[0]
    assert (x["name"], x["variance"], x["vat_actual"] - x["vat_expected"], x["note"], x["rule"], x["contract_version"]) == ("700002", 1, D("0.15"), "Fee of Card 700002 is 1.00 above the contract", "sales", 1)


def test_unclear_contracts_are_refused(app_db, org):
    for rules, why in (([rule("a", rate=D(1)), rule("b", rate=D(2))], "Rules a and b"), ([rule("a", rate=D(1), minimum=D(5), maximum=D(1))], "maximum")):
        with pytest.raises(fees.Unclear, match=why):
            fees.propose_contract(app_db, org.preparer, org.entity, org.provider, terms(*rules))
    assert fees.contracts(app_db, org.auditor) == []


def test_the_contract_changes_in_the_middle_of_the_month(app_db, org, tmp_path):
    agree(app_db, org, rule(rate=D(2)), valid_to=date(2026, 3, 15))
    agree(app_db, org, rule(rate=D("1.8")), valid_from=date(2026, 3, 16))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", HEAD, ["2026-03-15", "2026-03-16", 100, 2, .30, 97.70, "700001", "", "MADA"], ["2026-03-16", "2026-03-17", 100, 1.8, .27, 97.93, "700002", "", "MADA"], ["2026-03-16", "2026-03-17", 100, 2, .30, 97.70, "700003", "", "MADA"]))
    r = go(app_db, org)
    assert classes(r) == {"as agreed": 2, "proposed overcharge": 1}
    assert [(x["contract_version"], x["expected"]) for x in fees.rows(app_db, org.auditor, r["id"])] == [(1, 2), (2, D("1.8")), (2, D("1.8"))]


def test_fees_by_settlement_and_across_months(app_db, org, tmp_path):
    """The bank adds the fee up and rounds once. A sale of 31 March settled on 1 April is checked in April, once."""
    agree(app_db, org, rule(rate=D("0.6")), level="settlement")
    bring(app_db, org, org.card, write(tmp_path / "c.csv", HEAD, *[["2026-03-30", "2026-03-31", 1.25, f, 0, round(1.25 - f, 2), 700000 + i, "", "MADA"] for i, f in enumerate([.01] * 8 + [0, 0])], ["2026-03-31", "2026-04-01", 100, .60, .09, 99.31, "700100", "", "MADA"]))
    march, april = go(app_db, org), go(app_db, org, date(2026, 4, 1), date(2026, 4, 30))
    got = [(x["level"], x["records"], x["expected"], x["actual"], x["class"]) for x in fees.rows(app_db, org.auditor, march["id"])]
    assert ("settlement", 10, D("0.08"), D("0.08"), "VAT difference") in got and ("sale", 1, None, D("0.60"), "cannot assess") in got and len(got) == 2
    assert [(x["records"], x["class"]) for x in fees.rows(app_db, org.auditor, april["id"])] == [(1, "as agreed")]


def test_the_monthly_fee_is_a_match_of_its_own(app_db, org, tmp_path):
    agree(app_db, org, rule("month", applies="month", fixed=D(100)))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", ["Date", "Description", "Credit", "Debit"], ["2026-03-05", "POS MONTHLY SERVICE FEE", 0, 120], ["2026-03-31", "CASH", 5, 0]))
    r = go(app_db, org)
    m = matching.matches(app_db, org.auditor, r["id"], step=3)
    assert [(x["type"], x["difference"], len(x["lines"])) for x in m] == [("service fee", 0, 1)] and "monthly fee of March 2026" in m[0]["why"]
    x, = fees.rows(app_db, org.auditor, r["id"])
    assert (x["level"], x["expected"], x["actual"], x["vat_actual"], x["class"]) == ("month", 100, D("104.35"), D("15.65"), "proposed overcharge")
    assert go(app_db, org, date(2026, 3, 6), date(2026, 3, 31))["findings"] == []


def test_a_run_whose_fees_do_not_add_up_is_refused(app_db, org, tmp_path, monkeypatch):
    cards(app_db, org, tmp_path)
    agree(app_db, org, rule(rate=D(2)))
    real = matching._solve

    def lost(a): a.pop()
    def twice(a): a.append(a[0])
    def other(a): a[0].actual, a[0].expected = a[0].actual + 1, a[0].expected + 1
    def basis(a): a[0].basis += 1
    def vat(a): a[0].vat_actual += 1
    def named(a): a[0].cls, a[0].notes = "proposed overcharge", ["x"]
    for damage in (lost, twice, other, basis, vat, named):
        def solve(*x, damage=damage):
            r = real(*x)
            damage(r[7])
            return r
        monkeypatch.setattr(matching, "_solve", solve)
        with pytest.raises((DBAPIError, psycopg.Error), match="Control failed|duplicate|violates check"):
            go(app_db, org)
    assert matching.runs(app_db, org.auditor) == []


def test_an_overcharge_is_confirmed_by_a_second_person_once(app_db, owner, org, tmp_path):
    cards(app_db, org, tmp_path)
    agree(app_db, org, rule(rate=D(2)))
    r = go(app_db, org)
    status = lambda run=r: {x["name"]: x["status"] for x in fees.rows(app_db, org.auditor, run["id"])}
    words = lambda run=r: {x["status"] for x in fees.summary(app_db, org.auditor, run["id"])["classes"]}
    assert "confirmed overcharge" not in words() and status()["700002"] == "proposed overcharge"
    low = next(x["id"] for x in fees.rows(app_db, org.auditor, r["id"], "undercharge"))
    with pytest.raises(DBAPIError, match="Only a proposed overcharge"):
        fees.claim(app_db, org.preparer, r["id"], "overcharge", "x", "y", [low])
    k = fees.claim(app_db, org.preparer, r["id"], "overcharge", "Rate is 3%, not 2%", "Agreement 12, page 3")
    assert k["checks"] == 1 and status()["700002"] == "waiting for approval"
    with pytest.raises(Refused):
        fees.decide(app_db, org.preparer, k["id"], True)
    later = go(app_db, org)  # the same charge, seen again in another run
    with pytest.raises(fees.Unclear, match="nothing to claim"):
        fees.claim(app_db, org.preparer, later["id"], "overcharge", "again", "again")
    same = fees.rows(app_db, org.auditor, later["id"], "proposed overcharge")[0]["id"]
    with pytest.raises(DBAPIError, match="already in another claim"):
        fees.claim(app_db, org.preparer, later["id"], "overcharge", "again", "again", [same])
    fees.decide(app_db, org.reviewer, k["id"], False, "The page is missing")
    assert status()["700002"] == "proposed overcharge"
    k = fees.claim(app_db, org.preparer, r["id"], "overcharge", "Rate is 3%, not 2%", "Agreement 12, page 3 attached")
    fees.decide(app_db, org.reviewer, k["id"], True)
    assert status()["700002"] == status(later)["700002"] == "confirmed overcharge" and "confirmed overcharge" in words()
    done = fees.claims(app_db, org.auditor)
    assert [(c["status"], c["fee"], c["vat"]) for c in done] == [("approved", 1, D("0.15")), ("refused", 1, D("0.15"))]
    with pytest.raises(fees.Unclear):
        fees.decide(app_db, org.reviewer, k["id"], False, "x")
    for engine in (app_db, owner):
        with pytest.raises(DBAPIError):
            with work(engine, org.id, org.reviewer.user_id) as c:
                c.execute(text("update fee_claim_decision set approved = false"))


def test_other_organisations_see_nothing(app_db, two, tmp_path):
    a, b = two
    cards(app_db, a, tmp_path)
    c = agree(app_db, a, rule(rate=D(2)))
    r = go(app_db, a)
    fees.claim(app_db, a.preparer, r["id"], "overcharge", "x", "y")
    assert fees.contracts(app_db, b.auditor) == fees.claims(app_db, b.auditor) == fees.rows(app_db, b.auditor, r["id"]) == [] and fees.summary(app_db, b.auditor, r["id"]) == {"classes": [], "charged": []}
    with pytest.raises(fees.Unclear):
        fees.approve_contract(app_db, b.reviewer, c["id"])
    for who in (a.admin, a.reviewer, a.auditor):
        with pytest.raises(Refused):
            fees.propose_contract(app_db, who, a.entity, a.provider, terms(rule(rate=D(2))))


def test_the_samples_through_the_website(app_db, org):
    site = create(app_db)
    me, judge = signed_in(site, org.preparer), signed_in(site, org.reviewer)
    for f in ("2_POS_Bank_A.xlsx", "2_POS_Bank_C.xlsx", "2_POS_Bank_B.csv"):
        bring(app_db, org, org.card, SAMPLES / f)
    rates = {"mada": "0.6", "visa": "1.9", "mastercard": "1.9"}
    body = {"entity_id": org.entity, "provider_id": org.provider, "currency": "SAR", "valid_from": "2026-01-01", "tolerance": "0.01", "document": "Agreement 12",
            "rules": [{"name": f"{k} {a}", "applies": a, "scheme": k, "rate": s + v} for k, v in rates.items() for a, s in (("sale", ""), ("refund", "-"))]}
    c = me.post("/api/fee-contracts", json=body)
    assert c.status_code == 201, c.text
    assert me.post(f"/api/fee-contracts/{c.json()['id']}/approve", json={}).status_code == 403
    assert judge.post(f"/api/fee-contracts/{c.json()['id']}/approve", json={}).status_code == 200
    r = me.post("/api/runs", json={"entity_id": org.entity, "date_from": "2026-03-01", "date_to": "2026-03-31"}).json()
    over = me.get(f"/api/runs/{r['id']}/fees/checks", params={"kind": "proposed overcharge"}).json()
    assert sorted(x["name"] for x in over) == ["612011100787", "639758876201", "692826328313"]
    s = me.get(f"/api/runs/{r['id']}/fees", params={"by": "scheme"}).json()
    assert {x["group"] for x in s["charged"]} == set(rates) and sum(x["records"] for x in s["charged"]) == 4164 == sum(x["records"] for x in s["classes"])
    assert sum(D(x["fee"]) for x in s["charged"]) == sum(D(x["actual"]) for x in s["classes"])
    assert all(isinstance(x[k], str) for x in over for k in ("actual", "expected", "variance"))  # exact text, never a float
    for by in fees.GROUPS:
        assert sum(x["records"] for x in me.get(f"/api/runs/{r['id']}/fees", params={"by": by}).json()["charged"]) == 4164
    assert me.post("/api/fee-claims", json={"run_id": r["id"], "outcome": "overcharge", "reason": "x"}).status_code == 422
    k = me.post("/api/fee-claims", json={"run_id": r["id"], "outcome": "overcharge", "reason": "Above the agreed rate", "evidence": "Agreement 12"}).json()
    assert k["checks"] == 3 and judge.post(f"/api/fee-claims/{k['id']}/decide", json={"approved": True}).status_code == 200
    assert me.get("/api/fee-claims").json()[0]["status"] == "approved"
    for bad in ({"rate": "-1"}, {"applies": "month", "rate": "1"}, {"scheme": "cash"}):
        assert me.post("/api/fee-contracts", json={**body, "rules": [{"name": "x", **bad}]}).status_code == 422


@pytest.mark.speed
def test_fifty_thousand_charges(app_db, org, tmp_path):
    n = 50_000
    agree(app_db, org, rule("mada", rate=D(1), scheme="mada"), rule("other", rate=D(2)))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", HEAD, *[["2026-03-10", "2026-03-11", 100, 1 + (i % 1000 == 0), .15, 98.85 - (i % 1000 == 0), 700000000000 + i, "", "MADA"] for i in range(n)]))
    t = time.perf_counter()
    r = go(app_db, org)
    took = time.perf_counter() - t
    assert classes(r) == {"as agreed": n - 50, "proposed overcharge": 50}
    print(f"\n50,000 fees checked and stored in {took:.1f} s")
    k = fees.claim(app_db, org.preparer, r["id"], "overcharge", "x", "y")
    fees.decide(app_db, org.reviewer, k["id"], True)
    assert k["checks"] == 50 and took < 90
