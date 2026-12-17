#!/usr/bin/env python3
"""
Visitor statistics for the blog, derived from the nginx access log.

Runs ON the blog host, not from a workstation: it needs /var/log/nginx and the
local GeoLite2 database. That is deliberate - visitor IPs are personal data
under GDPR, so they are never sent to a third-party geolocation API and never
leave the server. Only aggregated, /24-masked output is printed.

Usage (on the host):
    python3 visitor-stats.py
    python3 visitor-stats.py --days 7 --top 50

Daily trend (what the blog_visitor_stats role runs from a systemd timer):
    visitor-stats --no-rdns --date 2026-10-03 --record /var/lib/visitor-stats/daily.jsonl
    visitor-stats --trend /var/lib/visitor-stats/daily.jsonl

    visitor-stats --pages /var/lib/visitor-stats/daily.jsonl --since 2026-12-01
    visitor-stats --pages /var/lib/visitor-stats/daily.jsonl --by-lang --top 15

    --record appends ONE line of aggregated numbers per day (visitors, page
    views, countries, search-engine arrivals, visitors per page) - no IP, not
    even masked. That file is what makes trends beyond two weeks possible at
    all, given that the raw logs only cover 14 days (see "Known limits"
    below). Re-recording a day replaces its line, so a backfill can be run
    again at any time.

    Per page, two counts are kept (since 2026-12-17), each capped to the
    PAGE_CAP most frequent paths of the day:
      top_pages       distinct regular visitors per page
      search_landing  the page a visitor arrived on from a search engine,
                      once per visitor and day (their first such arrival)
    Only the path of a page the site really served (status 200/304) is
    stored: no query string, no referrer beyond the engine's name, no user
    agent. These are public URLs, so a count of 1 says only that somebody
    read a page that day. Lines written before that date lack both keys;
    --trend and --pages accept them.

Usage (from a workstation, one shot; the role installs this file as
/usr/local/sbin/visitor-stats, <port> is the host's SSH port):
    ssh -p <port> root@<host> visitor-stats --days 7

-------------------------------------------------------------------------------
What counts as a "regular visitor"
-------------------------------------------------------------------------------
Raw unique-IP counts are worthless on a public site: the overwhelming majority
of traffic is crawlers and scanners, and a large share of it sends a perfectly
ordinary browser User-Agent. Measured on this blog, 21k requests over 4.3 days
reduced to roughly 68 plausible human visitors - a filter that only looked at
the User-Agent string reported 959.

Three filters are applied in sequence, each one narrowing the set:

  1. User-Agent blocklist            - catches self-declaring bots only
  2. Asset correlation (>= 3 assets) - a real browser fetches the CSS/JS/images
                                       referenced by the HTML it just loaded.
                                       Scrapers request the HTML and stop. This
                                       is by far the strongest single signal.
  3. Cloud/datacenter netblocks      - what survives step 2 is mostly headless
                                       browsers on Tencent Cloud, OVH, Alibaba
                                       and friends, geolocating to whatever
                                       country the VM happens to sit in.

Known limits - read before quoting any number:
  * An IP is not a person. Mobile users rotate addresses, households share one,
    CGNAT puts hundreds behind one. Counts are an order of magnitude, not a
    headcount.
  * The cloud netblock list below is hand-maintained and incomplete. It will
    drift as providers get new allocations.
  * No cookies, no JS beacon - this is server-log analysis. It cannot tell a
    returning reader from a new one beyond the IP.
  * Rotated logs (access.log-<date>, optionally .gz) are read too; the
    "Period" line shows the span actually covered - check it before quoting.
  * nginx keeps 14 days of access logs (blog_web); the daily --record file
    carries the trend beyond that.
"""

import argparse
import collections
import datetime
import glob
import gzip
import ipaddress
import json
import os
import re
import socket
import subprocess
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

# "*.log*", not "*.log": logrotate renames rotated files (and gzips older ones).
# A plain "*.log" silently read only the live file, i.e. the few hours since the
# last rotation instead of the whole window.
DEFAULT_LOGS = "/var/log/nginx/access.log*"
# DB-IP's free country database, refreshed monthly by the blog_visitor_stats
# role. The GeoLite2 copy from the distro package is frozen at 2019-12 and puts
# newer allocations in the wrong country; it is only the fallback.
DBIP_MMDB = "/var/lib/visitor-stats/dbip-country-lite.mmdb"
DEFAULT_MMDB = DBIP_MMDB if os.path.exists(DBIP_MMDB) else "/usr/share/GeoIP/GeoLite2-Country.mmdb"

