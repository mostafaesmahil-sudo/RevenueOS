"""One run as an Excel file that calculates itself: the records are plain values, and every total, match and difference is an ordinary formula.
The answers are saved next to the formulas, so the file is complete before Excel calculates, and it is refused unless it equals the run."""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import text

from ..core.db import work
from ..matching.service import PAID_FOR
from .excel import ROW, SIDE, DoesNotTie, _where
from .sheets import LAST_ROW, Book, F, Sheet
from .views import _book

ZERO = Decimal(0)
LARGE, FEW = 20_000, 50  # above this many rows a SUMIFS on every row makes Excel wait for minutes, so a match points at its cells instead
SHEET = {"pos": ("Sales", "F", "G", "H", "E"), "provider": ("Card", "F", "G", "H", "E"), "settlement": ("Deposits", "J", "K", "L", "D"), "bank": ("Bank", "E", "F", "G", "D")}  # amount, result, in the period, currency
PIECES = """select t.id, t.side, l.amount, case when m.final then 'matched' else 'suggested' end as state, coalesce(p.outside, t.txn_date not between :a and :b) as outside, m.id as match, m.step from match_line l join recon_match m on m.id = l.match_id join txn t on t.id = l.txn_id left join """ + PAID_FOR + """ p on p.txn_id = t.id where l.run_id = :r and m.run_id = :r
    union all select t.id, t.side, o.amount, o.class, false, null, null from open_item o join txn t on t.id = o.txn_id where o.run_id = :r
    union all select t.id, t.side, x.received, case when x.final then 'paid in another currency' else 'suggested' end, coalesce(p.outside, t.txn_date not between :a and :b), null, null from fx_difference x join txn t on t.id = x.txn_id left join """ + PAID_FOR + """ p on p.txn_id = x.txn_id where x.run_id = :r"""


class TooLarge(ValueError):
    pass


def write(engine, person, run_id, path):
    person.need("report.read")
    return _book(path, lambda book: _write(engine, person, run_id, book))


