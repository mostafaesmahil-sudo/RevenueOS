"""The statement of sales: what was open on the first day, what was sold, what was collected, and what is open on the last day. Transaction by transaction.
It needs no ledger. Every figure is worked out from the runs that count, for one day at a time, so the closing balance of a period is always the opening balance of the next one.
A sale of December that the bank paid in January is in the closing balance of December, and leaves it in January."""
import time
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import text

from ..core.db import work
from ..core.money import places
from ..matching.service import CannotRun, SOURCE, _counts
from ..reporting.excel import _where
from ..reporting.sheets import LAST_ROW, Book, F, Sheet
from .prove import _why
from .service import LIVE, SHORT, _light, _settled, plain, shares, split

PAGE, NIL = 200, Decimal(0)
SHOW = {"all": lambda r: True, "open": lambda r: r.closing != 0, "collected": lambda r: r.collected != 0, "before": lambda r: r.opening != 0}
KIND = {"sale": "Sale", "refund": "Refund", "alone": "Paid without a sale", "part": "Part of a deposit"}
live = lambda t: LIVE.replace("t.", f"{t}.")

# part: the days of each run that count. A sale is judged by the run that counts for its day. A run of later days can add that the money came, and never takes it away.
BASE = f"""with part as materialized (select * from jsonb_to_recordset(cast(:parts as jsonb)) as x(run_id uuid, a date, b date, began date, rank int)),
    run as materialized (select distinct run_id, began, rank from part),
    short as materialized ({SHORT}),
    money as materialized (select l.run_id, l.settlement_id, max(t.txn_date) as day from match_line l join recon_match m on m.id = l.match_id join match_line b on b.match_id = l.match_id and b.side = 'right' join txn t on t.id = b.txn_id
        where l.run_id in (select run_id from run) and m.run_id = l.run_id and m.step = 3 and m.final and l.settlement_id is not null and l.settlement_id not in (select id from short) and not exists (select 1 from open_item o join settlement g on g.id = o.settlement_id where o.run_id = l.run_id and o.settlement_id = l.settlement_id and o.class <> 'confirmed loss' and o.amount * g.net > 0) group by 1, 2 having bool_and({LIVE})
      union all select f.run_id, f.settlement_id, t.txn_date from fx_difference f join txn t on t.id = f.txn_id where f.run_id in (select run_id from run) and f.final and {LIVE}),
    came as materialized (select l.settlement_id, sum(l.amount) as amount from match_line l join recon_match m on m.id = l.match_id where l.run_id in (select run_id from run) and m.run_id = l.run_id and m.step = 3 and m.final and l.settlement_id is not null group by 1),
    card as materialized (select distinct on (g.txn_id) g.txn_id, g.settlement_id, m.day from settlement_line g join run u on u.run_id = g.run_id join txn p on p.id = g.txn_id left join money m on m.run_id = g.run_id and m.settlement_id = g.settlement_id left join came on came.settlement_id = g.settlement_id
        where p.entity_id = :e and p.currency = :cur and {live('p')} order by g.txn_id, m.day nulls last, abs(came.amount) desc nulls last, exists (select 1 from part x where x.run_id = g.run_id and p.txn_date between x.a and x.b) desc, u.rank),
    pair as materialized (select l.match_id, l.run_id, t.side, t.id, t.txn_date, t.amount from match_line l join recon_match m on m.id = l.match_id join run u on u.run_id = l.run_id join txn t on t.id = l.txn_id
        where m.step = 1 and m.final and m.run_id = l.run_id and t.entity_id = :e and t.currency = :cur and {LIVE})"""

