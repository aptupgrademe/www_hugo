#!/usr/bin/env python3
"""
Tests for visitor-stats.py - standard library only, no network, no nginx.

    python3 scripts/analytics/test_visitor_stats.py

A synthetic access log in the format nginx writes on the blog host (log_format
"main" in roles/blog_web/templates/nginx.conf.j2: the combined format plus the
Sec-Fetch-Site header) goes through the real main() into a temporary --record
file. All addresses are from the documentation ranges (RFC 5737, RFC 5771).
"""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location(
    "visitor_stats", os.path.join(HERE, "visitor-stats.py"))
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

# Python counts the documentation ranges as private, and the script drops
# private addresses - so for the tests nothing is "internal". No GeoIP lookup
# either: mmdblookup and the database only exist on the host.
vs.is_internal = lambda ip: False
vs.geo = lambda *a, **kw: None

DAY = "2026-12-10"
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
GOOGLE = "https://www.google.com/"
DDG = "https://duckduckgo.com/"
POST = "/2026/11/05/pqc-ssh/"
POST_DE = "/de/2026/11/05/pqc-ssh-de/"

ALICE, BOB, CAROL = "203.0.113.10", "198.51.100.20", "192.0.2.30"
SCRAPER = "233.252.0.40"      # browser User-Agent, but never loads an asset
CRAWLER = "233.252.0.50"      # says it is a bot
CLOUD = "43.128.1.1"          # in CLOUD_NETS


def line(ip, path, status=200, ref="-", ua=FIREFOX, time="10:00:00", day="10"):
    return (f'{ip} - - [{day}/Dec/2026:{time} +0000] "GET {path} HTTP/2.0" {status} 1234 '
            f'"{ref}" "{ua}" "same-origin"\n')


def assets(ip, time="10:00:01"):
    return "".join(line(ip, p, time=time) for p in ("/css/main.css", "/js/app.js", "/img/a.webp"))


LOG = "".join([
    # Alice: from Google onto the English post (with a tracking parameter),
    # reloads it, later arrives from Google again on the German one.
    line(ALICE, POST + "?utm_source=x&q=secret", ref=GOOGLE + "search?q=private+words",
         time="09:00:00"),
    assets(ALICE, "09:00:01"),
    line(ALICE, POST, time="09:05:00"),
    line(ALICE, POST_DE, ref=GOOGLE, time="09:10:00"),
    line(ALICE, "/about/index.html", time="09:11:00"),
    line(ALICE, "/caf%C3%A9", status=301, time="09:12:00"),      # redirect: not a page
    line(ALICE, "/caf%C3%A9/", time="09:12:01"),
    line(ALICE, "/index.xml", time="09:13:00"),                  # feed: not a page
    line(ALICE, "/no-such-page/", status=404, time="09:14:00"),
    line(ALICE, "/wp-login.php", status=404, ref=GOOGLE, time="09:15:00"),
    line(ALICE, "/.env", status=404, time="09:16:00"),
    # Bob: from DuckDuckGo onto the German post, then the German start page.
    line(BOB, POST_DE, ref=DDG + "?q=x", time="11:00:00"),
    assets(BOB, "11:00:01"),
    line(BOB, "/de/", status=304, time="11:02:00"),
    # Carol: types the address, reads the start page and the English post.
    line(CAROL, "/", time="12:00:00"),
    assets(CAROL, "12:00:01"),
    line(CAROL, POST, time="12:01:00"),
    # Machines - none of them may show up in any page count.
    line(SCRAPER, "/scraped-only/", ref=GOOGLE, time="13:00:00"),
    line(CRAWLER, "/crawled-only/", ref=GOOGLE, ua="Mozilla/5.0 (compatible; Googlebot/2.1)",
         time="13:10:00"),
    assets(CRAWLER, "13:10:01").replace(FIREFOX, "Mozilla/5.0 (compatible; Googlebot/2.1)"),
    line(CLOUD, "/cloud-only/", ref=GOOGLE, time="13:20:00"),
    assets(CLOUD, "13:20:01"),
    # Another day - must not leak into the 10th.
    line(CAROL, "/other-day/", ref=GOOGLE, day="11"),
    assets(CAROL).replace("[10/Dec", "[11/Dec"),
])

OLD_LINE = {"countries": {"DE": 3}, "date": "2026-10-02", "filtered_machines": 6, "pages": 26,
            "requests": 4985, "search_by_engine": {"DuckDuckGo": 3, "Google": 1},
            "search_visitors": 4, "visitors": 12}


