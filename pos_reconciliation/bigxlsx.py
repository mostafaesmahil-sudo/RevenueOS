"""Fast reading and writing of very large Excel sheets (hundreds of thousands of rows).

Reading scans the sheet's XML directly. If a file uses anything this scanner does not know, it
raises Unusual and the caller falls back to openpyxl: slower, never wrong.
Writing adds ready-made rows to a workbook that xlsxwriter has already laid out."""
import gc, os, re, zipfile
from html import unescape
from xml.sax.saxutils import escape

from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

CELL = re.compile(rb'<c(?: r="([A-Z]+)\d+")?(?: s="(\d+)")?(?: t="(\w+)")?(?: s="(\d+)")?\s*(?:/>|>(?:<f[^>]*/>|<f[^>]*>[^<]*</f>)?(?:<v(?: [^>]*)?>([^<]*)</v>|<v/>|<is>(.*?)</is>)?</c>)', re.S)
ROW = re.compile(rb'<row [^>]*?\br="(\d+)"')
TEXT = re.compile(rb"<t(?: [^>]*)?>([^<]*)</t>")
ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
MAX_ROWS = 1_000_000  # Excel stops at 1,048,576


class Unusual(Exception):
    pass


def _text(raw):
    s = raw.decode("utf-8")
    s = unescape(s) if "&" in s else s
    return re.sub(r"_x([0-9A-F]{4})_", lambda m: chr(int(m[1], 16)), s) if "_x" in s else s


def _joined(raw):
    raw = re.sub(rb"<rPh.*?</rPh>", b"", raw, flags=re.S) if b"<rPh" in raw else raw
    return _text(b"".join(TEXT.findall(raw)))


def _shared(z):
    if "xl/sharedStrings.xml" not in z.namelist():
        return []
    raw = z.read("xl/sharedStrings.xml")
    if b"<si" not in raw:
        if b"count=\"0\"" in raw or b":si" not in raw:
            return []
        raise Unusual
    return [_joined(m) for m in re.findall(rb"<si(?: [^>]*)?(?:/>|>(.*?)</si>)", raw, re.S)]


def _date_styles(z):
    raw = z.read("xl/styles.xml").decode("utf-8")
    own = {int(i): unescape(c) for a in re.findall(r"<numFmt ([^>]*)/?>", raw) for i in re.findall(r'numFmtId="(\d+)"', a) for c in re.findall(r'formatCode="([^"]*)"', a)}
    xfs = re.search(r"<cellXfs.*?</cellXfs>", raw, re.S)
    if not xfs:
        raise Unusual
    out = set()
    for n, a in enumerate(re.findall(r"<xf ([^>]*)>", xfs[0])):
        i = int((re.search(r'numFmtId="(\d+)"', a) or [0, 0])[1])
        if is_date_format(own.get(i) or BUILTIN_FORMATS.get(i, "General")):
            out.add(str(n).encode())
    return out


def _column(letters):
    n = 0
    for b in letters:
        n = n * 26 + b - 64
    return n - 1


def sheets(source, max_col=60, numbered=False):
    """Yield (title, rows) for every visible sheet. numbered: each row is (its number in Excel, cells)."""
    with zipfile.ZipFile(source) as z:
        book, rels = z.read("xl/workbook.xml").decode("utf-8"), z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
        where = {}
        for a in re.findall(r"<Relationship ([^>]*)>", rels):
            i, t = re.search(r'\bId="([^"]*)"', a), re.search(r'\bTarget="([^"]*)"', a)
            where[i[1]] = t[1].lstrip("/") if t[1].startswith("/") else "xl/" + t[1]
        listed = re.findall(r"<sheet ([^>]*)/?>", book)
        if not listed:
            raise Unusual
        epoch = CALENDAR_MAC_1904 if re.search(r'date1904="(1|true)"', book) else CALENDAR_WINDOWS_1900
        shared, dates, places, days, seen = _shared(z), _date_styles(z), {}, {}, {}
        for a in listed:
            if re.search(r'state="(hidden|veryHidden)"', a):
                continue
            title, rid = unescape(re.search(r'\bname="([^"]*)"', a)[1]), re.search(r'r:id="([^"]*)"', a)
            if not rid or where.get(rid[1]) not in z.namelist():
                raise Unusual
            if "worksheets/" in where[rid[1]]:
                quiet = gc.isenabled()
                gc.disable()  # millions of small objects, none of them garbage
                try:
                    rows = list(_rows(z, where[rid[1]], shared, dates, epoch, places, days, seen, max_col, numbered))
                finally:
                    if quiet:
                        gc.enable()
                yield title, rows


