"""Runs in the database: frozen, repeatable, traceable, and refused when the figures do not add up."""
import csv, time
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos.api.app import create
from revenueos.core.db import work
from revenueos.identity.permissions import Refused
from revenueos.imports import service as imports
from revenueos.matching import service as matching
from revenueos.matching.model import Open
from revenueos.reporting import excel, formulas
from revenueos.reporting import service as reporting
from revenueos.tests.samples import SAMPLES
from revenueos.tests.test_access import signed_in

A, Z = date(2026, 3, 1), date(2026, 3, 31)
CARD = ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Batch"]


def bring(app_db, o, source, path):
    return imports.bring(app_db, o.preparer, source, path, Path(path).name)


def write(path, *rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    return path


def small(app_db, o, tmp, statement=True):
    bring(app_db, o, o.source, write(tmp / "pos.csv", ["Date", "Amount", "Reference", "Branch"], ["2026-03-01", 100, "700001", "Branch"], ["2026-03-03", 200, "700002", "Branch"], ["2026-03-02", 60, "700003", "Branch"]))
    bring(app_db, o, o.card, write(tmp / "card.csv", CARD, ["2026-03-01", "2026-03-03", 100, 1, .15, 98.85, "700001", "4401"], ["2026-03-03", "2026-03-03", 200, 2, .30, 197.70, "700002", "4401"]))
    if statement:
        bring(app_db, o, o.bank, write(tmp / "bank.csv", ["Date", "Description", "Credit", "Debit", "Balance"], ["2026-03-01", "CASH", 5, 0, 5], ["2026-03-04", "POS BATCH 4401", 296.55, 0, 301.55]))


def go(app_db, o, first=A, last=Z, **k):
    return matching.run(app_db, o.preparer, o.entity, first, last, **k)


def test_a_small_run(app_db, org, tmp_path):
    small(app_db, org, tmp_path)
    r = go(app_db, org)
    t = r["totals"]["SAR"]
    assert {k: (v["count"], D(v["amount"])) for k, v in t["pos"].items()} == {"total": (3, 360), "matched": (2, 300), "potential leakage": (1, 60)}
    assert D(t["settlement"]["matched"]["amount"]) == D(t["bank"]["matched"]["amount"]) == D("296.55") and D(t["bank"]["not card money"]["amount"]) == 5
    m = matching.matches(app_db, org.auditor, r["id"], step=3)[0]
    assert (m["rule"], m["final"]) == ("R3", True) and "2026" not in m["why"] and [x["source"][0]["row"] for x in m["lines"] if x["record"] == "bank"] == [3]
    o = matching.open_items(app_db, org.auditor, r["id"], "potential leakage")
    assert len(o) == 1 and o[0]["sentence"] == "POS 700003 not found at the provider" and o[0]["source"] == [{"file": "pos.csv", "sheet": "", "row": 4}]


def test_the_same_run_twice_and_a_late_file(app_db, org, tmp_path):
    """S46 and S47."""
    small(app_db, org, tmp_path, statement=False)
    one, two = go(app_db, org, as_of=Z), go(app_db, org, as_of=Z)
    assert (one["input_print"], one["result_print"]) == (two["input_print"], two["result_print"]) and one["id"] != two["id"] and len(matching.runs(app_db, org.auditor)) == 2
    before = matching.open_items(app_db, org.auditor, one["id"])
    bring(app_db, org, org.bank, write(tmp_path / "late.csv", ["Date", "Description", "Credit", "Debit", "Balance"], ["2026-03-04", "POS BATCH 4401", 296.55, 0, 296.55]))
    three = go(app_db, org, as_of=Z)
    assert three["input_print"] != one["input_print"] and three["matches"][-1]["rule"] == "R3"
    assert matching.open_items(app_db, org.auditor, one["id"]) == before and {**matching.report(app_db, org.auditor, one["id"]), "counts": one["counts"]} == one


def test_nothing_is_left_out_in_silence(app_db, org, tmp_path):
    """No bank statement, no known way of paying, no settlement date: each one is said."""
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, ["2026-03-02", "2026-03-03", 100, 1, .15, 98.85, "700001", ""], ["2026-03-02", "", 40, 0, 0, 40, "700002", ""]))
    r = go(app_db, org, as_of=Z)
    assert r["rules"][0]["status"] == "assumed" and {"kind": "no_settlement_date", "count": 1} in r["findings"]
    o = matching.open_items(app_db, org.auditor, r["id"], step=3)
    assert [(x["amount"], x["class"], x["kind"]) for x in o] == [(D("98.850"), "unresolved variance", "not_seen")]  # nobody approved how this provider pays, so nothing is called lost


