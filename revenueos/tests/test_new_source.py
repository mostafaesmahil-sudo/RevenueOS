"""Files that no source knows yet, and one workbook that holds several files."""
import json
from urllib.parse import quote

import pytest
from openpyxl import Workbook

from revenueos.api.app import create
from revenueos.imports import check as ch, service as imports
from revenueos.reference import service as reference
from revenueos.tests.test_access import signed_in
from revenueos.tests.test_runs import go

TILL = ["DOB", "Store", "Tender", "Amount", "Reference"]
KIOSK = ["transaction_number", "transaction_date", "payment_bank_reference", "payment_transfer_date", "amount", "merchant_fee", "vat_amount", "net_amount"]
BANK = ["Date", "Description", "Debit", "Credit", "Balance"]


def book(path, **sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name.replace("_", " "))
        for r in rows:
            ws.append(r)
    wb.save(path)
    return path


@pytest.fixture
def whole(tmp_path):
    n = range(1, 7)
    pay = lambda i: f"20260302KIOSKPAY{i % 2}BANK8800"
    net = {k: sum(9900 + i * 99 for i in n if i % 2 == k) / 100 for k in (0, 1)}
    return book(tmp_path / "Month till March.xlsx",
                Till_sales=[TILL, *(["2026-03-01", "Shop 1", "Card", 100 + i, f"70000{i}"] for i in n)],
                Kiosk_portal=[KIOSK, *([f"70000{i}", "2026-03-01", pay(i), "2026-03-02", 100 + i, 1 + i / 100, 0, 99 + i * .99] for i in n)],
                Blue_Bank=[["Account number", "0099887766554"], [], BANK, *(["2026-03-02", f"TRANSFER {pay(k)}", None, net[k], 1000] for k in (0, 1))],
                Notes=[["Look at the till sales"]])


def test_one_workbook_with_three_files(app_db, org, whole):
    p = org.preparer
    got = imports.recognise(app_db, p, whole, whole.name)
    assert got["parts"] == [["Till sales"], ["Kiosk portal"], ["Blue Bank"]] and not got["sure"]
    want = {"Till sales": ("pos", "Till sales", ""), "Kiosk portal": ("provider", "Kiosk portal", ""), "Blue Bank": ("bank", "Blue Bank", "0099887766554")}
    for sheets in got["parts"]:
        new = imports.recognise(app_db, p, whole, whole.name, sheets)["new"]
        assert (new["kind"], new["name"], new["number"]) == want[sheets[0]]
        s = imports.add_source(app_db, p, org.entity, new["kind"], new["name"], number=new["number"])
        assert imports.preview(app_db, p, s["id"], whole, None, sheets)["ready"]
        done = imports.bring(app_db, p, s["id"], whole, whole.name, None, sheets)
        assert done["rows"]["accepted"] == (2 if new["kind"] == "bank" else 6), done
        with pytest.raises(ch.Refused, match="already imported"):
            imports.bring(app_db, p, s["id"], whole, whole.name, None, sheets)
        again = imports.recognise(app_db, p, whole, whole.name, sheets)  # known from now on
        assert again["sources"][0]["source"] == s["id"]
    t = go(app_db, org)["totals"]["SAR"]
    assert t["pos"]["matched"]["count"] == 6 and t["bank"]["total"]["count"] == 2 and set(t["settlement"]) <= {"total", "matched", "suggested"}


def test_a_source_is_added_once_and_only_by_its_role(app_db, org, tmp_path):
    p = org.preparer
    a, b = (imports.add_source(app_db, p, org.entity, "provider", n) for n in ("Kiosk One", "kiosk one"))
    assert a["provider_id"] == b["provider_id"] and a["id"] != b["id"]
    with pytest.raises(ch.Refused, match="number of the bank"):
        imports.add_source(app_db, p, org.entity, "bank", "Blue")
    with pytest.raises(ch.Refused, match="company"):
        imports.add_source(app_db, p, "00000000-0000-4000-8000-000000000000", "pos", "Till")
    site = create(app_db)
    body = {"entity_id": str(org.entity), "kind": "pos", "name": "New till"}
    assert signed_in(site, org.auditor).post("/api/imports/source", json=body).status_code == 403
    c = signed_in(site, p)
    assert c.post("/api/imports/source", json=body).status_code == 201 and c.post("/api/imports/source", json=body).status_code in (409, 422)
    assert any(s["name"] == "New till" for s in reference.items(app_db, p, "sources"))


def test_the_sheets_that_are_asked_for(app_db, org, whole):
    c = signed_in(create(app_db), org.preparer)
    ask = lambda sheets: c.post("/api/imports/recognise", content=whole.read_bytes(), headers={"Content-Type": "application/octet-stream", "X-File-Name": "a.xlsx", "X-Sheets": quote(sheets)})
    assert ask(json.dumps(["Blue Bank"])).json()["new"]["kind"] == "bank"
    assert ask(json.dumps(["Not there"])).status_code == 422 and ask("{}").status_code == 422 and ask("[").status_code == 422
