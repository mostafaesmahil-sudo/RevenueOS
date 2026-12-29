"""Reading a file: no database. The last word is always 'every row is in exactly one place'."""
import csv
from datetime import date, datetime, time
from decimal import Decimal as D
from pathlib import Path

import openpyxl, pytest
from hypothesis import given, settings, strategies as st

from revenueos.imports import check as ch, files, reasons, values as val

TODAY = date(2026, 12, 26)
CTX = {k: ch.Context(k, "SAR", "SA", TODAY) for k in ("pos", "provider", "bank")}
POS, CARD, BANK = ["Date", "Amount", "Reference", "Branch"], ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Terminal ID", "Transaction Type"], ["Date", "Description", "Credit", "Debit", "Balance"]


def run(side, head, body, mapping=None, ctx=None, first=2):
    return ch.check([("S", [(1, head), *((i, r) for i, r in enumerate(body, first))])], [], ctx or CTX[side], mapping)


def why(done):
    return {x.no: (x.quality, x.reasons) for x in done.rows if x.reasons}


def balanced(done):
    n, t = ch.counts(done), ch.totals(done)
    assert n["read"] == n["accepted"] + n["rejected"] + n["ignored"]
    for c in t.values():
        assert D(c["read"]) == D(c["accepted"]) + D(c["rejected"]) + D(c["ignored"])
    assert all((x.txn is not None) == (x.quality in ("accepted", "warned")) and (x.quality == "accepted") == (not x.reasons) for x in done.rows)
    assert all(r in reasons.TEXT for x in done.rows for r in x.reasons)
    return n, t


# ------------------------------------------------------------ one cell
@pytest.mark.parametrize("v,want", [("1,234.50", "1234.50"), ("1,234,567", "1234567"), ("(12.50)", "-12.50"), ("12.50-", "-12.50"), ("-12.5", "-12.5"), ("−7", "-7"), ("SAR 1,000.00", "1000"), ("45.00 ر.س", "45"), ("١٬٢٣٤٫٥٠", "1234.50"), ("+5", "5"), (".5", "0.5"), (12, "12"), (0.1 + 0.2, "0.3"), (12.350000000000001, "12.35")])
def test_amounts(v, want):
    assert val.amount(v) == D(want)


@pytest.mark.parametrize("v,why_", [("12,50", "comma"), ("1.250,50", "comma"), ("1,00,000", "comma"), ("abc", "amount"), ("12.5.0", "amount"), ("#REF!", "amount"), ("5%", "amount"), (True, "amount"), (float("nan"), "amount"), (float("inf"), "amount"), (1e18, "amount"), ("1e5", "amount"), ("12 50", "amount")])
def test_unclear_amounts_are_refused(v, why_):
    with pytest.raises(val.Bad, match=why_):
        val.amount(v)


def test_decimal_comma_when_a_person_says_so():
    assert val.amount("1.250,50", "decimal") == D("1250.50") and val.amount("12,5", "decimal") == D("12.5")
    with pytest.raises(val.Bad):
        val.amount("1,250.50", "decimal")


@pytest.mark.parametrize("v", ["2026-03-05", "2026/3/5", "20260305", 20260305, "05/03/2026", "5-3-26", "05.03.2026", "Mar 05, 2026", "05-Mar-2026", "5 March 2026", "05MAR26", "٠٥/٠٣/٢٠٢٦", "5 مارس 2026", datetime(2026, 3, 5), date(2026, 3, 5), 46086, "2026-03-05T14:02:11Z", "05/03/2026 02:02:11 PM"])
def test_dates(v):
    assert val.moment(v)[0] == date(2026, 3, 5)


@pytest.mark.parametrize("v", ["31/02/2026", "1447-09-16", "16/09/1447", "abc", "2026", 5, 12.5, "00/00/0000", "2026-13-01", "13/13/2026", "05/03/2026 25:00"])
def test_impossible_dates_are_refused(v):
    with pytest.raises(val.Bad):
        val.moment(v)


