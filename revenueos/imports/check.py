"""Reads the meaning of a file, row by row. Pure: no database and no clock of its own.
Every row that is not blank ends in exactly one place: accepted, warned, rejected or ignored by a named rule."""
import hashlib, re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal as D

from ..core.money import CURRENCIES, Money, MoneyError
from . import columns as col, files, values as val
from .values import Bad

VERSION = "5"
VAT = {"SA": D("0.15"), "AE": D("0.05"), "BH": D("0.10"), "OM": D("0.05"), "EG": D("0.14"), "JO": D("0.16")}
TOTAL = re.compile(r"^\s*(grand\s*|sub\s*-?)?totals?\b|^\s*(ال)?[اإ]جمالي|^\s*(ال)?مجموع", re.I)
FILTERS = re.compile(r"\s*applied filters\b|\s*no filters applied", re.I)
OPENING = re.compile(r"\b(opening|beginning|closing|ending) balance\b|balance (brought|carried) forward|رصيد (افتتاحي|ختامي|أول|اخر|آخر)|الرصيد الافتتاحي", re.I)
KINDS = (("chargeback", r"charge\s*-?back|اعتراض"), ("reversal", r"revers|void|cancel|الغاء|إلغاء|ملغ|عكس"), ("refund", r"refund|return|credit voucher|مرتجع|استرداد|استرجاع"))
CANCELLED = re.compile(r"void|cancel|الغاء|إلغاء|ملغ", re.I)
GIVEN_BACK = re.compile(r"revers|عكس|re-?present", re.I)  # with a refund or a chargeback: the money comes in again
SCHEMES = (("mada", r"mada|\bspan\b|\bp1\b|\bgcc\b|\bgccnet\b|\bgulf\b|مدى"), ("mastercard", r"master|\bmc\b|ماستر"), ("visa", r"visa|\bvc\b|فيزا"), ("amex", r"amex|american express|\bax\b"), ("meeza", r"meeza|ميزة"), ("cash", r"\bcash\b|نقد|كاش"), ("delivery", r"\bdelivery\b|توصيل"))
NOT_CARD = ("cash", "delivery")
CATEGORIES = (("international", r"\binternational\b|\bforeign\b|\bcross.?border\b|دولي"), ("commercial", r"\bcommercial\b|\bcorporate\b|\bbusiness\b"), ("prepaid", r"\bprepaid\b|مسبقة"), ("debit", r"\bdebit\b|خصم"), ("credit", r"\bcredit\b|ائتمان"))
APPROVED = re.compile(r"\s*(approved|success|accepted|captured|authori[sz]ed|honou?red|paid|settled|complete|ok\b|0{1,5}$|10\d{3}$)", re.I)  # in a column of answers from the bank, everything else is a refusal
UTC = re.compile(r"\b(utc|gmt)\b", re.I)
HOURS = {"SA": 3, "KW": 3, "BH": 3, "QA": 3, "IQ": 3, "YE": 3, "JO": 3, "AE": 4, "OM": 4}  # these do not change their clocks
DECLINED = re.compile(r"declin|reject|failed|unsuccess|not approved|مرفوض|فاشل", re.I)
CARD_TITLE = re.compile(r"\bpan\b|\bcards? ?(number|num|no|nbr|nr)\b|^cards?$|\bcc\b( ?(number|num|no)\b)?|\bcc(num|number|no)\b|credit ?card$|رقم (ال)?بطاقه|رقم (ال)?كارت")
SETTLED_TITLE = re.compile(r"(is )?settled( y n)?|settlement status")
SECRET_TITLE = re.compile(r"\bcvv2?\b|\bcvc2?\b|\bcav2\b|security code|\bpin\b|track ?[12]\b|رمز الامان")


class NoTitles(files.ReadError):
    """Nothing in the file looks like the titles of this kind of file. A person can point at them."""


class Refused(ValueError):
    """The whole file is refused and nothing is kept."""


@dataclass
class Context:
    """What the platform already knows about where the file comes from."""
    side: str
    currency: str | None = None
    country: str = "SA"
    today: date = field(default_factory=date.today)
    account: str = ""  # the ledger account, when the file is for one account and does not name it


