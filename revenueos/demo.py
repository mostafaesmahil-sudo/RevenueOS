"""python -m revenueos try: the whole program with invented data, on a private server that is deleted at the end. No password and no setup."""
import os, sys, tempfile, threading, webbrowser
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from sqlalchemy import text

from . import demo_books, local_server, setup
from .core import config
from .core.db import connect, work
from .exceptions import service as exceptions
from .fees import service as fees
from .identity.service import Person, add_user
from .imports import service as imports
from .matching import service as matching
from .reference import service as reference

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
A, Z = date(2026, 3, 1), date(2026, 3, 31)
NAMES = {"admin": "Dana (administrator)", "preparer": "Omar (preparer)", "reviewer": "Lina (reviewer)", "auditor": "Sami (auditor)"}


def fill(engine, owner_url, say=print):
    """An invented shop with three banks and one month. Returns one person for each role."""
    from secrets import token_urlsafe
    org, user = setup.first_admin(owner_url, "Sample Retail Group", "SAR", "admin@sample.test", NAMES["admin"], token_urlsafe(24))
    boss = Person(user, org, "admin", NAMES["admin"], "admin@sample.test")
    who = {"admin": boss} | {r: Person(add_user(engine, boss, f"{r}@sample.test", NAMES[r], token_urlsafe(24), r, first=False), org, r, NAMES[r], f"{r}@sample.test") for r in ("preparer", "reviewer", "auditor")}
    me, judge = who["preparer"], who["reviewer"]
    add = lambda which, /, **v: str(reference.add(engine, boss, which, v).get("id"))
    shop = add("entities", code="SHOP", name="Sample Coffee Shops", country="SA", currency="SAR")
    cal = add("calendars", name="Banks", weekend=[5, 6])
    add("holidays", calendar_id=cal, day=date(2026, 3, 20), name="Eid holiday")
    for i, name in enumerate(("Airport Rd", "Harbour Mall", "North Gate", "Old Market", "Palm Street", "University Rd"), 1):
        add("branches", entity_id=shop, code=f"B{i}", name=name)
    say("Reading the sales file")
    imports.bring(engine, me, add("sources", kind="pos", name="Sales system", entity_id=shop, currency="SAR"), SAMPLES / "1_System_sales.xlsx", "1_System_sales.xlsx")
    providers = {}
    for b in "ABC":
        say(f"Reading the files of Bank {b}")
        p = providers[b] = add("providers", code=f"BANK{b}", name=f"Bank {b}", kind="both")
        account = add("accounts", entity_id=shop, bank_name=f"Bank {b}", number=f"SAMPLE-{b}", currency="SAR")
        for start, source in ((f"2_POS_Bank_{b}", add("sources", kind="provider", name=f"Card file, Bank {b}", provider_id=p, entity_id=shop, currency="SAR")), (f"3_Statement_Bank_{b}", add("sources", kind="bank", name=f"Statement, Bank {b}", bank_account_id=account))):
            f = next(SAMPLES.glob(start + "*"))
            imports.bring(engine, me, source, f, f.name)
        rule = matching.propose_rule(engine, me, shop, p, matching.simulate(engine, me, shop, p, A, Z)["params"])
        if b != "C":  # one waits, so there is something to approve
            matching.approve_rule(engine, judge, rule["id"])
        rates = [{"name": f"{k} {a}", "applies": a, "scheme": k, "category": "", "branch_id": None, "rate": D(s + v), "fixed": D(0), "minimum": None, "maximum": None, "vat_rate": D(15)} for k, v in (("mada", "0.6"), ("visa", "1.9"), ("mastercard", "1.9")) for a, s in (("sale", ""), ("refund", "-"))]
        k = fees.propose_contract(engine, me, shop, p, {"currency": "SAR", "valid_from": date(2026, 1, 1), "valid_to": None, "level": "sale", "rounding": "half_up", "tolerance": D("0.01"), "document": f"Sample agreement with Bank {b}, page 2", "rules": rates})
        fees.approve_contract(engine, judge, k["id"])
    demo_books.fill(engine, who, say)
    say("Matching the coffee shops")
    run = matching.run(engine, me, shop, A, Z)
    exceptions.propose_rate(engine, me, shop, "USD", "SAR", D("3.75"), date(2026, 1, 1), None, "Sample agreement with Bank A, page 5")
    cases = {c["kind"]: c for c in exceptions.cases(engine, me) if c["company"] == "Sample Coffee Shops"}
    late = cases["fee_only"]["id"]
    exceptions.act(engine, me, late, "assign", owner=me.user_id)
    exceptions.act(engine, me, late, "wait", "Asked Bank A where the deposit is")
    exceptions.add_file(engine, me, late, "E-mail to Bank A.txt", b"Please check the card deposit of 20 March. It is not on our statement.", "The question we sent")
    hint = exceptions.case(engine, me, cases["suggested"]["id"])["suggestion"]
    if hint:
        exceptions.propose(engine, me, run["id"], hint["kind"], hint["step"], hint["txns"], hint["settlements"], "Same amount and time, checked on the receipt", cases["suggested"]["id"])
    return who


def when_window_closes(do):
    """Windows ends a program whose window is closed after about five seconds. That is enough to delete the trial."""
    if sys.platform == "win32":
        import ctypes
        kind = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
        when_window_closes.kept = kind(lambda event: event in (2, 5, 6) and (do(), 1)[1])  # closed, signed out, switched off
        ctypes.windll.kernel32.SetConsoleCtrlHandler(when_window_closes.kept, 1)


def _busy(port):
    import socket
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main(port=None, show=True, follow=False):
    """follow: stop when the program that started this one closes its input."""
    if not local_server.programs():
        raise SystemExit("The PostgreSQL programs were not found on this computer.")
    import uvicorn
    from .api.app import create
    from .core.loop import NAME
    from .systems.service import clock
    port = int(port or os.environ.get("REVENUEOS_PORT", "5721"))
    first = port
    while _busy(port) and port < first + 20:  # an older window is still open: this one gets its own address, and the browser opens the right one
        port += 1
    print("Preparing RevenueOS with invented data. This takes about a minute.", flush=True)
    local_server.clear_old("revenueos-try-")
    with local_server.server(tempfile.mkdtemp(prefix="revenueos-try-")) as s:
        when_window_closes(s.stop)
        config.FILE = s.home / "connection.json"  # the real connection file is not touched
        setup.install(s.host, s.port, s.password)
        import json
        config.PRIVATE.update(json.loads(config.FILE.read_text(encoding="utf-8")))
        engine = connect(config.url("app"))
        try:
            site = create(engine, hosts=config.HERE, demo=fill(engine, config.url("owner"), lambda x: print(f"  {x}", flush=True)))
            print(f"Ready: http://127.0.0.1:{port}\nEverything you do here is deleted when you close this window.", flush=True)
            if show:
                threading.Timer(1, webbrowser.open, (f"http://127.0.0.1:{port}",)).start()
            clock(engine)
            web = uvicorn.Server(uvicorn.Config(site, host="127.0.0.1", port=port, log_level="warning", loop=NAME))
            if follow:
                threading.Thread(target=lambda: (sys.stdin.read(), setattr(web, "should_exit", True)), daemon=True).start()
            web.run()
        finally:
            engine.dispose()
