"""From any total down to the original row of the file."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import ROUND_FLOOR, Decimal

from sqlalchemy import text

from ..core.db import work
from ..imports.service import named
from ..matching.model import NO_FILE
from ..matching.service import PAID_FOR, SOURCE

PAGE = 200


def people(engine, person):
    person.need("reference.read")
    with work(engine, person.org_id, person.user_id) as c:
        own = ", case when m.role = 'admin' or m.all_companies then null else array(select cast(x.entity_id as text) from membership_entity x where x.org_id = m.org_id and x.user_id = m.user_id order by 1) end as companies" if person.role == "admin" else ""
        return [dict(r) for r in c.execute(text(f"select u.id, u.name, u.email, m.role, u.active and m.active as active, u.must_change{own} from membership m join app_user u on u.id = m.user_id where m.org_id = :o order by u.name, u.id"), {"o": person.org_id}).mappings()]


def overview(engine, person):
    """The state of the work: what is set up, the last run of each company, the cases, and what waits for a second person."""
    person.need("report.read")
    with work(engine, person.org_id, person.user_id) as c:
        one = lambda q: c.execute(text(q)).scalar()
        rows = lambda q: [dict(r) for r in c.execute(text(q)).mappings()]
        return {"organisation": one("select name from organization"),
                "ready": {k: one(f"select count(*) from {t}") for k, t in (("companies", "legal_entity"), ("providers", "provider"), ("accounts", "bank_account"), ("sources", "data_source"), ("files", "import_batch where status = 'finished'"), ("runs", "recon_run where status = 'finished'"), ("preparers", "membership where role = 'preparer'"), ("reviewers", "membership where role = 'reviewer'"))},
                "kinds": [r["kind"] for r in rows("select distinct s.kind from import_batch b join data_source s on s.id = b.source_id where b.status = 'finished' order by 1")],
                "runs": rows("select distinct on (r.entity_id) r.id, r.entity_id, e.name as company, r.date_from, r.date_to, r.as_of, r.created_at, r.totals from recon_run r join legal_entity e on e.id = r.entity_id where r.status = 'finished' order by r.entity_id, counts_since(r.id) desc"),
                "cases": rows("select entity_id, status, class, currency, count(*) as cases, sum(amount) as amount from exception_case where status <> 'closed' group by 1, 2, 3, 4 order by 2, 3, 4"),
                "waiting": rows("""select * from (select 'decision' as type, count(*) as n from decision d where not exists (select 1 from decision_verdict v where v.decision_id = d.id) union all select 'claim', count(*) from fee_claim k where not exists (select 1 from fee_claim_decision v where v.claim_id = k.id)
                    union all select 'rule', count(*) from settlement_rule r where not exists (select 1 from settlement_rule_approval a where a.rule_id = r.id) and r.version > coalesce((select max(o.version) from settlement_rule o join settlement_rule_approval a on a.rule_id = o.id where (o.entity_id, o.provider_id) = (r.entity_id, r.provider_id)), 0)
                    union all select 'contract', count(*) from fee_contract k where not exists (select 1 from fee_contract_approval a where a.contract_id = k.id) union all select 'rate', count(*) from fx_rate r where not exists (select 1 from fx_rate_approval a where a.rate_id = r.id) union all select 'ledger', count(*) from ledger_decision d where not exists (select 1 from ledger_decision_verdict v where v.decision_id = d.id) union all select 'month', count(*) from period_close p where not exists (select 1 from period_close_verdict v where v.close_id = p.id)) x where n > 0""")}


MATCHED, WAITS, OPEN = "matched", "suggested", ("timing difference", "unresolved variance", "potential leakage", "confirmed loss")


def _rate(part):
    """Counted on the size of each amount, so a missing refund does not hide a missing sale. Rounded down, and 100.0 is said only when nothing is open."""
    if not part["size"]:
        return None
    rate = (100 * part["found"] / part["size"]).quantize(Decimal("0.1"), ROUND_FLOOR)
    return min(rate, Decimal("99.9")) if part["open_n"] or part["waits_n"] else rate


def dashboard(engine, person, run_id, branch=None, channel=None, provider=None):
    """One finished run in a few figures. Everything comes from what the run froze, so a file added later changes nothing here.
    A branch or a channel narrows the sales; a provider narrows the deposits and the fees. The lists to choose from always stay whole."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        run = c.execute(text("select r.id, r.entity_id, e.name as company, r.date_from, r.date_to, r.as_of, r.created_at from recon_run r join legal_entity e on e.id = r.entity_id where r.id = :r and r.status = 'finished'"), {"r": run_id}).mappings().first()
        if not run:
            return None
        c.execute(text("set local enable_nestloop = off"))  # right after a run the database does not know yet how large it was
        rows = lambda q: [dict(r) for r in c.execute(text(q), {"r": run_id, "x": run["date_from"], "y": run["date_to"]}).mappings()]
        sales = rows("""select t.currency, t.txn_date as day, coalesce(cast(b.id as text), 'none') as branch, b.name, t.channel, z.state, count(distinct z.txn_id) as n, sum(z.amount) as amount, sum(abs(z.amount)) as size from (
              select l.txn_id, l.amount, case when m.final then 'matched' else 'suggested' end as state from match_line l join recon_match m on m.id = l.match_id where l.run_id = :r and m.run_id = :r and m.step = 1
              union all select txn_id, amount, class from open_item where run_id = :r and step = 1 and side = 'pos' and class <> 'not card money') z
            join txn t on t.id = z.txn_id left join terminal m on m.id = t.terminal_id left join branch b on b.id = coalesce(t.branch_id, m.branch_id) where t.side = 'pos' and t.txn_date between :x and :y group by t.currency, t.txn_date, b.id, b.name, t.channel, z.state""")
        paid = rows(f"{DEPOSITS} where z.state <> 'outside the period'")
        over = rows("select currency, coalesce(cast(provider_id as text), 'none') as provider, count(*) filter (where class = 'proposed overcharge') as n, coalesce(sum(variance) filter (where class = 'proposed overcharge'), 0) as amount, count(*) filter (where class <> 'cannot assess') as checked, count(*) as all from fee_assessment where run_id = :r group by 1, 2")
        rest = rows("""select t.currency, coalesce(p.name, nullif(t.scheme, ''), 'other') as name, coalesce(cast(b.id as text), 'none') as branch, coalesce(nullif(t.channel, ''), 'none') as channel, count(*) as n, sum(o.amount) as amount from open_item o join txn t on t.id = o.txn_id left join payment_method p on p.id = t.method_id left join terminal m on m.id = t.terminal_id left join branch b on b.id = coalesce(t.branch_id, m.branch_id)
            where o.run_id = :r and o.step = 1 and o.side = 'pos' and o.class = 'not card money' and t.txn_date between :x and :y group by 1, 2, 3, 4""")
        lines = rows(f"""select t.currency, cast(a.id as text) as account, a.bank_name, a.number, z.state, count(distinct z.txn_id) as n, sum(z.amount) as amount, sum(abs(z.amount)) as size from (
              select l.txn_id, l.amount, case when m.final then 'matched' else 'suggested' end as state from match_line l join recon_match m on m.id = l.match_id join txn u on u.id = l.txn_id left join {PAID_FOR} p on p.txn_id = l.txn_id where l.run_id = :r and m.run_id = :r and m.step = 3 and l.side = 'right' and not coalesce(p.outside, u.txn_date not between :x and :y)
              union all select o.txn_id, o.amount, o.class from open_item o join txn u on u.id = o.txn_id where o.run_id = :r and o.side = 'bank' and u.txn_date between :x and :y) z join txn t on t.id = z.txn_id join bank_account a on a.id = t.bank_account_id group by t.currency, a.id, a.bank_name, a.number, z.state""")
    out = {}
    box = lambda cur: out.setdefault(cur, {"currency": cur, "sales": _empty(), "deposits": _empty(), "days": {}, "paid_days": {}, "arrived": {}, "branches": {}, "channels": {}, "providers": {}, "accounts": {}, "overcharge": {"n": 0, "amount": Decimal(0), "checked": 0, "all": 0}, "not_checked": {"n": 0, "amount": Decimal(0), "kinds": {}}})
    for r in sales:
        b = box(r["currency"])
        by_branch, by_channel = b["branches"].setdefault(r["branch"], {"id": r["branch"], "name": r["name"], **_empty()}), b["channels"].setdefault(r["channel"], {"id": r["channel"] or "none", "name": r["channel"] or None, **_empty()})
        here, there = branch in (None, r["branch"]), channel in (None, r["channel"] or "none")
        for part in ([by_branch] if there else []) + ([by_channel] if here else []) + ([b["sales"], b["days"].setdefault(r["day"], {"day": r["day"], **_empty()})] if here and there else []):
            _put(part, r["state"], r["amount"], r["n"], r["size"])
    for r in rest:  # cash, delivery and the like: they are sales too, but no card file can prove them
        if branch in (None, r["branch"]) and channel in (None, r["channel"]):
            o = box(r["currency"])["not_checked"]
            for part in (o, o["kinds"].setdefault(r["name"], {"id": r["name"], "name": r["name"], "n": 0, "amount": Decimal(0)})):
                part["n"], part["amount"] = part["n"] + r["n"], part["amount"] + r["amount"]
    for r in paid:
        b = box(r["currency"])
        k = str(r["provider_id"] or "none")
        p = b["providers"].setdefault(k, {"id": k, "name": r["provider"], "gross": Decimal(0), "fee": Decimal(0), "vat": Decimal(0), "late_from": None, "late_n": 0, **_empty()})
        for f in ("gross", "fee", "vat"):
            p[f] += r[f]
        state = MATCHED if r["state"] == "paid in another currency" else r["state"]
        if state in ("timing difference", "potential leakage", "unresolved variance") and r["open"] > 0:  # money that did not arrive, and since when
            p["late_from"], p["late_n"] = min(p["late_from"] or r["due"], r["due"]), p["late_n"] + 1
        for part in (p, b["deposits"], b["paid_days"].setdefault(r["due"], {"day": r["due"], **_empty()})) if provider in (None, k) else (p,):
            whole = state in (MATCHED, WAITS)
            _put(part, state, r["net"] if whole else r["open"], 1, abs(r["net"]) if whole else abs(r["open"]))
            if not whole:  # a part of it can be here already
                part["size"], part["found"] = part["size"] + abs(r["net"] - r["open"]), part["found"] + abs(r["net"] - r["open"])
                part["total"], part["matched"] = part["total"] + r["net"] - r["open"], part["matched"] + r["net"] - r["open"]
        here = r["net"] if state == MATCHED else Decimal(0) if state == WAITS else r["net"] - r["open"]
        if here and provider in (None, k):  # on the day the bank shows it, not the day it was due
            day = r["received_on"] or r["due"]
            b["arrived"][day] = b["arrived"].get(day, Decimal(0)) + here
    for r in over:
        if provider in (None, r["provider"]):
            o = box(r["currency"])["overcharge"]
            for k in ("n", "amount", "checked", "all"):
                o[k] += r[k]
    for r in lines:
        a = box(r["currency"])["accounts"].setdefault(r["account"], {"id": r["account"], "name": f"{r['bank_name']} {r['number']}", "other": Decimal(0), "other_n": 0, **_empty()})
        if r["state"] == "not card money":
            a["other"], a["other_n"] = a["other"] + r["amount"], a["other_n"] + r["n"]
        else:
            _put(a, r["state"], r["amount"], r["n"], r["size"])
    for b in out.values():
        for part in (b["sales"], b["deposits"], *b["days"].values(), *b["paid_days"].values(), *b["branches"].values(), *b["channels"].values(), *b["accounts"].values(), *b["providers"].values()):
            part["rate"] = _rate(part)
        b["not_checked"]["kinds"] = sorted(b["not_checked"]["kinds"].values(), key=lambda x: -abs(x["amount"]))
        fee, gross = (sum((p[k] for p in b["providers"].values() if provider in (None, p["id"])), Decimal(0)) for k in ("fee", "gross"))
        b["fees"] = {"fee": fee, "vat": sum((p["vat"] for p in b["providers"].values() if provider in (None, p["id"])), Decimal(0)), "gross": gross, "rate": round(100 * fee / gross, 2) if gross > 0 else None}
        for p in b["providers"].values():
            p["late_days"] = max((run["as_of"] - p["late_from"]).days, 0) if p["late_from"] and run["as_of"] else None
            p["fee_rate"] = round(100 * p["fee"] / p["gross"], 2) if p["gross"] > 0 else None
        both = [b["sales"]] * (not provider) + [b["deposits"]] * (not branch and not channel)  # a deposit has no branch, and a sale that was not found has no provider
        b["lost"] = {"n": sum(x["lost_n"] for x in both), "amount": sum((x["lost"] for x in both), Decimal(0))}
        for k in ("days", "paid_days"):
            b[k] = [b[k][d] for d in sorted(b[k])]
        b["arrived"] = [{"day": d, "amount": b["arrived"][d]} for d in sorted(b["arrived"])]
        for k in ("branches", "channels", "providers", "accounts"):
            b[k] = sorted(b[k].values(), key=lambda x: (-abs(x["open"]), x["name"] or ""))
    return {**run, "currencies": [out[k] for k in sorted(out, key=lambda k: -out[k]["sales"]["n"])]}