SALES = BASE + f""",
    sale as materialized (select match_id, run_id, id, txn_date, amount, sum(amount) over w as so_far, sum(amount) over (partition by match_id) as whole_sum, max(txn_date) over (partition by match_id) as last_day, row_number() over w as n from pair where side = 'pos' window w as (partition by match_id order by id)),
    taken as materialized (select r.match_id, bool_and(k.day is not null) as whole, max(k.day) as day, max(k.settlement_id) as settlement_id, max(cast(p.provider_id as text)) as provider, max(p.channel) as channel, sum(r.amount) as taken, sum(coalesce(f.amount, 0)) as fee, sum(coalesce(v.amount, 0)) as vat
        from pair r join txn p on p.id = r.id left join card k on k.txn_id = r.id left join txn_component f on f.txn_id = r.id and f.kind = 'fee' left join txn_component v on v.txn_id = r.id and v.kind = 'vat_on_fee' where r.side = 'provider' group by 1),
    paid as materialized (select distinct on (s.id) s.id, s.match_id, d.match_id is not null as found, d.whole, greatest(d.day, s.txn_date) as day, d.settlement_id, d.provider, d.channel, s.whole_sum, s.last_day,
          case when s.whole_sum = 0 then case when s.n = 1 then d.taken else 0 end else round(d.taken * s.so_far / s.whole_sum, cast(:digits as int)) - round(d.taken * (s.so_far - s.amount) / s.whole_sum, cast(:digits as int)) end as taken,
          case when s.whole_sum = 0 then case when s.n = 1 then d.fee else 0 end else round(d.fee * s.so_far / s.whole_sum, cast(:digits as int)) - round(d.fee * (s.so_far - s.amount) / s.whole_sum, cast(:digits as int)) end as fee,
          case when s.whole_sum = 0 then case when s.n = 1 then d.vat else 0 end else round(d.vat * s.so_far / s.whole_sum, cast(:digits as int)) - round(d.vat * (s.so_far - s.amount) / s.whole_sum, cast(:digits as int)) end as vat
        from sale s join run u on u.run_id = s.run_id left join part h on h.run_id = s.run_id and s.txn_date between h.a and h.b left join taken d on d.match_id = s.match_id where h.run_id is not null or u.began > s.txn_date order by s.id, d.whole desc nulls last, h.run_id is not null desc, u.rank),
    late as materialized (select distinct on (i.settlement_id) i.settlement_id, f.sentence from open_item i join finding f on f.id = i.finding_id where i.run_id in (select run_id from run) and i.settlement_id is not null order by i.settlement_id, i.id),
    guess as materialized (select distinct l.settlement_id from match_line l join recon_match m on m.id = l.match_id where l.run_id in (select run_id from run) and m.run_id = l.run_id and m.step = 3 and not m.final and l.settlement_id is not null)
    select t.id, t.txn_date as day, t.amount, t.reference, t.description, coalesce(nullif(t.channel, ''), d.channel, '') as channel, b.name as branch, d.provider, n.name as provider_name, d.match_id, d.found, d.whole, d.day as came, d.taken, d.fee, d.vat, d.whole_sum, d.last_day, d.settlement_id, g.label as deposit, w.sentence,
        y.sentence as late, q.settlement_id is not null as guess,
        exists (select 1 from match_line l join recon_match m on m.id = l.match_id where l.txn_id = t.id and l.run_id = h.run_id and not m.final) as suggested
      from txn t join part h on t.txn_date between h.a and h.b left join paid d on d.id = t.id left join settlement g on g.id = d.settlement_id left join late y on y.settlement_id = d.settlement_id left join guess q on q.settlement_id = d.settlement_id left join provider n on cast(n.id as text) = d.provider
        left join open_item o on o.txn_id = t.id and o.step = 1 and o.run_id = h.run_id left join finding w on w.id = o.finding_id left join terminal z on z.id = t.terminal_id left join branch b on b.id = coalesce(t.branch_id, z.branch_id)
      where t.side = 'pos' and t.entity_id = :e and t.currency = :cur and t.txn_date <= :b and {LIVE} and o.class is distinct from 'not card money'
        and (t.txn_date >= :a or not coalesce(d.whole and d.day < :a and d.taken = t.amount or d.match_id is not null and not d.found and d.whole_sum = 0 and d.last_day < :a, false)) order by t.txn_date, t.id"""

