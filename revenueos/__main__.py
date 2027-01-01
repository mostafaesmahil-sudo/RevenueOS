"""python -m revenueos try | setup | admin | upgrade | serve | backup FILE | restore FILE | tidy [DAYS]"""
import getpass, os, sys

from .core import config


def ask(label, default=""):
    return input(f"{label}{f' [{default}]' if default else ''}: ").strip() or default


def until(label):
    while not (said := ask(label)):
        print("This is needed.")
    return said


def main(args):
    what = args[0] if args else ""
    if what == "setup" and config.FILE.exists():
        print("The database was already made. The next step follows.")
    elif what == "setup":
        from .setup import install
        import psycopg
        print("RevenueOS will add its own database to your PostgreSQL server. Your other databases are not touched.")
        host, port = os.environ.get("PGHOST", "localhost"), int(os.environ.get("PGPORT", "5432"))
        secret = os.environ.get("REVENUEOS_ADMIN_PASSWORD") or getpass.getpass("Password of the PostgreSQL user 'postgres' (it stays hidden, and is not saved): ")
        try:
            install(host, port, secret)
        except psycopg.OperationalError as e:
            sys.exit("PostgreSQL did not accept this password. Nothing was changed." if "authentication" in str(e) else f"PostgreSQL could not be reached on {host}:{port}. Nothing was changed.")
        except RuntimeError as e:
            sys.exit(str(e))
        print(f"Done. The database is ready.\nIts connection is saved in {config.FILE}")
    elif what == "admin":
        from sqlalchemy.exc import IntegrityError
        from .setup import first_admin
        from .core.money import MoneyError, places
        from .identity.service import good_password
        org, cur, mail = until("Organisation name"), "", ""
        while not cur:
            cur = ask("Reporting currency", "SAR").upper()
            try:
                places(cur)
            except MoneyError as e:
                print(f"{e}. Write its three letters, for example SAR, EGP or USD.")
                cur = ""
        while "@" not in mail:
            mail = until("Your e-mail").lower()
        name = until("Your name")
        while True:
            one = getpass.getpass("New password for RevenueOS (12 characters or more, it stays hidden): ")
            try:
                good_password(one, mail)
            except ValueError as e:
                print(e)
                continue
            if one == getpass.getpass("The same password again: "):
                break
            print("The two passwords are different. Type them again.")
        try:
            first_admin(config.url("owner"), org, cur, mail, name, one)
        except IntegrityError:
            sys.exit("This e-mail already has an account. Nothing was changed.")
        except ValueError as e:
            sys.exit(f"{e} Nothing was changed.")
        print("Done. You can sign in.")
    elif what == "upgrade":
        from .setup import upgrade
        upgrade(config.url("owner"))
        print("The database is up to date.")
    elif what in ("backup", "restore") and len(args) == 2:
        import psycopg
        from . import backup
        try:
            if what == "backup":
                n = backup.save(config.url("owner"), args[1])
                print(f"Done. {sum(t['rows'] for t in n['tables'].values()):,} rows in {len(n['tables'])} tables. Keep both files together, in a safe place: they hold all the data.")
            else:
                host, port = os.environ.get("PGHOST", "localhost"), int(os.environ.get("PGPORT", "5432"))
                n = backup.restore_here(args[1], host, port, getpass.getpass("Password of the PostgreSQL user 'postgres' (it stays hidden, and is not saved): "))
                print(f"Done. Every table has the same rows and the same totals as on {n['taken'][:16]}.")
        except (backup.BackupError, RuntimeError) as e:
            sys.exit(str(e))
        except psycopg.OperationalError:
            sys.exit("PostgreSQL could not be reached, or did not accept the password. Nothing was changed.")
    elif what == "tidy":
        from .tidy import tidy
        days = int(args[1]) if len(args) > 1 and args[1].isdigit() else 30
        n, *_ = tidy(config.url("owner"), days, False)
        if not n:
            sys.exit(f"Nothing to remove. No run older than {days} days was replaced by a newer one.")
        print(f"{n} old runs were replaced by newer ones. Their details can be removed; their totals, the files and all records stay. Make a backup first.")
        if ask("Type yes to remove the details") != "yes":
            sys.exit("Nothing was changed.")
        n, a, b = tidy(config.url("owner"), days)
        print(f"Done. The database went from {a / 1e6:,.0f} MB to {b / 1e6:,.0f} MB.")
    elif what == "try":
        from .demo import main as try_it
        try_it(show="--no-browser" not in args, follow="--until-input-closes" in args)
    elif what == "serve":
        import uvicorn
        from .api.app import create
        from .core.db import connect
        from .core.loop import NAME
        from .systems.service import clock
        host, names, https = config.network()
        engine = connect(config.url("app"))
        clock(engine)
        # no list of requests: the words people search for would be in it
        uvicorn.run(create(engine, hosts=names, secure_cookie=https), host=host, port=int(os.environ.get("REVENUEOS_PORT", "5720")), access_log=False, server_header=False, loop=NAME)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except config.NotSetUp as e:
        sys.exit(str(e))
