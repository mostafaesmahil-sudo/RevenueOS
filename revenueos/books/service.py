"""The general ledger beside the sales and the bank: is every sale booked, is every collection booked, and is the balance of each account exactly what was not collected yet."""
import json
from collections import defaultdict, namedtuple
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import text

from ..core.db import count_again, when_quiet, work
from ..core.money import Money, places
from ..identity.permissions import need_second_person
from ..matching.service import CannotRun, SOURCE, writer
from . import engine as eng
from .prove import prove

PAGE = 200
ENTRY_SOURCE = "(select jsonb_build_array(jsonb_build_object('file', b.file_name, 'sheet', s.sheet, 'row', s.row_no)) from source_row s join import_batch b on b.id = s.batch_id where s.id = {e}.source_row_id)"
plain = lambda x: json.dumps(x, default=str, ensure_ascii=False)
LIVE = "not t.void and not exists (select 1 from txn r where r.org_id = t.org_id and r.replaces_id = t.id)"


class NotPossible(ValueError):
    pass


def _account(c, account, role=None):
    a = c.execute(text("select a.*, e.currency as company_currency, b.currency as bank_currency from ledger_account a join legal_entity e on e.id = a.entity_id left join bank_account b on b.id = a.bank_account_id where a.id = :a"), {"a": account}).mappings().first()
    if not a or role and a["role"] != role:
        raise CannotRun("This account was not found")
    return a


def _wait(engine, person, account):
    with work(engine, person.org_id, person.user_id) as c:
        entity = c.execute(text("select entity_id from ledger_account where id = :a"), {"a": account}).scalar()
    if entity:
        when_quiet(engine, person, entity)


def _open_month(c, entity, last):
    if c.execute(text("select period_is_closed(org_id, id, :d) from legal_entity where id = :e"), {"e": entity, "d": last}).scalar():
        raise CannotRun("This month is closed. Two people can open it again first")


def _card_run(c, entity, first, last, needed=False):
    """The newest finished run of this company that covers the whole period."""
    r = c.execute(text("select id from recon_run where entity_id = :e and status = 'finished' and date_from <= :a and date_to >= :b order by counts_since(id) desc limit 1"), {"e": entity, "a": first, "b": last}).scalar()
    if needed and not r:
        raise CannotRun("Match the sales of this period first. The accounts are proved with that result.")
    return r and str(r)


def _before(c, table, account, first):
    """What this account left open the day before."""
    done = "" if table == "account_check" else "and status = 'finished'"
    b = c.execute(text(f"select * from {table} where ledger_account_id = :a and date_to = :d {done} order by created_at desc limit 1"), {"a": account, "d": first - timedelta(days=1)}).mappings().first()
    late = None if b else c.execute(text(f"select max(date_to) from {table} where ledger_account_id = :a and date_to < :d {done}"), {"a": account, "d": first}).scalar()
    if late:
        raise CannotRun(f"This account was last checked up to {late}. Start on the day after it, so that nothing between is missed.")
    return b


def _balance(c, a, cur, first, last, given, before):
    """The closing balance of the ledger: the one a person typed, or the one before plus the movement, or everything ever imported when the file starts earlier."""
    q = "select coalesce(sum(amount), 0) from ledger_entry where entity_id = :e and account_code = :c and currency = :u and entry_date between :a and :b and not void"
    moved = c.execute(text(q), {"e": a["entity_id"], "c": a["code"], "u": cur, "a": first, "b": last}).scalar()
    if given is not None:
        return Money.of(given, cur).amount, moved
    if before and before["ledger_balance"] is not None:
        return before["ledger_balance"] + moved, moved
    return None, moved


# ------------------------------------------------------------ the balance of a sales account

# A run says what is missing of the deposits of its own days only. For a deposit of earlier days it is worked out from what the bank lines paid, unless the run was told that the rest is a loss.
SHORT = """select g.run_id, g.id, g.net - sum(l.amount) as rest from settlement g join recon_run r on r.id = g.run_id join match_line l on l.settlement_id = g.id and l.run_id = g.run_id join recon_match m on m.id = l.match_id and m.step = 3 and m.final where g.margin and g.run_id = any(cast(:runs as uuid[]))
    group by g.run_id, g.id, g.net, g.key, r.decided having (g.net - sum(l.amount)) * g.net > 0 and not exists (select 1 from decision_line x join decision d on d.id = x.decision_id where d.kind = 'write_off' and d.step = 3 and x.key = 's|' || g.key and r.decided -> 'decisions' ? cast(d.id as text) and abs(x.amount) >= abs(g.net - sum(l.amount)))"""
