"""The screens in a real browser. Needs the playwright package and Microsoft Edge or Chrome:  python revenueos/tests/screens.py [folder for pictures]

It starts its own trial with invented data, walks every page in English and Arabic, on a wide screen and on a phone, and then does the
whole work with the keyboard only: add a file, run, investigate, propose, approve as a second person, run again and export."""
import json, os, re, socket, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT, PICTURES = Path(__file__).resolve().parents[2], Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
PY = next(p for p in (ROOT / ".venv/Scripts/python.exe", ROOT / ".venv/bin/python") if p.exists())


def start(*command):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([PY, *(command or ("-m", "revenueos", "try", "--no-browser", "--until-input-closes")), *([str(port)] if command else [])], cwd=ROOT, env={**os.environ, "REVENUEOS_PORT": str(port)}, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    for _ in range(240):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/start", timeout=2)
            return p, f"http://127.0.0.1:{port}"
        except OSError:
            assert p.poll() is None, "the trial stopped"
            time.sleep(.5)
    raise SystemExit("the trial did not start")


def page(browser, home, lang, size, bad):
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, accept_downloads=True)
    g = c.new_page()
    g.on("pageerror", lambda e: bad.append(f"{lang}: {e}"))
    g.on("console", lambda m: m.type in ("error", "warning") and "401" not in m.text and bad.append(f"{lang}: {m.text}"))
    g.on("response", lambda r: r.status >= 400 and not (r.status == 401 and r.url.endswith("/api/me")) and bad.append(f"{lang}: {r.status} {r.url}"))
    g.on("request", lambda r: r.url.startswith(home) or r.url.startswith(("blob:", "data:")) or bad.append(f"outside: {r.url}"))
    g.add_init_script(f"localStorage.setItem('revenueos-lang','{lang}')")
    g.goto(home)
    g.wait_for_selector(".roles")
    return g


def until(g, question, seconds=20):
    """Asks again and again. The pages' own policy forbids the ready-made way, and it is not switched off for the test."""
    end = time.time() + seconds
    while not g.evaluate(question):
        assert time.time() < end, f"waited too long for: {question}"
        g.wait_for_timeout(40)


def ready(g):
    until(g, "!document.querySelector('p.empty[role=status]') && !!document.querySelector('main h1, dialog')")


def read(g, path):
    return json.loads(g.evaluate(f"fetch('/api/{path}').then(r=>r.text())"))


def tour(browser, home, lang, size, bad):
    g, missing = page(browser, home, lang, size, bad), set()
    g.locator(".roles button").nth(2).click()  # the reviewer sees every page
    g.wait_for_selector("main table:visible")
    run, file = read(g, "runs")[0]["id"], read(g, "imports")[0]["id"]
    other = next(x for x in read(g, "runs") if x["company"] == "Sample Fashion")
    co, code = other["entity_id"], lambda what, c: next(x["id"] for x in read(g, what) if x["code"] == c)
    cases = {k["kind"]: k["id"] for k in read(g, "cases?status=open")}
    deposit = read(g, f"runs/{run}/settlements")[0]["id"]
    pages = {"home": "", "group-so-far": "?view=sum", "group-channel": "?channel=Shops", "group-period": "?from=2026-03-01&to=2026-03-31", "dashboard": f"?company={co}", "dashboard-deposits": f"?company={co}&view=deposits&channel=Shops", "accounts": f"books/accounts?company={co}", "account-proved": f"books/accounts/{code('account-checks', '1010')}", "account-differs": f"books/accounts/{code('account-checks', '1201')}", "account-fees": f"books/accounts/{code('account-checks', '1203')}", "statement": f"books/statement?company={co}", "statement-open": f"books/statement?company={co}&show=open&from=2026-03-10&to=2026-03-20", "banks": f"books/bank?company={co}", "bank": f"books/bank/{code('bank-runs', '1001')}", "bank-matches": f"books/bank/{code('bank-runs', '1001')}?show=matches", "month": f"books/month?company={co}", "guide": "guide", "one-day": f"runs/{other['id']}/differences?day=2026-03-12&kind=all", "files": "files", "file": f"files/{file}?show=accepted", "add": "files/new", "runs": "runs", "trail": f"runs/{run}", "differences": f"runs/{run}/differences", "matches": f"runs/{run}/matches", "deposits": f"runs/{run}/deposits", "deposit": f"runs/{run}/deposits/{deposit}", "fees": f"runs/{run}/fees",
             "compare": f"runs/{run}/compare", "made": f"runs/{run}/details", "cases": "cases", "case-late": f"cases/{cases['fee_only']}", "case-suggested": f"cases/{cases['suggested']}", "case-rule": f"cases/{cases['rule']}", "approvals": "approvals", "lists": "setup/lists", "people": "setup/people", "rules": "setup/rules", "contracts": "setup/contracts", "rates": "setup/rates", "log": "log", "none": "nowhere"}
    for name, to in pages.items():
        g.evaluate(f"location.hash='/{to}'")
        g.wait_for_timeout(60)
        ready(g)
        if g.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
            bad.append(f"{lang} {size[0]}: {name} is wider than the screen")
        nameless = g.evaluate("[...document.querySelectorAll('button,a[href],input,select,textarea')].filter(x=>x.getClientRects().length&&!x.closest('[aria-hidden]')&&!x.ariaHidden&&!(x.textContent||x.getAttribute('aria-label')||x.labels?.length)).map(x=>x.outerHTML.slice(0,90))")
        bad.extend(f"{lang}: {name}: no name: {x}" for x in nameless)
        missing.update(g.evaluate("[...revenueosMissing]"))
        if PICTURES:
            g.screenshot(path=PICTURES / f"{lang}-{size[0]}-{name}.png")
    bad.extend(f"no Arabic for: {x}" for x in sorted(missing))
    g.context.close()
    return len(pages)


