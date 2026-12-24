import email.message
import gzip
import io
import json
import logging
import threading
import urllib.error
from collections import Counter
from unittest import mock

from listlark import config
from listlark.errors import ReadError
from listlark.offers import links
from listlark.sources import boards

from . import test_http
from .support import DataDirCase, at, fixture_json, freeze_time

ROLES = ["Staff Nurse", "Data Analyst"]
SINCE = "2026-12-13"
ALL_KEYS = [key for _, key, _ in boards.CC_KEYS]
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
RECRUITEE = "https://{}.recruitee.com/api/offers/"


def uuid(n):
    return f"22222222-aaaa-bbbb-cccc-{n:012d}"


def ashby_job(company, n, title="Staff Nurse", published="2026-12-14T10:30:00.000+00:00"):
    return {"title": title, "publishedAt": published, "jobUrl": f"https://jobs.ashbyhq.com/{company}/{uuid(n)}"}


_refusals = []


def http_error(url, status, retry_after=None):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    _refusals.append(urllib.error.HTTPError(url, status, "error", headers, io.BytesIO(b"")))
    return _refusals[-1]


def _close_refusals():
    while _refusals:
        _refusals.pop().close()


class Response:
    def __init__(self, body, headers=None):
        self.body = body
        self.headers = email.message.Message()
        for name, value in (headers or {}).items():
            self.headers[name] = value

    def read(self, limit=None):
        return self.body if limit is None else self.body[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class FakeWeb:
    """Stands in for `listlark.http.urlopen`.

    `pages`: address → the steps it answers with, one per request (the last one repeats). A step is something to
    send as JSON, bytes to send as they are, or an exception to raise. `files`: address → bytes served in ranges,
    with their size on HEAD. Any other address answers 404.
    """

    def __init__(self):
        self.pages, self.files, self.requests = {}, {}, []
        self._asked, self._lock = Counter(), threading.Lock()

    def page(self, url, *steps):
        self.pages[url] = steps

    def asked(self, url):
        return self._asked[url]

    def __call__(self, request, timeout=None):
        url = request.full_url
        with self._lock:
            turn = self._asked[url]
            self._asked[url] += 1
            self.requests.append(request)
        if url in self.files:
            content = self.files[url]
            if request.get_method() == "HEAD":
                return Response(b"", {"Content-Length": str(len(content))})
            start, end = map(int, request.get_header("Range").removeprefix("bytes=").split("-"))
            return Response(content[start:end + 1])
        if url not in self.pages:
            raise http_error(url, 404)
        step = self.pages[url][min(turn, len(self.pages[url]) - 1)]
        if isinstance(step, Exception):
            raise step
        return Response(step if isinstance(step, bytes) else json.dumps(step).encode("utf-8"))


class FakeClock:
    """Nobody really waits: sleeping moves the clock forward."""

    def __init__(self):
        self.now, self.naps, self._lock = 1000.0, [], threading.Lock()

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        with self._lock:
            self.now += max(seconds, 0)
            self.naps.append(seconds)


def crawl_files(crawl, addresses, filler=4000, per_block=3):
    """The two files of a Common Crawl index holding `addresses` among filler ones, sorted as the real index is:
    {address of cluster.idx: bytes, address of the data file: bytes}."""
    prefixes = ("at,example", "com,acme", "com,ashbyhq,app", "com,example", "com,recruit", "com,zeta", "io,alpha",
                "io,greenhouse,api", "io,zeta", "org,example")
    names = {f"{prefix}{i:04d})/page" for i in range(filler // len(prefixes)) for prefix in prefixes} | set(addresses)
    lines = [f'{name} 20261205120000 {{"url": "https://example.com/", "status": "200"}}' for name in sorted(names)]
    index, data = [], b""
    for n, i in enumerate(range(0, len(lines), per_block)):
        block = gzip.compress(("\n".join(lines[i:i + per_block]) + "\n").encode("utf-8"), mtime=0)
        first = lines[i].split(" ")
        index.append(f"{first[0]} {first[1]}\tcdx-00000.gz\t{len(data)}\t{len(block)}\t{n + 1}")
        data += block
    base = boards.CC_INDEX.format(crawl)
    return {base + "cluster.idx": ("\n".join(index) + "\n").encode("utf-8"), base + "cdx-00000.gz": data}


class BoardsCase(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, at(2026, 12, 14))
        self.web = FakeWeb()
        patcher = mock.patch("listlark.http.urlopen", self.web)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Nothing may ask the network by another way
        patcher = mock.patch("urllib.request.urlopen", side_effect=AssertionError("the tests must stay offline"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(_close_refusals)
        self.clock = FakeClock()
        patcher = mock.patch.object(boards, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        boards._pauses.clear()
        self.addCleanup(boards._pauses.clear)
        # What the searches report is only looked at by the tests that use assertLogs
        level = boards.logger.level
        boards.logger.setLevel(logging.CRITICAL + 1)
        self.addCleanup(boards.logger.setLevel, level)
        self.path = self.data_dir / "data" / "companies.json"

    def state(self, checked="2026-12-12", crawls=None, **companies):
        """Write the list of companies; by default one that does not need to look at Common Crawl."""
        crawls = {key: ["CC-MAIN-2026-48"] for key in ALL_KEYS} if crawls is None else crawls
        data = {"checked": checked, "crawls": crawls, **companies}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data), "utf-8")

    def saved(self):
        return json.loads(self.path.read_text("utf-8"))

    def search(self, roles=ROLES, **kw):
        candidates, unread = boards.search(roles, SINCE, self.path, **kw)
        return {c["id"]: c for c in candidates}, unread


class ReadersTest(BoardsCase):
    def test_ashby_keeps_recent_listed_offers_with_a_role_in_the_title(self):
        self.web.page(ASHBY + "acme", fixture_json("sources/ashby_board.json"))
        self.state(ashby={"acme": 0})
        found, unread = self.search()
        self.assertEqual(unread, 0)
        self.assertEqual(sorted(found), ["ashby:11111111-aaaa-bbbb-cccc-000000000001",
                                         "ashby:11111111-aaaa-bbbb-cccc-000000000002",
                                         "ashby:11111111-aaaa-bbbb-cccc-000000000007"])
        self.assertEqual(found["ashby:11111111-aaaa-bbbb-cccc-000000000001"], {
            "company": "acme", "ref": "11111111-aaaa-bbbb-cccc-000000000001",
            "id": "ashby:11111111-aaaa-bbbb-cccc-000000000001", "site": "ashby",
            "url": "https://jobs.ashbyhq.com/acme/11111111-aaaa-bbbb-cccc-000000000001",
            "listed_title": "Staff Nurse", "roles": ["Staff Nurse"], "listed_at": "2026-12-14T10:30:00.000+00:00"})
        second = found["ashby:11111111-aaaa-bbbb-cccc-000000000002"]
        self.assertEqual(second["url"], "https://jobs.ashbyhq.com/acme/11111111-aaaa-bbbb-cccc-000000000002")
        self.assertEqual(second["listed_title"], "Senior Staff Nurse (Night shift)")
        plural = found["ashby:11111111-aaaa-bbbb-cccc-000000000007"]
        self.assertEqual((plural["roles"], plural["listed_at"]), (["Data Analyst"], "2026-12-14"))

    def test_ashby_company_names_are_quoted_in_the_address(self):
        self.web.page(ASHBY + "Acme%20Labs", {"jobs": [ashby_job("Acme%20Labs", 1)]})
        self.state(ashby={"Acme Labs": 0})
        found, unread = self.search()
        self.assertEqual((len(found), unread), (1, 0))
        self.assertEqual(found[f"ashby:{uuid(1)}"]["company"], "Acme%20Labs")

    def test_greenhouse_builds_the_address_and_knows_the_european_site(self):
        self.web.page(GREENHOUSE.format("acme"), fixture_json("sources/greenhouse_board.json"))
        self.state(greenhouse={"acme": 0})
        found, _ = self.search()
        self.assertEqual({i: (c["url"], c["roles"], c["listed_at"]) for i, c in found.items()}, {
            "greenhouse:4000001": ("https://job-boards.greenhouse.io/acme/jobs/4000001", ["Staff Nurse"],
                                   "2026-12-14T07:00:00-05:00"),
            "greenhouse:4000002": ("https://job-boards.eu.greenhouse.io/acme/jobs/4000002", ["Data Analyst"],
                                   "2026-12-14T07:00:00-05:00"),
            "greenhouse:4000003": ("https://job-boards.greenhouse.io/acme/jobs/4000003", ["Staff Nurse"],
                                   "2026-12-13T07:00:00-05:00")})
        self.assertEqual(found["greenhouse:4000002"]["host"], "job-boards.eu.greenhouse.io")
        self.assertEqual(found["greenhouse:4000001"]["listed_title"], "Staff Nurse")

    def test_recruitee_uses_the_company_address_or_the_default_one(self):
        self.web.page(RECRUITEE.format("acme"), fixture_json("sources/recruitee_board.json"))
        self.state(recruitee={"acme": 0})
        found, _ = self.search()
        self.assertEqual({i: c["url"] for i, c in found.items()}, {
            "recruitee:1000001": "https://acme.recruitee.com/o/staff-nurse",
            "recruitee:1000002": "https://careers.acme.example/o/data-analyst",
            "recruitee:1000003": "https://acme.recruitee.com/o/staff-nurse-nights",
            "recruitee:1000004": "https://acme.recruitee.com/o/staff-nurse-weekends"})
        self.assertEqual(found["recruitee:1000003"], {
            "id": "recruitee:1000003", "site": "recruitee", "company": "acme", "ref": "staff-nurse-nights",
            "url": "https://acme.recruitee.com/o/staff-nurse-nights", "listed_title": "Staff Nurse (nights)",
            "roles": ["Staff Nurse"], "listed_at": "2026-12-13 12:00:00 UTC"})

    def test_recruitee_addresses_that_are_not_web_addresses_are_replaced(self):
        bad = ["javascript:alert(1)", "data:text/html,x", "ftp://files.example.com/x", "//example.com/o/x",
               "careers.example.com/o/x", " https://example.com/o/x", 12345, ["https://example.com/"], "https://"]
        offers = [{"id": 2000000 + i, "slug": f"nurse-{i}", "title": "Staff Nurse", "careers_url": address,
                   "published_at": "2026-12-14 12:00:00 UTC"} for i, address in enumerate(bad)]
        offers.append({"id": 2000100, "slug": "kept", "title": "Staff Nurse", "published_at": "2026-12-14 12:00:00 UTC",
                       "careers_url": "HTTP://Jobs.Example.com/kept"})
        self.web.page(RECRUITEE.format("acme"), {"offers": offers})
        self.state(recruitee={"acme": 0})
        found, _ = self.search()
        for i in range(len(bad)):
            default = f"https://acme.recruitee.com/o/nurse-{i}"
            self.assertEqual(found[f"recruitee:{2000000 + i}"]["url"], default, bad[i])
        self.assertEqual(found["recruitee:2000100"]["url"], "HTTP://Jobs.Example.com/kept")

    def test_empty_and_odd_boards(self):
        self.web.page(ASHBY + "nothing", {})
        self.web.page(ASHBY + "null", {"jobs": None})
        self.web.page(GREENHOUSE.format("nothing"), {"jobs": []})
        self.web.page(RECRUITEE.format("nothing"), {"offers": []})
        self.state(ashby={"nothing": 0, "null": 1}, greenhouse={"nothing": 0}, recruitee={"nothing": 0})
        self.assertEqual(self.search(), ({}, 0))
        self.assertEqual(self.saved()["ashby"], {"nothing": 0, "null": 0})


class RequestsTest(BoardsCase):
    def test_default_headers_use_the_general_user_agent(self):
        self.configure(http={"user_agent": "TestAgent/1.0"})
        self.assertEqual(boards._headers(), {"User-Agent": "TestAgent/1.0", "Accept": "application/json"})

    def test_boards_can_have_their_own_user_agent(self):
        self.configure(http={"user_agent": "TestAgent/1.0"}, sources={"boards": {"user_agent": "BoardsAgent/2.0"}})
        self.assertEqual(boards._headers(), {"User-Agent": "BoardsAgent/2.0", "Accept": "application/json"})

    def test_a_user_agent_that_cannot_be_a_header_is_not_used(self):
        """A setting of the wrong kind must not make every board fail."""
        default = config.DEFAULTS["http"]["user_agent"]
        for odd in (7, True, ["Agent"], {"name": "Agent"}, "", "  ", "Agent\r\nX-Injected: 1", "Агент"):
            self.configure(http={"user_agent": "TestAgent/1.0"}, sources={"boards": {"user_agent": odd}})
            self.assertEqual(boards._headers(), {"User-Agent": "TestAgent/1.0", "Accept": "application/json"}, odd)
            self.configure(http={"user_agent": odd}, sources={"boards": {"user_agent": None}})
            self.assertEqual(boards._headers(), {"User-Agent": default, "Accept": "application/json"}, odd)
        self.configure(http={"user_agent": None, "accept_language": None})
        self.assertEqual(boards._headers(), {"User-Agent": default, "Accept": "application/json"})

    def test_every_request_carries_those_headers(self):
        self.configure(sources={"boards": {"user_agent": "BoardsAgent/2.0"}})
        self.state(ashby={"acme": 0}, greenhouse={"acme": 0}, recruitee={"acme": 0})
        self.search()
        self.assertEqual(sorted(r.full_url for r in self.web.requests),
                         sorted([ASHBY + "acme", GREENHOUSE.format("acme"), RECRUITEE.format("acme")]))
        for request in self.web.requests:
            self.assertEqual(dict(request.header_items()),
                             {"User-agent": "BoardsAgent/2.0", "Accept": "application/json"})

    def test_too_many_requests_waits_as_long_as_the_site_asks(self):
        url = ASHBY + "acme"
        self.web.page(url, http_error(url, 429, "7"), http_error(url, 429), http_error(url, 429, "999"),
                      {"jobs": [ashby_job("acme", 1)]})
        self.state(ashby={"acme": 0})
        found, unread = self.search()
        self.assertEqual((list(found), unread), ([f"ashby:{uuid(1)}"], 0))
        self.assertEqual(self.web.asked(url), 4)
        # 7 seconds as asked, 5 + 3 × attempt when it does not say, and never more than a minute (plus up to 1 s)
        self.assertEqual([int(nap) for nap in self.clock.naps], [7, 8, 60])

    def test_a_board_that_always_limits_counts_as_unread_and_is_kept(self):
        url = ASHBY + "acme"
        self.web.page(url, http_error(url, 429, "1"))
        self.web.page(ASHBY + "globex", {"jobs": []})
        self.state(ashby={"acme": 1, "globex": 0})
        with self.assertLogs(boards.logger, level="WARNING") as logs:
            found, unread = self.search()
        self.assertEqual((found, unread), ({}, 1))
        self.assertEqual(self.web.asked(url), boards.ATTEMPTS)
        self.assertEqual(self.saved()["ashby"], {"acme": 1, "globex": 0})
        self.assertIn("ashby board of acme", logs.output[0])

    def limited(self, site_url, companies):
        for company in companies:
            url = site_url.format(company) if "{}" in site_url else site_url + company
            self.web.page(url, http_error(url, 429, "1"))

    def test_a_platform_that_only_limits_is_given_up_after_so_many_companies_in_a_row(self):
        """Asking each of its thousands of companies eight times would take hours."""
        companies = [f"company-{i:02d}" for i in range(boards.GIVE_UP_AFTER + 12)]
        self.limited(ASHBY, companies)
        self.web.page(GREENHOUSE.format("acme"), {"jobs": [{"id": 1, "title": "Staff Nurse",
                                                             "first_published": "2026-12-14T10:00:00Z"}]})
        self.state(ashby={company: 1 for company in companies}, greenhouse={"acme": 0})
        steps = []
        with mock.patch.object(boards, "PARALLEL", {"ashby": 1, "greenhouse": 1, "recruitee": 1}), \
                self.assertLogs(boards.logger, level="WARNING") as logs:
            found, unread = self.search(progress=lambda done, total: steps.append((done, total)))
        asked = [self.web.asked(ASHBY + company) for company in companies]
        self.assertEqual(asked, [boards.ATTEMPTS] * boards.GIVE_UP_AFTER + [0] * 12)
        self.assertEqual((list(found), unread), (["greenhouse:1"], len(companies)))     # the other platforms go on
        self.assertEqual(steps[-1], (len(companies) + 1, len(companies) + 1))
        self.assertEqual(self.saved()["ashby"], {company: 1 for company in companies})  # nothing is forgotten
        self.assertEqual(len([line for line in logs.output if "keeps answering" in line and "ashby" in line]), 1)
        self.assertIn("12 companies were left for the next sync (ashby 12)", logs.output[-1])

    def test_a_company_that_answers_in_between_means_the_platform_is_not_blocking(self):
        companies = [f"company-{i:02d}" for i in range(2 * boards.GIVE_UP_AFTER)]
        self.limited(ASHBY, companies)
        middle = companies[boards.GIVE_UP_AFTER - 1]
        self.web.page(ASHBY + middle, {"jobs": [ashby_job(middle, 1)]})
        self.state(ashby={company: 0 for company in companies})
        with mock.patch.object(boards, "PARALLEL", {"ashby": 1, "greenhouse": 1, "recruitee": 1}), \
                mock.patch.object(boards, "MAX_SECONDS", 10 ** 6):
            found, unread = self.search()
        self.assertEqual((len(found), unread), (1, len(companies) - 1))
        self.assertTrue(all(self.web.asked(ASHBY + company) for company in companies))

    def test_the_boards_have_a_time_limit_and_what_is_not_asked_counts_as_unread(self):
        companies = [f"company-{i:02d}" for i in range(12)]
        for company in companies:
            self.web.page(ASHBY + company, http_error(ASHBY + company, 429, "60"))
        self.state(ashby={company: 0 for company in companies})
        steps = []
        with mock.patch.object(boards, "PARALLEL", {"ashby": 1, "greenhouse": 1, "recruitee": 1}), \
                self.assertLogs(boards.logger, level="WARNING") as logs, self.assertRaises(ReadError) as raised:
            self.search(progress=lambda done, total: steps.append((done, total)))
        self.assertEqual(raised.exception.code, "rate_limited")             # nobody has answered
        asked = [self.web.asked(ASHBY + company) for company in companies]
        # Eight attempts, a minute apart, take seven minutes: the fifth company is half way when the time is over,
        # and it stops there
        self.assertEqual(asked[:4], [boards.ATTEMPTS] * 4)
        self.assertTrue(0 < asked[4] < boards.ATTEMPTS, asked)
        self.assertEqual(asked[5:], [0] * 7)
        self.assertEqual(steps[-1], (12, 12))
        self.assertLess(self.clock.now - 1000.0, boards.MAX_SECONDS + 61)
        self.assertEqual(self.saved()["ashby"], {company: 0 for company in companies})
        self.assertIn("8 companies were left for the next sync (ashby 8)", logs.output[-1])

    def test_the_pause_is_for_the_whole_site(self):
        url = GREENHOUSE.format("acme")
        self.web.page(url, http_error(url, 429, "30"), {"jobs": []})
        self.state(greenhouse={"acme": 0})
        self.search()
        self.assertEqual(list(boards._pauses), ["greenhouse.io"])


class FailuresTest(BoardsCase):
    def test_when_nobody_answers_the_failure_is_told(self):
        """This computer is offline, or a proxy or a sign-in page stands in the way: it is not that there are no
        offers. The list of companies stays."""
        for failure, code, params in (
                (ReadError("host_not_found", host="api.ashbyhq.com"), "host_not_found", {"host": "api.ashbyhq.com"}),
                (urllib.error.URLError("cut"), "connection_failed", {"host": "ashbyhq.com"}),
                (b"<html>Sign in to this Wi-Fi</html>", "connection_failed", {"host": "ashbyhq.com"})):
            for company in ("acme", "globex"):
                self.web.page(ASHBY + company, failure)
            self.state(ashby={"acme": 0, "globex": 0})
            with self.assertLogs(boards.logger, level="WARNING"), self.assertRaises(ReadError) as raised:
                self.search()
            self.assertEqual((raised.exception.code, raised.exception.params), (code, params))
            self.assertEqual(self.saved()["ashby"], {"acme": 0, "globex": 0})

    def test_boards_that_do_not_exist_are_forgotten_after_two_syncs(self):
        url = ASHBY + "gone-410"
        self.web.page(url, http_error(url, 410))
        self.web.page(ASHBY + "acme", {"jobs": []})
        self.state(ashby={"acme": 1, "gone": 0, "gone-410": 0, "gone-before": 1}, recruitee={"gone": 1})
        self.assertEqual(self.search(), ({}, 0))
        self.assertEqual(self.saved()["ashby"], {"acme": 0, "gone": 1, "gone-410": 1})
        self.assertEqual(self.saved()["recruitee"], {})
        self.search()
        self.assertEqual(self.saved()["ashby"], {"acme": 0})

    def test_boards_that_fail_are_counted_and_kept_as_they_were(self):
        bad_link = {"title": "Staff Nurse", "publishedAt": "2026-12-14", "jobUrl": "https://[bad"}
        failing = {"error-500": http_error(ASHBY + "error-500", 500),
                   "forbidden": http_error(ASHBY + "forbidden", 403),
                   "offline": urllib.error.URLError("no connection"), "slow": TimeoutError("timed out"),
                   "not-json": b"<html>maintenance</html>", "a-list": [1, 2, 3], "odd": RuntimeError("unexpected"),
                   "bad-link": {"jobs": [bad_link]}}
        for company, step in failing.items():
            self.web.page(ASHBY + company, step)
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1)]})
        self.state(ashby={"acme": 0, **{company: 1 for company in failing}})
        with self.assertLogs(boards.logger, level="WARNING") as logs:
            found, unread = self.search()
        self.assertEqual((list(found), unread), ([f"ashby:{uuid(1)}"], len(failing)))
        self.assertEqual(self.saved()["ashby"], {"acme": 0, **{company: 1 for company in failing}})
        self.assertEqual(len(logs.output), len(failing))
        self.assertTrue(all(len(record.getMessage()) <= 200 for record in logs.records))

    def test_offers_of_excluded_companies_are_left_out(self):
        self.configure(search={"excluded_companies": [{"name": "Acme Aggregator", "reason": "reposts"}]})
        self.web.page(ASHBY + "acmeaggregator", {"jobs": [ashby_job("acmeaggregator", 1)]})
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 2)]})
        self.state(ashby={"acmeaggregator": 0, "acme": 0})
        found, unread = self.search()
        self.assertEqual((list(found), unread), ([f"ashby:{uuid(2)}"], 0))

    def test_the_excluded_companies_are_read_once_for_the_whole_search(self):
        self.configure(search={"excluded_companies": [{"name": "Acme Aggregator"}]})
        companies = [f"company-{i}" for i in range(6)]
        for company in companies:
            self.web.page(ASHBY + company, {"jobs": [ashby_job(company, n) for n in range(1, 9)]})
            self.web.page(GREENHOUSE.format(company), {"jobs": [
                {"id": n, "title": "Staff Nurse", "first_published": "2026-12-14T10:00:00Z"} for n in range(1, 9)]})
        self.web.page(ASHBY + "acmeaggregator", {"jobs": [ashby_job("acmeaggregator", 99)]})
        self.state(ashby={"acmeaggregator": 0, **{company: 0 for company in companies}},
                   greenhouse={company: 0 for company in companies})
        with mock.patch.object(links, "excluded_keys", wraps=links.excluded_keys) as read:
            found, unread = self.search()
        self.assertEqual(read.call_count, 1)
        self.assertEqual(unread, 0)
        self.assertNotIn(f"ashby:{uuid(99)}", found)
        self.assertEqual(len(found), 8 + 8)      # the same offer numbers in every company: 8 of each platform

    def test_the_same_offer_twice_counts_once(self):
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1), ashby_job("acme", 1, title="Staff Nurse II")]})
        self.state(ashby={"acme": 0})
        candidates, _ = boards.search(ROLES, SINCE, self.path)
        self.assertEqual([c["listed_title"] for c in candidates], ["Staff Nurse"])