@dataclass(slots=True)  # there can be hundreds of thousands
class Row:
    sheet: str
    no: int
    cells: dict
    quality: str = "accepted"
    reasons: list = field(default_factory=list)
    amount: Money | None = None
    unknown_amount: D | None = None   # readable, but in no known currency
    print: str = ""
    strong: bool = False
    txn: dict | None = None
    cancelled: list | None = None    # its own words say it was cancelled: [is it a refund, the parts of its fingerprint]


@dataclass
class Checked:
    names: list
    mapping: dict
    rows: list
    notes: dict
    skipped: int


def top_rows(sheets):
    """The first rows of the file, so that a person can point at the titles. Long numbers are hidden: they may be card numbers."""
    hide = lambda c: "…" if val.holds_whole_card(s := re.sub(r"\d(?:[ -]?\d){11,}", lambda m: "…" + m[0][-4:], val.text(c).strip())) else s[:40]
    return [{"sheet": t, "row": no, "cells": [hide(c) for c in _trim(r)[:12]]} for t, rows in sheets[:5] for no, r in [x for x in rows[:40] if any(not val.blank(c) for c in x[1])][:15]]


def likely_titles(sheets):
    """When no title is known: the first row of the longest sheet with the most words in it."""
    sheet = max(sheets, key=lambda s: len(s[1]), default=None)
    words = lambda r: sum(isinstance(c, str) and bool(re.search(r"[^\W\d_]", c)) for c in r)
    best = max(sheet[1][:40], key=lambda x: words(x[1]), default=None) if sheet else None
    return [sheet[0], best[0]] if best and words(best[1]) >= 2 else None


def table(sheets, side, at=None):
    """The sheet that looks most like this kind of file, together with the sheets that continue it. at: the sheet and the row of the titles, when a person showed them."""
    found, plain = [], lambda r: [col.norm(c) for c in _trim(r)]
    if at and not (isinstance(at, (list, tuple)) and len(at) == 2):
        raise Refused("The row of the titles is not clear")
    want = at and next((plain(r) for t, rows in sheets if t == at[0] for no, r in rows if no == at[1]), None)
    for title, rows in sheets:
        if at:
            i = next((k for k, (no, r) in enumerate(rows) if (no == at[1] if title == at[0] else k < 40 and plain(r) == want)), None) if want else None
            n, i = (99 if title == at[0] else 98, i) if i is not None else (0, 0)
        else:
            n, i = col.header(rows, side)
        body = sum(any(not val.blank(c) for c in r) for _, r in rows[i + 1:]) if n else sum(any(not val.blank(c) for c in r) for _, r in rows)
        found.append((n, body, title, rows, i))
    best = max(found, key=lambda f: (f[0], f[1]), default=None)
    if not best or best[0] < 2 or not best[1]:
        raise NoTitles("No table with known column titles was found in this file. Choose the row that holds the titles, then say what each column is.")
    same = lambda f: f[0] and plain(f[3][f[4]][1]) == plain(best[3][best[4]][1])
    parts = [f for f in found if same(f)]
    width = max(len(r) for f in parts for _, r in f[3][f[4]:])
    above = [val.text(c) for f in parts for _, r in f[3][:f[4]] for c in r if not val.blank(c)]
    return col.titles(best[3][best[4]][1], width), [(f[2], f[3][f[4] + 1:]) for f in parts], len(above), [{"sheet": f[2], "rows": f[1]} for f in found if not same(f) and f[1]]


def _trim(cells):
    cells = list(cells)
    while cells and cells[-1] in (None, ""):
        cells.pop()
    return cells


def title_words(name):
    """CardNumber, card_number and Card-Number are the same title."""
    return col.norm(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(name)))


def guard_cards(names, column):
    """Full card numbers and security codes are never stored. The message names the column, never a value."""
    for name in names:
        title, seen = title_words(name), {val.text(v).strip() for v in column(name) if not val.blank(v)}
        if seen and SECRET_TITLE.search(title):
            raise Refused(f'The column "{name}" holds card security data. Remove it from the file. Nothing was stored.')
        runs = {re.sub(r"[ -]", "", m) for s in seen for m in re.findall(r"(?<![\d*xX])[2-6](?:[ -]?\d){12,18}(?![\d*xX])", s.translate(val.DIGITS))}
        good = sum(map(val.luhn, runs))
        card = CARD_TITLE.search(title)
        if good and (card or (len(runs) >= 3 and good >= 0.9 * len(runs))) or (any(map(val.holds_whole_card, seen)) if card else val.many_cards(seen)):
            raise Refused(f'The column "{name}" holds full card numbers. Keep only the last four digits, then import it again. Nothing was stored.')