def _empty():
    return {"total": Decimal(0), "n": 0, "matched": Decimal(0), "waits": Decimal(0), "waits_n": 0, "size": Decimal(0), "found": Decimal(0), "open": Decimal(0), "open_n": 0, "lost": Decimal(0), "lost_n": 0, "later": Decimal(0), "later_n": 0, "apart": Decimal(0), "apart_n": 0, "loss": Decimal(0), "loss_n": 0}


def _put(part, state, amount, n, size):
    """size and found: the same amounts without their sign, for the rate. open: everything that is not matched and not suggested. lost: the part of it that may never arrive. later: not due yet. loss: accepted as lost by a second person."""
    part["total"] += amount
    if state == NO_FILE:  # nothing to compare it with, so it is neither found nor missing, and the rate leaves it out
        part["n"], part["apart"], part["apart_n"] = part["n"] + n, part["apart"] + amount, part["apart_n"] + n
        return
    part["size"] += size
    part["found"] += size if state == MATCHED else 0
    part["waits_n"] += n if state == WAITS else 0
    part["n"] += n
    part["matched" if state == MATCHED else "waits" if state == WAITS else "open"] += amount
    if state in OPEN:
        part["open_n"] += n
    if state == "potential leakage":
        part["lost"] += amount
        part["lost_n"] += n
    if state == "timing difference":
        part["later"] += amount
        part["later_n"] += n
    if state == "confirmed loss":
        part["loss"] += amount
        part["loss_n"] += n


