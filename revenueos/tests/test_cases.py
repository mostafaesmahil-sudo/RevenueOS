"""Cases in the database: they live across runs, keep their history, and need two people where money is decided."""
import time
from datetime import date
from decimal import Decimal as D
from threading import Thread

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos.api.app import create
from revenueos.core.db import work
from revenueos.exceptions import service as ex
from revenueos.identity.permissions import Refused
from revenueos.matching import service as matching
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import A, CARD, Z, bring, go, small, write

BANK = ["Date", "Description", "Credit", "Debit", "Balance"]


def of(app_db, o, kind, **k):
    got = [c for c in ex.cases(app_db, o.auditor, **k) if c["kind"] == kind]
    assert len(got) == 1, [c["kind"] for c in got]
    return got[0]


def steps(app_db, o, i):
    return [(h["kind"], h["status_to"], h["by"]) for h in ex.case(app_db, o.auditor, i)["history"]]


def test_s47_a_case_across_three_runs(app_db, org, tmp_path):
    small(app_db, org, tmp_path, statement=False)
    one = go(app_db, org, as_of=Z)
    c = of(app_db, org, "not_seen")  # nobody approved how this provider pays, so it is not called lost
    assert (c["status"], c["priority"], c["amount"], c["class"], c["items"]) == ("new", "normal", D("296.55"), "unresolved variance", 1)
    go(app_db, org, as_of=Z)
    assert steps(app_db, org, c["id"]) == [("found", "new", "preparer")] and len(ex.case(app_db, org.auditor, c["id"])["runs"]) == 2  # the same case, seen twice
    ex.act(app_db, org.preparer, c["id"], "assign", owner=org.preparer.user_id)
    ex.act(app_db, org.preparer, c["id"], "wait", "Asked the bank")
    bring(app_db, org, org.bank, write(tmp_path / "late.csv", BANK, ["2026-03-04", "POS BATCH 4401", 296.55, 0, 296.55]))
    go(app_db, org, as_of=Z)
    k = ex.case(app_db, org.auditor, c["id"])
    assert (k["status"], k["resolved_how"], k["owner"]) == ("resolved", "gone", "preparer")  # marked for review, not closed by itself
    assert [h["kind"] for h in k["history"]] == ["found", "assign", "wait", "gone"]
    late = matching.open_items(app_db, org.auditor, one["id"], "unresolved variance", 3)
    assert [x["amount"] for x in late] == [D("296.55")]  # the first run still says what was known then
    with pytest.raises(Refused):
        ex.act(app_db, org.preparer, c["id"], "review")
    ex.act(app_db, org.reviewer, c["id"], "review", "Seen on the statement")
    ex.act(app_db, org.reviewer, c["id"], "close")
    go(app_db, org, as_of=Z)
    assert of(app_db, org, "not_seen")["status"] == "closed" and len(ex.case(app_db, org.auditor, c["id"])["history"]) == 6
    print("\n" + "\n".join(f"HIST | {h['kind']} | {h['status_from']} | {h['status_to']} | {h['by']} | {h['note']} |" for h in ex.case(app_db, org.auditor, c["id"])["history"]))


def test_a_closed_case_opens_again_only_when_it_is_worse(app_db, org, tmp_path):
    small(app_db, org, tmp_path)
    go(app_db, org)
    c = of(app_db, org, "not_at_provider")
    assert (c["amount"], c["items"], c["day_from"]) == (60, 1, date(2026, 3, 2))
    ex.act(app_db, org.preparer, c["id"], "resolve", "Paid in cash, entered as card")
    ex.act(app_db, org.reviewer, c["id"], "review")
    ex.act(app_db, org.preparer, c["id"], "close")
    go(app_db, org)
    assert of(app_db, org, "not_at_provider")["status"] == "closed"
    bring(app_db, org, org.source, write(tmp_path / "more.csv", ["Date", "Amount", "Reference", "Branch"], ["2026-03-02", 40, "700009", "Branch"]))
    go(app_db, org)
    c = of(app_db, org, "not_at_provider")
    assert (c["status"], c["amount"], c["items"], c["resolved_by"]) == ("investigating", 100, 2, None)
    assert steps(app_db, org, c["id"])[-1][0] == "reopen"
    # a run of other days says nothing about this case
    matching.run(app_db, org.preparer, org.entity, date(2026, 3, 3), Z, Z)
    assert of(app_db, org, "not_at_provider")["status"] == "investigating"