class Keys:
    """Everything here is a key press. The mouse is not used."""
    def __init__(self, g):
        self.g = g

    def to(self, words, tag=None, steps=160):
        for _ in range(steps):
            self.g.keyboard.press("Tab")
            got = self.g.evaluate("(()=>{const x=document.activeElement;if(!x)return ['',''];return [x.tagName,(x.labels?.[0]?.innerText||x.getAttribute('aria-label')||x.innerText||'').trim()]})()")
            if re.search(words, got[1]) and (tag is None or got[0] == tag):
                seen = self.g.evaluate("(()=>{const r=document.activeElement.getBoundingClientRect(),s=getComputedStyle(document.activeElement);return r.width>0&&s.outlineStyle!=='none'})()")
                assert seen, f"the focus is not visible on {words}"
                return self
        raise AssertionError(f"the keyboard does not reach: {words}")

    def press(self, words, tag=None):
        self.to(words, tag).g.keyboard.press("Enter")
        self.g.wait_for_timeout(150)
        ready(self.g)
        return self

    def type(self, words, value, tag=None):
        self.to(words, tag).g.keyboard.type(value)
        return self


def by_keyboard(browser, home, bad, folder):
    g = page(browser, home, "en", (1360, 900), bad)
    k = Keys(g)
    k.press("^preparer")
    g.wait_for_selector("main table:visible")
    before = len(read(g, "imports"))
    # a small statement of the first days of April, invented, like the three that are there
    (folder / "april.csv").write_text("Date,Description,Credit,Debit,Balance\n2026-04-01,Cash deposit,500.00,0,500.00\n2026-04-02,Rent,0,200.00,300.00\nnot a date,Broken line,10,0,310\n", encoding="utf-8")
    k.press("^Files$").press("^Add files$")
    k.to("^Choose files$")
    with g.expect_file_chooser() as box:
        g.keyboard.press("Enter")
    box.value.set_files(folder / "april.csv")
    g.wait_for_selector("text=needs a source")  # three banks have the same columns, so the program asks
    k.type("Where does it come from", "Statement, Bank A", "SELECT")
    g.wait_for_selector("text=rows will be used")
    assert len(read(g, "imports")) == before, "looking at a file must not save it"
    k.press("^Save the files that are ready")
    g.wait_for_selector("text=All files are saved.")
    k.press("^Open this file$")
    g.wait_for_url(re.compile(r"#/files/[0-9a-f-]{36}"))
    ready(g)
    assert len(read(g, "imports")) == before + 1 and g.get_by_text("not a date").count()

    k.press("^Cases$").press("Suggested match to confirm")
    g.wait_for_selector("text=What was found")
    if not g.get_by_role("button", name="Confirm this match").count():  # this one already has a decision that waits
        k.press("^All cases$")
        ids = [x["id"] for x in read(g, "cases?status=open") if x["kind"] == "suggested"]
        free = next(i for i in ids if not read(g, f"cases/{i}")["decisions"])
        k.press(f"^{free}$")
    k.press("^Start looking$").press("^Confirm this match$")
    k.type("Why", "The receipt shows the same sale").press("^Send for approval$")
    g.wait_for_selector("text=Sent for approval")
    g.keyboard.press("Escape")
    k.press("^Sign out$")
    g.wait_for_selector(".roles")

    k.press("^reviewer")
    g.wait_for_selector("main table:visible")
    k.press("^Approvals$")
    waiting = len(read(g, "decisions?status=waiting"))
    k.press("^Approve$")
    until(g, f"fetch('/api/decisions?status=waiting').then(r=>r.json()).then(x=>x.length==={waiting - 1})")
    k.press("^Sign out$")
    g.wait_for_selector(".roles")

    k.press("^preparer")
    g.wait_for_selector("main table:visible")
    old = read(g, "runs")[0]
    k.press("^Reconciliation$").press("^New run$")
    k.type("^Company", old["company"], "SELECT").press("^Start$", "BUTTON")
    until(g, "location.hash.startsWith('#/runs/')", 60)
    ready(g)
    new = read(g, "runs")[0]
    assert new["id"] != old["id"]
    a, b = (read(g, f"runs/{x['id']}")["totals"]["SAR"] for x in (old, new))
    moved = b["pos"]["matched"]["count"] - a["pos"]["matched"]["count"] + b["settlement"]["matched"]["count"] - a["settlement"]["matched"]["count"]
    assert moved >= 1, "the approved decision must count in the next run"
    k.press("^Differences$").press(r"row \d+")
    g.wait_for_selector("text=The row as it is in the file")
    g.keyboard.press("Escape")
    k.to("^Excel report$")
    with g.expect_download() as d:
        g.keyboard.press("Enter")
    d.value.save_as(folder / "report.xlsx")
    assert (folder / "report.xlsx").stat().st_size > 100_000
    g.context.close()
    # the exported file against the run, by a reader outside the program
    code = "import sys,openpyxl;t=list(openpyxl.load_workbook(sys.argv[1],read_only=True)['Tie-out'].iter_rows(min_row=2,values_only=True));assert len(t)>8 and all(r[4]==r[5] and r[6]==r[7] for r in t);print(len(t))"
    return int(subprocess.run([PY, "-c", code, folder / "report.xlsx"], check=True, capture_output=True, text=True).stdout)


