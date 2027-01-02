"""The entries that are missing in the ledger, ready to be posted there. The program never posts by itself: a person imports the file into the accounting system.
Every entry balances, and keeps the same number however often it is made, so a second import of it is recognised."""
import csv, io, re
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import text

from ..core.db import work
from ..core.money import Money, places
from ..imports.check import VAT
from .service import NotPossible, placer, shares, split

FORMATS = {"csv": "Any system (CSV)", "netsuite": "NetSuite", "sap": "SAP", "odoo": "Odoo", "oracle": "Oracle Fusion"}
NEED = {"fees": "fees", "vat": "VAT on fees", "loss": "small differences", "why": "a reason for the difference", "split": "how much of this is VAT"}
SMALL = Decimal(1)  # more than this is never written off by itself
VAT_WORD = re.compile(r"\bVAT\b|ضريب", re.I)
FEE_WORD = re.compile(r"commissions?|\bfees?\b|charges?|\bMDR\b|عمول\w*|رسوم", re.I)
WITHOUT = re.compile(r"\b(?:excl\w*|without|before|net of|plus|no)\W+(?:the\W+)?VAT\b|(?:بدون|غير شامل\w*|قبل)\s+(?:ال)?ضريب", re.I)
WITH = re.compile(r"\b(?:incl\w*|with|and)\W+(?:the\W+|of\W+)?VAT\b|[&+/,]\s*VAT\b|\bVAT\W+incl|(?:شامل\w*|مع|و)\s*(?:ال)?ضريب", re.I)


def fee_line(words, amount, rate, cur):
    """A fee line of the statement: (fee, VAT, is that sure?). amount is what was taken, without its minus."""
    v, f, none = VAT_WORD.search(words), FEE_WORD.search(words), Decimal(0)
    if not v or WITHOUT.search(words):
        return amount, none, True
    if WITH.search(words):
        if not rate:
            return amount, none, False
        fee = Money.rounded(amount / (1 + rate), cur).amount
        return fee, amount - fee, True
    if not f or v.start() < f.start() or not words[f.end():v.start()].strip(" -:."):  # "VAT on commission", "COMMISSION VAT"
        return none, amount, True
    return amount, none, False


