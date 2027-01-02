"""The statement of sales: opening balance, sales, collected, closing balance, one line for each transaction. All numbers are invented."""
import io, random
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import openpyxl, pytest

from revenueos.api.app import create
from revenueos.books import statement
from revenueos.imports import service as imports
from revenueos.matching import service as matching
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_books import Shop
from revenueos.tests.test_channels import APP
from revenueos.tests.test_runs import bring, write

DEC, JAN, FEB = (date(2026, 12, 1), date(2026, 12, 31)), (date(2027, 1, 1), date(2027, 1, 31)), (date(2027, 2, 1), date(2027, 2, 28))
CARD = ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Batch"]
BANK = ["Date", "Description", "Credit", "Debit", "Balance"]
POS = ["Date", "Amount", "Reference", "Branch"]
dec, jan, feb = (lambda n: date(2026, 12, n)), (lambda n: date(2027, 1, n)), (lambda n: date(2027, 2, n))


def december(app_db, o, tmp):
    bring(app_db, o, o.source, write(tmp / "p12.csv", POS, [dec(10), 1000, "700001", "Branch"], [dec(30), 2000, "700002", "Branch"], [dec(31), 500, "700003", "Branch"]))
    bring(app_db, o, o.card, write(tmp / "c12.csv", CARD, [dec(10), dec(11), 1000, 20, 3, 977, "700001", "4401"], [dec(30), jan(3), 2000, 40, 6, 1954, "700002", "4402"]))
    bring(app_db, o, o.bank, write(tmp / "b12.csv", BANK, [dec(1), "CASH", 5, 0, 5], [dec(11), "POS BATCH 4401", 977, 0, 982]))
    matching.run(app_db, o.preparer, o.entity, *DEC, as_of=DEC[1])


def january(app_db, o, tmp, paid=1954):
    bring(app_db, o, o.source, write(tmp / "p01.csv", POS, [jan(5), 300, "700004", "Branch"], [jan(20), 700, "700005", "Branch"]))
    bring(app_db, o, o.card, write(tmp / "c01.csv", CARD, [jan(5), jan(6), 300, 6, ".90", "293.10", "700004", "4403"]))
    bring(app_db, o, o.bank, write(tmp / "b01.csv", BANK, [jan(3), "POS BATCH 4402", paid, 0, 982 + paid], [jan(6), "POS BATCH 4403", "293.10", 0, D("1275.10") + paid]))
    return matching.run(app_db, o.preparer, o.entity, *JAN, as_of=JAN[1])


def see(app_db, o, span, **k):
    return statement.page(app_db, o.auditor, o.entity, *span, **k)


def sums(x):
    t = x["totals"]
    return [t[k] for k in ("opening", "sales", "collected", "closing")]


def test_a_december_sale_that_was_paid_in_january(app_db, org, tmp_path):
    december(app_db, org, tmp_path)
    before = see(app_db, org, DEC)
    assert sums(before) == [0, 3500, 1000, 2500]
    january(app_db, org, tmp_path)
    for again in (False, True):  # a new run of December changes no figure
        if again:
            matching.run(app_db, org.preparer, org.entity, *DEC)
        assert sums(see(app_db, org, DEC)) == [0, 3500, 1000, 2500]
        x = see(app_db, org, JAN)
        assert sums(x) == [2500, 1000, 2300, 1200]
        line = {r["reference"]: r for r in x["lines"]}
        a = line["700002"]
        assert (a["day"], a["opening"], a["sales"], a["collected"], a["closing"], a["came"], a["fee"], a["vat"]) == (dec(30), 2000, 0, 2000, 0, jan(3), 40, 6)
        assert (line["700003"]["opening"], line["700003"]["closing"]) == (500, 500) and "700001" not in line
        assert x["totals"]["net"] == D("2247.10")  # exactly what the bank received in January
        assert [(m["month"], m["opening"], m["collected"], m["closing"]) for m in x["months"]] == [("2026-12", 2500, 2000, 500), ("2027-01", 0, 300, 700)]
    y = see(app_db, org, (DEC[0], JAN[1]))
    assert sums(y) == [0, 4500, 3300, 1200]
    f = see(app_db, org, FEB)
    assert sums(f) == [1200, 0, 0, 1200] and f["never_matched"]["count"] == 0
    assert [r["reference"] for r in see(app_db, org, JAN, show="open")["lines"]] == ["700003", "700005"] and see(app_db, org, JAN, find="700002")["found"] == 1


