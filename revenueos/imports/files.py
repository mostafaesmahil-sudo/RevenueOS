"""Opens an Excel or CSV file and gives every row with its own row number. It understands nothing about money."""
import csv, io, re, zipfile
from html import unescape
from pathlib import Path

import openpyxl

from pos_reconciliation import bigxlsx

MAX_FILE, MAX_OPEN, MAX_COLUMNS = 100_000_000, 1_500_000_000, 200


class ReadError(ValueError):
    pass


def _hidden(path):
    with zipfile.ZipFile(path) as z:
        book = z.read("xl/workbook.xml").decode("utf-8", "replace")
    return [unescape(m[1]) for a in re.findall(r"<(?:\w+:)?sheet ([^>]*)/?>", book) if re.search(r'state="(hidden|veryHidden)"', a) for m in [re.search(r'\bname="([^"]*)"', a)] if m]


def _used(cells):
    """The row without the empty cells after its last value."""
    n = len(cells)
    while n and cells[n - 1] is None:
        n -= 1
    return list(cells[:n])


def only(sheets, names):
    """The chosen sheets of a workbook that holds several files."""
    got = [s for s in sheets if s[0] in names] if names else sheets
    if not got:
        raise ReadError("This sheet was not found in the file.")
    return got


def _excel(path):
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_OPEN:
                raise ReadError("This Excel file is too large when opened. Split it into smaller files.")
        hidden = _hidden(path)
    except (zipfile.BadZipFile, KeyError) as e:
        raise ReadError("This Excel file is damaged or incomplete. Export it again.") from e
    try:
        return list(bigxlsx.sheets(path, MAX_COLUMNS, numbered=True)), hidden
    except (bigxlsx.Unusual, KeyError, ValueError, TypeError, IndexError, AttributeError, zipfile.BadZipFile, zipfile.LargeZipFile, EOFError):
        pass  # an unusual file: read it the slow, thorough way
    try:
        with open(path, "rb") as f:  # by its content: an upload is stored under a name without .xlsx, and openpyxl refuses such a name
            wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
            out = []
            for ws in wb.worksheets:
                if ws.sheet_state == "visible":
                    ws.reset_dimensions()  # some bank exports declare a wrong size
                    out.append((ws.title, [(i, _used(r)) for i, r in enumerate(ws.iter_rows(values_only=True, max_col=MAX_COLUMNS), 1)]))
            wb.close()
        return out, hidden
    except Exception as e:
        raise ReadError("This Excel file could not be opened. It may be damaged.") from e


END = "\x1f"  # written after the last line: when it is not read back as a row of its own, a quotation mark is still open


def _whole(lines, dialect):
    """Does a value of several lines end as it should? When its mark was never closed, it ends at the next mark of the file, in the middle of another row."""
    try:
        list(csv.reader(lines, dialect, strict=True, doublequote=True))
        return True
    except csv.Error:
        return False


def _csv(path):
    data = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1256"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            text = None
    if text is None or "\x00" in text:
        raise ReadError("This is not an Excel or CSV file.")
    try:
        dialect = csv.Sniffer().sniff(text[:5000], ",;\t|")
    except csv.Error:
        dialect = csv.excel
    lines = list(io.StringIO(text if text.endswith(("\n", "\r")) else text + "\n", newline=""))
    rows, reader, at, end = [], csv.reader([*lines, END], dialect), 1, False
    try:
        for r in reader:  # a quoted value may run over several lines: the row is where it starts
            end = r == [END]
            if not end and reader.line_num > at and not _whole(lines[at - 1:reader.line_num], dialect):
                break
            rows.append((at, r))
            at = reader.line_num + 1
    except csv.Error as e:
        raise ReadError(f"Line {at} of this CSV file could not be read.") from e
    if not end:  # the rows after such a mark become a part of one value, and would be lost without a word
        raise ReadError(f'Line {at} of this CSV file opens a quotation mark (") that is never closed, so the rows after it cannot be told apart. Remove the mark or export the file again. Nothing was stored.')
    return [("", rows[:-1])], []


def read(path):
    """[(sheet, [(row number, cells)])] and the names of hidden sheets."""
    path = Path(path)
    if not path.stat().st_size:
        raise ReadError("This file is empty.")
    if path.stat().st_size > MAX_FILE:
        raise ReadError("This file is larger than 100 MB. Split it into smaller files.")
    with path.open("rb") as f:
        head = f.read(4)
    if head[:2] == b"PK":
        return _excel(path)
    if head == b"\xd0\xcf\x11\xe0":
        raise ReadError("This is an old .xls file or it has a password. Open it and save it as .xlsx.")
    return _csv(path)