def scheme(word):
    """The card network, or "cash" or "delivery". An unknown word stays empty."""
    return next((k for k, rx in SCHEMES if re.search(rx, word, re.I)), "")


def category(word):
    """What kind of card it is, when the file says so. It decides the rate in many contracts, so it is never guessed."""
    return next((k for k, rx in CATEGORIES if re.search(rx, word, re.I)), "")


def _kind(word, amount):
    for k, rx in KINDS:
        if re.search(rx, word, re.I):
            return k
    return "refund" if amount < 0 else "sale"


def _empty(names, parts):
    """The titles with nothing under them."""
    full = {i for _, rows in parts for _, r in rows for i, c in enumerate(r) if c is not None and c != ""}
    return {n for i, n in enumerate(names) if i not in full}


def check(sheets, hidden, ctx, mapping=None):
    mapping = {"columns": None, "day_first": None, "decimal_comma": None, "fee_includes_vat": None, "title_row": None, **(mapping or {})}
    names, parts, above, others = table(sheets, ctx.side, mapping["title_row"])
    columns = mapping["columns"] = {**dict.fromkeys(col.FIELDS[ctx.side]), **mapping["columns"]} if mapping["columns"] else col.guess(names, ctx.side, _empty(names, parts))
    wrong = [f for f, c in columns.items() if f not in col.FIELDS[ctx.side] or (c and c not in names)]
    if wrong:
        raise Refused(f"These column choices do not fit the file: {', '.join(wrong)}")
    gaps = col.missing(columns, ctx.side)
    if gaps:
        raise Refused(f"Please choose the column for: {', '.join(gaps)}")
    at = {n: i for i, n in enumerate(names)}
    raw = [(t, no, r) for t, rows in parts for no, r in rows]
    column = lambda n: (r[at[n]] for _, _, r in raw if at[n] < len(r))
    guard_cards(names, column)
    get = lambda r, f: r[at[columns[f]]] if columns.get(f) and at[columns[f]] < len(r) else None
    notes = {"title_cells_above": above}
    if others:
        notes["sheets_not_used"] = others
    if hidden:
        notes["hidden_sheets"] = hidden
    # ---- questions that only the whole column can answer
    order, commas = {}, {}
    for f in ("date", "posting"):
        if columns.get(f):
            order[f], how = val.day_first(column(columns[f]))
            if mapping["day_first"] is not None:
                order[f] = mapping["day_first"]
            elif how in ("assumed", "mixed"):
                notes.setdefault("date_order", {})[columns[f]] = how
    for f in ("amount", "credit", "debit", "fee", "vat", "net", "balance"):
        if columns.get(f):
            commas[f] = "decimal" if mapping["decimal_comma"] else "unclear" if mapping["decimal_comma"] is None and val.comma_trouble(column(columns[f])) else None
    known, same_money = {}, {}
    second = next((n for n in col.ranked(names, ctx.side, "batch") if n not in columns.values()), None) if columns.get("batch") else None  # some rows carry only the other number of their payment

    def once(f, how, v, *more):
        """Work out each repeated value once."""
        k = (f, type(v), v)
        if k not in known:
            try:
                known[k] = how(v, *more), None
            except Bad as e:
                known[k] = None, str(e)
        return known[k]
    number = lambda r, f: (None, "") if val.blank(get(r, f)) else once(f, val.amount, get(r, f), commas.get(f))
    away = HOURS.get(ctx.country) if ctx.side in ("pos", "provider") and not columns.get("time") and UTC.search(columns["date"] or "") else None  # a sale after midnight belongs to the day of the shop
    if away:
        notes["hours_added"] = away
    minus_credits = False
    if ctx.side == "ledger" and columns["credit"]:
        signs = {v < 0 for v, e in (number(r, "credit") for _, _, r in raw) if v and not e}
        minus_credits = signs == {True}
    signed = ctx.side in ("pos", "provider") and any(v and v < 0 for v, _ in (number(r, "amount") for _, _, r in raw))  # this file writes what goes out with a minus
    out, skipped = [], 0
    settled = next((at[n] for n in names if SETTLED_TITLE.fullmatch(col.norm(n))), None) if ctx.side == "provider" else None
    rest = [n for n in names if n not in {c for f, c in columns.items() if c and f not in ("reference",)}]
    for sheet, no, r in raw:
        if all(val.blank(c) for c in r):
            skipped += 1
            continue
        row = Row(sheet, no, {n: val.text(r[i]) for n, i in at.items() if i < len(r) and not (r[i] is None or r[i] == "")})
        out.append(row)
        warn, bad = row.reasons.append, []
        # date
        when, fault = (None, "no_date") if val.blank(get(r, "date")) else once("date", val.moment, get(r, "date"), order["date"])
        if fault:
            bad.append(fault)
        # amount
        if ctx.side in ("bank", "ledger") and columns["credit"]:
            (cr, e1), (dr, e2) = number(r, "credit"), number(r, "debit")
            fault = e1 or e2
            if ctx.side == "ledger":  # a debit is money in; a minus takes back what was written, unless the whole column carries it
                value = None if fault or (cr is None and dr is None) else (dr or D(0)) - (-(cr or D(0)) if minus_credits else cr or D(0))
            else:
                value = None if fault or (cr is None and dr is None) else (cr or D(0)) - abs(dr or D(0))
            if not fault and cr and dr:
                fault, value = "both_sides", None
        else:
            value, fault = number(r, "amount")
        if value is None:
            bad.append(fault or "no_amount")
        elif not value:
            bad.append("zero")
        # currency
        cur = val.text(get(r, "currency")).strip().upper() if columns.get("currency") else ""
        cur = {"SR": "SAR", "ريال": "SAR", "ر.س": "SAR"}.get(cur, cur) or ctx.currency
        first = val.text(get(r, "type")).strip() if columns.get("type") else ""
        word = f"{first} {val.text(get(r, 'state')).strip()}".strip() if columns.get("state") else first
        kind = "other" if ctx.side in ("bank", "ledger") else _kind(word, value or D(0))
        if value is not None:
            against = "chargeback" if kind == "chargeback" or re.search("re-?present", word, re.I) else "refund" if re.search(KINDS[2][1], word, re.I) else ""
            if against and GIVEN_BACK.search(word) or against == "chargeback" and CANCELLED.search(word):  # a refund or a chargeback that was taken back: money in, so the sign of the file stays
                kind = "chargeback" if against == "chargeback" else "reversal"
                if value < 0:
                    warn("direction")
            elif kind != "other" and CANCELLED.search(word):  # decided when the whole file is known
                row.cancelled, kind = [against == "refund"], "reversal"
            else:
                if value > 0 and (kind == "reversal" and signed or kind == "refund" and first and not re.search(KINDS[2][1], first, re.I)):
                    warn("direction")
                value = -abs(value) if kind in ("refund", "reversal", "chargeback") else value
            if cur not in CURRENCIES:
                bad.append("currency")
                row.unknown_amount = value
            else:
                try:
                    row.amount = same_money.get((value, cur)) or same_money.setdefault((value, cur), Money.of(value, cur))
                except MoneyError:
                    bad.append("decimals")
                    row.amount = Money.rounded(value, cur)
        # rows that are not transactions
        empty = {"no_amount", "zero"} & set(bad)
        rule = ""
        if when is None and any(isinstance(c, str) and TOTAL.search(c) for c in r[:3]):
            rule = "total_row"
        elif when is None and sum(not val.blank(c) for c in r) == 1 and any(isinstance(c, str) and FILTERS.match(c) for c in r):
            rule = "text_only"  # the note that a reporting tool writes under its table
        elif empty and number(r, "balance")[0] is not None:
            rule = "balance_line"
        elif {"no_date", "no_amount"} <= set(bad):
            rule = "text_only"
        elif settled is not None and settled < len(r) and re.fullmatch(r"y|yes|settled|true|1", val.text(r[settled]).strip(), re.I) and columns.get("posting") and not val.blank(get(r, "posting")) and _refused(word, columns, get, r):
            warn("settled_anyway")  # the bank paid it, whatever the answer says
        elif _refused(word, columns, get, r):
            rule = "declined"
        if rule or bad:
            row.quality, row.reasons = ("ignored", [rule]) if rule else ("rejected", bad)
            continue
        day, at_time, serial = when
        if away and at_time:
            moved = datetime.combine(day, at_time) + timedelta(hours=away)
            day, at_time = moved.date(), moved.time()
        if serial:
            warn("date_serial")
        if day > ctx.today + timedelta(days=1):
            warn("future_date")
        ref, rounded = val.code(get(r, "reference"))
        if rounded:
            warn("rounded_reference")
        elif not ref and ctx.side not in ("bank", "ledger"):
            warn("no_reference")
        if ctx.side == "ledger":
            account, words = val.text(get(r, "account")).strip(), " ".join(val.text(get(r, f)) for f in ("reference", "document", "description"))
            if OPENING.search(words) or OPENING.search(account):
                row.quality, row.reasons = "ignored", ["balance_line"]
                continue
            account = (re.match(r"[\w.\-/]*\d[\w.\-/]*(?=[\s:]|$)", account) or re.match(r".*", account))[0].rstrip("-:")  # "11010 Cash at bank" is the account 11010
            if not account and not ctx.account:
                row.quality, row.reasons = "rejected", ["no_account"]
                continue
            row.txn = {"entry_date": day, "amount": row.amount, "account": account or ctx.account, "reference": val.text(get(r, "reference")).strip()[:300], "document": val.text(get(r, "document")).strip()[:300], "description": val.text(get(r, "description")).strip()[:1000]}
            row.strong = bool(row.txn["document"])
            row.print = hashlib.sha256(repr(["ledger", day.isoformat(), row.amount.minor, cur, *(row.txn[k] for k in ("account", "reference", "document", "description"))]).encode()).hexdigest()[:32]
            continue
        term, rounded = val.machine(get(r, "terminal"))
        if rounded:
            warn("rounded_terminal")
        t = row.txn = {"kind": kind, "txn_date": day, "txn_time": (val.clock(get(r, "time")) if columns.get("time") else None) or at_time, "posting_date": None, "amount": row.amount, "reference": ref, "auth_code": val.code(get(r, "auth"))[0], "batch_code": val.code(get(r, "batch"))[0] or (val.code(r[at[second]])[0] if second and at[second] < len(r) else ""), "terminal_code": term, "merchant_code": val.machine(get(r, "merchant"))[0], "scheme": scheme(val.text(get(r, "card"))) or scheme(val.text(get(r, "method"))), "card_category": category(val.text(get(r, "card")) + " " + val.text(get(r, "method"))),
                       "channel": val.text(get(r, "channel")).strip(), "branch": val.text(get(r, "branch")).strip(), "method": [x for x in (val.text(get(r, "method")).strip(), val.text(get(r, "card")).strip()) if x], "description": " ".join(row.cells[n].strip() for n in rest if n in row.cells) if ctx.side == "bank" else "", "fee": None, "vat": None}
        if ctx.side == "provider":
            if columns["posting"]:
                p, fault = (None, "x") if val.blank(get(r, "posting")) else once("posting", val.moment, get(r, "posting"), order["posting"])
                t["posting_date"] = p[0] if p else None
                if fault:
                    warn("posting")
            t["raw"] = [number(r, f) for f in ("fee", "vat", "net")]
        key = [ctx.side, kind, day.isoformat(), row.amount.minor, cur, ref]
        if ctx.side == "bank":
            bal = number(r, "balance")[0]
            t["balance"] = bal
            key += [t["description"], str(bal)]
            row.strong = bal is not None
        else:
            key += [str(t["txn_time"]), t["auth_code"], term, col.norm(t["branch"])]
            row.strong = bool(ref or (t["auth_code"] and t["txn_time"]))
        row.print = hashlib.sha256(repr(key).encode()).hexdigest()[:32]
        if row.cancelled:
            row.cancelled.append(key)
    _cancelled(out)
    good = [x for x in out if x.txn]
    if ctx.side == "provider" and (columns["fee"] or columns["net"]):
        _fees(good, columns, mapping, notes, VAT.get(ctx.country))
    if ctx.side == "bank" and columns["balance"]:
        _balances(good, notes)
    if ctx.side == "ledger":
        return _ledger(good, names, mapping, out, notes, skipped)
    refs, same = Counter((x.txn["reference"], x.txn["kind"]) for x in good if x.txn["reference"]), Counter()
    for x in good:
        same[x.print] += 1
        if x.strong and same[x.print] > 1:
            x.reasons.append("repeated_row")
        elif ctx.side != "bank" and refs[x.txn["reference"], x.txn["kind"]] > 1:
            x.reasons.append("repeated_reference")
        x.quality = "warned" if x.reasons else "accepted"
    return Checked(names, mapping, out, notes, skipped)


