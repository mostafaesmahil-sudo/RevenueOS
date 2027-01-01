"""Cases and decisions in the database. A case lives across runs; its status changes only through an action that keeps the name and the time."""
import email, email.policy, hashlib, io, re, threading, zipfile, zlib
from collections import defaultdict
from html import unescape
from uuid import uuid4

from sqlalchemy import text

from ..core.db import work
from ..core.money import Money
from ..identity.permissions import need_second_person
from ..imports.values import holds_card
from ..matching.model import LEAKAGE, UNRESOLVED
from ..settlement.fx import Rate
from .decide import Decision
from .problems import TITLES

PAGE, MAX_FILE = 200, 10 * 1024 * 1024
ACTIONS = ("note", "assign", "priority", "investigate", "wait", "resolve", "review", "send_back", "close", "reopen")
STANDS = "decision_stands(d.id)"


class NotPossible(ValueError):
    pass


# ------------------------------------------------------------ what a run reads
def load(c, entity, old=None):
    """The decisions and the rates that two people stand behind. old: what an earlier run used, to calculate it again."""
    got, lines = [], defaultdict(list)
    rows = c.execute(text(f"select d.id, d.kind, d.step, d.currency, d.reason, u.name as a, w.name as b from decision d join decision_verdict v on v.decision_id = d.id join app_user u on u.id = d.created_by join app_user w on w.id = v.decided_by where d.entity_id = :e and d.kind <> 'undo' and {STANDS if old is None else 'cast(d.id as text) = any(:d)'} order by d.created_at, d.id"), {"e": entity, "d": old and old["decisions"]}).all()
    cur = {r.id: r.currency for r in rows}
    for x in c.execute(text("select l.decision_id, l.side, l.key, l.amount, coalesce(t.currency, '') as currency from decision_line l left join txn t on l.key = 't|' || t.id where l.decision_id = any(:i) order by l.decision_id, l.side, l.key"), {"i": list(cur)}):
        lines[x.decision_id].append((x.side, x.key, Money.of(x.amount, x.currency or cur[x.decision_id]).minor))
    for r in rows:
        got.append(Decision(str(r.id), r.kind, r.step, tuple(lines[r.id]), f"Matched by hand: {r.reason}. Proposed by {r.a}, approved by {r.b}."))
    rates = [Rate(str(r.id), r.source, r.target, r.rate, r.valid_from, r.valid_to, n) for n, r in enumerate(c.execute(text("select r.* from fx_rate r join fx_rate_approval a on a.rate_id = r.id where r.entity_id = :e and (cast(:r as text[]) is null or cast(r.id as text) = any(:r)) order by a.created_at, r.id"), {"e": entity, "r": old and old["rates"]}))]
    return got, rates