def run(*argv):
    """main() with these arguments; returns what it printed."""
    out = io.StringIO()
    old = sys.argv
    sys.argv = ["visitor-stats", *argv]
    try:
        with contextlib.redirect_stdout(out):
            vs.main()
    finally:
        sys.argv = old
    return out.getvalue()


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = os.path.join(self.tmp.name, "access.log")
        self.jsonl = os.path.join(self.tmp.name, "daily.jsonl")
        with open(self.log, "w", encoding="utf-8") as fh:
            fh.write(LOG)

    def record(self, day=DAY):
        run("--logs", self.log, "--no-rdns", "--date", day, "--record", self.jsonl)

    def lines(self):
        with open(self.jsonl, encoding="utf-8") as fh:
            return [json.loads(l) for l in fh if l.strip()]

    def test_existing_counts_unchanged(self):
        self.record()
        rec = self.lines()[0]
        self.assertEqual(rec["date"], DAY)
        self.assertEqual(rec["visitors"], 3)
        self.assertEqual(rec["filtered_machines"], 1)             # the cloud address
        self.assertEqual(rec["search_visitors"], 2)
        self.assertEqual(rec["search_by_engine"], {"Google": 2, "DuckDuckGo": 1})

    def test_search_landing_once_per_visitor(self):
        self.record()
        # Alice arrived from Google three times (post, reload aside, German
        # post, a 404) - only her first arrival is her landing page.
        self.assertEqual(self.lines()[0]["search_landing"], {POST: 1, POST_DE: 1})

    def test_top_pages_distinct_visitors(self):
        self.record()
        self.assertEqual(self.lines()[0]["top_pages"], {
            POST: 2,            # Alice (twice, counted once) and Carol
            POST_DE: 2,         # Alice and Bob
            "/": 1, "/about/": 1, "/café/": 1, "/de/": 1,
        })

    def test_no_assets_junk_or_machines(self):
        self.record()
        rec = self.lines()[0]
        seen = set(rec["top_pages"]) | set(rec["search_landing"])
        for path in seen:
            self.assertTrue(path.startswith("/") and path.endswith("/"), path)
        blob = json.dumps(rec)
        for needle in ("css", ".js", "webp", "wp-login", ".env", "no-such-page", "index.xml",
                       "scraped-only", "crawled-only", "cloud-only", "other-day",
                       "utm_source", "secret", "private", "google.com", "Firefox",
                       ALICE, "203.0.113", BOB, CAROL):
            self.assertNotIn(needle, blob)

    def test_rerecord_replaces_the_line(self):
        with open(self.jsonl, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(OLD_LINE, sort_keys=True) + "\n")
            # the same day as recorded before this change: no page keys
            fh.write(json.dumps(dict(OLD_LINE, date=DAY), sort_keys=True) + "\n")
        self.record()
        self.record()
        self.record("2026-12-11")
        self.record()
        recs = self.lines()
        self.assertEqual([r["date"] for r in recs], ["2026-10-02", DAY, "2026-12-11"])
        self.assertEqual(recs[0], OLD_LINE)                       # untouched
        self.assertEqual(recs[1]["visitors"], 3)
        self.assertIn(POST, recs[1]["top_pages"])
        self.assertEqual(recs[2]["search_landing"], {"/other-day/": 1})

    def test_trend_accepts_old_and_new_lines(self):
        with open(self.jsonl, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(OLD_LINE) + "\n")
        self.record()
        out = run("--trend", self.jsonl)
        self.assertIn("2026-W40", out)
        self.assertIn("2026-W50", out)

    def test_pages_report(self):
        with open(self.jsonl, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(OLD_LINE) + "\n")
        self.record()
        self.record("2026-12-11")
        out = run("--pages", self.jsonl)
        self.assertIn("Page data: 2 of 3 days, from 2026-12-10", out)
        landing = out.split("SEARCH LANDING PAGES")[1].split("MOST-READ PAGES")[0]
        self.assertRegex(landing, r"1\s+en\s+%s\n" % POST)
        self.assertRegex(landing, r"1\s+de\s+%s\n" % POST_DE)
        self.assertRegex(landing, r"1\s+en\s+/other-day/\n")
        read = out.split("MOST-READ PAGES")[1].split("PER LANGUAGE")[0]
        self.assertRegex(read, r"2\s+en\s+%s\n" % POST)
        self.assertRegex(read, r"1\s+de\s+/de/\n")
        totals = out.split("PER LANGUAGE")[1]
        self.assertRegex(totals, r"\nen\s+6\s+66\.7%\s+5\s+2\s+66\.7%")
        self.assertRegex(totals, r"\nde\s+3\s+33\.3%\s+2\s+1\s+33\.3%")
        self.assertRegex(totals, r"\nall\s+9\s+100\.0%\s+7\s+3\s+100\.0%")

    def test_pages_report_since_and_by_lang(self):
        self.record()
        self.record("2026-12-11")
        out = run("--pages", self.jsonl, "--since", "2026-12-11", "--by-lang")
        self.assertIn("Period   : 2026-12-11 - 2026-12-11", out)
        self.assertIn("SEARCH LANDING PAGES [en]", out)
        self.assertNotIn("[de]", out)
        self.assertNotIn(POST, out)
        out = run("--pages", self.jsonl, "--by-lang", "--top", "1")
        self.assertIn("MOST-READ PAGES [de]", out)
        self.assertIn("more page(s)", out)

    def test_pages_report_old_lines_only(self):
        with open(self.jsonl, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(OLD_LINE) + "\n")
        out = run("--pages", self.jsonl)
        self.assertIn("Page data: 0 of 1 days", out)
        self.assertIn("No per-page counts", out)
        with self.assertRaises(SystemExit):
            run("--pages", self.jsonl, "--since", "2026-11-01")


