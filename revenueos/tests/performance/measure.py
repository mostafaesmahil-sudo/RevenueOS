"""Measures the whole journey with invented sales, on its own temporary server:   python -m revenueos.tests.performance.measure 100000
The work and the reading of it are two programs, one after the other, as when the program is started again.
It stops by itself when the computer is running out of memory. The figures are printed as JSON."""
import csv, ctypes, json, multiprocessing, os, platform, shutil, sys, tempfile, threading, time
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import psycopg
from sqlalchemy import text

from revenueos import backup, local_server, setup
from revenueos.books import close as closing, service as books, statement
from revenueos.core import config
from revenueos.core.db import connect, work
from revenueos.imports import service as imports
from revenueos.matching import service as matching
from revenueos.reference import service as reference
from revenueos.reporting import excel, service as reporting
from revenueos.tests.conftest import make_org

LOW = 350  # MB left on the computer: stop before it suffers


def memory():
    """(MB free on the computer, MB in the computer)"""
    if os.name != "nt":
        p, s = os.sysconf("SC_PAGE_SIZE"), os.sysconf
        return s("SC_AVPHYS_PAGES") * p // 2**20, s("SC_PHYS_PAGES") * p // 2**20
    class M(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ulong), ("load", ctypes.c_ulong), *[(x, ctypes.c_ulonglong) for x in "abcdefg"]]
    m = M(n=ctypes.sizeof(M))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.b // 2**20, m.a // 2**20


def peak():
    """The most memory this program has used, in MB."""
    if os.name != "nt":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    class P(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ulong), ("f", ctypes.c_ulong), *[(x, ctypes.c_size_t) for x in "abcdefgh"]]
    p, k = P(n=ctypes.sizeof(P)), ctypes.windll.kernel32
    k.GetCurrentProcess.restype = ctypes.c_void_p
    ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(k.GetCurrentProcess()), ctypes.byref(p), p.n)
    return p.a // 2**20


def files(folder, n):
    """n sales. One in 500 is missing from the provider's file, one in 1,000 has another amount there. Fees 1 percent, VAT 15 percent of the fee."""
    cent, deposits, gross = D("0.01"), {}, {}
    with open(folder / "pos.csv", "w", newline="") as a, open(folder / "card.csv", "w", newline="") as b:
        pos, card = csv.writer(a), csv.writer(b)
        pos.writerow(["Date", "Amount", "Reference"])
        card.writerow(["Transaction Date", "Posting Date", "Transaction Amount", "Fee", "VAT Amount", "Net Amount", "RRN", "Batch"])
        for i in range(n):
            day, amount, ref = f"2026-03-{1 + i % 28:02}", D(10 + i % 390) + D("0.25"), 700000000000 + i
            pos.writerow([day, amount, ref])
            if i % 500 == 7:
                continue
            amount += i % 1000 == 9
            fee = (amount / 100).quantize(cent)
            vat = (fee * 15 / 100).quantize(cent)
            card.writerow([day, day, amount, fee, vat, amount - fee - vat, ref, 5000 + i % 28])
            deposits[i % 28] = deposits.get(i % 28, 0) + amount - fee - vat
            gross[i % 28] = gross.get(i % 28, 0) + amount
    # the ledger, with one line for each sale and one for each deposit with its fees
    with open(folder / "ledger.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Account", "Debit", "Credit", "Document Number"])
        for i in range(n):
            w.writerow([f"2026-03-{1 + i % 28:02}", "1201", D(10 + i % 390) + D("0.25"), "", f"INV-{i}"])
        for d in sorted(deposits):
            w.writerow([f"2026-03-{1 + d:02}", "1001", deposits[d], "", f"REC-{d}"])
            w.writerow([f"2026-03-{1 + d:02}", "1201", "", gross[d], f"REC-{d}"])
    total = D(0)
    with open(folder / "bank.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Description", "Credit", "Debit", "Balance"])
        for d in sorted(deposits):
            total += deposits[d]
            w.writerow([f"2026-03-{1 + d:02}", f"POS BATCH {5000 + d}", deposits[d], 0, total])


def took(out, name, work_):
    t = time.perf_counter()
    r = work_()
    out[name] = round(time.perf_counter() - t, 2)
    print(f"{name}: {out[name]} s, {peak()} MB", file=sys.stderr, flush=True)
    return r