class SearchTest(BoardsCase):
    def test_without_roles_nothing_is_found_but_everything_is_asked(self):
        self.web.page(ASHBY + "acme", fixture_json("sources/ashby_board.json"))
        self.state(ashby={"acme": 0})
        self.assertEqual(self.search(roles=[]), ({}, 0))
        self.assertEqual(self.web.asked(ASHBY + "acme"), 1)

    def test_since_decides_what_is_recent(self):
        self.web.page(ASHBY + "acme", fixture_json("sources/ashby_board.json"))
        self.state(ashby={"acme": 0})
        # Dates are compared in local time: the margins hold in any time zone, from UTC-12 to UTC+14
        candidates, _ = boards.search(ROLES, "2026-11-30", self.path)
        self.assertIn("ashby:11111111-aaaa-bbbb-cccc-000000000004", [c["id"] for c in candidates])
        candidates, _ = boards.search(ROLES, "2026-12-16", self.path)
        self.assertEqual(candidates, [])

    def test_role_synonyms_count(self):
        self.configure(search={"role_synonyms": {"staff nurse": ["Ward Sister"]}})
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1, title="Ward Sister - Cardiology")]})
        self.state(ashby={"acme": 0})
        found, _ = self.search()
        self.assertEqual(found[f"ashby:{uuid(1)}"]["roles"], ["Staff Nurse"])

    def test_progress_goes_from_zero_to_the_number_of_companies(self):
        self.state(ashby={"a": 0, "b": 0}, greenhouse={"a": 0}, recruitee={"a": 0, "b": 0})
        steps = []
        self.search(progress=lambda done, total: steps.append((done, total)))
        self.assertEqual(steps, [(0, 5), (1, 5), (2, 5), (3, 5), (4, 5), (5, 5)])

    def test_the_pace_is_the_one_of_the_platform_furthest_behind(self):
        self.state(ashby={"a": 0, "b": 0}, greenhouse={"a": 0, "b": 0, "c": 0, "d": 0})      # none on Recruitee
        steps = []
        self.search(pace=steps.append)
        self.assertEqual(len(steps), 6)
        self.assertEqual(steps, sorted(steps))
        self.assertEqual((steps[0], steps[-1]), (0, 1))
        self.assertLessEqual(steps[-2], .75, "with one company left on a platform, that one says how far it is")

    def test_the_list_is_saved_with_its_keys_in_one_line(self):
        self.state(ashby={"acme": 0})
        self.search()
        self.assertEqual(self.saved(), {"checked": "2026-12-12",
                                        "crawls": {key: ["CC-MAIN-2026-48"] for key in ALL_KEYS},
                                        "ashby": {"acme": 1}, "greenhouse": {}, "recruitee": {}})
        self.assertNotIn("\n", self.path.read_text("utf-8"))

    def test_search_reports_what_it_did(self):
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1)]})
        self.state(ashby={"acme": 0})
        with self.assertLogs(boards.logger, level="INFO") as logs:
            self.search()
        self.assertEqual(logs.output, ["INFO:listlark.sources.boards:Company boards: 1 asked, 1 offers with a target "
                                       "role, 0 did not answer"])


