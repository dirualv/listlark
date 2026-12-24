"""A sync, with every source and every reader replaced: nothing here leaves the computer."""

import json
import logging
import threading
import time
from pathlib import Path
from unittest import mock

from listlark import config, jsonstore, paths, sources, sync
from listlark.errors import ApifyError, MailError, ReadError
from listlark.offers import links, location, readers
from listlark.profile import profile
from listlark.scoring import runner

from .support import SAMPLE_LOCATION, DataDirCase, at, freeze_time, unreadable
from .test_scoring import BALANCE, PROFILE, FakeAI

TOKEN = "apify_api_InventedTokenForTests0001"
MAILBOX = {"account": "alerts@example.com", "password": "abcdefghijklmnop"}
ROLES = ["Staff Nurse", "Lawyer"]
NOW = at(2026, 3, 10, 9, 30)
STARTED = "2026-03-10T09:30:00+01:00"
LONG = "Looking after patients on the ward. " * 12         # long enough to count as a description

UUID_A = "11111111-2222-3333-4444-555555555555"
UUID_B = "66666666-7777-8888-9999-000000000000"
ASHBY_A = f"https://jobs.ashbyhq.com/acme/{UUID_A}"
ASHBY_B = f"https://jobs.ashbyhq.com/globex/{UUID_B}"
LEVER_A = f"https://jobs.lever.co/initech/{UUID_A}"


def no_network(testcase):
    """Whatever a test forgets to replace fails at once instead of going out."""
    for target in ("socket.create_connection", "socket.getaddrinfo", "urllib.request.urlopen", "listlark.http.urlopen"):
        patcher = mock.patch(target, side_effect=AssertionError("a test tried to use the network"))
        patcher.start()
        testcase.addCleanup(patcher.stop)


def quiet(testcase, name="listlark.sync"):
    """What a sync reports is not what these tests look at, and failures are provoked on purpose."""
    logger = logging.getLogger(name)
    testcase.addCleanup(logger.setLevel, logger.level)
    logger.setLevel(logging.CRITICAL)


def candidate(url, title="Staff Nurse", roles=("Staff Nurse",), **more):
    return {**links.identify(url), "listed_title": title, "roles": list(roles), **more}


def linkedin_candidate(number, title="Staff Nurse", roles=("Staff Nurse",), **more):
    return candidate(f"https://www.linkedin.com/jobs/view/{number}/", title, roles, **more)


def read(c, **changes):
    """What reading a candidate would give: an offer made up from the candidate itself."""
    public = c.get("public") or {}
    return {"id": c["id"], "url": c["url"], "site": c["site"], "title": c.get("listed_title", ""),
            "company": public.get("company") or c.get("company", "").title(), "work_mode": "remote",
            "locations": ["Lisbon"], "salary": None, "logo_url": "", "posted_date": "2026-03-10", "posted_at": "",
            "location_fit": "yes", "location_reason": "", "is_english": True, "roles": list(c.get("roles") or []),
            "role_match": True, "description": public.get("description", LONG), **changes}


