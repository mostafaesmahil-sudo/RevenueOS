"""Reports and the way down to the original row: every total equals the run."""
import tempfile, time
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from revenueos import demo
from revenueos.api.app import create
from revenueos.core.db import work
from revenueos.reporting import excel, service as reporting
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import bring, go, small, write
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def shop(app_db, urls):
    who = demo.fill(app_db, urls["owner"], lambda s: None)
    site = create(app_db, demo=who)

    def enter(role):
        c = TestClient(site)
        assert c.post("/api/demo-sign-in", json={"role": role}).status_code == 200
        return c
    return enter


def of(c, company="Sample Coffee Shops"):
    return next(r for r in c.get("/api/overview").json()["runs"] if r["company"] == company)



def test_the_excel_report_equals_the_run(shop, tmp_path, monkeypatch):
    c = shop("auditor")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # its own place: other tests make reports at the same time
    r = of(c)
    f = c.get(f"/api/runs/{r['id']}/report.xlsx")
    assert f.status_code == 200 and "Reconciliation SHOP 2026-03-01 to 2026-03-31.xlsx" in f.headers["content-disposition"].replace("%20", " ")
    assert not list(Path(tempfile.gettempdir()).glob("revenueos-report-*"))
    (tmp_path / "r.xlsx").write_bytes(f.content)
    b = load_workbook(tmp_path / "r.xlsx")
    assert b.sheetnames == ["Summary", "Tie-out", "Differences", "Matches", "Expected deposits", "Fee checks", "Cases"]
    tie = list(b["Tie-out"].iter_rows(min_row=2, values_only=True))
    assert len(tie) > 8 and all(x[4] == x[5] and x[6] == x[7] and x[8] == 0 for x in tie)
    # counted again from the sheets, by a reader that knows nothing of the program
    got = defaultdict(D)
    side = {"pos": "Sales system", "provider": "Card provider", "settlement": "Expected deposits", "bank": "Bank statement"}
    for x in b["Differences"].iter_rows(min_row=2, values_only=True):
        got[x[1]] += D(str(x[6]))
    for x in b["Matches"].iter_rows(min_row=2, values_only=True):
        got[x[4]] += D(str(x[9]))
    for k, box in r["totals"]["SAR"].items():
        out = sum(D(v["amount"]) for n, v in box.get("outside the period", {}).items() if n != "total")
        assert got[side[k]] == D(box["total"]["amount"]) + out, k
    assert not any(cell.data_type == "f" for s in b for row in s.iter_rows() for cell in row)


def test_a_report_that_does_not_tie_is_refused(app_db, org, tmp_path, monkeypatch):
    small(app_db, org, tmp_path)
    r = go(app_db, org)
    assert excel.write(app_db, org.auditor, r["id"], tmp_path / "a.xlsx") and excel.write(app_db, org.auditor, org.entity, tmp_path / "b.xlsx") is None
    monkeypatch.setattr(excel, "text", lambda q: text(q.replace("o.amount, o.class", "o.amount + 0.01 as amount, o.class")))
    with pytest.raises(excel.DoesNotTie, match="Sales system, potential leakage, SAR|Bank statement, not card money, SAR"):
        excel.write(app_db, org.auditor, r["id"], tmp_path / "c.xlsx")
    assert not (tmp_path / "c.xlsx").exists() and not (tmp_path / "b.xlsx").exists()  # nothing half-written stays


def test_text_from_a_file_is_never_a_formula(app_db, org, tmp_path):
    bring(app_db, org, org.bank, write(tmp_path / "b.csv", ["Date", "Description", "Credit", "Debit", "Balance"], ["2026-03-01", "=1+1", 5, 0, 5]))
    excel.write(app_db, org.auditor, go(app_db, org)["id"], tmp_path / "r.xlsx")
    x = load_workbook(tmp_path / "r.xlsx")["Differences"]["E2"]
    assert (x.value, x.data_type) == ("=1+1", "s")


def test_from_a_total_to_the_original_row(shop):
    c = shop("auditor")
    r = of(c)
    late = c.get(f"/api/runs/{r['id']}/settlements", params={"state": "potential leakage"}).json()
    assert len(late) == 1 and late[0]["provider"] == "Bank A"
    sales, after = [], 0
    while page := c.get(f"/api/runs/{r['id']}/settlements/{late[0]['id']}", params={"after": after}).json():
        sales, after = sales + page, page[-1]["id"]
    assert len(sales) == late[0]["sales"] and sum(D(x["amount"]) for x in sales) == D(late[0]["gross"])
    one = c.get(f"/api/records/{sales[0]['id']}").json()
    assert one["rows"][0]["file"].startswith("2_POS_Bank_A") and sales[0]["reference"] in " ".join(map(str, one["rows"][0]["cells"].values() if isinstance(one["rows"][0]["cells"], dict) else one["rows"][0]["cells"]))
    x = c.get(f"/api/runs/{r['id']}/open", params={"find": "612011100787"})
    assert x.status_code == 200 and c.get(f"/api/runs/{r['id']}/matches", params={"find": "612011100787"}).json()[0]["lines"]
    assert c.get("/api/records/999999999").status_code == 404