class CompanyListTest(BoardsCase):
    def test_a_missing_or_broken_file_starts_an_empty_list(self):
        empty = {"checked": "", "crawls": {}, "ashby": {}, "greenhouse": {}, "recruitee": {}}
        self.assertEqual(boards._load(self.path), empty)
        for content in ("{not json", "[1, 2]", '"text"', ""):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(content, "utf-8")
            self.assertEqual(boards._load(self.path), empty, content)

    def test_what_does_not_have_the_expected_shape_is_left_out(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "checked": 20261212, "crawls": {"com,ashbyhq,jobs)": ["CC-MAIN-2026-48", 7, None], "io,x)": "all"},
            "ashby": ["acme", "globex"], "recruitee": None, "extra": {"kept": True},
            "greenhouse": {"acme": "twice", "globex": 1, "initech": None, "hooli": True, "umbrella": 1.5,
                           "soylent": [0], "stark": 0}}), "utf-8")
        self.assertEqual(boards._load(self.path), {
            "checked": "", "crawls": {"com,ashbyhq,jobs)": ["CC-MAIN-2026-48"]}, "ashby": {}, "recruitee": {},
            "extra": {"kept": True}, "greenhouse": {"globex": 1, "stark": 0}})
        for crawls in ("all", 5, None, [["CC-MAIN-2026-48"]]):
            self.path.write_text(json.dumps({"crawls": crawls}), "utf-8")
            loaded = boards._load(self.path)["crawls"]
            self.assertTrue(all(isinstance(read, list) and all(isinstance(c, str) for c in read)
                                for read in loaded.values()), crawls)

    def test_a_damaged_list_does_not_make_the_search_fail(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "checked": "2026-12-12", "crawls": {key: ["CC-MAIN-2026-48"] for key in ALL_KEYS},
            "ashby": {"acme": 0, "gone": "once", "odd": None}, "greenhouse": ["acme"], "recruitee": "none"}), "utf-8")
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1)]})
        found, unread = self.search()
        self.assertEqual((list(found), unread), ([f"ashby:{uuid(1)}"], 0))
        self.assertEqual(self.saved()["ashby"], {"acme": 0})
        self.assertEqual((self.saved()["greenhouse"], self.saved()["recruitee"]), ({}, {}))
        boards.note_companies(self.path, [{"site": "greenhouse", "company": "globex"}])
        self.assertEqual(self.saved()["greenhouse"], {"globex": 0})

    def test_note_companies_adds_the_new_ones_of_the_three_platforms(self):
        self.state(ashby={"acme": 1, "Initech": 0}, greenhouse={"acme": 0})
        boards.note_companies(self.path, [
            {"site": "ashby", "company": "ACME"},                   # known, whatever the case
            {"site": "ashby", "company": "initech"},
            {"site": "ashby", "company": "globex"},
            {"site": "ashby", "company": "Globex"},                 # the first spelling stays
            {"site": "ashby", "company": "Acme%20Labs"},            # as it is written in an address
            {"site": "ashby", "company": "embed"}, {"site": "ashby", "company": "API"},
            {"site": "greenhouse", "company": "globex"}, {"site": "greenhouse", "company": "robots.txt"},
            {"site": "recruitee", "company": "globex"}, {"site": "recruitee", "company": "www"},
            {"site": "recruitee", "company": ""},
            {"site": "lever", "company": "globex"}, {"site": "linkedin"}, {"site": "wellfound", "company": "acme"},
        ])
        saved = self.saved()
        self.assertEqual(saved["ashby"], {"acme": 1, "Initech": 0, "globex": 0, "Acme Labs": 0})
        self.assertEqual(saved["greenhouse"], {"acme": 0, "globex": 0})
        self.assertEqual(saved["recruitee"], {"globex": 0})
        self.assertNotIn("lever", saved)
        self.assertEqual(saved["checked"], "2026-12-12")

    def test_note_companies_creates_the_file(self):
        boards.note_companies(self.path, [{"site": "ashby", "company": "acme"}])
        self.assertEqual(self.saved(), {"checked": "", "crawls": {}, "ashby": {"acme": 0}, "greenhouse": {},
                                        "recruitee": {}})
        self.assertEqual(self.web.requests, [])

    def test_note_companies_with_nothing_new_keeps_the_list(self):
        self.state(ashby={"acme": 1})
        boards.note_companies(self.path, [])
        self.assertEqual(self.saved()["ashby"], {"acme": 1})


