"""Files going into the database: complete or not at all, and never twice."""
import csv, hashlib, json, shutil, threading, time
from decimal import Decimal as D
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from revenueos.api.app import create
from revenueos.core.db import work
from revenueos.identity.permissions import Refused as NotAllowed
from revenueos.imports import check as ch, service
from revenueos.tests.test_access import signed_in

HEAD = ["Date", "Amount", "Reference", "Branch"]
SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def make(path, body, head=HEAD):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([head, *body])
    return path


def sales(n, start=0):
    return [["2026-03-02", f"{10 + i % 90}.25", 700000000000 + i, "Branch"] for i in range(start, start + n)]


def stored(app_db, o):
    with work(app_db, o.id, o.preparer.user_id) as c:
        return tuple(c.execute(text("select (select count(*) from import_batch), (select count(*) from source_row), (select count(*) from txn), (select coalesce(sum(amount), 0) from txn)")).one())


def bring(app_db, o, path, source=None, mapping=None, name=None):
    return service.bring(app_db, o.preparer, source or o.source, path, name or Path(path).name, mapping)


def test_a_file_with_problems(app_db, org, tmp_path):
    f = make(tmp_path / "a.csv", sales(20) + [["??", "500", "700000009991", "Branch"], ["2026-03-02", "0", "700000009992", "Branch"], ["2026-03-02", "7.00", "700000009993", "Unknown shop"]])
    r = bring(app_db, org, f)
    assert (r["rows"]["read"], r["rows"]["accepted"], r["rows"]["rejected"]) == (23, 21, 2)
    assert r["totals"]["SAR"]["rejected"] == "500.00" and r["notes"]["not_in_lists"]["branch"]["most"] == [("Unknown shop", 1)]
    again = service.report(app_db, org.auditor, r["id"])  # the stored report says the same
    assert again["totals"] == r["totals"] and again["reasons"] == r["reasons"] and (again["rows_read"], again["rows_rejected"]) == (23, 2)
    bad = service.rows(app_db, org.auditor, r["id"], "rejected")
    assert [(x["row"], x["reasons"]) for x in bad] == [(22, ["The date could not be read"]), (23, ["The amount is zero"])] and bad[0]["cells"]["Amount"] == "500"
    with work(app_db, org.id, org.preparer.user_id) as c:
        t = c.execute(text("select t.amount, t.branch_id, t.entity_id, s.row_no, s.cells->>2 from txn t join txn_source l on l.txn_id = t.id join source_row s on s.id = l.source_row_id order by s.row_no limit 1")).one()
    assert (t[0], str(t[1]), str(t[2]), t[3], t[4]) == (D("10.25"), org.branch, org.entity, 2, "700000000000")


def test_the_same_file_under_another_name(app_db, org, tmp_path):
    bring(app_db, org, make(tmp_path / "a.csv", sales(5)))
    before = stored(app_db, org)
    shutil.copy(tmp_path / "a.csv", tmp_path / "b.csv")
    with pytest.raises(ch.Refused, match='already imported on .* as "a.csv"'):
        bring(app_db, org, tmp_path / "b.csv")
    assert stored(app_db, org) == before
    with work(app_db, org.id, org.auditor.user_id) as c:
        assert c.execute(text("select after->>'file' from audit_log where action = 'import_refused'")).scalars().all() == ["b.csv"]


def test_overlapping_files_count_each_row_once(app_db, org, tmp_path):
    bring(app_db, org, make(tmp_path / "1.csv", sales(10)))
    twice = sales(1, 50) * 2  # two identical rows in one file are both kept, with a warning
    r = bring(app_db, org, make(tmp_path / "2.csv", sales(20) + twice + [["2026-03-02", "10.25", "", "Branch"]]))
    assert r["rows"] == {"read": 23, "accepted": 13, "warned": 3, "rejected": 0, "ignored": 10, "blank": 0}
    r = bring(app_db, org, make(tmp_path / "3.csv", twice + sales(1, 50) + [["2026-03-02", "10.25", "", "Branch"]]))
    assert (r["rows"]["ignored"], r["rows"]["accepted"]) == (2, 2)  # the third copy is new; a row with no proof is kept and marked
    assert any(x["code"] == "maybe_repeated" for x in r["reasons"])
    assert stored(app_db, org)[2] == 25


def test_two_people_import_at_once(app_db, org, tmp_path):
    a, b, out = make(tmp_path / "1.csv", sales(300)), make(tmp_path / "2.csv", sales(400)), []
    jobs = [threading.Thread(target=lambda p=p: out.append(bring(app_db, org, p))) for p in (a, b)]
    [j.start() for j in jobs], [j.join() for j in jobs]
    assert len(out) == 2 and stored(app_db, org)[2] == 400


def test_a_file_stopped_half_way_leaves_nothing(app_db, org, tmp_path, monkeypatch):
    f, real, n = make(tmp_path / "a.csv", sales(500)), service._line, []

    def breaks(x):
        n.append(1)
        if len(n) == 300:
            raise ConnectionError("cable out")
        return real(x)
    monkeypatch.setattr(service, "_line", breaks)
    with pytest.raises(Exception):
        bring(app_db, org, f)
    assert stored(app_db, org) == (0, 0, 0, 0)
    monkeypatch.setattr(service, "_line", real)
    assert bring(app_db, org, f)["rows"]["accepted"] == 500  # and it can simply be tried again


def test_the_program_is_closed_before_the_end(app_db, org, tmp_path, monkeypatch):
    real, seen = service.json.dumps, []

    def closed(x, **k):  # the last step writes the totals, after every row was sent
        if isinstance(x, dict) and "SAR" in x:
            seen.append(1)
            raise KeyboardInterrupt
        return real(x, **k)
    monkeypatch.setattr(service.json, "dumps", closed)
    with pytest.raises(KeyboardInterrupt):
        bring(app_db, org, make(tmp_path / "a.csv", sales(50)))
    assert seen and stored(app_db, org) == (0, 0, 0, 0)


