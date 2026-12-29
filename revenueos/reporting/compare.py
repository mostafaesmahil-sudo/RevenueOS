"""A person's own reconciliation workbook beside a run: where the two agree, where they do not, and why. The file is read, compared and forgotten."""
import re
from collections import Counter, defaultdict
from decimal import Decimal

import openpyxl
from sqlalchemy import text

from ..core.db import work
from ..imports import columns as col, files, values as val
from .sheets import Sheet
from .views import _book

SHOWN, FORMULAS_UP_TO = 100, 60_000
KINDS = {  # in the order of how much they matter
    "you_open": "You left it open, and the program found the money",
    "you_open_maybe": "You left it open, and the program suggests a match that a person must confirm",
    "you_closed": "You closed it, and the program did not find the money",
    "amount": "The amount is not the same",
    "not_here": "Your sheet has it, and this run does not",
    "not_there": "This run has it, and your sheet does not",
    "same": "The two agree",
}
SAME_ROW = re.compile(r"^=\+?\$?([A-Z]{1,3})\$?(\d+)$")


class Unclear(ValueError):
    pass


def _key(v):
    """One spelling for a reference, however Excel kept it."""
    return val.code(v)[0]


def _number(v):
    try:
        return None if val.blank(v) else val.amount(v)
    except val.Bad:
        return None


def _ours(c, run):
    """What the run knows, by the reference of a sale, by the reference of a card record, and by the number of a payment."""
    out = {}
    for side in ("pos", "provider"):
        got = {}
        for ref, amount, state, i in c.execute(text("""select t.reference, t.amount, z.state, t.id from (select l.txn_id, case when m.final then 'matched' else 'suggested' end as state from match_line l join recon_match m on m.id = l.match_id where l.run_id = :r and m.run_id = :r and m.step = 1
                union all select txn_id, class from open_item where run_id = :r and step = 1) z join txn t on t.id = z.txn_id join recon_run r on r.id = :r where t.side = :s and t.reference <> '' and t.txn_date between r.date_from and r.date_to"""), {"r": run, "s": side}):
            x = got.setdefault(_key(ref), {"name": ref, "amounts": [Decimal(0)], "states": set(), "txn": i, "ids": set()})
            if i not in x["ids"]:
                x["ids"].add(i)
                x["amounts"][0] += amount
            x["states"].add(state)
        out[side] = got
    got = {}
    for batch, gross, net, state, i in c.execute(text("""select s.batches[1], s.gross, s.net, case when o.class is not null then o.class when bool_or(m.final) then 'matched' when count(m.id) > 0 then 'suggested' else 'matched' end, s.id from settlement s left join open_item o on o.run_id = :r and o.settlement_id = s.id left join match_line l on l.run_id = :r and l.settlement_id = s.id left join recon_match m on m.id = l.match_id
            where s.run_id = :r and not s.margin and cardinality(s.batches) = 1 group by s.id, o.class"""), {"r": run}):
        x = got.setdefault(_key(batch), {"name": batch, "amounts": [Decimal(0), Decimal(0)], "states": set(), "txn": None})
        x["amounts"] = [x["amounts"][0] + net, x["amounts"][1] + gross]
        x["states"].add(state)
    out["batch"] = got
    return out


def _table(sheets, name):
    """The rows of one sheet, under the row that names most columns with text."""
    title, rows = next(((t, r) for t, r in sheets if t == name), sheets[0]) if name else max(sheets, key=lambda s: len(s[1]))
    full = lambda r: sum(isinstance(x, str) and bool(x.strip()) for x in r)
    top = max(range(min(len(rows), 40)), key=lambda i: (full(rows[i][1]), -i), default=None)
    if top is None or len(rows) < top + 2:
        raise Unclear("This sheet has no table.")
    width = max(len(r) for _, r in rows[top:])
    return title, rows[top][0], col.titles(rows[top][1], width), [(no, list(r) + [None] * (width - len(r))) for no, r in rows[top + 1:] if any(not val.blank(x) for x in r)]


