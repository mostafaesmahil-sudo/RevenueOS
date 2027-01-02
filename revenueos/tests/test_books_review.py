"""The cases that an independent review of the money logic found. Each one was wrong once."""
import threading
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS
import pytest
from sqlalchemy import text
from revenueos.books import close, journal, service as books, statement
from revenueos.books.service import CannotRun, NotPossible
from revenueos.books.prove import prove
from revenueos.core.db import work
from revenueos.exceptions import service as exceptions
from revenueos.imports import service as imports
from revenueos.matching import service as matching
from revenueos.reference import service as reference
from revenueos.reporting import service as reporting
from revenueos.tests.test_runs import bring, write
from revenueos.tests.test_books import Shop, balance, CODE, LEDGER
from revenueos.tests.test_channels import approve
A, Z = date(2026, 3, 1), date(2026, 3, 31)
d = lambda n, m=3: date(2026, m, n)
CARD = ["Transaction Date","Posting Date","Transaction Amount","Fee","VAT Amount","Net Amount","RRN","Batch"]
BANK = ["Date","Description","Credit","Debit","Balance"]
POS = ["Date","Amount","Reference","Branch"]
def add(app_db, o, which, **v): return str(reference.add(app_db, o.admin, which, v)["id"])
def gl(app_db, o, cur="SAR"):
    acc = lambda code, role, **v: add(app_db, o, "ledger-accounts", entity_id=o.entity, code=code, name=role, role=role, **v)
    return NS(bank=acc("1001","bank",bank_account_id=o.account), clear=acc("1200","clearing"), fees=acc("5100","fees"), vat=acc("1400","vat"), loss=acc("5900","loss"), src=add(app_db,o,"sources",kind="ledger",name="GL",entity_id=o.entity,currency=cur))

def sale(i, day, a, came=None, fee=0, vat=0):
    return NS(id=i, day=day, amount=D(a), match_id=i, whole=came is not None, came=came, taken=D(a), fee=D(fee), vat=D(vat), settlement_id=9 if came else None, deposit="S-1", late=None, provider="p", sentence=None, suggested=False)


@pytest.mark.parametrize("rows, booked, closing, gap", [
    ([sale(1, d(9), 1000), sale(2, d(9), -100), sale(3, d(8), 100, d(9))], [(8, 100, "Sales of the day"), (9, 900, "Sales of the day"), (9, -100, "Card deposit")], "900", "0"),
    ([sale(1, d(9), 1000), sale(2, d(9), "-97.70"), sale(3, d(8), 100, d(9), "2.00", "0.30")], [(8, 100, "Sales of the day"), (9, "902.30", "Sales of the day"), (9, "-97.70", "Card deposit")], "904.60", "2.30"),
    ([sale(1, d(9), 1000), sale(2, d(9), -60), sale(3, d(9), -40)], [(9, 1000, "Sales"), (9, -60, "POS CR 1"), (9, -40, "POS CR 2")], "900", "0")])
def test_a_credit_is_a_refund_only_when_the_sales_need_it(rows, booked, closing, gap):
    data = {"rows": rows, "alone": [], "unplaced": [], "parts": {}, "was": {}, "ended": {}}
    t, _ = prove(data, [NS(day=d(n), amount=D(a), words=w) for n, a, w in booked], A, Z, D(closing), D(closing), None, [], False)
    assert t["difference"] == D(gap) and [r["what"] for r in t["reasons"]] == (["fees left on the account"] if gap != "0" else [])


