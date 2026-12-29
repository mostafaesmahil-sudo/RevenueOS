"""Fees: the approved cases, results worked out by hand, and rules that must hold for any contract."""
import json
from collections import Counter
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from revenueos.fees import calc
from revenueos.fees.calc import Contract, Rule, assess, conflicts, service_fees
from revenueos.imports.check import category
from revenueos.matching.model import Item, Result, money
from revenueos.tests.samples import SAMPLES, items

ALL = json.loads((Path(__file__).resolve().parents[2] / "docs" / "scenarios" / "scenarios.json").read_text(encoding="utf-8"))
CASES = [s for s in ALL if "fees" in s["expect"]]
cents = lambda s: None if s is None else int(D(s) * 100)
day = date.fromisoformat
JAN = date(2026, 1, 1)


def case_contract(n, r):
    return Contract(r["rule"], "P", n, "SAR", day(r["valid_from"]), day(r["valid_to"]) if r["valid_to"] else None,
                    (Rule(r["rule"], r["applies"], D(r["rate"]), cents(r["fixed"]), cents(r["minimum"]), cents(r["maximum"]), D(r["vat"])),))


def test_all_the_fee_cases_are_played():
    assert [s["id"] for s in CASES] == ["S26", "S27", "S28", "S29", "S30", "S31", "S32", "S33", "S34", "S35", "S37", "S38"]


@pytest.mark.parametrize("s", CASES, ids=lambda s: s["id"])
def test_case(s):
    g, e, out = s["given"], s["expect"], Result()
    cs = [case_contract(n, r) for n, r in enumerate(g.get("contract", []), 1)]
    V = [Item(r["id"], r["id"], day(r["date"]), cents(r["gross"]), r["currency"], "refund" if r["gross"][0] == "-" else "sale", fee=cents(r["fee"]), vat=cents(r["vat"]), provider="P") for r in g.get("provider", [])]
    B = [Item(r["id"], r["id"], day(r["date"]), cents(r["amount"]), r["currency"], text=r["text"]) for r in g.get("bank", [])]
    month, left = service_fees(B, cs, out)
    got, show = assess(V, cs) + month, lambda n: None if n is None else money(n, "SAR").replace(",", "")
    assert [dict(id=a.id, basis=show(a.basis), rule=a.rule, expected=show(a.expected), actual=show(a.actual), vat_expected=show(a.vat_expected), vat_actual=show(a.vat_actual), cls=a.cls) for a in got] == e["fees"]
    assert [n for a in got for n in a.notes] == e.get("exceptions", [])
    assert [dict(step=m.step, rule=m.rule, type=m.type, left={}, right={i: show(a) for i, _, a in m.right}, final=m.final) for m in out.matches] == e.get("matches", []) and not left


def rec(i="v", gross=10000, fee=0, vat=0, d=date(2026, 3, 10), cur="SAR", **k):
    return Item(i, i, d, gross, cur, provider="P", fee=fee, vat=vat, **k)


def con(*rules, version=1, start=JAN, end=None, **k):
    return Contract(f"C{version}", "P", version, "SAR", start, end, tuple(rules), **k)


def one(x, *contracts, settled=None):
    a, = assess([x], contracts, settled)
    return a