def test_the_order_of_day_and_month():
    assert val.day_first(["01/02/2026", "13/02/2026"]) == (True, "proved") and val.day_first(["01/02/2026", "02/13/2026"]) == (False, "proved")
    assert val.day_first(["01/02/2026"]) == (True, "assumed") and val.day_first([datetime(2026, 1, 2), "2026-01-02"])[1] == ""
    assert val.moment("05/03/2026 14:02")[1] == time(14, 2) and val.moment("03/05/2026", False)[0] == date(2026, 3, 5)


def test_codes():
    assert {val.code(v)[0] for v in ("000700002", "700002 ", 700002, 700002.0, "700002.0", "700-002\t", "٧٠٠٠٠٢")} == {"700002"}
    assert val.code("6.12799E+11") == ("", True) and val.code(1234567890123450) == ("", True) and val.code("1234567890123456") == ("1234567890123456", False)
    assert val.code("N/A") == ("", False) and val.code("0") == ("", False) and val.code(None) == ("", False)
    assert val.machine("terminal 7710100000000003") == val.machine("7710100000000003\t") and val.machine("T9") == ("T9", False)


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.none(), st.text(max_size=20), st.integers(), st.floats(), st.booleans(), st.datetimes(), st.times()))
def test_any_cell_is_read_or_refused(v):
    for f in (val.amount, val.moment, val.code, val.machine, val.clock, val.text, val.blank):
        try:
            f(v)
        except val.Bad as e:
            assert str(e) in reasons.REJECTED


# ------------------------------------------------------------ whole files
def test_every_bad_row_has_its_place_and_reason():
    done = run("pos", POS, [["2026-03-01", 10, "700001", "B1"], ["x", 500, "700002", "B1"], ["2026-03-01", "abc", "700003", ""], ["2026-03-01", 0, "700004", ""], [None, 9, "700005", ""], ["2026-03-01", None, "700006", ""], [None] * 4, ["2026-03-01", "10.005", "700007", ""], ["Total", 519, None, None], ["Printed by the system", None, None, None], ["bad", "bad", "x", ""]])
    assert why(done) == {3: ("rejected", ["date"]), 4: ("rejected", ["amount"]), 5: ("rejected", ["zero"]), 6: ("rejected", ["no_date"]), 7: ("rejected", ["no_amount"]), 9: ("rejected", ["decimals"]), 10: ("ignored", ["total_row"]), 11: ("rejected", ["date", "no_amount"]), 12: ("rejected", ["date", "amount"])}
    n, t = balanced(done)
    assert (n["read"], n["accepted"], n["blank"]) == (10, 1, 1) and t["SAR"]["ignored"] == "519.00"


def test_warnings_keep_the_row():
    done = run("pos", POS, [["2026-03-01", 10, None, ""], ["2026-03-01", 11, "6.1E+11", ""], [46082, 12, "700003", ""], ["2027-05-01", 13, "700004", ""], *[["2026-03-01", 20 + i, "700005", ""] for i in range(6)], ["2026-03-01", 14, "700006", ""], ["2026-03-01", 14, "700006", ""]])
    w = why(done)
    assert (w[2], w[3], w[4], w[5]) == (("warned", ["no_reference"]), ("warned", ["rounded_reference"]), ("warned", ["date_serial"]), ("warned", ["future_date"]))
    assert all(w[i] == ("warned", ["repeated_reference"]) for i in range(6, 12)) and w[13] == ("warned", ["repeated_row"])
    assert {x.txn["reference"] for x in done.rows[4:10]} == {"700005"}  # P10: the reference is kept
    balanced(done)


def test_a_comma_that_is_not_clear():
    body = [["2026-03-01", "12,50", "700001", ""], ["2026-03-01", "1,234", "700002", ""], ["2026-03-01", "7.00", "700003", ""]]
    assert why(run("pos", POS, body)) == {2: ("rejected", ["comma"]), 3: ("rejected", ["comma"])}  # once one comma is unclear, all are
    done = run("pos", POS, body[:1] + [["2026-03-01", "1.234,00", "700002", ""]], {"decimal_comma": True})
    assert [str(x.amount.amount) for x in done.rows] == ["12.50", "1234.00"]


