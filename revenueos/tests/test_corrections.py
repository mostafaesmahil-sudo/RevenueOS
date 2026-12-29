"""Mistakes that the review of version 1.0.0 found in the figures. Each one has its test here, so it cannot come back. All numbers are invented."""
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from openpyxl import load_workbook

import revenueos
from revenueos.books import close, engine as eng, journal, service as books
from revenueos.imports import check as ch, service as imports, values as val
from revenueos.matching import deposits as dp, service as matching
from revenueos.matching.model import Item, Limits, Result
from revenueos.matching.sales import match_sales
from revenueos.reporting import service as reporting, views
from revenueos.tests.test_books import A, CODE, LEDGER, Shop, Z, balance
from revenueos.tests.test_books_review import gl
from revenueos.tests.test_runs import bring, write

L = Limits()
day = lambda n: date(2026, 3, n)
CARD = ["Transaction Date", "Settlement Date", "Transaction Amount", "Fee", "VAT", "Net Amount", "RRN", "Transaction Type"]


def read(side, head, *rows, mapping=None):
    return ch.check([("S", [(1, head), *((i, list(r)) for i, r in enumerate(rows, 2))])], [], ch.Context(side, "SAR", today=day(28)), mapping)


def said(done):
    return [(x.quality, x.reasons, x.txn and (x.txn["kind"], str(x.txn["amount"].amount))) for x in done.rows]


# ------------------------------------------------------------ reading a file
def test_money_that_came_back_is_money_in():
    row = lambda ref, amount, word, fee=0, vat=0, net=None: ["2026-03-02", "2026-03-03", amount, fee, vat, amount if net is None else net, ref, word]
    done = read("provider", CARD, row("700001", 500, "Chargeback Reversal"), row("700002", 300, "Refund Reversal"), row("700003", 120, "Representment"), row("700004", 500, "Chargeback"), row("700005", 40, "Refund"), row("700006", 500, "Chargeback Reversal", 10, 1.5, 488.5), row("700007", -90, "Refund Reversal"))
    assert said(done) == [("accepted", [], ("chargeback", "500.00")), ("accepted", [], ("reversal", "300.00")), ("accepted", [], ("chargeback", "120.00")), ("accepted", [], ("chargeback", "-500.00")), ("accepted", [], ("refund", "-40.00")), ("accepted", [], ("chargeback", "500.00")), ("warned", ["direction"], ("reversal", "-90.00"))]
    assert str(done.rows[5].txn["fee"].amount) == "10.00"  # it was charged, because less than the whole amount came


def test_a_reversal_without_a_minus_in_a_file_that_has_them_is_marked():
    done = read("provider", CARD, ["2026-03-02", "2026-03-03", -40, 0, 0, -40, "700001", "Refund"], ["2026-03-02", "2026-03-03", 60, 0, 0, 60, "700002", "Reversal"])
    assert said(done)[1] == ("warned", ["direction"], ("reversal", "-60.00"))


@pytest.mark.parametrize("word", ["Voided", "Cancelled", "Void", "ملغاة"])
def test_a_cancelled_sale_on_one_row_is_set_aside(word):
    head = ["Date", "Amount", "Reference", "Status"]
    done = read("pos", head, ["2026-03-02", 100, "100001", "Completed"], ["2026-03-02", 80, "100002", word])
    assert said(done) == [("accepted", [], ("sale", "100.00")), ("ignored", ["cancelled"], None)] and ch.totals(done)["SAR"]["accepted"] == "100.00"
    done = read("pos", head, ["2026-03-02", 80, "100002", "Completed"], ["2026-03-02", 80, "100002", word], ["2026-03-02", -30, "100003", word])  # two rows, and one that takes back a sale of an earlier file
    assert [x[2] for x in said(done)] == [("sale", "80.00"), ("reversal", "-80.00"), ("reversal", "-30.00")]
    done = read("pos", ["Date", "Amount", "Reference", "Type", "Status"], ["2026-03-02", 80, "100002", "Sale", word], ["2026-03-02", -20, "100004", "Refund", word], ["2026-03-02", 10, "100005", "Sale", "Declined"])
    assert [x[1] for x in said(done)] == [["cancelled"], ["cancelled"], ["declined"]]  # the kind and the state are two columns


def test_the_same_cancellation_in_a_later_file_is_known():
    head, rows = ["Date", "Amount", "Reference", "Status"], (["2026-03-02", 80, "100002", "Completed"], ["2026-03-02", 80, "100002", "Voided"])
    plus, minus = read("pos", head, *rows), read("pos", head, rows[0], ["2026-03-02", -80, "100002", "Voided"])
    assert [x.print for x in plus.rows] == [x.print for x in minus.rows]