COLLECTED = f"""with short as materialized ({SHORT}),
    pair as materialized (select l.match_id, l.run_id, l.side, l.txn_id from match_line l join recon_match m on m.id = l.match_id join recon_run r on r.id = l.run_id where l.run_id = any(cast(:runs as uuid[])) and m.step = 1 and m.final and m.run_id = l.run_id and l.txn_id is not null and (cast(:extra as bigint[]) is null or l.run_id = cast(:main as uuid) or l.match_id = any(cast(:extra as bigint[])))),
    money as materialized (select l.run_id, l.settlement_id, max(t.txn_date) as day from match_line l join recon_match m on m.id = l.match_id join match_line b on b.match_id = l.match_id and b.side = 'right' join txn t on t.id = b.txn_id
        where l.run_id = any(cast(:runs as uuid[])) and m.run_id = l.run_id and m.step = 3 and m.final and l.settlement_id is not null and l.settlement_id not in (select id from short) and not exists (select 1 from open_item o join settlement g on g.id = o.settlement_id where o.run_id = l.run_id and o.settlement_id = l.settlement_id and o.class <> 'confirmed loss' and o.amount * g.net > 0) group by 1, 2
      union all select f.run_id, f.settlement_id, t.txn_date from fx_difference f join txn t on t.id = f.txn_id where f.run_id = any(cast(:runs as uuid[])) and f.final),
    card as materialized (select g.run_id, g.txn_id, max(g.settlement_id) as settlement_id, max(m.day) as day from settlement_line g left join money m on m.run_id = g.run_id and m.settlement_id = g.settlement_id where g.run_id = any(cast(:runs as uuid[])) group by 1, 2),
    best as materialized (select distinct on (txn_id) txn_id, settlement_id, day from card order by txn_id, day nulls last, settlement_id desc),"""


def _light(c, q, v):
    """Many rows with little memory: they come in parts, and a word that repeats is kept once."""
    one = {}
    with c.execute(text(q), v, execution_options={"yield_per": 5000}) as got:
        make = namedtuple("Row", got.keys())
        return [make(*(one.setdefault(x, x) if isinstance(x, str) else x for x in r)) for r in got]


def _sales(c, runs, entity, cur, first, last, only=None, extra=None, more=None):
    """Every sale of this account in these runs, with the day its money arrived."""
    q = COLLECTED + f"""
      sale as (select x.run_id, x.match_id, x.txn_id from pair x join txn t on t.id = x.txn_id where t.side = 'pos'),
      paid as (select s.run_id, s.txn_id, bool_and(k.day is not null) as whole, max(k.day) as day, max(k.settlement_id) as settlement_id, max(cast(p.provider_id as text)) as provider, max(p.channel) as channel, sum(p.amount) as taken, sum(coalesce(f.amount, 0)) as fee, sum(coalesce(v.amount, 0)) as vat
        from sale s join pair r on r.run_id = s.run_id and r.match_id = s.match_id join txn p on p.id = r.txn_id and p.side = 'provider' left join best k on k.txn_id = p.id left join txn_component f on f.txn_id = p.id and f.kind = 'fee' left join txn_component v on v.txn_id = p.id and v.kind = 'vat_on_fee' group by 1, 2)
      select distinct on (t.id) t.id, t.txn_date as day, t.amount, t.channel, d.channel as card_channel, d.provider, d.whole, d.day as came, d.taken, d.fee, d.vat, d.settlement_id, g.label as deposit, z.match_id, o.class as state, w.sentence, (select n.sentence from open_item i join finding n on n.id = i.finding_id where i.run_id = d.run_id and i.settlement_id = d.settlement_id limit 1) as late,
          exists (select 1 from match_line l join recon_match m on m.id = l.match_id where l.txn_id = t.id and l.run_id = any(cast(:runs as uuid[])) and not m.final) as suggested
        from txn t left join paid d on d.txn_id = t.id left join sale z on z.txn_id = t.id and z.run_id = coalesce(d.run_id, z.run_id) left join settlement g on g.id = d.settlement_id left join open_item o on o.txn_id = t.id and o.step = 1 and o.run_id = cast(:main as uuid) left join finding w on w.id = o.finding_id
        where t.side = 'pos' and t.currency = :cur and t.entity_id = :e and {LIVE} and (o.class is distinct from 'not card money') and {"t.id = any(cast(:only as bigint[]))" if only is not None else "(t.txn_date between :a and :b or (t.txn_date < :a and (d.day between :a and :b or t.id = any(cast(:more as bigint[])))))"}
        order by t.id, d.whole desc nulls last, d.day"""
    v = {"runs": runs, "main": runs[0], "cur": cur, "e": entity, "a": first, "b": last, "only": only, "extra": extra, "more": more or []}
    c.execute(text("set local enable_nestloop = off"))
    rows = _light(c, q, v)
    c.execute(text("set local enable_nestloop = on"))
    return rows


def _alone(c, run, cur, first, last):
    """Money that a provider paid for records without a sale, by channel and provider."""
    return c.execute(text(COLLECTED + """ x as (select 1) select p.id, k.day, p.amount, p.channel, cast(p.provider_id as text) as provider, coalesce(f.amount, 0) as fee, coalesce(v.amount, 0) as vat, g.label as deposit, p.reference from card k join txn p on p.id = k.txn_id join settlement g on g.id = k.settlement_id
        left join txn_component f on f.txn_id = p.id and f.kind = 'fee' left join txn_component v on v.txn_id = p.id and v.kind = 'vat_on_fee' where k.day between :a and :b and p.currency = :cur and p.kind in ('sale', 'refund', 'chargeback', 'reversal') and not exists (select 1 from pair s where s.txn_id = p.id)"""), {"runs": [run], "main": run, "extra": None, "cur": cur, "a": first, "b": last}).all()


