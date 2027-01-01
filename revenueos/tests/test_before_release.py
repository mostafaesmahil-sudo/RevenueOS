"""The mistakes that the audit of 1 January 2027 found. Each one gave a wrong answer without a word, or stopped the program. All numbers are invented."""
import inspect, random, socket, struct, sys, threading, time
from datetime import date, timedelta
from decimal import Decimal as D

import httpx, pytest, uvicorn
from hypothesis import given, settings, strategies as st

from revenueos import __main__ as commands, demo
from revenueos.books import close, service as books
from revenueos.core.loop import NAME
from revenueos.exceptions import service as cases
from revenueos.imports import check, files, service as imports, values
from revenueos.matching import deposits as dp, service as matching
from revenueos.matching.model import Item, Limits, Result, Settlement
from revenueos.matching.sales import match_sales
from revenueos.reference import service as reference
from revenueos.tests.test_runs import bring, write

L, D0, A, Z = Limits(), date(2026, 3, 1), date(2026, 3, 1), date(2026, 3, 31)
day = lambda n: date(2026, 3, n)
CARD = ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Terminal ID"]
PAN = ["4111111111111111", "5555555555554444", "4012888888881881", "4222222222222220", "5105105105105100"]  # the public test numbers


# ------------------------------------------------------------ an account is proved only when everything in it agrees
def account(app_db, o, tmp, ledger):
    days = [(9, 1111), (10, 5000), (16, 1234)]
    bring(app_db, o, o.source, write(tmp / "p.csv", ["Date", "Amount", "Reference", "Branch"], *[[day(n), a, f"7000{n:02}", "Branch"] for n, a in days]))
    bring(app_db, o, o.card, write(tmp / "c.csv", CARD, *[[day(n), day(n), a, 0, 0, a, f"7000{n:02}", ""] for n, a in days]))
    bring(app_db, o, o.bank, write(tmp / "b.csv", ["Date", "Description", "Credit", "Debit", "Balance"], [day(9), "POS SETTLEMENT", 1111, 0, 1111], [day(10), "POS SETTLEMENT", 5000, 0, 6111]))
    r = matching.propose_rule(app_db, o.preparer, o.entity, o.provider, {"keys": [], "basis": "net", "schedule": "day"})
    matching.approve_rule(app_db, o.reviewer, r["id"])
    add = lambda which, **v: str(reference.add(app_db, o.admin, which, v)["id"])
    k = add("ledger-accounts", entity_id=o.entity, code="1201", name="Card sales", role="clearing")
    if ledger:
        bring(app_db, o, add("sources", kind="ledger", name="GL", entity_id=o.entity, currency="SAR"), write(tmp / "gl.csv", ["Date", "Account", "Account Name", "Debit", "Credit", "Document Number", "Memo"], *ledger))
    matching.run(app_db, o.preparer, o.entity, A, Z)
    return k


SALES = [[day(9), "1201", "Card", 1111, "", "S1", "Sales"], [day(9), "1201", "Card", "", 1111, "R1", "Collected"], [day(16), "1201", "Card", 1234, "", "S3", "Sales"]]
line = lambda app_db, o: next(x for x in close.month(app_db, o.auditor, o.entity, A)["items"] if x["key"] == "sales_account")


def test_two_mistakes_that_cancel_each_other_prove_nothing(app_db, org, tmp_path):
    k = account(app_db, org, tmp_path, SALES)
    t = books.check_account(app_db, org.preparer, k, A, Z, 1234)["totals"]  # the sale of 5,000 and its money are both missing in the books
    assert D(t["difference"]) == 0 and not t["proved"] and {x["what"] for x in t["reasons"]} == {"sales not booked", "collection not booked"}
    assert line(app_db, org)["state"] == "look"


def test_complete_books_are_still_proved(app_db, org, tmp_path):
    k = account(app_db, org, tmp_path, [*SALES, [day(10), "1201", "Card", 5000, "", "S2", "Sales"], [day(10), "1201", "Card", "", 5000, "R2", "Collected"]])
    assert books.check_account(app_db, org.preparer, k, A, Z, 1234)["totals"]["proved"] and line(app_db, org)["state"] == "ok"


def test_a_typed_balance_without_a_ledger_proves_nothing(app_db, org, tmp_path):
    k = account(app_db, org, tmp_path, None)
    with pytest.raises(matching.CannotRun, match="no ledger lines"):
        books.check_account(app_db, org.preparer, k, A, Z, 1234)
    assert line(app_db, org)["state"] == "stop"