# a real installation on a private server, with passwords. The trial has none.
INSTALLED = """
import os, sys, tempfile, threading
from pathlib import Path
import uvicorn
from revenueos import local_server, setup
from revenueos.api.app import create
from revenueos.core import config
from revenueos.core.db import connect
home = Path(tempfile.mkdtemp(prefix="revenueos-screens-"))
with local_server.server(home) as s:
    urls = setup.create(s.host, s.port, s.password)
    setup.upgrade(urls["owner"])
    setup.first_admin(urls["owner"], "Demo Retail", "SAR", "first@demo.test", "First Person", "an opening phrase here")
    e = connect(urls["app"])
    server = uvicorn.Server(uvicorn.Config(create(e, hosts=config.HERE), port=int(sys.argv[1]), log_level="error"))
    threading.Thread(target=lambda: (sys.stdin.read(), setattr(server, "should_exit", True)), daemon=True).start()
    server.run()
    e.dispose()
"""


def by_mouse(browser, home, bad, folder):
    """The three practice files together, then the ledger: prove, take the entries, close a month, and an administrator's pages."""
    g = page(browser, home, "en", (1360, 900), bad)
    role = lambda n: (g.locator(".roles button").nth(n).click(), g.wait_for_selector("main table:visible"))
    to = lambda where: (g.evaluate(f"location.hash='/{where}'"), g.wait_for_timeout(80), ready(g))
    out = lambda: (g.get_by_role("button", name="Sign out").click(), g.wait_for_selector(".roles"))
    role(1)
    co, before = next(x["id"] for x in read(g, "entities") if x["name"] == "Sample Fashion"), len(read(g, "imports"))
    to("files/new")
    g.set_input_files("input[type=file]", sorted((ROOT / "frontend/public/practice").glob("*.csv")))
    until(g, "document.querySelectorAll('.file').length===3&&[...document.querySelectorAll('.file .tag')].filter(x=>x.textContent==='ready').length===2")
    g.locator(".file").first.locator("select").first.select_option(label="Sales system (Sales system)")
    until(g, "[...document.querySelectorAll('.file .tag')].filter(x=>x.textContent==='ready').length===3")
    one, save = g.locator(".file").first, g.get_by_role("button", name="Save the files that are ready")  # a changed column is not saved before it is checked
    one.locator("summary").first.click()
    was = one.locator("details select").nth(3).input_value()
    one.locator("details select").nth(3).select_option("")
    until(g, "document.querySelector('.file .tag').textContent==='check it again'")
    assert "(2)" in save.inner_text()
    one.locator("details select").nth(3).select_option(was)
    one.get_by_role("button", name="Check again").click()
    until(g, "[...document.querySelectorAll('.file .tag')].filter(x=>x.textContent==='ready').length===3")
    save.click()
    g.wait_for_selector("text=All files are saved.")
    assert len(read(g, "imports")) == before + 3
    # a file whose titles nobody knows: the person points at the row, then names the columns
    (folder / "strange.csv").write_text("Export of the till\nTrx Dt,Trx Amt,Slip\n2026-04-02,100,700001\n2026-04-02,50,700002\n", encoding="utf-8")
    to("files")
    to("files/new")
    g.set_input_files("input[type=file]", folder / "strange.csv")
    g.wait_for_selector("text=needs a source")
    g.locator(".file select").first.select_option(label="Sales system (Sales system)")
    g.wait_for_selector("text=The row that holds the titles")
    assert "Trx Dt" in g.locator(".file .titles select option:checked").inner_text()
    g.locator(".file .titles select").select_option(index=1)  # the wrong row, and back
    until(g, "document.querySelector('.file .titles select option:checked')?.textContent.includes('Export')")
    g.locator(".file .titles select").select_option(index=2)
    until(g, "document.querySelector('.file .titles select option:checked')?.textContent.includes('Trx Dt')&&!document.querySelector('.file .titles select').disabled")
    for name, column in (("Date", "Trx Dt"), ("Amount", "Trx Amt"), ("Reference", "Slip")):
        g.locator(".file .grid label").filter(has=g.locator(f"span:text-matches('^{name}')")).first.locator("select").select_option(column)
    if PICTURES:
        g.screenshot(path=PICTURES / "en-1360-titles.png")
    g.get_by_role("button", name="Check again").click()
    g.wait_for_selector("text=rows will be used")
    assert "2 rows will be used" in " ".join(g.locator(".file .sum").inner_text().split())
    to("files")  # every company again, from the page that is already open
    box = g.locator("main .line select").first
    box.select_option(co)
    some = g.locator("main tbody tr").count()
    box.select_option("")
    until(g, f"document.querySelectorAll('main tbody tr').length>{some}")
    g.locator("main tbody a").first.click()
    g.get_by_role("button", name="Take this file back").click()
    g.locator("dialog textarea").fill("Added by mistake")
    g.locator("dialog button.bad, dialog form button").last.click()
    g.wait_for_selector("text=This file was taken back")
    to(f"?company={co}")
    whole = read(g, f"runs/{next(x['id'] for x in read(g, 'runs') if x['entity_id'] == co)}/dashboard")["currencies"][0]  # the figure on the page follows the filter
    for kind, rows in (("Channel", whole["channels"]), ("Branch", whole["branches"])):
        to(f"?company={co}")
        g.locator("main .line label", has_text=kind).locator("select").first.select_option(rows[0]["id"])
        until(g, f"document.querySelector('main').innerText.replaceAll(',','').includes('{float(rows[0]['total']):.2f}') && document.querySelector('main').innerText.includes('{rows[0]['n']} sales by card')")
        assert float(rows[0]["total"]) != float(whole["sales"]["total"])
        assert g.locator("text=Deposits and fees are not shown here").count() and not g.locator("text=Arrived in the bank").count()  # a branch has no share of a deposit
    to(f"books/bank/{next(x['id'] for x in read(g, 'bank-runs') if x['code'] == '1001')}")
    with g.expect_download() as d:
        g.get_by_role("link", name="NetSuite").click()
    d.value.save_as(folder / "entries.csv")
    lines = [x.split(",") for x in (folder / "entries.csv").read_text(encoding="utf-8-sig").splitlines()]
    assert len(lines) == 7, lines
    to(f"books/accounts?company={co}")
    n = len(read(g, "account-checks"))
    g.get_by_role("button", name="Prove these accounts").click()
    boxes = g.locator("dialog form input")
    for i in range(boxes.count()):
        x = boxes.nth(i)
        words = x.evaluate("x=>x.labels[0].innerText")
        if "Card sales, Application" in words:
            x.fill("878.18")
    g.locator("dialog button.go").click()
    g.wait_for_selector("dialog table")
    assert len(read(g, "account-checks")) == n + 4
    g.locator("dialog header button").click()
    to(f"books/month?company={co}")
    g.get_by_role("button", name="Ask to close this month").click()
    g.locator("dialog textarea").fill("The two open sales are followed with the provider")
    g.locator("dialog button.go").click()
    g.wait_for_selector("text=Asked to close this month")
    out(), role(2), to("approvals")
    g.get_by_role("link", name="See the list and decide").click()
    g.get_by_role("button", name="Approve").click()
    g.wait_for_selector("text=This month is closed")
    out(), role(0), to("setup/data")
    g.wait_for_selector("text=Size of the database")
    to("setup/ai")
    g.locator("main select").select_option("local")
    g.get_by_role("button", name="Save").click()
    g.wait_for_selector("text=Open the AI page")
    to("assistant")
    g.locator("main form input").nth(1).fill("small")
    g.get_by_role("button", name="Save in this browser").click()
    g.locator("summary").click()
    g.wait_for_selector("pre")
    assert "Sales by card" in g.locator("pre").inner_text() and "SAMPLE" not in g.locator("pre").inner_text()
    to("setup/lists")
    g.locator("details.list", has_text="Branches").locator("summary").click()
    g.locator("details.list[open] button.link").first.click()
    g.locator("dialog button.bad").click()
    until(g, "!document.querySelector('dialog')")
    g.wait_for_selector("text=not in use")
    g.context.close()


