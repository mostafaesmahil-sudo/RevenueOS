"""The only door to the database. Every piece of work says which organisation and person it is for."""
from contextlib import contextmanager

from sqlalchemy import MetaData, create_engine, text

metadata = MetaData()


class UnsafeRole(RuntimeError):
    pass


def connect(url, **options):
    # dates arrive in one form, whatever the server prefers
    return create_engine(url, pool_pre_ping=True, hide_parameters=True, connect_args={"options": "-c DateStyle=ISO,YMD -c IntervalStyle=postgres -c work_mem=32MB"}, **options)


def check_role(engine):
    """Row protection does not apply to the owner of a table. Refuse to run the program as one."""
    with engine.connect() as c:
        bad = c.execute(text("""select r.rolsuper or r.rolbypassrls or pg_has_role(current_user, (select tableowner from pg_tables where schemaname = 'public' and tablename = 'txn'), 'member')
                                from pg_roles r where r.rolname = current_user""")).scalar()
    if bad is not False:
        raise UnsafeRole("The program must use its own limited database login, not the owner's")


@contextmanager
def work(engine, org=None, user=None, steady=False):
    """One transaction for one person in one organisation. All of it is kept, or none of it.
    The database itself hides every other organisation; both settings end with the transaction.
    steady: everything is read as it was at one moment, whatever others save meanwhile."""
    with engine.begin() as c:
        if steady:
            c.execute(text("set transaction isolation level repeatable read"))
        c.execute(text("select set_config('app.org_id', :o, true), set_config('app.user_id', :u, true)"), {"o": str(org or ""), "u": str(user or "")})
        yield c


def lock(c, entity, together=False):
    """Files of one company may arrive together. Closing a month or proving an account waits until none is half way."""
    c.execute(text(f"select pg_advisory_xact_lock{'_shared' if together else ''}(hashtext(:k))"), {"k": f"close {entity}"})


def when_quiet(engine, person, entity):
    """Waits for the files that are arriving now, so that what follows sees all of them."""
    with work(engine, person.org_id, person.user_id) as c:
        lock(c, entity)


def count_again(engine, person, what):
    """After many rows are saved ("files", "runs" or "books"), the database counts them, so the next question is answered the quick way."""
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select count_again(:w)"), {"w": what})