# ------------------------------------------------------------ what a run writes
def store(c, bulk, person, run_id, entity, found, first, last, as_of):
    """Adds what the run found to its cases. New problems open a case, a worse one opens it again, and one that is gone waits for a review."""
    head = {"o": person.org_id, "e": entity, "u": person.user_id, "r": run_id}
    names = [p.group for p in found]
    old = {r.name: r for r in c.execute(text("select id, name, status, resolved_how, amount, last_run_id from exception_case where entity_id = :e and name = any(:n)"), {"e": entity, "n": names})}
    new = [p for p in found if p.group not in old]
    ids = {}
    if new:
        ids = {r.name: r.id for r in c.execute(text("""insert into exception_case(org_id, entity_id, kind, name, currency, title, priority, created_by) select :o, :e, x.kind, x.name, x.currency, x.title, x.priority, :u
            from unnest(cast(:k as text[]), cast(:n as text[]), cast(:c as text[]), cast(:t as text[]), cast(:p as text[])) with ordinality as x(kind, name, currency, title, priority, n) order by x.n returning id, name"""),
            {**head, "k": [p.kind for p in new], "n": [p.group for p in new], "c": [p.currency for p in new], "t": [TITLES[p.kind] for p in new], "p": ["high" if p.cls == LEAKAGE else "normal" for p in new]})}
    ids |= {n: r.id for n, r in old.items()}
    before = defaultdict(set)
    done = [r for r in old.values() if r.status in ("resolved", "reviewed", "closed")]
    if done:
        for i, k in c.execute(text("select l.case_id, l.key from exception_line l join exception_case k on k.id = l.case_id and k.last_run_id = l.run_id where l.case_id = any(:i)"), {"i": [r.id for r in done]}):
            before[i].add(k)
    seen, lines, acts = [], [], []
    for p in found:
        i, amount, keys = ids[p.group], lambda m: Money(m, p.currency).amount if p.currency else 0, set()
        for key, txn, day, minor, sentence, _ in p.lines:
            n, k = 1, key
            while k in keys:
                n += 1
                k = f"{key}#{n}"
            keys.add(k)
            lines.append([i, k, txn, day, amount(minor), sentence])
        total, days = amount(p.total), [x[2] for x in p.lines]
        seen.append([i, p.cls, total, len(p.lines), min(days), max(days)])
        r = old.get(p.group)
        if not r:
            acts.append((i, "found", ""))
        elif r.status in ("resolved", "reviewed", "closed"):
            if r.resolved_how == "gone":
                acts.append((i, "reopen", "The problem is back in a new run"))
            elif keys - before[r.id] or abs(total) > abs(r.amount):
                acts.append((i, "reopen", "A new run found more than was resolved"))
    for r in c.execute(text("select id from exception_case where entity_id = :e and status in ('new','investigating','waiting') and last_run_id is not null and day_from >= :a and day_to <= :b and seen_as_of <= :z and name <> all(:n) order by id"), {"e": entity, "a": first, "b": last, "z": as_of, "n": names}):
        acts.append((r.id, "gone", "A new run does not find this problem any more. A person must confirm it"))
    bulk("exception_sighting", [("case_id", "bigint"), ("class", "text"), ("amount", "numeric"), ("items", "int"), ("day_from", "date"), ("day_to", "date")], seen)
    bulk("exception_line", [("case_id", "bigint"), ("key", "text"), ("txn_id", "bigint"), ("day", "date"), ("amount", "numeric"), ("sentence", "text")], lines)
    if acts:
        c.execute(text("insert into exception_action(org_id, case_id, kind, note, run_id, created_by) select :o, x.i, x.k, x.n, :r, :u from unnest(cast(:i as bigint[]), cast(:k as text[]), cast(:n as text[])) as x(i, k, n)"), {**head, **{n: list(v) for n, v in zip("ikn", zip(*acts))}})


# ------------------------------------------------------------ cases
CASE = """select k.id, k.resolved_by as resolved_id, k.entity_id, e.name as company, k.kind, k.title, k.currency, k.status, k.priority, k.owner_id, w.name as owner, k.class, k.amount, k.items, k.day_from, k.day_to, current_date - k.day_from as age_days, k.last_run_id, k.created_at, v.name as resolved_by, k.resolved_how
    from exception_case k join legal_entity e on e.id = k.entity_id left join app_user w on w.id = k.owner_id left join app_user v on v.id = k.resolved_by"""


