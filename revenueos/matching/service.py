"""Runs a reconciliation and freezes it. A run is never changed: a new file or a new rule needs a new run."""
import hashlib, json, re
from collections import Counter
from dataclasses import asdict
from datetime import timedelta
from types import SimpleNamespace

import psycopg
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from ..audit import tables as history
from ..core.db import count_again, when_quiet, work
from ..imports.check import NOT_CARD
from ..core.money import Money, places
from ..exceptions import decide, problems, service as exceptions
from ..fees import calc, service as fees
from ..identity.permissions import need_second_person
from ..settlement import fx
from . import deposits as dp
from .late import Late
from .model import Item, Limits, Result, money
from .sales import match_sales

ENGINE = "8"
BANK_MARGIN, FILE_MARGIN, PAGE = 15, 45, 200


class CannotRun(ValueError):
    pass


def _records(c, where, v, margin=lambda day: True):
    """[(record, side)], in the order of their numbers."""
    q = text(f"""select t.id, t.side, t.kind, t.txn_date, t.txn_time, t.posting_date, t.currency, t.places, t.amount, t.reference, t.auth_code, t.terminal_code, t.batch_code, t.merchant_code, t.scheme, t.channel, t.card_category, coalesce(t.branch_id, z.branch_id) as branch_id, t.description, t.provider_id, t.bank_account_id, m.family,
          f.amount as fee, v.amount as vat
        from txn t left join payment_method m on m.id = t.method_id left join terminal z on z.id = t.terminal_id left join txn_component f on f.txn_id = t.id and f.kind = 'fee' left join txn_component v on v.txn_id = t.id and v.kind = 'vat_on_fee'
        where {where} order by t.id""")
    for r in c.execute(q, v).mappings():
        n = lambda a: int(a.scaleb(r["places"])) if a else 0
        name = {"pos": "POS ", "provider": "Card ", "bank": "Bank line "}[r["side"]]
        x = Item(r["id"], name + (r["reference"] if r["reference"] and r["side"] != "bank" else f"#{r['id']}"), r["txn_date"], n(r["amount"]), r["currency"], r["kind"], r["txn_time"], r["reference"], r["auth_code"], r["terminal_code"], r["batch_code"], r["merchant_code"], r["scheme"], r["posting_date"],
                 n(r["fee"]), n(r["vat"]), provider=str(r["provider_id"]) if r["provider_id"] else None, text=r["description"], fee_known=r["fee"] is not None, vat_known=r["vat"] is not None, category=r["card_category"], branch=str(r["branch_id"] or ""), card=r["family"] in ("card", "wallet") if r["family"] else r["scheme"] not in NOT_CARD, margin=margin(r["txn_date"]), account=str(r["bank_account_id"]) if r["bank_account_id"] else None, channel=r["channel"])
        yield x, r["side"]


def _load(c, entity, first, last, files=None):
    """Everything the engine needs. Records just outside the period may complete a match, but are not reported on their own.
    A deposit belongs to the period of its sales (of its first sale, when it pays several days), not to the day the money arrives:
    money for the last days counts although it lands later, and each deposit counts in one period only.
    files: only the records of these files, as an earlier run saw them, whatever arrived or was taken back since."""
    P, V, B = [], [], []
    seen = "not t.void and not exists (select 1 from txn r where r.org_id = t.org_id and r.replaces_id = t.id)" if files is None else "exists (select 1 from txn_source l join source_row w on w.id = l.source_row_id where l.txn_id = t.id and w.batch_id = any(cast(:files as uuid[])))"
    for x, side in _records(c, f"""t.entity_id = :e and (t.side = 'provider' and t.posting_date between cast(:a as date) - :near and cast(:b as date) + :near or t.txn_date between case t.side when 'provider' then cast(:a as date) - :far - :near else cast(:a as date) - :far end and case t.side when 'provider' then cast(:b as date) + :far else cast(:b as date) + :near end)
          and {seen}""", {"e": entity, "a": first, "b": last, "near": BANK_MARGIN, "far": FILE_MARGIN, "files": files}, lambda d: not first <= d <= last):
        {"pos": P, "provider": V, "bank": B}[side].append(x)
    return P, V, B


def _rules(c, entity):
    """The newest approved version for each provider."""
    got = {}
    for r in c.execute(text("""select distinct on (r.provider_id) r.provider_id, r.id, r.version, r.params from settlement_rule r join settlement_rule_approval a on a.rule_id = r.id
        where r.entity_id = :e order by r.provider_id, r.version desc"""), {"e": entity}):
        got[str(r.provider_id)] = SimpleNamespace(id=r.id, version=r.version, params=_with_calendar(c, r.params))
    return got


def _with_calendar(c, params):
    """The weekend and the holidays as they are now. They are saved with the run, so a later holiday does not change an old run."""
    if not params.get("calendar"):
        return params
    w = c.execute(text("select weekend from calendar where id = :i"), {"i": params["calendar"]}).scalar()
    if w is None:
        raise CannotRun("This calendar was not found")
    return {**params, "weekend": sorted(w), "holidays": [d.isoformat() for d, in c.execute(text("select day from holiday where calendar_id = :i order by day"), {"i": params["calendar"]})]}


def _cover(V, mine, rule, limits, span):
    """How much of the money due in these days this account received. A statement that starts late must not look perfect."""
    seen = [x for x in dp.confirmed(V, mine, rule, limits) if span[0] <= x[0] <= span[1]]
    n, all_ = len(seen), sum(x[2] for x in seen)
    return round(0.5 * sum(x[3] for x in seen) / n + 0.5 * (sum(x[2] for x in seen if x[3]) / all_ if all_ else 0), 4) if n else 0


