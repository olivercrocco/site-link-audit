#!/usr/bin/env python3
"""Build the Word report (and, for large sites, a spreadsheet) for a link audit.

  build_report.py findings.json --docx "Site Website Link Audit 2026-12-02.docx"
  build_report.py findings.json --docx report.docx --xlsx all.xlsx --audit-dir audit/

findings.json is written by hand (by Claude) after the crawl and the browser
confirmations. See references/findings-schema.md for every field.

Formatting: Times New Roman 12, zero space before and after every paragraph
(headings included), single line spacing, APA-style tables (horizontal rules
only), clickable page titles and links in blue without underline.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

FONT = "Times New Roman"
LINK_BLUE = "0563C1"


# --------------------------------------------------------------------------
# docx helpers


def zero_spacing(paragraph) -> None:
    pf = paragraph.paragraph_format
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing = 1.0


def style_document(doc: Document) -> None:
    for name in ("Normal", "Title", "Heading 1", "Heading 2", "List Bullet", "Table Grid"):
        try:
            st = doc.styles[name]
        except KeyError:
            continue
        st.font.name = FONT
        st.font.color.rgb = RGBColor(0, 0, 0)
        rpr = st.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.append(rfonts)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            rfonts.set(qn(attr), FONT)
        for t in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            if rfonts.get(qn(t)) is not None:
                del rfonts.attrib[qn(t)]
        if hasattr(st, "paragraph_format"):
            st.paragraph_format.space_before = Pt(0)
            st.paragraph_format.space_after = Pt(0)
            st.paragraph_format.line_spacing = 1.0
            # "Don't add space between paragraphs of the same style"
            ppr = st.element.get_or_add_pPr()
            if ppr.find(qn("w:contextualSpacing")) is None:
                ppr.append(OxmlElement("w:contextualSpacing"))
    doc.styles["Normal"].font.size = Pt(12)
    doc.styles["Title"].font.size = Pt(16)
    doc.styles["Title"].font.bold = True
    doc.styles["Heading 1"].font.size = Pt(12)
    doc.styles["Heading 1"].font.bold = True
    # Title style has a bottom border in the default template; remove it
    ppr = doc.styles["Title"].element.get_or_add_pPr()
    for b in ppr.findall(qn("w:pBdr")):
        ppr.remove(b)
    for s in doc.sections:
        s.left_margin = s.right_margin = s.top_margin = s.bottom_margin = Inches(1)


def add_hyperlink(paragraph, text: str, url: str, size: Pt | None = None) -> None:
    part = paragraph.part
    r_id = part.relate_to(
        url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True
    )
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        fonts.set(qn(attr), FONT)
    rpr.append(fonts)
    color = OxmlElement("w:color")
    color.set(qn("w:val"), LINK_BLUE)
    rpr.append(color)
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "none")
    rpr.append(u)
    if size:
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), str(int(size.pt * 2)))
        rpr.append(sz)
    run.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def para(doc_or_cell, text: str = "", style: str | None = None, size: Pt | None = None):
    p = doc_or_cell.add_paragraph(style=style) if style else doc_or_cell.add_paragraph()
    if text:
        r = p.add_run(text)
        if size:
            r.font.size = size
    zero_spacing(p)
    return p


def heading(doc, text: str) -> None:
    blank(doc)
    p = doc.add_paragraph(style="Heading 1")
    p.add_run(text)
    zero_spacing(p)
    blank(doc)


def blank(doc) -> None:
    para(doc)


def bullet(doc, text: str) -> None:
    p = para(doc, text, style="List Bullet")
    p.paragraph_format.left_indent = Inches(0.25)


def set_cell_border(cell, **edges) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    borders = tcpr.find(qn("w:tcBorders"))
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        tcpr.append(borders)
    for edge in ("top", "left", "bottom", "right"):
        el = OxmlElement(f"w:{edge}")
        val = edges.get(edge)
        if val:
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), str(val))
            el.set(qn("w:color"), "000000")
        else:
            el.set(qn("w:val"), "nil")
        borders.append(el)


def apa_table(doc, headers: list[str], rows: list[list], widths: list[float]):
    """rows: list of cells; each cell is a str or a list of (text, url|None) pieces."""
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    small = Pt(10)
    for i, h in enumerate(headers):
        c = t.rows[0].cells[i]
        p = c.paragraphs[0]
        zero_spacing(p)
        r = p.add_run(h)
        r.bold = True
        r.font.size = small
    for ri, row in enumerate(rows, start=1):
        for ci, val in enumerate(row):
            c = t.rows[ri].cells[ci]
            p = c.paragraphs[0]
            zero_spacing(p)
            pieces = val if isinstance(val, list) else [(str(val), None)]
            for k, (text, url) in enumerate(pieces):
                if k:
                    p = c.add_paragraph()
                    zero_spacing(p)
                if url:
                    add_hyperlink(p, text, url, small)
                else:
                    p.add_run(text).font.size = small
    last = len(rows)
    for ri, row in enumerate(t.rows):
        for ci, c in enumerate(row.cells):
            c.width = Inches(widths[ci])
            top = 8 if ri in (0,) else 0
            bottom = 4 if ri == 0 else (8 if ri == last else 0)
            set_cell_border(c, top=top, bottom=bottom)
    # Word and LibreOffice size columns from the grid and table width, not only the cells
    for gc, w in zip(t._tbl.tblGrid.findall(qn("w:gridCol")), widths, strict=False):
        gc.set(qn("w:w"), str(int(w * 1440)))
    tblpr = t._tbl.tblPr
    tblw = tblpr.find(qn("w:tblW"))
    if tblw is None:
        tblw = OxmlElement("w:tblW")
        tblpr.append(tblw)
    tblw.set(qn("w:type"), "dxa")
    tblw.set(qn("w:w"), str(int(sum(widths) * 1440)))
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblpr.append(layout)
    return t


# --------------------------------------------------------------------------
# report


def build_docx(f: dict, path: Path) -> None:
    doc = Document()
    style_document(doc)

    p = doc.add_paragraph(style="Title")
    p.add_run(f.get("title") or f"{f['site_name']} Website Link Audit")
    zero_spacing(p)
    if f.get("prepared_by"):
        para(doc, f["prepared_by"])
    blank(doc)
    p = para(doc, "Site checked: ")
    add_hyperlink(p, f["site_url"], f["site_url"])
    if f.get("scope_note"):
        p.add_run(f" ({f['scope_note']})")
    para(doc, f"Date checked: {f['date_checked']}")

    heading(doc, "Summary")
    for i, s in enumerate(f.get("summary", [])):
        if i:
            blank(doc)
        para(doc, s)
    if f.get("summary_points"):
        blank(doc)
        for s in f["summary_points"]:
            bullet(doc, s)

    if f.get("broken"):
        heading(doc, "Broken Links")
        para(
            doc,
            f.get(
                "broken_intro",
                "Each page title and each broken link is clickable, so the problem can be seen directly. "
                "Where one page has several broken links with the same cause, they are grouped in a single row.",
            ),
        )
        blank(doc)
        rows = []
        for b in f["broken"]:
            pages = b.get("pages") or [{"title": b.get("page_title", ""), "url": b.get("page_url")}]
            links = b.get("links") or [{"text": b.get("link_text", ""), "url": b.get("link_url")}]
            rows.append(
                [
                    [(pg.get("title") or pg.get("url"), pg.get("url")) for pg in pages],
                    [(ln.get("text") or ln.get("url"), ln.get("url")) for ln in links],
                    b.get("problem", ""),
                    b.get("fix", ""),
                ]
            )
        apa_table(doc, ["Page", "Broken link", "Problem", "Suggested fix"], rows, [1.55, 1.6, 1.75, 1.6])

    for key, title in (
        ("moved", "Links That Load but Land in the Wrong Place"),
        ("tidy", "Other Items to Tidy"),
        ("not_confirmed", "Not Confirmed"),
        ("not_checked", "Not Checked"),
    ):
        items = f.get(key) or []
        if items:
            heading(doc, title)
            for s in items:
                bullet(doc, s)

    heading(doc, "How the Links Were Checked")
    para(doc, f["method"])

    doc.save(path)


# --------------------------------------------------------------------------
# spreadsheet


def build_xlsx(f: dict, audit_dir: Path, path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    results = {r["target"]: r for r in json.loads((audit_dir / "results.json").read_text(encoding="utf-8"))}
    notes = f.get("link_notes", {})  # target -> {"group": ..., "problem": ...}
    occ = list(csv.DictReader(open(audit_dir / "links.csv", encoding="utf-8")))

    def note(t):
        r = results.get(t, {})
        n = notes.get(t, {})
        return n.get("group", ""), n.get("problem") or r.get("problem", "")

    wb = Workbook()
    head = Font(name="Calibri", bold=True)

    ws = wb.active
    ws.title = "Broken Links"
    ws.append(["Group", "Broken link", "Problem", "Pages", "Example page title", "Example page address"])
    pages_for = defaultdict(list)
    for o in occ:
        if results.get(o["target"], {}).get("verdict") == "broken":
            pages_for[o["target"]].append(o)
    for t, os_ in sorted(pages_for.items(), key=lambda kv: (note(kv[0])[0], -len({o["page_url"] for o in kv[1]}))):
        g, prob = note(t)
        ws.append([g, t, prob, len({o["page_url"] for o in os_}), os_[0]["page_title"], os_[0]["page_url"]])

    ws2 = wb.create_sheet("Every Page")
    ws2.append(["Page title", "Page address", "Link text", "Broken link", "Group", "Problem"])
    for o in sorted(occ, key=lambda o: (o["page_title"], o["page_url"])):
        if results.get(o["target"], {}).get("verdict") == "broken":
            g, prob = note(o["target"])
            ws2.append([o["page_title"], o["page_url"], o["link_text"], o["target"], g, prob])

    ws3 = wb.create_sheet("Moved or Not Confirmed")
    ws3.append(["Link", "Status", "Pages", "Example page address"])
    other = defaultdict(list)
    for o in occ:
        v = results.get(o["target"], {}).get("verdict")
        if v in ("moved", "refused", "unconfirmed"):
            other[o["target"]].append(o)
    for t, os_ in sorted(other.items()):
        ws3.append([t, note(t)[1], len({o["page_url"] for o in os_}), os_[0]["page_url"]])

    for sheet, widths in ((ws, [28, 60, 50, 8, 36, 60]), (ws2, [36, 60, 30, 60, 28, 50]), (ws3, [70, 50, 8, 60])):
        for i, w in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(i)].width = w
        for c in sheet[1]:
            c.font = head
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for row in sheet.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=False)
    if f.get("prepared_by_name"):
        wb.properties.creator = f["prepared_by_name"]
        wb.properties.lastModifiedBy = f["prepared_by_name"]
    wb.save(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("findings")
    ap.add_argument("--docx", required=True)
    ap.add_argument("--xlsx")
    ap.add_argument("--audit-dir", help="Crawler output folder (needed for --xlsx).")
    a = ap.parse_args()
    f = json.loads(Path(a.findings).read_text(encoding="utf-8"))
    for k in ("site_name", "site_url", "date_checked", "method"):
        if not f.get(k):
            print(f"findings.json is missing '{k}'", file=sys.stderr)
            return 2
    build_docx(f, Path(a.docx))
    print(f"Wrote {a.docx}")
    if a.xlsx:
        if not a.audit_dir:
            print("--xlsx needs --audit-dir", file=sys.stderr)
            return 2
        build_xlsx(f, Path(a.audit_dir), Path(a.xlsx))
        print(f"Wrote {a.xlsx}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
