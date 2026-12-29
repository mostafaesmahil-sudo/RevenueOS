"""A deposit paid in another currency. It is compared through a rate that two people agreed, and its difference is never a fee."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from ..core.money import places
from ..matching.deposits import CARD_WORDS, Line


@dataclass(frozen=True, slots=True)
class Rate:
    id: object
    source: str                 # the currency of the deposit
    target: str                 # the currency of the bank account
    rate: Decimal
    valid_from: date
    valid_to: date | None = None
    order: int = 0              # the newest approved rate wins


@dataclass(slots=True)
class Exchange:
    settlement: object
    bank: object
    rate: Rate
    amount: int
    currency: str
    expected: int
    received: int
    target: str
    final: bool
    why: str
    decision: object = None

    @property
    def difference(self):
        return self.received - self.expected


def convert(minor, source, target, rate):
    return int((Decimal(minor).scaleb(places(target) - places(source)) * rate).to_integral_value(ROUND_HALF_UP))


def exchange(G, B, rates, limits, tolerance=Decimal("2")):
    """Pairs settlements with bank lines in another currency. Only when the statement holds no line in the settlement's own currency.
    tolerance is a percentage. Several possible lines, or several possible settlements: nobody is chosen."""
    known = [set().union(*(getattr(g, a) for g in G)) if G else set() for a in ("terminals", "batches", "merchants")]
    known = [{x.upper().lstrip("0") for x in s} for s in known]
    lines, own = [Line(b, known) for b in B if CARD_WORDS.search(b.text) and b.minor > 0], {(b.currency) for b in B}
    taken = {(g.currency, a) for g in G for a in (g.net, g.gross)}
    pairs = []
    for g in G:
        if g.currency in own or g.net <= 0:
            continue
        for x in lines:
            r = max((r for r in rates if r.source == g.currency and r.target == x.b.currency and r.valid_from <= g.due and (r.valid_to is None or g.due <= r.valid_to)), key=lambda r: r.order, default=None)
            if not r or (x.b.currency, x.b.minor) in taken or not -limits.bank_before <= (x.b.date - g.due).days <= limits.bank_after or x.proof(g) < 0 or (g.margin and x.b.margin) or any(x.proof(h) > 0 for h in G if h.currency == x.b.currency):
                continue
            want = convert(g.net, g.currency, x.b.currency, r.rate)
            if abs(x.b.minor - want) * 100 <= want * tolerance:
                pairs.append((g, x, r, want))
    out = []
    for g, x, r, want in pairs:
        if sum(p[0] is g for p in pairs) == 1 == sum(p[1] is x for p in pairs):
            quoted = x.proof(g) > 0
            out.append(Exchange(g.id, x.b.id, r, g.net, g.currency, want, x.b.minor, x.b.currency, quoted, f"{g.label} in {g.currency} was paid in {x.b.currency} at the agreed rate {r.rate.normalize():f}. " + ("The bank line quotes its number." if quoted else "Only the amount and the date say so.")))
    return out


def pay_in_other_currency(G, B, rates, decisions, limits, out):
    """After the ordinary rules: what is still free may have been paid in another currency. Takes these items out of the open list."""
    if not rates:
        return []
    used = {i for m in out.matches if m.step == 3 for i, _, _ in (*m.left, *m.right)}
    own = {b.currency for b in B}
    free = [g for g in G if g.id not in used or g.currency in own]  # the others still tell which numbers belong to whom
    found = exchange(free, [b for b in B if b.id not in used], rates, limits)
    agreed = {frozenset(k for _, k, _ in d.lines): d.id for d in decisions if d.kind == "exchange"}
    names, seen = {g.id: g for g in G}, set()
    for e in found:
        k = frozenset((f"s|{names[e.settlement].key}", f"t|{e.bank}"))
        if k in agreed:
            seen.add(k)
            if not e.final:
                e.final, e.decision, e.why = True, agreed[k], e.why + " Two people confirmed it."
    here = {f"s|{g.key}" for g in G if not g.margin} | {f"t|{b.id}" for b in B if not b.margin}
    for k, by in agreed.items():
        if k not in seen and k & here:
            out.find(3, "decision_unused", "A confirmed payment in another currency could not be used, because its records or its rate are different now", f"decision|{by}")
    gone = {i for e in found for i in (e.settlement, e.bank)}
    out.open, dropped = [o for o in out.open if o.step != 3 or o.id not in gone], {o.finding for o in out.open if o.step == 3 and o.id in gone}
    dropped -= {o.finding for o in out.open} | {None}
    keep = [n for n in range(len(out.findings)) if n not in dropped]
    to = {n: i for i, n in enumerate(keep)}
    out.findings = [out.findings[n] for n in keep]
    for o in out.open:
        o.finding = None if o.finding is None else to[o.finding]
    return found
