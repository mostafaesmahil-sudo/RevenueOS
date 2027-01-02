"""The proof of a sales account. No database. In the ledger a sale is a debit and a collection is a credit, so what is left on the account must be exactly the sales that were not collected yet."""
import re
from collections import defaultdict
from decimal import Decimal

from .engine import BACK

REFUND = re.compile(r"refund|return|credit note|مرتجع|استرداد", re.I)
CHARGEBACK = re.compile(r"charge.?back|dispute|unpaid|bounce|مرتد", re.I)
NIL = Decimal(0)


def _split(booked, refunds, sold, came):
    """Which ledger lines are sales and which are collections. A refund is a credit, but it belongs to the sales.
    A credit without a word for it is a refund only when the sales of the day need exactly that amount."""
    sales, money, plain = defaultdict(lambda: NIL), defaultdict(lambda: NIL), defaultdict(list)
    for x in booked:
        if x.amount > 0:
            (money if CHARGEBACK.search(x.words) or BACK.search(x.words) else sales)[x.day] += x.amount
        elif REFUND.search(x.words):
            sales[x.day] += x.amount
        else:
            plain[x.day].append(x.amount)
    for day, credits in plain.items():
        need, back = sales[day] - sold.get(day, NIL), []
        if refunds.get(day) and need > 0:
            back = _some(credits, -need)
        if refunds.get(day) and need and not back and credits.count(-refunds[day]) == 1 and -(money[day] + sum(credits)) - refunds[day] == came.get(day, NIL):
            back = [-refunds[day]]  # the sales differ for another reason, and without this line the collections are right
        sales[day] += sum(back, NIL)
        money[day] += sum(credits, NIL) - sum(back, NIL)
    return sales, {d: -a for d, a in money.items()}


def _some(credits, total):
    """A few of these amounts that make exactly this total."""
    if total in credits:
        return [total]
    if sum(credits) == total:
        return credits
    sums = {NIL: []}
    for a in credits[:14]:
        sums = {**{s + a: [*xs, a] for s, xs in sums.items()}, **sums}
    return sums.get(total, [])


def _table(system, ledger):
    """Day by day. Two days with opposite gaps close to each other are one amount that was booked on another day."""
    rows = [{"day": d, "system": system.get(d, NIL), "ledger": ledger.get(d, NIL)} for d in sorted({*system, *ledger})]
    left = [r for r in rows if r["system"] != r["ledger"]]
    for r in rows:
        r["difference"], r["note"] = r["ledger"] - r["system"], ""
    for i, a in enumerate(left):
        for b in left[i + 1:]:
            if not a["note"] and not b["note"] and a["difference"] == -b["difference"] and (b["day"] - a["day"]).days <= 7:
                a["note"] = b["note"] = "booked on another day"
    return rows


def _reasons(rows, missing, extra):
    out = []
    for r in rows:
        if r["difference"] and not r["note"]:
            out.append({"what": missing if not r["ledger"] else extra if not r["system"] else "amount", "day": r["day"], "amount": r["difference"]})
    return out


