"""Turns one cell into a date, an amount or a reference. When a cell is not clear it is refused, never guessed."""
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import comb

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬−–\u00a0\u202f", "01234567890123456789.,-- " + " ")
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MONTHS.update({m: i for i, m in enumerate("يناير فبراير مارس ابريل مايو يونيو يوليو اغسطس سبتمبر اكتوبر نوفمبر ديسمبر".split(), 1)})
CLOCK = r"(?:(?: at)?[ T,]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*([AP]M)?(?:Z|[+-]\d\d:?\d\d)?)?"
YMD = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})" + CLOCK + "$", re.I)
PACKED = re.compile(r"^(20\d\d)(\d\d)(\d\d)$")
NUM = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})" + CLOCK + "$", re.I)
DAY_WORD = re.compile(r"^(\d{1,2})[-/. ]*([^\W\d_]{3,9})[-/., ]*(\d{4}|\d{2})" + CLOCK + "$", re.I)
WORD_DAY = re.compile(r"^([^\W\d_]{3,9})[-/. ]*(\d{1,2})[-/., ]+(\d{4}|\d{2})" + CLOCK + "$", re.I)
MONEY_WORDS = re.compile(r"^(?:SAR|SR|AED|QAR|EGP|USD|EUR|GBP|KWD|BHD|OMR|JOD|JPY|ر\.س\.?|﷼|\$|€|£)\s*|\s*(?:SAR|SR|AED|QAR|EGP|USD|EUR|GBP|KWD|BHD|OMR|JOD|JPY|ر\.س\.?|﷼|\$|€|£)$", re.I)


class Bad(ValueError):
    """Holds the code of the reason (see reasons.py)."""


def text(v):
    """The cell as it was read, as text. This is what is kept."""
    if v is None:
        return ""
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    return str(v).replace("\x00", "")


def blank(v):
    return v is None or (isinstance(v, str) and not v.translate(DIGITS).strip(" \t\r\n-"))


def day_first(values):
    """(order, how it is known). A day above 12 proves the order of the whole column."""
    first = second = seen = 0
    for v in set(x for x in values if isinstance(x, str)):
        m = NUM.match(v.translate(DIGITS).strip())
        if m:
            seen, first, second = seen + 1, first + (int(m[1]) > 12), second + (int(m[2]) > 12)
    if first and second:
        return first >= second, "mixed"
    return not second, "proved" if first or second else ("assumed" if seen else "")


def _time(h, m, s, half):
    if h is None:
        return None
    h = int(h) % 12 + (12 if half.upper() == "PM" else 0) if half else int(h)
    return time(h, int(m), int(s or 0))


def moment(v, first=True):
    """(date, time or None, was it a bare Excel number)."""
    if isinstance(v, datetime):
        d, t, bare = v.date(), v.time().replace(microsecond=0) if v.time() != time(0) else None, False
    elif isinstance(v, date):
        d, t, bare = v, None, False
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        if PACKED.match(str(v)):
            return moment(str(v))
        if not 36526 <= v < 73051:  # the years 2000 to 2099 in Excel's own count of days
            raise Bad("date")
        d, t, bare = date(1899, 12, 30) + timedelta(days=int(v)), None, True
    else:
        s, bare = str(v).translate(DIGITS).strip(), False
        if len(s) > LONGEST:
            raise Bad("date")
        try:
            if m := YMD.match(s) or PACKED.match(s):
                y, mo, dd, clock = m[1], m[2], m[3], m.groups()[3:]
            elif m := NUM.match(s):
                dd, mo, y, clock = (m[1], m[2], m[3], m.groups()[3:]) if first else (m[2], m[1], m[3], m.groups()[3:])
            elif m := DAY_WORD.match(s):
                dd, mo, y, clock = m[1], _month(m[2]), m[3], m.groups()[3:]
            elif m := WORD_DAY.match(s):
                dd, mo, y, clock = m[2], _month(m[1]), m[3], m.groups()[3:]
            else:
                raise Bad("date")
            y = int(y) + (2000 if len(y) == 2 else 0)
            d, t = date(y, int(mo), int(dd)), _time(*clock) if clock else None
        except ValueError:
            raise Bad("date") from None
    if not 2000 <= d.year <= 2099:  # also stops Hijri years from being read as ordinary ones
        raise Bad("date")
    return d, t, bare


