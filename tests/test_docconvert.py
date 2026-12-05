"""Uploaded files become Markdown: Office files are read from their XML, nothing is run, and what cannot be read says why. Also the per-project staging of the files."""
import io
import json
import pathlib
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import docconvert as dc  # noqa: E402
import planfiles  # noqa: E402

NS_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
NS_A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
NS_S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def zipped(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def docx():
    para = lambda t, style=None, num=False: ("<w:p><w:pPr>%s%s</w:pPr><w:r><w:t>%s</w:t></w:r></w:p>" % (
        '<w:pStyle w:val="%s"/>' % style if style else "", "<w:numPr><w:ilvl w:val=\"0\"/></w:numPr>" if num else "", t))
    cell = lambda t: "<w:tc><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:tc>" % t
    table = "<w:tbl><w:tr>%s%s</w:tr><w:tr>%s%s</w:tr></w:tbl>" % (cell("Name"), cell("Role"), cell("Ana"), cell("Builder"))
    body = para("Season plan", "Heading1") + para("Goals for the first month.") + para("Ship the demo", num=True) + table + para("Risks", "Heading2")
    return zipped({"word/document.xml": '<w:document %s><w:body>%s</w:body></w:document>' % (NS_W, body)})


def pptx():
    slide = lambda lines: '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" %s><p:cSld>%s</p:cSld></p:sld>' % (
        NS_A, "".join("<a:p><a:r><a:t>%s</a:t></a:r></a:p>" % x for x in lines))
    return zipped({"ppt/slides/slide2.xml": slide(["Second", "point b"]), "ppt/slides/slide1.xml": slide(["Kickoff", "point a"]),
                   "ppt/notesSlides/notesSlide1.xml": slide(["Say hello first"])})


def xlsx():
    sheet = ('<worksheet %s><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
             '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="C2"><v>42</v></c></row></sheetData></worksheet>' % NS_S)
    return zipped({"xl/workbook.xml": '<workbook %s><sheets><sheet name="Budget" sheetId="1" r:id="rId1"/></sheets></workbook>' % NS_S,
                   "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
                   "xl/sharedStrings.xml": '<sst %s><si><t>Item</t></si><si><t>Cost</t></si><si><t>Boots</t></si></sst>' % NS_S,
                   "xl/worksheets/sheet1.xml": sheet})


class Convert(unittest.TestCase):
    def md(self, name, data):
        out = dc.convert(name, data)
        self.assertTrue(out["ok"], out)
        return out["md"]

    def test_plain_text_and_markdown_pass_through_and_old_encodings_are_read(self):
        self.assertEqual(self.md("notes.md", b"# Title\r\n\r\nBody\r\n").strip(), "# Title\n\nBody")
        self.assertIn("café", self.md("a.txt", "café".encode("cp1252")))
        self.assertIn("hello", self.md("a.txt", "hello".encode("utf-16")))

    def test_csv_becomes_a_table_and_json_a_code_block(self):
        table = self.md("scores.csv", b"name,pts\nAna,3\nBo,5\n")
        self.assertIn("| name | pts |", table)
        self.assertIn("| --- | --- |", table)
        self.assertIn("| Bo | 5 |", table)
        self.assertTrue(self.md("c.json", b'{"a":1}').startswith("```json"))

    def test_a_web_page_keeps_headings_lists_tables_and_drops_scripts(self):
        page = b"<html><head><style>x{}</style></head><body><h2>Plan</h2><p>Hello <a href='http://x.y'>link</a></p><ul><li>one</li><li>two</li></ul><script>evil()</script><table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table></body></html>"
        text = self.md("p.html", page)
        self.assertIn("## Plan", text)
        self.assertIn("- one", text)
        self.assertIn("| A | B |", text)
        self.assertNotIn("evil", text)
        self.assertNotIn("x{}", text)

    def test_word_keeps_headings_lists_and_tables(self):
        text = self.md("plan.docx", docx())
        self.assertIn("# Season plan", text)
        self.assertIn("## Risks", text)
        self.assertIn("- Ship the demo", text)
        self.assertIn("| Name | Role |", text)
        self.assertIn("| Ana | Builder |", text)

    def test_powerpoint_gives_slides_in_order_with_their_notes(self):
        text = self.md("deck.pptx", pptx())
        self.assertLess(text.index("## Slide 1"), text.index("## Slide 2"))
        self.assertIn("Kickoff", text)
        self.assertIn("Notes: Say hello first", text)

    def test_excel_gives_each_sheet_as_a_table_using_the_shared_strings(self):
        text = self.md("budget.xlsx", xlsx())
        self.assertIn("## Budget", text)
        self.assertIn("| Item | Cost |", text)
        self.assertIn("| Boots |", text)
        self.assertIn("42", text)

    def test_what_cannot_be_read_says_why(self):
        self.assertIn("empty", dc.convert("a.txt", b"")["error"])
        self.assertIn("cannot be read", dc.convert("photo.png", b"x")["error"])
        self.assertIn("damaged", dc.convert("a.docx", b"not a zip")["error"])
        self.assertIn("Word", dc.convert("a.docx", zipped({"other.xml": "<a/>"}))["error"])
        self.assertIn("no text", dc.convert("blank.txt", b"   \n  ")["error"])
        self.assertIn("larger than", dc.convert("big.txt", b"x" * (dc.MAX_UPLOAD + 1))["error"])

    def test_a_zip_that_unpacks_to_something_huge_is_not_opened(self):
        with patch.object(dc, "MAX_MEMBER", 10):
            self.assertIn("too large", dc.convert("bomb.docx", docx())["error"])

    def test_a_very_long_file_is_cut_and_says_so(self):
        out = dc.convert("long.txt", b"word " * 200000)
        self.assertTrue(out["clipped"])
        self.assertIn("left out", out["md"])

    def test_pdf_without_the_library_or_without_text_explains_itself(self):
        with patch.dict(sys.modules, {"pypdf": None}):
            self.assertIn("pypdf", dc.convert("a.pdf", b"%PDF-1.4")["error"])
        try:
            import pypdf
        except ImportError:
            return
        writer = pypdf.PdfWriter()
        writer.add_blank_page(100, 100)
        buf = io.BytesIO()
        writer.write(buf)
        self.assertIn("no text", dc.convert("scan.pdf", buf.getvalue())["error"])


def tiny_pdf(text):
    nl = bytes([10])
    stream = ("BT /F1 18 Tf 20 100 Td (%s) Tj ET" % text).encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>" % len(stream) + nl + b"stream" + nl + stream + nl + b"endstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4" + nl, []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj" % i + nl + o + nl + b"endobj" + nl
    start = len(out)
    out += b"xref" + nl + b"0 %d" % (len(objs) + 1) + nl + b"0000000000 65535 f " + nl + b"".join(b"%010d 00000 n " % o + nl for o in offs)
    return out + b"trailer" + nl + b"<< /Size %d /Root 1 0 R >>" % (len(objs) + 1) + nl + b"startxref" + nl + b"%d" % start + nl + b"%%EOF"


try:
    import pypdf  # noqa: F401
    HAVE_PDF = True
except ImportError:
    HAVE_PDF = False


class RealPdf(unittest.TestCase):
    @unittest.skipUnless(HAVE_PDF, "pypdf is not installed here")
    def test_the_text_of_a_pdf_is_read_page_by_page(self):
        out = dc.convert("plan.pdf", tiny_pdf("Hello season plan"))
        self.assertTrue(out["ok"], out)
        self.assertIn("## Page 1", out["md"])
        self.assertIn("Hello season plan", out["md"])


class Staging(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(appapi, "APPDATA", pathlib.Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.project = pathlib.Path(self.tmp.name) / "My Game"

    def test_a_file_is_kept_listed_read_and_removed_without_touching_the_project(self):
        out = planfiles.add(self.project, "..\\..\\Brief v2.docx", docx())
        self.assertTrue(out["ok"])
        file = out["file"]
        self.assertEqual(file["mdName"], "Brief v2.md")                    # the folders in the name are dropped
        self.assertEqual([f["id"] for f in planfiles.listing(self.project)], [file["id"]])
        self.assertIn("# Season plan", planfiles.text(self.project, file["id"]))
        self.assertFalse(self.project.exists())
        self.assertTrue(planfiles.remove(self.project, file["id"]))
        self.assertEqual(planfiles.listing(self.project), [])

    def test_only_real_ids_are_accepted(self):
        self.assertIsNone(planfiles.text(self.project, "../../x"))
        self.assertFalse(planfiles.remove(self.project, "../x"))
        self.assertEqual(planfiles.paths(self.project, ["../x", "zzzz"]), [])

    def test_an_unreadable_file_is_not_kept_and_the_limit_is_enforced(self):
        self.assertFalse(planfiles.add(self.project, "x.png", b"png")["ok"])
        self.assertEqual(planfiles.listing(self.project), [])
        with patch.object(planfiles, "MAX_FILES", 1):
            self.assertTrue(planfiles.add(self.project, "a.txt", b"one")["ok"])
            self.assertIn("At most", planfiles.add(self.project, "b.txt", b"two")["error"])

    def test_the_plans_context_pack_holds_the_converted_files_next_to_the_projects_own(self):
        import council
        a = planfiles.add(self.project, "Rules.docx", docx())["file"]
        out = pathlib.Path(self.tmp.name) / "run"
        council.build_pack([], out, "", planfiles.paths(self.project, [a["id"]]))
        copy = out / "context" / "files" / "notes" / "01-Rules.md"
        self.assertIn("# Season plan", copy.read_text(encoding="utf-8"))
        self.assertIn("files/notes/01-Rules.md", (out / "context" / "INDEX.md").read_text(encoding="utf-8"))

    def test_the_files_given_to_a_plan_are_named_copies_and_are_dropped_once_it_started(self):
        a = planfiles.add(self.project, "Rules.txt", b"rule one")["file"]
        paths = planfiles.paths(self.project, [a["id"]])
        self.assertEqual([p.name for p in paths], ["Rules.md"])
        self.assertEqual(paths[0].read_text(encoding="utf-8").strip(), "rule one")
        planfiles.consume(self.project, [a["id"]])
        self.assertEqual(planfiles.listing(self.project), [])
        self.assertFalse(paths[0].exists())


if __name__ == "__main__":
    unittest.main()
