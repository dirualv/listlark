import logging
import unittest
from unittest import mock

from listlark import config
from listlark.errors import ApifyError
from listlark.sources import google

from .support import DataDirCase, at, freeze_time

TOKEN = "apify_api_InventedTokenForTests0001"
SITES = ["jobs.example.com", "boards.example.org/jobs"]
START = f"/v2/acts/{google.ACTOR}/runs?timeout=900&maxTotalChargeUsd=0.5"
ITEMS = "/v2/datasets/set1/items?clean=true&format=json"


def page(term, number, *results):
    return {"searchQuery": {"term": term, "page": number},
            "organicResults": [{"title": title, "url": url} for title, url in results]}


class FakeApify:
    """Replays a scripted Apify: the run that is started, what each look at it says, and the pages of its dataset."""

    def __init__(self, started, looks=(), counts=(), pages=()):
        self.started, self.looks, self.counts, self.pages = started, list(looks), list(counts), pages
        self.calls = []

    def __call__(self, method, path, token, body=None, attempts=3):
        self.calls.append((method, path, body))
        assert token == TOKEN
        step = self._answer(method, path)
        if isinstance(step, Exception):
            raise step
        return step

    def _answer(self, method, path):
        if method == "POST":
            return self.started
        if path.startswith("/v2/actor-runs/"):
            return self.looks.pop(0)
        if path.endswith("/items?clean=true&format=json"):
            return self.pages
        return {"itemCount": self.counts.pop(0)} if self.counts else {}

    def paths(self):
        return [(method, path) for method, path, _ in self.calls]


