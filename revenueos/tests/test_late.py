"""Money that comes long after the usual days. There is no limit of time, but the batch number and the exact amount must fit, and nothing else may fit."""
from datetime import date, timedelta
import pytest
from sqlalchemy import text
from revenueos.books import journal, service as books, statement
from revenueos.core.db import work
from revenueos.matching import service as matching
from revenueos.reporting import service as reporting
from revenueos.tests.test_books_review import BANK, CARD, LEDGER, POS, d, gl, prove_it
from revenueos.tests.test_runs import bring, write

MARCH = date(2026, 3, 1), date(2026, 3, 31)
SALE = [d(5), d(6), 1000, 20, 3, 977, "700001", "4401"]


def shop(app_db, org, tmp, *bank, card=(SALE,), pos=([d(5), 1000, "700001", "Branch"],)):
    bring(app_db, org, org.source, write(tmp / "p.csv", POS, *pos))
    bring(app_db, org, org.card, write(tmp / "c.csv", CARD, *card))
    bring(app_db, org, org.bank, write(tmp / "b.csv", BANK, *lines([d(1), "CASH", 5], *bank)))


def lines(*rows, start=0):
    for day, words, amount in rows:
        start += amount
        yield [day, words, amount, 0, start]


def run(app_db, org, span=MARCH):
    return matching.run(app_db, org.preparer, org.entity, *span)["id"]


def paid(app_db, org, i):
    """[(lines, amount)] of the final deposit matches, and what is still open of the deposits."""
    with work(app_db, org.id, org.preparer.user_id) as c:
        m = [tuple(r) for r in c.execute(text("select m.type, (select count(*) from match_line l where l.match_id = m.id and l.side = 'right'), (select sum(amount) from match_line l where l.match_id = m.id and l.side = 'right')::int from recon_match m where m.run_id = :r and m.step = 3 and m.final order by 3, 2"), {"r": i})]
        o = [int(a) for a, in c.execute(text("select amount from open_item where run_id = :r and step = 3 and settlement_id is not null order by 1"), {"r": i})]
    return m, o


def same(app_db, org, i):
    got = matching.check_again(app_db, org.preparer, i)
    assert got["answer"] == "same", got["places"]
    return True


def month(day):
    first = day.replace(day=1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


@pytest.mark.parametrize("days", [11, 25, 31, 90, 400])
def test_a_whole_deposit_that_came_late(app_db, org, tmp_path, days):
    day = d(6) + timedelta(days=days)
    shop(app_db, org, tmp_path)
    old = run(app_db, org)
    assert paid(app_db, org, old) == ([], [977])
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, *lines([day, "POS BATCH 4401", 977], start=5)))
    new = run(app_db, org)
    assert paid(app_db, org, new) == ([("one to one", 1, 977)], [])
    assert same(app_db, org, new) and same(app_db, org, old)
    later = run(app_db, org, month(day))  # the month of the money sees it too
    assert paid(app_db, org, later) == ([("one to one", 1, 977)], [])
    assert same(app_db, org, later)


def test_the_rest_and_several_late_parts(app_db, org, tmp_path):
    shop(app_db, org, tmp_path, [d(7), "POS BATCH 4401", 600])
    assert paid(app_db, org, run(app_db, org))[1] == [377]
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, *lines([d(20, 6), "POS BATCH 4401", 300], start=605)))
    i = run(app_db, org)
    assert paid(app_db, org, i)[1] == [377]  # 300 is not what is missing: it stays open
    bring(app_db, org, org.bank, write(tmp_path / "b3.csv", BANK, *lines([d(2, 7), "POS BATCH 4401", 77], start=905)))
    for span in (MARCH, (d(1, 6), d(31, 7))):
        i = run(app_db, org, span)
        assert paid(app_db, org, i) == ([("one to many", 3, 977)], []), span
        assert same(app_db, org, i)


def test_what_must_stay_open(app_db, org, tmp_path):
    """Without the batch number, with another amount, or with two lines that fit."""
    shop(app_db, org, tmp_path, [d(1, 5), "POS DEPOSIT", 977], [d(2, 5), "POS BATCH 4401", 976])
    for span in (MARCH, month(d(1, 5))):
        assert paid(app_db, org, run(app_db, org, span))[0] == []
    assert paid(app_db, org, run(app_db, org))[1] == [977]
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, *lines([d(1, 7), "POS BATCH 4401", 977], [d(3, 7), "POS BATCH 4401", 977], start=1958)))
    for span in (MARCH, month(d(1, 7))):
        assert paid(app_db, org, run(app_db, org, span))[0] == [], span


def test_a_batch_number_that_is_used_again(app_db, org, tmp_path):
    """Batch 4401 comes back in June with the same amount. Its money is for the sale of June, never for the one of March."""
    shop(app_db, org, tmp_path, [d(8, 6), "POS BATCH 4401", 977], card=(SALE, [d(5, 6), d(6, 6), 1000, 20, 3, 977, "700009", "4401"]), pos=([d(5), 1000, "700001", "Branch"], [d(5, 6), 1000, "700009", "Branch"]))
    assert paid(app_db, org, run(app_db, org)) == ([], [977])
    assert paid(app_db, org, run(app_db, org, month(d(5, 6)))) == ([("one to one", 1, 977)], [])
    assert paid(app_db, org, run(app_db, org)) == ([], [977])


