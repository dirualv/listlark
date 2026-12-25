"""The neutral API (`/api/v1`): its routes one by one, the shape of its answers and the data the page starts with.

Each route is found in the route table and called with a request, as the server does; the tests at the end go
through the server itself, over HTTP. Whatever would leave the computer (job sites, Apify, the mailbox, the AI
engine) is replaced. Every person, company, salary and address here is invented.
"""

import ast
import hashlib
import http.client
import json
import logging
import re
import tempfile
import threading
from pathlib import Path
from unittest import mock

from listlark import __version__, config, extensions, jsonstore, paths, sources, store, sync
from listlark.errors import AIError, ApifyError, MailError, OfferClosed, ReadError, ListlarkError
from listlark.offers import readers
from listlark.ai import codes as ai_codes
from listlark.ai import language
from listlark.schedule import notify
from listlark.scoring import assess, runner
from listlark.scoring import store as assessments
from listlark.server import (api_ai_v1, api_replies_v1, api_schedule_v1, api_service_v1, api_settings_v1, api_v1, app,
                             handler, payloads_v1)
from listlark.sources import boards, email_alerts

from .support import SAMPLE_LOCATION, DataDirCase, at, error, freeze_time, unreadable

NOW = at(2026, 3, 10, 9, 30)
STARTED = "2026-03-10T09:30:00+01:00"
TOKEN = "apify_api_InventedTokenForTests0001"
ACCOUNT = "alerts@example.com"
PASSWORD = "abcdefghijklmnop"
UUID_A = "11111111-2222-3333-4444-555555555555"
UUID_B = "66666666-7777-8888-9999-000000000000"
UUID_C = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
POSTING = "https://jobs.example.com/careers/42"
PUBLIC_ADDRESS = [(2, 1, 6, "", ("93.184.216.34", 0))]
EVIL = "https://evil.example"

IDLE = {"state": "idle", "started_at": None, "progress": None, "error": None, "needs_apify_token": False}
NOT_SCORING = {"state": "idle", "phase": None, "done": 0, "total": 0, "failures": 0, "error": None, "reason": None,
               "automatic": False, "needs_confirmation": False, "again": None, "batch": None}
NO_RESULTS = {"fit": {}, "reputation": {}, "criteria": {}, "salary": {}}
NO_SYNC_YET = {"updated_at": None, "roles": [], "synonyms": {}, "max_age_hours": None, "sources": [],
               "skipped_sources": {}, "incomplete": False, "closed_count": 0, "too_old_count": 0, "unread_boards": 0,
               "google_error": None, "boards_error": None, "email": None, "linkedin": None, "apify_credit": None, "offers": []}
OFFER_KEYS = ["id", "url", "site", "title", "company", "work_mode", "locations", "locations_more", "salary",
              "logo_url", "posted_date", "posted_at", "location_fit", "location_reason", "is_english", "roles",
              "role_match", "is_new", "also_at"]
# How the made-up profile of the tests calls its places, and what the page gets when the settings do not say
LABELS = {"home": "Portugal", "region": "Europa", "cities_neg": "Lisboa ni Oporto"}
NO_LABELS = {"home": None, "region": None, "cities_neg": None}
NOTHING_READ = {"company": "", "title": "", "location": "", "work_mode": "", "salary": None, "logo": "", "source": "",
                "link": ""}