def test_currencies():
    done = run("pos", [*POS, "Currency"], [["2026-03-01", "1.234", "1", "", "KWD"], ["2026-03-01", "5", "2", "", "usd"], ["2026-03-01", "5", "3", "", "XYZ"], ["2026-03-01", "5", "4", "", None]])
    assert [x.quality for x in done.rows] == ["accepted", "accepted", "rejected", "accepted"]
    assert {k: v["read"] for k, v in balanced(done)[1].items()} == {"KWD": "1.234", "USD": "5.00", "SAR": "5.00", "unknown": "5"}
    assert why(run("pos", POS, [["2026-03-01", 5, "1", ""]], ctx=ch.Context("pos", None, "", TODAY))) == {2: ("rejected", ["currency"])}


def test_kinds_and_declined():
    types = ["PURCHASE", "REFUND", "Reversal", "Chargeback", "DECLINED", "مرتجع"]
    done = run("provider", CARD, [["2026-03-01", "2026-03-02", 100, 0, 0, 100, f"70000{i}", "T1", t] for i, t in enumerate(types)] + [["2026-03-01", "2026-03-02", -40, 0, 0, -40, "700009", "T1", ""]])
    assert [(x.txn or {}).get("kind") for x in done.rows] == ["sale", "refund", "reversal", "chargeback", None, "refund", "refund"]
    assert [int(x.amount.amount) for x in done.rows] == [100, -100, -100, -100, 100, -100, -40] and done.rows[4].reasons == ["declined"]


def test_fee_and_vat_are_two_amounts_whatever_the_file_says():
    row = lambda fee, net, g=200, t="Purchase", vat="0.60": ["2026-03-01", "2026-03-02", g, fee, vat, net, "700001", "T1", t]
    parts = lambda d: [(str(x.txn["fee"].amount), str(x.txn["vat"].amount)) for x in d.rows]
    assert parts(run("provider", CARD, [row("4.00", "195.40")])) == parts(run("provider", CARD, [row("4.60", "195.40")])) == [("4.00", "0.60")]
    assert parts(run("provider", CARD, [row("-4.00", "195.40", vat="-0.60")])) == [("4.00", "0.60")]
    assert parts(run("provider", CARD, [row("4.60", None)])) == [("4.00", "0.60")]  # no net: the VAT rate of the country shows it
    charged, returned = run("provider", CARD, [row("4.00", "-204.60", t="Refund")]), run("provider", CARD, [row("4.00", "-195.40", t="Refund")])
    assert parts(charged) == [("4.00", "0.60")] and parts(returned) == [("-4.00", "-0.60")]
    assert why(run("provider", CARD, [row("4.00", "150.00")]))[2][1] == ["net"] and why(run("provider", CARD, [row("4.004", "195.40")]))[2][1] == ["fee_rounded"]
    assert why(run("provider", CARD, [row("abc", "195.40")]))[2][1] == ["fee"] and why(run("provider", CARD, [["2026-03-01", "??", 200, 4, 0.6, 195.4, "1", "T1", ""]]))[2][1] == ["posting"]


def test_statements():
    body = [["2026-03-01", "Opening balance", None, None, 100], ["2026-03-01", "POS 1", 50, 0, 150], ["2026-03-02", "Commission", 0, -5, 145], ["2026-03-02", "Transfer", None, "45.00", 100], ["2026-03-03", "Odd", 5, 5, 100], [None, "continued text", None, None, None]]
    done = run("bank", BANK, body)
    assert [str(x.txn["amount"].amount) for x in done.rows if x.txn] == ["50.00", "-5.00", "-45.00"] and done.notes["balance"] == {"checked": 2, "breaks": 0, "rows": [], "last": {"amount": "100", "day": "2026-03-02"}}
    assert why(done) == {2: ("ignored", ["balance_line"]), 6: ("rejected", ["both_sides"]), 7: ("ignored", ["text_only"])}
    assert run("bank", BANK, body[3:0:-1]).notes["balance"]["breaks"] == 0  # newest first
    assert run("bank", BANK, [body[1], body[3], ["2026-03-04", "POS 2", 7, 0, 107]]).notes["balance"]["rows"] == [["S", 3]]  # a line is missing
    one = run("bank", ["Date", "Details", "Amount"], [["2026-03-01", "POS", 50], ["2026-03-01", "Fee", -5]])
    assert [int(x.amount.amount) for x in one.rows] == [50, -5]