def test_p8_and_p9():
    c = con(Rule("1", rate=D(2), fixed=100))
    assert {a.cls for a in assess([rec(i, g, g // 50 + 100, round((g // 50 + 100) * .15)) for i, g in enumerate(range(5000, 45000, 1000))], [c])} == {"as agreed"}  # all 40 were wrongly flagged before
    low = one(rec(gross=20000, fee=400, vat=60), c)
    assert (low.cls, low.notes) == ("undercharge", ["Fee of v is 1.00 below the contract"])


def test_the_table_in_the_design():
    for rule, gross, fee, vat in ((Rule(1, rate=D("0.6")), 1235, 7, 1), (Rule(1, fixed=100), 5000, 100, 15), (Rule(1, rate=D(2), fixed=100), 20000, 500, 75), (Rule(1, rate=D(1), minimum=50), 1000, 50, 8), (Rule(1, rate=D("0.8"), maximum=2000), 500000, 2000, 300)):
        a = one(rec(gross=gross, fee=fee, vat=vat), con(rule))
        assert (a.expected, a.vat_expected, a.cls) == (fee, vat, "as agreed")
    a = one(rec(gross=20000, fee=540, vat=81), con(Rule(1, rate=D(2), fixed=100)))
    assert a.actual - a.expected == 40 and a.vat_actual - a.vat_expected == 6 and a.notes == ["Fee of v is 0.40 above the contract"]  # the VAT follows the fee: not a second problem


def test_a_wrong_fee_with_a_wrong_vat_is_two_problems():
    assert one(rec(fee=250, vat=60), con(Rule(1, rate=D(2)))).notes == ["Fee of v is 0.50 above the contract", "VAT on the fee of v is 0.22 higher than expected"]


def test_the_most_specific_rule_wins():
    c = con(Rule("any", rate=D(2)), Rule("mada", rate=D(1), scheme="mada"), Rule("branch", rate=D(3), scheme="mada", branch="B1"), Rule("refund", "refund", rate=D(-1)))
    pick = lambda **k: one(rec(**k), c).rule
    assert (pick(scheme="visa"), pick(scheme="mada", branch="B2"), pick(scheme="mada", branch="B1"), pick(gross=-100, kind="refund")) == ("any", "mada", "branch", "refund")
    back = one(rec(gross=-10000, kind="refund", fee=-100, vat=-15), c)
    assert (back.expected, back.vat_expected, back.cls) == (-100, -15, "as agreed")  # the contract gives the fee back


def test_a_missing_detail_is_never_guessed():
    c = con(Rule("any", rate=D(1)), Rule("credit", rate=D(2), scheme="visa", category="credit"))
    a = one(rec(scheme="visa", fee=200, vat=30), c)
    assert (a.cls, a.expected, a.notes) == ("cannot assess", None, ["The card category of v is not known, so its rate cannot be chosen"])
    assert one(rec(scheme="mada", fee=100, vat=15), c).cls == "as agreed" and one(rec(scheme="visa", category="debit", fee=100, vat=15), c).cls == "as agreed"
    assert one(rec(fee_known=False), c).cls == "cannot assess"
    c = con(Rule("1", rate=D(2)))
    assert one(rec(fee=230, vat_known=False), c).cls == "cannot assess"  # 2.30 may be 2.00 with its VAT inside: not an overcharge
    assert one(rec(fee=200, vat_known=False), c).cls == "as agreed"
    assert one(rec(cur="USD", fee=300), c).notes == ["v is in USD, but the contract is in SAR"]
    assert one(rec(gross=-100, kind="refund"), c).cls == "as agreed" and one(rec(gross=-100, kind="refund", fee=5), c).notes == ["No rule of the contract covers v"]
    assert [category(w) for w in ("VISA CREDIT", "Visa Debit International", "MADA", "mada", "")] == ["credit", "international", "", "", ""]


def test_versions_and_tolerance():
    old, new, fix = con(Rule("a", rate=D(2)), end=date(2026, 3, 15)), con(Rule("b", rate=D(1)), version=2, start=date(2026, 3, 16)), con(Rule("c", rate=D(3)), version=3, start=date(2026, 3, 20), end=date(2026, 3, 21))
    assert [one(rec(d=date(2026, 3, n)), old, new, fix).rule for n in (15, 16, 20, 21, 22)] == ["a", "b", "c", "c", "b"]
    assert one(rec(d=date(2025, 12, 31)), old).notes == ["No contract covers v"]
    c = con(Rule("a", rate=D(2)), tolerance=1)
    assert [one(rec(fee=f, vat=30), c).cls for f in (199, 200, 201, 202)] == ["within tolerance", "as agreed", "within tolerance", "proposed overcharge"]


def test_rounding_per_sale_and_per_settlement():
    xs = [rec(i, 125, 1, 0) for i in range(10)]  # 0.6% of 1.25 is 0.0075: 0.01 on each sale, but 0.08 on ten together
    r = Rule("a", rate=D("0.6"))
    assert sum(a.expected for a in assess(xs, [con(r)])) == 10
    a, = assess(xs, [con(r, level="settlement")], {x.id: ("S", "S-1") for x in xs})
    assert (a.level, a.id, len(a.members), a.basis, a.expected, a.actual, a.notes) == ("settlement", "S", 10, 1250, 8, 10, ["Fee of S-1 is 0.02 above the contract", "VAT on the fee of S-1 is 0.02 lower than expected"])
    late, = assess(xs[:1], [con(r, level="settlement")], {})
    assert late.cls == "cannot assess"
    assert [one(rec(gross=g), con(Rule(1, rate=D(1)), rounding=m)).expected for m in ("half_up", "half_even", "down", "up") for g in (250, 201)] == [3, 2, 2, 2, 2, 2, 3, 3]


def test_unclear_contracts_are_found():
    R = lambda i, **k: Rule(i, **k)
    assert conflicts([R(1), R(2)]) == [(1, 2)] and conflicts([R(1), R(2, applies="refund"), R(3, scheme="visa"), R(4, scheme="mada")]) == []
    pair = [R(1, scheme="visa"), R(2, branch="B1")]
    assert conflicts(pair) == [(1, 2)] and conflicts([*pair, R(3, scheme="visa", branch="B1")]) == []


def test_monthly_fees():
    c = con(Rule("m", "month", fixed=10000))
    B = lambda *xs: [Item(i, i, day(d), a, "SAR", text=t) for i, d, a, t in xs]

    def go(*xs, period=None, contracts=(c,), **k):
        out = Result()
        done, left = service_fees(B(*xs), contracts, out, period=period, **k)
        return [(a.id, a.actual, a.vat_actual, a.cls) for a in done], [b.id for b in left], [f.text for f in out.findings]
    fee = "POS MONTHLY SERVICE FEE"
    assert go(("a", "2026-03-31", -12000, fee)) == ([("a", 10435, 1565, "proposed overcharge")], [], [])
    assert go(("a", "2026-03-01", -11500, fee), ("b", "2026-03-31", -11500, fee), ("c", "2026-04-01", -11500, fee))[0] == [("a", 10000, 1500, "as agreed"), ("b", 10000, 1500, "proposed overcharge"), ("c", 10000, 1500, "as agreed")]
    assert go(("a", "2026-03-31", -12000, "SMS SERVICE FEE"), ("b", "2026-03-31", -11500, "BATCH 1 COMMISSION"), ("c", "2026-03-31", 11500, fee)) == ([], ["a", "b", "c"], [])
    assert go(("a", "2026-03-02", -500, "RENT"), period=(date(2026, 3, 1), date(2026, 4, 15)))[2] == ["The contract has a monthly fee, but none was found on the statement for March 2026"]
    two = Contract("D", "Q", 1, "SAR", JAN, None, (Rule("q", "month", fixed=10000),))
    assert go(("a", "2026-03-31", -11500, fee), contracts=(c, two))[1] == ["a"]  # two providers fit: nobody guesses


def test_the_samples():
    """The three planted overcharges, and nothing else."""
    RATES = {"mada": 0.6, "visa": 1.9, "mastercard": 1.9}  # as in make_samples.py
    known = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))["Overcharged"]
    V = [v for f in ("2_POS_Bank_A.xlsx", "2_POS_Bank_B.csv", "2_POS_Bank_C.xlsx") for v in items(f, "provider")]
    cs = [Contract(p, p, 1, "SAR", JAN, None, tolerance=1, rules=tuple(x for k, rate in RATES.items() for x in (Rule(k, rate=D(str(rate)), scheme=k.lower()), Rule(k + "-", "refund", rate=D(str(-rate)), scheme=k.lower())))) for p in {v.provider for v in V}]
    ref, got = {v.id: v.ref for v in V}, assess(V, cs)
    assert sorted(ref[a.id] for a in got if a.cls == calc.OVER) == known, Counter(a.cls for a in got)
    assert {a.cls for a in got} == {calc.OVER, calc.AGREED, calc.WITHIN}, [(ref[a.id], a.actual, a.expected, a.notes) for a in got if a.cls not in (calc.OVER, calc.AGREED, calc.WITHIN)][:5]


rate = st.decimals(0, 5, places=3)
some = st.none() | st.integers(0, 3000)


@settings(max_examples=500, deadline=None)
@given(st.integers(1, 10 ** 8), rate, st.integers(0, 500), some, some, st.integers(-50, 50))
def test_any_fee(gross, pc, fixed, low, high, gap):
    if low is not None and high is not None and low > high:
        low, high = high, low
    r = Rule("r", rate=pc, fixed=fixed, minimum=low, maximum=high)
    want = one(rec(gross=gross), con(r)).expected
    assert (low is None or want >= low) and (high is None or want <= high)
    if low is high is None:
        assert abs(want - fixed - gross * pc / 100) <= D("0.5")
    a = one(rec(gross=gross, fee=want + gap, vat=int(((want + gap) * D("0.15")).to_integral_value("ROUND_HALF_UP"))), con(r))
    assert a.cls == ("as agreed" if not gap else "proposed overcharge" if gap > 0 else "undercharge") and a.actual - a.expected == gap