def _one(V, B, limits, names=(), span=None):
    """The proposal of the one account that explains most. Lines with card words are tried first, then lines that carry the name of the provider."""
    tries, accounts = [], sorted({b.account or "" for b in B})
    span = span or ((min(b.date for b in B), max(b.date for b in B)) if len(accounts) > 1 else None)
    for a in accounts:
        mine = [b for b in B if (b.account or "") == a]
        p = dp.propose(V, mine, limits)
        for n in names if not p or p["score"] < 0.9 else ():
            q = dp.propose(V, mine, limits, (n,))
            if q and (not p or q["score"] > p["score"] + 0.02):
                p = {**q, "rule": {**q["rule"], "words": [n]}}
        if p:
            tries.append((_cover(V, mine, p["rule"], limits, span) if span else p["score"], a, p))
    if not tries:
        return None
    score, account, p = max(tries, key=lambda t: (t[0], t[1]))
    return {"rule": {**p["rule"], "account": account or None}, "score": score}


def _moved(V, B, limits, names=()):
    """The provider paid into one account, and from some day on into another. Only when both parts are confirmed clearly."""
    one, span = {}, (min(b.date for b in B), max(b.date for b in B))
    for a in sorted({b.account or "" for b in B}):
        if p := _one(V, [b for b in B if (b.account or "") == a], limits, names, span):
            one[a] = p, dp.confirmed(V, [b for b in B if (b.account or "") == a], p["rule"], limits)
    best = None
    for a, (p, was) in one.items():
        for b, (q, now) in one.items():
            if a == b:
                continue
            for day, start, *_ in now:
                old, new = [x for x in was if span[0] <= x[0] < day], [x for x in now if day <= x[0] <= span[1]]
                got, all_ = (sum(x[2] for x in (*old, *new) if x[3] or every) for every in (False, True))
                if all_ and sum(x[3] for x in old) >= 2 and sum(x[3] for x in new) >= 2:
                    rank = (round(got / all_, 4), sum(x[3] for x in (*old, *new)), day)
                    if best is None or rank > best[0]:
                        best = rank, [(None, p["rule"]), (start, q["rule"])]
    return best and {"score": best[0][0], "steps": best[1]}


SPLITS = ("merchant", "terminal", "channel")


def _best(V, B, limits, names=()):
    """How a provider pays. One account for everything is the first answer. When it does not explain the statement, each merchant number, terminal or channel may have its own account, and an account may change on a day."""
    whole = _one(V, B, limits, names)
    if not whole or whole["score"] >= 0.97 or len({b.account for b in B}) < 2:
        return whole
    words = whole["rule"].get("words")
    route = lambda by, value, start, r: {"by": by, "value": value, "from": start and start.isoformat(), **{k: r[k] for k in ("keys", "basis", "schedule", "account")}}
    top, posted = whole, [v for v in V if v.posting]
    if (m := _moved(posted, B, limits, names)) and m["score"] > top["score"] + 0.05:
        top = {"score": m["score"], "rule": {**m["steps"][-1][1], "routes": [route("", "", d, r) for d, r in m["steps"]]}}
    for by in SPLITS:
        parts = {}
        for v in posted:
            parts.setdefault(getattr(v, by), []).append(v)
        if "" in parts or not 2 <= len(parts) <= 40:
            continue
        found, score, total = [], 0, 0
        for value, vs in sorted(parts.items()):
            p, size = _one(vs, B, limits, names), sum(abs(v.minor) for v in vs)
            m = _moved(vs, B, limits, names) if not p or p["score"] < 0.9 else None
            if m and (not p or m["score"] > p["score"] + 0.1):
                found += [route(by, value, d, r) for d, r in m["steps"]]
                p = m
            elif p:
                found.append(route(by, value, None, p["rule"]))
            score, total = score + (p["score"] if p else 0) * size, total + size
            words = words or (p and "rule" in p and p["rule"].get("words"))
        if found and score / total > top["score"] + 0.02:
            top = {"score": round(score / total, 4), "rule": {**whole["rule"], "routes": found}}
    if words:
        top["rule"]["words"] = words
    return top


def _names(c, provider):
    r = c.execute(text("select name, code from provider where id = :i"), {"i": provider}).first() if provider else None
    return tuple(dict.fromkeys(x for x in r or () if len(x) >= 4))


def _groups(V, params, approved, first, last, start=1):
    """The settlements of one provider. A route of its rule gives a merchant number, a terminal or a channel its own account, from a day on."""
    routes, sets, G = params.get("routes") or [], {}, []
    for v in V:
        day = (v.posting or v.date).isoformat()
        fit = [i for i, r in enumerate(routes) if (not r["by"] or getattr(v, r["by"]) == r["value"]) and (not r.get("from") or r["from"] <= day)]
        sets.setdefault(max(fit, key=lambda i: routes[i].get("from") or "") if fit else None, []).append(v)
    for i in sorted(sets, key=lambda i: -1 if i is None else i):
        r = {} if i is None else routes[i]
        own = {**params, **({"cards": {}, **{k: r[k] for k in ("keys", "basis", "schedule", "account")}} if r else {})}
        for g in dp.group(sets[i], own, approved):
            if first <= g.due <= last:
                g.account, g.says = own.get("account"), frozenset(params.get("words") or ())
                g.key += f"|{r['by']}={r['value']}|{r.get('from') or ''}" if r else ""
                G.append(g)
    G.sort(key=lambda g: g.due)
    for n, g in enumerate(G, start):
        g.id = g.label = f"S-{n}"
    return G