def test_a_real_day_order_problem_is_reported():
    assert run("pos", POS, [["01/02/2026", 1, "700001", ""]]).notes["date_order"] == {"Date": "assumed"}
    done = run("pos", POS, [["02/13/2026", 1, "700001", ""], ["01/02/2026", 1, "700002", ""]])
    assert done.rows[1].txn["txn_date"] == date(2026, 1, 2) and "date_order" not in done.notes
    done = run("pos", POS, [["13/02/2026", 1, "1", ""], ["14/02/2026", 1, "2", ""], ["02/13/2026", 1, "3", ""]])
    assert done.notes["date_order"] == {"Date": "mixed"} and why(done) == {4: ("rejected", ["date"])}


# ------------------------------------------------------------ card data
PAN = ["4111111111111111", "5500 0000 0000 0004", "4012-8888-8888-1881"]


@pytest.mark.parametrize("title,value", [("Card Number", PAN[0]), ("PAN", 4111111111111111), ("CVV", "123"), ("Notes", None)])
def test_card_data_stops_the_import(title, value):
    body = [["2026-03-01", 5, f"70000{i}", "B1", value or PAN[i]] for i in range(3)]
    with pytest.raises(ch.Refused) as e:
        run("pos", [*POS, title], body)
    assert title in str(e.value) and not any(p[-4:] in str(e.value) for p in PAN)


def test_masked_cards_and_long_numbers_are_fine():
    body = [["2026-03-01", 5, f"70000{i}", "B1", "411111******1111", 7710100000000003 + i, f"{4000000000000000 + 7 * i}"] for i in range(200)]
    assert balanced(run("pos", [*POS, "Card Number", "Terminal ID", "Order"], body))[0]["accepted"] == 200


# ------------------------------------------------------------ columns
def test_the_title_row_and_a_persons_choice():
    rows = [(1, ["Merchant report"]), (2, []), (3, ["التاريخ", "المبلغ", "رقم المرجع", "الفرع"]), (7, ["2026-03-01", "١٠", "٧٠٠٠٠١", "فرع"])]
    done = ch.check([("S", rows)], [], CTX["pos"])
    assert (done.rows[0].no, done.rows[0].txn["reference"], int(done.rows[0].amount.amount)) == (7, "700001", 10)
    with pytest.raises(ch.Refused, match="date"):
        run("pos", ["Amount", "Reference", "When"], [[5, "700001", "2026-03-01"]])
    assert run("pos", ["Amount", "Reference", "When"], [[5, "700001", "2026-03-01"]], {"columns": {"date": "When", "amount": "Amount", "reference": "Reference"}}).rows[0].quality == "accepted"
    with pytest.raises(ch.Refused, match="do not fit"):
        run("pos", POS, [["2026-03-01", 1, "1", ""]], {"columns": {"date": "Nope", "amount": "Amount"}})
    with pytest.raises(files.ReadError):
        run("pos", ["a", "b"], [["1", "2"]])


def test_sheets_that_are_not_used_are_named():
    a = [(1, POS), (2, ["2026-03-01", 5, "700001", ""])]
    done = ch.check([("Jan", a), ("Notes", [(1, ["hello"]), (2, ["world"])]), ("Feb", [(1, POS), (9, ["2026-03-02", 6, "700002", ""])])], ["Old"], CTX["pos"])
    assert [(x.sheet, x.no) for x in done.rows] == [("Jan", 2), ("Feb", 9)]
    assert done.notes["sheets_not_used"] == [{"sheet": "Notes", "rows": 2}] and done.notes["hidden_sheets"] == ["Old"]