def test_what_the_provider_kept_is_known_from_the_net():
    done = read("provider", ["Transaction Date", "Settlement Date", "Transaction Amount", "Net Amount", "RRN"], ["2026-03-02", "2026-03-03", 100, 94.25, "700001"], ["2026-03-02", "2026-03-03", 50, 50, "700002"])
    a, b = done.rows
    assert a.reasons == ["fee_from_net"] and str(a.txn["fee"].amount) == "5.75" and a.txn["vat"] is None and not b.reasons and not b.txn["fee"].minor
    done = read("provider", CARD, ["2026-03-02", "2026-03-03", 100, None, None, 94.25, "700001", "Sale"], ["2026-03-02", "2026-03-03", 100, 5, 0.75, 94.25, "700002", "Sale"])
    assert [x.reasons for x in done.rows] == [["fee_from_net"], []]


TITLES = ["Trx Dt", "Trx Amt", "Slip"]


def test_a_person_can_show_where_the_titles_are(app_db, org, tmp_path):
    f = write(tmp_path / "strange.csv", ["Export of the till", "", ""], TITLES, ["2026-03-02", 100, "700001"], ["2026-03-02", 50, "700002"])
    p = imports.preview(app_db, org.preparer, org.source, f)
    assert not p["ready"] and [x["cells"] for x in p["top"]][1] == TITLES and p["mapping"]["title_row"][1] == 2 and p["columns"] == TITLES
    m = {"title_row": p["mapping"]["title_row"], "columns": {"date": "Trx Dt", "amount": "Trx Amt", "reference": "Slip"}}
    assert imports.preview(app_db, org.preparer, org.source, f, m)["rows"]["accepted"] == 2
    imports.bring(app_db, org.preparer, org.source, f, "strange.csv", m)
    # the next file has more lines above its titles, and is still known
    g = write(tmp_path / "april.csv", ["Export of the till", "", ""], ["Branch 7", "", ""], TITLES, ["2026-03-03", 70, "700003"])
    p = imports.preview(app_db, org.preparer, org.source, g)
    assert p["ready"] and p["remembered"] and p["rows"]["accepted"] == 1 and p["mapping"]["title_row"][1] == 3
    assert imports.recognise(app_db, org.preparer, g, "april.csv")["sources"][0]["source"] == org.source


def test_the_first_rows_hide_card_numbers(app_db, org, tmp_path):
    f = write(tmp_path / "x.csv", ["Alpha", "Beta"], ["4111111111111111", "5500 0000 0000 0004"])
    top = imports.preview(app_db, org.preparer, org.source, f)["top"]
    assert top[1]["cells"] == ["…1111", "…0004"]


# ------------------------------------------------------------ sales against the provider
I = lambda i, d, minor, **k: Item(i, i, day(d), minor, k.pop("cur", "SAR"), **k)


def test_the_same_reference_on_another_machine_is_only_a_suggestion():
    P = [I("P1", 2, 5000, ref="1001", terminal="A1", auth="111"), I("P2", 2, 900, ref="1002", terminal="B2")]
    V = [I("V1", 2, 5000, ref="1001", terminal="B2", auth="999"), I("V2", 2, 900, ref="1003", terminal="A1")]
    out = match_sales(P, V, L, Result())
    assert [(m.rule, m.final) for m in out.matches if m.left[0][0] == "P1"] == [("R1", False)] and "another authorisation code and another terminal" in out.matches[0].why
    out = match_sales([I("P1", 2, 5000, ref="1001", auth="111")], [I("V1", 2, 5000, ref="1001", auth="111")], L, Result())
    assert out.matches[0].final


def test_a_column_that_means_something_else_proves_nothing():
    P, V = ([I(f"{s}{n}", 2, 1000 + n, ref=f"7000{n:02}", auth=f"{s}{n:05}") for n in range(30)] for s in "PV")
    assert all(m.final for m in match_sales(P, V, L, Result()).matches)


# ------------------------------------------------------------ deposits against the bank
RULE = {"keys": [], "basis": "net", "schedule": "day"}
card = lambda i, d, minor, **k: I(i, d, minor, posting=day(d), **k)
line = lambda i, d, minor, text="POS SETTLEMENT": I(i, d, minor, text=text)


def paid(V, B, approved=True, rule=RULE):
    return dp.match_deposits(dp.group(V, rule, approved), B, L, Result(), day(25))


def test_a_day_of_refunds_is_kept_back_from_the_next_deposit():
    V = [card("r", 2, -20000, kind="refund"), card("s", 3, 100000)]
    out = paid(V, [line("b", 3, 80000)])
    m, = out.matches
    assert (m.rule, m.final, m.difference, sorted(m.left)) == ("R4", True, 0, [("S-1", "net", -20000), ("S-2", "net", 100000)]) and not out.open
    assert not paid(V, [line("b", 3, 80000)], approved=False).matches[0].final
    out = paid([card("r", 2, -150000, kind="refund"), card("a", 3, 100000), card("b", 4, 90000), card("c", 5, 7000)], [line("b1", 4, 40000), line("b2", 5, 7000)])  # one day was not enough
    assert sorted(len(m.left) for m in out.matches) == [1, 3] and not out.open
    out = paid([card("r", 2, -3000, kind="refund", terminal="7710"), card("s", 3, 100000, terminal="7710")], [line("b", 3, 97000, "POS SETTLEMENT TERMINAL 7710")], rule={**RULE, "keys": ["terminal"]})
    assert [len(m.left) for m in out.matches] == [2] and not out.open and not out.findings


