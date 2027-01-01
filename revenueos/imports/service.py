"""Brings one file in, completely or not at all."""
import hashlib, json, re
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ..core.db import count_again, lock, work
from ..core.money import places
from . import check as ch, columns as col, files
from .reasons import TEXT
from .values import holds_card

LIMIT = 200


def _source(c, source_id):
    s = c.execute(text("""select s.id, s.kind, s.name, s.channel, s.provider_id, s.bank_account_id, coalesce(a.entity_id, s.entity_id) as entity_id, coalesce(a.currency, s.currency) as currency, e.country
        from data_source s left join bank_account a on a.id = s.bank_account_id left join legal_entity e on e.id = coalesce(a.entity_id, s.entity_id) where s.id = :i and s.active"""), {"i": source_id}).mappings().first()
    if not s:
        raise ch.Refused("This source was not found, or it is closed.")
    return s


def _same_file(c, source_id, sha):
    r = c.execute(text("select file_name, created_at from import_batch where source_id = :s and sha256 = :h and status not in ('failed', 'taken back')"), {"s": source_id, "h": sha}).first()
    if r:
        raise ch.Refused(f'This file was already imported on {r[1]:%d %B %Y} as "{r[0]}". Nothing was added.')


def _titles(c, source, sheets, mapping=None):
    """The titles of the file and, when a person showed them, where they stand. Titles that were shown once are found again on any row."""
    kind, at = source["kind"], (mapping or {}).get("title_row")
    if at:
        return ch.table(sheets, kind, at)[0], at
    shown = {} if mapping else {s: set(filter(None, (m.get("columns") or {}).values())) for s, m in c.execute(text("select distinct on (signature) signature, mapping from import_mapping where source_id = :s order by signature, version desc"), {"s": source["id"]}) if m.get("title_row")}
    for title, rows in sheets if shown else ():
        for no, cells in rows[:40]:
            here = {str(x).strip() for x in cells if x not in (None, "")}
            if any(want <= here for want in shown.values()):
                names = ch.table(sheets, kind, [title, no])[0]
                if col.signature(names, kind) in shown:
                    return names, [title, no]
    return ch.table(sheets, kind)[0], None


def examine(c, source, path, mapping=None, sheets=None, hidden=(), only=None, whole=None):
    """Read and check the file. Stores nothing."""
    if sheets is None:
        sheets, hidden = files.read(path)
        sheets = files.only(sheets, only)
    names, at = _titles(c, source, sheets, mapping)
    sign = col.signature(names, source["kind"])
    saved = c.execute(text("select mapping, version from import_mapping where source_id = :s and signature = :g order by version desc limit 1"), {"s": source["id"], "g": sign}).first()
    chosen = {**mapping, "title_row": at} if mapping else {**saved[0], "title_row": at} if saved else None
    ctx = ch.Context(source["kind"], source["currency"], source["country"] or "", c.execute(text("select current_date")).scalar(), source["channel"] if source["kind"] == "ledger" else "")
    done = ch.check(sheets, hidden, ctx, dict(chosen) if chosen else None)
    prints = [x.print for x in done.rows if x.txn]
    before = Counter({p: n for p, n in c.execute(text("""select left(s.fingerprint, 32), count(*) from source_row s join import_batch b on b.id = s.batch_id
        where b.source_id = :s and b.status = 'finished' and s.quality in ('accepted','warned') and s.fingerprint <> '' and left(s.fingerprint, 32) = any(:p) group by 1"""), {"s": source["id"], "p": prints})}) if prints else Counter()
    if source["kind"] == "provider" and before:
        _completed(c, source, done, before)
    if whole:
        _whole(c, source, done, whole, before)
    ch.drop_known(done, before)
    if source["kind"] != "ledger":
        _link(c, source, done)
    return done, sign, saved, chosen