DEFAULT = {"keys": [], "basis": "net", "schedule": "day"}


def _settle(V, B, rules, limits, first, last, out, names=lambda p: ()):
    G, used = [], []
    for provider in sorted({v.provider or "" for v in V}):
        vs = [v for v in V if (v.provider or "") == provider]
        lost = [v for v in vs if not v.posting and not v.margin]
        r = rules.get(provider)
        for cur in sorted({v.currency for v in lost}) if not r or r.params.get("days") is None else ():  # never silent: this money cannot be followed to the bank
            some = [v for v in lost if v.currency == cur]
            out.find(3, "no_settlement_date", f"{len(some)} card records of {money(sum(v.minor for v in some), cur)} {cur} have no settlement date, so their deposit cannot be checked", f"no_settlement_date|{provider}|{cur}|{first:%Y-%m}")
        if r:
            params, approved, note = r.params, True, {"id": str(r.id), "version": r.version, "params": r.params}
        else:
            p = _best(vs, B, limits, names(provider))
            params, approved, note = p["rule"] if p else DEFAULT, False, {"params": p["rule"] if p else DEFAULT, "score": p["score"] if p else None}
        gs = _groups(vs, params, approved, first - timedelta(days=FILE_MARGIN), last + timedelta(days=BANK_MARGIN), len(G) + 1)
        ends, day = {f(v.date for v in vs) for f in (min, max)}, {v.id: v.date for v in vs}
        for g in gs:
            g.margin, g.cut = not first <= min(day[i] for i in g.members) <= last, any(day[i] in ends for i in g.members)
        G += gs
        used.append({"provider": provider, "status": "approved" if approved else "proposed" if note["score"] is not None else "assumed", **note})
    return G, used


def _solve(c, entity, first, last, as_of, limits, old=None):
    """old: a finished run. Then everything is what that run used, and not what is there today."""
    P, V, B = _load(c, entity, first, last, old and [i["import"] for i in old["inputs"]])
    if not (P or V or B):
        raise CannotRun("There is nothing to reconcile in this period. Import the files first.")
    out = Result()
    made, rates = exceptions.load(c, entity, old and old["decided"])
    match_sales(*decide.by_hand(1, P, V, made, out), limits, out)
    contracts = fees.load(c, entity, old and [k["id"] for k in old["contracts"]])
    approved = {u["provider"]: SimpleNamespace(id=u["id"], version=u["version"], params=u["params"]) for u in old["rules"] if u["status"] == "approved"} if old else _rules(c, entity)
    G, used = _settle(V, B, approved, limits, first, last, out, lambda p: _names(c, p))
    end = as_of or max((b.date for b in B), default=last)
    account = {u["provider"]: {r["account"] for r in u["params"].get("routes") or [u["params"]]} for u in used if u["status"] == "approved" and u["params"].get("account")}
    monthly, lines = calc.service_fees(B, contracts, out, account, (first, last))
    saved = old and (old["decided"].get("late") or {"lines": [], "deposits": []})
    late = Late(c, lambda where, v: [x for x, _ in _records(c, where, v)], entity, last + timedelta(days=BANK_MARGIN), first - timedelta(days=FILE_MARGIN), len(G) + 1, made, saved)
    dp.match_deposits(*decide.by_hand(3, G, lines, made, out), limits, out, end, late)
    paid = fx.pay_in_other_currency(G, lines, rates, made, limits, out)
    index = {x.id: x for x in (*P, *V, *B, *G, *late.B, *late.G)}
    decide.accept_losses(out, index, made)
    settled = {i: (g.id, g.label) for g in G if not g.margin for i in g.members}
    outside = {v.id for v in V if v.margin}
    checks = [a for a in calc.assess([v for v in V if not v.margin or v.id in settled], contracts, settled) if a.level == "settlement" or a.id not in outside]
    checks += monthly
    found = problems.problems(out, checks, paid, index, first)
    files = {n: [str(min(x.date for x in xs)), str(max(x.date for x in xs))] for n, xs in (("pos", P), ("provider", V), ("bank", B)) if xs}  # how far each file reaches
    decided = {"files": files, "decisions": [d.id for d in made], "rates": [r.id for r in rates], **({"late": n} if (n := late.note()) else {})}
    B, G = B + late.B, G + late.G
    return P, V, B, G, used, out, end, checks, paid, found, decided, [{"id": k.id, "provider": k.provider, "version": k.version} for k in contracts]


def _looked(decided):
    """The records outside the period that were looked at for late money."""
    n = decided.get("late") or {"lines": [], "deposits": []}
    return [*n["lines"], *(i for d in n["deposits"] for i in (*d["members"], *(x[0] for x in d["lines"])))]


def run(engine, person, entity, first, last, as_of=None, limits=None):
    """If someone else changed a case or finished a run meanwhile, the work starts again from the new state."""
    person.need("recon.run")
    when_quiet(engine, person, entity)
    for left in (4, 3, 2, 1, 0):
        try:
            return _run(engine, person, entity, first, last, as_of, limits)
        except (DBAPIError, psycopg.Error) as e:  # the bulk writes speak to psycopg directly
            cause = getattr(e, "orig", e)
            if not left or getattr(cause, "sqlstate", "") not in ("40001", "40P01") and "exception_case_org_id_entity_id_name" not in str(cause):
                raise


def plain(x):
    return json.dumps(x, sort_keys=True, default=str, ensure_ascii=False)


def sha(x):
    return hashlib.sha256(plain(x).encode()).hexdigest()