def test_a_wrong_total_cannot_be_saved(app_db, org, tmp_path, monkeypatch):
    real = ch.totals
    monkeypatch.setattr(ch, "totals", lambda d: {k: {**v, "accepted": str(D(v["accepted"]) + 1), "read": str(D(v["read"]) + 1)} for k, v in real(d).items()})
    with pytest.raises(Exception, match="amounts stored do not equal"):
        bring(app_db, org, make(tmp_path / "a.csv", sales(5)))
    assert stored(app_db, org)[0] == 0


def test_card_numbers_are_never_stored(app_db, org, tmp_path):
    pan = "4111111111111111"
    with pytest.raises(ch.Refused, match="Nothing was stored"):
        bring(app_db, org, make(tmp_path / "a.csv", [["2026-03-02", 5, "1", "B", pan]], [*HEAD, "Card Number"]))
    with work(app_db, org.id, org.auditor.user_id) as c:
        assert pan not in json.dumps(c.execute(text("select after from audit_log")).scalars().all(), default=str)
    assert stored(app_db, org)[1] == 0


def test_column_choices_are_remembered_in_versions(app_db, org, tmp_path):
    head, row = ["When", "Amount", "Reference", "Shop"], ["2026-03-02", "5.00", "700001", "Branch"]
    f = make(tmp_path / "a.csv", [row], head)
    p = service.preview(app_db, org.preparer, org.source, f)
    assert not p["ready"] and "date" in p["problem"] and p["columns"] == head
    m = {"columns": {"date": "When", "amount": "Amount", "reference": "Reference", "branch": "Shop"}}
    assert service.preview(app_db, org.preparer, org.source, f, m)["ready"] and stored(app_db, org)[0] == 0
    bring(app_db, org, f, mapping=m)
    r = service.preview(app_db, org.preparer, org.source, make(tmp_path / "b.csv", [["2026-03-03", "6.00", "700002", "Branch"]], head))
    assert r["ready"] and r["remembered"]
    bring(app_db, org, tmp_path / "b.csv", mapping={**m, "day_first": True})
    with work(app_db, org.id, org.preparer.user_id) as c:
        assert c.execute(text("select version from import_mapping order by version")).scalars().all() == [1, 2]


def test_only_the_preparer_imports(app_db, org, two, tmp_path):
    f = make(tmp_path / "a.csv", sales(2))
    for who in (org.admin, org.reviewer, org.auditor):
        with pytest.raises(NotAllowed):
            service.bring(app_db, who, org.source, f, "a.csv")
    with pytest.raises(ch.Refused, match="not found"):  # the source of another organisation
        bring(app_db, org, f, two[0].source)
    r = bring(app_db, org, f)
    assert service.report(app_db, two[0].admin, r["id"]) is None and service.rows(app_db, two[0].admin, r["id"], "accepted") == [] and service.listing(app_db, two[0].admin) == []


def test_all_samples_through_the_website(app_db, org):
    site = create(app_db)
    c = signed_in(site, org.preparer)
    source = {"1": org.source, "2": org.card, "3": org.bank}
    want = 0
    for f in sorted(SAMPLES.glob("*_*.*")):
        data, url, h = f.read_bytes(), f"?source={source[f.name[0]]}", {"Content-Type": "application/octet-stream", "X-File-Name": quote(f"C:\\x\\ملف {f.name}")}
        p = c.post("/api/imports/preview" + url, content=data, headers=h).json()
        r = c.post("/api/imports" + url, content=data, headers=h)
        assert r.status_code == 201, r.text
        r = r.json()
        assert p["ready"] and (p["rows"], p["totals"]) == (r["rows"], r["totals"]) and r["file"] == f"ملف {f.name}"
        got = c.get(f"/api/imports/{r['id']}").json()
        assert got["sha256"] == hashlib.sha256(data).hexdigest() and got["totals"] == r["totals"]
        assert c.post("/api/imports" + url, content=data, headers=h).status_code == 422
        want += r["rows"]["accepted"]
    assert len(c.get("/api/imports").json()) == 7 and stored(app_db, org)[2] == want > 5000
    assert c.post(f"/api/imports?source={org.source}", content=b"PK\x03\x04half", headers=h).status_code == 422
    assert c.post(f"/api/imports?source={org.source}", content=data, headers={**h, "Content-Type": "text/plain"}).status_code == 415
    assert signed_in(site, org.auditor).post(f"/api/imports?source={org.source}", content=data, headers=h).status_code == 403
    assert TestClient(site).post(f"/api/imports?source={org.source}", content=data, headers=h).status_code == 401
    assert not list(Path(__import__("tempfile").gettempdir()).glob("revenueos-upload-*"))


@pytest.mark.speed
def test_one_hundred_thousand_sales(app_db, org, tmp_path):
    """All checks and protections switched on. The time is printed, not promised."""
    n = 100_000
    f = make(tmp_path / "big.csv", sales(n) + [["bad", "1.00", "1", ""]])
    t = time.perf_counter()
    r = bring(app_db, org, f)
    took = time.perf_counter() - t
    want = sum(D(10 + i % 90) + D("0.25") for i in range(n))
    assert (r["rows"]["accepted"], r["rows"]["rejected"], D(r["totals"]["SAR"]["accepted"])) == (n, 1, want) and stored(app_db, org)[2:] == (n, want)
    print(f"\n100,000 sales read, checked and stored in {took:.1f} s")
    assert took < 90