def _guess(names, rows, ours):
    """Which column is which, from the values and not from the titles: a reference is the column that this run knows, and an amount is the column that repeats its amounts."""
    some = rows[:: max(len(rows) // 2000, 1)]
    best = max(((sum(_key(r[i]) in known for _, r in some if not val.blank(r[i])), side, i) for side, known in ours.items() for i in range(len(names))), key=lambda b: b[0], default=(0, "pos", 0))
    if not best[0]:
        return None, {"reference": None, "amount": None, "found": None}
    hits, side, at = best
    points = []
    for i in range(len(names)):
        if i != at:
            pairs = [(_number(r[i]), ours[side][_key(r[at])]["amounts"]) for _, r in some if not val.blank(r[at]) and _key(r[at]) in ours[side]]
            n = sum(a in b for a, b in pairs if a is not None)
            points.append((n, -i))
    good = [-i for n, i in sorted(points, reverse=True) if n >= max(2, 0.2 * hits) or n == hits]
    # of the columns that repeat the amounts, the fuller one is the amount and the other one is what was found
    good = sorted(good[:2], key=lambda i: (-sum(_number(r[i]) not in (None, 0) for _, r in some), i))
    return side, {"reference": names[at], "amount": names[good[0]] if good else None, "found": names[good[1]] if len(good) > 1 else None}


def _typed(path, title, found, rows):
    """Rows whose found amount is only a copy of another cell in the same row. Nothing was looked up there."""
    if found is None or len(rows) > FORMULAS_UP_TO:
        return set(), found is None
    out = set()
    try:
        with open(path, "rb") as f:
            wb = openpyxl.load_workbook(f, read_only=True)
            ws = wb[title]
            ws.reset_dimensions()
            for no, (v,) in enumerate(ws.iter_rows(min_col=found + 1, max_col=found + 1, values_only=True), 1):
                m = isinstance(v, str) and SAME_ROW.match(v.replace(" ", ""))
                if m and int(m[2]) == no:
                    out.add(no)
            wb.close()
    except Exception:  # a text file, or one that openpyxl cannot read: the comparison itself stands without this
        return set(), False
    return out, True


def _compare(engine, person, run, path, sheet, columns):
    person.need("recon.read")
    sheets, _ = files.read(path)
    sheets = [s for s in sheets if s[1]]
    if not sheets:
        raise Unclear("This file has no rows.")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select e.name as company, r.date_from, r.date_to, e.currency from recon_run r join legal_entity e on e.id = r.entity_id where r.id = :r and r.status = 'finished' and r.cleared_at is null"), {"r": run}).mappings().first()
        if not r:
            return None
        ours = _ours(c, run)
    if sheet is None:  # the sheet that this run knows most of
        def known(s):
            try:
                _, _, names, rows = _table([s], None)
                side, g = _guess(names, rows, ours)
            except Unclear:
                return (0, 0)
            return (sum(v is not None for v in g.values()), len(rows)) if side else (0, 0)
        sheet = max(sheets, key=known)[0]
    title, top, names, rows = _table(sheets, sheet)
    side, use = _guess(names, rows, ours)
    if columns:
        use = {k: columns.get(k) for k in ("reference", "amount", "found")}
        if any(v is not None and v not in names for v in use.values()):
            raise Unclear("A chosen column is not in this sheet.")
        if use["reference"]:
            at = names.index(use["reference"])
            side = max(ours, key=lambda s: sum(_key(x[at]) in ours[s] for _, x in rows))
    out = {"company": r["company"], "date_from": r["date_from"], "date_to": r["date_to"], "currency": r["currency"], "sheets": [t for t, _ in sheets], "sheet": title, "columns": names, "use": use, "by": side, "groups": None}
    if not (use["reference"] and use["amount"]):
        return out
    at, amount, found = (names.index(use[k]) if use[k] else None for k in ("reference", "amount", "found"))
    typed, looked = _typed(path, title, found, rows)
    theirs, known, empty = {}, ours[side], 0
    for no, x in rows:
        if val.blank(x[at]):
            empty += _number(x[amount]) is not None
            continue
        t = theirs.setdefault(_key(x[at]), {"name": val.text(x[at]).strip(), "amount": Decimal(0), "found": None, "rows": [], "typed": False})
        t["amount"] += _number(x[amount]) or 0
        if found is not None and (n := _number(x[found])) is not None:
            t["found"] = (t["found"] or 0) + n
        t["rows"].append(no)
        t["typed"] |= no in typed
    groups = defaultdict(list)
    for k, t in theirs.items():
        o = known.get(k)
        line = {"reference": t["name"], "rows": t["rows"][:20], "yours": t["amount"], "found": t["found"], "typed": t["typed"], "ours": None, "state": None, "txn": None}
        if not o:
            groups["not_here"].append(line)
            continue
        near = min(o["amounts"], key=lambda a: abs(a - t["amount"]))
        state = "matched" if o["states"] <= {"matched"} else next(iter(sorted(o["states"] - {"matched"})))
        line |= {"ours": near, "state": state, "txn": o["txn"]}
        closed = None if found is None else bool(t["found"])
        kind = "you_open" if closed is False and state == "matched" else "you_open_maybe" if closed is False and state == "suggested" else "you_closed" if closed and state not in ("matched", "suggested") else "amount" if near != t["amount"] else "same"
        groups[kind].append(line)
    for k, o in known.items():
        if k not in theirs:
            groups["not_there"].append({"reference": o["name"], "rows": [], "yours": None, "found": None, "typed": False, "ours": o["amounts"][0], "state": "matched" if o["states"] <= {"matched"} else next(iter(sorted(o["states"] - {"matched"}))), "txn": o["txn"]})
    size = lambda x: abs((x["ours"] or 0) - (x["yours"] or 0)) if x["ours"] is not None and x["yours"] is not None and x["ours"] != x["yours"] else abs(x["ours"] if x["ours"] is not None else x["yours"] or 0)
    out["groups"] = [{"kind": k, "title": KINDS[k], "n": len(groups[k]), "yours": sum((x["yours"] or 0 for x in groups[k]), Decimal(0)), "ours": sum((x["ours"] or 0 for x in groups[k]), Decimal(0)), "lines": sorted(groups[k], key=lambda x: (not x["typed"], -size(x), x["reference"]))} for k in KINDS if groups[k]]
    copied = [x for g in out["groups"] for x in g["lines"] if x["typed"]]
    out |= {"rows": sum(len(t["rows"]) for t in theirs.values()), "no_reference": empty, "typed": len(copied), "typed_amount": sum((x["yours"] for x in copied), Decimal(0)), "typed_bad": sum(x["state"] not in ("matched", "suggested") for x in copied), "typed_checked": looked, "states": dict(Counter(x["state"] for g in out["groups"] for x in g["lines"] if x["state"]))}
    return out


def compare(engine, person, run, path, sheet=None, columns=None):
    out = _compare(engine, person, run, path, sheet, columns)
    for g in (out or {}).get("groups") or ():
        g["lines"] = g["lines"][:SHOWN]
    return out


def write(engine, person, run, path, target, sheet=None, columns=None):
    """The whole comparison as an Excel file, every line of it."""
    person.need("report.read")
    got = _compare(engine, person, run, path, sheet, columns)
    if not got:
        return None
    if got["groups"] is None:
        raise Unclear("Choose the reference and the amount first.")

    def fill(book):
        cur = got["currency"]
        s = Sheet(book, "Compared", [("What", 74), ("Items", 10), ("In your sheet", 18), ("In the program", 18)])
        s.add(f"{got['company']}, {got['date_from']} to {got['date_to']}. Your sheet: {got['sheet']}", bold=True)
        for g in got["groups"]:
            s.add(g["title"], g["n"], g["yours"], g["ours"], currency=cur)
        s.add("Found amounts that are only a copy of a cell in the same row", got["typed"], got["typed_amount"], currency=cur)
        s = Sheet(book, "Lines", [("What", 60), ("Reference", 26), ("Your rows", 14), ("In your sheet", 16), ("Found in your sheet", 16), ("Copied, not looked up", 12), ("In the program", 16), ("Result in the program", 24)])
        for g in got["groups"]:
            for x in g["lines"]:
                s.add(g["title"], x["reference"], ", ".join(map(str, x["rows"])), x["yours"], x["found"], "yes" if x["typed"] else None, x["ours"], x["state"], currency=cur)
        return f"Compared with my workbook {got['date_from']} to {got['date_to']}.xlsx"
    return _book(target, fill)
