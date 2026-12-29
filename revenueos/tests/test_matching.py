"""The engine on whole files: known answers, and rules that must hold for any data."""
import json
import random
from collections import Counter, defaultdict
from datetime import date, time, timedelta

from hypothesis import given, settings, strategies as st

from revenueos.matching import deposits as dp
from revenueos.matching.model import Item, Limits, Result, Settlement
from revenueos.matching.sales import match_sales
from revenueos.tests.samples import SAMPLES, items

L, D0 = Limits(), date(2026, 3, 1)
KNOWN = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))


def conserved(out, records):
    """Every amount is matched, suggested or open, exactly once."""
    done = defaultdict(int)
    for m in out.matches:
        for i, _, a in (*m.left, *m.right):
            done[i] += a
        assert sum(a for *_, a in m.right) - sum(a for *_, a in m.left) == m.difference
        assert abs(m.difference) <= L.net_minor and m.why
    for o in out.open:
        done[o.id] += o.minor
        assert o.minor and (o.finding is not None or o.cls in ("not card money", "timing difference"))
    assert done == {i: a for i, a in records.items() if a}


def test_the_samples_give_the_known_answers():
    P = items("1_System_sales.xlsx", "pos")
    V = [v for f in ("2_POS_Bank_A.xlsx", "2_POS_Bank_B.csv", "2_POS_Bank_C.xlsx") for v in items(f, "provider")]
    out = match_sales(P, V, L, Result())
    x = {i.id: i for i in P + V}
    conserved(out, {i: v.minor for i, v in x.items()})
    ref = lambda kind: sorted({x[o.id].ref for o in out.open if o.finding is not None and out.findings[o.finding].kind == kind} - {""})
    assert ref("not_at_provider") == KNOWN["Not at bank"] and ref("not_in_pos") == sorted(KNOWN["Not in system"] + KNOWN["Refund not in system"])
    assert Counter(o.cls for o in out.open if o.side == "pos")["not card money"] == 372  # 186 cash and 186 delivery app
    assert ref("amount") == KNOWN["Amount differs"] and ref("choose") == sorted(KNOWN["Duplicate in system"] + KNOWN["Duplicate at bank"])
    assert sorted(x[m.right[0][0]].ref for m in out.matches if not m.final) == KNOWN["Suggested - review"]
    final = [m for m in out.matches if m.final]
    assert len(final) == 4154 and all(x[m.left[0][0]].ref == x[m.right[0][0]].ref and m.left[0][2] == m.right[0][2] for m in final)


def test_the_sample_deposits():
    for bank, file, n, missing in (("A", "2_POS_Bank_A.xlsx", 59, {"fee_only": 1}), ("B", "2_POS_Bank_B.csv", 166, {"close": 1, "choose": 1}), ("C", "2_POS_Bank_C.xlsx", 165, {})):
        V, B = items(file, "provider"), items(f"3_Statement_Bank_{bank}.xlsx", "bank")
        G = dp.group(V, dp.propose(V, B, L)["rule"], True)
        assert sum(g.net for g in G) == sum(v.minor - v.fee - v.vat for v in V)
        out = dp.match_deposits(G, B, L, Result())
        conserved(out, {g.id: g.net for g in G} | {b.id: b.minor for b in B})
        assert (sum(m.final for m in out.matches), Counter(f.kind for f in out.findings)) == (n, missing), bank
    assert [(m.rule, m.final) for m in out.matches if m.rule == "R6"] == [("R6", False)]


# ------------------------------------------------------------ problems of the first app
def sale(i, ref="", minor=1000, day=0, cur="SAR", **k):
    return Item(i, i, D0 + timedelta(days=day), minor, cur, ref=ref, **k)


def kinds(P, V):
    out = match_sales(P, V, L, Result())
    conserved(out, {x.id: x.minor for x in P + V})
    return [(m.rule, m.final) for m in out.matches], [f.kind for f in out.findings]


def test_p3_p4_p7_p11():
    assert kinds([sale("p", "700001", 30000)], [sale("v", "700001", 4500)]) == ([], ["amount"])
    assert kinds([sale("p", "700001")], [sale("v", "700001", day=200)])[0] == []
    assert kinds([sale("p", "700001")], [sale("v", "700001", cur="USD")]) == ([], ["currency"])
    assert kinds([sale("p", "700001"), sale("q", "700001", -1000)], []) == ([("R9", True)], [])


def deposit(i, net, day=0, **k):
    return Settlement(i, i, D0 + timedelta(days=day), "SAR", net, 0, 0, net, **k)


def bank(i, minor, day=0, text="POS SETTLEMENT", **k):
    return Item(i, i, D0 + timedelta(days=day), minor, "SAR", "other", text=text, **k)


def paid(G, B, **k):
    out = dp.match_deposits(G, B, L, Result(), **k)
    conserved(out, {g.id: g.net for g in G} | {b.id: b.minor for b in B})
    return [(m.rule, m.type, m.final) for m in out.matches], [f.kind for f in out.findings]


