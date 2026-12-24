"""The automatic sync: its settings, when it runs, the clock inside the server, one run (with the cap of Apify), the
count of the notice against the page's rules, and the notice of the system.

Nothing here leaves the computer, starts a real sync or shows a real notice: the sync, Apify, the AI meters and the
programs that show notices are replaced. Every value is invented.
"""

import json
import logging
import os
import plistlib
import re
import shutil
import subprocess
import threading
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from listlark import config, jsonstore, paths, store, sync, text
from listlark.errors import ListlarkError
from listlark.schedule import notice, notify, runner, settings, state
from listlark.server import app

from .support import DataDirCase, at, fixture_json, freeze_time, quiet_log, symlink
from .test_api_v1 import STARTED, ask, fit_entry, keep, last_sync
from .test_replies import local_zone

NOW = at(2026, 3, 10, 9, 30)            # a Tuesday
ROLES_KEY = "tracking-roles-objetivo-v1"


def chosen(**changes):
    """The settings in force, with these changes."""
    return {**config.DEFAULTS["schedule"], **changes}


def iso(moment):
    return moment.isoformat(timespec="seconds")


def local(*moment):
    """That moment by the clock of the computer the tests run on."""
    return datetime(*moment).astimezone()


# ---------- the settings ----------

class CleanTest(unittest.TestCase):
    def refused(self, body, field):
        with self.assertRaises(ListlarkError) as raised:
            settings.clean(body)
        self.assertEqual(raised.exception.as_dict(), {"code": "invalid_value", "params": {"field": field}}, body)

    def test_every_setting_as_the_page_sends_it(self):
        body = {"enabled": True, "times": ["18:30", "07:05"], "days": "weekdays", "sources": "all",
                "apify_monthly_cap": 3, "notify": False, "notify_min_fit": 80}
        self.assertEqual(settings.clean(body), {**body, "times": ["07:05", "18:30"]}, "the times are kept in order")

    def test_any_of_them_alone(self):
        self.assertEqual(settings.clean({}), {})
        self.assertEqual(settings.clean({"notify": True}), {"notify": True})
        self.assertEqual(settings.clean({"times": ["00:00", "23:59", "12:00", "06:30"]}),
                         {"times": ["00:00", "06:30", "12:00", "23:59"]})

    def test_the_cap_is_kept_to_the_cent(self):
        for sent, kept in ((4.5, 4.5), (0, 0), (5.0, 5), (2.999, 3), (1.234, 1.23), (1000, 1000)):
            self.assertEqual(settings.clean({"apify_monthly_cap": sent}), {"apify_monthly_cap": kept}, sent)
        self.assertIsInstance(settings.clean({"apify_monthly_cap": 5.0})["apify_monthly_cap"], int)

    def test_the_minimum_fit_is_a_whole_percentage(self):
        for sent, kept in ((0, 0), (100, 100), (70.0, 70)):
            self.assertEqual(settings.clean({"notify_min_fit": sent}), {"notify_min_fit": kept})

    def test_what_is_refused_and_where(self):
        cases = [
            ({"enabled": "true"}, "schedule.enabled"), ({"enabled": 1}, "schedule.enabled"),
            ({"enabled": None}, "schedule.enabled"),
            ({"times": "08:00"}, "schedule.times"), ({"times": []}, "schedule.times"),
            ({"times": ["01:00", "02:00", "03:00", "04:00", "05:00"]}, "schedule.times"),
            ({"times": None}, "schedule.times"),
            ({"times": ["8:00"]}, "schedule.times[0]"), ({"times": ["08:00", "24:00"]}, "schedule.times[1]"),
            ({"times": ["12:60"]}, "schedule.times[0]"), ({"times": ["08:00:00"]}, "schedule.times[0]"),
            ({"times": [" 08:00"]}, "schedule.times[0]"), ({"times": [800]}, "schedule.times[0]"),
            ({"times": ["08:00", "09:00", "08:00"]}, "schedule.times[2]"), ({"times": ["٠٨:٠٠"]}, "schedule.times[0]"),
            ({"days": "weekends"}, "schedule.days"), ({"days": None}, "schedule.days"),
            ({"sources": "paid"}, "schedule.sources"), ({"sources": ["free"]}, "schedule.sources"),
            ({"apify_monthly_cap": -0.01}, "schedule.apify_monthly_cap"),
            ({"apify_monthly_cap": 1000.01}, "schedule.apify_monthly_cap"),
            ({"apify_monthly_cap": True}, "schedule.apify_monthly_cap"),
            ({"apify_monthly_cap": "4.5"}, "schedule.apify_monthly_cap"),
            ({"apify_monthly_cap": float("nan")}, "schedule.apify_monthly_cap"),
            ({"apify_monthly_cap": float("inf")}, "schedule.apify_monthly_cap"),
            ({"apify_monthly_cap": None}, "schedule.apify_monthly_cap"),
            ({"notify": "yes"}, "schedule.notify"),
            ({"notify_min_fit": 101}, "schedule.notify_min_fit"), ({"notify_min_fit": -1}, "schedule.notify_min_fit"),
            ({"notify_min_fit": 70.5}, "schedule.notify_min_fit"), ({"notify_min_fit": False}, "schedule.notify_min_fit"),
            ({"notify_min_fit": "70"}, "schedule.notify_min_fit"),
        ]
        for body, field in cases:
            self.refused(body, field)


class CurrentTest(DataDirCase):
    def test_the_defaults(self):
        self.assertEqual(settings.current(), {"enabled": False, "times": ["08:00"], "days": "every_day",
                                              "sources": "free", "apify_monthly_cap": 4.5, "notify": True,
                                              "notify_min_fit": 70})

    def test_what_the_user_chose(self):
        self.configure(schedule={"enabled": True, "times": ["19:00", "07:00"], "days": "weekdays", "sources": "all",
                                 "apify_monthly_cap": 2, "notify": False, "notify_min_fit": 85})
        self.assertEqual(settings.current(), {"enabled": True, "times": ["07:00", "19:00"], "days": "weekdays",
                                              "sources": "all", "apify_monthly_cap": 2, "notify": False,
                                              "notify_min_fit": 85})

    def test_a_value_written_by_hand_that_the_page_could_not_choose_is_its_default(self):
        self.configure(schedule={"enabled": "true", "times": "07:00", "days": "sometimes", "sources": "paid",
                                 "apify_monthly_cap": -3, "notify": 1, "notify_min_fit": 300})
        self.assertEqual(settings.current(), settings.current() | config.DEFAULTS["schedule"])
        for section in ("nothing", [], None):
            paths.config_file().write_text(json.dumps({"schedule": section}), "utf-8")
            config.reset_cache()
            self.assertEqual(settings.current(), config.DEFAULTS["schedule"], section)


# ---------- when it runs ----------

class SlotsTest(unittest.TestCase):
    def test_the_latest_time_of_today(self):
        week = chosen(enabled=True, times=["08:00", "18:00"])
        self.assertIsNone(settings.latest_slot(local(2026, 3, 10, 7, 59), week))
        self.assertEqual(settings.latest_slot(local(2026, 3, 10, 8, 0), week), local(2026, 3, 10, 8, 0))
        self.assertEqual(settings.latest_slot(local(2026, 3, 10, 17, 59), week), local(2026, 3, 10, 8, 0))
        self.assertEqual(settings.latest_slot(local(2026, 3, 10, 23, 59), week), local(2026, 3, 10, 18, 0))

    def test_weekdays_only(self):
        weekdays = chosen(enabled=True, times=["08:00"], days="weekdays")
        self.assertEqual(settings.latest_slot(local(2026, 3, 13, 9), weekdays), local(2026, 3, 13, 8))      # Friday
        self.assertIsNone(settings.latest_slot(local(2026, 3, 14, 9), weekdays))                            # Saturday
        self.assertIsNone(settings.latest_slot(local(2026, 3, 15, 9), weekdays))                            # Sunday
        self.assertEqual(settings.next_slot(local(2026, 3, 13, 9), weekdays), local(2026, 3, 16, 8), "on Monday")

    def test_the_next_time(self):
        week = chosen(enabled=True, times=["08:00", "18:00"])
        self.assertEqual(settings.next_slot(local(2026, 3, 10, 7, 0), week), local(2026, 3, 10, 8, 0))
        self.assertEqual(settings.next_slot(local(2026, 3, 10, 8, 0), week), local(2026, 3, 10, 18), "strictly after")
        self.assertEqual(settings.next_slot(local(2026, 3, 10, 19, 0), week), local(2026, 3, 11, 8, 0))
        self.assertIsNone(settings.next_slot(local(2026, 3, 10, 7), chosen(enabled=False)), "switched off: no next one")

    def test_due(self):
        week = chosen(enabled=True, times=["08:00", "18:00"])
        self.assertEqual(settings.due(local(2026, 3, 10, 8, 0), week), local(2026, 3, 10, 8, 0), "never run before")
        self.assertIsNone(settings.due(local(2026, 3, 10, 7, 0), week), "nothing has passed today")
        yesterday = iso(local(2026, 3, 9, 18, 0))
        self.assertEqual(settings.due(local(2026, 3, 10, 15, 0), week, yesterday), local(2026, 3, 10, 8, 0), "missed")
        self.assertIsNone(settings.due(local(2026, 3, 10, 15, 0), week, iso(local(2026, 3, 10, 8, 0, 30))), "done")
        self.assertIsNone(settings.due(local(2026, 3, 10, 15, 0), week, iso(local(2026, 3, 10, 8, 0))), "started at it")
        self.assertIsNone(settings.due(local(2026, 3, 10, 15, 0), week, yesterday, iso(local(2026, 3, 10, 10, 0))),
                          "chosen after it had passed")
        self.assertEqual(settings.due(local(2026, 3, 10, 18, 0), week, yesterday, iso(local(2026, 3, 10, 10, 0))),
                         local(2026, 3, 10, 18, 0))
        self.assertIsNone(settings.due(local(2026, 3, 10, 15, 0), chosen(enabled=False)))

    def test_moments_kept_in_another_zone_or_without_one(self):
        week, elsewhere = chosen(enabled=True, times=["08:00"]), timezone(timedelta(hours=-9))
        after, before = (iso(local(2026, 3, 10, *t).astimezone(elsewhere)) for t in ((8, 30), (7, 30)))
        self.assertIsNone(settings.due(local(2026, 3, 10, 9), week, after))
        self.assertEqual(settings.due(local(2026, 3, 10, 9), week, before), local(2026, 3, 10, 8))
        self.assertIsNone(settings.due(local(2026, 3, 10, 9), week, "2026-03-10T08:10:00"), "local time")
        for odd in ("", "yesterday", None, 17, "2026-13-40T00:00:00", "0001-01-01T00:00:00+14:00"):
            self.assertEqual(settings.due(local(2026, 3, 10, 9), week, odd), local(2026, 3, 10, 8), odd)