def build(t, n, urls, answer):
    """Files, imports and one run."""
    owner, e, s = connect(urls["owner"]), connect(urls["app"]), {}
    o = make_org(urls, owner, e)
    files(t, n)
    bring = lambda src, f: imports.bring(e, o.preparer, src, t / f, f)
    took(s, "import the sales", lambda: bring(o.source, "pos.csv"))
    took(s, "import the provider file", lambda: bring(o.card, "card.csv"))
    bring(o.bank, "bank.csv")
    a, z = date(2026, 3, 1), date(2026, 3, 31)
    found = took(s, "find the payment rule", lambda: matching.simulate(e, o.preparer, o.entity, o.provider, a, z))["params"]
    matching.approve_rule(e, o.reviewer, matching.propose_rule(e, o.preparer, o.entity, o.provider, {k: v for k, v in found.items() if k not in ("weekend", "holidays")})["id"])
    run = took(s, "reconcile", lambda: matching.run(e, o.preparer, o.entity, a, z))["id"]
    add = lambda what, **v: reference.add(e, o.admin, what, v)["id"]
    sales, bank = add("ledger-accounts", entity_id=o.entity, code="1201", name="Card sales", role="clearing"), add("ledger-accounts", entity_id=o.entity, code="1001", name="Bank", role="bank", bank_account_id=o.account)
    took(s, "import the ledger", lambda: bring(add("sources", kind="ledger", name="Ledger", entity_id=o.entity, currency="SAR"), "ledger.csv"))
    took(s, "prove the sales account", lambda: books.check_account(e, o.preparer, sales, a, z, None))
    took(s, "compare the bank account", lambda: books.compare_bank(e, o.preparer, bank, a, z, None))
    owner.dispose(), e.dispose()
    answer.put((s, peak(), run, o.auditor))


def read(t, n, urls, run, person, s):
    """The screens, the report and the backup. Returns the run as it was read, and sizes in MB."""
    owner, e = connect(urls["owner"]), connect(urls["app"])
    assert took(s, "calculate the run again", lambda: matching.check_again(e, person, run))["answer"] == "same"
    r = took(s, "open the run", lambda: matching.report(e, person, run))
    took(s, "a page of matches", lambda: matching.matches(e, person, run, None, None, 0, None))
    one = took(s, "search one reference", lambda: matching.matches(e, person, run, None, None, 0, str(700000000000 + n // 2)))
    assert len(one) == 1
    took(s, "search an amount", lambda: matching.matches(e, person, run, None, None, 0, "99.25"))
    took(s, "a page of open items", lambda: matching.open_items(e, person, run, None, None, 0, None))
    took(s, "the overview", lambda: reporting.overview(e, person))
    took(s, "the dashboard", lambda: reporting.dashboard(e, person, run))
    took(s, "the month's list", lambda: closing.month(e, person, r["entity_id"], date(2026, 3, 1)))
    span = date(2026, 3, 1), date(2026, 3, 31)
    x = took(s, "the sales statement", lambda: statement.page(e, person, str(r["entity_id"]), *span))["totals"]
    assert x["sales"] + x["refunds"] - x["collected"] == x["closing"] and x["count"] >= n
    took(s, "the sales statement in Excel", lambda: statement.workbook(e, person, str(r["entity_id"]), *span, t / "s.xlsx"))
    took(s, "the Excel report", lambda: excel.write(e, person, run, t / "r.xlsx"))
    with work(owner) as c:
        size = c.execute(text("select pg_database_size(current_database())")).scalar() // 10**6
    owner.dispose(), e.dispose()
    took(s, "back up", lambda: backup.save(urls["owner"], t / "b.backup"))
    return r, {"database_mb": size, "report_mb": round((t / "r.xlsx").stat().st_size / 1e6, 1), "backup_mb": round((t / "b.backup").stat().st_size / 1e6, 1)}


def main(n):
    config.FILE = Path("not-used")
    free, all_ = memory()
    out, low, done, child = {"sales": n, "computer": {"processor": platform.processor(), "threads": os.cpu_count(), "memory_mb": all_, "free_at_start_mb": free, "system": platform.platform(), "python": platform.python_version()}, "seconds": {}}, [free], threading.Event(), []
    t = Path(tempfile.mkdtemp(prefix="revenueos-speed-"))

    def watch():
        while not done.wait(1):
            low[0] = min(low[0], memory()[0])
            if low[0] < LOW:
                print(json.dumps({**out, "stopped": f"Only {low[0]} MB of memory left"}, indent=1), flush=True)
                [c.kill() for c in child]
                stop[0]()
                shutil.rmtree(t, ignore_errors=True)
                os._exit(3)
    try:
        for x in ("one", "two"):
            (t / x).mkdir()
        with local_server.server(t / "one") as s:
            stop = [s.stop]
            threading.Thread(target=watch, daemon=True).start()
            urls = setup.create(s.host, s.port, s.password)
            setup.upgrade(urls["owner"])
            answer = multiprocessing.Queue()
            child.append(multiprocessing.Process(target=build, args=(t, n, urls, answer)))
            child[0].start()
            while child[0].is_alive() and answer.empty():
                time.sleep(0.2)
            out["seconds"], out["most_memory_while_working_mb"], run, person = answer.get(timeout=10)
            child[0].join()
            out["files_mb"] = round(sum(f.stat().st_size for f in t.glob("*.csv")) / 1e6, 1)
            r, sizes = read(t, n, urls, run, person, out["seconds"])
            out.update(sizes, matches=r["matches"], findings=r["findings"])
            s.stop()
        with local_server.server(t / "two") as s:
            stop[0] = s.stop
            new, _ = took(out["seconds"], "restore and compare every table", lambda: backup.restore(t / "b.backup", s.host, s.port, s.password))
            e = connect(new["app"])
            out["same_after_restore"] = matching.report(e, person, run) == r
            e.dispose()
            done.set()
        out["most_memory_while_reading_mb"], out["least_free_mb"] = peak(), low[0]
    finally:
        done.set()
        shutil.rmtree(t, ignore_errors=True)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 100_000)
