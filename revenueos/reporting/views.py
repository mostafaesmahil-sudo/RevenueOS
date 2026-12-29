"""What is on the screen, with the same filters, as an Excel file. The figures come from the same functions as the screen."""
from sqlalchemy import text

from ..core.db import work
from ..matching import service as matching
from . import service as reporting
from .excel import SIDE, STEP, _where
from .sheets import Book, Sheet

WIDE = [("Total", 16), ("Matched", 16), ("Waiting for an answer", 16), ("Open", 16), ("Items", 10), ("Match rate %", 12)]


def _book(path, fill):
    book = Book(path)
    try:
        name = fill(book)
    except BaseException:
        book.drop()
        raise
    book.save() if name else book.drop()
    return name


def _names(engine, person, branch, channel, provider):
    with work(engine, person.org_id, person.user_id) as c:
        name = lambda table, i: "Not known" if i == "none" else c.execute(text(f"select name from {table} where cast(id as text) = :i"), {"i": i}).scalar() or "Not known"
        return [(k, v) for k, v in (("Branch", branch and name("branch", branch)), ("Channel", channel and ("Not known" if channel == "none" else channel)), ("Card provider", provider and name("provider", provider))) if v]


def dashboard(engine, person, run, path, branch=None, channel=None, provider=None):
    person.need("report.read")
    got = reporting.dashboard(engine, person, run, branch or None, channel or None, provider or None)
    if not got:
        return None
    only = _names(engine, person, branch, channel, provider)

    def over(o):
        """Nothing charged too much is only true for the fees that a contract could check."""
        name, left = "Charged above the contract", o["all"] - o["checked"]
        return (f"{name}. Not assessed: no contract", None, None, None) if left and not o["checked"] else (f"{name}. {left} fees not assessed" if left else name, o["amount"], o["n"], None)

    def fill(book):
        s = Sheet(book, "Overview", [("Item", 34), ("Currency", 10), ("Amount", 18), ("Items", 12), ("Rate %", 12)])
        s.add("Company", got["company"], bold=True)
        s.add("Period", f"{got['date_from']} to {got['date_to']}", bold=True)
        for k, v in only:
            s.add(f"Only: {k}", v, bold=True)
        s.add()
        for b in got["currencies"]:
            cur, f = b["currency"], b["fees"]
            whole = {"Deposits expected", "Deposits arrived in the bank", "Arrived in the bank", "Fees", "VAT on fees", "Charged above the contract"} if branch or channel else ()  # one deposit holds many branches and channels
            for name, amount, n, rate in (("Sales by card", b["sales"]["total"], b["sales"]["n"], None), ("Sales found at the provider", b["sales"]["matched"], None, b["sales"]["rate"]), ("Deposits expected", b["deposits"]["total"], b["deposits"]["n"], None), ("Arrived in the bank", b["deposits"]["matched"], None, b["deposits"]["rate"]),
                                          ("May never arrive", b["lost"]["amount"], b["lost"]["n"], None), ("Fees", f["fee"], None, f["rate"]), ("VAT on fees", f["vat"], None, None), over(b["overcharge"]), *((f"Not checked here: {x['name']}", x["amount"], x["n"], None) for x in b["not_checked"]["kinds"])):
                if name.partition(". ")[0] in whole:
                    continue
                s.add(name, cur, amount, n, rate, currency=cur)
        for title, key, first in (("Sales by day", "days", "Date"), ("Deposits by day", "paid_days", "Date"), ("Branches", "branches", "Branch"), ("Channels", "channels", "Channel"), ("Providers", "providers", "Provider"), ("Bank accounts", "accounts", "Bank account")):
            if (branch or channel) and key in ("paid_days", "providers", "accounts"):
                continue
            s = Sheet(book, title, [(first, 28), ("Currency", 10), *WIDE])
            for b in got["currencies"]:
                for x in b[key]:
                    s.add(x["day"] if first == "Date" else x["name"] or "Not known", b["currency"], x["total"], x["matched"], x["waits"], x["open"], x["n"], x["rate"], currency=b["currency"])
        return f"Overview {got['company']} {got['date_from']} to {got['date_to']}.xlsx"
    return _book(path, fill)


