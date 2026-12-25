"""Listlark starting by itself on Linux and Windows.

Nothing here installs anything: systemctl is recorded instead of run, the registry of Windows is a dictionary, and
the files go to throw-away folders. What the two share is tried for real, on any system: the copy of the code is
started as the system would start it, on a free port and with an empty data folder, asked to stop, and updated.
"""

import contextlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from listlark import check, cli, paths, service, service_linux, service_login, service_macos, service_windows
from listlark.errors import ListlarkError
from listlark.schedule import runner, trigger
from listlark.server import app

from .support import DataDirCase, error, quiet_log
from .test_api_v1 import ServerCase
from .test_cli_service import PORT, run_cli
from .test_schedule_service import KEY, write_key


def replace(testcase, owner, name, value):
    patcher = mock.patch.object(owner, name, value)
    patcher.start()
    testcase.addCleanup(patcher.stop)


class Clock:
    """The `time` of service_login: it only goes by while somebody waits, or takes time to answer."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class WhichSystemTest(unittest.TestCase):
    def test_the_first_one_available(self):
        everything = (service_macos, service_linux, service_windows)
        for expected in (*everything, None):
            with contextlib.ExitStack() as patches:
                for system in everything:
                    patches.enter_context(mock.patch.object(system, "available", return_value=system is expected))
                self.assertIs(service.here(), expected)

    def test_linux_takes_systemd(self):
        with tempfile.TemporaryDirectory() as there:
            for platform, booted, systemctl, expected in (
                    ("linux", there, "/usr/bin/systemctl", True), ("linux", there + "/no", "/usr/bin/systemctl", False),
                    ("linux", there, None, False), ("darwin", there, "/usr/bin/systemctl", False),
                    ("win32", there, "/usr/bin/systemctl", False)):
                with mock.patch.object(service_linux.sys, "platform", platform), \
                        mock.patch.object(service_linux, "BOOTED_WITH_SYSTEMD", Path(booted)), \
                        mock.patch.object(service_linux.shutil, "which", return_value=systemctl):
                    self.assertEqual(service_linux.available(), expected, (platform, booted, systemctl))

    def test_the_same_functions_everywhere(self):
        for system in (service_macos, service_linux, service_windows):
            for name in ("available", "install", "uninstall", "is_installed", "status", "serves_this_folder", "enable",
                         "disable"):
                self.assertTrue(callable(getattr(system, name)), (system.__name__, name))


# ---------- Linux ----------

class LinuxCase(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.configure(server={"port": PORT})
        self.unit = self.data_dir / "home" / "systemd" / "user" / "listlark.service"
        self.commands, self.answers, self.running = [], {}, False
        replace(self, service_linux, "unit_file", lambda: self.unit)
        replace(self, service_linux, "subprocess", types.SimpleNamespace(run=self.systemctl))
        replace(self, service_linux, "python3", lambda: "/usr/bin/python3")
        replace(self, service_macos, "port_in_use", lambda number, timeout=1: False)
        replace(self, service_macos, "responds", lambda number, timeout=2: self.running)
        replace(self, service_login, "time", Clock())

    def systemctl(self, command, **options):
        self.assertEqual(command[:2], ["systemctl", "--user"])
        self.commands.append(" ".join(command[2:]))
        code, errors = self.answers.get(command[2], (0, ""))
        if command[2] == "start" and code == 0:
            self.assertTrue(self.unit.is_file())
            self.assertTrue(service_login.starter().is_file())
            self.running = True
        return subprocess.CompletedProcess(command, code, "", errors)


class LinuxTest(LinuxCase):
    def test_the_unit(self):
        program = self.data_dir.resolve() / "app" / "listlark_background.py"
        self.assertEqual(service_linux.unit().splitlines(), [
            "[Unit]", "Description=Listlark, a private organizer for your job search", "StartLimitIntervalSec=300",
            "StartLimitBurst=5", "", "[Service]",
            f'ExecStart="/usr/bin/python3" {service_linux.quoted(str(program))}',
            "Restart=on-failure", "RestartSec=5", "", "[Install]", "WantedBy=default.target"])

    def test_what_systemd_would_read_in_a_path_is_written_so_that_it_does_not(self):
        for path, written in (("/home/ana/my data/x", '"/home/ana/my data/x"'), ("/a%h/b", '"/a%%h/b"'),
                              ("/a$HOME/b", '"/a$$HOME/b"'), ('/a"b', '"/a\\"b"'), ("/a\\b", '"/a\\\\b"'),
                              ("/a\nExecStart=/b", '"/a\\nExecStart=/b"')):
            self.assertEqual(service_linux.quoted(path), written)

    def test_install_and_update(self):
        self.assertEqual(service_linux.install(), PORT)
        steps = ["daemon-reload", "enable listlark.service", "reset-failed listlark.service", "start listlark.service"]
        self.assertEqual(self.commands, steps)
        self.assertEqual(self.unit.read_text("utf-8"), service_linux.unit())
        self.assertTrue((service_macos.app_dir() / "listlark" / "cli.py").is_file())
        self.commands.clear()
        service_linux.install()
        self.assertEqual(self.commands, ["stop listlark.service", *steps], "the one that runs is stopped first")

    def test_refused_nothing_is_left_that_looks_installed(self):
        self.answers["enable"] = (1, "Failed to connect to bus: No medium found\n")
        with self.assertRaises(ListlarkError) as raised:
            service_linux.install()
        self.assertEqual(raised.exception.as_dict(), {"code": "service_rejected", "params": {
            "detail": "Failed to connect to bus: No medium found"}})
        self.assertFalse(service_linux.is_installed())

    def test_started_but_silent(self):
        self.answers["start"] = (0, "")
        replace(self, service_macos, "responds", lambda number, timeout=2: False)
        with self.assertRaises(ListlarkError) as raised:
            service_linux.install()
        self.assertEqual(raised.exception.as_dict(), {"code": "service_not_responding", "params": {
            "log": str(paths.logs_dir() / "service.log")}})

    def test_a_port_in_use_stops_it_before_anything_is_written(self):
        replace(self, service_macos, "port_in_use", lambda number, timeout=1: True)
        with self.assertRaises(ListlarkError) as raised:
            service_linux.install()
        self.assertEqual(raised.exception.code, "service_port_busy")
        self.assertFalse(self.unit.exists() or service_macos.app_dir().exists())
        self.assertEqual(self.commands, [])

    def test_uninstall_keeps_the_data(self):
        service_linux.install()
        self.commands.clear()
        service_linux.uninstall()
        self.assertEqual(self.commands, ["disable --now listlark.service", "daemon-reload"])
        self.assertFalse(self.unit.exists() or service_macos.app_dir().exists())
        self.assertTrue(paths.config_file().exists())
        self.commands.clear()
        service_linux.uninstall()       # nothing left to remove: not an error
        self.assertEqual(self.commands, [])

    def test_status_and_the_command_line(self):
        self.answers["is-active"] = (3, "")
        with mock.patch.object(service, "here", return_value=service_linux):
            self.assertEqual(run_cli("service", "status")[0], 1)
            status, out, err = run_cli("service", "install")
            self.assertEqual((status, err), (0, ""))
            self.assertIn(f"when you log in. It is now at http://127.0.0.1:{PORT}", out)
            self.answers["is-active"] = (0, "")
            status, out, _ = run_cli("service", "status")
        self.assertEqual(status, 0)
        self.assertRegex(out, r"installed\s+yes  \(.*listlark\.service\)")

    def test_the_place_of_the_unit(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/somewhere/config"}):
            self.assertEqual(REAL_UNIT_FILE(), Path("/somewhere/config/systemd/user/listlark.service"))
        with mock.patch.dict(os.environ):
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertEqual(REAL_UNIT_FILE(), Path.home() / ".config" / "systemd" / "user" / "listlark.service")


REAL_UNIT_FILE = service_linux.unit_file


class LinuxPythonTest(unittest.TestCase):
    """The name written in the unit must still be there after the system changes its Python for a newer one."""

    def chosen(self, running, links, in_environment=False):
        with mock.patch.object(service_linux.sys, "executable", running), \
                mock.patch.object(service_linux.sys, "prefix", "/venv" if in_environment else "/usr"), \
                mock.patch.object(service_linux.sys, "base_prefix", "/usr"), \
                mock.patch.object(service_linux.os.path, "samefile", side_effect=lambda a, b: links[a] == links[b]):
            return service_linux.python3()

    def test_which_one(self):
        links = {"/usr/bin/python3": 1, "/usr/bin/python3.12": 1, "/usr/local/bin/python3": 2, "/opt/python3.14": 3,
                 "/venv/bin/python3": 1}
        self.assertEqual(self.chosen("/usr/bin/python3.12", links), "/usr/bin/python3")
        self.assertEqual(self.chosen("/opt/python3.14", links), "/opt/python3.14", "another one: as it is")
        self.assertEqual(self.chosen("/venv/bin/python3", links, in_environment=True), "/venv/bin/python3",
                         "the one with the user's packages")

    def test_without_the_usual_ones(self):
        with mock.patch.object(service_linux.os.path, "samefile", side_effect=FileNotFoundError):
            self.assertEqual(service_linux.python3(), sys.executable)


# ---------- Windows ----------

class Registry:
    """The part of `winreg` that is used, on a dictionary. As the real one: a value that is not there is an error,
    and a key only allows what it was opened for."""

    HKEY_CURRENT_USER, KEY_SET_VALUE, KEY_READ, REG_SZ = "HKCU", 2, 0x20019, 1

    def __init__(self):
        self.values = {}

    @contextlib.contextmanager
    def OpenKey(self, root, path, reserved=0, access=KEY_READ):
        assert (root, path) == ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run")
        yield access

    CreateKeyEx = OpenKey

    def QueryValueEx(self, key, name):
        assert key == self.KEY_READ
        if name not in self.values:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        assert key == self.KEY_SET_VALUE and kind == self.REG_SZ
        self.values[name] = value

    def DeleteValue(self, key, name):
        assert key == self.KEY_SET_VALUE
        if name not in self.values:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        del self.values[name]


REAL_ENTRY = service_windows._entry


class WindowsCase(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.registry = Registry()
        replace(self, service_windows, "winreg", self.registry)
        replace(self, service_windows, "_entry", REAL_ENTRY)


class WindowsTest(WindowsCase):
    def setUp(self):
        super().setUp()
        self.configure(server={"port": PORT})
        self.python = self.data_dir / "Python 3" / "python.exe"
        self.python.parent.mkdir()
        self.python.with_name("pythonw.exe").write_text("", "utf-8")
        replace(self, service_windows.sys, "executable", str(self.python))

    def test_the_python_without_a_window(self):
        self.assertEqual(service_windows.pythonw(), str(self.python.with_name("pythonw.exe")))
        self.python.with_name("pythonw.exe").unlink()
        with self.assertRaises(ListlarkError) as raised:
            service_windows.pythonw()
        self.assertEqual(raised.exception.code, "service_no_pythonw")

    def test_the_python_of_the_store_is_refused_before_anything_changes(self):
        store = r"C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0"
        with mock.patch.object(service_windows.sys, "base_prefix", store), \
                mock.patch.object(service_windows, "stop") as stop, \
                mock.patch.object(service, "here", return_value=service_windows):
            status, out, err = run_cli("service", "install")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("https://www.python.org/downloads/windows/", err)
        stop.assert_not_called()
        self.assertEqual(self.registry.values, {})
        self.assertFalse(service_macos.app_dir().exists())

    def test_the_entry(self):
        self.assertFalse(service_windows.is_installed())
        service_windows.register()
        self.assertEqual(self.registry.values, {
            "Listlark": f'"{self.python.with_name("pythonw.exe")}" "{service_login.starter()}"'})
        self.assertTrue(service_windows.is_installed())

    def test_a_command_longer_than_windows_takes(self):
        with mock.patch.object(service_login, "starter", return_value=Path("C:/" + "long/" * 60)), \
                self.assertRaises(ListlarkError) as raised:
            service_windows.register()
        self.assertEqual(raised.exception.code, "service_rejected")
        self.assertEqual(self.registry.values, {})

    def test_what_is_started_is_on_its_own(self):
        with mock.patch.object(service_login.subprocess, "Popen") as popen, \
                mock.patch.dict(os.environ, {"PYTHONHOME": "/odd", "PYTHONPATH": "/odd"}):
            service_windows.start()
        command, options = popen.call_args.args[0], popen.call_args.kwargs
        self.assertEqual(command, [str(self.python.with_name("pythonw.exe")), str(service_login.starter())])
        self.assertEqual({options[name] for name in ("stdin", "stdout", "stderr")}, {subprocess.DEVNULL})
        self.assertEqual([name for name in options["env"] if name.startswith("PYTHON")], [],
                         "the Python of whoever starts it is not its own")
        self.assertEqual(options["creationflags"], service_login.ON_ITS_OWN)
        if os.name == "nt":
            self.assertEqual(service_login.ON_ITS_OWN, 0x208)

    def test_the_key_only_goes_to_a_listlark(self):
        """The port the last one left written may be another program's by now."""
        paths.ensure_private_dir(service_login.port_file().parent)
        service_login.port_file().write_text(str(PORT + 1), "ascii")
        with mock.patch.object(service_macos, "responds", return_value=False) as responds, \
                mock.patch.object(trigger, "ask") as ask:
            service_windows.stop()
        self.assertEqual([call.args[0] for call in responds.call_args_list], [PORT + 1, PORT])
        ask.assert_not_called()


    def test_it_is_removed_even_if_the_port_in_the_settings_is_not_one(self):
        for port in ("8765", 0, 99_999, None):
            service_windows.register()
            service_macos.app_dir().mkdir(parents=True)
            self.configure(server={"port": port})
            with mock.patch.object(service, "here", return_value=service_windows):
                status, _, err = run_cli("service", "uninstall")
            self.assertEqual((status, err, self.registry.values), (0, "", {}), port)
            self.assertFalse(service_macos.app_dir().exists(), port)