# The standard nginx combined format:
#   <ip> - - [<time>] "<method> <path> <proto>" <st> <b> "<ref>" "<ua>"
LINE_RE = re.compile(
    r'^(?P<ip>[0-9a-fA-F.:]+) \S+ \S+ \[(?P<t>[^\]]+)\] '
    r'"(?P<method>[A-Z]+) (?P<path>\S*)[^"]*" (?P<status>\d{3}) \S+ '
    r'"(?P<ref>[^"]*)" "(?P<ua>[^"]*)"')

BOT_UA = re.compile(
    r'bot|crawl|spider|slurp|facebookexternalhit|python|curl/|wget|scrapy|'
    r'httpclient|go-http|java/|libwww|okhttp|monitor|uptime|zgrab|masscan|'
    r'censys|nmap|scanner|expanse|archive\.org|semrush|ahrefs|mj12|dotbot|'
    r'petalbot|yandex|applebot|duckduck|baidu|sogou|gptbot|claudebot|ccbot|'
    r'perplexity|amazonbot|dataforseo|serpstat|seekport|validator|pingdom|'
    r'site24x7|newrelic|headlesschrome|phantomjs|selenium|axios|node-fetch|'
    r'whatsapp|telegram|discord|slack|preview|fetcher|feed|rss|guzzle|'
    r'postman|lighthouse|pagespeed|gtmetrix', re.I)

ASSET = re.compile(
    r'\.(css|js|mjs|png|jpe?g|gif|ico|svg|webp|avif|woff2?|ttf|eot|otf)(\?|$)', re.I)

# Not a page view: monitoring endpoints, admin surface, and scanner bait.
# /grafana is in here because the Grafana health ping would otherwise show up
# as the single most-read "page" on the blog.
SKIP_PATH = re.compile(
    r'^/grafana|wp-login|xmlrpc|/wp-admin|/wp-json|/\.env|/\.git|phpmyadmin|'
    r'/vendor/|/setup|/shell|/cgi-bin|/boaform|/autodiscover|/owa/|/telescope|'
    r'/actuator|/feed|\.php$|robots\.txt|sitemap|favicon', re.I)

# Hand-maintained. Mostly Tencent Cloud, which is the single largest source of
# browser-faking traffic hitting this blog, plus the usual VPS suspects.
CLOUD_NETS = [
    "43.128.0.0/10", "124.156.0.0/16", "129.226.0.0/16", "150.109.0.0/16",
    "119.28.0.0/16", "170.106.0.0/16", "49.51.0.0/16", "106.55.0.0/16",
    "139.199.0.0/16", "183.60.0.0/16", "14.152.0.0/16", "81.71.0.0/16",
    "27.115.0.0/16", "123.6.0.0/16", "27.44.0.0/16",
    "158.69.0.0/16", "51.79.0.0/16",                     # OVH
    "47.235.0.0/16", "47.251.0.0/16", "8.209.0.0/16",    # Alibaba
    "103.11.48.0/22", "104.28.0.0/16", "84.247.40.0/21",
    "2a09:bac0::/29",                                     # Cloudflare WARP-ish
]

# rDNS hints for hosts that are not in the netblock list above.
DC_PTR = re.compile(
    r'amazonaws|tencent|qcloud|ovh|hetzner|digitalocean|linode|vultr|azure|'
    r'googleusercontent|contabo|scaleway|oracle|alibaba|aliyun|huawei|cloud|'
    r'vps|server|dedi|colo|datacenter|hosting|leaseweb|choopa|netcup|ionos|'
    r'gcore|fastly|cloudflare|akamai|m247|zenlayer|equinix', re.I)

# A single IP responsible for hundreds of page views in a short burst is a
# scraper, whatever its netblock says.
SCRAPER_PAGE_THRESHOLD = 200


