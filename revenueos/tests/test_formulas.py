"""The Excel file with formulas: it equals the run, and every formula gives the answer that is saved beside it."""
import os
from decimal import Decimal as D
from pathlib import Path

import pytest
from openpyxl import load_workbook

from revenueos.reporting import excel, formulas
from revenueos.tests.test_reports import of, shop  # noqa: F401
from revenueos.tests.test_runs import go, small


@pytest.mark.parametrize("company, long", [("Sample Coffee Shops", False), ("Sample Fashion", False), ("Sample Coffee Shops", True)])
def test_the_file_with_formulas_equals_the_run(shop, tmp_path, monkeypatch, company, long):
    monkeypatch.setattr(formulas, "LARGE", 10 if long else 10**6)
    c = shop("auditor")
    f = c.get(f"/api/runs/{of(c, company)['id']}/formulas.xlsx")
    assert f.status_code == 200, f.text
    path = Path(os.environ.get("KEEP_FORMULAS", tmp_path)) / f"{company}{' long' * long}.xlsx"
    path.write_bytes(f.content)
    saved, made = load_workbook(path, data_only=True), load_workbook(path)
    assert saved.sheetnames == ["Check", "Sales", "Card", "Deposits", "Bank"]
    rows = [x for x in saved["Check"].iter_rows(min_row=3, values_only=True) if x[1]]
    assert len(rows) >= 8 and all(x[4] == x[5] and x[6] == 0 and x[7] == "equal" for x in rows)
    n = sum(cell.data_type == "f" for s in made for row in s.iter_rows() for cell in row)
    assert n > 500 and made["Check"]["F3"].value.startswith("=SUMIFS(") and ("Card!A" if long else "MATCH(") in made["Sales"]["L2"].value
    for x in saved["Deposits"].iter_rows(min_row=2, values_only=True):
        assert x[4] is None or abs(D(str(x[4])) - D(str(x[5])) - D(str(x[6])) - D(str(x[8]))) < D("0.001")


def test_a_small_file_with_formulas_by_hand(app_db, org, tmp_path):
    small(app_db, org, tmp_path)
    r = go(app_db, org)
    assert formulas.write(app_db, org.auditor, r["id"], tmp_path / "a.xlsx").startswith("Reconciliation with formulas")
    assert formulas.write(app_db, org.auditor, org.entity, tmp_path / "b.xlsx") is None and not (tmp_path / "b.xlsx").exists()
    b = load_workbook(tmp_path / "a.xlsx", data_only=True)
    sales = [x for x in b["Sales"].iter_rows(min_row=2, values_only=True)]
    assert [(x[0], x[5], x[6], x[9] or None, x[10] if x[8] else None, x[11]) for x in sales] == [("700001", 100, "matched", 100, 0, 100), ("700002", 200, "matched", 200, 0, 200), ("700003", 60, "potential leakage", None, None, "not found")]
    d = next(b["Deposits"].iter_rows(min_row=2, values_only=True))
    assert d[4:10] == (300, 3, 0.45, "after fees", 296.55, 296.55) and d[13:15] == (296.55, 0)


def test_a_file_with_formulas_that_does_not_tie_is_refused(app_db, org, tmp_path, monkeypatch):
    small(app_db, org, tmp_path)
    r = go(app_db, org)
    monkeypatch.setattr(formulas, "PIECES", formulas.PIECES.replace("o.amount", "o.amount + 1"))
    with pytest.raises(excel.DoesNotTie):
        formulas.write(app_db, org.auditor, r["id"], tmp_path / "c.xlsx")
    assert not (tmp_path / "c.xlsx").exists()
    monkeypatch.undo()
    monkeypatch.setattr("revenueos.reporting.sheets.LAST_ROW", 3)
    with pytest.raises(formulas.TooLarge):
        formulas.write(app_db, org.auditor, r["id"], tmp_path / "d.xlsx")