def test_a_day_of_refunds_that_stays_open_is_not_a_loss():
    out = paid([card("r", 2, -20000, kind="refund"), card("s", 3, 100000)], [line("x", 1, 500, "RENT"), line("b", 3, 100000)])
    out.open = [o for o in out.open if o.side == "settlement"]
    assert [(o.id, o.cls) for o in out.open] == [("S-1", "unresolved variance")] and "more refunds than sales" in out.findings[out.open[0].finding].text


def test_nothing_is_called_lost_by_a_rule_that_nobody_approved():
    V = [card("a", 2, 100000), card("b", 9, 70000)]
    assert [o.cls for o in paid(V, [line("x", 2, 100000)], approved=False).open] == ["unresolved variance"]
    assert [o.cls for o in paid(V, [line("x", 2, 100000)]).open] == ["potential leakage"]


def test_the_practice_files_in_a_new_company(app_db, org):
    """The first thing a new person tries. Only what is really missing may be called missing."""
    f = Path(revenueos.__file__).parents[1] / "frontend" / "public" / "practice"
    for name, source in (("1 April sales system.csv", org.source), ("2 April card file Bank A.csv", org.card), ("3 April bank statement Bank A.csv", org.bank)):
        bring(app_db, org, source, f / name)
    go = lambda: reporting.dashboard(app_db, org.auditor, matching.run(app_db, org.preparer, org.entity, date(2026, 4, 5), date(2026, 4, 7))["id"])["currencies"][0]
    b = go()
    assert b["lost"] == {"n": 1, "amount": D(24)}  # the one sale that the provider does not have
    got = matching.simulate(app_db, org.preparer, org.entity, org.provider, date(2026, 4, 5), date(2026, 4, 7))
    assert (got["params"]["schedule"], got["params"]["basis"]) == ("day", "gross") and got["params"]["keys"]
    matching.approve_rule(app_db, org.reviewer, matching.propose_rule(app_db, org.preparer, org.entity, org.provider, {k: v for k, v in got["params"].items() if k not in ("weekend", "holidays")})["id"])
    b = go()
    assert b["lost"] == {"n": 2, "amount": D(24) + D("456.83")}  # and the one deposit that never came


# ------------------------------------------------------------ the ledger against the bank
G = lambda i, d, minor, ref="", text="": eng.Line(i, day(d), minor, ref, "", text)


def test_the_same_amount_is_not_the_same_payment():
    a = eng.compare([G(1, 2, -500000, "CHQ 1002345", "Rent")], [G(9, 9, -500000, "TRF 9988776", "Supplier")])
    assert [(p.rule, p.final) for p in a.pairs] == [("L2", False)] and "different numbers" in a.pairs[0].why
    assert not eng.compare([G(1, 2, -500000, "CHQ 1002345")], [G(9, 2, -500000, "TRF 9988776")]).pairs[0].final
    assert not eng.compare([G(1, 2, -500000)], [G(9, 8, -500000)]).pairs[0].final
    assert eng.compare([G(1, 2, -500000)], [G(9, 4, -500000, "TRF 9988776")]).pairs[0].final


@pytest.mark.parametrize("words,want", [("MONTHLY ACCOUNT FEE INCL VAT", ("200.00", "30.00", True)), ("SERVICE CHARGE AND VAT", ("200.00", "30.00", True)), ("رسوم شهرية شامل الضريبة", ("200.00", "30.00", True)), ("COMMISSION VAT", ("0", "230", True)), ("VAT ON COMMISSION", ("0", "230", True)), ("ACCOUNT FEE EXCL VAT", ("230", "0", True)), ("ACCOUNT FEE", ("230", "0", True)), ("FEE FOR THE POS TERMINALS VAT 15", ("230", "0", False))])
def test_the_vat_inside_a_bank_fee(words, want):
    fee, vat, sure = journal.fee_line(words, D(230), D("0.15"), "SAR")
    assert (str(fee), str(vat), sure) == want
    assert journal.fee_line(words, D(230), None, "SAR")[0] in (D(230), D(0))  # no VAT in this country


def closing(app_db, org, tmp_path):
    w = Shop()
    for d, text, cr, dr in ((5, "TRANSFER FROM UNKNOWN PARTY", 250000, 0), (6, "MONTHLY ACCOUNT FEE INCL VAT", 0, 230), (7, "COMMISSION VAT", 0, 15)):
        w.bank[1].append([day(d), text, cr, dr])
    w.ready(app_db, org, tmp_path)
    for code in CODE.values():
        books.check_account(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code))
    runs = {code: books.compare_bank(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code), sum(D(r[2]) - D(r[3]) for r in w.bank[int(code[-1])])) for code in ("1001", "1002")}
    return w, runs


