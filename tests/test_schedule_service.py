"""The automatic sync from outside: its settings in `/api/v1/settings`, the key and the route the macOS job calls,
the job itself (launchd is recorded, never asked), `python3 -m listlark scheduled-sync`, and the server's clock.

Nothing here reaches the system's launchd, the real data folder or the default port: the job's files go to a folder
of the test, launchctl is recorded, the command's request goes to a server of the test or to a fake connection.
Every value is invented.
"""

import http.client
import io
import json
import logging
import os
import plistlib
import shutil
import tempfile
import threading
import types
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from listlark import cli, config, paths, service_macos, store
from listlark.errors import ListlarkError
from listlark.schedule import job, notify, runner, settings, state, trigger
from listlark.server import api_schedule_v1, app

from .support import DataDirCase, error, quiet_log, symlink
from .test_api_settings_v1 import SettingsCase
from .test_api_v1 import EVIL, STARTED, ServerCase
from .test_cli_service import PORT, ServiceCase, run_cli

KEY = "Invented-key-for-the-tests_0123456789abcdefghij"       # shaped as a real one, made up


def write_key(text=KEY, mode=0o600):
    paths.ensure_private_dir(paths.state_dir())
    path = trigger.token_file()
    path.write_text(text, "ascii")
    os.chmod(path, mode)
    return path


# ---------- the settings ----------