class SyncCase(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        no_network(self)
        quiet(self)
        self.addCleanup(sync.status.update, state="idle", progress=None, started_at=None, error=None,
                        needs_apify_token=False)
        sync.status.update(state="syncing", progress=None, started_at=STARTED, error=None, needs_apify_token=False)

        self.changes = {}               # offer id → what reading it says differently
        self.closed = set()             # offer ids that are not published any more
        self.candidates_read = []
        self.google = self.patch("listlark.sources.google.search", return_value=([], False))
        self.boards = self.patch("listlark.sources.boards.search", return_value=([], 0))
        self.note_companies = self.patch("listlark.sources.boards.note_companies")
        self.linkedin = self.patch("listlark.sources.linkedin.search",
                                   return_value=([], {"new": 0, "offers": 0, "incomplete": False, "error": None}, {}))
        self.email = self.patch("listlark.sources.email_alerts.search", return_value=([], {}))
        self.dates = self.patch("listlark.sources.linkedin.dates", return_value={})
        self.credit = self.patch("listlark.sources.apify.credit", return_value={"used": 1.25, "max": 5.0})
        self.fill_logos = self.patch("listlark.offers.logos.fill")
        self.patch("listlark.offers.readers.complete_all", side_effect=self.complete_all)
        self.meters = self.patch("listlark.scoring.runner.after_sync")

    def patch(self, target, **how):
        patcher = mock.patch(target, **how)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def complete_all(self, candidates, progress=lambda done, total: None):
        self.candidates_read = [dict(c) for c in candidates]
        progress(0, len(candidates))
        offers = [read(c, **self.changes.get(c["id"], {})) for c in candidates if c["id"] not in self.closed]
        progress(len(candidates), len(candidates))
        return offers, len(candidates) - len(offers)

    def everything_on(self):
        self.configure(sources={name: {"enabled": True} for name in ("boards", "google_apify", "linkedin_apify",
                                                                     "email_alerts")})
        config.set_secret("apify_token", TOKEN)
        config.set_secret("email", MAILBOX)

    def stored(self, name=paths.OFFERS):
        return jsonstore.read(paths.state_file(name), None)


class CleanRoles(DataDirCase):
    def test_roles_are_cleaned_and_not_repeated(self):
        raw = ["Senior Staff Nurse", "staff nurse (m/w/d)", ' "Lawyer" (night) ', "x", "y" * 61, 7, None]
        # Whatever is sent is read as text; a name of one letter, or longer than 60, is not a role
        self.assertEqual(sync.clean_roles(raw), ["Staff Nurse", "Lawyer night", "None"])

    def test_anything_that_is_not_a_list_gives_no_roles(self):
        for raw in (None, "Staff Nurse", {"a": 1}, 3):
            self.assertEqual(sync.clean_roles(raw), [])

    def test_not_more_roles_than_the_settings_allow(self):
        raw = [f"Role {n}" for n in range(40)]
        self.assertEqual(len(sync.clean_roles(raw)), 15)
        self.configure(search={"max_roles": 3})
        self.assertEqual(sync.clean_roles(raw), ["Role 0", "Role 1", "Role 2"])
        self.configure(search={"max_roles": "many"})        # a setting that makes no sense: the default
        self.assertEqual(len(sync.clean_roles(raw)), 15)

    def test_a_name_without_a_letter_or_a_digit_is_not_a_role(self):
        # Every offer would be "one of it", and a paid search would be started for it
        self.assertEqual(sync.clean_roles(["&&", "++", "--", "...", "!!", "__", "C++", "3D Artist", "R&D", "Ñu"]),
                         ["C++", "3D Artist", "R&D", "Ñu"])


class Start(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        self.addCleanup(sync.status.update, state="idle", progress=None, started_at=None, error=None,
                        needs_apify_token=False)
        sync.status.update(state="idle", progress=None, started_at=None, error="old", needs_apify_token=True)
        self.ran = threading.Event()
        self.roles = None
        patcher = mock.patch("listlark.sync.run", side_effect=self.run_instead)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_instead(self, roles, skip=()):
        self.roles, self.skip = roles, skip
        self.ran.set()

    def test_without_roles_nothing_starts(self):
        outcome, status = sync.start(["x", ""])
        self.assertEqual(outcome, "no_roles")
        self.assertEqual(status["state"], "idle")
        self.assertFalse(self.ran.is_set())
        self.assertFalse(sync.is_running())

    def test_a_sync_starts_in_the_background_with_the_clean_roles(self):
        outcome, status = sync.start(["Senior Staff Nurse", "Lawyer"])
        self.assertEqual(outcome, "started")
        self.assertEqual(status, {"state": "syncing", "progress": None, "started_at": STARTED, "error": None,
                                  "needs_apify_token": False})
        self.assertIsNot(status, sync.status)
        self.assertTrue(self.ran.wait(5))
        self.assertEqual(self.roles, ["Staff Nurse", "Lawyer"])
        self.assertEqual(self.skip, (), "the page's sync leaves no source out")
        self.assertTrue(sync.is_running())          # until the worker says how it ended

    def test_the_automatic_sync_can_leave_sources_out(self):
        self.assertEqual(sync.start(["Lawyer"], skip=["google_apify", "linkedin_apify"])[0], "started")
        self.assertTrue(self.ran.wait(5))
        self.assertEqual(self.skip, ("google_apify", "linkedin_apify"))

    def test_only_one_sync_at_a_time(self):
        sync.status.update(state="syncing", started_at="2026-03-10T09:00:00+01:00")
        outcome, status = sync.start(["Lawyer"])
        self.assertEqual(outcome, "already_running")
        self.assertEqual(status["started_at"], "2026-03-10T09:00:00+01:00")
        self.assertFalse(self.ran.is_set())

    def test_no_apify_token_is_needed_to_start(self):
        self.assertIsNone(config.secret("apify_token"))
        self.assertEqual(sync.start(["Lawyer"])[0], "started")
        self.assertTrue(self.ran.wait(5))

    def test_if_the_worker_cannot_be_started_the_status_is_left_as_it_was(self):
        before = dict(sync.status)
        with mock.patch("threading.Thread.start", side_effect=RuntimeError("can't start new thread")):
            with self.assertRaises(RuntimeError):
                sync.start(["Lawyer"])
        self.assertEqual(sync.status, before)
        self.assertFalse(sync.is_running())
        self.assertEqual(sync.start(["Lawyer"])[0], "started")          # and the next one can start
        self.assertTrue(self.ran.wait(5))


class NeverStuck(DataDirCase):
    """Whatever happens, a sync that was started ends: it is never left "syncing" for ever."""

    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        no_network(self)
        quiet(self)
        self.addCleanup(sync.status.update, state="idle", progress=None, started_at=None, error=None,
                        needs_apify_token=False)
        sync.status.update(state="idle", progress=None, started_at=None, error=None, needs_apify_token=False)
        patcher = mock.patch("listlark.sources.boards.search", return_value=([], 0))
        patcher.start()
        self.addCleanup(patcher.stop)

    def finished(self):
        deadline = time.monotonic() + 10
        while sync.is_running() and time.monotonic() < deadline:
            time.sleep(0.005)
        return sync.status["state"]

    def test_a_limit_of_age_that_makes_no_sense(self):
        for value in ("24", None, [24], {"hours": 24}, float("inf"), 1e9, True, 0, -5):
            paths.config_file().write_text(json.dumps({"search": {"max_age_hours": value}}), "utf-8")
            config.reset_cache()
            self.assertEqual(sync.start(ROLES)[0], "started", value)
            self.assertEqual(self.finished(), "error", value)
            self.assertEqual(sync.status["error"], {"code": "no_recent_offers", "params": {}}, value)

    def test_sections_of_the_settings_that_are_not_objects(self):
        for settings in ({"search": None}, {"search": []}, {"search": "x", "sources": {"boards": {"enabled": True}}}):
            paths.config_file().write_text(json.dumps(settings), "utf-8")
            config.reset_cache()
            self.assertEqual(sync.start(ROLES)[0], "started", settings)
            self.assertEqual(self.finished(), "error", settings)
            self.assertEqual(sync.status["error"]["code"], "no_recent_offers", settings)

    def test_whatever_fails_first_is_an_error_and_not_a_dead_worker(self):
        for target in ("listlark.timeutil.first_day", "listlark.timeutil.now_iso", "listlark.sources.active",
                       "listlark.config.problem"):
            sync.status.update(state="syncing", started_at=None, error=None)
            with mock.patch(target, side_effect=RuntimeError("odd")):
                sync.run(ROLES)
            self.assertEqual((sync.status["state"], sync.status["progress"]), ("error", None), target)
            self.assertEqual(sync.status["error"], {"code": "unexpected", "params": {"detail": "odd"}}, target)


class NoSources(SyncCase):
    def test_with_every_source_off_the_sync_says_so(self):
        self.configure(sources={"boards": {"enabled": False}})
        sync.run(ROLES)
        self.assertEqual(sync.status, {"state": "error", "progress": None, "started_at": STARTED,
                                       "error": {"code": "no_sources", "params": {}}, "needs_apify_token": False})
        self.boards.assert_not_called()
        self.assertIsNone(self.stored())

    def test_sources_switched_on_without_their_token_say_what_is_missing(self):
        self.configure(sources={"boards": {"enabled": False}, "google_apify": {"enabled": True},
                                "linkedin_apify": {"enabled": True}, "email_alerts": {"enabled": True}})
        sync.run(ROLES)                             # no token and no mailbox
        self.assertEqual(sync.status, {"state": "error", "progress": None, "started_at": STARTED,
                                       "error": {"code": "apify_token_missing", "params": {}},
                                       "needs_apify_token": True})         # the page asks for the token
        for source in (self.google, self.linkedin, self.email):
            source.assert_not_called()
        self.assertIsNone(self.stored())

    def test_one_apify_source_alone_asks_for_the_token_too(self):
        self.configure(sources={"boards": {"enabled": False}, "linkedin_apify": {"enabled": True}})
        sync.run(ROLES)
        self.assertEqual((sync.status["error"]["code"], sync.status["needs_apify_token"]),
                         ("apify_token_missing", True))

    def test_the_mail_alerts_switched_on_without_a_mailbox(self):
        self.configure(sources={"boards": {"enabled": False}, "email_alerts": {"enabled": True}})
        sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "mail_account_missing", "params": {}})
        self.assertIs(sync.status["needs_apify_token"], False)
        self.email.assert_not_called()

    def test_a_switch_that_does_not_say_true_is_off(self):
        self.configure(sources={"boards": {"enabled": "false"}, "google_apify": {"enabled": "yes"}})
        sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "no_sources", "params": {}})
        self.boards.assert_not_called()


class SkippedSources(SyncCase):
    def test_the_ones_that_can_run_do_and_the_others_are_noted(self):
        self.configure(sources={"google_apify": {"enabled": True}, "email_alerts": {"enabled": True}})
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        logging.getLogger("listlark.sync").setLevel(logging.INFO)
        with self.assertLogs("listlark.sync", logging.INFO) as logged:
            sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertIs(sync.status["needs_apify_token"], False)
        data = self.stored()
        self.assertEqual(data["sources"], ["boards"])
        self.assertEqual(data["skipped_sources"], {"google_apify": "apify_token", "email_alerts": "mail_account"})
        skipped = [line for line in logged.output if "left out" in line]
        self.assertEqual(len(skipped), 1)
        self.assertIn("apify_token (google_apify), mail_account (email_alerts)", skipped[0])
        for source in (self.google, self.email, self.credit):
            source.assert_not_called()

    def test_with_everything_it_needs_nothing_is_skipped(self):
        self.everything_on()
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES)
        self.assertEqual(self.stored()["skipped_sources"], {})


