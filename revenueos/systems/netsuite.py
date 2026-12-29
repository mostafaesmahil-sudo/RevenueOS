"""NetSuite, read with SuiteQL: one question for the posted lines of the ledger. The program can only read, whatever the role allows."""
import base64, hashlib, hmac, json, re, secrets, time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode

from .wire import Line, Trouble

PAGE = 1000
WAYS = ("m2m", "tba")
ACCOUNT = re.compile(r"[A-Za-z0-9]+([_-][A-Za-z0-9]+)?")


def host(s):
    return f"https://{s['account'].lower().replace('_', '-')}.suitetalk.api.netsuite.com"


def make_key():
    """A private key that stays here, and the certificate that the person gives to NetSuite. NetSuite accepts one for two years at most."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as se
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    k, now = rsa.generate_private_key(65537, 4096), datetime.now(timezone.utc)
    who, until = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RevenueOS")]), now + timedelta(days=725)
    c = x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(k.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1)).not_valid_after(until).sign(k, hashes.SHA256())
    return {"private": k.private_bytes(se.Encoding.PEM, se.PrivateFormat.PKCS8, se.NoEncryption()).decode()}, {"certificate": c.public_bytes(se.Encoding.PEM).decode(), "until": until.date().isoformat()}


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def signed(s, private, to, now=None):
    """The short letter that proves who is asking. Its form is the one in NetSuite's own guide."""
    from cryptography.hazmat.primitives import hashes, serialization as se
    from cryptography.hazmat.primitives.asymmetric import padding
    now = int(now or time.time())
    part = ".".join(_b64(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "PS256", "kid": s["certificate_id"]}, {"iss": s["client"], "scope": "rest_webservices", "aud": to, "iat": now, "exp": now + 1800}))
    return f"{part}.{_b64(se.load_pem_private_key(private.encode(), None).sign(part.encode(), padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256()))}"


def oauth1(s, key, method, url, query, now=None, once=None):
    """The older way: every question carries its own signature."""
    e = lambda x: quote(str(x), safe="-._~")
    p = {"oauth_consumer_key": key["consumer_key"], "oauth_token": key["token"], "oauth_signature_method": "HMAC-SHA256", "oauth_timestamp": str(int(now or time.time())), "oauth_nonce": once or secrets.token_hex(12), "oauth_version": "1.0"}
    base = "&".join(map(e, (method, url, "&".join(sorted(f"{e(k)}={e(v)}" for k, v in {**p, **query}.items())))))
    p["oauth_signature"] = base64.b64encode(hmac.new(f"{e(key['consumer_secret'])}&{e(key['token_secret'])}".encode(), base.encode(), hashlib.sha256).digest()).decode()
    return "OAuth " + ", ".join(f'{k}="{e(v)}"' for k, v in {"realm": s["account"].upper().replace("-", "_"), **p}.items())


class NetSuite:
    def __init__(self, s, key):
        self.s, self.key, self.root, self.token, self.since = s, key, host(s), "", 0
        self.line = Line(self.root, list(key.values()))

    def close(self):
        self.line.close()

    def _headers(self, path, query):
        if self.s["way"] == "tba":
            return {"Prefer": "transient", "Authorization": oauth1(self.s, self.key, "POST", self.root + path, query)}
        if not self.s.get("certificate_id"):
            raise Trouble("Give the certificate to NetSuite first, then write the certificate number here")
        if not self.token or time.time() - self.since > 3000:
            to = "/services/rest/auth/oauth2/v1/token"
            got = self.line.ask("POST", to, urlencode({"grant_type": "client_credentials", "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer", "client_assertion": signed(self.s, self.key["private"], self.root + to)}).encode())
            if not isinstance(got, dict) or not isinstance(got.get("access_token"), str):
                raise Trouble("The answer of the system could not be read. Check the address")
            self.token, self.since = got["access_token"], time.time()
            self.line.secrets.append(self.token)
        return {"Prefer": "transient", "Authorization": f"Bearer {self.token}"}

    def ask(self, sql, *params):
        path, query = "/services/rest/query/v1/suiteql", {"limit": PAGE}
        first = self._headers(path, query)  # asked before the question, on the same line
        got = self.line.ask("POST", f"{path}?{urlencode(query)}", {"q": sql, "params": [str(p) for p in params]}, first if self.s["way"] == "m2m" else lambda: self._headers(path, query))
        if not isinstance(got, dict) or not isinstance(got.get("items"), list):
            raise Trouble("The answer of the system could not be read. Check the address")
        return [{k.lower(): v for k, v in r.items()} for r in got["items"]]