def test_a_suggestion_is_confirmed_from_its_case(shop):
    me, judge = shop("preparer"), shop("reviewer")
    got = [k for k in me.get("/api/cases", params={"status": "open"}).json() if k["kind"] == "suggested"]
    free = [k for k in (me.get(f"/api/cases/{k['id']}").json() for k in got) if not k["decisions"]]
    assert got and all(k["suggestion"] for k in free)
    k, s = free[0], free[0]["suggestion"]
    d = me.post("/api/decisions", json={"run_id": k["last_run_id"], "kind": s["kind"], "step": s["step"], "transactions": s["txns"], "settlements": s["settlements"], "reason": "Checked", "case_id": k["id"]})
    assert d.status_code == 201, d.text
    assert judge.post(f"/api/decisions/{d.json()['id']}/decide", json={"approved": True}).status_code == 200
    waiting = {x["type"]: x["n"] for x in judge.get("/api/overview").json()["waiting"]}
    assert waiting == {"decision": 1, "rule": 1, "rate": 1}


def test_other_organisations_see_nothing(app_db, org, shop):
    c, run = signed_in(create(app_db), org.auditor), of(shop("auditor"))["id"]
    assert c.get("/api/overview").json()["runs"] == [] and c.get(f"/api/runs/{run}/settlements").json() == [] and c.get(f"/api/runs/{run}/report.xlsx").status_code == 404
    with work(app_db, org.id, org.auditor.user_id) as k:
        assert k.execute(text("select count(*) from txn")).scalar() == 0
    assert len(c.get("/api/people").json()) == 4


def test_the_demo_door_exists_only_in_the_demo(app_db, org):
    c = TestClient(create(app_db))
    assert c.get("/api/start").json()["demo"] is None and c.post("/api/demo-sign-in", json={"role": "admin"}).status_code in (404, 405)


@pytest.mark.parametrize("company, least", [("Sample Coffee Shops", 14), ("Sample Fashion", 8)])
def test_every_total_opens_a_list_that_adds_up_to_it(shop, company, least):
    """The links of the money trail: the total on the screen, and the list behind it."""
    c = shop("reviewer")
    r = of(c, company)

    def all_of(path, **q):
        rows, after = [], 0
        while page := c.get(f"/api/runs/{r['id']}/{path}", params={**q, "after": after}).json():
            rows, after = rows + page, page[-1]["id"]
        return rows
    checked = 0
    for side, box in r["totals"]["SAR"].items():
        for state, v in box.items():
            if state in ("total", "outside the period"):
                continue
            if side == "settlement":
                got = [D(x["net"] if state in ("matched", "suggested") else x["open"]) for x in all_of("settlements", state=state)]
            elif state in ("matched", "suggested"):
                lines = {(x["txn_id"], m["id"]): D(x["amount"]) for m in all_of("matches", final=state == "matched", step=3 if side == "bank" else 1) for x in m["lines"] if x["record"] == side and str(x["date"]) >= "2026-03-01" and str(x["date"]) <= "2026-03-31"}
                got = list(lines.values())
            else:
                got = [D(x["amount"]) for x in all_of("open", kind=state, step=3 if side == "bank" else 1) if x["side"] == side]
            assert (side, state, len(got), sum(got)) == (side, state, v["count"], D(v["amount"]))
            checked += 1
    assert checked >= least


def test_every_case_line_names_its_own_row(shop):
    """A case once named the rows of every record, which was wrong and took 20 seconds."""
    c, checked = shop("auditor"), 0
    for k in c.get("/api/cases").json():
        start = time.perf_counter()
        one = c.get(f"/api/cases/{k['id']}").json()
        assert time.perf_counter() - start < 3, k["title"]
        assert one["lines"] and (k["kind"] != "rule" or all(x["settlement_id"] for x in one["lines"]))
        for x in one["lines"][:5]:
            assert bool(x["source"]) == bool(x["txn_id"])
            if x["txn_id"]:
                rows = c.get(f"/api/records/{x['txn_id']}").json()["rows"]
                assert [(y["file"], y["sheet"], y["row"]) for y in x["source"]] == [(y["file"], y["sheet"], y["row"]) for y in rows]
                checked += 1
    assert checked >= 15


