"""The protections must hold in the database itself, whatever the program does."""
import hashlib, json

import psycopg, pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from revenueos import setup
from revenueos.audit import tables as _a  # noqa: F401  (loads the table definitions)
from revenueos.books import tables as _b  # noqa: F401
from revenueos.core.db import UnsafeRole, check_role, connect, metadata, work
from revenueos.core.money import CURRENCIES
from revenueos.identity import tables as _i  # noqa: F401
from revenueos.exceptions import tables as _e  # noqa: F401
from revenueos.fees import tables as _f  # noqa: F401
from revenueos.ledger import tables as _l  # noqa: F401
from revenueos.matching import tables as _m  # noqa: F401
from revenueos.reference import tables as _r  # noqa: F401
from revenueos.systems import tables as _s  # noqa: F401

SHA = lambda s: hashlib.sha256(s.encode()).hexdigest()


def batch(c, o, name="f1", source=None):
    return c.execute(text("insert into import_batch(org_id, source_id, file_name, file_size, sha256, created_by) values (:o, :s, :n, 10, :h, :u) returning id"), {"o": o.id, "s": source or o.source, "n": name, "h": SHA(name), "u": o.preparer.user_id}).scalar()


def row(c, o, b, n=2, cells='{"Amount": "10.00"}', quality="accepted", reasons="{}"):
    return c.execute(text("insert into source_row(org_id, batch_id, row_no, cells, quality, reasons) values (:o, :b, :n, cast(:c as jsonb), :q, :r) returning id"), {"o": o.id, "b": b, "n": n, "c": cells, "q": quality, "r": reasons}).scalar()


def txn(c, o, src, **k):
    v = {"side": "pos", "kind": "sale", "txn_date": "2026-03-02", "currency": "SAR", "places": 2, "amount": "10.00", "reference": "700001", "branch_id": o.branch, "created_by": o.preparer.user_id, "org_id": o.id, **k}
    i = c.execute(text(f"insert into txn({', '.join(v)}) values ({', '.join(':' + x for x in v)}) returning id"), v).scalar()
    if src:
        c.execute(text("insert into txn_source(org_id, txn_id, source_row_id) values (:o, :t, :s)"), {"o": o.id, "t": i, "s": src})
    return i


def me(o, app_db, role="preparer"):
    return work(app_db, o.id, getattr(o, role).user_id)


def refused(app_db, o, sql, /, **k):
    with pytest.raises(DBAPIError):
        with me(o, app_db) as c:
            c.execute(text(sql), k)


# ------------------------------------------------------------ structure
def test_code_and_database_agree(owner):
    i = inspect(owner)
    assert set(i.get_table_names()) - {"alembic_version"} == set(metadata.tables)
    for name, t in metadata.tables.items():
        have = {c["name"]: c for c in i.get_columns(name)}
        assert set(have) == set(t.c.keys()), name
        for c in t.c:
            assert have[c.name]["nullable"] == c.nullable, (name, c.name)
            assert have[c.name]["type"]._type_affinity is c.type._type_affinity, (name, c.name)
        assert set(i.get_pk_constraint(name)["constrained_columns"]) == {c.name for c in t.primary_key}, name
    with owner.connect() as c:
        assert dict(c.execute(text("select code, places from currency")).all()) == CURRENCIES


def test_builds_reverses_and_builds_again(server, urls):
    with psycopg.connect(host=server.host, port=server.port, user="postgres", password=server.password, dbname="postgres", autocommit=True) as a:
        a.execute("create database again owner revenueos_owner")
    url = f"postgresql+psycopg://postgres:{server.password}@{server.host}:{server.port}/again"
    e = connect(url)
    left = lambda: e.connect().execute(text("select (select count(*) from pg_tables where schemaname='public' and tablename <> 'alembic_version') + (select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace where nspname = 'public')")).scalar()
    setup.upgrade(url)
    built = left()
    setup.downgrade(url)
    assert built > 30 and left() == 0
    setup.upgrade(url)
    assert left() == built
    ask = lambda: e.connect().execute(text("select u.active, m.active from app_user u join membership m on m.user_id = u.id")).one()
    with e.begin() as c:  # a person who was stopped cannot come back through an older program
        c.execute(text("with o as (insert into organization(name, reporting_currency) values ('Invented', 'SAR') returning id), u as (insert into app_user(email, name, password_hash) values ('a@example.test', 'A', 'x') returning id) insert into membership(org_id, user_id, role, active) select o.id, u.id, 'admin', false from o, u"))
    setup.downgrade(url, "0005")
    with e.connect() as c:
        assert c.execute(text("select active from app_user")).scalar() is False
    setup.upgrade(url)
    assert tuple(ask()) == (True, False)
    e.dispose()


def test_setup_never_touches_an_existing_database(server, urls):
    with pytest.raises(RuntimeError, match="already exists"):
        setup.create(server.host, server.port, server.password)