# Money that the provider paid for a card record without a sale. Only on days that were matched: before them the sales are simply not there.
ALONE = BASE + """ select p.id, p.txn_date as day, k.day as came, p.amount, p.reference, p.description, p.channel, b.name as branch, n.name as provider_name, coalesce(f.amount, 0) as fee, coalesce(v.amount, 0) as vat, g.label as deposit
      from card k join txn p on p.id = k.txn_id join part h on p.txn_date between h.a and h.b join settlement g on g.id = k.settlement_id left join provider n on n.id = p.provider_id left join terminal z on z.id = p.terminal_id left join branch b on b.id = coalesce(p.branch_id, z.branch_id)
        left join txn_component f on f.txn_id = p.id and f.kind = 'fee' left join txn_component v on v.txn_id = p.id and v.kind = 'vat_on_fee'
      where k.day <= :b and p.kind in ('sale', 'refund', 'chargeback', 'reversal') and not exists (select 1 from pair s where s.id = p.id) order by p.txn_date, p.id"""

# The deposits that are still the best answer for at least one of their card records: the same deposit can be in two runs.
DEPOSIT = BASE + """ select g.id, g.label, n.name as provider_name, min(p.txn_date) as day from settlement g join settlement_line l on l.settlement_id = g.id join card k on k.txn_id = l.txn_id and k.settlement_id = g.id join txn p on p.id = l.txn_id left join provider n on n.id = g.provider_id
      where g.id = any(cast(:some as bigint[])) group by 1, 2, 3 having exists (select 1 from part x where min(p.txn_date) between x.a and x.b) order by 4, 1"""


def _row(kind, x, day, opening, sales, collected, cancelled, fee, vat, came, why):
    return SimpleNamespace(key=f"{kind}{x.id}", txn=None if kind == "part" else x.id, kind=kind, day=day, reference=getattr(x, "reference", "") or "", description=getattr(x, "description", "") or "", branch=getattr(x, "branch", None) or "", channel=getattr(x, "channel", "") or "", provider=x.provider_name or "", deposit=getattr(x, "deposit", None) or "",
                           opening=opening, sales=sales, collected=collected, cancelled=cancelled, closing=opening + sales - collected - cancelled, fee=fee, vat=vat, came=came, why=why, asks=False)


def _sale(r, first, last):
    opening, sales = (r.amount, NIL) if r.day < first else (NIL, r.amount)
    kind = "refund" if r.amount < 0 else "sale"
    if r.match_id and not r.found and r.whole_sum == 0:  # sold and taken back in the sales system itself: together they are zero, and no money moves
        done = r.last_day <= last
        return _row(kind, r, r.day, opening, sales, NIL, r.amount if done else NIL, NIL, NIL, None, f"Cancelled in the sales system on {r.last_day}")
    if r.whole and r.came <= last:
        left = r.amount - r.taken
        if r.came < first:  # collected before this period, and only the rest is still open
            return _row(kind, r, r.day, left, NIL, NIL, NIL, NIL, NIL, None, f"Collected on {r.came}. The provider paid another amount, and the rest stays open")
        return _row(kind, r, r.day, opening, sales, r.taken, NIL, r.fee, r.vat, r.came, f"Collected on {r.came}" + (". The provider paid another amount, and the rest stays open" if left else ""))
    asks = not r.whole and (r.guess or not r.match_id and r.suggested)  # found, but a person must still say yes
    x = _row(kind, r, r.day, opening, sales, NIL, NIL, NIL, NIL, None, f"The bank line for deposit {r.deposit} is only suggested. It waits for an answer" if r.guess and not r.whole else _why(r, last))
    x.asks = asks
    return x


