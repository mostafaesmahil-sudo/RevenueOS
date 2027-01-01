"""Any other system that gives its records as JSON on an address. The person shows once which field is the date, the amount and the rest."""
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urljoin, urlsplit

from ..core.money import places
from ..imports import check
from ..imports.values import holds_card
from .wire import Line, Trouble

MOST = 5000  # pages
TITLES = {"pos": {"date": "Date", "time": "Time", "amount": "Amount", "reference": "Reference", "branch": "Branch", "method": "Payment method", "card": "Card type", "terminal": "Terminal", "auth": "Approval code", "currency": "Currency", "type": "Type", "state": "Status", "channel": "Channel"},
          "ledger": {"date": "Date", "account": "Account code", "debit": "Debit", "credit": "Credit", "amount": "Amount", "document": "Document number", "reference": "Reference", "description": "Memo", "currency": "Currency"}}


def host(s):
    return s["address"]


def dig(v, path):
    for k in path.split(".") if path else ():
        v = v.get(k) if isinstance(v, dict) else None
    return v


def flat(v, before=""):
    """{"card": {"brand": "visa"}} is the field card.brand."""
    out = {}
    for k, x in v.items():
        if isinstance(x, dict):
            out |= flat(x, f"{before}{k}.")
        elif not isinstance(x, list):
            out[f"{before}{k}"] = x
    return out


def rows_of(got, s):
    rows = dig(got, s.get("rows", ""))
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise Trouble("The list of records was not found in the answer", ", ".join(k for k in got if isinstance(k, str)) if isinstance(got, dict) else "")
    for r in rows:
        if s.get("each"):  # one order with several payments: each payment is a record, and keeps the fields of its order
            for x in dig(r, s["each"]) or ():
                if isinstance(x, dict):
                    yield flat(r) | flat(x, f"{s['each']}.")
        else:
            yield flat(r)


def _headers(s, key):
    k = key.get("key", "")
    if s["sign"] == "none":
        return {}
    return {"Authorization": f"Bearer {k}"} if s["sign"] == "bearer" else {s["header"]: k} if s["sign"] == "header" else {"Authorization": "Basic " + base64.b64encode(f"{s['login']}:{k}".encode()).decode()}


def pages(s, key, a, z):
    """A day more on both sides is asked for, because the other system may count its days in another time. What is outside is left out here."""
    ways = {"from": (a - timedelta(days=1)).isoformat(), "to": (z + timedelta(days=1)).isoformat(), "page": "1", "cursor": ""}
    fill = lambda: _fill(s["address"], ways)
    url, before = fill(), None
    with Line(url, [key.get("key", "")]) as line:
        for n in range(1, MOST + 1):
            u = urlsplit(url)
            got = line.ask("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""), None, _headers(s, key))
            if got == before:
                raise Trouble("The system gave the same page twice. Check how it gives the next page")
            before, some = got, list(rows_of(got, s))
            yield some
            step = dig(got, s["next"]) if s.get("next") else None
            if s.get("next") and not step:
                return
            if step and "{cursor}" not in s["address"]:  # the address of the next page
                url = urljoin(url, str(step))
                v = urlsplit(url)
                if (v.scheme, v.hostname, v.port) != (line.u.scheme, line.u.hostname, line.u.port):
                    raise Trouble("The next page is on another address. The key is not sent there")
                continue
            if step:
                ways["cursor"] = str(step)
            elif "{page}" in s["address"]:
                if not dig(got, s.get("rows", "")):
                    return
                ways["page"] = str(n + 1)
            else:
                return
            url = fill()
    raise Trouble("There are too many pages. Choose fewer days")


def _fill(address, ways):
    for k, v in ways.items():
        address = address.replace("{%s}" % k, quote(v, safe=""))
    return address


def _when(v, zone, utc):
    """(day, time) in the time of the shop. What cannot be read goes on as it is, and the check of the file says so."""
    if v in (None, ""):
        return "", ""
    try:
        d = datetime.fromtimestamp(int(v) / (1000 if int(v) > 10**11 else 1), timezone.utc) if str(v).isdigit() and len(str(v)) in (10, 13) else datetime.fromisoformat(str(v).strip())
    except (ValueError, OverflowError, OSError):
        return str(v), ""
    if len(str(v).strip()) <= 10 and d.tzinfo is None:
        return d.date().isoformat(), ""
    if d.tzinfo or utc:
        d = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(zone)
    return d.date().isoformat(), d.time().replace(microsecond=0).isoformat()


def _money(v, small, cur):
    if small and v not in (None, ""):
        try:
            return Decimal(str(v)).scaleb(-places(cur))
        except (InvalidOperation, ValueError):
            pass
    return v


def ready(s, kind):
    f = s.get("fields") or {}
    return bool(f.get("date") and (f.get("amount") or f.get("debit")))


def read(s, key, kind, currency, zone, a, z, seen):
    if not ready(s, kind):
        raise Trouble("Test the connection first, and show which fields hold the date and the amount")
    fields = {f: p for f, p in s["fields"].items() if p}
    names = ["Date", "Time", *(TITLES[kind][f] for f in fields if f not in ("date", "time"))]
    out, n, found = [], 0, set()
    for some in pages(s, key, a, z):
        for r in some:
            n += 1
            found |= r.keys()
            day, at = _when(r.get(fields["date"]), zone, s.get("utc"))
            if len(day) == 10 and day[4] == "-" and not a.isoformat() <= day <= z.isoformat():
                continue
            cur = str(r.get(fields.get("currency", "")) or currency).upper()
            value = lambda f, p: _money(r.get(p), s.get("small"), cur if len(cur) == 3 else currency) if f in ("amount", "debit", "credit") else r.get(p)
            out.append([day, r.get(fields["time"]) if fields.get("time") else at, *(value(f, p) for f, p in fields.items() if f not in ("date", "time"))])
        seen(len(out))
    lost = [p for f, p in fields.items() if n and p not in found and f in ("date", "amount", "debit")]
    if lost:
        raise Trouble("Some fields are no longer in the answer of the system. Test the connection again", ", ".join(lost))
    return names, out


def test(s, key, kind, currency, zone, a, z):
    """The fields of the first page, each with one value, so a person can say what they are."""
    some, fields = next(pages(s, key, a, z)), {}
    for r in some[:200]:
        for k, v in r.items():
            if fields.get(k) in (None, ""):
                fields[k] = "" if v is None else str(v)[:60]
    hide = lambda k, v: "***" if v and (holds_card(v) or check.SECRET_TITLE.search(check.title_words(k)) or check.CARD_TITLE.search(check.title_words(k))) else v
    return {"records": len(some), "fields": [{"name": k, "value": hide(k, v)} for k, v in list(fields.items())[:200]]}