# ------------------------------------------------------------ files on disk
def test_row_numbers_are_those_of_the_file(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    for no, r in ((2, POS), (3, ["2026-03-01", 5, "700001", "B"]), (8, ["2026-03-01", 6, "700002", "B"])):
        for i, v in enumerate(r, 1):
            ws.cell(no, i, v)
    wb.create_sheet("Secret").sheet_state = "hidden"
    wb.save(tmp_path / "a.xlsx")
    done = ch.check(*files.read(tmp_path / "a.xlsx"), CTX["pos"])
    assert [x.no for x in done.rows] == [3, 8] and done.notes["hidden_sheets"] == ["Secret"]
    (tmp_path / "a.csv").write_text('Date,Amount,Reference,Branch\n2026-03-01,5,700001,"two\nlines"\n\n2026-03-01,6,700002,B\n', encoding="cp1256")
    assert [x.no for x in ch.check(*files.read(tmp_path / "a.csv"), CTX["pos"]).rows] == [2, 5]


def test_damaged_files(tmp_path):
    good = Path(__file__).resolve().parents[2] / "samples" / "1_System_sales.xlsx"
    for name, data in {"half.xlsx": good.read_bytes()[:20000], "empty.csv": b"", "old.xls": b"\xd0\xcf\x11\xe0" + b"0" * 100, "x.csv": b"\x00\x01\x02" * 50, "zip.xlsx": b"PK\x05\x06" + b"\0" * 18}.items():
        (tmp_path / name).write_bytes(data)
        with pytest.raises(files.ReadError):
            ch.check(*files.read(tmp_path / name), CTX["pos"])


# ------------------------------------------------------------ the sample files, added up again by a second program
SAMPLES = sorted((Path(__file__).resolve().parents[2] / "samples").glob("*_*.*"))


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.name)
def test_the_samples_equal_their_files(path):
    side = {"1": "pos", "2": "provider", "3": "bank"}[path.name[0]]
    if path.suffix == ".csv":
        rows = list(csv.reader(path.open(encoding="utf-8-sig")))
    else:
        rows = [list(r) for r in openpyxl.load_workbook(path).active.iter_rows(values_only=True)]
    top = next(i for i, r in enumerate(rows) if sum(v not in (None, "") for v in r) >= 5)
    head, body = rows[top], [r for r in rows[top + 1:] if any(v not in (None, "") for v in r)]
    num = lambda r, *names: sum((abs(D(str(r[head.index(n)] or 0))) * s for n, s in names), D(0))
    find = lambda *starts: next(h for h in head if h.startswith(starts))
    pick = [(find("Credit"), 1), (find("Debit"), -1)] if side == "bank" else [(find("Amount", "Value of Sales", "Txn. Amount", "Transaction amount"), 1)]
    if side != "bank":  # the sign of a refund comes from its type or its own minus
        kind = next((i for i, h in enumerate(head) if h and "type" in h.lower() and h.lower().startswith(("transaction", "txn"))), None)
        amount = lambda r: num(r, *pick) * (-1 if str(r[head.index(pick[0][0])]).startswith("-") or (kind is not None and "refund" in str(r[kind]).lower()) else 1)
    else:
        amount = lambda r: num(r, *pick)
    done = ch.check(*files.read(path), CTX[side])
    n, t = balanced(done)
    assert (n["read"], D(t["SAR"]["read"])) == (len(body), sum(map(amount, body)))
    assert n["rejected"] == 0 and n["accepted"] == len(body)
    if side == "bank":
        assert done.notes["balance"]["breaks"] == 0
    if side == "provider":
        assert done.notes["fee_includes_vat"]["how"] == "proved" and not any("net" in x.reasons for x in done.rows)


def test_every_reason_is_also_in_arabic():
    from pathlib import Path
    from revenueos.imports.reasons import TEXT
    page = (Path(__file__).resolve().parents[2] / "frontend/src/ar.ts")
    if page.exists():  # the package for users holds it too
        there = page.read_text(encoding="utf-8")
        assert not [x for x in TEXT.values() if f"\n{x}=" not in there]