def test_p12_p13_and_other_deposits():
    assert paid([deposit("a", 38700), deposit("b", 41100, 1)], [bank("x", 79800, 1)]) == ([("R6", "many to one", False)], [])
    b = frozenset({"4402"})
    assert paid([deposit("a", 100000, batches=b)], [bank(f"x{i}", v, 0, "BATCH 4402") for i, v in enumerate((40000, 30000, 20000, 10000))]) == ([("R5", "one to many", True)], [])
    assert paid([deposit("a", 100000, batches=b)], [bank("x", 100500, 0, "BATCH 4402")]) == ([("R5", "over", True)], ["over"])
    assert paid([deposit("a", 5000)], [bank("x", 5000, 0, "SALARY TRANSFER")])[0] == []       # not card money
    assert paid([deposit("a", 5000)], [bank("x", 5000, 6)])[0] == []                           # too late to be sure
    assert paid([deposit("a", 5000), deposit("b", 5000)], [bank("x", 5000), bank("y", 5000)]) == ([], ["choose"])
    assert paid([deposit("a", 5000), deposit("b", 5000, 1)], [bank("x", 5000), bank("y", 5000, 1)])[0] == [("R3", "one to one", True)] * 2
    assert paid([deposit("a", 5000, account="1")], [bank("x", 5000, account="2")])[0] == []
    assert paid([deposit("a", 5000, scheme="visa")], [bank("x", 5000, 0, "MADA CARD SETTLEMENT")])[0] == []


def test_an_unapproved_rule_only_suggests():
    V = [sale(f"v{i}", minor=1000 + i, day=i, posting=D0 + timedelta(days=i), fee=10, vat=2) for i in range(5)]
    B = [bank(f"b{i}", 988 + i, i) for i in range(5)]
    rule = dp.propose(V, B, L)
    assert rule == {"rule": {"keys": [], "basis": "net", "schedule": "day"}, "score": 1.0}
    assert paid(dp.group(V, rule["rule"], False), B)[0] == [("R4", "one to one", False)] * 5 and paid(dp.group(V, rule["rule"], True), B)[0] == [("R4", "one to one", True)] * 5


def test_due_dates():
    d = lambda s: [dp.due_date(date(2026, 3, x), s).day for x in (5, 6, 7, 8, 9)]  # Thursday to Monday
    assert d("day") == [5, 6, 7, 8, 9] and d("weekend_sun") == [5, 8, 8, 8, 9] and d("weekend_mon") == [5, 6, 9, 9, 9] and d("week_0") == [9] * 5 and d("month") == [31] * 5
    assert dp.business_days(date(2026, 3, 5), date(2026, 3, 9), L) == 2


# ------------------------------------------------------------ any data
few = st.builds(lambda i, r, m, d, t, k, a: dict(ref=r, minor=m, day=d, terminal=k, auth=a, time=t), st.integers(), st.sampled_from(["", "1", "700001", "700002", "700003"]), st.sampled_from([1000, 2000, -1000, 2500]), st.integers(0, 6), st.sampled_from([None, time(9), time(9, 5), time(18)]), st.sampled_from(["", "T1", "T2"]), st.sampled_from(["", "A1", "A2"]))


@settings(max_examples=400, deadline=None)
@given(st.lists(few, max_size=9), st.lists(few, max_size=9), st.randoms(use_true_random=False))
def test_any_sales(ps, vs, rnd):
    P, V = [sale(f"p{i}", **x) for i, x in enumerate(ps)], [sale(f"v{i}", **x) for i, x in enumerate(vs)]
    out = match_sales(P, V, L, Result())
    x = {i.id: i for i in P + V}
    conserved(out, {i: v.minor for i, v in x.items()})
    for m in out.matches:
        if m.final and m.rule != "R9":
            (a, *_), (b, *_) = m.left[0], m.right[0]
            a, b = x[a], x[b]
            assert a.ref == b.ref and len(a.ref) >= 4 and a.minor == b.minor and abs((a.date - b.date).days) <= L.sale_days
    shuffled = [rnd.sample(P, len(P)), rnd.sample(V, len(V))]
    assert match_sales(*shuffled, L, Result()) == out  # the order of the files changes nothing


@settings(max_examples=400, deadline=None)
@given(st.lists(st.tuples(st.sampled_from([5000, 7000, 12000, -3000, 9999]), st.integers(0, 5), st.sampled_from(["", "4401", "4402"])), max_size=6), st.lists(st.tuples(st.sampled_from([5000, 7000, 12000, 2000, -3000, 10000, 4950]), st.integers(0, 6), st.sampled_from(["POS", "BATCH 4401", "BATCH 4402", "BATCH 9999", "RENT"])), max_size=6))
def test_any_deposits(gs, bs):
    paid([deposit(f"g{i}", n, d, batches=frozenset([b] if b else [])) for i, (n, d, b) in enumerate(gs)], [bank(f"b{i}", a, d, t) for i, (a, d, t) in enumerate(bs)])


def test_one_hundred_thousand_with_a_known_answer():
    """The answer is made with the data, before the engine sees it. A wrong automatic match would show here."""
    r, P, V, truth = random.Random(7), [], [], {}
    for i in range(100_000):
        ref, minor, day = str(600_000_000_000 + r.randrange(10 ** 9)), r.randrange(500, 40000), r.randrange(31)
        what = r.random()
        if what < 0.99:
            truth[f"p{i}"] = f"v{i}"
        if what < 0.995:
            P.append(sale(f"p{i}", ref if r.random() > 0.01 else "", minor, day))
        if what < 0.99 or what > 0.995:
            V.append(sale(f"v{i}", ref, minor, min(day + (r.random() < 0.03), 30)))
    out = match_sales(P, V, L, Result())
    final = {m.left[0][0]: m.right[0][0] for m in out.matches if m.final}
    assert all(truth.get(a) == b for a, b in final.items()) and len(final) > 0.98 * len(P)
    conserved(out, {x.id: x.minor for x in P + V})
