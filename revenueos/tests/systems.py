"""Invented systems that answer the way the guides of Odoo and NetSuite say. They check who asks and what is asked, so a wrong question fails here."""
import base64, json, re, sqlite3, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit


class Site:
    """answer(method, path, headers, body) gives (status, object) or (status, object, more headers)."""
    def __init__(self, answer):
        self.asked, site = [], self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                site.asked.append((self.command, self.path, dict(self.headers), body))
                status, got, *more = answer(self.command, self.path, self.headers, body)
                data = got if isinstance(got, bytes) else json.dumps(got).encode()
                self.send_response(status)
                for k, v in (more[0] if more else {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_POST = do_GET

            def log_message(self, *a):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.http.shutdown(), self.http.server_close()


# ------------------------------------------------------------ Odoo
def fits(tables, model, r, rule):
    f, op, want = rule
    v = r
    for part in f.split("."):
        v = v.get(part)
        if isinstance(v, list) and part != f.split(".")[-1]:
            v = next(x for x in tables[{"account_id": "account.account", "pos_order_id": "pos.order"}[part]] if x["id"] == v[0])
    v = v[0] if isinstance(v, list) else v
    return {"=": lambda: v == want, "!=": lambda: v != want, ">": lambda: v > want, ">=": lambda: v >= want, "<": lambda: v < want, "<=": lambda: v <= want, "in": lambda: v in want}[op]()


def odoo(tables, key="odoo-key-1", way="19", db="shop", login="reader@example.test"):
    def do(model, method, what):
        assert method in ("search_read", "search_count", "fields_get"), method  # nothing that writes
        rows = tables.get(model)
        if rows is None:
            return 404, {"name": "werkzeug.exceptions.NotFound", "message": f"the model '{model}' does not exist"}
        if method == "fields_get":
            return 200, {f: {"type": "char"} for r in rows for f in r}
        got = sorted((r for r in rows if all(fits(tables, model, r, d) for d in what["domain"])), key=lambda r: r["id"])
        if method == "search_count":
            return 200, len(got)
        assert what["order"] == "id"
        return 200, [{"id": r["id"], **{f: r[f] for f in what["fields"]}} for r in got[: what["limit"]]]

    def answer(method, path, headers, body):
        ask = json.loads(body)
        if way == "19":
            if headers.get("Authorization") != f"bearer {key}":
                return 401, {"name": "werkzeug.exceptions.Unauthorized", "message": "Invalid apikey", "arguments": ["Invalid apikey", 401], "context": {}, "debug": "..."}
            _, json_, two, model, call = path.split("/")
            assert (method, json_, two) == ("POST", "json", "2")
            return do(model, call, ask)
        if path != "/jsonrpc":
            return 404, b"<html>not here</html>"
        p, ok = ask["params"], lambda r: (200, {"jsonrpc": "2.0", "id": ask["id"], "result": r})
        if p["service"] == "common":
            return ok(7 if p["args"] == [db, login, key] else False)
        d, user, k, model, call, args, what = p["args"]
        assert (d, user, k, args) == (db, 7, key, [])
        status, got = do(model, call, what)
        return ok(got) if status == 200 else (200, {"jsonrpc": "2.0", "id": ask["id"], "error": {"code": 200, "message": "Odoo Server Error", "data": {"message": got["message"]}}})
    return Site(answer)


def books(n=6, day="2026-03-10"):
    """Posted entries of a sales account and a bank account, one draft, one of another company, and one of another month."""
    company = [{"id": 1, "name": "Invented Shops", "currency_id": [148, "SAR"]}]
    accounts = [{"id": 11, "code": "120100", "name": "Card sales"}, {"id": 12, "code": "110200", "name": "Bank"}]
    line = lambda i, **v: {"id": i, "date": day, "account_id": [11, "120100 Card sales"], "debit": 0.0, "credit": 0.0, "balance": 1.0, "move_name": f"INV/{i:05}", "ref": False, "name": f"Sales; day {i} | card", "company_id": [1, "Invented Shops"], "parent_state": "posted", **v}
    rows = [line(i, debit=round(100.1 * i, 2)) for i in range(1, n + 1)]
    rows += [line(n + 1, account_id=[12, "110200 Bank"], debit=250.55), line(n + 2, parent_state="draft", debit=9.0), line(n + 3, company_id=[2, "Other"], debit=8.0), line(n + 4, date="2026-04-02", debit=7.0)]
    return {"res.company": company, "account.account": accounts, "account.move.line": rows}


def till(times):
    """Card payments of one shop. The time is UTC, as Odoo keeps it."""
    return {"res.company": [{"id": 1, "name": "Invented Shops", "currency_id": [148, "SAR"]}], "pos.order": [{"id": 5, "state": "paid"}, {"id": 6, "state": "draft"}], "pos.session": [{"id": 3, "config_id": [9, "Branch"], "company_id": [1, "x"]}],
            "pos.payment": [{"id": i, "payment_date": at, "amount": a, "payment_method_id": [2, "Card"], "pos_order_id": [o, f"Order {i}"], "session_id": [3, "S3"], "transaction_id": ref, "card_type": "visa", "payment_status": "done" if ref else False, "company_id": [1, "x"], "currency_id": [148, "SAR"]} for i, (at, a, ref, o) in enumerate(times, 1)]}


# ------------------------------------------------------------ NetSuite
class Netsuite:
    """Runs the very question on a small database, so the order, the pages and the conditions are really tried."""
    def __init__(self, lines, certificate="", secrets=None, currency="SAR", no_reference=False):
        self.certificate, self.secrets, self.tokens, self.no_reference = certificate, secrets, [], no_reference
        self.db = d = sqlite3.connect(":memory:", check_same_thread=False)
        self.lock = threading.Lock()
        d.create_function("nvl", 2, lambda a, b: b if a is None else a)
        d.create_function("to_date", 2, lambda v, f: v), d.create_function("to_char", 1, lambda v: str(v)), d.create_function("to_char", 2, lambda v, f: v)
        d.executescript('''create table "transaction" (id int, trandate text, tranid text, memo text, type text, posting text, otherrefnum text); create table transactionline ("transaction" int, id int, subsidiary int, memo text);
          create table transactionaccountingline ("transaction" int, transactionline int, account int, debit real, credit real, amount real, posting text, accountingbook int); create table account (id int, acctnumber text); create table subsidiary (id int, name text, currency int); create table currency (id int, symbol text);
          insert into account values (1, '120100'), (2, '110200'), (3, null); insert into subsidiary values (4, 'Invented Shops', 1), (5, 'Other', 1);''')
        d.execute("insert into currency values (1, ?)", [currency])
        for i, (day, account, amount, sub) in enumerate(lines, 1):
            d.execute('insert into "transaction" values (?, ?, ?, ?, ?, ?, ?)', [i // 2, day, f"JE{i // 2}", "header", "Journal", "T", None]) if i % 2 == 0 or i == 1 else None
            d.execute("insert into transactionline values (?, ?, ?, ?)", [i // 2, i, sub, f"line {i}"])
            d.execute("insert into transactionaccountingline values (?, ?, ?, ?, ?, ?, 'T', 1)", [i // 2, i, account, amount if amount > 0 else None, -amount if amount < 0 else None, amount])

    def answer(self, method, path, headers, body):
        u = urlsplit(path)
        if u.path.endswith("/oauth2/v1/token"):
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import padding
            f = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            assert f["grant_type"] == "client_credentials" and f["client_assertion_type"].endswith(":jwt-bearer") and headers["Content-Type"] == "application/x-www-form-urlencoded"
            open_ = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
            head, said, sign = f["client_assertion"].split(".")
            x509.load_pem_x509_certificate(self.certificate().encode()).public_key().verify(open_(sign), f"{head}.{said}".encode(), padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())
            head, said = json.loads(open_(head)), json.loads(open_(said))
            assert head == {"typ": "JWT", "alg": "PS256", "kid": "cert-7"} and said["iss"] == "client-1" and said["scope"] == "rest_webservices" and said["aud"].endswith(u.path) and 0 < said["exp"] - said["iat"] < 3600
            self.tokens.append(f"token-{len(self.tokens)}")
            return 200, {"access_token": self.tokens[-1], "expires_in": 3600, "token_type": "bearer"}
        assert method == "POST" and u.path == "/services/rest/query/v1/suiteql" and headers["Prefer"] == "transient"
        if self.secrets:
            from revenueos.systems import netsuite
            p = dict(re.findall(r'(\w+)="([^"]*)"', headers["Authorization"]))
            again = netsuite.oauth1({"account": p["realm"]}, self.secrets, "POST", f"http://{headers['Host']}{u.path}", {k: v[0] for k, v in parse_qs(u.query).items()}, p["oauth_timestamp"], p["oauth_nonce"])
            if again != headers["Authorization"]:
                return 401, {"title": "Unauthorized", "status": 401, "o:errorDetails": [{"detail": "Invalid login attempt.", "o:errorCode": "INVALID_LOGIN"}]}
        elif headers.get("Authorization") != f"Bearer {self.tokens[-1] if self.tokens else ''}":
            return 401, {"o:errorDetails": [{"detail": "Invalid login attempt."}]}
        ask = json.loads(body)
        sql = ask["q"]
        assert re.match(r"select ", sql) and not re.search(r"\b(insert|update|delete|drop)\b", sql) and all(isinstance(x, str) for x in ask["params"])
        if self.no_reference and "otherrefnum" in sql:
            return 400, {"o:errorDetails": [{"detail": "Field 'otherrefnum' for record 'transaction' was not found."}]}
        sql = re.sub(r"where rownum <= (\d+)", r"limit \1", sql)
        sql = re.sub(r"\btransaction\b", '"transaction"', sql)
        with self.lock:
            c = self.db.execute(sql, [int(x) if x.lstrip("-").isdigit() and len(x) < 6 else x for x in ask["params"]])
            rows = [{**{k[0]: str(v) for k, v in zip(c.description, r) if v is not None}, "links": []} for r in c.fetchall()]
        size = int(parse_qs(u.query)["limit"][0])
        assert len(rows) <= size
        return 200, {"links": [], "count": len(rows), "hasMore": False, "items": rows, "offset": 0, "totalResults": len(rows)}


def shop(orders, key="web-key-1", size=2):
    """A sales system with pages: orders, each with its payments."""
    def answer(method, path, headers, body):
        if headers.get("Authorization") != f"Bearer {key}":
            return 403, {"message": "Forbidden"}
        q = {k: v[0] for k, v in parse_qs(urlsplit(path).query).items()}
        n = int(q.get("page", 1))
        got = [o for o in orders if q["from"] <= o["paid_at"][:10] <= q["to"]]
        return 200, {"data": got[(n - 1) * size: n * size], "links": {"next": f"/orders?from={q['from']}&to={q['to']}&page={n + 1}" if len(got) > n * size else None}}
    return Site(answer)