def test_a_month_does_not_close_in_silence_over_lines_that_nobody_booked(app_db, org, tmp_path):
    w, runs = closing(app_db, org, tmp_path)
    m = close.month(app_db, org.auditor, org.entity, A)
    x, = (x for x in m["items"] if x["key"] == "not_booked")
    assert (x["state"], x["count"], D(x["amount"])) == ("look", 3, D(250245)) and m["can_close"] and m["needs_note"]
    with pytest.raises(books.NotPossible, match="Write why"):
        close.ask(app_db, org.preparer, org.entity, A, "close", "")
    got = {e["words"]: [(y["account"], y["debit"], y["credit"]) for y in e["lines"]] for e in journal.entries(app_db, org.auditor, runs["1001"]["id"])["entries"]}
    assert got["MONTHLY ACCOUNT FEE INCL VAT"] == [("5100", D(200), 0), ("1400", D(30), 0), ("1001", 0, D(230))] and got["COMMISSION VAT"] == [("1400", D(15), 0), ("1001", 0, D(15))]
    i = close.ask(app_db, org.preparer, org.entity, A, "close", "The bank will say who paid it")["id"]
    close.answer(app_db, org.reviewer, i, True)
    # and nothing is counted again in a closed month
    for first, last in ((A, Z), (date(2026, 3, 30), date(2026, 4, 5))):
        with pytest.raises(matching.CannotRun, match="closed month"):
            matching.run(app_db, org.preparer, org.entity, first, last)


def test_a_difference_that_two_people_accept_is_not_a_fee(app_db, org, tmp_path):
    d, w = day(9), Shop()
    w.ready(app_db, org, tmp_path, skip_deposit={(d, "Application")})
    bring(app_db, org, w.ledger, write(tmp_path / "wrong.csv", LEDGER, [day(28), "1002", "Bank", 90, "", "REC-77", "Deposit typed wrong"]))
    go = lambda: books.compare_bank(app_db, org.preparer, w.gl["1002"], A, Z, balance(w.rows, "1002") + 90, sum(D(r[2]) - D(r[3]) for r in w.bank[2]))
    r = go()
    a, b = (next(iter(books.bank_open(app_db, org.auditor, r["id"], side=s))) for s in ("ledger", "bank"))
    gap = D(b["amount"]) - 90
    x = books.propose_match(app_db, org.preparer, r["id"], [a["line"]["id"]], [b["line"]["id"]], "typed wrong")
    books.decide_match(app_db, org.reviewer, x["id"], True)
    r = go()
    t = r["totals"]
    assert D(t["agreed"]) == gap and gap and not D(t["fees_outside"]) and not D(t["unexplained"]) and not t["open"]
    e, = journal.entries(app_db, org.auditor, r["id"])["entries"]
    assert e["id"].startswith("DIF-") and "typed wrong" in e["words"] and sum(y["debit"] - y["credit"] for y in e["lines"]) == 0 and e["missing"] == ["a reason for the difference"]
    assert any(y["key"] == "fees_to_book" and D(y["amount"]) == abs(gap) and y["state"] == "look" for y in close.month(app_db, org.auditor, org.entity, A)["items"])


