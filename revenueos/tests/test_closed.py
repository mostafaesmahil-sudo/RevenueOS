"""P0-1: a closed month takes no decision, by the program or in the database itself. All numbers are invented."""
import threading
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos.api.app import create
from revenueos.books import close, service as books
from revenueos.core.db import work
from revenueos.exceptions import service as ex
from revenueos.fees import service as fees
from revenueos.matching import service as matching
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_books import LEDGER, Shop, balance
from revenueos.tests.test_books_review import POS, gl, prove_all
from revenueos.tests.test_cases import of, pair
from revenueos.tests.test_fee_runs import agree, cards, rule
from revenueos.tests.test_runs import bring, go, write

A, Z, APRIL = date(2026, 3, 1), date(2026, 3, 31), date(2026, 4, 1)
CLOSED = "2026-03 is closed"


def shut(app_db, o, month=A, kind="close"):
    """Closes or opens a month in the database, without the list that the program asks for."""
    with work(app_db, o.id, o.preparer.user_id) as c:
        i = c.execute(text("insert into period_close(org_id, entity_id, month, kind, note, state, created_by) values (:o, :e, :m, :k, 'n', '{}', :u) returning id"), {"o": o.id, "e": o.entity, "m": month, "k": kind, "u": o.preparer.user_id}).scalar()
    with work(app_db, o.id, o.reviewer.user_id) as c:
        c.execute(text("insert into period_close_verdict(org_id, close_id, approved, decided_by) values (:o, :i, true, :u)"), {"o": o.id, "i": i, "u": o.reviewer.user_id})


def loss(app_db, o, run, *txns, why="Cannot be recovered", **k):
    return ex.propose(app_db, o.preparer, run["id"], "write_off", 1, list(txns), [], why, **k)["id"]



def test_a_loss_in_a_closed_month_is_refused_and_an_open_month_is_unchanged(app_db, org, tmp_path):
    _, (sale, _) = pair(app_db, org, tmp_path)
    bring(app_db, org, org.source, write(tmp_path / "more.csv", POS, ["2026-03-02", 45, "700009", "Branch"]))
    r = go(app_db, org)
    other = next(x["txn_id"] for x in matching.open_items(app_db, org.auditor, r["id"], step=1) if x["name"] == "700009")
    waiting, approved = loss(app_db, org, r, sale), loss(app_db, org, r, other)
    ex.decide(app_db, org.reviewer, approved, True)
    shut(app_db, org)
    site = signed_in(create(app_db), org.reviewer)
    got = site.post(f"/api/decisions/{waiting}/decide", json={"approved": True})  # proposed before closing
    assert got.status_code == 409 and CLOSED in got.json()["detail"] and "next open month" in got.json()["detail"], got.text
    with pytest.raises(DBAPIError, match=CLOSED):
        ex.undo(app_db, org.preparer, approved, "Take it back")
    ex.decide(app_db, org.reviewer, waiting, False, "The month is closed")  # nothing waits for ever
    got = signed_in(create(app_db), org.preparer).post("/api/decisions", json={"run_id": str(r["id"]), "kind": "write_off", "step": 1, "transactions": [sale], "reason": "x"})
    assert got.status_code == 409 and CLOSED in got.json()["detail"]
    with pytest.raises(DBAPIError, match=CLOSED):  # nor past the program
        with work(app_db, org.id, org.preparer.user_id) as c:
            d = c.execute(text("insert into decision(org_id, entity_id, run_id, kind, step, currency, reason, created_by) values (:o, :e, :r, 'write_off', 1, 'SAR', 'x', :u) returning id"), {"o": org.id, "e": org.entity, "r": r["id"], "u": org.preparer.user_id}).scalar()
            c.execute(text("insert into decision_line(org_id, decision_id, side, key, label, amount) values (:o, :d, 'left', :k, 'x', 60)"), {"o": org.id, "d": d, "k": f"t|{sale}"})
    shut(app_db, org, kind="reopen")
    ex.decide(app_db, org.reviewer, loss(app_db, org, r, sale), True)
    assert D(go(app_db, org)["totals"]["SAR"]["pos"]["confirmed loss"]["amount"]) == 105


def test_notes_and_files_stay_possible_and_say_that_they_came_later(app_db, org, tmp_path):
    pair(app_db, org, tmp_path)
    i = of(app_db, org, "not_at_provider")["id"]
    ex.act(app_db, org.preparer, i, "note", "Before")
    shut(app_db, org)
    ex.act(app_db, org.preparer, i, "note", "After")
    ex.add_file(app_db, org.preparer, i, "mail.txt", b"The provider answered")
    assert [(h["kind"], h["after_close"]) for h in ex.case(app_db, org.auditor, i)["history"]] == [("found", False), ("note", False), ("note", True), ("file", True)]
    shut(app_db, org, kind="reopen")
    ex.act(app_db, org.preparer, i, "note", "Open again")
    assert [h["after_close"] for h in ex.case(app_db, org.auditor, i)["history"]] == [False, False, True, True, False]


