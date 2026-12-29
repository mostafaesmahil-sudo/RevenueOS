"""One provider paying into several accounts, a channel that moves to another bank, and a payment gateway. Real shops work this way; every number here is invented."""
import csv, re
from datetime import date, timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from revenueos.api.app import create
from revenueos.core.db import work
from revenueos.exceptions.problems import TITLES
from revenueos.matching import service as matching
from revenueos.reference import service as reference
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import bring, write

A, Z = date(2026, 3, 1), date(2026, 3, 31)
SHOPS, APP = "900100", "900200"
HEAD = ["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Merchant Number"]
STATEMENT = ["Date", "Description", "Credit", "Debit", "Balance"]
cents = lambda x: x.quantize(D("0.01"), ROUND_HALF_UP)


class World:
    """Two merchant numbers in one card file. The shops pay into account one. The application pays into account two, and from `move` on into account three. A gateway pays into account one."""

    def __init__(self, move=None, days=20, gateway=True):
        self.pos, self.card, self.gate, self.bank, self.n = [], [], [], {1: [], 2: [], 3: []}, 0
        for d in range(days):
            day = A + timedelta(days=d)
            for merchant, sales in ((SHOPS, (100, 45, 81 + d)), (APP, (60, 33 + d))):
                self.add(self.card, day, sales, merchant, 1 if merchant == SHOPS else 3 if move and day + timedelta(days=1) >= move else 2, "POS SETTLEMENT", D("0.008"))
            if gateway:
                self.add(self.gate, day, (75, 120 + d), "", 1, "TRANSFER FROM C/A SAMPLEPAY LTD 77120", D("0.02"))

    def add(self, to, day, sales, merchant, account, words, rate):
        net = D(0)
        for a in map(D, sales):
            self.n += 1
            ref, fee = 710000000000 + self.n, cents(a * rate)
            vat = cents(fee * D("0.15"))
            self.pos.append([day, a, ref, "Branch", "Application" if merchant == APP else "Kiosk" if not merchant else "Shops"])
            to.append([day, day + timedelta(days=1), a, fee, vat, a - fee - vat, ref, merchant])
            net += a - fee - vat
        self.bank[account].append([day + timedelta(days=1), words, net, 0])

    def load(self, app_db, o, tmp):
        add = lambda which, **v: str(reference.add(app_db, o.admin, which, v)["id"])
        accounts = {1: o.account, **{n: add("accounts", entity_id=o.entity, bank_name=f"Bank {n}", number=f"100{n}", currency="SAR") for n in (2, 3)}}
        add("channels", provider_id=o.provider, code=SHOPS, channel="Shops")
        add("channels", provider_id=o.provider, code=APP, channel="Application")
        self.accounts = accounts
        bring(app_db, o, o.source, write(tmp / "pos.csv", ["Date", "Amount", "Reference", "Branch", "Sales Channel"], *self.pos))
        bring(app_db, o, o.card, write(tmp / "card.csv", HEAD, *self.card))
        self.gateway = add("providers", code="SAMPLEPAY", name="SamplePay", kind="gateway")
        if self.gate:
            bring(app_db, o, add("sources", kind="provider", name="Gateway file", provider_id=self.gateway, entity_id=o.entity, currency="SAR", channel="Kiosk"), write(tmp / "gate.csv", HEAD[:7], *[r[:7] for r in self.gate]))
        for n, rows in self.bank.items():
            if rows:
                left, out = D(0), []
                for r in rows:
                    left += r[2]
                    out.append([*r, left])
                bring(app_db, o, o.bank if n == 1 else add("sources", kind="bank", name=f"Statement {n}", bank_account_id=accounts[n]), write(tmp / f"bank{n}.csv", STATEMENT, *out))
        return self


def approve(app_db, o, provider):
    got = matching.simulate(app_db, o.preparer, o.entity, provider, A, Z)
    matching.approve_rule(app_db, o.reviewer, matching.propose_rule(app_db, o.preparer, o.entity, provider, {k: v for k, v in got["params"].items() if k not in ("weekend", "holidays")})["id"])
    return got


def states(r):
    return {s: {k: v["count"] for k, v in box.items() if k != "total"} for s, box in r["totals"]["SAR"].items()}


