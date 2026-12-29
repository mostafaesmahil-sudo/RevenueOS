"""Makes the database, its two logins and its structure. Safe to run again: it changes only what is missing."""
import secrets
from contextlib import contextmanager
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.engine import URL

from .core import config
from .core.db import check_role, connect, work
from .identity.service import good_password, hash_password

NAME = "revenueos"


def alembic(url):
    c = Config()
    c.set_main_option("script_location", str(Path(__file__).parent / "migrations").replace("%", "%%"))
    c.attributes["url"] = url
    return c


def upgrade(url, to="head"):
    command.upgrade(alembic(url), to)


def downgrade(url, to="base"):
    command.downgrade(alembic(url), to)


def create(host, port, password, user="postgres", name=NAME):
    """password: of the server's own administrator. It is used here once and never stored.
    The two new logins get long random passwords. Returns the addresses for the program."""
    urls, admin = {}, dict(host=host, port=port, user=user, password=password, connect_timeout=8)
    with psycopg.connect(dbname="postgres", autocommit=True, **admin) as c:
        if c.execute("select 1 from pg_database where datname = %s", [name]).fetchone():
            raise RuntimeError(f"A database named {name} already exists on this server. Nothing was changed.")
        roles = {"owner": f"{NAME}_owner", "app": f"{NAME}_app"}
        there = [r for r in roles.values() if c.execute("select 1 from pg_roles where rolname = %s", [r]).fetchone()]
        if there:
            raise RuntimeError(f"The login {there[0]} already exists on this server. Nothing was changed.")
        made = []
        try:
            for k, r in roles.items():
                secret = secrets.token_urlsafe(32)
                c.execute(sql.SQL("create role {} login nosuperuser nocreatedb nocreaterole nobypassrls password {}").format(sql.Identifier(r), sql.Literal(secret)))
                made.append(r)
                urls[k] = URL.create("postgresql+psycopg", r, secret, host, port, name).render_as_string(hide_password=False)
            c.execute(sql.SQL("create database {} owner {} encoding 'UTF8' template template0").format(sql.Identifier(name), sql.Identifier(roles["owner"])))
        except psycopg.Error:
            for r in made:  # leave the server as it was, so the setup can be tried again
                c.execute(sql.SQL("drop role {}").format(sql.Identifier(r)))
            raise
        c.execute(sql.SQL("revoke all on database {} from public").format(sql.Identifier(name)))
        c.execute(sql.SQL("grant connect, temporary on database {} to {}").format(sql.Identifier(name), sql.Identifier(roles["app"])))
    with or_nothing(host, port, password, user, name), psycopg.connect(dbname=name, autocommit=True, **admin) as c:
        c.execute(sql.SQL("alter schema public owner to {}").format(sql.Identifier(roles["owner"])))
    return urls


@contextmanager
def or_nothing(host, port, password, user="postgres", name=NAME):
    """Only around work on a database that create() has just made. If the work fails, the database and its two logins are removed, so it can be tried again."""
    try:
        yield
    except BaseException:
        with psycopg.connect(dbname="postgres", autocommit=True, host=host, port=port, user=user, password=password, connect_timeout=8) as c:
            c.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(name)))
            for r in ("owner", "app"):
                c.execute(sql.SQL("drop role {}").format(sql.Identifier(f"{NAME}_{r}")))
        raise


def first_admin(owner_url, organisation, currency, email, name, password):
    """The first organisation and its administrator. Everybody else is added from inside the program."""
    e = connect(owner_url)
    try:
        with work(e) as c:
            org = c.execute(text("insert into organization(name, reporting_currency) values (:n, :c) returning id"), {"n": organisation, "c": currency}).scalar()
            user = c.execute(text("insert into app_user(email, name, password_hash) values (:e, :n, :p) returning id"), {"e": email, "n": name, "p": hash_password(good_password(password, email))}).scalar()
            c.execute(text("insert into membership(org_id, user_id, role) values (:o, :u, 'admin')"), {"o": org, "u": user})
        return str(org), str(user)
    finally:
        e.dispose()


def install(host, port, password, user="postgres"):
    urls = create(host, port, password, user)
    with or_nothing(host, port, password, user):
        config.save(urls)
    upgrade(urls["owner"])
    e = connect(urls["app"])
    check_role(e)
    e.dispose()