def test_who_may_do_what_and_in_which_order(app_db, org, two, tmp_path):
    small(app_db, org, tmp_path)
    go(app_db, org)
    i = of(app_db, org, "not_at_provider")["id"]
    for who in (org.admin, org.auditor):
        with pytest.raises(Refused):
            ex.act(app_db, who, i, "note", "x")
    for bad in ("review", "close", "reopen", "send_back"):
        with pytest.raises(DBAPIError, match="cannot take this step"):
            ex.act(app_db, org.reviewer, i, bad, "x")
    ex.act(app_db, org.reviewer, i, "resolve", "I checked it")
    with pytest.raises(Refused, match="second person"):
        ex.act(app_db, org.reviewer, i, "review")
    with pytest.raises(DBAPIError, match="second person"):  # nor in the database itself
        with work(app_db, org.id, org.reviewer.user_id) as c:
            c.execute(text("insert into exception_action(org_id, case_id, kind, created_by) values (:o, :i, 'review', :u)"), {"o": org.id, "i": i, "u": org.reviewer.user_id})
    ex.act(app_db, org.reviewer, i, "send_back", "Not enough")
    with pytest.raises(DBAPIError):  # a resolution needs its reason
        ex.act(app_db, org.preparer, i, "resolve")
    for sql in ("update exception_case set status = 'closed'", "delete from exception_case", "insert into exception_case(org_id, entity_id, kind, name, title, status, created_by) select org_id, entity_id, 'x', 'x', 'x', 'closed', created_by from exception_case limit 1", "update exception_action set note = 'x'", "delete from exception_action"):
        with pytest.raises(DBAPIError):
            with work(app_db, org.id, org.preparer.user_id) as c:
                c.execute(text(sql))
    with pytest.raises(ex.NotPossible, match="preparer or a reviewer"):
        ex.act(app_db, org.preparer, i, "assign", owner=org.auditor.user_id)
    other = two[0]
    assert ex.cases(app_db, other.auditor) == [] and ex.case(app_db, other.auditor, i) is None
    with pytest.raises(ex.NotPossible):
        ex.act(app_db, other.preparer, i, "note", "x")
    with pytest.raises(DBAPIError):  # not even with the number of another organisation's case
        with work(app_db, other.id, other.preparer.user_id) as c:
            c.execute(text("insert into exception_action(org_id, case_id, kind, note, created_by) values (:o, :i, 'note', 'x', :u)"), {"o": other.id, "i": i, "u": other.preparer.user_id})


def test_evidence_files(app_db, org, two, tmp_path):
    small(app_db, org, tmp_path)
    go(app_db, org)
    i, site = of(app_db, org, "not_at_provider")["id"], create(app_db)
    me, eye, other = (signed_in(site, p) for p in (org.preparer, org.auditor, two[0].auditor))
    send = lambda c, name, body: c.post("/api/evidence", params={"case": i}, content=body, headers={"Content-Type": "application/octet-stream", "X-File-Name": name, "X-Note": "from%20the%20bank"})
    f = send(me, "..%5Creply%20%D8%B1%D8%AF.pdf", b"%PDF-1.7 hello")
    assert f.status_code == 201, f.text
    got = eye.get(f"/api/evidence/{f.json()['id']}")
    assert got.content == b"%PDF-1.7 hello" and got.headers["content-disposition"].startswith("attachment") and other.get(f"/api/evidence/{f.json()['id']}").status_code == 404
    assert send(me, "x.exe", b"MZ").status_code == send(me, "x.pdf", b"MZ").status_code == send(me, "x.csv", b"a\0b").status_code == send(me, "x.txt", b"").status_code == 422 and send(eye, "x.txt", b"a").status_code == 403
    h = eye.get(f"/api/cases/{i}").json()["history"][-1]
    assert (h["kind"], h["file"], h["note"]) == ("file", "reply رد.pdf", "from the bank")
    for sql in ("update evidence_file set name = 'x'", "delete from evidence_file"):
        with pytest.raises(DBAPIError):
            with work(app_db, org.id, org.preparer.user_id) as c:
                c.execute(text(sql))