def _parts(c, v, runs, cur, first, last):
    """A deposit that arrived in part stays open with what is missing: its sales are open, and the part that came is taken off in one line."""
    ends = []
    for day in (first - timedelta(1), last):
        got = {x.settlement: x for x in _settled(c, runs, cur, day).values()}
        ends.append({i: x for i, x in got.items() if x.rest})
    some = sorted({*ends[0], *ends[1]})
    if not some:
        return
    lines = sorted({i for e in ends for x in e.values() for i in x.lines})
    gone = {r[0] for r in c.execute(text(f"select t.id from txn t where t.id = any(cast(:i as bigint[])) and not ({LIVE})"), {"i": lines})}
    of = shares(c, some)
    for g in c.execute(text(DEPOSIT), {**v, "some": some}):
        was, now = (x if (x := e.get(g.id)) and not x.lines & gone else None for e in ends)
        if was or now:
            left = [split(of[g.id], x.rest, cur) if x else None for x in (was, now)]
            for i, p in enumerate(of[g.id]):  # one line for each channel
                before, after = (p.gross - y[i] if y else NIL for y in left)
                fee, vat = ((bool(now) - bool(was)) * a for a in (p.fee, p.vat))
                x = SimpleNamespace(id=f"{g.id}-{i}", provider_name=g.provider_name, deposit=g.label, channel=p.channel)
                yield _row("part", x, (now or was).began, -before, NIL, after - before, NIL, fee, vat, now and now.day, f"A part of deposit {g.label} arrived, and the rest is missing" if now else f"The rest of deposit {g.label} arrived. Its sales are counted one by one now")


def _currencies(c, entity):
    return [r[0] for r in c.execute(text("select t.currency from txn t join legal_entity e on e.id = t.entity_id where t.entity_id = :e and t.side = 'pos' group by t.currency, e.currency order by t.currency <> e.currency, t.currency"), {"e": entity})]


def _lines(c, entity, cur, first, last, counts):
    """Every line of the statement, by day."""
    began = {str(r.id): r.date_from for r in c.execute(text("select id, date_from from recon_run where id = any(cast(:i as uuid[]))"), {"i": [str(i) for i in counts]})}
    parts = [{"run_id": str(i), "a": a, "b": b, "began": began[str(i)], "rank": n} for n, (i, days) in enumerate(counts.items()) for a, b in days]
    if not parts:
        return []
    v = {"runs": sorted(began), "parts": plain(parts), "e": entity, "cur": cur, "a": first, "b": last, "digits": places(cur)}
    c.execute(text("set local enable_nestloop = off"))
    sales, alone = _light(c, SALES, v), _light(c, ALONE, v)
    c.execute(text("set local enable_nestloop = on"))
    out = [x for r in sales if (x := _sale(r, first, last))]
    for r in alone:
        old = r.came < first
        out.append(_row("alone", r, r.day, -r.amount if old else NIL, NIL, NIL if old else r.amount, NIL, NIL if old else r.fee, NIL if old else r.vat, r.came, f"Paid in deposit {r.deposit}, but there is no sale for it"))
    out += _parts(c, v, sorted({p["run_id"] for p in parts}), cur, first, last)
    return sorted(out, key=lambda r: (r.day, r.kind == "part", r.key))


_last = {}  # the last statement only, so the next page, a filter or the Excel file does not work it out again


def _ready(c, person, entity, cur, first, last, counts):
    """The lines, from the last time when nothing changed since: the same person and days, the same runs that count, and the same files and records."""
    files = c.execute(text("select coalesce((select md5(string_agg(b.id || b.status, ',' order by b.id)) from import_batch b), ''), coalesce((select max(id) from txn), 0), current_date")).one()
    key = (str(c.engine.url), str(person.org_id), str(person.user_id), str(entity), cur, first, last, repr(counts), *files)
    at, had = _last.get("it", (None, None))
    if at == key and time.monotonic() - _last["when"] < 300:
        return had
    rows = _lines(c, entity, cur, first, last, counts)
    _last.update(it=(key, rows), when=time.monotonic())
    return rows


def _sum(rows):
    s = {k: sum((getattr(r, k) for r in rows), NIL) for k in ("opening", "collected", "cancelled", "closing", "fee", "vat")}
    s["sales"] = sum((r.sales for r in rows if r.sales > 0), NIL)
    s["refunds"] = sum((r.sales for r in rows if r.sales < 0), NIL)
    s["asks"] = sum((r.closing for r in rows if r.asks), NIL)
    s["net"] = s["collected"] - s["fee"] - s["vat"]
    if s["opening"] + s["sales"] + s["refunds"] - s["collected"] - s["cancelled"] != s["closing"]:
        raise AssertionError("The statement does not close")  # a fault of the program, never of the data
    return {**s, "count": len(rows), "open": sum(r.closing != 0 for r in rows)}


