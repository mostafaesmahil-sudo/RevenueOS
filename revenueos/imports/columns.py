"""Finds the title row and says what each column is. A person can correct it, and the correction is remembered."""
import hashlib, re
from functools import lru_cache

# Words seen in exports, best first. Not tied to any bank.
_DATE = ["transaction date", "txn date", "business date", "sale date", "purchase date", "order date", "date", "action date", "تاريخ العملية", "تاريخ البيع", "التاريخ"]
_REF = ["rrn", "transaction reference no", "reference number", "retrieval reference number", "txn number", "reference no", "bank reference", "transaction reference", "reference", "رقم المرجع", "المرجع"]
_POS_REF = ["rrn", "retrieval reference number", "acquirer reference number", *(w for w in _REF if w not in ("rrn", "retrieval reference number"))]  # an online gateway writes its own number under "Reference", and the number the bank also knows beside it
_COMMON = {"terminal": ["terminal id", "tid", "terminal", "terminal number", "رقم الجهاز"], "auth": ["auth code", "authorization code", "authorisation code", "approval code", "رمز التفويض", "رقم الموافقة"],
           "time": ["transaction time", "txn time", "time", "وقت العملية", "الوقت"], "currency": ["currency", "transaction currency", "currency code", "ccy", "العملة"], "type": ["transaction type", "txn type", "type", "action type", "نوع العملية"], "state": ["status", "transaction status", "payment status", "txn status", "order status", "response description", "response code", "الحالة", "حالة العملية"]}
FIELDS = {  # "DOB" on a till is the date of business
    "pos": {"date": [*_DATE, "dob"], "amount": ["amount", "paid amount", "total amount", "sales amount", "total", "value", "المبلغ", "القيمة", "الاجمالي"], "reference": _POS_REF,
            "branch": ["storeid", "store id", "store", "branch", "location", "branch name", "الفرع"], "method": ["tender", "payment method", "tender type", "payment", "طريقة الدفع"], "card": ["schema", "scheme", "card type", "card scheme", "payment type", "نوع البطاقة"], "channel": ["sales channel", "channel", "order channel", "order source", "قناة البيع", "القناة"], **_COMMON},
    "provider": {"date": [*_DATE, "transaction create gsdk date sau"], "posting": ["posting date", "settlement date", "paid to merchant date", "paid to merchant sau", "payment transfer date", "payment date", "value date", "تاريخ التسوية", "تاريخ الايداع"],
                 "amount": ["transaction amount", "txn amount", "value of sales", "gross amount", "sales amount", "amount", "مبلغ العملية", "المبلغ"], "reference": ["rrn", "transaction reference no", "reference number", "retrieval reference number", "txn number", "transaction number", *_REF[5:]],
                 "fee": ["service fee", "fees amount", "fee amount", "merchant fee", "commission", "fee", "fees", "fee without vat", "fee excluding vat", "العمولة", "الرسوم"], "vat": ["vat amount", "vat total", "vat", "tax amount", "الضريبة", "ضريبة القيمة المضافة"], "net": ["net amount", "net", "الصافي", "صافي المبلغ"],
                 "card": ["card scheme", "card type", "payment type", "scheme", "payment way", "نوع البطاقة"], "merchant": ["retailer identifier", "merchant id", "merchant number", "retailer id", "organization id", "merchant", "رقم التاجر"],
                 "batch": ["merchant reconciliation number", "payment number", "batch number", "batch no", "batch", "reconciliation number", "reconciliation key", "payment bank reference", "payout process id", "رقم الدفعة"], **{**_COMMON, "time": [*_COMMON["time"], "pos sau date time"]}},
    "bank": {"date": ["posting date", "date", "transaction date", "value date", "تاريخ الحركة", "التاريخ"], "credit": ["credit", "credit amount", "deposit", "deposits", "دائن", "ايداع"], "debit": ["debit", "debit amount", "withdrawal", "withdrawals", "مدين", "سحب"],
             "amount": ["amount", "transaction amount", "المبلغ"], "balance": ["balance", "running balance", "الرصيد"], "reference": ["reference number", "reference no", "bank reference", "reference", "رقم المرجع", "المرجع"], "currency": _COMMON["currency"]},
    # the lines of one or several accounts, as an accounting system exports them
    "ledger": {"date": ["posting date", "accounting date", "gl date", "entry date", "document date", "date", "effective date", "تاريخ القيد", "التاريخ"], "account": ["account code", "account number", "account no", "gl account", "g l account", "g l account number", "main account", "account", "رقم الحساب", "كود الحساب", "الحساب"],
               "debit": ["debit", "debit amount", "accounted debit", "entered debit", "amount debit", "dr", "مدين"], "credit": ["credit", "credit amount", "accounted credit", "entered credit", "amount credit", "cr", "دائن"], "amount": ["amount in local currency", "amount in company code currency", "amount", "net amount", "المبلغ"],
               "reference": ["reference", "reference number", "external reference", "ref", "assignment", "label", "المرجع"], "document": ["document number", "document no", "journal entry", "journal number", "entry number", "transaction number", "journal", "voucher", "move", "number", "رقم القيد"], "description": ["memo", "description", "text", "line description", "narration", "journal line description", "header text", "البيان", "الوصف"],
               "currency": ["currency", "currency code", "local currency", "company code currency", "العملة"]},
}
NEEDS = {"pos": [("date",), ("amount",)], "provider": [("date",), ("amount",)], "bank": [("date",), ("amount", "credit")], "ledger": [("date",), ("amount", "debit")]}