class BeforeAnythingIsContacted(SyncCase):
    def setUp(self):
        super().setUp()
        self.everything_on()
        self.boards.return_value = ([candidate(ASHBY_A)], 0)

    def nothing_was_contacted(self):
        for source in (self.google, self.boards, self.linkedin, self.email, self.credit):
            source.assert_not_called()
        self.assertIsNone(self.stored())

    def test_a_settings_file_that_cannot_be_read_stops_the_sync(self):
        # The defaults would be in force, and those switch on a source the user may have switched off
        paths.config_file().write_text('{"sources": {"boards": {"enabled": false}},}', "utf-8")
        config.reset_cache()
        logging.getLogger("listlark.config").setLevel(logging.CRITICAL)
        self.addCleanup(logging.getLogger("listlark.config").setLevel, logging.NOTSET)
        sync.run(ROLES)
        self.assertEqual(sync.status, {"state": "error", "progress": None, "started_at": STARTED,
                                       "error": {"code": "config_unreadable", "params": {"file": "config.json"}},
                                       "needs_apify_token": False})
        self.nothing_was_contacted()

    def test_unreadable_secrets_stop_it_too(self):
        paths.secrets_file().write_text("{", "utf-8")
        config.reset_cache()
        logging.getLogger("listlark.config").setLevel(logging.CRITICAL)
        self.addCleanup(logging.getLogger("listlark.config").setLevel, logging.NOTSET)
        sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "config_unreadable", "params": {"file": "secrets.json"}})
        self.nothing_was_contacted()

    def test_a_file_of_other_syncs_that_cannot_be_read_stops_it_before_anything_is_paid_for(self):
        for name in sync.KEPT:
            with self.subTest(name):
                jsonstore.write(paths.state_file(name), {"something": {}})
                readable_again = unreadable(self, name)
                sync.status["started_at"] = None
                sync.run(ROLES)
                self.assertEqual(sync.status["error"], {"code": "file_unreadable", "params": {"file": name}})
                for source in (self.google, self.boards, self.linkedin, self.email, self.credit):
                    source.assert_not_called()
                readable_again()

    def test_a_location_profile_with_a_broken_pattern_stops_the_sync(self):
        logging.getLogger("listlark.offers.location").setLevel(logging.CRITICAL)
        self.addCleanup(logging.getLogger("listlark.offers.location").setLevel, logging.NOTSET)
        self.configure(search={"location": {**SAMPLE_LOCATION, "region": "(europe"}})
        sync.run(ROLES)
        self.assertEqual(sync.status, {"state": "error", "progress": None, "started_at": STARTED,
                                       "error": {"code": "location_profile_invalid", "params": {"key": "region"}},
                                       "needs_apify_token": False})
        self.nothing_was_contacted()

    def test_a_good_profile_lets_it_run(self):
        self.configure(search={"location": SAMPLE_LOCATION})
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")


class OnlyTheFreeSource(SyncCase):
    """The default settings: company boards only, no account of any kind."""

    def test_the_boards_alone_make_a_sync(self):
        self.boards.return_value = ([candidate(ASHBY_A, listed_at="2026-03-10T08:00:00+00:00")], 2)
        sync.run(ROLES)
        self.assertEqual(sync.status, {"state": "done", "progress": None, "started_at": STARTED, "error": None,
                                       "needs_apify_token": False})
        for source in (self.google, self.linkedin, self.email, self.credit):
            source.assert_not_called()
        roles, since, path, progress = self.boards.call_args.args
        self.assertEqual((roles, since, path), (ROLES, "2026-03-03", paths.state_file(paths.COMPANIES)))

        data = self.stored()
        self.assertEqual(list(data), ["updated_at", "roles", "location", "offers", "closed_count", "too_old_count",
                                      "max_age_hours", "incomplete", "google_error", "unread_boards",
                                      "boards_error", "email", "linkedin", "apify_credit", "synonyms", "sources",
                                      "skipped_sources"])
        self.assertEqual({k: v for k, v in data.items() if k != "offers"}, {
            "updated_at": STARTED, "roles": ROLES, "location": location.fingerprint(), "closed_count": 0,
            "too_old_count": 0, "max_age_hours": 168, "incomplete": False, "google_error": None, "unread_boards": 2,
            "boards_error": None, "email": None, "linkedin": None, "apify_credit": None,
            "synonyms": {"Staff Nurse": [], "Lawyer": []}, "sources": ["boards"], "skipped_sources": {}})
        (offer,) = data["offers"]
        self.assertEqual(offer["id"], f"ashby:{UUID_A}")
        self.assertEqual(offer["also_at"], [])
        self.assertIs(offer["is_new"], False)       # the first sync flags nothing: everything would be new
        self.assertNotIn("description", offer)

    def test_run_on_its_own_notes_when_it_started(self):
        sync.status.update(started_at=None)
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES)
        self.assertEqual((sync.status["started_at"], self.stored()["updated_at"]), (STARTED, STARTED))

    def test_a_token_that_is_there_is_not_used_while_its_sources_are_off(self):
        config.set_secret("apify_token", TOKEN)
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES)
        self.credit.assert_not_called()
        self.assertIsNone(self.stored()["apify_credit"])