@pytest.mark.parametrize("money", [600, 1000])
def test_a_deposit_that_came_in_part_or_before_fees(app_db, org, tmp_path, money):
    g = gl(app_db, org)
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, [d(5), 1000, "700001", "Branch"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, [d(5), d(6), 1000, 20, 3, 977, "700001", "4401"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", BANK, [d(1), "CASH", 5, 0, 5], [d(7), "POS BATCH 4401", money, 0, 5 + money]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(1), "1001", "b", 5, "", "J1", "CASH"], [d(5), "1200", "c", 1000, "", "J2", "Sales"]))
    r = matching.run(app_db, org.preparer, org.entity, A, Z, as_of=Z)
    b = reporting.dashboard(app_db, org.auditor, r["id"])["currencies"][0]["deposits"]
    assert (b["total"], b["matched"], b["lost"]) == (977, money, 377 if money == 600 else 0) and b["rate"] <= 100
    k = books.compare_bank(app_db, org.preparer, g.bank, A, Z, 5)
    entry, = journal.entries(app_db, org.auditor, k["id"])["entries"]
    said = {x["account"]: x["debit"] - x["credit"] for x in entry["lines"]}
    assert said == ({"1001": 600, "5100": 20, "1400": 3, "1200": -623} if money == 600 else {"1001": 1000, "1200": -1000})  # never a loss by itself
    left = sum(said.values()) + 1000 + said["1200"]
    bring(app_db, org, g.src, write(tmp_path / "g2.csv", LEDGER, [d(7), "1200", "c", "", -said["1200"], "J3", "Card deposit"]))
    t = books.check_account(app_db, org.preparer, g.clear, A, Z, left)["totals"]
    assert t["proved"] and D(t["closing"]["expected"]) == (377 if money == 600 else 0)
    if money == 600:  # the rest comes in April, 27 days late, with the number of the batch
        april = date(2026, 4, 1), date(2026, 4, 30)
        bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, [d(2, 4), "POS BATCH 4401", 377, 0, 982]))
        bring(app_db, org, g.src, write(tmp_path / "g3.csv", LEDGER, [d(2, 4), "1200", "c", "", 377, "J4", "Card deposit"]))
        matching.run(app_db, org.preparer, org.entity, *april)
        t = books.check_account(app_db, org.preparer, g.clear, *april, 0)["totals"]
        assert t["proved"] and D(t["closing"]["expected"]) == 0 and D(t["collected"]["system"]) == 377, t


def short(app_db, org, tmp, sold=d(31)):
    """977 was due for a sale of 1,000, and 600 came on 2 April. Sold in March, or on the day before the money."""
    g = gl(app_db, org)
    bring(app_db, org, org.source, write(tmp / "p.csv", POS, [sold, 1000, "700001", "Branch"]))
    bring(app_db, org, org.card, write(tmp / "c.csv", CARD, [sold, d(1, 4), 1000, 20, 3, 977, "700001", "4401"]))
    bring(app_db, org, org.bank, write(tmp / "b.csv", BANK, [d(1), "CASH", 5, 0, 5]))
    bring(app_db, org, g.src, write(tmp / "g.csv", LEDGER, [sold, "1200", "c", 1000, "", "J2", "Sales"]))
    return g


def prove_it(app_db, org, g, span, balance, run=True):
    if run:
        matching.run(app_db, org.preparer, org.entity, *span)
    t = books.check_account(app_db, org.preparer, g.clear, *span, balance)["totals"]
    return t["proved"], *(D(x) for x in (t["opening"]["expected"], t["collected"]["system"], t["collected"]["net"], t["closing"]["expected"]))


APRIL = date(2026, 4, 1), date(2026, 4, 30)


def test_the_rest_of_a_short_deposit_is_not_collected_before_it_comes(app_db, org, tmp_path):
    """March has 600 of 977. In April nothing comes, and then the rest. It was once called collected as soon as April was matched."""
    g = gl(app_db, org)
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, [d(24), 1000, "700001", "Branch"], [d(3, 4), 50, "700002", "Branch"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, [d(24), d(25), 1000, 20, 3, 977, "700001", "4401"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", BANK, [d(1), "CASH", 5, 0, 5], [d(26), "POS BATCH 4401", 600, 0, 605]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(24), "1200", "c", 1000, "", "J2", "Sales"], [d(26), "1200", "c", "", 623, "J3", "Card deposit"], [d(3, 4), "1200", "c", 50, "", "J4", "Sales"]))
    assert prove_it(app_db, org, g, (A, Z), 377) == (True, 0, 623, 600, 377)
    assert prove_it(app_db, org, g, APRIL, 427) == (True, 377, 0, 0, 427)
    assert statement.page(app_db, org.auditor, org.entity, *APRIL)["totals"]["closing"] == 427  # the two pages say the same
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, [d(2, 4), "POS BATCH 4401", 377, 0, 982]))
    bring(app_db, org, g.src, write(tmp_path / "g3.csv", LEDGER, [d(2, 4), "1200", "c", "", 377, "J5", "Card deposit"]))
    assert prove_it(app_db, org, g, APRIL, 50) == (True, 377, 377, 377, 50)