def test_the_edge_of_the_period(app_db, org, tmp_path):
    """A sale of 31 March that the provider dates 1 April belongs to both months, and is lost in neither."""
    bring(app_db, org, org.source, write(tmp_path / "p.csv", ["Date", "Amount", "Reference"], ["2026-03-31", 10, "700001"], ["2026-04-20", 7, "700009"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, ["2026-04-01", "2026-04-02", 10, 0, 0, 10, "700001", ""], ["2026-04-20", "2026-04-21", 7, 0, 0, 7, "700009", ""]))
    march, april = go(app_db, org), go(app_db, org, date(2026, 4, 1), date(2026, 4, 30))
    assert march["matches"][0]["count"] == 1 and march["findings"] == [] and "outside the period" in march["totals"]["SAR"]["provider"]
    assert april["matches"][0]["count"] == 2 and april["findings"] == [{"kind": "not_seen", "count": 2}]  # there is no bank statement


def test_money_that_arrives_after_the_period(app_db, org, tmp_path):
    """The days of the sales decide. Money for a sale of the 20th that lands on the 22nd belongs to the 1st to the 20th, and only there."""
    bring(app_db, org, org.source, write(tmp_path / "p.csv", ["Date", "Amount", "Reference"], ["2026-03-10", 100, "700001"], ["2026-03-20", 200, "700002"], ["2026-03-23", 50, "700003"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, ["2026-03-10", "2026-03-11", 100, 0, 0, 100, "700001", "1"], ["2026-03-20", "2026-03-22", 200, 0, 0, 200, "700002", "2"], ["2026-03-23", "2026-03-24", 50, 0, 0, 50, "700003", "3"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", ["Date", "Description", "Credit", "Debit", "Balance"], ["2026-03-11", "POS BATCH 1", 100, 0, 100], ["2026-03-22", "POS BATCH 2", 200, 0, 300], ["2026-03-24", "POS BATCH 3", 50, 0, 350]))
    early, late = go(app_db, org, date(2026, 3, 1), date(2026, 3, 20)), go(app_db, org, date(2026, 3, 21), date(2026, 3, 31))
    for run, amount in ((early, 300), (late, 50)):
        t = run["totals"]["SAR"]
        assert D(t["settlement"]["total"]["amount"]) == D(t["bank"]["total"]["amount"]) == D(t["settlement"]["matched"]["amount"]) == amount
        assert matching.open_items(app_db, org.auditor, run["id"]) == []
        excel.write(app_db, org.auditor, run["id"], tmp_path / f"{amount}.xlsx")  # both refuse a file that does not equal the run
        formulas.write(app_db, org.auditor, run["id"], tmp_path / f"{amount}f.xlsx")
        d = reporting.dashboard(app_db, org.auditor, run["id"])["currencies"][0]
        assert d["deposits"]["total"] == sum(x["total"] for x in d["accounts"]) == amount


def test_a_run_that_does_not_add_up_is_refused(app_db, org, tmp_path, monkeypatch):
    small(app_db, org, tmp_path)
    real = matching._solve
    def lost(o): o.open.pop()
    def twice(o): o.open.append(Open(1, o.open[0].side, o.open[0].id, o.open[0].minor, o.open[0].cls, o.open[0].finding))
    def wrong(o): o.matches[-1].right[0] = (*o.matches[-1].right[0][:2], o.matches[-1].right[0][2] + 1)
    def used_again(o): o.matches.append(o.matches[0])
    for damage in (lost, twice, wrong, used_again):
        def solve(*a, damage=damage):
            r = real(*a)
            damage(r[5])
            return r
        monkeypatch.setattr(matching, "_solve", solve)
        with pytest.raises(DBAPIError, match="Control failed|duplicate"):
            go(app_db, org)
    assert matching.runs(app_db, org.auditor) == []


def test_a_finished_run_cannot_change(app_db, owner, org, tmp_path):
    small(app_db, org, tmp_path)
    r = go(app_db, org)
    for sql in ("update recon_run set totals = '{}' where id = :r", "delete from recon_match where run_id = :r", "update open_item set class = 'timing difference' where run_id = :r", "insert into finding(org_id, run_id, step, kind, sentence) values (:o, :r, 1, 'x', 'x')"):
        for engine in (app_db, owner):
            with pytest.raises(DBAPIError):
                with work(engine, org.id, org.preparer.user_id) as c:
                    c.execute(text(sql), {"r": r["id"], "o": org.id} if ":o" in sql else {"r": r["id"]})


def test_a_provider_rule_needs_two_people(app_db, org, tmp_path):
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, *[[f"2026-03-{d:02}", f"2026-03-{d:02}", 100 + d, 1, .15, 98.85 + d, f"7000{d:02}", ""] for d in range(2, 12)]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", ["Date", "Description", "Credit", "Debit"], *[[f"2026-03-{d:02}", "POS SETTLEMENT", 98.85 + d, 0] for d in range(2, 12)]))
    assert go(app_db, org)["matches"] == [{"rule": "R4", "final": False, "count": 10}]  # nobody approved how this provider pays
    s = matching.simulate(app_db, org.preparer, org.entity, org.provider, A, Z)
    assert s["result"] == {"settlements": 10, "received": 10, "suggested": 0, "open": {}} and s["params"]["account"] == org.account and s["current"] is None
    rule = matching.propose_rule(app_db, org.preparer, org.entity, org.provider, s["params"])
    with pytest.raises(Refused):
        matching.approve_rule(app_db, org.preparer, rule["id"])
    with pytest.raises(DBAPIError, match="second person"):  # not even with the right SQL
        with work(app_db, org.id, org.preparer.user_id) as c:
            c.execute(text("insert into settlement_rule_approval(rule_id, org_id, approved_by) values (:r, :o, :u)"), {"r": rule["id"], "o": org.id, "u": org.preparer.user_id})
    assert go(app_db, org)["matches"][0]["final"] is False
    matching.approve_rule(app_db, org.reviewer, rule["id"])
    r = go(app_db, org)
    assert r["matches"] == [{"rule": "R4", "final": True, "count": 10}] and r["rules"][0]["version"] == 1
    worse = matching.simulate(app_db, org.preparer, org.entity, org.provider, A, Z, {"keys": [], "basis": "net", "schedule": "month"})
    assert worse["current"]["result"]["received"] == 10 and worse["result"]["received"] == 0  # seen before it is approved
    assert [x["approved_by"] for x in matching.rules(app_db, org.auditor)] == ["reviewer"]


def test_who_may_run(app_db, two, tmp_path):
    a, b = two
    small(app_db, a, tmp_path)
    r = go(app_db, a)
    for who in (a.admin, a.reviewer, a.auditor):
        with pytest.raises(Refused):
            matching.run(app_db, who, a.entity, A, Z)
    assert matching.report(app_db, b.auditor, r["id"]) is None and matching.matches(app_db, b.auditor, r["id"]) == [] and matching.runs(app_db, b.auditor) == []
    with pytest.raises(matching.CannotRun):
        matching.run(app_db, b.preparer, a.entity, A, Z)


def test_the_samples_through_the_website(app_db, org):
    site = create(app_db)
    boss, me, judge = (signed_in(site, p) for p in (org.admin, org.preparer, org.reviewer))
    for f, s in (("1_System_sales.xlsx", org.source), ("2_POS_Bank_A.xlsx", org.card), ("3_Statement_Bank_A.xlsx", org.bank)):
        bring(app_db, org, s, SAMPLES / f)
    period = {"entity_id": org.entity, "date_from": "2026-03-01", "date_to": "2026-03-31"}
    s = me.post("/api/settlement-rules/simulate", json={**period, "provider_id": org.provider}).json()
    rule = me.post("/api/settlement-rules", json={"entity_id": org.entity, "provider_id": org.provider, "params": s["params"]})
    assert rule.status_code == 201, rule.text
    assert me.post(f"/api/settlement-rules/{rule.json()['id']}/approve", json={}).status_code == 403
    assert judge.post(f"/api/settlement-rules/{rule.json()['id']}/approve", json={}).status_code == 200
    r = me.post("/api/runs", json=period)
    assert r.status_code == 201, r.text
    r = r.json()
    assert {(m["rule"], m["final"]): m["count"] for m in r["matches"]}["R4", True] == 59
    t = r["totals"]["SAR"]
    for box in t.values():
        parts = [v for k, v in box.items() if k not in ("total", "outside the period")]
        assert sum(D(v["amount"]) for v in parts) == D(box["total"]["amount"])
    late = me.get(f"/api/runs/{r['id']}/open", params={"kind": "potential leakage", "step": 3}).json()
    assert any("1,212.00 was not found" in x["sentence"] for x in late)
    assert len(me.get(f"/api/runs/{r['id']}/matches", params={"step": 3}).json()) == 59 and boss.post("/api/runs", json=period).status_code == 403
    assert me.post("/api/runs", json={**period, "date_to": "2026-02-01"}).status_code == 422 and me.get("/api/settlement-rules").json()[0]["approved_by"] == "reviewer"


@pytest.mark.speed
def test_one_hundred_thousand_sales(app_db, org, tmp_path):
    n = 50_000  # sales, and the same number of card records
    small(app_db, org, tmp_path)  # a small file and a small run first, on the same connection: this order once made the large one hang
    go(app_db, org)
    bring(app_db, org, org.source, write(tmp_path / "p.csv", ["Date", "Amount", "Reference"], *[[f"2026-03-{1 + i % 28:02}", f"{10 + i % 90}.25", 700000000000 + i] for i in range(n)]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, *[[f"2026-03-{1 + i % 28:02}", f"2026-03-{1 + i % 28:02}", f"{10 + i % 90}.25", 0, 0, f"{10 + i % 90}.25", 700000000000 + i, 5000 + i % 28] for i in range(n)]))
    t = time.perf_counter()
    r = go(app_db, org)
    took = time.perf_counter() - t
    assert r["matches"][0] == {"rule": "R1", "final": True, "count": n + 2}
    print(f"\n100,000 records matched and stored in {took:.1f} s")
    assert took < 90


def test_the_search_finds_every_match_and_only_those(app_db, org, tmp_path):
    small(app_db, org, tmp_path)
    run = go(app_db, org)["id"]
    everything = matching.matches(app_db, org.auditor, run)
    lines = [x for m in everything for x in m["lines"]]
    assert everything and any(x.get("settlement_id") for x in lines) and any(x.get("txn_id") for x in lines)
    texts = {x["name"] for x in lines if x.get("name")} | {x["description"] for x in lines if x.get("description")}
    amounts = {f"{x['amount'].normalize():f}" for x in lines}
    for q in sorted(texts | amounts | {t[:4].lower() for t in texts} | {"nothing like this", "%", "_"}):
        want = [m["id"] for m in everything if any(q.lower() in f"{x.get('name', '')} {x.get('description', '')}".lower() or f"{x['amount'].normalize():f}" == q for x in m["lines"])]
        assert [m["id"] for m in matching.matches(app_db, org.auditor, run, find=q)] == want, q
