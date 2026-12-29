"""Sales, bank and general ledger beside each other: every sales account is proved by the sales that were not collected yet, the missing entries balance, and a month closes with two people. All numbers are invented."""
import csv, io
from datetime import date, timedelta
from decimal import Decimal as D

import openpyxl, pytest
from sqlalchemy import text

from revenueos.api.app import create
from revenueos.books import close, journal, service as books
from revenueos.core.db import work
from revenueos.identity.permissions import Refused
from revenueos.matching import service as matching
from revenueos.reference import service as reference
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_channels import APP, SHOPS, World, approve
from revenueos.tests.test_runs import bring, write

A, Z = date(2026, 3, 1), date(2026, 3, 31)
LEDGER = ["Date", "Account", "Account Name", "Debit", "Credit", "Document Number", "Memo"]
CODE = {"Shops": "1201", "Application": "1202", "Kiosk": "1203"}


class Shop(World):
    """The ledger books each day's sales of each channel, and each deposit: bank, fee, VAT and the sales account."""

    def books(self, net=(), skip_sales=(), skip_deposit=()):
        rows, day_total, n = [], {}, 0
        for day, a, ref, _, channel in self.pos:
            day_total[day, channel] = day_total.get((day, channel), 0) + a
        for (day, channel), a in day_total.items():
            if (day, channel) not in skip_sales:
                rows += [[day, CODE[channel], channel, a, "", f"INV-{day:%d}-{CODE[channel]}", "Sales of the day"], [day, "4000", "Sales", "", a, f"INV-{day:%d}-{CODE[channel]}", "Sales of the day"]]
        paid = {}
        for source in (self.card, self.gate):
            for day, post, a, fee, vat, _, _, merchant in source:
                k = post, {SHOPS: "Shops", APP: "Application"}.get(merchant, "Kiosk")
                g = paid.setdefault(k, [D(0), D(0), D(0)])
                g[0], g[1], g[2] = g[0] + a, g[1] + fee, g[2] + vat
        for (day, channel), (gross, fee, vat) in sorted(paid.items()):
            n += 1
            if (day, channel) in skip_deposit:
                continue
            doc = f"REC-{n:04}"
            rows.append([day, {"Application": "1002"}.get(channel, "1001"), "Bank", gross - fee - vat, "", doc, f"Card deposit {channel}"])
            if channel in net:
                rows.append([day, CODE[channel], channel, "", gross - fee - vat, doc, f"Card deposit {channel}"])
            else:
                rows += [[day, "5100", "Fees", fee, "", doc, "Fees"], [day, "1400", "VAT", vat, "", doc, "VAT on fees"], [day, CODE[channel], channel, "", gross, doc, f"Card deposit {channel}"]]
        return sorted(rows, key=lambda r: r[0])

    def ready(self, app_db, o, tmp, drop_bank=(), **k):
        self.bank = {n: [r for i, r in enumerate(rows) if (n, i) not in drop_bank] for n, rows in self.bank.items()}
        self.load(app_db, o, tmp)
        approve(app_db, o, o.provider)
        approve(app_db, o, self.gateway)
        add = lambda which, **v: str(reference.add(app_db, o.admin, which, v)["id"])
        acc = lambda code, name, role, **v: add("ledger-accounts", entity_id=o.entity, code=code, name=name, role=role, **v)
        self.gl = {"1001": acc("1001", "Bank one", "bank", bank_account_id=self.accounts[1]), "1002": acc("1002", "Bank two", "bank", bank_account_id=self.accounts[2]), "5100": acc("5100", "Card fees", "fees"), "1400": acc("1400", "VAT to recover", "vat"),
                   **{CODE[c]: acc(CODE[c], f"Card sales, {c}", "clearing", channel=c) for c in CODE}}
        self.ledger = add("sources", kind="ledger", name="General ledger", entity_id=o.entity, currency="SAR")
        rows = self.books(**k)
        bring(app_db, o, self.ledger, write(tmp / "ledger.csv", LEDGER, *rows))
        self.rows, self.run = rows, matching.run(app_db, o.preparer, o.entity, A, Z)
        return self


def balance(rows, code):
    return sum((D(r[3] or 0) - D(r[4] or 0) for r in rows if r[1] == code), D(0))