@pytest.mark.parametrize("prior", [True, False])
def test_a_part_that_comes_in_the_next_month(app_db, org, tmp_path, prior):
    """The sale is of March and the part comes in April, with a proof of March before it and without one."""
    g = short(app_db, org, tmp_path)
    if prior:
        assert prove_it(app_db, org, g, (A, Z), 1000) == (True, 0, 0, 0, 1000)
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, [d(2, 4), "POS BATCH 4401", 600, 0, 605]))
    bring(app_db, org, g.src, write(tmp_path / "g2.csv", LEDGER, [d(2, 4), "1200", "c", "", 623, "J3", "Card deposit"]))
    assert prove_it(app_db, org, g, APRIL, 377) == (True, 1000, 623, 600, 377)
    bring(app_db, org, org.bank, write(tmp_path / "b3.csv", BANK, [d(6, 4), "POS BATCH 4401", 377, 0, 982]))
    bring(app_db, org, g.src, write(tmp_path / "g3.csv", LEDGER, [d(6, 4), "1200", "c", "", 377, "J4", "Card deposit"]))
    assert prove_it(app_db, org, g, APRIL, 0) == (True, 1000, 1000, 977, 0)


def test_the_rest_that_two_people_accepted_as_a_loss_is_not_open(app_db, org, tmp_path):
    """The loss is known in March. The run of April must know it too, although the deposit is not one of its own."""
    g = gl(app_db, org)
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, [d(24), 1000, "700001", "Branch"], [d(3, 4), 50, "700002", "Branch"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, [d(24), d(25), 1000, 20, 3, 977, "700001", "4401"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", BANK, [d(1), "CASH", 5, 0, 5], [d(26), "POS BATCH 4401", 600, 0, 605]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(24), "1200", "c", 1000, "", "J2", "Sales"], [d(26), "1200", "c", "", 623, "J3", "Card deposit"], [d(3, 4), "1200", "c", 50, "", "J4", "Sales"]))
    r = matching.run(app_db, org.preparer, org.entity, A, Z, as_of=date(2026, 4, 20))
    assert prove_it(app_db, org, g, (A, Z), 377, run=False)[0]
    s, = {x["settlement_id"] for x in matching.open_items(app_db, org.auditor, r["id"]) if x["settlement_id"]}
    i = exceptions.propose(app_db, org.preparer, r["id"], "write_off", 3, [], [s], "The provider will not pay it")["id"]
    assert prove_it(app_db, org, g, APRIL, 427) == (True, 377, 0, 0, 427)  # one person is not enough
    exceptions.decide(app_db, org.reviewer, i, True)
    assert prove_it(app_db, org, g, APRIL, 50)[4] == 50


def prove_all(app_db, org, w, start=A):
    for code in CODE.values():
        books.check_account(app_db, org.preparer, w.gl[code], start, Z, balance(w.rows, code) if start == A else 0)
    for code in ("1001", "1002"):
        books.compare_bank(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code))


def month(app_db, org):
    s = close.month(app_db, org.auditor, org.entity, A)
    return {x["name"]: x["state"] for x in s["items"] if x["key"] in ("sales_account", "bank_account")}, s["can_close"]


def decide(app_db, org, m, kind="close"):
    i = close.ask(app_db, org.preparer, org.entity, m, kind, "ok")["id"]
    return close.answer(app_db, org.reviewer, i, True)


def test_a_proof_older_than_its_files_stops_the_month(app_db, org, tmp_path):
    w = Shop().ready(app_db, org, tmp_path)
    prove_all(app_db, org, w)
    seen, ready = month(app_db, org)
    assert ready and set(seen.values()) == {"ok"}
    bring(app_db, org, org.bank, write(tmp_path / "lateb.csv", BANK[:4], [d(25), "TRANSFER IN RENTAL", 7000, 0]))
    seen, ready = month(app_db, org)
    assert not ready and [n for n, s in seen.items() if s == "stop"] == ["1201 Card sales, Shops (prove it again)", "1202 Card sales, Application (prove it again)", "1203 Card sales, Kiosk (prove it again)", "1001 Bank one (prove it again)"]
    assert seen["1002 Bank two"] == "ok"
    bring(app_db, org, org.source, write(tmp_path / "late.csv", [*POS, "Sales Channel"], [d(12), 500, "790000000001", "Branch", "Shops"]))
    matching.run(app_db, org.preparer, org.entity, A, Z)
    seen, ready = month(app_db, org)
    assert not ready and sum(s == "stop" for s in seen.values()) == 4


def test_a_proof_of_a_few_days_does_not_prove_the_month(app_db, org, tmp_path):
    w = Shop().ready(app_db, org, tmp_path)
    prove_all(app_db, org, w, d(30))
    seen, _ = month(app_db, org)
    assert all(s == "look" and "only from 2026-03-30" in n for n, s in seen.items() if n.startswith("12"))


def test_a_closed_month_takes_no_new_proof(app_db, org, tmp_path):
    w = Shop().ready(app_db, org, tmp_path)
    prove_all(app_db, org, w)
    decide(app_db, org, A)
    with pytest.raises(CannotRun, match="closed"):
        books.check_account(app_db, org.preparer, w.gl["1201"], A, Z, 12345)
    with pytest.raises(CannotRun, match="closed"):
        books.compare_bank(app_db, org.preparer, w.gl["1001"], A, Z, 1)
    again = close.ask(app_db, org.preparer, org.entity, A, "reopen", "late")["id"]
    april = date(2026, 4, 1), date(2026, 4, 30)
    bring(app_db, org, org.source, write(tmp_path / "ap.csv", [*POS, "Sales Channel"], [d(12, 4), 500, "790000000001", "Branch", "Shops"]))
    bring(app_db, org, w.ledger, write(tmp_path / "apg.csv", LEDGER, *([d(12, 4), code, "c", 500, "", "J", "Sales"] for code in ("1201", "1001", "1002"))))
    matching.run(app_db, org.preparer, org.entity, *april)
    for code in CODE.values():
        books.check_account(app_db, org.preparer, w.gl[code], *april, 500 if code == "1201" else 0)
    for code in ("1001", "1002"):
        books.compare_bank(app_db, org.preparer, w.gl[code], *april)
    decide(app_db, org, april[0])
    with pytest.raises(NotPossible, match="later month"):
        close.answer(app_db, org.reviewer, again, True)


def test_closing_waits_for_a_file_that_is_arriving(app_db, org, tmp_path, monkeypatch):
    w = Shop().ready(app_db, org, tmp_path)
    prove_all(app_db, org, w)
    real, found = imports._records, []

    def slow(*a):
        t = threading.Thread(target=lambda: found.append(close.month(app_db, org.auditor, org.entity, A)["can_close"]) or found.append(_try(lambda: decide(app_db, org, A))))
        t.start()
        t.join(2)
        found.append(t)
        real(*a)

    def _try(f):
        try:
            return f() and "closed"
        except Exception as e:
            return str(e)
    monkeypatch.setattr(imports, "_records", slow)
    bring(app_db, org, org.source, write(tmp_path / "l.csv", [*POS, "Sales Channel"], [d(12), 501, "790000000001", "Branch", "Shops"]))
    thread = next(x for x in found if isinstance(x, threading.Thread))
    thread.join(20)
    assert not thread.is_alive() and "closed" not in found[-1:] and not close.month(app_db, org.auditor, org.entity, A)["closed"], found


@pytest.mark.parametrize("prior", ["proved", "proved and matched again", "first"])
def test_a_sale_paid_weeks_later_is_counted_once(app_db, org, tmp_path, prior):
    g, april = gl(app_db, org), (date(2026, 4, 1), date(2026, 4, 30))
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, [d(10), 1000, "700001", "Branch"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, [d(10), d(31), 1000, 20, 3, 977, "700001", "4401"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", BANK, [d(1), "CASH", 5, 0, 5]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(10), "1200", "c", 1000, "", "J2", "Sales"]))
    matching.run(app_db, org.preparer, org.entity, A, Z)
    if prior != "first":
        assert books.check_account(app_db, org.preparer, g.clear, A, Z, 1000)["totals"]["proved"]
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, [d(2, 4), "POS BATCH 4401", 977, 0, 982]))
    bring(app_db, org, g.src, write(tmp_path / "g2.csv", LEDGER, [d(2, 4), "1200", "c", "", 1000, "J3", "Card deposit"]))
    if "again" in prior:
        matching.run(app_db, org.preparer, org.entity, A, Z)
    matching.run(app_db, org.preparer, org.entity, *april)
    t = books.check_account(app_db, org.preparer, g.clear, *april, 0)["totals"]
    assert D(t["closing"]["expected"]) == 0 and D(t["difference"]) == 0 and not t["without_sale"] and D(t["collected"]["system"]) == 1000, t


def test_entries_of_another_currency_and_vat(app_db, org, tmp_path):
    usd = add(app_db, org, "accounts", entity_id=org.entity, bank_name="USD", number="77", currency="USD")
    g = gl(app_db, org)
    u = add(app_db, org, "ledger-accounts", entity_id=org.entity, code="1009", name="USD bank", role="bank", bank_account_id=usd)
    s, gs = add(app_db, org, "sources", kind="bank", name="USD st", bank_account_id=usd), add(app_db, org, "sources", kind="ledger", name="GLU", entity_id=org.entity, currency="USD")
    bring(app_db, org, s, write(tmp_path / "u.csv", BANK, [d(1), "X", 50, 0, 50], [d(9), "POS COMMISSION", 0, 20, 30], [d(9), "VAT ON POS COMMISSION", 0, 3, 27]))
    bring(app_db, org, gs, write(tmp_path / "gu.csv", LEDGER, [d(1), "1009", "b", 50, "", "J", "X"]))
    got = journal.entries(app_db, org.auditor, books.compare_bank(app_db, org.preparer, u, A, Z, 50)["id"])
    assert [(x["account"], x["debit"]) for e in got["entries"] for x in e["lines"] if x["debit"]] == [("5100", 20), ("1400", 3)]
    with pytest.raises(NotPossible, match="USD"):
        journal.write(got, "odoo")
    assert ",20.00,," in journal.write(got, "netsuite") and "20.000" not in journal.write(got, "sap")


def test_a_sale_nobody_can_place_is_in_no_account(app_db, org, tmp_path):
    p2, g = add(app_db, org, "providers", code="P2", name="Gate", kind="gateway"), gl(app_db, org)
    src = add(app_db, org, "sources", kind="pos", name="web", entity_id=org.entity, currency="SAR", channel="Web")
    two = [add(app_db, org, "ledger-accounts", entity_id=org.entity, code=c, name=c, role="clearing", channel="Web", provider_id=p) for c, p in (("1301", org.provider), ("1302", p2))]
    bring(app_db, org, src, write(tmp_path / "p.csv", POS, [d(10), 1000, "700001", "Branch"]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(10), "1301", "c", 1000, "", "J2", "Sales"]))
    matching.run(app_db, org.preparer, org.entity, A, Z)
    for a, booked in zip(two, (1000, 0)):
        t = books.check_account(app_db, org.preparer, a, A, Z, booked)["totals"]
        assert t["unplaced"]["count"] == 1 and D(t["closing"]["expected"]) == 0


