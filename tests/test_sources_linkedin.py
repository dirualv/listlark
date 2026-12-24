import copy
import http.client
import json
import logging
import re
import threading
import unittest
from datetime import datetime, timedelta
from unittest import mock

from listlark import paths
from listlark.errors import ApifyError
from listlark.sources import linkedin

from .support import DataDirCase, at, freeze_time

TOKEN = "apify_api_InventedTokenForTests0001"
NOW = at(2026, 3, 10, 12, 0)
NOW_ISO = "2026-03-10T12:00:00+01:00"
DAY = 24 * 3600
COVERED = {"place": "Portugal", "max_age": DAY}         # what the searches of the tests cover
LOGO = "https://media.licdn.com/dms/image/acme/company-logo_100_100/0"


def ago(hours=0, minutes=0):
    return (NOW - timedelta(hours=hours, minutes=minutes)).isoformat(timespec="seconds")


def here(moment):
    """The day and the moment kept for an exact moment (ISO): the ones of the computer that runs the tests."""
    local = datetime.fromisoformat(moment).astimezone()
    return {"date": local.date().isoformat(), "posted_at": local.isoformat(timespec="seconds")}


def item(number, title, company="Acme", when="2 hours ago", day="2026-03-10", **more):
    """An offer as the search reader returns it."""
    return {"id": str(number), "title": title, "companyName": company, "location": "Lisbon, Portugal",
            "postedDate": f"{day}T00:00:00.000Z", "postedTimeAgo": when,
            "descriptionHtml": "<p>Build <b>things</b></p>", "salary": "", **more}


def record(title, company="Acme", hours=3, role="Product Designer", **more):
    """An offer as the state file keeps it."""
    return {"title": title, "company": company, "place": "Lisbon, Portugal", "date": ago(hours)[:10],
            "posted_at": ago(hours), "salary_text": "", "description": "Build things", "role": role,
            "seen_at": ago(1), **more}


def candidate(number, title, roles, searched, public):
    return {"id": f"linkedin:{number}", "site": "linkedin", "ref": str(number),
            "url": f"https://www.linkedin.com/jobs/view/{number}/", "listed_title": title, "roles": roles,
            "searched_roles": searched, "public": public}


class FakeApify:
    """A scripted Apify in place of `apify.call`: what each role's search finds, how its run ends, and the logos."""

    def __init__(self):
        self.searches, self.runs, self.calls = {}, {}, []
        self.logos = []                 # the items of the logo reader, or the error starting it gives
        self.logos_read = None          # the error reading what the logo reader found gives
        self._lock = threading.Lock()

    def plan(self, role, items=(), status="SUCCEEDED", message=None, start=(), read=None):
        """`start`: errors of the first attempts to start the run; `read`: the error reading what it found gives."""
        self.searches[linkedin.query(role)] = {"items": list(items), "status": status, "message": message,
                                               "start": list(start), "read": read}
        return self

    def __call__(self, method, path, token, body=None, attempts=3):
        assert token == TOKEN
        with self._lock:
            self.calls.append((method, path, copy.deepcopy(body)))
            if method == "POST" and path.startswith(f"/v2/acts/{linkedin.ACTOR}/runs?"):
                plan = self.searches[body["keywords"]]
                if plan["start"]:
                    raise plan["start"].pop(0)
                run = f"run{len(self.runs) + 1}"
                self.runs[run] = plan
                return {"id": run, "defaultDatasetId": f"set-{run}", "status": "RUNNING"}
            if method == "POST" and path.startswith(f"/v2/acts/{linkedin.LOGO_ACTOR}/runs?"):
                if isinstance(self.logos, Exception):
                    raise self.logos
                return {"id": "logos", "defaultDatasetId": "set-logos", "status": "RUNNING"}
            if method == "POST" and path.endswith("/abort"):
                return {}
            look = re.fullmatch(r"/v2/actor-runs/([\w-]+)\?waitForFinish=20", path)
            if look and look[1] == "logos":
                return {"id": "logos", "defaultDatasetId": "set-logos", "status": "SUCCEEDED"}
            if look:
                plan = self.runs[look[1]]
                return {"id": look[1], "defaultDatasetId": f"set-{look[1]}", "status": plan["status"],
                        "statusMessage": plan["message"]}
            dataset = re.match(r"/v2/datasets/set-([\w-]+)/items\?clean=true&format=json&fields=", path)[1]
            if dataset == "logos":
                if self.logos_read:
                    raise self.logos_read
                return copy.deepcopy(self.logos)
            if self.runs[dataset]["read"]:
                raise self.runs[dataset]["read"]
            return copy.deepcopy(self.runs[dataset]["items"])

    def inputs(self):
        """What each search was started with, in order."""
        return [body for method, path, body in self.calls if method == "POST" and f"/{linkedin.ACTOR}/" in path]

    def logo_requests(self):
        return [body for method, path, body in self.calls if method == "POST" and f"/{linkedin.LOGO_ACTOR}/" in path]

    def paths(self, method="POST"):
        return [path for m, path, _ in self.calls if m == method]


class FakeTime:
    """In place of the `time` module: nobody really sleeps, and sleeping is what makes time go by."""

    def __init__(self):
        self.t, self.sleeps = 1000.0, []

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