def entries(engine, person, run):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select r.*, a.code, a.name, e.code as company, e.country, e.currency as company_currency from ledger_run r join ledger_account a on a.id = r.ledger_account_id join legal_entity e on e.id = r.entity_id where r.id = :r and r.status = 'finished'"), {"r": run}).mappings().first()
        if not r:
            return None
        accounts = [dict(x) for x in c.execute(text("select * from ledger_account where entity_id = :e and active order by code"), {"e": r["entity_id"]}).mappings()]
        role = lambda k: next((a for a in accounts if a["role"] == k), None)
        place, of = placer(accounts), {a["id"]: a for a in accounts}
        opened = c.execute(text("select o.class, o.txn_id, o.amount, o.card_match_id, t.txn_date as day, t.description from ledger_open o join txn t on t.id = o.txn_id where o.run_id = :r and o.class in ('deposit to book', 'fee to book') order by t.txn_date, t.id"), {"r": run}).all()
        short = c.execute(text("select m.id, m.difference, m.card_match_id, max(t.txn_date) as day, min(t.id) as txn_id from ledger_match m join ledger_match_line l on l.match_id = m.id join txn t on t.id = l.txn_id where m.run_id = :r and m.rule = 'L5' and m.difference <> 0 and m.card_match_id is not null group by 1, 2, 3 order by 4, 1"), {"r": run}).all()
        agreed = c.execute(text("select m.id, m.difference, d.reason, min(t.id) as txn_id, min(x.id) as entry_id, max(coalesce(t.txn_date, x.entry_date)) as day from ledger_match m join ledger_decision d on d.id = m.decision_id join ledger_match_line l on l.match_id = m.id left join txn t on t.id = l.txn_id left join ledger_entry x on x.id = l.entry_id where m.run_id = :r and m.rule = 'M' and m.difference <> 0 group by 1, 2, 3 order by 4, 1"), {"r": run}).all()
        cards = sorted({x.card_match_id for x in (*opened, *short) if x.card_match_id})
        parts, labels, owed, lost = defaultdict(list), defaultdict(list), defaultdict(Decimal), defaultdict(Decimal)
        deposits = c.execute(text("""select l.match_id, g.id, g.label, g.net, coalesce((select sum(o.amount) from open_item o where o.run_id = l.run_id and o.settlement_id = g.id and o.class <> 'confirmed loss'), 0) as open,
              coalesce((select sum(o.amount) from open_item o where o.run_id = l.run_id and o.settlement_id = g.id and o.class = 'confirmed loss'), 0) as lost from match_line l join settlement g on g.id = l.settlement_id where l.match_id = any(cast(:m as bigint[])) and l.side = 'left' order by 1, 2"""), {"m": cards}).all()
        channels = shares(c, [x.id for x in deposits])
        # A deposit that came in parts over two months: the first part carries the fees, and every later part only brings money for the sales account.
        whole = {x.match_id: x for x in c.execute(text("""select l.match_id, count(*) filter (where t.txn_date between :a and :b) as n, count(*) filter (where t.txn_date < :a) as before, coalesce(sum(l.amount) filter (where t.txn_date > :b), 0) as later, count(*) filter (where t.txn_date not between :a and :b) as outside,
              (select count(*) from match_line k where k.match_id = l.match_id and k.side = 'left') as deposits from match_line l join txn t on t.id = l.txn_id where l.match_id = any(cast(:m as bigint[])) and l.side = 'right' group by 1"""), {"m": cards, "a": r["date_from"], "b": r["date_to"]})}
        for x in deposits:  # money still to come stays on the sales account
            rest = (x.open if x.open * x.net > 0 else Decimal(0)) + (whole[x.match_id].later if x.match_id in whole else 0)
            parts[x.match_id] += [(p, p.gross - r) for p, r in zip(channels[x.id], split(channels[x.id], rest, r["currency"]))] if channels[x.id] else []
            labels[x.match_id].append(x.label)
            owed[x.match_id] += x.open if x.open * x.net <= 0 else Decimal(0)
            lost[x.match_id] += x.lost
        costs = {x.match_id: (x.fee, x.vat) for x in c.execute(text("select l.match_id, sum(g.fee) as fee, sum(g.vat) as vat from match_line l join settlement g on g.id = l.settlement_id where l.match_id = any(cast(:m as bigint[])) and l.side = 'left' group by 1"), {"m": cards})}
        rate = VAT.get(r["country"])
        inside = set(c.execute(text("select distinct l.match_id from match_line l join settlement_line s on s.settlement_id = l.settlement_id and s.run_id = l.run_id join txn_component f on f.txn_id = s.txn_id and f.kind = 'fee' and f.amount <> 0 where l.match_id = any(cast(:m as bigint[])) and l.side = 'left' and not exists (select 1 from txn_component v where v.txn_id = s.txn_id and v.kind = 'vat_on_fee')"), {"m": cards}).scalars()) if rate else set()  # deposits whose file does not show the VAT
    out, grouped = [], defaultdict(list)
    for x in opened:
        grouped[x.card_match_id or -x.txn_id].append(x)

    def add(key, day, words, amounts):
        """amounts: (role or account, what, amount); a debit is positive."""
        lines, missing = [], []
        for a, what, amount in amounts:
            if not amount:
                continue
            a = a if isinstance(a, dict) or a is None else role(a)
            if not a:
                missing.append(what)
            lines.append({"account": a["code"] if a else "", "name": a["name"] if a else what, "debit": amount if amount > 0 else Decimal(0), "credit": -amount if amount < 0 else Decimal(0), "memo": f"{words} ({what})"})
        if sum(x["debit"] - x["credit"] for x in lines):
            raise AssertionError("An entry does not balance")
        if lines:
            out.append({"id": key, "day": day, "words": words, "currency": r["currency"], "lines": lines, "missing": sorted(set(missing))})

    def left_over(rest, accepted):
        """A cent of rounding, or a loss that two people accepted. Anything else needs a person."""
        return ("loss", NEED["loss"], rest) if abs(rest - accepted) <= SMALL else (None, NEED["why"], rest)

    def taken(key, fee, vat, amount=None):
        """The fee and the VAT as lines. When nobody knows how much of it is VAT, the whole amount waits for a person."""
        if key in inside and fee and not vat:
            return [(None, NEED["split"], fee)]
        return [("fees", NEED["fees"], fee), ("vat", NEED["vat"], vat)]

    bank = {"code": r["code"], "name": r["name"]}
    for key, xs in grouped.items():
        total, day, first = sum(x.amount for x in xs), max(x.day for x in xs), min(x.txn_id for x in xs)
        if key > 0 and any(x._mapping["class"] == "deposit to book" for x in xs) and len(xs) == whole[key].n and (not whole[key].outside or whole[key].deposits == 1):
            (fee, vat), words, clearing = costs[key], "Card deposit " + ", ".join(labels[key])[:120], []
            if owed[key] == -(fee + vat):  # paid before the fees; the bank takes them in a line of their own
                fee = vat = Decimal(0)
            if whole[key].before:
                fee = vat = Decimal(0)
                shared = [p for p, _ in parts[key]]
                parts[key] = list(zip(shared, split(shared, total, r["currency"])))
            for p, amount in parts[key]:
                clearing.append((of.get(place(p.channel, "", p.provider)), f"sales account of {p.channel or 'these sales'}", -amount))
            merged = {}
            for a, what, amount in clearing:
                k = a["code"] if a else what
                merged[k] = (a, what if not a else "collected sales", merged.get(k, (0, 0, Decimal(0)))[2] + amount)
            rest = -(total + fee + vat + sum(m[2] for m in merged.values()))
            add(f"POS-{first}", day, words, [(bank, "bank", total), *taken(key, fee, vat), *merged.values(), left_over(rest, lost[key])])
        else:
            for x in xs:
                if x._mapping["class"] == "fee to book":
                    known = key > 0 and sum(costs[key]) == -x.amount
                    fee, vat, sure = (*costs[key], True) if known else fee_line(x.description or "", -x.amount, rate, r["currency"])
                    add(f"FEE-{x.txn_id}", x.day, (x.description or "Bank fee")[:120], [*(taken(key if known else 0, fee, vat) if sure else [(None, NEED["split"], fee + vat)]), (bank, "bank", x.amount)])
    for x in short:
        fee, vat = costs[x.card_match_id]
        rest = -(x.difference + fee + vat)
        add(f"FEE-{x.txn_id}", x.day, "Fees of card deposit " + ", ".join(labels[x.card_match_id])[:120], [*taken(x.card_match_id, fee, vat), (bank, "bank", x.difference), left_over(rest, lost[x.card_match_id])])
    for x in agreed:  # two people matched lines of different amounts: the rest must be booked too
        add(f"DIF-{x.txn_id}" if x.txn_id else f"DIF-G{x.entry_id}", x.day, f"Difference accepted by two people: {x.reason}"[:120], [(bank, "bank", x.difference), left_over(-x.difference, Decimal(0))])
    out.sort(key=lambda e: (e["day"], e["id"]))
    return {"run": str(run), "company": r["company"], "date_from": r["date_from"], "date_to": r["date_to"], "currency": r["currency"], "company_currency": r["company_currency"], "entries": out, "ready": sum(not e["missing"] for e in out), "missing": sorted({m for e in out for m in e["missing"]})}


