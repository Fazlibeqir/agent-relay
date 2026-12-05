"""Turn an uploaded file into Markdown text the AIs can read: plain text, Markdown, CSV, JSON, HTML, Word (.docx), PowerPoint (.pptx), Excel (.xlsx) and PDF.

Everything is read from the file's own bytes with the standard library (Office files are zip archives of XML); only PDF needs the pypdf package. Nothing is run or
opened: a macro in a Word file does nothing here, and a zip that would unpack to something huge is refused. A scanned PDF or a picture has no text to read, and
the answer says so instead of returning an empty file."""
import csv
import html.parser
import io
import json
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

MAX_UPLOAD = 25 * 1024 * 1024
MAX_CHARS = 400_000
MAX_MEMBER = 60 * 1024 * 1024         # one file inside an Office archive, unpacked
MAX_ROWS, MAX_COLS = 500, 30
SUPPORTED = (".txt", ".md", ".markdown", ".log", ".csv", ".tsv", ".json", ".html", ".htm", ".docx", ".pptx", ".xlsx", ".pdf")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


class Unreadable(Exception):
    """A file this module cannot turn into text; the message is shown to the person as it is."""


def _cell(text):
    return re.sub(r"\s+", " ", str(text if text is not None else "")).replace("|", "\\|").strip()