class LinkedInCase(DataDirCase):
    fetch_logos = False

    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        logger = logging.getLogger("listlark.sources.linkedin")
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.CRITICAL)                # what the searches report is not what these tests look at
        self.configure(search={"max_age_hours": 24,
                               "role_synonyms": {"marketing manager": ["Head of Marketing", "Growth-Lead"]}},
                       sources={"linkedin_apify": {"location": "Portugal", "fetch_logos": self.fetch_logos}})
        self.path = paths.state_file(paths.LINKEDIN)
        self.apify = FakeApify()
        self.patch("listlark.sources.apify.call", self.apify)
        self.patch("listlark.sources.linkedin.PARALLEL", 1)      # one search after the other: a fixed order
        self.progress = []

    def patch(self, target, value):
        patcher = mock.patch(target, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def write_state(self, searches=None, attempts=None, offers=None):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({**COVERED, "searches": searches or {}, "attempts": attempts or {}, "offers": offers or {}})
        self.path.write_text(text, "utf-8")
        return text

    def state(self):
        return json.loads(self.path.read_text("utf-8"))

    def search(self, roles):
        return linkedin.search(roles, TOKEN, self.path, lambda done, total: self.progress.append((done, total)))


class QueryTest(LinkedInCase):
    def test_a_role_is_asked_for_with_all_its_names(self):
        self.assertEqual(linkedin.query("Marketing Manager"),
                         '"Marketing Manager" OR "Head of Marketing" OR "Growth-Lead"')
        self.assertEqual(linkedin.query("Product Designer"), '"Product Designer"')

    def test_the_titles_to_keep_also_without_hyphens(self):
        self.assertEqual(linkedin._titles("Marketing Manager"),
                         ["marketing manager", "head of marketing", "growth-lead", "growth lead"])
        self.assertEqual(linkedin._titles("Front-Desk Agent"), ["front-desk agent", "front desk agent"])
        self.assertEqual(linkedin._titles("Designer"), ["designer"])

    def test_the_names_are_read_from_the_settings_every_time(self):
        self.configure(search={"role_synonyms": {"product designer": ["UX Designer"]}})
        self.assertEqual(linkedin.query("Product Designer"), '"Product Designer" OR "UX Designer"')


class PostedAtTest(unittest.TestCase):
    def test_what_linkedin_says_becomes_a_moment(self):
        for said, moment in (("2 hours ago", "2026-03-10T10:00:00+01:00"),
                             ("1 hour ago", "2026-03-10T11:00:00+01:00"),
                             ("an hour ago", "2026-03-10T11:00:00+01:00"),
                             ("a minute ago", "2026-03-10T11:59:00+01:00"),
                             ("45 MINUTES AGO", "2026-03-10T11:15:00+01:00"),
                             ("30 seconds ago", "2026-03-10T11:59:30+01:00"),
                             ("Reposted 3 days ago", "2026-03-07T12:00:00+01:00"),
                             ("1 week ago", "2026-03-03T12:00:00+01:00"),
                             ("2 months ago", "2026-01-09T12:00:00+01:00"),
                             ("Just now", NOW_ISO), ("moments ago", NOW_ISO), ("A moment ago", NOW_ISO)):
            self.assertEqual(linkedin._posted_at(said, NOW_ISO), moment, said)

    def test_what_says_nothing_gives_nothing(self):
        for said in ("", None, "yesterday", "2 hours", "ago", "3 years ago", "hours ago", 7, "12 hoursago"):
            self.assertEqual(linkedin._posted_at(said, NOW_ISO), "", said)

    def test_without_knowing_when_it_was_seen_there_is_no_moment(self):
        self.assertEqual(linkedin._posted_at("2 hours ago", "sometime"), "")
        self.assertEqual(linkedin._posted_at("2 hours ago", ""), "")
        self.assertEqual(linkedin._posted_at("2 hours ago", None), "")


class StorableTest(unittest.TestCase):
    def test_what_is_kept_of_an_offer(self):
        found = {"id": "4000000001", "title": " Senior  Product&nbsp;Designer ", "companyName": "Acme &amp; Sons",
                 "location": "Porto, Portugal", "postedDate": "2026-03-10T08:15:00.000Z",
                 "postedTimeAgo": "3 hours ago",
                 "descriptionHtml": "<h2>About</h2><script>track()</script><p>Design&nbsp;things.</p>",
                 "description": "ignored when there is HTML", "salary": "€52,000 - €64,000", "other": "not kept"}
        self.assertEqual(linkedin._storable(found, "Product Designer", NOW_ISO), {
            "title": "Senior Product Designer", "company": "Acme & Sons", "place": "Porto, Portugal",
            "date": "2026-03-10", "posted_at": "2026-03-10T09:00:00+01:00", "salary_text": "€52,000 - €64,000",
            "description": "About Design things.", "role": "Product Designer", "seen_at": NOW_ISO})

    def test_an_offer_with_hardly_anything(self):
        self.assertEqual(linkedin._storable({"title": "Designer", "description": "Plain text"}, "Designer", NOW_ISO), {
            "title": "Designer", "company": "", "place": "", "date": "", "posted_at": "", "salary_text": "",
            "description": "Plain text", "role": "Designer", "seen_at": NOW_ISO})
        empty = linkedin._storable({"salary": None, "location": None, "postedDate": None}, "Designer", NOW_ISO)
        self.assertEqual((empty["salary_text"], empty["place"], empty["date"], empty["description"]), ("", "", "", ""))
        self.assertNotIn("logo", empty)


class SearchTest(LinkedInCase):
    def test_the_first_search_of_a_role(self):
        self.apify.plan("Product Designer", [
            item(4000000001, "Senior Product Designer"),
            item(4000000002, "Graphic Designer (product team)", "Globex", "5 hours ago"),
            item(4000000003, "Graphic Designer", "Initech", "20 minutes ago")])
        candidates, summary, records = self.search(["Product Designer"])

        first = {"title": "Senior Product Designer", "company": "Acme", "place": "Lisbon, Portugal",
                 "date": "2026-03-10", "posted_at": ago(2), "salary_text": "", "description": "Build things",
                 "role": "Product Designer", "seen_at": NOW_ISO}
        second = {**first, "title": "Graphic Designer (product team)", "company": "Globex", "posted_at": ago(5)}
        third = {**first, "title": "Graphic Designer", "company": "Initech", "posted_at": ago(minutes=20)}
        # The reader looks at loose words; only the offers that really are of the role become candidates
        roles = ["Product Designer"]
        self.assertEqual(candidates, [
            candidate(4000000001, "Senior Product Designer", roles, roles, first),
            candidate(4000000002, "Graphic Designer (product team)", roles, roles, second)])
        self.assertEqual(summary, {"new": 3, "offers": 2, "incomplete": False, "error": None})
        self.assertEqual(records, {"linkedin:4000000001": first, "linkedin:4000000002": second,
                                   "linkedin:4000000003": third})
        self.assertEqual(self.progress, [(0, 1), (1, 1)])
        self.assertEqual(self.state(), {
            **COVERED, "searches": {'"Product Designer"': NOW_ISO}, "attempts": {'"Product Designer"': NOW_ISO},
            "offers": {"4000000001": first, "4000000002": second, "4000000003": third}})

        self.assertEqual(self.apify.inputs(), [{
            "keywords": '"Product Designer"', "location": "Portugal",
            "urlParam": [{"key": "f_TPR", "value": f"r{DAY}"}], "limit": 400, "titleInclude": ["product designer"],
            "skipJobId": []}])
        self.assertEqual(list(self.apify.inputs()[0]),
                         ["keywords", "location", "urlParam", "limit", "titleInclude", "skipJobId"])
        start, = self.apify.paths("POST")
        seconds = re.fullmatch(rf"/v2/acts/{linkedin.ACTOR}/runs\?timeout=(\d+)&maxTotalChargeUsd=0\.2", start)
        self.assertTrue(seconds and 800 <= int(seconds[1]) <= linkedin.MAX_SECONDS, start)     # the time that is left
        self.assertEqual(self.apify.paths("GET"), [
            "/v2/actor-runs/run1?waitForFinish=20",
            "/v2/datasets/set-run1/items?clean=true&format=json"
            "&fields=id,title,companyName,location,postedDate,postedTimeAgo,descriptionHtml,description,salary"])

    def test_a_role_with_other_names_is_searched_under_all_of_them(self):
        self.apify.plan("Marketing Manager", [item(4000000001, "Head of Marketing"),
                                              item(4000000002, "Growth Lead, EMEA"),
                                              item(4000000003, "Marketing Operations Manager"),
                                              item(4000000004, "Head of Sales")])
        candidates, summary, records = self.search(["Marketing Manager"])
        self.assertEqual(self.apify.inputs()[0]["keywords"],
                         '"Marketing Manager" OR "Head of Marketing" OR "Growth-Lead"')
        self.assertEqual(self.apify.inputs()[0]["titleInclude"],
                         ["marketing manager", "head of marketing", "growth-lead", "growth lead"])
        self.assertEqual([c["ref"] for c in candidates], ["4000000001", "4000000002", "4000000003"])
        self.assertEqual(len(records), 4)
        self.assertEqual(summary, {"new": 4, "offers": 3, "incomplete": False, "error": None})

    def test_without_a_place_in_the_settings_none_is_sent(self):
        self.configure(sources={"linkedin_apify": {"location": ""}})
        self.apify.plan("Product Designer")
        self.search(["Product Designer"])
        self.assertEqual(list(self.apify.inputs()[0]), ["keywords", "urlParam", "limit", "titleInclude", "skipJobId"])

    def test_the_place_is_read_from_the_settings_every_time(self):
        self.apify.plan("Product Designer").plan("Writer")
        self.search(["Product Designer"])
        self.configure(sources={"linkedin_apify": {"location": "Lisbon"}})
        self.search(["Writer"])
        self.assertEqual([i["location"] for i in self.apify.inputs()], ["Portugal", "Lisbon"])

    def test_a_role_is_only_searched_since_the_last_time_with_a_margin(self):
        known = record("Product Designer II")
        self.write_state(searches={'"Product Designer"': ago(1)}, attempts={'"Product Designer"': ago(1)},
                         offers={"4000000001": known})
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer II (again)", when="1 minute ago"),
                                             item(4000000002, "Lead Product Designer")])
        candidates, summary, records = self.search(["Product Designer"])
        self.assertEqual(self.apify.inputs()[0]["urlParam"], [{"key": "f_TPR", "value": "r10800"}])      # 1 h + 2 h
        self.assertEqual(self.apify.inputs()[0]["skipJobId"], ["4000000001"])
        # An offer already known is not counted again, and what was known about it stays
        self.assertEqual(summary, {"new": 1, "offers": 2, "incomplete": False, "error": None})
        self.assertEqual(records["linkedin:4000000001"], known)
        self.assertEqual([c["listed_title"] for c in candidates], ["Product Designer II", "Lead Product Designer"])
        self.assertEqual(self.state()["searches"], {'"Product Designer"': NOW_ISO})

    def search_after(self, hours, **settings):
        """Search again so many hours after NOW, with other settings: where, and how far back in hours."""
        self.configure(search={"max_age_hours": settings.get("max_age_hours", 24)},
                       sources={"linkedin_apify": {"location": settings.get("location", "Portugal")}})
        with mock.patch("listlark.timeutil.now", return_value=NOW + timedelta(hours=hours)):
            self.search(["Product Designer"])
        asked = self.apify.inputs()[-1]
        return asked["location"], int(asked["urlParam"][0]["value"][1:]) / 3600

    def test_another_place_is_searched_over_the_whole_allowed_age(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
        self.assertEqual(self.search_after(0), ("Portugal", 24))
        self.assertEqual(self.search_after(1, location="Germany"), ("Germany", 24))
        self.assertEqual(self.apify.inputs()[-1]["skipJobId"], ["4000000001"], "nothing is paid for twice")
        self.assertEqual(self.search_after(5, location="Germany"), ("Germany", 6))

    def test_a_longer_allowed_age_is_searched_whole(self):
        self.apify.plan("Product Designer")
        self.assertEqual(self.search_after(0), ("Portugal", 24))
        self.assertEqual(self.search_after(1, max_age_hours=168), ("Portugal", 168))
        self.assertEqual(self.search_after(5, max_age_hours=24), ("Portugal", 6))
        # The offers older than a day were forgotten in the meantime
        self.assertEqual(self.search_after(6, max_age_hours=168), ("Portugal", 168))

    def test_the_search_never_goes_further_back_than_the_allowed_age(self):
        self.write_state(searches={'"Product Designer"': ago(23)})
        self.apify.plan("Product Designer")
        self.search(["Product Designer"])
        self.assertEqual(self.apify.inputs()[0]["urlParam"], [{"key": "f_TPR", "value": f"r{DAY}"}])

    def test_a_role_searched_a_moment_ago_is_not_searched_again(self):
        saved = {"4000000001": record("Product Designer"), "4000000002": record("Painter", "Globex")}
        text = self.write_state(searches={'"Product Designer"': ago(minutes=29)}, offers=saved)
        candidates, summary, records = self.search(["Product Designer"])
        self.assertEqual(self.apify.calls, [])
        self.assertEqual(self.progress, [(0, 0)])
        self.assertEqual(candidates, [candidate(4000000001, "Product Designer", ["Product Designer"],
                                                ["Product Designer"], saved["4000000001"])])
        self.assertEqual(summary, {"new": 0, "offers": 1, "incomplete": False, "error": None})
        self.assertEqual(sorted(records), ["linkedin:4000000001", "linkedin:4000000002"])
        self.assertEqual(self.path.read_text("utf-8"), text)         # nothing new: the file is left as it was

    def test_half_an_hour_later_it_is_searched_again(self):
        self.write_state(searches={'"Product Designer"': ago(minutes=30)})
        self.apify.plan("Product Designer")
        self.search(["Product Designer"])
        self.assertEqual(self.apify.inputs()[0]["urlParam"], [{"key": "f_TPR", "value": "r9000"}])

    def test_offers_and_searches_older_than_the_allowed_age_are_forgotten(self):
        self.write_state(
            searches={'"Product Designer"': ago(25), '"Writer"': ago(2)},
            attempts={'"Product Designer"': ago(25), '"Painter"': ago(30), '"Writer"': ago(2)},
            offers={"4000000001": record("Product Designer", hours=25),
                    "4000000002": record("Product Designer", hours=23),
                    "4000000003": record("Product Designer", date="2026-03-08", posted_at=""),
                    "4000000004": record("Product Designer", date="2026-03-09", posted_at=""),
                    "4000000005": record("Product Designer", date="", posted_at="", seen_at=ago(40)),
                    "4000000006": record("Product Designer", date="", posted_at="", seen_at=ago(2)),
                    "4000000007": record("Product Designer", date="", posted_at="", seen_at="")})
        self.apify.plan("Product Designer")
        candidates, summary, records = self.search(["Product Designer"])
        self.assertEqual([c["ref"] for c in candidates], ["4000000002", "4000000004", "4000000006"])
        self.assertEqual(sorted(self.state()["offers"]), ["4000000002", "4000000004", "4000000006"])
        self.assertEqual(self.state()["searches"], {'"Product Designer"': NOW_ISO, '"Writer"': ago(2)})
        self.assertEqual(self.state()["attempts"], {'"Product Designer"': NOW_ISO, '"Writer"': ago(2)})
        self.assertEqual(self.apify.inputs()[0]["urlParam"], [{"key": "f_TPR", "value": f"r{DAY}"}])
        self.assertEqual(self.apify.inputs()[0]["skipJobId"], ["4000000002", "4000000004", "4000000006"])
        self.assertEqual(summary["new"], 0)

    def test_the_roles_not_tried_for_longest_go_first(self):
        self.write_state(attempts={'"Writer"': ago(1), '"Painter"': ago(3), '"Product Designer"': ago(2)})
        for role in ("Writer", "Painter", "Product Designer", "Sculptor"):
            self.apify.plan(role)
        self.search(["Writer", "Painter", "Product Designer", "Sculptor"])
        self.assertEqual([i["keywords"] for i in self.apify.inputs()],
                         ['"Sculptor"', '"Painter"', '"Product Designer"', '"Writer"'])
        self.assertEqual(self.progress, [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)])

    def test_a_search_that_does_not_finish_is_finished_next_time(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")], status="TIMED-OUT",
                        message="Too slow")
        self.apify.plan("Writer", [item(4000000002, "Technical Writer")])
        candidates, summary, _ = self.search(["Product Designer", "Writer"])
        self.assertEqual(summary, {"new": 2, "offers": 2, "incomplete": True, "error": None})
        self.assertEqual([c["roles"] for c in candidates], [["Product Designer"], ["Writer"]])
        self.assertEqual(self.state()["searches"], {'"Writer"': NOW_ISO})
        self.assertEqual(self.state()["attempts"], {'"Product Designer"': NOW_ISO, '"Writer"': NOW_ISO})
        self.assertEqual(sorted(self.state()["offers"]), ["4000000001", "4000000002"])

    def test_a_search_that_fills_its_limit_may_have_left_some_out(self):
        self.patch("listlark.sources.linkedin.MAX_PER_SEARCH", 2)
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer"),
                                             item(4000000002, "Product Designer")])
        _, summary, _ = self.search(["Product Designer"])
        self.assertEqual(self.apify.inputs()[0]["limit"], 2)
        self.assertEqual(summary, {"new": 2, "offers": 2, "incomplete": True, "error": None})
        self.assertEqual(self.state()["searches"], {})

    def test_what_is_not_an_offer_is_left_out(self):
        self.apify.plan("Product Designer", [
            item("", "Product Designer"), item("abc", "Product Designer"), item(4000000001, ""),
            item(4000000002, None), {"title": "Product Designer"},
            item(4000000003, "Product Designer"), item(4000000003, "Product Designer 2")])
        candidates, summary, _ = self.search(["Product Designer"])
        self.assertEqual([(c["ref"], c["listed_title"]) for c in candidates], [("4000000003", "Product Designer")])
        self.assertEqual(summary["new"], 1)

    def test_an_offer_can_be_of_several_roles(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer & Writer")])
        self.apify.plan("Writer").plan("Painter")
        candidates, _, _ = self.search(["Product Designer", "Writer", "Painter"])
        self.assertEqual(candidates[0]["roles"], ["Product Designer", "Writer"])
        self.assertEqual(candidates[0]["searched_roles"], ["Product Designer", "Writer", "Painter"])
        self.assertEqual(candidates[0]["public"]["role"], "Product Designer")

    def test_saved_offers_of_roles_that_are_not_searched_now_are_records_only(self):
        self.write_state(searches={'"Writer"': ago(minutes=5)},
                         offers={"4000000001": record("Painter", role="Painter")})
        candidates, summary, records = self.search(["Writer"])
        self.assertEqual(candidates, [])
        self.assertEqual(list(records), ["linkedin:4000000001"])
        self.assertEqual(summary, {"new": 0, "offers": 0, "incomplete": False, "error": None})

    def test_no_roles(self):
        self.assertEqual(self.search([]), ([], {"new": 0, "offers": 0, "incomplete": False, "error": None}, {}))
        self.assertEqual(self.apify.calls, [])
        self.assertFalse(self.path.exists())

    def test_what_does_not_have_the_expected_shape_in_the_state_file_is_left_out(self):
        good = record("Product Designer")
        self.write_state(
            searches={'"Product Designer"': ago(minutes=5), '"Writer"': 5, '"Editor"': None},
            attempts={'"Product Designer"': ago(minutes=5), '"Writer"': ["x"]},
            offers={"4000000001": good, "4000000002": "text", "4000000003": None, "4000000004": [good],
                    "4000000005": {**good, "title": 5}, "4000000006": {**good, "date": None},
                    "4000000007": {k: v for k, v in good.items() if k != "company"},
                    "4000000008": {**good, "description": ["Build things"]},
                    "4000000009": {**good, "logo": LOGO}, "4000000010": {**good, "posted_at": 7}})
        self.assertEqual(linkedin._load(self.path), {
            **COVERED,
            "searches": {'"Product Designer"': ago(minutes=5)}, "attempts": {'"Product Designer"': ago(minutes=5)},
            "offers": {"4000000001": good, "4000000009": {**good, "logo": LOGO}}})
        candidates, summary, records = self.search(["Product Designer"])
        self.assertEqual(sorted(records), ["linkedin:4000000001", "linkedin:4000000009"])
        self.assertEqual(summary, {"new": 0, "offers": 2, "incomplete": False, "error": None})
        for text in ('{"offers": ["a"], "searches": "all", "attempts": 3, "max_age": "long"}', '{"offers": {"1": 1}}'):
            self.path.write_text(text, "utf-8")
            self.assertEqual(linkedin._load(self.path),
                             {"place": None, "max_age": 0, "searches": {}, "attempts": {}, "offers": {}}, text)
            self.assertEqual(self.search([])[0], [])

    def test_a_state_file_that_cannot_be_understood_counts_as_empty(self):
        for text in ("not json", "[1, 2]", '"text"', "null", '{"offers": "none"}', '{"searches": [["a", "b", "c"]]}',
                     ""):
            self.apify = self.patch("listlark.sources.apify.call", FakeApify())
            self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(text, "utf-8")
            candidates, summary, _ = self.search(["Product Designer"])
            self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": False, "error": None}, text)
            self.assertEqual(self.apify.inputs()[0]["skipJobId"], [], text)
            self.assertEqual(sorted(self.state()), ["attempts", "max_age", "offers", "place", "searches"], text)

    def test_the_progress_function_is_optional(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
        candidates, summary, _ = linkedin.search(["Product Designer"], TOKEN, self.path)
        self.assertEqual((len(candidates), summary["new"]), (1, 1))

    def test_four_searches_at_a_time(self):
        self.patch("listlark.sources.linkedin.PARALLEL", 4)
        roles = ["Product Designer", "Writer", "Painter", "Sculptor", "Gardener", "Baker", "Carpenter"]
        for n, role in enumerate(roles):
            self.apify.plan(role, [item(4000000000 + n, f"Senior {role}"), item(4100000000 + n, f"Junior {role}")])
        candidates, summary, records = self.search(roles)
        self.assertEqual(summary, {"new": 14, "offers": 14, "incomplete": False, "error": None})
        self.assertEqual(sorted(c["roles"][0] for c in candidates), sorted(roles * 2))
        self.assertEqual(len(records), 14)
        self.assertEqual(sorted(self.progress), [(n, 7) for n in range(8)])
        self.assertEqual(sorted(self.state()["searches"]), sorted(linkedin.query(r) for r in roles))


class FailuresTest(LinkedInCase):
    def test_a_refused_token_stops_the_other_searches(self):
        self.apify.plan("Product Designer", start=[ApifyError("apify_token_invalid")])
        self.apify.plan("Writer", [item(4000000001, "Writer")])
        candidates, summary, records = self.search(["Product Designer", "Writer"])
        self.assertEqual((candidates, records), ([], {}))
        self.assertEqual(summary, {"new": 0, "offers": 0, "incomplete": True,
                                   "error": {"code": "apify_token_invalid", "params": {}}})
        self.assertEqual([i["keywords"] for i in self.apify.inputs()], ['"Product Designer"'])
        self.assertEqual(self.progress, [(0, 2), (1, 2), (2, 2)])
        self.assertEqual(self.state(), {**COVERED, "searches": {}, "attempts": {'"Product Designer"': NOW_ISO},
                                        "offers": {}})

    def test_no_credit_stops_the_other_searches_too(self):
        self.apify.plan("Product Designer", start=[ApifyError("apify_no_credit", detail="error 402")])
        self.apify.plan("Writer", [item(4000000001, "Writer")])
        _, summary, _ = self.search(["Product Designer", "Writer"])
        self.assertEqual(summary["error"], {"code": "apify_no_credit", "params": {"detail": "error 402"}})
        self.assertEqual(len(self.apify.inputs()), 1)

    def test_any_other_apify_failure_only_costs_its_own_role(self):
        self.apify.plan("Product Designer", start=[ApifyError("apify_error", detail="Actor was not found")])
        self.apify.plan("Writer", [item(4000000001, "Writer")])
        self.apify.plan("Painter", start=[ApifyError("apify_unreachable")])
        candidates, summary, _ = self.search(["Product Designer", "Writer", "Painter"])
        self.assertEqual([c["ref"] for c in candidates], ["4000000001"])
        # The first failure is the one that is told
        self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": True,
                                   "error": {"code": "apify_error", "params": {"detail": "Actor was not found"}}})
        self.assertEqual(len(self.apify.inputs()), 3)
        self.assertEqual(self.state()["searches"], {'"Writer"': NOW_ISO})

    def test_a_failure_while_reading_what_was_found(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")], read=ApifyError("apify_no_answer"))
        _, summary, _ = self.search(["Product Designer"])
        self.assertEqual(summary, {"new": 0, "offers": 0, "incomplete": True,
                                   "error": {"code": "apify_no_answer", "params": {}}})

    def test_an_unexpected_failure_in_one_role_does_not_bring_down_the_others(self):
        self.apify.plan("Product Designer", start=[RuntimeError("something odd")])
        self.apify.plan("Writer", [item(4000000001, "Writer")])
        logging.getLogger("listlark.sources.linkedin").setLevel(logging.WARNING)
        with self.assertLogs("listlark.sources.linkedin", "WARNING") as logs:
            candidates, summary, _ = self.search(["Product Designer", "Writer"])
        self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": True, "error": None})
        self.assertEqual(len(candidates), 1)
        self.assertEqual(logs.output, ["WARNING:listlark.sources.linkedin:LinkedIn: searches that did not finish: 1 "
                                       "(1 RuntimeError)"])
        self.assertNotIn(TOKEN, "".join(logs.output))

    def test_the_log_says_how_many_searches_did_not_finish_but_not_which_roles(self):
        """What the user is looking for stays out of a log that may end up in a bug report."""
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")], status="TIMED-OUT",
                        message="The search for Product Designer took too long")
        self.apify.plan("Writer", status="TIMED-OUT")
        self.apify.plan("Data Analyst", start=[RuntimeError("something odd about Data Analyst")])
        self.apify.plan("Staff Nurse", status="FAILED")
        self.apify.plan("Editor", [item(4000000002, "Editor")])
        roles = ["Product Designer", "Writer", "Data Analyst", "Staff Nurse", "Editor"]
        logger = logging.getLogger("listlark.sources.linkedin")
        logger.setLevel(logging.DEBUG)
        with self.assertLogs(logger, "DEBUG") as logs:
            _, summary, _ = self.search(roles)
        self.assertEqual(summary, {"new": 2, "offers": 2, "incomplete": True, "error": None})
        loud = [r.getMessage() for r in logs.records if r.levelno >= logging.INFO]
        self.assertEqual(loud[0], "LinkedIn: searches that did not finish: 4 (1 FAILED, 1 RuntimeError, 2 TIMED-OUT)")
        for line in loud:
            for role in roles:
                self.assertNotIn(role, line)
        details = [r.getMessage() for r in logs.records if r.levelno == logging.DEBUG]
        self.assertTrue(any("Product Designer" in line and "TIMED-OUT" in line for line in details))
        self.assertTrue(any("Data Analyst" in line and "RuntimeError" in line for line in details))
        self.assertNotIn(TOKEN, "".join(r.getMessage() for r in logs.records))

    def test_an_offer_that_is_not_what_was_expected_does_not_cost_the_others(self):
        """They are paid for: the ones that can be understood are kept, and the search counts as done."""
        self.apify.plan("Product Designer", [
            item(4000000001, "Product Designer"),
            {"id": "4000000002", "title": "Product Designer", "description": 5},
            "not an offer", None, ["4000000003"],
            {"id": "4000000004", "title": "Product Designer", "companyName": {"name": "Acme"}, "location": ["Lisbon"],
             "postedDate": 20260310, "postedTimeAgo": 2, "descriptionHtml": None, "salary": 5},
            item(4000000005, "Product Designer", "Globex")])
        logger = logging.getLogger("listlark.sources.linkedin")
        logger.setLevel(logging.WARNING)
        with self.assertLogs(logger, "WARNING") as logs:
            candidates, summary, _ = self.search(["Product Designer"])
        stored = self.state()
        self.assertIn("4000000001", stored["offers"])
        self.assertIn("4000000005", stored["offers"])
        self.assertEqual(summary["new"], len(stored["offers"]))
        self.assertEqual(summary["incomplete"], False)
        self.assertEqual(stored["searches"], {'"Product Designer"': NOW_ISO})       # not paid for again next time
        self.assertEqual(self.progress, [(0, 1), (1, 1)])
        left_out = 7 - len(stored["offers"])
        self.assertGreaterEqual(left_out, 3)
        self.assertEqual(logs.output, [f"WARNING:listlark.sources.linkedin:LinkedIn: {left_out} of the offers found "
                                       "could not be understood and were left out"])
        # What was kept can be loaded again: every record has the shape the readers count on
        self.assertEqual(linkedin._load(self.path)["offers"], stored["offers"])

    def test_an_answer_that_is_not_a_list_counts_as_an_unfinished_search(self):
        for answer in ({"error": "something"}, "text", 7, None):
            self.apify = self.patch("listlark.sources.apify.call", FakeApify())
            self.apify.plan("Product Designer")
            self.apify.searches[linkedin.query("Product Designer")]["items"] = answer
            self.path.unlink(missing_ok=True)
            self.progress.clear()
            _, summary, _ = self.search(["Product Designer"])
            self.assertEqual(summary, {"new": 0, "offers": 0, "incomplete": True, "error": None}, answer)
            self.assertEqual(self.state()["searches"], {}, answer)
            self.assertEqual(self.progress, [(0, 1), (1, 1)], answer)

    def test_what_was_found_is_saved_before_anything_else_can_go_wrong(self):
        """The offers are paid for: if what comes after the searches fails, they are not paid for again."""
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
        with mock.patch.object(linkedin, "_fill_logos", side_effect=RuntimeError("after the searches")):
            with self.assertRaises(RuntimeError):
                self.search(["Product Designer"])
        self.assertEqual(sorted(self.state()["offers"]), ["4000000001"])
        self.assertEqual(self.state()["searches"], {'"Product Designer"': NOW_ISO})
        self.apify.calls.clear()
        candidates, summary, _ = self.search(["Product Designer"])
        self.assertEqual(self.apify.inputs(), [])           # nothing is asked again
        self.assertEqual((len(candidates), summary["new"]), (1, 0))

    def test_while_apify_is_busy_with_other_runs_the_search_waits(self):
        clock = self.patch("listlark.sources.linkedin.time", FakeTime())
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")], start=[
            ApifyError("apify_error", detail="You have reached the maximum number of concurrent Actor runs (5)"),
            ApifyError("apify_no_credit", detail="By launching this job you will exceed the memory limit of 8192MB")])
        _, summary, _ = self.search(["Product Designer"])
        self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": False, "error": None})
        self.assertEqual(clock.sleeps, [15, 15])
        self.assertEqual([re.search(r"timeout=(\d+)", p)[1] for p in self.apify.paths("POST")], ["840", "825", "810"])

    def test_waiting_for_apify_ends_when_there_is_hardly_any_time_left(self):
        clock = self.patch("listlark.sources.linkedin.time", FakeTime())
        busy = [ApifyError("apify_error", detail="Too many runs in parallel") for _ in range(100)]
        self.apify.plan("Product Designer", start=busy).plan("Writer", [item(4000000001, "Writer")])
        candidates, summary, _ = self.search(["Product Designer", "Writer"])
        self.assertEqual(clock.sleeps, [15] * 50)            # 840 seconds, less the last 90
        self.assertEqual(candidates, [])
        self.assertEqual(summary, {"new": 0, "offers": 0, "incomplete": True, "error": None})
        self.assertEqual([i["keywords"] for i in self.apify.inputs()], ['"Product Designer"'] * 50)

    def test_a_refused_token_stops_the_search_under_way_and_keeps_what_it_found(self):
        self.patch("listlark.sources.linkedin.PARALLEL", 2)
        for refuses_to_stop in (False, True):
            self.path.unlink(missing_ok=True)
            apify, under_way, refused = FakeApify(), threading.Event(), threading.Event()
            apify.plan("Product Designer", [item(4000000001, "Product Designer")], status="RUNNING")
            apify.plan("Writer", start=[ApifyError("apify_token_invalid")])

            def call(method, path, token, body=None, attempts=3):
                if body and "Writer" in body.get("keywords", ""):
                    under_way.wait(5)
                elif "waitForFinish" in path:
                    under_way.set()
                    refused.wait(5)
                answer = apify(method, path, token, body, attempts)
                if path.endswith("/abort") and refuses_to_stop:
                    raise ApifyError("apify_unreachable")
                return answer

            self.patch("listlark.sources.apify.call", call)
            candidates, summary, _ = linkedin.search(["Product Designer", "Writer"], TOKEN, self.path,
                                                     lambda done, total: done and refused.set())
            self.assertEqual(apify.paths("POST")[-1], "/v2/actor-runs/run1/abort")
            self.assertEqual([c["ref"] for c in candidates], ["4000000001"], "it is already paid for")
            self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": True,
                                       "error": {"code": "apify_token_invalid", "params": {}}})
            self.assertEqual(self.state()["searches"], {})