def _completed(c, source, done, before):
    """A provider often writes a payment first without its settlement day and its fee, and again with them. Such a row is the same payment with more to say: leaving it out without a word would keep the old figures for ever."""
    saved = defaultdict(list)
    for p, day, fee, vat in c.execute(text("""select left(s.fingerprint, 32), t.posting_date, (select sum(x.amount) from txn_component x where x.txn_id = t.id and x.kind = 'fee'), (select sum(x.amount) from txn_component x where x.txn_id = t.id and x.kind = 'vat_on_fee')
            from source_row s join import_batch b on b.id = s.batch_id join txn_source l on l.source_row_id = s.id join txn t on t.id = l.txn_id
            where b.source_id = :s and b.status = 'finished' and s.quality in ('accepted','warned') and left(s.fingerprint, 32) = any(:p)"""), {"s": source["id"], "p": list(before)}):
        saved[p].append((day, fee, vat))
    plain = lambda m: m and m.amount
    same = lambda new, old: all(n is None or n == o or not n and not o for n, o in zip(new, old))  # what the new row leaves empty says nothing
    other = []
    for x in done.rows:
        if x.txn and x.strong and x.print in saved:
            new = x.txn["posting_date"], plain(x.txn["fee"]), plain(x.txn["vat"])
            if not any(same(new, old) for old in saved[x.print]):
                other.append(x.no)
    if other:
        raise ch.Refused(f"{len(other)} payments of this file are already here with another settlement day, fee or VAT. The first is in row {other[0]}. Nothing was stored. Take back the earlier file of this source, then add this one. It must hold every day of the earlier file.")


def _link(c, source, done):
    """Names in the file become the branches, terminals and methods of the platform. An unknown name is reported, never invented."""
    q = lambda s: c.execute(text(s)).all()
    branches, methods, terminals = {}, {}, {}
    # every company's names, also those this person does not work for: a row of theirs must be refused, not given to another company
    for i, e, code, name in q("select id, entity_id, code, name from all_branches()"):
        branches[col.norm(code)] = branches[col.norm(name)] = (i, e)
    for i, code, name in q("select id, code, name from payment_method where active"):
        methods[col.norm(code)] = methods[col.norm(name)] = i
    for i, p, b, e, code in q("select id, provider_id, branch_id, entity_id, code from all_terminals()"):
        terminals.setdefault(ch.val.machine(code)[0], []).append((i, p, b, e))
    channels = {ch.val.machine(code)[0]: name for code, name in c.execute(text("select code, channel from channel_code where active and provider_id = :p"), {"p": source["provider_id"]})} if source["kind"] == "provider" else {}
    mine = q("select my_companies()")[0][0]
    others = 0
    lost, shared = {"branch": Counter(), "method": Counter(), "terminal": Counter()}, {}
    for x in done.rows:
        t = x.txn
        if not t:
            continue
        entity, branch, terminal, method = source["entity_id"], None, None, None
        found = [m for m in terminals.get(t["terminal_code"], ()) if source["provider_id"] in (None, m[1])]
        if len(found) == 1:
            terminal, _, branch, entity = found[0]
        elif t["terminal_code"]:
            lost["terminal"][t["terminal_code"]] += 1
        if t["branch"]:
            b = branches.get(col.norm(t["branch"]))
            if b:
                branch, entity = b
            else:
                lost["branch"][t["branch"]] += 1
        others += mine is not None and entity not in mine
        if t["method"]:
            method = next((methods[m] for m in map(col.norm, t["method"]) if m in methods), None)
            if not method:
                lost["method"][" / ".join(t["method"])] += 1
        links = (entity, branch, terminal, method, t["channel"] or channels.get(t["terminal_code"]) or channels.get(t["merchant_code"]) or source["channel"])
        t["links"] = shared.setdefault(links, links)  # one record for all rows alike: four more fields on each row would double the memory
    if others:
        raise ch.Refused(f"{others} rows of this file belong to a company that you do not work for. Nothing was stored. Ask an administrator, or add a file of your companies only.")
    lost = {k: {"names": len(v), "rows": sum(v.values()), "most": v.most_common(20)} for k, v in lost.items() if v}
    if lost:
        done.notes["not_in_lists"] = lost