def table(rows):
    """Rows of text as a Markdown table (the first row is the header)."""
    rows = [list(r)[:MAX_COLS] for r in rows if any(str(c).strip() for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(_cell(c) for c in rows[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
    lines += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows[1:MAX_ROWS + 1]]
    if len(rows) > MAX_ROWS + 1:
        lines.append("")
        lines.append("(%d more rows not shown)" % (len(rows) - MAX_ROWS - 1))
    return "\n".join(lines)


def _decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _zip(data):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise Unreadable("This file is damaged or is not the kind of file its name says.") from exc
    if sum(i.file_size for i in archive.infolist()) > 400 * 1024 * 1024 or any(i.file_size > MAX_MEMBER for i in archive.infolist()):
        raise Unreadable("This file unpacks to something far too large, so it was not opened.")
    return archive


def _xml(archive, name):
    try:
        return ET.fromstring(archive.read(name))
    except KeyError:
        return None
    except ET.ParseError as exc:
        raise Unreadable("Part of this file (%s) could not be read." % name) from exc


# ---------------------------------------------------------------- text-like
def from_text(name, data):
    text = _decode(data).replace("\r\n", "\n").replace("\r", "\n")
    low = name.lower()
    if low.endswith((".csv", ".tsv")):
        rows = list(csv.reader(io.StringIO(text), delimiter="\t" if low.endswith(".tsv") else ","))
        return table(rows) or text
    if low.endswith(".json"):
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except ValueError:
            pass
        return "```json\n" + text.strip() + "\n```"
    if low.endswith(".log"):
        return "```\n" + text.strip() + "\n```"
    return text


class _Html(html.parser.HTMLParser):
    SKIP = {"script", "style", "head", "noscript", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.row, self.rows, self.cell = [], 0, None, [], None
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in ("p", "div", "br", "section", "article", "ul", "ol", "pre"):
            self.out.append("\n\n" if tag != "br" else "\n")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = []
        elif tag == "a":
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append("".join(self.cell))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "table":
            self.out.append("\n\n" + table(self.rows) + "\n\n")
            self.rows = []
        elif tag == "a" and self.href and not self.cell:
            self.out.append(" (%s)" % self.href)
            self.href = None
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p"):
            self.out.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        (self.cell if self.cell is not None else self.out).append(data)


def from_html(data):
    parser = _Html()
    parser.feed(_decode(data))
    text = "".join(parser.out)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


# ---------------------------------------------------------------- Office
def _runs(paragraph, tag):
    return "".join(t.text or "" for t in paragraph.iter(tag))


def from_docx(data):
    archive = _zip(data)
    root = _xml(archive, "word/document.xml")
    if root is None:
        raise Unreadable("This does not look like a Word document.")
    body = root.find(W + "body")
    out = []

    def paragraph(p):
        text = _runs(p, W + "t").strip()
        if not text:
            return
        props = p.find(W + "pPr")                                    # (an XML element with no children counts as false, so test against None)
        pstyle = props.find(W + "pStyle") if props is not None else None
        style = pstyle.get(W + "val", "") if pstyle is not None else ""
        m = re.match(r"(?i)heading\s*(\d)", style)
        if m:
            out.append("\n" + "#" * min(6, int(m.group(1))) + " " + text + "\n")
        elif style.lower() == "title":
            out.append("\n# " + text + "\n")
        elif props is not None and props.find(W + "numPr") is not None:
            out.append("- " + text)
        else:
            out.append(text + "\n")

    def walk(parent):
        for child in parent:
            if child.tag == W + "p":
                paragraph(child)
            elif child.tag == W + "tbl":
                rows = [[_runs(c, W + "t") for c in tr.findall(W + "tc")] for tr in child.findall(W + "tr")]
                out.append("\n" + table(rows) + "\n")
            elif child.tag in (W + "sdt", W + "sdtContent"):
                walk(child)
    walk(body if body is not None else root)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def from_pptx(data):
    archive = _zip(data)
    slides = sorted((n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", posixpath.basename(n))[0]))
    if not slides:
        raise Unreadable("This does not look like a PowerPoint file.")
    out = []
    for i, name in enumerate(slides, 1):
        root = _xml(archive, name)
        lines = []
        for p in root.iter(A + "p"):
            text = _runs(p, A + "t").strip()
            if text:
                lines.append(text)
        out.append("## Slide %d\n\n%s" % (i, "\n\n".join("- " + x if len(lines) > 1 and k else x for k, x in enumerate(lines))))
        notes = _xml(archive, "ppt/notesSlides/notesSlide%s.xml" % re.findall(r"\d+", posixpath.basename(name))[0])
        if notes is not None:
            text = "\n".join(t for t in (_runs(p, A + "t").strip() for p in notes.iter(A + "p")) if t and not t.isdigit())
            if text:
                out.append("Notes: " + text)
    return "\n\n".join(out).strip()


def from_xlsx(data):
    archive = _zip(data)
    book = _xml(archive, "xl/workbook.xml")
    if book is None:
        raise Unreadable("This does not look like an Excel file.")
    strings = []
    shared = _xml(archive, "xl/sharedStrings.xml")
    if shared is not None:
        strings = ["".join(t.text or "" for t in si.iter(S + "t")) for si in shared.findall(S + "si")]
    rels = {}
    relroot = _xml(archive, "xl/_rels/workbook.xml.rels")
    if relroot is not None:
        rels = {r.get("Id"): r.get("Target") for r in relroot}
    out = []
    sheets = book.find(S + "sheets")
    for sheet in (list(sheets) if sheets is not None else []):
        target = rels.get(sheet.get(R + "id"), "")
        path = ("xl/" + target.lstrip("/")) if not target.startswith("/xl/") else target.lstrip("/")
        root = _xml(archive, path)
        if root is None:
            continue
        rows = []
        for row in root.iter(S + "row"):
            cells = {}
            for c in row.findall(S + "c"):
                col = re.match(r"[A-Z]+", c.get("r", "A"))
                idx = 0
                for ch in (col.group(0) if col else "A"):
                    idx = idx * 26 + ord(ch) - 64
                kind, v = c.get("t"), c.find(S + "v")
                if kind == "s" and v is not None and v.text and v.text.isdigit() and int(v.text) < len(strings):
                    value = strings[int(v.text)]
                elif kind == "inlineStr":
                    value = "".join(t.text or "" for t in c.iter(S + "t"))
                else:
                    value = v.text if v is not None and v.text is not None else ""
                cells[idx] = value
            if cells:
                rows.append([cells.get(i, "") for i in range(1, min(max(cells), MAX_COLS) + 1)])
        grid = table(rows)
        if grid:
            out.append("## %s\n\n%s" % (sheet.get("name", "Sheet"), grid))
    return "\n\n".join(out).strip()


def from_pdf(data):
    try:
        import pypdf
    except ImportError as exc:
        raise Unreadable("Reading PDF files needs the pypdf package, which is not installed here. Save the PDF as text or Word and upload that.") from exc
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise Unreadable("This PDF is protected with a password, so it cannot be read.")
        pages = [(i, (page.extract_text() or "").strip()) for i, page in enumerate(reader.pages, 1)]
    except Unreadable:
        raise
    except Exception as exc:                                        # a damaged PDF can fail in many ways inside the library
        raise Unreadable("This PDF could not be read: %s" % str(exc)[:100]) from exc
    text = "\n\n".join("## Page %d\n\n%s" % (i, t) for i, t in pages if t)
    if not text:
        raise Unreadable("This PDF has no text in it (it is probably a scan or pictures). It needs text recognition first, which is not done here.")
    return text


# ---------------------------------------------------------------- entry
def convert(filename, data):
    """{"ok": True, "md", "kind", "chars", "clipped"} or {"ok": False, "error"}."""
    name = str(filename or "").strip()
    low = name.lower()
    ext = low[low.rfind("."):] if "." in low else ""
    if not data:
        return {"ok": False, "error": "The file is empty."}
    if len(data) > MAX_UPLOAD:
        return {"ok": False, "error": "The file is larger than %d MB." % (MAX_UPLOAD // 2**20)}
    if ext not in SUPPORTED:
        return {"ok": False, "error": "Files of this kind (%s) cannot be read. These can: %s." % (ext or "no extension", ", ".join(SUPPORTED))}
    try:
        if ext in (".docx",):
            kind, md = "Word", from_docx(data)
        elif ext == ".pptx":
            kind, md = "PowerPoint", from_pptx(data)
        elif ext == ".xlsx":
            kind, md = "Excel", from_xlsx(data)
        elif ext == ".pdf":
            kind, md = "PDF", from_pdf(data)
        elif ext in (".html", ".htm"):
            kind, md = "web page", from_html(data)
        else:
            kind, md = "text", from_text(low, data)
    except Unreadable as exc:
        return {"ok": False, "error": str(exc)}
    except (ET.ParseError, ValueError, KeyError, OSError, zipfile.BadZipFile) as exc:
        return {"ok": False, "error": "This file could not be read: %s" % str(exc)[:100]}
    md = md.strip()
    if not md:
        return {"ok": False, "error": "There is no text in this file."}
    clipped = len(md) > MAX_CHARS
    if clipped:
        md = md[:MAX_CHARS] + "\n\n(The rest of this file was left out: it is very long.)"
    return {"ok": True, "md": md + "\n", "kind": kind, "chars": len(md), "clipped": clipped}