def _add(into, part):
    for k in _empty():
        into[k] += part[k]


def group(engine, person, date_from=None, date_to=None, channel=None):
    """Every company together: the last run of each one, or the last run of each one for exactly these days.
    The figures are the sums of the companies' own dashboards, so the two pages cannot disagree. Currencies are never added together."""
    person.need("report.read")
    with work(engine, person.org_id, person.user_id) as c:
        rows = lambda q: [dict(r) for r in c.execute(text(q), {"x": date_from, "y": date_to}).mappings()]
        usable = "r.status = 'finished' and r.cleared_at is null"
        runs = rows(f"""select distinct on (r.entity_id) cast(r.id as text) as id, r.entity_id from recon_run r where {usable}
            and (cast(:x as date) is null or r.date_from = :x) and (cast(:y as date) is null or r.date_to = :y) order by r.entity_id, counts_since(r.id) desc""")
        periods = rows(f"select r.date_from, r.date_to, count(distinct r.entity_id) as companies from recon_run r where {usable} group by 1, 2 order by 2 desc, 1 desc")
        names, some = rows("select id, name from legal_entity order by name, id"), c.execute(text("select my_companies() is not null")).scalar()
    with ThreadPoolExecutor(4) as several:
        parts = [d for d in several.map(lambda r: dashboard(engine, person, r["id"], channel=channel), runs) if d]
    out = {}
    for d in parts:
        for b in d["currencies"]:
            g = out.setdefault(b["currency"], {"currency": b["currency"], "sales": _empty(), "deposits": _empty(), "lost": {"n": 0, "amount": Decimal(0)}, "overcharge": {"n": 0, "amount": Decimal(0), "checked": 0, "all": 0}, "not_checked": {"n": 0, "amount": Decimal(0), "kinds": {}}, "fees": {"fee": Decimal(0), "vat": Decimal(0), "gross": Decimal(0)},
                                               "days": {}, "companies": [], "branches": [], "channels": {}, "providers": [], "accounts": []})
            of = {"run": d["id"], "entity_id": d["entity_id"], "company": d["company"]}
            for x in b["channels"]:  # the same channel of several companies is one line, and the list to choose from stays whole
                _add(g["channels"].setdefault(x["id"], {"id": x["id"], "name": x["name"], **_empty()}), x)
            for x in b["not_checked"]["kinds"]:
                for part in (g["not_checked"], g["not_checked"]["kinds"].setdefault(x["name"], {"id": x["name"], "name": x["name"], "n": 0, "amount": Decimal(0)})):
                    part["n"], part["amount"] = part["n"] + x["n"], part["amount"] + x["amount"]
            if channel and not b["sales"]["n"]:
                continue  # this company does not sell through this channel
            _add(g["sales"], b["sales"])
            _add(g["deposits"], b["deposits"])
            for k, inside in (("lost", ("n", "amount")), ("overcharge", ("n", "amount", "checked", "all")), ("fees", ("fee", "vat", "gross"))):
                for f in inside:
                    g[k][f] += b[k][f]
            for k, day, amount in [("sales", x["day"], x["total"]) for x in b["days"]] + ([] if channel else [("arrived", x["day"], x["amount"]) for x in b["arrived"]]):
                g["days"].setdefault(day, {"day": day, "sales": Decimal(0), "arrived": Decimal(0)})[k] += amount
            g["companies"].append({**of, "id": d["entity_id"], "name": d["company"], "date_from": d["date_from"], "date_to": d["date_to"], **{k: b[k] for k in ("sales", "deposits", "lost", "fees", "overcharge", "not_checked")}})
            for k in ("branches", "providers", "accounts"):
                g[k] += [{**x, **of, "id": f"{d['id']} {x['id']}", "own": x["id"]} for x in b[k]]
    for g in out.values():
        for part in (g["sales"], g["deposits"], *g["channels"].values()):
            part["rate"] = _rate(part)
        g["fees"]["rate"] = round(100 * g["fees"]["fee"] / g["fees"]["gross"], 2) if g["fees"]["gross"] > 0 else None
        g["not_checked"]["kinds"] = sorted(g["not_checked"]["kinds"].values(), key=lambda x: -abs(x["amount"]))
        g["days"] = _calendar(g["days"])
        g["companies"].sort(key=lambda x: (-x["sales"]["total"], x["name"]))
        for k in ("branches", "channels", "providers", "accounts"):
            g[k] = sorted(g[k].values() if k == "channels" else g[k], key=lambda x: (-abs(x["open"]), x["name"] or "", x["id"]))
    seen = {d["entity_id"] for d in parts}
    return {"limited": some, "periods": periods, "mixed": len({(d["date_from"], d["date_to"]) for d in parts}) > 1, "without": [n for n in names if n["id"] not in seen],
            "currencies": [out[k] for k in sorted(out, key=lambda k: (-out[k]["sales"]["n"], k))]}