def _elsewhere(c, run, cur, first, last, short=()):
    """Card records paid in this period whose sale is older than the files of this run. An earlier run already matched them."""
    return c.execute(text(COLLECTED + """ x as (select 1) select distinct on (p.id) p.id as txn_id, l.match_id, cast(l.run_id as text) as run_id, (select array_agg(b.txn_id) from match_line b join txn t on t.id = b.txn_id and t.side = 'pos' where b.match_id = l.match_id) as sales from card k join txn p on p.id = k.txn_id
        join match_line l on l.txn_id = p.id join recon_match m on m.id = l.match_id and m.step = 1 and m.final and m.run_id = l.run_id join recon_run r on r.id = l.run_id and r.status = 'finished' where (k.day between :a and :b or k.settlement_id = any(cast(:short as bigint[]))) and p.currency = :cur and not exists (select 1 from pair s where s.txn_id = p.id) order by p.id, r.created_at desc"""),
        {"runs": [run], "main": run, "extra": None, "cur": cur, "a": first, "b": last, "short": list(short)}).all()


def _behind(c, runs, short):
    """The sales inside these deposits."""
    return [i for i, in c.execute(text("select distinct t.id from settlement_line g join match_line l on l.txn_id = g.txn_id and l.run_id = any(cast(:runs as uuid[])) join recon_match m on m.id = l.match_id and m.step = 1 and m.final join match_line b on b.match_id = m.id join txn t on t.id = b.txn_id and t.side = 'pos' where g.settlement_id = any(cast(:s as bigint[]))"), {"runs": runs, "s": short})]


def _fits(a, channel, card_channel, provider):
    """None: this sale does not say enough."""
    where = channel or card_channel or ""
    if a["channel"] and where and where != a["channel"] or a["provider_id"] and provider and provider != str(a["provider_id"]):
        return False
    return None if a["channel"] and not where or a["provider_id"] and not provider else True


def placer(accounts):
    """A sale belongs to one sales account only: the one that describes it best. Returns its id, or None when nobody can say."""
    order, known = sorted((a for a in accounts if a["role"] == "clearing" and not a["cash"]), key=lambda a: (-(bool(a["channel"]) * 2 + bool(a["provider_id"])), a["code"])), {}

    def place(channel, card_channel, provider):
        k = (channel or card_channel or "", provider)
        if k not in known:
            fits = [(a, f) for a in order if (f := _fits(a, k[0], "", provider)) is not False]
            sure = fits and (fits[0][1] or len(fits) == 1 and k[0] and fits[0][0]["channel"])  # never met a card record, but only one account has this channel
            known[k] = fits[0][0]["id"] if sure else None
        return known[k]
    return place


# ------------------------------------------------------------ deposits that arrived in part

def shares(c, settlements):
    """What each channel has in each of these deposits. The channel of the sale counts before the one of the card record."""
    out = defaultdict(list)
    for r in c.execute(text("""with card as materialized (select s.settlement_id, s.run_id, t.id, t.amount, t.channel, cast(t.provider_id as text) as provider from settlement_line s join txn t on t.id = s.txn_id where s.settlement_id = any(cast(:s as bigint[]))),
          seen as materialized (select k.id, k.settlement_id, max(p.channel) as channel from card k join match_line l on l.txn_id = k.id and l.run_id = k.run_id join recon_match m on m.id = l.match_id and m.step = 1 and m.final join match_line b on b.match_id = m.id join txn p on p.id = b.txn_id and p.side = 'pos' group by 1, 2)
        select k.settlement_id, coalesce(nullif(n.channel, ''), k.channel) as channel, k.provider, sum(k.amount) as gross, sum(coalesce(f.amount, 0)) as fee, sum(coalesce(v.amount, 0)) as vat from card k left join seen n on n.id = k.id and n.settlement_id = k.settlement_id
          left join txn_component f on f.txn_id = k.id and f.kind = 'fee' left join txn_component v on v.txn_id = k.id and v.kind = 'vat_on_fee' group by 1, 2, 3 order by 1, 2, 3"""), {"s": list(settlements)}):
        out[r.settlement_id].append(r)
    return out


def split(parts, rest, cur):
    """Divides what is still to come over the channels of one deposit, to the last cent."""
    whole, left, out = sum(p.gross for p in parts), rest, []
    for p in parts[:-1]:
        x = (rest * p.gross / whole if whole else Decimal(0)).quantize(Decimal(1).scaleb(-places(cur)))
        out.append(x)
        left -= x
    return [*out, left]


def _settled(c, runs, cur, last):
    """For each deposit with money on or before the last day: how much was still to come then, and the bank line that began to pay it."""
    out, seen = {}, defaultdict(list)
    short = {x.id: x.rest for x in c.execute(text(SHORT), {"runs": runs})}
    for r in c.execute(text("""select l.run_id, l.settlement_id, g.label, g.net, b.txn_id, t.txn_date as day, b.amount, (select count(distinct x.settlement_id) from match_line x where x.match_id = l.match_id and x.side = 'left') as sharing,
          coalesce((select sum(o.amount) from open_item o where o.run_id = l.run_id and o.settlement_id = l.settlement_id and o.class <> 'confirmed loss'), 0) as open
        from match_line l join recon_match m on m.id = l.match_id and m.step = 3 and m.final and m.run_id = l.run_id join settlement g on g.id = l.settlement_id join match_line b on b.match_id = l.match_id and b.side = 'right' join txn t on t.id = b.txn_id
        where l.run_id = any(cast(:runs as uuid[])) and l.side = 'left' and g.currency = :cur order by t.txn_date, t.id"""), {"runs": runs, "cur": cur}):
        seen[str(r.run_id), r.settlement_id].append(r)
    for (run, s), xs in seen.items():
        now, x = [r for r in xs if r.day <= last], xs[0]
        if now:
            rest = (x.open if x.open * x.net > 0 else Decimal(0)) + short.get(s, 0) + (sum(r.amount for r in xs if r.day > last) if x.sharing == 1 else 0)
            out[run, s] = SimpleNamespace(run=run, settlement=s, key=now[0].txn_id, lines={r.txn_id for r in now}, began=now[0].day, day=now[-1].day, done=xs[-1].day, rest=rest, label=x.label)
    return out