# Referer of a page view that came from a search engine (incl. AI search). The
# group is the engine's host part, mapped to a display name below.
SEARCH_REF = re.compile(
    r'^https?://(?:www\.|[a-z]{2,5}\.)?(google|bing|duckduckgo|ecosia|startpage|qwant|'
    r'yahoo|yandex|baidu|search\.brave|kagi|perplexity|chatgpt|metager)\.', re.I)
ENGINE_NAMES = {"google": "Google", "bing": "Bing", "duckduckgo": "DuckDuckGo",
                "ecosia": "Ecosia", "startpage": "Startpage", "qwant": "Qwant",
                "yahoo": "Yahoo", "yandex": "Yandex", "baidu": "Baidu",
                "search.brave": "Brave Search", "kagi": "Kagi",
                "perplexity": "Perplexity", "chatgpt": "ChatGPT", "metager": "MetaGer"}


# Languages with a URL prefix (/de/...); English lives at the root.
LANGS = ("de", "fr", "es", "it", "pt", "nl", "pl")
LANG_RE = re.compile(r'^/(%s)/' % "|".join(LANGS))
DEFAULT_LANG = "en"

# Paths kept per day in top_pages / search_landing. Keeps a line small and
# drops the long tail of pages read once.
PAGE_CAP = 50
# Longest path stored; real permalinks are far shorter.
PAGE_MAX_LEN = 200
# A last path segment with a file extension is a file (feed, PDF, JSON
# index...), not a page - except the HTML file itself.
FILE_EXT = re.compile(r'\.[A-Za-z0-9]{1,10}$')


def page_path(raw):
    """Normalised path of an HTML page, or None when `raw` is not a site page.

    /de/2026/01/02/Post?utm=x#top -> /de/2026/01/02/Post/ : query and fragment
    go, percent-escapes are decoded (so /caf%C3%A9/ and /café/ are one page),
    index.html and a missing trailing slash are folded into the directory URL.
    The log line is written by the visitor, so anything odd is refused rather
    than stored: control characters, quotes, "..", over-long paths.
    """
    path = raw.split("?", 1)[0].split("#", 1)[0]
    try:
        path = urllib.parse.unquote(path, errors="strict")
    except UnicodeDecodeError:
        return None
    if not path.startswith("/") or len(path) > PAGE_MAX_LEN:
        return None
    if not path.isprintable() or any(c in path for c in '"\\<> '):
        return None
    path = re.sub(r'/{2,}', "/", path)
    segments = path.split("/")
    if ".." in segments or "." in segments:
        return None
    last = segments[-1]
    if last in ("index.html", "index.htm"):
        path = path[:-len(last)]
    elif last == "404.html":
        return None
    elif last and FILE_EXT.search(last):
        if not last.endswith(".html"):
            return None
    elif last:
        path += "/"
    return path


def lang_of(path):
    m = LANG_RE.match(path)
    return m.group(1) if m else DEFAULT_LANG


def capped(counter, cap=PAGE_CAP):
    """The `cap` highest counts as a dict; ties in path order, so a re-run is stable."""
    return dict(sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:cap])


def page_stats(page_hits, human_ips):
    """Per-page counts for one day from (ip, path, engine) tuples in time order.

    Only addresses classified as regular visitors count, and each visitor
    (masked address) once per page; the search landing page is the first page
    of the day they reached with a search-engine referrer. Returns two plain
    {path: count} dicts - the addresses stay in here.
    """
    readers = collections.defaultdict(set)
    landed = {}
    for ip, path, engine in page_hits:
        if ip not in human_ips:
            continue
        who = mask(ip)
        readers[path].add(who)
        if engine:
            landed.setdefault(who, path)
    top_pages = collections.Counter({p: len(v) for p, v in readers.items()})
    return capped(top_pages), capped(collections.Counter(landed.values()))