def _report(done, limit=20):
    why = Counter(r for x in done.rows for r in x.reasons)
    return {"rows": ch.counts(done), "totals": ch.totals(done), "reasons": [{"code": r, "text": TEXT[r], "rows": n} for r, n in why.most_common()], "notes": done.notes,
            "examples": [{"sheet": x.sheet, "row": x.no, "quality": x.quality, "reasons": [TEXT[r] for r in x.reasons], "cells": x.cells} for x in done.rows if x.quality in ("rejected", "ignored")][:limit]}


def preview(engine, person, source_id, path, mapping=None, only=None):
    """What would happen. When a needed column is not found, it says which one and lists the titles."""
    person.need("import.run")
    with work(engine, person.org_id, person.user_id) as c:
        source = _source(c, source_id)
        _same_file(c, source_id, _sha(path))
        sheets, hidden = files.read(path)
        sheets = files.only(sheets, only)
        top = ch.top_rows(sheets)
        try:
            done, _, saved, chosen = examine(c, source, path, mapping, sheets, hidden)
        except (ch.Refused, ch.NoTitles) as e:
            at = (mapping or {}).get("title_row") or (ch.likely_titles(sheets) if isinstance(e, ch.NoTitles) else None)
            try:
                names, at = _titles(c, source, sheets, {"title_row": at} if at else None)
            except (ch.Refused, ch.NoTitles):
                names = []
            if not top:
                raise files.ReadError("This file has no rows.") from e
            columns = (mapping or {}).get("columns") or (col.guess(names, source["kind"]) if names else {})
            return {"ready": False, "problem": str(e), "columns": names, "mapping": {**(mapping or {}), "columns": columns, "title_row": at}, "top": top}
        return {"ready": True, "columns": done.names, "mapping": done.mapping, "remembered": bool(saved and not mapping), "top": top, **_report(done)}


STOP = {"file", "report", "bank", "statement", "card", "sales", "export", "xlsx", "csv", "txt", "the", "and", "of", "for", "account"}


MONTHS = "january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec from till to day".split()
SAYS = {"pos": ("branch", "method", "channel"), "provider": ("posting", "fee", "vat", "net", "merchant", "batch"), "bank": ("credit", "debit", "balance"), "ledger": ("account", "document", "debit", "credit")}  # what only this kind of file has


def _likely(sheets):
    """The kind of these sheets, from the columns that only one kind has. None when they hold no such table."""
    best = None
    for kind, own in SAYS.items():
        try:
            got = col.guess(ch.table(sheets, kind)[0], kind)
        except ch.NoTitles:
            continue
        if col.missing(got, kind) or kind == "ledger" and not got["account"]:
            continue
        points = (sum(got[f] is not None for f in own) * 2 - (len(own) if kind == "ledger" else 0) + (3 if kind == "bank" and got["credit"] and got["debit"] and got["balance"] else 0), sum(v is not None for v in got.values()))
        if best is None or points > best[0]:
            best = points, kind
    return best and best[1]