def _calendar(days):
    """Every day from the first to the last, also the empty ones, with the sums so far."""
    if not days:
        return []
    day, last, sold, here, out = min(days), max(days), Decimal(0), Decimal(0), []
    while day <= last:
        x = days.get(day)
        if x or (last - min(days)).days < 800:
            x = x or {"day": day, "sales": Decimal(0), "arrived": Decimal(0)}
            sold, here = sold + x["sales"], here + x["arrived"]
            out.append({**x, "sales_so_far": sold, "arrived_so_far": here})
        day += timedelta(1)
    return out


DEPOSITS = """with arrived as materialized (select b.match_id, max(t.txn_date) as day from match_line b join txn t on t.id = b.txn_id where b.run_id = :r and b.side = 'right' group by b.match_id),
              paid as materialized (select l.settlement_id, bool_or(m.final) as final, max(a.day) as day from match_line l join recon_match m on m.id = l.match_id left join arrived a on a.match_id = l.match_id where l.run_id = :r and m.run_id = :r and l.settlement_id is not null group by l.settlement_id),
              other as materialized (select settlement_id, bool_or(final) as final from fx_difference where run_id = :r group by settlement_id), still as materialized (select settlement_id, amount, class from open_item where run_id = :r and settlement_id is not null)
            select * from (select s.id, s.label, s.provider_id, p.name as provider, s.due, s.currency, s.gross, s.fee, s.vat, s.net, s.basis, s.sales, s.terminals, s.batches, s.scheme, s.approved, coalesce(o.amount, 0) as open, d.day as received_on,
                case when s.margin then 'outside the period' when x.final then 'paid in another currency' when o.class is not null then o.class when d.final then 'matched' else 'suggested' end as state
              from settlement s left join provider p on p.id = s.provider_id left join still o on o.settlement_id = s.id left join paid d on d.settlement_id = s.id left join other x on x.settlement_id = s.id where s.run_id = :r) z"""


