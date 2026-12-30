"""One run as an Excel file. Every sheet is counted while it is written, and the file is refused unless it equals the run."""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import text

from ..core.db import work
from ..matching.service import PAID_FOR, SOURCE
from .sheets import Book, Sheet

SIDE = {"pos": "Sales system", "provider": "Card provider", "settlement": "Expected deposits", "bank": "Bank statement"}
STEP = {1: "Sale to card record", 3: "Deposit to bank"}


ROW = SOURCE.format(t="t.id")


class DoesNotTie(RuntimeError):
    pass


def _where(source):
    return "; ".join(f"{s['file']}{' / ' + s['sheet'] if s['sheet'] else ''}, row {s['row']}" for s in source or [])


def write(engine, person, run_id, path):
    """Returns the name for the file, or None when the run is not found. A file that does not equal the run is not left behind."""
    book = Book(path)
    try:
        name = _write(engine, person, run_id, book)
    except BaseException:
        book.drop()
        raise
    if name:
        book.save()
    else:
        book.drop()
    return name


def _write(engine, person, run_id, book):
    person.need("report.read")
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        r = c.execute(text("select r.*, e.name as company, e.code, u.name as made_by from recon_run r join legal_entity e on e.id = r.entity_id join app_user u on u.id = r.created_by where r.id = :r and r.status = 'finished'"), {"r": run_id}).mappings().first()
        if not r:
            return None
        rows = lambda q: c.execution_options(yield_per=5000).execute(text(q), {"r": run_id, "a": r["date_from"], "b": r["date_to"]})
        seen = defaultdict(lambda: [set(), Decimal(0)])

        def count(currency, side, state, outside, i, amount):
            box = seen[currency, side, state, outside]
            box[0].add(i)
            box[1] += amount
        front = Sheet(book, "Summary", [("Item", 34), ("Currency", 10), ("State", 26), ("Records", 12), ("Amount", 18)], later=True)
        tie = Sheet(book, "Tie-out", [("Side", 22), ("Currency", 10), ("State", 26), ("Outside the period", 12), ("Records in the run", 12), ("Records in this file", 12), ("Amount in the run", 18), ("Amount in this file", 18), ("Difference", 14)], later=True)

        s = Sheet(book, "Differences", [("Step", 20), ("Side", 18), ("Date", 12), ("Reference", 20), ("Description", 34), ("Currency", 10), ("Amount", 16), ("State", 22), ("Explanation", 60), ("File and row", 40)])
        for x in rows(f"select o.step, o.side, coalesce(t.txn_date, g.due) as day, coalesce(t.reference, g.label) as name, coalesce(t.description, '') as words, coalesce(t.currency, g.currency) as cur, o.amount, o.class, f.sentence, {ROW} as source, coalesce(t.id, -g.id) as i from open_item o left join finding f on f.id = o.finding_id left join txn t on t.id = o.txn_id left join settlement g on g.id = o.settlement_id where o.run_id = :r order by o.id"):
            count(x.cur, x.side, x[7], False, x.i, x.amount)
            s.add(STEP[x.step], SIDE[x.side], x.day, x.name, x.words, x.cur, x.amount, x[7], x.sentence, _where(x.source), currency=x.cur)
        s = Sheet(book, "Matches", [("Match", 10), ("Step", 20), ("Rule", 8), ("State", 12), ("Side", 18), ("Date", 12), ("Reference", 20), ("Description", 30), ("Currency", 10), ("Amount used", 16), ("Difference of the match", 16), ("Why", 70), ("File and row", 40)])
        for x in rows(f"""select m.id, m.step, m.rule, m.final, m.difference, m.why, coalesce(t.side, 'settlement') as side, coalesce(t.txn_date, g.due) as day, coalesce(t.reference, g.label) as name, coalesce(t.description, '') as words, coalesce(t.currency, g.currency) as cur, l.amount, {ROW} as source, coalesce(t.id, -g.id) as i,
                coalesce(g.margin, p.outside, t.txn_date not between :a and :b) as outside from match_line l join recon_match m on m.id = l.match_id left join txn t on t.id = l.txn_id left join {PAID_FOR} p on p.txn_id = l.txn_id left join settlement g on g.id = l.settlement_id where l.run_id = :r and m.run_id = :r order by m.id, l.side, l.txn_id"""):
            count(x.cur, x.side, "matched" if x.final else "suggested", x.outside, x.i, x.amount)
            s.add(x.id, STEP[x.step], x.rule, "matched" if x.final else "suggested", SIDE[x.side], x.day, x.name, x.words, x.cur, x.amount, x.difference, x.why, _where(x.source), currency=x.cur)
        s = Sheet(book, "Expected deposits", [("Deposit", 10), ("Provider", 20), ("Due", 12), ("Currency", 10), ("Card records", 10), ("Gross", 16), ("Fee", 14), ("VAT on fee", 14), ("Net", 16), ("Still open", 16), ("Rule approved", 10)])
        for x in rows("select g.label, p.name, g.due, g.currency, g.sales, g.gross, g.fee, g.vat, g.net, coalesce(o.amount, 0) as open, g.approved from settlement g left join provider p on p.id = g.provider_id left join open_item o on o.run_id = g.run_id and o.settlement_id = g.id where g.run_id = :r and not g.margin order by g.id"):
            s.add(*x[:10], "yes" if x.approved else "no", currency=x.currency)
        s = Sheet(book, "Fee checks", [("Reference", 20), ("Date", 12), ("Provider", 20), ("Currency", 10), ("Records", 10), ("Charged on", 16), ("Fee agreed", 14), ("Fee charged", 14), ("Fee difference", 14), ("VAT agreed", 14), ("VAT charged", 14), ("Answer", 22), ("Reason", 60)])
        for x in rows("select coalesce(t.reference, g.label) as name, coalesce(t.txn_date, g.due) as day, p.name, a.currency, a.records, a.basis, a.expected, a.actual, a.variance, a.vat_expected, a.vat_actual, a.class, a.note from fee_assessment a left join txn t on t.id = a.txn_id left join settlement g on g.id = a.settlement_id left join provider p on p.id = a.provider_id where a.run_id = :r order by a.id"):
            s.add(*x, currency=x.currency)
        got = rows("select g.label, g.due, x.amount, x.currency, f.rate, x.expected, x.received, x.target, x.difference, x.final, x.why, g.id, t.id as t, g.margin, coalesce(p.outside, t.txn_date not between :a and :b) as outside from fx_difference x join settlement g on g.id = x.settlement_id join txn t on t.id = x.txn_id left join " + PAID_FOR + " p on p.txn_id = x.txn_id join fx_rate f on f.id = x.rate_id where x.run_id = :r order by g.id").all()
        if got:
            s = Sheet(book, "Other currency", [("Deposit", 10), ("Due", 12), ("Amount", 16), ("Currency", 10), ("Agreed rate", 12), ("Expected", 16), ("Received", 16), ("Received in", 10), ("Exchange difference", 16), ("State", 24), ("Why", 70)])
        for x in got:
            state = "paid in another currency" if x.final else "suggested"
            count(x.currency, "settlement", state, x.margin, -x.id, x.amount)
            count(x.target, "bank", state, x.outside, x.t, x.received)
            s.add(*x[:9], state, x.why, currency=x.target)
        s = Sheet(book, "Cases", [("Case", 8), ("Problem", 40), ("Class", 22), ("Status now", 16), ("Owner", 20), ("From", 12), ("To", 12), ("Items", 8), ("Currency", 10), ("Amount in this run", 18)])
        for x in rows("select k.id, k.title, s.class, k.status, u.name, s.day_from, s.day_to, s.items, k.currency, s.amount from exception_sighting s join exception_case k on k.id = s.case_id left join app_user u on u.id = k.owner_id where s.run_id = :r order by k.id"):
            s.add(*x, currency=x.currency or None)

        want = {}
        for currency, sides in r["totals"].items():
            for side, box in sides.items():
                for state, v in box.items():
                    for name, (outside, y) in ({state: (False, v)} if state != "outside the period" else {k: (True, y) for k, y in v.items()}).items():
                        if name != "total":
                            want[currency, side, name, outside] = (y["count"], Decimal(y["amount"]))
        for k in sorted({*want, *seen}, key=lambda k: (k[0], list(SIDE).index(k[1]), k[3], k[2])):
            (n, a), mine = want.get(k, (0, Decimal(0))), seen.get(k, [set(), Decimal(0)])
            tie.add(SIDE[k[1]], k[0], k[2], "yes" if k[3] else "no", n, len(mine[0]), a, mine[1], mine[1] - a, currency=k[0])
            if (n, a) != (len(mine[0]), mine[1]):
                raise DoesNotTie(f"The report does not equal the run: {SIDE[k[1]]}, {k[2]}, {k[0]}")
        for name, value in (("Company", r["company"]), ("Period", f"{r['date_from']} to {r['date_to']}"), ("Looked at as of", str(r["as_of"])), ("Run by", r["made_by"]), ("Run on", f"{r['created_at']:%Y-%m-%d %H:%M}"), ("Run number", str(r["id"])), ("Result fingerprint", r["result_print"])):
            front.add(name, None, value)
        for currency, sides in sorted(r["totals"].items()):
            for side in SIDE:
                if side in sides:
                    front.add()
                    front.add(SIDE[side], currency, "Total in the period", sides[side].get("total", {}).get("count", 0), Decimal(sides[side].get("total", {}).get("amount", "0")), currency=currency, bold=True)
                    for (cur, sd, state, outside), (n, a) in sorted(want.items(), key=lambda v: -abs(v[1][1])):
                        if (cur, sd, outside) == (currency, side, False):
                            front.add(None, currency, state, n, a, currency=currency)
        return f"Reconciliation {r['code']} {r['date_from']} to {r['date_to']}.xlsx"