def test_late_money_is_counted_once(app_db, org, tmp_path):
    """The month of the money and the month of the sale name the same deposit and the same line, and the month of the money reports no second sale."""
    shop(app_db, org, tmp_path)
    run(app_db, org)
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, *lines([d(10, 6), "POS BATCH 4401", 977], start=5)))
    june, march = run(app_db, org, month(d(10, 6))), run(app_db, org)
    with work(app_db, org.id, org.preparer.user_id) as c:
        q = "select distinct g.key, l.txn_id from match_line l join recon_match m on m.id = l.match_id and m.step = 3 and m.final and l.side = 'right' join match_line k on k.match_id = m.id and k.side = 'left' join settlement g on g.id = k.settlement_id where m.run_id = :r"
        one, two = ([tuple(r) for r in c.execute(text(q), {"r": i})] for i in (june, march))
    assert one == two and len(one) == 1
    assert [x["deposits"]["total"] for x in reporting.dashboard(app_db, org.auditor, march)["currencies"]] == [977]
    assert sum(x["deposits"]["total"] for x in reporting.dashboard(app_db, org.auditor, june)["currencies"]) == 0


@pytest.mark.parametrize("first", [0, 600])
@pytest.mark.parametrize("order", ["june", "june march", "march june"])
def test_the_account_proof_after_late_money(app_db, org, tmp_path, first, order):
    """The collection is counted once, in the month of its money, whichever month is run again and in whichever order."""
    g, june, rest = gl(app_db, org), (d(1, 4), d(30, 6)), 977 - first  # a proof starts on the day after the last one
    shop(app_db, org, tmp_path, *([[d(7), "POS BATCH 4401", 600]] if first else []))
    row = lambda day, debit, credit, n, w: [day, "1200", "c", debit, credit, n, w]
    now = first and first + 23
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, row(d(5), 1000, "", "J1", "Sales"), *([row(d(7), "", now, "J2", "Card deposit")] if first else [])))
    assert prove_it(app_db, org, g, MARCH, 1000 - now) == (True, 0, now, first, 1000 - now)
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, *lines([d(9, 6), "CASH", 10], [d(10, 6), "POS BATCH 4401", rest], start=5 + first)))
    bring(app_db, org, g.src, write(tmp_path / "g2.csv", LEDGER, [d(9, 6), "1001", "b", 10, "", "J4", "CASH"], row(d(10, 6), "", 1000 - now, "J3", "Card deposit")))
    for which in order.split():
        run(app_db, org, june if which == "june" else MARCH)
    assert prove_it(app_db, org, g, june, 0, run=False) == (True, 1000 - now, 1000 - now, rest, 0)
    assert statement.page(app_db, org.auditor, org.entity, *june)["totals"]["closing"] == 0
    k = books.compare_bank(app_db, org.preparer, g.bank, *june, 15 + first)
    entry, = journal.entries(app_db, org.auditor, k["id"])["entries"]
    said = {x["account"]: x["debit"] - x["credit"] for x in entry["lines"]}
    assert said == ({"1001": 377, "1200": -377} if first else {"1001": 977, "5100": 20, "1400": 3, "1200": -1000})
    assert prove_it(app_db, org, g, MARCH, 1000 - now, run=False) == (True, 0, now, first, 1000 - now)  # March is as it was


def test_the_bank_entry_of_the_first_month_stays(app_db, org, tmp_path):
    """March has 600 of the deposit. The rest comes in June and March is run again: its entry still takes the fees and leaves the rest on the sales account."""
    g = gl(app_db, org)
    shop(app_db, org, tmp_path, [d(7), "POS BATCH 4401", 600])
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [d(1), "1001", "b", 5, "", "J1", "CASH"]))

    def entry():
        k = books.compare_bank(app_db, org.preparer, g.bank, *MARCH, 5)
        e, = journal.entries(app_db, org.auditor, k["id"])["entries"]
        return {x["account"]: x["debit"] - x["credit"] for x in e["lines"]}
    run(app_db, org)
    want = {"1001": 600, "5100": 20, "1400": 3, "1200": -623}
    assert entry() == want
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, *lines([d(10, 6), "POS BATCH 4401", 377], start=605)))
    i = run(app_db, org)
    assert paid(app_db, org, i) == ([("one to many", 2, 977)], [])
    assert entry() == want


def test_an_earlier_part_that_this_run_has_seen_already(app_db, org, tmp_path):
    """Due on 14 April, 600 on 21 April, the rest on 20 June. The run of June reads the line of 21 April by itself, and the deposit from the older run: the line is still there once."""
    shop(app_db, org, tmp_path, [d(21, 4), "POS BATCH 4401", 600], card=([d(13, 4), d(14, 4), *SALE[2:]],), pos=([d(13, 4), 1000, "700001", "Branch"],))
    assert paid(app_db, org, run(app_db, org, month(d(1, 4))))[1] == [377]
    bring(app_db, org, org.bank, write(tmp_path / "b2.csv", BANK, *lines([d(20, 6), "POS BATCH 4401", 377], start=605)))
    i = run(app_db, org, month(d(1, 6)))
    assert paid(app_db, org, i) == ([("one to many", 2, 977)], [])
    assert same(app_db, org, i)
    with work(app_db, org.id, org.preparer.user_id) as c:
        assert c.execute(text("select count(*) from match_line where run_id = :r and txn_id is not null"), {"r": i}).scalar() == 2
