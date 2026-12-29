"""The rules behind cases, without a database: due dates, other currencies, decisions by hand, and grouping."""
import json
from datetime import date, time, timedelta
from decimal import Decimal as D

import pytest
from hypothesis import given, settings, strategies as st

from revenueos.exceptions.decide import Decision, accept_losses, by_hand, key_of
from revenueos.exceptions.problems import problems
from revenueos.matching.deposits import group, match_deposits
from revenueos.matching.model import LEAKAGE, LOSS, UNRESOLVED, Item, Limits, Result, Settlement
from revenueos.matching.sales import match_sales
from revenueos.settlement.dates import expected, is_rest
from revenueos.settlement.fx import Rate, convert, pay_in_other_currency
from revenueos.tests.test_scenarios_engine import ALL, cents, item

DAY, S = date(2026, 3, 3), {s["id"]: s for s in ALL}


def test_s39_cut_off_weekend_and_holiday():
    c = S["S39"]["expect"]["calendar"]
    d, _, t = c["sold"].partition(" ")
    go = lambda at: expected(date.fromisoformat(d), time.fromisoformat(at), time.fromisoformat(c["cutoff"]), c["business_days"], (5, 6), tuple(c["holidays"]))
    assert go(t).isoformat() == c["due"]
    assert go("22:59") == go("23:00") == date(2026, 3, 9)  # Thursday, one working day: Sunday is a holiday
    # the same, through the provider's rule
    rule = {"keys": [], "basis": "net", "schedule": "day", "days": 1, "cutoff": "23:00", "weekend": [5, 6], "holidays": c["holidays"]}
    g = group([Item(1, "V1", date.fromisoformat(d), 100, "SAR", time=time.fromisoformat(t))], rule, True)
    assert [x.due.isoformat() for x in g] == [c["due"]] and g[0].rest.holidays == tuple(c["holidays"])


@given(st.dates(date(2020, 1, 1), date(2030, 1, 1)), st.integers(0, 10), st.sets(st.integers(1, 7), max_size=6), st.sets(st.integers(0, 40), max_size=8), st.booleans())
def test_a_due_date_is_a_working_day(sold, days, weekend, off, late):
    holidays = {(sold + timedelta(days=n)).isoformat() for n in off}
    due = expected(sold, time(23, 30) if late else time(9), time(23), days, weekend, holidays)
    start = sold + timedelta(days=late)
    assert due >= start and not is_rest(due, weekend, holidays)
    worked = sum(not is_rest(start + timedelta(days=n), weekend, holidays) for n in range(1, (due - start).days + 1))
    assert worked == days or (days == 0 and worked <= 1)


def test_an_own_calendar_decides_what_is_late():
    g = lambda rest: Settlement("G", "G", date(2026, 3, 5), "SAR", 500, 0, 0, 500, rest=rest)  # Thursday
    for rest, cls in ((None, LEAKAGE), (Limits(weekend=(5, 6, 7)), "timing difference")):
        out = match_deposits([g(rest)], [Item(1, "B", date(2026, 3, 2), 7, "SAR", text="CASH")], Limits(), Result(), date(2026, 3, 9))
        assert {o.id: o.cls for o in out.open}["G"] == cls


def usd(**k):
    return Settlement("G1", "G1", DAY, "USD", 10000, 0, 0, 10000, key="usd", **k)


RATE = Rate("r1", "USD", "SAR", D("3.75"), date(2026, 1, 1))


def pay(G, B, rates=(RATE,), decisions=()):
    out = match_deposits(G, B, Limits(), Result(), date(2026, 3, 31))
    return out, pay_in_other_currency(G, B, list(rates), list(decisions), Limits(), out)