def _print_result(out, checks, paid):
    return sha([[[m.step, m.rule, m.final, m.left, m.right, m.difference] for m in out.matches], [[o.step, o.id, o.minor, o.cls] for o in out.open], [f.text for f in out.findings], [[a.level, a.id, a.rule, a.expected, a.actual, a.vat_expected, a.vat_actual, a.cls] for a in checks], [[e.settlement, e.bank, str(e.rate.rate), e.received, e.final] for e in paid]])


def _run(engine, person, entity, first, last, as_of, limits):
    limits = limits or Limits()
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        if not c.execute(text("select 1 from legal_entity where id = :e"), {"e": entity}).first():
            raise CannotRun("This company was not found")
        if c.execute(text("select 1 from generate_series(date_trunc('month', cast(:a as date)), cast(:b as date), interval '1 month') m where period_is_closed(cast(:o as uuid), cast(:e as uuid), cast(m as date)) limit 1"), {"o": person.org_id, "e": entity, "a": first, "b": last}).first():
            raise CannotRun("This period holds a closed month. Choose days after it, or two people can open the month again first")
        P, V, B, G, rules, out, end, checks, paid, found, decided, contracts = _solve(c, entity, first, last, as_of, limits)
        ids = [x.id for x in (*P, *V, *B)] + _looked(decided)
        inputs = [{"import": str(r[0]), "file": r[1], "sha256": r[2]} for r in c.execute(text("select distinct b.id, b.file_name, b.sha256 from txn_source l join source_row s on s.id = l.source_row_id join import_batch b on b.id = s.batch_id where l.txn_id = any(:i) order by b.sha256, b.id"), {"i": ids})]
        saved = asdict(limits)
        run_id = c.execute(text("""insert into recon_run(org_id, entity_id, date_from, date_to, as_of, engine, limits, inputs, rules, contracts, decided, input_print, created_by) values (:o, :e, :a, :b, :z, :v, cast(:l as jsonb), cast(:i as jsonb), cast(:r as jsonb), cast(:c as jsonb), cast(:d as jsonb), :p, :u) returning id"""),
                           {"o": person.org_id, "e": entity, "a": first, "b": last, "z": end, "v": ENGINE, "l": plain(saved), "i": plain(inputs), "r": plain(rules), "c": plain(contracts), "d": plain(decided), "p": sha([ENGINE, str(entity), first, last, end, saved, inputs, rules, contracts, decided]), "u": person.user_id}).scalar()
        put = _store(c.connection.driver_connection, person.org_id, run_id, P, V, B, G, out, checks, paid)
        exceptions.store(c, put, person, run_id, entity, found, first, last, end)
        result = _print_result(out, checks, paid)
        totals = _totals(c, run_id)
        c.execute(text("update recon_run set status = 'finished', finished_at = clock_timestamp(), totals = cast(:t as jsonb), result_print = :p where id = :r"), {"t": plain(totals), "p": result, "r": run_id})
    count_again(engine, person, "runs")
    history.seal(engine, person)
    return report(engine, person, str(run_id))


def writer(raw, head):
    """Many rows at once. Protected tables take no bulk copy, so the rows go through a temporary one. head: the columns that are the same in every row."""
    def put(table, columns, rows):
        types = ", ".join(f"{c} {t}" for c, t in columns)
        names = ", ".join(c for c, _ in columns)
        with raw.cursor() as k:
            k.execute(f"create temp table to_{table} ({types}) on commit drop")
            with k.copy(f"copy to_{table} from stdin") as f:
                for r in rows:
                    f.write_row(r)
            k.execute("discard plans")  # lookups made while the tables were small are very slow on large ones
            k.execute(f"insert into {table} ({', '.join(head)}, {names}) {'overriding system value' if columns[0][0] == 'id' else ''} select {', '.join(f'%({h})s' for h in head)}, {names} from to_{table}", head)
    return put