class EverySource(SyncCase):
    def setUp(self):
        super().setUp()
        self.everything_on()

    def test_each_source_is_asked_with_what_it_needs(self):
        self.google.return_value = ([{"role": "Lawyer", "title": "Lawyer - Acme", "url": ASHBY_A}], False)
        sync.run(ROLES)
        self.assertEqual(self.google.call_args.args[:2], (ROLES, TOKEN))
        self.assertEqual(self.linkedin.call_args.args[:3], (ROLES, TOKEN, paths.state_file(paths.LINKEDIN)))
        self.assertEqual(self.email.call_args.args, (MAILBOX["account"], MAILBOX["password"]))
        self.assertEqual(self.email.call_args.kwargs, {"roles": ROLES, "since": "2026-03-03"})
        self.credit.assert_called_once_with(TOKEN)
        data = self.stored()
        self.assertEqual(data["apify_credit"], {"used": 1.25, "max": 5.0})
        self.assertEqual(data["sources"], ["boards", "google_apify", "linkedin_apify", "email_alerts"])
        self.assertEqual(data["email"], {"sites": {}, "error": None})
        self.assertEqual(data["linkedin"], {"new": 0, "offers": 0, "incomplete": False, "error": None})

    def test_what_google_finds_becomes_candidates_and_their_companies_are_noted(self):
        self.google.return_value = ([
            {"role": "Staff Nurse", "title": "Staff Nurse - Acme", "url": ASHBY_A + "/application?x=1"},
            {"role": "Lawyer", "title": "Nurse and Lawyer", "url": ASHBY_A},
            {"role": "Staff Nurse", "title": "Again", "url": ASHBY_A},
            {"role": "Lawyer", "title": "Not an offer", "url": "https://jobs.ashbyhq.com/acme"},
            {"role": "Lawyer", "title": "Lawyer", "url": LEVER_A},
        ], False)
        sync.run(ROLES)
        path, noted = self.note_companies.call_args.args
        self.assertEqual(path, paths.state_file(paths.COMPANIES))
        self.assertEqual([c["id"] for c in self.candidates_read], [f"ashby:{UUID_A}", f"lever:{UUID_A}"])
        first = self.candidates_read[0]
        self.assertEqual((first["listed_title"], first["roles"], first["url"]),
                         ("Staff Nurse - Acme", ["Staff Nurse", "Lawyer"], ASHBY_A))

    def test_the_same_offer_from_two_sources_is_merged_and_the_first_source_wins(self):
        self.google.return_value = ([{"role": "Lawyer", "title": "From Google", "url": ASHBY_A}], False)
        self.boards.return_value = ([candidate(ASHBY_A, "From the board", ["Staff Nurse"], listed_at="2026-03-10"),
                                     candidate(ASHBY_B, "Only on the board", ["Lawyer"])], 0)
        sync.run(ROLES)
        merged, other = self.candidates_read
        self.assertEqual(merged["listed_title"], "From Google")
        self.assertEqual(merged["listed_at"], "2026-03-10")             # what only the later source knows is kept
        self.assertEqual(merged["roles"], ["Lawyer", "Staff Nurse"])
        self.assertEqual(other["listed_title"], "Only on the board")

    def test_a_linkedin_alert_gets_what_the_public_search_knows_of_the_offer(self):
        record = {"title": "Staff Nurse", "company": "Acme", "place": "Lisbon", "date": "2026-03-10", "posted_at": "",
                  "salary_text": "", "description": LONG, "role": "Lawyer", "seen_at": STARTED}
        searched = linkedin_candidate(100, public={"title": "Searched", "company": "Globex", "description": LONG})
        self.linkedin.return_value = ([searched], {"new": 1, "offers": 1, "incomplete": False, "error": None},
                                      {"linkedin:100": searched["public"], "linkedin:200": record})
        self.email.return_value = ([linkedin_candidate(100, "From the mail", place="Lisbon (Remote)"),
                                    linkedin_candidate(200, place="Porto"),
                                    linkedin_candidate(300, place="Porto")], {"linkedin": {"mails": 1, "offers": 3}})
        sync.run(ROLES)
        by_id = {c["id"]: c for c in self.candidates_read}
        self.assertEqual(by_id["linkedin:100"]["public"]["title"], "Searched")      # the search came first
        self.assertEqual(by_id["linkedin:100"]["place"], "Lisbon (Remote)")
        self.assertEqual(by_id["linkedin:200"]["public"], record)                   # found for another role
        self.assertNotIn("public", by_id["linkedin:300"])
        self.assertEqual(self.stored()["email"], {"sites": {"linkedin": {"mails": 1, "offers": 3}}, "error": None})

    def test_linkedin_is_asked_when_the_offers_that_only_came_by_mail_were_published(self):
        searched = linkedin_candidate(100, public={"title": "Searched", "company": "Globex", "description": LONG})
        self.linkedin.return_value = ([searched], {"new": 1, "offers": 1, "incomplete": False, "error": None},
                                      {"linkedin:100": searched["public"]})
        self.email.return_value = ([linkedin_candidate(100), linkedin_candidate(300, date="2026-03-08", posted_at=""),
                                    linkedin_candidate(400, date="", posted_at=""),
                                    linkedin_candidate(500, date="", posted_at="")], {})
        self.dates.return_value = {"300": {"date": "2026-03-10", "posted_at": "2026-03-10T09:00:00+01:00"},
                                   "400": {"date": "2026-03-09", "posted_at": ""}}
        sync.run(ROLES)
        self.assertEqual(self.dates.call_args.args, (["300", "400", "500"], TOKEN,
                                                     paths.state_file(paths.LINKEDIN_DATES)))
        by_id = {c["id"]: c for c in self.candidates_read}
        self.assertEqual((by_id["linkedin:300"]["date"], by_id["linkedin:300"]["posted_at"]),
                         ("2026-03-10", "2026-03-10T09:00:00+01:00"))       # what LinkedIn says wins over the mail
        self.assertEqual((by_id["linkedin:400"]["date"], by_id["linkedin:400"]["posted_at"]), ("2026-03-09", ""))
        self.assertEqual(by_id["linkedin:500"]["date"], "")                 # it does not say: as the mail says
        # If it fails, the sync goes on with what the mail says
        self.dates.side_effect = RuntimeError("unexpected")
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual({c["id"]: c for c in self.candidates_read}["linkedin:300"]["date"], "2026-03-08")

    def test_the_dates_are_not_asked_for_without_linkedin_through_apify(self):
        self.email.return_value = ([linkedin_candidate(300, date="", posted_at="")], {})
        self.dates.return_value = {"300": {"date": "2026-03-10", "posted_at": "2026-03-10T09:00:00+01:00"}}
        self.configure(sources={"linkedin_apify": {"enabled": False}})
        sync.run(ROLES)
        self.assertEqual(self.dates.call_args.args[1], "", "without a token: only what was said before")
        self.assertEqual([(c["id"], c["date"]) for c in self.candidates_read], [("linkedin:300", "2026-03-10")])

    def test_what_is_kept_of_the_offers_that_were_read(self):
        self.configure(search={"max_age_hours": 24})
        self.boards.return_value = ([candidate(ASHBY_A), candidate(ASHBY_B), candidate(LEVER_A)], 0)
        self.email.return_value = ([linkedin_candidate(1), linkedin_candidate(2), linkedin_candidate(3),
                                    linkedin_candidate(4)], {})
        self.changes = {
            f"ashby:{UUID_B}": {"posted_date": "2026-03-01"},                               # too old
            "linkedin:1": {"company": "Acme"},                                              # a copy of the Ashby one
            "linkedin:2": {"posted_date": "", "posted_at": "2026-03-09T10:00:00+01:00"},    # 23.5 hours ago
            "linkedin:3": {"posted_date": "2026-03-09", "posted_at": "2026-03-09T09:00:00+01:00"},   # 24.5 hours
            "linkedin:4": {"company": "Hooli", "location_fit": "no", "location_reason": "not_in_target_cities"},
        }
        self.closed = {f"lever:{UUID_A}"}
        sync.run(ROLES)
        data = self.stored()
        self.assertEqual([o["id"] for o in data["offers"]], [f"ashby:{UUID_A}", "linkedin:2", "linkedin:4"])
        self.assertEqual((data["closed_count"], data["too_old_count"], data["max_age_hours"]), (1, 2, 24))
        self.assertEqual(data["offers"][0]["also_at"],
                         [{"id": "linkedin:1", "site": "linkedin", "url": "https://www.linkedin.com/jobs/view/1/"}])
        self.assertTrue(all("description" not in o for o in data["offers"]))
        # The descriptions are for the AI meters, switched on or not, which assess no offer that does not fit by location
        self.assertEqual(self.stored(paths.DESCRIPTIONS), {f"ashby:{UUID_A}": LONG, "linkedin:2": LONG})

    def test_offers_of_an_excluded_company_are_left_out_after_reading(self):
        self.configure(search={"excluded_companies": [{"name": "Globex", "reason": "No"}]})
        self.email.return_value = ([linkedin_candidate(1), linkedin_candidate(2)], {})
        self.changes = {"linkedin:1": {"company": "Globex Labs"}, "linkedin:2": {"company": "Acme"}}
        sync.run(ROLES)
        self.assertEqual([o["id"] for o in self.stored()["offers"]], ["linkedin:2"])
        self.assertEqual(self.stored()["too_old_count"], 0)         # not counted as old either

    def test_logos_are_filled_and_what_was_looked_up_is_saved(self):
        jsonstore.write(paths.state_file(paths.LOGOS), {"ashby:globex": {"logo": "", "day": "2026-03-01"}})

        def fill(offers, saved):
            for o in offers:
                o["logo_url"] = "https://acme.example.com/icon.png"
            saved["ashby:acme"] = {"logo": "https://acme.example.com/icon.png", "day": "2026-03-10"}

        self.fill_logos.side_effect = fill
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES)
        self.assertEqual(self.stored()["offers"][0]["logo_url"], "https://acme.example.com/icon.png")
        self.assertEqual(self.stored(paths.LOGOS), {
            "ashby:globex": {"logo": "", "day": "2026-03-01"},
            "ashby:acme": {"logo": "https://acme.example.com/icon.png", "day": "2026-03-10"}})

    def test_a_criterion_added_after_another_sync_is_asked_about_with_the_description(self):
        ai = FakeAI(web_search=False)
        self.patch("listlark.ai.settings.current", return_value=ai)
        quiet(self, "listlark.scoring.runner")
        self.addCleanup(runner.status.update, dict(runner.status))
        self.configure(ai={"engine": ai.kind}, scoring={"enabled": True})
        profile.save(PROFILE)
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        self.changes = {f"ashby:{UUID_A}": {"salary": {"min": 30000, "max": 40000, "currency": "EUR",
                                                       "period": "YEAR"}}}      # nothing of it left to look up
        for criteria in ([], [BALANCE]):
            sync.run(ROLES)
            self.configure(scoring={"criteria": criteria})
            self.assertEqual(runner.start()[0], "started")
            while runner.is_running():
                time.sleep(0.01)
        self.assertEqual([list(q.schema["properties"]) for q in ai.questions], [["fit"], ["criteria"]])
        for question in ai.questions:
            self.assertIn(LONG.strip(), question.message)

    def test_progress_is_reported_while_it_runs_and_cleared_at_the_end(self):
        seen = []

        def search_boards(roles, since, path, progress, pace):
            progress(0, 40)
            progress(40, 40)
            seen.append(dict(sync.status["progress"]))
            return [candidate(ASHBY_A)], 0

        def search_google(roles, token, progress):
            progress(3, 4)
            return [], False

        def search_linkedin(roles, token, path, progress):
            progress(1, 2)
            return [], {"new": 0, "offers": 0, "incomplete": False, "error": None}, {}

        def complete_all(candidates, progress):
            progress(1, 1)
            seen.append(dict(sync.status["progress"]))
            return [read(c) for c in candidates], 0

        self.boards.side_effect, self.google.side_effect = search_boards, search_google
        self.linkedin.side_effect = search_linkedin
        with mock.patch.object(readers, "complete_all", side_effect=complete_all):
            sync.run(ROLES)
        self.assertEqual((seen[0]["phase"], seen[0]["done"], seen[0]["total"]), ("searching", 40, 40))
        self.assertEqual(seen[1], {"phase": "reading", "google_pages": 3, "done": 1, "total": 1, "linkedin_done": 1,
                                   "linkedin_total": 2, "percent": 99})
        self.assertIsNone(sync.status["progress"])

    def test_the_percentage_goes_with_the_source_that_has_most_left(self):
        self.assertEqual(sync.percent({"boards": 0, "google_apify": 0, "linkedin_apify": 0, "email_alerts": 0}), 0)
        # The boards take the longest: the quick sources being done does not bring the end any closer
        self.assertEqual(sync.percent({"boards": 0, "google_apify": 1, "linkedin_apify": 1, "email_alerts": 1}), 0)
        self.assertEqual(sync.percent({"boards": .5, "google_apify": 1, "linkedin_apify": 1}), 45)
        # …until another one has more left than them
        self.assertEqual(sync.percent({"boards": 1, "linkedin_apify": 0}), 45)
        self.assertEqual(sync.percent({"boards": 1, "google_apify": 1}), 90, "the offers are still to be read")
        self.assertEqual(sync.percent({"boards": 1, "google_apify": 1}, .5), 95)
        # Each source alone goes from nothing to nearly everything; it never says 100 before the end
        for name in sources.NAMES:
            self.assertEqual((sync.percent({name: 0}), sync.percent({name: 1}, 1)), (0, 99), name)

    def test_the_percentage_never_goes_back_and_a_source_that_fails_does_not_hold_it(self):
        self.everything_on()
        seen = []

        def note_percent():
            seen.append(sync.status["progress"]["percent"])

        def search_boards(roles, since, path, progress, pace):
            for part in (.25, .5, .4, 1):       # .4: whatever a source says, it does not go back
                pace(part)
                note_percent()
            return [candidate(ASHBY_A)], 0

        def complete_all(candidates, progress):
            for done in range(3):
                progress(done, 2)
                note_percent()
            return [read(c) for c in candidates], 0

        self.boards.side_effect = search_boards
        self.google.side_effect = ApifyError("apify_token_invalid")
        self.linkedin.side_effect = RuntimeError("boom")
        with mock.patch.object(readers, "complete_all", side_effect=complete_all):
            sync.run(ROLES)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[-3:], [90, 95, 99], "the ones that failed count as done")
        self.assertEqual(sync.status["state"], "done")