def _data(c, a, run, cur, first, last, before):
    if a["cash"]:
        words = [w.strip().lower() for w in a["words"].split(",") if w.strip()]
        sales = c.execute(text(f"select t.txn_date as day, sum(t.amount) as amount from open_item o join txn t on t.id = o.txn_id left join payment_method m on m.id = t.method_id where o.run_id = :r and o.step = 1 and o.side = 'pos' and o.class = 'not card money' and coalesce(m.family, t.scheme) = 'cash' and t.currency = :u and t.txn_date between :a and :b and (:c = '' or t.channel = :c) group by 1 order by 1"), {"r": run, "u": cur, "a": first, "b": last, "c": a["channel"]}).all()
        money = c.execute(text(f"select t.id, t.txn_date as day, t.amount, t.description from txn t where t.side = 'bank' and t.entity_id = :e and t.currency = :u and t.txn_date between :a and :b and t.amount <> 0 and {LIVE} and exists (select 1 from unnest(cast(:w as text[])) w where strpos(lower(t.description), w) > 0) order by t.txn_date, t.id"), {"e": a["entity_id"], "u": cur, "a": first, "b": last, "w": words}).all()
        return {"sales": sales, "money": money, "unplaced": []}
    old = {r.txn_id: r for r in c.execute(text("select l.txn_id, l.amount, t.side from account_check_line l join txn t on t.id = l.txn_id where l.check_id = :b"), {"b": before["id"]})} if before else {}
    carried, was = [i for i, r in old.items() if r.side != "bank"], {i: -r.amount for i, r in old.items() if r.side == "bank"}
    accounts = [dict(x) for x in c.execute(text("select * from ledger_account where entity_id = :e and active and role = 'clearing'"), {"e": a["entity_id"]}).mappings()]
    place = placer(accounts if any(x["id"] == a["id"] for x in accounts) else [*accounts, a])
    owner = lambda r: place(r.channel, getattr(r, "card_channel", ""), r.provider)
    begun = [] if before else [x.settlement for x in _settled(c, [run], cur, last).values() if x.rest and x.began >= first]  # only a part came, and no earlier proof knows its sales
    elsewhere = [r for r in _elsewhere(c, run, cur, first, last, begun) if r.sales and (not before or set(r.sales) <= set(carried))]
    runs = [run, *sorted({r.run_id for r in elsewhere})] if not before else [run]
    rows = _sales(c, runs, a["entity_id"], cur, first, last, extra=[r.match_id for r in elsewhere] if not before else [], more=begun and _behind(c, runs, begun))
    here, others = [r for r in rows if owner(r) == a["id"]], []
    alone, met = [], set()
    if before:  # what was open is followed by its own number, whatever the new run says about its account
        for r in here:  # a sale of an earlier period that came after that period was proved
            if r.day < first and r.id not in old and r.whole and first <= r.came <= last and r.match_id not in met:
                met.add(r.match_id)
                alone.append(SimpleNamespace(day=r.came, amount=r.taken, fee=r.fee, vat=r.vat, reference="", deposit=r.deposit))
        here = [r for r in here if r.day >= first]
        if old:
            others = [str(r[0]) for r in c.execute(text("select r.id from recon_run r where r.id in (select l.run_id from match_line l where l.txn_id = any(cast(:i as bigint[]))) and r.status = 'finished' and r.id <> :r order by r.created_at desc"), {"i": list(old), "r": run})]
        if carried:
            here += _sales(c, [run, *others], a["entity_id"], cur, first, last, only=carried)
    known = {r.txn_id for r in elsewhere}
    alone += [r for r in _alone(c, run, cur, first, last) if r.id not in known and owner(r) == a["id"]]
    settled = _settled(c, [run, *others], cur, last)
    mine = [x for (r, _), x in settled.items() if r == run and x.rest and (x.began >= first or x.lines & set(was))]
    parts, done, order = {}, {}, {r: i for i, r in enumerate([run, *others])}
    for i in was:
        found = sorted((x for x in settled.values() if i in x.lines), key=lambda x: order[x.run])
        if found and found[0].rest and found[0] not in mine:
            mine.append(found[0])
        elif found and not found[0].rest:
            done[i] = found[0]
    of = shares(c, [x.settlement for x in (*mine, *done.values())])
    own = lambda x: [(p, r) for p, r in zip(of[x.settlement], split(of[x.settlement], x.rest, cur)) if owner(p) == a["id"]]
    total = lambda x, k: sum((getattr(p, k) for p, _ in own(x)), Decimal(0))
    for x in mine:
        if own(x):
            key = next((i for i in was if i in x.lines), x.key)
            parts[key] = SimpleNamespace(day=x.day, label=x.label, arrived=total(x, "gross") - sum(r for _, r in own(x)), fee=total(x, "fee"), vat=total(x, "vat"))
    ended = {i: SimpleNamespace(day=x.done, fee=total(x, "fee"), vat=total(x, "vat")) for i, x in done.items()}
    return {"rows": here, "alone": alone, "parts": parts, "was": was, "ended": ended, "unplaced": [r for r in rows if r.day >= first and owner(r) is None and _fits(a, r.channel, r.card_channel, r.provider) is not False]}