class WaitingTest(unittest.TestCase):
    def test_it_waits_the_seconds_it_says_however_long_each_look_takes(self):
        for a_look, seconds in ((0, 20), (2, 20), (2, 5)):
            clock = Clock()
            with mock.patch.object(service_login, "time", clock):
                self.assertFalse(service_login._until(lambda clock=clock, a_look=a_look: clock.sleep(a_look), seconds))
            self.assertLessEqual(seconds, clock.now - 1000)
            self.assertLessEqual(clock.now - 1000, seconds + a_look + service_login.PAUSE)
        with mock.patch.object(service_login, "time", Clock()):
            answers = iter([False, False, True])
            self.assertTrue(service_login._until(lambda: next(answers), 1))


class CheckTest(DataDirCase):
    """`listlark check` says it, without asking the system for anything else."""

    def test_the_port_of_the_service(self):
        quiet_log(self)
        self.configure(server={"port": PORT})
        with mock.patch.object(service_macos, "available", return_value=False), \
                mock.patch.object(service_macos, "port_in_use", return_value=True), \
                mock.patch.object(service_macos, "responds", return_value=True):
            for system in (service_linux, service_windows):
                for installed, words in ((True, "starts by itself when you log in"), (False, "is already running")):
                    with mock.patch.object(service, "here", return_value=system), \
                            mock.patch.object(system, "is_installed", return_value=installed):
                        state, found, _ = check.port()
                    self.assertEqual(state, check.OK)
                    self.assertIn(words, found)