def _months(rows):
    """The same figures by the month of the sale: how much of December came in January."""
    got = defaultdict(list)
    for r in rows:
        got[f"{r.day:%Y-%m}"].append(r)
    return [{"month": m, **_sum(x)} for m, x in sorted(got.items())]


def _never_matched(c, entity, cur, last, counts):
    """Sales of days that no run counts for. They are in no balance, and the page says so."""
    days = [d for x in counts.values() for d in x]
    r = c.execute(text(f"select count(*) as count, coalesce(sum(t.amount), 0) as amount, min(t.txn_date) as first, max(t.txn_date) as last from txn t where t.side = 'pos' and t.entity_id = :e and t.currency = :u and t.txn_date <= :b and {LIVE} and not exists (select 1 from jsonb_to_recordset(cast(:d as jsonb)) as x(a date, b date) where t.txn_date between x.a and x.b)"),
                  {"e": entity, "u": cur, "b": last, "d": plain([{"a": a, "b": b} for a, b in days])}).mappings().one()
    return dict(r)


def _old(c, entity, last, counts):
    """A file of these days came after the last run: the money it brought is not in the statement yet."""
    return c.execute(text("select coalesce(max(t.created_at) > (select max(created_at) from recon_run where id = any(cast(:i as uuid[]))), false) from txn t where t.entity_id = :e and t.txn_date <= :b"), {"e": entity, "b": last, "i": [str(i) for i in counts]}).scalar()


def _open(c, entity, first, last):
    if last < first:
        raise CannotRun("The period must start before it ends")
    company = c.execute(text("select name from legal_entity where id = :e"), {"e": entity}).scalar()
    return company, company and _counts(c, entity)


def _find(rows, show, find, channel):
    want = (find or "").strip().lower()
    return [r for r in rows if SHOW[show](r) and (not channel or (r.channel or "none") == channel) and (not want or want in f"{r.reference} {r.description} {r.deposit}".lower())]


