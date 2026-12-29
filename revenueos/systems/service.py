"""Connections to a sales system or an accounting system. What a system gives is treated exactly like a file: the same check, the same rows kept, the same history."""
import json, logging, re, threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ..core import keys
from ..core.db import work
from ..identity.permissions import Refused, allowed
from ..identity.service import Person
from ..imports import check as ch, files, service as imports
from ..imports.values import holds_card
from . import netsuite, odoo, web
from .wire import Trouble, place

SYSTEMS, NAMES = {"odoo": odoo, "netsuite": netsuite, "web": web}, {"odoo": "Odoo", "netsuite": "NetSuite", "web": "System"}
ZONES = {"SA": "Asia/Riyadh", "AE": "Asia/Dubai", "BH": "Asia/Bahrain", "KW": "Asia/Kuwait", "QA": "Asia/Qatar", "OM": "Asia/Muscat", "EG": "Africa/Cairo", "JO": "Asia/Amman", "IQ": "Asia/Baghdad", "LB": "Asia/Beirut", "YE": "Asia/Aden", "MA": "Africa/Casablanca", "TN": "Africa/Tunis", "TR": "Europe/Istanbul", "GB": "Europe/London", "JP": "Asia/Tokyo"}
LONGEST = 92  # days in one reading
KEYS = {("odoo", "19"): ("key",), ("odoo", "old"): ("key",), ("netsuite", "m2m"): (), ("netsuite", "tba"): ("consumer_key", "consumer_secret", "token", "token_secret")}
log = logging.getLogger("revenueos")
now_reading, door = {}, threading.Lock()  # connection: how many records came so far


def _needs(system, s):
    return ("key",) if system == "web" and s["sign"] != "none" else KEYS.get((system, s.get("way")), ())


def tidy(system, s, kind):
    """Only the settings that belong to this system, each in its form. A secret can never be among them."""
    get = lambda k: str(s.get(k) or "").strip()
    number = lambda k, need=False: get(k) if get(k).isdigit() else (_ for _ in ()).throw(Trouble("Write the number of the company")) if get(k) or need else ""
    if system == "netsuite":
        if kind != "ledger":
            raise Trouble("NetSuite is read for the general ledger only")
        if not netsuite.ACCOUNT.fullmatch(get("account")):
            raise Trouble("Write the account number of NetSuite, for example 1234567 or 1234567_SB1")
        if get("way") not in netsuite.WAYS or get("way") == "m2m" and not get("client"):
            raise Trouble("Write the client number that NetSuite gave")
        out = {k: get(k) for k in ("account", "way", "client", "certificate_id", "accounts")} | {"subsidiary": number("subsidiary", True), "book": number("book")}
    else:
        address = get("address")
        try:
            place(re.sub(r"\{\w+\}", "1", address))
        except Trouble as e:
            if "not found" not in e.said:  # a computer without a network can still write it down
                raise
        if system == "odoo":
            if get("way") not in odoo.WAYS or get("way") == "old" and not (get("login") and get("database")):
                raise Trouble("Odoo before version 19 also needs the name of the database and the user")
            if "?" in address:
                raise Trouble("Write the address as https://name")
            out = {"address": address.rstrip("/"), "what": "online" if get("what") == "online" and kind == "pos" else "", "company": number("company"), **{k: get(k) for k in ("way", "database", "login", "accounts")}}
        else:
            if get("sign") not in ("bearer", "header", "basic", "none") or get("sign") == "header" and not re.fullmatch(r"[A-Za-z0-9-]{1,60}", get("header")) or get("sign") == "basic" and not get("login"):
                raise Trouble("Say how the system knows who is asking")
            if set(re.findall(r"\{(.*?)\}", address)) - {"from", "to", "page", "cursor"} or "{from}" not in address:
                raise Trouble("Put {from} and {to} in the address, where the days belong")
            if "{cursor}" in address and not get("next"):
                raise Trouble("Say where the answer holds the next page")
            fields = s.get("fields") or {}
            if set(fields) - set(web.TITLES[kind]) or any(not isinstance(v, str) for v in fields.values()):
                raise Trouble("These fields do not belong here")
            out = {"address": address, "fields": {k: v[:200] for k, v in fields.items() if v}, "utc": bool(s.get("utc")), "small": bool(s.get("small")), **{k: get(k) for k in ("sign", "header", "login", "rows", "each", "next")}}
    if get("zone"):
        try:
            ZoneInfo(get("zone"))
        except (ZoneInfoNotFoundError, ValueError):
            raise Trouble("This time zone is not known. Write it as Asia/Riyadh") from None
        out["zone"] = get("zone")
    if holds_card(json.dumps(out)):
        raise Trouble("This text holds what looks like a full card number. Keep only the last four digits.")
    return out


