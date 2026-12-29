"""A backup that proves itself. The numbers of every table are taken at the same moment as the backup, and compared after it is restored."""
import hashlib, json, os, subprocess
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from . import local_server, setup
from .core import config


class BackupError(RuntimeError):
    pass


# how values are written as text must not depend on the server, or a good restore on another computer would look different
SAME = "-c TimeZone=UTC -c DateStyle=ISO,YMD -c IntervalStyle=postgres -c bytea_output=hex -c extra_float_digits=1"


def _open(url):
    u = make_url(url)
    return psycopg.connect(host=u.host, port=u.port, user=u.username, password=u.password, dbname=u.database, options=SAME)


def _run(tool, url, *args):
    u, where = make_url(url), local_server.programs()
    if not where:
        raise BackupError("The PostgreSQL programs were not found on this computer. Set PGBIN to their folder.")
    # the password travels in the environment, never in the list of running programs
    r = subprocess.run([where / tool, "-h", u.host, "-p", str(u.port), "-U", u.username, "--no-password", *args], env={**os.environ, "PGPASSWORD": u.password}, capture_output=True, text=True)
    if r.returncode:
        raise BackupError(f"{tool} did not finish: {(r.stderr.strip().splitlines() or ['no reason given'])[0]}")


def count(c):
    """For every table: the number of rows, a fingerprint of all their content, and the sum of each amount column."""
    out = {}
    for (t,) in c.execute("select tablename from pg_tables where schemaname = 'public' order by 1").fetchall():
        money = [x for (x,) in c.execute("select column_name from information_schema.columns where table_schema = 'public' and table_name = %s and data_type = 'numeric' order by 1", [t])]
        sums = [sql.SQL("coalesce(sum({}), 0)::text").format(sql.Identifier(m)) for m in money]
        r = c.execute(sql.SQL("select count(*), coalesce(sum(('x' || substr(md5(x::text), 1, 15))::bit(60)::bigint), 0)::text{} from public.{} x").format(sql.SQL("").join(sql.SQL(", ") + s for s in sums), sql.Identifier(t))).fetchone()
        out[t] = {"rows": r[0], "print": r[1], "sums": dict(zip(money, r[2:]))}
    return out


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(url, path):
    """Two files: the backup, and its numbers beside it. An existing file is never replaced."""
    path, check = Path(path), Path(f"{path}.json")
    if path.exists() or check.exists():
        raise BackupError(f"{path.name} already exists. Choose another name.")
    part = path.with_name(path.name + ".part")
    try:
        with _open(url) as c:
            c.execute("set transaction isolation level repeatable read read only")
            moment = c.execute("select pg_export_snapshot()").fetchone()[0]  # the copy and the numbers see the same moment
            _run("pg_dump", url, "--format=custom", f"--snapshot={moment}", f"--file={part}", make_url(url).database)
            numbers = {"structure": c.execute("select version_num from alembic_version").fetchone()[0], "taken": c.execute("select now()::text").fetchone()[0], "tables": count(c)}
        check.write_text(json.dumps({**numbers, "sha256": _sha(part)}, indent=1), encoding="utf-8")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
    return numbers


def restore(path, host, port, password, user="postgres", name=setup.NAME):
    """Into a new database on a server that has none with this name. Nothing that exists is replaced. Returns the new addresses."""
    path = Path(path)
    check = Path(f"{path}.json")
    if not path.exists() or not check.exists():
        raise BackupError("The backup and its .json file must be in the same folder")
    want = json.loads(check.read_text(encoding="utf-8"))
    if _sha(path) != want["sha256"]:
        raise BackupError("This backup is damaged or was changed. Nothing was restored.")
    urls = setup.create(host, port, password, user, name)
    with setup.or_nothing(host, port, password, user, name):
        _run("pg_restore", urls["owner"], "--dbname", name, "--no-owner", "--exit-on-error", "--single-transaction", str(path))
        with _open(urls["owner"]) as c:
            got = count(c)
        bad = [t for t in sorted({*got, *want["tables"]}) if got.get(t) != want["tables"].get(t)]
        if bad:
            raise BackupError(f"The restored numbers are different in: {', '.join(bad)}. The new database was removed.")
    return urls, want


def restore_here(path, host, port, password):
    if config.FILE.exists():
        raise BackupError(f"This computer already has a RevenueOS connection in {config.FILE}. Nothing was changed.")
    urls, want = restore(path, host, port, password)
    with setup.or_nothing(host, port, password):
        config.save(urls)
    setup.upgrade(urls["owner"])  # an older backup gets the later changes of the structure
    return want