def test_every_table_is_protected(owner):
    with owner.connect() as c:
        open_ = {r[0] for r in c.execute(text("select relname from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r' and not relrowsecurity"))}
        links = c.execute(text("""select conrelid::regclass::text, confrelid::regclass::text from pg_constraint where contype = 'f'
            and exists (select 1 from pg_attribute where attrelid = conrelid and attname = 'org_id') and exists (select 1 from pg_attribute where attrelid = confrelid and attname = 'org_id')
            and not (select attnum from pg_attribute where attrelid = conrelid and attname = 'org_id') = any(conkey)""")).all()
    assert open_ == {"currency", "alembic_version"}
    assert links == []  # every link between two protected tables names the organisation


# ------------------------------------------------------------ organisations are separate
def test_one_organisation_cannot_see_or_reach_another(app_db, two):
    a, b = two
    with me(b, app_db) as c:
        s = row(c, b, batch(c, b))
        t = txn(c, b, s)
    seen = {}
    with me(a, app_db) as c:
        for name, tab in metadata.tables.items():
            if "org_id" in tab.c and name != "user_session":
                seen[name] = {str(r[0]) for r in c.execute(text(f"select distinct org_id from {name}"))}
        assert [str(r[0]) for r in c.execute(text("select id from organization"))] == [a.id]
        assert {r[0].split("@")[1] for r in c.execute(text("select email from app_user"))} == {f"{a.tag}.test"}
        assert c.execute(text("update branch set name = 'x' where id = :i"), {"i": b.branch}).rowcount == 0
        assert c.execute(text("select count(*) from txn where id = :i"), {"i": t}).scalar() == 0
    assert all(v <= {a.id} for v in seen.values()), seen
    refused(app_db, a, "select org_id from user_session")  # nobody can list who is working
    refused(app_db, a, "insert into provider(org_id, code, name, kind) values (:o, 'z', 'z', 'both')", o=b.id)           # write into it
    refused(app_db, a, "insert into branch(org_id, entity_id, code, name) values (:o, :e, 'z', 'z')", o=a.id, e=b.entity)  # point into it
    with pytest.raises(DBAPIError):
        with me(a, app_db) as c:
            txn(c, a, s)


def test_without_an_organisation_nothing_is_visible(app_db, org):
    with work(app_db) as c:
        assert all(c.execute(text(f"select count(*) from {n}")).scalar() == 0 for n, t in metadata.tables.items() if n not in ("currency", "app_user"))
        assert c.execute(text("select count(id) from app_user")).scalar() == 0
    with app_db.connect() as c:  # the setting of the last piece of work is gone
        assert c.execute(text("select count(*) from branch")).scalar() == 0


def test_the_program_refuses_a_powerful_login(app_db, owner, server):
    check_role(app_db)
    with pytest.raises(UnsafeRole):
        check_role(owner)
    e = connect(f"postgresql+psycopg://postgres:{server.password}@{server.host}:{server.port}/revenueos")
    with pytest.raises(UnsafeRole):
        check_role(e)
    e.dispose()


# ------------------------------------------------------------ history cannot change
@pytest.mark.parametrize("table", ["source_row", "txn", "txn_component", "txn_source", "audit_log", "import_mapping"])
def test_history_is_permanent(app_db, owner, org, table):
    with me(org, app_db) as c:
        t = txn(c, org, row(c, org, batch(c, org)))
        c.execute(text("insert into txn_component values (:o, :t, 'fee', 'SAR', 2, 0.10)"), {"o": org.id, "t": t})
        c.execute(text("insert into import_mapping(org_id, source_id, signature, version, mapping, created_by) values (:o, :s, 'x', 1, '{}', :u)"), {"o": org.id, "s": org.source, "u": org.preparer.user_id})
    for sql in (f"update {table} set org_id = org_id", f"delete from {table}", f"truncate {table} cascade"):
        refused(app_db, org, sql)
        with pytest.raises(DBAPIError):  # not even the owner, by mistake
            with owner.begin() as c:
                c.execute(text(sql))
    with me(org, app_db) as c:
        assert c.execute(text(f"select count(*) from {table}")).scalar() >= 1


def test_the_program_cannot_write_the_audit_itself(app_db, org):
    refused(app_db, org, "insert into audit_log(action, record, record_id) values ('x', 'x', 'x')")
    refused(app_db, org, "alter table audit_log disable trigger all")
    refused(app_db, org, "select password_hash from app_user")