def parse_args():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--logs", default=DEFAULT_LOGS, help="glob for nginx access logs")
    p.add_argument("--mmdb", default=DEFAULT_MMDB, help="GeoLite2 Country database")
    p.add_argument("--days", type=float, default=None,
                   help="only consider the last N days (default: whole log)")
    p.add_argument("--top", type=int, default=40, help="rows in the per-visitor table")
    p.add_argument("--min-assets", type=int, default=3,
                   help="assets an IP must fetch to count as a real browser")
    p.add_argument("--no-rdns", action="store_true", help="skip reverse-DNS lookups")
    p.add_argument("--date", metavar="YYYY-MM-DD",
                   help="only consider this calendar day (log timestamps)")
    p.add_argument("--record", metavar="FILE",
                   help="append the day's aggregated numbers as one JSON line to FILE "
                        "(needs --date; prints nothing else)")
    p.add_argument("--trend", metavar="FILE",
                   help="print a per-week trend from a --record file and exit")
    p.add_argument("--pages", metavar="FILE",
                   help="print the most-read pages and the search landing pages "
                        "from a --record file and exit (rows: --top)")
    p.add_argument("--since", metavar="YYYY-MM-DD",
                   help="with --pages: only days from this date on")
    p.add_argument("--by-lang", action="store_true",
                   help="with --pages: one table per language instead of one overall")
    # Your own connection dwarfs everything else in the log - editing a post
    # touches more pages in an evening than a month of real readers. Pass your
    # home prefix here (repeatable) to keep it out of the numbers.
    p.add_argument("--exclude", action="append", default=[], metavar="CIDR",
                   help="prefix to exclude entirely, e.g. --exclude 203.0.113.0/24")
    return p.parse_args()


def read_log(pattern):
    rows = []
    for path in sorted(glob.glob(pattern)):
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", errors="replace") as fh:
            for line in fh:
                m = LINE_RE.match(line)
                if not m:
                    continue
                try:
                    ts = datetime.datetime.strptime(m["t"].split()[0], "%d/%b/%Y:%H:%M:%S")
                except ValueError:
                    continue
                rows.append((ts, m["ip"], m["method"], m["path"],
                             int(m["status"]), m["ua"], m["ref"]))
    rows.sort()
    return rows


