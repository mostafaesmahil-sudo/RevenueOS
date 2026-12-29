"""Odoo, read through its own interface: /json/2 from version 19, and /jsonrpc before it. Only three questions are ever asked: which fields, how many, and which records."""
from datetime import datetime, time, timedelta, timezone

from .wire import Line, Trouble

PAGE = 2000
WAYS = ("19", "old")


def host(s):
    return s["address"]


class Odoo:
    def __init__(self, s, key):
        self.s, self.key, self.line = s, key["key"], Line(s["address"], [key["key"]])
        self.base, self.user = self.line.u.path.rstrip("/"), None

    def close(self):
        self.line.close()

    def _rpc(self, service, method, *args):
        got = self.line.ask("POST", f"{self.base}/jsonrpc", {"jsonrpc": "2.0", "method": "call", "id": 1, "params": {"service": service, "method": method, "args": args}})
        if not isinstance(got, dict) or got.get("error") or "result" not in got:
            e = got.get("error") if isinstance(got, dict) else {}
            said = self.line.clean((e.get("data") or {}).get("message") or e.get("message") or "") if isinstance(e, dict) else ""
            raise Trouble("Odoo refused the question. The user may not be allowed to read these records", said)
        return got["result"]

    def ask(self, model, method, **what):
        if method not in ("search_read", "search_count", "fields_get"):
            raise ValueError(method)
        company = self.s.get("company")
        what["context"] = {"lang": "en_US", "tz": "UTC", **({"allowed_company_ids": [int(company)]} if company else {})}
        if self.s["way"] == "19":
            return self.line.ask("POST", f"{self.base}/json/2/{model}/{method}", what, {"Authorization": f"bearer {self.key}", **({"X-Odoo-Database": self.s["database"]} if self.s.get("database") else {})})
        db = self.s["database"]
        if self.user is None:
            self.user = self._rpc("common", "login", db, self.s["login"], self.key)
            if not self.user:
                self.user = None
                raise Trouble("The system refused the key. It may be wrong, ended, or not allowed to read these records")
        return self._rpc("object", "execute_kw", db, self.user, self.key, model, method, [], what)

    def all(self, model, domain, fields, order_by_id=True):
        """Every record, by its number: a record that is added meanwhile cannot move the others."""
        last = 0
        while True:
            got = self.ask(model, "search_read", domain=[*domain, ["id", ">", last]], fields=fields, order="id", limit=PAGE)
            if not isinstance(got, list) or any(not isinstance(r, dict) or not isinstance(r.get("id"), int) for r in got) or got and got[0]["id"] <= last:
                raise Trouble("The answer of the system could not be read. Check the address")
            yield from got
            if len(got) < PAGE:
                return
            last = got[-1]["id"]

    def company(self):
        """The one company that is read. With several, a person must say which: they are never mixed."""
        every = list(self.all("res.company", [], ["name", "currency_id"]))
        want = self.s.get("company")
        if not want and len(every) != 1:
            raise Trouble("Odoo holds several companies. Write the number of the one to read", ", ".join(f"{c['id']}: {c['name']}" for c in every))
        one = next((c for c in every if not want or c["id"] == int(want)), None)
        if not one:
            raise Trouble("This company was not found in Odoo", ", ".join(f"{c['id']}: {c['name']}" for c in every))
        return one


def name(v):
    """A link to another record arrives as [number, name]."""
    return v[1] if isinstance(v, list) and len(v) == 2 else "" if v in (False, None) else v


def _utc(day, zone):
    return datetime.combine(day, time(), zone).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _local(v, zone):
    """Odoo keeps the time in UTC. A sale after midnight belongs to the day of the shop."""
    if not v:
        return "", ""
    d = datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(zone)
    return d.date().isoformat(), d.time().isoformat()