def test_the_overview_counts_only_what_a_filter_can_say(app_db, org, tmp_path):
    b2 = add(app_db, org, "branches", entity_id=org.entity, code="B2", name="Second")
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, [d(5), 1000, "700001", "Branch"], [d(5), 70, "700009", "Branch"], [d(5), 30, "700010", "Second"], [d(9), 10, "700011", "Second"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", CARD, [d(5), d(6), 1000, 20, 3, 977, "700001", "4401"], [d(9), d(10), 10, 0, 0, 10, "700011", "4402"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", BANK, [d(1), "CASH", 5, 0, 5], [d(11), "POS BATCH 4402", 10, 0, 15]))
    r = matching.run(app_db, org.preparer, org.entity, A, Z, as_of=Z)
    for f in ({}, {"branch": b2}, {"provider": org.provider}):
        lost = reporting.dashboard(app_db, org.auditor, r["id"], **f)["currencies"][0]["lost"]
        rows = matching.open_items(app_db, org.auditor, r["id"], "potential leakage", **f)
        assert (lost["n"], lost["amount"]) == (len(rows), sum(x["amount"] for x in rows)), f


def test_a_minus_in_the_debit_column_takes_back(app_db, org, tmp_path):
    g = gl(app_db, org)
    x = bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(1), "1200", "c", 1000, "", "J1", "Sales"], [d(2), "1200", "c", -1000, "", "J2", "Reversal of J1"]))
    assert D(x["totals"]["SAR"]["accepted"]) == 0
    x = bring(app_db, org, g.src, write(tmp_path / "h.csv", LEDGER, [d(3), "1200", "c", 500, "", "J3", "Sales"], [d(4), "1200", "c", "", -200, "J4", "Card deposit"]))  # some programs write every credit with a minus
    assert D(x["totals"]["SAR"]["accepted"]) == 300


