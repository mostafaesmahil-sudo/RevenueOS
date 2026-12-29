"""A backup is restored on a clean server, and every total is the same."""
import json

import psycopg, pytest
from sqlalchemy import text

from revenueos import backup, local_server, setup
from revenueos.core import config
from revenueos.core.db import connect, work
from revenueos.matching import service as matching
from revenueos.reporting import excel
from revenueos.tests.conftest import PASSWORD
from revenueos.tests.test_runs import go, small


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    with local_server.server(tmp_path_factory.mktemp("clean")) as s:
        yield s


def test_a_backup_is_restored_on_a_clean_server(app_db, urls, org, clean, tmp_path, monkeypatch):
    small(app_db, org, tmp_path)
    run = go(app_db, org)["id"]
    before = matching.report(app_db, org.auditor, run)
    f = tmp_path / "b.backup"
    took = backup.save(urls["owner"], f)
    assert took["tables"]["txn"]["rows"] >= 5 and took["tables"]["txn"]["sums"]["amount"]
    text_ = (tmp_path / "b.backup.json").read_text()
    assert PASSWORD not in text_ and "scrypt" not in text_
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.save(urls["owner"], f)

    monkeypatch.setattr(config, "FILE", tmp_path / "new" / "connection.json")
    with psycopg.connect(host=clean.host, port=clean.port, user="postgres", password=clean.password, dbname="postgres", autocommit=True) as a:  # a server in another country
        for x in ("timezone = 'Pacific/Auckland'", "datestyle = 'SQL, DMY'", "intervalstyle = 'iso_8601'", "bytea_output = 'escape'"):
            a.execute(f"alter system set {x}")
        a.execute("select pg_reload_conf()")
    damaged = tmp_path / "d.backup"
    damaged.write_bytes(f.read_bytes()[:-1] + b"x")
    (tmp_path / "d.backup.json").write_text(text_)
    with pytest.raises(backup.BackupError, match="damaged"):
        backup.restore_here(damaged, clean.host, clean.port, clean.password)
    assert not config.FILE.exists()

    backup.restore_here(f, clean.host, clean.port, clean.password)
    e = connect(config.url("app"))
    try:
        setup.check_role(e)  # the program's login is still the limited one
        assert matching.report(e, org.auditor, run) == before
        excel.write(e, org.auditor, run, tmp_path / "r.xlsx")  # it checks every total itself
        with work(e, org.id, org.preparer.user_id) as c:
            assert c.execute(text("select count(*) from txn")).scalar() == 7
        with work(e) as c:
            assert not c.execute(text("select count(*) from txn")).scalar()  # organisations are still kept apart
        again = matching.run(e, org.preparer, org.entity, before["date_from"], before["date_to"])
        assert matching.report(e, org.auditor, again["id"])["result_print"] == before["result_print"]  # and the same work gives the same answer
    finally:
        e.dispose()
    with pytest.raises(backup.BackupError, match="already has"):
        backup.restore_here(f, clean.host, clean.port, clean.password)
    monkeypatch.setattr(config, "FILE", tmp_path / "other.json")
    with pytest.raises(RuntimeError, match="already exists"):  # an existing database is never replaced
        backup.restore_here(f, clean.host, clean.port, clean.password)


def test_a_difference_after_the_restore_is_reported(app_db, urls, org, tmp_path, tmp_path_factory):
    folder = tmp_path_factory.mktemp
    f = tmp_path / "x.backup"
    backup.save(urls["owner"], f)
    n = json.loads((tmp_path / "x.backup.json").read_text())
    right = json.dumps(n)
    n["tables"]["txn"]["rows"] += 1
    (tmp_path / "x.backup.json").write_text(json.dumps(n))
    with local_server.server(folder("s")) as s:
        with pytest.raises(backup.BackupError, match="different in: txn"):
            backup.restore(f, s.host, s.port, s.password)
        (tmp_path / "x.backup.json").write_text(right)
        backup.restore(f, s.host, s.port, s.password)  # the failed try left nothing in the way
