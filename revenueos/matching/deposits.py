"""Steps 2 and 3: provider records grouped into settlements, and settlements against the bank."""
import re
from collections import Counter, defaultdict
from datetime import time, timedelta
from dataclasses import replace
from itertools import combinations
from math import ceil, sqrt

from ..settlement.dates import expected
from .model import LEAKAGE, Limits, NO_FILE, NOT_CARD, TIMING, UNRESOLVED, Match, Open, Settlement, money

KEYS = [(), ("terminal",), ("batch",), ("merchant",), ("scheme",), ("terminal", "batch"), ("terminal", "scheme"), ("merchant", "scheme"), ("batch", "scheme")]
SCHEDULES = ["day", "weekend_sun", "weekend_mon", *[f"week_{k}" for k in range(7)], "month"]
CARD_WORDS = re.compile(r"\bPOS\b|\bCARDS?\b|MADA|VISA|MASTERCARD|AMEX|SETTLEMENT|RETAILER|MERCHANT|ACQUIR|\bRECON|شبك|نقاط|مدى|بطاق|تسوي", re.I)
SURE_WORDS = re.compile(r"\bPOS\b|\bCARDS?\b|MADA|VISA|MASTERCARD|AMEX|ACQUIR|\bRECON|MERCHANT (?:SETTLEMENT|DEPOSIT|PAYOUT|CREDIT|SERVICE)|شبك|نقاط|مدى|بطاق", re.I)  # a settlement, a merchant or a retailer alone can be a loan or a customer
OTHER_MONEY = re.compile(r"\bTRANSFER|\bTRF\b|\bTFR\b|\bOWN (?:ACC|A/C)|\bLOAN|\bFINANC(?:E|ING)\b|\bSALAR|\bPAYROLL|\bDIVIDEND|حوال|تحويل|قرض|تمويل|رواتب|راتب", re.I)  # money that is not a card deposit, whatever else the line says
GIVEN_BACK = re.compile(r"\bREFUND|استرداد|مرتجع", re.I)
SCHEMES = {"mada": r"\bMADA\b|\bP1\b|\bSPAN\b|مدى", "visa": r"\bVISA\b|\bVC\b|فيزا", "mastercard": r"\bMASTER ?CARD\b|\bMC\b|ماستر", "amex": r"\bAMEX\b", "meeza": r"\bMEEZA\b|ميزة"}
TERMINAL = re.compile(r"\b(?:TERMINAL|TERM|TID)\W{0,20}(?:NO|ID|NUMBER)?\W{0,20}([A-Z]{0,4}\d\w*)", re.I)
BATCH = re.compile(r"\b(?:BATCH|RECON(?:CILIATION)?)\W{0,20}(?:NO|ID|NUMBER)?\W{0,20}([A-Z]{0,4}\d\w*)", re.I)
GLUED = re.compile(r"\b(\d{6,16})([A-Z]{2})(\d{6})\b")  # terminal, kind of line and day in one word: 100200300VC260302
LETTERS = {"MS": "mada", "FS": "mada", "VS": "mada", "VC": "visa", "FV": "visa", "VV": "visa", "MC": "mastercard", "FM": "mastercard", "VM": "mastercard"}  # the deposit, its fee and the VAT on the fee
MAX_GROUP, MAX_PARTS = 14, 4
CARRY = 15  # days that a provider may keep back a negative day