class SchedulerTest(DataDirCase):
    """The clock inside the server, with a clock of the test."""

    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.configure(schedule={"enabled": True, "times": ["08:00", "18:00"]})
        state.note(last_attempt=iso(local(2026, 3, 9, 18, 0)))       # yesterday's last time
        self.now, self.launched, self.here = local(2026, 3, 10, 7, 0), [], True
        self.clock = runner.Scheduler(clock=lambda: self.now, launch=self.launch, here=lambda: self.here)

    def launch(self):
        self.launched.append(self.now)
        state.note(last_attempt=iso(self.now))
        return "started"

    def at(self, hour, minute=0, second=0, day=10):
        self.now = local(2026, 3, day, hour, minute, second)
        return self.clock.tick()

    def test_at_each_time_once(self):
        self.assertIsNone(self.at(7, 59, 30))
        self.assertEqual(self.at(8, 0, 10), "started")
        for minute in (0, 1, 30):
            self.assertIsNone(self.at(8, minute, 40))
        self.assertIsNone(self.at(17, 59, 50))
        self.assertEqual(self.at(18, 0, 20), "started")
        self.assertIsNone(self.at(23, 59))
        self.assertEqual(self.at(8, 0, 5, day=11), "started")
        self.assertEqual(self.launched, [local(2026, 3, 10, 8, 0, 10), local(2026, 3, 10, 18, 0, 20),
                                         local(2026, 3, 11, 8, 0, 5)])

    def test_a_server_that_starts_after_a_missed_time_runs_it_once(self):
        self.assertEqual(self.at(15, 0), "started")
        self.assertIsNone(self.at(15, 0, 30))
        self.assertIsNone(self.at(17, 0))
        self.assertEqual(len(self.launched), 1)

    def test_not_when_the_latest_time_had_already_run(self):
        state.note(last_attempt=iso(local(2026, 3, 10, 8, 0, 3)))
        self.assertIsNone(self.at(15, 0))
        self.assertEqual(self.launched, [])

    def test_a_time_chosen_after_it_had_passed_is_not_missed(self):
        state.note(armed_at=iso(local(2026, 3, 10, 10, 0)))
        self.assertIsNone(self.at(10, 0, 30))
        self.assertEqual(self.at(18, 0), "started")

    def test_switched_off_or_on_a_day_not_chosen(self):
        self.configure(schedule={"days": "weekdays"})
        self.assertIsNone(self.at(9, 0, day=14))                     # Saturday
        self.configure(schedule={"enabled": False})
        self.assertIsNone(self.at(9, 0))
        self.assertEqual(self.launched, [])

    def test_not_where_the_macos_job_keeps_the_times(self):
        self.here = False
        self.assertIsNone(self.at(15, 0))
        self.assertEqual(self.launched, [])

    def test_not_while_a_run_is_going_on(self):
        with mock.patch.object(runner, "_running", True):
            self.assertIsNone(self.at(15, 0))
        self.assertEqual(self.launched, [])

    def test_by_default_it_asks_whether_the_service_of_this_folder_is_installed(self):
        with mock.patch("listlark.service_macos.installed_service", return_value=object()):
            self.assertFalse(runner.Scheduler().here())
        with mock.patch("listlark.service_macos.installed_service", return_value=None):
            self.assertTrue(runner.Scheduler().here())

    def test_the_loop_looks_at_once_and_keeps_going_after_a_failure(self):
        looks = []

        def tick():
            looks.append(len(looks))
            if len(looks) == 1:
                raise RuntimeError("odd")
            if len(looks) == 3:
                stopped.set()

        stopped = threading.Event()
        clock = runner.Scheduler(every=0.001)
        clock.tick = tick
        clock.run_forever(stopped)
        self.assertEqual(looks, [0, 1, 2])

    def test_the_clock_is_started_once(self):
        self.addCleanup(runner.stop_scheduler)
        started, ran = [], threading.Event()
        clock = types.SimpleNamespace(run_forever=lambda stopped: (started.append(stopped), ran.set()))
        first = runner.start_scheduler(clock)
        self.assertIs(runner.start_scheduler(clock), first)
        self.assertTrue(ran.wait(5))
        self.assertEqual(started, [first])
        self.assertTrue(runner.scheduler_running())
        runner.stop_scheduler()
        self.assertTrue(first.is_set())
        self.assertFalse(runner.scheduler_running())

    def test_when_the_server_starts(self):
        self.addCleanup(runner.stop_scheduler)
        with mock.patch.object(runner, "start_scheduler") as clock, mock.patch.object(runner.job, "update") as job:
            runner.server_started()
            for thread in threading.enumerate():
                if thread.name == "listlark-schedule-job":
                    thread.join(5)
        clock.assert_called_once_with()
        job.assert_called_once_with()


class ClocksThatChangeTest(DataDirCase):
    """The two days a year the clocks change. In Berlin they go back at 03:00 on 25 October 2026 and forward at 02:00
    on 28 March 2027."""

    def setUp(self):
        super().setUp()
        quiet_log(self)
        local_zone(self, "Europe/Berlin")

    def next_run(self, *moment):
        with mock.patch.object(runner, "_scheduler", (None, threading.Event())):
            return runner.describe(local(*moment))["next_run"]

    def runs_of(self, day, times):
        """When a server that is always open runs, from the last minutes of the day before to the end of that day."""
        self.configure(schedule={"enabled": True, "times": times})
        now, midnight, launched = local(*day) - timedelta(minutes=5), local(*day[:2], day[2] + 1), []
        state.note(last_attempt=iso(now))

        def launch():
            launched.append(iso(now))
            state.note(last_attempt=iso(now))
        clock = runner.Scheduler(clock=lambda: now, launch=launch, here=lambda: True)
        while now < midnight:
            clock.tick()
            now = (now + timedelta(minutes=5)).astimezone()
        return launched

    def test_the_next_run_is_at_the_hour_that_day_will_show(self):
        self.configure(schedule={"enabled": True, "times": ["08:00"]})
        self.assertEqual(self.next_run(2026, 10, 24, 20), "2026-10-25T08:00:00+01:00")
        self.assertEqual(self.next_run(2027, 3, 27, 20), "2027-03-28T08:00:00+02:00")
        self.assertEqual(self.next_run(2026, 10, 25, 1), "2026-10-25T08:00:00+01:00", "a few hours before, too")

    def test_every_time_runs_once(self):
        self.assertEqual(self.runs_of((2026, 10, 25), ["00:00", "01:00", "02:30", "08:00"]),
                         ["2026-10-25T00:00:00+02:00", "2026-10-25T01:00:00+02:00", "2026-10-25T02:30:00+02:00",
                          "2026-10-25T08:00:00+01:00"], "02:30 comes twice: the first one")
        self.assertEqual(self.runs_of((2027, 3, 28), ["01:00", "02:30", "03:15", "08:00"]),
                         ["2027-03-28T01:00:00+01:00", "2027-03-28T03:15:00+02:00", "2027-03-28T03:30:00+02:00",
                          "2027-03-28T08:00:00+02:00"], "02:30 does not come: an hour later")

    def test_an_offer_that_only_says_its_day_is_as_old_as_for_the_page(self):
        now = local(2026, 10, 25, 23, 30)           # 24 hours before, it was 00:30 of the same day
        for day, new in (("2026-10-25", 1), ("2026-10-24", 0)):
            found = notice.count([payload_offer("a", posted_at="", posted_date=day)],
                                 notice.Context(max_age_hours=24, now=now), 70)
            self.assertEqual(found["new"], new, day)


# ---------- the cap of Apify ----------

class PaidDecisionTest(unittest.TestCase):
    def decide(self, choice="all", cap=4.5, paid=True, credit=None, fails=False):
        asked = []

        def read():
            asked.append(1)
            if fails:
                raise RuntimeError("no answer")
            return credit
        return runner.paid_decision(choice, cap, paid, read), bool(asked)

    def test_without_paid_sources_there_is_nothing_to_decide(self):
        self.assertEqual(self.decide(paid=False), (None, False))
        self.assertEqual(self.decide(choice="free", paid=False), (None, False))

    def test_only_the_free_ones(self):
        self.assertEqual(self.decide(choice="free", credit={"used": 0, "max": 5}), ("free_only", False))

    def test_under_the_cap(self):
        self.assertEqual(self.decide(credit={"used": 4.49, "max": 5.0}), (None, True))
        self.assertEqual(self.decide(credit={"used": 0, "max": 5.0}), (None, True))

    def test_at_or_above_the_cap(self):
        self.assertEqual(self.decide(credit={"used": 4.5, "max": 5.0}), ("cap", True))
        self.assertEqual(self.decide(credit={"used": 7.0, "max": 5.0}), ("cap", True))
        self.assertEqual(self.decide(cap=0, credit={"used": 0, "max": 5.0}), ("cap", True), "a cap of 0 pays nothing")

    def test_when_the_use_cannot_be_known(self):
        for credit in (None, {}, {"used": None}, {"used": "1"}, {"used": True}, {"used": float("nan")}, [1]):
            self.assertEqual(self.decide(credit=credit), ("unknown_credit", True), credit)
        self.assertEqual(self.decide(fails=True), ("unknown_credit", True))


