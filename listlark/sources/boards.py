"""Reads the job boards of thousands of companies on Ashby, Greenhouse and Recruitee, directly.

It complements the search engines: they take a while to find new offers and miss some. These three platforms publish
the offers of every company at a public, free address, with their dates, so every known company is asked and what
is recent and has a target role in its title is kept.

The list of companies (`companies.json` in the state folder) comes from the public Common Crawl index, which is
renewed about once a month, and from the companies that turn up in the other sources. Companies that stop existing
are dropped from it.
"""

import gzip
import json
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from .. import config, http, jsonstore, log, timeutil, urls
from ..errors import ReadError, ListlarkError
from ..offers import links
from ..offers import roles as role_names

logger = log.get("sources.boards")

ATTEMPTS = 8
MAX_SECONDS = 1800              # for all the boards together: the companies not asked by then are left for next time
GIVE_UP_AFTER = 30              # companies of a platform, in a row, that only got "too many requests": it is blocking
PARALLEL = {"ashby": 20, "greenhouse": 12, "recruitee": 8}      # companies read at the same time on each platform
MAX_BYTES = 40_000_000          # a few companies have thousands of offers and would take too long
FAILURES_TO_FORGET = 2          # syncs in a row in which the board did not exist
CRAWLS = 4                      # how many Common Crawl indexes are read the first time; afterwards, only new ones
DAYS_BETWEEN_CRAWLS = 7         # how often to look for a new one
CC_LIST = "https://index.commoncrawl.org/collinfo.json"
CC_INDEX = "https://data.commoncrawl.org/cc-index/collections/{}/indexes/"
# platform → how its addresses appear in the index (host reversed), and where the company name goes
CC_KEYS = (
    ("ashby", "com,ashbyhq,jobs)", r"^com,ashbyhq,jobs\)/([^/?# ]+)"),
    ("greenhouse", "io,greenhouse,boards)", r"^io,greenhouse,boards\)/([\w-]+)"),
    ("greenhouse", "io,greenhouse,job-boards)", r"^io,greenhouse,job-boards\)/([\w-]+)"),
    # Greenhouse Europe: another address (job-boards.eu.greenhouse.io), but the same API as the rest
    ("greenhouse", "io,greenhouse,eu,job-boards)", r"^io,greenhouse,eu,job-boards\)/([\w-]+)"),
    ("greenhouse", "io,greenhouse,eu,boards)", r"^io,greenhouse,eu,boards\)/([\w-]+)"),
    ("recruitee", "com,recruitee,", r"^com,recruitee,([\w-]+)\)"),
)
# First path segments, or subdomains, that are not a company
_NOT_A_COMPANY = {"embed", "api", "robots.txt", "favicon.ico", "www"}


class NotFound(Exception):
    """The board does not exist (any more)."""


class Skipped(Exception):
    """The board is not asked (any more) in this run: there is no time left, or its platform is blocking."""


def _headers():
    """How the boards are asked. Read once per run: the settings can change while the server is up."""
    agent = http.header_text(config.get("sources.boards.user_agent")) or http.headers()["User-Agent"]
    return {"User-Agent": agent, "Accept": "application/json"}


# ---------- the offers of one company ----------

_pauses = {}        # site → until when it has to be left alone


