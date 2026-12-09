#!/usr/bin/env python3
"""Crawl a website section and check every link on it.

Standard library only. It never runs a page's JavaScript, so it does not
trigger the audited site's analytics (Google Analytics, Tag Manager, and the
like). Links are resolved with urljoin against the page that actually loaded,
so root-relative addresses (/dept/page.php) resolve from the site root.

Polite by default: honors robots.txt (including
Crawl-delay), waits at least --delay seconds between requests to the same
host, sends an honest user agent, and never logs in or submits forms.

Two ways to run:

  Crawl mode (the usual case):
    crawl.py https://www.example.edu/dept/ --out audit/ --max-pages 400

  Pages-file mode (for sites that block automated crawlers; pages were
  opened in a browser and their links recorded as JSON lines, one page per
  line: {"url": ..., "title": ..., "links": [{"text": ..., "href": ...}]}):
    crawl.py https://www.example.org/ --pages-file pages.jsonl --out audit/

Outputs in --out:
  pages.csv     every page visited: address, title, status, links found
  links.csv     every link occurrence: page, link text, target
  results.json  one verdict per unique target address
  summary.txt   counts by verdict, ready to paste into notes

Rerunning with --resume reuses verdicts already in results.json, so a long
audit can be stopped and continued.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import gzip
import html
import json
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path

DEFAULT_UA = "Mozilla/5.0 (compatible; site-link-audit/1.0; +https://github.com/olivercrocco/site-link-audit)"
TIMEOUT = 20
MAX_BODY = 400_000

# Status codes that usually mean "the server refused a robot", not "the page
# is gone". These are confirmed in a browser before being reported.
REFUSED_CODES = {401, 403, 405, 406, 429, 451, 503, 999}

SOFT_404_PATTERNS = re.compile(
    r"(page not found|not found|404|no longer available|page (does not|doesn't) exist|"
    r"could not be found|cannot be found|page is unavailable|has been removed)",
    re.I,
)
CHALLENGE_PATTERNS = re.compile(
    r"(just a moment|attention required|verify you are human|are you a robot|"
    r"security check|checking your browser|access denied|captcha)",
    re.I,
)

# Address patterns worth tidying even when they load.
TIDY_RULES = [
    (
        re.compile(r"safelinks\.protection\.outlook\.com", re.I),
        "Wrapped in an Outlook Safe Links address copied from an email; link to the destination directly.",
    ),
    (
        re.compile(r"(\.|^)(libezp|ezproxy|proxy\.lib)[.\-]", re.I),
        "Goes through a library proxy that works only for signed-in library users; use the plain DOI or publisher link.",
    ),
    (
        re.compile(r"://(cms|edit|staging|stage|dev|test|preview|admin)\.", re.I),
        "Points to an editing or staging server the public may not reach.",
    ),
    (
        re.compile(r"://(localhost|127\.0\.0\.1)", re.I),
        "Points to a local address that works only on the author's computer.",
    ),
    (
        re.compile(r"[?&](utm_[a-z]+|fbclid|gclid|mc_eid)=", re.I),
        "Carries tracking parameters; a clean address is more stable.",
    ),
]


# --------------------------------------------------------------------------
# HTML parsing


class LinkParser(HTMLParser):
    """Collect title and every a/area href with its visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self.base: str | None = None
        self.links: list[dict] = []
        self._open: list[dict] = []
        self.meta_refresh: str | None = None
        self.noindex_follow = True

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "base" and a.get("href"):
            self.base = a["href"]
        elif tag == "meta":
            if a.get("http-equiv", "").lower() == "refresh" and "url=" in a.get("content", "").lower():
                self.meta_refresh = a["content"].split("=", 1)[1].strip(" '\"")
            if a.get("name", "").lower() == "robots" and "nofollow" in a.get("content", "").lower():
                self.noindex_follow = False
        elif tag in ("a", "area") and "href" in a:
            rec = {"href": a["href"].strip(), "text": a.get("aria-label", "") or a.get("title", "")}
            self.links.append(rec)
            if tag == "a":
                rec["text"] = ""
                rec["_fallback"] = a.get("aria-label", "") or a.get("title", "")
                self._open.append(rec)
        elif tag == "img" and self._open:
            alt = a.get("alt", "").strip()
            if alt:
                self._open[-1]["text"] += f" {alt}"

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._open:
            rec = self._open.pop()
            rec["text"] = " ".join(rec["text"].split()) or rec.pop("_fallback", "")
            rec.pop("_fallback", None)

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        for rec in self._open:
            rec["text"] += data