def _home(system, s):
    """The place the key belongs to. A key is never used for another place."""
    h = SYSTEMS[system].host(s)
    return re.match(r"https?://[^/?]+", h, re.I)[0].lower()


ONE = """select k.id, k.source_id, k.system, k.settings, k.active, k.every_day, k.at_hour, k.day_by, s.kind, s.name, s.entity_id, s.currency, e.country, e.name as company from connection k join data_source s on s.id = k.source_id join legal_entity e on e.id = s.entity_id"""


def _one(c, i, open_=True):
    k = c.execute(text(ONE + " where k.id = :i" + (" and k.active and s.active" if open_ else "")), {"i": i}).mappings().first()
    if not k:
        raise ch.Refused("This connection was not found, or it is closed.")
    return dict(k)


def listing(engine, person):
    person.need("reference.read")
    boss = allowed(person.role, "reference.write")
    with work(engine, person.org_id, person.user_id) as c:
        out = []
        for k in c.execute(text(ONE.replace("k.day_by,", "k.day_by, (select name from app_user u where u.id = k.day_by) as day_name, exists (select 1 from membership m where m.user_id = k.day_by and m.active and m.role = 'preparer') as day_works,") + " order by k.active desc, k.created_at")).mappings():
            pulls = c.execute(text("""select p.id, p.date_from, p.date_to, p.answer, p.rows_read, p.batch_id, p.said, p.theirs, p.alone, p.created_at, u.name as "by" from connection_pull p join app_user u on u.id = p.created_by where p.connection_id = :i order by p.created_at desc limit 5"""), {"i": k["id"]}).mappings().all()
            good = c.execute(text("select max(date_to) from connection_pull where connection_id = :i and answer <> 'refused'"), {"i": k["id"]}).scalar()
            s = k["settings"]
            out.append({**{x: k[x] for x in ("id", "source_id", "system", "active", "every_day", "at_hour", "day_name", "day_works", "kind", "name", "entity_id", "company")}, "to": _home(k["system"], s), "settings": s if boss else None, "key": keys.there(k["id"]) if _needs(k["system"], s) or s.get("way") == "m2m" else True,
                        "ready": web.ready(s, k["kind"]) if k["system"] == "web" else bool(s.get("certificate_id")) if s.get("way") == "m2m" else True, "until": s.get("until"), "last_day": good, "reading": now_reading.get(str(k["id"])), "pulls": [dict(p) for p in pulls]})
        return out


def _key(system, s, key):
    want = _needs(system, s)
    if set(key) - set(want) or any(not str(key.get(k) or "").strip() for k in want):
        raise Trouble("Write the key of the system")
    return {k: str(key[k]).strip() for k in want} | {"for": _home(system, s)}


def add(engine, person, source, system, settings, key):
    person.need("reference.write")
    with work(engine, person.org_id, person.user_id) as c:
        k = c.execute(text("select kind from data_source where id = :i and active"), {"i": source}).scalar()
        if k not in ("pos", "ledger"):
            raise ch.Refused("Only a sales system or a general ledger can be connected. The bank and the card provider keep their files.")
        s = tidy(system, settings, k)
        made = _key(system, s, key)
        if s.get("way") == "m2m":
            secret, open_part = netsuite.make_key()
            s, made = s | open_part, secret | {"for": made["for"]}
        i = str(c.execute(text("insert into connection(org_id, source_id, system, settings, created_by) values (:o, :s, :y, cast(:x as jsonb), :u) returning id"), {"o": person.org_id, "s": source, "y": system, "x": json.dumps(s), "u": person.user_id}).scalar())
        keys.save(i, made)
    return {"id": i}