# ---------- one run ----------

def an_offer(ref, company="Acme", **changes):
    """An offer as a sync stores it: new, fitting by location, in English, published an hour ago."""
    offer = {"id": f"ashby:{ref}", "url": f"https://jobs.ashbyhq.com/{company.lower()}/{ref}", "site": "ashby",
             "title": "Staff Nurse", "company": company, "work_mode": "remote", "locations": ["Lisbon"],
             "salary": None, "logo_url": "", "posted_date": "2026-03-10", "posted_at": "2026-03-10T08:30:00+01:00",
             "location_fit": "yes", "location_reason": "", "is_english": True, "roles": ["Staff Nurse"],
             "role_match": True, "is_new": True, "also_at": []}
    offer.update(changes)
    return offer


class RunnerCase(DataDirCase):
    """A run with the sync, Apify, the meters and the notice replaced. The sync ends after two looks."""

    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        quiet_log(self)
        self.addCleanup(sync.status.update, dict(sync.status))
        sync.status.update(state="idle", progress=None, started_at=None, error=None, needs_apify_token=False)
        self.started, self.waits, self.moment = [], 0, 0.0
        self.sync_ends_with = None          # an error, or None for a sync that stores `self.offers`
        self.offers = [an_offer("a1")]
        self.scoring_looks = []             # what the meters say at each look (True: busy); then they are idle
        self.patch("listlark.sync.start", side_effect=self.start_sync)
        self.credit = self.patch("listlark.sources.apify.credit", return_value={"used": 1.0, "max": 5.0})
        self.sent = self.patch("listlark.schedule.notify.send", return_value=True)
        self.patch("listlark.scoring.runner.is_fitting", side_effect=self.scoring_busy)
        store.put(ROLES_KEY, json.dumps(["Staff Nurse", "Lawyer"]))
        self.configure(schedule={"enabled": True})

    def patch(self, target, **how):
        patcher = mock.patch(target, **how)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def start_sync(self, roles, skip=()):
        self.started.append((roles, tuple(skip)))
        sync.status.update(state="syncing", started_at=STARTED, error=None)
        return "started", dict(sync.status)

    def scoring_busy(self):
        return self.scoring_looks.pop(0) if self.scoring_looks else False

    def wait(self, seconds):
        self.waits += 1
        self.moment += seconds
        if sync.status["state"] == "syncing" and self.waits >= 2:
            if self.sync_ends_with:
                sync.status.update(state="error", error=self.sync_ends_with)
            else:
                jsonstore.write(paths.state_file(paths.OFFERS), last_sync(*self.offers))
                sync.status.update(state="done")

    def run_once(self, **options):
        return runner.run(wait=self.wait, clock=lambda: self.moment, poll=2, **options)

    def everything_on(self):
        self.configure(sources={name: {"enabled": True} for name in ("boards", "google_apify", "linkedin_apify")})
        config.set_secret("apify_token", "apify_api_InventedTokenForTests0001")


class RunTest(RunnerCase):
    def test_a_run(self):
        result = self.run_once()
        self.assertEqual(result, {"at": STARTED, "trigger": "schedule", "new": 1, "good": 0, "skipped_paid": None,
                                  "error": None})
        self.assertEqual(self.started, [(["Staff Nurse", "Lawyer"], ())])
        self.assertEqual(state.read()["last_run"], result, "kept for the page")
        self.sent.assert_not_called()

    def test_the_roles_the_page_sends(self):
        store.put(ROLES_KEY, json.dumps(["Staff Nurse", "staff nurse", 42, None, {"x": 1}, True, "Lawyer", "x"]))
        self.run_once()
        self.assertEqual(self.started[0][0], ["Staff Nurse", "42", "Lawyer"], "cleaned as a sync cleans them")

    def test_without_saved_roles_the_starting_ones_of_the_settings(self):
        store.delete(ROLES_KEY)
        self.configure(ui={"default_roles": ["Legal Counsel"]})
        self.run_once()
        self.assertEqual(self.started[0][0], ["Legal Counsel"])
        store.put(ROLES_KEY, "not a list")
        self.run_once()
        self.assertEqual(self.started[1][0], ["Legal Counsel"])

    def test_never_without_roles(self):
        store.put(ROLES_KEY, "[]")
        self.assertEqual(self.run_once()["error"], "no_roles")
        self.assertEqual(self.started, [])
        self.assertEqual(state.read()["last_run"]["error"], "no_roles")

    def test_never_while_another_sync_is_running(self):
        sync.status.update(state="syncing", started_at="2026-03-10T09:00:00+01:00")
        self.assertEqual(self.run_once()["error"], "sync_already_running")
        self.assertEqual(self.started, [])
        self.patch("listlark.sync.start", return_value=("already_running", dict(sync.status)))
        sync.status.update(state="idle")
        self.assertEqual(self.run_once()["error"], "sync_already_running", "one that started a moment before")

    def test_not_with_settings_that_cannot_be_read(self):
        paths.config_file().write_text("{ not json", "utf-8")
        config.reset_cache()
        self.assertEqual(self.run_once()["error"], "config_unreadable")
        self.assertEqual(self.started, [])

    def test_a_sync_that_fails(self):
        self.sync_ends_with = {"code": "no_recent_offers", "params": {}}
        result = self.run_once()
        self.assertEqual((result["error"], result["new"], result["good"]), ("no_recent_offers", 0, 0))
        self.sent.assert_not_called()

    def test_whatever_fails_is_kept_as_unexpected(self):
        self.patch("listlark.sync.start", side_effect=RuntimeError("odd"))
        self.assertEqual(self.run_once()["error"], "unexpected")
        self.assertEqual(state.read()["last_run"]["error"], "unexpected")

    def test_it_waits_for_the_meters(self):
        keep({"ashby:a1": fit_entry()})         # a fit of 70
        self.scoring_looks = [True, True, True, False, True, False, False]
        result = self.run_once()
        self.assertEqual((result["new"], result["good"]), (1, 1))
        self.assertEqual(self.scoring_looks, [], "a batch that ends may start the next one: two quiet looks")

    def test_it_does_not_wait_for_the_meters_for_ever(self):
        self.scoring_looks = [True] * 10_000
        self.run_once(scoring_wait=60)
        self.assertLessEqual(self.moment, 2 + 2 + 60 + 2)
        self.assertGreater(len(self.scoring_looks), 9_000)


class PaidSourcesTest(RunnerCase):
    def test_only_the_free_ones(self):
        self.everything_on()
        result = self.run_once()
        self.assertEqual(self.started[0][1], ("google_apify", "linkedin_apify"))
        self.assertEqual(result["skipped_paid"], "free_only")
        self.credit.assert_not_called()

    def test_all_of_them_while_under_the_cap(self):
        self.everything_on()
        self.configure(schedule={"sources": "all", "apify_monthly_cap": 4.5})
        self.assertIsNone(self.run_once()["skipped_paid"])
        self.assertEqual(self.started[0][1], ())
        self.credit.assert_called_once_with("apify_api_InventedTokenForTests0001")

    def test_none_of_them_once_the_cap_is_reached(self):
        self.everything_on()
        self.configure(schedule={"sources": "all", "apify_monthly_cap": 1})
        self.assertEqual(self.run_once()["skipped_paid"], "cap")
        self.assertEqual(self.started[0][1], ("google_apify", "linkedin_apify"))

    def test_none_of_them_when_the_use_cannot_be_read(self):
        self.everything_on()
        self.configure(schedule={"sources": "all"})
        self.credit.return_value = None
        self.assertEqual(self.run_once()["skipped_paid"], "unknown_credit")
        self.assertEqual(self.started[0][1], ("google_apify", "linkedin_apify"))

    def test_with_only_paid_sources_left_out_nothing_runs(self):
        self.configure(sources={"boards": {"enabled": False}, "google_apify": {"enabled": True}})
        config.set_secret("apify_token", "apify_api_InventedTokenForTests0001")
        result = self.run_once()
        self.assertEqual((result["error"], result["skipped_paid"]), ("only_paid_sources", "free_only"))
        self.assertEqual(self.started, [])

    def test_with_only_paid_sources_past_the_cap_the_cap_is_what_it_tells(self):
        self.configure(sources={"boards": {"enabled": False}, "google_apify": {"enabled": True}},
                       schedule={"sources": "all", "apify_monthly_cap": 4.5})
        config.set_secret("apify_token", "apify_api_InventedTokenForTests0001")
        for credit, reason in (({"used": 4.6, "max": 5.0}, "cap"), (None, "unknown_credit")):
            self.credit.return_value = credit
            result = self.run_once()
            self.assertEqual((result["error"], result["skipped_paid"], result["new"]), (None, reason, 0))
        self.assertEqual(self.started, [])

    def test_a_paid_source_without_its_token_is_not_paid_for(self):
        self.configure(sources={"google_apify": {"enabled": True}})
        self.assertIsNone(self.run_once()["skipped_paid"])
        self.assertEqual(self.started[0][1], ())
        self.credit.assert_not_called()

    def test_the_page_sync_is_not_affected(self):
        self.everything_on()
        self.run_once()
        self.assertEqual(sync.start.call_args.kwargs, {"skip": ("google_apify", "linkedin_apify")})
        from listlark.server import api_v1
        sync.status.update(state="idle")
        with mock.patch("listlark.sync.start", return_value=("started", dict(sync.status))) as page_start:
            ask("POST", "/api/v1/sync", {"roles": ["Lawyer"]}, api_v1.routes)
        page_start.assert_called_once_with(["Lawyer"])