SALARY = {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": "YEAR"}
# The copy of an offer on another site, as a sync notes it down
COPY = {"id": "linkedin:4000000001", "site": "linkedin", "url": "https://www.linkedin.com/jobs/view/4000000001/"}

# Every code an answer of this API can carry as an error, by family: what the page needs a sentence for
# (tests/js/errors.test.js reads these lists, and checks that it has one)
READ_CODES = ["invalid_url", "host_not_found", "not_public", "offer_closed", "blocked", "rate_limited", "http_error",
              "connection_failed", "download_failed", "invalid_response", "no_offer_data"]
APIFY_CODES = ["apify_token_format", "apify_token_invalid", "apify_no_credit", "apify_error", "apify_unreachable",
               "apify_no_answer", "google_search_failed"]
MAIL_CODES = ["mail_account_format", "mail_password_format", "mail_web_login_required", "mail_login_failed",
              "mail_unreachable", "mail_host_format", "mail_oauth_only", "mail_bridge_only"]
# (the engines, the CV, the profile, the meters and their batches: `listlark.ai.codes`)
AI_CODES = ["ai_engine_missing", "ai_timeout", "ai_engine_failed_to_start", "ai_engine_too_old", "ai_no_session",
            "ai_limit", "ai_no_answer", "ai_search_failed", "ai_bad_answer", "ai_engine_not_chosen", "ai_engine_unknown", "ai_cli_missing", "ai_cli_failed_to_start",
            "ai_missing_package", "ai_no_key", "ai_key_invalid", "ai_permission_denied", "ai_not_signed_in",
            "ai_model_not_found", "ai_rate_limited", "ai_quota_exceeded", "ai_unreachable", "ai_http_error",
            "ai_refusal", "ai_answer_cut", "ai_base_url_missing", "ai_base_url_invalid",
            "ai_base_url_not_allowed", "ai_no_web_search", "ai_reputation_not_allowed", "ai_salary_not_allowed",
            "ai_not_enabled",
            "ai_already_running", "ai_confirmation_required", "ai_estimate_changed", "ai_budget_reached",
            "ai_cap_too_low", "cv_missing", "file_too_large", "cv_type_unsupported", "cv_empty", "cv_unreadable", "cv_text_needed",
            "cv_text_too_long", "profile_missing", "invalid_value", "criteria_too_many"]
OTHER_CODES = ["no_roles", "sync_already_running", "no_recent_offers", "no_sources", "apify_token_missing",
               "mail_account_missing", "location_profile_invalid", "config_unreadable", "file_unreadable", "missing_url",
               "reader_unexpected", "store_conflict", "bad_request", "forbidden", "not_found", "unexpected",
               "only_paid_sources", "notifications_unavailable", "replies_disabled", "replies_no_mailbox",
               "service_unavailable", "service_change_failed", "service_not_in_background"]
API_CODES = READ_CODES + APIFY_CODES + MAIL_CODES + AI_CODES + OTHER_CODES
# Codes that never reach the page: they stay inside a sync, or are for the command line (the route of the macOS job
# answers only that command)
INNER_CODES = ["wellfound_blocked", "logo_page_unreadable", "service_bad_port", "service_port_busy",
               "service_rejected", "service_not_responding", "schedule_rejected", "schedule_disabled",
               "schedule_already_running", "service_store_python", "service_no_pythonw"]
# The job sites an offer can be from
SITES = ["ashby", "greenhouse", "joppy", "lever", "linkedin", "personio", "recruitee", "rippling", "wellfound",
         "workable"]
REASON_CODES = ["title_other_region", "title_mentions_home_or_region", "check_remote_from_home", "remote_not_from_home",
                "description_mentions_home", "remote_region_unspecified", "check_city_in_home", "title_mentions_home",
                "not_in_target_cities", "remote_unspecified", "location_unspecified", "unreadable",
                "joppy_account_only"]

JOB_PAGE = ('<html><head><title>Staff Nurse - Acme Careers</title><script type="application/ld+json">' + json.dumps({
    "@context": "https://schema.org", "@type": "JobPosting", "title": "Staff Nurse",
    "hiringOrganization": {"@type": "Organization", "name": "Acme", "logo": "https://jobs.example.com/logo.png"},
    "jobLocation": {"@type": "Place", "address": {"addressLocality": "Lisbon", "addressCountry": "PT"}},
    "jobLocationType": "TELECOMMUTE",
    "baseSalary": {"@type": "MonetaryAmount", "currency": "EUR",
                   "value": {"minValue": 41000, "maxValue": 57000, "unitText": "YEAR"}},
}) + "</script></head><body></body></html>")


BAD_REQUEST = error("bad_request")


def version(text):
    """The version of a saved text: the first 16 hex digits of the SHA-256 of its bytes."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def saved(text):
    """What saving `text` answers."""
    return 200, {"ok": True, "version": version(text)}


def ask(method, path, body=None, routes=api_v1.routes):
    """What the route for `method path` answers to a request with this JSON body: (status, payload)."""
    function, params = handler.find_route(routes(), method, path)
    assert function, f"no route for {method} {path}"
    return answer_of(function, handler.Request(method, path, params, {}, {}, {} if body is None else body))


def answer_of(function, request):
    """What a route answers; an error it raises, as the server puts it."""
    try:
        return function(request)
    except ListlarkError as e:
        return handler.STATUS.get(e.code, 500), {"error": payloads_v1.error(e)}


def an_offer(ref=UUID_A, company="Acme", **changes):
    offer = {
        "id": f"ashby:{ref}", "url": f"https://jobs.ashbyhq.com/{company.lower()}/{ref}", "site": "ashby",
        "title": "Staff Nurse", "company": company, "work_mode": "remote", "locations": ["Lisbon", "Porto"],
        "salary": dict(SALARY), "logo_url": "", "posted_date": "2026-03-10", "posted_at": "", "location_fit": "yes",
        "location_reason": "", "is_english": True, "roles": ["Staff Nurse"], "role_match": True, "is_new": False,
        "also_at": [],
    }
    offer.update(changes)
    return offer


def last_sync(*offers, **more):
    return {"updated_at": STARTED, "roles": ["Staff Nurse"], "offers": list(offers), "closed_count": 1,
            "too_old_count": 2, "max_age_hours": 168, "incomplete": False, "google_error": None, "unread_boards": 0,
            "email": None, "linkedin": None, "apify_credit": None, "synonyms": {"Staff Nurse": []},
            "sources": ["boards"], "skipped_sources": {}, **more}


def fit_entry(**changes):
    """What the AI meters keep of an offer they have assessed (see `listlark.scoring.store`)."""
    return {"fit": {"skills": 80, "role": 70, "seniority": 60, "sector": 60, "missing": "", "summary": "Good match",
                    "pros": ["Ward experience"], "cons": [], **changes},
            "tentative": False, "language": "en", "profile": None, "assessed_at": STARTED, "engine": "claude_code",
            "model": "opus"}


def reputation_entry(**changes):
    """What they keep of a company."""
    return {"treatment": 80, "stability": 60, "pay": 70, "hiring": None, "enough": True, "why": "",
            "identified_as": "Acme, a hospital group", "summary": "Well regarded", "pros": ["Training"],
            "cons": ["Night shifts"], "sources": [dict(SOURCE)], "language": "en", "assessed_at": STARTED,
            "engine": "claude_code", "model": "opus", **changes}


def keep(offers=None, companies=None):
    """Leave these results as if the AI meters had said them: {offer id: entry} and {company key: entry}."""
    for path, entries in ((assessments.offers_file(), offers), (assessments.companies_file(), companies)):
        if entries is not None:
            jsonstore.write(path, entries)


# The same two assessments as the page gets them
SOURCE = {"title": "Acme reviews", "url": "https://reviews.example.org/acme"}
FIT = {"score": 70, "tentative": False, "sections": {"skills": 80, "role": 70, "seniority": 60, "sector": 60},
       "missing": "", "summary": "Good match", "pros": ["Ward experience"], "cons": [], "engine": "claude_code",
       "language": "en", "assessed_at": STARTED, "outdated": []}
REPUTATION = {"score": 67, "sections": {"treatment": 80, "stability": 60, "pay": 70, "hiring": None},
              "identified_as": "Acme, a hospital group", "summary": "Well regarded", "pros": ["Training"],
              "cons": ["Night shifts"], "sources": ["Acme reviews"], "source_links": [SOURCE], "ai_generated": True,
              "engine": "claude_code", "language": "en", "assessed_at": STARTED, "outdated": []}


class ApiCase(DataDirCase):
    """Nothing here may reach the network or start the AI engine, and what the tests leave in the modules that keep
    a status is put back."""

    BLOCKED = ("socket.create_connection", "urllib.request.urlopen", "imaplib.IMAP4_SSL", "subprocess.run",
               "listlark.http.opener.open")

    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        for target in self.BLOCKED:
            patcher = mock.patch(target, side_effect=AssertionError(f"a test tried to use {target}"))
            patcher.start()
            self.addCleanup(patcher.stop)
        root = logging.getLogger("listlark")
        self.addCleanup(root.setLevel, root.level)
        root.setLevel(logging.CRITICAL + 1)
        self.addCleanup(sync.status.update, dict(sync.status))
        self.addCleanup(runner.status.update, dict(runner.status))
        extensions.reset()
        self.addCleanup(extensions.reset)

    def write_last_sync(self, *offers, **more):
        jsonstore.write(paths.state_file(paths.OFFERS), last_sync(*offers, **more))


class RouteTableTest(ApiCase):
    def test_the_routes_the_page_calls(self):
        apart = (set(api_ai_v1.routes()) | set(api_settings_v1.routes()) | set(api_schedule_v1.routes())
                 | set(api_replies_v1.routes()) | set(api_service_v1.routes()))
        self.assertEqual(sorted(set(api_v1.routes()) - apart), sorted([
            ("GET", "/api/v1/sync"), ("POST", "/api/v1/sync"), ("GET", "/api/v1/offers"), ("GET", "/api/v1/sources"),
            ("GET", "/api/v1/scoring"), ("POST", "/api/v1/scoring"), ("POST", "/api/v1/apify-token"),
            ("POST", "/api/v1/mail-account"), ("POST", "/api/v1/read-posting"), ("GET", "/api/v1/store"),
            ("GET", "/api/v1/store/<key>"), ("PUT", "/api/v1/store/<key>"), ("DELETE", "/api/v1/store/<key>")]))
        self.assertEqual(sorted(api_ai_v1.routes()), sorted([
            ("GET", "/api/v1/ai/engine"), ("PUT", "/api/v1/ai/engine"), ("DELETE", "/api/v1/ai/engine/key"),
            ("POST", "/api/v1/ai/engine/test"), ("GET", "/api/v1/ai/usage"), ("GET", "/api/v1/cv"),
            ("PUT", "/api/v1/cv"), ("PUT", "/api/v1/cv/text"), ("DELETE", "/api/v1/cv"), ("GET", "/api/v1/profile"),
            ("POST", "/api/v1/profile/generate"), ("PUT", "/api/v1/profile"), ("DELETE", "/api/v1/profile"),
            ("POST", "/api/v1/searches/propose"), ("POST", "/api/v1/searches/accept"), ("GET", "/api/v1/meters"),
            ("PUT", "/api/v1/meters"), ("POST", "/api/v1/assessment/estimate"), ("POST", "/api/v1/assessment/start"),
            ("POST", "/api/v1/assessment/again"), ("POST", "/api/v1/assessment/stop")]))
        self.assertLessEqual(set(api_ai_v1.routes()), set(api_v1.routes()))
        self.assertEqual(sorted(api_settings_v1.routes()), sorted([
            ("GET", "/api/v1/settings"), ("PUT", "/api/v1/settings"), ("GET", "/api/v1/countries")]))
        self.assertLessEqual(set(api_settings_v1.routes()), set(api_v1.routes()))
        # `run` is the one the macOS job calls, never the page; `notice-test`, a button of the settings
        self.assertEqual(sorted(api_schedule_v1.routes()), [("POST", "/api/v1/schedule/notice-test"),
                                                            ("POST", "/api/v1/schedule/run")])
        self.assertLessEqual(set(api_schedule_v1.routes()), set(api_v1.routes()))
        # the last one is for `listlark service` and the downloaded program, never for the page
        self.assertEqual(list(api_service_v1.routes()), [
            ("GET", "/api/v1/service"), ("PUT", "/api/v1/service"), ("POST", "/api/v1/service/quit"),
            ("POST", "/api/v1/service/stop")])
        self.assertLessEqual(set(api_service_v1.routes()), set(api_v1.routes()))
        self.assertEqual(sorted(api_replies_v1.routes()), sorted([
            ("GET", "/api/v1/replies"), ("PUT", "/api/v1/replies"), ("POST", "/api/v1/replies/read"),
            ("POST", "/api/v1/replies/handled"), ("POST", "/api/v1/replies/mailbox"),
            ("DELETE", "/api/v1/replies/mailbox")]))
        self.assertLessEqual(set(api_replies_v1.routes()), set(api_v1.routes()))
        for route in api_v1.routes().values():
            self.assertTrue(callable(route))

    def test_all_of_them_are_under_the_address_whose_errors_are_codes(self):
        self.assertEqual(handler.API, "/api/v1")
        for _, path in api_v1.routes():
            self.assertTrue(path.startswith("/api/v1/"), path)
            self.assertRegex(path, r"^/api/v1/[a-z]+(?:-[a-z]+)*(?:/[a-z]+(?:-[a-z]+)*)*(?:/<key>)?$")

    def test_the_routes_asked_all_the_time_are_marked(self):
        polled = sorted(key for key, route in api_v1.routes().items() if getattr(route, "polling", False))
        self.assertEqual(polled, [("GET", "/api/v1/replies"), ("GET", "/api/v1/scoring"), ("GET", "/api/v1/store"),
                                  ("GET", "/api/v1/sync")])

    def test_only_saving_a_value_takes_a_bigger_body(self):
        bigger = {key: route.max_body for key, route in api_v1.routes().items() if hasattr(route, "max_body")}
        self.assertEqual(bigger, {("PUT", "/api/v1/store/<key>"): 6 * 1024 * 1024,
                                  # the CV: a file, then its pasted text and the profile, inside a JSON body
                                  ("PUT", "/api/v1/cv"): 10 * 1024 * 1024, ("PUT", "/api/v1/cv/text"): 300_000,
                                  ("PUT", "/api/v1/profile"): 200_000,
                                  # the settings page: the personal data and the excluded companies, whole lists
                                  ("PUT", "/api/v1/settings"): 1024 * 1024})
        self.assertEqual([key for key, route in api_v1.routes().items() if getattr(route, "raw_body", False)],
                         [("PUT", "/api/v1/cv")])
        self.assertGreater(api_v1.MAX_STORE_BODY, store.MAX_BYTES)

    def test_the_key_of_a_saved_value_comes_from_the_address(self):
        self.assertEqual(handler.find_route(api_v1.routes(), "PUT", "/api/v1/store/tracking-notes-v1"),
                         (api_v1.put_value, {"key": "tracking-notes-v1"}))
        self.assertEqual(handler.find_route(api_v1.routes(), "GET", "/api/v1/store/tracking-notes-v1"),
                         (api_v1.get_value, {"key": "tracking-notes-v1"}))
        self.assertEqual(handler.find_route(api_v1.routes(), "GET", "/api/v1/store"), (api_v1.store_versions, {}))
        for method, path in (("DELETE", "/api/v1/store"), ("PUT", "/api/v1/store"), ("GET", "/api/v1/anything-else"),
                             ("GET", "/api/v1"), ("GET", "/api/v1/"), ("GET", "/api/v2/sync"), ("PUT", "/api/v1/sync")):
            self.assertEqual(handler.find_route(api_v1.routes(), method, path), (None, None), (method, path))


class ErrorShapeTest(DataDirCase):
    """An error always goes out as its code and its details."""

    def test_errors_of_every_family(self):
        cases = ((ReadError("http_error", status=503), {"code": "http_error", "params": {"status": 503}}),
                 (ReadError("host_not_found", host="jobs.example.com"),
                  {"code": "host_not_found", "params": {"host": "jobs.example.com"}}),
                 (OfferClosed(), {"code": "offer_closed", "params": {}}),
                 (ApifyError("apify_no_credit", detail="limit reached"),
                  {"code": "apify_no_credit", "params": {"detail": "limit reached"}}),
                 (MailError("mail_login_failed"), {"code": "mail_login_failed", "params": {}}),
                 (AIError("limit", "ai_limit", detail="weekly limit"),
                  {"code": "ai_limit", "params": {"detail": "weekly limit"}}),
                 (ListlarkError("config_unreadable", file="config.json"),
                  {"code": "config_unreadable", "params": {"file": "config.json"}}),
                 (store.Conflict("what is there", "0123456789abcdef"), {"code": "store_conflict", "params": {}}))
        for raised, expected in cases:
            self.assertEqual(payloads_v1.error(raised), expected)
            self.assertEqual(payloads_v1.error(raised.as_dict()), expected, "and the same from its stored form")

    def test_the_stored_form_of_an_error(self):
        self.assertEqual(payloads_v1.error({"code": "apify_no_answer", "params": {}}),
                         {"code": "apify_no_answer", "params": {}})
        self.assertEqual(payloads_v1.error({"code": "ai_timeout"}), {"code": "ai_timeout", "params": {}})
        self.assertEqual(payloads_v1.error({"code": "ai_timeout", "params": None, "other": 1}),
                         {"code": "ai_timeout", "params": {}})
        self.assertEqual(payloads_v1.error({"code": "brand_new", "params": {"a": 1}}),
                         {"code": "brand_new", "params": {"a": 1}}, "a code nobody knows yet is passed on as it is")

    def test_no_error(self):
        for nothing in (None, "", "apify_error", {}, {"params": {"detail": "x"}}, {"code": ""}, {"code": None},
                        {"code": 7}, 0, False, [], ["apify_error"]):
            self.assertIsNone(payloads_v1.error(nothing), nothing)

    def test_anything_else_is_unexpected_and_says_so_without_the_folders_of_the_user(self):
        self.assertEqual(payloads_v1.error(ValueError("bad value")),
                         {"code": "unexpected", "params": {"detail": "bad value"}})
        self.assertEqual(payloads_v1.error(KeyError()), {"code": "unexpected", "params": {"detail": "KeyError"}})
        place = paths.data_dir() / "data" / "offers.json"
        said = payloads_v1.error(PermissionError(13, "Permission denied", str(place)))
        self.assertEqual(said["code"], "unexpected")
        self.assertTrue(said["params"]["detail"].startswith("[Errno 13] Permission denied: '<data>"), said)
        self.assertNotIn(str(paths.data_dir()), json.dumps(said))
        self.assertNotIn(str(Path.home()), json.dumps(payloads_v1.error(ValueError(f"cannot read {Path.home() / 'cv.pdf'}"))))

    def test_details_are_always_something_json_can_carry(self):
        odd = ListlarkError("odd", where=Path("a") / "b", count=3, share=0.5, flag=True, nothing=None, items=[1, 2])
        self.assertEqual(payloads_v1.error(odd), {"code": "odd", "params": {
            "where": str(Path("a") / "b"), "count": 3, "share": 0.5, "flag": True, "nothing": None, "items": "[1, 2]"}})
        self.assertEqual(json.loads(json.dumps(payloads_v1.error(odd))), payloads_v1.error(odd))
        self.assertEqual(payloads_v1.error({"code": "odd", "params": {7: {"a": 1}}}),
                         {"code": "odd", "params": {"7": "{'a': 1}"}})

    def test_what_json_cannot_carry_never_goes_out_as_a_number(self):
        """A file may hold an infinite or a "not a number": written as they are, the page could not read the answer."""
        odd = payloads_v1.error({"code": "odd", "params": {"a": float("nan"), "b": float("inf"), "c": 1.5}})
        self.assertEqual(odd, {"code": "odd", "params": {"a": "nan", "b": "inf", "c": 1.5}})
        self.assertIsNone(payloads_v1.salary({"min": float("nan"), "max": 57000.0}))
        shown = payloads_v1.offers_payload({"updated_at": STARTED, "max_age_hours": float("inf"),
                                            "apify_credit": {"used": float("nan"), "max": 5.0}})
        self.assertEqual((shown["max_age_hours"], shown["apify_credit"]), (None, None))
        self.assertIsNone(payloads_v1.fit({"nota": float("-inf")})["score"])
        for answer in (odd, shown):
            json.dumps(answer, allow_nan=False)

    def test_the_error_itself_is_not_changed(self):
        raised = ReadError("blocked", status=403)
        payloads_v1.error(raised)["params"]["status"] = 0
        self.assertEqual(raised.params, {"status": 403})


class SyncStatusTest(ApiCase):
    def test_idle(self):
        sync.status.update(state="idle", progress=None, started_at=None, error=None, needs_apify_token=False)
        status, payload = ask("GET", "/api/v1/sync")
        self.assertEqual((status, payload), (200, IDLE))
        self.assertEqual(list(payload), ["state", "started_at", "progress", "error", "needs_apify_token"])

    def test_syncing_with_progress(self):
        progress = {"phase": "reading", "google_pages": 4, "done": 30, "total": 120, "linkedin_done": 2,
                    "linkedin_total": 6, "percent": 93}
        sync.status.update(state="syncing", started_at=STARTED, error=None, needs_apify_token=False, progress=progress)
        self.assertEqual(ask("GET", "/api/v1/sync"), (200, {**IDLE, "state": "syncing", "started_at": STARTED,
                                                            "progress": progress}))
        sync.status.update(progress={"phase": "searching"})
        self.assertEqual(ask("GET", "/api/v1/sync")[1]["progress"], {
            "phase": "searching", "google_pages": 0, "done": 0, "total": 0, "linkedin_done": 0, "linkedin_total": 0,
            "percent": 0}, "every count is always there")

    def test_done(self):
        sync.status.update(state="done", started_at=STARTED, progress=None, error=None, needs_apify_token=False)
        self.assertEqual(ask("GET", "/api/v1/sync")[1], {**IDLE, "state": "done", "started_at": STARTED})

    def test_an_error_is_told_with_its_code_and_details(self):
        sync.status.update(state="error", started_at=STARTED, progress=None, needs_apify_token=True,
                           error={"code": "apify_token_invalid", "params": {}})
        self.assertEqual(ask("GET", "/api/v1/sync"), (200, {
            "state": "error", "started_at": STARTED, "progress": None,
            "error": {"code": "apify_token_invalid", "params": {}}, "needs_apify_token": True}))
        for stored in ({"code": "no_sources", "params": {}}, {"code": "mail_account_missing", "params": {}},
                       {"code": "config_unreadable", "params": {"file": "secrets.json"}},
                       {"code": "location_profile_invalid", "params": {"key": "region_partial"}},
                       {"code": "unexpected", "params": {"detail": "division by zero"}}):
            sync.status.update(error=stored, needs_apify_token=False)
            self.assertEqual(ask("GET", "/api/v1/sync")[1]["error"], stored)

    def test_the_status_kept_by_the_sync_is_not_changed(self):
        progress = {"phase": "searching", "google_pages": 1, "done": 5, "total": 40, "linkedin_done": 0,
                    "linkedin_total": 3, "percent": 11}
        sync.status.update(state="syncing", started_at=STARTED, progress=progress,
                           error={"code": "unexpected", "params": {"detail": "x"}})
        before = json.dumps(sync.status)
        payload = ask("GET", "/api/v1/sync")[1]
        payload["progress"]["done"], payload["error"]["params"]["detail"] = 99, "changed"
        self.assertEqual(json.dumps(sync.status), before)


class StartSyncTest(ApiCase):
    def setUp(self):
        super().setUp()
        sync.status.update(state="idle", progress=None, started_at=None, error=None, needs_apify_token=False)
        patcher = mock.patch("listlark.sync.run")
        self.run = patcher.start()
        self.addCleanup(patcher.stop)

    def wait_for_the_sync(self):
        for thread in threading.enumerate():
            if thread.name == "listlark-sync":
                thread.join(5)

    def test_without_roles(self):
        bodies = (None, {}, {"roles": []}, {"roles": None}, {"roles": "Nurse"}, {"roles": {"a": "Nurse"}},
                  {"roles": ["", " ", "x", "N" * 61, 7]}, {"roles": ['"', "()", " | "]})
        for body in bodies:
            self.assertEqual(ask("POST", "/api/v1/sync", body), (400, error("no_roles")), body)
        self.wait_for_the_sync()
        self.run.assert_not_called()
        self.assertEqual(sync.status["state"], "idle")

    def test_started(self):
        status, payload = ask("POST", "/api/v1/sync", {"roles": ["Senior Staff Nurse", "Lawyer", "lawyer", "  "]})
        self.assertEqual((status, payload), (202, {**IDLE, "state": "syncing", "started_at": STARTED}))
        self.wait_for_the_sync()
        self.run.assert_called_once_with(["Staff Nurse", "Lawyer"], ())

    def test_a_token_is_not_needed_to_start(self):
        """Offers can be found without Apify, so its token missing is no reason to refuse."""
        self.assertIsNone(config.secret("apify_token"))
        status, payload = ask("POST", "/api/v1/sync", {"roles": ["Nurse"]})
        self.assertEqual((status, payload["needs_apify_token"], payload["error"]), (202, False, None))
        self.wait_for_the_sync()
        self.run.assert_called_once_with(["Nurse"], ())

    def test_already_syncing(self):
        progress = {"phase": "searching", "google_pages": 1, "done": 5, "total": 40, "linkedin_done": 0,
                    "linkedin_total": 3, "percent": 11}
        sync.status.update(state="syncing", started_at="2026-03-10T09:28:00+01:00", progress=progress)
        status, payload = ask("POST", "/api/v1/sync", {"roles": ["Nurse"]})
        self.assertEqual(status, 409)
        self.assertEqual(payload, {**error("sync_already_running"), "status": {
            **IDLE, "state": "syncing", "started_at": "2026-03-10T09:28:00+01:00", "progress": progress}})
        self.assertEqual(payload["status"], ask("GET", "/api/v1/sync")[1], "the status is the one the page can ask for")
        self.wait_for_the_sync()
        self.run.assert_not_called()
        self.assertEqual(sync.status["started_at"], "2026-03-10T09:28:00+01:00", "the running sync is left alone")

    def test_what_the_ai_writes_after_the_sync_is_in_the_language_of_the_page(self):
        """With "the browser's" in its settings, only the page knows which one that is."""
        ask("POST", "/api/v1/sync", {"roles": ["Nurse"], "language": "de"})
        self.wait_for_the_sync()
        self.assertEqual(language.current(), "de")

    def test_no_roles_is_said_even_while_syncing(self):
        sync.status.update(state="syncing", started_at=STARTED)
        self.assertEqual(ask("POST", "/api/v1/sync", {"roles": []}), (400, error("no_roles")))

    def test_a_new_sync_forgets_the_last_error(self):
        sync.status.update(state="error", started_at="2026-03-09T08:00:00+01:00", needs_apify_token=True,
                           error={"code": "apify_token_invalid", "params": {}})
        self.assertEqual(ask("POST", "/api/v1/sync", {"roles": ["Nurse"]}),
                         (202, {**IDLE, "state": "syncing", "started_at": STARTED}))
        self.wait_for_the_sync()

    def test_what_starting_says_is_passed_on(self):
        syncing = {"state": "syncing", "progress": None, "started_at": STARTED, "error": None,
                   "needs_apify_token": False}
        with mock.patch("listlark.sync.start", return_value=("started", syncing)) as start:
            self.assertEqual(ask("POST", "/api/v1/sync", {"roles": ["Nurse"], "other": 1}),
                             (202, {**IDLE, "state": "syncing", "started_at": STARTED}))
        start.assert_called_once_with(["Nurse"])
        with mock.patch("listlark.sync.start", return_value=("already_running", syncing)):
            status, payload = ask("POST", "/api/v1/sync", {"roles": ["Nurse"]})
        self.assertEqual((status, list(payload), payload["status"]["state"]), (409, ["error", "status"], "syncing"))


class OfferTest(DataDirCase):
    """One offer, as it goes out."""

    def setUp(self):
        super().setUp()
        self.configure(search={"location": SAMPLE_LOCATION})

    def test_every_field_under_its_own_name(self):
        shown = payloads_v1.offer(an_offer(posted_at="2026-03-10T08:15:00+01:00",
                                           logo_url="https://example.com/logo.png"))
        self.assertEqual(list(shown), OFFER_KEYS)
        self.assertEqual(shown, {
            "id": f"ashby:{UUID_A}", "url": f"https://jobs.ashbyhq.com/acme/{UUID_A}", "site": "ashby",
            "title": "Staff Nurse", "company": "Acme", "work_mode": "remote", "locations": ["Lisbon", "Porto"],
            "locations_more": 0, "salary": SALARY, "logo_url": "https://example.com/logo.png",
            "posted_date": "2026-03-10", "posted_at": "2026-03-10T08:15:00+01:00", "location_fit": "yes",
            "location_reason": None, "is_english": True, "roles": ["Staff Nurse"], "role_match": True, "is_new": False,
            "also_at": []})

    def test_the_offer_itself_is_not_changed(self):
        offer = an_offer(location_reason="remote_unspecified", location_fit="maybe")
        before = json.dumps(offer)
        shown = payloads_v1.offer(offer)
        shown["locations"].append("Faro")
        shown["salary"]["min"] = 0
        self.assertEqual(json.dumps(offer), before)

    def test_sites_work_modes_and_fits_are_codes(self):
        self.assertEqual(sorted(readers.READERS), SITES)
        for site in SITES:
            self.assertEqual(payloads_v1.offer(an_offer(site=site))["site"], site)
        for mode in ("remote", "hybrid", "onsite", ""):
            self.assertEqual(payloads_v1.offer(an_offer(work_mode=mode))["work_mode"], mode)
        for fits in ("yes", "maybe", "no"):
            self.assertEqual(payloads_v1.offer(an_offer(location_fit=fits))["location_fit"], fits)

    def test_the_reason_is_a_code_with_the_places_of_the_profile(self):
        for code in REASON_CODES:
            shown = payloads_v1.offer(an_offer(location_fit="no", location_reason=code))
            self.assertEqual(shown["location_reason"], {"code": code, "params": LABELS}, code)
        self.assertIsNone(payloads_v1.offer(an_offer(location_fit="maybe", location_reason=""))["location_reason"],
                          "a doubt without a reason: the missing date says why")

    def test_places_the_settings_do_not_name_are_left_to_the_page(self):
        reason = {"location_fit": "no", "location_reason": "not_in_target_cities"}
        self.configure(search={"location": None})       # settings are merged: the names there were go first
        self.configure(search={"location": {**SAMPLE_LOCATION, "labels": {"home": "Brasil", "cities_neg": ""}}})
        self.assertEqual(payloads_v1.offer(an_offer(**reason))["location_reason"]["params"],
                         {"home": "Brasil", "region": None, "cities_neg": None})
        for labels in (None, "Portugal", ["Portugal"], {"home": 7, "region": ["Europa"], "other": "x"}):
            self.configure(search={"location": None})
            self.configure(search={"location": {**SAMPLE_LOCATION, "labels": labels}})
            self.assertEqual(payloads_v1.offer(an_offer(**reason))["location_reason"],
                             {"code": "not_in_target_cities", "params": NO_LABELS}, labels)
        self.configure(search={"location": None})
        self.assertEqual(payloads_v1.location_labels(), NO_LABELS)

    def test_labels_already_read_are_used_and_not_shared(self):
        labels = {"home": "Irlanda", "region": None, "cities_neg": "Dublín"}
        first = payloads_v1.offer(an_offer(location_reason="title_mentions_home"), labels)
        self.assertEqual(first["location_reason"], {"code": "title_mentions_home", "params": labels})
        first["location_reason"]["params"]["home"] = "changed"
        self.assertEqual(labels["home"], "Irlanda")

    def test_places(self):
        self.assertEqual(payloads_v1.offer(an_offer(locations=[]))["locations"], [])
        five = ["Lisbon", "Porto", "Braga", "Faro", "Coimbra"]
        shown = payloads_v1.offer(an_offer(locations=five))
        self.assertEqual((shown["locations"], shown["locations_more"]), (five, 0), "all of them: the page cuts")
        shown = payloads_v1.offer(an_offer(locations=five[:3], locations_more=4))
        self.assertEqual((shown["locations"], shown["locations_more"]), (five[:3], 4))

    def test_salaries_are_data(self):
        hourly = {"min": 23.0, "max": 31.0, "currency": "CHF", "period": "HOUR"}
        for stored, shown in ((None, None), (dict(SALARY), SALARY), (hourly, hourly),
                              ({"text": "Competitive"}, {"text": "Competitive"}),
                              ({"min": 30000, "max": 30000},
                               {"min": 30000, "max": 30000, "currency": "", "period": ""}),
                              ({**SALARY, "note": "x"}, SALARY)):
            self.assertEqual(payloads_v1.offer(an_offer(salary=stored))["salary"], shown, stored)
        for odd in ("41-57k", 41000, [41000, 57000], {}, {"min": 41000}, {"max": 57000}, {"min": "41000", "max": 57000},
                    {"min": True, "max": 2}, {"text": ""}, {"text": 7}, {"text": None}):
            self.assertIsNone(payloads_v1.offer(an_offer(salary=odd))["salary"], odd)

    def test_only_web_addresses_are_passed_on_as_links(self):
        for address in ("javascript:alert(1)", "file:///etc/hosts", "data:text/html,x", "ftp://example.com/x", "",
                        None, 7, "jobs.example.com/1", " https://example.com"):
            shown = payloads_v1.offer(an_offer(url=address, also_at=[{"id": "linkedin:1", "site": "linkedin",
                                                                       "url": address}]))
            self.assertEqual((shown["url"], shown["also_at"][0]["url"]), ("", ""), address)
        self.assertEqual(payloads_v1.offer(an_offer(url="http://example.com/1"))["url"], "http://example.com/1")

    def test_the_other_copies_are_told_and_the_description_never_is(self):
        copies = [dict(COPY), {"id": "wellfound:77", "site": "wellfound", "url": "https://wellfound.com/jobs/77-nurse",
                               "more": 1}]
        shown = payloads_v1.offer(an_offer(also_at=[*copies, None, "linkedin:2", {"site": "joppy"}, {"id": ""}],
                                           description="Long text"))
        self.assertEqual(shown["also_at"], [copies[0], {key: copies[1][key] for key in ("id", "site", "url")}])
        self.assertEqual(list(shown), OFFER_KEYS)
        self.assertNotIn("Long text", json.dumps(shown))

    def test_an_entry_with_little_in_it_still_has_every_field(self):
        """The file is not taken on trust, and the page must be able to count on the kind of every value."""
        bare = payloads_v1.offer({"id": "ashby:only-an-id"})
        self.assertEqual(bare, {
            "id": "ashby:only-an-id", "url": "", "site": "", "title": "", "company": "", "work_mode": "",
            "locations": [], "locations_more": 0, "salary": None, "logo_url": "", "posted_date": "", "posted_at": "",
            "location_fit": "", "location_reason": None, "is_english": None, "roles": [], "role_match": False,
            "is_new": False, "also_at": []})
        odd = payloads_v1.offer({"id": "ashby:odd", "title": 7, "company": ["Acme"], "locations": "Lisbon",
                                 "locations_more": "many", "roles": ["Nurse", 5, None], "role_match": "yes",
                                 "is_new": 1, "is_english": "no", "location_reason": 404, "also_at": "linkedin:1",
                                 "posted_date": 20260310, "logo_url": None, "site": None, "work_mode": 3})
        self.assertEqual(odd, {**bare, "id": "ashby:odd", "roles": ["Nurse"]})


class OffersTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.configure(search={"location": SAMPLE_LOCATION})

    def test_before_the_first_sync(self):
        status, payload = ask("GET", "/api/v1/offers")
        self.assertEqual((status, payload), (200, NO_SYNC_YET))
        self.assertEqual(list(payload), ["updated_at", "roles", "synonyms", "max_age_hours", "sources",
                                         "skipped_sources", "incomplete", "closed_count", "too_old_count",
                                         "unread_boards", "google_error", "boards_error", "email", "linkedin",
                                         "apify_credit", "offers"])

    def test_a_file_that_cannot_be_understood_counts_as_no_sync(self):
        file = paths.state_file(paths.OFFERS)
        file.parent.mkdir(parents=True, exist_ok=True)
        for content in ("not json", "[1, 2]", '"text"', "null", "{}"):
            file.write_text(content, "utf-8")
            self.assertEqual(ask("GET", "/api/v1/offers"), (200, NO_SYNC_YET), content)
        file.write_text(json.dumps({"updated_at": STARTED, "roles": ["Nurse"], "offers": {"not": "a list"}}), "utf-8")
        with_what_it_has = {**NO_SYNC_YET, "updated_at": STARTED, "roles": ["Nurse"]}
        self.assertEqual(ask("GET", "/api/v1/offers"), (200, with_what_it_has))

    def test_the_last_sync_under_english_names_and_without_a_sentence(self):
        self.write_last_sync(
            an_offer(also_at=[COPY]),
            an_offer(UUID_B, "Globex", work_mode="onsite", location_fit="no", location_reason="not_in_target_cities",
                     salary=None, is_new=True, is_english=False, locations=["Braga"], locations_more=2,
                     posted_at="2026-03-10T08:15:00+01:00", logo_url="https://example.com/logo.png"),
            google_error={"code": "apify_no_credit", "params": {"detail": "limit reached"}}, incomplete=True,
            boards_error={"code": "connection_failed", "params": {"host": "ashbyhq.com"}},
            apify_credit={"used": 1.5, "max": 5.0}, unread_boards=3, synonyms={"Staff Nurse": ["Registered Nurse"]},
            email={"sites": {"linkedin": {"mails": 2, "offers": 7}, "joppy": {"mails": 1, "offers": 0}}, "error": None},
            linkedin={"new": 3, "offers": 9, "incomplete": True, "error": {"code": "apify_unreachable", "params": {}}},
            sources=["boards", "google_apify", "linkedin_apify", "email_alerts"])
        status, payload = ask("GET", "/api/v1/offers")
        self.assertEqual(status, 200)
        self.assertEqual({key: value for key, value in payload.items() if key != "offers"}, {
            "updated_at": STARTED, "roles": ["Staff Nurse"], "synonyms": {"Staff Nurse": ["Registered Nurse"]},
            "max_age_hours": 168, "sources": ["boards", "google_apify", "linkedin_apify", "email_alerts"],
            "skipped_sources": {}, "incomplete": True, "closed_count": 1, "too_old_count": 2, "unread_boards": 3,
            "google_error": {"code": "apify_no_credit", "params": {"detail": "limit reached"}},
            "boards_error": {"code": "connection_failed", "params": {"host": "ashbyhq.com"}},
            "email": {"sites": {"linkedin": {"mails": 2, "offers": 7}, "joppy": {"mails": 1, "offers": 0}},
                      "error": None},
            "linkedin": {"new": 3, "offers": 9, "incomplete": True,
                         "error": {"code": "apify_unreachable", "params": {}}},
            "apify_credit": {"used": 1.5, "max": 5.0}})
        self.assertEqual(payload["offers"], [
            {"id": f"ashby:{UUID_A}", "url": f"https://jobs.ashbyhq.com/acme/{UUID_A}", "site": "ashby",
             "title": "Staff Nurse", "company": "Acme", "work_mode": "remote", "locations": ["Lisbon", "Porto"],
             "locations_more": 0, "salary": SALARY, "logo_url": "", "posted_date": "2026-03-10", "posted_at": "",
             "location_fit": "yes", "location_reason": None, "is_english": True, "roles": ["Staff Nurse"],
             "role_match": True, "is_new": False, "also_at": [COPY]},
            {"id": f"ashby:{UUID_B}", "url": f"https://jobs.ashbyhq.com/globex/{UUID_B}", "site": "ashby",
             "title": "Staff Nurse", "company": "Globex", "work_mode": "onsite", "locations": ["Braga"],
             "locations_more": 2, "salary": None, "logo_url": "https://example.com/logo.png",
             "posted_date": "2026-03-10", "posted_at": "2026-03-10T08:15:00+01:00", "location_fit": "no",
             "location_reason": {"code": "not_in_target_cities", "params": LABELS}, "is_english": False,
             "roles": ["Staff Nurse"], "role_match": True, "is_new": True, "also_at": []}])

    def test_the_sources_left_out_for_lack_of_a_token_or_a_mailbox_are_told(self):
        self.write_last_sync(an_offer(), sources=["boards"],
                             skipped_sources={"google_apify": "apify_token", "email_alerts": "mail_account"})
        payload = ask("GET", "/api/v1/offers")[1]
        self.assertEqual((payload["sources"], payload["skipped_sources"]),
                         (["boards"], {"google_apify": "apify_token", "email_alerts": "mail_account"}))

    def test_what_did_not_run_stays_empty(self):
        self.write_last_sync(an_offer())
        payload = ask("GET", "/api/v1/offers")[1]
        for name in ("google_error", "boards_error", "email", "linkedin", "apify_credit"):
            self.assertIsNone(payload[name], name)

    def test_what_the_ai_meters_have_said_is_attached(self):
        assessed, reputed, pending = an_offer(), an_offer(UUID_B, "Globex"), an_offer(UUID_C, "Initech")
        self.write_last_sync(assessed, reputed, pending)
        keep({assessed["id"]: fit_entry(), "ashby:gone": fit_entry()},
             {"acme": reputation_entry(), "globex": reputation_entry(enough=False, why="Too little is known")})
        by_id = {o["id"]: o for o in ask("GET", "/api/v1/offers")[1]["offers"]}

        self.assertEqual(list(by_id[assessed["id"]]), OFFER_KEYS + ["fit", "reputation"])
        self.assertEqual(by_id[assessed["id"]]["fit"], FIT)
        self.assertEqual(by_id[assessed["id"]]["reputation"], REPUTATION)
        self.assertEqual(REPUTATION["score"], assess.reputation_score(reputation_entry()))
        self.assertEqual(list(by_id[reputed["id"]]), OFFER_KEYS + ["reputation"])
        self.assertIsNone(by_id[reputed["id"]]["reputation"], "looked up, but not enough is known")
        self.assertEqual(list(by_id[pending["id"]]), OFFER_KEYS, "not assessed and not looked up yet")

    def test_results_are_shown_even_with_the_meters_switched_off(self):
        self.assertFalse(runner.automatic())
        self.write_last_sync(an_offer())
        keep({f"ashby:{UUID_A}": fit_entry()})
        self.assertEqual(ask("GET", "/api/v1/offers")[1]["offers"][0]["fit"], FIT)

    def test_a_company_just_excluded_disappears_without_a_sync(self):
        self.write_last_sync(an_offer(), an_offer(UUID_B, "Globex"))
        self.assertEqual(len(ask("GET", "/api/v1/offers")[1]["offers"]), 2)
        self.configure(search={"excluded_companies": [{"name": "Globex", "reason": "Not for me"}]})
        self.assertEqual([o["company"] for o in ask("GET", "/api/v1/offers")[1]["offers"]], ["Acme"])

    def test_entries_that_are_not_offers_are_left_out(self):
        """The file is not taken on trust: one odd entry must not leave the page without all the others."""
        good, bare = an_offer(), {"id": "ashby:only-an-id"}
        data = last_sync(good)
        data["offers"] = [None, 7, "text", [], {}, good, {"id": 5}, {"id": ""}, {"id": ["a"]}, {"title": "No id"}, bare]
        jsonstore.write(paths.state_file(paths.OFFERS), data)
        keep({good["id"]: fit_entry()}, {"acme": reputation_entry()})

        status, payload = ask("GET", "/api/v1/offers")
        self.assertEqual((status, [o["id"] for o in payload["offers"]]), (200, [good["id"], bare["id"]]))
        self.assertEqual((payload["offers"][0]["fit"], payload["offers"][0]["reputation"]), (FIT, REPUTATION))
        self.assertEqual(list(payload["offers"][1]), OFFER_KEYS + ["reputation"])
        self.assertIsNone(payload["offers"][1]["reputation"], "without a company there is nothing to look up")
        self.assertEqual(ask("GET", "/api/v1/scoring")[0], 200)
        self.assertEqual([o["id"] for o in api_v1.boot()["offers"]["offers"]], [good["id"], bare["id"]])

    def test_values_of_another_kind_count_as_missing(self):
        """Whatever the file holds, the page gets every key with a value of the kind it expects."""
        odd = {"updated_at": 20260310, "roles": "Nurse", "offers": [an_offer()], "closed_count": "many",
               "too_old_count": -3, "max_age_hours": "a week", "incomplete": "no", "google_error": "something odd",
               "unread_boards": None, "email": "alerts", "linkedin": ["x"], "apify_credit": {"used": "1.5"},
               "synonyms": ["Nurse"], "sources": {"boards": True}, "skipped_sources": ["google_apify"], "extra": 1}
        jsonstore.write(paths.state_file(paths.OFFERS), odd)
        payload = ask("GET", "/api/v1/offers")[1]
        self.assertEqual({key: value for key, value in payload.items() if key != "offers"},
                         {key: value for key, value in NO_SYNC_YET.items() if key != "offers"})
        self.assertEqual(len(payload["offers"]), 1)
        partly = last_sync(an_offer(), max_age_hours=0, incomplete=True,
                           email={"sites": {"linkedin": {"mails": "2"}, "joppy": 5}, "error": {"code": 5}},
                           linkedin={"new": "3", "offers": 9, "incomplete": 1, "error": None},
                           synonyms={"Nurse": ["Registered Nurse", 7], "Midwife": "x"},
                           skipped_sources={"google_apify": "apify_token", "email_alerts": 5})
        jsonstore.write(paths.state_file(paths.OFFERS), partly)
        payload = ask("GET", "/api/v1/offers")[1]
        self.assertEqual((payload["max_age_hours"], payload["incomplete"]), (None, True))
        self.assertEqual(payload["email"], {"sites": {"linkedin": {"mails": 0, "offers": 0}}, "error": None})
        self.assertEqual(payload["linkedin"], {"new": 0, "offers": 9, "incomplete": False, "error": None})
        self.assertEqual(payload["synonyms"], {"Nurse": ["Registered Nurse"], "Midwife": []})
        self.assertEqual(payload["skipped_sources"], {"google_apify": "apify_token"})

    def test_the_excluded_companies_and_the_labels_are_read_once_for_all_the_offers(self):
        self.configure(search={"excluded_companies": [{"name": "Globex"}]})
        self.write_last_sync(*(an_offer(f"{n:08d}-2222-3333-4444-555555555555", f"Company {n}", location_fit="no",
                                        location_reason="remote_not_from_home") for n in range(50)))
        real, reads = config.get, []

        def get(path, default=None):
            reads.append(path)
            return real(path, default)

        with mock.patch("listlark.config.get", side_effect=get):
            self.assertEqual(len(ask("GET", "/api/v1/offers")[1]["offers"]), 50)
        self.assertEqual((reads.count("search.excluded_companies"), reads.count("search.location.labels")), (1, 1))

    def test_asking_does_not_change_what_is_stored(self):
        self.write_last_sync(an_offer())
        before = paths.state_file(paths.OFFERS).read_bytes()
        ask("GET", "/api/v1/offers")
        ask("GET", "/api/v1/scoring")
        self.assertEqual(paths.state_file(paths.OFFERS).read_bytes(), before)


class SourcesTest(ApiCase):
    def test_nothing_configured(self):
        status, payload = ask("GET", "/api/v1/sources")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"max_age_hours": 168, "excluded_companies": [], "sources": {
            "boards": {"enabled": True, "available": True, "missing": None,
                       "companies": {"ashby": 0, "greenhouse": 0, "recruitee": 0}},
            "google_apify": {"enabled": False, "available": False, "missing": "apify_token",
                             "sites": config.GOOGLE_SITES, "location_terms": ""},
            "linkedin_apify": {"enabled": False, "available": False, "missing": "apify_token", "location": ""},
            "email_alerts": {"enabled": False, "available": False, "missing": "mail_account",
                             "sites": ["linkedin", "wellfound", "joppy"]}}})
        self.assertEqual(list(payload), ["max_age_hours", "excluded_companies", "sources"])
        self.assertEqual(list(payload["sources"]), list(sources.NAMES))

    def test_what_is_configured_and_in_use(self):
        self.configure(search={"max_age_hours": 24, "excluded_companies": [{"name": "Globex", "reason": "Reposts"},
                                                                           "Initech"]},
                       sources={"google_apify": {"enabled": True, "sites": ["jobs.example.com"],
                                                 "location_terms": "(lisbon OR porto)"},
                                "linkedin_apify": {"location": "Portugal"}, "boards": {"enabled": False}})
        config.set_secret("apify_token", TOKEN)
        jsonstore.write(paths.state_file(paths.COMPANIES), {"checked": "2026-03-01", "crawls": {},
                                                            "ashby": {"acme": 0, "globex": 1}, "recruitee": {}})
        payload = ask("GET", "/api/v1/sources")[1]
        self.assertEqual(payload["max_age_hours"], 24)
        self.assertEqual(payload["excluded_companies"], [{"name": "Globex", "reason": "Reposts"},
                                                         {"name": "Initech", "reason": ""}])
        self.assertEqual(payload["sources"], {
            "boards": {"enabled": False, "available": False, "missing": None,
                       "companies": {"ashby": 2, "greenhouse": 0, "recruitee": 0}},
            "google_apify": {"enabled": True, "available": True, "missing": None, "sites": ["jobs.example.com"],
                             "location_terms": "(lisbon OR porto)"},
            "linkedin_apify": {"enabled": False, "available": False, "missing": None, "location": "Portugal"},
            "email_alerts": {"enabled": False, "available": False, "missing": "mail_account",
                             "sites": ["linkedin", "wellfound", "joppy"]}})

    def test_a_source_switched_on_that_lacks_its_account_is_told(self):
        """The page has to show it for the user to complete it."""
        self.configure(sources={"google_apify": {"enabled": True}, "email_alerts": {"enabled": True}})
        by_name = ask("GET", "/api/v1/sources")[1]["sources"]
        for name, lacking in (("google_apify", "apify_token"), ("email_alerts", "mail_account")):
            self.assertEqual([by_name[name][key] for key in ("enabled", "available", "missing")],
                             [True, False, lacking])
        config.set_secret("apify_token", TOKEN)
        config.set_secret("email", {"account": ACCOUNT, "password": PASSWORD})
        by_name = ask("GET", "/api/v1/sources")[1]["sources"]
        for name in ("google_apify", "email_alerts"):
            self.assertEqual([by_name[name][key] for key in ("enabled", "available", "missing")], [True, True, None])

    def test_no_token_account_or_password_ever_goes_out(self):
        config.set_secret("apify_token", TOKEN)
        config.set_secret("email", {"account": ACCOUNT, "password": PASSWORD})
        self.configure(sources={name: {"enabled": True} for name in sources.NAMES})
        written = json.dumps(ask("GET", "/api/v1/sources")[1])
        for secret in (TOKEN, ACCOUNT, PASSWORD):
            self.assertNotIn(secret, written)

    def test_a_switch_that_does_not_say_true_is_off(self):
        self.configure(sources={"boards": {"enabled": "false"}, "google_apify": {"enabled": "true"},
                                "linkedin_apify": {"enabled": 1}, "email_alerts": {"enabled": None}})
        by_name = ask("GET", "/api/v1/sources")[1]["sources"]
        self.assertEqual({name: by_name[name]["enabled"] for name in by_name}, dict.fromkeys(sources.NAMES, False))

    def test_settings_of_the_wrong_kind_never_make_it_fail(self):
        for odd in (5, "jobs.lever.co", None, True, {"a": 1}):
            self.configure(search={"excluded_companies": None, "max_age_hours": None},
                           sources={"google_apify": {"sites": None}})
            self.configure(search={"excluded_companies": odd, "max_age_hours": "many"},
                           sources={"google_apify": {"sites": odd, "location_terms": 5},
                                    "linkedin_apify": {"location": ["Portugal"]}})
            payload = ask("GET", "/api/v1/sources")[1]
            by_name = payload["sources"]
            self.assertEqual((payload["max_age_hours"], payload["excluded_companies"]), (168, []), odd)
            self.assertEqual((by_name["google_apify"]["sites"], by_name["google_apify"]["location_terms"],
                              by_name["linkedin_apify"]["location"]), ([], "", ""), odd)
        self.configure(search={"excluded_companies": [5, None, ["x"], {"name": "Globex"}, {"reason": "No name"},
                                                      {"name": " "}, {"name": 7}, "", "Initech",
                                                      {"name": "Hooli", "reason": ["x"]}]},
                       sources={"google_apify": {"sites": ["jobs.example.com", 7, "", None]}})
        payload = ask("GET", "/api/v1/sources")[1]
        self.assertEqual(payload["sources"]["google_apify"]["sites"], ["jobs.example.com"])
        self.assertEqual(payload["excluded_companies"], [{"name": "Globex", "reason": ""},
                                                         {"name": "Initech", "reason": ""},
                                                         {"name": "Hooli", "reason": ""}])

    def test_a_companies_file_of_another_shape_counts_as_none(self):
        path = paths.state_file(paths.COMPANIES)
        jsonstore.write(path, {"ashby": 7, "greenhouse": ["acme", "globex"], "recruitee": "x"})
        counts = ask("GET", "/api/v1/sources")[1]["sources"]["boards"]["companies"]
        self.assertEqual(counts, {"ashby": 0, "greenhouse": 2, "recruitee": 0})
        for content in ("[1, 2", "[1, 2]"):
            path.write_text(content, "utf-8")
            counts = ask("GET", "/api/v1/sources")[1]["sources"]["boards"]["companies"]
            self.assertEqual(counts, {"ashby": 0, "greenhouse": 0, "recruitee": 0}, content)

    def test_the_sites_listed_are_the_ones_the_sources_read(self):
        self.assertEqual(sorted(payloads_v1.BOARD_SITES), sorted(boards.PARALLEL))
        self.assertEqual(sorted(payloads_v1.ALERT_SITES), sorted(email_alerts.SENDERS.values()))
        self.assertLessEqual({*payloads_v1.BOARD_SITES, *payloads_v1.ALERT_SITES}, set(readers.READERS))


class ScoringTest(ApiCase):
    def setUp(self):
        super().setUp()
        runner.status.update(state="idle", phase=None, done=0, total=0, failures=0, error=None, reason=None, batch=None)
        for target in ("listlark.scoring.runner.launch", "listlark.ai.claude_code.ClaudeCode.installed"):
            patcher = mock.patch(target, return_value=True)
            started = patcher.start()
            self.addCleanup(patcher.stop)
            if target.endswith("launch"):
                self.launch = started

    def switch_on(self):
        """The meters on, with an engine that may run unasked, and something still to be looked up."""
        self.configure(scoring={"enabled": True}, ai={"engine": "claude_code"})
        self.write_last_sync(an_offer())
        self.assertTrue(runner.automatic())

    def test_nothing_yet(self):
        status, payload = ask("GET", "/api/v1/scoring")
        self.assertEqual((status, payload), (200, {**NOT_SCORING, "results": NO_RESULTS}))
        self.assertEqual(list(payload), ["state", "phase", "done", "total", "failures", "error", "reason", "automatic",
                                         "needs_confirmation", "again", "batch", "results"])
        self.launch.assert_not_called()

    def test_progress_and_results_so_far(self):
        offer, other = an_offer(), an_offer(UUID_B, "Globex")
        self.write_last_sync(offer, other)
        keep({offer["id"]: fit_entry()}, {"acme": reputation_entry(enough=False), "globex": reputation_entry()})
        runner.status.update(state="scoring", phase="companies", done=3, total=8)
        payload = ask("GET", "/api/v1/scoring")[1]
        self.assertEqual({key: payload[key] for key in NOT_SCORING}, {
            **NOT_SCORING, "state": "scoring", "phase": "companies", "done": 3, "total": 8})
        self.assertEqual(payload["results"], {"fit": {offer["id"]: FIT},
                                              "reputation": {offer["id"]: None, other["id"]: REPUTATION},
                                              "criteria": {}, "salary": {}})

    def test_every_part_the_meters_assess_goes_out(self):
        self.assertEqual(payloads_v1.FIT_SECTIONS, tuple(assess.FIT_WEIGHTS))
        self.assertEqual(payloads_v1.REPUTATION_SECTIONS, tuple(assess.REPUTATION_WEIGHTS))

    def test_an_assessment_with_something_missing_still_has_every_field(self):
        self.assertEqual(payloads_v1.fit({"score": 55, "sections": {"role": 90, "sector": "high"}, "pros": "many",
                                          "outdated": ["profile", "the weather"]}), {
            "score": 55, "tentative": False, "sections": {"skills": None, "role": 90, "seniority": None, "sector": None},
            "missing": "", "summary": "", "pros": [], "cons": [], "engine": None, "language": None,
            "assessed_at": None, "outdated": ["profile"]})
        self.assertEqual(payloads_v1.reputation({"score": 40, "sources": ["example.org", 7], "source_links": [
            {"title": "x", "url": "javascript:alert(1)"}, 3]}), {
            "score": 40, "sections": dict.fromkeys(["treatment", "stability", "pay", "hiring"]), "identified_as": "",
            "summary": "", "pros": [], "cons": [], "sources": ["example.org"], "source_links": [],
            "ai_generated": True, "engine": None, "language": None, "assessed_at": None, "outdated": []})
        self.assertIsNone(payloads_v1.reputation(None))

    def test_an_error_with_its_reason(self):
        cases = (("missing", {"code": "ai_engine_missing", "params": {}}),
                 ("missing", {"code": "ai_engine_too_old", "params": {}}),
                 ("missing", {"code": "ai_engine_failed_to_start", "params": {"detail": "denied"}}),
                 ("login", {"code": "ai_no_session", "params": {}}),
                 ("limit", {"code": "ai_limit", "params": {"detail": "weekly limit"}}),
                 ("other", {"code": "unexpected", "params": {"detail": "boom"}}))
        for reason, stored in cases:
            runner.status.update(state="error", phase="offers", failures=0, reason=reason, error=stored)
            payload = ask("GET", "/api/v1/scoring")[1]
            self.assertEqual((payload["state"], payload["reason"], payload["error"]), ("error", reason, stored))

    def test_the_status_is_taken_before_the_results(self):
        """If the answer says the meters have finished, every result must be in it."""
        runner.status.update(state="scoring", phase="companies", done=7, total=8)

        def finish_meanwhile(offers):
            runner.status.update(state="done", done=8)
            return dict(NO_RESULTS)

        with mock.patch("listlark.scoring.results.results", side_effect=finish_meanwhile):
            payload = ask("GET", "/api/v1/scoring")[1]
        self.assertEqual((payload["state"], payload["done"]), ("scoring", 7))

    def test_asking_to_assess_starts_the_meters(self):
        self.switch_on()
        status, payload = ask("POST", "/api/v1/scoring", {})
        self.launch.assert_called_once()
        self.assertEqual(status, 202)
        self.assertEqual(list(payload), list(NOT_SCORING), "only how it is going, without the results")
        self.assertIs(payload["automatic"], True)

    def test_how_much_there_is_to_assess_again(self):
        self.switch_on()
        self.assertEqual(ask("GET", "/api/v1/scoring")[1]["again"], {
            "all": {"offers": 0, "companies": 1, "salaries": 0}, **dict.fromkeys(
                ("outdated", "language", "profile"), {"offers": 0, "companies": 0, "salaries": 0})})

    def test_the_batch_is_in_the_language_of_the_page(self):
        """With "the browser's" in its settings, only the page knows which one that is."""
        self.switch_on()
        ask("POST", "/api/v1/scoring", {"language": "es"})
        self.assertEqual(self.launch.call_args.args[0].code, "es")

    def test_the_answer_says_they_are_at_work(self):
        self.switch_on()
        self.launch.side_effect = lambda batch: runner.status.update(state="scoring", phase="offers")
        status, payload = ask("POST", "/api/v1/scoring")
        self.assertEqual((status, payload["state"], payload["phase"], payload["automatic"]),
                         (202, "scoring", "offers", True))

    def test_not_twice_at_the_same_time(self):
        self.switch_on()
        runner.status.update(state="scoring", phase="offers", done=1, total=4)
        with mock.patch.object(runner, "_running", 1), mock.patch.object(runner, "_look_again", False):
            status, payload = ask("POST", "/api/v1/scoring")
            self.assertTrue(runner._look_again, "it is looked at again when the batch that is running ends")
        self.launch.assert_not_called()
        self.assertEqual((status, payload["state"], payload["done"]), (202, "scoring", 1))

    def test_switched_off_or_without_an_engine_nothing_starts_and_the_answer_says_so(self):
        self.write_last_sync(an_offer())
        self.assertEqual(ask("POST", "/api/v1/scoring"), (202, NOT_SCORING))
        self.configure(ai={"engine": "claude_code"})
        self.assertEqual(ask("POST", "/api/v1/scoring"), (202, NOT_SCORING), "the meters are off")
        self.configure(scoring={"enabled": True})
        self.assertIs(ask("GET", "/api/v1/scoring")[1]["automatic"], True)
        self.configure(ai={"engine": None})
        self.assertEqual(ask("POST", "/api/v1/scoring"), (202, NOT_SCORING))
        self.launch.assert_not_called()


class ApifyTokenTest(ApiCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch("listlark.sources.apify.call", return_value={"username": "someone"})
        self.call = patcher.start()
        self.addCleanup(patcher.stop)

    def enabled(self):
        return {name: sources.enabled(name) for name in sources.NAMES}

    def test_a_good_token_is_kept_and_its_sources_switched_on(self):
        self.assertEqual(self.enabled(), {"boards": True, "google_apify": False, "linkedin_apify": False,
                                          "email_alerts": False})
        self.assertEqual(ask("POST", "/api/v1/apify-token", {"token": f"  {TOKEN}\n"}), (200, {"ok": True}))
        self.call.assert_called_once_with("GET", "/v2/users/me", TOKEN)
        self.assertEqual(config.secret("apify_token"), TOKEN)
        self.assertEqual(self.enabled(), {"boards": True, "google_apify": True, "linkedin_apify": True,
                                          "email_alerts": False})
        self.assertEqual(sources.active(), ["boards", "google_apify", "linkedin_apify"])
        self.assertNotIn(TOKEN, paths.config_file().read_text("utf-8"), "the token goes with the secrets only")
        by_name = ask("GET", "/api/v1/sources")[1]["sources"]
        self.assertEqual([by_name[name]["available"] for name in sources.NEEDS_APIFY], [True, True])

    def test_nothing_is_kept_while_a_settings_file_cannot_be_read(self):
        """Writing the settings then would write over what the user has in that file."""
        for file, content in ((paths.config_file(), '{"search": {"max_age_hours": 24},}'),
                              (paths.secrets_file(), "[]")):
            file.write_text(content, "utf-8")
            config.reset_cache()
            self.assertEqual(ask("POST", "/api/v1/apify-token", {"token": TOKEN}),
                             (500, error("config_unreadable", file=file.name)))
            self.call.assert_not_called()
            self.assertEqual(file.read_text("utf-8"), content, "the file is left for the user to mend")
            self.assertEqual(sorted(p.name for p in self.data_dir.iterdir()), [file.name])
            file.unlink()
            config.reset_cache()
        self.assertEqual(ask("POST", "/api/v1/apify-token", {"token": TOKEN}), (200, {"ok": True}))

    def test_a_source_already_chosen_is_respected(self):
        for chosen, other in (("google_apify", "linkedin_apify"), ("linkedin_apify", "google_apify")):
            self.configure(sources={chosen: {"enabled": True}, other: {"enabled": False}})
            self.assertEqual(ask("POST", "/api/v1/apify-token", {"token": TOKEN}), (200, {"ok": True}))
            self.assertEqual((sources.enabled(chosen), sources.enabled(other)), (True, False), chosen)

    def test_other_settings_are_left_as_they_were(self):
        self.configure(search={"max_age_hours": 24},
                       sources={"google_apify": {"location_terms": "(lisbon)", "pages": 1},
                                "boards": {"enabled": False}})
        ask("POST", "/api/v1/apify-token", {"token": TOKEN})
        self.assertEqual(config.get("sources.google_apify"),
                         {**config.DEFAULTS["sources"]["google_apify"], "enabled": True, "location_terms": "(lisbon)",
                          "pages": 1})
        self.assertEqual((config.get("sources.boards.enabled"), config.get("search.max_age_hours")), (False, 24))

    def test_something_that_is_not_a_token(self):
        for body in ({}, {"token": ""}, {"token": None}, {"token": "short"}, {"token": "with spaces " * 3},
                     {"token": ["a", "list"]}, {"token": "x" * 201}, {"clave": TOKEN}, {"key": TOKEN}):
            self.assertEqual(ask("POST", "/api/v1/apify-token", body), (422, error("apify_token_format")), body)
        self.call.assert_not_called()
        self.assertIsNone(config.secret("apify_token"))
        self.assertFalse(paths.secrets_file().exists())

    def test_a_token_apify_does_not_accept(self):
        refusals = ((ApifyError("apify_token_invalid"), {}), (ApifyError("apify_unreachable"), {}),
                    (ApifyError("apify_no_credit", detail="limit reached"), {"detail": "limit reached"}),
                    (ApifyError("apify_error", detail="503"), {"detail": "503"}), (ApifyError("apify_no_answer"), {}))
        config.set_secret("apify_token", "apify_api_TheOneThatWasThere0001")
        for refusal, details in refusals:
            self.call.side_effect = refusal
            self.assertEqual(ask("POST", "/api/v1/apify-token", {"token": TOKEN}),
                             (422, {"error": {"code": refusal.code, "params": details}}))
        self.assertEqual(config.secret("apify_token"), "apify_api_TheOneThatWasThere0001", "the old one stays")
        self.assertFalse(sources.enabled("google_apify") or sources.enabled("linkedin_apify"))

    def test_the_token_is_never_written_to_the_log_or_sent_back(self):
        with self.assertLogs("listlark", level="DEBUG") as logs:
            answers = [ask("POST", "/api/v1/apify-token", {"token": TOKEN})]
            self.call.side_effect = ApifyError("apify_token_invalid")
            answers.append(ask("POST", "/api/v1/apify-token", {"token": TOKEN}))
            logging.getLogger("listlark").debug("end")
        for written in ("\n".join(logs.output), json.dumps(answers)):
            self.assertNotIn(TOKEN, written)
            self.assertNotIn(TOKEN[-8:], written)

    def test_an_unexpected_failure_is_not_taken_for_a_bad_token(self):
        self.call.side_effect = RuntimeError("boom")
        with self.assertRaises(RuntimeError):       # the server answers it as an unexpected error
            ask("POST", "/api/v1/apify-token", {"token": TOKEN})
        self.assertIsNone(config.secret("apify_token"))


class MailAccountTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.sites = {"linkedin": {"mails": 2, "offers": 7}, "wellfound": {"mails": 1, "offers": 0}}
        patcher = mock.patch("listlark.sources.email_alerts.search", side_effect=lambda *a, **k: ([], self.sites))
        self.search = patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_mailbox_that_can_be_entered_is_kept_and_switched_on(self):
        self.assertFalse(sources.enabled("email_alerts"))
        body = {"account": f" {ACCOUNT}\n", "password": "abcd efgh\tijkl mnop"}
        self.assertEqual(ask("POST", "/api/v1/mail-account", body), (200, {"ok": True, "sites": {
            "linkedin": {"mails": 2, "offers": 7}, "wellfound": {"mails": 1, "offers": 0}}}))
        self.search.assert_called_once_with(ACCOUNT, PASSWORD, roles=[], since="2026-03-03")
        self.assertEqual(config.secret("email"), {"account": ACCOUNT, "password": PASSWORD})
        self.assertTrue(sources.available("email_alerts"))
        self.assertNotIn(PASSWORD, paths.config_file().read_text("utf-8"), "the password goes with the secrets only")

    def test_nothing_is_kept_while_a_settings_file_cannot_be_read(self):
        for file, content in ((paths.config_file(), "not json at all"), (paths.secrets_file(), '{"email": ')):
            file.write_text(content, "utf-8")
            config.reset_cache()
            self.assertEqual(ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD}),
                             (500, error("config_unreadable", file=file.name)))
            self.search.assert_not_called()
            self.assertEqual(file.read_text("utf-8"), content)
            self.assertEqual(sorted(p.name for p in self.data_dir.iterdir()), [file.name])
            file.unlink()
            config.reset_cache()
        self.assertEqual(ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD})[0], 200)

    def test_the_first_day_follows_the_allowed_age(self):
        self.configure(search={"max_age_hours": 24})
        ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD})
        self.assertEqual(self.search.call_args.kwargs, {"roles": [], "since": "2026-03-09"})

    def test_no_alert_has_arrived_yet(self):
        self.sites = {}
        self.assertEqual(ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD}),
                         (200, {"ok": True, "sites": {}}))
        self.assertTrue(sources.available("email_alerts"))

    def test_it_replaces_the_mailbox_there_was_and_keeps_the_other_secrets(self):
        config.set_secret("apify_token", TOKEN)
        config.set_secret("email", {"account": "old@example.com", "password": "ponmlkjihgfedcba"})
        self.configure(sources={"email_alerts": {"enabled": True, "host": "imap.example.com"}})
        ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD})
        self.assertEqual(config.secret("email"), {"account": ACCOUNT, "password": PASSWORD})
        self.assertEqual(config.secret("apify_token"), TOKEN)
        self.assertEqual(config.get("sources.email_alerts"), {"enabled": True, "host": "imap.example.com", "port": 993})

    def test_a_mailbox_the_server_refuses(self):
        for code in ("mail_login_failed", "mail_web_login_required", "mail_unreachable"):
            self.search.side_effect = MailError(code)
            self.assertEqual(ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD}),
                             (422, error(code)))
        self.assertIsNone(config.secret("email"))
        self.assertFalse(sources.enabled("email_alerts"))
        self.assertFalse(paths.secrets_file().exists())

    def test_the_account_and_the_password_are_never_written_to_the_log_or_sent_back(self):
        with self.assertLogs("listlark", level="DEBUG") as logs:
            answers = [ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD})]
            self.search.side_effect = MailError("mail_login_failed")
            answers.append(ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD}))
        for written in ("\n".join(logs.output), json.dumps(answers)):
            self.assertNotIn(PASSWORD, written)
            self.assertNotIn(ACCOUNT, written)

    def test_an_unexpected_failure_keeps_nothing(self):
        self.search.side_effect = RuntimeError("boom")
        with self.assertRaises(RuntimeError):       # the server answers it as an unexpected error
            ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD})
        self.assertIsNone(config.secret("email"))
        self.assertFalse(sources.enabled("email_alerts"))


class MailAccountCheckTest(ApiCase):
    """With the real check of the account: what is clearly not a mailbox is refused before any connection."""

    def test_not_a_mail_account(self):
        for body in ({}, {"password": PASSWORD}, {"account": "", "password": PASSWORD},
                     {"account": None, "password": PASSWORD}, {"account": "someone", "password": PASSWORD},
                     {"account": "someone@example", "password": PASSWORD},
                     {"account": ["a@example.com"], "password": PASSWORD}, {"cuenta": ACCOUNT, "clave": PASSWORD}):
            self.assertEqual(ask("POST", "/api/v1/mail-account", body), (422, error("mail_account_format")), body)
        self.assertIsNone(config.secret("email"))
        self.assertFalse(sources.enabled("email_alerts"))

    def test_not_an_app_password(self):
        for password in ("", None, "short", "abcdefghijklmnopq", "abcd-efgh-ijkl-mn"):
            self.assertEqual(ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": password}),
                             (422, error("mail_password_format")), password)
        self.assertIsNone(config.secret("email"))

    def test_spaces_in_the_account_and_the_password_do_not_count(self):
        with mock.patch("listlark.sources.email_alerts._messages", return_value=[]) as messages:
            body = {"account": "alerts @example.com ", "password": "abcd efgh ijkl mnop"}
            self.assertEqual(ask("POST", "/api/v1/mail-account", body), (200, {"ok": True, "sites": {}}))
        messages.assert_called_once_with(ACCOUNT, PASSWORD, "2026-03-03")


class ReadPostingTest(ApiCase):
    def test_without_an_address(self):
        with mock.patch("listlark.offers.reader.read") as read:
            for body in (None, {}, {"url": ""}, {"url": "   "}, {"url": None}, {"url": 0}, {"url": []},
                         {"link": POSTING}):
                self.assertEqual(ask("POST", "/api/v1/read-posting", body), (400, error("missing_url")), body)
        read.assert_not_called()

    def test_what_was_read_goes_to_the_form_as_data(self):
        found = {"data": {"company": "Acme", "title": "Staff Nurse", "location": "Lisbon", "work_mode": "hybrid",
                          "salary": dict(SALARY), "logo": "https://example.com/logo.png", "source": "LinkedIn",
                          "link": "https://www.linkedin.com/jobs/view/123/"}, "origin": "linkedin"}
        asked = "https://www.linkedin.com/jobs/view/123?x=1"
        with mock.patch("listlark.offers.reader.read", return_value=found) as read:
            status, payload = ask("POST", "/api/v1/read-posting", {"url": f"  {asked} "})
        read.assert_called_once_with(asked)
        self.assertEqual((status, payload), (200, found))
        self.assertEqual(list(payload["data"]), ["company", "title", "location", "work_mode", "salary", "logo",
                                                 "source", "link"])

    def test_what_was_not_found_is_empty_and_every_field_is_there(self):
        found = {"data": {"company": "Example", "source": "company_site"}, "origin": "url"}
        with mock.patch("listlark.offers.reader.read", return_value=found):
            self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": POSTING}), (200, {
                "data": {**NOTHING_READ, "company": "Example", "source": "company_site"}, "origin": "url"}))
        found = {"data": {"title": "Nurse", "salary": {"text": "Competitive"}, "source": "Joppy"}, "origin": ""}
        with mock.patch("listlark.offers.reader.read", return_value=found):
            self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": POSTING}), (200, {
                "data": {**NOTHING_READ, "title": "Nurse", "salary": {"text": "Competitive"}, "source": "Joppy"},
                "origin": ""}))

    def test_the_origins_are_codes(self):
        for origin in ("linkedin", "greenhouse", "workable", "workday", "job_data", "page_title", "url", ""):
            found = {"data": {"title": "Nurse", "source": "company_site"}, "origin": origin}
            with mock.patch("listlark.offers.reader.read", return_value=found):
                self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": POSTING})[1]["origin"], origin)

    def test_a_posting_that_cannot_be_read_still_tells_its_source(self):
        failures = (
            (ReadError("invalid_url"), {}), (ReadError("host_not_found", host="jobs.example.com"),
                                             {"host": "jobs.example.com"}),
            (ReadError("not_public"), {}), (OfferClosed(), {}), (ReadError("blocked", status=403), {"status": 403}),
            (ReadError("rate_limited"), {}), (ReadError("http_error", status=503), {"status": 503}),
            (ReadError("connection_failed", host="jobs.example.com"), {"host": "jobs.example.com"}),
            (ReadError("download_failed"), {}), (ReadError("invalid_response"), {}), (ReadError("no_offer_data"), {}),
        )
        addresses = ((POSTING, "company_site"), ("https://www.linkedin.com/jobs/view/123/", "LinkedIn"),
                     ("https://wellfound.com/jobs/1-nurse", "Wellfound"), ("not an address", "company_site"))
        self.assertEqual(sorted(failure.code for failure, _ in failures), sorted(READ_CODES))
        for failure, details in failures:
            for url, source in addresses:
                with mock.patch("listlark.offers.reader.read", side_effect=failure):
                    self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": url}), (422, {
                        "error": {"code": failure.code, "params": details},
                        "data": {**NOTHING_READ, "source": source}}), (failure.code, url))

    def test_an_unexpected_failure(self):
        for failure, detail in ((KeyError("title"), "'title'"), (ValueError("boom"), "boom"),
                                (RuntimeError(""), "RuntimeError")):
            with mock.patch("listlark.offers.reader.read", side_effect=failure):
                self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": POSTING}),
                                 (500, error("reader_unexpected", detail=detail)))

    def test_an_unexpected_failure_does_not_tell_the_folders_of_the_user(self):
        failure = PermissionError(13, "Permission denied", str(paths.data_dir() / "data" / "logos.json"))
        with mock.patch("listlark.offers.reader.read", side_effect=failure):
            status, payload = ask("POST", "/api/v1/read-posting", {"url": POSTING})
        self.assertEqual((status, list(payload), payload["error"]["code"]), (500, ["error"], "reader_unexpected"))
        detail = payload["error"]["params"]["detail"]
        self.assertTrue(detail.startswith("[Errno 13] Permission denied: '<data>"), detail)
        for folder in (Path.home(), paths.data_dir()):
            self.assertNotIn(str(folder), detail)

    def test_an_unexpected_failure_is_logged_without_the_address(self):
        with mock.patch("listlark.offers.reader.read", side_effect=ValueError("boom")), \
                self.assertLogs("listlark.server.api_v1", level="ERROR") as logs:
            ask("POST", "/api/v1/read-posting", {"url": POSTING})
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(POSTING, logs.records[0].getMessage())


class ReadPostingWithTheRealReaderTest(ApiCase):
    """The whole way down to the download, which is the only thing replaced."""

    def setUp(self):
        super().setUp()
        for target, behaviour in (("socket.getaddrinfo", {"return_value": PUBLIC_ADDRESS}),
                                  ("listlark.http.open_raw", {"return_value": None}),
                                  ("listlark.http.fetch", {"return_value": JOB_PAGE})):
            patcher = mock.patch(target, **behaviour)
            setattr(self, target.rpartition(".")[2], patcher.start())
            self.addCleanup(patcher.stop)

    def test_a_page_with_the_data_of_the_posting(self):
        self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": f" {POSTING} "}), (200, {"data": {
            "company": "Acme", "title": "Staff Nurse", "location": "Lisbon, PT", "work_mode": "remote",
            "salary": SALARY, "logo": "https://jobs.example.com/logo.png", "source": "company_site", "link": ""},
            "origin": "job_data"}))
        self.fetch.assert_called_once_with(POSTING, attempts=4)

    def test_an_address_without_its_scheme(self):
        self.fetch.return_value = "<html><head><title>Night Nurse</title></head></html>"
        self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": "jobs.example.com/careers/42"}), (200, {
            "data": {**NOTHING_READ, "company": "Example", "title": "Night Nurse", "source": "company_site"},
            "origin": "page_title"}))

    def test_failures_of_the_download_and_addresses_that_are_never_fetched(self):
        self.fetch.side_effect = ReadError("http_error", status=500)
        self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": POSTING}),
                         (422, {**error("http_error", status=500), "data": {**NOTHING_READ, "source": "company_site"}}))
        self.fetch.reset_mock(side_effect=True)
        self.getaddrinfo.return_value = [(2, 1, 6, "", ("192.168.1.10", 0))]
        self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": "http://router.example.com/admin"}),
                         (422, {**error("not_public"), "data": {**NOTHING_READ, "source": "company_site"}}))
        self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": "https://"}),
                         (422, {**error("invalid_url"), "data": {**NOTHING_READ, "source": "company_site"}}))
        self.fetch.assert_not_called()

    def test_a_page_that_breaks_the_reader(self):
        self.fetch.side_effect = ZeroDivisionError("division by zero")
        self.assertEqual(ask("POST", "/api/v1/read-posting", {"url": POSTING}),
                         (500, error("reader_unexpected", detail="division by zero")))


class StoreTest(ApiCase):
    """What the page keeps for itself."""

    KEY = "tracking-applications-v1"
    ACME = '[{"company": "Acme", "status": "applied"}]'
    BOTH = '[{"company": "Acme", "status": "applied"}, {"company": "Globex", "status": "applied"}]'
    STALE = '[{"company": "Acme", "status": "interview"}]'

    def put(self, text, base=..., key=None):
        body = {"value": text} if base is ... else {"value": text, "base": base}
        return ask("PUT", f"/api/v1/store/{key or self.KEY}", body)

    def conflict(self, text):
        """What a change made on something else than what is saved answers, when `text` is what is saved."""
        return 409, {**error("store_conflict"), "version": "" if text is None else version(text), "value": text}

    def test_save_read_and_forget(self):
        text = '[{"company": "Acme", "notes": "line 1\\nline 2 – 40k € \U0001f600"}]'
        self.assertEqual(self.put(text), saved(text))
        self.assertEqual(ask("GET", f"/api/v1/store/{self.KEY}"), (200, {"value": text, "version": version(text)}))
        self.assertEqual(ask("GET", "/api/v1/store"), (200, {"versions": {self.KEY: version(text)}}))
        self.assertEqual(api_v1.boot()["store"], {self.KEY: text})
        self.assertEqual(ask("DELETE", f"/api/v1/store/{self.KEY}"), (200, {"ok": True}))
        self.assertEqual(ask("GET", f"/api/v1/store/{self.KEY}"), (200, {"value": None, "version": ""}))
        self.assertEqual(ask("GET", "/api/v1/store"), (200, {"versions": {}}))
        self.assertEqual(ask("DELETE", f"/api/v1/store/{self.KEY}"), (200, {"ok": True}), "nothing there is fine too")

    def test_saving_again_replaces_and_keeps_a_copy_of_what_was_there(self):
        self.put("first")
        self.assertEqual(self.put("second"), saved("second"))
        self.assertEqual(self.put("second"), saved("second"))
        self.assertEqual(store.snapshot()[0], {self.KEY: "second"})
        copies = list((paths.backups_dir() / "store" / self.KEY).iterdir())
        self.assertEqual([copy.read_text("utf-8") for copy in copies], ["first"])

    def test_an_empty_text_is_a_value(self):
        self.assertEqual(self.put(""), saved(""))
        self.assertEqual(ask("GET", f"/api/v1/store/{self.KEY}"), (200, {"value": "", "version": version("")}))

    def test_a_key_that_is_not_one_of_the_page(self):
        for key in ("notes", "Tracking-notes", "tracking-", "tracking-Notes", "tracking-a_b", "tracking-a.b",
                    "tracking-" + "a" * 81, "tracking-a b", "..", "tracking-a/../../config", "config.json"):
            for method, body in (("PUT", {"value": "text"}), ("DELETE", {}), ("GET", {})):
                function = api_v1.routes()[(method, "/api/v1/store/<key>")]
                request = handler.Request(method, "/api/v1/store/x", {"key": key}, {}, {}, body)
                self.assertEqual(answer_of(function, request), (400, BAD_REQUEST), (method, key))
        self.assertEqual(store.snapshot()[0], {})
        self.assertFalse(paths.store_dir().exists())
        self.assertFalse(paths.config_file().exists())

    def test_a_value_that_is_not_a_text_or_is_too_big(self):
        for body in ({}, {"value": None}, {"value": 7}, {"value": ["a"]}, {"value": {"a": 1}}, {"value": True}):
            self.assertEqual(ask("PUT", f"/api/v1/store/{self.KEY}", body), (400, BAD_REQUEST), body)
        self.assertEqual(store.snapshot()[0], {})
        self.assertEqual(self.put("previous"), saved("previous"))
        self.assertEqual(self.put("x" * (store.MAX_BYTES + 1)), (400, BAD_REQUEST))
        self.assertEqual(store.snapshot()[0], {self.KEY: "previous"}, "what was there is not lost")

    def test_reading_changes_nothing(self):
        self.put(self.ACME)
        before = sorted((p.name, p.stat().st_mtime_ns) for p in self.data_dir.rglob("*"))
        ask("GET", "/api/v1/store")
        ask("GET", f"/api/v1/store/{self.KEY}")
        ask("GET", "/api/v1/store/tracking-nothing-here")
        self.assertEqual(sorted((p.name, p.stat().st_mtime_ns) for p in self.data_dir.rglob("*")), before)

    def test_a_window_that_is_behind_does_not_wipe_out_the_change_of_another(self):
        self.assertEqual(self.put(self.ACME, ""), saved(self.ACME))                     # a key that did not exist
        seen = version(self.ACME)                       # what both windows started with
        self.assertEqual(self.put(self.BOTH, seen), saved(self.BOTH))                   # one adds Globex
        status, answer = self.put(self.STALE, seen)                                     # the other never saw it
        self.assertEqual((status, answer), self.conflict(self.BOTH))
        self.assertEqual(list(answer), ["error", "version", "value"])
        self.assertEqual(store.snapshot()[0], {self.KEY: self.BOTH}, "Globex is still there")
        # Once the window has what is saved, its change goes in
        self.assertEqual(self.put(self.STALE, answer["version"]), saved(self.STALE))

    def test_a_value_deleted_or_created_meanwhile(self):
        self.assertEqual(self.put(self.STALE, version(self.ACME)), self.conflict(None))  # the page had it; it is gone
        self.assertEqual(store.snapshot()[0], {})
        self.put(self.ACME)
        self.assertEqual(self.put(self.STALE, ""), self.conflict(self.ACME))        # the page thought there was nothing

    def test_the_base_says_what_the_change_was_made_on(self):
        self.put(self.ACME)
        for base in ("", "0123456789abcdef", version(self.BOTH), None):
            self.assertEqual(self.put(self.ACME, base), saved(self.ACME), "what is already saved is always accepted")
        self.assertEqual(self.put(self.BOTH), saved(self.BOTH), "without a base the value is saved whatever is there")
        self.assertEqual(self.put(self.STALE, None), saved(self.STALE))
        for base in (7, True, ["x"], {"v": 1}):
            self.assertEqual(self.put(self.BOTH, base), (400, BAD_REQUEST), base)
        self.assertEqual(store.snapshot()[0], {self.KEY: self.STALE})


# How the settings word the page of the user, when they say nothing about it
# The settings the page filters the offers by, when nothing has been chosen
NO_FILTERS = {"max_roles": 15, "max_age_hours": 168, "max_age_choices": [24, 72, 168, 336, 720], "min_salary": None,
              "without_salary": "show", "location": {"mode": "any", "choices": None, "summary": None}}
# The automatic sync as it starts: switched off. Without the clock of a running server, it cannot run (`how`)
NO_SCHEDULE = {"enabled": False, "times": ["08:00"], "days": "every_day", "sources": "free", "apify_monthly_cap": 4.5,
               "notify": True, "notify_min_fit": 70, "last_run": None, "next_run": None, "how": "unavailable"}
NO_WORDING = {"english_only_default": False, "default_roles": [], "default_job_sites": [], "default_phrases": [],
              "location_summary": "", "location_no_fit": "", "location_placeholder": "", "home_country_pattern": "",
              "place_aliases": [], "place_labels": {}}


class BootTest(ApiCase):
    def test_nothing_configured(self):
        boot = api_v1.boot()
        self.assertEqual(boot, {
            "api": 1, "version": __version__, "store": {}, "store_versions": {}, "offers": NO_SYNC_YET,
            "profile": {"fields": [], "cv": None}, "ui": NO_WORDING,
            "settings": {"max_age_hours": 168, "search": NO_FILTERS, "setup": {"completed_at": None, "show_welcome": True},
                         "schedule": {**NO_SCHEDULE, "notifications": notify.channel()}},
            "features": {"auto_logo_recovery": False, "scoring": False}, "extensions": [], "problems": []})
        self.assertEqual(list(boot), ["api", "version", "store", "store_versions", "offers", "profile", "ui",
                                      "settings", "features", "extensions", "problems"])
        json.dumps(boot)

    def test_it_is_what_the_server_writes_into_the_page(self):
        store.put("tracking-notes-v1", "[]")
        self.assertEqual(handler.default_boot(), api_v1.boot())
        self.assertEqual(handler.default_boot()["api"], api_v1.API)

    def test_everything_the_page_starts_with(self):
        store.put("tracking-roles-v1", '["Nurse"]')
        self.configure(profile={"fields": [{"label": "E-mail", "value": "alex@example.com"}],
                                "cv": {"file": "cv.pdf", "name": "Alex_Example_CV.pdf"}},
                       ui={"location_summary": "remote from Portugal", "default_roles": ["Staff Nurse"]},
                       search={"max_age_hours": 24}, reader={"auto_logo_recovery": True}, scoring={"enabled": True})
        paths.files_dir().mkdir(parents=True)
        (paths.files_dir() / "cv.pdf").write_bytes(b"%PDF-1.4")
        self.configure(ai={"engine": "claude_code"})
        with mock.patch("listlark.ai.claude_code.ClaudeCode.installed", return_value=True):
            now = api_v1.boot()
        self.assertEqual(now["ui"], {**NO_WORDING, "location_summary": "remote from Portugal",
                                     "default_roles": ["Staff Nurse"]})
        self.assertEqual(now["settings"], {"max_age_hours": 24, **api_settings_v1.boot_part([])})
        self.assertEqual(now["store"], {"tracking-roles-v1": '["Nurse"]'})
        self.assertEqual(now["store_versions"], {"tracking-roles-v1": version('["Nurse"]')})
        self.assertEqual(now["profile"], {"fields": [{"label": "E-mail", "value": "alex@example.com"}],
                                          "cv": {"name": "Alex_Example_CV.pdf", "url": "/files/cv"}})
        self.assertEqual(now["settings"]["max_age_hours"], 24)
        self.assertEqual(now["settings"]["search"]["max_age_hours"], 24)
        self.assertEqual(now["features"], {"auto_logo_recovery": True, "scoring": True})

    def test_the_offers_of_the_last_sync_come_with_the_page_in_the_neutral_shape(self):
        self.assertEqual(api_v1.boot()["offers"], NO_SYNC_YET)
        self.configure(search={"location": SAMPLE_LOCATION})
        self.write_last_sync(an_offer(), an_offer(UUID_B, "Globex", location_fit="maybe",
                                                  location_reason="check_remote_from_home"))
        keep({f"ashby:{UUID_A}": fit_entry()})
        boot = api_v1.boot()
        self.assertEqual(boot["offers"], ask("GET", "/api/v1/offers")[1])
        self.assertEqual([o["company"] for o in boot["offers"]["offers"]], ["Acme", "Globex"])
        self.assertEqual(boot["offers"]["offers"][0]["fit"], FIT)
        self.assertEqual(boot["offers"]["offers"][1]["location_reason"],
                         {"code": "check_remote_from_home", "params": LABELS})
        self.configure(search={"excluded_companies": [{"name": "Globex"}]})
        self.assertEqual([o["company"] for o in api_v1.boot()["offers"]["offers"]], ["Acme"])

    def test_offers_that_cannot_be_prepared_do_not_keep_the_page_from_loading(self):
        with mock.patch.object(payloads_v1, "offers_payload", side_effect=TypeError("odd file")):
            boot = api_v1.boot()
        self.assertIsNone(boot["offers"], "the page asks for them as usual")
        self.assertEqual((boot["api"], boot["store"]), (1, {}))

    def test_a_settings_file_that_cannot_be_read_is_told_at_once_as_a_code(self):
        self.assertEqual(api_v1.boot()["problems"], [])
        paths.config_file().write_text('{"search": {"max_age_hours": 24},}', "utf-8")       # one comma too many
        config.reset_cache()
        boot = api_v1.boot()
        self.assertEqual(boot["problems"], [{"code": "config_unreadable", "params": {"file": "config.json"}}])
        self.assertEqual(boot["store"], {}, "the page still loads")
        paths.config_file().write_text("{}", "utf-8")
        paths.secrets_file().write_text("[1, 2]", "utf-8")
        config.reset_cache()
        self.assertEqual(api_v1.boot()["problems"], [{"code": "config_unreadable", "params": {"file": "secrets.json"}}])

    def test_a_saved_file_that_cannot_be_read_is_told_at_once_and_never_written_over(self):
        applications = "tracking-aplicaciones-v1"
        store.put(applications, '[{"id": "a"}]')
        store.put("tracking-roles-v1", '["Nurse"]')
        self.write_last_sync(an_offer())
        unreadable(self, applications + ".txt")
        boot = api_v1.boot()
        told = {"code": "file_unreadable", "params": {"file": applications + ".txt"}}
        self.assertEqual(boot["problems"], [told])
        self.assertEqual(boot["store"], {"tracking-roles-v1": '["Nurse"]'}, "the page still loads with the rest")
        self.assertFalse(boot["settings"]["setup"]["show_welcome"], "this is not a new installation")
        address = f"/api/v1/store/{applications}"
        for method, path, body in (("GET", "/api/v1/store", None), ("GET", address, None), ("DELETE", address, None),
                                   ("PUT", address, {"value": "[]", "base": ""}), ("PUT", address, {"value": "[]"})):
            self.assertEqual(ask(method, path, body), (500, {"error": told}), (method, path))

    def test_the_offers_of_a_file_that_cannot_be_read(self):
        self.write_last_sync(an_offer())
        unreadable(self, "offers.json")
        boot = api_v1.boot()
        told = {"code": "file_unreadable", "params": {"file": "offers.json"}}
        self.assertEqual((boot["offers"], boot["problems"]), (None, [told]))
        self.assertFalse(boot["settings"]["setup"]["show_welcome"])
        self.assertEqual(ask("GET", "/api/v1/offers"), (500, {"error": told}))

    def test_what_the_automatic_sync_keeps_cannot_be_read(self):
        jsonstore.write(paths.state_file(paths.SCHEDULE), {})
        unreadable(self, "schedule.json")
        boot = api_v1.boot()
        self.assertEqual((boot["settings"]["schedule"], boot["problems"]),
                         (None, [{"code": "file_unreadable", "params": {"file": "schedule.json"}}]))
        for method, body in (("GET", None), ("PUT", {"search": {"max_age_hours": 72}})):
            status, answer = ask(method, "/api/v1/settings", body)
            self.assertEqual((status, answer["schedule"]), (200, None), method)
        self.assertEqual(answer["search"]["max_age_hours"], 72)

    def test_profile_fields_and_the_cv(self):
        self.configure(profile={"fields": [
            {"label": "E-mail", "value": "alex@example.com"},
            {"label": "Website", "value": "https://example.com/", "display": "example.com"},
            {"label": "Phone", "value": 5550100, "display": ""},
            {"label": "", "value": "no label"}, {"label": "No value"}, {"value": "no label"}, "text", None, 7,
            {"label": "Extra", "value": "kept", "other": "dropped"}], "cv": {"file": "cv.pdf", "name": " CV.pdf "}})
        boot = api_v1.boot()
        self.assertEqual(boot["profile"]["fields"], [
            {"label": "E-mail", "value": "alex@example.com"},
            {"label": "Website", "value": "https://example.com/", "display": "example.com"},
            {"label": "Phone", "value": "5550100"}, {"label": "Extra", "value": "kept"}])
        self.assertIsNone(boot["profile"]["cv"], "its file is not there")
        paths.files_dir().mkdir(parents=True)
        (paths.files_dir() / "cv.pdf").write_bytes(b"%PDF-1.4")
        (paths.files_dir() / ".hidden.pdf").write_bytes(b"x")
        self.assertEqual(api_v1.boot()["profile"]["cv"], {"name": "CV.pdf", "url": "/files/cv"})
        for name in (None, "", "  ", 7):
            self.configure(profile={"cv": {"file": "cv.pdf", "name": name}})
            self.assertEqual(api_v1.boot()["profile"]["cv"], {"name": "cv.pdf", "url": "/files/cv"}, name)
        for cv in ("cv.pdf", {"name": "cv.pdf"}, {"file": 7}, {"file": "../secrets.json"}, {"file": ".hidden.pdf"},
                   {"file": str(paths.secrets_file())}, {"file": "missing.pdf"}, []):
            self.configure(profile={"fields": "not a list", "cv": cv})
            self.assertEqual(api_v1.boot()["profile"], {"fields": [], "cv": None}, cv)

    def test_extensions_to_load(self):
        web = paths.extensions_dir() / "notes" / "web"
        web.mkdir(parents=True)
        (web / "main.js").write_text("console.log('notes');", "utf-8")
        self.assertEqual(api_v1.boot()["extensions"], [], "not switched on")
        self.configure(extensions=["notes", "missing"])
        self.assertEqual(api_v1.boot()["extensions"], [{"name": "notes", "script": "/x/notes/main.js", "style": None}])

    def test_no_secret_and_no_setting_besides_its_own(self):
        config.set_secret("apify_token", TOKEN)
        config.set_secret("email", {"account": ACCOUNT, "password": PASSWORD})
        self.configure(search={"excluded_companies": [{"name": "Globex", "reason": "private reason"}],
                               "location": SAMPLE_LOCATION},
                       sources={"google_apify": {"enabled": True}, "email_alerts": {"enabled": True}})
        self.write_last_sync(an_offer(), an_offer(UUID_B, "Globex"))
        written = json.dumps(api_v1.boot())
        for private in (TOKEN, ACCOUNT, PASSWORD, "private reason", "Globex", str(self.data_dir)):
            self.assertNotIn(private, written)


class ServerCase(ApiCase):
    """The API as the page reaches it: over HTTP, on a free port of this computer, with the routes, the starting
    data and the words the server really uses."""

    INDEX = '<!doctype html><html><body><!--LISTLARK:BOOT--><script src="/app.js"></script></body></html>'
    BLOCKED = tuple(target for target in ApiCase.BLOCKED if target != "socket.create_connection")   # its own server

    def setUp(self):
        super().setUp()
        web = Path(tempfile.mkdtemp(prefix="listlark-web-", dir=self.data_dir))
        (web / "index.html").write_text(self.INDEX, "utf-8")
        patcher = mock.patch("listlark.paths.web_dir", return_value=web)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = app.Server((app.HOST, 0))
        self.port = self.server.server_port
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self._stop, thread)

    def _stop(self, thread):
        self.server.shutdown()
        self.server.server_close()
        thread.join(5)

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.port}"

    def own(self, **extra):
        """The headers the app's own page sends with a request that changes something."""
        return {"Origin": self.origin, "X-Listlark-Request": "1", **extra}

    def request(self, method, path, headers=None, body=None, host=True):
        """(status, headers of the answer, its body as JSON, or as text when it is not JSON). `headers`: the ones
        sent besides Host (`host`: True for the server's own name, None to send no Host at all, or the value to
        send). `body`: bytes, or something to send as JSON."""
        pairs = list((headers or {}).items())
        if host is not None:
            pairs.insert(0, ("Host", f"127.0.0.1:{self.port}" if host is True else host))
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        if body is not None:
            pairs.append(("Content-Length", str(len(body))))
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in pairs:
                connection.putheader(name, value)
            connection.endheaders(body)
            answer = connection.getresponse()
            content = answer.read().decode("utf-8")
            if answer.getheader("Content-Type", "").startswith("application/json"):
                content = json.loads(content)
            return answer.status, answer.headers, content
        finally:
            connection.close()

    def call(self, method, path, body=None):
        """(status, answer) to a request made as the page makes it."""
        status, _, answer = self.request(method, path, None if method == "GET" else self.own(), body)
        return status, answer


class ThroughTheServerTest(ServerCase):
    def test_reading_routes(self):
        self.assertEqual(self.call("GET", "/api/v1/sync"), (200, IDLE))
        self.assertEqual(self.call("GET", "/api/v1/offers"), (200, NO_SYNC_YET))
        self.assertEqual(self.call("GET", "/api/v1/scoring"),
                         (200, {**NOT_SCORING, "results": NO_RESULTS}))
        status, answer = self.call("GET", "/api/v1/sources")
        self.assertEqual((status, {name: source["enabled"] for name, source in answer["sources"].items()}),
                         (200, {"boards": True, "google_apify": False, "linkedin_apify": False, "email_alerts": False}))
        self.assertEqual(self.call("GET", "/api/v1/store"), (200, {"versions": {}}))
        self.assertEqual(self.call("GET", "/api/v1/store/tracking-notes-v1"), (200, {"value": None, "version": ""}))

    def test_what_goes_wrong_is_answered_with_its_status_and_its_code(self):
        self.assertEqual(self.call("POST", "/api/v1/sync", {"roles": []}), (400, error("no_roles")))
        self.assertEqual(self.call("POST", "/api/v1/read-posting", {}), (400, error("missing_url")))
        self.assertEqual(self.call("POST", "/api/v1/apify-token", {"token": "short"}),
                         (422, error("apify_token_format")))
        self.assertEqual(self.call("POST", "/api/v1/mail-account", {"account": "someone", "password": PASSWORD}),
                         (422, error("mail_account_format")))
        self.assertEqual(self.call("POST", "/api/v1/scoring", {}), (202, NOT_SCORING))
        self.assertEqual(self.call("GET", "/api/v1/store/Tracking"), (400, BAD_REQUEST))
        self.assertEqual(self.call("PUT", "/api/v1/store/tracking-notes-v1", {"value": 7}), (400, BAD_REQUEST))
        self.assertEqual(self.call("PUT", "/api/v1/store/tracking%2Fnotes", {"value": "x"}), (400, BAD_REQUEST))

    def test_what_the_server_itself_refuses_is_a_code_too(self):
        """A route that is not there, a body that is not what it should be, a method nobody answers: under this
        API none of that is said in words either."""
        for method, path in (("GET", "/api/v1/anything-else"), ("POST", "/api/v1/anything-else"), ("GET", "/api/v1"),
                             ("GET", "/api/v1/"), ("GET", "/api/v1/store/"), ("PUT", "/api/v1/offers"),
                             ("DELETE", "/api/v1/sync"), ("GET", "/api/v1/store/a/b"), ("GET", "/api/v1?x=1"),
                             ("GET", "/api/v1/Sync"), ("GET", "/api/v1/offers/")):
            self.assertEqual(self.call(method, path, None if method == "GET" else {}), (404, error("not_found")),
                             (method, path))
        for body in (b"[]", b"{", b'"text"', b"roles=a"):
            self.assertEqual(self.call("POST", "/api/v1/sync", body), (400, BAD_REQUEST), body)
        big = {"url": POSTING, "padding": "x" * 150_000}
        self.assertEqual(self.call("POST", "/api/v1/read-posting", big), (400, BAD_REQUEST))
        status, _, answer = self.request("PATCH", "/api/v1/sync", self.own())
        self.assertEqual((status, answer), (501, BAD_REQUEST))
        self.assertEqual(self.call("GET", "/api/v1/sync?x=1"), (200, IDLE), "a query is not part of the address")

    def test_every_other_address_is_refused_with_a_code_too(self):
        for path in ("/api/anything-else", "/api/v10/sync", "/api/v1x", "/nothing.js"):
            self.assertEqual(self.call("GET", path), (404, error("not_found")), path)
        status, _, answer = self.request("GET", "/api/anything-else", {"Origin": EVIL})
        self.assertEqual((status, answer), (403, error("forbidden")))

    def test_an_unexpected_failure_says_what_happened_without_the_folders_of_the_user(self):
        place = paths.data_dir() / "data" / "companies.json"
        failure = PermissionError(13, "Permission denied", str(place))
        with mock.patch.object(payloads_v1, "sources_payload", side_effect=failure), \
                self.assertLogs("listlark.server", level="ERROR"):
            status, answer = self.call("GET", "/api/v1/sources")
        self.assertEqual((status, list(answer), answer["error"]["code"]), (500, ["error"], "unexpected"))
        detail = answer["error"]["params"]["detail"]
        self.assertTrue(detail.startswith("[Errno 13] Permission denied: '<data>"), detail)
        for folder in (Path.home(), paths.data_dir()):
            self.assertNotIn(str(folder), json.dumps(answer))
        with mock.patch.object(payloads_v1, "sources_payload", side_effect=KeyError), \
                self.assertLogs("listlark.server", level="ERROR"):
            self.assertEqual(self.call("GET", "/api/v1/sources"), (500, error("unexpected", detail="KeyError")))
        self.assertEqual(self.call("GET", "/api/v1/sync"), (200, IDLE), "the server goes on")

    def test_an_error_of_the_app_that_a_route_lets_through_keeps_its_code(self):
        failure = ListlarkError("config_unreadable", file="config.json")
        with mock.patch.object(payloads_v1, "sources_payload", side_effect=failure), \
                self.assertLogs("listlark.server", level="ERROR"):
            self.assertEqual(self.call("GET", "/api/v1/sources"), (500, error("config_unreadable", file="config.json")))

    def test_the_store_round_trip_with_versions(self):
        key, path = "tracking-applications-v1", "/api/v1/store/tracking-applications-v1"
        first, second, stale = '["Acme"]', '["Acme", "Globex"]', '["Acme: interview"]'
        self.assertEqual(self.call("PUT", path, {"value": first, "base": ""}), saved(first))
        self.assertEqual(self.call("PUT", path, {"value": second, "base": version(first)}), saved(second))
        self.assertEqual(self.call("PUT", path, {"value": stale, "base": version(first)}),
                         (409, {**error("store_conflict"), "version": version(second), "value": second}))
        self.assertEqual(self.call("GET", path), (200, {"value": second, "version": version(second)}))
        self.assertEqual(self.call("GET", "/api/v1/store"), (200, {"versions": {key: version(second)}}))
        self.assertEqual(self.call("PUT", path, {"value": second, "base": "whatever"}), saved(second))
        self.assertEqual(self.call("PUT", path, {"value": stale, "base": 7}), (400, BAD_REQUEST))
        self.assertEqual(store.snapshot()[0], {key: second})
        self.assertEqual(self.call("DELETE", path), (200, {"ok": True}))
        self.assertEqual(store.snapshot()[0], {})

    def test_a_saved_value_may_be_bigger_than_other_bodies(self):
        text = '{"notes": "' + "line " * 60_000 + '"}'           # well over the 100 KB other routes accept
        self.assertEqual(self.call("PUT", "/api/v1/store/tracking-notes-v1", {"value": text}), saved(text))
        self.assertEqual(store.snapshot()[0], {"tracking-notes-v1": text})

    def test_a_sync_that_is_running_is_not_started_twice(self):
        sync.status.update(state="syncing", started_at=STARTED, progress=None, error=None, needs_apify_token=False)
        with mock.patch("listlark.sync.run") as run:
            status, answer = self.call("POST", "/api/v1/sync", {"roles": ["Nurse"]})
        self.assertEqual((status, answer), (409, {**error("sync_already_running"), "status": {
            **IDLE, "state": "syncing", "started_at": STARTED}}))
        run.assert_not_called()

    def test_the_page_starts_with_the_neutral_data(self):
        self.call("PUT", "/api/v1/store/tracking-roles-v1", {"value": '["Staff Nurse"]'})
        self.write_last_sync(an_offer())
        status, page = self.call("GET", "/")
        self.assertEqual(status, 200)
        written = json.loads(page.partition("window.__LISTLARK_BOOT__ = ")[2].partition(";</script>")[0])
        self.assertEqual(written, api_v1.boot())
        self.assertEqual((written["api"], written["store"]), (1, {"tracking-roles-v1": '["Staff Nurse"]'}))
        self.assertEqual(written["store_versions"], {"tracking-roles-v1": version('["Staff Nurse"]')})
        self.assertEqual(written["offers"], self.call("GET", "/api/v1/offers")[1])
        self.assertEqual(written["offers"]["offers"][0]["title"], "Staff Nurse")


class GuardsTest(ServerCase):
    """The rules of `listlark.server.security` come before every route of this API too: only the app's own page, on
    this computer, may read anything or start anything."""

    READING = ("/api/v1/sync", "/api/v1/offers", "/api/v1/sources", "/api/v1/scoring", "/api/v1/store",
               "/api/v1/store/tracking-notes-v1", "/api/v1/settings", "/api/v1/countries", "/api/v1/replies",
               "/api/v1/service")
    KEY = "tracking-notes-v1"

    def setUp(self):
        super().setUp()
        store.put(self.KEY, "private note")
        self.write_last_sync(an_offer())
        for target in ("listlark.sync.run", "listlark.scoring.runner.launch", "listlark.sources.apify.call",
                       "listlark.sources.email_alerts.search", "listlark.offers.reader.read",
                       "listlark.schedule.runner.start", "listlark.schedule.notify.send", "listlark.replies.mailbox.test",
                       "listlark.replies.runner.start", "listlark.service_macos.enable", "listlark.service_linux.enable",
                       "listlark.service_windows.enable", "listlark.server.app.stop_soon"):
            patcher = mock.patch(target, side_effect=AssertionError(f"a refused request reached {target}"))
            patcher.start()
            self.addCleanup(patcher.stop)

    def changes(self):
        """A request to every route that changes or starts something, with a body it would accept."""
        return (("POST", "/api/v1/sync", {"roles": ["Nurse"]}), ("POST", "/api/v1/scoring", {}),
                ("POST", "/api/v1/apify-token", {"token": TOKEN}),
                ("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD}),
                ("POST", "/api/v1/read-posting", {"url": POSTING}),
                ("PUT", f"/api/v1/store/{self.KEY}", {"value": "replaced"}),
                ("DELETE", f"/api/v1/store/{self.KEY}", None),
                ("PUT", "/api/v1/settings", {"search": {"without_salary": "hide"}, "setup": {"completed": True},
                                             "sources": {"google_apify": {"enabled": True}}}),
                # the route of the macOS job: refused before its key is even looked at
                ("POST", "/api/v1/schedule/run", {}), ("POST", "/api/v1/service/stop", {}),
                ("PUT", "/api/v1/service", {"enabled": True}), ("POST", "/api/v1/service/quit", {}),
                # the sample notice of the settings page: nothing is shown, and the language is not kept
                ("POST", "/api/v1/schedule/notice-test", {"language": "de"}),
                # the replies of employers: switched on, read now, taken by the page, and a mailbox of their own
                ("PUT", "/api/v1/replies", {"enabled": True}), ("POST", "/api/v1/replies/read", {}),
                ("POST", "/api/v1/replies/handled", {"ids": []}),
                ("POST", "/api/v1/replies/mailbox", {"account": ACCOUNT, "password": PASSWORD}),
                ("DELETE", "/api/v1/replies/mailbox", None))

    def assertRefused(self, answer, what=""):
        status, headers, body = answer
        self.assertEqual((status, body), (403, error("forbidden")), what)
        self.assertEqual([name for name in headers if name.lower().startswith("access-control-")], [], what)
        self.assertNotIn("private note", json.dumps(body), what)

    def assertNothingHappened(self):
        self.assertEqual(store.snapshot()[0], {self.KEY: "private note"})
        self.assertEqual(sync.status["state"], "idle")
        self.assertIsNone(config.secret("apify_token"))
        self.assertIsNone(config.secret("email"))
        self.assertIsNone(config.secret("replies_email"))
        self.assertFalse(paths.config_file().exists())

    def test_the_route_table_has_no_route_these_tests_do_not_try(self):
        tried = {("GET", path.replace(self.KEY, "<key>")) for path in self.READING}
        tried |= {(method, path.replace(self.KEY, "<key>")) for method, path, _ in self.changes()}
        # The routes of the AI go through the same checks: tests/test_api_ai_v1.py tries every one of them
        self.assertEqual(tried, set(api_v1.routes()) - set(api_ai_v1.routes()))

    def test_the_page_itself_may_read_and_change(self):
        for path in self.READING:
            for headers in (None, {"Origin": self.origin}, {"Sec-Fetch-Site": "same-origin"}):
                self.assertEqual(self.request("GET", path, headers)[0], 200, (path, headers))
        without_origin = {"X-Listlark-Request": "1", "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.request("PUT", f"/api/v1/store/{self.KEY}", without_origin, {"value": "a"})[0], 200)
        self.assertEqual(self.request("PUT", f"/api/v1/store/{self.KEY}", self.own(), {"value": "b"})[0], 200)
        self.assertEqual(self.request("POST", "/api/v1/scoring", self.own(), {})[0], 202)
        self.assertEqual(store.snapshot()[0], {self.KEY: "b"})

    def test_nothing_is_read_from_another_name_another_site_or_a_file(self):
        cases = {
            "another name that points here": {"host": "evil.example"},
            "that name with this port": {"host": f"evil.example:{self.port}"},
            "the other name of this computer": {"host": f"localhost:{self.port}"},
            "no host at all": {"host": None},
            "another site": {"headers": {"Origin": EVIL}},
            "a file opened from disk": {"headers": {"Origin": "null"}},
            "another port": {"headers": {"Origin": f"http://127.0.0.1:{self.port + 1}"}},
            "the page under its other name": {"headers": {"Origin": f"http://localhost:{self.port}"}},
            "a script or a frame of another site": {"headers": {"Sec-Fetch-Site": "cross-site"}},
            "a site of the same family": {"headers": {"Sec-Fetch-Site": "same-site"}},
        }
        for what, case in cases.items():
            for path in self.READING:
                answer = self.request("GET", path, case.get("headers"), host=case.get("host", True))
                self.assertRefused(answer, (what, path))

    def test_nothing_is_changed_or_started_without_the_proofs_of_the_page(self):
        cases = {
            "no request header": {"Origin": self.origin},
            "wrong request header": self.own(**{"X-Listlark-Request": "yes"}),
            "no origin at all": {"X-Listlark-Request": "1"},
            "typed by the user is not enough": {"X-Listlark-Request": "1", "Sec-Fetch-Site": "none"},
            "a file opened from disk": self.own(Origin="null"),
            "another site": self.own(Origin=EVIL),
            "another port": self.own(Origin=f"http://127.0.0.1:{self.port + 1}"),
            "the other name of the server": self.own(Origin=f"http://localhost:{self.port}"),
            "own origin, but the browser says cross-site": self.own(**{"Sec-Fetch-Site": "cross-site"}),
            "a plain form from another site": {"Origin": EVIL, "Content-Type": "application/x-www-form-urlencoded"},
            "a text/plain form with a JSON body": {"Origin": EVIL, "Content-Type": "text/plain"},
        }
        for what, headers in cases.items():
            for method, path, body in self.changes():
                self.assertRefused(self.request(method, path, headers, body), (what, method, path))
        host = f"localhost:{self.port}"
        for method, path, body in self.changes():
            answer = self.request(method, path, self.own(Origin=f"http://{host}"), body, host=host)
            self.assertRefused(answer, ("under the other name", method, path))
        self.assertNothingHappened()

    def test_a_refusal_does_not_say_which_rule_it_was(self):
        with self.assertLogs("listlark.server", level="WARNING") as logs:
            answers = [self.request("GET", "/api/v1/offers", {"Origin": EVIL}),
                       self.request("GET", "/api/v1/offers", host="evil.example"),
                       self.request("POST", "/api/v1/sync", {"Origin": self.origin}, {"roles": ["Nurse"]})]
        for answer in answers:
            self.assertEqual(answer[2], {"error": {"code": "forbidden", "params": {}}})
        self.assertEqual([record.getMessage() for record in logs.records], [
            "Refused GET /api/v1/offers (origin)", "Refused GET /api/v1/offers (host)",
            "Refused POST /api/v1/sync (request_header)"], "the log does say it")

    def test_a_preflight_is_always_refused(self):
        preflight = {"Origin": EVIL, "Access-Control-Request-Method": "PUT",
                     "Access-Control-Request-Headers": "content-type, x-listlark-request"}
        for headers in (None, preflight, {**preflight, "Origin": self.origin}):
            for path in ("/api/v1/sync", f"/api/v1/store/{self.KEY}", "/api/v1/offers"):
                self.assertRefused(self.request("OPTIONS", path, headers), (headers, path))

    def test_refused_before_the_route_is_even_looked_up(self):
        self.assertRefused(self.request("POST", "/api/v1/does-not-exist", {"Origin": EVIL}, {}))
        self.assertEqual(self.request("POST", "/api/v1/does-not-exist", self.own(), {})[::2], (404, error("not_found")))

    def test_every_answer_carries_the_headers_of_the_server_and_none_for_other_sites(self):
        answers = [self.request("GET", "/api/v1/offers", {"Origin": self.origin}),
                   self.request("GET", "/api/v1/offers", {"Origin": EVIL}),
                   self.request("PUT", f"/api/v1/store/{self.KEY}", self.own(), {"value": "private note"}),
                   self.request("PUT", f"/api/v1/store/{self.KEY}", self.own(), {"value": "x", "base": "0"}),
                   self.request("POST", "/api/v1/sync", self.own(), {"roles": []}),
                   self.request("GET", "/api/v1/nothing"), self.request("OPTIONS", "/api/v1/sync", {"Origin": EVIL})]
        self.assertEqual([status for status, _, _ in answers], [200, 403, 200, 409, 400, 404, 403])
        for status, headers, _ in answers:
            self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8", status)
            for name, value in (("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                                ("Cross-Origin-Resource-Policy", "same-origin"), ("Cache-Control", "no-store")):
                self.assertEqual(headers.get_all(name), [value], (status, name))
            names = [name.lower() for name in headers]
            self.assertEqual([n for n in names if n.startswith("access-control-") or n == "timing-allow-origin"], [])


class NoWordsTest(ApiCase):
    """Nothing of this API is said in a language: every name is English, and what a person reads is a code."""

    def answers(self):
        """An answer of every route, in a state where everything that can be said is said."""
        self.configure(search={"location": SAMPLE_LOCATION, "excluded_companies": [{"name": "Initech", "reason": "x"}]})
        unexpected = {"code": "unexpected", "params": {"detail": "boom"}}
        self.write_last_sync(
            an_offer(), an_offer(UUID_B, "Globex", location_fit="no", location_reason="remote_not_from_home",
                                 also_at=[{"id": "linkedin:1", "site": "linkedin", "url": "https://example.com/1"}]),
            google_error={"code": "google_search_failed", "params": {"detail": "TIMED-OUT"}}, incomplete=True,
            email={"sites": {"linkedin": {"mails": 2, "offers": 7}},
                   "error": {"code": "mail_unreachable", "params": {}}},
            linkedin={"new": 0, "offers": 0, "incomplete": True, "error": unexpected},
            apify_credit={"used": 1.5, "max": 5.0}, skipped_sources={"email_alerts": "mail_account"})
        keep({f"ashby:{UUID_A}": fit_entry(missing="A degree")}, {"acme": reputation_entry()})
        sync.status.update(state="syncing", started_at=STARTED, needs_apify_token=True, error=unexpected, progress={
            "phase": "reading", "google_pages": 4, "done": 30, "total": 120, "linkedin_done": 2, "linkedin_total": 6})
        runner.status.update(state="error", phase="companies", done=1, total=2, failures=1, reason="limit",
                             error={"code": "ai_limit", "params": {"detail": "weekly limit"}})
        store.put("tracking-notes-v1", "[]")
        found = {"data": {"company": "Acme", "title": "Staff Nurse", "location": "Lisbon", "work_mode": "hybrid",
                          "salary": dict(SALARY), "logo": "https://example.com/logo.png", "source": "company_site",
                          "link": POSTING}, "origin": "job_data"}
        arrived = {"joppy": {"mails": 1, "offers": 3}}
        with mock.patch("listlark.offers.reader.read", return_value=found), \
                mock.patch("listlark.sources.apify.call", side_effect=ApifyError("apify_error", detail="503")), \
                mock.patch("listlark.sources.email_alerts.search", return_value=([], arrived)):
            return [
                ask("GET", "/api/v1/sync"), ask("POST", "/api/v1/sync", {"roles": ["Nurse"]}),
                ask("POST", "/api/v1/sync", {}), ask("GET", "/api/v1/offers"), ask("GET", "/api/v1/sources"),
                ask("GET", "/api/v1/scoring"), ask("POST", "/api/v1/scoring"),
                ask("POST", "/api/v1/apify-token", {"token": TOKEN}),
                ask("POST", "/api/v1/mail-account", {"account": ACCOUNT, "password": PASSWORD}),
                ask("POST", "/api/v1/read-posting", {"url": POSTING}), ask("POST", "/api/v1/read-posting", {}),
                ask("GET", "/api/v1/store"), ask("GET", "/api/v1/store/tracking-notes-v1"),
                ask("PUT", "/api/v1/store/tracking-notes-v1", {"value": "[1]", "base": "0"}),
                ask("PUT", "/api/v1/store/tracking-notes-v1", {"value": "[1]"}),
                ask("DELETE", "/api/v1/store/tracking-notes-v1"), (200, {**api_v1.boot(), "store": {}, "ui": {}}),
            ]

    # Objects whose keys are data themselves (a role, the key of a saved value) and not names of this API. The
    # results of the meters, keyed by offer, are another one: see `names`
    KEYED_BY_DATA = ("synonyms", "versions", "store_versions", "store")
    def names(self, value, inside=None, above=None):
        """Every name in an answer: its keys, and those of whatever is inside it."""
        if isinstance(value, dict):
            data = inside in self.KEYED_BY_DATA or above == "results"
            for key, item in value.items():
                if not data:
                    yield key
                yield from self.names(item, key, inside)
        elif isinstance(value, list):
            for item in value:
                yield from self.names(item, inside, above)

    def test_every_name_is_written_the_same_way(self):
        answers = self.answers()
        self.assertEqual([status for status, _ in answers], [200, 409, 400, 200, 200, 200, 202, 422, 200, 200, 400,
                                                             200, 200, 409, 200, 200, 200])
        names = {name for _, payload in answers for name in self.names(payload)}
        for name in names:
            self.assertRegex(name, r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
        self.assertLessEqual({"state", "started_at", "offers", "sources", "results", "value", "versions", "api",
                              "location_reason", "sections", "missing", "code", "params"}, names)

    def test_the_module_that_gives_shape_starts_nothing(self):
        """It does not look at how the sync or the meters are doing either: whoever calls it passes that in."""
        for node in ast.walk(ast.parse(Path(payloads_v1.__file__).read_text("utf-8"))):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    self.assertNotIn(alias.name, ("sync", "runner", "reader"))


class CodesTest(DataDirCase):
    """The codes the page has to have words for: whoever adds one to the app finds out here."""

    PACKAGE = paths.package_dir()
    RAISERS = {"ListlarkError": 0, "ReadError": 0, "OfferClosed": 0, "ApifyError": 0, "MailError": 0, "AIError": 1,
               "ConfirmationNeeded": 0}

    @staticmethod
    def texts(node):
        return [found.value for found in ast.walk(node) if isinstance(found, ast.Constant)
                and isinstance(found.value, str)]

    def codes_in_the_app(self):
        """Every code the package raises, stores or answers with: the first text given to an error (the second one
        for an AI error), the text under "code" in an object written by hand, and what the routes answer."""
        found = set()
        for file in sorted(self.PACKAGE.rglob("*.py")):
            for node in ast.walk(ast.parse(file.read_text("utf-8"))):
                if isinstance(node, ast.Call):
                    name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                    if name in self.RAISERS and len(node.args) > self.RAISERS[name]:
                        found.update(self.texts(node.args[self.RAISERS[name]]))
                    elif name == "OfferClosed":
                        found.add(OfferClosed().code)
                    elif name == "__init__" and node.args:               # an error class that fixes its own code
                        found.update(self.texts(node.args[0]))
                    elif name == "refused" and node.args:
                        found.update(self.texts(node.args[0]))
                elif isinstance(node, ast.Dict):
                    for key, value in zip(node.keys, node.values):
                        if isinstance(key, ast.Constant) and key.value == "code":
                            found.update(self.texts(value))
        return found

    def test_every_code_of_the_app_is_listed(self):
        every = API_CODES + INNER_CODES
        self.assertEqual(sorted(self.codes_in_the_app()), sorted(every))
        self.assertEqual(len(set(every)), len(every))
        # The catalogue of the AI layer lists all of its codes, with the details each one carries
        self.assertEqual(sorted(ai_codes.CODES), sorted(AI_CODES))

    def named_in(self, prefix):
        """{code: the details its sentence names}, from the English texts of the page whose key starts with `prefix`."""
        texts = (paths.package_dir().parent / "web" / "js" / "i18n" / "en.js").read_text("utf-8")
        return {code: sorted(set(re.findall(r"\{(\w+)\}", text)))
                for code, text in re.findall(rf"^  '{re.escape(prefix)}\.(\w+)': (.+),$", texts, re.M)}

    def test_the_details_each_code_comes_with(self):
        """What the sentences of the page count on (the codes of the AI layer list theirs in `listlark.ai.codes`)."""
        details = {"host_not_found": ["host"], "blocked": ["status"], "http_error": ["status"],
                   "connection_failed": ["host"], "apify_no_credit": ["detail"], "apify_error": ["detail"],
                   "google_search_failed": ["detail"], "config_unreadable": ["file"], "file_unreadable": ["file"],
                   "location_profile_invalid": ["key"], "unexpected": ["detail"], "reader_unexpected": ["detail"]}
        named = self.named_in("errors")
        for code in set(API_CODES) - set(ai_codes.CODES):
            self.assertEqual(named[code], details.get(code, []), code)

    def test_why_an_offer_may_not_fit_is_said_with_the_places_of_the_profile(self):
        named = self.named_in("offers.reason")
        for code in REASON_CODES:
            self.assertLessEqual(set(named[code]), set(payloads_v1.LABELS), code)