def cases(engine, person, status=None, owner=None, kind=None, before=None, entity=None):
    """The newest first. status "open" is everything that is not closed."""
    person.need("exception.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(CASE + """ where (cast(:s as text) is null or k.status = :s or (:s = 'open' and k.status <> 'closed')) and (cast(:w as uuid) is null or k.owner_id = :w) and (cast(:k as text) is null or k.kind = :k) and (cast(:b as bigint) is null or k.id < :b) and (cast(:e as uuid) is null or k.entity_id = :e) order by k.id desc limit :n"""),
                                               {"s": status, "w": owner, "k": kind, "b": before, "e": entity, "n": PAGE}).mappings()]


def summary(engine, person):
    """Counts and amounts for each status and class. Currencies and classes are never added together."""
    person.need("exception.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("select status, class, currency, count(*) as cases, sum(items) as items, sum(amount) as amount from exception_case group by 1, 2, 3 order by 1, 2, 3")).mappings()]


def case(engine, person, case_id):
    """One case with its last lines, every run that found it, and its whole history."""
    person.need("exception.read")
    from ..matching.service import SOURCE
    with work(engine, person.org_id, person.user_id) as c:
        rows = lambda q: [dict(r) for r in c.execute(text(q), {"i": case_id, "n": PAGE}).mappings()]
        k = rows(CASE + " where k.id = :i")
        if not k:
            return None
        lines = rows(f"select l.key, l.day, l.amount, l.sentence, l.txn_id, {SOURCE.format(t='l.txn_id')} as source from exception_line l join exception_case k on k.id = l.case_id and k.last_run_id = l.run_id where l.case_id = :i order by l.day, l.key limit :n")
        ids = _settlements(c, k[0]["last_run_id"], [x["key"][4:] for x in lines if x["key"][1:4] == "|s|"])
        for x in lines:
            key = x.pop("key")
            x["step"], x["settlement_id"] = int(key[0]) if key[:2] in ("1|", "3|") else None, ids.get(key[4:]) if key[1:4] == "|s|" else None
        return {**k[0], "suggestion": _suggestion(c, k[0]), "lines": lines,
                "runs": rows("select s.run_id, r.date_from, r.date_to, r.as_of, r.created_at, s.class, s.amount, s.items from exception_sighting s join recon_run r on r.id = s.run_id where s.case_id = :i order by r.created_at, r.id"),
                "decisions": rows(DECISION + " where d.case_id = :i order by d.created_at, d.id"),
                "history": rows("select a.id, a.created_at, u.name as \"by\", a.kind, a.status_from, a.status_to, a.note, w.name as owner, a.priority, a.file_id, f.name as file, a.decision_id, a.run_id, coalesce(closed_at(a.org_id, k.entity_id, k.day_from, k.day_to, a.created_at), false) as after_close from exception_action a join exception_case k on k.id = a.case_id join app_user u on u.id = a.created_by left join app_user w on w.id = a.owner_id left join evidence_file f on f.id = a.file_id where a.case_id = :i order by a.id")}


def _settlements(c, run_id, keys):
    return dict(c.execute(text("select key, id from settlement where run_id = :r and key = any(:k)"), {"r": run_id, "k": keys}).all()) if keys else {}


def _suggestion(c, k):
    """For a suggested match: the records it would join, so a person can confirm it from the case."""
    key = c.execute(text("select key from exception_line where case_id = :i and run_id = :r order by key limit 1"), {"i": k["id"], "r": k["last_run_id"]}).scalar() or ""
    ids = _settlements(c, k["last_run_id"], [key[4:]]) if key[2:4] == "s|" else {}
    v = {"r": k["last_run_id"], "t": int(key[4:]) if key[2:4] == "t|" else None, "g": ids.get(key[4:])}
    if k["kind"] == "suggested":
        got = c.execute(text("""select m.step, m.why, m.difference, array_remove(array_agg(distinct l.txn_id), null) as txns, array_remove(array_agg(distinct l.settlement_id), null) as settlements from recon_match m join match_line l on l.match_id = m.id
            where m.run_id = :r and l.run_id = :r and not m.final and m.id = (select min(a.match_id) from match_line a join recon_match n on n.id = a.match_id and not n.final and n.rule not in ('R3', 'R4') where a.run_id = :r and (a.txn_id = :t or a.settlement_id = :g)) group by m.id"""), v).mappings().first()
        return got and {"kind": "manual_match", **got}
    if k["kind"] == "exchange":
        got = c.execute(text("select 3 as step, x.why, x.difference, array[x.txn_id] as txns, array[x.settlement_id] as settlements from fx_difference x where x.run_id = :r and not x.final and x.settlement_id = :g"), v).mappings().first()
        return got and {"kind": "exchange", **got}
    return None


def _write(c, person, case_id, kind, **more):
    v = {"note": "", "owner": None, "priority": None, "file": None, "decision": None, **more}
    c.execute(text("insert into exception_action(org_id, case_id, kind, note, owner_id, priority, file_id, decision_id, created_by) values (:o, :i, :k, :note, :owner, :priority, :file, :decision, :u)"), {"o": person.org_id, "i": case_id, "k": kind, "u": person.user_id, **v})


def _find(c, case_id):
    r = c.execute(text("select id, entity_id, status, resolved_by from exception_case where id = :i"), {"i": case_id}).first()
    if not r:
        raise NotPossible("This case was not found")
    return r


def act(engine, person, case_id, kind, note="", owner=None, priority=None):
    person.need("decision.approve" if kind in ("review", "send_back") else "exception.work")
    if kind not in ACTIONS:
        raise NotPossible("This step is not known")
    with work(engine, person.org_id, person.user_id) as c:
        k = _find(c, case_id)
        if kind == "review":
            need_second_person(k.resolved_by, person.user_id)
        if kind == "assign" and owner and not c.execute(text("select 1 from membership where org_id = :o and user_id = :w and active and role in ('preparer','reviewer')"), {"o": person.org_id, "w": owner}).first():
            raise NotPossible("A case can only be given to a preparer or a reviewer")
        if kind == "assign" and owner and not c.execute(text("select works_for(:w, :e)"), {"w": owner, "e": k.entity_id}).scalar():
            raise NotPossible("This person does not work for this company")
        _write(c, person, case_id, kind, note=note, owner=owner if kind == "assign" else None, priority=priority if kind == "priority" else None)


KINDS = {".pdf": b"%PDF-", ".png": b"\x89PNG", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".xlsx": b"PK\x03\x04", ".docx": b"PK\x03\x04", ".csv": b"", ".txt": b"", ".eml": b""}


ONE = threading.Lock()  # a small file can be very large when opened, so one is opened at a time


def _words(name, content):
    """The texts of an evidence file, as far as they can be read. A picture or a PDF cannot."""
    kind = name.lower().rsplit(".", 1)[-1]
    if kind in ("xlsx", "docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                parts = [i for i in z.infolist() if i.filename.endswith(".xml")]
                if sum(i.file_size for i in parts) > 100_000_000:
                    raise NotPossible("This file is too large when opened")
                for i in parts:
                    yield _untag(z.read(i).decode("utf-8", "replace"), r"/(?:w:p|si|v|c|is)>|w:(?:tab|br|cr)\b[^<>]*>")
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, zlib.error, NotImplementedError, RuntimeError) as e:
            raise NotPossible("This file is damaged. Save it again, then add it.") from e
    elif kind == "eml":
        yield _plain(content)
        for p in email.message_from_bytes(content, policy=email.policy.compat32).walk():  # an Arabic mail is often packed, so it is opened first
            body = p.get_payload(decode=True)
            if body and p.get_content_maintype() == "text":
                yield _untag(_plain(body), r"/?(?:p|div|td|th|tr|li|br|table|h\d)\b[^<>]*>")
            if body and p.get_filename():
                yield p.get_filename()
                if not p.get_filename().lower().endswith(".eml"):
                    yield from _words(p.get_filename(), body)
    elif kind in ("csv", "txt"):
        yield _plain(content)


def _plain(b):
    """Windows also saves text with two bytes for each letter."""
    return b.decode("utf-16", "replace") if b[:2] in (b"\xff\xfe", b"\xfe\xff") else b.decode("utf-8", "replace").replace("\x00", "")


def _untag(s, ends):
    """ends: the tags that separate words. The others can stand inside a number."""
    return unescape(re.sub(r"<[^<>]*>", "", re.sub(f"<(?:{ends})", "\n", s, flags=re.I)))


def _holds_card(name, content):
    with ONE:
        return holds_card(name) or any(map(holds_card, _words(name, content)))


def add_file(engine, person, case_id, name, content, note=""):
    """Evidence is kept inside the database, with its fingerprint. It cannot be replaced or removed."""
    person.need("exception.work")
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()[:200]
    start = KINDS.get("." + name.lower().rsplit(".", 1)[-1])
    if start is None or not content.startswith(start) or (not start and b"\0" in content):
        raise NotPossible(f"Evidence can be: {', '.join(sorted(k[1:] for k in KINDS))}. The content must be what the name says.")
    if not 0 < len(content) <= MAX_FILE:
        raise NotPossible("An evidence file must be between 1 byte and 10 MB")
    if _holds_card(name, content):
        raise NotPossible("This file holds what looks like a full card number. Keep only the last four digits, then add it again. Nothing was stored.")
    with work(engine, person.org_id, person.user_id) as c:
        _find(c, case_id)
        f = uuid4()  # a file is seen through its case, so its number cannot be asked back before it is in one
        c.execute(text("insert into evidence_file(id, org_id, name, size, sha256, content, created_by) values (:i, :o, :n, :s, :h, :c, :u)"), {"i": f, "o": person.org_id, "n": name, "s": len(content), "h": hashlib.sha256(content).hexdigest(), "c": content, "u": person.user_id})
        _write(c, person, case_id, "file", note=note, file=f)
        return {"id": str(f)}


def file(engine, person, file_id):
    person.need("exception.read")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select name, content from evidence_file where id = :f"), {"f": file_id}).first()
        return (r[0], bytes(r[1])) if r else None


# ------------------------------------------------------------ decisions
DECISION = f"""select d.id, d.kind, d.step, d.case_id, d.run_id, d.undoes, d.currency, d.difference, d.reason, d.created_by, u.name as proposed_by, d.created_at, case when v.approved is null then 'waiting' when not v.approved then 'refused' when d.kind <> 'undo' and not {STANDS} then 'taken back' else 'approved' end as status, v.note, w.name as decided_by, v.created_at as decided_at,
      (select jsonb_agg(jsonb_build_object('side', l.side, 'label', l.label, 'amount', cast(l.amount as text)) order by l.side, l.key) from decision_line l where l.decision_id = d.id) as lines
    from decision d join app_user u on u.id = d.created_by left join decision_verdict v on v.decision_id = d.id left join app_user w on w.id = v.decided_by"""
SAID = {"manual_match": "a match by hand", "write_off": "a loss to accept", "exchange": "a payment in another currency", "undo": "taking back a decision"}


def decisions(engine, person, status=None):
    person.need("exception.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"select * from ({DECISION}) x where cast(:s as text) is null or x.status = :s order by x.created_at desc, x.id limit :n"), {"s": status, "n": PAGE}).mappings()]


def _lock(c, person):
    c.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"decision/{person.org_id}"})  # two people cannot use one record at the same moment


def _save(c, person, entity, run_id, kind, step, currency, reason, case_id, lines=(), difference=0, undoes=None):
    d = c.execute(text("insert into decision(org_id, entity_id, run_id, case_id, kind, step, undoes, currency, difference, reason, created_by) values (:o, :e, :r, :c, :k, :s, :x, :m, :d, :t, :u) returning id"),
                  {"o": person.org_id, "e": entity, "r": run_id, "c": case_id, "k": kind, "s": step, "x": undoes, "m": currency, "d": difference, "t": reason, "u": person.user_id}).scalar()
    if lines:
        c.execute(text("insert into decision_line(org_id, decision_id, side, key, label, amount) select :o, :d, x.* from unnest(cast(:s as text[]), cast(:k as text[]), cast(:l as text[]), cast(:a as numeric[])) as x"), {"o": person.org_id, "d": d, **{n: list(v) for n, v in zip("skla", zip(*lines))}})
    if case_id:
        _write(c, person, case_id, "decision", decision=d, note=f"Proposed {SAID[kind]}: {reason}")
    return {"id": str(d), "difference": difference}


def propose(engine, person, run_id, kind, step, txns, settlements, reason, case_id=None):
    """The records come from a finished run, and must still be open or only suggested there. A match by hand uses whole records."""
    person.need("decision.propose")
    if kind not in ("manual_match", "write_off", "exchange"):
        raise NotPossible("This decision is not known")
    with work(engine, person.org_id, person.user_id) as c:
        _lock(c, person)
        run = c.execute(text("select entity_id from recon_run where id = :r and status = 'finished'"), {"r": run_id}).first()
        if not run:
            raise NotPossible("This run was not found")
        if case_id and _find(c, case_id).entity_id != run.entity_id:
            raise NotPossible("This case belongs to another company")
        got = c.execute(text("""with x as (select coalesce(t.side, 'settlement') as side, case when t.id is null then 's|' || s.key else 't|' || t.id end as key, coalesce(nullif(t.reference, ''), s.label, t.side || ' #' || t.id) as label, coalesce(t.currency, s.currency) as currency, coalesce(t.amount, s.net) as whole, t.id as t, s.id as s
                from (select cast(i as bigint) as txn_id, cast(null as bigint) as settlement_id from unnest(cast(:t as bigint[])) i union select null, i from unnest(cast(:s as bigint[])) i) a
                left join txn t on t.id = a.txn_id and t.entity_id = :e left join settlement s on s.id = a.settlement_id and s.run_id = :r)
            select x.*, o.amount as open, o.class, (select bool_or(m.final) from match_line l join recon_match m on m.id = l.match_id where l.run_id = :r and m.step = :p and (l.txn_id = x.t or l.settlement_id = x.s)) as matched,
              (select bool_or(f.final) from fx_difference f where f.run_id = :r and (f.txn_id = x.t or f.settlement_id = x.s)) as exchanged from x
            left join open_item o on o.run_id = :r and o.step = :p and (o.txn_id = x.t or o.settlement_id = x.s) order by x.key"""), {"t": sorted(set(txns)), "s": sorted(set(settlements)), "e": run.entity_id, "r": run_id, "p": step}).all()
        sides = {1: {"pos": "left", "provider": "right"}, 3: {"settlement": "left", "bank": "right"}}.get(step, {})
        if not got or any(r.key is None for r in got) or any(r.side not in sides for r in got):
            raise NotPossible("Some of these records do not belong to this step of this run")
        if any(r.open is None and r.matched is None and r.exchanged is None for r in got):
            raise NotPossible("Some of these records are not in this run")
        left, right = ([r for r in got if sides[r.side] == s] for s in ("left", "right"))
        lines, total = [(sides[r.side], r.key, r.label, r.open if kind == "write_off" else r.whole) for r in got], lambda rs: sum(r.whole for r in rs)
        if kind == "write_off":
            if any(r.open is None or r._mapping["class"] not in (UNRESOLVED, LEAKAGE) for r in got) or len({r.currency for r in got}) != 1:
                raise NotPossible("Only open differences, in one currency, can be accepted as a loss")
            gap = 0
        else:
            if not left or not right or any(r.matched or r.exchanged for r in got) or (kind == "manual_match" and any(r.open is not None and r.open != r.whole for r in got)):
                raise NotPossible("A match by hand needs whole records from both sides that no rule has matched")
            one = len({r.currency for r in got}) == 1
            if kind == "manual_match" and not one:
                raise NotPossible("Records in different currencies cannot be matched. They need an agreed rate")
            if kind == "exchange" and (one or len(got) != 2 or any(r.exchanged is None for r in got)):
                raise NotPossible("Only a suggested payment in another currency can be confirmed")
            if kind == "manual_match" and total(left) * total(right) <= 0:
                raise NotPossible("Money in cannot be matched with money out")
            gap = total(right) - total(left) if one else 0
        return _save(c, person, run.entity_id, run_id, kind, step, (left or got)[0].currency, reason, case_id, lines, gap)


def undo(engine, person, decision_id, reason):
    """Nothing is erased: taking a decision back is a decision too, and needs two people."""
    person.need("decision.propose")
    with work(engine, person.org_id, person.user_id) as c:
        _lock(c, person)
        d = c.execute(text(f"select d.*, {STANDS} as stands, exists (select 1 from decision u left join decision_verdict v on v.decision_id = u.id where u.undoes = d.id and v.approved is null) as asked from decision d where d.id = :d"), {"d": decision_id}).first()
        if not d or d.kind == "undo" or not d.stands or d.asked:
            raise NotPossible("Only an approved decision can be taken back, and only once")
        return _save(c, person, d.entity_id, d.run_id, "undo", d.step, d.currency, reason, d.case_id, undoes=d.id)


def decide(engine, person, decision_id, approved, note=""):
    person.need("decision.approve")
    with work(engine, person.org_id, person.user_id) as c:
        _lock(c, person)
        d = c.execute(text("select d.kind, d.case_id, d.created_by, v.decision_id as done from decision d left join decision_verdict v on v.decision_id = d.id where d.id = :d"), {"d": decision_id}).first()
        if not d or d.done:
            raise NotPossible("This decision is already made" if d else "This decision was not found")
        need_second_person(d.created_by, person.user_id)
        c.execute(text("insert into decision_verdict(decision_id, org_id, approved, note, decided_by) values (:d, :o, :a, :n, :u)"), {"d": decision_id, "o": person.org_id, "a": approved, "n": note, "u": person.user_id})
        if d.case_id:
            _write(c, person, d.case_id, "decision", decision=decision_id, note=f"{'Approved' if approved else 'Refused'} {SAID[d.kind]}" + (f": {note}" if note else ""))


# ------------------------------------------------------------ rates
def rates(engine, person):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("select r.id, r.entity_id, r.source, r.target, r.rate, r.valid_from, r.valid_to, r.document, r.created_by, u.name as proposed_by, r.created_at, w.name as approved_by, a.created_at as approved_at from fx_rate r join app_user u on u.id = r.created_by left join fx_rate_approval a on a.rate_id = r.id left join app_user w on w.id = a.approved_by order by r.created_at desc, r.id")).mappings()]


def propose_rate(engine, person, entity, source, target, rate, valid_from, valid_to, document):
    person.need("decision.propose")
    if source == target:
        raise NotPossible("A rate needs two different currencies")
    with work(engine, person.org_id, person.user_id) as c:
        return {"id": str(c.execute(text("insert into fx_rate(org_id, entity_id, source, target, rate, valid_from, valid_to, document, created_by) values (:o, :e, :s, :t, :r, :a, :b, :d, :u) returning id"), {"o": person.org_id, "e": entity, "s": source, "t": target, "r": rate, "a": valid_from, "b": valid_to, "d": document, "u": person.user_id}).scalar())}


def approve_rate(engine, person, rate_id):
    person.need("decision.approve")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select created_by from fx_rate where id = :r"), {"r": rate_id}).first()
        if not r:
            raise NotPossible("This rate was not found")
        need_second_person(r[0], person.user_id)
        c.execute(text("insert into fx_rate_approval(rate_id, org_id, approved_by) values (:r, :o, :u)"), {"r": rate_id, "o": person.org_id, "u": person.user_id})


def exchanges(engine, person, run_id):
    """Payments in another currency in one run, each with its rate and its own difference."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("select s.label, s.due, x.amount, x.currency, f.rate, f.document, x.expected, x.received, x.target, x.difference, x.final, x.why, t.txn_date as paid, t.description, x.settlement_id, x.txn_id from fx_difference x join settlement s on s.id = x.settlement_id join txn t on t.id = x.txn_id join fx_rate f on f.id = x.rate_id where x.run_id = :r order by s.id limit :n"), {"r": run_id, "n": PAGE}).mappings()]
