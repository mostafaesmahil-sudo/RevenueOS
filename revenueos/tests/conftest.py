"""Tests run on their own temporary PostgreSQL server, which is deleted afterwards. The installed server is never touched."""
import json, secrets, sys
from pathlib import Path
from types import SimpleNamespace

import psycopg, pytest
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from revenueos import local_server, setup
from revenueos.core import config
from revenueos.core.db import connect, work
from revenueos.identity.service import Person

PASSWORD = "correct horse battery"


def pytest_configure(config):
    config.addinivalue_line("markers", "speed: measures time, so it runs alone")


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    if not local_server.programs():
        pytest.skip("needs the PostgreSQL programs")
    with local_server.server(tmp_path_factory.mktemp("pg")) as s:
        yield s


@pytest.fixture(scope="session")
def urls(server):
    keep, config.FILE = config.FILE, server.home / "connection.json"
    try:
        setup.install(server.host, server.port, server.password)  # the same steps as the real setup
        return json.loads(config.FILE.read_text())
    finally:
        config.FILE = keep


@pytest.fixture(scope="session")
def owner(urls):
    e = connect(urls["owner"])
    yield e
    e.dispose()


@pytest.fixture(scope="session")
def app_db(urls):
    e = connect(urls["app"])
    yield e
    e.dispose()


@pytest.fixture
def org(urls, owner, app_db):
    """A new organisation with one person in each role, one entity, branch, provider, account and three sources."""
    return make_org(urls, owner, app_db)



def make_org(urls, owner, app_db):
    tag = secrets.token_hex(4)
    oid, uid = setup.first_admin(urls["owner"], f"Org {tag}", "SAR", f"admin@{tag}.test", "Admin", PASSWORD)
    o = SimpleNamespace(id=oid, tag=tag, admin=Person(uid, oid, "admin", "Admin", f"admin@{tag}.test"))
    with work(owner) as c:  # one password hash for all, to keep the tests quick
        h = c.execute(text("select password_hash from app_user where id = :u"), {"u": uid}).scalar()
        for role in ("preparer", "reviewer", "auditor"):
            u = str(c.execute(text("insert into app_user(email, name, password_hash) values (:e, :r, :h) returning id"), {"e": f"{role}@{tag}.test", "r": role, "h": h}).scalar())
            c.execute(text("insert into membership(org_id, user_id, role) values (:o, :u, :r)"), {"o": oid, "u": u, "r": role})
            setattr(o, role, Person(u, oid, role, role, f"{role}@{tag}.test"))
    with work(app_db, oid, uid) as c:
        one = lambda q, **k: str(c.execute(text(q), {"o": oid, **k}).scalar())
        o.entity = one("insert into legal_entity(org_id, code, name, country, currency) values (:o, 'E1', 'Entity', 'SA', 'SAR') returning id")
        o.branch = one("insert into branch(org_id, entity_id, code, name) values (:o, :e, 'B1', 'Branch') returning id", e=o.entity)
        o.provider = one("insert into provider(org_id, code, name, kind) values (:o, 'PR1', 'Provider', 'both') returning id")
        o.account = one("insert into bank_account(org_id, entity_id, bank_name, number, currency) values (:o, :e, 'Bank', '1001', 'SAR') returning id", e=o.entity)
        o.source = one("insert into data_source(org_id, kind, name, entity_id, currency) values (:o, 'pos', 'POS export', :e, 'SAR') returning id", e=o.entity)
        o.card = one("insert into data_source(org_id, kind, name, provider_id, entity_id, currency) values (:o, 'provider', 'Card file', :p, :e, 'SAR') returning id", p=o.provider, e=o.entity)
        o.bank = one("insert into data_source(org_id, kind, name, bank_account_id) values (:o, 'bank', 'Statement', :a) returning id", a=o.account)
    return o


@pytest.fixture
def two(urls, owner, app_db):
    return make_org(urls, owner, app_db), make_org(urls, owner, app_db)