def own_way(browser, home, lang, bad):
    """What a person makes their own: a workbook with several files in it, their hand-made sheet beside the run, the message to a provider, and the order of the page."""
    from openpyxl import Workbook
    g = page(browser, home, lang, (1360, 900), bad)
    g.locator(".roles button").nth(1).click()  # the preparer
    g.wait_for_selector("main table:visible")
    picture = lambda name: PICTURES and g.screenshot(path=PICTURES / f"{lang}-own-{name}.png", full_page=True)
    other = next(x for x in read(g, "runs") if x["company"] == "Sample Fashion")
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        wb = Workbook()
        wb.remove(wb.active)
        for name, rows in {("Kiosk" if lang == "en" else "Booth"): [["transaction_number", "transaction_date", "payment_bank_reference", "payment_transfer_date", "amount", "merchant_fee", "net_amount"], *([f"90000{i}", "2026-04-01", "20260402KIOSKPAY1BANK8800", "2026-04-02", 100 + i, 1, 99 + i] for i in range(4))],
                           ("Blue" if lang == "en" else "Green"): [["Account number", f"00998877665{'1' if lang == 'ar' else '2'}"], [], ["Date", "Description", "Debit", "Credit", "Balance"], ["2026-04-02", "TRANSFER 20260402KIOSKPAY1BANK8800", None, 402, 402]]}.items():
            ws = wb.create_sheet(name)
            for r in rows:
                ws.append(r)
        wb.save(d / "all in one.xlsx")
        g.evaluate("location.hash='/files/new'")
        g.wait_for_selector(".drop input", state="attached")
        g.set_input_files(".drop input", d / "all in one.xlsx")
        until(g, "document.querySelectorAll('.fresh form').length === 2")
        picture("new-source")
        for _ in range(2):
            n = g.locator(".fresh form").count()
            if g.locator(".fresh form").first.locator("select[name=entity_id]").count():
                g.locator(".fresh form").first.locator("select[name=entity_id]").select_option(other["entity_id"])
            g.locator(".fresh form button").first.click()
            until(g, f"document.querySelectorAll('.fresh form').length === {n - 1}")
        until(g, "document.querySelectorAll('.file .sum').length === 2")
        picture("new-source-ready")
        # a sheet made by hand, with one sale left open and one wrong amount
        sales = [x for m in read(g, f"runs/{other['id']}/matches?final=true&step=1") for x in m["lines"] if x["record"] == "pos"][:12]
        wb = Workbook()
        wb.active.append(["Reference", "Amount", "Bank"])
        for i, x in enumerate(sales):
            wb.active.append([x["name"], float(x["amount"]) + (5 if i == 1 else 0), None if i == 0 else float(x["amount"])])
        wb.save(d / "mine.xlsx")
        g.evaluate(f"location.hash='/runs/{other['id']}/compare'")
        g.wait_for_selector(".drop input", state="attached")
        g.set_input_files(".drop input", d / "mine.xlsx")
        until(g, "document.querySelectorAll('main details.list').length >= 3")
        got = [x.replace(",", "") for x in g.locator("main details.list .n").all_inner_texts()]
        if got[:2] != ["1", "1"]:
            bad.append(f"{lang}: the compared sheet shows {got}")
        g.locator("main details.list summary").first.click()
        picture("compared")
        with g.expect_download() as down:
            g.locator("main .acts.start button").first.click()
        if Path(down.value.path()).stat().st_size < 3000:
            bad.append(f"{lang}: the compared file is empty")
    late = next(x for x in read(g, "runs") if x["company"] == "Sample Coffee Shops")
    g.evaluate(f"location.hash='/?company={late['entity_id']}'")
    g.wait_for_selector(".money tbody tr")
    picture("money")
    g.locator(".money button.link").first.click()
    until(g, "document.querySelector('dialog textarea')?.value.length > 100")
    picture("message")
    g.keyboard.press("Escape")
    g.locator(".arrange summary").click()
    first = g.locator(".blocks > div").count()
    g.locator(".arrange input[type=checkbox]").nth(1).click()
    g.locator(".arrange li button").nth(3).click()
    g.locator(".arrange form input").fill("Mine")
    g.locator(".arrange form button").click()
    g.reload()
    g.wait_for_selector(".views a")
    g.wait_for_selector(".money tbody tr")
    if g.locator(".blocks > div").count() != first - 1:
        bad.append(f"{lang}: the page does not remember what is hidden")
    picture("arranged")
    bad.extend(f"no Arabic for: {x}" for x in g.evaluate("[...revenueosMissing]"))
    g.context.close()