def prove(data, booked, first, last, closing, moved, before, old, cash):
    sold, came, refunds, lines, deposits = defaultdict(lambda: NIL), defaultdict(lambda: NIL), defaultdict(lambda: NIL), [], {}
    fee = vat = net = other = opening = NIL
    alone = []
    if before:
        opening = Decimal(before["closing"]["expected"])
        other = Decimal(before["other"])
    if cash:
        for r in data["sales"]:
            sold[r.day] += r.amount
        for r in data["money"]:
            came[r.day] += r.amount
        left, waiting = sum(came.values(), NIL), [(r.day, r.amount, True) for r in old] + [(d, a, False) for d, a in sorted(sold.items())]
        left -= other  # more was paid in than sold: the rest pays the next days
        other = NIL
        for d, a, carried in waiting:  # the oldest day is paid first
            used = min(a, left) if a > 0 and left > 0 else NIL
            left -= used
            if a != used:
                lines.append([None, d, a - used, "Not yet in the bank", carried])
        other = -left
        net = sum(came.values(), NIL)
    else:
        for r in data["rows"]:
            carried = r.day < first
            if not carried:
                sold[r.day] += r.amount
                if r.amount < 0:
                    refunds[r.day] -= r.amount
            elif not before:
                opening += r.amount  # sold before the first day, and collected in this period, in full or in part
            if r.match_id and r.whole is None:  # sold and taken back in the sales system itself: together they are zero
                other += r.amount
                continue
            arrived = r.whole and r.came <= last
            if not arrived:
                lines.append([r.id, r.day, r.amount, _why(r, last), carried])
                continue
            # several sales can share one card record, and one sale can have several. The taken amount is counted once for the match.
            seen = deposits.setdefault(("match", r.match_id), 0)
            taken = r.taken if not seen else NIL
            deposits["match", r.match_id] = 1
            other += r.amount - taken
            if not seen:
                came[r.came] += taken
                _add(deposits, r, taken)
                fee, vat = fee + r.fee, vat + r.vat
        for r in data["alone"]:
            other -= r.amount
            came[r.day] += r.amount
            fee, vat = fee + r.fee, vat + r.vat
            alone.append({"day": r.day, "amount": r.amount, "reference": r.reference, "deposit": r.deposit})
        was = dict(data["was"])
        for key, p in data["parts"].items():  # a deposit that arrived in part: only what is still to come stays on the account
            before_, carried = was.pop(key, NIL), key in data["was"]
            came[p.day] += p.arrived - before_
            lines.append([key, p.day, -p.arrived, f"A part of deposit {p.label} that already arrived", carried])
            if not carried:
                fee, vat = fee + p.fee, vat + p.vat
                deposits["deposit", ("part", key)] = {"label": p.label, "day": p.day, "gross": p.arrived, "fee": p.fee, "vat": p.vat}
        for key, amount in was.items():
            if key in data["ended"]:  # the rest came: the whole deposit is counted now, less the part that was counted before
                e = data["ended"][key]
                came[e.day] -= amount
                fee, vat = fee - e.fee, vat - e.vat
            else:
                lines.append([key, next(r.day for r in old if r.txn_id == key), -amount, "A part of a deposit that already arrived", True])
        deposits = {k: v for k, v in deposits.items() if k[0] != "match"}
        net = sum(came.values(), NIL) - fee - vat
    s, k = sum(sold.values(), NIL), sum(came.values(), NIL)
    expected = opening + s - k
    waiting = sum((x[2] for x in lines), NIL)
    if expected != waiting + other:
        raise AssertionError("The proof does not close")  # a fault of the program, never of the data
    booked_sales, booked_money = _split(booked, refunds, sold, came)
    ls, lk = sum(booked_sales.values(), NIL), sum(booked_money.values(), NIL)
    begin = None if closing is None else closing - moved
    days, paid = _table(sold, booked_sales), _table(came, booked_money)
    reasons = _reasons(days, "sales not booked", "booked without sales")
    gap = k - lk  # collected, but not taken out of the account
    if gap and gap == fee + vat:
        reasons.append({"what": "fees left on the account", "amount": gap, "fee": fee, "vat": vat})
    elif gap:
        reasons += [{**r, "what": {"sales not booked": "collection not booked", "booked without sales": "booked without a collection"}.get(r["what"], "collection amount"), "amount": -r["amount"]} for r in _reasons(paid, "sales not booked", "booked without sales")]
    start = begin is not None and begin - opening
    if start:
        reasons.insert(0, {"what": "opening balance", "amount": start})
    difference = None if closing is None else closing - expected
    return {"opening": {"ledger": begin, "expected": opening}, "sales": {"system": s, "ledger": ls}, "collected": {"system": k, "ledger": lk, "fee": fee, "vat": vat, "net": net}, "closing": {"ledger": closing, "expected": expected}, "difference": difference, "movement_difference": ls - lk - s + k,
            "waiting": {"count": len(lines), "amount": waiting}, "other": other, "without_sale": alone[:200], "unplaced": {"count": len(data["unplaced"]), "amount": sum((r.amount for r in data["unplaced"]), NIL)}, "reasons": reasons[:200], "more_reasons": max(0, len(reasons) - 200),
            "days": [{"sales": True, **r} for r in days] + [{"sales": False, **r} for r in paid], "deposits": sorted(deposits.values(), key=lambda d: (d["day"], d["label"]))[:2000], "proved": difference == 0 and not data["unplaced"] and not reasons}, lines  # two mistakes can cancel each other: an equal balance proves nothing while the opening, the sales or the collections differ


def _add(deposits, r, taken):
    d = deposits.setdefault(("deposit", r.settlement_id), {"label": r.deposit, "day": r.came, "gross": NIL, "fee": NIL, "vat": NIL})
    d["gross"] += taken
    d["fee"] += r.fee
    d["vat"] += r.vat


def _why(r, last):
    if r.whole:
        return f"Paid by the bank on {r.came}, after this period"
    if r.settlement_id:
        return r.late or f"In deposit {r.deposit}. The money has not arrived yet"
    if r.provider:
        return "Found at the provider, but not yet in a deposit"
    return r.sentence or ("Only suggested, not confirmed" if r.suggested else "Not found at the provider")