class ScheduleSettingsTest(SettingsCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(runner.job, "update", return_value="no_service")
        self.job = patcher.start()
        self.addCleanup(patcher.stop)

    def test_every_setting(self):
        body = {"enabled": True, "times": ["19:00", "07:30"], "days": "weekdays", "sources": "all",
                "apify_monthly_cap": 2.5, "notify": False, "notify_min_fit": 85}
        status, found = self.put({"schedule": body})
        self.assertEqual(status, 200)
        self.assertEqual({key: found["schedule"][key] for key in body}, {**body, "times": ["07:30", "19:00"]})
        self.assertEqual(self.saved(), {"schedule": {**body, "times": ["07:30", "19:00"]}})
        self.assertEqual(self.get()["schedule"], found["schedule"])

    def test_one_at_a_time(self):
        self.put({"schedule": {"notify_min_fit": 90}})
        self.put({"schedule": {"days": "weekdays"}})
        self.assertEqual(self.saved(), {"schedule": {"notify_min_fit": 90, "days": "weekdays"}})
        status, found = self.put({"schedule": {"times": ["06:00"]}})
        self.assertEqual(found["schedule"]["times"], ["06:00"])
        self.assertEqual(self.saved()["schedule"]["times"], ["06:00"], "a list is replaced, not merged")

    def test_what_the_page_was_given_can_be_sent_back(self):
        state.note(last_run={"at": STARTED, "trigger": "schedule", "new": 4, "good": 1, "skipped_paid": None,
                             "error": None})
        before = self.get()["schedule"]
        self.assertEqual(set(before), set(settings.FIELDS) | {"last_run", "next_run", "how", "notifications"})
        self.assertEqual(self.put({"schedule": {**before, "last_run": None, "how": "service", "next_run": "x",
                                                "notifications": "system"}}), (200, self.get()))
        self.assertFalse(paths.config_file().exists(), "nothing changed")
        self.assertEqual(self.get()["schedule"]["last_run"]["new"], 4, "what only the server knows stays its own")

    def test_what_is_refused(self):
        for body, field in [({"schedule": []}, "schedule"), ({"schedule": None}, "schedule"),
                            ({"schedule": {"hour": "08:00"}}, "schedule.hour"),
                            ({"schedule": {"times": ["08:00", "08:00"]}}, "schedule.times[1]"),
                            ({"schedule": {"times": ["8am"]}}, "schedule.times[0]"),
                            ({"schedule": {"times": []}}, "schedule.times"),
                            ({"schedule": {"enabled": "yes"}}, "schedule.enabled"),
                            ({"schedule": {"apify_monthly_cap": -1}}, "schedule.apify_monthly_cap"),
                            ({"schedule": {"notify_min_fit": 150}}, "schedule.notify_min_fit"),
                            ({"search": {"without_salary": "hide"}, "schedule": {"days": "sundays"}}, "schedule.days")]:
            self.assertRefused(body, field)
        self.job.assert_not_called()

    def test_changing_when_it_runs_updates_the_job_and_rearms_the_clock(self):
        self.put({"schedule": {"notify": False, "sources": "all", "apify_monthly_cap": 1, "notify_min_fit": 50}})
        self.job.assert_not_called()
        self.assertIsNone(state.read()["armed_at"])
        self.put({"schedule": {"enabled": True}})
        self.assertEqual(self.job.call_count, 1)
        self.assertEqual(state.read()["armed_at"], STARTED)
        self.put({"schedule": {"enabled": True}})
        self.assertEqual(self.job.call_count, 1, "sent again as it was: nothing changes")
        self.put({"schedule": {"times": ["10:00", "20:00"]}})
        self.put({"schedule": {"days": "weekdays"}})
        self.assertEqual(self.job.call_count, 3)

    def test_with_the_settings_unreadable_nothing_is_written_nor_changed(self):
        paths.ensure_private_dir(paths.data_dir())
        paths.config_file().write_text("{not json", "utf-8")
        config.reset_cache()
        self.assertEqual(self.put({"schedule": {"enabled": True}}), (500, error("config_unreadable", file="config.json")))
        self.job.assert_not_called()


# ---------- the key ----------

class KeyTest(DataDirCase):
    def test_none_until_the_command_makes_it(self):
        self.assertIsNone(trigger.read_token())
        self.assertFalse(trigger.accepts(f"Bearer {KEY}"))
        made = trigger.ensure_token()
        self.assertRegex(made, r"^[A-Za-z0-9_-]{43}$")
        self.assertEqual(trigger.token_file(), paths.state_dir() / "schedule.token")
        self.assertEqual(trigger.read_token(), made)
        self.assertEqual(trigger.ensure_token(), made, "made once")
        if os.name != "nt":
            self.assertEqual(trigger.token_file().stat().st_mode & 0o777, 0o600)
            self.assertEqual(paths.state_dir().stat().st_mode & 0o077, 0)

    def test_what_is_accepted(self):
        write_key()
        for header in (f"Bearer {KEY}", f"bearer {KEY}", f"  Bearer   {KEY}  "):
            self.assertTrue(trigger.accepts(header), header)
        for header in (None, "", "Bearer", "Bearer ", KEY, f"Basic {KEY}", f"Bearer {KEY}x", f"Bearer {KEY[:-1]}",
                       f"Bearer {KEY.lower()}", f"Bearer {KEY} {KEY}", f"Bearer {KEY}é", 42):
            self.assertFalse(trigger.accepts(header), header)

    def test_a_key_others_could_read_or_change_is_no_key(self):
        if os.name == "nt":
            self.skipTest("the permissions of the file are not those of POSIX")
        for mode in (0o640, 0o604, 0o620, 0o602, 0o666):
            write_key(mode=mode)
            self.assertIsNone(trigger.read_token(), oct(mode))
            self.assertFalse(trigger.accepts(f"Bearer {KEY}"), oct(mode))
        made = trigger.ensure_token()
        self.assertNotEqual(made, KEY, "the command makes a new one in its place")
        self.assertEqual(trigger.token_file().stat().st_mode & 0o777, 0o600)

    def test_a_link_or_a_folder_is_no_key(self):
        elsewhere = Path(tempfile.mkdtemp(prefix="listlark-key-"))
        self.addCleanup(shutil.rmtree, elsewhere, ignore_errors=True)
        (elsewhere / "key").write_text(KEY, "ascii")
        os.chmod(elsewhere / "key", 0o600)
        paths.ensure_private_dir(paths.state_dir())
        symlink(self, elsewhere / "key", trigger.token_file())
        self.assertIsNone(trigger.read_token())
        trigger.token_file().unlink()
        trigger.token_file().mkdir()
        self.assertIsNone(trigger.read_token())

    def test_what_does_not_look_like_a_key_is_no_key(self):
        for text in ("short", "x" * 31, "x" * 129, "key with spaces in it 0123456789abcdef", "ñ" * 40, ""):
            write_key(text) if text.isascii() else trigger.token_file().write_bytes(text.encode("utf-8"))
            os.chmod(trigger.token_file(), 0o600)
            self.assertIsNone(trigger.read_token(), text)
        write_key(KEY + "\n")
        self.assertEqual(trigger.read_token(), KEY, "a line end is not part of it")


class FakeConnection:
    """What `trigger.ask` uses instead of `http.client.HTTPConnection`: records, answers, or fails."""

    def __init__(self, answers):
        self.answers, self.made, self.sent, self.closed = list(answers), [], [], 0

    def __call__(self, host, port, timeout=None):
        self.made.append((host, port, timeout))
        return self

    def request(self, method, path, body=None, headers=None):
        self.sent.append((method, path, body, dict(headers)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        self.answer = answer

    def getresponse(self):
        status, content = self.answer
        return types.SimpleNamespace(status=status, read=lambda limit=None: content)

    def close(self):
        self.closed += 1


class AskTest(DataDirCase):
    def ask(self, answers, **options):
        self.connection, self.pauses = FakeConnection(answers), []
        return trigger.ask(PORT, connect=self.connection, pause=self.pauses.append, **options)

    def test_the_request(self):
        self.assertEqual(self.ask([(202, b'{"outcome": "started"}')]), (202, {"outcome": "started"}))
        key = trigger.read_token()
        self.assertTrue(key, "made by the command")
        self.assertEqual(self.connection.made, [("127.0.0.1", PORT, trigger.TIMEOUT)])
        self.assertEqual(self.connection.sent, [("POST", "/api/v1/schedule/run", b"{}", {
            "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{PORT}", "X-Listlark-Request": "1",
            "Authorization": f"Bearer {key}"})])
        self.assertEqual(self.connection.closed, 1)

    def test_the_key_in_the_folder(self):
        write_key()
        self.ask([(202, b"{}")])
        self.assertEqual(self.connection.sent[0][3]["Authorization"], f"Bearer {KEY}")

    def test_while_nothing_answers_it_tries_again(self):
        found = self.ask([ConnectionRefusedError(), http.client.RemoteDisconnected("gone"), (409, json.dumps(
            {"error": {"code": "schedule_disabled", "params": {}}}).encode())])
        self.assertEqual(found, (409, {"error": {"code": "schedule_disabled", "params": {}}}))
        self.assertEqual(self.pauses, [trigger.PAUSE, trigger.PAUSE])
        self.assertEqual(self.connection.closed, 3)

    def test_nobody_answers(self):
        self.assertEqual(self.ask([ConnectionRefusedError()] * 3), (None, {}))
        self.assertEqual(self.pauses, [trigger.PAUSE] * 2)

    def test_an_answer_that_is_not_an_object(self):
        self.assertEqual(self.ask([(500, b"<html>")]), (500, {}))
        self.assertEqual(self.ask([(200, b"[1]")]), (200, {}))

    def test_without_a_key_it_asks_nothing(self):
        with mock.patch.object(trigger, "ensure_token", return_value=None):
            self.assertEqual(self.ask([(202, b"{}")]), (None, {}))
        self.assertEqual(self.connection.made, [])


# ---------- the route ----------

class RouteTest(ServerCase):
    """POST /api/v1/schedule/run, over HTTP: the page's rules first, then the key."""

    def setUp(self):
        super().setUp()
        write_key()
        patcher = mock.patch.object(runner, "start", return_value="started")
        self.start = patcher.start()
        self.addCleanup(patcher.stop)

    def keyed(self, key=KEY, **extra):
        return self.own(Authorization=f"Bearer {key}", **extra)

    def run_now(self, headers, host=True, body=b"{}"):
        return self.request("POST", "/api/v1/schedule/run", headers, body, host=host)

    def assertRefused(self, answer, what):
        self.assertEqual((answer[0], answer[2]), (403, error("forbidden")), what)

    def test_with_the_key_it_starts(self):
        status, headers, answer = self.run_now(self.keyed())
        self.assertEqual((status, answer), (202, {"outcome": "started"}))
        self.start.assert_called_once_with()
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_refused_without_the_key_or_with_another(self):
        cases = {"no key": self.own(), "another key": self.keyed("Another-invented-key_0123456789abcdefghijkl"),
                 "the key but not as a bearer": self.own(Authorization=f"Basic {KEY}"),
                 "the key in another header": self.own(**{"X-Listlark-Key": KEY}),
                 "only part of it": self.keyed(KEY[:32])}
        for what, headers in cases.items():
            self.assertRefused(self.run_now(headers), what)
        self.assertRefused(self.request("POST", f"/api/v1/schedule/run?key={KEY}", self.own(), b"{}"), "in the address")
        self.start.assert_not_called()

    def test_refused_with_the_key_from_anywhere_but_the_app_itself(self):
        cases = {
            "another site": self.keyed(Origin=EVIL),
            "another port": self.keyed(Origin=f"http://127.0.0.1:{self.port + 1}"),
            "a file opened from disk": self.keyed(Origin="null"),
            "the browser says cross-site": self.keyed(**{"Sec-Fetch-Site": "cross-site"}),
            "without the request header": {"Origin": self.origin, "Authorization": f"Bearer {KEY}"},
            "without any origin": {"X-Listlark-Request": "1", "Authorization": f"Bearer {KEY}"},
        }
        for what, headers in cases.items():
            self.assertRefused(self.run_now(headers), what)
        for host in (f"localhost:{self.port}", "evil.example", f"127.0.0.1:{self.port + 1}"):
            self.assertRefused(self.run_now(self.keyed(Origin=f"http://{host}"), host=host), host)
            self.assertRefused(self.run_now(self.keyed(), host=host), host)
        self.assertRefused(self.run_now(self.keyed(), host=None), "no Host at all")
        self.start.assert_not_called()

    def test_without_a_key_in_the_folder_nothing_is_accepted(self):
        trigger.token_file().unlink()
        for headers in (self.keyed(), self.own(Authorization="Bearer "), self.own(Authorization="Bearer None")):
            self.assertRefused(self.run_now(headers), headers)
        self.start.assert_not_called()

    def test_the_refusal_says_which_rule_only_in_the_log(self):
        logger = logging.getLogger("listlark")
        logger.setLevel(logging.WARNING)
        with self.assertLogs("listlark.server", level="WARNING") as logs:
            self.run_now(self.own())
            self.run_now(self.keyed(Origin=EVIL))
        self.assertEqual([record.getMessage() for record in logs.records], [
            "Refused POST /api/v1/schedule/run (schedule_key)", "Refused POST /api/v1/schedule/run (origin)"])
        self.assertNotIn(KEY, " ".join(logs.output))

    def test_switched_off_or_already_running(self):
        self.start.return_value = "disabled"
        self.assertEqual(self.run_now(self.keyed())[::2], (409, error("schedule_disabled")))
        self.start.return_value = "already_running"
        self.assertEqual(self.run_now(self.keyed())[::2], (409, error("schedule_already_running")))

    def test_a_big_body_is_not_read(self):
        status, _, answer = self.run_now(self.keyed(), body=b"{" + b" " * 200_000 + b"}")
        self.assertEqual((status, answer["error"]["code"]), (400, "bad_request"), "the usual limit of 100 KB")
        self.start.assert_not_called()

    def test_what_the_command_sends_is_accepted(self):
        """`trigger.ask` against this server, as the macOS job would ask the real one."""
        self.assertEqual(trigger.ask(self.port, timeout=5, attempts=1), (202, {"outcome": "started"}))
        self.start.assert_called_once_with()

    def test_the_page_never_calls_it(self):
        here = Path(__file__).resolve().parent.parent / "web"
        for path in here.rglob("*.js"):
            self.assertNotIn("schedule/run", path.read_text("utf-8"), path)
        self.assertEqual(list(api_schedule_v1.routes()), [("POST", "/api/v1/schedule/run"),
                                                          ("POST", "/api/v1/schedule/notice-test")])


class NoticeTestRouteTest(ServerCase):
    """POST /api/v1/schedule/notice-test, over HTTP: the page's rules, then a sample notice in the app's language. No
    notice is ever shown: what shows it is replaced (and, in the last test, the programs of the system are recorded)."""

    def setUp(self):
        super().setUp()
        self.patchers = [mock.patch.object(notify, "channel", return_value="system"),
                         mock.patch.object(notify, "send", return_value=True)]
        self.channel, self.send = (patcher.start() for patcher in self.patchers)
        for patcher in self.patchers:
            self.addCleanup(patcher.stop)

    def notice_test(self, headers, body=None, host=True):
        return self.request("POST", "/api/v1/schedule/notice-test", headers, {} if body is None else body, host=host)

    def assertRefused(self, answer, what):
        self.assertEqual((answer[0], answer[2]), (403, error("forbidden")), what)

    def test_a_sample_notice_in_the_language_of_the_page(self):
        status, headers, answer = self.notice_test(self.own(), {"language": "de"})
        self.assertEqual((status, answer), (200, {"sent": True, "channel": "system"}))
        self.send.assert_called_once_with("So sehen die Benachrichtigungen von Listlark aus")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(config.get("ai.language"), "de", "kept for the notices that come unasked")

    def test_without_a_language_the_app_s_own(self):
        store.put("tracking-settings-v1", json.dumps({"language": "es"}))
        for body in ({}, {"language": "fr"}, {"language": 7}):
            self.send.reset_mock()
            self.assertEqual(self.notice_test(self.own(), body)[::2], (200, {"sent": True, "channel": "system"}))
            self.send.assert_called_once_with("Así se ven los avisos de Listlark")
        store.delete("tracking-settings-v1")
        self.send.reset_mock()
        self.notice_test(self.own())
        self.send.assert_called_once_with("This is how Listlark's notifications look")

    def test_when_the_system_does_not_take_it(self):
        self.send.return_value = False
        self.assertEqual(self.notice_test(self.own(), {"language": "en"})[::2],
                         (200, {"sent": False, "channel": "system"}))

    def test_where_this_computer_cannot_show_any(self):
        self.channel.return_value = "none"
        self.assertEqual(self.notice_test(self.own(), {"language": "en"})[::2],
                         (409, {"error": {"code": "notifications_unavailable", "params": {}}, "sent": False,
                                "channel": "none"}))
        self.send.assert_not_called()

    def test_refused_from_anywhere_but_the_page_itself(self):
        cases = {
            "without the request header": {"Origin": self.origin},
            "with another request header": self.own(**{"X-Listlark-Request": "yes"}),
            "without any origin": {"X-Listlark-Request": "1"},
            "another site": self.own(Origin=EVIL),
            "another port": self.own(Origin=f"http://127.0.0.1:{self.port + 1}"),
            "a file opened from disk": self.own(Origin="null"),
            "the browser says cross-site": self.own(**{"Sec-Fetch-Site": "cross-site"}),
            "a plain form from another site": {"Origin": EVIL, "Content-Type": "text/plain"},
        }
        for what, headers in cases.items():
            self.assertRefused(self.notice_test(headers, {"language": "de"}), what)
        for host in (f"localhost:{self.port}", "evil.example", f"127.0.0.1:{self.port + 1}"):
            self.assertRefused(self.notice_test(self.own(Origin=f"http://{host}"), host=host), host)
            self.assertRefused(self.notice_test(self.own(), host=host), host)
        self.assertRefused(self.notice_test(self.own(), host=None), "no Host at all")
        self.assertRefused(self.request("GET", "/api/v1/schedule/notice-test", {"Origin": EVIL}), "read from elsewhere")
        self.send.assert_not_called()
        self.channel.assert_not_called()
        self.assertIsNone(config.get("ai.language"), "nothing kept either")

    def test_only_a_post(self):
        self.assertEqual(self.request("GET", "/api/v1/schedule/notice-test")[::2], (404, error("not_found")))
        self.send.assert_not_called()

    def test_the_whole_way_on_a_mac_with_the_programs_recorded(self):
        """notify itself, with every program of the system recorded: the app is built in the data folder of the test
        and started, and the notice written next to it; nothing is run."""
        from .test_schedule import FakeTools
        self.patchers[1].stop()     # the real send of notify, from here on
        tools = FakeTools()
        for patcher in (mock.patch.object(notify.subprocess, "run", side_effect=tools),
                        mock.patch.object(notify.sys, "platform", "darwin"),
                        mock.patch.dict(os.environ)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(notify.SWITCH, None)
        self.assertEqual(self.notice_test(self.own(), {"language": "es"})[::2], (200, {"sent": True, "channel": "system"}))
        app = paths.notifier_dir() / "Listlark.app"
        self.assertEqual(tools.names(), ["osacompile", "codesign", "open"])
        self.assertEqual(tools.calls[-1], ["/usr/bin/open", "-g", str(app)])
        self.assertEqual((paths.notifier_dir() / "notice.txt").read_text("utf-8"),
                         "Listlark\nAsí se ven los avisos de Listlark")


# ---------- the macOS job ----------

class JobCase(ServiceCase):
    def setUp(self):
        super().setUp()
        self.job_path = self.plist_path.with_name("local.listlark.schedule.plist")
        self.replace(service_macos, "available", lambda: True)

    def install_service(self):
        service_macos.install()
        self.commands.clear()

    def job_written(self):
        with open(self.job_path, "rb") as f:
            return plistlib.load(f)

    def schedule(self, **changes):
        self.configure(schedule=changes)
        return settings.current()


class SchedulePlistTest(JobCase):
    def test_what_launchd_is_told(self):
        found = service_macos.schedule_plist("/opt/example/bin/python3", PORT, self.data_dir, ["07:30", "18:00"],
                                             "every_day")
        self.assertEqual(found, {
            "Label": "local.listlark.schedule",
            "ProgramArguments": ["/opt/example/bin/python3", "-m", "listlark", "scheduled-sync", "--port", str(PORT)],
            "WorkingDirectory": str(self.data_dir / "app"),
            "EnvironmentVariables": {"LISTLARK_DATA_DIR": str(self.data_dir)},
            "StartCalendarInterval": [{"Hour": 7, "Minute": 30}, {"Hour": 18, "Minute": 0}],
            "StandardOutPath": str(self.data_dir / "logs" / "service.log"),
            "StandardErrorPath": str(self.data_dir / "logs" / "service.log"),
            "ProcessType": "Background",
        })
        plistlib.dumps(found)

    def test_weekdays(self):
        self.assertEqual(service_macos.calendar(["08:05"], "weekdays"),
                         [{"Weekday": day, "Hour": 8, "Minute": 5} for day in (1, 2, 3, 4, 5)])
        self.assertEqual(len(service_macos.calendar(["08:00", "12:00", "16:00", "20:00"], "weekdays")), 20)

    def test_the_service_of_this_folder(self):
        self.assertIsNone(service_macos.installed_service())
        self.install_service()
        self.assertEqual(service_macos.installed_service(), ("/opt/example/bin/python3", PORT))
        other = Path(tempfile.mkdtemp(prefix="listlark-other-"))
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        with mock.patch.object(paths, "data_dir", return_value=other):
            self.assertIsNone(service_macos.installed_service(), "the service of another data folder")
        self.replace(service_macos, "available", lambda: False)
        self.assertIsNone(service_macos.installed_service(), "on another system")

    def test_a_service_file_that_cannot_be_trusted(self):
        self.install_service()
        good = self.written()
        for changes in ({"Label": "local.other"}, {"EnvironmentVariables": "LISTLARK_DATA_DIR"}, {"ProgramArguments": []},
                        {"ProgramArguments": [7]}, {"Sockets": {}}, {"Sockets": {"Listeners": {"SockServiceName": "x"}}},
                        {"Sockets": {"Listeners": {"SockServiceName": "70000"}}}):
            with open(self.plist_path, "wb") as f:
                plistlib.dump({**good, **changes}, f)
            self.assertIsNone(service_macos.installed_service(), changes)
        self.plist_path.write_bytes(b"not a plist")
        self.assertIsNone(service_macos.installed_service())


class UpdateScheduleTest(JobCase):
    def test_without_the_service_nothing_is_done(self):
        self.assertEqual(service_macos.update_schedule(self.schedule(enabled=True)), "no_service")
        self.assertEqual(self.commands, [])
        self.assertFalse(self.job_path.exists())

    def test_switched_on_changed_and_switched_off(self):
        self.install_service()
        self.assertEqual(service_macos.update_schedule(self.schedule(enabled=False)), "unchanged")
        self.assertEqual(self.commands, [])

        self.assertEqual(service_macos.update_schedule(self.schedule(enabled=True, times=["09:15"])), "written")
        self.assertEqual(self.commands, [["launchctl", "bootstrap", self.domain, str(self.job_path)]])
        self.assertEqual(self.job_written(), service_macos.schedule_plist(
            "/opt/example/bin/python3", PORT, paths.data_dir(), ["09:15"], "every_day"))
        self.assertTrue(paths.logs_dir().is_dir())

        self.commands.clear()
        self.assertEqual(service_macos.update_schedule(settings.current()), "unchanged", "launchd is not asked")
        self.assertEqual(self.commands, [])

        self.assertEqual(service_macos.update_schedule(self.schedule(days="weekdays")), "written")
        self.assertEqual(self.commands, [["launchctl", "bootout", f"{self.domain}/local.listlark.schedule"],
                                         ["launchctl", "bootstrap", self.domain, str(self.job_path)]])
        self.assertEqual(self.job_written()["StartCalendarInterval"][0], {"Weekday": 1, "Hour": 9, "Minute": 15})
        self.assertFalse(self.job_path.with_name(self.job_path.name + ".new").exists())

        self.commands.clear()
        self.assertEqual(service_macos.update_schedule(self.schedule(enabled=False)), "removed")
        self.assertEqual(self.commands, [["launchctl", "bootout", f"{self.domain}/local.listlark.schedule"]])
        self.assertFalse(self.job_path.exists())

    def test_the_port_and_python_of_the_service(self):
        self.configure(server={"port": PORT + 7})
        self.install_service()
        self.configure(server={"port": PORT + 9})      # changed by hand after the service was installed
        service_macos.update_schedule(self.schedule(enabled=True))
        self.assertEqual(self.job_written()["ProgramArguments"][-2:], ["--port", str(PORT + 7)])

    def test_launchd_refuses(self):
        self.install_service()
        self.answers["bootstrap"] = (5, "Bootstrap failed: 5: Input/output error\n")
        with self.assertRaises(ListlarkError) as raised:
            service_macos.update_schedule(self.schedule(enabled=True))
        self.assertEqual(raised.exception.as_dict(), {"code": "schedule_rejected",
                                                      "params": {"detail": "Bootstrap failed: 5: Input/output error"}})
        self.assertFalse(self.job_path.exists(), "so the next change tries again")

    def test_install_and_uninstall_bring_the_job(self):
        self.configure(schedule={"enabled": True, "times": ["08:00"]})
        service_macos.install()
        self.assertEqual(self.commands, [["launchctl", "bootout", f"{self.domain}/local.listlark"],
                                         ["launchctl", "bootstrap", self.domain, str(self.plist_path)],
                                         ["launchctl", "bootstrap", self.domain, str(self.job_path)]])
        self.assertTrue(self.job_path.exists())
        self.commands.clear()
        service_macos.uninstall()
        self.assertEqual(self.commands, [["launchctl", "bootout", f"{self.domain}/local.listlark"],
                                         ["launchctl", "bootout", f"{self.domain}/local.listlark.schedule"]])
        self.assertFalse(self.job_path.exists())
        self.assertFalse(self.plist_path.exists())


class JobTest(JobCase):
    def test_kept_in_step_with_the_settings(self):
        self.install_service()
        self.configure(schedule={"enabled": True})
        self.assertEqual(job.update(), "written")
        self.assertEqual(job.update(), "unchanged")
        self.assertIsNone(state.read()["job_error"])

    def test_a_failure_is_kept_for_the_page_and_cleared_by_the_next_success(self):
        self.install_service()
        self.configure(schedule={"enabled": True})
        self.answers["bootstrap"] = (5, "Bootstrap failed: 5: Input/output error")
        self.assertEqual(job.update(), "failed")
        self.assertEqual(state.read()["job_error"]["code"], "schedule_rejected")
        self.assertEqual(runner.how_it_runs(), "unavailable")
        self.answers["bootstrap"] = (0, "")
        self.assertEqual(job.update(), "written")
        self.assertIsNone(state.read()["job_error"])
        self.assertEqual(runner.how_it_runs(), "service")

    def test_a_file_that_cannot_be_written(self):
        self.install_service()
        self.configure(schedule={"enabled": True})
        with mock.patch.object(service_macos.plistlib, "dump", side_effect=PermissionError("denied")):
            self.assertEqual(job.update(), "failed")
        self.assertEqual(state.read()["job_error"], {"code": "schedule_rejected", "params": {"detail": "PermissionError"}})

    def test_the_server_with_the_service_does_not_keep_the_times_itself(self):
        self.install_service()
        self.assertFalse(runner.Scheduler().here())
        self.assertEqual(runner.how_it_runs(), "service")


# ---------- the command ----------

class ScheduledSyncCommandTest(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        paths.ensure_private_dir(paths.data_dir())
        patcher = mock.patch.object(trigger, "ask", return_value=(202, {"outcome": "started"}))
        self.ask = patcher.start()
        self.addCleanup(patcher.stop)

    def test_parse(self):
        self.assertEqual(cli.parse(["scheduled-sync", "--port", str(PORT)]).port, PORT)
        self.assertEqual(cli.parse(["--port", str(PORT), "scheduled-sync"]).port, PORT)
        self.assertIsNone(cli.parse(["scheduled-sync"]).port)
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
            cli.parse(["paths", "--port", str(PORT)])

    def test_it_asks_the_server_on_the_port_given(self):
        self.assertEqual(run_cli("scheduled-sync", "--port", str(PORT)), (0, "Automatic sync started\n", ""))
        self.ask.assert_called_once_with(PORT)

    def test_or_on_the_port_of_the_settings(self):
        self.configure(server={"port": PORT + 1})
        run_cli("scheduled-sync")
        self.ask.assert_called_once_with(PORT + 1)
        self.configure(server={"port": "lots"})
        status, _, errors = run_cli("scheduled-sync")
        self.assertEqual(status, 1)
        self.assertIn("port", errors)
        self.assertEqual(self.ask.call_count, 1)

    def test_what_it_says(self):
        cases = [((None, {}), 1, "does not answer at http://127.0.0.1:5123"),
                 ((403, {"error": {"code": "forbidden", "params": {}}}), 1, "the key"),
                 ((409, {"error": {"code": "schedule_disabled", "params": {}}}), 0, "switched off"),
                 ((409, {"error": {"code": "schedule_already_running", "params": {}}}), 0, "already running"),
                 ((500, {"error": {"code": "unexpected", "params": {}}}), 1, "unexpected"),
                 ((502, {}), 1, "status 502")]
        for answer, expected, words in cases:
            self.ask.return_value = answer
            status, out, errors = run_cli("scheduled-sync", "--port", str(PORT))
            self.assertEqual(status, expected, answer)
            self.assertIn(words, out + errors, answer)

    def test_a_folder_that_is_not_there_is_not_made(self):
        other = Path(tempfile.mkdtemp(prefix="listlark-other-")) / "missing"
        self.addCleanup(shutil.rmtree, other.parent, ignore_errors=True)
        status, _, errors = run_cli("--data-dir", str(other), "scheduled-sync", "--port", str(PORT))
        self.assertEqual(status, 1)
        self.assertIn("no data folder", errors)
        self.assertFalse(other.exists())
        self.ask.assert_not_called()


# ---------- the server's clock ----------

class ServeTest(DataDirCase):
    def test_the_server_starts_the_clock_and_stops_it(self):
        quiet_log(self)
        events = []

        class Fake:
            server_port = 1

            def __init__(self, address, **kwargs):
                pass

            def serve_forever(self):
                events.append(("serving", runner.scheduler_running()))

            def server_close(self):
                events.append(("closed", runner.scheduler_running()))

        self.addCleanup(runner.stop_scheduler)
        with mock.patch.object(app, "Server", Fake), mock.patch.object(runner, "Scheduler") as clock, \
                mock.patch.object(runner.job, "update") as update, redirect_stdout(io.StringIO()):
            clock.return_value.run_forever = lambda stopped: stopped.wait(5)
            self.assertEqual(app.serve(port=0), 0)
            for thread in threading.enumerate():
                if thread.name == "listlark-schedule-job":
                    thread.join(5)
        self.assertEqual(events, [("serving", True), ("closed", False)])
        update.assert_called_once_with()