def _json(url, headers, skip=None):
    """What an address answers, as JSON. `skip()`: whether to give up instead of asking (again): raises Skipped."""
    site = ".".join(urllib.parse.urlsplit(url).hostname.split(".")[-2:])
    for attempt in range(ATTEMPTS):
        while (wait := _pauses.get(site, 0) - time.monotonic()) > 0:
            if skip and skip():
                raise Skipped
            time.sleep(wait + random.random())
        if skip and skip():
            raise Skipped
        try:
            with http.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as r:
                return json.loads(r.read(MAX_BYTES).decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise NotFound from None
            if e.code != 429 or attempt == ATTEMPTS - 1:
                raise
            # Going too fast: every request to that site waits for as long as it asks
            asked = e.headers.get("Retry-After") or ""
            _pauses[site] = time.monotonic() + (min(int(asked), 60) if asked.isdigit() else 5 + 3 * attempt)


# Each reader returns [(title, date in the list, candidate to be read later or None)]. `excluded`: the companies the
# user does not want to see, read once for the whole run (`links.excluded_keys()`); `skip`: see _json

def _ashby(company, headers, excluded=None, skip=None):
    d = _json("https://api.ashbyhq.com/posting-api/job-board/" + urllib.parse.quote(company), headers, skip)
    return [(o.get("title"), o.get("publishedAt"), links.identify(o.get("jobUrl") or "", excluded=excluded))
            for o in d.get("jobs") or [] if o.get("isListed", True)]


def _greenhouse_host(offer):
    # Companies of Greenhouse Europe have their offers on job-boards.eu.greenhouse.io
    in_europe = ".eu.greenhouse.io/" in str(offer.get("absolute_url"))
    return "job-boards.eu.greenhouse.io" if in_europe else "job-boards.greenhouse.io"


def _greenhouse(company, headers, excluded=None, skip=None):
    d = _json(f"https://boards-api.greenhouse.io/v1/boards/{company}/jobs", headers, skip)
    return [(o.get("title"), o.get("first_published"),
             links.identify(f"https://{_greenhouse_host(o)}/{company}/jobs/{o.get('id')}", excluded=excluded))
            for o in d.get("jobs") or []]


def _recruitee(company, headers, excluded=None, skip=None):
    d = _json(f"https://{company}.recruitee.com/api/offers/", headers, skip)
    found = []
    for o in d.get("offers") or []:
        # Companies may show their offers on a site of their own; anything that is not a web address is not trusted
        address = o.get("careers_url")
        if not urls.is_web_url(address):
            address = f"https://{company}.recruitee.com/o/{o.get('slug')}"
        found.append((o.get("title"), o.get("published_at"), {
            "id": f"recruitee:{o.get('id')}", "site": "recruitee", "company": company, "ref": o.get("slug"),
            "url": address}))
    return found


_READERS = {"ashby": _ashby, "greenhouse": _greenhouse, "recruitee": _recruitee}
# As they are told
_DOMAINS = {"ashby": "ashbyhq.com", "greenhouse": "greenhouse.io", "recruitee": "recruitee.com"}


# ---------- the list of companies ----------

def _count(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _day(value):
    """A day as YYYY-MM-DD, or "" for anything that is not one."""
    try:
        return date.fromisoformat(value).isoformat() if isinstance(value, str) else ""
    except ValueError:
        return ""


def _load(path):
    """The list of companies. Whatever in the file does not have the expected shape is left out: a file that has been
    damaged must not make every sync fail."""
    data = jsonstore.read(path, {})
    if not isinstance(data, dict):
        data = {}
    # The day new indexes were last looked for. One that cannot be read counts as never: otherwise the list would
    # not be extended again, because that day is only written after a look that went well
    data["checked"] = _day(data.get("checked"))
    crawls = data.get("crawls")         # index key → Common Crawl indexes already read for it
    crawls = crawls if isinstance(crawls, dict) else {}
    data["crawls"] = {key: [crawl for crawl in read if isinstance(crawl, str)]
                      for key, read in crawls.items() if isinstance(read, list)}
    for site in _READERS:               # company → syncs in a row in which its board did not exist
        known = data.get(site)
        data[site] = {company: n for company, n in known.items() if _count(n)} if isinstance(known, dict) else {}
    return data


def _save(path, data):
    jsonstore.write(path, data, indent=None)       # thousands of companies: one line is enough


def _add(data, site, company):
    known = data[site]
    if company and company not in known and company.lower() not in _NOT_A_COMPANY:
        known[company] = 0


def _chunk(url, start, end, headers):
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={**headers, "Range": f"bytes={start}-{end}"})
            with http.urlopen(request, timeout=40) as r:
                return r.read()
        except (OSError, ReadError) as e:
            # A name that could not be found may be found the next time; what is not public stays that way
            if attempt == 2 or (isinstance(e, ReadError) and e.code != "host_not_found"):
                raise
            time.sleep(2 * (attempt + 1))


def _companies_in_crawl(crawl, key, pattern, headers):
    """The companies whose address starts with `key`. The index is sorted: it is searched by halves and only its
    part is downloaded."""
    base = CC_INDEX.format(crawl)
    index = base + "cluster.idx"
    with http.urlopen(urllib.request.Request(index, method="HEAD", headers=headers), timeout=40) as r:
        size = int(r.headers["Content-Length"])

    def lines(position, length):
        piece = _chunk(index, position, min(position + length, size - 1), headers)
        parts = piece.decode("utf-8", "replace").split("\n")
        return parts[1:-1] if position else parts[:-1]      # the first and the last one may be cut

    low, high = 0, size
    while high - low > 16384:
        middle = (low + high) // 2
        first = lines(middle, 16384)[:1]
        low, high = (middle, high) if first and first[0].split(" ")[0] < key else (low, middle)
    blocks, previous, position, finished = [], None, low, False
    while position < size and not finished:
        for line in lines(position, 65536):
            address = line.split(" ")[0]
            if address < key:
                previous = line             # the block before may hold the first ones
                continue
            if previous:
                blocks.append(previous)
                previous = None
            if not address.startswith(key):
                finished = True
                break
            blocks.append(line)
        position += 65536 - 4096
    companies = set()
    for block in dict.fromkeys(blocks):
        file, start, length = block.split("\t")[1:4]
        packed = _chunk(base + file, int(start), int(start) + int(length) - 1, headers)
        text = gzip.decompress(packed).decode("utf-8", "replace")
        companies |= {urllib.parse.unquote(m) for m in re.findall(pattern, text, re.M)}
    return companies


def _told(e, host):
    """What went wrong with a site, as the page can say it (the log has the details)."""
    if isinstance(e, ListlarkError):
        return e
    limited = isinstance(e, urllib.error.HTTPError) and e.code == 429
    return ReadError("rate_limited") if limited else ReadError("connection_failed", host=host)


def _grow(data, headers):
    """Add the companies of the Common Crawl indexes that have not been read yet. Returns what went wrong, or None:
    whatever it is, the sync goes on with the list there is."""
    try:
        today = timeutil.now().date()
        read = data["crawls"]
        # A key that has just been added is read straight away, without waiting for the next look for a new index
        if (data["checked"] and (today - date.fromisoformat(data["checked"])).days < DAYS_BETWEEN_CRAWLS
                and all(key in read for _, key, _ in CC_KEYS)):
            return None
        recent = [c["id"] for c in _json(CC_LIST, headers)[:CRAWLS]]
        for site, key, pattern in CC_KEYS:
            for crawl in recent:
                if crawl in read.setdefault(key, []):
                    continue
                lower = {c.lower() for c in data[site]}
                for company in _companies_in_crawl(crawl, key, pattern, headers):
                    if company.lower() not in lower:
                        _add(data, site, company)
                read[key].append(crawl)
        data["checked"] = today.isoformat()
    except Exception as e:  # noqa: BLE001 — the list of companies is a nicety: the sync must not fail because of it
        logger.warning("The list of companies could not be extended: %r", e)
        return _told(e, urllib.parse.urlsplit(CC_LIST).hostname)
    return None


def note_companies(path, candidates):
    """Add to the list the companies that have turned up in another source."""
    data = _load(path)
    lower = {}      # site → its known companies in lower case
    for c in candidates:
        site = c["site"]
        if site not in _READERS:
            continue
        known = lower.setdefault(site, {company.lower() for company in data[site]})
        if c.get("company", "").lower() not in known:
            before = len(data[site])
            name = urllib.parse.unquote(c["company"])
            _add(data, site, name)
            if len(data[site]) > before:
                known.add(name.lower())
    _save(path, data)


# ---------- all together ----------

def search(roles, since, path, progress=lambda done, total: None, pace=lambda part: None):
    """(candidates to be read, how many companies have not answered)

    The candidates are the offers published from `since` on (YYYY-MM-DD, local time) with a role in their title.
    The exact time is looked at later, when each one is read.

    `progress(done, total)` is told of every company asked. `pace(part)` is told how far the platform that is
    furthest behind has got, from 0 to 1: they are asked at the same time, each at its own pace, so that is the one
    that says how long is left (thousands of companies of a quick platform being done says little).

    It never takes much longer than MAX_SECONDS: when a platform answers "too many requests" to everything, asking
    each of its thousands of companies again and again would take hours. The companies that are not asked count as
    not having answered, and stay in the list for the next time.

    If nobody answers (this computer is offline, a proxy is in the way) or there is nobody to ask yet (the first time,
    when their list cannot be fetched) it raises what went wrong: that is not the same as finding no offers.
    """
    deadline = time.monotonic() + MAX_SECONDS
    data = _load(path)
    headers = _headers()
    excluded = links.excluded_keys()
    failure = _grow(data, headers)              # the first thing that went wrong
    found, lock, done, unread = {}, threading.Lock(), 0, 0
    limited, blocking, skipped = dict.fromkeys(_READERS, 0), set(), dict.fromkeys(_READERS, 0)
    total = sum(len(data[site]) for site in _READERS)
    companies = {site: len(data[site]) for site in _READERS if data[site]}
    asked = dict.fromkeys(companies, 0)
    progress(0, total)

    def read(site, company):
        nonlocal done, unread, failure

        def skip():
            return site in blocking or time.monotonic() > deadline

        failures, new, only_limits = data[site][company], [], None
        try:
            for title, listed_at, candidate in _READERS[site](company, headers, excluded, skip):
                if candidate and timeutil.parse_moment(listed_at)[0] >= since:
                    matched = [role for role in roles if role_names.matches(title or "", role)]
                    if matched:
                        # The date in the list: Ashby's has the time, and the page of the offer only the day
                        new.append({**candidate, "listed_title": title, "roles": matched,
                                    "listed_at": str(listed_at or "")})
            failures, only_limits = 0, False
        except NotFound:
            failures, only_limits = failures + 1, False
        except Skipped:
            with lock:
                unread += 1
                skipped[site] += 1
        except Exception as e:  # noqa: BLE001 — one company that fails must not bring the whole sync down
            # Used up its attempts on "too many requests"?
            only_limits = isinstance(e, urllib.error.HTTPError) and e.code == 429
            with lock:
                unread += 1
                failure = failure or _told(e, _DOMAINS[site])
            logger.warning("%s", f"Could not read the {site} board of {company}: {e!r}"[:200])
        with lock:
            if only_limits is not None:         # it was asked
                limited[site] = limited[site] + 1 if only_limits else 0
                if limited[site] >= GIVE_UP_AFTER and site not in blocking:
                    blocking.add(site)
                    logger.warning("Company boards: %s keeps answering \"too many requests\": the rest of its "
                                   "companies are left for the next sync", site)
            done += 1
            data[site][company] = failures
            for c in new:
                found.setdefault(c["id"], c)
            asked[site] += 1
            progress(done, total)
            pace(min(asked[s] / companies[s] for s in companies))

    executors = {site: ThreadPoolExecutor(max_workers=n) for site, n in PARALLEL.items()}
    futures = [executors[site].submit(read, site, company) for site in _READERS for company in list(data[site])]
    for f in futures:
        f.result()
    for e in executors.values():
        e.shutdown()
    for site in _READERS:
        data[site] = {company: n for company, n in data[site].items() if n < FAILURES_TO_FORGET}
    _save(path, data)
    if any(skipped.values()):
        logger.warning("Company boards: %d companies were left for the next sync (%s)", sum(skipped.values()),
                       ", ".join(f"{site} {n}" for site, n in skipped.items() if n))
    logger.info("Company boards: %d asked, %d offers with a target role, %d did not answer", done, len(found), unread)
    if failure and unread == done:
        raise failure
    return list(found.values()), unread
