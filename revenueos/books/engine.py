"""Compares the lines of a ledger account with the lines of its bank statement. Pure: no database. Amounts are whole numbers of the smallest unit; money in is positive on both sides.
Every line ends in exactly one place: in one match, or open with a reason."""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations

FEE = re.compile(r"\bcommissions?\b|\bfees?\b|\bcharges?\b|\bVAT\b|\bMDR\b|عمول|رسوم|ضريب", re.I)
BACK = re.compile(r"revers|cancel|void|correct|عكس|الغاء|إلغاء|تصحيح", re.I)
DAYS, NEAR, LATE = 7, 3, 5
RULES = {"L1": "reference and amount", "L2": "amount and date", "L3": "several lines, one total", "L4": "reversed inside the same side", "L5": "booked before the fees were taken", "L6": "amounts only", "M": "matched by two people"}


@dataclass(slots=True)
class Line:
    id: int
    day: date
    minor: int
    ref: str = ""
    doc: str = ""
    text: str = ""
    carried: bool = False
    row: int = 0


@dataclass(slots=True)
class Pair:
    rule: str
    final: bool
    entries: list
    lines: list
    why: str
    card: int | None = None
    decision: object = None

    @property
    def difference(self):
        return sum(x.minor for x in self.lines) - sum(x.minor for x in self.entries)


@dataclass
class Card:
    """A deposit that the card reconciliation already explained: which bank lines paid it, and what was taken from it."""
    id: int
    lines: list
    gross: int
    fee: int
    vat: int
    label: str = ""


@dataclass
class Answer:
    pairs: list = field(default_factory=list)
    open: list = field(default_factory=list)  # (side, line, class, why, card)


def numbers(*texts):
    """The long numbers of a text. Short ones, dates and amounts prove nothing."""
    plain = re.sub(r"\d+(?:[./:-]\d+)+", " ", " ".join(texts))
    return {w.lstrip("0") for w in re.findall(r"[A-Za-z]*\d{5,}\w*", plain)}


def _kind(text):
    return " ".join([w for w in re.split(r"[\s,:|/()#\-]+", text.upper()) if w and not re.search(r"\d", w)][:4])