def test_a_deposit_that_came_in_part(app_db, org, tmp_path):
    """1,500 of 1,954 came on 3 January and the rest on 9 January. Each period shows the money of its own bank lines."""
    december(app_db, org, tmp_path)
    january(app_db, org, tmp_path, 1500)
    x = see(app_db, org, JAN)
    assert sums(x) == [2500, 1000, 1846, 1654] and x["totals"]["net"] == D("1793.10")
    assert [(r["collected"], r["closing"]) for r in x["lines"] if r["kind"] == "part"] == [(1546, -1546)]
    bring(app_db, org, org.bank, write(tmp_path / "b02.csv", BANK, [jan(9), "POS BATCH 4402", 454, 0, "3229.10"]))
    for period in (DEC, JAN, FEB):  # a run of any of the months may be the one that knows
        matching.run(app_db, org.preparer, org.entity, *period)
        assert sums(see(app_db, org, (JAN[0], jan(8)))) == [2500, 300, 1846, 954]
        y = see(app_db, org, (jan(9), JAN[1]))
        assert sums(y) == [954, 700, 454, 1200] and y["totals"]["net"] == 454
        assert sums(see(app_db, org, JAN)) == [2500, 1000, 2300, 1200] and sums(see(app_db, org, FEB)) == [1200, 0, 0, 1200]


def test_what_was_never_matched_is_said(app_db, org, tmp_path):
    december(app_db, org, tmp_path)
    bring(app_db, org, org.source, write(tmp_path / "p01.csv", POS, [jan(5), 300, "700004", "Branch"]))
    x = see(app_db, org, JAN)
    assert sums(x) == [2500, 0, 0, 2500]
    n = x["never_matched"]
    assert (n["count"], n["amount"], n["first"]) == (1, 300, jan(5)) and x["old"]


def test_a_file_taken_back_changes_the_statement_at_once(app_db, org, tmp_path):
    december(app_db, org, tmp_path)
    assert sums(see(app_db, org, DEC)) == [0, 3500, 1000, 2500]
    bank = next(b for b in imports.listing(app_db, org.auditor) if "b12.csv" in str(b))
    imports.take_back(app_db, org.preparer, str(bank["id"]), "the wrong file")
    assert sums(see(app_db, org, DEC)) == [0, 3500, 0, 3500]  # the run still says that it came, but its bank line is gone


def test_sold_and_cancelled_moves_no_money(app_db, org, tmp_path):
    bring(app_db, org, org.source, write(tmp_path / "p.csv", POS, [dec(30), 80, "700009", "Branch"], [jan(2), -80, "700009", "Branch"], [jan(4), 50, "700010", "Branch"]))
    matching.run(app_db, org.preparer, org.entity, DEC[0], JAN[1])
    d, j = see(app_db, org, DEC), see(app_db, org, JAN)
    assert d["totals"]["closing"] == j["totals"]["opening"] == 80
    assert j["totals"]["collected"] == 0 and j["totals"]["closing"] == 50 and j["totals"]["cancelled"] == 0


@pytest.fixture
def shop(app_db, org, tmp_path):
    w = Shop()
    gone = {w.bank[2][i][0] for i in (4, 9)}
    w.lost = [r for r in w.card if r[7] == APP and r[1] in gone]
    return w.ready(app_db, org, tmp_path, drop_bank={(2, 4), (2, 9)})