def test_the_excel_writer(tmp_path, monkeypatch):
    """Read back with another library: exact values, looks and names, and a new sheet when one is full."""
    from datetime import date
    from decimal import Decimal as D
    from revenueos.reporting import sheets
    monkeypatch.setattr(sheets, "LAST_ROW", 3)
    b = sheets.Book(tmp_path / "w.xlsx")
    front = sheets.Sheet(b, "Front & <first>", [("Item", 20)], later=True)
    s = sheets.Sheet(b, "Rows", [("Text", 9), ("Money", 9), ("Day", 9), ("Count", 9), ("Empty", 9), ("Yes", 9)])
    words = ["=1+1", "a & b < c > \"d\"", " spaces ", "\u0645\u0628\u064a\u0639\u0627\u062a", "two\nlines", "bell\x07"]
    for i, w in enumerate(words):
        s.add(w, D("-1234567.05") * (i + 1), date(2026, 2, 28), 700000000000 + i, None, True, currency=("SAR", "KWD", "JPY")[i % 3], bold=i == 1)
    front.add("last")
    b.save()
    book = load_workbook(tmp_path / "w.xlsx")
    assert book.sheetnames == ["Front & <first>", "Rows", "Rows 2", "Rows 3"] and book.worksheets[0]["A2"].value == "last"
    got = [r for x in book.worksheets[1:] for r in x.iter_rows(min_row=2)]
    assert [r[0].value for r in got] == [*words[:5], "bell "] and all(r[0].data_type in ("s", "inlineStr") for r in got)
    assert [D(str(r[1].value)) for r in got] == [D("-1234567.05") * (i + 1) for i in range(6)] and [r[1].number_format for r in got[:3]] == ["#,##0.00", "#,##0.000", "#,##0"]
    assert got[0][2].value.date() == date(2026, 2, 28) and got[5][3].value == 700000000005 and got[0][4].value is None and got[0][5].value is True
    assert got[1][0].font.bold and not got[0][0].font.bold and book.worksheets[1]["A1"].fill.fgColor.rgb == "FF0D0B0A" and book.worksheets[1].freeze_panes == "A2"


@pytest.mark.parametrize("company, branches, least", [("Sample Coffee Shops", 6, 10), ("Sample Fashion", 3, 2)])
def test_the_dashboard_equals_the_run_and_every_figure_opens(shop, company, branches, least):
    c = shop("auditor")
    r = of(c, company)
    d = c.get(f"/api/runs/{r['id']}/dashboard").json()
    b, t = next(x for x in d["currencies"] if x["currency"] == "SAR"), r["totals"]["SAR"]
    total = lambda side, *states: sum((D(t[side][s]["amount"]) for s in states if s in t[side]), D(0))
    bad = ("timing difference", "unresolved variance", "potential leakage", "confirmed loss")
    assert D(b["sales"]["total"]) == total("pos", "matched", "suggested", *bad) == sum(D(x["total"]) for x in b["days"]) == sum(D(x["total"]) for x in b["branches"])
    assert D(b["sales"]["matched"]) == total("pos", "matched") and D(b["deposits"]["matched"]) == total("settlement", "matched", "paid in another currency")
    assert D(b["deposits"]["total"]) == total("settlement", "matched", "suggested", "paid in another currency", *bad) == sum(D(x["total"]) for x in b["providers"])
    assert D(b["lost"]["amount"]) == total("pos", "potential leakage") + total("settlement", "potential leakage") > 0
    for kind, one in (("branch", "branches"), ("channel", "channels")):  # through the address, as the page asks: the filters must reach the figures
        for x in b[one]:
            seen = next(y for y in c.get(f"/api/runs/{r['id']}/dashboard", params={kind: x["id"]}).json()["currencies"] if y["currency"] == "SAR")
            assert D(seen["sales"]["total"]) == D(x["total"]) == sum(D(y["total"]) for y in seen["days"])
    for x in b["providers"]:
        seen = next(y for y in c.get(f"/api/runs/{r['id']}/dashboard", params={"provider": x["id"]}).json()["currencies"] if y["currency"] == "SAR")
        assert D(seen["deposits"]["total"]) == D(x["total"])
    assert len(b["branches"]) == branches and all(x["name"] for x in b["branches"] + b["providers"]) and 90 < float(b["sales"]["rate"]) < 100

    def listed(path, **q):
        rows, after = [], 0
        while page := c.get(f"/api/runs/{r['id']}/{path}", params={**q, "after": after}).json():
            rows, after = rows + page, page[-1]["id"]
        return rows
    seen = 0
    for name, rows in (("day", b["days"]), ("branch", b["branches"])):
        for x in rows:
            got = listed("open", kind="problems", side="pos", step=1, **{name: x["day" if name == "day" else "id"]})
            assert (len(got), sum(D(y["amount"]) for y in got)) == (x["open_n"], D(x["open"])), x
            seen += len(got)
    assert seen >= least
    for p in b["providers"]:
        got = listed("settlements", provider=p["id"])
        inside = [y for y in got if y["state"] != "outside the period"]
        assert sum(D(y["fee"]) for y in inside) == D(p["fee"]) and sum(D(y["net"]) for y in inside if y["state"] == "matched") == D(p["matched"])
        assert len(listed("open", kind="problems", side="settlement", provider=p["id"])) == p["open_n"]