def _write(engine, person, run_id, book):
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        r = c.execute(text("select r.*, e.name as company, e.code from recon_run r join legal_entity e on e.id = r.entity_id where r.id = :r and r.status = 'finished'"), {"r": run_id}).mappings().first()
        if not r:
            return None
        keys = {"r": run_id, "a": r["date_from"], "b": r["date_to"]}
        rows = lambda q: c.execution_options(yield_per=5000).execute(text(q), keys)
        # what every match holds, by side
        held = defaultdict(lambda: defaultdict(Decimal))
        for m, side, a in rows("select l.match_id, coalesce(t.side, 'settlement'), sum(l.amount) from match_line l left join txn t on t.id = l.txn_id where l.run_id = :r group by 1, 2"):
            held[f"M-{m}"][side] += a
        seen = defaultdict(Decimal)
        front = Sheet(book, "Check", [("Sheet", 14), ("Currency", 10), ("Result", 26), ("In the period", 10), ("Amount in the program", 20), ("Amount by formula", 20), ("Difference", 14), ("Answer", 12)], later=True)

        def add(s, side, values, currency, state, inside, amount):
            seen[side, currency, state, inside] += amount
            s.add(*values, currency=currency)
            if s.part > 1:
                raise TooLarge(f"One sheet of Excel holds {LAST_ROW:,} rows, and this run has more. Run a shorter period, or use the Excel report without formulas.")

        def records(side, more=""):
            """Every record in pieces: one piece for each match it is part of, and what is left. Nothing of a record is dropped."""
            q = f"""select t.id, t.txn_date, coalesce(t.reference, '') as ref, coalesce(t.description, '') as words, t.channel, t.currency, t.amount as whole, t.posting_date, b.name as branch, p.name as provider, a.number as account, f.amount as fee, v.amount as vat, g.label, {ROW} as source, y.amount, y.state, y.outside, y.match
                from (select id from ({PIECES}) z where side = '{side}' union {more or "select 0"}) i join txn t on t.id = i.id left join ({PIECES}) y on y.id = t.id left join branch b on b.id = t.branch_id left join provider p on p.id = t.provider_id left join bank_account a on a.id = t.bank_account_id
                left join txn_component f on f.txn_id = t.id and f.kind = 'fee' left join txn_component v on v.txn_id = t.id and v.kind = 'vat_on_fee' left join settlement_line k on k.run_id = :r and k.txn_id = t.id left join settlement g on g.id = k.settlement_id order by t.id, y.match nulls last"""
            last, used = None, ZERO
            for x in rows(q):
                if last is not None and x.id != last.id:
                    if used != last.whole:
                        yield last, last.whole - used, "not part of this period", "no", None, used == 0
                    used = ZERO
                first = last is None or x.id != last.id
                if x.amount is not None:
                    yield x, x.amount, x.state, "no" if x.outside else "yes", x.match and f"M-{x.match}", first
                    used += x.amount
                last = x
            if last is not None and used != last.whole:
                yield last, last.whole - used, "not part of this period", "no", None, used == 0

        def shape(side, more=""):
            """The rows of one sheet, and the row numbers that every match has there."""
            out, at = [], defaultdict(list)
            for x, amount, state, inside, m, first in records(side, more):
                if m:
                    at[m].append(len(out) + 2)
                out.append((x.ref, x.txn_date, x.branch, x.channel or None, x.provider, x.posting_date, x.currency, amount, state, inside, m, (x.fee or ZERO) if first else ZERO, (x.vat or ZERO) if first else ZERO, x.label, _where(x.source)))
            return out, at

        cards, parts = {}, defaultdict(lambda: [ZERO, ZERO, ZERO])
        (sales, sold), (card, paid) = shape("pos"), shape("provider", "select k.txn_id from settlement_line k where k.run_id = :r")
        for i, x in enumerate(card):
            if x[0]:
                cards.setdefault(x[0].lower(), (i + 2, x[7]))
        large = max(len(sales), len(card)) > LARGE

        def pair(n, m, own, other, mine, theirs, sheet):
            """Both sides of a match: with SUMIFS over its number, or in a long sheet with the cells themselves."""
            if not m:
                return None, None
            a, b = held[m][theirs], held[m][mine] - held[m][theirs]
            if large and len(own[m]) + len(other[m]) <= FEW:
                return F("+".join(f"{sheet}!F{i}" for i in other[m]) or "0", a), F("+".join(f"F{i}" for i in own[m]) + f"-J{n}", b)
            return F(f"SUMIFS({sheet}!F:F,{sheet}!I:I,I{n})", a), F(f"SUMIFS(F:F,I:I,I{n})-J{n}", b)

        s = Sheet(book, "Sales", [("Reference", 22), ("Date", 12), ("Branch", 22), ("Channel", 14), ("Currency", 10), ("Amount", 14), ("Result", 22), ("In the period", 10), ("Match", 12), ("Card records of this match", 16), ("Difference of the match", 16), ("Found by reference alone", 18), ("File and row", 44)])
        for ref, day, branch, channel, _, _, currency, amount, state, inside, m, *_, where in sales:
            n, hit = s.n + 1, cards.get(ref.lower())
            if not ref:
                alone = None
            elif large and hit:  # the reference stands beside the amount it points at
                alone = F(f'IF(Card!A{hit[0]}=A{n},Card!F{hit[0]},"not found")', hit[1])
            else:
                alone = F(f'IFERROR(INDEX(Card!F:F,MATCH(A{n},Card!A:A,0)),"not found")', hit[1] if hit else "not found")
            add(s, "pos", (ref, day, branch, channel, currency, amount, state, inside, m, *pair(n, m, sold, paid, "pos", "provider", "Card"), alone, where), currency, state, inside, amount)
        del sales
        s = Sheet(book, "Card", [("Reference", 22), ("Date", 12), ("Provider", 20), ("Settlement date", 12), ("Currency", 10), ("Amount", 14), ("Result", 22), ("In the period", 10), ("Match", 12), ("Sales of this match", 16), ("Difference of the match", 16), ("Fee", 12), ("VAT on the fee", 12), ("After fees", 14), ("Expected deposit", 12), ("File and row", 44)])
        for ref, day, _, _, provider, posting, currency, amount, state, inside, m, fee, vat, label, where in card:
            n = s.n + 1
            if label:
                for i, a in enumerate((amount, fee, vat)):
                    parts[label][i] += a
            add(s, "provider", (ref, day, provider, posting, currency, amount, state, inside, m, *pair(n, m, paid, sold, "provider", "pos", "Sales"), fee, vat, F(f"F{n}-L{n}-M{n}", amount - fee - vat), label, where), currency, state, inside, amount)
        del card
        s = Sheet(book, "Deposits", [("Deposit", 10), ("Due", 12), ("Provider", 20), ("Currency", 10), ("Card records", 16), ("Fees", 14), ("VAT on fees", 14), ("The bank receives", 14), ("Expected", 16), ("Amount in this row", 16), ("Result", 22), ("In the period", 10), ("Match", 12), ("Bank lines of this match", 16), ("Difference of the match", 16)])
        last = None
        for x in rows("""select g.id, g.label, g.due, p.name as provider, g.currency, g.gross, g.fee, g.vat, g.net, y.amount, y.state, y.outside, y.match from settlement g left join provider p on p.id = g.provider_id join (
                select l.settlement_id as id, l.amount, case when m.final then 'matched' else 'suggested' end as state, g.margin as outside, m.id as match from match_line l join recon_match m on m.id = l.match_id join settlement g on g.id = l.settlement_id where l.run_id = :r and m.run_id = :r
                union all select o.settlement_id, o.amount, o.class, false, null from open_item o where o.run_id = :r and o.settlement_id is not null
                union all select x.settlement_id, x.amount, case when x.final then 'paid in another currency' else 'suggested' end, g.margin, null from fx_difference x join settlement g on g.id = x.settlement_id where x.run_id = :r) y on y.id = g.id where g.run_id = :r order by g.id, y.match nulls last"""):
            n, m, inside = s.n + 1, x.match and f"M-{x.match}", "no" if x.outside else "yes"
            head = [None] * 5
            if x.id != last:
                gross, fee, vat = parts[x.label]
                if (gross, fee, vat) != (x.gross, x.fee or ZERO, x.vat or ZERO):
                    raise DoesNotTie(f"The formulas do not equal the run: deposit {x.label}")
                head = [*(F(f"SUMIFS(Card!{at}:{at},Card!O:O,A{n})", v) for at, v in (("F", gross), ("L", fee), ("M", vat))), "after fees", F(f"E{n}-F{n}-G{n}", gross - fee - vat)]
            last = x.id
            add(s, "settlement", (x.label, x.due, x.provider, x.currency, *head, x.amount, x.state, inside, m, *((F(f"SUMIFS(Bank!E:E,Bank!H:H,M{n})", held[m]["bank"]), F(f"N{n}-SUMIFS(J:J,M:M,M{n})", held[m]["bank"] - held[m]["settlement"])) if m else ())), x.currency, x.state, inside, x.amount)
        s = Sheet(book, "Bank", [("Date", 12), ("Account", 24), ("Text", 50), ("Currency", 10), ("Amount", 16), ("Result", 22), ("In the period", 10), ("Match", 12), ("Deposits of this match", 16), ("Difference of the match", 16), ("File and row", 44)])
        for x, amount, state, inside, m, first in records("bank"):
            n = s.n + 1
            add(s, "bank", (x.txn_date, x.account, x.words, x.currency, amount, state, inside, m, *((F(f"SUMIFS(Deposits!J:J,Deposits!M:M,H{n})", held[m]["settlement"]), F(f"SUMIFS(E:E,H:H,H{n})-I{n}", held[m]["bank"] - held[m]["settlement"])) if m else (None, None)), _where(x.source)), x.currency, state, inside, amount)

        want = {}
        for currency, sides in r["totals"].items():
            for side, box in sides.items():
                for state, v in box.items():
                    for name, inside, y in [(state, "yes", v)] if state != "outside the period" else [(k, "no", y) for k, y in v.items()]:
                        if name != "total":
                            want[side, currency, name, inside] = Decimal(y["amount"])
        front.add(f"{r['company']}, {r['date_from']} to {r['date_to']}", bold=True)
        for k in sorted({*want, *(k for k in seen if k[2] != "not part of this period")}, key=lambda k: (k[1], list(SIDE).index(k[0]), k[3] == "no", k[2])):
            side, currency, state, inside = k
            sheet, amount, result, period, cur = SHEET[side]
            n, a, b = front.n + 1, want.get(k, ZERO), seen.get(k, ZERO)
            if a != b:
                raise DoesNotTie(f"The formulas do not equal the run: {SIDE[side]}, {state}, {currency}")
            front.add(sheet, currency, state, inside, a, F(f"SUMIFS({sheet}!{amount}:{amount},{sheet}!{result}:{result},C{n},{sheet}!{period}:{period},D{n},{sheet}!{cur}:{cur},B{n})", b), F(f"ROUND(F{n}-E{n},3)", a - b), F(f'IF(G{n}=0,"equal","look at it")', "equal"), currency=currency)
        front.add()
        for line in ("How to check it", "Every amount in the sheets Sales, Card, Deposits and Bank comes from your files. The last column names the file and the row.",
                     "Press any cell with a total to see its formula. " + ("The program gave each match a number. This run is long, so a match points at the cells of its other side." if large else "The program gave each match a number, and SUMIFS adds both sides of that number."),
                     "Sales, column L compares the reference with the card records again, without using the answer of the program.",
                     "Change an amount in any sheet: the difference of its match and the answer on this page change at once."):
            front.add(line, bold=line == "How to check it")
        return f"Reconciliation with formulas {r['code']} {r['date_from']} to {r['date_to']}.xlsx"