def _store(raw, org, run_id, P, V, B, G, out, checks, paid):
    """Returns its way of writing many rows at once, for the cases of the same run."""
    cur = {x.id: x.currency for x in (*P, *V, *B)} | {g.id: g.currency for g in G}
    amount = lambda minor, i: Money(minor, cur[i]).amount
    put = writer(raw, {"org_id": org, "run_id": run_id})
    with raw.cursor() as k:
        def ids(table, n):
            return [r[0] for r in k.execute("select nextval(pg_get_serial_sequence(%s, 'id')) from generate_series(1, %s)", [table, n]).fetchall()]

        gid = dict(zip((g.id for g in G), ids("settlement", len(G))))
        num, word = "numeric", "text"
        put("settlement", [("id", "bigint"), ("label", word), ("provider_id", "uuid"), ("due", "date"), ("currency", word), ("places", "int"), ("gross", num), ("fee", num), ("vat", num), ("net", num), ("basis", word), ("sales", "int"), ("terminals", "text[]"), ("batches", "text[]"), ("scheme", word), ("approved", "boolean"), ("margin", "boolean"), ("key", word)],
            ([gid[g.id], g.label, g.provider, g.due, g.currency, places(g.currency), *(amount(a, g.id) for a in (g.gross, g.fee, g.vat, g.net)), g.basis, len(g.members), sorted(g.terminals), sorted(g.batches), g.scheme, g.approved, g.margin, g.key] for g in G))
        put("settlement_line", [("settlement_id", "bigint"), ("txn_id", "bigint")], ([gid[g.id], i] for g in G for i in g.members))
        mid, fid = ids("recon_match", len(out.matches)), ids("finding", len(out.findings))
        put("recon_match", [("id", "bigint"), ("step", "int"), ("rule", word), ("type", word), ("final", "boolean"), ("difference", num), ("days", "int"), ("currency", word), ("why", word), ("decision_id", "uuid")],
            ([i, m.step, m.rule, m.type, m.final, amount(m.difference, (m.left or m.right)[0][0]), m.days, cur[(m.left or m.right)[0][0]], m.why, m.decision] for i, m in zip(mid, out.matches)))
        put("match_line", [("match_id", "bigint"), ("side", word), ("txn_id", "bigint"), ("settlement_id", "bigint"), ("part", word), ("amount", num)],
            ([i, side, None if x in gid else x, gid.get(x), part, amount(a, x)] for i, m in zip(mid, out.matches) for side, lines in (("left", m.left), ("right", m.right)) for x, part, a in lines))
        put("finding", [("id", "bigint"), ("step", "int"), ("kind", word), ("sentence", word)], ([i, f.step, f.kind, f.text] for i, f in zip(fid, out.findings)))
        put("open_item", [("step", "int"), ("side", word), ("txn_id", "bigint"), ("settlement_id", "bigint"), ("amount", num), ("class", word), ("finding_id", "bigint"), ("decision_id", "uuid")],
            ([o.step, o.side, None if o.id in gid else o.id, gid.get(o.id), amount(o.minor, o.id), o.cls, fid[o.finding] if o.finding is not None else None, o.decision] for o in out.open))

        aid, some = ids("fee_assessment", len(checks)), lambda a, minor: None if minor is None else Money(minor, a.currency).amount
        put("fee_assessment", [("id", "bigint"), ("level", word), ("txn_id", "bigint"), ("settlement_id", "bigint"), ("provider_id", "uuid"), ("contract_id", "uuid"), ("rule_id", "uuid"), ("records", "int"), ("currency", word), ("basis", num), ("expected", num), ("actual", num), ("vat_expected", num), ("vat_actual", num), ("class", word), ("note", word)],
            ([i, a.level, None if a.level == "settlement" else a.id, gid.get(a.id) if a.level == "settlement" else None, a.provider, a.contract, a.rule, len(a.members), a.currency, *(some(a, x) for x in (a.basis, a.expected, a.actual, a.vat_expected, a.vat_actual)), a.cls, ". ".join(a.notes)] for i, a in zip(aid, checks)))
        put("fee_assessment_line", [("assessment_id", "bigint"), ("txn_id", "bigint")], ([i, t] for i, a in zip(aid, checks) for t in a.members))
        put("fx_difference", [("settlement_id", "bigint"), ("txn_id", "bigint"), ("rate_id", "uuid"), ("amount", num), ("currency", word), ("expected", num), ("received", num), ("target", word), ("final", "boolean"), ("why", word), ("decision_id", "uuid")],
            ([gid[e.settlement], e.bank, e.rate.id, Money(e.amount, e.currency).amount, e.currency, Money(e.expected, e.target).amount, Money(e.received, e.target).amount, e.target, e.final, e.why, e.decision] for e in paid))
    return put


def _large(c, q, v):
    """Reads everything a run stored. The database does not know yet how large it is, and would look up the rows one by one."""
    c.execute(text("set local enable_nestloop = off"))
    rows = c.execute(q, v).all()
    c.execute(text("set local enable_nestloop = on"))
    return rows


# A bank line that paid a deposit is in the period when that deposit is, whatever day the money arrived. One row for each such line of run :r.
PAID_FOR = """(select x.txn_id, bool_and(g.margin) as outside from (
      select b.txn_id, l.settlement_id from match_line b join match_line l on l.match_id = b.match_id and l.run_id = b.run_id where b.run_id = :r and b.side = 'right' and b.txn_id is not null and l.settlement_id is not null
      union all select txn_id, settlement_id from fx_difference where run_id = :r) x join settlement g on g.id = x.settlement_id group by x.txn_id)"""


def _totals(c, run_id):
    """Counted from what was stored. Records outside the period that helped a match are shown apart."""
    q = text(f"""with r as (select * from recon_run where id = :r),
      p as materialized (select * from {PAID_FOR} z),
      x as (select case when l.settlement_id is not null then 'settlement' else t.side end as side, coalesce(t.currency, s.currency) as currency, case when m.final then 'matched' else 'suggested' end as state, l.amount, coalesce(t.id, s.id) as id,
              case when l.settlement_id is not null then s.margin else coalesce(p.outside, t.txn_date not between r.date_from and r.date_to) end as outside
            from match_line l join recon_match m on m.id = l.match_id cross join r left join txn t on t.id = l.txn_id left join p on p.txn_id = l.txn_id left join settlement s on s.id = l.settlement_id where l.run_id = :r and m.run_id = :r
            union all select o.side, coalesce(t.currency, s.currency), o.class, o.amount, coalesce(t.id, s.id), false from open_item o left join txn t on t.id = o.txn_id left join settlement s on s.id = o.settlement_id where o.run_id = :r
            union all select v.side, v.currency, case when f.final then 'paid in another currency' else 'suggested' end, v.amount, v.id, v.outside from fx_difference f cross join r join settlement s on s.id = f.settlement_id join txn t on t.id = f.txn_id left join p on p.txn_id = f.txn_id
              cross join lateral (values ('settlement', f.currency, f.amount, s.id, s.margin), ('bank', f.target, f.received, t.id, coalesce(p.outside, t.txn_date not between r.date_from and r.date_to))) v(side, currency, amount, id, outside) where f.run_id = :r)
      select side, currency, state, outside, count(distinct id), sum(amount) from x group by 1, 2, 3, 4 order by 1, 2, 4, 3""")
    out = {}
    for side, currency, state, outside, n, a in _large(c, q, {"r": run_id}):
        box = out.setdefault(currency, {}).setdefault(side, {})
        if outside:
            box = box.setdefault("outside the period", {})
        else:
            t = box.setdefault("total", {"count": 0, "amount": "0"})
            t["amount"] = str(Money.of(t["amount"], currency).amount + a)
            t["count"] += n
        box[state] = {"count": n, "amount": str(a)}
    return out


