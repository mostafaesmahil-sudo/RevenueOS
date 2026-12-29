"""Writes large Excel files quickly: every row goes straight to the file, and nothing but the two front pages waits in memory."""
import re, zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from ..core.money import places

BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
CODE = re.compile("_(?=x[0-9A-Fa-f]{4}_)")  # Excel would read _x0041_ as the letter A
LAST_ROW = 1_048_000
DAY_ZERO = date(1899, 12, 30)
MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
LINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
TOP = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


class F:
    """A formula and the answer it gives. The answer is saved with it, so the file can be read before anything is calculated."""
    __slots__ = "text", "value"

    def __init__(self, text, value):
        self.text, self.value = text, value


def letter(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


class Book:
    def __init__(self, path):
        self.path = path
        self.zip = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=4)
        self.names, self.styles, self.now, self.waiting = [], {("General", False): 0, ("head", True): 1}, None, []

    def style(self, look, bold):
        return self.styles.setdefault((look, bold), len(self.styles))

    def close_sheet(self):
        if self.now:
            self.now.finish()
            self.now = None

    def drop(self):
        """Gives up: no half-written file stays."""
        if self.now:
            self.now.file.close()
        self.zip.close()
        Path(self.path).unlink(missing_ok=True)

    def save(self):
        self.close_sheet()
        for s in self.waiting:
            with self.zip.open(f"xl/worksheets/sheet{s.number}.xml", "w") as f:
                f.write("".join(s.parts).encode() + b"</sheetData></worksheet>")
        ids = range(1, len(self.names) + 1)
        looks = sorted({k[0] for k in self.styles} - {"General", "head"})
        formats = "".join(f'<numFmt numFmtId="{164 + i}" formatCode={quoteattr(x)}/>' for i, x in enumerate(looks))
        cell = lambda look, bold: '<xf numFmtId="0" fontId="2" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>' if look == "head" else f'<xf numFmtId="{0 if look == "General" else 164 + looks.index(look)}" fontId="{int(bold)}" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1"/>'
        font = '<sz val="11"/>{}<name val="Calibri"/><family val="2"/>'
        put = lambda name, body: self.zip.writestr(name, TOP + body)
        put("xl/styles.xml", f'<styleSheet {MAIN}>' + (f'<numFmts count="{len(looks)}">{formats}</numFmts>' if looks else "") + f'<fonts count="3"><font>{font.format("")}</font><font><b/>{font.format("")}</font><font><b/>{font.format("<color rgb=\"FFFFFFFF\"/>")}</font></fonts>'
            '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF10233F"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(self.styles)}">{"".join(cell(*k) for k in self.styles)}</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        put("xl/workbook.xml", f'<workbook {MAIN} xmlns:r="{LINK}"><sheets>' + "".join(f'<sheet name={quoteattr(n)} sheetId="{i}" r:id="rId{i}"/>' for i, n in zip(ids, self.names)) + "</sheets></workbook>")
        rels = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'
        put("xl/_rels/workbook.xml.rels", rels.format("".join(f'<Relationship Id="rId{i}" Type="{LINK}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in ids) + f'<Relationship Id="rId{len(self.names) + 1}" Type="{LINK}/styles" Target="styles.xml"/>'))
        put("_rels/.rels", rels.format(f'<Relationship Id="rId1" Type="{LINK}/officeDocument" Target="xl/workbook.xml"/>'))
        kind = "application/vnd.openxmlformats-officedocument.spreadsheetml."
        put("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{kind}sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="{kind}styles+xml"/>' + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{kind}worksheet+xml"/>' for i in ids) + "</Types>")
        self.zip.close()


class Sheet:
    """One table. later: it is written at the end, because its figures come from the other sheets."""
    def __init__(self, book, title, columns, later=False):
        self.book, self.title, self.columns, self.later, self.part = book, title, columns, later, 1
        self.letters = [letter(i) for i in range(1, len(columns) + 1)]
        self.open()

    def open(self):
        b = self.book
        if self.later:
            b.waiting.append(self)
        else:
            b.close_sheet()
            b.now = self
        b.names.append(self.title if self.part == 1 else f"{self.title} {self.part}")
        self.number, self.n, self.parts = len(b.names), 0, []
        self.file = None if self.later else b.zip.open(f"xl/worksheets/sheet{self.number}.xml", "w", force_zip64=True)
        widths = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, (_, w) in enumerate(self.columns, 1))
        self.parts.append(f'{TOP}<worksheet {MAIN}><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>{widths}</cols><sheetData>')
        self.row([(1, name) for name, _ in self.columns])

    def add(self, *values, currency=None, bold=False):
        if self.n >= LAST_ROW:  # Excel's own limit
            self.part += 1
            self.open()
        style, digits = self.book.style, places(currency) if currency else None
        plain = style("General", bold)
        money = "#,##0.00##" if digits is None else "#,##0" + ("." + "0" * digits if digits else "")
        self.row([(style(money, bold) if isinstance(v.value if isinstance(v, F) else v, Decimal) else style("yyyy-mm-dd", bold) if isinstance(v, date) else plain, v) for v in values])

    def row(self, cells):
        self.n += 1
        n, out = self.n, []
        for at, (s, v) in zip(self.letters, cells):
            if v is None:
                continue
            if isinstance(v, F):
                x = v.value
                out.append(f'<c r="{at}{n}" s="{s}"' + (f' t="str"><f>{escape(v.text)}</f><v>{escape(x)}</v></c>' if isinstance(x, str) else f'><f>{escape(v.text)}</f><v>{x:f}</v></c>'))
            elif isinstance(v, str):  # always marked as text, so a text from a file is never a formula
                out.append(f'<c r="{at}{n}" s="{s}" t="inlineStr"><is><t xml:space="preserve">{escape(CODE.sub("_x005F_", BAD.sub(" ", v)[:32000]))}</t></is></c>')
            elif isinstance(v, bool):
                out.append(f'<c r="{at}{n}" s="{s}" t="b"><v>{int(v)}</v></c>')
            elif isinstance(v, date):
                out.append(f'<c r="{at}{n}" s="{s}"><v>{((v.date() if isinstance(v, datetime) else v) - DAY_ZERO).days}</v></c>')
            elif isinstance(v, (int, Decimal)):
                out.append(f'<c r="{at}{n}" s="{s}"><v>{v:f}</v></c>' if isinstance(v, Decimal) else f'<c r="{at}{n}" s="{s}"><v>{v}</v></c>')
            else:
                raise TypeError(f"{type(v).__name__} cannot be written to the report")
        self.parts.append(f'<row r="{n}">{"".join(out)}</row>')
        if self.file and len(self.parts) > 2000:
            self.file.write("".join(self.parts).encode())
            self.parts = []

    def finish(self):
        self.file.write("".join(self.parts).encode() + b"</sheetData></worksheet>")
        self.file.close()
        self.parts = []