def pair(app_db, o, tmp):
    """One sale of 60.00, and a card record of 55.00 two days later that nothing links to it."""
    small(app_db, o, tmp)
    bring(app_db, o, o.card, write(tmp / "c2.csv", CARD, ["2026-03-04", "2026-03-20", 55, 0, 0, 55, "888888", "4402"]))
    r = go(app_db, o)
    x = {i["name"]: i for i in matching.open_items(app_db, o.auditor, r["id"], step=1)}
    with work(app_db, o.id, o.auditor.user_id) as c:
        ids = {n: c.execute(text("select txn_id from open_item where id = :i"), {"i": x[n]["id"]}).scalar() for n in ("700003", "888888")}
    return r, [ids["700003"], ids["888888"]]


def test_s48_a_match_by_hand(app_db, org, tmp_path):
    r, ids = pair(app_db, org, tmp_path)
    case, site = of(app_db, org, "not_at_provider")["id"], create(app_db)
    me, judge = (signed_in(site, p) for p in (org.preparer, org.reviewer))
    body = {"run_id": str(r["id"]), "kind": "manual_match", "step": 1, "transactions": ids, "reason": "Typed 60 instead of 55", "case_id": case}
    d = me.post("/api/decisions", json=body)
    assert d.status_code == 201 and D(d.json()["difference"]) == -5, d.text
    url = f"/api/decisions/{d.json()['id']}/decide"
    assert me.post(url, json={"approved": True}).status_code == 403  # refused
    assert me.post("/api/decisions", json=body).status_code == 409   # the records are already in a decision
    assert go(app_db, org)["decided"]["decisions"] == []             # a proposal changes nothing
    assert judge.post(url, json={"approved": True}).status_code == 200 and judge.post(url, json={"approved": True}).status_code == 422
    log = judge.get("/api/audit").json()
    assert any(x["action"] == "refused" and x["after"]["path"] == url and str(x["user_id"]) == org.preparer.user_id for x in log)  # and logged
    n = go(app_db, org)
    m = next(x for x in matching.matches(app_db, org.auditor, n["id"], step=1) if x["rule"] == "M")
    assert (m["final"], m["difference"]) == (True, -5) and m["why"] == "Matched by hand: Typed 60 instead of 55. Proposed by preparer, approved by reviewer."
    k = ex.case(app_db, org.auditor, case)
    assert k["status"] == "resolved" and [h["kind"] for h in k["history"]] == ["found", "decision", "decision", "gone"] and k["decisions"][0]["status"] == "approved"
    assert {**matching.report(app_db, org.auditor, r["id"]), "counts": r["counts"]} == r  # only which run counts is another one
    # taking it back needs two people as well, and brings the problem back
    u = me.post(f"/api/decisions/{d.json()['id']}/undo", json={"reason": "Wrong customer"})
    assert u.status_code == 201 and me.post(f"/api/decisions/{d.json()['id']}/undo", json={"reason": "again"}).status_code == 422
    assert go(app_db, org)["decided"]["decisions"] == [d.json()["id"]]
    ex.decide(app_db, org.reviewer, u.json()["id"], True)
    n = go(app_db, org)
    assert n["decided"]["decisions"] == [] and ex.case(app_db, org.auditor, case)["status"] == "investigating"
    assert me.get("/api/decisions", params={"status": "taken back"}).json()[0]["id"] == d.json()["id"]
    assert me.post("/api/decisions", json=body).status_code == 201  # the records are free again