def _ledger(o, company, a, z, zone):
    domain = [["company_id", "=", company["id"]], ["parent_state", "=", "posted"], ["date", ">=", a.isoformat()], ["date", "<=", z.isoformat()], ["account_id", "!=", False], ["balance", "!=", 0]]
    accounts = [x.strip() for x in (o.s.get("accounts") or "").split(",") if x.strip()]
    if accounts:
        domain.append(["account_id.code", "in", accounts])
    codes = {r["id"]: r.get("code") or "" for r in o.all("account.account", [], ["code"])}
    cur = name(company["currency_id"])

    def rows():
        for r in o.all("account.move.line", domain, ["date", "account_id", "debit", "credit", "move_name", "ref", "name"]):
            who = r["account_id"][0] if isinstance(r["account_id"], list) else r["account_id"]
            yield {"Date": r["date"], "Account code": codes.get(who) or name(r["account_id"]), "Debit": r["debit"], "Credit": r["credit"], "Document number": name(r["move_name"]), "Reference": name(r["ref"]), "Memo": name(r["name"]), "Currency": cur}
    return rows(), lambda: o.ask("account.move.line", "search_count", domain=domain)


def _till(o, company, a, z, zone):
    has = o.ask("pos.payment", "fields_get", attributes=["type"])
    domain = [["company_id", "=", company["id"]], ["pos_order_id.state", "in", ["paid", "done", "invoiced"]], ["payment_date", ">=", _utc(a, zone)], ["payment_date", "<", _utc(z + timedelta(days=1), zone)], ["amount", "!=", 0]]
    more = [f for f in ("transaction_id", "payment_ref_no", "card_type", "card_brand", "payment_method_authcode", "payment_status", "currency_id") if f in has]
    shops = {r["id"]: name(r["config_id"]) for r in o.all("pos.session", [["company_id", "=", company["id"]]], ["config_id"])}

    def rows():
        for r in o.all("pos.payment", domain, ["payment_date", "amount", "payment_method_id", "pos_order_id", "session_id", *more]):
            day, at = _local(r["payment_date"], zone)
            yield {"Date": day, "Time": at, "Amount": r["amount"], "Branch": shops.get(r["session_id"][0], "") if r["session_id"] else "", "Payment method": name(r["payment_method_id"]), "Card type": name(r.get("card_brand")) or name(r.get("card_type")),
                   "Reference": name(r.get("payment_ref_no")) or name(r.get("transaction_id")), "Approval code": name(r.get("payment_method_authcode")), "Status": name(r.get("payment_status")), "Currency": name(r.get("currency_id")) or name(company["currency_id"]), "Order": name(r["pos_order_id"])}
    return rows(), lambda: o.ask("pos.payment", "search_count", domain=domain)


def _online(o, company, a, z, zone):
    domain = [["company_id", "=", company["id"]], ["state", "=", "done"], ["last_state_change", ">=", _utc(a, zone)], ["last_state_change", "<", _utc(z + timedelta(days=1), zone)], ["amount", "!=", 0]]

    def rows():
        for r in o.all("payment.transaction", domain, ["last_state_change", "amount", "provider_reference", "reference", "provider_id", "currency_id"]):
            day, at = _local(r["last_state_change"], zone)
            yield {"Date": day, "Time": at, "Amount": r["amount"], "Branch": "", "Payment method": name(r["provider_id"]), "Card type": "", "Reference": name(r["provider_reference"]), "Approval code": "", "Status": "", "Currency": name(r["currency_id"]), "Order": name(r["reference"])}
    return rows(), lambda: o.ask("payment.transaction", "search_count", domain=domain)


TITLES = {"ledger": ["Date", "Account code", "Debit", "Credit", "Document number", "Reference", "Memo", "Currency"],
          "pos": ["Date", "Time", "Amount", "Branch", "Payment method", "Card type", "Reference", "Approval code", "Status", "Currency", "Order"]}


def read(s, key, kind, currency, zone, a, z, seen):
    o = Odoo(s, key)
    try:
        rows, count = (_ledger if kind == "ledger" else _online if s.get("what") == "online" else _till)(o, o.company(), a, z, zone)
        out = []
        for r in rows:
            out.append([r[t] for t in TITLES[kind]])
            seen(len(out))
        if count() != len(out):
            raise Trouble("The records changed while they were read. Try again")
        return TITLES[kind], out
    finally:
        o.close()


def test(s, key, kind, currency, zone, a, z):
    o = Odoo(s, key)
    try:
        c = o.company()
        n = (_ledger if kind == "ledger" else _online if s.get("what") == "online" else _till)(o, c, a, z, zone)[1]()
        if name(c["currency_id"]) != currency:
            raise Trouble("The currency of this company is not the currency of the source", f"{c['name']}: {name(c['currency_id'])}, {currency}")
        return {"company": c["name"], "records": n}
    finally:
        o.close()
