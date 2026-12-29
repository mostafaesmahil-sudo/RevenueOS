from sqlalchemy import BigInteger, Column, DateTime, Identity, Integer, Table, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB

from ..core.db import metadata, work
from ..identity.tables import new_id, now

# Written by the database itself, so no part of the program can forget it or skip it.
audit_log = Table("audit_log", metadata, Column("id", BigInteger, Identity(always=True), primary_key=True), Column("org_id", Uuid), Column("user_id", Uuid), Column("at", DateTime(True), **now), Column("action", Text, nullable=False),
                  Column("record", Text, nullable=False), Column("record_id", Text, nullable=False), Column("before", JSONB), Column("after", JSONB))
# The fingerprint of every line, and the seals that join them into a chain.
audit_print = Table("audit_print", metadata, Column("audit_id", BigInteger, primary_key=True), Column("org_id", Uuid, nullable=False), Column("print", Text, nullable=False), Column("seal_id", Uuid))
audit_seal = Table("audit_seal", metadata, Column("id", Uuid, **new_id), Column("org_id", Uuid, nullable=False), Column("no", Integer, nullable=False), Column("lines", BigInteger, nullable=False), Column("before", Text, nullable=False), Column("print", Text, nullable=False), Column("created_by", Uuid), Column("created_at", DateTime(True), **now))


def seal(engine, person):
    """Joins the new lines of the history to the chain."""
    with work(engine, person.org_id, person.user_id) as c:
        return c.execute(text("select audit_seal_now()")).scalar()


def check(engine, person):
    """Was a line of the history changed or removed? The new lines are sealed only when nothing is wrong."""
    person.need("audit.read")
    with work(engine, person.org_id, person.user_id) as c:
        bad = [dict(r) for r in c.execute(text("select what, line from audit_check() order by what, line limit 100")).mappings()]
        if not bad:
            c.execute(text("select audit_seal_now()"))
        last = c.execute(text("select no, print, created_at, (select count(*) from audit_print) as lines from audit_seal order by no desc limit 1")).mappings().first()
    return {"good": not bad, "wrong": bad, "seal": last and dict(last)}