def _refused(word, columns, get, r):
    """The bank said no: in its own words, or in a column of answers with anything but an approval."""
    return bool(DECLINED.search(word) or "response" in col.norm(columns.get("state")) and (answer := val.text(get(r, "state")).strip()) and not APPROVED.match(answer))


def _cancelled(rows):
    """A cancelled sale is written in two ways. As two rows, the sale and its cancellation: they take each other away. Or as one row, the sale itself marked as cancelled: no money moved, so it is set aside."""
    marked = [x for x in rows if x.cancelled and x.txn]
    if not marked:
        return
    key = lambda x, refund: (refund, x.txn["reference"] or (x.txn["txn_date"], x.txn["terminal_code"], x.txn["branch"]), abs(x.amount.minor), x.amount.currency)
    others = Counter(key(x, x.txn["kind"] == "refund") for x in rows if x.txn and not x.cancelled and x.txn["kind"] in ("sale", "refund"))
    for x in marked:
        refund, parts = x.cancelled
        k, size = key(x, refund), abs(x.amount.minor)
        if others[k] > 0:
            others[k] -= 1
            want = size if refund else -size
            if want != x.amount.minor:
                x.amount = x.txn["amount"] = Money(want, x.amount.currency)
                parts[3] = want
                x.print = hashlib.sha256(repr(parts).encode()).hexdigest()[:32]
        elif x.amount.minor > 0 or refund:  # a minus on its own takes back a sale of an earlier file
            x.quality, x.reasons, x.txn = "ignored", ["cancelled"], None