def test_one_file_that_feeds_two_accounts(app_db, org, tmp_path):
    w = World(gateway=False).load(app_db, org, tmp_path)
    got = approve(app_db, org, org.provider)
    assert {(r["value"], r["account"], r["from"]) for r in got["params"]["routes"]} == {(SHOPS, w.accounts[1], None), (APP, w.accounts[2], None)} and got["score"] == 1
    r = matching.run(app_db, org.preparer, org.entity, A, Z)
    assert states(r) == {"pos": {"matched": 100}, "provider": {"matched": 100}, "settlement": {"matched": 40}, "bank": {"matched": 40}}


def test_a_channel_that_moves_to_another_bank(app_db, org, tmp_path):
    move = date(2026, 3, 12)
    w = World(move).load(app_db, org, tmp_path)
    got = approve(app_db, org, org.provider)
    assert [(r["value"], r["account"], r["from"]) for r in got["params"]["routes"]] == [(SHOPS, w.accounts[1], None), (APP, w.accounts[2], None), (APP, w.accounts[3], "2026-03-12")]
    gate = approve(app_db, org, w.gateway)
    assert gate["params"]["words"] == ["SamplePay"] and gate["params"]["account"] == w.accounts[1]
    r = matching.run(app_db, org.preparer, org.entity, A, Z)
    assert states(r) == {"pos": {"matched": 140}, "provider": {"matched": 140}, "settlement": {"matched": 60}, "bank": {"matched": 60}}
    with work(app_db, org.id, org.auditor.user_id) as c:  # the channel of every card record is known, and so is the account that received it
        seen = c.execute(text("""select t.channel, b.bank_account_id::text, count(distinct t.id) from settlement_line l join txn t on t.id = l.txn_id join match_line s on s.run_id = l.run_id and s.settlement_id = l.settlement_id
            join match_line x on x.match_id = s.match_id and x.side = 'right' join txn b on b.id = x.txn_id where l.run_id = :r group by 1, 2 order by 1, 3"""), {"r": r["id"]}).all()
    # twenty days of two sales; a sale posts on the next day, so the first ten days were paid before the move
    assert {tuple(x) for x in seen} == {("Application", w.accounts[2], 20), ("Application", w.accounts[3], 20), ("Kiosk", w.accounts[1], 40), ("Shops", w.accounts[1], 60)}


def test_money_in_the_wrong_account_is_not_accepted(app_db, org, tmp_path):
    """The rule says account two. The same amount in account one is not that deposit."""
    w = World(gateway=False)
    w.bank[1].append(w.bank[2].pop(7))
    w.bank[1].sort(key=lambda r: r[0])
    w.load(app_db, org, tmp_path)
    approve(app_db, org, org.provider)
    s = states(matching.run(app_db, org.preparer, org.entity, A, Z))
    assert s["settlement"] == {"matched": 39, "potential leakage": 1} and s["bank"] == {"matched": 39, "unresolved variance": 1}


def test_a_gateway_never_takes_the_deposit_of_a_bank(app_db, org, tmp_path):
    """The gateway's own deposit is missing, and a card deposit of exactly the same amount is on the same day."""
    w = World()
    gone = w.bank[1].pop(5)
    assert "SAMPLEPAY" in gone[1]
    w.bank[1].append([gone[0], "POS SETTLEMENT OTHER", gone[2], 0])
    w.bank[1].sort(key=lambda r: r[0])
    w.load(app_db, org, tmp_path)
    approve(app_db, org, w.gateway)
    r = matching.run(app_db, org.preparer, org.entity, A, Z)
    lost = [x for x in matching.open_items(app_db, org.auditor, r["id"], "potential leakage") if x["side"] == "settlement"]
    assert [x["amount"] for x in lost] == [gone[2]]


def test_the_website_accepts_and_checks_a_rule_with_parts(app_db, org, two):
    c = signed_in(create(app_db), org.preparer)
    part = {"by": "merchant", "value": APP, "from": "2026-03-12", "account": org.account, "keys": [], "basis": "net"}
    body = {"entity_id": org.entity, "provider_id": org.provider, "params": {"keys": [], "basis": "net", "routes": [part], "words": ["SamplePay"]}}
    assert c.post("/api/settlement-rules", json=body).status_code == 201
    saved = c.get("/api/settlement-rules").json()[0]["params"]
    assert saved["routes"][0] == {**part, "schedule": "day"} and saved["words"] == ["SamplePay"]
    assert c.post("/api/settlement-rules", json={**body, "params": {**body["params"], "routes": [{**part, "value": ""}]}}).status_code == 422
    other = next(o for o in two if o.id != org.id) if isinstance(two, (list, tuple)) else None
    if other:
        assert c.post("/api/settlement-rules", json={**body, "params": {**body["params"], "routes": [{**part, "account": other.account}]}}).status_code == 422