@lru_cache(maxsize=20000)
def norm(text):
    t = str(text or "").lower().translate(str.maketrans("أإآة", "اااه"))
    return re.sub(r"[^0-9a-z\u0621-\u064a]+", " ", t).strip()


def score(title, words):
    h = re.sub(r"^(day|minute|second|hour) of ", "", norm(title))  # a reporting tool names a column "Day of posting date"
    if not h:
        return 0
    words = [norm(w) for w in words]
    if h in words:
        return 100 - words.index(h)
    if re.search(r"percent|pct|time|رقم البطاقه", h):
        return 0
    return next((50 - i for i, w in enumerate(words) if len(w) > 4 and f" {w} " in f" {h} "), 0)


def header(rows, side):
    """(how many fields it names, its place in the list). Banks write titles above the table, so it may not be the first row."""
    best = (0, 0)
    for i, (_, cells) in enumerate(rows[:40]):
        n = sum(any(score(c, w) for c in cells if isinstance(c, str)) for w in FIELDS[side].values())
        if n > best[0]:
            best = (n, i)
    return best


def titles(cells, width):
    """A name for every column. Repeated titles get a number, and a column with values but no title is still named."""
    out, seen = [], {}
    for i in range(width):
        t = str(cells[i]).strip() if i < len(cells) and cells[i] not in (None, "") else f"Column {i + 1}"
        seen[t] = seen.get(t, 0) + 1
        out.append(t if seen[t] == 1 else f"{t} ({seen[t]})")
    return out


def guess(names, side, empty=()):
    """empty: the columns with nothing in them. They are chosen last, so that they never take the place of a full one."""
    pairs = sorted(((score(c, w), f, c) for f, w in FIELDS[side].items() for c in names), key=lambda p: (p[2] in empty, -p[0]))
    out, used = dict.fromkeys(FIELDS[side]), set()
    for s, f, c in pairs:
        if s > (50 if f == "state" else 0) and out[f] is None and c not in used:  # "Settlement status" says nothing about the sale itself
            out[f] = c
            used.add(c)
    if side in ("bank", "ledger") and out["credit"]:
        out["amount"] = None  # two separate columns say more than one
    return out


def ranked(names, side, field):
    """The columns whose exact title is known for this field, best first."""
    return sorted((n for n in names if score(n, FIELDS[side][field]) > 50), key=lambda n: -score(n, FIELDS[side][field]))


def missing(columns, side):
    return [" or ".join(n) for n in NEEDS[side] if not any(columns.get(f) for f in n)]


def signature(names, side):
    return hashlib.sha256("|".join([side, *map(norm, names)]).encode()).hexdigest()