# ---------- the server in the background ----------

class StopRouteTest(ServerCase):
    """POST /api/v1/service/stop, over HTTP: the page's rules first, then the key, then who started it."""

    def setUp(self):
        super().setUp()
        self.stopped = mock.patch.object(app, "stop_soon", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        write_key()

    def ask(self, key=KEY):
        headers = {**self.own(), "Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return self.request("POST", "/api/v1/service/stop", headers, b"{}")[::2]

    def test_without_the_key_nothing_ends(self):
        with mock.patch.object(service_login, "_background", True):
            for key in (None, "x" * 43):
                self.assertEqual(self.ask(key), (403, error("forbidden")))
        self.stopped.assert_not_called()

    def test_one_started_by_hand_does_not_end(self):
        self.assertEqual(self.ask(), (409, error("service_not_in_background")))
        self.stopped.assert_not_called()

    def test_the_one_in_the_background_ends(self):
        with mock.patch.object(service_login, "_background", True):
            self.assertEqual(self.ask(), (202, {"outcome": "stopping"}))
        self.stopped.assert_called_once_with()


class BackgroundTest(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)

    def test_the_option(self):
        args = cli.parse(["run", "--background", "--data-dir", "/tmp/x"])
        self.assertEqual((args.command, args.background, args.launchd), ("run", True, False))
        with mock.patch.object(app, "serve", return_value=0) as serve, mock.patch("listlark.log.setup"):
            run_cli("run", "--background")
        serve.assert_called_once_with(port=None, launchd=False, background=True, open_browser=False)

    def test_the_page_is_told_that_the_automatic_sync_does_not_need_it(self):
        with mock.patch.object(runner, "scheduler_running", return_value=True):
            self.assertEqual(runner.how_it_runs(), "while_open")
            with mock.patch.object(service_login, "_background", True):
                for installed, how in ((True, "service"), (False, "while_open")):
                    system = types.SimpleNamespace(serves_this_folder=lambda answer=installed: answer)
                    with mock.patch.object(service, "here", return_value=system):
                        self.assertEqual(runner.how_it_runs(), how)
                with mock.patch.object(service, "here", return_value=None):
                    self.assertEqual(runner.how_it_runs(), "while_open", "the downloaded program")

    def test_the_port_it_leaves_written(self):
        self.addCleanup(service_login.ended)
        self.assertIsNone(service_login.running_port())
        service_login.started(PORT)
        self.assertEqual((service_login.running_port(), service_login.in_background()), (PORT, True))
        service_login.ended()
        self.assertEqual((service_login.running_port(), service_login.in_background()), (None, False))
        for odd in ("", "x", "0", "70000", "-1"):
            service_login.port_file().write_text(odd, "ascii")
            self.assertIsNone(service_login.running_port(), odd)


class ForRealCase(WindowsCase):
    """With this Python in the place of pythonw.exe and a dictionary in the place of the registry: everything else is
    the real thing, on a free port and with an empty data folder."""

    def setUp(self):
        super().setUp()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.configure(server={"port": self.port}, sources={"boards": {"enabled": False}})
        replace(self, service_windows, "pythonw", lambda: sys.executable)
        self.processes = []
        real = subprocess.Popen

        def start(*args, **options):
            self.processes.append(real(*args, **options))
            return self.processes[-1]
        replace(self, service_login, "subprocess", types.SimpleNamespace(Popen=start, DEVNULL=subprocess.DEVNULL))
        replace(self, service, "here", lambda: service_windows)
        self.addCleanup(self.end)

    def end(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.wait(10)


class ForRealTest(ForRealCase):
    """The way of Windows from end to end."""

    def settings(self, port):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/settings", timeout=10) as answer:
            return json.loads(answer.read())

    def test_install_update_and_uninstall(self):
        self.assertEqual(service_windows.install(), self.port)
        self.assertTrue(service_windows.is_installed())
        self.assertEqual(service_login.running_port(), self.port)
        # The registry of this test is not the one that process sees: it runs, and nothing starts it by itself
        self.assertEqual(self.settings(self.port)["schedule"]["how"], "while_open")

        # Again: the first one ends by itself, and another takes its place
        service_windows.install()
        self.assertEqual(self.processes[0].wait(10), 0)
        self.assertIsNone(self.processes[1].poll())

        # With another port in the settings, the one on the old port is found all the same
        old, self.port = self.port, self.port + 1 if self.port < 60000 else self.port - 1
        self.configure(server={"port": self.port})
        self.assertEqual(service_windows.install(), self.port)
        self.assertEqual(self.processes[1].wait(10), 0)
        self.assertFalse(service_macos.responds(old))

        service_windows.uninstall()
        self.assertEqual(self.processes[2].wait(10), 0)
        self.assertEqual(self.registry.values, {})
        self.assertFalse(service_macos.app_dir().exists() or service_login.port_file().exists())
        self.assertTrue(paths.config_file().exists())
        self.assertEqual((paths.logs_dir() / "service.log").read_text("utf-8"), "", "nothing went wrong")
        self.assertIn("Started in the background", (paths.logs_dir() / "listlark.log").read_text("utf-8"))

    def test_what_goes_wrong_at_the_very_start_is_written_down(self):
        service_macos.copy_app()
        (service_macos.app_dir() / "listlark" / "cli.py").write_text("raise RuntimeError('odd')\n", "utf-8")
        service_login.starter().write_text(service_login.STARTER_TEXT, "utf-8")
        self.assertEqual(subprocess.run([sys.executable, str(service_login.starter())], timeout=30).returncode, 1)
        self.assertIn("RuntimeError: odd", (paths.logs_dir() / "service.log").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
