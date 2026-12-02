"""The report builder: required fields, zero paragraph spacing, links, spreadsheet."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import openpyxl
from docx import Document
from docx.oxml.ns import qn

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

FINDINGS = {
    "site_name": "Test Site",
    "site_url": "https://www.example.edu/",
    "date_checked": "2 December 2026",
    "prepared_by": "Prepared by A. Person with research and drafting assistance from Claude (Anthropic).",
    "prepared_by_name": "A. Person",
    "summary": ["The check covered 4 pages and 8 unique links."],
    "summary_points": ["Two are on the site itself."],
    "broken": [
        {
            "pages": [{"title": "Home", "url": "https://www.example.edu/"}],
            "links": [{"text": "Missing", "url": "https://www.example.edu/missing"}],
            "problem": "Returns Not Found.",
            "fix": "Remove the link.",
        }
    ],
    "tidy": ["One proxy link."],
    "not_checked": ["Pages behind the login."],
    "method": "A crawler started at the home page.",
    "link_notes": {"https://www.example.edu/missing": {"group": "Own pages"}},
}


def run(tmp_path, findings, *extra):
    f = tmp_path / "findings.json"
    f.write_text(json.dumps(findings), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "build_report.py"), str(f), *extra], capture_output=True, text=True
    )


def test_docx_spacing_and_links(tmp_path):
    out = tmp_path / "r.docx"
    assert run(tmp_path, FINDINGS, "--docx", str(out)).returncode == 0
    d = Document(out)
    for p in d.paragraphs:
        assert p.paragraph_format.space_before is not None and p.paragraph_format.space_before.pt == 0, p.text
        assert p.paragraph_format.space_after is not None and p.paragraph_format.space_after.pt == 0, p.text
    headings = [p.text for p in d.paragraphs if p.style.name == "Heading 1"]
    assert headings == ["Summary", "Broken Links", "Other Items to Tidy", "Not Checked", "How the Links Were Checked"]
    links = d.element.body.findall(".//" + qn("w:hyperlink"))
    assert len(links) == 3  # site address, page title, broken link
    for u in d.element.body.iter(qn("w:u")):
        assert u.get(qn("w:val")) == "none"


def test_missing_required_field(tmp_path):
    bad = {k: v for k, v in FINDINGS.items() if k != "method"}
    r = run(tmp_path, bad, "--docx", str(tmp_path / "r.docx"))
    assert r.returncode == 2
    assert "method" in r.stderr


def test_xlsx(tmp_path):
    audit = tmp_path / "audit"
    audit.mkdir()
    (audit / "results.json").write_text(
        json.dumps(
            [
                {"target": "https://www.example.edu/missing", "verdict": "broken", "problem": "Returns Not Found."},
                {"target": "https://social.example.com/x", "verdict": "refused", "problem": "Refused."},
            ]
        ),
        encoding="utf-8",
    )
    (audit / "links.csv").write_text(
        "page_url,page_title,link_text,href,target,kind,verdict,problem\n"
        "https://www.example.edu/,Home,Missing,/missing,https://www.example.edu/missing,web,broken,x\n"
        "https://www.example.edu/a,A,Missing,/missing,https://www.example.edu/missing,web,broken,x\n"
        "https://www.example.edu/,Home,Social,https://social.example.com/x,https://social.example.com/x,web,refused,x\n",
        encoding="utf-8",
    )
    xlsx = tmp_path / "r.xlsx"
    r = run(tmp_path, FINDINGS, "--docx", str(tmp_path / "r.docx"), "--xlsx", str(xlsx), "--audit-dir", str(audit))
    assert r.returncode == 0, r.stderr
    wb = openpyxl.load_workbook(xlsx)
    assert wb.sheetnames == ["Broken Links", "Every Page", "Moved or Not Confirmed"]
    row = [c.value for c in wb["Broken Links"][2]]
    assert row[0] == "Own pages" and row[3] == 2
    assert wb["Every Page"].max_row == 3
    assert wb["Moved or Not Confirmed"].max_row == 2
    assert wb.properties.creator == "A. Person"