def test_every_kind_of_problem_has_a_name():
    """A run once stopped because one kind had none."""
    kinds = {k for f in (Path(matching.__file__).parents[1]).rglob("*.py") if "tests" not in f.parts for k in re.findall(r'find\([13], "(\w+)"', f.read_text(encoding="utf-8"))}
    assert len(kinds) > 15 and kinds - {"cut_off"} <= set(TITLES)


def test_a_statement_that_starts_after_the_first_deposit(app_db, org, tmp_path):
    w = World(gateway=False)
    w.bank[1], w.bank[2] = w.bank[1][3:], w.bank[2][3:]
    w.load(app_db, org, tmp_path)
    approve(app_db, org, org.provider)
    r = matching.run(app_db, org.preparer, org.entity, A, Z)
    assert {"kind": "not_covered", "count": 6} in r["findings"] and states(r)["settlement"] == {"matched": 34, "no file for these days": 6}


def test_the_dashboard_filters_and_the_accounts(app_db, org, tmp_path):
    from revenueos.reporting import service as reporting
    w = World(date(2026, 3, 12)).load(app_db, org, tmp_path)
    approve(app_db, org, org.provider)
    approve(app_db, org, w.gateway)
    r = matching.run(app_db, org.preparer, org.entity, A, Z)
    look = lambda **k: reporting.dashboard(app_db, org.auditor, str(r["id"]), **k)["currencies"][0]
    whole, app = look(), look(channel="Application")
    assert {c["name"]: c["n"] for c in whole["channels"]} == {"Shops": 60, "Application": 40, "Kiosk": 40} and app["sales"]["n"] == 40 == sum(d["n"] for d in app["days"]) and len(app["channels"]) == 3
    assert {a["name"]: a["n"] for a in whole["accounts"]} == {"Bank 1001": 40, "Bank 2 1002": 10, "Bank 3 1003": 10}
    gate = look(provider=w.gateway)
    assert gate["deposits"]["n"] == 20 == sum(d["n"] for d in gate["paid_days"]) and gate["fees"]["fee"] == sum(x[3] for x in w.gate) and gate["sales"]["n"] == 140


def test_a_file_is_recognised(app_db, org, tmp_path):
    from revenueos.imports import service as imports
    w = World().load(app_db, org, tmp_path)
    names = {str(s["id"]): s["name"] for s in reference.items(app_db, org.admin, "sources")}
    for file, call, want in (("pos.csv", "pos april.csv", "POS export"), ("card.csv", "x.csv", "Card file"), ("gate.csv", "gate 2.csv", "Gateway file"), ("bank2.csv", "Statement 2.csv", "Statement 2")):
        got = imports.recognise(app_db, org.preparer, tmp_path / file, call)
        assert names[got["sources"][0]["source"]] == want, (file, got)


def test_the_view_as_a_file_equals_the_screen(app_db, org, tmp_path):
    from openpyxl import load_workbook
    from revenueos.reporting import service as reporting, views
    w = World().load(app_db, org, tmp_path)
    r = str(matching.run(app_db, org.preparer, org.entity, A, Z)["id"])
    seen = reporting.dashboard(app_db, org.auditor, r, channel="Kiosk")["currencies"][0]
    f = tmp_path / "v.xlsx"
    assert views.dashboard(app_db, org.auditor, r, f, channel="Kiosk").startswith("Overview ")
    book = load_workbook(f)
    days = list(book["Sales by day"].iter_rows(min_row=2, values_only=True))
    assert len(days) == len(seen["days"]) and round(sum(x[2] for x in days), 2) == float(seen["sales"]["total"]) and "Kiosk" in str(list(book["Overview"].iter_rows(values_only=True)))
    g, want, last = tmp_path / "o.xlsx", [], 0
    while page := matching.open_items(app_db, org.auditor, r, after=last):
        want, last = want + page, page[-1]["id"]
    views.open_items(app_db, org.auditor, r, g)
    got = list(load_workbook(g)["Differences"].iter_rows(min_row=2, values_only=True))
    assert len(got) == len(want) and round(sum(x[6] for x in got), 2) == float(sum(x["amount"] for x in want))
    side = {"bank": "Bank statement"}
    views.open_items(app_db, org.auditor, r, g, side="bank")
    assert {x[1] for x in load_workbook(g)["Differences"].iter_rows(min_row=2, values_only=True)} <= set(side.values())