def check_account(engine, person, account, first, last, balance=None):
    """Proves one sales account for a period, and freezes the answer."""
    person.need("recon.run")
    if last < first:
        raise CannotRun("The period must start before it ends")
    _wait(engine, person, account)
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        a = _account(c, account, "clearing")
        _open_month(c, a["entity_id"], last)
        before = _before(c, "account_check", account, first)
        run, cur = _card_run(c, a["entity_id"], first, last, True), a["company_currency"]
        booked = _light(c, "select id, entry_date as day, amount, reference || ' ' || document || ' ' || description as words from ledger_entry where entity_id = :e and account_code = :c and currency = :u and entry_date between :a and :b and not void order by entry_date, id", {"e": a["entity_id"], "c": a["code"], "u": cur, "a": first, "b": last})
        if not booked and balance is None:
            raise CannotRun("There are no ledger lines for this account in this period. Import the ledger file first.")
        closing, moved = _balance(c, a, cur, first, last, balance, before)
        old = c.execute(text("select txn_id, day, amount, why from account_check_line where check_id = :b order by id"), {"b": before["id"]}).all() if before else []
        totals, lines = prove(_data(c, a, run, cur, first, last, before), booked, first, last, closing, moved, before and before["totals"], old, bool(a["cash"]))
        if not booked and (totals["sales"]["system"] or totals["collected"]["system"]):  # a balance typed by hand proves nothing when no line was read from the books
            raise CannotRun("There are no ledger lines for this account in this period. Import the ledger file first.")
        i = c.execute(text("insert into account_check(org_id, entity_id, ledger_account_id, date_from, date_to, before_id, card_run_id, currency, ledger_balance, totals, created_by) values (:o, :e, :l, :a, :b, :p, :r, :u, :x, cast(:t as jsonb), :me) returning id"),
                      {"o": person.org_id, "e": a["entity_id"], "l": account, "a": first, "b": last, "p": before and before["id"], "r": run, "u": cur, "x": closing, "t": plain(totals), "me": person.user_id}).scalar()
        writer(c.connection.driver_connection, {"org_id": person.org_id, "check_id": i})("account_check_line", [("txn_id", "bigint"), ("day", "date"), ("amount", "numeric"), ("why", "text"), ("carried", "boolean")], lines)
    count_again(engine, person, "books")
    return check(engine, person, str(i))


CHECK = """select k.id, k.entity_id, e.name as company, k.ledger_account_id, a.code, a.name, a.channel, a.cash, k.date_from, k.date_to, k.card_run_id, k.before_id, k.currency, k.ledger_balance, k.totals, k.created_at, u.name as "by"
    from account_check k join ledger_account a on a.id = k.ledger_account_id join legal_entity e on e.id = k.entity_id join app_user u on u.id = k.created_by"""


def checks(engine, person, entity=None):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [{**r, "totals": {k: v for k, v in r["totals"].items() if k not in ("days", "deposits")}} for r in c.execute(text(CHECK + " where cast(:e as uuid) is null or k.entity_id = :e order by k.created_at desc, k.id limit :n"), {"e": entity, "n": PAGE}).mappings()]


def check(engine, person, i):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text(CHECK + " where k.id = :i"), {"i": i}).mappings().first()
        return r and dict(r)


def check_lines(engine, person, i, after=0):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"select l.id, l.txn_id, l.day, l.amount, l.why, l.carried, t.reference, t.currency, b.name as branch, {SOURCE.format(t='t.id')} as source from account_check_line l left join txn t on t.id = l.txn_id left join terminal m on m.id = t.terminal_id left join branch b on b.id = coalesce(t.branch_id, m.branch_id) where l.check_id = :i and l.id > :a order by l.id limit :n"), {"i": i, "a": after, "n": PAGE}).mappings()]


# ------------------------------------------------------------ a ledger account against its bank account

def _statement_balance(c, account, last):
    """The balance the bank itself printed on its last line, when the statement was read without a break and ends with the last line we know."""
    end = c.execute(text(f"select max(txn_date) from txn t where t.side = 'bank' and t.bank_account_id = :b and t.txn_date <= :l and {LIVE}"), {"b": account, "l": last}).scalar()
    r = end and c.execute(text("select b.notes #>> '{balance,last,amount}' as amount, b.file_name from import_batch b join data_source s on s.id = b.source_id where s.bank_account_id = :b and b.status = 'finished' and b.notes #>> '{balance,last,day}' = :d order by b.created_at desc limit 1"), {"b": account, "d": end.isoformat()}).first()
    return (Decimal(r.amount), f"the last line of {r.file_name}") if r and r.amount else (None, "")