def _ledger(good, names, mapping, out, notes, skipped):
    """Two lines alike in one document are normal in a ledger, so they are kept and only marked."""
    same = Counter()
    for x in good:
        same[x.print] += 1
        if same[x.print] > 1:
            x.reasons.append("repeated_row")
            x.print = hashlib.sha256(f"{x.print}|{same[x.print]}".encode()).hexdigest()[:32]  # the second one is found again as the second one
        x.quality = "warned" if x.reasons else "accepted"
    notes["accounts"] = [{"account": a, "rows": n, "amount": str(sum(x.txn["amount"].amount for x in good if x.txn["account"] == a))} for a, n in Counter(x.txn["account"] for x in good).most_common(100)]
    return Checked(names, mapping, out, notes, skipped)


def _fees(good, columns, mapping, notes, rate):
    """Fee without VAT and VAT, as two amounts. The file itself shows whether its fee column already holds the VAT."""
    sums, votes = [D(0), D(0)], [0, 0]
    sign = -1 if sum((x.txn["raw"][0][0] or D(0) for x in good if x.txn["kind"] == "sale"), D(0)) < 0 else 1  # some files print costs with a minus
    for x in good:
        fee, vat, net = (v for v, _ in x.txn["raw"])
        if fee is None or not vat:
            continue
        sums[0], sums[1] = sums[0] + abs(fee), sums[1] + abs(vat)
        if net is not None:
            gap = abs(abs(x.txn["amount"].amount) - abs(net))
            votes[0] += abs(gap - abs(fee)) < abs(gap - abs(fee) - abs(vat))
            votes[1] += abs(gap - abs(fee)) > abs(gap - abs(fee) - abs(vat))
    includes = mapping["fee_includes_vat"]
    if includes is None and columns["fee"]:
        if sum(votes):
            includes = votes[0] > votes[1]
            sure = max(votes) >= 0.95 * sum(votes)
        elif sums[0] and rate:
            r = sums[1] / sums[0]
            includes = abs(r - rate / (1 + rate)) < abs(r - rate)
            sure = min(abs(r - rate / (1 + rate)), abs(r - rate)) < rate / 20
        else:
            includes, sure = False, not sums[1]
        notes["fee_includes_vat"] = {"value": includes, "how": "proved" if sure else "assumed"}
    if not columns["vat"]:
        notes["vat_not_in_file"] = True
    for x in good:
        t = x.txn
        (fee, e1), (vat, e2), (net, e3) = t.pop("raw")
        if e1 or e2 or e3 and fee is None:
            x.reasons.append("fee")
            continue
        cur, gross = t["amount"].currency, t["amount"].amount
        if net is not None and t["kind"] != "sale":
            net = abs(net) if gross > 0 else -abs(net)  # many files write it without its minus
        if fee is None and vat is None:
            if net is not None:  # what was kept back is known, but not how much of it is VAT
                t["fee"], t["vat"] = Money.rounded(gross - net, cur), None if gross != net else Money.rounded(D(0), cur)
                if gross != net:
                    x.reasons.append("fee_from_net" if t["kind"] != "sale" or gross > net else "net")
            continue
        fee, vat = (fee or D(0)) * sign, (vat or D(0)) * sign
        if t["kind"] != "sale" and (fee or vat):
            if net is None:
                x.reasons.append("refund_fee")
            else:  # a refund of 100 that takes 102 was charged; one that takes 98 got its fee back
                s = (-1 if abs(net) < abs(gross) else 1) * (1 if gross < 0 else -1)
                fee, vat = abs(fee) * s, abs(vat) * s
        if includes:
            fee -= vat
        a, b = Money.rounded(fee, cur), Money.rounded(vat, cur)
        if a.amount != fee or b.amount != vat:
            x.reasons.append("fee_rounded")
        t["fee"], t["vat"] = a, b if columns["vat"] else None
        if net is not None:
            if abs(gross - fee - vat - net) > D("0.02"):
                x.reasons.append("net")