def test_every_change_is_recorded_with_the_person(app_db, org):
    with me(org, app_db, "admin") as c:
        c.execute(text("update branch set name = 'New name' where id = :i"), {"i": org.branch})
        c.execute(text("update branch set name = 'New name' where id = :i"), {"i": org.branch})  # no change, no record
    with me(org, app_db, "auditor") as c:
        l = c.execute(text("select * from audit_log where record = 'branch' order by id")).mappings().all()
        everything = json.dumps([[r["before"], r["after"]] for r in c.execute(text("select before, after from audit_log")).mappings()])
    assert [x["action"] for x in l] == ["insert", "update"] and str(l[1]["user_id"]) == org.admin.user_id
    assert (l[1]["before"]["name"], l[1]["after"]["name"]) == ("Branch", "New name")
    assert "scrypt" not in everything and "password_hash" not in everything


def test_failed_work_leaves_nothing(app_db, org):
    with pytest.raises(ZeroDivisionError):
        with me(org, app_db) as c:
            row(c, org, batch(c, org))
            1 / 0
    with me(org, app_db) as c:
        assert c.execute(text("select (select count(*) from import_batch) + (select count(*) from source_row) + (select count(*) from audit_log where record = 'import_batch')")).scalar() == 0


# ------------------------------------------------------------ files and transactions
def test_the_same_file_is_refused(app_db, org):
    with me(org, app_db) as c:
        b = batch(c, org, "same")
    with pytest.raises(IntegrityError):
        with me(org, app_db) as c:
            batch(c, org, "same")
    with me(org, app_db) as c:
        c.execute(text("update import_batch set status = 'failed' where id = :b"), {"b": b})
        batch(c, org, "same")  # a failed import may be tried again


def test_an_import_closes_only_when_every_row_is_stored(app_db, org):
    with me(org, app_db) as c:
        b = batch(c, org)
        s = row(c, org, b, 2)
        row(c, org, b, 3, quality="rejected", reasons="{date}")
    good = '{"SAR": {"read": "15.00", "accepted": "10.00", "rejected": "5.00", "ignored": "0"}}'
    close = "update import_batch set status = 'finished', finished_at = now(), rows_read = :r, rows_rejected = :x, totals = cast(:t as jsonb) where id = :b"
    refused(app_db, org, close, r=2, x=1, b=b, t=good)  # an accepted row without its transaction
    with me(org, app_db) as c:
        txn(c, org, s)
    refused(app_db, org, close, r=2, x=1, b=b, t=good.replace("10.00", "10.01"))
    refused(app_db, org, close, r=2, x=1, b=b, t=good.replace("15.00", "15.01"))
    refused(app_db, org, close, r=2, x=1, b=b, t="{}")
    refused(app_db, org, close, r=3, x=1, b=b, t=good)
    refused(app_db, org, close, r=2, x=0, b=b, t=good)
    with me(org, app_db) as c:
        c.execute(text(close), {"r": 2, "x": 1, "b": b, "t": good})
    refused(app_db, org, close, r=2, x=1, b=b, t=good)  # closed for good
    with pytest.raises(DBAPIError, match="closed"):
        with me(org, app_db) as c:
            row(c, org, b, 4)


def test_a_rejected_row_needs_a_reason(app_db, org):
    with pytest.raises(IntegrityError):
        with me(org, app_db) as c:
            row(c, org, batch(c, org), quality="rejected")


@pytest.mark.parametrize("bad", [dict(amount="10.005"), dict(currency="JPY", places=0, amount="10.5"), dict(currency="SAR", places=3, amount="10.005"), dict(amount="0"), dict(amount="-5.00"), dict(kind="refund"), dict(currency="ZZZ"), dict(side="x"), dict(version=2)])
def test_impossible_transactions_are_refused(app_db, org, bad):
    with pytest.raises(DBAPIError):
        with me(org, app_db) as c:
            txn(c, org, row(c, org, batch(c, org)), **bad)


def test_a_transaction_needs_its_original_row(app_db, org):
    with pytest.raises(DBAPIError, match="no original row"):
        with me(org, app_db) as c:
            txn(c, org, None)


def test_a_correction_is_a_new_version(app_db, org):
    with me(org, app_db) as c:
        s = row(c, org, batch(c, org))
        one = txn(c, org, s, currency="KWD", places=3, amount="10.005")
        two = txn(c, org, s, version=2, replaces_id=one, reason="Wrong currency column")
        assert c.execute(text("select count(*) from txn")).scalar() == 2
    for bad in (dict(version=2, replaces_id=one, reason="again"), dict(version=3, replaces_id=two), dict(version=5, replaces_id=two, reason="jump")):
        with pytest.raises(DBAPIError):
            with me(org, app_db) as c:
                txn(c, org, s, **bad)


def test_a_fee_has_the_currency_of_its_sale(app_db, org):
    with me(org, app_db) as c:
        t = txn(c, org, row(c, org, batch(c, org)))
    refused(app_db, org, "insert into txn_component values (:o, :t, 'fee', 'USD', 2, 0.10)", o=org.id, t=t)
    refused(app_db, org, "insert into txn_component values (:o, :t, 'fee_and_vat', 'SAR', 2, 0.10)", o=org.id, t=t)