def compare_bank(engine, person, account, first, last, ledger_balance=None, bank_balance=None):
    person.need("recon.run")
    if last < first:
        raise CannotRun("The period must start before it ends")
    _wait(engine, person, account)
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        a = _account(c, account, "bank")
        _open_month(c, a["entity_id"], last)
        cur, card_run, before = a["bank_currency"], _card_run(c, a["entity_id"], first, last), _before(c, "ledger_run", account, first)
        minor = lambda x: Money.of(x, cur).minor
        real = lambda x: Money(x, cur).amount
        v = {"e": a["entity_id"], "c": a["code"], "u": cur, "a": first, "b": last, "k": a["bank_account_id"], "p": before and before["id"]}
        E = [eng.Line(r.id, r.entry_date, minor(r.amount), r.reference, r.document, r.description, r.old) for r in c.execute(text("select x.id, x.entry_date, x.amount, x.reference, x.document, x.description, o.id is not null as old from ledger_entry x left join (select entry_id as id from ledger_open where run_id = :p and entry_id is not null union select l.entry_id from ledger_match_line l join ledger_match m on m.id = l.match_id where m.run_id = :p and not m.final and l.entry_id is not null) o on o.id = x.id where x.entity_id = :e and x.account_code = :c and x.currency = :u and not x.void and (x.entry_date between :a and :b or o.id is not null) order by x.id"), v)]
        B = [eng.Line(r.id, r.txn_date, minor(r.amount), r.reference, "", r.description, r.old) for r in c.execute(text(f"select t.id, t.txn_date, t.amount, t.reference, t.description, o.id is not null as old from txn t left join (select txn_id as id from ledger_open where run_id = :p and txn_id is not null union select l.txn_id from ledger_match_line l join ledger_match m on m.id = l.match_id where m.run_id = :p and not m.final and l.txn_id is not null) o on o.id = t.id where t.side = 'bank' and t.bank_account_id = :k and t.currency = :u and t.amount <> 0 and (t.txn_date between :a and :b or o.id is not null) and {LIVE} order by t.id"), v)]
        if not E and not B:
            raise CannotRun("There are no lines of this account in this period. Import the ledger file and the bank statement first.")
        if not [e for e in E if not e.carried]:
            raise CannotRun("There are no ledger lines for this account in this period. Import the ledger file first.")
        cards = [eng.Card(r.id, r.lines, minor(r.gross), minor(r.fee), minor(r.vat), r.label) for r in c.execute(text("""select m.id, array_agg(distinct b.txn_id) as lines, min(s.gross) as gross, min(s.fee) as fee, min(s.vat) as vat, min(s.label) as label from recon_match m
            join lateral (select sum(g.gross) as gross, sum(g.fee) as fee, sum(g.vat) as vat, string_agg(g.label, ', ' order by g.id) as label from match_line l join settlement g on g.id = l.settlement_id where l.match_id = m.id and l.side = 'left') s on s.gross is not null
            join match_line b on b.match_id = m.id and b.side = 'right' join txn t on t.id = b.txn_id where m.run_id = :r and b.run_id = :r and m.step = 3 and m.final and t.bank_account_id = :k and t.currency = :u group by m.id order by m.id"""), {"r": card_run, "k": a["bank_account_id"], "u": cur})] if card_run else []
        decided = [SimpleNamespace(id=r.id, entries=r.entries or [], lines=r.lines or [], why=r.reason) for r in c.execute(text("select d.id, d.reason, array_agg(l.entry_id) filter (where l.entry_id is not null) as entries, array_agg(l.txn_id) filter (where l.txn_id is not null) as lines from ledger_decision d join ledger_decision_verdict v on v.decision_id = d.id and v.approved join ledger_decision_line l on l.decision_id = d.id where d.ledger_account_id = :a group by d.id, d.reason, d.created_at order by d.created_at, d.id"), {"a": account})]
        out = eng.compare(E, B, cards, decided, last)
        again = c.execute(text("select coalesce(sum(difference), 0) from ledger_match where run_id = :p and not final"), v).scalar() if before else Decimal(0)
        closing, moved = _balance(c, a, cur, first, last, ledger_balance, before)
        stated, where = (Money.of(bank_balance, cur).amount, "typed by a person") if bank_balance is not None else _statement_balance(c, a["bank_account_id"], last)
        inputs = [dict(r) for r in c.execute(text("select distinct b.id::text as import, b.file_name as file, b.sha256 from import_batch b join source_row s on s.batch_id = b.id where s.id in (select source_row_id from ledger_entry where id = any(cast(:e as bigint[])) union select source_row_id from txn_source where txn_id = any(cast(:b as bigint[]))) order by 2, 1"), {"e": [x.id for x in E], "b": [x.id for x in B]}).mappings()]
        run = c.execute(text("insert into ledger_run(org_id, entity_id, ledger_account_id, bank_account_id, date_from, date_to, before_id, card_run_id, currency, ledger_balance, bank_balance, bank_balance_from, inputs, created_by) values (:o, :e, :l, :k, :a, :b, :p, :r, :u, :x, :y, :w, cast(:i as jsonb), :me) returning id"),
                        {**v, "o": person.org_id, "l": account, "r": card_run, "x": closing, "y": stated, "w": where, "i": plain(inputs), "me": person.user_id}).scalar()
        raw = c.connection.driver_connection
        put = writer(raw, {"org_id": person.org_id, "run_id": run})
        with raw.cursor() as k:
            ids = [r[0] for r in k.execute("select nextval(pg_get_serial_sequence('ledger_match', 'id')) from generate_series(1, %s)", [len(out.pairs)]).fetchall()]
        put("ledger_match", [("id", "bigint"), ("rule", "text"), ("final", "boolean"), ("difference", "numeric"), ("why", "text"), ("card_match_id", "bigint"), ("decision_id", "uuid")], ([i, p.rule, p.final, real(p.difference), p.why, p.card, p.decision] for i, p in zip(ids, out.pairs)))
        both = [("entry_id", "bigint"), ("txn_id", "bigint"), ("amount", "numeric")]
        put("ledger_match_line", [("match_id", "bigint"), *both], (r for i, p in zip(ids, out.pairs) for r in (*([i, x.id, None, real(x.minor)] for x in p.entries), *([i, None, x.id, real(x.minor)] for x in p.lines))))
        put("ledger_open", [*both, ("class", "text"), ("why", "text"), ("carried", "boolean"), ("card_match_id", "bigint")], ([x.id if s == "ledger" else None, x.id if s == "bank" else None, real(x.minor), cls, why, x.carried, card] for s, x, cls, why, card in out.open))
        c.execute(text("update ledger_run set status = 'finished', finished_at = clock_timestamp(), totals = cast(:t as jsonb) where id = :r"), {"t": plain(_bridge(out, real, closing, stated, moved, before, E, B, again)), "r": run})
    count_again(engine, person, "books")
    return bank_run(engine, person, str(run))