def test_s42_paid_in_another_currency():
    e, g = S["S42"]["expect"]["fx"], S["S42"]["given"]
    r, b = g["settlement"][0], [item(x, "bank") for x in g["bank"]]
    G = [Settlement(r["id"], r["id"], date.fromisoformat(r["due"]), r["currency"], *(cents(r[k]) for k in ("gross", "fee", "vat", "net")), key="k")]
    before, _ = pay(G, b, ())
    assert len(before.open) == 2 and not before.matches  # without an agreed rate, nobody converts
    out, (x,) = pay(G, b)
    assert (x.settlement, x.bank, x.amount, x.expected, x.received, x.difference) == (e["id"], e["bank"], cents(e["amount"]), cents(e["expected"]), cents(e["received"]), cents(e["difference"]))
    assert not out.open and not out.matches and not out.findings and not x.final  # no number is quoted, so a person confirms
    out, (x,) = pay(G, b, decisions=[Decision("d", "exchange", 3, (("left", "s|k", 10000), ("right", f"t|{e['bank']}", 37420)), "ok")])
    assert x.final and x.decision == "d"


def test_another_currency_is_never_forced():
    line = lambda i, a, words="CARD SETTLEMENT", cur="SAR", day=DAY: Item(i, f"B{i}", day, a, cur, text=words)
    assert pay([usd(batches=frozenset(["4401"]))], [line(1, 37420, "CARD BATCH 4401")])[1][0].final
    for why, G, B, rates in (
            ("two lines fit", [usd()], [line(1, 37420), line(2, 37480)], [RATE]),
            ("too far from the rate", [usd()], [line(1, 36000)], [RATE]),
            ("not card money", [usd()], [line(1, 37500, "TRANSFER")], [RATE]),
            ("the statement holds dollars", [usd()], [line(1, 37420), line(2, 5, "CARD", "USD")], [RATE]),
            ("another batch is quoted", [usd(batches=frozenset(["4401"]))], [line(1, 37420, "CARD BATCH 9999")], [RATE]),
            ("the rate has ended", [usd()], [line(1, 37420)], [Rate("r", "USD", "SAR", D("3.75"), date(2025, 1, 1), date(2025, 12, 31))]),
            ("it is a riyal deposit", [usd(), Settlement("G2", "G2", DAY, "SAR", 37420, 0, 0, 37420, key="sar")], [line(1, 37420, "CARD")], [RATE])):
        assert pay(G, B, rates)[1] == [], why
    newer = Rate("r2", "USD", "SAR", D("3.76"), date(2026, 2, 1), order=1)
    assert pay([usd()], [line(1, 37420)], [RATE, newer])[1][0].expected == 37600
    assert convert(1000, "KWD", "SAR", D("12.2")) == 1220 and convert(1220, "SAR", "KWD", D("0.082")) == 1000 and convert(1, "JPY", "SAR", D("0.025")) == 3
    # an open item that has nothing to do with it keeps its own sentence
    out, _ = pay([usd(), Settlement("G3", "G3", DAY, "SAR", 900, 0, 0, 900, key="x")], [line(1, 37420)])
    assert [(o.id, out.findings[o.finding].text) for o in out.open] == [("G3", "G3 is overdue since 3 March")]


P = lambda i, a, **k: Item(i, f"P{i}", DAY, a, "SAR", ref=k.pop("ref", f"70000{i}"), **k)
MATCH = lambda *lines, step=1: Decision("d1", "manual_match", step, tuple(lines), "because")


def test_a_match_by_hand_comes_first():
    a, b = P(1, 100), P(2, 100, ref="999992")
    made = [MATCH(("left", "t|1", 100), ("right", "t|2", 100))]
    out = Result()
    match_sales(*by_hand(1, [a, P(3, 50)], [b, P(4, 50, ref="700003")], made, out), Limits(), out)
    assert [(m.rule, m.final, m.decision, m.difference) for m in out.matches] == [("M", True, "d1", 0), ("R1", True, None, 0)] and not out.open
    # an amount that is different now: the decision is not used, and this is said
    out = Result()
    match_sales(*by_hand(1, [P(1, 105)], [b], made, out), Limits(), out)
    assert not out.matches and out.findings[0].kind == "decision_unused" and len(out.open) == 2
    # a record that disappeared
    out = Result()
    assert by_hand(1, [a], [], made, out) == ([a], []) and out.findings[0].kind == "decision_unused"
    # it belongs to another period: silent, but the records stay taken
    a.margin = b.margin = True
    out = Result()
    assert by_hand(1, [a], [b], made, out) == ([], []) and not out.findings and not out.matches
    assert by_hand(3, [a], [b], made, out) == ([a], [b])  # another step