def test_every_sales_account_is_proved(app_db, org, tmp_path):
    w = Shop().ready(app_db, org, tmp_path)
    for code in CODE.values():
        k = books.check_account(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code))
        t = k["totals"]
        assert t["proved"] and D(t["difference"]) == 0 and D(t["closing"]["expected"]) == 0 == t["waiting"]["count"] and not t["reasons"], t["reasons"]
    r = books.compare_bank(app_db, org.preparer, w.gl["1001"], A, Z, balance(w.rows, "1001"))
    assert D(r["totals"]["unexplained"]) == 0 and r["totals"]["open"] == 0 and r["bank_balance_from"].startswith("the last line of")
    assert journal.entries(app_db, org.auditor, r["id"])["entries"] == []


def test_the_balance_is_the_sales_not_collected_yet(app_db, org, tmp_path):
    """Two deposits never came. The balance of the account is those sales, by name, and nothing else."""
    w = Shop()
    gone = {w.bank[2][i][0] for i in (4, 9)}  # the application pays into account two
    lost = [r for r in w.card if r[7] == APP and r[1] in gone]
    w.ready(app_db, org, tmp_path, drop_bank={(2, 4), (2, 9)}, skip_deposit={(d, "Application") for d in gone})
    k = books.check_account(app_db, org.preparer, w.gl["1202"], A, Z, balance(w.rows, "1202"))
    t = k["totals"]
    assert t["proved"] and D(t["closing"]["ledger"]) == sum(r[2] for r in lost) == D(t["waiting"]["amount"]) > 0
    lines = books.check_lines(app_db, org.auditor, k["id"])
    assert sorted(x["reference"] for x in lines) == sorted(str(r[6]) for r in lost) and all("overdue" in x["why"] for x in lines)


def test_what_is_wrong_in_the_ledger_is_named(app_db, org, tmp_path):
    day = date(2026, 3, 9)
    w = Shop().ready(app_db, org, tmp_path, net=("Kiosk",), skip_sales={(day, "Shops")}, skip_deposit={(day, "Application")})
    prove = lambda code: books.check_account(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code))["totals"]
    t, sales = prove("1201"), sum(r[1] for r in w.pos if r[0] == day and r[4] == "Shops")
    assert [(x["what"], x["day"], D(x["amount"])) for x in t["reasons"]] == [("sales not booked", "2026-03-09", -sales)] and D(t["difference"]) == -sales and not t["proved"]
    t, gross = prove("1202"), sum(r[2] for r in w.card if r[1] == day and r[7] == APP)
    assert [(x["what"], x["day"], D(x["amount"])) for x in t["reasons"]] == [("collection not booked", "2026-03-09", gross)] and D(t["difference"]) == gross
    t, taken = prove("1203"), sum(r[3] + r[4] for r in w.gate)
    assert [(x["what"], D(x["amount"])) for x in t["reasons"]] == [("fees left on the account", taken)] and D(t["difference"]) == taken
    k = next(k for k in books.checks(app_db, org.auditor) if k["code"] == "1203")
    entry, = journal.of_account(app_db, org.auditor, str(k["id"]))["entries"]
    assert {x["account"]: x["debit"] - x["credit"] for x in entry["lines"]} == {"5100": sum(r[3] for r in w.gate), "1400": sum(r[4] for r in w.gate), "1203": -taken}


def test_the_missing_entries_balance_and_can_be_posted(app_db, org, tmp_path):
    day = date(2026, 3, 9)
    w = Shop().ready(app_db, org, tmp_path, skip_deposit={(day, "Application"), (day, "Shops")})
    for code, channel in (("1001", "1201"), ("1002", "1202")):
        r = books.compare_bank(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code))
        got = journal.entries(app_db, org.preparer, r["id"])
        assert got["ready"] == 1 and not got["missing"] and [x["class"] for x in books.bank_open(app_db, org.auditor, r["id"])] == ["deposit to book"] and D(r["totals"]["unexplained"]) == 0
        lines = {x["account"]: x["debit"] - x["credit"] for x in got["entries"][0]["lines"]}
        cards = [x for x in w.card if x[1] == day and x[7] == (SHOPS if channel == "1201" else APP)]
        assert lines == {code: sum(x[5] for x in cards), "5100": sum(x[3] for x in cards), "1400": sum(x[4] for x in cards), channel: -sum(x[2] for x in cards)}
        for kind in journal.FORMATS:
            rows = list(csv.DictReader(io.StringIO(journal.write(got, kind).lstrip("﻿"))))
            debit, credit = (next(k for k in rows[0] if word in k and "Item" not in k or word in k) for word in ("Debit", "Credit"))
            assert len(rows) == 4 and sum(D(x[debit] or 0) for x in rows) == sum(D(x[credit] or 0) for x in rows) == sum(x[2] for x in cards)