def _bridge(out, real, ledger, bank, moved, before, E, B, again):
    """From the balance of the ledger to the balance of the bank, one reason after the other."""
    parts = defaultdict(lambda: [0, 0])
    for side, x, cls, *_ in out.open:
        p = parts[side, cls]
        p[0] += 1
        p[1] += x.minor
    agreed = sum(p.difference for p in out.pairs if p.rule == "M")  # two people accepted it, and that is not a fee
    pairs = sum(p.difference for p in out.pairs) - agreed
    kept = Decimal(before["totals"]["fees_outside"]) - again if before else Decimal(0)
    agreed = real(agreed) + (Decimal(before["totals"].get("agreed", 0)) if before else 0)
    steps = [{"side": s, "class": k, "count": n, "amount": str(real(m if s == "bank" else -m))} for (s, k), (n, m) in sorted(parts.items())]
    apart = kept + real(pairs)
    known = sum((Decimal(s["amount"]) for s in steps), apart + agreed)
    left = None if ledger is None or bank is None else bank - ledger - known
    new = lambda xs: [x for x in xs if not x.carried]
    return {"entries": {"count": len(new(E)), "amount": str(moved)}, "lines": {"count": len(new(B)), "amount": str(real(sum(x.minor for x in new(B))))}, "matched": {"entries": sum(len(p.entries) for p in out.pairs if p.final), "lines": sum(len(p.lines) for p in out.pairs if p.final)}, "suggested": sum(not p.final for p in out.pairs),
            "steps": steps, "fees_outside": str(apart), "agreed": str(agreed), "carried": sum(x.carried for _, x, *_ in out.open), "open": len(out.open), "unexplained": None if left is None else str(left)}


RUN = """select r.id, r.entity_id, e.name as company, r.ledger_account_id, a.code, a.name, b.bank_name, b.number, r.bank_account_id, r.date_from, r.date_to, r.before_id, r.card_run_id, r.currency, r.ledger_balance, r.bank_balance, r.bank_balance_from, r.totals, r.inputs, r.created_at, u.name as "by"
    from ledger_run r join ledger_account a on a.id = r.ledger_account_id join bank_account b on b.id = r.bank_account_id join legal_entity e on e.id = r.entity_id join app_user u on u.id = r.created_by where r.status = 'finished'"""


def bank_runs(engine, person, entity=None):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(RUN + " and (cast(:e as uuid) is null or r.entity_id = :e) order by r.created_at desc, r.id limit :n"), {"e": entity, "n": PAGE}).mappings()]


def bank_run(engine, person, run):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text(RUN + " and r.id = :r"), {"r": run}).mappings().first()
        if not r:
            return None
        rules = c.execute(text("select rule, final, count(*) as count from ledger_match where run_id = :r group by 1, 2 order by 1, 2"), {"r": run}).mappings()
        return {**r, "rules": [{**x, "name": eng.RULES[x["rule"]]} for x in rules]}


ONE = f"""jsonb_build_object('id', coalesce(x.id, t.id), 'side', case when x.id is null then 'bank' else 'ledger' end, 'day', coalesce(x.entry_date, t.txn_date), 'amount', l.amount::text, 'reference', coalesce(nullif(x.reference, ''), nullif(x.document, ''), t.reference), 'words', coalesce(x.description, t.description), 'source', coalesce({ENTRY_SOURCE.format(e='x')}, {SOURCE.format(t='t.id')}))"""