def _month(word):
    w = word.lower().translate(str.maketrans("أإآ", "ااا"))
    n = MONTHS.get(w) or (MONTHS.get(w[:3]) if w.isascii() else None)
    if not n:
        raise Bad("date")
    return n


def clock(v):
    if isinstance(v, datetime):
        return v.time().replace(microsecond=0)
    if isinstance(v, time):
        return v.replace(microsecond=0)
    if isinstance(v, float) and 0 <= v < 1:
        s = round(v * 86400) % 86400
        return time(s // 3600, s // 60 % 60, s % 60)
    if packed := re.fullmatch(r"\d{1,6}", text(v).strip()) if not isinstance(v, bool) else None:  # 93015 is 09:30:15: Excel drops the zero in front
        h, m, s = (int(x) for x in re.findall("..", packed[0].zfill(6)))
        return time(h, m, s) if h < 24 and m < 60 and s < 60 else None
    m = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*([AP]M)?$", text(v).translate(DIGITS).strip(), re.I)
    try:
        return _time(*m.groups()) if m else moment(v)[1] if isinstance(v, str) and len(v) > 11 else None  # the date and the time in one cell
    except ValueError:
        return None


LONGEST = 64  # no date and no amount is longer. A cell of thousands of spaces would keep the whole program busy for hours


def _plain(v):
    s = str(v).translate(DIGITS).strip()
    if len(s) > LONGEST:
        return "too long", False
    s = MONEY_WORDS.sub("", s).strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        s, neg = s[1:-1].strip(), True
    if s.endswith("-") or s.startswith("-"):
        s, neg = s.strip("- "), not neg
    return MONEY_WORDS.sub("", s.removeprefix("+")).strip(), neg


GROUPED = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$")


def comma_trouble(values):
    """True when the column holds a comma that is not a thousands separator, such as 12,50."""
    for v in set(x for x in values if isinstance(x, str) and ("," in x or "٬" in x)):
        s = _plain(v)[0]
        if re.fullmatch(r"[\d.,]+", s) and not GROUPED.match(s):
            return True
    return False


def amount(v, comma=None):
    """An exact number. comma: None = a comma separates thousands, "decimal" = it separates decimals, "unclear" = refuse it."""
    if isinstance(v, bool):
        raise Bad("amount")
    if isinstance(v, (int, float)):
        d = Decimal(format(v, ".15g")) if isinstance(v, float) else Decimal(v)  # Excel itself keeps 15 digits
    else:
        s, neg = _plain(v)
        if "," in s and comma == "unclear":
            raise Bad("comma")
        if comma == "decimal":
            if not re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?|\d+(,\d+)?", s):
                raise Bad("comma" if re.fullmatch(r"[\d.,]+", s) else "amount")
            s = s.replace(".", "").replace(",", ".")
        elif GROUPED.match(s):
            s = s.replace(",", "")
        if not re.fullmatch(r"\d+(\.\d*)?|\.\d+", s):
            raise Bad("comma" if re.fullmatch(r"[\d.,]+", s) and "," in s else "amount")
        d = -Decimal(s) if neg else Decimal(s)
    if not d.is_finite() or abs(d) >= 10 ** 15:
        raise Bad("amount")
    return d


FILLER = {"NA", "NONE", "NULL", "NIL", "NAN"}


def code(v):
    """(the code in one form, did Excel round it). 000700002, "700002 " and 700002.0 are the same."""
    if v is None:
        return "", False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if abs(v) >= 10 ** 15 or not float(v).is_integer():  # Excel has replaced the last digits with zeros
            return "", True
        v = int(v)
    s = str(v).translate(DIGITS).strip()
    if re.match(r"^\d(\.\d+)?E\+\d+$", s, re.I):
        return "", True
    s = re.sub(r"[\W_]", "", re.sub(r"\.0+$", "", s.upper())).lstrip("0")
    return ("" if s in FILLER else s), False


def machine(v):
    """'terminal 7710...' and '7710...' are the same machine."""
    c, rounded = code(v)
    d = re.sub(r"\D", "", c)
    return (d.lstrip("0") if len(d) >= 6 else c), rounded


# every place where a number could begin is tried, so "5000 4111 1111 1111 1111" is seen too. 9682 is mada.
CARDS = re.compile(r"(?<!\d)(?<!\d[.-])(?=((?:(?:4\d{3}|5[0-8]\d{2}|2[2-7]\d{2}|6\d{3}|9682)(?:(?:[ -]?\d{4}){3}|([./]|  )\d{4}\2\d{4}\2\d{4})|3[47]\d{2}[ -]?\d{6}[ -]?\d{5})(?!\d)(?![.-]\d)))")
IBANS = {"SA": 24, "AE": 23, "BH": 22, "KW": 30, "QA": 29, "OM": 23, "JO": 30, "EG": 29, "LB": 28, "IQ": 23, "TR": 26, "PK": 24, "GB": 22, "DE": 22, "FR": 27}
IBAN = re.compile("(?<![A-Z0-9])(?:" + "|".join(rf"{k}\d\d(?:[ -]?[A-Z0-9]){{{n - 4}}}" for k, n in IBANS.items()) + ")(?![A-Z0-9])", re.I)


def _iban(m):
    s = re.sub(r"[ -]", "", m[0]).upper()
    return " / " if int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1 else m[0]  # only a real account number is set aside


def holds_card(s):
    """Does a free text hold what looks like a full card number? One in ten ordinary numbers passes the check digit by chance.
    With up to ten different long numbers, one that passes is enough. In a longer list, more must pass than chance explains."""
    found = {re.sub(r"\D", "", m[1]) for m in CARDS.finditer(IBAN.sub(_iban, s.translate(DIGITS)))}
    good = sum(map(luhn, found))
    return good > 0 and (len(found) <= 10 or good >= 0.3 * len(found))


# the numbers each network gives its cards: how they begin, and how long they are
NETWORKS = ((r"4", (16, 19, 13)), (r"5[0-8]|2[2-7]|35", (16,)), (r"6", (16, 19)), (r"3[47]", (15,)), (r"3[0689]", (14,)), (r"9682", (16,)))
RUN = re.compile(r"\d(?:[^\w*]{0,3}\d){12,}")


def holds_whole_card(s):
    """Is one full card number in this cell, however it is written? It may stand before its expiry date, or with dots, slashes or a letter in front.
    Asked only under a title that speaks of cards: elsewhere ordinary numbers would be refused by chance."""
    for m in RUN.finditer(s.translate(DIGITS)):
        digits, at = re.sub(r"\D", "", m[0]), 0
        for group in re.findall(r"\d+", m[0]):  # a number begins where its group begins
            begin, at = at, at + len(group)
            if any(len(x := digits[begin:begin + n]) == n and re.match(rx, x) and luhn(x) for rx, sizes in NETWORKS for n in sizes):
                return True
    return False


def many_cards(cells):
    """Does a column without such a title hold full card numbers? One in ten ordinary numbers passes the check digit by chance, so more must pass than chance explains."""
    found = {re.sub(r"\D", "", m[1]) for s in cells if len(s) >= 13 for m in CARDS.finditer(IBAN.sub(_iban, s.translate(DIGITS)))}
    n, good = len(found), sum(map(luhn, found))
    if n > 50:
        return good >= 0.25 * n
    return good > 1 and sum(comb(n, k) * 0.1 ** k * 0.9 ** (n - k) for k in range(good, n + 1)) < 0.0101


def luhn(s):
    n = 0
    for i, c in enumerate(reversed(s)):
        x = int(c) * (1 + i % 2)
        n += x - 9 if x > 9 else x
    return n % 10 == 0