def of_account(engine, person, check):
    """The fees that a provider took before it paid, when they are still on the sales account: one entry for the period."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        k = c.execute(text("select k.*, a.code, a.name, e.code as company from account_check k join ledger_account a on a.id = k.ledger_account_id join legal_entity e on e.id = k.entity_id where k.id = :k"), {"k": check}).mappings().first()
        if not k:
            return None
        accounts = {x.role: x for x in c.execute(text("select distinct on (role) role, code, name from ledger_account where entity_id = :e and active and role in ('fees', 'vat') order by role, code"), {"e": k["entity_id"]})}
    out = []
    for r in k["totals"]["reasons"]:
        if r["what"] == "fees left on the account":
            lines, missing, words = [], [], f"Fees taken by the provider, {k['date_from']} to {k['date_to']}"
            for role, amount in (("fees", Decimal(r["fee"])), ("vat", Decimal(r["vat"]))):
                if amount:
                    a = accounts.get(role)
                    missing += [] if a else [NEED[role]]
                    lines.append({"account": a.code if a else "", "name": a.name if a else NEED[role], "debit": max(amount, Decimal(0)), "credit": max(-amount, Decimal(0)), "memo": f"{words} ({NEED[role]})"})
            total = Decimal(r["amount"])
            lines.append({"account": k["code"], "name": k["name"], "debit": max(-total, Decimal(0)), "credit": max(total, Decimal(0)), "memo": words})
            out.append({"id": f"FEE-{k['company']}-{k['code']}-{k['date_to']:%Y%m%d}", "day": k["date_to"], "words": words, "currency": k["currency"], "lines": lines, "missing": missing})
    return {"run": str(check), "company": k["company"], "date_from": k["date_from"], "date_to": k["date_to"], "currency": k["currency"], "company_currency": k["currency"], "entries": out, "ready": sum(not e["missing"] for e in out), "missing": sorted({m for e in out for m in e["missing"]})}


safe = lambda s: "'" + s if s[:1] in "=+-@\t\r" and s else s  # a spreadsheet would run it as a formula


def write(got, kind):
    """One file for one accounting system. Only entries whose accounts are all known."""
    out, rows = io.StringIO(newline=""), [e for e in got["entries"] if not e["missing"]]
    w, exact = csv.writer(out), Decimal(1).scaleb(-places(got["currency"]))
    money = lambda a, empty="": format(a.quantize(exact), "f") if a else empty
    if kind == "odoo" and got["currency"] != got["company_currency"]:  # Odoo reads debit and credit in the money of the company, and the rate is not known here
        raise NotPossible(f"This account is in {got['currency']} and the company works in {got['company_currency']}. Odoo needs both amounts: take the general file and add the rate")
    if kind == "netsuite":
        w.writerow(["External ID", "Date", "Currency", "Memo", "Account", "Debit", "Credit", "Line Memo"])
        for e in rows:
            for x in e["lines"]:
                w.writerow([e["id"], e["day"], e["currency"], safe(e["words"]), safe(x["account"]), money(x["debit"]), money(x["credit"]), safe(x["memo"])])
    elif kind == "sap":
        w.writerow(["Journal Entry", "Company Code", "Document Type", "Document Date", "Posting Date", "Transaction Currency", "Reference", "Header Text", "G/L Account", "Debit Amount", "Credit Amount", "Item Text"])
        for e in rows:
            for x in e["lines"]:
                w.writerow([e["id"], safe(got["company"]), "SA", e["day"], e["day"], e["currency"], e["id"][-16:], safe(e["words"][:25]), safe(x["account"]), money(x["debit"]), money(x["credit"]), safe(x["memo"][:50])])
    elif kind == "odoo":
        w.writerow(["External ID", "Date", "Reference", "Journal Items/Account", "Journal Items/Label", "Journal Items/Debit", "Journal Items/Credit"])
        for e in rows:
            for i, x in enumerate(e["lines"]):  # the head of an entry stands on its first line only
                w.writerow([*([e["id"], e["day"], safe(e["words"])] if not i else ["", "", ""]), safe(x["account"]), safe(x["memo"]), money(x["debit"], "0"), money(x["credit"], "0")])
    elif kind == "oracle":
        w.writerow(["Effective Date of Transaction", "Journal Source", "Journal Category", "Currency Code", "Actual Flag", "Account", "Entered Debit Amount", "Entered Credit Amount", "Reference1 (Batch Name)", "Reference4 (Journal Entry Name)", "Reference10 (Journal Entry Line Description)"])
        for e in rows:
            for x in e["lines"]:
                w.writerow([f"{e['day']:%Y/%m/%d}", "RevenueOS", "Receipts", e["currency"], "A", safe(x["account"]), money(x["debit"]), money(x["credit"]), f"RevenueOS {got['date_to']:%Y-%m}", e["id"], safe(x["memo"])])
    else:
        w.writerow(["Entry", "Date", "Currency", "Account", "Account name", "Debit", "Credit", "Memo"])
        for e in rows:
            for x in e["lines"]:
                w.writerow([e["id"], e["day"], e["currency"], safe(x["account"]), safe(x["name"]), money(x["debit"]), money(x["credit"]), safe(x["memo"])])
    return ("﻿" if kind == "csv" else "") + out.getvalue()