RUN = """select r.id, r.entity_id, e.name as company, r.date_from, r.date_to, r.as_of, r.status, r.created_at, u.name as "by", r.totals, r.cleared_at{more} from recon_run r join legal_entity e on e.id = r.entity_id join app_user u on u.id = r.created_by"""


def covers(engine, person):
    """The first and the last day of the records of every company, side by side, so a person can choose days that all files hold."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("""select entity_id, side, min(txn_date) as first, max(txn_date) as last from txn where not void group by 1, 2 order by 1, 2""")).mappings()]


def runs(engine, person):
    """The newest first. counts: the days of the run that count, because no later run and no later choice covers them."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        got = [dict(r) for r in c.execute(text(RUN.format(more="") + " order by r.created_at desc, r.id limit :n"), {"n": PAGE}).mappings()]
        counts = _counts(c)
    return [{**r, "counts": counts.get(r["id"], [])} for r in got]


def _counts(c, entity=None):
    """Each day of each company belongs to one run only: the one that was made, or chosen, last. {run: [[first day, last day], ...]}"""
    out, taken = {}, {}
    for r in c.execute(text("select r.id, r.entity_id, r.date_from, r.date_to from recon_run r where r.status = 'finished' and r.cleared_at is null and (cast(:e as uuid) is null or r.entity_id = :e) order by counts_since(r.id) desc, r.id"), {"e": entity}):
        used, day, parts = taken.setdefault(r.entity_id, set()), r.date_from, []
        while day <= r.date_to:
            if day not in used:
                used.add(day)
                if parts and parts[-1][1] == day - timedelta(1):
                    parts[-1][1] = day
                else:
                    parts.append([day, day])
            day += timedelta(1)
        out[r.id] = parts
    return out


def choose(engine, person, run_id, reason):
    """This run counts for its days, although a newer one exists. A later run replaces it again."""
    person.need("recon.run")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select id, entity_id, date_from, date_to from recon_run where id = :r"), {"r": run_id}).first()
        if not r:
            return None
        if _counts(c, r.entity_id).get(r.id) == [[r.date_from, r.date_to]]:
            raise CannotRun("This run already counts for all its days")
        return {"id": str(c.execute(text("insert into run_choice(org_id, run_id, reason, created_by) values (:o, :r, :w, :u) returning id"), {"o": person.org_id, "r": run_id, "w": reason, "u": person.user_id}).scalar())}