class NotifyAfterTheRunTest(RunnerCase):
    def setUp(self):
        super().setUp()
        self.offers = [an_offer("a1", title="Product Manager"), an_offer("b2", company="Globex"),
                       an_offer("c3", company="Initech")]
        keep({"ashby:a1": fit_entry(), "ashby:b2": fit_entry()})

    def test_good_offers_are_told(self):
        result = self.run_once()
        self.assertEqual((result["new"], result["good"]), (3, 2))
        self.sent.assert_called_once_with("2 new jobs with a good fit · Product Manager at Acme and 1 more")

    def test_in_the_language_of_the_app(self):
        store.put("tracking-settings-v1", json.dumps({"language": "de"}))
        self.run_once()
        self.sent.assert_called_once_with("2 neue Stellen, die gut passen · Product Manager bei Acme und 1 weitere")

    def test_not_when_the_settings_say_not_to(self):
        self.configure(schedule={"notify": False})
        self.assertEqual(self.run_once()["good"], 2)
        self.sent.assert_not_called()

    def test_not_without_good_offers(self):
        self.configure(schedule={"notify_min_fit": 71})
        self.assertEqual(self.run_once()["good"], 0)
        self.sent.assert_not_called()

    def test_a_notice_that_cannot_be_shown_does_not_spoil_the_run(self):
        self.sent.return_value = False
        self.assertIsNone(self.run_once()["error"])


class StartTest(RunnerCase):
    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.patch("listlark.schedule.runner.run", side_effect=lambda: self.release.wait(5))
        self.addCleanup(self.release.set)

    def wait_for_the_end(self):
        self.release.set()
        for thread in threading.enumerate():
            if thread.name == "listlark-schedule":
                thread.join(5)

    def test_in_the_background_one_at_a_time(self):
        self.assertEqual(runner.start(), "started")
        self.assertTrue(runner.is_running())
        self.assertEqual(state.read()["last_attempt"], STARTED)
        self.assertEqual(runner.start(), "already_running")
        self.wait_for_the_end()
        self.assertFalse(runner.is_running())
        self.assertEqual(runner.start(), "started")
        self.wait_for_the_end()

    def test_not_when_it_is_switched_off(self):
        self.configure(schedule={"enabled": False})
        self.assertEqual(runner.start(), "disabled")
        self.assertFalse(runner.is_running())
        self.assertIsNone(state.read()["last_attempt"])

    def test_if_the_worker_cannot_start_another_run_can(self):
        with mock.patch.object(runner.threading, "Thread", side_effect=RuntimeError("can't start new thread")):
            with self.assertRaises(RuntimeError):
                runner.start()
        self.assertFalse(runner.is_running())

    def test_the_server_does_not_stop_for_lack_of_use_while_it_lasts(self):
        self.configure(server={"idle_shutdown_minutes": 15})
        server = types.SimpleNamespace(last_use=time.monotonic() - 3600)
        self.assertTrue(app.should_stop(server))
        runner.start()
        self.assertTrue(app.busy())
        self.assertFalse(app.should_stop(server), "a scheduled run, until its notice")
        self.wait_for_the_end()
        self.assertTrue(app.should_stop(server))


class StateTest(DataDirCase):
    def test_nothing_yet(self):
        self.assertEqual(state.read(), {"last_run": None, "last_attempt": None, "armed_at": None, "job_error": None})

    def test_the_file_is_not_taken_on_trust(self):
        jsonstore.write(state.file(), {"last_run": {"at": STARTED, "new": -1, "good": "3", "skipped_paid": "x",
                                                    "error": 7, "trigger": "other", "extra": 1},
                                       "last_attempt": 5, "armed_at": "", "job_error": {"code": ""}})
        self.assertEqual(state.read(), {"last_run": {"at": STARTED, "trigger": "schedule", "new": 0, "good": 0,
                                                     "skipped_paid": None, "error": None},
                                        "last_attempt": None, "armed_at": None, "job_error": None})
        for odd in ([], "x", None, {"last_run": {"new": 3}}):
            jsonstore.write(state.file(), odd)
            self.assertIsNone(state.read()["last_run"], odd)

    def test_changes_are_merged(self):
        state.note(last_attempt=STARTED)
        state.note(armed_at=STARTED)
        self.assertEqual((state.read()["last_attempt"], state.read()["armed_at"]), (STARTED, STARTED))
        if os.name != "nt":
            self.assertEqual(state.file().stat().st_mode & 0o777, 0o600)


# ---------- what the page is shown ----------

class DescribeTest(DataDirCase):
    def setUp(self):
        super().setUp()
        self.now = freeze_time(self, local(2026, 3, 10, 9, 30))
        self.addCleanup(runner.stop_scheduler)

    def test_without_the_clock_of_a_server_it_cannot_run(self):
        self.configure(schedule={"enabled": True})
        found = runner.describe()
        self.assertEqual((found["how"], found["next_run"]), ("unavailable", None))

    def test_while_open(self):
        self.configure(schedule={"enabled": True, "times": ["08:00", "18:00"]})
        with mock.patch.object(runner, "_scheduler", (None, threading.Event())):
            found = runner.describe()
        self.assertEqual(found, {"enabled": True, "times": ["08:00", "18:00"], "days": "every_day", "sources": "free",
                                 "apify_monthly_cap": 4.5, "notify": True, "notify_min_fit": 70, "last_run": None,
                                 "next_run": iso(local(2026, 3, 10, 18)), "how": "while_open",
                                 "notifications": notify.channel()})

    def test_with_the_service_of_this_folder(self):
        self.configure(schedule={"enabled": True})
        with mock.patch("listlark.service_macos.installed_service", return_value=object()):
            self.assertEqual((runner.describe()["how"], runner.describe()["next_run"]),
                             ("service", iso(local(2026, 3, 11, 8))))
            state.note(job_error={"code": "schedule_rejected", "params": {"detail": "5"}})
            self.assertEqual((runner.describe()["how"], runner.describe()["next_run"]), ("unavailable", None))

    def test_the_last_run(self):
        result = {"at": STARTED, "trigger": "schedule", "new": 12, "good": 3, "skipped_paid": "cap", "error": None}
        state.note(last_run=result)
        self.assertEqual(runner.describe()["last_run"], result)

    def test_switched_off_there_is_no_next_run(self):
        with mock.patch.object(runner, "_scheduler", (None, threading.Event())):
            self.assertIsNone(runner.describe()["next_run"])

    def test_changing_when_it_runs_rearms_it_and_updates_the_job(self):
        with mock.patch.object(runner.job, "update") as job:
            runner.settings_changed({"notify": False, "notify_min_fit": 80, "sources": "all"})
            job.assert_not_called()
            self.assertIsNone(state.read()["armed_at"])
            for key in ("enabled", "times", "days"):
                runner.settings_changed({key: "anything"})
            self.assertEqual(job.call_count, 3)
        self.assertEqual(state.read()["armed_at"], iso(self.now))


# ---------- the count of the notice, as the page counts ----------

def payload_offer(ref, company="Acme", fit=None, **changes):
    """An offer as GET /api/v1/offers gives it."""
    offer = {"id": f"ashby:{ref}", "url": f"https://jobs.ashbyhq.com/{company.lower()}/{ref}", "site": "ashby",
             "title": "Staff Nurse", "company": company, "work_mode": "remote", "locations": ["Lisbon"],
             "locations_more": 0, "salary": None, "logo_url": "", "posted_date": "2026-03-10",
             "posted_at": "2026-03-10T08:30:00+01:00", "location_fit": "yes", "location_reason": None,
             "is_english": True, "roles": ["Staff Nurse"], "role_match": True, "is_new": True, "also_at": []}
    if fit is not None:
        offer["fit"] = {"score": fit, "tentative": False}
    offer.update(changes)
    return offer