class NewOffers(SyncCase):
    def test_from_the_second_sync_on_what_was_not_there_before_is_new(self):
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES)
        self.assertEqual(self.stored(paths.FIRST_SEEN), {f"ashby:{UUID_A}": STARTED})

        later = "2026-03-10T15:00:00+01:00"
        freeze_time(self, at(2026, 3, 10, 15, 0))
        sync.status.update(state="syncing", started_at=later)
        self.boards.return_value = ([candidate(ASHBY_A), candidate(ASHBY_B)], 0)
        sync.run(ROLES)
        self.assertEqual({o["id"]: o["is_new"] for o in self.stored()["offers"]},
                         {f"ashby:{UUID_A}": False, f"ashby:{UUID_B}": True})
        self.assertEqual(self.stored(paths.FIRST_SEEN), {f"ashby:{UUID_A}": STARTED, f"ashby:{UUID_B}": later})
        self.assertEqual(self.stored()["updated_at"], later)

    def test_what_was_first_seen_long_ago_is_forgotten_unless_it_is_still_found(self):
        jsonstore.write(paths.state_file(paths.FIRST_SEEN), {
            f"ashby:{UUID_A}": "2025-11-01T10:00:00+01:00",         # old, but found again
            "lever:gone": "2025-11-01T10:00:00+01:00",              # old and not found
            "lever:recent": "2026-02-20T10:00:00+01:00"})
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES)
        self.assertEqual(self.stored(paths.FIRST_SEEN), {f"ashby:{UUID_A}": "2025-11-01T10:00:00+01:00",
                                                         "lever:recent": "2026-02-20T10:00:00+01:00"})
        self.assertIs(self.stored()["offers"][0]["is_new"], False)