def test_an_accepted_loss_keeps_its_name():
    x = P(1, 6000)
    loss = [Decision("d2", "write_off", 1, (("left", "t|1", 6000),), "gone")]
    out = match_sales([x], [P(9, 5, ref="123456")], Limits(), Result())
    accept_losses(out, {1: x, 9: P(9, 5)}, loss)
    assert {o.id: (o.cls, o.decision) for o in out.open} == {1: (LOSS, "d2"), 9: (UNRESOLVED, None)}
    assert all(p.kind != "not_at_provider" for p in problems(out, [], [], {1: x, 9: P(9, 5)}, DAY))
    more = match_sales([P(1, 6100)], [P(9, 5, ref="123456")], Limits(), Result())
    accept_losses(more, {1: P(1, 6100), 9: P(9, 5)}, loss)
    assert all(o.cls != LOSS for o in more.open)  # more is open than was accepted
    found = Result()
    accept_losses(found, {1: x}, loss)
    assert [f.kind for f in found.findings] == ["decision_unused"]


def test_similar_items_share_a_case():
    ps = [P(i, 100 + i, ref=f"80000{i:03}", branch="b1") for i in range(50)] + [Item(99, "late", DAY + timedelta(days=1), 70, "SAR", ref="900001", branch="b1")]
    v = [P(500, 5, ref="123456", branch=""), Item(501, "v", DAY + timedelta(days=5), 5, "SAR", ref="123457")]
    out = match_sales(ps, v, Limits(), Result())
    index = {x.id: x for x in (*ps, *v)}
    got = problems(out, [], [], index, DAY)
    sold = [p for p in got if p.kind == "not_at_provider"]
    assert sorted(len(p.lines) for p in sold) == [1, 50] and len({p.group for p in got}) == len(got)
    assert sum(len(p.lines) for p in got) == sum(o.cls in (UNRESOLVED, LEAKAGE) for o in out.open)
    assert [(p.group, p.lines) for p in problems(match_sales(ps, v, Limits(), Result()), [], [], index, DAY)] == [(p.group, p.lines) for p in got]



def test_the_two_sides_of_one_difference_are_not_added():
    def case(ps, vs):
        out = match_sales(ps, vs, Limits(), Result())
        p, = problems(out, [], [], {x.id: x for x in (*ps, *vs)}, DAY)
        return p.kind, p.total
    assert case([P(1, 68420)], [P(2, 67920, ref="700001")]) == ("amount", -500)
    twins = lambda n, k: [Item(i, f"{k}{i}", DAY, 11542, "SAR", ref="") for i in range(n, n + 2)]
    assert case(twins(1, "P"), twins(5, "V")) == ("no_reference", 23084)
    assert case([P(1, 6000)], []) == ("not_at_provider", 6000)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 6), st.sampled_from([100, 200, 300]), st.sampled_from(["", "700001", "700002"])), max_size=8), st.lists(st.tuples(st.integers(0, 6), st.sampled_from([100, 200, 300]), st.sampled_from(["", "700001", "700002"])), max_size=8))
def test_nothing_that_needs_a_person_is_left_without_a_case(a, b):
    ps, vs = ([Item(n + k, f"{w}{n}", DAY + timedelta(days=d), m, "SAR", ref=r) for n, (d, m, r) in enumerate(xs)] for w, k, xs in (("P", 0, a), ("V", 100, b)))
    index = {x.id: x for x in (*ps, *vs)}
    out = match_sales(ps, vs, Limits(), Result())
    got = problems(out, [], [], index, DAY)
    named = {k for p in got for k, *_ in p.lines}
    assert {f"1|{key_of(index[o.id])}" for o in out.open if o.cls in (UNRESOLVED, LEAKAGE)} <= named
    assert sum(k.startswith("m|") for p in got for k, *_ in p.lines) == sum(not m.final for m in out.matches)