class GoogleCase(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, at(2026, 3, 10, 9, 30))
        logger = logging.getLogger("listlark.sources.google")
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.CRITICAL)                # what the searches report is not what these tests look at
        self.configure(search={"max_age_hours": 24},
                       sources={"google_apify": {"sites": SITES, "location_terms": "(lisbon OR portugal OR remote)",
                                                 "country_code": "pt", "language_code": "en", "pages": 2}})

    def use(self, fake):
        patcher = mock.patch("listlark.sources.apify.call", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def run_search(self, roles, fake):
        self.use(fake)
        progress = []
        return google.search(roles, TOKEN, lambda pages, maximum: progress.append((pages, maximum))), progress


class QueriesTest(GoogleCase):
    def test_role_places_sites_and_date(self):
        self.assertEqual(google.queries(["Ward Manager", "Head of Data"]), {
            '"ward manager" (lisbon OR portugal OR remote) (site:jobs.example.com OR site:boards.example.org/jobs)'
            ' after:2026-03-08': "Ward Manager",
            '"head of data" (lisbon OR portugal OR remote) (site:jobs.example.com OR site:boards.example.org/jobs)'
            ' after:2026-03-08': "Head of Data"})

    def test_the_date_is_one_day_before_the_day_the_cutoff_falls_on(self):
        self.configure(search={"max_age_hours": 72})
        self.assertTrue(next(iter(google.queries(["Designer"]))).endswith(" after:2026-03-06"))
        self.configure(search={"max_age_hours": 9})       # 00:30 of the same day
        self.assertTrue(next(iter(google.queries(["Designer"]))).endswith(" after:2026-03-09"))
        self.configure(search={"max_age_hours": 10})      # 23:30 of the day before
        self.assertTrue(next(iter(google.queries(["Designer"]))).endswith(" after:2026-03-08"))

    def test_without_location_words(self):
        self.configure(sources={"google_apify": {"location_terms": ""}})
        self.assertEqual(list(google.queries(["Designer"])),
                         ['"designer" (site:jobs.example.com OR site:boards.example.org/jobs) after:2026-03-08'])
        self.configure(sources={"google_apify": {"location_terms": "   "}})
        self.assertEqual(list(google.queries(["Designer"])),
                         ['"designer" (site:jobs.example.com OR site:boards.example.org/jobs) after:2026-03-08'])

    def test_without_sites(self):
        self.configure(sources={"google_apify": {"sites": []}})
        self.assertEqual(list(google.queries(["Designer"])),
                         ['"designer" (lisbon OR portugal OR remote) after:2026-03-08'])

    def test_sites_that_are_not_a_list_of_texts_count_as_none(self):
        """A text is not read letter by letter, and nothing else makes the search fail."""
        for odd in ("jobs.example.com", 5, None, {"jobs.example.com": True}, True):
            self.configure(sources={"google_apify": {"sites": odd}})
            self.assertEqual(list(google.queries(["Designer"])),
                             ['"designer" (lisbon OR portugal OR remote) after:2026-03-08'], repr(odd))
        self.configure(sources={"google_apify": {"sites": ["jobs.example.com", 7, "", None, "  ", ["x"],
                                                           "boards.example.org/jobs"]}})
        self.assertEqual(list(google.queries(["Designer"])), [
            '"designer" (lisbon OR portugal OR remote) (site:jobs.example.com OR site:boards.example.org/jobs)'
            ' after:2026-03-08'])

    def test_the_default_sites_are_the_ones_listlark_can_read(self):
        config.update({"sources": {"google_apify": {"sites": config.GOOGLE_SITES, "location_terms": ""}}})
        text = next(iter(google.queries(["Designer"])))
        self.assertEqual(text.count("site:"), len(config.GOOGLE_SITES))
        self.assertIn("(site:jobs.ashbyhq.com OR site:boards.greenhouse.io OR ", text)

    def test_settings_are_read_at_call_time(self):
        before = list(google.queries(["Designer"]))
        self.configure(sources={"google_apify": {"location_terms": "(porto)"}})
        self.assertNotEqual(list(google.queries(["Designer"])), before)
        self.assertIn(" (porto) ", list(google.queries(["Designer"]))[0])

    def test_a_role_is_searched_by_its_own_name_only(self):
        """As the page says beside the other names of a role (`ai.searches.note`)."""
        before = google.queries(["Ward Manager"])
        self.configure(search={"role_synonyms": {"ward manager": ["Head Nurse", "Nurse Manager"]}})
        self.assertEqual(google.queries(["Ward Manager"]), before)

    def test_no_roles_no_queries(self):
        self.assertEqual(google.queries([]), {})

    def test_two_roles_that_only_differ_in_case_are_one_search(self):
        self.assertEqual(list(google.queries(["HR Lead", "hr lead"]).values()), ["hr lead"])


class ResultsTest(GoogleCase):
    def test_results_in_the_order_of_google_page_by_page(self):
        by_text = google.queries(["Designer", "Writer"])
        designer, writer = by_text
        pages = [page(writer, 2, ("W3", "https://jobs.example.com/w3")),
                 page(designer, 1, ("D1", "https://jobs.example.com/d1"), ("D2", "https://jobs.example.com/d2")),
                 page(writer, 1, ("W1", "https://jobs.example.com/w1")),
                 page(designer, 2, ("D3", "https://jobs.example.com/d3"))]
        self.assertEqual(google._results(pages, by_text), [
            {"role": "Designer", "title": "D1", "url": "https://jobs.example.com/d1"},
            {"role": "Designer", "title": "D2", "url": "https://jobs.example.com/d2"},
            {"role": "Writer", "title": "W1", "url": "https://jobs.example.com/w1"},
            {"role": "Writer", "title": "W3", "url": "https://jobs.example.com/w3"},
            {"role": "Designer", "title": "D3", "url": "https://jobs.example.com/d3"}])

    def test_a_page_without_number_counts_as_the_first(self):
        by_text = google.queries(["Designer"])
        term = next(iter(by_text))
        pages = [page(term, 2, ("second", "https://jobs.example.com/2")),
                 {"searchQuery": {"term": term},
                  "organicResults": [{"title": "first", "url": "https://jobs.example.com/1"}]}]
        self.assertEqual([r["title"] for r in google._results(pages, by_text)], ["first", "second"])

    def test_a_search_google_has_rewritten_is_recognised_by_the_role_in_quotes(self):
        by_text = google.queries(["Ward Manager", "Designer"])
        pages = [page('"WARD MANAGER" (lisbon) site:jobs.example.com', 1, ("A", "https://jobs.example.com/a")),
                 page("ward manager without quotes", 1, ("B", "https://jobs.example.com/b")),
                 page('"painter" somewhere', 1, ("C", "https://jobs.example.com/c"))]
        self.assertEqual(google._results(pages, by_text),
                         [{"role": "Ward Manager", "title": "A", "url": "https://jobs.example.com/a"}])

    def test_results_without_address_are_left_out_and_a_missing_title_is_empty(self):
        by_text = google.queries(["Designer"])
        term = next(iter(by_text))
        pages = [{"searchQuery": {"term": term, "page": 1},
                  "organicResults": [{"title": "no address"}, {"title": "empty", "url": ""},
                                     {"title": None, "url": "https://jobs.example.com/x"},
                                     {"url": "https://jobs.example.com/y"}]},
                 {"searchQuery": {"term": term, "page": 2}, "organicResults": None},
                 {"searchQuery": None, "organicResults": [{"title": "lost", "url": "https://jobs.example.com/z"}]},
                 {}]
        self.assertEqual(google._results(pages, by_text), [
            {"role": "Designer", "title": "", "url": "https://jobs.example.com/x"},
            {"role": "Designer", "title": "", "url": "https://jobs.example.com/y"}])

    def test_no_pages(self):
        self.assertEqual(google._results([], google.queries(["Designer"])), [])


class SearchTest(GoogleCase):
    def test_a_search_that_ends_well(self):
        by_text = google.queries(["Designer", "Writer"])
        designer, writer = by_text
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "READY"},
                         looks=[{"status": "RUNNING"}, {"status": "RUNNING"}, {"status": "SUCCEEDED"}],
                         counts=[0, 2, 4],
                         pages=[page(writer, 1, ("W1", "https://jobs.example.com/w1")),
                                page(designer, 1, ("D1", "https://jobs.example.com/d1"))])
        (results, incomplete), progress = self.run_search(["Designer", "Writer"], fake)
        self.assertEqual(results, [{"role": "Writer", "title": "W1", "url": "https://jobs.example.com/w1"},
                                   {"role": "Designer", "title": "D1", "url": "https://jobs.example.com/d1"}])
        self.assertIs(incomplete, False)
        self.assertEqual(progress, [(0, 4), (0, 4), (2, 4), (4, 4)])
        self.assertEqual(fake.paths(), [("POST", START)]
                         + [("GET", "/v2/actor-runs/run1?waitForFinish=4"), ("GET", "/v2/datasets/set1")] * 3
                         + [("GET", ITEMS)])
        self.assertEqual(fake.calls[0][2], {"queries": f"{designer}\n{writer}", "maxPagesPerQuery": 2,
                                            "countryCode": "pt", "languageCode": "en",
                                            "saveHtmlToKeyValueStore": False})
        self.assertEqual(list(fake.calls[0][2]), ["queries", "maxPagesPerQuery", "countryCode", "languageCode",
                                                  "saveHtmlToKeyValueStore"])

    def test_country_and_language_are_only_sent_when_configured(self):
        self.configure(sources={"google_apify": {"country_code": "", "language_code": ""}})
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "SUCCEEDED"})
        self.run_search(["Designer"], fake)
        self.assertEqual(sorted(fake.calls[0][2]), ["maxPagesPerQuery", "queries", "saveHtmlToKeyValueStore"])

        self.configure(sources={"google_apify": {"language_code": "en"}})
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "SUCCEEDED"})
        self.run_search(["Designer"], fake)
        self.assertEqual(fake.calls[0][2]["languageCode"], "en")
        self.assertNotIn("countryCode", fake.calls[0][2])

    def test_pages_per_search_come_from_the_settings(self):
        self.configure(sources={"google_apify": {"pages": 3}})
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "SUCCEEDED"})
        _, progress = self.run_search(["Designer", "Writer"], fake)
        self.assertEqual(fake.calls[0][2]["maxPagesPerQuery"], 3)
        self.assertEqual(progress, [(0, 6)])

    def test_a_number_of_pages_that_makes_no_sense_falls_back_to_the_default(self):
        for wrong in (0, -1, "many", None, True, 2.5):
            self.configure(sources={"google_apify": {"pages": wrong}})
            fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "SUCCEEDED"})
            _, progress = self.run_search(["Designer"], fake)
            self.assertEqual(fake.calls[0][2]["maxPagesPerQuery"], 2, wrong)
            self.assertEqual(progress, [(0, 2)], wrong)

    def test_a_run_that_was_already_over_is_not_looked_at_again(self):
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "SUCCEEDED"})
        (results, incomplete), progress = self.run_search(["Designer"], fake)
        self.assertEqual((results, incomplete), ([], False))
        self.assertEqual(fake.paths(), [("POST", START), ("GET", ITEMS)])

    def test_a_search_cut_short_keeps_the_part_there_is(self):
        term = next(iter(google.queries(["Designer"])))
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "RUNNING"},
                         looks=[{"status": "TIMING-OUT"}, {"status": "TIMED-OUT", "statusMessage": "Timed out"}],
                         counts=[1, None], pages=[page(term, 1, ("D1", "https://jobs.example.com/d1"))])
        (results, incomplete), progress = self.run_search(["Designer"], fake)
        self.assertEqual([r["title"] for r in results], ["D1"])
        self.assertIs(incomplete, True)
        self.assertEqual(progress, [(0, 2), (1, 2), (0, 2)])

    def test_a_search_that_fails_with_nothing_found_is_an_error(self):
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "RUNNING"},
                         looks=[{"status": "FAILED", "statusMessage": "The actor ran out of memory"}])
        self.use(fake)
        with self.assertRaises(ApifyError) as caught:
            google.search(["Designer"], TOKEN)
        self.assertEqual(caught.exception.as_dict(), {"code": "google_search_failed",
                                                      "params": {"detail": "The actor ran out of memory"}})
        self.assertFalse(caught.exception.key_problem)
        self.assertFalse(caught.exception.stops_everything)

    def test_without_a_message_the_error_names_the_status(self):
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "ABORTED"})
        self.use(fake)
        with self.assertRaises(ApifyError) as caught:
            google.search(["Designer"], TOKEN)
        self.assertEqual(caught.exception.params, {"detail": "ABORTED"})

    def test_apify_is_not_waited_for_longer_than_its_time(self):
        clock = mock.Mock()
        clock.monotonic.side_effect = [0, 10, 500, google.MAX_SECONDS + 61]
        term = next(iter(google.queries(["Designer"])))
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "RUNNING"},
                         looks=[{"status": "RUNNING"}] * 5,
                         pages=[page(term, 1, ("D1", "https://jobs.example.com/d1"))])
        with mock.patch("listlark.sources.google.time", clock):
            (results, incomplete), _ = self.run_search(["Designer"], fake)
        self.assertEqual(len(results), 1)
        self.assertIs(incomplete, True)
        self.assertEqual(sum(1 for _, path in fake.paths() if path.startswith("/v2/actor-runs/")), 2)

    def test_apify_errors_pass_through(self):
        for where, error in (("start", ApifyError("apify_token_invalid")),
                             ("start", ApifyError("apify_no_credit", detail="error 402")),
                             ("look", ApifyError("apify_unreachable")),
                             ("pages", ApifyError("apify_error", detail="500"))):
            started = {"id": "run1", "defaultDatasetId": "set1", "status": "RUNNING"}
            fake = FakeApify(error if where == "start" else started,
                             looks=[error if where == "look" else {"status": "SUCCEEDED"}],
                             pages=error if where == "pages" else [])
            self.use(fake)
            with self.assertRaises(ApifyError) as caught:
                google.search(["Designer"], TOKEN)
            self.assertIs(caught.exception, error)

    def test_starting_the_search_is_the_only_request_that_spends(self):
        fake = FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "RUNNING"},
                         looks=[{"status": "SUCCEEDED"}])
        self.run_search(["Designer"], fake)
        self.assertEqual([path for method, path in fake.paths() if method == "POST"], [START])
        self.assertIn(f"timeout={google.MAX_SECONDS}", START)
        self.assertIn(f"maxTotalChargeUsd={google.MAX_SPEND}", START)

    def test_the_progress_function_is_optional(self):
        self.use(FakeApify({"id": "run1", "defaultDatasetId": "set1", "status": "SUCCEEDED"}))
        self.assertEqual(google.search(["Designer"], TOKEN), ([], False))


if __name__ == "__main__":
    unittest.main()