def test_the_practice_files_give_what_the_guide_says(shop, app_db):
    """Somebody who follows the guide sees exactly the problems it promises."""
    folder = Path(demo.__file__).parents[1] / "frontend/public/practice"
    c = shop("preparer")
    source = {s["name"]: s["id"] for s in c.get("/api/sources").json()}
    for name, at in (("1 April sales system.csv", "Sales system"), ("2 April card file Bank A.csv", "Card file, Bank A"), ("3 April bank statement Bank A.csv", "Statement, Bank A")):
        send = dict(content=(folder / name).read_bytes(), headers={"Content-Type": "application/octet-stream", "X-File-Name": name.replace(" ", "%20")})
        assert c.post(f"/api/imports/preview?source={source[at]}", **send).json()["ready"], name
        got = c.post(f"/api/imports?source={source[at]}", **send)
        assert got.status_code == 201 and not got.json()["rows"]["rejected"], got.text
    run = c.post("/api/runs", json={"entity_id": next(x["id"] for x in c.get("/api/entities").json() if x["code"] == "SHOP"), "date_from": "2026-04-05", "date_to": "2026-04-07"}).json()
    b = c.get(f"/api/runs/{run['id']}/dashboard").json()["currencies"][0]
    problems = c.get(f"/api/runs/{run['id']}/open", params={"kind": "problems"}).json()
    print(b["sales"], b["deposits"], b["overcharge"], b["lost"], [(x["side"], x["class"], x["amount"], x["sentence"]) for x in problems], sep="\n")
    assert b["sales"]["n"] == 24 and b["overcharge"]["n"] == 1
    kinds = sorted((x["side"], x["class"]) for x in problems)
    assert kinds == [("pos", "unresolved variance"), ("pos", "unresolved variance"), ("provider", "unresolved variance"), ("settlement", "potential leakage")]


# ------------------------------------------------------------ all companies on one page: the sum of the companies' own dashboards
ADDED = ("total", "n", "matched", "waits", "waits_n", "open", "open_n", "lost", "lost_n", "later", "later_n", "loss", "loss_n")


def pages(c, **q):
    """The group, and beside it the own dashboard of every company in it."""
    g = c.get("/api/group", params=q).json()
    runs = {x["run"] for b in g["currencies"] for x in b["companies"]}
    return g, {r: {b["currency"]: b for b in c.get(f"/api/runs/{r}/dashboard", params={"channel": q["channel"]} if q.get("channel") else {}).json()["currencies"]} for r in runs}


def same(b, own):
    parts = [d[b["currency"]] for d in own.values() if b["currency"] in d]
    for side in ("sales", "deposits"):
        for k in ADDED:
            assert D(str(b[side][k])) == sum(D(str(p[side][k])) for p in parts), (b["currency"], side, k)
        x = b[side]
        assert D(x["matched"]) + D(x["waits"]) + D(x["open"]) == D(x["total"])
        assert D(x["later"]) + D(x["lost"]) + D(x["loss"]) <= D(x["open"]) or D(x["open"]) < 0
    for k, inside in (("lost", ("n", "amount")), ("fees", ("fee", "vat", "gross")), ("overcharge", ("n", "amount", "checked", "all")), ("not_checked", ("n", "amount"))):
        for f in inside:
            assert D(str(b[k][f])) == sum(D(str(p[k][f])) for p in parts), (k, f)
    assert D(b["not_checked"]["amount"]) == sum(D(x["amount"]) for x in b["not_checked"]["kinds"])
    return parts