def bank_open(engine, person, run, after=0, kind=None, side=None):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"""select l.id, l.class, l.why, l.carried, l.amount, {ONE} as line from ledger_open l left join ledger_entry x on x.id = l.entry_id left join txn t on t.id = l.txn_id
            where l.run_id = :r and l.id > :a and (cast(:k as text) is null or l.class = :k) and (cast(:s as text) is null or (l.entry_id is not null) = (:s = 'ledger')) order by l.id limit :n"""), {"r": run, "a": after, "k": kind, "s": side, "n": PAGE}).mappings()]


def bank_matches(engine, person, run, after=0, final=None):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"""with m as (select * from ledger_match where run_id = :r and id > :a and (cast(:f as boolean) is null or final = :f) order by id limit :n)
            select m.id, m.rule, m.final, m.difference, m.why, (select jsonb_agg({ONE} order by l.entry_id, l.txn_id) from ledger_match_line l left join ledger_entry x on x.id = l.entry_id left join txn t on t.id = l.txn_id where l.match_id = m.id) as lines from m order by m.id"""), {"r": run, "a": after, "f": final, "n": 50}).mappings()]


def propose_match(engine, person, run, entries, lines, reason):
    """Whole lines that are open or only suggested in the newest run of the account."""
    person.need("decision.propose")
    entries, lines = sorted(set(entries)), sorted(set(lines))
    if len(entries) + len(lines) < 1:
        raise NotPossible("Choose at least one line")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select ledger_account_id, currency from ledger_run where id = :r and status = 'finished'"), {"r": run}).first()
        if not r:
            raise NotPossible("This run was not found")
        got = c.execute(text("""select entry_id, txn_id, amount from ledger_open where run_id = :r and (entry_id = any(cast(:e as bigint[])) or txn_id = any(cast(:l as bigint[])))
            union all select l.entry_id, l.txn_id, l.amount from ledger_match_line l join ledger_match m on m.id = l.match_id where l.run_id = :r and not m.final and (l.entry_id = any(cast(:e as bigint[])) or l.txn_id = any(cast(:l as bigint[])))"""), {"r": run, "e": entries, "l": lines}).all()
        if len(got) != len(entries) + len(lines):
            raise NotPossible("Choose lines that are still open in this run")
        busy = c.execute(text("select 1 from ledger_decision_line l left join ledger_decision_verdict v on v.decision_id = l.decision_id where coalesce(v.approved, true) and (l.entry_id = any(cast(:e as bigint[])) or l.txn_id = any(cast(:l as bigint[]))) limit 1"), {"e": entries, "l": lines}).first()
        if busy:
            raise NotPossible("One of these lines already belongs to a decision")
        gap = sum(x.amount for x in got if x.txn_id) - sum(x.amount for x in got if x.entry_id)
        d = c.execute(text("insert into ledger_decision(org_id, ledger_account_id, kind, currency, difference, reason, created_by) values (:o, :a, 'match', :u, :g, :w, :me) returning id"), {"o": person.org_id, "a": r.ledger_account_id, "u": r.currency, "g": gap, "w": reason, "me": person.user_id}).scalar()
        # all lines at once, so the database can say which month the match belongs to
        c.execute(text("insert into ledger_decision_line(org_id, decision_id, entry_id, txn_id, amount) select :o, :d, x.* from unnest(cast(:e as bigint[]), cast(:t as bigint[]), cast(:a as numeric[])) as x"), {"o": person.org_id, "d": d, "e": [x.entry_id for x in got], "t": [x.txn_id for x in got], "a": [x.amount for x in got]})
    return {"id": str(d), "difference": gap}


def decide_match(engine, person, decision, approved, note=""):
    person.need("decision.approve")
    with work(engine, person.org_id, person.user_id) as c:
        by = c.execute(text("select created_by from ledger_decision where id = :d"), {"d": decision}).scalar()
        if not by:
            raise NotPossible("This decision was not found")
        need_second_person(by, person.user_id)
        c.execute(text("insert into ledger_decision_verdict(org_id, decision_id, approved, note, decided_by) values (:o, :d, :a, :n, :u)"), {"o": person.org_id, "d": decision, "a": approved, "n": note, "u": person.user_id})


def decisions(engine, person):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"""select d.id, a.code, a.name, d.currency, d.difference, d.reason, u.name as "by", d.created_by, d.created_at, v.approved, v.note, w.name as decided_by, (select jsonb_agg({ONE} order by l.entry_id, l.txn_id) from ledger_decision_line l left join ledger_entry x on x.id = l.entry_id left join txn t on t.id = l.txn_id where l.decision_id = d.id) as lines
            from ledger_decision d join ledger_account a on a.id = d.ledger_account_id join app_user u on u.id = d.created_by left join ledger_decision_verdict v on v.decision_id = d.id left join app_user w on w.id = v.decided_by order by v.decision_id is not null, d.created_at desc limit :n"""), {"n": PAGE}).mappings()]


def accounts_seen(engine, person):
    """The account codes in the imported files that nobody has named yet."""
    person.need("reference.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("select x.entity_id, x.account_code as code, x.currency, count(*) as lines, sum(x.amount) as amount, min(x.entry_date) as first, max(x.entry_date) as last from ledger_entry x where not x.void and not exists (select 1 from ledger_account a where a.entity_id = x.entity_id and a.code = x.account_code) group by 1, 2, 3 order by 2 limit :n"), {"n": PAGE}).mappings()]