def check_again(engine, person, run_id):
    """Calculates a finished run again from the files, rules, contracts and decisions it used, and compares every line with what was stored. The run is not touched, and the answer is kept."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        r = c.execute(text("select * from recon_run where id = :r and status = 'finished'"), {"r": run_id}).mappings().first()
        if not r:
            return None
        places_ = [] if r["engine"] != ENGINE else _compare(c, r)
        answer = "older" if r["engine"] != ENGINE else "different" if places_ else "same"
        c.execute(text("insert into run_check(org_id, run_id, answer, engine, places, created_by) values (:o, :r, :a, :v, cast(:p as jsonb), :u)"), {"o": person.org_id, "r": run_id, "a": answer, "v": ENGINE, "p": plain(places_), "u": person.user_id})
    return {"answer": answer, "places": places_, "engine": r["engine"], "now": ENGINE, "details": r["cleared_at"] is None}


def _compare(c, r):
    """What is not the same, with its place. At most 50 places, the first of each kind before the next."""
    first, last, limits = r["date_from"], r["date_to"], Limits(**r["limits"])
    wrong = []
    say = lambda what, where="", before="", now="": wrong.append({"what": what, "where": str(where), "stored": str(before), "calculated": str(now)})
    if sha([r["engine"], str(r["entity_id"]), first, last, r["as_of"], r["limits"], r["inputs"], r["rules"], r["contracts"], r["decided"]]) != r["input_print"]:
        say("what the run used")
    try:
        P, V, B, G, _, out, _, checks, paid, *_ = _solve(c, r["entity_id"], first, last, r["as_of"], limits, r)
    except CannotRun as e:
        say("the records of the run", now=e)
        return wrong
    cur = {x.id: x.currency for x in (*P, *V, *B)} | {g.id: g.currency for g in G}
    label = {x.id: f"#{x.id}" for x in (*P, *V, *B)} | {g.id: g.label for g in G}
    amount = lambda minor, i: Money(minor, cur[i]).amount
    if r["cleared_at"] is None:
        rows = lambda q: Counter(tuple(x) for x in _large(c, text(q), {"r": r["id"]}))
        name = "coalesce('#' || x.txn_id, s.label)"
        pairs = (("deposit", rows("select s.label, s.due, s.currency, s.gross, s.fee, s.vat, s.net from settlement s where s.run_id = :r"),
                  Counter((g.label, g.due, g.currency, *(amount(a, g.id) for a in (g.gross, g.fee, g.vat, g.net))) for g in G)),
                 ("match", rows(f"select {name}, m.step, m.rule, m.final, x.part, x.amount from match_line x join recon_match m on m.id = x.match_id left join settlement s on s.id = x.settlement_id where x.run_id = :r and m.run_id = :r"),
                  Counter((label[i], m.step, m.rule, m.final, part, amount(a, i)) for m in out.matches for side in (m.left, m.right) for i, part, a in side)),
                 ("difference", rows(f"select {name}, x.step, x.class, x.amount from open_item x left join settlement s on s.id = x.settlement_id where x.run_id = :r"), Counter((label[o.id], o.step, o.cls, amount(o.minor, o.id)) for o in out.open)),
                 ("fee check", rows(f"select {name}, x.level, x.class, x.expected, x.actual, x.vat_expected, x.vat_actual from fee_assessment x left join settlement s on s.id = x.settlement_id where x.run_id = :r"),
                  Counter((label[a.id], a.level, a.cls, *(None if v is None else Money(v, a.currency).amount for v in (a.expected, a.actual, a.vat_expected, a.vat_actual))) for a in checks)),
                 ("payment in another currency", rows("select s.label, x.txn_id, x.received, x.final from fx_difference x join settlement s on s.id = x.settlement_id where x.run_id = :r"), Counter((label[e.settlement], e.bank, Money(e.received, e.target).amount, e.final) for e in paid)))
        text_of = lambda k: ", ".join(str(v) for v in k[1:] if v is not None and v != "")
        for what, stored, now in pairs:
            left, new = list((stored - now).elements()), {}
            for k in (now - stored).elements():
                new.setdefault(k[0], []).append(k)
            left.sort(key=str)
            for k in left[:10]:
                other = new.get(k[0])
                say(what, k[0], text_of(k), text_of(other.pop(0)) if other else "")
            for k in [k for ks in new.values() for k in ks][:10] if len(left) < 10 else ():
                say(what, k[0], "", text_of(k))
        if _totals(c, r["id"]) != r["totals"]:
            say("the totals of the run")
    if _print_result(out, checks, paid) != r["result_print"] and not wrong:
        say("the result")
    return wrong[:50]


def report(engine, person, run_id):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text(RUN.format(more=", r.engine, r.limits, r.inputs, r.rules, r.contracts, r.decided, r.input_print, r.result_print, (select jsonb_agg(jsonb_build_object('reason', x.reason, 'by', w.name, 'at', x.created_at) order by x.created_at) from run_choice x join app_user w on w.id = x.created_by where x.run_id = r.id) as chosen, (select jsonb_build_object('answer', x.answer, 'by', w.name, 'at', x.created_at) from run_check x join app_user w on w.id = x.created_by where x.run_id = r.id order by x.created_at desc limit 1) as checked") + " where r.id = :r"), {"r": run_id}).mappings().first()
        if not r:
            return None
        rules = c.execute(text("select rule, final, count(*) from recon_match where run_id = :r group by 1, 2 order by 1, 2"), {"r": run_id}).all()
        charges = c.execute(text("select class, count(*), sum(records) from fee_assessment where run_id = :r group by 1 order by 1"), {"r": run_id}).all()
        kinds = c.execute(text("select kind, count(*) from finding where run_id = :r group by 1 order by 2 desc, 1"), {"r": run_id}).all()
        found = c.execute(text("select class, count(*), sum(items) from exception_sighting where run_id = :r group by 1 order by 1"), {"r": run_id}).all()
        counts = _counts(c, r["entity_id"]).get(r["id"], [])
    return {**r, "counts": counts, "cases": [{"class": k, "cases": n, "items": m} for k, n, m in found], "matches": [{"rule": a, "final": b, "count": n} for a, b, n in rules], "findings": [{"kind": k, "count": n} for k, n in kinds], "fees": [{"class": k, "checks": n, "records": m} for k, n, m in charges]}


# where a record came from: file, sheet and row
# the names inside are long on purpose: a short one that the outer question also uses would compare a record with itself
SOURCE = "(select jsonb_agg(jsonb_build_object('file', in_batch.file_name, 'sheet', in_row.sheet, 'row', in_row.row_no) order by in_row.id) from txn_source in_link join source_row in_row on in_row.id = in_link.source_row_id join import_batch in_batch on in_batch.id = in_row.batch_id where in_link.txn_id = {t})"


# The records are found first and their matches after them. The other way round, every match of a large run is opened one by one.
FOUND = """select l.match_id from match_line l where l.run_id = :r and l.txn_id = any(array(select t.id from txn t where strpos(lower(t.reference || ' ' || t.description), lower(:q)) > 0))
    union all select l.match_id from settlement g join match_line l on l.settlement_id = g.id where g.run_id = :r and l.run_id = :r and strpos(lower(g.label), lower(:q)) > 0
    union all select l.match_id from match_line l where l.run_id = :r and l.amount = cast(:x as numeric)"""


def matches(engine, person, run_id, final=None, step=None, after=0, find=None):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        got = [dict(r) for r in c.execute(text(f"select id, step, rule, type, final, difference, days, currency, why from recon_match where run_id = :r and id > :a and (cast(:f as boolean) is null or final = :f) and (cast(:s as int) is null or step = :s) and (cast(:q as text) is null or id in ({FOUND})) order by id limit :n"), {"r": run_id, "a": after, "f": final, "s": step, "n": PAGE, "q": find, "x": find if find and re.fullmatch(r"-?\d{1,15}(\.\d{1,3})?", find) else None}).mappings()]
        lines = {}
        for x in c.execute(text(f"""select m.match_id, m.side, m.part, m.amount, m.txn_id, m.settlement_id, coalesce(t.side, 'settlement') as record, coalesce(t.txn_date, s.due) as date, coalesce(t.reference, s.label) as name, t.description, {SOURCE.format(t='m.txn_id')} as source
                from match_line m left join txn t on t.id = m.txn_id left join settlement s on s.id = m.settlement_id where m.match_id = any(:i) order by m.match_id, m.side, m.txn_id, m.part"""), {"i": [m["id"] for m in got]}).mappings():
            lines.setdefault(x["match_id"], []).append({k: v for k, v in x.items() if k != "match_id" and v not in (None, "")})
    return [{**m, "lines": lines.get(m["id"], [])} for m in got]


def open_items(engine, person, run_id, cls=None, step=None, after=0, find=None, side=None, day=None, branch=None, provider=None, channel=None):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        q = text(f"""select o.id, o.step, o.side, o.txn_id, o.settlement_id, o.amount, coalesce(t.currency, s.currency) as currency, o.class, f.kind, f.sentence, coalesce(t.txn_date, s.due) as date, coalesce(t.reference, s.label) as name, t.description, {SOURCE.format(t='o.txn_id')} as source
            from open_item o left join finding f on f.id = o.finding_id left join txn t on t.id = o.txn_id left join settlement s on s.id = o.settlement_id left join terminal m on m.id = t.terminal_id where o.run_id = :r and o.id > :a and (cast(:c as text) is null or o.class = :c or (:c = 'problems' and o.class <> 'not card money')) and (cast(:s as int) is null or o.step = :s)
              and (cast(:side as text) is null or o.side = :side) and (cast(:day as date) is null or coalesce(t.txn_date, s.due) = :day) and (cast(:b as text) is null or coalesce(cast(coalesce(t.branch_id, m.branch_id) as text), 'none') = :b) and (cast(:p as text) is null or coalesce(cast(coalesce(t.provider_id, s.provider_id) as text), 'none') = :p) and (cast(:h as text) is null or coalesce(nullif(t.channel, ''), 'none') = :h)
              and (cast(:q as text) is null or strpos(lower(coalesce(t.reference, s.label) || ' ' || coalesce(t.description, '') || ' ' || coalesce(f.sentence, '')), lower(:q)) > 0 or trim_scale(o.amount)::text = :q) order by o.id limit :n""")
        return [dict(r) for r in c.execute(q, {"r": run_id, "a": after, "c": cls, "s": step, "n": PAGE, "q": find, "side": side, "day": day, "b": branch, "p": provider, "h": channel}).mappings()]


# ------------------------------------------------------------ provider rules
def rules(engine, person):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("""select r.id, r.entity_id, r.provider_id, p.name as provider, r.version, r.params, r.created_by, u.name as proposed_by, r.created_at, v.name as approved_by, a.created_at as approved_at
            from settlement_rule r join provider p on p.id = r.provider_id join app_user u on u.id = r.created_by left join settlement_rule_approval a on a.rule_id = r.id left join app_user v on v.id = a.approved_by order by p.name, r.version desc""")).mappings()]


def simulate(engine, person, entity, provider, first, last, params=None):
    """What a rule would do, without saving anything. Without a rule, the engine proposes one."""
    person.need("recon.run")
    limits = Limits()
    with work(engine, person.org_id, person.user_id, steady=True) as c:
        _, V, B = _load(c, entity, first, last)
        V, now_ = [v for v in V if v.provider == str(provider)], _rules(c, entity).get(str(provider))
        best = None if params else _best(V, B, limits, _names(c, provider))
        if not params and not best:
            raise CannotRun("No way of paying could be found. Check that the card file has a settlement date and that the bank statement is imported.")

        def try_(p):
            G = _groups(V, p, True, first, last)
            out = dp.match_deposits(G, B, limits, Result())
            left = Counter()
            for o in out.open:
                if o.side == "settlement":
                    left[o.cls] += 1
            return {"settlements": len(G), "received": sum(m.final for m in out.matches), "suggested": sum(not m.final for m in out.matches), "open": dict(left)}
        params = _with_calendar(c, params or best["rule"])
        return {"params": params, "score": best and best["score"], "result": try_(params), "current": {"version": now_.version, "result": try_(now_.params)} if now_ else None}


def propose_rule(engine, person, entity, provider, params):
    person.need("decision.propose")
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"rule/{entity}/{provider}"})
        used = {a for a in (params.get("account"), *(r["account"] for r in params.get("routes") or ())) if a}
        if used and c.execute(text("select count(*) from bank_account where id = any(:a) and entity_id = :e"), {"a": list(used), "e": entity}).scalar() != len(used):
            raise CannotRun("This bank account does not belong to the company")
        _with_calendar(c, params)
        return dict(c.execute(text("""insert into settlement_rule(org_id, entity_id, provider_id, version, params, created_by) select :o, :e, :p, coalesce(max(version), 0) + 1, cast(:j as jsonb), :u from settlement_rule where entity_id = :e and provider_id = :p returning id, version"""),
                              {"o": person.org_id, "e": entity, "p": provider, "j": json.dumps(params), "u": person.user_id}).mappings().one())


def approve_rule(engine, person, rule):
    person.need("decision.approve")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select created_by from settlement_rule where id = :r"), {"r": rule}).first()
        if not r:
            raise CannotRun("This rule was not found")
        need_second_person(r[0], person.user_id)
        c.execute(text("insert into settlement_rule_approval(rule_id, org_id, approved_by) values (:r, :o, :u)"), {"r": rule, "o": person.org_id, "u": person.user_id})