class CommonCrawlTest(BoardsCase):
    def crawl(self, crawl, addresses):
        self.web.files.update(crawl_files(crawl, addresses))

    def interesting(self):
        return ["com,ashbyhq,jobs)/acme", "com,ashbyhq,jobs)/acme/" + uuid(1), "com,ashbyhq,jobs)/globex?utm=1",
                "com,ashbyhq,jobs)/Acme%20Labs", "com,ashbyhq,jobs)/robots.txt", "com,ashbyhq,jobs)/API",
                "io,greenhouse,boards)/initech", "io,greenhouse,boards)/initech/jobs/123",
                "io,greenhouse,boards)/embed",
                "io,greenhouse,job-boards)/hooli/jobs/456", "io,greenhouse,job-boards)/INITECH/jobs/9",
                "io,greenhouse,eu,job-boards)/umbrella/jobs/789", "io,greenhouse,eu,boards)/soylent",
                "com,recruitee,wonka)/", "com,recruitee,wonka)/o/cook", "com,recruitee,www)/", "com,recruitee,api)/"]

    def test_the_index_is_big_enough_to_be_searched_by_halves(self):
        files = crawl_files("CC-MAIN-2026-50", self.interesting())
        self.assertGreater(len(files[boards.CC_INDEX.format("CC-MAIN-2026-50") + "cluster.idx"]), 3 * 16384)

    def test_companies_in_crawl_downloads_only_its_part(self):
        self.crawl("CC-MAIN-2026-50", self.interesting())
        site, key, pattern = boards.CC_KEYS[0]
        found = boards._companies_in_crawl("CC-MAIN-2026-50", key, pattern, boards._headers())
        self.assertEqual(found, {"acme", "globex", "Acme Labs", "robots.txt", "API"})
        base = boards.CC_INDEX.format("CC-MAIN-2026-50")
        self.assertEqual(self.web.requests[0].get_method(), "HEAD")
        blocks = [r for r in self.web.requests if r.full_url == base + "cdx-00000.gz"]
        self.assertLessEqual(len(blocks), 4)
        self.assertTrue(all(r.get_header("Range").startswith("bytes=") for r in self.web.requests[1:]))

    def test_every_key_finds_its_companies(self):
        self.crawl("CC-MAIN-2026-50", self.interesting())
        found = {key: boards._companies_in_crawl("CC-MAIN-2026-50", key, pattern, boards._headers())
                 for _, key, pattern in boards.CC_KEYS}
        self.assertEqual(found, {"com,ashbyhq,jobs)": {"acme", "globex", "Acme Labs", "robots.txt", "API"},
                                 "io,greenhouse,boards)": {"initech", "embed"},
                                 "io,greenhouse,job-boards)": {"hooli", "INITECH"},
                                 "io,greenhouse,eu,job-boards)": {"umbrella"},
                                 "io,greenhouse,eu,boards)": {"soylent"},
                                 "com,recruitee,": {"wonka", "www", "api"}})

    def test_the_first_search_fills_the_list_from_the_newest_indexes(self):
        crawls = ["CC-MAIN-2026-50", "CC-MAIN-2026-48", "CC-MAIN-2026-46", "CC-MAIN-2026-44", "CC-MAIN-2026-42"]
        self.web.page(boards.CC_LIST, [{"id": crawl, "name": crawl} for crawl in crawls])
        self.crawl("CC-MAIN-2026-50", self.interesting())
        self.crawl("CC-MAIN-2026-48", ["com,ashbyhq,jobs)/older", "com,ashbyhq,jobs)/ACME"])
        self.crawl("CC-MAIN-2026-46", ["com,recruitee,older)/"])
        self.crawl("CC-MAIN-2026-44", [])
        self.crawl("CC-MAIN-2026-42", ["com,ashbyhq,jobs)/never-read"])        # only the newest four are read
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1)]})
        steps = []
        found, unread = self.search(progress=lambda done, total: steps.append((done, total)))
        self.assertEqual((list(found), unread), ([f"ashby:{uuid(1)}"], 0))
        saved = self.saved()
        self.assertEqual(saved["checked"], "2026-12-14")
        self.assertEqual(saved["crawls"], {key: crawls[:4] for key in ALL_KEYS})
        # The ones without a board (404) have failed once; reserved names and other spellings are not companies
        self.assertEqual(saved["ashby"], {"acme": 0, "globex": 1, "Acme Labs": 1, "older": 1})
        self.assertEqual(saved["greenhouse"], {"initech": 1, "hooli": 1, "umbrella": 1, "soylent": 1})
        self.assertEqual(saved["recruitee"], {"wonka": 1, "older": 1})
        self.assertEqual(steps[0], (0, 10))

    def test_nothing_is_asked_while_the_last_look_is_recent(self):
        self.state(checked="2026-12-08", ashby={"acme": 0})
        self.search()
        self.assertEqual([r.full_url for r in self.web.requests], [ASHBY + "acme"])
        self.assertEqual(self.saved()["checked"], "2026-12-08")

    def test_after_a_week_only_new_indexes_are_read(self):
        self.web.page(boards.CC_LIST, [{"id": "CC-MAIN-2026-50"}, {"id": "CC-MAIN-2026-48"}])
        self.crawl("CC-MAIN-2026-50", ["com,ashbyhq,jobs)/globex"])
        self.state(checked="2026-12-07", ashby={"acme": 0})
        self.search()
        saved = self.saved()
        self.assertEqual(saved["crawls"], {key: ["CC-MAIN-2026-48", "CC-MAIN-2026-50"] for key in ALL_KEYS})
        self.assertEqual((saved["checked"], saved["ashby"]), ("2026-12-14", {"acme": 1, "globex": 1}))
        self.assertFalse(any("CC-MAIN-2026-48" in r.full_url for r in self.web.requests))

    def test_a_day_that_cannot_be_read_counts_as_never_looked(self):
        """That day is only written after a look that went well: one that cannot be read must not stay for ever."""
        for checked in ("soon", "2026-12-1", "2026-13-40", "12/12/2026", " ", 20261212, None, ["2026-12-12"]):
            with self.subTest(checked=checked):
                self.web = FakeWeb()
                with mock.patch("listlark.http.urlopen", self.web):
                    self.web.page(boards.CC_LIST, [{"id": "CC-MAIN-2026-50"}, {"id": "CC-MAIN-2026-48"}])
                    self.crawl("CC-MAIN-2026-50", ["com,ashbyhq,jobs)/globex"])
                    self.state(checked=checked, ashby={"acme": 0})
                    self.assertEqual(boards._load(self.path)["checked"], "")
                    boards.logger.setLevel(logging.WARNING)
                    with self.assertNoLogs(boards.logger, level="WARNING"):
                        self.search()
                    boards.logger.setLevel(logging.CRITICAL + 1)
                saved = self.saved()
                self.assertEqual((saved["checked"], saved["ashby"]), ("2026-12-14", {"acme": 1, "globex": 1}))
        self.state(checked="2026-12-12")
        self.assertEqual(boards._load(self.path)["checked"], "2026-12-12")

    def test_a_key_never_read_is_read_at_once(self):
        self.web.page(boards.CC_LIST, [{"id": "CC-MAIN-2026-48"}])
        self.crawl("CC-MAIN-2026-48", ["io,greenhouse,eu,job-boards)/umbrella/jobs/1"])
        crawls = {key: ["CC-MAIN-2026-48"] for key in ALL_KEYS if key != "io,greenhouse,eu,job-boards)"}
        self.state(checked="2026-12-13", crawls=crawls)
        self.search()
        saved = self.saved()
        self.assertEqual(saved["greenhouse"], {"umbrella": 1})
        self.assertEqual(saved["crawls"]["io,greenhouse,eu,job-boards)"], ["CC-MAIN-2026-48"])

    def test_a_failing_index_list_leaves_the_list_as_it_is(self):
        for step in (http_error(boards.CC_LIST, 500), urllib.error.URLError("offline"), b"<html>", [{"name": "no id"}],
                     TimeoutError("timed out")):
            self.web = FakeWeb()
            self.web.page(boards.CC_LIST, step)
            self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1)]})
            self.state(checked="2026-12-01", ashby={"acme": 0})
            with mock.patch("listlark.http.urlopen", self.web), \
                    self.assertLogs(boards.logger, level="WARNING") as logs:
                found, unread = self.search()
            self.assertEqual((list(found), unread), ([f"ashby:{uuid(1)}"], 0), step)
            self.assertEqual(self.saved()["checked"], "2026-12-01")
            self.assertIn("list of companies could not be extended", logs.output[0])

    def test_an_index_that_fails_half_way_keeps_what_was_read_before(self):
        self.web.page(boards.CC_LIST, [{"id": "CC-MAIN-2026-50"}, {"id": "CC-MAIN-2026-48"}])
        self.crawl("CC-MAIN-2026-50", ["com,ashbyhq,jobs)/globex"])        # CC-MAIN-2026-48 does not exist: 404
        self.state(checked="", crawls={}, ashby={"acme": 0})
        with self.assertLogs(boards.logger, level="WARNING"):
            self.search()
        saved = self.saved()
        self.assertEqual(saved["ashby"], {"acme": 1, "globex": 1})
        self.assertEqual(saved["crawls"], {"com,ashbyhq,jobs)": ["CC-MAIN-2026-50"]})
        self.assertEqual(saved["checked"], "")

    def test_without_any_company_to_ask_the_failure_is_told(self):
        """The first sync, with no way out to the network: it is not that there are no offers."""
        for failure, code in ((ReadError("host_not_found", host="index.commoncrawl.org"), "host_not_found"),
                              (urllib.error.URLError("cut"), "connection_failed")):
            self.web.page(boards.CC_LIST, *[failure] * boards.ATTEMPTS)
            self.state(checked="", crawls={})
            with self.assertLogs(boards.logger, level="WARNING"), self.assertRaises(ReadError) as raised:
                self.search()
            self.assertEqual((raised.exception.code, raised.exception.params), (code, {"host": "index.commoncrawl.org"}))

    def test_chunks_are_asked_three_times(self):
        url = "https://data.commoncrawl.org/x"
        self.web.page(url, urllib.error.URLError("cut"), urllib.error.URLError("cut"), b"content")
        self.assertEqual(boards._chunk(url, 0, 10, boards._headers()), b"content")
        self.assertEqual(self.clock.naps, [2, 4])
        self.assertEqual(self.web.requests[0].get_header("Range"), "bytes=0-10")
        self.web.page(url, urllib.error.URLError("cut"))
        with self.assertRaises(OSError):
            boards._chunk(url, 0, 10, boards._headers())

    def test_a_site_whose_name_is_not_found_at_once_is_asked_again_too(self):
        url = "https://data.commoncrawl.org/x"
        self.web.page(url, ReadError("host_not_found", host="data.commoncrawl.org"), b"content")
        self.assertEqual(boards._chunk(url, 0, 10, boards._headers()), b"content")
        self.assertEqual(self.clock.naps, [2])

    def test_no_failure_while_growing_the_list_breaks_a_search(self):
        """Whatever happens (a date that is not one, an index without its size, corrupt blocks), the search goes on."""
        self.web.page(ASHBY + "acme", {"jobs": [ashby_job("acme", 1)]})
        base = boards.CC_INDEX.format("CC-MAIN-2026-50")
        files = crawl_files("CC-MAIN-2026-50", ["com,ashbyhq,jobs)/globex"])
        corrupt = {name: (content if name.endswith(".idx") else b"\x1f\x8b\x08\x00" + b"\xff" * (len(content) - 4))
                   for name, content in files.items()}
        # The first one counts as never looked (see the test about it), and here that look finds no index to read
        cases = (("a date that is not one", "yesterday", {}, {}, ""),
                 ("an index without its size", "2026-12-01", {}, {base + "cluster.idx": (b"",)}, "2026-12-01"),
                 ("corrupt blocks", "2026-12-01", corrupt, {}, "2026-12-01"),
                 ("an unexpected failure", "2026-12-01", {}, {boards.CC_LIST: (RuntimeError("unexpected"),)},
                  "2026-12-01"))
        for name, checked, crawl, pages, kept in cases:
            self.web.files, self.web.pages = dict(crawl), {**self.web.pages, **pages}
            if boards.CC_LIST not in pages:
                self.web.page(boards.CC_LIST, [{"id": "CC-MAIN-2026-50"}])
            self.state(checked=checked, ashby={"acme": 0})
            with self.assertLogs(boards.logger, level="WARNING") as logs:
                found, unread = self.search()
            self.assertEqual((list(found), unread), ([f"ashby:{uuid(1)}"], 0), name)
            self.assertEqual(self.saved()["checked"], kept, name)
            self.assertEqual(len(logs.output), 1, name)