# ------------------------------------------------------------ a CSV file is read whole or not at all
def csv_file(tmp, *changes, n=300):
    rows = ["Date,Amount,Reference,Note"] + [f"2026-03-05,10.00,{700000 + i},shop {i}" for i in range(n)]
    for i, r in changes:
        rows[i] = r
    (tmp / "q.csv").write_bytes("\n".join(rows).encode())
    return tmp / "q.csv"


@pytest.mark.parametrize("changes, at", [
    ([(6, '2026-03-05,10.00,"700005,shop 5')], 7),
    ([(6, '2026-03-05,10.00,700005,"Noor shop')], 7),
    ([(300, '2026-03-05,10.00,700299,"Noor shop')], 301),
    ([(6, '2026-03-05,10.00,700005,"Noor shop'), (200, '2026-03-05,10.00,700199,"Salam shop')], 7),  # the second mark ends the first one
    ([(6, '2026-03-05,10.00,700005,"Noor shop'), (200, '2026-03-05,10.00,700199,"Salam, shop"')], 7)])
def test_an_open_quotation_mark_refuses_the_file(tmp_path, changes, at):
    with pytest.raises(files.ReadError, match=f"Line {at} "):
        files.read(csv_file(tmp_path, *changes))


def test_good_quotation_marks_are_read(tmp_path):
    rows = files.read(csv_file(tmp_path, (6, '2026-03-05,10.00,700005,"Noor, ""the"" shop\nsecond line, Riyadh, 12, KSA"'), (9, '2026-03-05,10.00,700008,5" screen')))[0][0][1]
    assert len(rows) == 301 and rows[6][1][3] == 'Noor, "the" shop\nsecond line, Riyadh, 12, KSA' and rows[7][0] == 9 and rows[9][1][3] == '5" screen'
    for end in ("", "\n", "\r\n", "\n\n"):
        (tmp_path / "e.csv").write_bytes(f"a,b\r\n1,2{end}".encode())
        assert [r for _, r in files.read(tmp_path / "e.csv")[0][0][1] if r] == [["a", "b"], ["1", "2"]], repr(end)


# ------------------------------------------------------------ full card numbers stay out, in any writing
def cards(title, *cells):
    check.guard_cards([title], lambda n: cells)


def test_full_card_numbers_are_refused_in_any_writing():
    four = lambda s, x: s.join(x[i:i + 4] for i in range(0, 16, 4))
    for f in (str, lambda x: x + " 12/25", lambda x: x + " 1225", lambda x: four(".", x), lambda x: four("/", x), lambda x: four("  ", x), lambda x: "x" + x, lambda x: f";{x}=25121010000000000000?"):
        with pytest.raises(check.Refused):
            cards("Card number", f(PAN[0]))
    for title in ("CardNumber", "Card#", "cc_num", "PAN", "card_no", "رقم البطاقة"):
        with pytest.raises(check.Refused):
            cards(title, PAN[0])
    for f in (str, lambda x: x + " 12/25", lambda x: f"card {x} ok"):
        with pytest.raises(check.Refused):
            cards("Note", *map(f, PAN[:2]))
    with pytest.raises(check.Refused):
        cards("cardCVV", "123")


def test_ordinary_numbers_are_not_refused():
    rnd = random.Random(4)
    cards("Card number", "411111******1111", "4111 11xx xxxx 1111", "1111", "xxxx-xxxx-xxxx-1111")
    cards("Card", "mada", "Visa credit")
    cards("Reference", *("4" + "".join(rnd.choices("0123456789", k=15)) for _ in range(2000)))
    cards("Reference", *(str(2612310000000000 + i) for i in range(500)))
    cards("RRN", *(str(700000000000 + i) for i in range(500)))
    cards("IBAN", "SA0380000000608010167519", "SA03 8000 0000 6080 1016 7519")
    cards("Date", *(f"{d:02}.03.2026 12:30:15" for d in range(1, 29)))


# ------------------------------------------------------------ a small file cannot stop the program for hours
def test_long_cells_take_no_time():
    start = time.perf_counter()
    for bad in ("1" + " " * 50_000 + "1", "SAR" * 20_000):
        with pytest.raises(values.Bad):
            values.amount(bad)
        with pytest.raises(values.Bad):
            values.moment(bad)
    assert values.amount(" " * 50_000 + "1,250.00 SAR") == D("1250.00")
    for s in ("<" * 100_000, "<p" * 100_000):
        cases._untag(s, r"/?(?:p|div)\b[^<>]*>")
    dp.TERMINAL.findall("TERMINAL" + " " * 50_000)
    check.guard_cards(["Card number"], lambda n: ["1 " * 50_000])
    assert time.perf_counter() - start < 2


