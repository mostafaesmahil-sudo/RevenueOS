"""Entities, branches, providers and the other lists everything else points to."""
from sqlalchemy import insert, select, text, update

from ..core.db import work
from ..books.tables import ledger_account
from . import tables as t

LISTS = {"entities": t.legal_entity, "branches": t.branch, "providers": t.provider, "calendars": t.calendar, "holidays": t.holiday, "methods": t.payment_method, "accounts": t.bank_account, "terminals": t.terminal, "sources": t.data_source, "channels": t.channel_code, "ledger-accounts": ledger_account}


def items(engine, person, name):
    person.need("reference.read")
    table = LISTS[name]
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(select(table).order_by(table.c.day if name == "holidays" else table.c.created_at, *table.primary_key.columns)).mappings()]


def add(engine, person, name, values):
    person.need("reference.write")
    table = LISTS[name]
    values = {k: v for k, v in values.items() if v is not None and k in table.c and k not in ("id", "org_id", "created_at")}
    with work(engine, person.org_id, person.user_id) as c:
        return dict(c.execute(insert(table).values(org_id=person.org_id, **values).returning(*table.c)).mappings().one())


def change(engine, person, name, i, values):
    """A new name, or no longer in use. Nothing is deleted."""
    person.need("reference.write")
    table = LISTS[name]
    can = {"accounts": ("active",), "terminals": ("active",), "channels": ("channel", "active"), "calendars": ("name",), "holidays": ()}.get(name, ("name", "active"))
    values = {k: v for k, v in values.items() if v is not None}
    if not values or set(values) - set(can):
        raise ValueError("This cannot be changed here")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(update(table).where(table.c.id == i).values(**values).returning(*table.c)).mappings().first()
        return r and dict(r)


def storage(engine, person):
    """How much is kept, and what takes the space."""
    person.need("user.manage")
    with work(engine, person.org_id, person.user_id) as c:
        one = lambda q: dict(c.execute(text(q)).mappings().one())
        return {"database": c.execute(text("select pg_database_size(current_database())")).scalar(), **one("select count(*) as files, coalesce(sum(rows_read), 0) as rows, min(created_at) as first, max(created_at) as last from import_batch where status = 'finished'"),
                **one("select count(*) as runs, count(cleared_at) as cleared from recon_run where status = 'finished'"), "months": [dict(r) for r in c.execute(text("select to_char(created_at, 'YYYY-MM') as month, count(*) as files, sum(rows_read) as rows from import_batch where status = 'finished' group by 1 order by 1 desc limit 24")).mappings()],
                "sources": [dict(r) for r in c.execute(text("select s.id, s.name, s.kind, s.active, count(b.id) as files, coalesce(sum(b.rows_read), 0) as rows, coalesce(sum(b.rows_rejected), 0) as rejected, max(b.created_at) as last from data_source s left join import_batch b on b.source_id = s.id and b.status = 'finished' group by s.id order by s.kind, s.name")).mappings()]}