# --------------------------------------------------------------------------
# URL helpers


def normalize(url: str) -> str:
    """Drop the fragment, lowercase scheme and host, keep everything else."""
    p = urllib.parse.urlsplit(url)
    netloc = p.netloc.lower()
    if (p.scheme == "http" and netloc.endswith(":80")) or (p.scheme == "https" and netloc.endswith(":443")):
        netloc = netloc.rsplit(":", 1)[0]
    path = p.path or "/"
    return urllib.parse.urlunsplit((p.scheme.lower(), netloc, path, p.query, ""))


def in_scope(url: str, scopes: list[str], excludes: list[str]) -> bool:
    u = url.lower()
    if any(u.startswith(e.lower()) for e in excludes):
        return False
    return any(u.startswith(s.lower()) for s in scopes)


def classify_href(href: str) -> str:
    h = href.strip().lower()
    if not h or h.startswith("#"):
        return "fragment"
    if h.startswith(("javascript:", "data:", "about:")):
        return "script"
    if h.startswith("mailto:"):
        return "mailto"
    if h.startswith(("tel:", "sms:", "fax:")):
        return "tel"
    if re.match(r"^[a-z][a-z0-9+.\-]*:", h) and not h.startswith(("http:", "https:")):
        return "other-scheme"
    return "web"


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def check_mailto(href: str) -> dict:
    addr = urllib.parse.unquote(href[7:].split("?", 1)[0]).strip()
    addrs = [x.strip() for x in addr.split(",") if x.strip()]
    if not addrs:
        return {"verdict": "broken", "problem": "Email link has no address."}
    bad = [x for x in addrs if not EMAIL_RE.match(x)]
    if bad:
        return {"verdict": "broken", "problem": f"Email link address looks malformed: {', '.join(bad)}"}
    return {"verdict": "ok", "problem": ""}


def email_as_web_link(href: str) -> bool:
    """An email address entered as a web address, e.g. http://name@school.edu."""
    p = urllib.parse.urlsplit(href)
    if "@" in p.netloc and "." in p.netloc.split("@")[-1] and not p.path.strip("/"):
        return True
    last = p.path.rstrip("/").rsplit("/", 1)[-1]
    return bool(EMAIL_RE.match(urllib.parse.unquote(last)))


# --------------------------------------------------------------------------
# Fetching