def test_the_next_month_follows_what_was_open(app_db, org, tmp_path):
    """A deposit of the last day arrives in April. March shows it as waiting, and April takes it from there."""
    w = Shop(days=31)
    w.ready(app_db, org, tmp_path, drop_bank={(n, 30) for n in (1, 2)} | {(1, 61)}, skip_deposit={(date(2026, 4, 1), c) for c in CODE})
    k = books.check_account(app_db, org.preparer, w.gl["1202"], A, Z, balance(w.rows, "1202"))
    last = [r for r in w.pos if r[0] == Z and r[4] == "Application"]
    assert k["totals"]["proved"] and k["totals"]["waiting"]["count"] == 2 and D(k["ledger_balance"]) == sum(r[1] for r in last)
    april = date(2026, 4, 1)
    card = [r for r in w.card if r[0] == Z and r[7] == APP]
    net, fee, vat, gross = (sum(r[i] for r in card) for i in (5, 3, 4, 2))
    bank = next(s for s in reference.items(app_db, org.admin, "sources") if s["name"] == "Statement 2")
    bring(app_db, org, str(bank["id"]), write(tmp_path / "april.csv", ["Date", "Description", "Credit", "Debit", "Balance"], [april, "POS SETTLEMENT", net, 0, 999]))
    bring(app_db, org, w.ledger, write(tmp_path / "april_gl.csv", LEDGER, [april, "1002", "Bank", net, "", "REC-9001", "Card deposit"], [april, "5100", "Fees", fee, "", "REC-9001", ""], [april, "1400", "VAT", vat, "", "REC-9001", ""], [april, "1202", "Application", "", gross, "REC-9001", "Card deposit"]))
    matching.run(app_db, org.preparer, org.entity, april, date(2026, 4, 30))
    t = books.check_account(app_db, org.preparer, w.gl["1202"], april, date(2026, 4, 30))["totals"]
    assert t["proved"] and D(t["opening"]["ledger"]) == gross == D(t["collected"]["system"]) and D(t["closing"]["ledger"]) == 0 == t["waiting"]["count"]
    with pytest.raises(matching.CannotRun, match="Start on the day after"):
        books.check_account(app_db, org.preparer, w.gl["1202"], date(2026, 5, 2), date(2026, 5, 30), 0)


def test_cash_is_followed_by_the_day(app_db, org, tmp_path):
    add = lambda which, **v: str(reference.add(app_db, org.admin, which, v)["id"])
    days = [A + timedelta(days=i) for i in range(5)]
    bring(app_db, org, org.source, write(tmp_path / "pos.csv", ["Date", "Amount", "Reference", "Branch", "Card Type"], *([d, 1000 + 10 * i, 810000000000 + i, "Branch", "CASH"] for i, d in enumerate(days))))
    bring(app_db, org, org.bank, write(tmp_path / "bank.csv", ["Date", "Description", "Credit", "Debit"], [days[1], "CASH DEPOSIT ATM", 1000, 0], [days[3], "CASH DEPOSIT ATM", 2030, 0], [days[4], "RENT", 0, 500]))
    account = add("ledger-accounts", entity_id=org.entity, code="1010", name="Cash", role="clearing", cash=True, words="cash deposit")
    rows = [[d, "1010", "Cash", 1000 + 10 * i, "", f"S{i}", "Cash sales"] for i, d in enumerate(days)] + [[days[1], "1010", "Cash", "", 1000, "D1", "To the bank"], [days[3], "1010", "Cash", "", 2030, "D2", "To the bank"]]
    bring(app_db, org, add("sources", kind="ledger", name="GL", entity_id=org.entity, currency="SAR"), write(tmp_path / "gl.csv", LEDGER, *rows))
    matching.run(app_db, org.preparer, org.entity, A, Z)
    k = books.check_account(app_db, org.preparer, account, A, Z, 2070)
    assert k["totals"]["proved"] and [(x["day"], x["amount"]) for x in books.check_lines(app_db, org.auditor, k["id"])] == [(days[3], D(1030)), (days[4], D(1040))]


