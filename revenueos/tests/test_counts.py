"""Which run counts, a run calculated again, and a history that shows when it was changed."""
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from revenueos.audit import tables as history
from revenueos.books import service as books
from revenueos.core.db import work
from revenueos.imports import service as imports
from revenueos.matching import service as matching
from revenueos.reporting import service as reporting
from revenueos.tests.test_closed import shut
from revenueos.tests.test_runs import bring, go, small, write

A, Z = date(2026, 3, 1), date(2026, 3, 31)
d = lambda n: date(2026, 3, n)
STATEMENT = ["Date", "Description", "Credit", "Debit", "Balance"]


def counts(app_db, o):
    return {r["id"]: r["counts"] for r in matching.runs(app_db, o.auditor)}


def shown(app_db, o):
    """The run that the home page, the companies' page and the books use."""
    with work(app_db, o.id, o.auditor.user_id) as c:
        used = books._card_run(c, o.entity, A, Z)
    g = reporting.group(app_db, o.auditor)["currencies"][0]["companies"]
    return {str(reporting.overview(app_db, o.auditor)["runs"][0]["id"]), str(g[0]["run"]), str(used[0] if isinstance(used, (list, tuple)) else used)}, len(g)


def test_two_runs_of_a_month_one_counts(app_db, org, tmp_path):
    small(app_db, org, tmp_path, statement=False)
    one = go(app_db, org, as_of=Z)
    bring(app_db, org, org.bank, write(tmp_path / "late.csv", STATEMENT, ["2026-03-04", "POS BATCH 4401", 296.55, 0, 296.55]))
    two = go(app_db, org, as_of=Z)
    assert counts(app_db, org) == {two["id"]: [[A, Z]], one["id"]: []} and shown(app_db, org) == ({str(two["id"])}, 1)
    assert matching.report(app_db, org.auditor, one["id"])["totals"] == one["totals"]  # the old one stays readable
    with pytest.raises(matching.CannotRun, match="already counts"):
        matching.choose(app_db, org.preparer, two["id"], "again")
    matching.choose(app_db, org.preparer, one["id"], "The late file was wrong")
    assert counts(app_db, org) == {one["id"]: [[A, Z]], two["id"]: []} and shown(app_db, org) == ({str(one["id"])}, 1)
    said, = matching.report(app_db, org.auditor, one["id"])["chosen"]
    assert said["reason"] == "The late file was wrong" and said["by"] == "preparer"
    three = go(app_db, org, as_of=Z)
    assert counts(app_db, org)[three["id"]] == [[A, Z]] and shown(app_db, org) == ({str(three["id"])}, 1)  # a later run replaces the choice
    own = reporting.dashboard(app_db, org.auditor, three["id"])["currencies"][0]
    assert reporting.group(app_db, org.auditor)["currencies"][0]["sales"]["total"] == own["sales"]["total"]


def test_days_that_overlap_are_named_and_never_added(app_db, org, tmp_path):
    small(app_db, org, tmp_path)
    one, two = go(app_db, org, d(1), d(15), as_of=Z), go(app_db, org, d(10), d(31), as_of=Z)
    assert counts(app_db, org) == {two["id"]: [[d(10), d(31)]], one["id"]: [[d(1), d(9)]]}
    middle = go(app_db, org, d(12), d(20), as_of=Z)
    assert counts(app_db, org) == {middle["id"]: [[d(12), d(20)]], two["id"]: [[d(10), d(11)], [d(21), d(31)]], one["id"]: [[d(1), d(9)]]}
    days = [x for p in counts(app_db, org).values() for a, b in p for x in range(a.day, b.day + 1)]
    assert sorted(days) == list(range(1, 32))
    last = go(app_db, org, d(1), d(9), as_of=Z)
    x, = reporting.group(app_db, org.auditor)["currencies"][0]["companies"]
    assert str(x["run"]) == str(last["id"]) and x["sales"]["total"] == 360  # one run, never the sum of several


def test_a_choice_needs_a_reason_and_an_open_month(app_db, org, owner, tmp_path):
    small(app_db, org, tmp_path)
    one, _ = go(app_db, org, as_of=Z), go(app_db, org, as_of=Z)
    with pytest.raises(DBAPIError):
        matching.choose(app_db, org.preparer, one["id"], "  ")
    with pytest.raises(DBAPIError, match="cannot be changed|permission denied"):
        with work(app_db, org.id, org.preparer.user_id) as c:
            c.execute(text("delete from run_choice"))
    shut(app_db, org)
    with pytest.raises(DBAPIError, match="is closed"):
        matching.choose(app_db, org.preparer, one["id"], "x")


