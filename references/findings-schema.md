# findings.json

Written by hand after the crawl and the browser checks. `build_report.py` reads it. Only the four required fields must be present; empty or missing sections are left out of the report.

```json
{
  "site_name": "College of Example",
  "site_url": "https://www.example.edu/college/",
  "scope_note": "college pages only; the five school sites were excluded",
  "date_checked": "2 December 2026",
  "prepared_by": "Prepared by A. Person with research and drafting assistance from Claude (Anthropic).",
  "prepared_by_name": "A. Person",

  "summary": [
    "The check covered 307 college pages and about 1,570 unique links.",
    "Fifty-six unique links are broken, spread across 75 of those pages, and most fall into three groups."
  ],
  "summary_points": [
    "Thirty-three point to pages on the old school websites, retired in 2025.",
    "One footer link, \"Login,\" returns Not Found and repeats across 53 pages; fixing the footer template clears it everywhere.",
    "Eighteen point to outside sites that have moved or closed."
  ],

  "broken_intro": "(optional; a default sentence is used)",
  "broken": [
    {
      "pages": [{"title": "About the College", "url": "https://www.example.edu/college/about/"}],
      "links": [{"text": "School of Kinesiology", "url": "https://www.example.edu/kines/"}],
      "problem": "Links to the retired Kinesiology site, which returns \"Forbidden.\"",
      "fix": "Link to https://www.example.edu/college/kinesiology/."
    }
  ],

  "moved": ["Scholarly Journals page: the three \"Submit a Manuscript\" links now open the publisher's subscription pages. Link to the journal's submission site instead."],
  "tidy": ["Past Projects: an article is linked through the library proxy, which works only for signed-in library users. The plain DOI link works for everyone."],
  "not_confirmed": ["One journal article page showed a security check in the browser and was not opened further."],
  "not_checked": ["Pages behind the member login.", "Public pages beyond the first 500 reached from the home page."],

  "method": "A crawler started at the college home page on 1 and 2 December 2026 and followed every link within example.edu/college, skipping the five school sites, at about one request per second, as the site's robots.txt file permits. It recorded every link on those pages and requested each linked address, following redirects. Links that returned an error, or that refused the automated request, were then opened individually in a web browser to confirm the result.",

  "link_notes": {
    "https://www.example.edu/kines/": {"group": "Retired school sites", "problem": "The retired Kinesiology site returns \"Forbidden.\""}
  }
}
```

Fields:

| Field | Required | Notes |
|---|---|---|
| site_name | yes | Used in the title: "<site_name> Website Link Audit". Override with `title`. |
| site_url | yes | Shown as a link under the title. |
| date_checked | yes | Written out ("2 December 2026"). Give both days if the crawl ran over two. |
| method | yes | One paragraph; see SKILL.md step 5. |
| scope_note | no | Shown in parentheses after the site address. |
| prepared_by | no | The disclosure line under the title. |
| prepared_by_name | no | Set as the spreadsheet's author. |
| summary | no | Paragraphs. Numbers first. |
| summary_points | no | Bulleted causes, each with its count. |
| broken | no | Table rows. `pages` and `links` are lists, so one row can group several. |
| moved, tidy, not_confirmed, not_checked | no | Bulleted lists of plain sentences. |
| link_notes | no | Spreadsheet only: a group name and a plain problem statement for each broken address, replacing the crawler's generic wording. |
