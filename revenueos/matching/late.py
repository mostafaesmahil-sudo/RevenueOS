"""Money that came long after the usual days. There is no limit of time: the other half may be months away from the period of the run, so it is looked up here.
Two directions: a deposit of this period that a much later bank line paid, and a bank line of this period that pays a much older deposit.
Everything that was looked at is saved with the run, so that Check this run again sees the same."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import text

from . import deposits as dp
from .model import Settlement

LIVE = "not t.void and not exists (select 1 from txn r where r.org_id = t.org_id and r.replaces_id = t.id)"
# The deposits that an earlier run left open, or that one of these bank lines already paid in a run of their own days.
OLD = """with seen as (select g.key from open_item o join settlement g on g.id = o.settlement_id join recon_run r on r.id = o.run_id where r.entity_id = :e and r.status = 'finished' and o.step = 3 and o.amount > 0 and o.class <> 'confirmed loss' and g.net > 0 and g.due < :d
      union select g.key from match_line b join recon_match m on m.id = b.match_id and m.step = 3 and m.final join match_line l on l.match_id = b.match_id and l.side = 'left' join settlement g on g.id = l.settlement_id join recon_run r on r.id = b.run_id where r.entity_id = :e and r.status = 'finished' and b.txn_id = any(cast(:free as bigint[])) and g.net > 0 and g.due < :d)
    select g.*, r.created_at from settlement g join recon_run r on r.id = g.run_id where r.entity_id = :e and r.status = 'finished' and g.key in (select key from seen) and g.key <> '' and cardinality(g.batches) > 0 order by r.created_at desc, g.id"""
PAID = """select l.settlement_id, b.txn_id, b.amount, m.decision_id is not null as hand, (select count(distinct x.settlement_id) from match_line x where x.match_id = m.id and x.side = 'left') as sharing from match_line l join recon_match m on m.id = l.match_id and m.step = 3 and m.final join match_line b on b.match_id = m.id and b.side = 'right'
    where l.side = 'left' and l.settlement_id = any(cast(:s as bigint[])) group by l.settlement_id, b.txn_id, b.amount, m.id, m.decision_id"""
FIELDS = ("gross", "fee", "vat", "net")


class Late:
    """records: reads bank lines by a condition. start: the number of the next deposit. saved: what an earlier run looked at."""
    def __init__(self, c, records, entity, after, before, start, made, saved=None):
        self.c, self.records, self.entity, self.after, self.before, self.start, self.saved = c, records, entity, after, before, start, saved
        self.taken = {k for d in made for _, k, _ in d.lines}  # two people decided about these
        self.lines, self.deposits = [], []                     # what was looked at
        self.G, self.B = [], []                                # what was used

    def note(self):
        return {"lines": sorted(x.id for x in self.lines), "deposits": self.deposits} if self.lines or self.deposits else None

    def find(self, waiting, free, known, limits):
        """waiting: deposits that miss money. free: bank lines that nothing explains. Returns [(old deposit, what it misses, the lines that paid a part of it)], [later lines]."""
        if self.saved is not None:
            self.lines, self.deposits = self.records("t.id = any(cast(:i as bigint[]))", {"i": self.saved["lines"]}) if self.saved["lines"] else [], self.saved["deposits"]
        else:
            self.lines = self._later(waiting, known, limits) if waiting else []
            self.deposits = self._older([x for x in free if not x.b.margin]) if free else []
        return [self._build(n, d) for n, d in enumerate(self.deposits, self.start)], self.lines

    def _later(self, waiting, known, limits):
        got = [x for x in self.records(f"t.side = 'bank' and t.entity_id = :e and t.amount > 0 and t.txn_date > :d and {LIVE}", {"e": self.entity, "d": self.after}) if f"t|{x.id}" not in self.taken]
        quoted = {x.id: y.batches for x in got if (y := dp.Line(x, known, (), dp.starts(known[1]))).batches & known[1]}
        got = [x for x in got if x.id in quoted and any(g.batches & quoted[x.id] and g.currency == x.currency for g in waiting)]
        if not got:
            return []
        own, names = defaultdict(set), {n for x in got for n in quoted[x.id]}
        for n, day in self.c.execute(text("select distinct ltrim(upper(t.batch_code), '0'), t.posting_date from txn t where t.side = 'provider' and t.entity_id = :e and t.posting_date > :d and ltrim(upper(t.batch_code), '0') = any(:n) and not t.void"), {"e": self.entity, "d": self.after - timedelta(days=limits.quoted_after), "n": sorted(names)}):
            own[n].add(day)
        other = defaultdict(set)
        for i, key in self.c.execute(text("select distinct b.txn_id, g.key from match_line b join recon_match m on m.id = b.match_id and m.step = 3 and m.final join match_line l on l.match_id = b.match_id and l.side = 'left' join settlement g on g.id = l.settlement_id join recon_run r on r.id = b.run_id where r.status = 'finished' and b.txn_id = any(cast(:i as bigint[]))"), {"i": [x.id for x in got]}):
            other[i].add(key)
        near = lambda x: any(-limits.bank_before <= (x.date - day).days <= limits.quoted_after for n in quoted[x.id] for day in own[n])  # the number is in use again: this line is for the newer deposit
        return [x for x in got if not near(x) and other[x.id] <= {g.key for g in waiting if g.batches & quoted[x.id]}]

    def _older(self, free):
        if not free:
            return []
        mine, rows = {x.b.id for x in free}, defaultdict(list)
        for r in self.c.execute(text(OLD), {"e": self.entity, "d": self.before, "free": sorted(mine)}).mappings():
            rows[r["key"]].append(r)
        known = [set(), {b for rs in rows.values() for r in rs for b in r["batches"]}, set()]
        said = set().union(*(dp.Line(x.b, known, (), dp.starts(known[1])).batches for x in free))
        rows = {k: rs for k, rs in rows.items() if f"s|{k}" not in self.taken and any(said & set(r["batches"]) for r in rs)}
        if not rows:
            return []
        paid = defaultdict(list)
        for p in self.c.execute(text(PAID), {"s": [r["id"] for rs in rows.values() for r in rs]}):
            paid[p.settlement_id].append(p)
        out = []
        for key, rs in sorted(rows.items()):
            r = next((r for r in rs if not r["margin"]), None)
            came = lambda r: [p for p in paid[r["id"]] if p.txn_id not in mine]
            if not r or any(sum(p.amount for p in came(x)) >= x["net"] for x in rs) or any(p.sharing > 1 or p.hand for p in paid[r["id"]]):
                continue  # other money paid it
            most = max((x for x in rs if x["net"] == r["net"]), key=lambda x: sum(p.amount for p in came(x)))
            lines = sorted((p.txn_id, str(p.amount)) for p in came(most))
            members = [i for i, in self.c.execute(text("select txn_id from settlement_line where settlement_id = :s order by txn_id"), {"s": r["id"]})]
            every = [*members, *(i for i, _ in lines)]
            if self.c.execute(text(f"select count(*) from txn t where t.id = any(cast(:i as bigint[])) and {LIVE}"), {"i": every}).scalar() != len(every):
                continue  # one of its records was taken back or corrected since
            out.append({"key": key, "due": str(r["due"]), "currency": r["currency"], "places": r["places"], **{f: str(r[f]) for f in FIELDS}, "terminals": sorted(r["terminals"]), "batches": sorted(r["batches"]), "scheme": r["scheme"], "provider": str(r["provider_id"]) if r["provider_id"] else None,
                        "basis": r["basis"], "approved": r["approved"], "members": members, "lines": [list(x) for x in lines]})
        return out

    def _build(self, n, d):
        minor = lambda a: int(Decimal(a).scaleb(d["places"]))
        g = Settlement(f"S-{n}", f"S-{n}", date.fromisoformat(d["due"]), d["currency"], *(minor(d[f]) for f in FIELDS), frozenset(d["terminals"]), frozenset(d["batches"]), scheme=d["scheme"], provider=d["provider"], members=tuple(d["members"]), basis=d["basis"], approved=d["approved"], margin=True, key=d["key"])
        amount = {i: minor(a) for i, a in d["lines"]}
        lines = self.records("t.id = any(cast(:i as bigint[]))", {"i": list(amount)}) if amount else []
        return g, g.net - sum(amount.values()), [(x, amount[x.id]) for x in lines]