class CountTest(unittest.TestCase):
    def context(self, **options):
        return notice.Context(**{"max_age_hours": 24, "now": NOW, **options})

    def counted(self, offers, min_fit=70, **options):
        found = notice.count(offers, self.context(**options), min_fit)
        return found["new"], found["good"]

    def test_a_new_offer_that_the_list_shows(self):
        self.assertEqual(self.counted([payload_offer("a")]), (1, 0))
        self.assertEqual(self.counted([payload_offer("a", fit=70), payload_offer("b", fit=69)]), (2, 1))

    def test_only_the_new_ones_not_opened_yet(self):
        self.assertEqual(self.counted([payload_offer("a", is_new=False, fit=90)]), (0, 0))
        visited = {"ashby:a": "2026-03-10"}
        self.assertEqual(self.counted([payload_offer("a", fit=90)], visited=visited), (0, 0))
        copy = payload_offer("b", also_at=[{"id": "ashby:a", "site": "lever", "url": ""}])
        self.assertEqual(self.counted([copy], visited=visited), (0, 0), "opened under the id of a copy")

    def test_not_among_the_applications(self):
        offer = payload_offer("a", url="https://jobs.ashbyhq.com/acme/a", company="Ácme, Inc.", title="Staff  Nurse!")
        for saved in ([("https://www.jobs.ashbyhq.com/acme/a/apply/", "", "")],
                      [("jobs.ashbyhq.com/acme/a", "Other", "Other")],
                      [("", "acme inc", "staff nurse")]):
            self.assertEqual(self.counted([offer], applications_saved=saved), (0, 0), saved)
        self.assertEqual(self.counted([offer], applications_saved=[("", "Acme", "Lawyer")]), (1, 0))
        copy = payload_offer("b", also_at=[{"id": "lever:x", "site": "lever", "url": "https://jobs.lever.co/acme/x"}])
        self.assertEqual(self.counted([copy], applications_saved=[("https://jobs.lever.co/acme/x", "", "")]), (0, 0))
        linkedin = payload_offer("c", url="https://www.linkedin.com/jobs/view/staff-nurse-at-acme-4012345678/")
        saved = [("https://www.linkedin.com/jobs/search/?currentJobId=4012345678", "", "")]
        self.assertEqual(self.counted([linkedin], applications_saved=saved), (0, 0), "the same LinkedIn posting")

    def test_not_past_the_allowed_age(self):
        limit = NOW - timedelta(hours=24)
        self.assertEqual(self.counted([payload_offer("a", posted_at=iso(limit))]), (1, 0), "just at the limit")
        self.assertEqual(self.counted([payload_offer("a", posted_at=iso(limit - timedelta(seconds=1)))]), (0, 0))
        self.assertEqual(self.counted([payload_offer("a", posted_at="2026-03-09T07:00:00Z")]), (0, 0), "08:00 here")
        by_day = [payload_offer("a", posted_at="", posted_date="2026-03-09"),
                  payload_offer("b", posted_at="", posted_date="2026-03-08"),
                  payload_offer("c", posted_at="", posted_date=""),
                  payload_offer("d", posted_at="not a moment", posted_date="2026-03-09")]
        self.assertEqual(self.counted(by_day, now=local(2026, 3, 10, 9, 30)), (3, 0),
                         "valid all of the day the limit falls on; no date: kept")
        self.assertEqual(self.counted([payload_offer("a", posted_at="2001-01-01T00:00:00+00:00")], max_age_hours=None),
                         (1, 0), "no limit: nothing expires")

    def test_the_two_switches_the_page_keeps(self):
        offers = [payload_offer("a", role_match=False), payload_offer("b", is_english=False),
                  payload_offer("c", is_english=None)]
        self.assertEqual(self.counted(offers), (3, 0))
        self.assertEqual(self.counted(offers, only_role_matches=True), (2, 0))
        self.assertEqual(self.counted(offers, only_english=True), (2, 0), "not knowing the language is not a no")

    def test_not_discarded_nor_of_an_excluded_company(self):
        self.assertEqual(self.counted([payload_offer("a")], discarded={"ashby:a": "2026-03-09"}), (0, 0))
        copy = payload_offer("b", also_at=[{"id": "lever:z", "site": "lever", "url": ""}])
        self.assertEqual(self.counted([copy], discarded={"lever:z": "2026-03-09"}), (0, 0))
        self.assertEqual(self.counted([payload_offer("a", company="ACME Health")], excluded=["acme health"]), (0, 0))
        self.assertEqual(self.counted([payload_offer("a", company="Acme Health")], excluded=["Acme"]), (1, 0),
                         "the page compares whole names")
        self.assertEqual(self.counted([payload_offer("a", company="")], excluded=["Acme"]), (1, 0))

    def test_where_the_user_can_work(self):
        offers = [payload_offer("a", location_fit="no"), payload_offer("b", location_fit="maybe"),
                  payload_offer("c", location_fit="")]
        self.assertEqual(self.counted(offers), (2, 0), "an offer to check is listed")

    def test_the_salary_rules_of_the_settings(self):
        minimum = {"amount": 40000, "currency": "EUR", "period": "year"}
        offers = [payload_offer("low", salary={"min": 25000, "max": 30000, "currency": "EUR", "period": "year"}),
                  payload_offer("month", salary={"min": 3000, "max": 3500, "currency": "eur", "period": "month"}),
                  payload_offer("usd", salary={"min": 1000, "max": 2000, "currency": "USD", "period": "year"}),
                  payload_offer("text", salary={"text": "Competitive"}),
                  payload_offer("none")]
        self.assertEqual(self.counted(offers, min_salary=minimum), (4, 0))
        self.assertEqual(self.counted(offers, min_salary=minimum, without_salary="hide"), (3, 0))
        self.assertEqual(self.counted(offers, without_salary="hide"), (4, 0))
        self.assertEqual(self.counted(offers, min_salary={"amount": 3400, "currency": "EUR", "period": "month"}), (4, 0),
                         "40800 a year")
        self.assertEqual(self.counted(offers, min_salary={"amount": 2000, "currency": "EUR", "period": "month"}), (5, 0))

    def test_the_same_offer_once(self):
        twice = [payload_offer("a", fit=90), payload_offer("a", fit=90),
                 payload_offer("b", url="https://jobs.ashbyhq.com/acme/a/", fit=90)]
        self.assertEqual(self.counted(twice), (1, 1))

    def test_the_best_one(self):
        offers = [payload_offer("a", fit=75, title="First"), payload_offer("b", fit=91, title="Best"),
                  payload_offer("c", fit=91, title="Tie"), payload_offer("d", fit=None)]
        found = notice.count(offers, self.context(), 70)
        self.assertEqual((found["good"], found["best"]["title"]), (3, "Best"))
        self.assertIsNone(notice.count([payload_offer("a", fit=10)], self.context(), 70)["best"])

    def test_what_is_not_an_offer_is_left_out(self):
        self.assertEqual(self.counted([None, "x", {"id": ""}, {"id": 3}, payload_offer("a")]), (1, 0))


class CountWithThePageDataTest(DataDirCase):
    """The count with what the page keeps in the store and the settings as the page receives them."""

    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        self.offers = [an_offer("a1"), an_offer("b2", company="Globex", is_english=False),
                       an_offer("c3", company="Initech", role_match=False)]
        jsonstore.write(paths.state_file(paths.OFFERS), last_sync(*self.offers, max_age_hours=168))
        keep({"ashby:a1": fit_entry(), "ashby:c3": fit_entry()})

    def count(self, min_fit=70):
        found = notice.count_sync(STARTED, min_fit)
        return found["new"], found["good"]

    def test_with_nothing_saved(self):
        self.assertEqual(self.count(), (3, 2))
        self.assertEqual(self.count(min_fit=71), (3, 0))

    def test_the_switches_and_lists_of_the_page(self):
        store.put(notice.ONLY_ENGLISH, "1")
        self.assertEqual(self.count(), (2, 2))
        store.put(notice.ONLY_ROLE_MATCHES, "1")
        self.assertEqual(self.count(), (1, 1))
        store.put(notice.ONLY_ENGLISH, "0")
        store.put(notice.ONLY_ROLE_MATCHES, "0")
        store.put(notice.DISCARDED, json.dumps({"ashby:a1": "2026-03-10"}))
        store.put(notice.EXCLUDED, json.dumps([{"name": "Globex", "since": "2026-03-01"}]))
        self.assertEqual(self.count(), (1, 1))
        store.put(notice.VISITED, json.dumps({"ashby:c3": "2026-03-10"}))
        self.assertEqual(self.count(), (0, 0))

    def test_the_english_switch_starts_as_the_settings_say(self):
        self.configure(ui={"english_only_default": True})
        self.assertEqual(self.count(), (2, 2))

    def test_the_applications(self):
        store.put(notice.APPLICATIONS, json.dumps([{"id": "1", "enlace": "https://jobs.ashbyhq.com/acme/a1",
                                                    "empresa": "", "puesto": "", "estado": "aplicado"},
                                                   {"id": "2", "empresa": "Initech", "puesto": "Staff Nurse"}]))
        self.assertEqual(self.count(), (1, 0))

    def test_companies_excluded_in_the_settings(self):
        """The page never gets their offers (`payloads_v1.offers_payload`), even those stored before."""
        self.configure(search={"excluded_companies": [{"name": "Acme", "reason": ""}]})
        self.assertEqual(self.count(), (2, 1))

    def test_the_lower_of_the_two_allowed_ages(self):
        old = an_offer("d4", company="Umbrella", posted_at="2026-03-08T09:00:00+01:00", posted_date="2026-03-08")
        jsonstore.write(paths.state_file(paths.OFFERS), last_sync(*self.offers, old, max_age_hours=168))
        self.assertEqual(self.count(), (4, 2))
        self.configure(search={"max_age_hours": 24})
        self.assertEqual(self.count(), (3, 2))

    def test_the_salary_settings(self):
        self.configure(search={"without_salary": "hide"})
        self.assertEqual(self.count(), (0, 0))

    def test_only_the_offers_of_that_sync(self):
        self.assertEqual(notice.count_sync("2026-03-10T08:00:00+01:00", 70), {"new": 0, "good": 0, "best": None})
        paths.state_file(paths.OFFERS).unlink()
        self.assertEqual(notice.count_sync(STARTED, 70), {"new": 0, "good": 0, "best": None})