def group(engine, person, path, date_from=None, date_to=None, channel=None):
    got = reporting.group(engine, person, date_from, date_to, channel or None)
    if not got["currencies"]:
        return None

    def fill(book):
        s = Sheet(book, "Companies", [("Company", 30), ("From", 12), ("To", 12), ("Currency", 10), ("Sales by card", 16), ("Match rate %", 12), *([] if channel else [("Arrived in the bank", 18), ("Still on its way", 16)]), ("May never arrive", 16), *([] if channel else [("Fees", 14), ("VAT on fees", 14), ("Charged above the contract", 24), ("Fees not assessed", 18)]), ("Sales not checked here", 22)])
        if channel:
            s.add("Only: Channel", "Not known" if channel == "none" else channel, bold=True)
        for b in got["currencies"]:
            cur = b["currency"]
            for name, x, at in [(x["name"], x, (x["date_from"], x["date_to"])) for x in b["companies"]] + [("All companies", b, (None, None))]:
                bank, fee = ([], []) if channel else ([x["deposits"]["matched"], x["deposits"]["later"]], [x["fees"]["fee"], x["fees"]["vat"], x["overcharge"]["amount"] if x["overcharge"]["checked"] or not x["overcharge"]["all"] else "Not assessed", x["overcharge"]["all"] - x["overcharge"]["checked"]])
                s.add(name, *at, cur, x["sales"]["total"], x["sales"]["rate"], *bank, x["lost"]["amount"], *fee, x["not_checked"]["amount"], currency=cur, bold=x is b)
        s = Sheet(book, "By day", [("Date", 14), ("Currency", 10), ("Sales by card", 16), ("Sales so far", 16), *([] if channel else [("Arrived in the bank", 18), ("Arrived so far", 16)])])
        for b in got["currencies"]:
            for x in b["days"]:
                s.add(x["day"], b["currency"], x["sales"], x["sales_so_far"], *([] if channel else [x["arrived"], x["arrived_so_far"]]), currency=b["currency"])
        for title, key, first in (("Channels", "channels", "Channel"), ("Branches", "branches", "Branch"), ("Providers", "providers", "Provider"), ("Bank accounts", "accounts", "Bank account")):
            if channel and key in ("providers", "accounts"):
                continue
            s = Sheet(book, title, [(first, 28), ("Company", 28), ("Currency", 10), *WIDE])
            for b in got["currencies"]:
                for x in b[key]:
                    s.add(x["name"] or "Not known", x.get("company", "All companies"), b["currency"], x["total"], x["matched"], x["waits"], x["open"], x["n"], x["rate"], currency=b["currency"])
        return f"All companies {date_from} to {date_to}.xlsx" if date_from and date_to else "All companies, last runs.xlsx"
    return _book(path, fill)


def open_items(engine, person, run, path, kind=None, step=None, find=None, side=None, day=None, branch=None, provider=None, channel=None):
    person.need("report.read")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select e.name, r.date_from, r.date_to from recon_run r join legal_entity e on e.id = r.entity_id where r.id = :r and r.status = 'finished'"), {"r": run}).first()
    if not r:
        return None

    def fill(book):
        s, after = Sheet(book, "Differences", [("Step", 20), ("Side", 18), ("Date", 12), ("Reference", 20), ("Description", 34), ("Currency", 10), ("Amount", 16), ("State", 22), ("Explanation", 60), ("File and row", 40)]), 0
        while rows := matching.open_items(engine, person, run, kind, step, after, find, side, day, branch, provider, channel):
            for x in rows:
                s.add(STEP[x["step"]], SIDE[x["side"]], x["date"], x["name"], x["description"], x["currency"], x["amount"], x["class"], x["sentence"], _where(x["source"]), currency=x["currency"])
            after = rows[-1]["id"]
        return f"Differences {r[0]} {r[1]} to {r[2]}.xlsx"
    return _book(path, fill)
