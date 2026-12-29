"""The second invented company of the trial. One card file for two channels and two banks, a channel that moves to another bank, a payment gateway, cash, and a general ledger with a few mistakes to find."""
import csv, tempfile
from datetime import date, timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path
from random import Random

from .books import service as books
from .imports import service as imports
from .matching import service as matching
from .reference import service as reference

A, Z, MOVE = date(2026, 3, 1), date(2026, 3, 31), date(2026, 3, 16)
CODES = {"Shops": "1201", "Application": "1202", "Website": "1203"}
cents = lambda x: x.quantize(D("0.01"), ROUND_HALF_UP)


def _month():
    r, n, pos, card, web, bank, books_, day = Random(77), 0, [], [], [], {"D": [], "E": [], "F": []}, [], A
    waiting = D(0)
    while day <= Z:
        post, sold = day + timedelta(days=1), {}
        for channel, merchant, count, low, high, rate in (("Shops", "900100", 7, 45, 420, D("0.008")), ("Application", "900200", 4, 30, 180, D("0.008")), ("Website", "", 4, 60, 520, D("0.022"))):
            gross = fees = vats = D(0)
            for i in range(count):
                n += 1
                a, ref = D(r.randrange(low * 100, high * 100)) / 100, str(520000000000 + n)
                sold[channel] = sold.get(channel, D(0)) + a
                pos.append([day, f"{9 + r.randrange(12):02}:{r.randrange(60):02}", a, ref, ("Corniche", "City Centre", "Garden Mall")[r.randrange(3)] if channel == "Shops" else "City Centre", channel, "Card"])
                if (channel, day.day, i) == ("Website", 12, 1):
                    continue  # the gateway never recorded it
                fee = cents(a * rate)
                vat = cents(fee * D("0.15"))
                (web if channel == "Website" else card).append([day, post, a, fee, vat, a - fee - vat, ref, merchant])
                gross, fees, vats = gross + a, fees + fee, vats + vat
            net = gross - fees - vats
            account = "D" if channel != "Application" else "F" if post >= MOVE else "E"
            if (channel, day.day) != ("Application", 9) and post <= Z:  # one deposit never came
                bank[account].append([post, f"POS SETTLEMENT {merchant}" if merchant else "TRANSFER FROM SAMPLEPAY LTD", net, D(0)])
                if (channel, day.day) != ("Shops", 23):  # the accountant forgot one
                    doc, gl = f"REC-{post:%m%d}-{CODES[channel]}", {"D": "1001", "E": "1002", "F": "1003"}[account]
                    books_ += [[post, gl, "Bank", net, "", doc, f"Card deposit, {channel}"]]
                    if channel == "Website":  # only what arrived was taken out of the account
                        books_ += [[post, CODES[channel], channel, "", net, doc, f"Card deposit, {channel}"]]
                    else:
                        books_ += [[post, "5100", "Card fees", fees, "", doc, "Fees"], [post, "1400", "VAT to recover", vats, "", doc, "VAT on fees"], [post, CODES[channel], channel, "", gross, doc, f"Card deposit, {channel}"]]
        cash = D(0)
        for _ in range(3):
            n += 1
            a = D(r.randrange(20, 260))
            cash += a
            pos.append([day, f"{9 + r.randrange(12):02}:{r.randrange(60):02}", a, str(520000000000 + n), ("Corniche", "City Centre", "Garden Mall")[r.randrange(3)], "Shops", "Cash"])
        waiting += cash
        for channel, a in sold.items():
            if (channel, day.day) != ("Shops", 18):  # one day of sales was not booked
                books_ += [[day, CODES[channel], channel, a, "", f"INV-{day:%m%d}-{CODES[channel]}", "Sales of the day"], [day, "4000", "Sales", "", a, f"INV-{day:%m%d}-{CODES[channel]}", "Sales of the day"]]
        books_ += [[day, "1010", "Cash in shops", cash, "", f"CASH-{day:%m%d}", "Cash sales of the day"], [day, "4000", "Sales", "", cash, f"CASH-{day:%m%d}", "Cash sales of the day"]]
        if day.day in (8, 15, 22, 29):
            bank["D"].append([day, "CASH DEPOSIT BRANCH", waiting, D(0)])
            books_ += [[day, "1001", "Bank", waiting, "", f"DEP-{day:%m%d}", "Cash to the bank"], [day, "1010", "Cash in shops", "", waiting, f"DEP-{day:%m%d}", "Cash to the bank"]]
            waiting = D(0)
        day += timedelta(days=1)
    bank["D"].append([Z, "ACCOUNT FEE MARCH", D(0), D("57.50")])
    return pos, card, web, bank, sorted(books_, key=lambda x: (x[0], x[5], x[1]))