def test_the_group_is_the_sum_of_its_companies(shop):
    g, own = pages(shop("auditor"))
    assert len(own) >= 2 and not g["without"] and len({b["currency"] for b in g["currencies"]}) == len(g["currencies"])
    for b in g["currencies"]:
        parts = same(b, own)
        for k in ("branches", "providers", "accounts"):
            assert len(b[k]) == len({x["id"] for x in b[k]}) == sum(len(p[k]) for p in parts)
            assert sum(D(x["total"]) for x in b[k]) == sum(D(x["total"]) for p in parts for x in p[k])
        assert len(b["channels"]) == len({x["id"] for p in parts for x in p["channels"]}) and sum(D(x["total"]) for x in b["channels"]) == D(b["sales"]["total"])
        assert sum(D(x["sales"]["total"]) for x in b["companies"]) == D(b["sales"]["total"])


def test_the_days_add_up_and_have_no_gap(shop):
    g, _ = pages(shop("auditor"))
    for b in g["currencies"]:
        d = b["days"]
        assert sum(D(x["sales"]) for x in d) == D(b["sales"]["total"]) == D(d[-1]["sales_so_far"])
        assert sum(D(x["arrived"]) for x in d) == D(b["deposits"]["matched"]) == D(d[-1]["arrived_so_far"])
        assert [x["day"] for x in d] == sorted({x["day"] for x in d})
        assert (date.fromisoformat(d[-1]["day"]) - date.fromisoformat(d[0]["day"])).days == len(d) - 1


def test_a_period_and_a_channel_narrow_every_figure(shop):
    c = shop("auditor")
    whole = c.get("/api/group").json()
    for p in whole["periods"]:
        g, own = pages(c, date_from=p["date_from"], date_to=p["date_to"])
        assert len(own) == p["companies"] and not g["mixed"] and len(g["without"]) == len({x["id"] for b in whole["currencies"] for x in b["companies"]}) - len(own)
        assert all((x["date_from"], x["date_to"]) == (p["date_from"], p["date_to"]) for b in g["currencies"] for x in b["companies"])
        for b in g["currencies"]:
            same(b, own)
    none = c.get("/api/group", params={"date_from": "2020-01-01", "date_to": "2020-01-31"}).json()
    assert none["currencies"] == [] and none["without"] and none["periods"]
    b = whole["currencies"][0]
    for x in b["channels"]:
        seen = next(y for y in c.get("/api/group", params={"channel": x["id"]}).json()["currencies"] if y["currency"] == b["currency"])
        assert D(seen["sales"]["total"]) == D(x["total"]) == sum(D(y["sales"]) for y in seen["days"]) and seen["channels"] == b["channels"]
        assert all(y["sales"]["n"] for y in seen["companies"])


def test_the_group_in_excel_equals_the_page(shop, tmp_path):
    c = shop("auditor")
    g, f = c.get("/api/group").json(), c.get("/api/group.xlsx")
    assert f.status_code == 200
    (tmp_path / "g.xlsx").write_bytes(f.content)
    book = load_workbook(tmp_path / "g.xlsx")
    assert book.sheetnames == ["Companies", "By day", "Channels", "Branches", "Providers", "Bank accounts"]
    head, *rows = book["Companies"].iter_rows(values_only=True)
    rows = [dict(zip(head, r)) for r in rows]
    for b in g["currencies"]:
        mine = [r for r in rows if r["Currency"] == b["currency"]]
        total, each = mine[-1], mine[:-1]
        assert total["Company"] == "All companies" and len(each) == len(b["companies"])
        for title, want in (("Sales by card", b["sales"]["total"]), ("Arrived in the bank", b["deposits"]["matched"]), ("May never arrive", b["lost"]["amount"]), ("Fees", b["fees"]["fee"]), ("Sales not checked here", b["not_checked"]["amount"])):
            assert D(str(total[title])) == D(want) == sum(D(str(r[title])) for r in each), title
    assert not any(cell.data_type == "f" for s in book for row in s.iter_rows() for cell in row)
    one = c.get("/api/group.xlsx", params={"channel": g["currencies"][0]["channels"][0]["id"]})
    (tmp_path / "c.xlsx").write_bytes(one.content)
    assert load_workbook(tmp_path / "c.xlsx").sheetnames == ["Companies", "By day", "Channels", "Branches"]
    assert c.get("/api/group.xlsx", params={"date_from": "2020-01-01", "date_to": "2020-01-31"}).status_code == 404


def test_another_organisation_sees_none_of_it(app_db, org, shop):
    g = reporting.group(app_db, org.auditor)
    assert not {x["company"] for b in g["currencies"] for x in b["branches"]} & {"Sample Coffee Shops", "Sample Fashion"} and all(not n["name"].startswith("Sample ") for n in g["without"])


def test_companies_without_a_run_are_named(app_db, org):
    g = reporting.group(app_db, org.auditor)
    assert g["without"] and not g["currencies"] and not g["periods"]