def _balances(good, notes):
    """Each balance must follow from the one before it. A break means lines are missing or changed."""
    rows = [x for x in good if x.txn["balance"] is not None]
    pairs = list(zip(rows, rows[1:]))
    down = [b for a, b in pairs if b.txn["balance"] - a.txn["balance"] != b.txn["amount"].amount]
    up = [b for a, b in pairs if a.txn["balance"] - b.txn["balance"] != a.txn["amount"].amount]
    breaks = min(down, up, key=len)
    notes["balance"] = {"checked": len(pairs), "breaks": len(breaks), "rows": [[b.sheet, b.no] for b in breaks[:50]]}
    if rows and not breaks:
        end = rows[-1] if breaks is down else rows[0]
        notes["balance"]["last"] = {"day": max(x.txn["txn_date"] for x in rows).isoformat(), "amount": str(end.txn["balance"])}


def drop_known(checked, before):
    """before: how many times each fingerprint is already stored. Overlapping files must not count a row twice."""
    left = Counter(before)
    for x in checked.rows:
        if x.txn and left[x.print] > 0:
            left[x.print] -= 1
            if x.strong:
                x.quality, x.reasons, x.txn = "ignored", ["already_imported"], None
            else:
                x.reasons.append("maybe_repeated")
                x.quality = "warned"


def totals(checked):
    """Amounts by currency. 'read' is added up on its own, before anything is sorted, so it can prove the rest."""
    read, parts = Counter(), defaultdict(Counter)
    for x in checked.rows:
        if x.amount or x.unknown_amount is not None:
            read[x.amount.currency if x.amount else "unknown"] += x.amount.amount if x.amount else x.unknown_amount
    for x in checked.rows:
        cur, a = (x.amount.currency, x.amount.amount) if x.amount else ("unknown", x.unknown_amount or 0)
        if a or cur != "unknown":
            parts[cur][{"warned": "accepted"}.get(x.quality, x.quality)] += a
    return {c: {"read": str(read[c]), **{k: str(p[k]) for k in ("accepted", "rejected", "ignored")}} for c, p in sorted(parts.items())}


def counts(checked):
    q = Counter(x.quality for x in checked.rows)
    return {"read": len(checked.rows), "accepted": q["accepted"] + q["warned"], "warned": q["warned"], "rejected": q["rejected"], "ignored": q["ignored"], "blank": checked.skipped}