def test_only_the_open_part_of_two_months_can_be_decided(app_db, org, tmp_path):
    """A loss belongs to the month of each record. A match belongs to the month in which the money came."""
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, ["2026-03-31", 60, "700001", "Branch"], ["2026-04-02", 40, "700002", "Branch"], ["2026-03-30", 90, "700003", "Branch"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Batch"], ["2026-04-20", "2026-04-20", 60, 0, 0, 60, "888888", "4402"], ["2026-03-12", "2026-03-12", 88, 0, 0, 88, "999999", "4403"]))
    r = matching.run(app_db, org.preparer, org.entity, A, date(2026, 4, 30))
    with work(app_db, org.id, org.auditor.user_id) as c:
        n = dict(c.execute(text("select t.reference, t.id from open_item o join txn t on t.id = o.txn_id where o.run_id = :r and o.step = 1"), {"r": r["id"]}).all())
    shut(app_db, org)
    with pytest.raises(DBAPIError, match=CLOSED):
        loss(app_db, org, r, n["700001"], n["700002"])
    ex.decide(app_db, org.reviewer, loss(app_db, org, r, n["700002"]), True)
    late = ex.propose(app_db, org.preparer, r["id"], "manual_match", 1, [n["700001"], n["888888"]], [], "Sold in March, sent by the provider in April")
    ex.decide(app_db, org.reviewer, late["id"], True)
    with pytest.raises(DBAPIError, match=CLOSED):  # both records are of March
        ex.propose(app_db, org.preparer, r["id"], "manual_match", 1, [n["700003"], n["999999"]], [], "Typed wrong")


def test_fee_claims(app_db, org, tmp_path):
    cards(app_db, org, tmp_path)
    agree(app_db, org, rule(rate=D(2)))
    r = go(app_db, org)
    first = fees.claim(app_db, org.preparer, r["id"], "overcharge", "x", "y")
    one = [x["id"] for x in fees.rows(app_db, org.auditor, r["id"], "proposed overcharge")]
    shut(app_db, org)
    with pytest.raises(DBAPIError, match=CLOSED):
        fees.decide(app_db, org.reviewer, first["id"], True)
    fees.decide(app_db, org.reviewer, first["id"], False, "The month is closed")
    with pytest.raises(fees.Unclear, match="its month is closed"):
        fees.claim(app_db, org.preparer, r["id"], "overcharge", "x", "y")
    with pytest.raises(DBAPIError, match=CLOSED):
        fees.claim(app_db, org.preparer, r["id"], "overcharge", "x", "y", one)
    shut(app_db, org, kind="reopen")
    fees.decide(app_db, org.reviewer, fees.claim(app_db, org.preparer, r["id"], "overcharge", "x", "y")["id"], True)


def test_ledger_matches(app_db, org, tmp_path):
    g = gl(app_db, org)
    bank = ["Date", "Description", "Credit", "Debit", "Balance"]
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", bank, ["2026-03-01", "CASH", 5, 0, 5], ["2026-03-20", "TRANSFER ONE", 90, 0, 95]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, ["2026-03-01", "1001", "b", 5, "", "J1", "CASH"], ["2026-03-28", "1001", "b", 80, "", "J2", "Typed wrong"]))
    r = books.compare_bank(app_db, org.preparer, g.bank, A, Z, 85, 95)
    a, b = (next(x["line"]["id"] for x in books.bank_open(app_db, org.auditor, r["id"], side=s)) for s in ("ledger", "bank"))
    d = books.propose_match(app_db, org.preparer, r["id"], [a], [b], "Typed wrong")["id"]
    shut(app_db, org)
    with pytest.raises(DBAPIError, match=CLOSED):
        books.decide_match(app_db, org.reviewer, d, True)
    books.decide_match(app_db, org.reviewer, d, False, "The month is closed")
    with pytest.raises(DBAPIError, match=CLOSED):
        books.propose_match(app_db, org.preparer, r["id"], [a], [b], "Again")
    shut(app_db, org, kind="reopen")
    books.decide_match(app_db, org.reviewer, books.propose_match(app_db, org.preparer, r["id"], [a], [b], "Again")["id"], True)


def ready(app_db, org, tmp_path):
    """A complete month with one sale that the provider does not have."""
    w = Shop().ready(app_db, org, tmp_path)
    bring(app_db, org, org.source, write(tmp_path / "x.csv", [*POS, "Sales Channel"], [date(2026, 3, 12), 500, "790000000001", "Branch", "Shops"]))
    w.run = matching.run(app_db, org.preparer, org.entity, A, Z)
    prove_all(app_db, org, w)
    with work(app_db, org.id, org.auditor.user_id) as c:
        w.sale = c.execute(text("select o.txn_id from open_item o join txn t on t.id = o.txn_id where o.run_id = :r and t.reference = '790000000001'"), {"r": w.run["id"]}).scalar()
    return w


def line(app_db, org, key):
    return next(x for x in close.month(app_db, org.auditor, org.entity, A)["items"] if x["key"] == key)


def test_what_was_decided_is_inside_the_month_that_closes(app_db, org, tmp_path):
    w = ready(app_db, org, tmp_path)
    d = loss(app_db, org, w.run, w.sale)
    ask = close.ask(app_db, org.preparer, org.entity, A, "close", "One loss waits")["id"]
    ex.decide(app_db, org.reviewer, d, True)
    with pytest.raises(books.NotPossible, match="Something changed"):  # it was not in the list that the first person saw
        close.answer(app_db, org.reviewer, ask, True)
    close.answer(app_db, org.reviewer, ask, False, "A loss was approved meanwhile")
    assert (line(app_db, org, "run")["state"], line(app_db, org, "run")["name"]) == ("stop", "decision made later")
    with pytest.raises(books.NotPossible, match="must be finished"):
        close.ask(app_db, org.preparer, org.entity, A, "close", "x")
    matching.run(app_db, org.preparer, org.entity, A, Z)
    prove_all(app_db, org, w)
    assert line(app_db, org, "run")["state"] == "ok" and D(line(app_db, org, "losses")["amount"]) == 500
    close.answer(app_db, org.reviewer, close.ask(app_db, org.preparer, org.entity, A, "close", "Checked")["id"], True)
    with pytest.raises(DBAPIError, match=CLOSED):
        ex.undo(app_db, org.preparer, d, "x")
    # opened by two people, decided again, matched again and closed again: both events stay in the history
    close.answer(app_db, org.reviewer, close.ask(app_db, org.preparer, org.entity, A, "reopen", "The provider paid it")["id"], True)
    ex.decide(app_db, org.reviewer, ex.undo(app_db, org.preparer, d, "The provider paid it")["id"], True)
    assert line(app_db, org, "run")["name"] == "decision made later"
    matching.run(app_db, org.preparer, org.entity, A, Z)
    prove_all(app_db, org, w)
    close.answer(app_db, org.reviewer, close.ask(app_db, org.preparer, org.entity, A, "close", "Checked again")["id"], True)
    m = close.month(app_db, org.auditor, org.entity, A)
    assert m["closed"] and [(h["kind"], h["approved"]) for h in reversed(m["history"])] == [("close", False), ("close", True), ("reopen", True), ("close", True)]


@pytest.mark.parametrize("first", ["loss", "month"])
def test_a_decision_and_a_closing_at_the_same_moment(app_db, org, tmp_path, first):
    """One of them waits for the other, and then sees it. Never both."""
    w = ready(app_db, org, tmp_path)
    d = loss(app_db, org, w.run, w.sale)
    ask = close.ask(app_db, org.preparer, org.entity, A, "close", "One loss waits")["id"]
    said = {}

    def second():
        try:
            close.answer(app_db, org.reviewer, ask, True) if first == "loss" else ex.decide(app_db, org.reviewer, d, True)
            said["second"] = "done"
        except Exception as e:
            said["second"] = str(e)
    t = threading.Thread(target=second)
    with work(app_db, org.id, org.reviewer.user_id) as c:  # the first one is half way, not saved yet
        if first == "loss":
            c.execute(text("insert into decision_verdict(decision_id, org_id, approved, decided_by) values (:d, :o, true, :u)"), {"d": d, "o": org.id, "u": org.reviewer.user_id})
        else:
            c.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"close {org.entity}"})
            c.execute(text("insert into period_close_verdict(org_id, close_id, approved, decided_by) values (:o, :i, true, :u)"), {"o": org.id, "i": ask, "u": org.reviewer.user_id})
        t.start()
        t.join(2)
        assert t.is_alive()  # it waits
    t.join(20)
    assert ("Something changed" if first == "loss" else CLOSED) in said["second"], said
    m = close.month(app_db, org.auditor, org.entity, A)
    assert m["closed"] == (first == "month")