class PageReadingTest(unittest.TestCase):
    """The small readings of web/js/model.js, as the page does them."""

    def test_company_keys(self):
        self.assertEqual(notice.company_key("Ácme Hëalth, S.L."), "acmehealthsl")
        self.assertEqual(notice.company_key("  "), "")
        self.assertEqual(notice.company_key(None), "")
        self.assertEqual(notice.company_key(42), "42")

    def test_link_keys(self):
        self.assertEqual(notice.link_key("https://www.Example.com/Jobs/1/apply/"), "example.com/jobs/1")
        self.assertEqual(notice.link_key("example.com/jobs/1"), "example.com/jobs/1")
        self.assertEqual(notice.link_key("https://boards.greenhouse.io/acme?gh_jid=123&x=1"),
                         "boards.greenhouse.io/acme?gh_jid=123")
        self.assertEqual(notice.link_key("https://www.indeed.example/viewjob?utm=x&JK=AAAA1111"),
                         "indeed.example/viewjob?jk=aaaa1111")
        self.assertNotEqual(notice.link_key("https://acme.example/jobdetail.ftl?job=123&lang=en"),
                            notice.link_key("https://acme.example/jobdetail.ftl?job=456&lang=en"))
        self.assertEqual(notice.link_key("https://acme.example/jobs/1?job="), "acme.example/jobs/1")
        self.assertEqual(notice.link_key("https://example.com"), "example.com")
        self.assertEqual(notice.link_key("https://www.linkedin.com/jobs/view/4012345678"), "linkedin:4012345678")
        self.assertEqual(notice.link_key("https://exa mple.com/x"), "https://exa mple.com/x")
        self.assertEqual(notice.link_key("https://[broken/x"), "https://[broken/x")

    def test_the_page_knows_the_same_legal_forms(self):
        page = (Path(__file__).resolve().parents[1] / "web/js/postings.js").read_text("utf-8")
        listed = re.search(r"const LEGAL_FORMS = new Set\(\[(.*?)\]\)", page, re.S)[1]
        self.assertEqual(set(re.findall(r"'(\w+)'", listed)), text.LEGAL_FORMS)

    def test_job_keys(self):
        self.assertEqual(notice.job_key("Ácme, Inc.", "C++ / C# Developer"), "acme · c++ c# developer")
        for case in fixture_json("offers/same_job.json"):           # tests/js/postings.test.js reads them too
            applied, offer = notice.job_key(*case["application"]), notice.job_key(*case["offer"])
            self.assertEqual(bool(applied) and applied == offer, case["same"], case)

    def test_texts_as_javascript_writes_them(self):
        self.assertEqual([notice.js_text(v) for v in (None, True, 3, 3.0, 2.5, [1, "a"], {"a": 1}, "x")],
                         ["", "true", "3", "3", "2.5", "1,a", "[object Object]", "x"])

    def test_saved_lists(self):
        self.assertEqual(notice.day_map('{"a": "2026-03-10", "b": 3}'), {"a": "2026-03-10"})
        self.assertEqual(notice.day_map("[1]"), {})
        self.assertEqual(notice.excluded_list('[{"name": " Acme "}, "Globex", {"name": "!!"}, {"x": 1}, 3]'),
                         ["Acme", "Globex"])
        self.assertEqual(notice.applications('[{"enlace": "x", "empresa": 5}, 3, null]'), [("x", "5", "")])
        for odd in (None, "", "{", "null"):
            self.assertEqual((notice.day_map(odd), notice.excluded_list(odd), notice.applications(odd)), ({}, [], []))

    def test_dates_as_the_browser_reads_them(self):
        self.assertEqual(notice.published("2026-03-10"), at(2026, 3, 10, 0, tz_hours=0), "a day: midnight UTC")
        self.assertEqual(notice.published("2026-03-10T09:00:00Z"), at(2026, 3, 10, 9, tz_hours=0))
        self.assertIsNone(notice.published("10/03/2026"))
        self.assertIsNone(notice.published(None))


# ---------- the notice of the system ----------

BEST = {"title": "Product Manager", "company": "Acme"}


class NoticeTextTest(unittest.TestCase):
    def test_in_each_language(self):
        cases = {
            "en": ("1 new job with a good fit · Product Manager at Acme",
                   "3 new jobs with a good fit · Product Manager at Acme and 2 more"),
            "es": ("1 oferta nueva que encaja bien · Product Manager en Acme",
                   "3 ofertas nuevas que encajan bien · Product Manager en Acme y 2 más"),
            "de": ("1 neue Stelle, die gut passt · Product Manager bei Acme",
                   "3 neue Stellen, die gut passen · Product Manager bei Acme und 2 weitere"),
        }
        for language, (one, many) in cases.items():
            self.assertEqual(notify.text(1, BEST, language), one, language)
            self.assertEqual(notify.text(3, BEST, language), many, language)
        self.assertEqual(set(notify.TEXTS), {"en", "es", "de"})
        self.assertEqual({frozenset(words) for words in notify.TEXTS.values()}, {frozenset(notify.TEXTS["en"])})

    def test_an_offer_is_only_what_an_application_gets(self):
        """The rule of the page's words (web/js/i18n/en.js and de.js): a posting is a "job" or a "Stelle"."""
        for language, word in (("en", "offer"), ("de", "angebot")):
            for said in (notify.text(1, BEST, language), notify.text(3, BEST, language), notify.sample(language)):
                self.assertNotIn(word, said.lower())

    def test_another_language_is_english(self):
        self.assertEqual(notify.text(1, BEST, "fr"), notify.text(1, BEST, "en"))
        self.assertEqual(notify.text(1, BEST, None), notify.text(1, BEST, "en"))

    def test_what_is_known_of_the_offer(self):
        self.assertEqual(notify.text(2, {"title": "Nurse", "company": ""}), "2 new jobs with a good fit · Nurse and 1 more")
        self.assertEqual(notify.text(1, {"title": "", "company": "Acme"}), "1 new job with a good fit · Acme")
        self.assertEqual(notify.text(4, None), "4 new jobs with a good fit")

    def test_one_line_without_control_characters_and_not_too_long(self):
        odd = {"title": "Nurse\n\tNights\x00\u2028" + "x" * 200, "company": "-- Acme\r\nHealth"}
        said = notify.text(1, odd, "en")
        self.assertNotRegex(said, r"[\x00-\x1f\u2028]")
        self.assertIn("at Acme Health", said)
        self.assertLessEqual(len(said), notify.MAX_TEXT)
        self.assertIn("…", said)
        self.assertEqual(notify.plain("---x"), "x")
        self.assertEqual(notify.plain(None), "")


class NoticeCommandTest(unittest.TestCase):
    NASTY = 'Acme" & (do shell script "touch /tmp/x") & "\\ $(id) `id` <b>&amp;'

    def test_macos_gets_a_fixed_script_and_the_texts_as_arguments(self):
        with mock.patch.object(notify.os.path, "exists", return_value=True):
            command = notify.command("Listlark", f"1 new offer · {self.NASTY}", platform="darwin")
        self.assertEqual(command[:7], ["/usr/bin/osascript", "-e", "on run argv", "-e",
                                       "display notification (item 2 of argv) with title (item 1 of argv)",
                                       "-e", "end run"])
        self.assertEqual(command[7:], ["Listlark", f"1 new offer · {self.NASTY}"],
                         "as they are, never inside the script")
        for part in command[1:7]:
            self.assertNotIn("Acme", part)

    def test_linux_gets_them_after_the_end_of_the_options(self):
        with mock.patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"):
            command = notify.command("Listlark", f"-1 · {self.NASTY}", platform="linux")
        self.assertEqual(command[:4], ["/usr/bin/notify-send", "--app-name=Listlark", "--", "Listlark"])
        self.assertEqual(command[4], '1 · Acme" &amp; (do shell script "touch /tmp/x") &amp; "\\ $(id) `id` '
                                     '&lt;b&gt;&amp;amp;')

    def test_where_there_is_no_way(self):
        with mock.patch.object(notify.shutil, "which", return_value=None):
            self.assertIsNone(notify.command("Listlark", "x", platform="linux"))
            self.assertEqual(notify.channel("linux"), "none")
        with mock.patch.object(notify.os.path, "exists", return_value=False):
            self.assertIsNone(notify.command("Listlark", "x", platform="darwin"))
            self.assertEqual(notify.channel("darwin"), "none")
        self.assertIsNone(notify.command("Listlark", "x", platform="win32"))
        self.assertEqual(notify.channel("win32"), "none")

    def test_channels(self):
        with mock.patch.object(notify.os.path, "exists", return_value=True):
            self.assertEqual(notify.channel("darwin"), "system")
        with mock.patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"):
            self.assertEqual(notify.channel("linux"), "system")


class SampleTest(unittest.TestCase):
    def test_in_each_language(self):
        self.assertEqual(notify.sample("en"), "This is how Listlark's notifications look")
        self.assertEqual(notify.sample("es"), "Así se ven los avisos de Listlark")
        self.assertEqual(notify.sample("de"), "So sehen die Benachrichtigungen von Listlark aus")
        self.assertEqual(notify.sample("fr"), notify.sample("en"))
        self.assertEqual(notify.sample(None), notify.sample("en"))