def page(engine, person, entity, first, last, currency=None, show="all", find=None, channel=None, after=0):
    """The statement on the screen: the sums, the months, and the lines 200 at a time."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        company, counts = _open(c, entity, first, last)
        if not company:
            return None
        every = _currencies(c, entity)
        cur = currency if currency in every else every[0] if every else None
        rows = _ready(c, person, entity, cur, first, last, counts) if cur else []
        channels = sorted({r.channel or "none" for r in rows if r.kind != "part"})
        mine = _find(rows, "all", None, channel)
        got = _find(mine, show, find, None)
        return {"company": company, "currency": cur, "currencies": every, "channels": channels, "totals": _sum(mine), "months": _months(mine), "never_matched": _never_matched(c, entity, cur, last, counts) if cur else None, "old": bool(cur) and bool(_old(c, entity, last, counts)), "matched": any(counts.values()),
                "found": len(got), "lines": [{**vars(r), "id": after + i + 1} for i, r in enumerate(got[after:after + PAGE])]}


COLUMNS = [("Sale date", 12), ("Kind", 20), ("Reference", 22), ("Description", 26), ("Branch", 20), ("Channel", 16), ("Provider", 20), ("Opening balance", 16), ("Sales and refunds", 16), ("Collected", 16), ("Cancelled", 14), ("Closing balance", 16), ("Collected on", 13), ("Fee", 12), ("VAT on fee", 12), ("Received in the bank", 18), ("Deposit", 20), ("What happened", 56), ("File and row", 40)]


def workbook(engine, person, entity, first, last, path, channel=None):
    """The statement in Excel, with every transaction. The sums are live formulas over the lines, so anybody can follow them."""
    person.need("report.read")
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        company, counts = _open(c, entity, first, last)
        if not company:
            return None
        book = Book(path)
        try:
            front = Sheet(book, "Summary", [("Item", 46), ("Currency", 10), ("Amount", 20)], later=True)
            months = Sheet(book, "By month of sale", [("Month of the sale", 18), ("Currency", 10), ("Opening balance", 18), ("Sales and refunds", 18), ("Collected", 18), ("Cancelled", 16), ("Closing balance", 18)], later=True)
            front.add("Company", company, bold=True)
            front.add("Period", f"{first} to {last}", bold=True)
            if channel:
                front.add("Only: Channel", "Not known" if channel == "none" else channel, bold=True)
            every = _currencies(c, entity)
            for cur in every:
                rows = _find(_ready(c, person, entity, cur, first, last, counts), "all", None, channel)
                total, name = _sum(rows), "Transactions" if len(every) == 1 else f"Transactions {cur}"
                s = Sheet(book, name, COLUMNS)
                for at in range(0, len(rows), 5000):
                    some = rows[at:at + 5000]
                    files = {r.id: r.source for r in c.execute(text(f"select t.id, {SOURCE.format(t='t.id')} as source from txn t where t.id = any(cast(:i as bigint[]))"), {"i": [r.txn for r in some if r.txn]})}
                    for r in some:
                        n = s.n + 1 if s.n < LAST_ROW else 2  # a full sheet goes on in a new one
                        s.add(r.day, KIND[r.kind], r.reference, r.description, r.branch, r.channel, r.provider, r.opening, r.sales, r.collected, r.cancelled, F(f"H{n}+I{n}-J{n}-K{n}", r.closing), r.came if r.collected else None, r.fee, r.vat, F(f"J{n}-N{n}-O{n}", r.collected - r.fee - r.vat), r.deposit, r.why, _where(files.get(r.txn)), currency=cur)
                # the sheet may go on in a second one, so every sum reads all of them
                names = [x for x in book.names if x == name or x.startswith(f"{name} ") and x[len(name) + 1:].isdigit()]
                over = lambda col: "+".join(f"SUM('{x}'!{col}2:{col}1048576)" for x in names)
                only = lambda col, m: "+".join(f"SUMIFS('{x}'!{col}2:{col}1048576,'{x}'!A2:A1048576,\">=\"&DATE({m[:4]},{int(m[5:])},1),'{x}'!A2:A1048576,\"<\"&DATE({m[:4]},{int(m[5:]) + 1},1))" for x in names)
                front.add()
                n = front.n
                front.add("Opening balance: sold before, not collected yet", cur, F(over("H"), total["opening"]), currency=cur, bold=True)
                front.add("Sales and refunds of the period", cur, F(over("I"), total["sales"] + total["refunds"]), currency=cur)
                front.add("Collected in the period", cur, F(f"-({over('J')})", -total["collected"]), currency=cur)
                front.add("Cancelled in the sales system", cur, F(f"-({over('K')})", -total["cancelled"]), currency=cur)
                front.add("Closing balance: not collected yet", cur, F(f"SUM(C{n + 1}:C{n + 4})", total["closing"]), currency=cur, bold=True)
                front.add("Difference to the lines, must be zero", cur, F(f"C{n + 5}-({over('L')})", NIL), currency=cur)
                if total["asks"]:
                    front.add("Of the closing balance: found, but only suggested. It waits for an answer", cur, total["asks"], currency=cur)
                front.add()
                front.add("Fees taken from what was collected", cur, F(over("N"), total["fee"]), currency=cur)
                front.add("VAT on those fees", cur, F(over("O"), total["vat"]), currency=cur)
                front.add("Received in the bank", cur, F(over("P"), total["net"]), currency=cur, bold=True)
                never = _never_matched(c, entity, cur, last, counts)
                if never["count"]:
                    front.add()
                    front.add(f"Not in this statement: {never['count']} sales of days that were never matched, {never['first']} to {never['last']}", cur, never["amount"], currency=cur)
                for m in _months(rows):
                    x = m["month"]
                    k = months.n + 1
                    months.add(x, cur, F(only("H", x), m["opening"]), F(only("I", x), m["sales"] + m["refunds"]), F(only("J", x), m["collected"]), F(only("K", x), m["cancelled"]), F(f"C{k}+D{k}-E{k}-F{k}", m["closing"]), currency=cur)
            if _old(c, entity, last, counts):
                front.add()
                front.add("A file came after the last run. Match the sales again to bring it in.", bold=True)
        except BaseException:
            book.drop()
            raise
        book.save()
        return f"Sales statement {company} {first} to {last}.xlsx"