def settlements(engine, person, run_id, state=None, after=0, provider=None):
    """Every expected deposit, with what was received for it."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"""{DEPOSITS}
            where z.id > :a and (cast(:s as text) is null or z.state = :s) and (cast(:p as text) is null or coalesce(cast(z.provider_id as text), 'none') = :p) order by z.id limit :n"""), {"r": run_id, "a": after, "s": state, "p": provider, "n": PAGE}).mappings()]


def settlement(engine, person, run_id, settlement_id, after=0):
    """The card records inside one expected deposit."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"""select t.id, t.txn_date as date, t.reference, t.kind, t.currency, t.amount, f.amount as fee, v.amount as vat, t.scheme, {SOURCE.format(t='t.id')} as source from settlement_line l join txn t on t.id = l.txn_id
            left join txn_component f on f.txn_id = t.id and f.kind = 'fee' left join txn_component v on v.txn_id = t.id and v.kind = 'vat_on_fee' where l.run_id = :r and l.settlement_id = :s and t.id > :a order by t.id limit :n"""), {"r": run_id, "s": settlement_id, "a": after, "n": PAGE}).mappings()]


def record(engine, person, txn_id):
    """One record: what the program understood, and the original row exactly as it was in the file."""
    person.need("ledger.read")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("""select t.id, t.side, t.kind, t.txn_date as date, t.txn_time as time, t.posting_date, t.currency, t.amount, t.reference, t.auth_code, t.batch_code, t.terminal_code, t.merchant_code, t.scheme, t.card_category, t.channel, t.description, t.version, e.name as company, b.name as branch, p.name as provider, a.number as account
            from txn t left join legal_entity e on e.id = t.entity_id left join branch b on b.id = t.branch_id left join provider p on p.id = t.provider_id left join bank_account a on a.id = t.bank_account_id where t.id = :t"""), {"t": txn_id}).mappings().first()
        if not r:
            return None
        return {**r, "parts": [dict(x) for x in c.execute(text("select kind, amount from txn_component where txn_id = :t order by kind"), {"t": txn_id}).mappings()],
                "rows": [{**{k: v for k, v in x.items() if k != "titles"}, "cells": named(x["cells"], x["titles"])} for x in c.execute(text("select b.id as import, b.file_name as file, b.created_at as imported_at, u.name as imported_by, s.sheet, s.row_no as row, s.cells, b.titles from txn_source l join source_row s on s.id = l.source_row_id join import_batch b on b.id = s.batch_id join app_user u on u.id = b.created_by where l.txn_id = :t order by s.id"), {"t": txn_id}).mappings()]}