def test_cleaning_keeps_the_run_of_a_closed_month(app_db, org, urls, tmp_path):
    from revenueos.tidy import tidy
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, [d(5), 1000, "700001", "Branch"]))
    one = matching.run(app_db, org.preparer, org.entity, A, Z)
    decide(app_db, org, A)
    decide(app_db, org, A, "reopen")  # a closed month takes no new run
    matching.run(app_db, org.preparer, org.entity, A, Z)
    tidy(urls["owner"], 0)
    assert [r["cleared_at"] for r in matching.runs(app_db, org.auditor) if str(r["id"]) == str(one["id"])] == [None]


def test_a_suggestion_nobody_answered_comes_back_next_month(app_db, org, tmp_path):
    g = gl(app_db, org)
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", BANK, [d(30), "TRANSFER AAA", 100, 0, 100], [d(31), "CHEQUE BBB", 500, 0, 600], [d(1, 4), "SMS", 7, 0, 607]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(29), "1001", "b", 600, "", "J1", "Customer X"], [d(1, 4), "1001", "b", 7, "", "J2", "SMS"]))
    a = books.compare_bank(app_db, org.preparer, g.bank, A, Z, 600)["totals"]
    b = books.compare_bank(app_db, org.preparer, g.bank, date(2026, 4, 1), date(2026, 4, 30))["totals"]
    assert a["suggested"] == b["suggested"] == 1 and D(b["unexplained"]) == 0
    assert [x["count"] for x in close.month(app_db, org.auditor, org.entity, A)["items"] if x["key"] == "suggestions"] == [1]


