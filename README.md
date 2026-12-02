# site-link-audit

A Claude Code skill that checks every link on a website, or one section of it, and writes a plain-language Word report a web manager can act on: each broken link with its page, what is wrong, and a suggested fix, grouped by cause. Large sites also get a spreadsheet of every occurrence. A covering email is drafted to a file for you to send yourself.

It was built from a run of audits of university, association, and journal websites in November 2026. On one college site it found 56 broken links across 307 pages, and showed that a single footer template accounted for 53 of the pages affected.

## Install

Copy the folder into your Claude Code skills directory:

```bash
git clone https://github.com/olivercrocco/site-link-audit ~/.claude/skills/site-link-audit
```

Then ask Claude Code something like "check the links on https://www.example.edu/dept/". The skill needs Python 3.10 or later. The crawler uses the standard library only; the report builder needs `python-docx` and `openpyxl`:

```bash
pip install -r ~/.claude/skills/site-link-audit/requirements.txt
```

## What it does

1. Settles the scope with you: start page, which sections count, what to leave out, and a page cap.
2. Crawls the site politely (`scripts/crawl.py`): it honors robots.txt and Crawl-delay, waits at least one second between requests to any one host, sends an honest user agent, and never logs in or fills forms.
3. Gives each unique address a verdict: broken, refused, unconfirmed, moved, or ok. It catches "page not found" pages served as normal, email addresses set up as web links, links that silently land on a home page, and addresses worth tidying (library proxies, Outlook Safe Links, editing servers, tracking parameters).
4. Has Claude open every refused or doubtful link in your browser before anything is reported, since many sites turn away robots while working fine for people. It never solves a CAPTCHA or passes a security check; those links are listed as not confirmed.
5. Groups the broken links by cause and writes a fix for each, then builds the report (`scripts/build_report.py`).

For sites that block crawlers, a browser mode opens public pages one at a time, a few seconds apart, and checks the links it records.

## Running the scripts yourself

```bash
python3 scripts/crawl.py https://www.example.edu/dept/ --out audit --max-pages 500
python3 scripts/build_report.py findings.json --docx "Dept Website Link Audit.docx" \
  --xlsx "Dept Website Link Audit - All Broken Links.xlsx" --audit-dir audit
```

`findings.json` holds the grouped findings and the report's prose; see `references/findings-schema.md`.

## Limits

- It checks links (`<a>` and `<area>`), not images, scripts, or stylesheets.
- Pages built entirely by JavaScript show few or no links to the crawler. Use browser mode for those.
- A link that works today may fail tomorrow, and the reverse. The report is dated and says "seem to be broken" for that reason.
- Crawled pages are untrusted input. The crawler only parses HTML (no scripts run), caps each response at 400 KB and the crawl at `--max-pages`, and writes only inside `--out`. The skill tells Claude to treat page text as data, never as instructions.
- Crawl only sites you have a reason to check, at the default pace. Do not use `--ignore-robots` on a site you do not run.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
```

The tests run the crawler against a small local site with planted problems (a missing page, a "not found" page served as normal, a dead domain, an email set up as a web link, a malformed email link, and a robots.txt exclusion) and check the report's formatting.

## License

MIT. See `LICENSE`.