FROM = """from transactionaccountingline tal inner join transaction t on t.id = tal.transaction inner join transactionline tl on tl.transaction = tal.transaction and tl.id = tal.transactionline inner join account a on a.id = tal.account
 where t.posting = 'T' and tal.posting = 'T' and tal.accountingbook = ? and nvl(tal.amount, 0) <> 0 and t.trandate >= to_date(?, 'YYYY-MM-DD') and t.trandate <= to_date(?, 'YYYY-MM-DD')"""
TITLES = ["Date", "Account code", "Debit", "Credit", "Document number", "Reference", "Memo", "Type"]


def _where(s, a, z):
    w, p = FROM, [s.get("book") or 1, a.isoformat(), z.isoformat()]
    if int(s["subsidiary"]):
        w, p = w + " and tl.subsidiary = ?", [*p, s["subsidiary"]]
    accounts = [x.strip() for x in (s.get("accounts") or "").split(",") if x.strip()]
    if accounts:
        w, p = w + f" and a.acctnumber in ({', '.join('?' * len(accounts))})", [*p, *accounts]
    return w, p


def _company(n, currency):
    """The books of one company only, in the currency of the source."""
    if not int(n.s["subsidiary"]):
        return ""
    got = n.ask("select s.name as name, c.symbol as symbol from subsidiary s left join currency c on c.id = s.currency where s.id = ?", n.s["subsidiary"])
    if not got:
        raise Trouble("This company was not found in NetSuite")
    if got[0].get("symbol") and got[0]["symbol"] != currency:
        raise Trouble("The currency of this company is not the currency of the source", f"{got[0].get('name')}: {got[0]['symbol']}, {currency}")
    return got[0].get("name") or ""


def read(s, key, kind, currency, zone, a, z, seen):
    n = NetSuite(s, key)
    try:
        _company(n, currency)
        where, params = _where(s, a, z)
        ref = "t.otherrefnum"
        try:
            n.ask("select otherrefnum from transaction where rownum <= 1")
        except Trouble as e:
            if "answer 400" not in e.said:
                raise
            ref = "null"  # an account where this field is not open
        out, at = [], (0, -1)
        while True:  # by the number of the line, so no page can miss a line, and the limit of 100,000 is never met
            got = n.ask(f"""select * from (select tal.transaction as tran_id, tal.transactionline as line_no, to_char(t.trandate, 'YYYY-MM-DD') as entry_day, nvl(a.acctnumber, to_char(a.id)) as account_code, tal.debit as debit_amount, tal.credit as credit_amount, t.tranid as doc_no, {ref} as ref_no, nvl(tl.memo, t.memo) as memo_text, t.type as tran_type
 {where} and (tal.transaction > ? or (tal.transaction = ? and tal.transactionline > ?)) order by tal.transaction, tal.transactionline) where rownum <= {PAGE}""", *params, at[0], at[0], at[1])
            for r in got:
                out.append([r.get(k) for k in ("entry_day", "account_code", "debit_amount", "credit_amount", "doc_no", "ref_no", "memo_text", "tran_type")])
            seen(len(out))
            if len(got) < PAGE:
                break
            was, at = at, (int(got[-1]["tran_id"]), int(got[-1]["line_no"]))
            if at <= was:
                raise Trouble("The answer of the system could not be read. Check the address")
        if _count(n, where, params) != len(out):
            raise Trouble("The records changed while they were read. Try again")
        return TITLES, out
    finally:
        n.close()


def _count(n, where, params):
    got = n.ask(f"select count(*) as n {where}", *params)
    return int(got[0]["n"]) if got else 0


def test(s, key, kind, currency, zone, a, z):
    n = NetSuite(s, key)
    try:
        return {"company": _company(n, currency), "records": _count(n, *_where(s, a, z))}
    finally:
        n.close()