class PagePathTest(unittest.TestCase):
    def test_normalisation(self):
        for raw, want in {
            "/": "/",
            "/de": "/de/",
            "/2026/11/05/pqc-ssh": POST,
            "/2026/11/05/pqc-ssh/?a=b#c": POST,
            "/2026/11/05/pqc-ssh/index.html": POST,
            "//2026//11/05/pqc-ssh/": POST,
            "/caf%C3%A9/": "/café/",
            "/café/": "/café/",
            "/%63af%C3%A9": "/café/",
            "/old/page.html": "/old/page.html",
        }.items():
            self.assertEqual(vs.page_path(raw), want, raw)

    def test_refused(self):
        for raw in ("/index.xml", "/de/index.json", "/files/paper.pdf", "/404.html",
                    "/de/404.html", "/a/../etc/passwd/", "/a/%2e%2e/b/", "/x%0d%0ay/",
                    "/x%1b[31m/", "/a%20b/", "/x%22y/", "/%ff%fe/", "relative/",
                    "/" + "a" * 300 + "/", "/<script>/"):
            self.assertIsNone(vs.page_path(raw), raw)

    def test_language(self):
        self.assertEqual(vs.lang_of("/"), "en")
        self.assertEqual(vs.lang_of(POST), "en")
        self.assertEqual(vs.lang_of("/de/"), "de")
        self.assertEqual(vs.lang_of("/pl/2026/01/01/x/"), "pl")
        self.assertEqual(vs.lang_of("/design/"), "en")           # not the /de/ prefix


class PageStatsTest(unittest.TestCase):
    def test_cap_and_stable_order(self):
        hits = [(ALICE, f"/p{i:03d}/", "google") for i in range(vs.PAGE_CAP + 20)]
        hits += [(BOB, "/p060/", None), (BOB, "/p060/", None)]
        top, landing = vs.page_stats(hits, {ALICE, BOB})
        self.assertEqual(len(top), vs.PAGE_CAP)
        self.assertEqual(next(iter(top.items())), ("/p060/", 2))
        self.assertEqual(list(top)[1:3], ["/p000/", "/p001/"])
        self.assertEqual(landing, {"/p000/": 1})

    def test_same_masked_network_is_one_visitor(self):
        hits = [("203.0.113.10", "/a/", "bing"), ("203.0.113.11", "/a/", "bing"),
                ("203.0.113.11", "/b/", "bing")]
        top, landing = vs.page_stats(hits, {"203.0.113.10", "203.0.113.11"})
        self.assertEqual(top, {"/a/": 1, "/b/": 1})
        self.assertEqual(landing, {"/a/": 1})

    def test_only_regular_visitors(self):
        top, landing = vs.page_stats([(SCRAPER, "/a/", "google")], {ALICE})
        self.assertEqual((top, landing), ({}, {}))


if __name__ == "__main__":
    unittest.main()