def _write(folder, name, head, rows):
    path = Path(folder) / name
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows([head, *rows])
    return path


def fill(engine, who, say):
    boss, me, judge = who["admin"], who["preparer"], who["reviewer"]
    add = lambda which, /, **v: str(reference.add(engine, boss, which, v)["id"])
    say("Adding a second company with an application, a website, a gateway and a ledger")
    co = add("entities", code="STYLE", name="Sample Fashion", country="SA", currency="SAR")
    for i, name in enumerate(("Corniche", "City Centre", "Garden Mall"), 11):
        add("branches", entity_id=co, code=f"B{i}", name=name)
    accounts = {b: add("accounts", entity_id=co, bank_name=f"Bank {b}", number=f"SAMPLE-{b}", currency="SAR") for b in "DEF"}
    acquirer = add("providers", code="BANKD", name="Bank D", kind="both")
    gateway = add("providers", code="SAMPLEPAY", name="SamplePay", kind="gateway")
    add("channels", provider_id=acquirer, code="900100", channel="Shops")
    add("channels", provider_id=acquirer, code="900200", channel="Application")
    acc = lambda code, name, role, **v: add("ledger-accounts", entity_id=co, code=code, name=name, role=role, **v)
    gl = {"1001": acc("1001", "Bank D", "bank", bank_account_id=accounts["D"]), "1002": acc("1002", "Bank E", "bank", bank_account_id=accounts["E"]), "1003": acc("1003", "Bank F", "bank", bank_account_id=accounts["F"]),
          "1010": acc("1010", "Cash in shops", "clearing", cash=True, words="cash deposit"), **{CODES[c]: acc(CODES[c], f"Card sales, {c}", "clearing", channel=c) for c in CODES}}
    acc("5100", "Card fees", "fees"), acc("1400", "VAT to recover", "vat"), acc("5190", "Small differences", "loss")
    source = lambda kind, name, **v: add("sources", kind=kind, name=name, **v)
    own = {"entity_id": co, "currency": "SAR"}
    pos, card, web, bank, ledger = _month()
    head = ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Merchant Number"]
    with tempfile.TemporaryDirectory(prefix="revenueos-sample-") as f:
        for s, path in ((source("pos", "Fashion sales", **own), _write(f, "Fashion sales March.csv", ["Date", "Time", "Amount", "Reference", "Branch", "Sales Channel", "Payment Method"], pos)),
                        (source("provider", "Card file, Bank D", provider_id=acquirer, **own), _write(f, "Card file Bank D March.csv", head, card)),
                        (source("provider", "Gateway file, SamplePay", provider_id=gateway, channel="Website", **own), _write(f, "SamplePay March.csv", head[:7], [r[:7] for r in web])),
                        *((source("bank", f"Statement, Bank {b}", bank_account_id=accounts[b]), _write(f, f"Statement Bank {b} March.csv", ["Date", "Description", "Credit", "Debit", "Balance"], _running(bank[b]))) for b in "DEF"),
                        (source("ledger", "General ledger", **own), _write(f, "General ledger March.csv", ["Date", "Account", "Account Name", "Debit", "Credit", "Document Number", "Memo"], ledger))):
            imports.bring(engine, me, s, path, path.name)
    say("Matching it, and proving its accounts")
    for p in (acquirer, gateway):
        found = matching.simulate(engine, me, co, p, A, Z)["params"]
        matching.approve_rule(engine, judge, matching.propose_rule(engine, me, co, p, {k: v for k, v in found.items() if k not in ("weekend", "holidays")})["id"])
    matching.run(engine, me, co, A, Z)
    total = lambda code: sum((D(r[3] or 0) - D(r[4] or 0) for r in ledger if r[1] == code), D(0))
    for code in ("1010", *CODES.values()):
        books.check_account(engine, me, gl[code], A, Z, total(code))
    for code in ("1001", "1002", "1003"):
        books.compare_bank(engine, me, gl[code], A, Z, total(code))
    return co


def _running(rows):
    left = D(0)
    for r in rows:
        left += r[2] - r[3]
        yield [*r, left]