def change(engine, person, i, settings=None, key=None, active=None, new_certificate=False):
    """New settings, a new key, or closed. The key is removed when a connection is closed, and must be written again for another place."""
    person.need("reference.write")
    with work(engine, person.org_id, person.user_id) as c:
        k = _one(c, i, open_=active is None)
        old, s = k["settings"], k["settings"]
        if active is not None:
            c.execute(text("update connection set active = :a, every_day = null where id = :i"), {"a": active, "i": i})
            if not active:
                keys.remove(i)
            return {"id": i}
        if settings is not None:
            s = tidy(k["system"], settings, k["kind"]) | {x: old[x] for x in ("certificate", "until") if x in old and settings.get("way") == old.get("way") == "m2m"}
        made = _key(k["system"], s, key) if key else None
        if s.get("way") == "m2m" and (new_certificate or not keys.there(i) or "certificate" not in s):
            secret, open_part = netsuite.make_key()
            s, made = s | open_part | {"certificate_id": ""}, secret | {"for": _home(k["system"], s)}
        if not made and s.get("way") != "m2m" and _needs(k["system"], s) and (_home(k["system"], s) != _home(k["system"], old) or _needs(k["system"], s) != _needs(k["system"], old) or s.get("sign") != old.get("sign")):
            raise Trouble("The address or the way of signing in changed, so write the key again")
        if s != old:
            c.execute(text("update connection set settings = cast(:x as jsonb) where id = :i"), {"x": json.dumps(s), "i": i})
        if made:
            c.execute(text("select audit_event('connection_key', jsonb_build_object('connection', cast(:i as text), 'for', cast(:h as text)))"), {"i": i, "h": made["for"]})
            keys.save(i, made)
    return {"id": i}


def _open(k):
    s, home = k["settings"], _home(k["system"], k["settings"])
    key = keys.load(k["id"]) if _needs(k["system"], s) or s.get("way") == "m2m" else {"for": home}
    if key.pop("for", None) != home:
        raise Trouble("The address or the way of signing in changed, so write the key again")
    zone = s.get("zone") or ZONES.get((k["country"] or "").upper())
    if not zone:
        raise Trouble("Write the time zone of the shops in the connection, for example Asia/Riyadh")
    return SYSTEMS[k["system"]], s, key, ZoneInfo(zone)


def test(engine, person, i):
    """Asks for the last seven days and saves nothing."""
    person.need("reference.write")
    with work(engine, person.org_id, person.user_id) as c:
        k = _one(c, i)
    m, s, key, zone = _open(k)
    z = datetime.now(zone).date()
    return {"date_from": z - timedelta(days=6), "date_to": z, **m.test(s, key, k["kind"], k["currency"], zone, z - timedelta(days=6), z)}


def _write(engine, person, k, a, z, start, answer, n=0, batch=None, said="", theirs="", alone=False):
    if holds_card(theirs):
        theirs = ""
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("insert into connection_pull(org_id, connection_id, date_from, date_to, answer, rows_read, batch_id, said, theirs, alone, started_at, created_by) values (:o, :k, :a, :z, :w, :n, :b, :s, :t, :l, :g, :u)"),
                  {"o": person.org_id, "k": k["id"], "a": a, "z": z, "w": answer, "n": n, "b": batch, "s": said, "t": theirs, "l": alone, "g": start, "u": person.user_id})


