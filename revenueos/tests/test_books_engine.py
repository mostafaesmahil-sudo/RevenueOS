"""The comparison of a ledger account with its bank account, without a database."""
from datetime import date
from random import Random
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st

from revenueos.books.engine import Card, Line, compare

d = lambda n: date(2026, 3, n)
E = lambda i, day, minor, ref="", doc="", text="": Line(i, d(day), minor, ref, doc, text)
said = lambda a: ([(p.rule, p.final, sorted(x.id for x in p.entries), sorted(x.id for x in p.lines), p.difference) for p in a.pairs], sorted((s, x.id, c) for s, x, c, *_ in a.open))


def test_one_line_for_one_line():
    a = compare([E(1, 2, 10000, "INV 700001"), E(2, 3, 5000), E(3, 3, 5000), E(4, 30, 900)], [E(1, 9, 10000, text="TRF 700001"), E(2, 3, 5000), E(3, 3, 5000), E(4, 12, -250, text="ACCOUNT FEE")], end=d(31))
    assert said(a) == ([("L1", True, [1], [1], 0), ("L2", True, [2], [2], 0), ("L2", True, [3], [3], 0)], [("bank", 4, "fee to book"), ("ledger", 4, "timing difference")])


def test_two_equal_answers_are_left_to_a_person():
    a = compare([E(1, 4, 5000)], [E(1, 3, 5000), E(2, 5, 5000)], end=d(31))
    assert not a.pairs and len(a.open) == 3


def test_one_total_for_a_day_a_document_and_a_month():
    a = compare([E(1, 2, 6000, text="Card sales of the day"), E(2, 5, 1500, doc="JV-9"), E(3, 5, 2500, doc="JV-9"), E(4, 31, -60, text="Fees March")],
                [E(1, 2, 1000, text="POS A"), E(2, 2, 2000, text="POS B"), E(3, 2, 3000, text="POS C"), E(4, 6, 4000, text="TRANSFER"), E(5, 10, -20, text="SMS FEE 1"), E(6, 12, -30, text="SMS FEE 2"), E(7, 14, -10, text="SMS FEE 3")], end=d(31))
    assert said(a) == ([("L3", True, [1], [1, 2, 3], 0), ("L3", True, [4], [5, 6, 7], 0), ("L3", True, [2, 3], [4], 0)], [])


def test_the_ledger_booked_the_sales_and_the_bank_paid_after_fees():
    a = compare([E(1, 2, 10000)], [E(1, 3, 9885)], [Card(7, [1], 10000, 100, 15, "S-1")])
    assert said(a) == ([("L5", True, [1], [1], -115)], []) and a.pairs[0].card == 7
    a = compare([E(1, 2, 10000)], [E(1, 3, 10000), E(2, 3, -115, text="Commission")], [Card(7, [1, 2], 10000, 100, 15, "S-1")])
    assert said(a) == ([("L2", True, [1], [1], 0)], [("bank", 2, "fee to book")])


def test_the_fees_of_those_deposits_are_booked_apart():
    cards = [Card(7, [1], 10000, 100, 15, "S-1"), Card(8, [2], 20000, 200, 30, "S-2")]
    bank = lambda: [E(1, 3, 9885), E(2, 4, 19770)]
    a = compare([E(1, 2, 10000), E(2, 3, 20000), E(3, 3, -115), E(4, 4, -230)], bank(), cards)
    assert said(a) == ([("L5", True, [1, 3], [1], 0), ("L5", True, [2, 4], [2], 0)], [])
    a = compare([E(1, 2, 10000), E(2, 3, 20000), E(3, 31, -300), E(4, 31, -45)], bank(), cards)
    assert said(a) == ([("L5", True, [1, 2, 3, 4], [1, 2], 0)], [])


def test_booked_and_taken_back():
    a = compare([E(1, 2, 10000, doc="JV-12345"), E(2, 9, -10000, doc="JV-12399", text="Reversal of JV-12345")], [E(1, 20, 700, text="CASH")], end=d(31))
    assert said(a) == ([("L4", True, [1, 2], [], 0)], [("bank", 1, "not in the ledger")])


def test_a_decision_comes_first():
    a = compare([E(1, 2, 10000), E(2, 2, 700)], [E(1, 2, 10000), E(2, 25, 9000)], decided=[SimpleNamespace(id="x", entries=[1], lines=[2], why="Matched by hand")])
    assert said(a) == ([("M", True, [1], [2], -1000)], [("bank", 1, "not in the ledger"), ("ledger", 2, "not on the statement")])


@settings(max_examples=150, deadline=None)
@given(st.integers(0, 10**6))
def test_every_line_ends_in_one_place_and_nothing_is_created(seed):
    r = Random(seed)
    lines = lambda n: [Line(i, d(r.randint(1, 31)), r.choice([-1, 1, 1]) * r.choice([100, 200, 300, 500, 1000]), r.choice(["", "700001", "700002"]), r.choice(["", "J1", "J2"]), r.choice(["", "FEE", "POS X", "reversal 700001"])) for i in range(1, n + 1)]
    es, bs = lines(r.randint(0, 9)), lines(r.randint(0, 9))
    a = compare(es, bs, [Card(1, [1], 500, 10, 2)] if bs else [])
    for mine, side, name in ((es, "entries", "ledger"), (bs, "lines", "bank")):
        assert sorted([x.id for p in a.pairs for x in getattr(p, side)] + [x.id for s, x, *_ in a.open if s == name]) == [x.id for x in mine]
    gap = lambda a: sum(p.difference for p in a.pairs) + sum(x.minor for s, x, *_ in a.open if s == "bank") - sum(x.minor for s, x, *_ in a.open if s == "ledger")
    assert gap(a) == sum(b.minor for b in bs) - sum(e.minor for e in es)  # the bridge always closes
    assert all(p.difference == 0 for p in a.pairs if p.rule not in ("L5", "M"))