def _new(sheets, file_name, alone):
    """What a new source for this file would be called. Only an offer, a person can change every word."""
    kind = _likely(sheets)
    if not kind:
        return None
    clean = lambda s: " ".join(w for w in re.findall(r"[^\W\d_]+", s) if w.lower() not in MONTHS and w.lower() not in ("xlsx", "csv", "sheet"))
    name = clean(file_name.rsplit(".", 1)[0]) if alone else sheets[0][0].strip()
    number = ""
    if kind == "bank":  # an account number stands above the table
        above = [str(x) for _, rows in sheets for _, r in rows[:15] for x in r if isinstance(x, (str, int)) and not isinstance(x, bool)]
        number = next((m[0] for x in above if (m := re.search(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b", x.replace(" ", "").upper()))), "") or next((m[0] for x in above[:60] if (m := re.fullmatch(r"\D{0,30}?(\d{9,20})", x.strip()))), "")
        number = re.sub(r"^\D+(?=\d{9,20}$)", "", number) if not re.match(r"[A-Z]{2}\d{2}", number) else number
    return {"kind": kind, "name": name[:100] or {"pos": "Sales", "provider": "Card provider", "bank": "Bank", "ledger": "Ledger"}[kind], "number": number[:40]}


def add_source(engine, person, entity, kind, name, bank="", number=""):
    """A source for a file that is not known yet, with its card provider or bank account. How the provider pays is found by the program, and stays a proposal until two people approve it."""
    person.need("source.add")
    with work(engine, person.org_id, person.user_id) as c:
        e = c.execute(text("select id, currency from legal_entity where id = :e and active"), {"e": entity}).first()
        if not e:
            raise ch.Refused("This company was not found.")
        o, provider, account = {"o": person.org_id, "e": entity, "n": name, "c": e.currency}, None, None
        if kind == "provider":
            provider = c.execute(text("select id from provider where lower(name) = lower(:n) and active"), {"n": name}).scalar() or c.execute(text("insert into provider(org_id, code, name, kind) values (:o, :k, :n, 'both') returning id"), {**o, "k": name.upper()[:100]}).scalar()
        if kind == "bank":
            if not number:
                raise ch.Refused("Write the number of the bank account.")
            account = c.execute(text("select id from bank_account where entity_id = :e and number = :m and active"), {"e": entity, "m": number}).scalar() or c.execute(text("insert into bank_account(org_id, entity_id, bank_name, number, currency) values (:o, :e, :b, :m, :c) returning id"), {**o, "b": bank or name, "m": number}).scalar()
        i = c.execute(text("insert into data_source(org_id, kind, name, provider_id, bank_account_id, entity_id, currency) values (:o, :k, :n, :p, :a, :x, :y) returning id"), {**o, "k": kind, "p": provider, "a": account, "x": None if account else entity, "y": None if account else e.currency}).scalar()
    return {"id": str(i), "name": name, "kind": kind, "active": True, "provider_id": provider and str(provider), "bank_account_id": account and str(account)}


def recognise(engine, person, path, file_name, only=None):
    """Which source a file belongs to, best first, with the reason. Only an offer: the person still sees the file checked before anything is saved."""
    person.need("import.run")
    every, _ = files.read(path)
    sheets = files.only(every, only)
    if not only and len(every) > 1:  # one workbook can hold several files, each on its own sheet
        parts = {}
        for s in every:
            kind = _likely([s]) if len(s[1]) > 1 else None
            if kind:
                parts.setdefault((kind, col.signature(ch.table([s], kind)[0], kind)), []).append(s[0])
        if len(parts) > 1:
            return {"sources": [], "sure": False, "new": None, "parts": list(parts.values())}
    fits, words = {}, lambda s: {w for w in re.findall(r"[^\W\d_]{3,}", s.lower())} - STOP
    for kind in col.FIELDS:
        try:
            names = ch.table(sheets, kind)[0]
        except ch.NoTitles:
            continue
        got = col.guess(names, kind)
        fits[kind] = (sum(v is not None for v in got.values()), not col.missing(got, kind), col.signature(names, kind))
    call = " ".join(only) if only else file_name
    seen, stem = set(), lambda s: re.sub(r"[\W\d_]+", " ", s.rsplit(".", 1)[0].lower()).strip()
    for _, rows in sheets:
        for _, r in rows[:60]:
            seen |= {n.lstrip("0") for x in r if x is not None for n in re.findall(r"\w*\d{4,}\w*", str(x).upper().replace("-", ""))}
    out = []
    with work(engine, person.org_id, person.user_id) as c:
        for s in c.execute(text("""select s.id, s.name, s.kind, a.number, p.name as provider, a.bank_name, array(select distinct m.signature from import_mapping m where m.source_id = s.id) as signs, exists (select 1 from import_mapping m where m.source_id = s.id and m.mapping -> 'title_row' <> 'null'::jsonb) as shown, array(select b.file_name from import_batch b where b.source_id = s.id and b.status = 'finished' order by b.created_at desc limit 5) as before, array(select distinct to_jsonb(b.titles)::text from import_batch b where b.source_id = s.id and b.status = 'finished') as titles, array(select k.code from channel_code k where k.active and k.provider_id = s.provider_id) as codes
                from data_source s left join bank_account a on a.id = s.bank_account_id left join provider p on p.id = s.provider_id where s.active order by s.created_at, s.id""")).mappings():
            fit = fits.get(s["kind"])
            if s["shown"]:
                try:
                    names, at = _titles(c, s, sheets)
                    fit = (len(col.FIELDS[s["kind"]]), True, col.signature(names, s["kind"])) if at else fit
                except ch.NoTitles:
                    pass
            if not fit:
                continue
            columns, whole, sign = fit
            points, why = columns + (20 if whole else 0), ""
            same = sign in s["signs"] or any(col.signature(json.loads(x), s["kind"]) == sign for x in s["titles"])
            name = " ".join(re.findall(r"\w+", s["name"].lower()))
            if name in " ".join(re.findall(r"\w+", call.lower())):
                points, why = points + 15 + len(name), "its name is the name of this source"
            elif words(s["name"]) & words(call):
                points, why = points + 15, "its name looks like this source"
            if any(stem(f) == stem(file_name) for f in s["before"]) and (same or not only):  # one workbook with several files has one name for all of them
                points, why = points + 40, "a file with this name came from here before"
            if same:
                points, why = points + 30, why or "the same columns came from here before"
            number = re.sub(r"\W", "", s["number"] or "").upper().lstrip("0")
            if len(number) >= 4 and any(number in x for x in seen):
                points, why = points + 60, "the account number is in the file"
            if any(k.lstrip("0") in seen for k in s["codes"]):
                points, why = points + 60, "a merchant number of this provider is in the file"
            out.append({"source": str(s["id"]), "name": s["name"], "kind": s["kind"], "points": points, "why": why or ("its columns fit" if whole else ""), "fits": whole, "proof": bool(why) or not s["before"]})
    out.sort(key=lambda x: -x["points"])
    return {"sources": out[:20], "sure": bool(out) and out[0]["fits"] and out[0]["proof"] and (len(out) == 1 or out[0]["points"] >= out[1]["points"] + 5), "new": _new(sheets, file_name, not only), "parts": []}


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


FIELDS = ["row_no", "sheet", "cells", "quality", "reasons", "fingerprint", "kind", "entity_id", "branch_id", "terminal_id", "method_id", "channel", "txn_date", "txn_time", "posting_date", "currency", "places", "amount", "reference", "auth_code", "batch_code", "terminal_code", "description", "scheme", "merchant_code", "card_category", "fee", "vat"]


def named(cells, titles):
    """The cells with their titles, in the order of the file. Rows of older imports carry the titles themselves."""
    return {n: v for n, v in zip(titles, cells) if v is not None} if isinstance(cells, list) else cells


def _head(x, titles):
    cells = [x.cells.get(n) for n in titles]
    while cells and cells[-1] is None:
        cells.pop()
    return [x.no, x.sheet, json.dumps(cells, ensure_ascii=False), x.quality, x.reasons, x.print if x.txn or "already_imported" in x.reasons else ""]


def _line(x, titles):
    head = _head(x, titles)
    t = x.txn
    if not t:
        return head + [None] * (len(FIELDS) - len(head))
    a = t["amount"]
    return head + [t["kind"], *t["links"], t["txn_date"], t["txn_time"], t["posting_date"], a.currency, places(a.currency), a.amount, t["reference"], t["auth_code"], t["batch_code"], t["terminal_code"], t["description"], t["scheme"], t["merchant_code"], t["card_category"], t["fee"] and t["fee"].amount, t["vat"] and t["vat"].amount]


class NothingNew(ch.Refused):
    """A connected system gave only what is already here."""


def bring_rows(engine, person, source_id, rows, name, a, z):
    """Rows of a connected system instead of a file: [(row number, cells)] with the titles first. They hold every record of the days from a to z."""
    person.need("import.run")
    data = json.dumps(rows, ensure_ascii=False, default=str).encode()
    if holds_card(name):
        raise ch.Refused("The name of this file holds what looks like a full card number. Give it another name, then import it again. Nothing was stored.")
    return _bring(engine, person, source_id, None, name[:200], None, whole=(a, z), given=([("", rows)], hashlib.sha256(data).hexdigest(), len(data)))


def _whole(c, source, done, whole, before):
    """The days are complete, so what was stored for them must still be there. A record that was changed in the system would otherwise be counted twice: as it was, and as it is."""
    q = """select left(r.fingerprint, 32), count(*) from {} join source_row r on r.id = {} join import_batch b on b.id = r.batch_id where b.source_id = :s and b.status = 'finished' and x.{} between :a and :z group by 1"""
    q = q.format("ledger_entry x", "x.source_row_id", "entry_date") if source["kind"] == "ledger" else q.format("txn x join txn_source l on l.txn_id = x.id", "l.source_row_id", "txn_date")
    now = Counter(x.print for x in done.rows if x.txn)
    gone = sum((Counter(dict(c.execute(text(q), {"s": source["id"], "a": whole[0], "z": whole[1]}).all())) - now).values())
    if gone:
        raise ch.Refused(f"{gone} records that were saved before for these days were changed or removed in the system. Nothing was stored, so nothing is counted twice. Take back the earlier files of these days, then bring them again.")
    for x in done.rows:  # the same record again is the same record, also when it carries no reference
        x.strong = x.strong or before[x.print] > 0


def bring(engine, person, source_id, path, file_name, mapping=None, only=None):
    """Returns the finished import. If anything fails, the database is exactly as it was."""
    person.need("import.run")
    file_name = Path(file_name.replace("\\", "/")).name[:200] or "file"
    if holds_card(file_name):  # before the history is written, because the history keeps the name
        raise ch.Refused("The name of this file holds what looks like a full card number. Give it another name, then import it again. Nothing was stored.")
    try:
        return _bring(engine, person, source_id, path, file_name, mapping, only)
    except (ch.Refused, files.ReadError) as e:
        with work(engine, person.org_id, person.user_id) as c:  # the refusal itself is part of the history
            c.execute(text("select audit_event('import_refused', jsonb_build_object('file', cast(:f as text), 'why', cast(:w as text)))"), {"f": file_name, "w": str(e)})
        raise


def _bring(engine, person, source_id, path, file_name, mapping, only=None, whole=None, given=None):
    sheets, sha, size = given or (None, _sha(path), Path(path).stat().st_size)
    with work(engine, person.org_id, person.user_id) as c:
        # two files of one source wait for each other, so an overlap cannot slip in between
        c.execute(text("select pg_advisory_xact_lock(hashtextextended(:s, 0))"), {"s": f"import/{source_id}"})
        source = _source(c, source_id)
        lock(c, source["entity_id"], together=True)
        try:
            _same_file(c, source_id, sha)
        except ch.Refused as e:
            raise NothingNew(str(e)) if whole else e
        done, sign, saved, chosen = examine(c, source, path, mapping, sheets, only=only, whole=whole)
        n, sums = ch.counts(done), ch.totals(done)
        if whole and not n["accepted"] and not n["rejected"]:
            raise NothingNew("Every record is already here.")
        if mapping and (not saved or saved[0] != done.mapping):
            c.execute(text("insert into import_mapping(org_id, source_id, signature, version, mapping, created_by) values (:o, :s, :g, :v, cast(:m as jsonb), :u)"),
                      {"o": person.org_id, "s": source_id, "g": sign, "v": saved[1] + 1 if saved else 1, "m": json.dumps(done.mapping, ensure_ascii=False), "u": person.user_id})
        batch = c.execute(text("insert into import_batch(org_id, source_id, file_name, file_size, sha256, mapping, parser, titles, created_by) values (:o, :s, :n, :z, :h, cast(:m as jsonb), :p, :t, :u) returning id"),
                          {"o": person.org_id, "s": source_id, "n": file_name, "z": size, "h": sha, "m": json.dumps(done.mapping, ensure_ascii=False), "p": ch.VERSION, "t": done.names, "u": person.user_id}).scalar()
        if source["kind"] == "ledger":
            _entries(c, person, batch, source, done)
        else:
            _records(c, person, batch, source, done)
        c.execute(text("update import_batch set status = 'finished', finished_at = clock_timestamp(), rows_read = :read, rows_rejected = :rejected, rows_ignored = :ignored, rows_blank = :blank, totals = cast(:t as jsonb), notes = cast(:x as jsonb), companies = cast(:c as uuid[]) where id = :b"),
                  {**n, "c": list({source["entity_id"], *(x.txn["links"][0] for x in done.rows if x.txn and "links" in x.txn)}), "t": json.dumps(sums), "x": json.dumps(done.notes, ensure_ascii=False), "b": batch})
    count_again(engine, person, "files")
    return {"id": str(batch), "file": file_name, **_report(done)}


def _records(c, person, batch, source, done):
    """Sales, provider records and bank lines."""
    with c.connection.driver_connection.cursor() as k:
        k.execute("""create temp table arriving (row_no int, sheet text, cells jsonb, quality text, reasons text[], fingerprint text, kind text, entity_id uuid, branch_id uuid, terminal_id uuid, method_id uuid, channel text, txn_date date, txn_time time, posting_date date, currency text, places int, amount numeric,
            reference text, auth_code text, batch_code text, terminal_code text, description text, scheme text, merchant_code text, card_category text, fee numeric, vat numeric, row_id bigint default nextval(pg_get_serial_sequence('source_row', 'id')), txn_id bigint default nextval(pg_get_serial_sequence('txn', 'id'))) on commit drop""")
        with k.copy(f"copy arriving ({', '.join(FIELDS)}) from stdin") as f:
            for x in done.rows:
                f.write_row(_line(x, done.names))
        k.execute("analyze arriving")
        v = {"o": person.org_id, "b": batch, "u": person.user_id, "side": source["kind"], "p": source["provider_id"], "a": source["bank_account_id"], "mine": source["entity_id"]}
        k.execute("insert into source_row(id, org_id, batch_id, sheet, row_no, cells, quality, reasons, fingerprint, entity_id) overriding system value select row_id, %(o)s, %(b)s, sheet, row_no, cells, quality, reasons, fingerprint, coalesce(entity_id, %(mine)s) from arriving", v)
        # a connection that saved a small file keeps lookups made for small tables, and would read the whole table for every row
        k.execute("discard plans")
        k.execute("""insert into txn(id, org_id, side, kind, entity_id, branch_id, terminal_id, provider_id, bank_account_id, method_id, channel, txn_date, txn_time, posting_date, currency, places, amount, reference, auth_code, batch_code, terminal_code, description, scheme, merchant_code, card_category, created_by) overriding system value
            select txn_id, %(o)s, %(side)s, kind, entity_id, branch_id, terminal_id, %(p)s, %(a)s, method_id, channel, txn_date, txn_time, posting_date, currency, places, amount, reference, auth_code, batch_code, terminal_code, description, scheme, merchant_code, card_category, %(u)s from arriving where kind is not null""", v)
        k.execute("discard plans")
        k.execute("insert into txn_source select %(o)s, txn_id, row_id from arriving where kind is not null", v)
        k.execute("insert into txn_component select %(o)s, txn_id, x.kind, currency, places, x.amount from arriving a cross join lateral (values ('fee', a.fee), ('vat_on_fee', a.vat)) x(kind, amount) where a.kind is not null and x.amount is not null", v)


def _entries(c, person, batch, source, done):
    """Lines of the general ledger. They have their own table: they say what was written in the books, not what happened."""
    with c.connection.driver_connection.cursor() as k:
        k.execute("create temp table arriving (row_no int, sheet text, cells jsonb, quality text, reasons text[], fingerprint text, account text, day date, currency text, places int, amount numeric, reference text, document text, description text, row_id bigint default nextval(pg_get_serial_sequence('source_row', 'id'))) on commit drop")
        with k.copy("copy arriving (row_no, sheet, cells, quality, reasons, fingerprint, account, day, currency, places, amount, reference, document, description) from stdin") as f:
            for x in done.rows:
                t = x.txn
                f.write_row(_head(x, done.names) + ([t["account"], t["entry_date"], t["amount"].currency, places(t["amount"].currency), t["amount"].amount, t["reference"], t["document"], t["description"]] if t else [None] * 8))
        v = {"o": person.org_id, "b": batch, "u": person.user_id, "e": source["entity_id"]}
        k.execute("insert into source_row(id, org_id, batch_id, sheet, row_no, cells, quality, reasons, fingerprint, entity_id) overriding system value select row_id, %(o)s, %(b)s, sheet, row_no, cells, quality, reasons, fingerprint, %(e)s from arriving", v)
        k.execute("insert into ledger_entry(org_id, entity_id, source_row_id, account_code, entry_date, currency, places, amount, reference, document, description, created_by) select %(o)s, %(e)s, row_id, account, day, currency, places, amount, reference, document, description, %(u)s from arriving where account is not null order by row_id", v)


SELECT = """select b.id, b.file_name as file, s.name as source, coalesce(s.kind, kind_of_file(b.id)) as kind, b.status, b.created_at, u.name as "by", b.rows_read, b.rows_rejected, b.rows_ignored, b.rows_blank, b.totals, coalesce(k.entity_id, s.entity_id) as entity_id, b.companies, my_companies() is not null and not b.companies <@ my_companies() as shared{more}
    from import_batch b left join data_source s on s.id = b.source_id left join bank_account k on k.id = s.bank_account_id join app_user u on u.id = b.created_by"""


def _own(b):
    """The counts of a file that also holds rows of other companies are theirs too, so they are not shown."""
    b = {k: v for k, v in b.items() if k != "companies"}
    return {**b, **{k: None for k in ("rows_read", "rows_rejected", "rows_ignored", "rows_blank", "totals", "notes") if k in b}} if b["shared"] else b


def listing(engine, person):
    person.need("ledger.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [_own(r) for r in c.execute(text(SELECT.format(more="") + " order by b.created_at desc, b.id limit :n"), {"n": LIMIT}).mappings()]


def take_back(engine, person, batch_id, why):
    """A file added by mistake. Its rows stay and earlier runs still show them, but nothing new counts them."""
    person.need("import.run")
    with work(engine, person.org_id, person.user_id) as c:
        b = c.execute(text("select coalesce(k.entity_id, s.entity_id) as entity from import_batch b left join data_source s on s.id = b.source_id left join bank_account k on k.id = s.bank_account_id where b.id = :b"), {"b": batch_id}).first()
        if not b:
            return None
        if b.entity:  # nobody can take back a file of a company they do not work for: the database says why
            lock(c, b.entity)
        try:
            c.execute(text("select take_back(:b, :w)"), {"b": batch_id, "w": why})
        except IntegrityError as e:
            raise ch.Refused(e.orig.diag.message_primary) from None
    return report(engine, person, batch_id)


def report(engine, person, batch_id):
    """Built again from the stored rows, not from memory."""
    person.need("ledger.read")
    with work(engine, person.org_id, person.user_id) as c:
        b = c.execute(text(SELECT.format(more=", b.notes, b.mapping, b.parser, b.sha256, b.taken_back_at, b.taken_back_why, (select name from app_user where id = b.taken_back_by) as taken_back_by") + " where b.id = :b"), {"b": batch_id}).mappings().first()
        if not b:
            return None
        why = c.execute(text("select r, count(*) from source_row, unnest(reasons) r where batch_id = :b group by 1 order by 2 desc, 1"), {"b": batch_id}).all()
    return {**_own(b), "reasons": [{"code": r, "text": TEXT[r], "rows": n} for r, n in why]}


def rows(engine, person, batch_id, quality, after=0):
    person.need("ledger.read")
    with work(engine, person.org_id, person.user_id) as c:
        got = c.execute(text("select id, sheet, row_no as row, quality, reasons, cells, (select titles from import_batch where id = :b) as titles from source_row where batch_id = :b and quality = :q and id > :a order by id limit :n"), {"b": batch_id, "q": quality, "a": after, "n": LIMIT}).mappings()
        return [{**{k: v for k, v in r.items() if k != "titles"}, "cells": named(r["cells"], r["titles"]), "reasons": [TEXT[x] for x in r["reasons"]]} for r in got]