class SwitchedOffTest(unittest.TestCase):
    """LISTLARK_NOTIFICATIONS=none: no notice at all, whatever the computer could do."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {notify.SWITCH: "none"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nothing_is_shown_nor_built(self):
        with mock.patch.object(notify.os.path, "exists", return_value=True), \
                mock.patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"), \
                mock.patch.object(notify.subprocess, "run") as run, \
                mock.patch.object(notify, "ensure_notifier") as ensure:
            for platform in ("darwin", "linux"):
                self.assertEqual(notify.channel(platform), "none", platform)
                self.assertIsNone(notify.command("Listlark", "x", platform=platform), platform)
                self.assertFalse(notify.send("x", platform=platform), platform)
        run.assert_not_called()
        ensure.assert_not_called()

    def test_any_other_value_changes_nothing(self):
        for value in ("", "system", "no"):
            with mock.patch.dict(os.environ, {notify.SWITCH: value}), \
                    mock.patch.object(notify.os.path, "exists", return_value=True):
                self.assertEqual(notify.channel("darwin"), "system", value)


# ---------- the app that shows the notices on macOS ----------

def unquote_applescript(literal):
    """What an AppleScript string literal says: the reverse of the escaping, as AppleScript reads it."""
    assert literal[0] == literal[-1] == '"', literal
    out, i, inner = [], 0, literal[1:-1]
    while i < len(inner):
        c = inner[i]
        if c == "\\":
            out.append(inner[i + 1])
            i += 2
            continue
        assert c != '"', f"an unescaped quote ends the string early: {literal}"
        out.append(c)
        i += 1
    return "".join(out)


class ScriptTest(DataDirCase):
    def test_a_path_as_an_applescript_string(self):
        self.assertEqual(notify.applescript_text("/Users/a/notice.txt"), '"/Users/a/notice.txt"')
        self.assertEqual(notify.applescript_text('/a "b" \\c'), '"/a \\"b\\" \\\\c"')
        for path in ("/Users/a/Library/Application Support/Listlark/notifier/notice.txt", '/x/" & (do shell script "id") & "',
                     '/x\\', '\\"', "/carpeta/ñandú «b»/€", 'a"b\\"c\\\\'):
            literal = notify.applescript_text(path)
            self.assertEqual(unquote_applescript(literal), path, path)

    def test_a_control_character_is_refused(self):
        for path in ("/a\nb", "/a\rb", "/a\tb", "/a\x00b", "/a\x7fb", "/a\x85b", "/a\u2028b", "/a\u2029b"):
            with self.assertRaises(ValueError, msg=repr(path)):
                notify.applescript_text(path)

    def test_the_script_is_fixed_but_for_the_path(self):
        path = '/data "x"\\y/notifier/notice.txt'
        script = notify.notifier_script(path)
        lines = script.split("\n")
        self.assertEqual(len(lines), len(notify.NOTIFIER_SCRIPT))
        for written, fixed in zip(lines, notify.NOTIFIER_SCRIPT):
            if notify.PATH_PLACE in fixed:
                self.assertEqual(written, "    set noticePath to " + notify.applescript_text(path))
            elif notify.PAGE_PLACE in fixed:
                self.assertEqual(written, '    set pageAddress to "http://127.0.0.1:8765/#offers"')
            else:
                self.assertEqual(written, fixed)
        self.assertEqual(sum(notify.PATH_PLACE in line for line in notify.NOTIFIER_SCRIPT), 1)
        self.assertEqual(sum(notify.PAGE_PLACE in line for line in notify.NOTIFIER_SCRIPT), 1)
        self.assertIn("read (POSIX file noticePath) as «class utf8»", script)
        # the notice is shown once: the file goes once read, and a click on the notice (which opens the app again,
        # with nothing to show) opens the offers instead
        self.assertIn('do shell script "/bin/rm -f " & quoted form of noticePath', script)
        self.assertLess(script.index("/bin/rm -f"), script.index("display notification"))
        self.assertIn("open location pageAddress", script)
        self.assertIn("display notification noticeBody with title noticeTitle", script)
        self.assertEqual(script.splitlines()[0], "on run")
        self.assertEqual(script.splitlines()[-1], "end run")

    def test_a_click_opens_the_offers_of_this_listlark(self):
        self.configure(server={"port": 8811})
        self.assertIn('set pageAddress to "http://127.0.0.1:8811/#offers"', notify.notifier_script("/a/notice.txt"))
        self.assertIn('set pageAddress to "http://127.0.0.1:8765/#offers"',
                      notify.notifier_script("/a/notice.txt", page="http://127.0.0.1:8765/#offers"))

    def test_a_path_that_looks_like_the_place_is_put_once(self):
        script = notify.notifier_script("/x/{notice_path}/notice.txt")
        self.assertIn('set noticePath to "/x/{notice_path}/notice.txt"', script)
        self.assertEqual(script.count("{notice_path}"), 1)

    def test_the_marker_follows_the_version_and_the_script(self):
        one, other = notify.notifier_script("/a/notice.txt"), notify.notifier_script("/b/notice.txt")
        self.assertRegex(notify.marker(one), rf"^{notify.NOTIFIER_VERSION}-[0-9a-f]{{16}}$")
        self.assertEqual(notify.marker(one), notify.marker(one))
        self.assertNotEqual(notify.marker(one), notify.marker(other))
        before = notify.marker(one)
        with mock.patch.object(notify, "NOTIFIER_VERSION", notify.NOTIFIER_VERSION + 1):
            self.assertEqual(notify.marker(one).split("-"), [str(notify.NOTIFIER_VERSION), before.split("-")[1]])


def make_applet(app):
    """What `osacompile` leaves: an app bundle with its script, its program and its own Info.plist."""
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources" / "Scripts").mkdir(parents=True)
    (contents / "MacOS" / "applet").write_bytes(b"\xcf\xfa\xed\xfe")
    (contents / "Resources" / "Scripts" / "main.scpt").write_bytes(b"FasdUAS")
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump({"CFBundleExecutable": "applet", "CFBundleName": app.stem, "CFBundlePackageType": "APPL",
                       "CFBundleSignature": "aplt", "CFBundleIdentifier": "com.apple.ScriptEditor.id.Listlark"}, f)


class FakeTools:
    """The programs of the system, recorded and never run: `osacompile` leaves an app as it would, `codesign` and
    `open` say yes. `status`: {program: exit status}, `verify`: the exit status of `codesign --verify`, `fail`:
    {program: the exception it raises}."""

    def __init__(self):
        self.calls, self.status, self.fail, self.verify = [], {}, {}, 0
        self.signed_info = None         # the Info.plist as it was when the app was signed

    def names(self):
        return [os.path.basename(call[0]) + (" --verify" if "--verify" in call else "") for call in self.calls]

    def __call__(self, arguments, **options):
        assert options.get("capture_output") and options.get("timeout"), options
        name = os.path.basename(arguments[0])
        self.calls.append(list(arguments))
        if name in self.fail:
            raise self.fail[name]
        status = self.verify if "--verify" in arguments else self.status.get(name, 0)
        if name == "osacompile" and status == 0:
            make_applet(Path(arguments[2]))
        if name == "codesign" and "--force" in arguments and status == 0:
            with open(Path(arguments[-1]) / "Contents" / "Info.plist", "rb") as f:
                self.signed_info = plistlib.load(f)
        return subprocess.CompletedProcess(arguments, status, b"", b"")


class NotifierCase(DataDirCase):
    """A data folder of the test, and the programs of the system recorded (nothing is ever run, built for real or
    shown)."""

    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.tools = FakeTools()
        for target, value in ((notify.subprocess, "run"),):
            patcher = mock.patch.object(target, value, side_effect=self.tools)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(notify.SWITCH, None)
        self.folder = paths.data_dir() / "notifier"
        self.app = self.folder / "Listlark.app"
        self.message = self.folder / "notice.txt"

    def info(self):
        with open(self.app / "Contents" / "Info.plist", "rb") as f:
            return plistlib.load(f)

    def write_info(self, **changes):
        info = {**self.info(), **changes}
        with open(self.app / "Contents" / "Info.plist", "wb") as f:
            plistlib.dump({key: value for key, value in info.items() if value is not None}, f)


class BuildTest(NotifierCase):
    def test_where_it_lives(self):
        self.assertEqual(notify.notifier_app(), self.app)
        self.assertEqual(notify.message_file(), self.message)
        self.assertEqual(paths.notifier_dir(), self.data_dir.resolve() / "notifier", "in the data folder")
        self.assertNotIn("app", self.app.relative_to(paths.data_dir()).parts, "not inside app/")

    def test_built_with_the_system_tools(self):
        self.assertEqual(notify.ensure_notifier(), self.app)
        script = notify.notifier_script(self.message)
        self.assertEqual(self.tools.names(), ["osacompile", "codesign"])
        compile_call, sign_call = self.tools.calls
        fresh = compile_call[2]
        self.assertEqual(compile_call, ["/usr/bin/osacompile", "-o", fresh, "-e", script])
        self.assertEqual(Path(fresh).name, "Listlark.app")
        self.assertEqual(Path(fresh).parent.parent, self.folder, "built next to its place")
        self.assertNotEqual(Path(fresh), self.app)
        self.assertEqual(sign_call, ["/usr/bin/codesign", "--force", "--sign", "-", fresh])
        # the Info.plist was ours before it was signed, and keeps what osacompile wrote
        info = self.info()
        self.assertEqual(self.tools.signed_info, info)
        self.assertEqual({key: info[key] for key in ("CFBundleIdentifier", "CFBundleName", "CFBundleDisplayName",
                                                     "LSUIElement", notify.MARKER, notify.MESSAGE_KEY)},
                         {"CFBundleIdentifier": "local.listlark.notifier", "CFBundleName": "Listlark",
                          "CFBundleDisplayName": "Listlark", "LSUIElement": True,
                          notify.MARKER: notify.marker(script), notify.MESSAGE_KEY: str(self.message)})
        self.assertEqual(info["CFBundleExecutable"], "applet")
        self.assertEqual(sorted(path.name for path in (self.folder).iterdir()), ["Listlark.app"],
                         "nothing of the building is left")
        if os.name != "nt":
            self.assertEqual(os.stat(self.folder).st_mode & 0o777, 0o700)

    def test_once_built_it_is_only_checked(self):
        notify.ensure_notifier()
        self.tools.calls.clear()
        self.assertEqual(notify.ensure_notifier(), self.app)
        self.assertEqual(self.tools.calls, [["/usr/bin/codesign", "--verify", str(self.app)]])

    def assertRebuilt(self, what):
        self.tools.calls.clear()
        self.assertEqual(notify.ensure_notifier(), self.app, what)
        self.assertEqual([name for name in self.tools.names() if name != "codesign --verify"],
                         ["osacompile", "codesign"], what)
        self.assertEqual(self.info()[notify.MESSAGE_KEY], str(self.message), what)
        self.assertEqual(self.info()[notify.MARKER], notify.marker(notify.notifier_script(self.message)), what)

    def test_built_again_when_missing_or_damaged(self):
        notify.ensure_notifier()
        contents = self.app / "Contents"
        damages = {
            "the app is gone": lambda: shutil.rmtree(self.app),
            "its Info.plist is gone": lambda: (contents / "Info.plist").unlink(),
            "its Info.plist is not one": lambda: (contents / "Info.plist").write_bytes(b"\x00 not a plist <"),
            "its Info.plist is a list": lambda: (contents / "Info.plist").write_bytes(plistlib.dumps([1])),
            "its program is gone": lambda: (contents / "MacOS" / "applet").unlink(),
            "its script is gone": lambda: (contents / "Resources" / "Scripts" / "main.scpt").unlink(),
            "it names no program": lambda: self.write_info(CFBundleExecutable=None),
            "it names a program elsewhere": lambda: self.write_info(CFBundleExecutable="../../applet"),
            "another identifier": lambda: self.write_info(CFBundleIdentifier="com.apple.ScriptEditor.id.Listlark"),
            "a file in its place": lambda: (shutil.rmtree(self.app), self.app.write_text("x")),
        }
        for what, damage in damages.items():
            damage()
            self.assertRebuilt(what)

    def test_built_again_when_its_signature_does_not_hold(self):
        notify.ensure_notifier()
        self.tools.verify = 1
        self.tools.calls.clear()
        notify.ensure_notifier()
        self.assertEqual(self.tools.names(), ["codesign --verify", "osacompile", "codesign"])

    def test_built_again_for_another_version_or_another_message_file(self):
        notify.ensure_notifier()
        with mock.patch.object(notify, "NOTIFIER_VERSION", notify.NOTIFIER_VERSION + 1):
            self.assertRebuilt("another version of the notifier")
        self.write_info(**{notify.MARKER: "0-0000000000000000"})
        self.assertRebuilt("another marker")
        self.write_info(**{notify.MESSAGE_KEY: "/somewhere/else/notice.txt"})
        self.assertRebuilt("another message file in its Info.plist")
        self.write_info(**{notify.MARKER: None})
        self.assertRebuilt("no marker at all")

    def test_a_link_in_its_place_is_replaced_and_what_it_points_to_left_alone(self):
        elsewhere = self.data_dir / "elsewhere.app"
        make_applet(elsewhere)
        paths.ensure_private_dir(self.app.parent)
        symlink(self, elsewhere, self.app)
        self.assertEqual(notify.ensure_notifier(), self.app)
        self.assertFalse(self.app.is_symlink())
        self.assertTrue((elsewhere / "Contents" / "Info.plist").is_file())
        self.assertNotIn("codesign --verify", self.tools.names(), "a link is never taken for the app")

    def test_when_it_cannot_be_built_the_reason_is_logged(self):
        cases = {"osacompile fails": ({"osacompile": 1}, {}, "osacompile (exit status 1)"),
                 "codesign fails": ({"codesign": 1}, {}, "codesign (exit status 1)"),
                 "osacompile is not there": ({}, {"osacompile": FileNotFoundError("osacompile")}, "osacompile"),
                 "codesign hangs": ({}, {"codesign": subprocess.TimeoutExpired("codesign", 60)}, "codesign")}
        logging.getLogger("listlark").setLevel(logging.WARNING)
        for what, (status, fail, said) in cases.items():
            self.tools.status, self.tools.fail = status, fail
            with self.assertLogs("listlark.schedule.notify", level="WARNING") as logs:
                self.assertIsNone(notify.ensure_notifier(), what)
            self.assertIn(f"could not be built ({said})", logs.output[-1], what)
            self.assertFalse(self.app.exists(), what)
            self.assertEqual([p.name for p in (self.folder).iterdir()], [], what)

    def test_a_failed_build_leaves_the_app_there_was(self):
        notify.ensure_notifier()
        self.write_info(**{notify.MARKER: "0-old"})
        self.tools.status = {"codesign": 1}
        self.assertIsNone(notify.ensure_notifier())
        self.assertEqual(self.info()[notify.MARKER], "0-old", "the old one is only replaced by a whole new one")

    def test_osacompile_leaves_no_info_plist(self):
        def compile_without_plist(arguments, **options):
            result = FakeTools.__call__(self.tools, arguments, **options)
            if os.path.basename(arguments[0]) == "osacompile":
                (Path(arguments[2]) / "Contents" / "Info.plist").unlink()
            return result
        with mock.patch.object(notify.subprocess, "run", side_effect=compile_without_plist):
            self.assertIsNone(notify.ensure_notifier())
        self.assertEqual(self.tools.names(), ["osacompile"], "nothing is signed")

    def test_a_data_folder_whose_path_cannot_go_into_the_script(self):
        with mock.patch.object(notify.paths, "notifier_dir", return_value=Path("/tmp/odd\nfolder/notifier")):
            self.assertIsNone(notify.ensure_notifier())
        self.assertEqual(self.tools.calls, [])


def osascript_there():
    """`osascript` is there, whatever this computer has; every other path is looked for as usual."""
    exists = os.path.exists
    return mock.patch.object(notify.os.path, "exists", side_effect=lambda path: path == notify.OSASCRIPT or exists(path))


class SendTest(NotifierCase):
    BODY = "3 new jobs with a good fit · Nurse at Acme\n\t\x00and 2 more"

    def test_on_a_mac_the_app_shows_it(self):
        self.assertTrue(notify.send(self.BODY, platform="darwin"))
        self.assertEqual(self.tools.names(), ["osacompile", "codesign", "open"])
        self.assertEqual(self.tools.calls[-1], ["/usr/bin/open", "-g", str(self.app)])
        self.assertEqual(self.message.read_text("utf-8"),
                         "Listlark\n3 new jobs with a good fit · Nurse at Acme and 2 more")
        if os.name != "nt":
            self.assertEqual(os.stat(self.message).st_mode & 0o777, 0o600)
        # the next one finds the app ready
        self.tools.calls.clear()
        self.assertTrue(notify.send("1 new offer", title="Listlark -x\n", platform="darwin"))
        self.assertEqual(self.tools.names(), ["codesign --verify", "open"])
        self.assertEqual(self.message.read_text("utf-8"), "Listlark -x\n1 new offer")

    def test_nothing_of_the_notice_goes_into_a_script_or_a_command(self):
        nasty = 'Acme" & (do shell script "touch /tmp/x") & "\\ $(id)'
        self.assertTrue(notify.send(nasty, title=nasty, platform="darwin"))
        for call in self.tools.calls:
            self.assertFalse(any("Acme" in part for part in call), call)
        self.assertEqual(self.message.read_text("utf-8"), f"{notify.plain(nasty, notify.MAX_NAME)}\n{nasty}")

    def test_when_the_app_cannot_be_built_osascript_shows_it(self):
        self.tools.status = {"osacompile": 1}
        with osascript_there():
            self.assertTrue(notify.send("3 new offers", platform="darwin"))
        self.assertEqual(self.tools.names(), ["osacompile", "osascript"])
        self.assertEqual(self.tools.calls[-1][-2:], ["Listlark", "3 new offers"])
        self.assertFalse(self.message.exists())

    def test_when_the_app_cannot_be_started_osascript_shows_it(self):
        logging.getLogger("listlark").setLevel(logging.WARNING)
        self.tools.status = {"open": 1}
        with osascript_there(), \
                self.assertLogs("listlark.schedule.notify", level="WARNING") as logs:
            self.assertTrue(notify.send("3 new offers", platform="darwin"))
        self.assertEqual(self.tools.names(), ["osacompile", "codesign", "open", "osascript"])
        self.assertIn("could not be started (exit status 1)", logs.output[0])
        self.tools.calls.clear()
        self.tools.fail = {"open": OSError("no open")}
        with osascript_there(), self.assertLogs("listlark.schedule.notify", level="WARNING") as logs:
            self.assertTrue(notify.send("3 new offers", platform="darwin"))
        self.assertIn("could not be started (not run)", logs.output[-1])
        self.assertEqual(self.tools.names(), ["codesign --verify", "open", "osascript"])

    def test_when_the_notice_cannot_be_written_osascript_shows_it(self):
        with mock.patch.object(notify.jsonstore, "write_text", side_effect=PermissionError("no")), osascript_there():
            self.assertTrue(notify.send("3 new offers", platform="darwin"))
        self.assertEqual(self.tools.names(), ["osacompile", "codesign", "osascript"])

    def test_when_neither_works_it_says_so(self):
        self.tools.status = {"osacompile": 1, "osascript": 1}
        with osascript_there():
            self.assertFalse(notify.send("x", platform="darwin"))
        self.tools.fail = {"osascript": subprocess.TimeoutExpired("osascript", 15)}
        with osascript_there():
            self.assertFalse(notify.send("x", platform="darwin"))

    def test_elsewhere_there_is_no_app(self):
        with mock.patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"):
            self.assertTrue(notify.send("3 new offers", platform="linux"))
        self.assertEqual(self.tools.calls, [["/usr/bin/notify-send", "--app-name=Listlark", "--", "Listlark",
                                             "3 new offers"]])
        self.assertFalse((self.folder).exists())
        self.tools.calls.clear()
        with mock.patch.object(notify.shutil, "which", return_value=None):
            self.assertFalse(notify.send("x", platform="linux"))
        self.assertFalse(notify.send("x", platform="win32"))
        self.assertEqual(self.tools.calls, [])

    def test_the_command_is_given_the_texts(self):
        with mock.patch.object(notify, "command", return_value=None) as command, \
                mock.patch.object(notify, "ensure_notifier", return_value=None):
            self.assertFalse(notify.send("3 new offers", platform="darwin"))
        command.assert_called_once_with("Listlark", "3 new offers", "darwin")


if __name__ == "__main__":
    unittest.main()