def test_a_loss_needs_two_people(app_db, org, tmp_path):
    r, (sale, card) = pair(app_db, org, tmp_path)
    p = lambda **k: ex.propose(app_db, org.preparer, r["id"], **{"kind": "write_off", "step": 1, "txns": [sale], "settlements": [], "reason": "Cannot be recovered", **k})
    with pytest.raises(Refused):
        ex.propose(app_db, org.reviewer, r["id"], "write_off", 1, [sale], [], "x")
    with work(app_db, org.id, org.auditor.user_id) as c:
        done, = c.execute(text("select txn_id from match_line where run_id = :r and txn_id is not null limit 1"), {"r": r["id"]}).first()
    for bad in ({"txns": [done]}, {"txns": []}, {"txns": [10 ** 9]}, {"step": 3}, {"kind": "manual_match"}, {"kind": "manual_match", "txns": [sale, done]}, {"kind": "exchange", "txns": [sale, card]}):
        with pytest.raises(ex.NotPossible):
            p(**bad)
    d = p()
    ex.decide(app_db, org.reviewer, d["id"], False, "Ask the bank first")
    assert "confirmed loss" not in go(app_db, org)["totals"]["SAR"]["pos"]
    d = p()  # a refused decision frees the record
    ex.decide(app_db, org.reviewer, d["id"], True)
    n = go(app_db, org)
    assert n["totals"]["SAR"]["pos"]["confirmed loss"] == {"count": 1, "amount": "60.000"} and "potential leakage" not in n["totals"]["SAR"]["pos"]
    with pytest.raises(DBAPIError, match="second person"):
        with work(app_db, org.id, org.preparer.user_id) as c:
            e = c.execute(text("insert into decision(org_id, entity_id, run_id, kind, step, currency, reason, created_by) values (:o, :e, :r, 'write_off', 1, 'SAR', 'x', :u) returning id"), {"o": org.id, "e": org.entity, "r": r["id"], "u": org.preparer.user_id}).scalar()
            c.execute(text("insert into decision_verdict(decision_id, org_id, approved, decided_by) values (:d, :o, true, :u)"), {"d": e, "o": org.id, "u": org.preparer.user_id})


def test_the_database_refuses_a_run_with_an_invented_decision(app_db, org, tmp_path, monkeypatch):
    r, (sale, card) = pair(app_db, org, tmp_path)
    d = ex.propose(app_db, org.preparer, r["id"], "write_off", 1, [sale], [], "Not approved yet")
    real = matching.decide.accept_losses

    def cheat(out, index, made):
        real(out, index, made)
        for o in out.open:
            if o.id == sale:
                o.cls, o.decision = "confirmed loss", d["id"]
    monkeypatch.setattr(matching.decide, "accept_losses", cheat)
    with pytest.raises(DBAPIError, match="1 decisions are not approved"):
        go(app_db, org)