def _rows(z, part, shared, dates, epoch, places, days, seen, max_col, numbered=False):
    rest, no = b"", 0
    with z.open(part) as f:
        while True:
            chunk = f.read(4_000_000)
            if not chunk:
                if b"<c " in rest or b":row" in rest:
                    raise Unusual
                return
            data = rest + chunk
            cut = data.rfind(b"</row>") + 6
            if cut < 6:
                rest = data
                if len(rest) > 100_000_000:
                    raise Unusual
                continue
            data, rest = data[:cut], data[cut:]
            found = 0
            for line in data.split(b"</row>"):
                cells = CELL.findall(line)
                found += len(cells)
                if numbered and b"<row" in line:
                    tag = ROW.search(line)
                    no = int(tag[1]) if tag else no + 1
                if not cells:
                    if b"<row" in line:
                        yield (no, []) if numbered else []
                    continue
                row = []
                for ref, s1, kind, s2, v, inline in cells:
                    i = places.get(ref) if ref else len(row)  # no address: the cell follows the previous one
                    if i is None:
                        i = places[ref] = _column(ref)
                    if i >= max_col:
                        continue
                    if kind == b"s":
                        value = shared[int(v)] if v else None
                    elif not kind or kind == b"n":
                        if not v:
                            value = None
                        elif (s1 or s2) in dates:
                            value = days.get(v)
                            if value is None:
                                try:
                                    value = days[v] = from_excel(float(v), epoch)
                                except (ValueError, OverflowError):
                                    value = "#VALUE!"
                        else:
                            value = seen.get(v)
                            if value is None:
                                value = float(v) if b"." in v or b"E" in v or b"e" in v else int(v)
                                if len(seen) < 200_000:
                                    seen[v] = value
                    elif kind == b"inlineStr":
                        value = _joined(inline)
                        value = seen.setdefault(value, value) if len(seen) < 200_000 else value
                    elif kind in (b"str", b"e"):
                        value = _text(v)
                    elif kind == b"b":
                        value = v == b"1"
                    else:
                        raise Unusual
                    while len(row) < i:
                        row.append(None)
                    row.append(value)
                yield (no, row) if numbered else row
            if found != data.count(b"<c ") + data.count(b"<c>"):
                raise Unusual


# ---------------------------------------------------------------- writing
def number_cells(values, style):
    a, b = f'<c s="{style}"><v>', "</v></c>"
    empty = f'<c s="{style}"/>'
    return [empty if v != v else f"{a}{v!r}{b}" for v in values]


def text_cells(values, style_of):
    known = {}

    def one(v):
        s = style_of(v)
        if v is None or v != v or v == "":
            return f'<c s="{style_of("")}"/>'
        return f'<c s="{s}" t="inlineStr"><is><t xml:space="preserve">{escape(ILLEGAL.sub("", str(v)))[:32000]}</t></is></c>'
    out = []
    for v in values:
        c = known.get(v)
        if c is None:
            c = one(v)
            if len(known) < 100_000:
                known[v] = c
        out.append(c)
    return out


def add_rows(path, jobs):
    """jobs: {sheet number (from 1): (first row, [column cell lists])}. Rows go under what is there."""
    tmp = str(path) + ".part"
    with zipfile.ZipFile(path) as a, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as b:
        for item in a.infolist():
            n = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)
            job = jobs.get(int(n[1])) if n else None
            raw = a.read(item)
            if not job or not job[1] or not job[1][0]:
                b.writestr(item.filename, raw)
                continue
            first, columns = job
            head, tail = raw.split(b"</sheetData>")
            last = first + len(columns[0]) - 1
            head = re.sub(rb'<dimension ref="[^"]*"/>', b"", head)
            with b.open(item.filename, "w", force_zip64=True) as f:
                f.write(head)
                for start in range(0, len(columns[0]), 20_000):
                    part = zip(*(c[start:start + 20_000] for c in columns))
                    f.write("".join(f'<row r="{r}">{"".join(cells)}</row>' for r, cells in enumerate(part, first + start)).encode("utf-8"))
                f.write(b"</sheetData>" + tail)
    os.replace(tmp, path)
