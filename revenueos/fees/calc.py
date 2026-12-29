"""What each fee should have been under the contract, compared with what was charged. No database here.

Fee and VAT are always two amounts. A fee above the contract is only *proposed* as an overcharge: a person confirms it."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

from ..matching.deposits import CARD_WORDS
from ..matching.model import Match, money

AGREED, WITHIN, VAT_GAP, OVER, UNDER, UNKNOWN = "as agreed", "within tolerance", "VAT difference", "proposed overcharge", "undercharge", "cannot assess"
ROUNDING = {"half_up": ROUND_HALF_UP, "half_even": ROUND_HALF_EVEN, "down": ROUND_DOWN, "up": ROUND_CEILING}
APPLIES = ("sale", "refund", "reversal", "chargeback", "month")
SERVICE = re.compile(r"(?=.*(?:MONTHLY|SERVICE|RENT|SUBSCRIPTION|شهري|ايجار|إيجار|اشتراك))(?=.*(?:\bFEES?\b|CHARGE|\bRENT|رسوم|ايجار|إيجار))", re.I | re.S)


@dataclass(frozen=True, slots=True)
class Rule:
    """One line of a contract. Amounts are whole numbers of the smallest unit; rates are percentages."""
    id: object
    applies: str = "sale"
    rate: Decimal = Decimal(0)
    fixed: int = 0
    minimum: int | None = None
    maximum: int | None = None
    vat: Decimal = Decimal(15)
    scheme: str = ""
    category: str = ""
    branch: object = ""

    def conditions(self):
        return {k: v for k in ("scheme", "category", "branch") if (v := getattr(self, k))}


@dataclass(frozen=True, slots=True)
class Contract:
    id: object
    provider: object
    version: int
    currency: str
    valid_from: date
    valid_to: date | None
    rules: tuple
    level: str = "sale"         # or "settlement": the fee is added up first and rounded once
    rounding: str = "half_up"
    tolerance: int = 0

    def covers(self, day):
        return self.valid_from <= day and (self.valid_to is None or day <= self.valid_to)


@dataclass(slots=True)
class Assessment:
    level: str                  # sale, settlement or month
    id: object                  # the transaction or the settlement
    members: tuple
    currency: str
    basis: int | None
    actual: int | None
    vat_actual: int | None
    cls: str = UNKNOWN
    provider: object = None
    contract: object = None
    rule: object = None
    expected: int | None = None
    vat_expected: int | None = None
    notes: list = field(default_factory=list)


def conflicts(rules):
    """Pairs of rules that could both apply to one sale with nothing to choose between them. Such a contract is refused."""
    out, known = [], {(r.applies, frozenset(r.conditions().items())) for r in rules}
    for i, a in enumerate(rules):
        for b in rules[i + 1:]:
            x, y = a.conditions(), b.conditions()
            if a.applies == b.applies and len(x) == len(y) and all(y.get(k, v) == v for k, v in x.items()):
                both = (a.applies, frozenset({**x, **y}.items()))
                if x == y or both not in known:  # a rule made for exactly this overlap settles it
                    out.append((a.id, b.id))
    return out


def _round(value, contract):
    return int(value.to_integral_value(ROUNDING[contract.rounding]))


def raw_fee(rule, gross):
    """Not rounded yet. A negative rate gives a fee back, for example on a refund."""
    fee = abs(gross) * rule.rate / 100 + rule.fixed
    if rule.minimum is not None:
        fee = max(fee, Decimal(rule.minimum))
    if rule.maximum is not None:
        fee = min(fee, Decimal(rule.maximum))
    return fee


def _choose(contracts, x):
    """The newest contract valid on the day of the sale, and its most specific rule. Missing details are said, never guessed."""
    c = max((c for c in contracts if c.provider == x.provider and c.covers(x.date)), key=lambda c: c.version, default=None)
    if not c:
        return None, None, f"No contract covers {x.label}"
    if c.currency != x.currency:
        return c, None, f"{x.label} is in {x.currency}, but the contract is in {c.currency}"
    sure, unsure = [], []
    for r in c.rules:
        want = r.conditions()
        if r.applies == x.kind and all(getattr(x, k) in (v, "", None) for k, v in want.items()):
            missing = [k for k in want if not getattr(x, k)]
            (unsure if missing else sure).append((len(want), r, missing))
    best = max(sure, key=lambda s: s[0], default=None)
    for n, r, missing in unsure:
        if not best or n >= best[0]:
            return c, None, f"The {'card scheme' if missing[0] == 'scheme' else 'card category' if missing[0] == 'category' else 'branch'} of {x.label} is not known, so its rate cannot be chosen"
    if not best:
        return c, None, f"No rule of the contract covers {x.label}"
    return c, best[1], ""


def _compare(a, c, r, label, raw):
    a.contract, a.rule = c.id, r.id
    a.expected = _round(raw, c)
    vat = lambda fee: _round(Decimal(fee) * r.vat / 100, c)
    a.vat_expected = vat(a.expected)
    gap, tell = a.actual - a.expected, lambda n: money(abs(n), a.currency)
    if a.vat_actual is None and abs(gap) > c.tolerance:
        a.notes.append(f"The file does not show the VAT, so the fee of {label} cannot be compared")
        return a
    a.cls = AGREED if not gap else WITHIN if abs(gap) <= c.tolerance else OVER if gap > 0 else UNDER
    if a.cls in (OVER, UNDER):
        a.notes.append(f"Fee of {label} is {tell(gap)} {'above' if gap > 0 else 'below'} the contract")
    if a.vat_actual is not None:  # the VAT is compared with the fee that was charged, so a wrong fee is not reported twice
        v = a.vat_actual - vat(a.actual)
        if abs(v) > c.tolerance:
            a.notes.append(f"VAT on the fee of {label} is {tell(v)} {'higher' if v > 0 else 'lower'} than expected")
            if a.cls in (AGREED, WITHIN):
                a.cls = VAT_GAP
    return a


def assess(items, contracts, settled=None):
    """One answer for every provider record. settled: {record: (settlement, its label)}, for contracts that round per settlement."""
    out, groups = [], defaultdict(list)
    by = defaultdict(list)
    for c in contracts:
        by[c.provider].append(c)
    for x in items:
        a = Assessment("sale", x.id, (x.id,), x.currency, x.minor, x.fee if x.fee_known else None, x.vat if x.vat_known else None, provider=x.provider)
        c, r, why = _choose(by[x.provider], x)
        if c and not r and x.kind != "sale" and not x.fee and not x.vat and x.fee_known and why.startswith("No rule"):
            a.cls, a.contract, a.expected, a.vat_expected = AGREED, c.id, 0, 0
            out.append(a)
        elif not r:
            a.contract = c.id if c else None
            a.notes.append(why)
            out.append(a)
        elif not x.fee_known:
            a.contract, a.rule = c.id, r.id
            a.notes.append(f"The file shows no fee for {x.label}")
            out.append(a)
        elif c.level == "sale":
            out.append(_compare(a, c, r, x.label, raw_fee(r, x.minor)))
        elif x.id not in (settled or {}):
            a.contract, a.rule = c.id, r.id
            a.notes.append(f"The fee of {x.label} is checked with its settlement, which is not in this period")
            out.append(a)
        else:
            groups[settled[x.id], id(c), id(r)].append((x, c, r))
    for ((sid, label), *_), xs in groups.items():
        c, r = xs[0][1:]
        vat = None if any(not x.vat_known for x, *_ in xs) else sum(x.vat for x, *_ in xs)
        a = Assessment("settlement", sid, tuple(x.id for x, *_ in xs), c.currency, sum(x.minor for x, *_ in xs), sum(x.fee for x, *_ in xs), vat, provider=c.provider)
        out.append(_compare(a, c, r, label, sum(raw_fee(r, x.minor) for x, *_ in xs)))
    return out


def service_fees(B, contracts, out, accounts=None, period=None):
    """Monthly fees on the statement, each checked once for its month. Returns the assessments and the bank lines that are left."""
    done, left, seen, accounts = [], [], {}, accounts or {}
    monthly = [(c, r) for c in contracts for r in c.rules if r.applies == "month"]

    def total(c, r):
        fee = _round(raw_fee(r, 0), c)
        return fee, _round(fee * r.vat / 100, c)
    for b in sorted(B, key=lambda b: (b.date, str(b.id).zfill(20))):
        fits = {}
        if b.minor < 0 and SERVICE.search(b.text):
            for c, r in monthly:
                if c.currency == b.currency and c.covers(b.date) and (c.provider not in accounts or b.account in accounts[c.provider]) and (c.provider not in fits or fits[c.provider][0].version < c.version):
                    fits[c.provider] = (c, r)
        exact = [x for x in fits.values() if sum(total(*x)) == -b.minor]
        pick = exact[0] if len(exact) == 1 else next(iter(fits.values())) if len(fits) == 1 and CARD_WORDS.search(b.text) else None
        if not pick or b.margin:
            left.append(b)
            continue
        c, r = pick
        want, vat = total(c, r)
        fee = want if want + vat == -b.minor else _round(Decimal(-b.minor) / (1 + r.vat / 100), c)
        a = Assessment("month", b.id, (b.id,), b.currency, None, fee, -b.minor - fee, provider=c.provider)
        key = c.provider, b.date.year, b.date.month
        if key in seen:
            a.contract, a.rule, a.expected, a.vat_expected, a.cls = c.id, r.id, 0, 0, OVER
            a.notes.append(f"{b.label} charges the monthly fee again: {seen[key]} already did")
        else:
            seen[key] = b.label
            _compare(a, c, r, b.label, raw_fee(r, 0))
        done.append(a)
        out.matches.append(Match(3, "R4", "service fee", [], [(b.id, "", b.minor)], True, f"{b.label} is the monthly fee of {b.date:%B %Y} in the contract. It is not part of any deposit."))
    if period and B:
        day = period[0].replace(day=1)
        while day <= period[1]:
            nxt = (day + timedelta(days=32)).replace(day=1)
            if period[0] <= day and nxt - timedelta(days=1) <= period[1]:
                for p in sorted({c.provider for c, _ in monthly if c.covers(day)}, key=str):
                    if (p, day.year, day.month) not in seen:
                        out.find(3, "no_monthly_fee", f"The contract has a monthly fee, but none was found on the statement for {day:%B %Y}", f"no_monthly_fee|{p}|{day:%Y-%m}")
            day = nxt
    return done, left