def test_s42_another_currency_in_the_database(app_db, org, tmp_path):
    with work(app_db, org.id, org.admin.user_id) as c:
        card = str(c.execute(text("insert into data_source(org_id, kind, name, provider_id, entity_id, currency) values (:o, 'provider', 'Dollar card file', :p, :e, 'USD') returning id"), {"o": org.id, "p": org.provider, "e": org.entity}).scalar())
    bring(app_db, org, card, write(tmp_path / "usd.csv", CARD, ["2026-03-02", "2026-03-03", 102, 1.74, .26, 100, "700001", ""]))
    bring(app_db, org, org.bank, write(tmp_path / "bank.csv", BANK, ["2026-03-03", "CARD SETTLEMENT", 374.20, 0, 374.20]))
    before = go(app_db, org, as_of=Z)
    assert D(before["totals"]["USD"]["settlement"]["unresolved variance"]["amount"]) == 100
    f = ex.propose_rate(app_db, org.preparer, org.entity, "USD", "SAR", D("3.75"), date(2026, 1, 1), None, "Agreement 12, page 5")
    with pytest.raises(Refused):
        ex.approve_rate(app_db, org.preparer, f["id"])
    assert go(app_db, org, as_of=Z)["decided"]["rates"] == []
    ex.approve_rate(app_db, org.reviewer, f["id"])
    r = go(app_db, org, as_of=Z)
    x, = ex.exchanges(app_db, org.auditor, r["id"])
    assert (x["expected"], x["received"], x["difference"], x["final"]) == (375, D("374.20"), D("-0.80"), False)
    assert r["totals"]["USD"]["settlement"]["suggested"]["amount"] == "100.000" and r["totals"]["SAR"]["bank"]["suggested"]["amount"] == "374.200"
    assert of(app_db, org, "not_seen")["status"] == "resolved" and of(app_db, org, "exchange")["status"] == "new"
    d = ex.propose(app_db, org.preparer, r["id"], "exchange", 3, [x["txn_id"]], [x["settlement_id"]], "The bank confirmed it")
    ex.decide(app_db, org.reviewer, d["id"], True)
    r = go(app_db, org, as_of=Z)
    assert ex.exchanges(app_db, org.auditor, r["id"])[0]["final"] and r["totals"]["USD"]["settlement"]["paid in another currency"]["count"] == 1
    assert all(a["class"] == "cannot assess" for a in r["fees"])  # 0.80 did not enter any fee check


def test_the_calendar_of_a_provider(app_db, org, tmp_path):
    """S39 through the database. The card file has no settlement date; the rule gives it."""
    with work(app_db, org.id, org.admin.user_id) as c:
        cal = str(c.execute(text("insert into calendar(org_id, name, weekend) values (:o, 'Bank', '{5,6}') returning id"), {"o": org.id}).scalar())
        c.execute(text("insert into holiday(org_id, calendar_id, day, name) values (:o, :c, '2026-03-08', 'Holiday')"), {"o": org.id, "c": cal})
    me, judge = (signed_in(create(app_db), p) for p in (org.preparer, org.reviewer))
    rule = {"entity_id": org.entity, "provider_id": org.provider, "params": {"keys": [], "basis": "net", "days": 1, "cutoff": "23:00", "calendar": cal}}
    assert me.post("/api/settlement-rules", json={**rule, "params": {**rule["params"], "days": None}}).status_code == 422
    assert me.post("/api/settlement-rules", json={**rule, "params": {**rule["params"], "calendar": org.entity}}).status_code == 422
    n = me.post("/api/settlement-rules", json=rule)
    assert judge.post(f"/api/settlement-rules/{n.json()['id']}/approve", json={}).status_code == 200, n.text
    bring(app_db, org, org.card, write(tmp_path / "c.csv", ["Transaction Date", "Transaction Time", "Transaction Amount", "RRN"], ["2026-03-05", "23:30", 100, "700001"]))
    r = go(app_db, org, as_of=date(2026, 3, 9))
    with work(app_db, org.id, org.auditor.user_id) as c:
        assert c.execute(text("select due from settlement where run_id = :r"), {"r": r["id"]}).scalar() == date(2026, 3, 9)
    assert r["rules"][0]["params"]["holidays"] == ["2026-03-08"] and not any(f["kind"] == "no_settlement_date" for f in r["findings"])