def test_a_month_closes_with_two_people_and_then_stays(app_db, org, tmp_path):
    w = Shop().ready(app_db, org, tmp_path)
    ask = lambda who, kind="close", note="": close.ask(app_db, who, org.entity, A, kind, note)["id"]
    with pytest.raises(books.NotPossible, match="must be finished"):
        ask(org.preparer)
    for code in CODE.values():
        books.check_account(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code))
    for code in ("1001", "1002"):
        books.compare_bank(app_db, org.preparer, w.gl[code], A, Z, balance(w.rows, code))
    m = close.month(app_db, org.auditor, org.entity, A)
    assert m["can_close"] and not m["closed"], [x for x in m["items"] if x["state"] != "ok"]
    i = ask(org.preparer, note="All checked")
    with pytest.raises(Refused):
        close.answer(app_db, org.preparer, i, True)
    close.answer(app_db, org.reviewer, i, True)
    assert close.month(app_db, org.auditor, org.entity, A)["closed"]
    site = signed_in(create(app_db), org.preparer)
    late = write(tmp_path / "late.csv", ["Date", "Amount", "Reference", "Branch"], [date(2026, 3, 30), 50, 990000000001, "Branch"])
    got = site.post(f"/api/imports?source={org.source}", content=late.read_bytes(), headers={"Content-Type": "application/octet-stream", "X-File-Name": "late.csv"})
    assert got.status_code == 409 and "2026-03 is closed" in got.json()["detail"], got.text
    f = site.get("/api/month/report.xlsx", params={"entity": org.entity, "month": "2026-03-01"})
    assert f.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(f.content), read_only=True)
    assert book.sheetnames[:4] == ["Month", "Sales accounts", "Differences explained", "Not collected yet"] and "Entries to post" in book.sheetnames
    close.answer(app_db, org.reviewer, ask(org.preparer, "reopen", "A file came late"), True)
    assert site.post(f"/api/imports?source={org.source}", content=late.read_bytes(), headers={"Content-Type": "application/octet-stream", "X-File-Name": "late.csv"}).status_code == 201
    assert not close.month(app_db, org.auditor, org.entity, A)["can_close"]  # the run is older than the file now


def test_a_match_by_hand_and_a_run_that_cannot_be_changed(app_db, org, tmp_path):
    day = date(2026, 3, 9)
    w = Shop()
    w.ready(app_db, org, tmp_path, skip_deposit={(day, "Application")})
    bring(app_db, org, w.ledger, write(tmp_path / "wrong.csv", LEDGER, [date(2026, 3, 28), "1002", "Bank", 90, "", "REC-77", "Deposit typed wrong"]))
    r = books.compare_bank(app_db, org.preparer, w.gl["1002"], A, Z, 0)
    a, b = (next(x for x in books.bank_open(app_db, org.auditor, r["id"], side=s)) for s in ("ledger", "bank"))
    d = books.propose_match(app_db, org.preparer, r["id"], [a["line"]["id"]], [b["line"]["id"]], "The amount was typed wrong")
    with pytest.raises(Refused):
        books.decide_match(app_db, org.preparer, d["id"], True)
    books.decide_match(app_db, org.reviewer, d["id"], True)
    again = books.compare_bank(app_db, org.preparer, w.gl["1002"], A, Z, 0)
    assert again["totals"]["open"] == 0 and D(again["totals"]["agreed"]) == D(b["amount"]) - 90 and not D(again["totals"]["fees_outside"]) and D(again["totals"]["unexplained"]) == D(r["totals"]["unexplained"])
    for q in ("delete from ledger_open", "update ledger_run set totals = '{}'", "update account_check set totals = '{}'", "insert into ledger_open(org_id, run_id, entry_id, amount, class, carried) select org_id, run_id, entry_id, 1, 'timing difference', false from ledger_match_line where entry_id is not null limit 1"):
        with pytest.raises(Exception, match="history|closed|denied"):
            with work(app_db, org.id, org.preparer.user_id) as c:
                c.execute(text(q))


def test_the_storage_is_tidied_without_losing_a_total(app_db, urls, owner, org, tmp_path):
    from revenueos.tidy import tidy
    w = World(days=5, gateway=False).load(app_db, org, tmp_path)
    approve(app_db, org, org.provider)
    old = matching.run(app_db, org.preparer, org.entity, A, Z)
    new = matching.run(app_db, org.preparer, org.entity, A, Z)
    n, *_ = tidy(urls["owner"], 0)
    assert n >= 1
    seen = {str(r["id"]): r for r in matching.runs(app_db, org.auditor)}
    assert seen[str(old["id"])]["cleared_at"] and not seen[str(new["id"])]["cleared_at"] and seen[str(old["id"])]["totals"] == old["totals"]
    assert not matching.matches(app_db, org.auditor, str(old["id"])) and matching.matches(app_db, org.auditor, str(new["id"]))
    with work(owner) as c:  # the protection is back, also for the owner
        assert not c.execute(text("select count(*) from pg_trigger where tgenabled = 'D'")).scalar()
    with pytest.raises(Exception, match="history"):
        with work(owner) as c:
            c.execute(text("delete from match_line"))