# ------------------------------------------------------------ a deposit is final only when nothing else can be true
def deposit(i, net, n=0, **k):
    return Settlement(i, i, D0 + timedelta(days=n), "SAR", net, 0, 0, net, **{"approved": True, **k})


def bank(i, minor, n=0, words="POS SETTLEMENT"):
    return Item(i, i, D0 + timedelta(days=n), minor, "SAR", text=words)


def final(G, B):
    return {(m.left[0][0], m.right[0][0]): m.final for m in dp.match_deposits(G, B, L, Result(), D0 + timedelta(days=40)).matches}


def test_one_credit_for_two_equal_deposits_is_only_suggested():
    assert final([deposit("s1", 5000, 3), deposit("s2", 5000, 5)], [bank("x", 5000, 5)]) == {("s2", "x"): False}
    assert final([deposit("s1", 5000, 3)], [bank("x", 5000, 4), bank("y", 5000, 5)]) == {("s1", "x"): False}
    t = {"terminals": frozenset({"77100011"})}
    assert final([deposit("s1", 5000, 3, **t), deposit("s2", 5000, 5, **t)], [bank("x", 5000, 6, "POS TERMINAL 77100011")]) == {("s2", "x"): False}


def test_as_many_credits_as_equal_deposits_are_final():
    assert final([deposit("s1", 5000, 3), deposit("s2", 5000, 5)], [bank("x", 5000, 3), bank("y", 5000, 5)]) == {("s1", "x"): True, ("s2", "y"): True}
    assert final([deposit("s1", 5000, 3), deposit("s2", 7000, 5)], [bank("x", 5000, 3), bank("y", 7000, 5)]) == {("s1", "x"): True, ("s2", "y"): True}


def test_money_of_another_kind_is_never_a_final_deposit():
    for words in ("OWN ACCOUNT TRANSFER - LOAN SETTLEMENT", "TRF FROM RETAILER ABC TRADING", "INTERNAL TRANSFER CARDS", "MERCHANT XYZ", "SETTLEMENT", "REFUND POS", "حوالة واردة تسوية"):
        assert final([deposit("s1", 5000, 3)], [bank("x", 5000, 4, words)]) == {("s1", "x"): False}, words
    for words in ("POS SETTLEMENT", "MADA DEPOSIT", "MERCHANT SETTLEMENT", "مبيعات نقاط البيع"):
        assert final([deposit("s1", 5000, 3)], [bank("x", 5000, 4, words)]) == {("s1", "x"): True}, words
    assert final([deposit("s1", 5000, 3, batches=frozenset({"F0001"}))], [bank("x", 5000, 4, "INCOMING TRANSFER BATCH F0001")]) == {("s1", "x"): True}  # the number proves it
    assert final([deposit("s1", 5000, 3, says=frozenset({"PAYCO"}))], [bank("x", 5000, 4, "TRANSFER FROM PAYCO")]) == {("s1", "x"): True}  # two people approved these words
    # a transfer on a nearer day does not take the place of the real deposit, and gives it no doubt
    assert final([deposit("s1", 5000, 3)], [bank("x", 5000, 3, "OWN TRANSFER SETTLEMENT"), bank("y", 5000, 4)]) == {("s1", "y"): True}


@settings(max_examples=400, deadline=None)
@given(st.lists(st.tuples(st.sampled_from([5000, 7000]), st.integers(0, 12)), max_size=7), st.lists(st.tuples(st.sampled_from([5000, 7000]), st.integers(0, 14)), max_size=7))
def test_no_final_deposit_has_another_answer(g, b):
    """The same answer as trying every other way: a final pair belongs to every way that matches as many as possible."""
    G, B = [deposit(f"s{i}", a, n) for i, (a, n) in enumerate(g)], [bank(f"x{i}", a, n) for i, (a, n) in enumerate(b)]
    got = {k for k, ok in final(G, B).items() if ok}
    fits = {x.id: [y.id for y in B if y.minor == x.net and -L.bank_before <= (y.date - x.due).days <= L.bank_after] for x in G}

    def most(without=None, left=None):
        mate = {}

        def put(s, seen):
            for y in fits[s]:
                if y not in seen and y != without and s != left:
                    seen.add(y)
                    if y not in mate or put(mate[y], seen):
                        mate[y] = s
                        return True
            return False
        return sum(put(s, set()) for s in fits)
    top = most()
    for s, y in got:  # without this settlement, or without this line, no other way would match as many
        assert most(without=y) == top - 1 and most(left=s) == top - 1, (s, y)