class PublicOnlyTest(DataDirCase):
    """The real opener, with an invented internet: the boards are played by listeners on this computer."""

    def setUp(self):
        super().setUp()
        self.board = test_http.start_site(self)
        self.inside = test_http.start_site(self, {"/secret": (200, {}, b'{"jobs": [], "offers": []}')})
        self.net = test_http.FakeInternet(self, here=[test_http.PUBLIC], names={
            "boards.public.test": [test_http.PUBLIC], "careers.public.test": [test_http.PUBLIC],
            "intranet.test": ["10.0.0.7"]})
        self.base = f"http://boards.public.test:{self.board.server_port}"
        self.headers = {"User-Agent": "TestAgent/1.0", "Accept": "application/json"}
        boards._pauses.clear()

    def test_a_board_is_read_through_the_checked_opener(self):
        self.board.pages["/acme"] = (200, {}, b'{"jobs": [1]}')
        self.assertEqual(boards._json(self.base + "/acme", self.headers), {"jobs": [1]})
        self.assertEqual(self.board.seen[0][2]["User-Agent"], "TestAgent/1.0")
        self.assertEqual(self.net.connections, [(test_http.PUBLIC, self.board.server_port)])

    def test_a_redirect_to_another_public_site_is_followed(self):
        target = f"http://careers.public.test:{self.inside.server_port}/secret"
        self.board.pages["/acme"] = (301, {"Location": target}, b"")
        self.assertEqual(boards._json(self.base + "/acme", self.headers), {"jobs": [], "offers": []})

    def test_a_redirect_to_this_computer_or_the_local_network_is_refused(self):
        for target in (f"http://127.0.0.1:{self.inside.server_port}/secret",
                       f"http://intranet.test:{self.inside.server_port}/secret"):
            self.board.pages["/acme"] = (302, {"Location": target}, b"")
            with self.assertRaises(ReadError) as caught:
                boards._json(self.base + "/acme", self.headers)
            self.assertEqual(caught.exception.code, "not_public", target)
            with self.assertRaises(ReadError):
                boards._chunk(self.base + "/acme", 0, 10, self.headers)
        self.assertEqual(self.inside.seen, [])

    def test_an_address_that_is_not_public_is_never_asked(self):
        with self.assertRaises(ReadError) as caught:
            boards._json(f"http://127.0.0.1:{self.inside.server_port}/secret", self.headers)
        self.assertEqual(caught.exception.code, "not_public")
        self.assertEqual(self.inside.seen, [])