# ------------------------------------------------------------ calculated again
def test_the_same_answer_after_everything_moved(app_db, org, tmp_path):
    small(app_db, org, tmp_path, statement=False)
    r = go(app_db, org, as_of=Z)
    assert matching.check_again(app_db, org.auditor, r["id"]) == {"answer": "same", "places": [], "engine": matching.ENGINE, "now": matching.ENGINE, "details": True}
    b = bring(app_db, org, org.source, write(tmp_path / "more.csv", ["Date", "Amount", "Reference", "Branch"], ["2026-03-05", 11, "700500", "Branch"]))["id"]
    r2 = go(app_db, org, as_of=Z)
    bring(app_db, org, org.bank, write(tmp_path / "late.csv", STATEMENT, ["2026-03-04", "POS BATCH 4401", 296.55, 0, 296.55]))
    imports.take_back(app_db, org.preparer, b, "wrong file")
    for x in (r, r2):  # files that came later or were taken back later change nothing
        got = matching.check_again(app_db, org.auditor, x["id"])
        assert got["answer"] == "same", got
    now = matching.report(app_db, org.auditor, r["id"])
    assert now["checked"]["answer"] == "same" and (now["totals"], now["result_print"]) == (r["totals"], r["result_print"])
    with work(app_db, org.id, org.auditor.user_id) as c:
        assert c.execute(text("select count(*) from run_check")).scalar() == 3


def test_a_changed_amount_is_found_with_its_place(app_db, org, owner, tmp_path):
    """Somebody with the password of the database owner changes one stored amount."""
    small(app_db, org, tmp_path)
    r = go(app_db, org, as_of=Z)
    with work(owner) as c:
        c.execute(text("alter table open_item disable trigger user"))
        i = c.execute(text("update open_item set amount = amount + 1 where id = (select min(id) from open_item where run_id = :r and class = 'potential leakage') returning txn_id"), {"r": r["id"]}).scalar()
        c.execute(text("alter table open_item enable trigger user"))
    got = matching.check_again(app_db, org.auditor, r["id"])
    p = next(x for x in got["places"] if x["what"] == "difference")
    assert got["answer"] == "different" and p["where"] == f"#{i}" and "61" in p["stored"] and "60" in p["calculated"]


def test_an_older_engine_cannot_be_compared(app_db, org, tmp_path, monkeypatch):
    small(app_db, org, tmp_path)
    r = go(app_db, org, as_of=Z)
    monkeypatch.setattr(matching, "ENGINE", "99")
    got = matching.check_again(app_db, org.auditor, r["id"])
    assert (got["answer"], got["places"], got["now"]) == ("older", [], "99")


# ------------------------------------------------------------ the history
def test_the_history_shows_a_changed_and_a_removed_line(app_db, org, owner, tmp_path):
    small(app_db, org, tmp_path)
    go(app_db, org, as_of=Z)
    first = history.check(app_db, org.auditor)
    assert first["good"] and first["seal"]["no"] >= 1
    go(app_db, org, as_of=Z)
    second = history.check(app_db, org.auditor)
    assert second["good"] and second["seal"]["no"] > first["seal"]["no"]
    with work(app_db, org.id, org.auditor.user_id) as c:
        a, b = c.execute(text("select min(id), max(id) from audit_log")).one()
    with work(owner) as c:
        c.execute(text("alter table audit_log disable trigger user"))
        c.execute(text("update audit_log set action = 'x' where id = :i"), {"i": a})
        c.execute(text("delete from audit_log where id = :i"), {"i": b})
        c.execute(text("alter table audit_log enable trigger user"))
    got = history.check(app_db, org.auditor)
    assert not got["good"] and {(x["what"], x["line"]) for x in got["wrong"]} == {("changed", a), ("removed", b)}


def test_a_new_fingerprint_does_not_hide_the_change(app_db, org, owner, tmp_path):
    small(app_db, org, tmp_path)
    go(app_db, org, as_of=Z)
    with work(app_db, org.id, org.auditor.user_id) as c:
        a = c.execute(text("select min(id) from audit_log")).scalar()
    with work(owner) as c:
        c.execute(text("alter table audit_log disable trigger user"))
        c.execute(text("update audit_log set action = 'x' where id = :i"), {"i": a})
        c.execute(text("alter table audit_log enable trigger user"))
        c.execute(text("update audit_print p set print = print_of(l) from audit_log l where l.id = p.audit_id and l.id = :i"), {"i": a})
    got = history.check(app_db, org.auditor)
    assert not got["good"] and {x["what"] for x in got["wrong"]} == {"seal"}


def test_the_program_cannot_write_fingerprints(app_db, org):
    for q in ("delete from audit_print", "update audit_print set print = 'x'", "insert into audit_seal(org_id, no, lines, before, print) values (current_org(), 1, 1, '', 'x')", "update audit_seal set print = 'x'"):
        with pytest.raises(DBAPIError):
            with work(app_db, org.id, org.admin.user_id) as c:
                c.execute(text(q))