def trust(browser, home, lang, bad):
    """Which companies a person sees, which run counts, a run checked again, and the history checked."""
    boss, g = (page(browser, home, lang, (1360, 900), bad) for _ in range(2))
    picture = lambda x, name: PICTURES and x.screenshot(path=PICTURES / f"{lang}-trust-{name}.png", full_page=True)
    boss.locator(".roles button").nth(0).click()  # the administrator
    boss.wait_for_selector("nav")
    g.locator(".roles button").nth(1).click()  # the preparer, who is signed in all the time
    g.wait_for_selector("main table:visible")
    before = len(read(g, "entities"))
    def companies(only):
        boss.evaluate("location.hash='/'"), ready(boss), boss.evaluate("location.hash='/setup/people'"), ready(boss)
        boss.locator("tr", has_text="preparer@sample.test").locator("button").click()
        boss.wait_for_selector("dialog .which")
        boss.locator("dialog .which input[type=radio]").nth(1 if only else 0).click()
        only and boss.locator("dialog .which label", has_text=only).locator("input[type=checkbox]").check()
        picture(boss, "companies" if only else "every-company")
        boss.locator("dialog .which + p button").click()
        until(boss, "!document.querySelector('dialog')")
        ready(boss)
    companies("Sample Fashion")
    picture(boss, "people")
    g.reload(), ready(g)
    if before < 2 or [x["name"] for x in read(g, "entities")] != ["Sample Fashion"] or {x["company"] for x in read(g, "runs")} != {"Sample Fashion"} or "Sample Coffee" in g.locator("main").inner_text():
        bad.append(f"{lang}: a person sees a company that is not theirs")
    picture(g, "one-company")
    companies(None)
    if len(read(g, "entities")) != before:
        bad.append(f"{lang}: the companies did not come back")
    # the same days again: the new run counts, then the person chooses the older one
    old = next(x for x in read(g, "runs") if x["company"] == "Sample Fashion" and x["counts"])
    new = json.loads(g.evaluate("(b)=>fetch('/api/runs',{method:'POST',headers:{'Content-Type':'application/json'},body:b}).then(r=>r.text())", json.dumps({k: old[k] for k in ("entity_id", "date_from", "date_to", "as_of")})))
    g.evaluate("location.hash='/runs'"), ready(g)
    picture(g, "runs")
    g.evaluate(f"location.hash='/runs/{old['id']}'")
    g.locator(".note button").first.click()
    g.locator("dialog textarea").fill("The newer one used a wrong file")
    picture(g, "choose")
    g.locator("dialog form button.go").click()
    until(g, "!document.querySelector('dialog')")
    if not next(x for x in read(g, "runs") if x["id"] == old["id"])["counts"] or next(x for x in read(g, "runs") if x["id"] == new["id"])["counts"]:
        bad.append(f"{lang}: the chosen run does not count")
    g.evaluate(f"location.hash='/runs/{old['id']}/details'")
    g.wait_for_selector("main .act button")
    g.locator("main .act button").last.click()
    until(g, "document.querySelectorAll('main .note').length > 0", 60)
    if read(g, f"runs/{old['id']}")["checked"]["answer"] != "same":
        bad.append(f"{lang}: the run checked again is not the same")
    picture(g, "checked")
    boss.evaluate("location.hash='/log'"), ready(boss)
    boss.locator(".unbroken summary").click()
    boss.locator(".unbroken .act button").click()
    boss.wait_for_selector(".unbroken .seal")
    picture(boss, "history")
    for x in (boss, g):
        bad.extend(f"no Arabic for: {y}" for y in x.evaluate("[...revenueosMissing]"))
        x.context.close()