def test_a_file_added_by_mistake_can_be_taken_back(app_db, org, tmp_path):
    from sqlalchemy.exc import DBAPIError
    from revenueos.imports.check import Refused
    w = Shop().ready(app_db, org, tmp_path)
    prove_all(app_db, org, w)
    was = matching.run(app_db, org.preparer, org.entity, A, Z)
    wrong = write(tmp_path / "wrong.csv", [*POS, "Sales Channel"], [d(12), 500, "790000000001", "Branch", "Shops"])
    b = bring(app_db, org, org.source, wrong)
    bad = matching.run(app_db, org.preparer, org.entity, A, Z)
    assert bad["totals"] != was["totals"]
    with pytest.raises(DBAPIError):  # not without the function that writes who and why
        with work(app_db, org.preparer.org_id, org.preparer.user_id) as c:
            c.execute(text("update import_batch set status = 'taken back' where id = :b"), {"b": b["id"]})
    got = imports.take_back(app_db, org.preparer, b["id"], "The file of another shop")
    assert (got["status"], got["taken_back_why"], got["taken_back_by"]) == ("taken back", "The file of another shop", org.preparer.name)
    assert matching.runs(app_db, org.auditor)[0]["totals"] == bad["totals"] and imports.rows(app_db, org.auditor, b["id"], "accepted")  # nothing is deleted
    assert not close.month(app_db, org.auditor, org.entity, A)["can_close"]  # the last run counted it
    assert matching.run(app_db, org.preparer, org.entity, A, Z)["totals"] == was["totals"]
    with pytest.raises(Refused, match="Only a finished file"):
        imports.take_back(app_db, org.preparer, b["id"], "again")
    assert bring(app_db, org, org.source, wrong)["id"] != b["id"]  # the same file may be added again


def test_a_ledger_file_taken_back_and_a_closed_month(app_db, org, tmp_path):
    from revenueos.imports.check import Refused
    w = Shop().ready(app_db, org, tmp_path)
    extra = bring(app_db, org, w.ledger, write(tmp_path / "x.csv", LEDGER, [d(12), "1201", "c", 77, "", "J", "Wrong"], [d(12), "1001", "c", 77, "", "J", "Wrong"]))
    one, two = [d(12), 500, "790000000001", "Branch", "Shops"], [d(13), 60, "790000000002", "Branch", "Shops"]
    first = bring(app_db, org, org.source, write(tmp_path / "s.csv", [*POS, "Sales Channel"], one))
    again = bring(app_db, org, org.source, write(tmp_path / "t.csv", [*POS, "Sales Channel"], one, two))
    assert again["rows"]["ignored"] == 1
    with pytest.raises(Refused, match="later file"):  # its sale is counted here, and left out there
        imports.take_back(app_db, org.preparer, first["id"], "wrong")
    for x in (again, first, extra):
        imports.take_back(app_db, org.preparer, x["id"], "wrong")
    matching.run(app_db, org.preparer, org.entity, A, Z)
    prove_all(app_db, org, w)
    seen, ready = month(app_db, org)
    assert ready and set(seen.values()) == {"ok"}
    decide(app_db, org, A)
    used = next(x["id"] for x in imports.listing(app_db, org.auditor) if x["status"] == "finished")
    with pytest.raises(Refused, match="is closed"):
        imports.take_back(app_db, org.preparer, used, "late")