class WhenASourceFails(SyncCase):
    def setUp(self):
        super().setUp()
        self.everything_on()
        self.boards.return_value = ([candidate(ASHBY_A)], 0)

    def test_google_failing_does_not_stop_the_other_sources(self):
        self.google.side_effect = ApifyError("apify_no_credit", detail="Monthly usage limit exceeded")
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertIs(sync.status["needs_apify_token"], False)
        data = self.stored()
        self.assertEqual(data["google_error"],
                         {"code": "apify_no_credit", "params": {"detail": "Monthly usage limit exceeded"}})
        self.assertIs(data["incomplete"], True)
        self.assertEqual(len(data["offers"]), 1)

    def test_an_invalid_token_is_said_but_the_sync_goes_on(self):
        self.google.side_effect = ApifyError("apify_token_invalid")
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertIs(sync.status["needs_apify_token"], True)
        self.assertEqual(self.stored()["google_error"], {"code": "apify_token_invalid", "params": {}})

    def test_any_other_failure_of_google_is_treated_the_same_way(self):
        self.google.side_effect = KeyError("defaultDatasetId")
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual(self.stored()["google_error"],
                         {"code": "unexpected", "params": {"detail": "'defaultDatasetId'"}})
        self.assertIs(self.stored()["incomplete"], True)

    def test_the_mailbox_failing_is_told_in_its_summary(self):
        self.email.side_effect = MailError("mail_login_failed")
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual(self.stored()["email"], {"sites": {}, "error": {"code": "mail_login_failed", "params": {}}})
        self.email.side_effect = RuntimeError("odd mail")
        with self.assertLogs("listlark.sync", logging.ERROR):
            sync.run(ROLES)
        self.assertEqual(self.stored()["email"],
                         {"sites": {}, "error": {"code": "unexpected", "params": {"detail": "odd mail"}}})

    def test_linkedin_failing_is_told_in_its_summary(self):
        self.linkedin.side_effect = RuntimeError("odd answer")
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual(self.stored()["linkedin"], {
            "new": 0, "offers": 0, "incomplete": True,
            "error": {"code": "unexpected", "params": {"detail": "odd answer"}}})

    def test_the_boards_failing_does_not_stop_the_other_sources(self):
        self.boards.side_effect = RuntimeError("disk full")
        self.google.return_value = ([{"role": "Lawyer", "title": "Lawyer - Acme", "url": ASHBY_A}], False)
        with self.assertLogs("listlark.sync", logging.ERROR):
            sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        data = self.stored()
        self.assertEqual([o["id"] for o in data["offers"]], [f"ashby:{UUID_A}"])
        self.assertEqual((data["incomplete"], data["unread_boards"], data["boards_error"]),
                         (False, 0, {"code": "unexpected", "params": {"detail": "disk full"}}))

    def test_the_boards_failing_with_nothing_else_found_is_the_error(self):
        self.boards.side_effect = RuntimeError("disk full")
        sync.run(ROLES)
        self.assertEqual(sync.status, {"state": "error", "progress": None, "started_at": STARTED,
                                       "error": {"code": "unexpected", "params": {"detail": "disk full"}},
                                       "needs_apify_token": False})
        self.boards.side_effect = ReadError("host_not_found", host="index.commoncrawl.org")     # nobody to ask yet
        sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "host_not_found", "params": {"host": "index.commoncrawl.org"}})
        self.assertIsNone(self.stored())

    def test_an_unexpected_failure_is_told_without_the_folders_of_the_user(self):
        """What is shown and stored of it: its own words, with nothing personal in the paths they carry."""
        file = paths.data_dir() / "data" / "companies.json"
        self.boards.side_effect = PermissionError(13, "Permission denied", str(file))
        sync.run(ROLES)
        detail = sync.status["error"]["params"]["detail"]
        self.assertTrue(detail.startswith("[Errno 13] Permission denied: '<data>"), detail)
        self.assertNotIn(str(paths.data_dir()), detail)
        self.assertNotIn(str(Path.home()), json.dumps(sync.status))

    def test_a_result_of_google_with_an_address_nobody_can_read_is_left_out(self):
        self.boards.return_value = ([], 0)
        self.google.return_value = ([{"role": "Lawyer", "title": "Odd", "url": "https://[jobs.lever.co/acme/x"},
                                     {"role": "Lawyer", "title": "Odd too", "url": None},
                                     {"role": "Lawyer", "title": "Lawyer - Acme", "url": ASHBY_A}], False)
        logging.getLogger("listlark.sync").setLevel(logging.WARNING)
        with self.assertLogs("listlark.sync", logging.WARNING) as logged:
            sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual([c["id"] for c in self.candidates_read], [f"ashby:{UUID_A}"])
        self.assertIn("2 results", logged.output[0])
        self.assertNotIn("lever", logged.output[0])            # how many, not which

    def test_noting_the_companies_down_failing_does_not_stop_the_sync(self):
        self.note_companies.side_effect = TypeError("'list' object is not a mapping")
        with self.assertLogs("listlark.sync", logging.ERROR):
            sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual(len(self.stored()["offers"]), 1)

    def test_the_last_request_for_the_credit_cannot_spoil_what_was_found(self):
        self.credit.side_effect = OSError("connection reset")
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertIsNone(self.stored()["apify_credit"])
        self.assertEqual(len(self.stored()["offers"]), 1)

    def test_the_credit_is_asked_before_anything_is_written_and_the_offers_are_written_first(self):
        steps, real_write = [], jsonstore.write
        self.credit.side_effect = lambda token: steps.append("credit") or {"used": 1.25, "max": 5.0}

        def write(path, data, indent=1):
            steps.append(path.name)
            real_write(path, data, indent)

        with mock.patch("listlark.jsonstore.write", side_effect=write):
            sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual(steps, ["credit", "logos.json", "offers.json", "descriptions.json", "first_seen.json"])

    def test_if_a_later_file_cannot_be_written_the_offers_are_already_the_new_ones(self):
        real_write = jsonstore.write

        def write(path, data, indent=1):
            if path.name == "first_seen.json":
                raise OSError(28, "No space left on device")
            real_write(path, data, indent)

        with mock.patch("listlark.jsonstore.write", side_effect=write), self.assertLogs("listlark.sync", logging.ERROR):
            sync.run(ROLES)
        self.assertEqual(sync.status["state"], "error")
        self.assertEqual(self.stored()["updated_at"], STARTED)


