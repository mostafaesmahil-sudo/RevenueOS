"""Turns what a run found into problems for a person. Similar small ones share a case, so nobody gets a case for every sale."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..fees.calc import AGREED, UNKNOWN, WITHIN
from ..matching.model import LEAKAGE, UNRESOLVED
from .decide import key_of

TITLES = {"amount": "Same reference, different amount", "currency": "Same reference, different currency", "duplicate": "Possible duplicate", "choose": "More than one answer is possible", "not_at_provider": "Sales not found at the provider", "not_in_pos": "Card records not found in the sales system",
          "no_reference": "Sales without a usable reference", "chargeback": "Chargeback", "overdue": "Deposit overdue", "owed": "More refunds than sales, not taken back yet", "not_seen": "Deposit not found, and the way of paying is not approved", "short": "Deposit paid short", "over": "Deposit paid too much", "part": "Part of a deposit is missing", "fee_only": "Fee taken without its deposit", "close": "Deposit close to a bank line, but not equal",
          "sales_file_ends": "The sales file does not reach this time", "card_file_stops": "The card file does not reach this day", "card_file_ends": "Bank line for days without a card file", "not_covered": "Deposit from before the bank statement starts", "fee_line": "Fee not found on the statement", "no_file": "Deposit without a settlement file", "no_detail": "Card money without provider detail", "no_settlement_date": "Card records without a settlement date", "no_monthly_fee": "Monthly fee not found", "decision_unused": "A manual match can no longer be used",
          "suggested": "Suggested match to confirm", "rule": "The way a provider pays is not approved", "exchange": "Suggested payment in another currency", "fee_over": "Fees above the contract", "fee_under": "Fees below the contract", "fee_vat": "VAT on fees differs", "fee_unknown": "Fees that cannot be assessed", "other": "Unexplained item"}
MANY = {"not_at_provider", "not_in_pos", "no_reference", "no_detail", "no_file", "other"}  # one case for a day, a branch or provider, and a currency
GAPS = {"amount", "close"}  # both sides are known, so only the gap between them is in question
FEES = {"proposed overcharge": "fee_over", "undercharge": "fee_under", "VAT difference": "fee_vat", UNKNOWN: "fee_unknown"}


@dataclass(slots=True)
class Problem:
    kind: str
    group: str                  # the name of the case; the same problem has the same name in a later run
    currency: str
    cls: str
    lines: list = field(default_factory=list)   # (item key, record or None, date, amount, sentence, side)

    @property
    def total(self):
        """The money in question, counted once. A sale and its card record are two sides of the same money."""
        left, right = (sum(x[3] for x in self.lines if x[5] == s) for s in ("left", "right"))
        if {x[5] for x in self.lines} == {"left", "right"}:
            if self.kind == "fee_only":
                return left - right  # the fee was taken, so the deposit was due before fees
            return right - left if self.kind in GAPS else max(left, right, key=abs)
        return left + right


def problems(out, checks, exchanges, index, first):
    """index: every record and settlement by its id. first: the first day of the period, for findings that belong to no record."""
    made, linked = {}, set()

    def add(kind, group, currency, cls, *line):
        p = made.setdefault((kind, group, currency), Problem(kind, f"{kind}|{group}|{currency}", currency, cls))
        if cls == LEAKAGE:
            p.cls = cls
        p.lines.append(line)
    day = lambda x: getattr(x, "due", None) or x.date
    record = lambda x: None if hasattr(x, "due") else x.id
    by = defaultdict(list)
    for o in out.open:
        if o.finding is not None:
            linked.add(o.finding)
        if o.cls in (UNRESOLVED, LEAKAGE):
            by[o.finding if o.finding is not None and out.findings[o.finding].kind not in MANY else None].append(o)
    for n, items in by.items():
        for o in items:
            x, f = index[o.id], out.findings[o.finding] if o.finding is not None else None
            kind = f.kind if f else "other"
            group = f"{o.step}|{day(x)}|{x.provider or x.branch or x.account or ''}" if kind in MANY else f"{o.step}|" + min(key_of(index[i.id]) for i in items)
            add(kind, group, x.currency, o.cls, f"{o.step}|{key_of(x)}", record(x), day(x), o.minor, f.text if f else f"{x.label} is not explained", "left" if o.side in ("pos", "settlement") else "right")
    for n, f in enumerate(out.findings):
        if f.key and n not in linked:
            add(f.kind, f.key, "", UNRESOLVED, f"note|{f.key}", None, first, 0, f.text, "left")
    for m in out.matches:
        if not m.final:
            xs = [index[i] for i, _, _ in (*m.left, *m.right)]
            one, whole = min(map(key_of, xs)), sum(a for _, _, a in m.left)
            if m.rule in ("R3", "R4"):
                add("rule", str(xs[0].provider or ""), xs[0].currency, UNRESOLVED, f"m|{one}", None, day(xs[0]), whole, m.why, "left")
            else:
                add("suggested", one, xs[0].currency, UNRESOLVED, f"m|{one}", None, day(xs[0]), whole, m.why, "left")
    for e in exchanges:
        if not e.final:
            g = index[e.settlement]
            add("exchange", key_of(g), e.currency, UNRESOLVED, f"x|{key_of(g)}", None, g.due, e.amount, e.why, "left")
    for a in checks:
        if a.cls not in (AGREED, WITHIN):
            x, kind = index[a.id], FEES[a.cls]
            gap = 0 if a.cls == UNKNOWN else (a.vat_actual or 0) - a.vat_expected if a.cls == "VAT difference" else a.actual - a.expected
            when = day(x)
            add(kind, f"{a.provider}|{when:%Y-%m}" + ("" if a.cls == UNKNOWN else f"|{a.rule}"), a.currency, UNRESOLVED, f"f|{key_of(x)}|{a.rule or ''}" if a.level == "settlement" else f"f|{key_of(x)}", record(x), when, gap, ". ".join(a.notes), "left")
    return list(made.values())