class Books:
    def __init__(self, entries, lines, cards=(), decided=(), end=None):
        self.E, self.B, self.end = {x.id: x for x in entries}, {x.id: x for x in lines}, end or max((x.day for x in (*entries, *lines)), default=None)
        self.cards, self.of = cards, {i: c for c in cards for i in c.lines}
        self.out = Answer()
        for d in decided:
            es, bs = [self.E.get(i) for i in d.entries], [self.B.get(i) for i in d.lines]
            if None not in es and None not in bs:  # a decision whose lines are not all here waits
                self.take("M", True, es, bs, d.why, decision=d.id)

    def take(self, rule, final, es, bs, why, card=None, decision=None):
        self.out.pairs.append(Pair(rule, final, list(es), list(bs), why, card, decision))
        for x in es:
            del self.E[x.id]
        for x in bs:
            del self.B[x.id]

    def each_best(self, choices, rule, final, why):
        """(rank, entry, line). A pair is taken only when each is the single best of the other, again and again until nothing changes."""
        while choices:
            be, bb = {}, {}
            for c in choices:
                for best, k in ((be, c[1].id), (bb, c[2].id)):
                    if k not in best or c[0] < best[k][0]:
                        best[k] = [c[0], c, 1]
                    elif c[0] == best[k][0]:
                        best[k][2] += 1
            sure = [c for c in choices if be[c[1].id][1] is c and be[c[1].id][2] == 1 and bb[c[2].id][1] is c and bb[c[2].id][2] == 1]
            if not sure:
                return
            for _, e, b in sure:
                self.take(rule, final, [e], [b], why(e, b))
            choices = [c for c in choices if c[1].id in self.E and c[2].id in self.B]

    def run(self):
        self.reversed_inside()
        self.same_reference()
        self.same_amount()
        self.before_fees()
        self.fees_booked()
        self.one_total()
        self.unlike()
        self.amounts_only()
        self.close()
        return self.out

    def reversed_inside(self):
        """Booked and taken back in the same ledger, or paid and returned in the same bank account."""
        for side, name in ((self.E, "ledger"), (self.B, "statement")):
            by = defaultdict(list)
            for x in side.values():
                by[abs(x.minor)].append(x)
            for group in by.values():
                for a in [x for x in group if x.id in side]:
                    mates = [b for b in group if b.id in side and a.id in side and b.minor == -a.minor and b.day >= a.day and b.id != a.id and (BACK.search(b.text) or BACK.search(b.ref)) and (numbers(a.ref, a.doc, a.text) & numbers(b.ref, b.doc, b.text))]
                    if len(mates) == 1:
                        b = mates[0]
                        es, bs = ([a, b], []) if name == "ledger" else ([], [a, b])
                        self.take("L4", True, es, bs, f"The {name} has this amount and its reversal with the same number. Together they are zero.")

    def by_amount(self):
        by = defaultdict(list)
        for b in self.B.values():
            by[b.minor].append(b)
        return by

    def same_reference(self):
        by, words, out = self.by_amount(), {b.id: numbers(b.ref, b.text) for b in self.B.values()}, []
        for e in self.E.values():
            mine = numbers(e.ref, e.doc, e.text)
            for b in by.get(e.minor, ()) if mine else ():
                if (same := mine & words[b.id]) and abs((b.day - e.day).days) <= 60:
                    out.append(((-len(same), abs((b.day - e.day).days)), e, b))
        self.each_best(out, "L1", True, lambda e, b: f"The same amount, and both carry the number {sorted(numbers(e.ref, e.doc, e.text) & words[b.id])[0]}.")

    def quarrel(self, e, b):
        """Both lines carry long numbers, and none is the same. The number of the entry itself is left out: the bank never knows it."""
        mine, its = numbers(e.ref, e.text), numbers(b.ref, b.text)
        return bool(mine and its and not mine & its)

    def same_amount(self):
        by = self.by_amount()
        choices = [((abs((b.day - e.day).days),), e, b) for e in self.E.values() for b in by.get(e.minor, ()) if abs((b.day - e.day).days) <= NEAR and not self.quarrel(e, b)]
        say = lambda e, b: "The same amount " + ("on the same day" if e.day == b.day else f"{abs((b.day - e.day).days)} days apart") + ", and no other line fits as well."
        self.each_best(choices, "L2", True, say)
        groups = defaultdict(lambda: ([], []))  # the same amount several times on one day, equally often on both sides
        for x in self.E.values():
            groups[x.minor, x.day][0].append(x)
        for x in self.B.values():
            groups[x.minor, x.day][1].append(x)
        for es, bs in groups.values():
            if len(es) == len(bs) > 1 and not any(self.quarrel(e, b) for e in es for b in bs):
                for e, b in zip(sorted(es, key=lambda x: x.id), sorted(bs, key=lambda x: x.id)):
                    self.take("L2", True, [e], [b], f"{len(es)} equal amounts on this day on both sides.")

    def unlike(self):
        """The same amount, but some days apart or with other numbers. It may be another payment of the same size, so a person decides."""
        by = self.by_amount()
        choices = [((self.quarrel(e, b), abs((b.day - e.day).days)), e, b) for e in self.E.values() for b in by.get(e.minor, ()) if abs((b.day - e.day).days) <= DAYS]
        self.each_best(choices, "L2", False, lambda e, b: f"The same amount, {abs((b.day - e.day).days)} days apart" + (", but the two lines carry different numbers." if self.quarrel(e, b) else ".") + " A person decides.")

    def before_fees(self):
        """The ledger shows the sales of a deposit. The bank paid less, because the provider took its fee first."""
        out = []
        by = defaultdict(list)
        for e in self.E.values():
            by[e.minor].append(e)
        for c in self.cards:
            bs = [self.B.get(i) for i in c.lines]
            if not bs or None in bs or not c.fee + c.vat or c.gross == sum(b.minor for b in bs):
                continue
            for e in by.get(c.gross, ()):
                gap = min(abs((b.day - e.day).days) for b in bs)
                if gap <= DAYS:
                    out.append(((gap,), e, c, bs))
        for k in sorted(out, key=lambda x: (x[0], x[1].id)):
            _, e, c, bs = k
            if e.id in self.E and all(b.id in self.B for b in bs) and sum(o[0] == k[0] and (o[1] is e or o[2] is c) for o in out if o[1].id in self.E and all(b.id in self.B for b in o[3])) == 1:
                self.take("L5", True, [e], bs, f"The ledger has the sales of {c.label or 'this deposit'}. The bank paid them after the fee and its VAT, which are not in this ledger account.", card=c.id)

    def fees_booked(self):
        """The fees that were taken from those deposits may be in the ledger too: for each deposit, or once for all of them."""
        mine, by = [p for p in self.out.pairs if p.rule == "L5"], defaultdict(list)
        cards = {c.id: c for c in self.cards}
        for e in self.E.values():
            by[e.minor].append(e)

        def find(amounts, since):
            got = []
            for a in amounts:
                if not (fits := [e for e in by[a] if e.id in self.E and e not in got and e.day >= since]):
                    return None
                got.append(min(fits, key=lambda e: (e.day, e.id)))
            return got

        def ways(ps):
            fee, vat = (sum(getattr(cards[p.card], k) for p in ps) for k in ("fee", "vat"))
            return ([-(fee + vat)], [-fee, -vat]) if fee and vat and fee + vat == -sum(p.difference for p in ps) else ([sum(p.difference for p in ps)],)
        groups = [([p], min(e.day for e in p.entries)) for p in mine] + ([(mine, min(b.day for p in mine for b in p.lines))] if len(mine) > 1 else [])
        for ps, since in groups:
            for amounts in ways(ps) if all(p.difference for p in ps) else ():
                if got := find(amounts, since):
                    first = ps[0]
                    for p in ps[1:]:
                        first.entries += p.entries
                        first.lines += p.lines
                        self.out.pairs.remove(p)
                    first.entries += got
                    first.why, first.card = ("The ledger has the sales and the fees apart. The bank paid the rest." if len(ps) == 1 else f"The ledger has the sales of {len(ps)} deposits, and their fees in one entry. The bank paid the rest."), first.card if len(ps) == 1 else None
                    for e in got:
                        del self.E[e.id]
                    break

    def one_total(self):
        """A whole day, a whole document or a whole month in one line of the other side."""
        for one, many, flip in ((self.E, self.B, False), (self.B, self.E, True)):
            groups = {}
            for x in many.values():
                kind, month = _kind(x.text), (x.day.year, x.day.month)
                for k in {("day", x.day, x.minor > 0), ("day and words", x.day, kind, x.minor > 0), *([("document", x.doc)] if x.doc else ()), *([("month and words", month, kind, x.minor > 0)] if kind else ())}:
                    groups.setdefault(k, []).append(x)
            by, seen = defaultdict(list), set()
            for k, xs in sorted(groups.items(), key=str):
                ids = frozenset(x.id for x in xs)
                if len(xs) > 1 and ids not in seen:
                    seen.add(ids)
                    by[sum(x.minor for x in xs)].append((k, xs))
            choices = []
            for x in one.values():
                for k, xs in by.get(x.minor, ()):
                    gap = min(abs((x.day - y.day).days) for y in xs)
                    if gap <= (31 if k[0] == "month and words" else NEAR):
                        choices.append((gap, x, k, xs))
            choices.sort(key=lambda c: (c[0], c[1].id))
            for c in choices:
                gap, x, k, xs = c
                rivals = [o for o in choices if o is not c and o[0] <= gap and o[1].id in one and all(y.id in many for y in o[3]) and (o[1] is x or set(y.id for y in o[3]) & set(y.id for y in xs))]
                if x.id in one and all(y.id in many for y in xs) and not rivals:
                    es, bs = (xs, [x]) if flip else ([x], xs)
                    what = {"day": "all lines of the day", "day and words": "all lines of the day with the same words", "document": f"the whole document {k[1]}", "month and words": "all lines of the month with the same words"}[k[0]]
                    self.take("L3", True, es, bs, f"One line of the {'statement' if flip else 'ledger'} equals {what} on the other side: {len(xs)} lines.")

    def amounts_only(self):
        """A few lines that happen to add up. Only a suggestion."""
        for one, many, flip in ((self.E, self.B, False), (self.B, self.E, True)):
            for x in sorted(one.values(), key=lambda x: x.id):
                near = [y for y in many.values() if abs((y.day - x.day).days) <= NEAR and y.minor * x.minor > 0 and abs(y.minor) < abs(x.minor)]
                if x.id not in one or not 2 <= len(near) <= 12:
                    continue
                fits = [s for n in (2, 3) for s in combinations(near, n) if sum(y.minor for y in s) == x.minor]
                if len(fits) == 1:
                    es, bs = (fits[0], [x]) if flip else ([x], fits[0])
                    self.take("L6", False, es, bs, f"{len(fits[0])} lines add up to this amount. Only the amounts say so.")

    def close(self):
        for e in self.E.values():
            late = (self.end - e.day).days > LATE
            self.out.open.append(("ledger", e, "not on the statement" if late else "timing difference", "It is in the ledger, but the bank does not show it." if late else "Booked in the last days. The bank may show it in the next days.", None))
        for b in self.B.values():
            c = self.of.get(b.id)
            if c and b.minor < 0 and -b.minor == c.fee + c.vat and c.fee:
                cls, why = "fee to book", f"The fee and its VAT for {c.label}. They are not in the ledger."
            elif c:
                cls, why = "deposit to book", f"The card deposit {c.label} is not in the ledger."
            elif b.minor < 0 and FEE.search(b.text):
                cls, why = "fee to book", "The bank took a fee that is not in the ledger."
            else:
                cls, why = "not in the ledger", "The bank shows it, but the ledger does not."
            self.out.open.append(("bank", b, cls, why, c and c.id))


def compare(entries, lines, cards=(), decided=(), end=None):
    return Books(entries, lines, cards, decided, end).run()
