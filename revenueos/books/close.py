"""Closing a month: what is finished, what is still open, the approval of a second person, and one report."""
import calendar, hashlib, json
from datetime import date
from decimal import Decimal

from sqlalchemy import text

from ..audit import tables as history
from ..core.db import lock, work
from ..identity.permissions import need_second_person
from ..reporting.sheets import Book, Sheet
from ..matching.service import SOURCE
from .service import CHECK, NotPossible, PAGE, RUN as BANK_RUN, _card_run, plain
from . import journal

HISTORY = """select p.id, p.month, p.kind, p.note, p.state, p.created_by, u.name as "by", p.created_at, v.approved, v.note as answer, w.name as decided_by, v.created_at as decided_at
    from period_close p join app_user u on u.id = p.created_by left join period_close_verdict v on v.close_id = p.id left join app_user w on w.id = v.decided_by where p.entity_id = :e"""


def _end(month):
    return month.replace(day=calendar.monthrange(month.year, month.month)[1])


def _state(c, entity, month):
    """One line for each thing that must be finished. stop: the month cannot close. look: it can, with a written reason."""
    last, out = _end(month), []
    put = lambda key, state, name="", count=0, amount=None, currency=None, link=None: out.append({"key": key, "state": state, "name": name, "count": count, "amount": None if amount is None else str(amount), "currency": currency, "link": link and str(link)})
    v = {"e": entity, "a": month, "b": last}
    company = c.execute(text("select name, currency from legal_entity where id = :e"), {"e": entity}).first()
    if not company:
        raise NotPossible("This company was not found")
    # every file with rows of this company in this month, read once from the rows themselves
    parts = c.execute(text("""select b.id, b.source_id, coalesce(b.taken_back_at, b.finished_at) as finished_at, '' as code, count(*) filter (where not t.void) as n from txn t join txn_source l on l.txn_id = t.id join source_row r on r.id = l.source_row_id join import_batch b on b.id = r.batch_id where t.entity_id = :e and t.txn_date between :a and :b group by 1, 2, 3
            union all select b.id, b.source_id, coalesce(b.taken_back_at, b.finished_at), x.account_code, count(*) filter (where not x.void) from ledger_entry x join source_row r on r.id = x.source_row_id join import_batch b on b.id = r.batch_id where x.entity_id = :e and x.entry_date between :a and :b group by 1, 2, 3, 4"""), v).all()
    sources = c.execute(text("select s.id, s.name, s.kind, s.bank_account_id from data_source s left join bank_account k on k.id = s.bank_account_id where s.active and coalesce(s.entity_id, k.entity_id) = :e order by s.kind, s.name"), v).all()
    for s in sources:
        n = sum(p.n for p in parts if p.source_id == s.id)
        put("file", "ok" if n else "look", s.name, n)
    run = c.execute(text("select id, created_at, decided from recon_run where entity_id = :e and status = 'finished' and date_from <= :a and date_to >= :b order by counts_since(id) desc limit 1"), v).first()
    if not run:
        put("run", "stop")
    else:
        newer = len({p.id for p in parts if not p.code and p.finished_at > run.created_at})
        # what two people decided about this month must be inside the result that is closed, and nothing that they took back
        used = run.decided.get("decisions", [])
        late = c.execute(text("""select count(*) from decision d where d.entity_id = :e and d.kind <> 'undo' and (cast(d.id as text) = any(:used)) <> decision_stands(d.id) and exists (select 1 from decision_months(d.id) m where m = :a)"""), {**v, "used": used}).scalar()
        put("run", "stop" if newer or late else "ok", "file added later" if newer else "decision made later" if late else "", newer or late, link=run.id)
        for x in c.execute(text("""select case when o.class in ('unresolved variance', 'potential leakage') then 'problems' when o.class = 'confirmed loss' then 'losses' else 'waiting' end as key, coalesce(t.currency, g.currency) as currency, count(*) as n, sum(abs(o.amount)) as amount from open_item o left join txn t on t.id = o.txn_id left join settlement g on g.id = o.settlement_id
                where o.run_id = :r and o.class <> 'not card money' and coalesce(t.txn_date, g.due) between :a and :b group by 1, 2 order by 1, 2"""), {**v, "r": run.id}):
            put(x.key, "look" if x.key == "problems" else "ok", "", x.n, x.amount, x.currency, run.id)
        n = c.execute(text("select count(*) from recon_match where run_id = :r and not final"), {"r": run.id}).scalar()
        if n:
            put("suggestions", "look", "", n, link=run.id)
    waiting = c.execute(text("""select (select count(*) from decision d left join decision_verdict v on v.decision_id = d.id where d.entity_id = :e and v.decision_id is null) + (select count(*) from ledger_decision d join ledger_account a on a.id = d.ledger_account_id left join ledger_decision_verdict v on v.decision_id = d.id where a.entity_id = :e and v.decision_id is null)
        + (select count(*) from fee_claim k join recon_run r on r.id = k.run_id left join fee_claim_decision v on v.claim_id = k.id where r.entity_id = :e and v.claim_id is null)"""), v).scalar()
    put("decisions", "look" if waiting else "ok", "", waiting)
    accounts = c.execute(text("select * from ledger_account where entity_id = :e and active and role in ('clearing', 'bank') order by role desc, code"), v).mappings().all()
    if not accounts:
        put("ledger", "look")
    for a in accounts:
        name, table, key = f"{a['code']} {a['name']}", ("account_check" if a["role"] == "clearing" else "ledger_run"), ("sales_account" if a["role"] == "clearing" else "bank_account")
        r = c.execute(text(f"select id, currency, totals, created_at, date_from, before_id, card_run_id from {table} where ledger_account_id = :i and date_to = :b {'' if a['role'] == 'clearing' else 'and status = ' + chr(39) + 'finished' + chr(39)} order by created_at desc limit 1"), {"i": a["id"], "b": last}).first()
        if not r:
            put(key, "stop", name)
            continue
        done = "" if a["role"] == "clearing" else "and status = 'finished'"
        mine = {s.id for s in sources if s.bank_account_id == a["bank_account_id"]} if a["role"] == "bank" else {p.source_id for p in parts if not p.code}
        newer = any(p.finished_at > r.created_at for p in parts if p.code == a["code"] or p.source_id in mine)
        newer = newer or a["role"] == "bank" and c.execute(text("select exists (select 1 from ledger_decision d join ledger_decision_verdict v on v.decision_id = d.id and v.approved where d.ledger_account_id = :i and v.created_at > :t and ledger_decision_month(d.id) = :m)"), {"i": a["id"], "t": r.created_at, "m": month}).scalar()  # a match was approved after the proof
        newer = newer or a["role"] == "clearing" and str(r.card_run_id) != str(_card_run(c, entity, r.date_from, last))  # the sales were matched again
        newer = newer or r.before_id != c.execute(text(f"select id from {table} where ledger_account_id = :i and date_to = cast(:d as date) - 1 {done} order by created_at desc limit 1"), {"i": a["id"], "d": r.date_from}).scalar()  # the period before was proved again
        since = c.execute(text(f"with recursive back as (select id, date_from, before_id from {table} where id = :i union all select t.id, t.date_from, t.before_id from {table} t join back b on t.id = b.before_id) select min(date_from) from back"), {"i": r.id}).scalar()
        if a["role"] == "bank":
            n = c.execute(text("select count(*) from ledger_match where run_id = :r and not final"), {"r": r.id}).scalar()
            if n:
                put("suggestions", "look", name, n, link=None)
            # two equal balances say nothing about lines that are still open: each kind has its own line, with its number and amount
            for x in c.execute(text("select case when class = 'timing difference' then 'in_transit' when class = 'not on the statement' then 'not_on_statement' else 'not_booked' end as key, count(*) as n, sum(abs(amount)) as amount from ledger_open where run_id = :r group by 1 order by 1"), {"r": r.id}):
                put(x.key, "ok" if x.key == "in_transit" else "look", name, x.n, x.amount, r.currency, r.id)
            rest = abs(Decimal(r.totals["fees_outside"])) + abs(Decimal(r.totals.get("agreed", 0)))
            if rest:
                put("fees_to_book", "look", name, 0, rest, r.currency, r.id)
        gap = r.totals["difference"] if a["role"] == "clearing" else r.totals["unexplained"]
        good = gap is not None and not Decimal(gap) and (a["role"] == "bank" or r.totals["proved"] and not r.totals["reasons"])
        put(key, "stop" if newer else "ok" if good and since <= month else "look", name + (" (prove it again)" if newer else f" (only from {since})" if since > month else ""), 0, gap, r.currency, r.id)
    return {"company": company.name, "currency": company.currency, "month": month.isoformat(), "items": out, "can_close": not any(x["state"] == "stop" for x in out), "needs_note": any(x["state"] == "look" for x in out)}


