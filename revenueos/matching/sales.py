"""Step 1: every POS sale against every provider record. A pair is final only when nothing else fits."""
from collections import defaultdict
from datetime import time, timedelta

from .model import LEAKAGE, NO_FILE, NOT_CARD, TIMING, UNRESOLVED, Match, Open, money


def _gap(a, b):
    """Minutes apart, or whole days when one of the two has no time."""
    if a.time and b.time:
        return abs((a.date - b.date).days * 1440 + (a.time.hour - b.time.hour) * 60 + a.time.minute - b.time.minute + (a.time.second - b.time.second) / 60)
    return abs((a.date - b.date).days) * 1440


def _names(items):
    l = [x.label for x in items]
    return l[0] if len(l) == 1 else f"{', '.join(l[:-1])} and {l[-1]}"


def _nearest(x, others):
    """The one other record strictly nearest in time, or None when two are equally near."""
    d = sorted(((_gap(x, y), i) for i, y in enumerate(others)))
    return others[d[0][1]] if d and (len(d) == 1 or d[0][0] < d[1][0]) else None


class Sales:
    def __init__(self, P, V, limits, out):
        self.P, self.V, self.L, self.out = P, V, limits, out
        self.used, self.linked = set(), {}
        self.terminals = {p.terminal for p in P} & {v.terminal for v in V} - {""}  # codes both sides use
        self.auths = True       # the authorisation codes of the two sides are the same kind of code
        self.places = True      # the branches of the two sides are written in a way that can be compared

    def near(self, a, b):
        return abs((a.date - b.date).days) <= self.L.sale_days

    def clash(self, p, v):
        """Something both sides know, and disagree about."""
        return bool(self.auths and p.auth and v.auth and p.auth != v.auth) or (p.terminal != v.terminal and p.terminal in self.terminals and v.terminal in self.terminals)

    def elsewhere(self, p, v):
        """A sale of one branch and a payment in another one. The same machine or the same authorisation code proves more than the name of a branch."""
        return bool(self.places and p.branch and v.branch and p.branch != v.branch and not (p.terminal and p.terminal == v.terminal) and not (self.auths and p.auth and p.auth == v.auth))

    def book(self, rule, a, b, kind="one to one", final=True, why=""):
        self.used.update((("p", x.id) for x in a) if kind != "reversal" or not b else ())
        self.used.update(("v", x.id) for x in b)
        days = (b[0].date - a[0].date).days if a and b else 0
        self.out.matches.append(Match(1, rule, kind, [(x.id, "", x.minor) for x in a], [(x.id, "", x.minor) for x in b], final, why, 0, days))

    def free(self, side, items):
        return [x for x in items if (side, x.id) not in self.used]

    def link(self, finding, cls=UNRESOLVED, p=(), v=()):
        for side, xs in (("p", p), ("v", v)):
            for x in xs:
                self.linked.setdefault((side, x.id), (finding, cls))

    def loose(self, side, items):
        return [x for x in items if (side, x.id) not in self.used and (side, x.id) not in self.linked]

    def run(self):
        P, V = [p for p in self.P if p.card], [v for v in self.V if v.kind != "chargeback"]
        usable = lambda x: len(x.ref) >= 4   # "1" or "12" is a filler, not a reference
        key = lambda x: (x.entity, x.currency, x.ref, x.minor)
        vs, groups = defaultdict(list), defaultdict(list)
        for v in V:
            if usable(v):
                vs[key(v)].append(v)
        for p in P:
            if usable(p):
                groups[key(p)].append(p)
        same = [(ps, vs[k]) for k, ps in groups.items() if k in vs]
        both = [ps[0].auth == qs[0].auth for ps, qs in same if len(ps) == len(qs) == 1 and ps[0].auth and qs[0].auth]
        self.auths = any(both) or len(both) < 20  # never equal in many pairs: one of the files writes something else in that column
        here = [ps[0].branch == qs[0].branch for ps, qs in same if len(ps) == len(qs) == 1 and ps[0].branch and qs[0].branch]
        self.places = len(here) < 20 or sum(here) >= 0.5 * len(here)  # when most pairs disagree, the machines stand under the wrong branches in Setup
        for ps, qs in same:
            self.same_reference(ps, qs)
        self.reversals("p", P)
        self.reversals("v", V)
        for ps, qs in same:
            self.leftovers(ps, qs)
        self.different(P, V, usable)
        self.no_reference(P, V, usable)
        self.close()

    def same_reference(self, ps, qs):
        first = True
        if len(ps) * len(qs) > 10_000:
            return  # a filler used thousands of times: leave it to a person
        while True:
            ps, qs = self.free("p", ps), self.free("v", qs)
            to = {p.id: [v for v in qs if self.near(p, v)] for p in ps}
            back = {v.id: [p for p in ps if self.near(p, v)] for v in qs}
            hits = [(p, to[p.id][0]) for p in ps if len(to[p.id]) == 1 and len(back[to[p.id][0].id]) == 1]
            if hits:
                for p, v in hits:
                    if first and (self.clash(p, v) or self.elsewhere(p, v)):
                        what = [w for w, a, b in (("authorisation code", p.auth, v.auth), ("terminal", p.terminal, v.terminal)) if a and b and a != b and (w == "terminal" and self.clash(p, v) or w != "terminal" and self.auths)] + ["branch"] * self.elsewhere(p, v)
                        self.book("R1", [p], [v], final=False, why=f"The same reference {p.ref} and amount, but another {' and another '.join(what)}: a person decides.")
                    elif first:
                        self.book("R1", [p], [v], why=f"The same reference {p.ref}, amount and currency, {abs((v.date - p.date).days)} days apart. Nothing else fits.")
                    elif not self.clash(p, v) and not self.elsewhere(p, v):
                        self.book("R2", [p], [v], why=f"The same reference {p.ref} and amount. The other records with this reference were matched first.")
            else:
                hits = self.tell_apart(ps, to, back)
                if not hits:
                    return
            if not first and all(("p", p.id) not in self.used for p, _ in hits):
                return
            first = False

    def tell_apart(self, ps, to, back):
        for what, f in (("terminal", lambda x: x.terminal), ("authorisation code", lambda x: x.auth), ("terminal and authorisation code", lambda x: x.terminal and x.auth and (x.terminal, x.auth)), ("branch", lambda x: self.places and x.branch)):
            hits = []
            for p in ps:
                a = [v for v in to[p.id] if f(p) and f(p) == f(v)]
                if len(a) == 1 and sum(f(q) == f(p) for q in back[a[0].id]) == 1 and not self.clash(p, a[0]) and not self.elsewhere(p, a[0]):
                    hits.append((p, a[0]))
            for p, v in hits:
                self.book("R2", [p], [v], why=f"The reference {p.ref} is repeated. Only these two have the same {what}.")
            if hits:
                return hits
        hits = []
        for p in ps:
            v = _nearest(p, to[p.id])
            if v and _nearest(v, back[v.id]) is p and _gap(p, v) <= max(self.L.sale_minutes, 0 if p.time and v.time else 1440 * self.L.sale_days) and not self.clash(p, v) and not self.elsewhere(p, v):
                hits.append((p, v))
        for p, v in hits:
            self.book("R2", [p], [v], why=f"The reference {p.ref} is repeated. These two are the closest in time.")
        return hits

    def reversals(self, side, items):
        """A sale and its cancellation that both stayed in one source close each other."""
        by = defaultdict(lambda: ([], []))
        for x in self.free(side, items):
            by[x.entity, x.currency, abs(x.minor)][x.minor < 0].append(x)
        for plus, minus in by.values():
            for m in minus:
                fits = [s for s in plus if (side, s.id) not in self.used and 0 <= (m.date - s.date).days <= self.L.sale_days]
                sure = [s for s in fits if len(m.ref) >= 4 and s.ref == m.ref and s.terminal == m.terminal]
                maybe = [s for s in fits if not (s.ref and m.ref) and s.terminal and s.terminal == m.terminal]
                pick, final = (sure, True) if sure else (maybe, False)
                if len(pick) == 1 and sum(1 for o in minus if (side, o.id) not in self.used and o.terminal == m.terminal and o.ref == m.ref) == 1:
                    s = pick[0]
                    why = f"{s.label} was cancelled by {m.label}" + (", with the same reference and terminal." if final else ". There is no reference to prove it.")
                    self.used.update([(side, s.id), (side, m.id)])
                    lines = [(x.id, "", x.minor) for x in (s, m)]
                    self.out.matches.append(Match(1, "R9", "reversal", lines if side == "p" else [], lines if side == "v" else [], final, why, 0, (m.date - s.date).days))

    def leftovers(self, ps, qs):
        pl, vl = self.loose("p", ps), self.loose("v", qs)
        tied_p, tied_v = [p for p in pl if any(self.near(p, v) for v in vl)], [v for v in vl if any(self.near(p, v) for p in pl)]
        if tied_p:
            if len(tied_p) > 1 and len(tied_v) > 1 or len(tied_p) == len(tied_v) == 1:
                t = f"{_names(tied_p[:4])} and {_names(tied_v[:4])} fit each other in more than one way: a person decides"
            else:
                many, one = (tied_p, tied_v) if len(tied_p) > 1 else (tied_v, tied_p)
                t = f"{_names(many[:4])} {'both' if len(many) == 2 else 'all'} fit {one[0].label}: a person decides which one"
            self.link(self.out.find(1, "choose", t), p=tied_p, v=tied_v)
        for side, rest, whole, word in (("p", pl, ps, "sale"), ("v", vl, qs, "charge")):
            for x in rest:
                twin = next((y for y in whole if y is not x and (side, y.id) in self.used and self.near(x, y)), None)
                if (side, x.id) not in self.linked and twin:
                    f = self.out.find(1, "duplicate", f"{x.label} may be a duplicate {word if x.minor > 0 else 'refund'} of {twin.label}")
                    self.link(f, **{side: [x]})

    def different(self, P, V, usable):
        """The same reference is never enough. When the amount or the currency differs, the two are shown together."""
        by = defaultdict(list)
        for v in self.loose("v", V):
            if usable(v):
                by[v.entity, v.ref].append(v)
        back = defaultdict(list)
        loose = [p for p in self.loose("p", P) if usable(p)]
        fits = lambda p, v: self.near(p, v) and (p.minor > 0) == (v.minor > 0)
        for p in loose:
            for v in by.get((p.entity, p.ref), ()):
                if fits(p, v):
                    back[v.id].append(p)
        for p in loose:
            c = [v for v in by.get((p.entity, p.ref), ()) if fits(p, v)]
            if len(c) == 1 and len(back[c[0].id]) == 1:
                v = c[0]
                t = ("currency", f"Currency differs: {p.label} is {p.currency}, {v.label} is {v.currency}") if p.currency != v.currency else ("amount", f"Amount differs by {money(abs(p.minor - v.minor), p.currency)} between {p.label} and {v.label}")
                self.link(self.out.find(1, *t), p=[p], v=[v])

    def no_reference(self, P, V, usable):
        by, back, to = defaultdict(list), defaultdict(list), {}
        for v in self.loose("v", V):
            by[v.entity, v.currency, v.minor].append(v)
        loose = self.loose("p", P)
        for p in loose:
            to[p.id] = [v for v in by.get((p.entity, p.currency, p.minor), ()) if not (usable(p) and usable(v)) and self.near(p, v) and not self.clash(p, v)]
            for v in to[p.id]:
                back[v.id].append(p)
        for p in loose:
            c = to[p.id]
            if len(c) == 1 and len(back[c[0].id]) == 1:
                self.book("R8", [p], [c[0]], final=False, why="The same amount and a close date, and nothing else fits. There is no reference to prove it.")
            elif c:
                if len(c) > 1:
                    f = self.out.find(1, "no_reference", f"{p.label} has {'no reference' if not usable(p) else 'a reference the provider does not show'} and more than one candidate")
                else:
                    f = self.out.find(1, "no_reference", f"{p.label} is one of {len(back[c[0].id])} sales that fit {c[0].label}, and there is no reference")
                self.link(f, p=[p], v=c)

    def beyond(self):
        """Tells which card records are for a time that the sales file does not hold: after its last sale, or before its first. The two files may stop on different days, and that is no difference.
        A bank may write a sale after midnight on the day before. The pairs that were found show whether it does, and until which hour."""
        if not self.P or not self.V:
            return lambda v: False
        clock = any(v.time and v.time != time() for v in self.V)  # midnight on every record means that the file shows no time
        P, V, pairs, seen = {p.id: p for p in self.P}, {v.id: v for v in self.V}, defaultdict(list), defaultdict(list)
        for m in self.out.matches:
            if m.step == 1 and len(m.left) == len(m.right) == 1 and m.left[0][0] in P and m.right[0][0] in V:  # a match by hand is not among them
                p, v = P[m.left[0][0]], V[m.right[0][0]]
                pairs[(p.date - v.date).days].append(p.time)
                if clock and v.time:
                    seen[p.date].append((v.date, v.time))
        back = pairs.get(1, []) if len(pairs.get(1, [])) >= max(3, sum(map(len, pairs.values())) // 200) else []
        hours = sorted(t for t in back if t)
        until = hours[len(hours) * 99 // 100] if hours else None
        first, last = min(p.date for p in self.P), max(p.date for p in self.P)
        starts, stops = (f((p.time for p in self.P if p.date == d and p.time), default=None) for f, d in ((min, first), (max, last)))
        longer = max(v.date for v in self.V) > last or bool(back) and max(v.date for v in self.V) == last

        opens, ends = (f(seen[d], default=None) if not t else None for f, d, t in ((min, first, starts), (max, last, stops)))  # a sales file with no time: the first and the last sale that were found at the provider show it

        def outside(v):
            if v.time and clock and (ends and longer and (v.date, v.time) > ends or opens and (v.date, v.time) < opens):
                return True
            at = v.time if clock else None
            day = v.date + timedelta(days=1) if back and (until is None or at is None or at <= until) else v.date
            if longer and (day > last or day == last and stops and (at > stops if at else day > v.date and until and until > stops)):
                return True
            return day < first or day == first and bool(starts and at and at < starts)
        return outside

    def close(self):
        """Everything left is open, with the reason."""
        last = defaultdict(lambda: None)
        for v in self.V:
            last[v.provider] = max(filter(None, (last[v.provider], v.date)))
        ends = sorted(last.values())
        start = min((v.date for v in self.V), default=None)
        for p in self.P:
            if ("p", p.id) in self.used or p.margin:
                continue
            if not p.card:
                self.out.open.append(Open(1, "pos", p.id, p.minor, NOT_CARD))
                continue
            f, cls = self.linked.get(("p", p.id), (None, None))
            if f is None:
                cls = LEAKAGE if p.minor > 0 else UNRESOLVED
                if ends and p.date > ends[-1] + timedelta(days=1):  # sales of the last evening may still come in the next file
                    f, cls = self.out.find(1, "card_file_stops", f"{p.label} is for a day that the card file does not hold: it stops on {ends[-1]}"), NO_FILE
                elif ends and p.date >= ends[-1]:
                    f, cls = self.out.find(1, "cut_off", f"{p.label} may be in the next provider file"), TIMING
                elif len(p.ref) < 4:  # without a reference nobody can say it is missing
                    f, cls = self.out.find(1, "no_reference", f"{p.label} has no reference, and nothing at the provider fits it"), UNRESOLVED
                elif ends and (p.date >= ends[0] or p.date < start):
                    cls = UNRESOLVED  # the files do not cover this day, so nothing is proved
                if f is None:
                    f = self.out.find(1, "not_at_provider", f"{'Refund ' if p.minor < 0 else ''}{p.label} not found at the provider")
            self.out.open.append(Open(1, "pos", p.id, p.minor, cls, f))
        outside = self.beyond()
        for v in self.V:
            if ("v", v.id) in self.used or v.margin:
                continue
            f, cls = self.linked.get(("v", v.id), (None, UNRESOLVED))
            if f is None and v.kind != "chargeback" and outside(v):
                f, cls = self.out.find(1, "sales_file_ends", f"{v.label} is for a time that the sales file does not hold"), NO_FILE
            if f is None:
                f = self.out.find(1, "chargeback", f"{v.label} is a chargeback" + (" that was given back" if v.minor > 0 else "")) if v.kind == "chargeback" else self.out.find(1, "not_in_pos", f"{'Refund ' if v.minor < 0 else ''}{v.label} not found in POS")
            self.out.open.append(Open(1, "provider", v.id, v.minor, cls, f))


def match_sales(P, V, limits, out):
    order = lambda x: (x.date, x.time.isoformat() if x.time else "", str(x.id).zfill(20))
    Sales(sorted(P, key=order), sorted(V, key=order), limits, out).run()
    return out