def test_two_runs_at_the_same_moment(app_db, org, tmp_path):
    small(app_db, org, tmp_path)
    bad = []

    def one():
        try:
            go(app_db, org)
        except Exception as e:  # noqa: BLE001
            bad.append(e)
    ts = [Thread(target=one) for _ in range(3)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert not bad and len(ex.case(app_db, org.auditor, of(app_db, org, "not_at_provider")["id"])["runs"]) == 3
    assert steps(app_db, org, of(app_db, org, "not_at_provider")["id"]) == [("found", "new", "preparer")]


@pytest.mark.speed
def test_twenty_thousand_problems(app_db, org, tmp_path):
    n = 20_000
    bring(app_db, org, org.source, write(tmp_path / "p.csv", ["Date", "Amount", "Reference", "Branch"], *[[f"2026-03-{1 + i % 20:02}", "10.25", 700000000000 + i, "Branch"] for i in range(n)]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, *[[d, d, 5, 0, 0, 5, ref, "4401"] for d, ref in (("2026-03-01", "600001"), ("2026-03-31", "600002"))]))
    t = time.perf_counter()
    go(app_db, org)
    go(app_db, org)
    took = time.perf_counter() - t
    c = [c for c in ex.cases(app_db, org.auditor) if c["kind"] == "not_at_provider"]
    assert len(c) == 20 and sum(x["items"] for x in c) == n and sum(x["amount"] for x in c) == D("10.25") * n
    print(f"\n20,000 problems in 20 cases, twice, in {took:.1f} s")
    assert took < 90


def test_the_samples_become_a_short_list(app_db, org):
    """Three banks, one month: a person gets a list that can be worked, and every difference is in it."""
    from revenueos.tests.samples import SAMPLES
    bring(app_db, org, org.source, SAMPLES / "1_System_sales.xlsx")
    for b in "ABC":
        with work(app_db, org.id, org.admin.user_id) as c:
            one = lambda q, **k: str(c.execute(text(q), {"o": org.id, "e": org.entity, "b": b, **k}).scalar())
            p = one("insert into provider(org_id, code, name, kind) values (:o, 'BANK' || :b, 'Bank ' || :b, 'both') returning id")
            a = one("insert into bank_account(org_id, entity_id, bank_name, number, currency) values (:o, :e, 'Bank ' || :b, 'N' || :b, 'SAR') returning id")
            card = one("insert into data_source(org_id, kind, name, provider_id, entity_id, currency) values (:o, 'provider', 'Cards ' || :b, :p, :e, 'SAR') returning id", p=p)
            bank = one("insert into data_source(org_id, kind, name, bank_account_id) values (:o, 'bank', 'Bank ' || :b, :a) returning id", a=a)
        for kind, source in (("2_POS_Bank_", card), ("3_Statement_Bank_", bank)):
            bring(app_db, org, source, next(SAMPLES.glob(f"{kind}{b}*")))
        rule = matching.simulate(app_db, org.preparer, org.entity, p, A, Z)["params"]
        matching.approve_rule(app_db, org.reviewer, matching.propose_rule(app_db, org.preparer, org.entity, p, rule)["id"])
    r = go(app_db, org)
    got = ex.cases(app_db, org.auditor)
    with work(app_db, org.id, org.auditor.user_id) as c:
        loose = c.execute(text("""select count(*) from open_item o where o.run_id = :r and o.class in ('unresolved variance','potential leakage')
            and not exists (select 1 from exception_line l where l.run_id = o.run_id and l.key like o.step || '|%' and (l.txn_id = o.txn_id or (o.settlement_id is not null and l.key like '%|' || (select s.key from settlement s where s.id = o.settlement_id) || '%')))"""), {"r": r["id"]}).scalar()
        n = c.execute(text("select count(*) from open_item where run_id = :r and class in ('unresolved variance','potential leakage')"), {"r": r["id"]}).scalar()
    print(f"\n{n} open differences, {sum(x['items'] for x in got)} lines in {len(got)} cases")
    for x in got:
        print(f"  {x['kind']:16} {x['class']:20} {x['items']:5} {x['amount']:>12} {x['currency']} {x['day_from']} {x['day_to']}")
    assert loose == 0 and len(got) < 25 and sum(x["amount"] == 1212 for x in got if x["kind"] == "fee_only") == 1
