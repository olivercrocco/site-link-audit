"""End-to-end tests: crawl a small local site and check every verdict."""

from __future__ import annotations

import csv
import functools
import json
import subprocess
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import crawl  # noqa: E402

PAGES = {
    "index.html": """<html><head><title>Home</title></head><body>
<a href="good.html">Good page</a>
<a href="missing.html">Missing</a>
<a href="soft.html">Soft</a>
<a href="private/secret.html">Private</a>
<a href="https://no-such-host-zz9.invalid/page">Dead domain</a>
<a href="http://jane.doe@example.org">Jane</a>
<a href="mailto:bad@@x">Bad mail</a>
<a href="mailto:ok@example.org">OK mail</a>
<a href="#top">Top</a>
<a href="javascript:void(0)">JS</a>
<a href="good.html#sec"><img alt="Pic"></a>
<a href="dept">Department</a>
</body></html>""",
    # Reached through a redirect (dept -> dept/), with a root-relative link,
    # a folder-relative link, and an analytics tag that must never be requested.
    "dept/index.html": """<html><head><title>Dept</title>
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TEST"></script>
<script>window.dataLayer=[];function gtag(){dataLayer.push(arguments)}gtag('config','G-TEST');</script>
</head><body>
<a href="/good.html">Root-relative</a>
<a href="inner.html">Folder-relative</a>
</body></html>""",
    "dept/inner.html": "<html><head><title>Inner</title></head><body></body></html>",
    "good.html": '<html><head><title>Good</title></head><body><a href="index.html">Home</a></body></html>',
    "soft.html": "<html><head><title>Page Not Found | Example</title></head><body>gone</body></html>",
    "private/secret.html": "<html><head><title>Secret</title></head><body></body></html>",
    "robots.txt": "User-agent: *\nDisallow: /private/\n",
}


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp("site")
    for name, body in PAGES.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(root)))
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


@pytest.fixture(scope="module")
def audit(site, tmp_path_factory):
    out = tmp_path_factory.mktemp("audit")
    subprocess.run(
        [sys.executable, str(SCRIPTS / "crawl.py"), site, "--out", str(out), "--delay", "0.05"],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    results = {r["target"]: r for r in json.loads((out / "results.json").read_text(encoding="utf-8"))}
    return site, out, results


def verdict(results, target):
    return results[target]["verdict"]


def test_good_pages_ok(audit):
    site, _, results = audit
    assert verdict(results, site + "good.html") == "ok"
    assert verdict(results, "mailto:ok@example.org") == "ok"


def test_not_found(audit):
    site, _, results = audit
    assert verdict(results, site + "missing.html") == "broken"


def test_soft_404(audit):
    site, _, results = audit
    r = results[site + "soft.html"]
    assert r["verdict"] == "broken"
    assert "Page Not Found" in r["problem"]


def test_dead_domain(audit):
    _, _, results = audit
    assert verdict(results, "https://no-such-host-zz9.invalid/page") == "broken"


def test_email_as_web_link(audit):
    _, _, results = audit
    r = results["http://jane.doe@example.org/"]
    assert r["verdict"] == "broken"
    assert "mailto" in r["problem"]


def test_malformed_mailto(audit):
    _, _, results = audit
    assert verdict(results, "mailto:bad@@x") == "broken"


def test_fragments_and_scripts_skipped(audit):
    _, out, _ = audit
    hrefs = [row["href"] for row in csv.DictReader(open(out / "links.csv", encoding="utf-8"))]
    assert "#top" not in hrefs
    assert not any(h.startswith("javascript:") for h in hrefs)


def test_robots_respected(audit):
    site, out, _ = audit
    crawled = [row["url"] for row in csv.DictReader(open(out / "pages.csv", encoding="utf-8"))]
    assert site + "private/secret.html" not in crawled


def test_image_alt_used_as_link_text(audit):
    _, out, _ = audit
    texts = [row["link_text"] for row in csv.DictReader(open(out / "links.csv", encoding="utf-8"))]
    assert "Pic" in texts


def test_pages_file_mode(site, tmp_path):
    pages = tmp_path / "pages.jsonl"
    pages.write_text(
        json.dumps(
            {
                "url": site,
                "title": "Home",
                "links": [
                    {"text": "Missing", "href": site + "missing.html"},
                    {"text": "Good", "href": site + "good.html"},
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "audit"
    subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "crawl.py"),
            site,
            "--pages-file",
            str(pages),
            "--out",
            str(out),
            "--delay",
            "0.05",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    results = {r["target"]: r for r in json.loads((out / "results.json").read_text(encoding="utf-8"))}
    assert results[site + "missing.html"]["verdict"] == "broken"
    assert results[site + "good.html"]["verdict"] == "ok"


@pytest.mark.parametrize(
    "url,flag",
    [
        ("https://nam02.safelinks.protection.outlook.com/?url=https%3A%2F%2Fx.org", "Safe Links"),
        ("https://www-tandfonline-com.libezp.lib.example.edu/doi/10.1/x", "library proxy"),
        ("http://cms.example.net/page.htm", "editing or staging"),
        ("https://example.org/page?utm_source=news", "tracking"),
    ],
)
def test_tidy_rules(url, flag):
    v = crawl.judge(url, {"status": 200, "error": "", "final_url": url, "chain": [], "body": "<title>Fine</title>"})
    assert v["verdict"] == "ok"
    assert flag in v["tidy"]


def test_redirect_to_home_is_moved():
    url = "https://example.org/programs/old-page"
    v = crawl.judge(
        url,
        {
            "status": 200,
            "error": "",
            "final_url": "https://example.org/",
            "chain": [(301, "https://example.org/")],
            "body": "<title>Example</title>",
        },
    )
    assert v["verdict"] == "moved"


def test_refused_and_challenge():
    url = "https://example.org/a"
    base = {"error": "", "final_url": url, "chain": []}
    assert crawl.judge(url, {**base, "status": 403, "body": "<title>Forbidden</title>"})["verdict"] == "refused"
    assert (
        crawl.judge(url, {**base, "status": 403, "body": "<title>Just a moment...</title>"})["verdict"] == "unconfirmed"
    )
    assert crawl.judge(url, {**base, "status": 410, "body": ""})["verdict"] == "broken"


def test_root_relative_resolves_from_site_root(audit):
    site, out, results = audit
    rows = [r for r in csv.DictReader(open(out / "links.csv", encoding="utf-8")) if r["href"] == "/good.html"]
    assert rows and all(r["target"] == site + "good.html" for r in rows)
    assert not any("dept/good.html" in t for t in results)


def test_relative_links_resolve_after_redirect(audit):
    site, _, results = audit
    assert verdict(results, site + "dept/inner.html") == "ok"
    assert site + "inner.html" not in results


def test_analytics_never_requested(audit):
    _, out, results = audit
    targets = list(results) + [r["target"] for r in csv.DictReader(open(out / "links.csv", encoding="utf-8"))]
    assert not any("googletagmanager" in t or "google-analytics" in t for t in targets)