def _read(engine, person, k, a, z, alone):
    """The whole of the days, or nothing. The result is written whatever happens."""
    i, start, n = str(k["id"]), datetime.now(timezone.utc), 0
    note = lambda *w, **v: _write(engine, person, k, a, z, start, *w, alone=alone, **v)
    try:
        m, s, key, zone = _open(k)
        names, rows = m.read(s, key, k["kind"], k["currency"], zone, a, z, lambda n: now_reading.__setitem__(i, n))
        n = len(rows)
        if not rows:
            return note("nothing new")
        rows = [(1, names), *((x, [str(v) if isinstance(v, Decimal) else None if v is False or v == "" else v for v in r]) for x, r in enumerate(rows, 2))]
        got = imports.bring_rows(engine, person, str(k["source_id"]), rows, f"{NAMES[k['system']]}, {k['name']}, {a} to {z}", a, z)
        note("saved", n, got["id"])
    except imports.NothingNew:
        note("nothing new", n)
    except (Trouble, keys.NoKey, ch.Refused, files.ReadError) as e:
        note("refused", n, said=str(e), theirs=getattr(e, "theirs", ""))
    except Exception as e:  # no values in the log: they may be financial data
        log.error("Reading a connected system stopped: %s", type(e).__name__)
        note("refused", n, said="Something went wrong. Nothing was saved.")
    finally:
        now_reading.pop(i, None)


def bring(engine, person, i, a, z, alone=False, wait=False):
    """Starts to read the days from a to z. It goes on by itself, and the list of connections shows how far it is."""
    person.need("import.run")
    if a > z or (z - a).days >= LONGEST:
        raise Trouble(f"Choose {LONGEST} days at most")
    with work(engine, person.org_id, person.user_id) as c:
        k = _one(c, i)
    if z > date.today() + timedelta(days=1):
        raise Trouble("These days have not come yet")
    with door:
        if str(k["id"]) in now_reading:
            raise Trouble("This system is being read now. Wait until it ends")
        now_reading[str(k["id"])] = 0
    if wait:
        _read(engine, person, k, a, z, alone)
    else:
        threading.Thread(target=_read, args=(engine, person, k, a, z, alone), daemon=True).start()
    return {"id": str(k["id"])}


def every_day(engine, person, i, days, hour=6):
    """days: how many days back are read again each morning, because an accountant may post yesterday's entry today. None: not by itself."""
    person.need("import.run")
    with work(engine, person.org_id, person.user_id) as c:
        _one(c, i)
        c.execute(text("update connection set every_day = :d, at_hour = :h, day_by = coalesce(:u, day_by), day_tried = null where id = :i"), {"d": days, "h": hour, "u": person.user_id if days else None, "i": i})
    return {"id": i}


def once(engine, now=None):
    """What is due now, one after the other. A day that was missed is read with the next one."""
    now, done = now or datetime.now(), 0
    with work(engine) as c:
        due = c.execute(text("select * from connections_due(:d, :h)"), {"d": now.date(), "h": now.hour}).all()
    for d in due:
        p = Person(str(d.user_id), str(d.org_id), d.role, d.name, d.email)
        try:
            p.need("import.run")
            with work(engine, p.org_id, p.user_id) as c:
                k = _one(c, d.id)
                last = c.execute(text("select max(date_to) from connection_pull where connection_id = :i and answer <> 'refused'"), {"i": d.id}).scalar()
                c.execute(text("update connection set day_tried = :t where id = :i"), {"t": now.date(), "i": d.id})
            z = now.date() - timedelta(days=1)
            a = z - timedelta(days=k["every_day"] - 1)
            if last and last < a:
                a = max(last + timedelta(days=1), z - timedelta(days=LONGEST - 1))
            bring(engine, p, str(d.id), a, z, alone=True, wait=True)
            done += 1
        except (Refused, Trouble, ch.Refused, IntegrityError):
            continue
    return done


def clock(engine, stop=None):
    """Looks once a minute whether a daily reading is due. Only the running program starts it, never a test."""
    stop = stop or threading.Event()

    def turn():
        while not stop.wait(60):
            try:
                once(engine)
            except Exception as e:
                log.error("The daily reading stopped: %s", type(e).__name__)
    threading.Thread(target=turn, daemon=True).start()
    return stop