class OddStateFiles(SyncCase):
    """Files of the state folder that are valid JSON of another shape: none of them may end a sync."""

    def setUp(self):
        super().setUp()
        self.boards.return_value = ([candidate(ASHBY_A), candidate(ASHBY_B)], 0)

    def test_first_seen_with_values_that_are_not_moments(self):
        jsonstore.write(paths.state_file(paths.FIRST_SEEN), {f"ashby:{UUID_A}": 5, "lever:old": None,
                                                             "lever:kept": "2026-03-01T10:00:00+01:00"})
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        self.assertEqual(self.stored(paths.FIRST_SEEN), {"lever:kept": "2026-03-01T10:00:00+01:00",
                                                         f"ashby:{UUID_A}": STARTED, f"ashby:{UUID_B}": STARTED})

    def test_files_that_are_not_objects(self):
        for content in (None, [], "x", 123):
            for name in (paths.FIRST_SEEN, paths.LOGOS):
                jsonstore.write(paths.state_file(name), content)
            sync.status.update(state="syncing", error=None)
            sync.run(ROLES)
            self.assertEqual((sync.status["state"], sync.status["error"]), ("done", None), content)
            self.assertEqual(len(self.stored()["offers"]), 2)
            self.assertEqual(sorted(self.stored(paths.DESCRIPTIONS)), sorted([f"ashby:{UUID_A}", f"ashby:{UUID_B}"]))


class NothingFound(SyncCase):
    def setUp(self):
        super().setUp()
        self.everything_on()
        self.previous = {"updated_at": "2026-03-09T09:00:00+01:00", "roles": ROLES, "offers": []}
        jsonstore.write(paths.state_file(paths.OFFERS), self.previous)

    def test_the_last_list_is_not_overwritten(self):
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "error")
        self.assertEqual(sync.status["error"], {"code": "no_recent_offers", "params": {}})
        self.assertIs(sync.status["needs_apify_token"], False)
        self.assertEqual(self.stored(), self.previous)
        self.note_companies.assert_not_called()
        self.assertIsNone(self.stored(paths.FIRST_SEEN))

    def test_if_google_failed_that_is_the_error(self):
        self.google.side_effect = ApifyError("google_search_failed", detail="TIMED-OUT")
        sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "google_search_failed", "params": {"detail": "TIMED-OUT"}})
        self.assertIs(sync.status["needs_apify_token"], False)
        self.assertEqual(self.stored(), self.previous)

    def test_and_if_it_was_the_token_the_page_is_told_to_ask_for_it(self):
        self.google.side_effect = ApifyError("apify_token_invalid")
        sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "apify_token_invalid", "params": {}})
        self.assertIs(sync.status["needs_apify_token"], True)

    def linkedin_failed(self, code, **params):
        self.linkedin.return_value = ([], {"new": 0, "offers": 0, "incomplete": True,
                                           "error": {"code": code, "params": params}}, {})

    def test_if_linkedin_failed_that_is_the_error(self):
        self.linkedin_failed("apify_no_credit", detail="Monthly usage limit exceeded")
        sync.run(ROLES)
        self.assertEqual(sync.status["error"],
                         {"code": "apify_no_credit", "params": {"detail": "Monthly usage limit exceeded"}})
        self.assertIs(sync.status["needs_apify_token"], False)
        self.assertEqual(self.stored(), self.previous)

    def test_a_token_that_linkedin_refused_is_asked_for_too(self):
        for code in ("apify_token_invalid", "apify_token_format"):
            self.linkedin_failed(code)
            sync.run(ROLES)
            self.assertEqual(sync.status["error"], {"code": code, "params": {}})
            self.assertIs(sync.status["needs_apify_token"], True)

    def test_if_the_mailbox_failed_that_is_the_error(self):
        self.email.side_effect = MailError("mail_login_failed")
        sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "mail_login_failed", "params": {}})
        self.assertIs(sync.status["needs_apify_token"], False)

    def test_the_first_failure_is_reported_and_the_others_are_left_in_the_log(self):
        self.google.side_effect = ApifyError("google_search_failed", detail="TIMED-OUT")
        self.linkedin_failed("apify_no_credit", detail="Monthly usage limit exceeded")
        self.email.side_effect = MailError("mail_login_failed")
        logging.getLogger("listlark.sync").setLevel(logging.WARNING)
        with self.assertLogs("listlark.sync", logging.WARNING) as logged:
            sync.run(ROLES)
        self.assertEqual(sync.status["error"], {"code": "google_search_failed", "params": {"detail": "TIMED-OUT"}})
        lines = "\n".join(logged.output)
        for code in ("google_search_failed", "apify_no_credit", "mail_login_failed"):
            self.assertIn(code, lines)
        self.assertNotIn("Monthly usage", lines)                # the code, not what the service said

    def test_linkedin_before_the_mailbox(self):
        self.linkedin_failed("apify_no_credit")
        self.email.side_effect = MailError("mail_login_failed")
        sync.run(ROLES)
        self.assertEqual(sync.status["error"]["code"], "apify_no_credit")


class Scoring(SyncCase):
    def test_the_ai_meters_are_told_once_the_offers_are_stored(self):
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        self.meters.side_effect = lambda: self.assertEqual(len(self.stored()["offers"]), 1)
        sync.run(ROLES)
        self.meters.assert_called_once_with()
        self.assertEqual(sync.status["state"], "done")

    def test_not_after_a_sync_that_found_nothing(self):
        sync.run(ROLES)
        self.assertEqual(sync.status["state"], "error")
        self.meters.assert_not_called()


class RealReading(DataDirCase):
    """The same, with the real code that completes the offers: only the site readers are replaced."""

    def test_offers_go_through_the_readers_and_come_out_as_stored_offers(self):
        freeze_time(self, NOW)
        no_network(self)
        quiet(self)
        self.addCleanup(sync.status.update, state="idle", progress=None, started_at=None, error=None,
                        needs_apify_token=False)
        sync.status.update(state="syncing", started_at=STARTED)

        def ashby(c):
            return readers._result(title="Staff Nurse", company="Acme", locations=["Lisbon"], work_mode="remote",
                                   date="2026-03-10T08:00:00+00:00", description=LONG)

        found = [candidate(ASHBY_A), candidate(ASHBY_B)]
        with mock.patch("listlark.sources.boards.search", return_value=(found, 0)), \
                mock.patch("listlark.sources.boards.note_companies"), \
                mock.patch("listlark.offers.logos.fill"), \
                mock.patch.dict(readers.READERS, {"ashby": ashby}):
            sync.run(ROLES)
        self.assertEqual(sync.status["state"], "done")
        data = jsonstore.read(paths.state_file(paths.OFFERS))
        self.assertEqual(len(data["offers"]), 2)
        self.assertEqual(list(data["offers"][0]), [
            "id", "url", "site", "title", "company", "work_mode", "locations", "salary", "logo_url", "posted_date",
            "posted_at", "location_fit", "location_reason", "is_english", "roles", "role_match", "also_at", "is_new"])
        self.assertTrue(data["offers"][0]["posted_at"].startswith("2026-03-"))      # in the local time zone
        self.assertEqual(data["offers"][0]["work_mode"], "remote")
        self.assertEqual(jsonstore.read(paths.state_file(paths.DESCRIPTIONS)),
                         {f"ashby:{UUID_A}": LONG, f"ashby:{UUID_B}": LONG})