def test_a_fee_whose_vat_nobody_knows_waits_for_a_person(app_db, org, tmp_path):
    g = gl(app_db, org)
    bring(app_db, org, org.source, write(tmp_path / "p.csv", ["Date", "Amount", "Reference", "Branch"], [day(5), 1000, "700001", "Branch"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", ["Transaction Date", "Posting Date", "Transaction Amount", "Net Amount", "RRN", "Batch"], [day(5), day(6), 1000, 977, "700001", "4401"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", ["Date", "Description", "Credit", "Debit", "Balance"], [day(1), "CASH", 5, 0, 5], [day(7), "POS BATCH 4401", 977, 0, 982]))
    bring(app_db, org, g.src, write(tmp_path / "g.csv", LEDGER, [day(1), "1001", "b", 5, "", "J1", "CASH"]))
    matching.run(app_db, org.preparer, org.entity, A, Z, as_of=Z)
    e, = journal.entries(app_db, org.auditor, books.compare_bank(app_db, org.preparer, g.bank, A, Z, 5)["id"])["entries"]
    assert [(x["account"], x["debit"] - x["credit"]) for x in e["lines"]] == [("1001", 977), ("", 23), ("1200", -1000)] and e["missing"] == ["how much of this is VAT"]


# ------------------------------------------------------------ the figures on the screen
def test_the_overview_says_what_it_does_not_check(app_db, org, tmp_path):
    bring(app_db, org, org.source, write(tmp_path / "p.csv", ["Date", "Amount", "Reference", "Branch", "Tender"], [day(2), 1000, "700001", "Branch", "Visa"], [day(2), 5000, "", "Branch", "Delivery"], [day(2), 300, "", "Branch", "Cash"], [day(2), 50, "700002", "Branch", "Visa"], [day(2), -50, "700003", "Branch", "Visa"]))
    bring(app_db, org, org.card, write(tmp_path / "c.csv", ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN"], [day(2), day(3), 1000, 8, 1.2, 990.8, "700001"], [day(20), day(21), 10, 0, 0, 10, "700099"]))
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", ["Date", "Description", "Credit", "Debit", "Balance"], [day(3), "POS SETTLEMENT", 990.8, 0, 990.8], [day(21), "POS SETTLEMENT", 10, 0, 1000.8]))
    r = matching.run(app_db, org.preparer, org.entity, A, Z)
    b = reporting.dashboard(app_db, org.auditor, r["id"])["currencies"][0]
    assert {x["name"]: (x["n"], x["amount"]) for x in b["not_checked"]["kinds"]} == {"delivery": (1, 5000), "cash": (1, 300)} and (b["not_checked"]["n"], b["not_checked"]["amount"]) == (2, 5300)
    # 50 and -50 are missing: together they are zero, but not everything is matched
    assert b["sales"]["matched"] == b["sales"]["total"] == 1000 and b["sales"]["open_n"] == 2 and b["sales"]["rate"] == D("90.9")
    # no contract, so nobody can say that nothing was charged too much
    assert b["overcharge"] == {"n": 0, "amount": 0, "checked": 0, "all": 2}
    views.dashboard(app_db, org.auditor, r["id"], tmp_path / "o.xlsx")
    said = {x[0]: x[1:] for x in load_workbook(tmp_path / "o.xlsx")["Overview"].iter_rows(min_row=2, values_only=True) if x[0]}
    assert said["Not checked here: delivery"][1:3] == (5000, 1) and said["Charged above the contract. Not assessed: no contract"][1] is None


def test_everything_is_said_only_when_nothing_is_open():
    s = reporting._empty()
    reporting._put(s, "matched", D(1000000), 10, D(1000000))
    assert reporting._rate(s) == D("100.0")
    reporting._put(s, "suggested", D("0.10"), 1, D("0.10"))
    assert reporting._rate(s) == D("99.9") and reporting._rate(reporting._empty()) is None


# ------------------------------------------------------------ the file of an online gateway
GATEWAY = ["Action Date UTC", "Action Type", "Payment Method Name", "Reference", "Amount", "Currency Symbol", "Response Code", "Response Description", "Payment Type", "Acquirer Reference Number"]


def online(ref, answer="Approved", when="2026-03-02T21:59:00", action="Authorisation", code="10000"):
    return [when, action, "VISA", "order_77_" + ref[-2:], "25", "SAR", code, answer, "Regular", ref]


def test_an_online_gateway_is_read_by_the_number_the_bank_also_knows():
    done = read("pos", GATEWAY, online("900000000001"), online("900000000002.00"), online("900000000003", "Approved - Risk Flagged", "2026-03-02T10:00:00"), online("900000000004", action="Refund"))
    assert done.mapping["columns"]["reference"] == "Acquirer Reference Number" and done.mapping["columns"]["state"] == "Response Description"
    assert [x.txn["reference"] for x in done.rows] == ["900000000001", "900000000002", "900000000003", "900000000004"]
    assert [(x.txn["txn_date"], str(x.txn["txn_time"])) for x in done.rows][:3] == [(day(3), "00:59:00"), (day(3), "00:59:00"), (day(2), "13:00:00")]  # the clock of the shop, not UTC
    assert [(x.txn["kind"], str(x.amount.amount)) for x in done.rows][3] == ("refund", "-25.00") and done.rows[0].txn["scheme"] == "visa" and done.notes["hours_added"] == 3


@pytest.mark.parametrize("answer", ["Insufficient Funds", "Declined - Do Not Honour", "Cardholder failed 3D-Secure authentication", "Expired Card", "Risk Blocked Transaction", "Invalid Transaction", "ACS Malfunction", "Refer to Card Issuer", "Pick Up Card (No Fraud)", "Security", "Some answer nobody has seen yet"])
def test_a_payment_the_bank_refused_is_no_sale(answer):
    done = read("pos", GATEWAY, online("900000000001", answer, code="20000"))
    assert said(done) == [("ignored", ["declined"], None)]


def test_a_file_with_its_own_time_column_is_not_moved():
    done = read("pos", ["Action Date UTC", "Time", "Amount", "Reference"], ["2026-03-02", "23:00", 10, "700001"])
    assert done.rows[0].txn["txn_date"] == day(2) and "hours_added" not in done.notes



# ------------------------------------------------------------ files that stop on different days
from datetime import time, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from revenueos.matching import deposits as dep, service as match  # noqa: E402
from revenueos.matching.model import Item, Limits, Result  # noqa: E402
from revenueos.matching.sales import match_sales  # noqa: E402

APART = "no file for these days"


def sale(side, n, on, ref, at=None, minor=1000, **more):
    return Item(f"{side}{n}", f"{side}{n}", on, minor, "SAR", "sale", at, ref, provider="B" if side == "v" else None, **more)


def left(out, side):
    return {o.id: o.cls for o in out.open if o.side == side}


def test_a_card_file_that_goes_further_than_the_sales_is_no_difference():
    P = [sale("p", n, day(n), f"70000{n}", time(12)) for n in (1, 2, 3)]
    V = [sale("v", n, day(n), f"70000{n}", time(12)) for n in (1, 3, 4, 5)] + [sale("v", 9, day(2), "700099", time(12)), sale("v", 8, day(3), "700098", time(13)), sale("v", 7, day(3), "700097", time(11))]
    out = match_sales(P, V, Limits(), Result())
    assert left(out, "provider") == {"v4": APART, "v5": APART, "v8": APART, "v9": "unresolved variance", "v7": "unresolved variance"}  # inside the days of both files it stays a difference
    assert left(out, "pos") == {"p2": "potential leakage"}


def test_a_bank_that_writes_the_night_on_the_day_before_is_understood():
    P = [sale("p", f"n{n}", day(n + 1), f"71000{n}", time(1, 30)) for n in range(1, 5)] + [sale("p", n, day(n), f"70000{n}", time(12)) for n in range(1, 6)] + [sale("p", "last", day(6), "720000", time(0, 20))]
    for at in (time(0), None):  # a file with no clock
        V = [sale("v", f"n{n}", day(n), f"71000{n}", at) for n in range(1, 5)] + [sale("v", n, day(n), f"70000{n}", at) for n in range(1, 6)] + [sale("v", "last", day(5), "720000", at), sale("v", "later", day(5), "720001", at), sale("v", "next", day(6), "720002", at), sale("v", "gap", day(3), "720003", at)]
        assert left(match_sales(P, V, Limits(), Result()), "provider") == {"vlater": APART, "vnext": APART, "vgap": "unresolved variance"}


def test_sales_that_go_further_than_the_card_file_are_no_difference():
    P = [sale("p", n, day(n), f"70000{n}") for n in range(1, 7)]
    out = match_sales(P, [sale("v", n, day(n), f"70000{n}") for n in (1, 3)], Limits(), Result())
    assert left(out, "pos") == {"p2": "potential leakage", "p4": "timing difference", "p5": APART, "p6": APART}


def bank(n, on, minor, words):
    return Item(f"b{n}", f"b{n}", on, minor, "SAR", "other", account="a", text=words)


@pytest.mark.parametrize("keys", [["terminal", "scheme"], ["terminal"]])
def test_a_statement_that_writes_terminal_kind_and_day_in_one_word(keys):
    """The whole statement is there, the card file holds three days of it: every deposit is found, and the other lines are no difference. Also when the rule adds the cards of a terminal together."""
    V, B, n = [], [], 0
    for d in range(1, 10):
        for c, (kind, codes) in enumerate((("mada", ("MS", "FS", "VS")), ("visa", ("VC", "FV", "VV")))):
            minor, fee, vat = 100000 + 7000 * d + 31 * c, 800 + d, 2 + c
            if 3 <= d <= 5:
                V.append(sale("v", f"{d}{c}", day(d), f"7000{d}{c}", minor=minor, terminal="600700801", scheme=kind, posting=day(d + 1), fee=fee, vat=vat))
            for code, amount in zip(codes, (minor, -fee, -vat)):
                n += 1
                B.append(bank(n, day(d + 1), amount, f"POS and card {'credit' if amount > 0 else 'fee'} REFERENCE : 600700801{code}2603{d:02} 10{n:07}"))
    rule = {"B": SimpleNamespace(id=1, version=1, params={"keys": keys, "basis": "gross", "schedule": "day", "account": "a"})}
    out = Result()
    G, _ = match._settle(V, B, rule, Limits(), day(1), day(20), out)
    dep.match_deposits(G, B, Limits(), out, day(10))
    assert left(out, "settlement") == {} and all(m.final and not m.difference for m in out.matches) and len(out.matches) == len(G) == 3 * len(keys)
    assert set(left(out, "bank").values()) == {APART} and len(left(out, "bank")) == 6 * 6
    del V[2]  # a card file with a hole is still a difference
    out = Result()
    G, _ = match._settle(V, B, rule, Limits(), day(1), day(20), out)
    dep.match_deposits(G, B, Limits(), out, day(10))
    assert "unresolved variance" in left(out, "bank").values() or "unresolved variance" in left(out, "settlement").values()


def test_a_refused_payment_that_the_bank_settled_still_counts():
    head = ["Transaction date", "Settlement date", "Transaction amount", "Fees amount", "Vat amount", "Response code", "Settled", "RRN"]
    row = lambda ref, answer, paid: ["2026-03-01", "2026-03-02" if paid == "Y" else "", 10, 0.1, 0.02, answer, paid, ref]
    done = read("provider", head, row("700001", "Approved", "Y"), row("700002", "Exceeds Limit", "Y"), row("700003", "Exceeds Limit", "N"))
    assert [(x.quality, x.reasons) for x in done.rows] == [("accepted", []), ("warned", ["settled_anyway"]), ("ignored", ["declined"])]


def test_an_excel_file_from_a_reporting_tool(tmp_path):
    """Every tag has a prefix, no row or cell says its place, and the upload is stored under a name without .xlsx."""
    import zipfile
    from revenueos.imports import check as ch, files
    X, R = "http://schemas.openxmlformats.org/spreadsheetml/2006/main", "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    P, C = "http://schemas.openxmlformats.org/package/2006", "application/vnd.openxmlformats-officedocument.spreadsheetml"
    cell = lambda v: f'<x:c t="inlineStr"><x:is><x:t>{v}</x:t></x:is></x:c>' if isinstance(v, str) else "<x:c />" if v is None else f'<x:c s="{int(v > 40000)}"><x:v>{v}</x:v></x:c>'
    rows = [["DOB", "StoreId", "Tender", "Check", "Amount", "Reference", "Schema"], [46082, 101, "Visa Card", 10001, 25.5, "700000000001", "Visa"], [46083, 101, "Cash", 10002, 12, None, None], ["Total", None, None, None, 37.5], ["Applied filters: none"]]
    sheet = f'<x:worksheet xmlns:x="{X}"><x:sheetData>{"".join("<x:row>" + "".join(map(cell, r)) + "</x:row>" for r in rows)}</x:sheetData></x:worksheet>'
    parts = {"[Content_Types].xml": f'<Types xmlns="{P}/content-types"><Default Extension="xml" ContentType="{C}.sheet.main+xml"/><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="{C}.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="{C}.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="{C}.styles+xml"/></Types>',
             "_rels/.rels": f'<Relationships xmlns="{P}/relationships"><Relationship Type="{R}/officeDocument" Target="/xl/workbook.xml" Id="a"/></Relationships>',
             "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{P}/relationships"><Relationship Type="{R}/worksheet" Target="/xl/worksheets/sheet1.xml" Id="b"/><Relationship Type="{R}/worksheet" Target="/xl/worksheets/sheet2.xml" Id="d"/><Relationship Type="{R}/styles" Target="/xl/styles.xml" Id="c"/></Relationships>',
             "xl/workbook.xml": f'<x:workbook xmlns:x="{X}" xmlns:r="{R}"><x:sheets><x:sheet name="Export" sheetId="1" r:id="b" /><x:sheet name="Notes" sheetId="2" state="hidden" r:id="d" /></x:sheets></x:workbook>',
             "xl/styles.xml": f'<x:styleSheet xmlns:x="{X}"><x:fonts><x:font /></x:fonts><x:fills><x:fill><x:patternFill patternType="none" /></x:fill></x:fills><x:borders><x:border /></x:borders><x:cellXfs><x:xf /><x:xf numFmtId="14" /></x:cellXfs></x:styleSheet>',
             "xl/worksheets/sheet1.xml": sheet, "xl/worksheets/sheet2.xml": sheet}
    with zipfile.ZipFile(tmp_path / "upload-1", "w") as z:
        for n, t in parts.items():
            z.writestr(n, '<?xml version="1.0" encoding="utf-8"?>' + t)
    sheets, hidden = files.read(tmp_path / "upload-1")
    assert [t for t, _ in sheets] == ["Export"] and hidden == ["Notes"] and [len(r) for _, r in sheets[0][1]] == [7, 7, 5, 5, 1]
    done = ch.check(sheets, hidden, ch.Context("pos", "SAR", today=date(2026, 3, 31)))
    assert done.mapping["columns"]["date"] == "DOB" and [x.quality for x in done.rows] == ["accepted", "warned", "ignored", "ignored"]
    assert [(x.txn["txn_date"], x.txn["amount"].minor, x.txn["scheme"], x.txn["branch"]) for x in done.rows[:2]] == [(date(2026, 3, 1), 2550, "visa", "101"), (date(2026, 3, 2), 1200, "cash", "101")]


def payouts(days, per_day=4):
    """A provider that pays every day per machine and writes its own long number, which the statement breaks into two words."""
    V, B, n = [], [], 0
    for d in days:
        for m in range(per_day):
            number, net = f"202603{d:02}KIOSKPAY{m}" + "BANK" + f"8800110{m}", 0
            for k in range(5):
                n += 1
                minor = 2000 + 37 * n
                V.append(sale("v", n, day(d), f"8{n:07}", minor=minor, terminal=f"T{m}", batch=number, posting=day(d + 1), fee=20 + k, vat=3))
                net += minor - 23 - k
            B.append(bank(f"{d}{m}", day(d + 1), net, f"NO 1234567890,PAY {number[:-8]}, collected by the system,SA0000,{number[-8:]}, AUTO"))
    return V, B


def settled(V, B, rule=None):
    out = Result()
    G, used = match._settle(V, B, rule or {}, Limits(), day(1), day(20), out)
    dep.match_deposits(G, B, Limits(), out, max(b.date for b in B))
    return out, used, G


def test_a_payment_number_that_the_statement_breaks_in_two():
    out, used, G = settled(*payouts(range(3, 9)))
    assert used[0]["params"]["keys"] == ["batch"] and used[0]["params"]["basis"] == "net" and len(G) == 24
    assert not out.open and all(m.final and not m.difference for m in out.matches)
    V, B = payouts(range(3, 9))
    B[5] = replace(B[5], minor=B[5].minor + 5000)  # one payment too large, in the middle, is a difference
    out, *_ = settled(V, B)
    assert [(o.side, o.minor, o.cls) for o in out.open] == [("bank", 5000, "unresolved variance")]
    B[23] = replace(B[23], minor=B[23].minor + 700)  # and so is a single one on the last day
    assert sorted(o.minor for o in settled(V, B)[0].open if o.cls == "unresolved variance") == [700, 5000]


def test_payments_that_reach_over_the_first_day_of_the_card_file():
    """The first payments also hold sales of the evening before, which the file does not have. That is no difference, and a payment that is short still is."""
    V, B = payouts(range(3, 9))
    for i in range(4):
        B[i] = replace(B[i], minor=B[i].minor + 900 + i)
    B[10] = replace(B[10], minor=B[10].minor - 400)
    out, *_ = settled(V, B)
    assert sorted((o.side, o.minor, o.cls) for o in out.open) == [("bank", 900 + i, APART) for i in range(4)] + [("settlement", 400, "unresolved variance")]


def test_the_rounding_of_many_sales_in_one_quoted_payment():
    """The file rounds the fee of every sale, the provider rounds the payment once. The room grows with the number of sales, and never above one cent for each."""
    V = [sale("v", n, day(3), f"9{n:06}", minor=1000, terminal="T1", batch="5500660077008800", posting=day(4), fee=8, vat=1) for n in range(100)]
    pay = lambda off: settled(V, [bank(1, day(4), 100 * 991 + off, "NO 5500660077008800 TRANSFER")])[0]
    assert not pay(20).open and pay(20).matches[0].difference == 20 and "rounding limit" in pay(20).matches[0].why
    assert pay(40).open and settled(V[:3], [bank(1, day(4), 3 * 991 + 8, "NO 5500660077008800 TRANSFER")])[0].open


def test_the_first_and_last_sale_found_show_where_a_file_without_time_stops():
    P = [sale("p", n, day(3), f"7{n:05}") for n in range(20)]
    V = [sale("v", n, day(3), f"7{n:05}", at=time(10, n)) for n in range(20)] + [sale("v", 50, day(3), "799991", at=time(23, 50)), sale("v", 51, day(4), "799992", at=time(1, 0)), sale("v", 52, day(3), "799993", at=time(10, 5, 30))]
    out = Result()
    match_sales(P, V, Limits(), out)
    assert left(out, "provider") == {"v50": APART, "v51": APART, "v52": "unresolved variance"}


def test_the_titles_of_a_kiosk_and_of_a_terminal_portal():
    kiosk = ["bank", "terminal_reference", "transaction_number", "transaction_date", "transaction_time", "status", "payment_bank_reference", "payment_transfer_date", "retailer_id", "card_scheme", "amount", "merchant_fee", "vat_amount", "service_fee", "net_amount"]
    done = read("provider", kiosk, ["B", "kt1", "900000000001", "2026-03-01", 0.5, "SETTLED", "20260301KIOSKPAY0BANK88001100", "2026-03-02", "R1", "Mada", 50, 0.4, 0.06, None, 49.54])
    x, c = done.rows[0].txn, done.mapping["columns"]
    assert (c["reference"], c["batch"], c["fee"]) == ("transaction_number", "payment_bank_reference", "merchant_fee")  # not the empty column of fees
    assert (x["reference"], x["batch_code"], x["posting_date"], x["fee"].minor, x["txn_time"]) == ("900000000001", "20260301KIOSKPAY0BANK88001100", date(2026, 3, 2), 40, time(12, 0))
    portal = ["payout_process_id", "MERCHANT_NAME_Suffix", "organization_id", "tid", "status", "approval_code", "RRN", "payment_way", "Day of TRANSACTION_CREATE_GSDK_DATE_SAU", "Minute of pos_sau_date_time", "Day of paid_to_merchant_sau", "reconciliation_key", "amount", "commission", "net_amount", "vat_total"]
    row = lambda key: ["7001", "Any", "55", "66001", "Purchase", "1", "900000000002", "GULF", "01-Mar-26", "March 1, 2026 at 2:35\u202fPM", "02-Mar-26", key, 10, 0.08, 9.91, 0.01]
    done = read("provider", portal, row("5500660077008800"), row(""))
    assert [(x.txn["batch_code"], x.txn["txn_time"], x.txn["scheme"], x.txn["posting_date"]) for x in done.rows] == [("5500660077008800", time(14, 35), "mada", date(2026, 3, 2)), ("7001", time(14, 35), "mada", date(2026, 3, 2))]
    done = read("pos", ["DOB", "Amount", "Reference", "DATE"], ["2026-03-01", 5, "900000000003", None])
    assert done.mapping["columns"]["date"] == "DOB"
    assert [val.clock(v) for v in (93015, "093015", 15, 246000, 0.5)] == [time(9, 30, 15), time(9, 30, 15), time(0, 0, 15), None, time(12, 0)]
