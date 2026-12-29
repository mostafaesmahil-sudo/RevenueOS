"""A person's own workbook beside a run."""
import json
from decimal import Decimal as D
from urllib.parse import quote

from openpyxl import Workbook, load_workbook

from revenueos.api.app import create
from revenueos.reporting import compare
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import go, small


def mine(path):
    """Row 3 was left open although the money came, row 4 was closed by copying the amount, row 5 has a wrong amount, row 6 is not in the run."""
    wb = Workbook()
    wb.active.title = "Summary"
    wb.active.append(["Total", 460])
    ws = wb.create_sheet("Work")
    for r in (["Store", "RRN", "Sold", "Bank", "Left"], ["A", 700001, 100, 0, "=C2-D2"], ["A", "700003", 60, "=C3", 0], ["A", "700002", 210, 200, 10], ["A", "799999", 5, None, 5], ["A", None, 7, None, 7]):
        ws.append(r)
    wb.save(path)
    # Excel saves the answer of a formula beside it, openpyxl does not: the reader of the program gets the answers from a second copy
    return path


def test_my_workbook_beside_the_run(app_db, org, tmp_path, monkeypatch):
    small(app_db, org, tmp_path)
    r = go(app_db, org)
    f = mine(tmp_path / "mine.xlsx")
    read = compare.files.read
    monkeypatch.setattr(compare.files, "read", lambda p: ([(t, [(no, [60 if no == 3 and t == "Work" and i == 3 else x for i, x in enumerate(c)]) for no, c in rows]) for t, rows in read(p)[0]], []))
    got = compare.compare(app_db, org.auditor, r["id"], f)
    assert (got["sheet"], got["by"], got["use"]) == ("Work", "pos", {"reference": "RRN", "amount": "Sold", "found": "Bank"})
    by = {g["kind"]: [(x["reference"], x["rows"], x["yours"], x["ours"]) for x in g["lines"]] for g in got["groups"]}
    assert by == {"you_open": [("700001", [2], 100, 100)], "you_closed": [("700003", [3], 60, 60)], "amount": [("700002", [4], 210, 200)], "not_here": [("799999", [5], 5, None)]}
    assert (got["typed"], got["typed_amount"], got["typed_bad"], got["no_reference"]) == (1, 60, 1, 1)
    assert compare.write(app_db, org.auditor, r["id"], f, tmp_path / "out.xlsx").startswith("Compared")
    b = load_workbook(tmp_path / "out.xlsx")
    assert b.sheetnames == ["Compared", "Lines"] and b["Lines"].max_row == 5
    # other columns by hand
    got = compare.compare(app_db, org.auditor, r["id"], f, "Work", {"reference": "RRN", "amount": "Bank", "found": None})
    assert {g["kind"]: g["n"] for g in got["groups"]} == {"amount": 1, "same": 2, "not_here": 1}


def test_a_payment_number_is_a_reference_too(app_db, org, tmp_path):
    from revenueos.imports import service as imports
    from revenueos.tests.test_new_source import BANK, KIOSK, book
    pay = [f"20260302KIOSKPAY{k}BANK8800" for k in range(5)]
    f = book(tmp_path / "k.xlsx", Portal=[KIOSK, *([f"8000{k}", "2026-03-01", n, "2026-03-02", 100, 1, 0, 99] for k, n in enumerate(pay))], Blue=[BANK, *(["2026-03-02", f"TRANSFER {n}", None, 99, 1] for n in pay)])
    for sheet, kind in (("Portal", "provider"), ("Blue", "bank")):
        s = imports.add_source(app_db, org.preparer, org.entity, kind, sheet, number="1234567890" if kind == "bank" else "")
        imports.bring(app_db, org.preparer, s["id"], f, "k.xlsx", None, [sheet])
    r = go(app_db, org)
    g = book(tmp_path / "mine.xlsx", Sheet=[["Payment", "Net", "In the bank"], *([n, 99, 99 if k else None] for k, n in enumerate(pay))])
    got = compare.compare(app_db, org.auditor, r["id"], g)
    assert got["by"] == "batch" and got["use"]["found"] == "In the bank"
    assert {x["kind"]: (x["n"], x["yours"]) for x in got["groups"]} in ({"you_open": (1, D(99)), "same": (4, D(396))}, {"you_open_maybe": (1, D(99)), "same": (4, D(396))})


def test_the_page_asks_when_nothing_fits(app_db, org, tmp_path):
    small(app_db, org, tmp_path)
    r = go(app_db, org)
    c = signed_in(create(app_db), org.auditor)
    send = lambda body, run=r["id"], path="compare", **h: c.post(f"/api/{path}", params={"run": run}, content=body, headers={"Content-Type": "application/octet-stream", **h})
    got = send(b"a,b\nx,1\ny,2\n")
    assert got.status_code == 200 and got.json()["groups"] is None and got.json()["columns"] == ["a", "b"]
    good = b"ref,sum\n700001,100\n700002,200\n700003,60\n"
    assert [g["kind"] for g in send(good).json()["groups"]] == ["same"]
    assert send(good, path="compare.xlsx").status_code == 200 and send(good, run=str(org.entity)).status_code == 404
    assert send(b"a,b\nx,1\n", path="compare.xlsx").status_code == 422 and send(good, **{"X-Columns": quote(json.dumps({"reference": "no", "amount": "sum"}))}).status_code == 422
    assert send(good, **{"X-Columns": "[]"}).status_code == 422