# ------------------------------------------------------------ a sale of one branch is not paid in another
def sale(i, n=0, minor=2500, ref="1001", **k):
    return Item(i, i, D0 + timedelta(days=n), minor, "SAR", ref=ref, **k)


def sales(P, V):
    out = match_sales(P, V, L, Result())
    return {(m.left[0][0], m.right[0][0]): m.final for m in out.matches}


def test_the_branch_of_a_sale_counts():
    assert sales([sale("p", branch="A")], [sale("v", 1, branch="B")]) == {("p", "v"): False}
    assert sales([sale("p", branch="A")], [sale("v", 1, branch="A")]) == sales([sale("p", branch="A")], [sale("v", 1)]) == {("p", "v"): True}
    assert sales([sale("p", branch="A", auth="A1")], [sale("v", 1, branch="B", auth="A1")]) == {("p", "v"): True}  # the code of the bank proves more than a name
    assert sales([sale("p1", branch="A"), sale("p2", branch="B")], [sale("v1", branch="B"), sale("v2", branch="A")]) == {("p1", "v2"): True, ("p2", "v1"): True}  # order numbers that start again in each branch


def test_branches_that_never_agree_are_not_compared():
    n = 30  # the machines were entered under the wrong branches: that is one fault in Setup, not thirty different sales
    P, V = [sale(f"p{i}", ref=f"70{i:04}", branch="A") for i in range(n)], [sale(f"v{i}", ref=f"70{i:04}", branch="B") for i in range(n)]
    assert sum(sales(P, V).values()) == n


# ------------------------------------------------------------ a payment that comes again with more to say is not left out in silence
def test_a_payment_completed_later_is_not_lost(app_db, org, tmp_path):
    first = [[day(9), day(10), 1111, 11, 1.65, 1098.35, "700009", ""], [day(10), "", 5000, 0, 0, 5000, "700010", ""]]
    old = bring(app_db, org, org.card, write(tmp_path / "c1.csv", CARD, *first))
    full = write(tmp_path / "c2.csv", CARD, first[0], [day(10), day(11), 5000, 50, 7.5, 4942.5, "700010", ""])
    with pytest.raises(check.Refused, match="1 payments .* row 3"):
        bring(app_db, org, org.card, full)
    assert "another settlement day" in str(imports.preview(app_db, org.preparer, org.card, full))
    same = bring(app_db, org, org.card, write(tmp_path / "c3.csv", CARD, *first, [day(12), day(13), 70, 0, 0, 70, "700012", ""]))  # an ordinary overlap works as before
    assert same["rows"]["accepted"] == 1 and same["rows"]["ignored"] == 2
    for x in (same, old):  # the later file first
        imports.take_back(app_db, org.preparer, x["id"], "A newer file holds the settlement days")
    got = bring(app_db, org, org.card, full)
    assert got["rows"]["accepted"] == 2 and got["rows"]["ignored"] == 0


# ------------------------------------------------------------ visitors who leave or come in great number do not stop the server
def test_dropped_connections_do_not_stop_the_server():
    async def app(scope, receive, send):
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical", loop=NAME, lifespan="off"))
    th = threading.Thread(target=web.run, daemon=True)
    th.start()
    ok = lambda: httpx.get(f"http://127.0.0.1:{port}/", timeout=10).status_code == 200
    while not web.started:
        time.sleep(0.05)
    try:
        for _ in range(500):
            with socket.socket() as c:
                c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0))
                c.connect(("127.0.0.1", port))
        assert ok()
        held = []
        for _ in range(600):  # the other loop of Python for Windows stops at 512
            held.append(socket.create_connection(("127.0.0.1", port), 5))
        assert ok()
        for c in held:
            c.close()
        assert ok()
    finally:
        web.should_exit = True
        th.join(10)
    assert not th.is_alive()


def test_every_way_of_starting_uses_that_loop():
    assert all("loop=NAME" in inspect.getsource(m) for m in (commands, demo))