# ------------------------------------------------------------ step 2
def due_date(posting, schedule):
    """When the bank pays what was posted on this day."""
    day = posting.isoweekday()
    if schedule == "day":
        return posting
    if schedule in ("weekend_sun", "weekend_mon"):  # Friday and Saturday (or Saturday and Sunday) are paid with the next day
        rest, to = ((5, 6), 7) if schedule == "weekend_sun" else ((6, 7), 8)
        return posting + timedelta(days=to - day) if day in rest else posting
    if schedule == "month":
        return (posting.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return posting + timedelta(days=(int(schedule[5:]) - posting.weekday()) % 7)


def group(V, rule, approved, start=1):
    """rule: {"keys": [...], "basis": "net" or "gross", "schedule": "day", "cards": {scheme: its own rule}}.
    With "days" the deposit is due that many working days after the sale: {"days": 1, "cutoff": "23:00", "weekend": [5, 6], "holidays": ["2026-03-08"]}."""
    sets, days = defaultdict(list), rule.get("days")
    rest = Limits(weekend=tuple(rule["weekend"]), holidays=tuple(rule["holidays"])) if rule.get("weekend") is not None else None
    cutoff = time.fromisoformat(rule["cutoff"]) if rule.get("cutoff") else None
    for v in V:
        if v.posting or days is not None:
            r = {**rule, **rule.get("cards", {}).get(v.scheme, {})}
            due = due_date(v.posting, r["schedule"]) if days is None else expected(v.date, v.time, cutoff, days, *((rest.weekend, rest.holidays) if rest else ()))
            sets[(due, str(v.provider), str(v.entity), v.currency, r["basis"], *(f"{k}={getattr(v, k)}" for k in r["keys"]), *([v.scheme] if v.scheme in rule.get("cards", {}) else []))].append(v)
    out = []
    for n, (k, vs) in enumerate(sorted(sets.items(), key=lambda s: s[0]), start):
        g, f, t = (sum(getattr(v, a) for v in vs) for a in ("minor", "fee", "vat"))
        some = lambda a: frozenset(getattr(v, a) for v in vs) - {""}
        kinds = some("scheme")
        out.append(Settlement(f"S-{n}", f"S-{n}", k[0], vs[0].currency, g, f, t, g - f - t, some("terminal"), some("batch"), some("merchant"), next(iter(kinds)) if len(kinds) == 1 else "", vs[0].entity, vs[0].provider, None,
                              tuple(v.id for v in vs), k[4], approved, all(v.margin for v in vs), "|".join(map(str, (k[0], k[1], k[3], *k[5:]))), rest))
    return out


def said(words, text):
    """The words of a provider's rule that a bank line carries. Whole words, any case."""
    t = f" {' '.join(re.findall(r'[^\W_]+', text.upper()))} "
    return frozenset(w for w in words if f" {' '.join(re.findall(r'[^\W_]+', w.upper()))} " in t)


def rounding(g, limits):
    """How far a net total may be off when its number is quoted: a provider rounds the payment once, its file rounds the fee of every sale."""
    n = len(g.members)
    return max(limits.net_minor, min(n, ceil(2.5 * sqrt(n)))) if n else 0


def starts(numbers):
    """How the long numbers begin. A statement may break one into two words."""
    return {n[:12] for n in numbers if len(n) >= 16}


def halves(text, known, begin):
    """The known long numbers that a text writes in two parts, the end anywhere after or before the start."""
    words = {w.upper() for w in re.findall(r"[^\W_]*\d[^\W_]*", text)} if begin else ()
    return {(a + b).lstrip("0") for a in words if len(a) >= 12 and a.lstrip("0")[:12] in begin for b in words if len(b) >= 4 and (a + b).lstrip("0") in known}


def confirmed(V, B, rule, limits):
    """[(due date, the first posting date in it, amount, was exactly this amount received?)] for one way of paying."""
    lines, by, out, taken = defaultdict(list), {v.id: v for v in V}, [], set()
    for b in B:
        lines[b.currency, b.minor].append((b.id, b.date))
    for g in group([v for v in V if v.posting], rule, False):
        want, tol = (g.gross, 0) if g.basis == "gross" else (g.net, limits.net_minor)
        hit = next((i for off in sorted(range(-tol, tol + 1), key=abs) for i, d in lines.get((g.currency, want + off), ()) if i not in taken and -limits.bank_before <= (d - g.due).days <= limits.bank_after), None)
        taken.add(hit)
        out.append((g.due, min(by[i].posting for i in g.members), abs(want), hit is not None))
    return out


def propose(V, B, limits, words=()):
    """Tries each way a provider could pay, and returns the one the statement confirms best. It stays a draft until a person approves it."""
    V, lines = [v for v in V if v.posting], defaultdict(list)
    known = {n for v in V for n in (v.terminal.upper().lstrip("0"), v.merchant.upper().lstrip("0"), v.batch.upper().lstrip("0")) if len(n) >= 4}
    begin = starts(known)
    for b in B:
        if said(words, b.text) if words else CARD_WORDS.search(b.text) or any(w.upper().lstrip("0") in known for w in re.findall(r"\w*\d\w*", b.text)) or any(m[0].lstrip("0") in known for m in GLUED.findall(b.text.upper())) or halves(b.text, known, begin):
            lines[b.currency, b.minor].append((b.id, b.date))
    if not V or not lines:
        return None
    weight, sums = defaultdict(int), {}
    for v in V:  # each way of paying is tried on the sums, not on every sale again
        weight[v.scheme] += abs(v.minor)
        k = v.posting, v.provider, v.entity, v.currency, v.terminal, v.batch, v.merchant, v.scheme
        if k not in sums:
            sums[k] = replace(v)
        else:
            s = sums[k]
            s.minor, s.fee, s.vat = s.minor + v.minor, s.fee + v.fee, s.vat + v.vat
    V = list(sums.values())
    long = {v.batch.upper().lstrip("0") for v in V if len(v.batch.lstrip("0")) >= 12}
    begin = starts(long)
    told = {n for b in B for n in ({w.upper().lstrip("0") for w in re.findall(r"\w*\d\w*", b.text)} & long) | halves(b.text, long, begin)} if long else set()
    named = len(told) >= 0.8 * len(long) and bool(long) and sum(abs(v.minor) for v in V if v.batch.upper().lstrip("0") in long) >= 0.8 * sum(weight.values())
    if named:  # the statement writes the payment number of the provider: no other way of paying needs to be tried
        fits = [(sum(ok for *_, ok in done) / len(done), basis) for basis in ("net", "gross") for done in [confirmed(V, B, {"keys": ["batch"], "basis": basis, "schedule": "day"}, limits)] if done]
        if fits and max(fits)[0] >= 0.5:
            return {"rule": {"keys": ["batch"], "basis": max(fits)[1], "schedule": "day"}, "score": round(max(fits)[0], 4)}

    def attempt(vs, schedules):
        best, days = None, [d for v in lines.values() for _, d in v]
        first, last = min(days), max(days)
        for s in schedules:
            for keys in KEYS:
                if any(not any(getattr(v, k) for v in vs) for k in keys):
                    continue
                for basis in ("gross", "net"):
                    gs = [g for g in group(vs, {"keys": keys, "basis": basis, "schedule": s}, False) if first - timedelta(days=limits.bank_after) <= g.due <= last]
                    taken, got, all_, n = set(), 0, 0, 0
                    for g in gs:
                        want, tol = (g.gross, 0) if basis == "gross" else (g.net, limits.net_minor)
                        hit = next((i for off in sorted(range(-tol, tol + 1), key=abs) for i, d in lines.get((g.currency, want + off), ()) if i not in taken and -limits.bank_before <= (d - g.due).days <= limits.bank_after), None)
                        if hit is None and g.due < first:
                            continue  # it may have been paid before the statement starts
                        n, all_ = n + 1, all_ + abs(want)
                        if hit is not None:
                            taken.add(hit)
                            got += abs(want)
                    if n:
                        score = round(0.5 * len(taken) / n + 0.5 * (got / all_ if all_ else 0), 4)
                        rank = (round(score, 2), -n, basis == "gross")
                        if best is None or rank > best[0]:
                            best = (rank, score, {"keys": list(keys), "basis": basis, "schedule": s}, got)
        return best

    def fit(vs):
        b = attempt(vs, ["day"])
        if b and b[1] < 0.9:  # longer periods only when daily does not explain the statement, and clearly better
            w = attempt(vs, SCHEDULES[1:])
            if w and w[1] > max(b[1] + 0.1, 0.5) and w[3] >= b[3]:  # a longer period that explains less of the statement only looks better
                return w
        return b
    whole = fit(V)
    if not whole:
        return None
    rule, score = whole[2], whole[1]
    by = defaultdict(list)
    for v in V:
        by[v.scheme].append(v)
    if len(by) > 1 and score < 0.97:  # some banks settle each card in its own way
        parts = {k: fit(vs) for k, vs in by.items()}
        if all(parts.values()):
            split = sum(parts[k][1] * weight[k] for k in by) / (sum(weight.values()) or 1)
            if split > score + 0.02:
                rule, score = {**whole[2], "cards": {k: p[2] for k, p in sorted(parts.items())}}, split
    return {"rule": rule, "score": round(score, 4)}


# ------------------------------------------------------------ step 3
def business_days(a, b, limits):
    """Working days after a, up to and including b."""
    n = 0
    while a < b:
        a += timedelta(days=1)
        n += a.isoweekday() not in limits.weekend and a.isoformat() not in limits.holidays
    return n


class Line:
    """A bank line and what its words say."""
    __slots__ = ("b", "terminals", "batches", "merchants", "schemes", "card", "kind", "named", "says", "glued", "day", "sure")

    def __init__(self, b, known, names=(), begin=()):
        self.b, self.glued, self.day = b, None, ""
        plain = re.sub(r"\d+(?:[./:]\d+)+", " ", b.text)  # amounts, dates and times are not numbers of anything
        words = {w.upper().lstrip("0") for w in re.findall(r"\w*\d\w*", plain)}
        said_t, said_b = ({w.upper().lstrip("0") for w in rx.findall(plain)} for rx in (TERMINAL, BATCH))
        self.terminals = (words & known[0]) | said_t
        for number, letters, day in GLUED.findall(b.text.upper()):
            if number.lstrip("0") in known[0]:
                self.terminals = self.terminals | {number.lstrip("0")}
                words = words - {f"{number}{letters}{day}".lstrip("0")}
                self.glued, self.day = LETTERS.get(letters), day
        self.merchants = words & known[2]
        self.batches = (({w for w in words if len(w) >= 4} & known[1]) | halves(b.text, known[1], begin) | said_b) - self.terminals - self.merchants
        self.named = [n for n, s in (("terminal", said_t), ("batch", said_b)) if s]
        self.schemes = {k for k, rx in SCHEMES.items() if re.search(rx, b.text, re.I)} | ({self.glued} if self.glued else set())
        self.says = said(names, b.text) if names else frozenset()
        self.card = bool(self.says or CARD_WORDS.search(b.text))
        self.sure = bool(self.says or (SURE_WORDS.search(b.text) or b.minor < 0 and self.card) and not OTHER_MONEY.search(b.text) and not (b.minor > 0 and GIVEN_BACK.search(b.text)))  # may a deposit be called final with these words alone?
        self.kind = " ".join([w for w in re.split(r"[\s,:|/()#]+", b.text.upper()) if w and not re.search(r"\d", w)][:4])

    def proof(self, g):
        """0 = no number of this settlement is quoted. A clash means the line quotes another one's number."""
        if g.account and self.b.account and g.account != self.b.account:
            return -1
        if (g.says or self.says) and not g.says & self.says:
            return -1  # the line names another provider, or does not name this one
        for mine, its in ((g.terminals, self.terminals), (g.batches, self.batches), (g.merchants, self.merchants)):
            if mine and its and not mine & its:
                return -1
        if g.scheme and self.schemes and g.scheme not in self.schemes:
            return -1
        return 2 * bool(g.terminals & self.terminals or g.merchants & self.merchants) + bool(g.batches & self.batches)


class Deposits:
    def __init__(self, G, B, limits, out, as_of, late=None):
        strip = lambda s: frozenset(x.upper().lstrip("0") for x in s)
        for g in G:
            g.terminals, g.batches, g.merchants = strip(g.terminals), strip(g.batches), strip(g.merchants)
        known = [set().union(*(getattr(g, a) for g in G)) if G else set() for a in ("terminals", "batches", "merchants")]
        self.G, self.L, self.out = G, limits, out
        words = frozenset().union(*(g.says for g in G))
        begin = starts(known[1])
        self.lines = [Line(b, known, words, begin) for b in B]
        self.known, self.words, self.late = known, words, late
        self.used, self.done, self.linked = set(), {}, {}   # bank lines used; settlement -> amount received; id -> (finding, class)
        self.edges = set()                                  # days on which the provider also paid sales that its file does not hold
        self.left = {}                                      # bank line -> amount still open after a part was used
        self.as_of, self.first = as_of or max((b.date for b in B), default=None), min((b.date for b in B), default=None)
        self.by = defaultdict(list)
        for x in self.lines:
            self.by[x.b.entity, x.b.currency, x.b.date].append(x)

    def around(self, g, after):
        """Free lines of the same company and currency, near the due date."""
        for n in range(-self.L.bank_before, after + 1):
            for x in self.by.get((g.entity, g.currency, g.due + timedelta(days=n)), ()):
                if x.b.id not in self.used:
                    yield x

    def open_groups(self):
        return [g for g in self.G if g.id not in self.done and g.id not in self.linked]

    def book(self, g, xs, rule, kind, final, why, part="net", minor=None, left=None):
        got = sum(x.b.minor for x in xs)
        left = left or [(g.id, part, minor if minor is not None else getattr(g, part))]
        self.used.update(x.b.id for x in xs)
        for i, _, a in left:
            self.done[i] = self.done.get(i, 0) + a
        self.out.matches.append(Match(3, rule, kind, left, [(x.b.id, "", x.b.minor) for x in xs], final, why, got - sum(a for *_, a in left), (min(x.b.date for x in xs) - g.due).days))

    def pair_up(self, choices):
        """choices: (rank, settlement, line, ...). Keeps a pair only when each is the single best of the other. Repeats until nothing changes."""
        out = []
        while choices:
            bg, bx = {}, {}
            for c in choices:
                for best, k in ((bg, c[1].id), (bx, c[2].b.id)):
                    if k not in best or c[0] < best[k][0]:
                        best[k] = [c[0], c, 1]
                    elif c[0] == best[k][0] and best[k][1] is not c:
                        best[k][2] += 1
            sure = [c for c in choices if bg[c[1].id][1] is c and bg[c[1].id][2] == 1 and bx[c[2].b.id][1] is c and bx[c[2].b.id][2] == 1]
            if not sure:
                break
            out += sure
            g, x = {c[1].id for c in sure}, {c[2].b.id for c in sure}
            choices = [c for c in choices if c[1].id not in g and c[2].b.id not in x]
        return out, choices

    @staticmethod
    def doubt(choices, sure, quoted):
        """The pairs that could also have been made with something that stayed alone: another settlement of the same total, or another bank line.
        When each of them found its own partner, nothing is left to doubt. A line that quotes the number of its settlement is only doubted for another settlement of that number."""
        by_g, by_x, mate = defaultdict(list), defaultdict(list), {}
        for c in choices:
            by_g[c[1].id].append(c)
            by_x[c[2].b.id].append(c)
        for c in sure:
            mate["g", c[1].id] = mate["x", c[2].b.id] = c
        strong = lambda c: c[0][:3]  # the numbers quoted, the amount and the words; the days between them prove nothing
        out, todo = set(), [("g", i) for i in by_g if ("g", i) not in mate] + [("x", i) for i in by_x if ("x", i) not in mate and not quoted]
        while todo:
            side, i = todo.pop()
            for c in by_g[i] if side == "g" else by_x[i]:
                m = mate.get(("x", c[2].b.id) if side == "g" else ("g", c[1].id))
                if m and m is not c and strong(c) <= strong(m) and m[2].b.id not in out:
                    out.add(m[2].b.id)
                    todo.append(("g", m[1].id) if side == "g" else ("x", m[2].b.id))
        return out

    def targets(self, g, quoted=False):
        """The totals this settlement could be paid as: after fees, or before fees when the fees are charged on another line."""
        if g.basis != "gross" or not g.fee + g.vat:
            yield "net", g.net, rounding(g, self.L) if quoted else self.L.net_minor if g.members else 0
        if g.basis != "net" and g.fee + g.vat:
            yield "gross", g.gross, 0

    def run(self):
        self.exact(True)
        self.carried(True)
        self.shared_number()
        seen = {x.kind for x in self.lines if x.b.id in self.used and x.kind}
        for x in self.lines:  # the wording of proved deposits shows which other lines are card money
            x.card, x.sure = x.card or x.kind in seen, x.sure or x.kind in seen
        self.exact(False)
        self.carried(False)
        self.amounts_only()
        self.close_amount()
        self.close()

    def reason(self, g, xs, quoted, unsure):
        """(may it be final?, the sentence that says why)"""
        if unsure:
            return False, ("The bank line quotes its number, but another settlement of that number has the same total: a person decides." if quoted else "Another settlement or bank line with the same total fits as well: a person decides.")
        if quoted:
            return True, "The bank line quotes its number."
        if g.approved is False:
            return False, "The way this provider pays is not approved yet."
        if not all(x.sure for x in xs):
            return False, "The words of the bank line do not prove that it is a card deposit: a person decides."
        return True, "No other settlement or bank line with this total is left."

    def exact(self, quoted):
        choices = []
        for g in self.open_groups():
            for x in self.around(g, self.L.quoted_after if quoted else self.L.bank_after):
                p = x.proof(g)
                if p < 0 or (p > 0) != quoted or not (p or x.card):
                    continue
                for part, want, tol in self.targets(g, quoted):
                    off = abs(x.b.minor - want)
                    if off <= tol:
                        choices.append(((-p, off, not (quoted or x.sure), abs((x.b.date - g.due).days)), g, x, part))
                        break
        sure, tied = self.pair_up(choices)
        unsure = self.doubt(choices, sure, quoted)
        for (p, off, *_), g, x, part in sorted(sure, key=lambda c: (c[1].due, c[1].label)):
            xs, left, charges = [x], None, g.fee + g.vat
            if part == "gross":
                fees = self.charges(g, charges, quoted, [x])
                xs, left = xs + fees, [(g.id, "gross", g.gross)] + ([(g.id, "charges", -charges)] if fees else [])
            rule = "R4" if len(xs) > 1 or (not quoted and g.approved is not None) else "R3"
            reason = self.reason(g, xs, quoted, x.b.id in unsure)
            near = f"{(x.b.date - g.due).days} days after the due date" if x.b.date != g.due else "on the due date"
            why = f"{g.label} equals {x.b.label}: {money(x.b.minor, g.currency)}, {'before' if part == 'gross' else 'after'} fees, {near}. " + reason[1]
            if off:
                why += f" The difference of {money(off, g.currency)} is within the rounding limit."
            if len(xs) > 1:
                why += f" The fee and its VAT, {money(charges, g.currency)}, are on another line."
            self.book(g, xs, rule, "one to many" if len(xs) > 1 else "one to one", reason[0], why, left=left, part=part)
        if not quoted:
            seen = defaultdict(set)
            for _, g, x, _ in tied:
                seen[x.b.id].add(g.id)
            for x in self.lines:
                if x.b.id in seen and x.b.id not in self.linked:
                    gs = [g for g in self.G if g.id in seen[x.b.id]]
                    others = [y for y in self.lines if seen.get(y.b.id, set()) & seen[x.b.id]]
                    f = self.out.find(3, "choose", f"{x.b.label if len(others) == 1 else f'{len(others)} bank lines'} and {len(gs)} settlements have the same total: a person decides")
                    for i in [*(g.id for g in gs), *(y.b.id for y in others)]:
                        self.linked.setdefault(i, (f, UNRESOLVED))

    def carried(self, quoted):
        """A day with more refunds than sales is usually not taken by the bank: the provider keeps it back from the next deposits of the same kind."""
        chains, choices = defaultdict(list), []
        for g in self.G:
            if g.id not in self.done and g.id not in self.linked:
                kind = [k for k in g.key.split("|")[1:] if not k.startswith("batch=")] or sorted(g.terminals or g.merchants)
                chains[g.entity, str(g.provider), g.currency, g.account, g.basis, *kind].append(g)
        for gs in chains.values():
            for part, want in (("net", lambda g: g.net),) * (gs[0].basis != "gross") + (("gross", lambda g: g.gross),) * (gs[0].basis != "net"):
                held, owed = [], 0
                for g in gs:
                    if not held and want(g) >= 0:
                        continue
                    held.append(g)
                    owed += want(g)
                    if owed <= 0:
                        continue
                    for x in self.around(g, self.L.quoted_after if quoted else self.L.bank_after) if (g.due - held[0].due).days <= CARRY else ():
                        p = x.proof(g)
                        if p >= 0 and (p > 0) == quoted and (p or x.card) and abs(x.b.minor - owed) <= (self.L.net_minor if part == "net" and g.members else 0):
                            choices.append(((-p, abs(x.b.minor - owed), not (quoted or x.sure), abs((x.b.date - g.due).days)), g, x, part, held))
                    held, owed = [], 0
        sure = self.pair_up(choices)[0]
        unsure = self.doubt(choices, sure, quoted)
        for _, g, x, part, held in sorted(sure, key=lambda c: (c[1].due, c[1].label)):
            if any(h.id in self.done for h in held):
                continue
            minus = [h for h in held if getattr(h, part) < 0]
            fees = self.charges(g, sum(h.fee + h.vat for h in held), quoted, [x]) if part == "gross" and any(h.fee + h.vat for h in held) else []
            left = [(h.id, part, getattr(h, part)) for h in held if getattr(h, part)] + [(h.id, "charges", -h.fee - h.vat) for h in held if fees and h.fee + h.vat]
            why = f"{x.b.label} pays {g.label} after taking back {', '.join(h.label for h in minus)}, where the refunds were larger than the sales: {money(x.b.minor, g.currency)}. "
            final, said = self.reason(g, [x, *fees], quoted, x.b.id in unsure)
            self.book(g, [x, *fees], "R4", "many to one", final, why + said, left=left)

    def charges(self, g, want, quoted, credits=()):
        """The debit lines that take the fee and the VAT of this settlement."""
        c = [x for x in self.around(g, self.L.quoted_after if quoted else self.L.bank_after) if x.b.minor < 0 and (x.proof(g) > 0 if quoted else x.proof(g) == 0 and x.card)]
        beside = set().union(*(x.batches for x in credits)) if credits else set()
        days = {x.day for x in credits if x.day}
        c = [x for x in c if x.day in days] or c
        c = [x for x in c if x.batches & beside] or c  # a fee line often carries the number of its own credit
        c = c[:MAX_GROUP]
        fits = [list(s) for n in (1, 2) for s in combinations(c, n) if abs(sum(x.b.minor for x in s) + want) <= (self.L.net_minor if g.members else 0)]
        best = lambda s: (abs(sum(x.b.minor for x in s) + want), len(s), sum(abs((x.b.date - g.due).days) for x in s))  # a VAT line of two cents still belongs to its fee
        fits.sort(key=best)
        return fits[0] if fits and (len(fits) == 1 or best(fits[0]) < best(fits[1])) else []

    def shared_number(self):
        """Several credits, a part, or a wrong amount, proved by the batch or terminal number in the bank text."""
        mine = defaultdict(list)
        for x in self.lines:
            if x.b.id in self.used:
                continue
            c = sorted(((-p, abs((x.b.date - g.due).days)), n) for n, g in enumerate(self.G) if g.id not in self.done and g.entity == x.b.entity and g.currency == x.b.currency and -self.L.bank_before <= (x.b.date - g.due).days <= self.L.quoted_after and (p := x.proof(g)) > 0)
            if c and (len(c) == 1 or c[0][0] < c[1][0]):
                mine[c[0][1]].append(x)
        more, parts = [], []
        for n, xs in sorted(mine.items()):
            g = self.G[n]
            for day in sorted({x.day for x in xs}) if len({x.day for x in xs}) > 1 else ():  # lines that write their own day are not mixed with another day
                some = [x for x in xs if x.day == day]
                if day and abs(sum(x.b.minor for x in some) - g.net) <= rounding(g, self.L):
                    xs = some
                    break
            got = sum(x.b.minor for x in xs)
            tol, cur = rounding(g, self.L), g.currency
            said = f"{'The bank line quotes' if len(xs) == 1 else f'{len(xs)} bank lines quote'} the number of {g.label}"
            if abs(got - g.net) <= tol:
                self.book(g, xs, "R5", "one to many", True, f"{said}, and together they equal it: {money(got, cur)}." + (f" The difference of {money(abs(got - g.net), cur)} is within the rounding limit." if got != g.net else ""))
            elif got < 0 < g.net and abs(got + g.fee + g.vat) <= tol:
                late = self.as_of and business_days(g.due, self.as_of, g.rest or self.L) > self.L.overdue_days
                f = self.out.find(3, "fee_only", f"The fee of {g.label} was taken, but its deposit of {money(g.gross, cur)} was not found")
                self.linked[g.id] = (f, LEAKAGE if late else TIMING)
                self.linked.update((x.b.id, (f, UNRESOLVED)) for x in xs)
            elif 0 < got < g.net and all(x.b.minor > 0 for x in xs):
                gap = g.net - got
                self.book(g, xs, "R5", "partial", True, f"{said}. They pay {money(got, cur)} of {money(g.net, cur)}.", minor=got)
                parts.append((g, gap))
            elif got > g.net > 0 and all(x.b.minor > 0 for x in xs):
                over = got - g.net
                last = max(xs, key=lambda x: (x.b.minor, str(x.b.id)))
                if last.b.minor > over:
                    self.book(g, xs, "R5", "over", True, f"{said}. They pay {money(over, cur)} more than {money(g.net, cur)}.")
                    m = self.out.matches[-1]
                    m.right = [(i, p, a - over if i == last.b.id else a) for i, p, a in m.right]
                    m.difference = 0
                    self.left[last.b.id] = over
                    more.append((g, last.b, over))
        self.much_later(parts)
        for g, gap in parts:
            if self.done[g.id] == g.net:
                continue
            if gap * 100 <= g.net * self.L.short_percent:
                self.linked[g.id] = (self.out.find(3, "short", f"{g.label} was paid {money(gap, g.currency)} short"), UNRESOLVED)
            else:
                self.linked[g.id] = (self.out.find(3, "part", f"{money(gap, g.currency)} of {g.label} is outstanding"), None)
        due = Counter(g.due for g in self.G if g.cut)
        some = Counter(g.due for g, *_ in more if g.cut)
        self.edges = {d for d, n in some.items() if n >= 3 and 2 * n >= due[d]}  # one payment too large is a difference; most payments of the first or the last day too large means that the file starts or stops in the middle of them
        for g, b, over in more:
            self.linked[b.id] = (self.out.find(3, "card_file_ends", f"{b.label} also pays {money(over, g.currency)} for sales of days that the card file does not hold"), NO_FILE) if g.cut and g.due in self.edges else (self.out.find(3, "over", f"{g.label} was paid {money(over, g.currency)} too much"), UNRESOLVED)

    def much_later(self, parts):
        """Money that came after the usual days, however late. Only when the bank line quotes the batch number, the amount is exactly what is missing, and nothing else fits."""
        waiting = [(g, gap, []) for g, gap in parts] + [(g, None, []) for g in self.open_groups() if g.net > 0 and g.batches]
        waiting = [w for w in waiting if w[0].batches]
        free = [x for x in self.lines if x.b.id not in self.used and x.b.minor > 0]
        old, more = self.late.find([g for g, *_ in waiting], free, self.known, self.L) if self.late else ([], [])
        before = [set(), {b for g, *_ in old for b in g.batches}, set()]
        sides = [(waiting, [*free, *(Line(b, self.known, self.words, starts(self.known[1])) for b in more)]), (old, [Line(x.b, before, (), starts(before[1])) for x in free if not x.b.margin] if old else [])]
        busy = {x.b.id for x in free for g in self.G if g.batches & x.batches and g.entity == x.b.entity and g.currency == x.b.currency and -self.L.bank_before <= (x.b.date - g.due).days <= self.L.quoted_after}  # it quotes a deposit of its own days
        fits, times = [], Counter()
        for deposits, lines in sides:
            by = defaultdict(list)
            for x in lines:
                for b in x.batches if x.b.id not in busy else ():
                    by[b].append(x)
            for g, gap, had in deposits:
                xs = list({x.b.id: x for b in sorted(g.batches) for x in by.get(b, ()) if x.b.currency == g.currency and x.b.entity == g.entity and (x.b.date - g.due).days > self.L.quoted_after and x.proof(g) > 0}.values())
                if not xs:
                    continue
                here = []
                for part, want in [("net", gap)] if gap is not None else [(p, w) for p, w, _ in self.targets(g, True)]:
                    here += [(g, part, [x], had) for x in xs if x.b.minor == want]
                    if len(xs) > 1 and sum(x.b.minor for x in xs) == want:
                        here.append((g, part, xs, had))
                fits += here
                times.update([("g", g.id)] * len(here))
                times.update(("x", x.b.id) for f in here for x in f[2])
        for g, part, xs, had in fits:
            if times["g", g.id] > 1 or any(times["x", x.b.id] > 1 for x in xs) or any(b.id in self.used for b, _ in had or ()):
                continue  # two answers, or an earlier part is for something else now: a person decides
            days, cur = (max(x.b.date for x in xs) - g.due).days, g.currency
            m = next((m for m in self.out.matches if m.step == 3 and m.left[0][0] == g.id), None) if self.done.get(g.id) else None
            right = [*(m.right if m else [(b.id, "", a) for b, a in had]), *((x.b.id, "", x.b.minor) for x in xs)]
            why = f"{'The bank line quotes' if len(right) == 1 else f'{len(right)} bank lines quote'} the number of {g.label}, and {'it equals' if len(right) == 1 else 'together they equal'} it: {money(getattr(g, part), cur)}. " + (f"The last {money(sum(x.b.minor for x in xs), cur)} came" if len(right) > len(xs) else "It came") + f" {days} days after the due date."
            if m:
                self.out.matches.remove(m)
            self.out.matches.append(Match(3, "R5", "one to many" if len(right) > 1 else "one to one", [(g.id, part, getattr(g, part))], right, True, why, 0, days))
            self.used.update(i for i, *_ in right)
            self.done[g.id] = getattr(g, part)
            if self.late:
                here = {x.b.id for x in self.lines}
                self.late.B += [b for b in (*(b for b, _ in had), *(x.b for x in xs)) if b.id not in here]
                self.late.G += [g] if any(g is o for o, *_ in old) else []

    def amounts_only(self):
        """Several days in one credit, or one day in several credits, with no number to prove it. Only ever a suggestion."""
        tol = lambda gs: self.L.net_minor if any(g.members for g in gs) else 0
        want = lambda g: g.gross if g.basis == "gross" else g.net
        for x in self.lines:
            if x.b.id in self.used or x.b.id in self.linked or not x.card or x.b.minor <= 0:
                continue
            near = [g for g in self.open_groups() if g.entity == x.b.entity and g.currency == x.b.currency and x.proof(g) == 0 and -self.L.bank_before <= (x.b.date - g.due).days <= self.L.bank_after and want(g) > 0]
            if not 2 <= len(near) <= MAX_GROUP:
                continue
            fits = [s for n in range(2, MAX_PARTS + 1) for s in combinations(near, n) if abs(sum(map(want, s)) - x.b.minor) <= tol(s)]
            if len(fits) == 1:
                s = fits[0]
                part = lambda g: "gross" if g.basis == "gross" else "net"
                self.book(s[0], [x], "R6", "many to one", False, f"{len(s)} settlements add up to {x.b.label}. Only the amounts say so.", left=[(g.id, part(g), want(g)) for g in s])
            elif fits:
                f = self.out.find(3, "choose", f"{x.b.label} fits more than one group of settlements")
                for i in [x.b.id, *{g.id for s in fits for g in s}]:
                    self.linked[i] = (f, UNRESOLVED)
        for g in self.open_groups():
            near = [x for x in self.around(g, self.L.bank_after) if x.card and x.b.minor > 0 and x.b.id not in self.linked and x.proof(g) == 0]
            if want(g) <= 0 or not 2 <= len(near) <= MAX_GROUP:
                continue
            fits = [s for n in range(2, MAX_PARTS + 1) for s in combinations(near, n) if len({x.b.date for x in s}) == 1 and abs(sum(x.b.minor for x in s) - want(g)) <= tol([g])]
            if len(fits) == 1:
                xs, left = list(fits[0]), None
                if g.basis == "gross" and (fees := self.charges(g, g.fee + g.vat, False, xs)):
                    xs, left = xs + fees, [(g.id, "gross", g.gross), (g.id, "charges", -g.fee - g.vat)]
                self.book(g, xs, "R6", "one to many", False, f"{len(xs)} bank lines add up to {g.label}. Only the amounts say so.", left=left, part="gross" if g.basis == "gross" else "net")

    def close_amount(self):
        """One settlement and one credit that are close but not equal are shown together. Nothing is matched."""
        choices = []
        for g in self.open_groups():
            want = g.gross if g.basis == "gross" else g.net
            for x in self.around(g, self.L.bank_after):
                gap = abs(x.b.minor - want)
                if x.card and x.b.id not in self.linked and x.proof(g) == 0 and x.b.minor * want > 0 and gap * 100 <= abs(want) * self.L.short_percent:
                    choices.append(((gap, abs((x.b.date - g.due).days)), g, x))
        for _, g, x in self.pair_up(choices)[0]:
            f = self.out.find(3, "close", f"{g.label} and {x.b.label} are close, but differ by {money(abs(x.b.minor - (g.gross if g.basis == 'gross' else g.net)), g.currency)}")
            self.linked[g.id] = self.linked[x.b.id] = (f, UNRESOLVED)

    def close(self):
        for g in self.G:
            rest = g.net - self.done.get(g.id, 0)
            if not rest or g.margin:
                continue
            f, cls = self.linked.get(g.id, (None, None))
            if g.id in self.done and f is None:
                f, cls = self.out.find(3, "fee_line", f"The fee of {g.label} ({money(-rest, g.currency)}) was not found on the statement"), UNRESOLVED
            if cls is None:
                late = self.as_of and business_days(g.due, self.as_of, g.rest or self.L) > self.L.overdue_days
                sure = g.approved is not False or g.id in self.done  # a part of it came, so it is real
                cls = (LEAKAGE if sure and rest > 0 else UNRESOLVED) if late else TIMING  # nothing is called lost by a rule that nobody approved
                if self.first and g.due < self.first:
                    cls, f = NO_FILE, self.out.find(3, "not_covered", f"The statement does not cover {g.label}")
                elif late and f is None:
                    since = f"{g.due.day} {g.due:%B}"
                    f = self.out.find(3, "overdue", f"{g.label} is overdue since {since}") if rest > 0 and sure else self.out.find(3, "owed", f"{g.label} had more refunds than sales. The provider has not taken this money yet") if rest < 0 else self.out.find(3, "not_seen", f"{g.label} was expected on {since} and was not found on the statement. How this provider pays is not approved yet, so it may be part of another deposit")
            self.out.open.append(Open(3, "settlement", g.id, rest, cls, f))
        due = [g.due for g in self.G]
        paid = {x.kind for x in self.lines if x.b.id in self.used and x.kind}
        for x in self.lines:
            b = x.b
            if b.margin or (b.id in self.used and b.id not in self.left):
                continue
            f, cls = self.linked.get(b.id, (None, UNRESOLVED))
            if f is None:
                mine = x.terminals or x.kind in paid
                if not x.card and not x.named:
                    cls = NOT_CARD
                elif mine and due and (b.date in self.edges or not min(due) <= b.date <= max(due)):  # the two files do not cover the same days: that is no difference
                    f, cls = self.out.find(3, "card_file_ends", f"{b.label} is for days that the card file does not hold: it goes from {min(due)} to {max(due)}"), NO_FILE
                elif x.named:
                    f = self.out.find(3, "no_file", f"{b.label} names a {' and '.join(x.named)} with no settlement file" if not any(x.proof(g) > 0 for g in self.G) else f"{b.label} quotes a known number, but no open settlement fits it")
                else:
                    f = self.out.find(3, "no_detail", f"{b.label} is a card {'deposit' if b.minor > 0 else 'charge'} without provider detail")
            self.out.open.append(Open(3, "bank", b.id, self.left.get(b.id, b.minor), cls, f))


def match_deposits(G, B, limits, out, as_of=None, late=None):
    Deposits(sorted(G, key=lambda g: (g.due, len(str(g.id)), str(g.id))), sorted(B, key=lambda b: (b.date, str(b.id).zfill(20))), limits, out, as_of, late).run()
    return out