class Throttle:
    """At most one request per host every `delay` seconds."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.per_host: dict[str, float] = {}
        self.host_delay: dict[str, float] = {}
        self.locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self.guard = threading.Lock()

    def set_host_delay(self, host: str, delay: float) -> None:
        self.host_delay[host] = max(self.delay, delay)

    def wait(self, host: str) -> None:
        with self.guard:
            lock = self.locks[host]
        with lock:
            d = self.host_delay.get(host, self.delay)
            last = self.per_host.get(host, 0.0)
            now = time.monotonic()
            if now - last < d:
                time.sleep(d - (now - last))
            self.per_host[host] = time.monotonic()


class RedirectRecorder(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            chain = getattr(req, "chain", [])
            new.chain = chain + [(code, newurl)]
        return new


def build_opener(insecure: bool = False):
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return urllib.request.build_opener(RedirectRecorder(), urllib.request.HTTPSHandler(context=ctx))


OPENER = build_opener()


def fetch(url: str, ua: str, throttle: Throttle, want_body: bool) -> dict:
    """GET a URL; return status, final URL, redirect chain, content type, and
    (for HTML when wanted, or always for soft-404 checks) a capped body."""
    host = urllib.parse.urlsplit(url).netloc
    throttle.wait(host)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        },
    )
    req.chain = []
    out = {"url": url, "status": None, "final_url": url, "chain": [], "ctype": "", "body": "", "error": ""}
    try:
        with OPENER.open(req, timeout=TIMEOUT) as r:
            out["status"] = r.status
            out["final_url"] = r.geturl()
            out["chain"] = getattr(req, "chain", [])
            out["ctype"] = r.headers.get("Content-Type", "")
            if "html" in out["ctype"].lower() or want_body:
                raw = r.read(MAX_BODY)
                enc = r.headers.get("Content-Encoding", "").lower()
                try:
                    if enc == "gzip":
                        raw = gzip.decompress(raw)
                    elif enc == "deflate":
                        raw = zlib.decompress(raw)
                except Exception:
                    pass  # truncated compressed body; title may still parse
                charset = "utf-8"
                m = re.search(r"charset=([\w\-]+)", out["ctype"], re.I)
                if m:
                    charset = m.group(1)
                out["body"] = raw.decode(charset, errors="replace")
    except urllib.error.HTTPError as e:
        out["status"] = e.code
        out["final_url"] = e.geturl() or url
        out["chain"] = getattr(req, "chain", [])
        try:
            out["body"] = e.read(50_000).decode("utf-8", errors="replace")
        except Exception:
            pass
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, socket.gaierror):
            out["error"] = "dns"
        elif isinstance(reason, ssl.SSLError) or "CERTIFICATE" in str(reason).upper():
            out["error"] = "ssl"
        elif isinstance(reason, (TimeoutError, socket.timeout)):
            out["error"] = "timeout"
        elif isinstance(reason, ConnectionRefusedError):
            out["error"] = "refused-connection"
        else:
            out["error"] = f"network: {reason}"
    except TimeoutError:
        out["error"] = "timeout"
    except Exception as e:  # malformed URL, bad status line, etc.
        out["error"] = f"other: {type(e).__name__}: {e}"
    return out


DOI_RE = re.compile(r"^https?://(dx\.)?doi\.org/(10\.[^?#]+)", re.I)


def doi_registered(target: str, ua: str, throttle: Throttle) -> bool | None:
    """Ask the DOI registry (not the publisher) whether a DOI exists.
    Returns True, False, or None when the registry could not be reached."""
    m = DOI_RE.match(target)
    if not m:
        return None
    doi = urllib.parse.unquote(m.group(2))
    f = fetch("https://doi.org/api/handles/" + urllib.parse.quote(doi, safe="/"), ua, throttle, want_body=True)
    if f["status"] == 200:
        try:
            return json.loads(f["body"]).get("responseCode") == 1
        except ValueError:
            return None
    if f["status"] == 404:
        return False
    return None


def page_title(body: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    return " ".join(html.unescape(m.group(1)).split()) if m else ""


def judge(target: str, f: dict) -> dict:
    """Turn a fetch result into a verdict.

    verdict values:
      ok          loads normally
      broken      not found, gone, DNS failure, or a soft 404 page
      refused     server refused the automated request; confirm in a browser
      moved       loads, but only after a redirect to a general or different page
      unconfirmed timeout, SSL problem, or security check; confirm in a browser
    """
    status, err = f["status"], f["error"]
    title = page_title(f["body"]) if f["body"] else ""
    v = {
        "target": target,
        "status": status,
        "error": err,
        "final_url": f["final_url"],
        "redirects": len(f["chain"]),
        "title": title,
        "verdict": "ok",
        "problem": "",
    }

    if err == "dns":
        v.update(verdict="broken", problem="The site's address no longer exists (domain not found).")
    elif err == "refused-connection":
        v.update(verdict="broken", problem="The server refuses connections.")
    elif err == "ssl":
        v.update(verdict="unconfirmed", problem="Security certificate error; check in a browser.")
    elif err == "timeout":
        v.update(verdict="unconfirmed", problem="Timed out; check in a browser.")
    elif err:
        v.update(verdict="unconfirmed", problem=f"Could not be requested ({err}).")
    elif status in (404, 410):
        v.update(verdict="broken", problem="Returns “Not Found.”" if status == 404 else "Returns “Gone.”")
    elif status in REFUSED_CODES:
        if title and CHALLENGE_PATTERNS.search(title):
            v.update(verdict="unconfirmed", problem="Shows a security check to automated visitors.")
        else:
            v.update(
                verdict="refused", problem=f"Refused the automated request (status {status}); confirm in a browser."
            )
    elif status and status >= 500:
        v.update(verdict="broken", problem=f"Server error (status {status}).")
    elif status and status >= 400:
        v.update(verdict="broken", problem=f"Returns an error (status {status}).")
    elif status and 200 <= status < 300:
        if title and SOFT_404_PATTERNS.search(title):
            v.update(verdict="broken", problem=f"Loads a page titled “{title}.”")
        elif title and CHALLENGE_PATTERNS.search(title):
            v.update(verdict="unconfirmed", problem="Shows a security check to automated visitors.")
        elif f["chain"]:
            src = urllib.parse.urlsplit(target)
            dst = urllib.parse.urlsplit(f["final_url"])
            src_deep = src.path.strip("/") != ""
            dst_root = dst.path.strip("/") in ("", "index.html", "index.php", "home", "en", "default.aspx")
            if src_deep and dst_root and not src.query:
                v.update(
                    verdict="moved", problem="Loads, but lands on the site's home page rather than the page linked."
                )
            elif src.netloc.lower().removeprefix("www.") != dst.netloc.lower().removeprefix("www.") and re.search(
                r"(login|signin|sign-in|auth|sso|cas/)", dst.path + dst.query, re.I
            ):
                v.update(verdict="moved", problem="Redirects to a sign-in page.")
    for rx, note in TIDY_RULES:
        if rx.search(target):
            v["tidy"] = note
            break
    return v


# --------------------------------------------------------------------------
# Main


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("start", help="Start page, e.g. https://www.example.edu/dept/")
    ap.add_argument(
        "--scope",
        action="append",
        default=[],
        help="Address prefix that counts as part of the site (repeatable). Default: the start page's folder.",
    )
    ap.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Address prefix to leave out of the crawl (repeatable), e.g. a school site inside a college site.",
    )
    ap.add_argument("--max-pages", type=int, default=500, help="Stop crawling after this many pages (default 500).")
    ap.add_argument("--delay", type=float, default=1.0, help="Seconds between requests to one host (default 1.0).")
    ap.add_argument("--workers", type=int, default=6, help="Hosts checked in parallel (default 6).")
    ap.add_argument("--user-agent", default=DEFAULT_UA)
    ap.add_argument("--no-external", action="store_true", help="Check only links inside the site.")
    ap.add_argument("--pages-file", help="JSON lines of pages recorded in a browser; skips the crawl.")
    ap.add_argument(
        "--ignore-robots",
        action="store_true",
        help="Do not consult robots.txt. Only for a site you run or have permission to crawl.",
    )
    ap.add_argument("--resume", action="store_true", help="Reuse verdicts already saved in --out/results.json.")
    ap.add_argument("--out", required=True, help="Output folder.")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    start = normalize(args.start)
    if not args.scope:
        sp = urllib.parse.urlsplit(start)
        folder = sp.path if sp.path.endswith("/") else sp.path.rsplit("/", 1)[0] + "/"
        args.scope = [urllib.parse.urlunsplit((sp.scheme, sp.netloc, folder, "", ""))]
    scopes = [normalize(s) for s in args.scope]
    # http and https versions of the same scope both count
    scopes += [
        s.replace("https://", "http://", 1) if s.startswith("https://") else s.replace("http://", "https://", 1)
        for s in scopes
    ]
    excludes = [normalize(e) for e in args.exclude]

    throttle = Throttle(args.delay)
    robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def robots_for(url: str):
        sp = urllib.parse.urlsplit(url)
        key = f"{sp.scheme}://{sp.netloc}"
        if key not in robots:
            rp = urllib.robotparser.RobotFileParser()
            f = fetch(key + "/robots.txt", args.user_agent, throttle, want_body=True)
            if f["status"] == 200 and f["body"]:
                rp.parse(f["body"].splitlines())
                cd = rp.crawl_delay(args.user_agent) or rp.crawl_delay("*")
                if cd:
                    throttle.set_host_delay(sp.netloc, float(cd))
                robots[key] = rp
            else:
                robots[key] = None  # no robots.txt: everything allowed
        return robots[key]

    def allowed(url: str) -> bool:
        if args.ignore_robots:
            return True
        rp = robots_for(url)
        return rp is None or rp.can_fetch(args.user_agent, url)

    pages: list[dict] = []  # page records
    occurrences: list[dict] = []  # link occurrences
    skipped_robots: list[str] = []

    def record_links(page_url: str, title: str, links: list[dict], base: str | None = None):
        for ln in links:
            href = html.unescape(ln.get("href", "")).strip()
            kind = classify_href(href)
            if kind in ("fragment", "script"):
                continue
            absolute = urllib.parse.urljoin(base or page_url, href) if kind == "web" else href
            occurrences.append(
                {
                    "page_url": page_url,
                    "page_title": title,
                    "link_text": " ".join((ln.get("text") or "").split())[:200],
                    "href": href,
                    "target": normalize(absolute) if kind == "web" else absolute,
                    "kind": kind,
                }
            )

    # ---- gather pages
    if args.pages_file:
        with open(args.pages_file, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                url = normalize(rec["url"])
                pages.append(
                    {
                        "url": url,
                        "title": rec.get("title", ""),
                        "status": rec.get("status", 200),
                        "links_found": len(rec.get("links", [])),
                    }
                )
                record_links(url, rec.get("title", ""), rec.get("links", []))
    else:
        if not allowed(start):
            print(
                f"robots.txt does not allow crawling {start}. Stop, or use browser mode with the owner's blessing.",
                file=sys.stderr,
            )
            return 2
        queue, seen = [start], {start}
        while queue and len(pages) < args.max_pages:
            url = queue.pop(0)
            if not allowed(url):
                skipped_robots.append(url)
                continue
            f = fetch(url, args.user_agent, throttle, want_body=False)
            final = normalize(f["final_url"])
            ctype = f["ctype"].lower()
            rec = {
                "url": url,
                "title": "",
                "status": f["status"] or f["error"],
                "links_found": 0,
                "final_url": final if final != url else "",
                "html": "html" in ctype,
            }
            if f["body"] and "html" in ctype:
                p = LinkParser()
                try:
                    p.feed(f["body"])
                except Exception:
                    pass
                rec["title"] = " ".join(p.title.split())
                rec["links_found"] = len(p.links)
                page_links = list(p.links)
                if p.meta_refresh:
                    page_links.append({"href": p.meta_refresh, "text": "(automatic redirect)"})
                # Resolve relative links against the page that actually loaded,
                # not the address requested: after a redirect the two can sit in
                # different folders. Root-relative links (/x/y) are unaffected.
                page_base = urllib.parse.urljoin(f["final_url"] or url, p.base) if p.base else (f["final_url"] or url)
                record_links(url, rec["title"], page_links, page_base)
                if p.noindex_follow and in_scope(final, scopes, excludes):
                    for ln in page_links:
                        if classify_href(ln["href"]) != "web":
                            continue
                        nxt = normalize(urllib.parse.urljoin(page_base, html.unescape(ln["href"])))
                        if nxt in seen or not in_scope(nxt, scopes, excludes):
                            continue
                        if re.search(
                            r"\.(pdf|docx?|xlsx?|pptx?|zip|jpe?g|png|gif|mp[34]|mov|csv)$",
                            urllib.parse.urlsplit(nxt).path,
                            re.I,
                        ):
                            continue  # files are checked as links, not crawled as pages
                        seen.add(nxt)
                        queue.append(nxt)
            pages.append(rec)
            if len(pages) % 25 == 0:
                print(
                    f"  {len(pages)} pages crawled, {len(queue)} queued, {len(occurrences)} link occurrences",
                    flush=True,
                )
        if queue:
            print(f"Stopped at --max-pages {args.max_pages}; {len(queue)} in-scope pages were not reached.", flush=True)
            (out / "not_reached.txt").write_text("\n".join(queue), encoding="utf-8")

    # ---- check every unique target
    results: dict[str, dict] = {}
    if args.resume and (out / "results.json").exists():
        results = {r["target"]: r for r in json.loads((out / "results.json").read_text(encoding="utf-8"))}

    page_status = {p["url"]: p for p in pages}
    targets = sorted({o["target"] for o in occurrences})
    todo = []
    for t in targets:
        if t in results:
            continue
        kind = classify_href(t)
        if kind == "mailto":
            results[t] = {"target": t, **check_mailto(t), "status": None, "error": "", "final_url": t}
        elif kind in ("tel", "other-scheme"):
            results[t] = {"target": t, "verdict": "ok", "problem": "", "status": None, "error": "", "final_url": t}
        elif email_as_web_link(t):
            results[t] = {
                "target": t,
                "verdict": "broken",
                "status": None,
                "error": "",
                "final_url": t,
                "problem": "An email address set up as a web link; it should be a mailto: link.",
            }
        elif args.no_external and not in_scope(t, scopes, excludes):
            continue
        elif (
            t in page_status
            and isinstance(page_status[t]["status"], int)
            and page_status[t]["status"] == 200
            and not SOFT_404_PATTERNS.search(page_status[t]["title"] or "")
        ):
            results[t] = {
                "target": t,
                "verdict": "ok",
                "problem": "",
                "status": 200,
                "error": "",
                "final_url": page_status[t].get("final_url") or t,
                "title": page_status[t]["title"],
            }
        else:
            todo.append(t)

    print(f"Checking {len(todo)} unique addresses ({len(targets)} in all)...", flush=True)

    by_host: dict[str, list[str]] = defaultdict(list)
    for t in todo:
        by_host[urllib.parse.urlsplit(t).netloc].append(t)

    lock = threading.Lock()
    done = [0]

    def check_host(urls: list[str]):
        for t in urls:
            f = fetch(t, args.user_agent, throttle, want_body=True)
            if f["error"] == "timeout":
                f = fetch(t, args.user_agent, throttle, want_body=True)
            v = judge(t, f)
            if v["verdict"] in ("refused", "unconfirmed") and DOI_RE.match(t):
                reg = doi_registered(t, args.user_agent, throttle)
                if reg is True:
                    v.update(verdict="ok", note="DOI is registered; the publisher refused the automated request.")
                elif reg is False:
                    v.update(verdict="broken", problem="The DOI is not registered (doi.org returns not found).")
            with lock:
                results[t] = v
                done[0] += 1
                if done[0] % 100 == 0:
                    print(f"  {done[0]}/{len(todo)} checked", flush=True)
                    (out / "results.json").write_text(json.dumps(list(results.values()), indent=1), encoding="utf-8")

    with cf.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        list(ex.map(check_host, by_host.values()))

    for t, r in results.items():
        if "tidy" not in r:
            for rx, note in TIDY_RULES:
                if rx.search(t):
                    r["tidy"] = note
                    break

    # ---- write outputs
    (out / "results.json").write_text(
        json.dumps(sorted(results.values(), key=lambda r: r["target"]), indent=1), encoding="utf-8"
    )
    with open(out / "pages.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["url", "title", "status", "links_found", "final_url"], extrasaction="ignore")
        w.writeheader()
        w.writerows(pages)
    with open(out / "links.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh, fieldnames=["page_url", "page_title", "link_text", "href", "target", "kind", "verdict", "problem"]
        )
        w.writeheader()
        for o in occurrences:
            r = results.get(o["target"], {})
            w.writerow({**o, "verdict": r.get("verdict", "not checked"), "problem": r.get("problem", "")})

    verdicts = Counter(r["verdict"] for r in results.values())
    occ_bad = Counter()
    pages_bad = defaultdict(set)
    for o in occurrences:
        v = results.get(o["target"], {}).get("verdict")
        if v and v != "ok":
            occ_bad[v] += 1
            pages_bad[v].add(o["page_url"])
    untitled = [p["url"] for p in pages if p.get("html", True) and not p.get("title")]
    lines = [
        f"Start: {start}",
        f"Scope: {', '.join(args.scope)}" + (f"; excluding {', '.join(args.exclude)}" if args.exclude else ""),
        f"Date: {time.strftime('%Y-%m-%d')}",
        f"Pages visited: {len(pages)}",
        f"Link occurrences: {len(occurrences)}",
        f"Unique addresses: {len(targets)} (checked {len(results)})",
        "",
        "Verdicts (unique addresses / occurrences / pages affected):",
    ]
    for v in ("broken", "moved", "refused", "unconfirmed", "ok"):
        lines.append(
            f"  {v:12s} {verdicts.get(v, 0):6d} {occ_bad.get(v, 0) if v != 'ok' else '':>8} "
            f"{len(pages_bad.get(v, ())) if v != 'ok' else '':>6}"
        )
    tidy = [r for r in results.values() if r.get("tidy")]
    lines += [
        "",
        f"Addresses to tidy (proxy, Safe Links, editing server, tracking): {len(tidy)}",
        f"Pages with no title: {len(untitled)}",
        f"Pages skipped by robots.txt: {len(skipped_robots)}",
    ]
    (out / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if skipped_robots:
        (out / "skipped_robots.txt").write_text("\n".join(skipped_robots), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