def is_internal(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return addr.is_private or addr.is_loopback or addr.is_link_local


def mask(ip):
    """Anonymise to /24 (IPv4) or /48 (IPv6) - the usual GDPR-safe granularity."""
    addr = ipaddress.ip_address(ip)
    if addr.version == 4:
        return ".".join(ip.split(".")[:3]) + ".xxx"
    return ":".join(ip.split(":")[:3]) + "::xxxx"


def geo(mmdb, ip, *field):
    try:
        out = subprocess.run(["mmdblookup", "--file", mmdb, "--ip", ip, *field],
                             capture_output=True, text=True, timeout=8)
        if out.returncode == 0 and '"' in out.stdout:
            return out.stdout.split('"')[1]
    except Exception:
        pass
    return None


def load_days(path):
    """{date: record} from a --record file."""
    days = {}
    with open(path) as fh:
        for line in fh:
            if line.strip():
                rec = json.loads(line)
                days[rec["date"]] = rec          # last line for a date wins
    if not days:
        raise SystemExit(f"No records in {path}")
    return days


def trend(path):
    """Weekly table from the --record file: is the blog read more, and found via search?"""
    days = load_days(path)
    weeks = collections.OrderedDict()
    for d in sorted(days):
        y, w, _ = datetime.date.fromisoformat(d).isocalendar()
        weeks.setdefault(f"{y}-W{w:02d}", []).append(days[d])
    print(f"{'Week':<9} {'Days':>4} {'Visitors':>9} {'per day':>8} {'Pages':>6} "
          f"{'via search':>11}  Top countries")
    print("-" * 86)
    for wk, recs in weeks.items():
        vis = sum(r["visitors"] for r in recs)
        pages = sum(r["pages"] for r in recs)
        search = sum(r["search_visitors"] for r in recs)
        countries = collections.Counter()
        for r in recs:
            countries.update(r["countries"])
        top = ", ".join(f"{iso} {n}" for iso, n in countries.most_common(4))
        print(f"{wk:<9} {len(recs):>4} {vis:>9} {vis / len(recs):>8.1f} {pages:>6} "
              f"{search:>11}  {top}")
    print("\nVisitors are summed per day: someone reading on three days counts three times.")


def pages_report(path, since=None, by_lang=False, top=20):
    """Which pages are read, and which ones do search engines send readers to?"""
    days = load_days(path)
    if since:
        start = datetime.date.fromisoformat(since).isoformat()
        days = {d: r for d, r in days.items() if d >= start}
        if not days:
            raise SystemExit(f"No records since {since} in {path}")
    # Lines from before 2026-12-17 have no per-page counts.
    with_pages = [d for d in sorted(days) if "top_pages" in days[d]]
    read, landing = collections.Counter(), collections.Counter()
    for d in with_pages:
        read.update(days[d].get("top_pages") or {})
        landing.update(days[d].get("search_landing") or {})

    bar = "=" * 78
    print(bar)
    print("Pages read and search landing pages")
    print(f"Period   : {min(days)} - {max(days)}  ({len(days)} recorded days)")
    print(f"Page data: {len(with_pages)} of {len(days)} days"
          + (f", from {with_pages[0]}" if with_pages else ""))
    print(bar)
    if not with_pages:
        print("\nNo per-page counts in this period yet - they are recorded from "
              "2026-12-17 on.\nRe-record the days still in the logs to fill them in.")
        return

    def table(title, counter, lang=None):
        rows = [(p, n) for p, n in counter.items() if lang is None or lang_of(p) == lang]
        rows.sort(key=lambda kv: (-kv[1], kv[0]))
        print(f"\n{title}")
        print("-" * 78)
        if not rows:
            print("  none in this period")
            return
        print(f"{'Visits':>6}  {'Lang':<4} Page")
        for p, n in rows[:top]:
            print(f"{n:>6}  {lang_of(p):<4} {p}")
        if len(rows) > top:
            print(f"        ... {len(rows) - top} more page(s), "
                  f"{sum(n for _, n in rows[top:])} visit(s)")

    per_lang_read, per_lang_land = collections.Counter(), collections.Counter()
    for p, n in read.items():
        per_lang_read[lang_of(p)] += n
    for p, n in landing.items():
        per_lang_land[lang_of(p)] += n
    langs = sorted(set(per_lang_read) | set(per_lang_land),
                   key=lambda l: (-per_lang_read[l], l))

    if by_lang:
        for l in langs:
            table(f"SEARCH LANDING PAGES [{l}]", landing, l)
            table(f"MOST-READ PAGES [{l}]", read, l)
    else:
        table("SEARCH LANDING PAGES (where search engines send readers)", landing)
        table("MOST-READ PAGES", read)

    print("\nPER LANGUAGE")
    print("-" * 78)
    print(f"{'Lang':<5} {'Page visits':>11} {'Share':>7} {'Pages':>6} {'From search':>12} {'Share':>7}")
    total_read = sum(per_lang_read.values()) or 1
    total_land = sum(per_lang_land.values()) or 1
    for l in langs:
        n_pages = sum(1 for p in read if lang_of(p) == l)
        print(f"{l:<5} {per_lang_read[l]:>11} {per_lang_read[l] / total_read * 100:>6.1f}% "
              f"{n_pages:>6} {per_lang_land[l]:>12} {per_lang_land[l] / total_land * 100:>6.1f}%")
    print(f"{'all':<5} {sum(per_lang_read.values()):>11} {100.0:>6.1f}% {len(read):>6} "
          f"{sum(per_lang_land.values()):>12} {100.0:>6.1f}%")
    print(f"\nA visit = one visitor reading a page on one day (summed over days, like --trend)."
          f"\nOnly the {PAGE_CAP} most-read pages of each day are kept, so the long tail is missing."
          "\nFrom search = the first page of the day a visitor reached from a search engine.")


def record(path, day, rows, visitors, machines, search_hits, keep,
           top_pages=None, search_landing=None):
    """Replace the line for `day` in `path` with this day's aggregates (no IPs)."""
    hits = [(ip, e) for d, ip, e in search_hits if mask(ip) in keep]
    rec = {
        "date": day.isoformat(),
        "requests": len(rows),
        "visitors": len(visitors),
        "pages": sum(v["pages"] for v in visitors),
        "countries": dict(collections.Counter(v["iso"] for v in visitors).most_common()),
        "search_visitors": len({mask(ip) for ip, _ in hits}),
        "search_by_engine": dict(collections.Counter(ENGINE_NAMES.get(e, e) for _, e in hits)),
        "filtered_machines": len(machines),
        "top_pages": top_pages or {},
        "search_landing": search_landing or {},
    }
    lines = []
    if os.path.exists(path):
        with open(path) as fh:
            lines = [l for l in fh if l.strip() and json.loads(l).get("date") != rec["date"]]
    lines.append(json.dumps(rec, sort_keys=True) + "\n")
    lines.sort(key=lambda l: json.loads(l)["date"])
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        fh.writelines(lines)
    os.replace(tmp, path)


def main():
    args = parse_args()
    if args.trend:
        trend(args.trend)
        return
    if args.pages:
        pages_report(args.pages, args.since, args.by_lang, args.top)
        return
    if args.record and not args.date:
        raise SystemExit("--record needs --date")
    rows = read_log(args.logs)
    if not rows:
        raise SystemExit(f"No parseable log lines in {args.logs}")

    if args.days:
        cutoff = rows[-1][0] - datetime.timedelta(days=args.days)
        rows = [r for r in rows if r[0] >= cutoff]
    day = None
    if args.date:
        day = datetime.date.fromisoformat(args.date)
        rows = [r for r in rows if r[0].date() == day]
        if not rows:
            raise SystemExit(f"No log lines for {day} - outside the retained logs?")

    first_ts, last_ts = rows[0][0], rows[-1][0]
    span = max((last_ts - first_ts).total_seconds() / 86400, 1 / 24)

    cloud_nets = [ipaddress.ip_network(n) for n in CLOUD_NETS]
    excluded = [ipaddress.ip_network(n, strict=False) for n in args.exclude]

    def in_cloud_net(ip):
        addr = ipaddress.ip_address(ip)
        return any(addr in n for n in cloud_nets if n.version == addr.version)

    def is_excluded(ip):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return any(addr in n for n in excluded if n.version == addr.version)

    html = collections.Counter()
    assets = collections.Counter()
    pages_of = collections.defaultdict(list)
    first_of, ua_of = {}, {}
    search_hits = []  # (day, ip, engine) - page views that arrived from a search engine
    # (ip, normalised path, engine or None) per page the site really served
    # (200/304 only: a redirect or an error is not a page somebody read).
    page_hits = []

    for ts, ip, method, path, status, ua, ref in rows:
        if is_internal(ip) or is_excluded(ip) or method != "GET":
            continue
        if not ua or ua == "-" or BOT_UA.search(ua):
            continue
        if SKIP_PATH.search(path):
            continue
        if ASSET.search(path):
            if status in (200, 304):
                assets[ip] += 1
        elif status in (200, 301, 302, 304):
            html[ip] += 1
            pages_of[ip].append(path)
            first_of.setdefault(ip, ts)
            ua_of.setdefault(ip, ua)
            se = SEARCH_REF.search(ref)
            if se:
                search_hits.append((ts.date(), ip, se.group(1).lower()))
            page = page_path(path) if status in (200, 304) else None
            if page:
                page_hits.append((ip, page, se.group(1).lower() if se else None))

    browsers = [ip for ip in html if assets[ip] >= args.min_assets]

    ptrs = {}
    if not args.no_rdns:
        def rdns(ip):
            try:
                return socket.gethostbyaddr(ip)[0]
            except Exception:
                return ""
        with ThreadPoolExecutor(max_workers=20) as pool:
            ptrs = dict(zip(browsers, pool.map(rdns, browsers)))

    visitors, machines = [], []
    human_ips = set()   # full addresses of regular visitors - never stored or printed
    for ip in browsers:
        rec = {
            "masked": mask(ip),
            "country": (geo(args.mmdb, ip, "country", "names", "en")
                        or geo(args.mmdb, ip, "country", "names", "de")
                        or "unknown"),
            "iso": geo(args.mmdb, ip, "country", "iso_code") or "??",
            "pages": html[ip],
            "assets": assets[ip],
            "first": first_of[ip],
        }
        ptr = ptrs.get(ip, "")
        if in_cloud_net(ip) or (ptr and DC_PTR.search(ptr)):
            machines.append(rec)
        elif html[ip] >= SCRAPER_PAGE_THRESHOLD:
            rec["why"] = f"{html[ip]} page views in {span:.1f}d"
            machines.append(rec)
        else:
            visitors.append(rec)
            human_ips.add(ip)

    # Collapse duplicates created by masking (several hosts in one /24).
    dedup = {}
    for rec in visitors:
        keep = dedup.get(rec["masked"])
        if keep is None or rec["pages"] > keep["pages"]:
            dedup[rec["masked"]] = rec
    visitors = list(dedup.values())

    if args.record:
        top_pages, search_landing = page_stats(page_hits, human_ips)
        record(args.record, day, rows, visitors, machines, search_hits,
               {v["masked"] for v in visitors}, top_pages, search_landing)
        return

    total = len(visitors) or 1
    bar = "=" * 78

    print(bar)
    print("www.apt-upgrade.me - visitor statistics")
    print(f"Period   : {first_ts:%Y-%m-%d %H:%M} - {last_ts:%Y-%m-%d %H:%M}  ({span:.2f} days)")
    print(f"Requests : {len(rows)}")
    print(bar)
    print(f"IPs with browser behaviour (HTML + >={args.min_assets} assets) : {len(browsers):5d}")
    print(f"  of those cloud/datacenter/scraper                  : {len(machines):5d}")
    print(f"  regular visitors                                   : {len(visitors):5d}")
    print()
    print(f"  per day  : {len(visitors) / span:6.1f}")
    print(f"  per week : {len(visitors) / span * 7:6.0f}")
    print(bar)

    print("\nCOUNTRY DISTRIBUTION")
    print("-" * 60)
    per_country = collections.Counter(v["country"] for v in visitors)
    pv_country = collections.Counter()
    for v in visitors:
        pv_country[v["country"]] += v["pages"]
    print(f"{'Country':<28} {'Visitors':>9} {'Share':>9} {'Pages':>8}")
    print("-" * 60)
    for country, n in per_country.most_common():
        print(f"{country[:28]:<28} {n:>9} {n / total * 100:>8.1f}% {pv_country[country]:>8}")
    print("-" * 60)
    print(f"{'TOTAL':<28} {total:>9} {100.0:>8.1f}% {sum(pv_country.values()):>8}")

    print(f"\nINDIVIDUAL VISITORS (IP masked, top {args.top})")
    print("-" * 78)
    print(f"{'Masked IP':<22} {'Country':<22} {'ISO':<4} {'Pages':>6} {'first seen':<13}")
    print("-" * 78)
    for v in sorted(visitors, key=lambda x: -x["pages"])[:args.top]:
        print(f"{v['masked']:<22} {v['country'][:22]:<22} {v['iso']:<4} "
              f"{v['pages']:>6} {v['first']:%m-%d %H:%M}")

    print("\nMOST-READ PAGES")
    print("-" * 60)
    keep = {v["masked"] for v in visitors}
    read = collections.Counter()
    for ip in browsers:
        if mask(ip) in keep:
            for path in pages_of[ip]:
                read[path] += 1
    for path, n in read.most_common(12):
        print(f"  {n:4d}  {path[:52]}")

    # Arrivals from search engines, counted for regular visitors only. Ask the
    # question "do more readers find the blog through search?" over several
    # runs: the per-day rows are the trend, the period above is the window.
    print("\nSEARCH ENGINE ARRIVALS (regular visitors)")
    print("-" * 60)
    hits = [(d, ip, e) for d, ip, e in search_hits if mask(ip) in keep]
    if not hits:
        print("  none in this period")
    else:
        engines = collections.Counter(ENGINE_NAMES.get(e, e) for _, _, e in hits)
        print("  by engine : " + ", ".join(f"{n} {e}" for e, n in engines.most_common()))
        print(f"  visitors  : {len({mask(ip) for _, ip, _ in hits})} of {len(visitors)} "
              f"regular visitors arrived via search at least once")
        per_day = collections.defaultdict(set)
        for d, ip, _ in hits:
            per_day[d].add(mask(ip))
        for d in sorted(per_day):
            print(f"  {d}  {len(per_day[d]):3d} visitor(s)")

    if machines:
        print(f"\nFILTERED OUT: {len(machines)} cloud/scraper IPs")
        print("-" * 60)
        for country, n in collections.Counter(m["country"] for m in machines).most_common(8):
            print(f"  {n:4d}  {country}")
        for m in machines:
            if "why" in m:
                print(f"  outlier {m['masked']} ({m['country']}): {m['why']}")


if __name__ == "__main__":
    main()