def _print(state):
    return hashlib.sha256(json.dumps(state["items"], sort_keys=True).encode()).hexdigest()


def month(engine, person, entity, m):
    person.need("recon.read")
    m = m.replace(day=1)
    with work(engine, person.org_id, person.user_id) as c:
        state = _state(c, entity, m)
        past = [dict(r) for r in c.execute(text(HISTORY + " order by p.created_at desc limit :n"), {"e": entity, "n": PAGE}).mappings()]
        closed = c.execute(text("select distinct p.month from period_close p where p.entity_id = :e and period_is_closed(p.org_id, p.entity_id, p.month) order by 1"), {"e": entity}).scalars().all()
    return {**state, "closed": m in closed, "closed_months": closed, "waiting": next((p for p in past if p["approved"] is None and p["month"] == m), None), "history": [{k: v for k, v in p.items() if k != "state"} for p in past]}


def requests(engine, person):
    """The months that wait for a second person, in every company."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("""select p.id, p.entity_id, e.name as company, p.month, p.kind, p.note, p.created_by, u.name as "by", p.created_at from period_close p join legal_entity e on e.id = p.entity_id join app_user u on u.id = p.created_by
            where not exists (select 1 from period_close_verdict v where v.close_id = p.id) order by p.created_at limit :n"""), {"n": PAGE}).mappings()]


def _later(c, entity, m):
    return c.execute(text("select 1 from period_close p where p.entity_id = :e and p.month > :m and period_is_closed(p.org_id, p.entity_id, p.month) limit 1"), {"e": entity, "m": m}).first()


def ask(engine, person, entity, m, kind, note):
    person.need("decision.propose")
    m = m.replace(day=1)
    with work(engine, person.org_id, person.user_id) as c:
        lock(c, entity)
        state = _state(c, entity, m)
        closed = c.execute(text("select period_is_closed(cast(:o as uuid), cast(:e as uuid), :m)"), {"o": person.org_id, "e": entity, "m": m}).scalar()
        if c.execute(text("select 1 from period_close p left join period_close_verdict v on v.close_id = p.id where p.entity_id = :e and p.month = :m and v.close_id is null"), {"e": entity, "m": m}).first():
            raise NotPossible("This month already waits for a second person")
        if (kind == "close") == closed:
            raise NotPossible("This month is already closed" if closed else "This month is not closed")
        if kind == "close":
            if not state["can_close"]:
                raise NotPossible("Some steps must be finished before this month can close")
            if state["needs_note"] and not note.strip():
                raise NotPossible("Some items are still open. Write why the month can close with them")
        elif _later(c, entity, m):
            raise NotPossible("A later month is closed. Open that one first")
        return {"id": str(c.execute(text("insert into period_close(org_id, entity_id, month, kind, note, state, created_by) values (:o, :e, :m, :k, :n, cast(:s as jsonb), :u) returning id"), {"o": person.org_id, "e": entity, "m": m, "k": kind, "n": note, "s": plain(state), "u": person.user_id}).scalar())}


def answer(engine, person, i, approved, note=""):
    person.need("decision.approve")
    with work(engine, person.org_id, person.user_id) as c:
        p = c.execute(text("select p.*, v.close_id as done from period_close p left join period_close_verdict v on v.close_id = p.id where p.id = :i"), {"i": i}).mappings().first()
        if not p or p["done"]:
            raise NotPossible("This was not found, or it is already decided")
        need_second_person(p["created_by"], person.user_id)
        lock(c, p["entity_id"])
        if approved and p["kind"] == "reopen" and _later(c, p["entity_id"], p["month"]):
            raise NotPossible("A later month is closed. Open that one first")
        if approved and p["kind"] == "close" and _print(_state(c, p["entity_id"], p["month"])) != _print(p["state"]):
            raise NotPossible("Something changed after this was asked. Refuse it, look at the list, and ask again")
        c.execute(text("insert into period_close_verdict(org_id, close_id, approved, note, decided_by) values (:o, :i, :a, :n, :u)"), {"o": person.org_id, "i": i, "a": approved, "n": note, "u": person.user_id})
    history.seal(engine, person)


SAYS = {"file": "File", "run": "Sales matched", "problems": "Open problems", "losses": "Accepted losses", "waiting": "Waiting for the bank or the next file", "suggestions": "Suggestions nobody confirmed", "decisions": "Decisions that wait for a second person", "ledger": "No ledger account is set up", "sales_account": "Sales account", "bank_account": "Bank account", "in_transit": "Booked in the last days, the bank shows it later", "not_on_statement": "Booked, but the bank does not show it", "not_booked": "On the statement, but not booked", "fees_to_book": "Fees and agreed differences that are not booked"}
STATE = {"ok": "Finished", "look": "Look at this", "stop": "Missing"}
WHAT = {"opening balance": "The opening balance differs", "sales not booked": "Sales that are not in the ledger", "booked without sales": "In the ledger without a sale", "amount": "Another amount than the sales", "fees left on the account": "The provider's fees were not taken out of this account", "collection not booked": "Collected, but not in the ledger", "booked without a collection": "Booked as collected, but the bank did not pay it", "collection amount": "Another amount than the bank paid"}


def report(engine, person, entity, m, path):
    """The month in one Excel file: the list, every account, every open line and the entries to post."""
    person.need("report.read")
    m = m.replace(day=1)
    book = Book(path)
    try:
        with work(engine, person.org_id, person.user_id, steady=True) as c:
            state = _state(c, entity, m)
            past = c.execute(text(HISTORY + " and p.month = :m order by p.created_at"), {"e": entity, "m": m}).mappings().all()
            s = Sheet(book, "Month", [("Item", 38), ("Name", 44), ("State", 16), ("Records", 12), ("Amount", 18), ("Currency", 10)])
            s.add("Company", state["company"], bold=True)
            s.add("Month", f"{m:%B %Y}", bold=True)
            s.add()
            for x in state["items"]:
                s.add(SAYS[x["key"]], x["name"], STATE[x["state"]], x["count"], None if x["amount"] is None else Decimal(x["amount"]), x["currency"], currency=x["currency"])
            s.add()
            for p in past:
                s.add("Asked to close" if p["kind"] == "close" else "Asked to open again", f"{p['by']}, {p['created_at']:%Y-%m-%d %H:%M}. {p['note']}", "waits" if p["approved"] is None else "approved" if p["approved"] else "refused", bold=True)
                if p["approved"] is not None:
                    s.add("Decided by", f"{p['decided_by']}, {p['decided_at']:%Y-%m-%d %H:%M}. {p['answer']}")
            link = lambda key: [x["link"] for x in state["items"] if x["key"] == key and x["link"]]
            checks = [c.execute(text(CHECK + " where k.id = :i"), {"i": i}).mappings().one() for i in link("sales_account")]
            if checks:
                s = Sheet(book, "Sales accounts", [("Account", 12), ("Name", 30), ("Currency", 10), ("Opening", 16), ("Sales booked", 16), ("Collected booked", 16), ("Closing in the ledger", 18), ("Sales in the system", 18), ("Collected in the bank, with fees", 20), ("Expected closing", 18), ("Difference", 16), ("Sales not collected yet", 18), ("Proved", 10)])
                num = lambda v: None if v is None else Decimal(v)
                for k in checks:
                    t = k["totals"]
                    s.add(k["code"], k["name"], k["currency"], num(t["opening"]["ledger"]), num(t["sales"]["ledger"]), num(t["collected"]["ledger"]), num(t["closing"]["ledger"]), num(t["sales"]["system"]), num(t["collected"]["system"]), num(t["closing"]["expected"]), num(t["difference"]), num(t["waiting"]["amount"]), "yes" if t["proved"] and not t["reasons"] else "no", currency=k["currency"])
                s = Sheet(book, "Differences explained", [("Account", 12), ("Reason", 52), ("Date", 12), ("Amount", 16)])
                for k in checks:
                    for x in k["totals"]["reasons"]:
                        s.add(k["code"], WHAT.get(x["what"], x["what"]), date.fromisoformat(x["day"]) if x.get("day") else None, Decimal(x["amount"]), currency=k["currency"])
                s = Sheet(book, "Not collected yet", [("Account", 12), ("Sale date", 12), ("Reference", 22), ("Branch", 22), ("Amount", 16), ("Why", 60), ("From the month before", 14), ("File and row", 40)])
                for k in checks:
                    total = Decimal(0)
                    for x in c.execution_options(yield_per=5000).execute(text(f"select l.day, t.reference, b.name as branch, l.amount, l.why, l.carried, {SOURCE.format(t='t.id')} as source from account_check_line l left join txn t on t.id = l.txn_id left join terminal z on z.id = t.terminal_id left join branch b on b.id = coalesce(t.branch_id, z.branch_id) where l.check_id = :i order by l.day, l.id"), {"i": k["id"]}):
                        total += x.amount
                        s.add(k["code"], x.day, x.reference, x.branch, x.amount, x.why, "yes" if x.carried else "no", "; ".join(f"{f['file']}, row {f['row']}" for f in x.source or []), currency=k["currency"])
                    if total != Decimal(k["totals"]["waiting"]["amount"]):
                        raise AssertionError("The report does not equal the proof of the account")
            runs = [c.execute(text(BANK_RUN + " and r.id = :i"), {"i": i}).mappings().one() for i in link("bank_account")]
            if runs:
                s = Sheet(book, "Bank accounts", [("Account", 12), ("Step", 56), ("Lines", 10), ("Amount", 18), ("Currency", 10)])
                for r in runs:
                    t, cur = r["totals"], r["currency"]
                    line = lambda *v, **k: s.add(r["code"], *v, cur, currency=cur, **k)
                    line("Balance in the ledger", t["entries"]["count"], r["ledger_balance"], bold=True)
                    for x in t["steps"]:
                        line(("On the statement, not in the ledger: " if x["side"] == "bank" else "In the ledger, not on the statement: ") + x["class"], x["count"], Decimal(x["amount"]))
                    line("Fees taken before the deposit and not booked", None, Decimal(t["fees_outside"]))
                    if Decimal(t.get("agreed", 0)):
                        line("Differences that two people accepted, not booked", None, Decimal(t["agreed"]))
                    line("Not explained", None, None if t["unexplained"] is None else Decimal(t["unexplained"]))
                    line("Balance in the bank", t["lines"]["count"], r["bank_balance"], bold=True)
                s = Sheet(book, "Open bank lines", [("Account", 12), ("Side", 12), ("Date", 12), ("Reference", 24), ("Description", 44), ("Amount", 16), ("Kind", 24), ("Why", 60), ("From before", 12)])
                for r in runs:
                    for x in c.execution_options(yield_per=5000).execute(text("select o.txn_id, coalesce(e.entry_date, t.txn_date) as day, coalesce(nullif(e.reference, ''), e.document, t.reference) as ref, coalesce(e.description, t.description) as words, o.amount, o.class, o.why, o.carried from ledger_open o left join ledger_entry e on e.id = o.entry_id left join txn t on t.id = o.txn_id where o.run_id = :r order by o.id"), {"r": r["id"]}):
                        s.add(r["code"], "bank" if x.txn_id else "ledger", x.day, x.ref, x.words, x.amount, x[5], x.why, "yes" if x.carried else "no", currency=r["currency"])
        if runs:
            s = Sheet(book, "Entries to post", [("Entry", 18), ("Date", 12), ("Account", 12), ("Name", 34), ("Debit", 16), ("Credit", 16), ("Memo", 60), ("Missing", 34)])
            for r in runs:
                for e in journal.entries(engine, person, str(r["id"]))["entries"]:
                    for x in e["lines"]:
                        s.add(e["id"], e["day"], x["account"], x["name"], x["debit"] or None, x["credit"] or None, x["memo"], ", ".join(e["missing"]), currency=e["currency"])
    except BaseException:
        book.drop()
        raise
    book.save()
    return f"Month end {state['company']} {m:%Y-%m}.xlsx"