def test_every_closing_is_the_next_opening(app_db, org, shop):
    """Cut the month anywhere: nothing falls between two periods, and every day has the money of its own bank lines."""
    a, z = date(2026, 3, 1), date(2026, 3, 31)
    whole, r = see(app_db, org, (a, z)), random.Random(5)
    assert whole["totals"]["closing"] == sum(x[2] for x in shop.lost) > 0
    assert whole["totals"]["net"] == sum(D(x[2]) for rows in shop.bank.values() for x in rows if x[0] <= z)
    cuts = [a, *sorted(r.sample([a + timedelta(n) for n in range(1, 31)], 6)), z + timedelta(1)]
    got = [see(app_db, org, (x, y - timedelta(1))) for x, y in zip(cuts, cuts[1:])]
    for x, y in zip(got, got[1:]):
        assert x["totals"]["closing"] == y["totals"]["opening"]
    for k in ("sales", "refunds", "collected", "fee", "vat", "net"):
        assert sum(x["totals"][k] for x in got) == whole["totals"][k]
    for (x, y), one in zip(zip(cuts, cuts[1:]), got):
        assert one["totals"]["net"] == sum(D(b[2]) for rows in shop.bank.values() for b in rows if x <= b[0] < y)
    parts = [see(app_db, org, (cuts[2], cuts[3]), channel=c)["totals"] for c in got[2]["channels"]]
    assert sum(p["closing"] for p in parts) == see(app_db, org, (cuts[2], cuts[3]))["totals"]["closing"]


def test_the_lines_come_in_pages_and_all_are_in_excel(app_db, org, shop, tmp_path, monkeypatch):
    monkeypatch.setattr(statement, "PAGE", 50)
    span, rows = (date(2026, 3, 1), date(2026, 3, 31)), []
    while more := see(app_db, org, span, after=len(rows))["lines"]:
        rows += more
    t = see(app_db, org, span)["totals"]
    assert len(rows) == t["count"] > 100 and [r["id"] for r in rows] == list(range(1, len(rows) + 1)) and sum(r["closing"] for r in rows) == t["closing"]
    path = tmp_path / "s.xlsx"
    assert statement.workbook(app_db, org.auditor, org.entity, *span, str(path)).startswith("Sales statement")
    for only in (True, False):
        b = openpyxl.load_workbook(path, data_only=only)
        s, front = b["Transactions"], {r[0]: r[2] for r in b["Summary"].iter_rows(values_only=True)}
        assert s.max_row == len(rows) + 1
        close = front["Closing balance: not collected yet"]
        assert abs(D(str(close)) - t["closing"]) < D("0.001") if only else close.startswith("=SUM(")
    assert s["L2"].value == "=H2+I2-J2-K2" and s["S2"].value


def test_a_suggestion_is_never_called_collected():
    r = SimpleNamespace(id=1, day=dec(30), amount=D(90), match_id=5, found=True, whole=False, came=None, guess=True, suggested=False, deposit="S-7", reference="700001", description="", branch=None, channel="", provider_name=None, settlement_id=3, late=None, whole_sum=D(90))
    x = statement._sale(r, *JAN)
    assert (x.opening, x.collected, x.closing, x.asks) == (90, 0, 90, True) and "only suggested" in x.why and statement._sum([x])["asks"] == 90


def test_who_may_see_it(app_db, org, two, shop):
    span = date(2026, 3, 1), date(2026, 3, 31)
    assert statement.page(app_db, two[1].auditor, org.entity, *span) is None
    site, q = create(app_db), f"entity={org.entity}&date_from={span[0]}&date_to={span[1]}"
    mine, theirs = signed_in(site, org.auditor), signed_in(site, two[1].auditor)
    assert mine.get(f"/api/statement?{q}&show=open").json()["found"] == len(shop.lost) and theirs.get(f"/api/statement?{q}").status_code == 404 == theirs.get(f"/api/statement.xlsx?{q}").status_code
    f = mine.get(f"/api/statement.xlsx?{q}")
    assert f.status_code == 200 and "Summary" in openpyxl.load_workbook(io.BytesIO(f.content), read_only=True).sheetnames
    with pytest.raises(statement.CannotRun):
        statement.page(app_db, org.auditor, org.entity, span[1], span[0])