def connect(browser, home, lang, bad):
    """An accounting system and a sales system are connected, tested, read, and read each morning."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import systems as fake
    boss, g = (page(browser, home, lang, (1360, 900), bad) for _ in range(2))
    picture = lambda x, name: PICTURES and x.screenshot(path=PICTURES / f"{lang}-connect-{name}.png", full_page=True)
    boss.locator(".roles button").nth(0).click(), boss.wait_for_selector("nav")
    g.locator(".roles button").nth(1).click(), g.wait_for_selector("main table:visible")
    source = lambda kind: next(x for x in read(boss, "sources") if x["kind"] == kind and x["id"] not in {k["source_id"] for k in read(boss, "connections") if k["active"]})
    day = "2026-05-10" if lang == "en" else "2026-06-10"
    orders = [{"id": n, "paid_at": f"{day}T0{n}:30:00Z", "store": {"name": "Airport Rd"}, "payments": [{"amount": f"{n}0.50", "rrn": f"77{day[6]}{n}", "type": "visa"}]} for n in range(1, 6)]
    with fake.odoo(fake.books(day=day)) as odoo, fake.shop(orders) as shop:
        boss.evaluate("location.hash='/setup/systems'"), ready(boss)
        picture(boss, "empty")
        for system, kind in (("odoo", "ledger"), ("web", "pos")):
            boss.locator("main > p button.go").click()
            boss.locator("dialog select").nth(0).select_option(source(kind)["id"])
            boss.locator("dialog select").nth(1).select_option(system)
            boss.locator("dialog input[name=address]").fill(odoo.url if system == "odoo" else shop.url + "/orders?from={from}&to={to}")
            boss.locator("dialog input[name='key.key']").fill("odoo-key-1" if system == "odoo" else "web-key-1")
            if system == "web":
                [boss.locator(f"dialog input[name={k}]").fill(v) for k, v in (("rows", "data"), ("each", "payments"), ("next", "links.next"))]
            picture(boss, f"form-{system}")
            boss.locator("dialog form button.go").click()
            until(boss, "!document.querySelector('dialog')"), ready(boss)
        boss.locator("main article .acts button.go").nth(0).click()
        until(boss, "document.querySelectorAll('main article .note .num').length > 0")
        picture(boss, "tested")
        # the test looks at the last seven days, where this shop sold nothing yet: it says so, then it finds the fields
        press = lambda: boss.locator("main article .acts button.go").nth(1).click()
        press(), boss.wait_for_selector("dialog .note"), boss.locator("dialog header button").click()
        from datetime import datetime, timezone
        for o in orders:
            o["was"], o["paid_at"] = o["paid_at"], datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        press(), boss.wait_for_selector("dialog form select[name=date]")
        for k, v in (("date", "paid_at"), ("amount", "payments.amount"), ("reference", "payments.rrn"), ("method", "payments.type"), ("branch", "store.name")):
            boss.locator(f"dialog select[name={k}]").select_option(v)
        picture(boss, "fields")
        boss.locator("dialog form button.go").click()
        until(boss, "!document.querySelector('dialog')"), ready(boss)
        for o in orders:
            o["paid_at"] = o.pop("was")
        picture(boss, "ready")
        # the preparer brings the days
        g.evaluate("location.hash='/files'"), ready(g)
        for n, records in ((0, 7), (1, 5)):
            g.locator(".pull .acts button.go").nth(n).click()
            g.locator("dialog input[name=date_from]").fill(day[:8] + "01"), g.locator("dialog input[name=date_to]").fill(day[:8] + "28")
            n or picture(g, "days")
            g.locator("dialog form button.go").click()
            until(g, f"document.querySelectorAll('.pull')[{n}].querySelector('.tag')")
            got = read(g, "connections")
            got = [k for k in got if k["active"]][n]["pulls"][0]
            if (got["answer"], got["rows_read"]) != ("saved", records):
                bad.append(f"{lang}: the system was not read: {got}")
        g.locator(".pull .acts button:not(.go)").nth(0).click()
        g.locator("dialog form button.go").click()
        until(g, "!document.querySelector('dialog')"), ready(g)
        picture(g, "files")
        if [k["every_day"] for k in read(g, "connections") if k["active"]] != [3, None] or not any(f["file"].startswith("Odoo") for f in read(g, "imports")):
            bad.append(f"{lang}: the daily reading was not kept, or the file is not in the list")
        g.set_viewport_size({"width": 390, "height": 800}), boss.set_viewport_size({"width": 390, "height": 800})
        boss.reload(), ready(boss)
        for x in (g, boss):
            if x.evaluate("document.documentElement.scrollWidth") > 390:
                bad.append(f"{lang} 390: the connected systems are wider than the screen")
        picture(boss, "390"), picture(g, "files-390")
        for _ in range(2):  # closed, so the other language finds the sources free
            boss.locator("main article .acts button.bad").first.click()
            until(boss, "!document.querySelector('main article .act button:disabled')"), ready(boss)
            boss.reload(), ready(boss)
    for x in (g, boss):
        bad.extend(f"no Arabic for: {y}" for y in x.evaluate("[...revenueosMissing]"))
        x.context.close()


def accounts(browser, home, lang, bad):
    """A new person, their first password, their own password, a new role, and an account that is stopped."""
    refused = []
    def open_():
        c = browser.new_context(viewport={"width": 1100, "height": 900})
        g = c.new_page()
        g.on("pageerror", lambda e: bad.append(f"accounts: {e}"))
        g.on("response", lambda r: r.status >= 400 and refused.append((r.status, r.url.rsplit("/api/", 1)[-1])))
        g.add_init_script(f"localStorage.setItem('revenueos-lang','{lang}')")
        g.goto(home)
        g.wait_for_selector("input[type=password]")
        return g
    def fill(g, *values):
        boxes = g.locator("form input:visible, form select:visible")
        for i, v in enumerate(values):
            v is None or (boxes.nth(i).select_option(v) if boxes.nth(i).evaluate("x=>x.tagName") == "SELECT" else boxes.nth(i).fill(v))
        g.locator("form button.go:visible, form button[type=submit]:visible").first.click()
    def picture(g, name):
        bad.extend(f"no Arabic for: {x}" for x in g.evaluate("[...revenueosMissing]"))
        PICTURES and g.screenshot(path=PICTURES / f"{lang}-{name}.png")
    mail = f"new-{lang}@demo.test"
    boss = open_()
    fill(boss, "first@demo.test", "an opening phrase here")
    until(boss, "!!document.querySelector('nav')")
    boss.evaluate("location.hash='/setup/people'")
    ready(boss)
    boss.locator("main button.go").first.click()
    boss.wait_for_selector("dialog form")
    names = boss.locator("dialog form input:not([type=radio]):visible, dialog form select:visible")
    for i in range(names.count()):
        x = names.nth(i)
        x.select_option("preparer") if x.evaluate("x=>x.tagName") == "SELECT" else x.fill("given by the boss" if x.get_attribute("type") == "password" else mail if "mail" in (x.get_attribute("type") or "") + (x.get_attribute("name") or "") else f"New {lang}")
    boss.locator("dialog form button.go").first.click()
    boss.wait_for_selector(f"text={mail}")

    g = open_()
    fill(g, mail, "given by the boss")
    until(g, "document.querySelectorAll('input[type=password]').length===3")
    picture(g, "first-password")
    fill(g, "given by the boss", "only mine from now", "something else here")
    g.wait_for_selector("[role=alert]")
    fill(g, "given by the boss", "only mine from now", "only mine from now")
    until(g, "!!document.querySelector('nav')")
    assert read(g, "me")["must_change"] is False

    row = lambda: boss.locator("tr", has_text=mail).locator("button")
    boss.evaluate("location.hash='/'"), ready(boss), boss.evaluate("location.hash='/setup/people'"), ready(boss)
    row().click()
    boss.wait_for_selector("dialog form")
    picture(boss, "change-person")
    boss.locator("dialog select").select_option("auditor")
    boss.locator("dialog form button.go").first.click()
    until(g, "fetch('/api/me').then(r=>r.status===401)")  # their work stops at once
    until(boss, "!document.querySelector('dialog')")
    row().click()
    boss.locator("dialog button.bad").click()
    until(boss, "!document.querySelector('dialog')")
    until(boss, "fetch('/api/people').then(r=>r.json()).then(x=>x.some(p=>p.email==='" + mail + "'&&!p.active))")
    ready(boss)
    picture(boss, "people")
    g.goto(home)
    g.wait_for_selector("input[type=password]")
    fill(g, mail, "only mine from now")
    g.wait_for_selector("[role=alert]")
    odd = [x for x in refused if x[0] not in (401, 422) or x[0] == 422 and x[1] != "password"]
    bad.extend(f"accounts: {x}" for x in odd)
    g.context.close(), boss.context.close()


if __name__ == "__main__":
    PICTURES and PICTURES.mkdir(parents=True, exist_ok=True)
    trial, home = start()
    installed, real = start("-c", INSTALLED)
    try:
        with sync_playwright() as p, tempfile.TemporaryDirectory() as folder:
            browser, bad = p.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL", "msedge")), []
            if os.environ.get("ONLY_OWN"):  # one part alone, while it is being made
                [globals()[os.environ["ONLY_OWN"] if os.environ["ONLY_OWN"] != "1" else "own_way"](browser, home, lang, bad) for lang in ("en", "ar")]
                sys.exit("\n".join(bad) or 0)
            part, n, tie = os.environ.get("PART", ""), 0, None  # PART=pages, work or rest: three windows can share the whole, each with its own trial
            if part in ("", "pages"):
                n = sum(tour(browser, home, lang, size, bad) for lang in ("en", "ar") for size in ((1360, 900), (390, 800)))
            if part in ("", "work"):
                tie = by_keyboard(browser, home, bad, Path(folder))
            if part in ("", "rest"):
                for lang in ("en", "ar"):
                    own_way(browser, home, lang, bad)
                    trust(browser, home, lang, bad)
                    connect(browser, home, lang, bad)
            if part in ("", "work"):
                by_mouse(browser, home, bad, Path(folder))
            if part in ("", "rest"):
                for lang in ("en", "ar"):
                    accounts(browser, real, lang, bad)
            browser.close()
        print("\n".join(bad) or {"pages": f"{n} pages looked at", "work": f"the whole work done with the keyboard and the mouse, {tie} totals of the exported file equal the run", "rest": "own view, control, connected systems, accounts and passwords checked"}.get(part) or f"{n} pages looked at, the whole work done with the keyboard, {tie} totals of the exported file equal the run, accounts and passwords checked")
        sys.exit(1 if bad else 0)
    finally:
        installed.stdin.close()
        installed.wait(60)
        trial.stdin.close()
        trial.wait(60)
