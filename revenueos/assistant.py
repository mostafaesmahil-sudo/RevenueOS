"""An optional place where a person connects their own AI. It is off until an administrator opens it.

It never decides, matches or changes anything. It is given one question and a short sheet of totals, and the person sees that sheet first.
No row of a file, no reference, no card, no account number and no company name is in it. The key of the person is never stored here."""
import http.client, ipaddress, json, socket, ssl
from urllib.parse import urlsplit

from sqlalchemy import text

from .core.db import work
from .reporting import service as reporting

MODES, LONGEST = ("off", "local", "any"), 200_000
TELL = "You explain a payment reconciliation to an accountant in plain words. Use only the figures given. Never invent a figure. When the figures do not answer the question, say so. Answer in the language of the question."


class NotPossible(Exception):
    pass


def mode(engine, person):
    with work(engine, person.org_id, person.user_id) as c:
        return c.execute(text("select ai_mode from organization")).scalar()


def allow(engine, person, m):
    person.need("user.manage")
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select ai_mode_set(:m)"), {"m": m})


def sheet(engine, person, run):
    """Exactly what an AI would be given about a run: totals only."""
    got = reporting.dashboard(engine, person, run)
    if not got:
        return None
    say, lines = lambda p: f"total {p['total']}, matched {p['matched']}, waiting for an answer {p['waits']}, open {p['open']}, items {p['n']}", []
    for i, b in enumerate(got["currencies"]):
        lines += [f"Currency {b['currency']}", f"Sales by card: {say(b['sales'])}", f"Deposits expected from the providers: {say(b['deposits'])}", f"Deposits that may never arrive: {b['lost']['amount']} in {b['lost']['n']} items",
                  f"Fees {b['fees']['fee']}, VAT on fees {b['fees']['vat']}, charged above the contract {b['overcharge']['amount']} in {b['overcharge']['n']} fees"]
        for name, key in (("Branch", "branches"), ("Channel", "channels")):
            lines += [f"{name} {n}: {say(x)}" for n, x in enumerate(b[key][:20], 1)] if len(b[key]) > 1 else []
        lines += [f"Day {x['day']}: {say(x)}" for x in b["days"][:62]]
    return "\n".join(lines)


INSIDE = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "fec0::/10", "2002::/16")]  # these can lead back to an address inside


def _where(address, m):
    """The one place the question goes to. The name is looked up once, checked, and that same number is used."""
    u = urlsplit(address.strip())
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise NotPossible("Write the address as https://name/v1, without a user name or a question mark")
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
        ips = {ipaddress.ip_address(x[4][0].split("%")[0]) for x in socket.getaddrinfo(u.hostname, port, type=socket.SOCK_STREAM)}
    except (OSError, ValueError):
        raise NotPossible("This address was not found") from None
    here = bool(ips) and all(ip.is_loopback for ip in ips)
    if not here:
        if m != "any":
            raise NotPossible("The administrator allows only a model on this computer")
        if u.scheme != "https":
            raise NotPossible("An address outside this computer must start with https")
        if not all(ip.is_global and not ip.is_multicast and not any(ip.version == n.version and ip in n for n in INSIDE) for ip in ips):
            raise NotPossible("This address is inside the network, and is not allowed")
    return u, port, str(sorted(ips, key=lambda ip: ip.version)[0])


def ask(engine, person, run, question, address, model, key=""):
    person.need("report.read")
    m = mode(engine, person)
    if m == "off":
        raise NotPossible("The AI place is closed. An administrator can open it")
    u, port, ip = _where(address, m)
    given = sheet(engine, person, run)
    if given is None:
        return None
    with work(engine, person.org_id, person.user_id) as c:  # that it was asked and where it went, never the words or the key
        c.execute(text("select audit_event('ai_question', jsonb_build_object('host', cast(:h as text), 'model', cast(:m as text), 'run', cast(:r as text)))"), {"h": u.hostname, "m": model, "r": str(run)})
    body = json.dumps({"model": model, "stream": False, "messages": [{"role": "system", "content": TELL}, {"role": "user", "content": f"{given}\n\nQuestion: {question}"}]}).encode()
    link = http.client.HTTPSConnection(u.hostname, port, timeout=120, context=ssl.create_default_context()) if u.scheme == "https" else http.client.HTTPConnection(u.hostname, port, timeout=120)
    link._create_connection = lambda to, *a, **k: socket.create_connection((ip, port), *a, **k)
    try:
        link.request("POST", u.path.rstrip("/") + "/chat/completions", body, {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
        r = link.getresponse()  # another address in the answer is not followed
        got = r.read(LONGEST + 1)
        if r.status != 200:
            raise NotPossible(f"The AI refused the question (answer {r.status}). Check the address, the model and the key")
        said = json.loads(got)["choices"][0]["message"]["content"] if len(got) <= LONGEST else None
    except (OSError, http.client.HTTPException, ValueError):
        raise NotPossible("The AI did not answer. Check that it is running and that the address is right") from None
    except (LookupError, TypeError):
        said = None
    finally:
        link.close()
    if not isinstance(said, str) or not said.strip():
        raise NotPossible("The AI answered in a way that cannot be read")
    return {"answer": said.strip()[:20_000], "given": given}