class LogosTest(LinkedInCase):
    fetch_logos = True

    def test_the_logo_of_one_offer_of_each_company_is_asked_for(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer", "Acme"),
                                             item(4000000002, "Product Designer", "ACME"),
                                             item(4000000003, "Product Designer", "Globex"),
                                             item(4000000004, "Product Designer", "Initech"),
                                             item(4000000005, "Product Designer", "Umbrella")])
        self.apify.logos = [{"jobId": "4000000001", "companyLogoUrl": LOGO},
                            {"jobId": 4000000003, "companyLogoUrl": "https://example.com/tracking-pixel.png"},
                            {"jobId": "4000000004", "companyLogoUrl": None}]
        candidates, summary, records = self.search(["Product Designer"])
        self.assertEqual(self.apify.logo_requests(),
                         [{"jobIds": ["4000000001", "4000000003", "4000000004", "4000000005"]}])
        self.assertIn(f"/v2/acts/{linkedin.LOGO_ACTOR}/runs?timeout=180&maxTotalChargeUsd=0.05",
                      self.apify.paths("POST"))
        self.assertIn("/v2/datasets/set-logos/items?clean=true&format=json&fields=jobId,companyLogoUrl",
                      self.apify.paths("GET"))
        offers = self.state()["offers"]
        self.assertEqual(offers["4000000001"]["logo"], LOGO)
        self.assertEqual(offers["4000000002"]["logo"], LOGO)             # the same company, written another way
        self.assertEqual(offers["4000000003"]["logo"], "")               # only LinkedIn's own images are taken
        self.assertEqual(offers["4000000004"]["logo"], "")               # asked for, and it has none
        self.assertNotIn("logo", offers["4000000005"])                   # it did not come back: asked again next time
        self.assertEqual([c["public"].get("logo") for c in candidates], [LOGO, LOGO, "", "", None])
        self.assertEqual(records["linkedin:4000000002"]["logo"], LOGO)
        self.assertEqual(summary, {"new": 5, "offers": 5, "incomplete": False, "error": None})

    def test_a_logo_already_known_is_reused_without_asking(self):
        self.write_state(searches={'"Product Designer"': ago(minutes=5)},
                         offers={"4000000001": record("Product Designer", "Acmé", logo=LOGO),
                                 "4000000002": record("Product Designer", "acme"),
                                 "4000000003": record("Product Designer", "Globex", logo="")})
        self.search(["Product Designer"])
        self.assertEqual(self.apify.calls, [])
        self.assertEqual(self.state()["offers"]["4000000002"]["logo"], LOGO)     # written: something has changed
        self.assertEqual(self.state()["offers"]["4000000003"]["logo"], "")

    def test_logos_still_missing_are_asked_for_even_when_no_role_is_searched(self):
        self.write_state(searches={'"Product Designer"': ago(minutes=5)},
                         offers={"4000000001": record("Product Designer", "Acme")})
        self.apify.logos = [{"jobId": "4000000001", "companyLogoUrl": LOGO}]
        candidates, _, _ = self.search(["Product Designer"])
        self.assertEqual(self.apify.logo_requests(), [{"jobIds": ["4000000001"]}])
        self.assertEqual(self.apify.inputs(), [])
        self.assertEqual(candidates[0]["public"]["logo"], LOGO)
        self.assertEqual(self.state()["offers"]["4000000001"]["logo"], LOGO)

    def test_logos_can_be_switched_off(self):
        self.configure(sources={"linkedin_apify": {"fetch_logos": False}})
        self.write_state(offers={"4000000009": record("Product Designer", "Globex", logo=LOGO)})
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer", "Acme"),
                                             item(4000000002, "Product Designer", "Globex")])
        self.search(["Product Designer"])
        self.assertEqual(self.apify.logo_requests(), [])
        self.assertNotIn("logo", self.state()["offers"]["4000000001"])
        self.assertEqual(self.state()["offers"]["4000000002"]["logo"], LOGO)     # known ones are still reused

    def test_logos_are_only_fetched_when_the_setting_is_really_on(self):
        for value in ("false", "no", 1, "true", None, [True]):
            self.configure(sources={"linkedin_apify": {"fetch_logos": value}})
            self.apify = self.patch("listlark.sources.apify.call", FakeApify())
            self.apify.plan("Product Designer", [item(4000000001, "Product Designer", "Acme")])
            self.path.unlink(missing_ok=True)
            self.search(["Product Designer"])
            self.assertEqual(self.apify.logo_requests(), [], repr(value))

    def test_whatever_goes_wrong_with_the_logos_stops_nothing(self):
        """Without a logo the page shows the initial. The offers found, which are paid for, are kept."""
        odd_answers = ([5, None, "text"], {"error": "no"}, 7, None)
        failures = (http.client.IncompleteRead(b"["), RuntimeError("unexpected"), OSError("cut"))
        cases = [("logos", answer) for answer in odd_answers] + [("logos_read", f) for f in failures] \
            + [("logos", f) for f in failures]
        logger = logging.getLogger("listlark.sources.linkedin")
        for where, what in cases:
            self.apify = self.patch("listlark.sources.apify.call", FakeApify())
            self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
            setattr(self.apify, where, what)
            self.path.unlink(missing_ok=True)
            logger.setLevel(logging.WARNING)
            with self.assertLogs(logger, "WARNING") as logs:
                candidates, summary, _ = self.search(["Product Designer"])
            self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": False, "error": None}, repr(what))
            self.assertEqual(len(self.apify.logo_requests()), 1, repr(what))
            self.assertNotIn("logo", self.state()["offers"]["4000000001"], repr(what))
            self.assertEqual(self.state()["searches"], {'"Product Designer"': NOW_ISO}, repr(what))
            self.assertEqual(len(logs.output), 1, repr(what))
            self.assertIn("LinkedIn logos: could not be read (", logs.output[0])
            self.assertNotIn(TOKEN, logs.output[0])

    def test_a_refusal_of_the_logos_is_logged_by_its_code_not_by_what_apify_says(self):
        self.apify = self.patch("listlark.sources.apify.call", FakeApify())
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
        self.apify.logos = ApifyError("apify_error", detail="Something Apify says about Product Designer searches")
        logger = logging.getLogger("listlark.sources.linkedin")
        logger.setLevel(logging.WARNING)
        with self.assertLogs(logger, "WARNING") as logs:
            _, summary, _ = self.search(["Product Designer"])
        self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": False, "error": None})
        self.assertEqual(logs.output, ["WARNING:listlark.sources.linkedin:LinkedIn logos: could not be asked for "
                                       "(apify_error)"])

    def test_the_state_is_written_again_only_if_the_logos_changed_it(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
        self.apify.logos = [{"jobId": "4000000001", "companyLogoUrl": LOGO}]
        with mock.patch.object(linkedin.jsonstore, "write", wraps=linkedin.jsonstore.write) as write:
            self.search(["Product Designer"])
        self.assertEqual(write.call_count, 2)               # after the searches, and after the logos
        self.assertEqual(self.state()["offers"]["4000000001"]["logo"], LOGO)
        self.apify.logos = []
        with mock.patch.object(linkedin.jsonstore, "write", wraps=linkedin.jsonstore.write) as write:
            self.search(["Product Designer"])               # searched a moment ago, and no logo is missing
        self.assertEqual(write.call_count, 0)

    def test_a_failure_asking_for_logos_stops_nothing(self):
        self.apify.plan("Product Designer", [item(4000000001, "Product Designer")])
        self.apify.logos = ApifyError("apify_error", detail="Actor was not found")
        candidates, summary, _ = self.search(["Product Designer"])
        self.assertEqual(summary, {"new": 1, "offers": 1, "incomplete": False, "error": None})
        self.assertNotIn("logo", candidates[0]["public"])
        self.assertNotIn("logo", self.state()["offers"]["4000000001"])

    def test_no_logos_are_asked_for_after_a_refused_token(self):
        self.apify.plan("Product Designer", start=[ApifyError("apify_token_invalid")])
        self.write_state(offers={"4000000001": record("Product Designer")})
        self.search(["Product Designer"])
        self.assertEqual(self.apify.logo_requests(), [])

    def test_at_most_so_many_companies_at_a_time(self):
        self.patch("listlark.sources.linkedin.MAX_LOGOS", 2)
        self.apify.plan("Product Designer",
                        [item(4000000001 + n, "Product Designer", f"Company {n}") for n in range(5)])
        self.search(["Product Designer"])
        self.assertEqual(self.apify.logo_requests(), [{"jobIds": ["4000000001", "4000000002"]}])


class DatesTest(LinkedInCase):
    """When the offers that only arrived in a mail alert were published: asked to the logo reader, once per offer."""

    def setUp(self):
        super().setUp()
        self.dates_path = paths.state_file(paths.LINKEDIN_DATES)

    def dates(self, numbers):
        return linkedin.dates(numbers, TOKEN, self.dates_path)

    def test_without_a_token_nobody_is_asked(self):
        self.apify.logos = [{"jobId": "4000000001", "postedDate": "2026-03-09"}]
        found = self.dates(["4000000001"])
        asked = len(self.apify.runs)
        self.assertEqual(linkedin.dates(["4000000001", "4000000002"], "", self.dates_path), found)
        self.assertEqual(len(self.apify.runs), asked)

    def test_each_offer_is_asked_for_once(self):
        self.apify.logos = [
            {"jobId": "4000000001", "postedDate": "2026-03-10T09:30:00.000Z", "postedTimeAgo": "1 hour ago"},
            {"jobId": 4000000002, "postedDate": "2026-03-09", "postedTimeAgo": "Reposted 3 hours ago"},
            {"jobId": "4000000003", "postedDate": None, "postedTimeAgo": "2 days ago"},
            {"jobId": "4000000004", "postedDate": None, "postedTimeAgo": None},       # it does not say
        ]
        found = self.dates(["4000000001", "4000000002", "4000000003", "4000000004", "4000000005", "not a number"])
        self.assertEqual(self.apify.logo_requests(),
                         [{"jobIds": ["4000000001", "4000000002", "4000000003", "4000000004", "4000000005"]}])
        self.assertIn(f"/v2/acts/{linkedin.LOGO_ACTOR}/runs?timeout=180&maxTotalChargeUsd=0.05",
                      self.apify.paths("POST"))
        self.assertIn("/v2/datasets/set-logos/items?clean=true&format=json&fields=jobId,postedDate,postedTimeAgo",
                      self.apify.paths("GET"))
        self.assertEqual(found, {
            "4000000001": here("2026-03-10T09:30:00+00:00"),
            "4000000002": {"date": "2026-03-09", "posted_at": ago(3)},      # the day it says, the time it was ago
            "4000000003": {"date": here(ago(48))["date"], "posted_at": ago(48)},
        })
        stored = json.loads(self.dates_path.read_text("utf-8"))
        self.assertEqual(stored["4000000004"], {"date": "", "posted_at": "", "asked_at": NOW_ISO})   # not again
        self.assertNotIn("4000000005", stored)          # it did not come back: asked for again next time
        # The second time only the one that did not come back is asked for
        self.apify.calls.clear()
        self.apify.logos = []
        self.assertEqual(self.dates(["4000000001", "4000000004", "4000000005"]),
                         {"4000000001": here("2026-03-10T09:30:00+00:00")})
        self.assertEqual(self.apify.logo_requests(), [{"jobIds": ["4000000005"]}])

    def test_nothing_is_asked_when_everything_is_known_and_old_answers_are_forgotten(self):
        self.dates_path.parent.mkdir(parents=True, exist_ok=True)
        self.dates_path.write_text(json.dumps({
            "4000000001": {"date": "2026-03-09", "posted_at": "", "asked_at": ago(hours=24 * 13)},
            "4000000002": {"date": "2026-02-20", "posted_at": "", "asked_at": ago(hours=24 * 15)},
            "4000000003": {"date": 5},
        }), "utf-8")
        self.assertEqual(self.dates(["4000000001"]), {"4000000001": {"date": "2026-03-09", "posted_at": ""}})
        self.assertEqual(self.apify.calls, [])
        self.assertEqual(list(json.loads(self.dates_path.read_text("utf-8"))), ["4000000001"])
        self.assertEqual(self.dates([]), {})
        self.assertEqual(self.apify.calls, [])

    def test_at_most_a_few_hundred_each_time(self):
        numbers = [str(4000000000 + n) for n in range(linkedin.MAX_DATES + 5)]
        self.dates(numbers)
        self.assertEqual(self.apify.logo_requests(), [{"jobIds": numbers[:linkedin.MAX_DATES]}])

    def test_whatever_goes_wrong_stops_nothing(self):
        """The offers keep what the mail says, and they are asked for again next time."""
        cases = [("logos", answer) for answer in ([5, None, "text"], {"error": "no"}, 7, None)] \
            + [("logos", ApifyError("apify_no_credit", detail="error 402")), ("logos_read", OSError("cut")),
               ("logos", RuntimeError("unexpected"))]
        logger = logging.getLogger("listlark.sources.linkedin")
        for where, what in cases:
            self.apify = self.patch("listlark.sources.apify.call", FakeApify())
            setattr(self.apify, where, what)
            self.dates_path.unlink(missing_ok=True)
            logger.setLevel(logging.WARNING)
            with self.assertLogs(logger, "INFO") as logs:
                self.assertEqual(self.dates(["4000000001"]), {}, repr(what))
            self.assertFalse(self.dates_path.exists(), repr(what))
            self.assertNotIn(TOKEN, " ".join(logs.output))


if __name__ == "__main__":
    unittest.main()