class AutomaticSyncWithoutPaidSources(SyncCase):
    """An automatic sync that leaves the paid sources out keeps what they found last time, while it is recent."""

    def setUp(self):
        super().setUp()
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES)                                 # the last list: one offer from the boards
        self.last = self.stored()
        self.from_portal = dict(self.last["offers"][0], id="linkedin:4001", company="Initech", title="Lawyer",
                                site="linkedin", url="https://www.linkedin.com/jobs/view/4001",
                                also_at=[{"id": "indeed:9", "site": "indeed", "url": "https://example.com/9"}])
        self.too_old = dict(self.from_portal, id="linkedin:4002", company="Hooli", posted_date="2026-01-02",
                            posted_at="2026-01-02T08:00:00+01:00", also_at=[])
        self.last["offers"] += [self.from_portal, self.too_old]
        jsonstore.write(paths.state_file(paths.OFFERS), self.last)
        jsonstore.write(paths.state_file(paths.DESCRIPTIONS), {
            "linkedin:4001": "What the job is about.", "linkedin:4002": "An offer that goes.",
            f"ashby:{UUID_B}": "What it said another time."})
        seen = self.stored(paths.FIRST_SEEN)        # every offer of a list was first seen by the sync that found it
        jsonstore.write(paths.state_file(paths.FIRST_SEEN), {**seen, "linkedin:4001": "2026-03-09T18:00:00+01:00",
                                                             "linkedin:4002": "2026-01-02T09:00:00+01:00"})
        self.boards.return_value = ([candidate(ASHBY_B)], 0)

    def test_what_the_paid_sources_found_stays_while_it_is_recent(self):
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        offers = {o["id"]: o for o in self.stored()["offers"]}
        # Which source found each offer of the last list is not kept: whatever this sync did not find stays while
        # it is recent (here the first board offer too), and the page's next sync puts the list right
        self.assertEqual(set(offers), {f"ashby:{UUID_A}", f"ashby:{UUID_B}", "linkedin:4001"},
                         "the old LinkedIn offer goes")
        self.assertEqual(offers["linkedin:4001"]["also_at"], self.from_portal["also_at"])
        self.assertIs(offers["linkedin:4001"]["is_new"], False)
        self.assertEqual(self.stored(paths.DESCRIPTIONS).get("linkedin:4001"), "What the job is about.")

    def test_an_offer_that_stays_without_its_description_does_not_stop_it(self):
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertEqual((sync.status["state"], sync.status["error"]), ("done", None))
        self.assertEqual(self.stored(paths.DESCRIPTIONS),
                         {f"ashby:{UUID_B}": LONG, "linkedin:4001": "What the job is about."})
        self.assertIn(f"ashby:{UUID_B}", self.stored(paths.FIRST_SEEN))
        self.assertEqual(self.meters.call_count, 2, "the meters are told of this sync too")

    def test_an_offer_that_this_time_only_comes_in_a_mail_alert_keeps_its_description(self):
        self.everything_on()
        self.email.return_value = ([linkedin_candidate(4001)], {})
        self.changes = {"linkedin:4001": {"description": ""}}
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertIn("linkedin:4001", [c["id"] for c in self.candidates_read])
        self.assertEqual(self.stored(paths.DESCRIPTIONS),
                         {f"ashby:{UUID_B}": LONG, "linkedin:4001": "What the job is about."})

    def test_a_mail_alert_does_not_hide_what_the_search_knew_of_the_offer(self):
        self.everything_on()
        record = {"title": "Lawyer", "company": "Initech", "place": "Lisbon", "date": "2026-03-10", "salary_text": "",
                  "posted_at": "2026-03-10T08:00:00+01:00", "description": "What the job is about."}
        jsonstore.write(paths.state_file(paths.LINKEDIN), {"offers": {
            "4001": record, "4003": {**record, "date": "2026-01-02", "posted_at": ""}}})
        self.email.return_value = ([linkedin_candidate(4001), linkedin_candidate(4003)], {})
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertEqual({c["id"]: c.get("public") for c in self.candidates_read if c["site"] == "linkedin"},
                         {"linkedin:4001": record, "linkedin:4003": None}, "one republished since is another matter")

    def test_the_page_sync_replaces_the_list_as_always(self):
        sync.run(ROLES)
        self.assertEqual([o["id"] for o in self.stored()["offers"]], [f"ashby:{UUID_B}"])

    def test_nothing_is_kept_when_the_roles_changed(self):
        sync.run(["Staff Nurse"], skip=("google_apify", "linkedin_apify"))
        self.assertEqual([o["id"] for o in self.stored()["offers"]], [f"ashby:{UUID_B}"])

    def test_nor_when_where_the_user_can_work_changed(self):
        self.configure(search={"location": SAMPLE_LOCATION})
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertEqual([o["id"] for o in self.stored()["offers"]], [f"ashby:{UUID_B}"], "judged for another place")
        self.boards.return_value = ([candidate(ASHBY_A)], 0)
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertEqual({o["id"] for o in self.stored()["offers"]}, {f"ashby:{UUID_A}", f"ashby:{UUID_B}"})

    def test_nor_when_it_changed_while_the_last_sync_was_running(self):
        def search(*_, **__):
            self.configure(search={"location": SAMPLE_LOCATION})
            return [candidate(ASHBY_A)], 0

        self.boards.side_effect = search
        sync.run(ROLES)
        self.boards.side_effect = None
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertEqual([o["id"] for o in self.stored()["offers"]], [f"ashby:{UUID_B}"])

    def test_nor_from_a_company_excluded_since(self):
        self.configure(search={"excluded_companies": ["Initech"]})
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertNotIn("linkedin:4001", [o["id"] for o in self.stored()["offers"]])

    def test_what_was_said_about_the_sources_left_out_is_kept(self):
        self.last.update(apify_credit={"used": 3.1, "max": 5.0}, linkedin={"new": 2, "offers": 9, "incomplete": False,
                                                                           "error": None})
        jsonstore.write(paths.state_file(paths.OFFERS), self.last)
        sync.run(ROLES, skip=("google_apify", "linkedin_apify"))
        self.assertEqual(self.stored()["apify_credit"], {"used": 3.1, "max": 5.0})
        self.assertEqual(self.stored()["linkedin"]["offers"], 9)


class RepliesAfterASync(SyncCase):
    """When a sync ends, the replies of employers are looked for (see listlark.replies), without the sync waiting."""

    def test_the_replies_are_looked_for_after_every_sync_that_ran(self):
        after = self.patch("listlark.replies.runner.after_sync")
        sync.run(ROLES)
        self.configure(sources={"boards": {"enabled": False}})
        sync.status.update(state="syncing", error=None)
        sync.run(ROLES)                                     # one that found nothing to search with
        self.assertEqual(sync.status["error"]["code"], "no_sources")
        self.assertEqual(after.call_count, 2)

    def test_a_failure_there_leaves_the_sync_as_it_was(self):
        self.patch("listlark.replies.runner.after_sync")
        sync.run(ROLES)
        expected = dict(sync.status)
        sync.status.update(state="syncing", progress=None, started_at=STARTED, error=None, needs_apify_token=False)
        self.patch("listlark.replies.runner.after_sync", side_effect=RuntimeError("odd"))
        quiet(self)
        sync.run(ROLES)
        self.assertEqual(sync.status, expected)
