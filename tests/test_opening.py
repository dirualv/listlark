"""The downloaded program: its own Python, its window, what a double click does, and the switch of the settings page.

No browser is opened and nothing is installed: what would start a program is recorded, and the system that starts
Listlark by itself is a made-up one. Opening it is also tried for real, on a free port and with an empty data folder.
"""

import json
import os
import plistlib
import subprocess
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from listlark import (__version__, bundle, cli, opening, paths, service, service_linux, service_login, service_macos,
                      service_windows, window)
from listlark.errors import ListlarkError
from listlark.server import app

from .support import DataDirCase, error, quiet_log
from .test_api_v1 import ServerCase
from .test_cli_service import PORT, ServiceCase, run_cli
from .test_service_login import ForRealCase, LinuxCase, WindowsCase, replace

ADDRESS = f"http://127.0.0.1:{PORT}"


# ---------- its own Python ----------

class BundleTest(DataDirCase):
    def came_with(self, folder="downloaded"):
        """Listlark as if it had come with a Python of its own."""
        runtime = self.data_dir / folder
        (runtime / "bin").mkdir(parents=True)
        (runtime / "bin" / "python3.14").write_text("", "utf-8")
        if os.name != "nt":
            (runtime / "bin" / "python3").symlink_to("python3.14")
        (runtime / bundle.MARK).write_text("made by a test", "utf-8")
        replace(self, bundle.sys, "base_prefix", str(runtime))
        return runtime

    def test_with_any_other_python_nothing_changes(self):
        self.assertIsNone(bundle.runtime())
        self.assertIsNone(bundle.python_of("/anywhere"))
        bundle.copy_into(self.data_dir / "app")
        self.assertFalse((self.data_dir / "app").exists())

    def test_the_copy_of_the_code_takes_it_along(self):
        self.came_with()
        copy = service_macos.copy_app()
        self.assertTrue((copy / "listlark" / "bundle.py").is_file())
        self.assertTrue((copy / "python" / bundle.MARK).is_file())
        if os.name != "nt":
            self.assertEqual(os.readlink(copy / "python" / "bin" / "python3"), "python3.14")

    def test_every_system_starts_it_with_that_one(self):
        self.came_with()
        python = service_macos.app_dir() / "python"
        with mock.patch.object(bundle, "os", types.SimpleNamespace(name="posix")):
            self.assertEqual({service_macos.python3(), service_linux.python3()}, {str(python / "bin" / "python3")})
        with mock.patch.object(bundle, "os", types.SimpleNamespace(name="nt")):
            self.assertEqual(service_windows.pythonw(), str(python / "pythonw.exe"))
            self.assertEqual(bundle.python_of(service_macos.app_dir()), str(python / "python.exe"))

    def test_the_certificates_of_the_system(self):
        """This Python looks for them in one place; each Linux has its own."""
        import ssl
        there = self.data_dir / "certificates.pem"
        there.write_text("", "utf-8")
        nowhere = types.SimpleNamespace(cafile=None, capath="/etc/ssl/certs", openssl_cafile_env="SSL_CERT_FILE")
        with mock.patch.object(ssl, "get_default_verify_paths", return_value=nowhere), \
                mock.patch.object(cli, "SYSTEM_CERTIFICATES", ("/nowhere.pem", str(there))), mock.patch.dict(os.environ):
            os.environ.pop("SSL_CERT_FILE", None)
            cli._find_certificates()
            self.assertNotIn("SSL_CERT_FILE", os.environ, "the Python of the system knows")
            self.came_with()
            cli._find_certificates()
            self.assertEqual(os.environ["SSL_CERT_FILE"], str(there))


# ---------- the window ----------

class WindowTest(unittest.TestCase):
    def setUp(self):
        quiet_log(self)
        self.started, self.tabs = [], []
        replace(self, window.subprocess, "Popen", lambda command, **options: self.started.append(command))
        replace(self, window.webbrowser, "open", lambda address: self.tabs.append(address) or True)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(window.SWITCH, None)

    def show(self, platform, program):
        with mock.patch.object(window.sys, "platform", platform), \
                mock.patch.object(window, "browser", return_value=program):
            return window.show(ADDRESS)

    def test_of_its_own_where_the_browser_has_them(self):
        self.assertEqual(self.show("linux", "/usr/bin/chromium"), "window")
        self.assertEqual(self.show("darwin", "/Applications/Google Chrome.app"), "window")
        options = [f"--app={ADDRESS}", "--window-size=1440,940"]
        self.assertEqual(self.started, [["/usr/bin/chromium", *options], [
            "/usr/bin/open", "-n", "-a", "/Applications/Google Chrome.app", "--args", *options]])
        self.assertEqual(self.tabs, [])

    def test_a_tab_where_it_does_not(self):
        self.assertEqual(self.show("darwin", None), "tab")
        self.assertEqual((self.started, self.tabs), ([], [ADDRESS]))

    def test_a_tab_when_the_browser_does_not_start(self):
        with mock.patch.object(window.subprocess, "Popen", side_effect=PermissionError):
            self.assertEqual(self.show("linux", "/usr/bin/chromium"), "tab")

    def test_nothing_when_told_so(self):
        os.environ[window.SWITCH] = "none"
        self.assertEqual(self.show("linux", "/usr/bin/chromium"), "none")
        with mock.patch.object(window.subprocess, "run") as run, mock.patch.object(window.sys, "stderr"):
            self.assertFalse(window.tell("odd"))
        run.assert_not_called()
        self.assertEqual((self.started, self.tabs), ([], []))

    def test_what_goes_wrong_is_never_read_as_part_of_a_script(self):
        text = '" & (do shell script "x") & "'
        with mock.patch.object(window.sys, "platform", "darwin"), mock.patch.object(window.sys, "stderr"), \
                mock.patch.object(window.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(window.tell(text))
        command = run.call_args.args[0]
        self.assertEqual((command[0], command[-1]), ("/usr/bin/osascript", text))
        self.assertNotIn(text, command[2])


class BrowserTest(DataDirCase):
    """The usual browser if it can open such a window; if not, any that can."""

    def mac(self, installed, usual=None):
        home = self.data_dir / "home"
        for name in installed:
            (home / "Applications" / f"{name}.app").mkdir(parents=True, exist_ok=True)
        if usual:
            file = home / "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(plistlib.dumps({"LSHandlers": [
                {"LSHandlerURLScheme": "mailto", "LSHandlerRoleAll": "com.apple.mail"}, {"LSHandlerContentType": "x"},
                {"LSHandlerURLScheme": "https", "LSHandlerRoleAll": usual}]}))
        real = Path.is_dir      # the apps of the computer that runs the tests do not count
        with mock.patch.object(window.Path, "home", return_value=home), mock.patch.object(
                window.Path, "is_dir", lambda path: not str(path).startswith("/Applications") and real(path)):
            found = window.browser("darwin")
        return found and Path(found).stem

    def test_macos(self):
        self.assertIsNone(self.mac([]))
        self.assertEqual(self.mac(["Microsoft Edge"]), "Microsoft Edge")
        self.assertEqual(self.mac(["Google Chrome"]), "Google Chrome")
        self.assertEqual(self.mac([], usual="com.microsoft.edgemac"), "Microsoft Edge")
        self.assertEqual(self.mac([], usual="com.apple.safari"), "Google Chrome")

    def test_windows(self):
        chrome, edge = (self.data_dir / name for name in ("chrome.exe", "msedge.exe"))
        for program in (chrome, edge):
            program.write_text("", "utf-8")
        found = {("HKEY_LOCAL_MACHINE", "chrome.exe"): f'"{chrome}"', ("HKEY_LOCAL_MACHINE", "msedge.exe"): str(edge),
                 ("HKEY_CURRENT_USER", "brave.exe"): "C:/gone/brave.exe"}
        for usual, expected in (("ChromeHTML", chrome), ("MSEdgeHTM", edge), ("FirefoxURL-308046B0AF4A39CB", chrome),
                                ("BraveHTML", chrome), ("", chrome)):
            found["HKEY_CURRENT_USER", "UserChoice"] = usual
            with mock.patch.object(window, "_registry",
                                   lambda root, path, name=None: found.get((root, path.split("\\")[-1]), "")):
                self.assertEqual(window.browser("win32"), str(expected), usual)

    def test_linux(self):
        commands = {"chromium": "/usr/bin/chromium", "brave-browser": "/usr/bin/brave-browser"}
        for usual, expected in (("brave-browser.desktop\n", "/usr/bin/brave-browser"),
                                ("firefox.desktop\n", "/usr/bin/chromium"), ("", "/usr/bin/chromium")):
            with mock.patch.object(window.shutil, "which", commands.get), mock.patch.object(
                    window.subprocess, "run", return_value=mock.Mock(stdout=usual)):
                self.assertEqual(window.browser("linux"), expected)
        with mock.patch.object(window.shutil, "which", return_value=None), \
                mock.patch.object(window.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(window.browser("linux"))


# ---------- a double click ----------

class OpenTest(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.configure(server={"port": PORT})
        self.running, self.steps = None, []
        self.system = types.SimpleNamespace(serves_this_folder=lambda: False, install=lambda: self.start("service"))
        replace(self, service, "here", lambda: self.system)
        replace(self, service_login, "launch", lambda: self.start("launch"))
        replace(self, service_macos, "running_version", lambda number, timeout=2: self.running)
        replace(self, window, "show", lambda address: self.steps.append(address))
        replace(self, window, "tell", lambda text: self.steps.append(text))

    def start(self, how):
        self.steps.append(how)
        self.running = __version__

    def test_not_running(self):
        self.assertEqual(run_cli("open")[0], 0)
        self.assertEqual(self.steps, ["launch", ADDRESS])

    def test_running_already(self):
        for version in (__version__, "99.0"):
            self.running = version
            self.assertEqual(run_cli("open")[0], 0)
        self.assertEqual(self.steps, [ADDRESS, ADDRESS], "a newer one is left as it is")

    def test_an_older_one_is_changed(self):
        for version in ("0.0.9", ""):
            self.running = version
            run_cli("open")
        self.assertEqual(self.steps, ["launch", ADDRESS] * 2)

    def test_the_service_is_the_one_that_starts_it_where_there_is_one(self):
        self.system.serves_this_folder = lambda: True
        run_cli("open")
        self.system = None
        self.running = None
        run_cli("open")
        self.assertEqual(self.steps, ["service", ADDRESS, "launch", ADDRESS])

    def test_an_older_one_started_by_hand_is_used_as_it_is(self):
        self.running = "0.0.9"
        busy = mock.Mock(side_effect=ListlarkError("service_port_busy", port=PORT))
        with mock.patch.object(service_login, "launch", busy):
            self.assertEqual(run_cli("open")[0], 0)
        self.assertEqual(self.steps, [ADDRESS])

    def test_what_goes_wrong_is_said_in_the_language_of_the_user(self):
        from listlark.ai import language
        for problem, code, words in (
                (ListlarkError("service_port_busy", port=PORT), "es", f"Otro programa está usando el puerto {PORT}"),
                (ListlarkError("service_rejected", detail="disk full"), "de", "nicht starten: disk full"),
                (ListlarkError("service_not_responding", log="/x.log"), "en", "is in /x.log"),
                (RuntimeError("odd"), "en", "could not start: RuntimeError: odd")):
            self.steps.clear()
            with mock.patch.object(service_login, "launch", side_effect=problem), \
                    mock.patch.object(language, "current", return_value=code):
                self.assertEqual(run_cli("open")[0], 1)
            self.assertEqual(len(self.steps), 1, "no window is opened")
            self.assertIn(words, self.steps[0])

    def test_the_same_words_in_every_language(self):
        self.assertEqual(sorted(opening.WORDS), ["de", "en", "es"])
        for words in opening.WORDS.values():
            self.assertEqual(sorted(words), sorted(opening.WORDS["en"]))

    def test_versions(self):
        for running, this, older in (("0.1.0", "0.1.0", False), ("0.9.0", "0.10.0", True), ("0.10.0", "0.9.9", False),
                                     ("", "0.1.0", True)):
            self.assertEqual(opening.is_older(running, this), older, (running, this))

    def test_a_second_double_click_waits(self):
        inside, go = threading.Event(), threading.Event()

        def slow():
            inside.set()
            go.wait(10)
            self.start("launch")
        with mock.patch.object(service_login, "launch", slow):
            clicks = [threading.Thread(target=opening.run) for _ in range(2)]
            clicks[0].start()
            self.assertTrue(inside.wait(10))
            clicks[1].start()
            clicks[1].join(0.2)
            self.assertTrue(clicks[1].is_alive())
            go.set()
            for click in clicks:
                click.join(10)
        self.assertEqual(self.steps, ["launch", ADDRESS, ADDRESS])


class OpenForRealTest(ForRealCase):
    """From nothing to a page that answers, and to the next version, with this Python in the place of its own."""

    def open(self):
        environment = {**os.environ, window.SWITCH: "none", "LISTLARK_DATA_DIR": str(self.data_dir)}
        return subprocess.run([sys.executable, "-m", "listlark", "open"], cwd=paths.package_dir().parent, timeout=60,
                              env=environment, capture_output=True, text=True)

    def ask(self, method, path, body=None):
        request = service_macos.urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/v1/{path}", method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"X-Listlark-Request": "1", "Content-Type": "application/json",
                     "Origin": f"http://127.0.0.1:{self.port}"})
        with service_macos.urllib.request.urlopen(request, timeout=10) as answer:
            return json.loads(answer.read())

    def test_open_and_quit(self):
        first = self.open()
        self.assertEqual((first.returncode, first.stderr), (0, ""))
        self.addCleanup(service_login.stop_running)
        self.assertEqual(service_macos.running_version(self.port), __version__)
        self.assertEqual(service_login.running_port(), self.port)
        self.assertTrue(self.ask("GET", "service")["can_quit"])
        started = (paths.logs_dir() / "listlark.log").read_text("utf-8").count("Started in the background")
        self.assertEqual(self.open().returncode, 0)
        self.assertEqual((paths.logs_dir() / "listlark.log").read_text("utf-8").count("Started in the background"),
                         started, "it was running: only its window is shown")
        self.assertEqual(self.ask("POST", "service/quit", {}), {"outcome": "stopping"})
        for _ in range(100):
            if not service_macos.port_in_use(self.port) and not service_login.port_file().exists():
                break
            service_login.time.sleep(0.05)
        self.assertFalse(service_macos.port_in_use(self.port))


# ---------- the switch of the settings page ----------

class SwitchRouteTest(ServerCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.on, self.others, self.steps = False, False, []
        self.system = types.SimpleNamespace(
            serves_this_folder=lambda: self.on, is_installed=lambda: self.on or self.others,
            enable=lambda: self.turn(True), disable=lambda: self.turn(False))
        replace(self, service, "here", lambda: self.system)

    def turn(self, on):
        self.steps.append(on)
        self.on = on

    def ask(self, method, path="service", body=None):
        headers = {**self.own(), "Content-Type": "application/json"}
        data = None if body is None else json.dumps(body).encode()
        return self.request(method, f"/api/v1/{path}", headers, data)[::2]

    def test_on_and_off(self):
        state = {"available": True, "enabled": False, "can_quit": False}
        self.assertEqual(self.ask("GET"), (200, state))
        for wanted in (True, True, False):
            self.assertEqual(self.ask("PUT", body={"enabled": wanted}), (200, {**state, "enabled": wanted}))
        self.assertEqual(self.steps, [True, False], "asked for what there is already, nothing is done")

    def test_what_is_not_a_choice(self):
        for body in ({}, {"enabled": 1}, {"enabled": "true"}):
            self.assertEqual(self.ask("PUT", body=body), (422, error("invalid_value", field="enabled")))
        self.assertEqual(self.steps, [])

    def test_where_nothing_can_start_it(self):
        self.system = None
        self.assertEqual(self.ask("GET")[1], {"available": False, "enabled": False, "can_quit": False})
        self.assertEqual(self.ask("PUT", body={"enabled": True}), (409, error("service_unavailable")))

    def test_the_one_of_another_data_folder_is_not_touched(self):
        self.others = True
        self.assertEqual(self.ask("GET")[1]["available"], False)
        for wanted in (True, False):
            self.assertEqual(self.ask("PUT", body={"enabled": wanted}), (409, error("service_unavailable")))
        self.assertEqual(self.steps, [])

    def test_the_system_refuses(self):
        for problem in (ListlarkError("service_rejected", detail="no"), PermissionError(13, "no")):
            self.system.enable = mock.Mock(side_effect=problem)
            self.assertEqual(self.ask("PUT", body={"enabled": True}), (409, error("service_change_failed")))

    def test_quit(self):
        with mock.patch.object(app, "stop_soon", return_value=True) as stopped:
            self.assertEqual(self.ask("POST", "service/quit", {}), (409, error("service_not_in_background")))
            stopped.assert_not_called()
            with mock.patch.object(service_login, "_background", True):
                self.assertEqual(self.ask("POST", "service/quit", {}), (202, {"outcome": "stopping"}))
            stopped.assert_called_once_with()


class MacSwitchTest(ServiceCase):
    def test_on_and_off_without_touching_what_runs(self):
        service_macos.enable()
        self.assertEqual(self.written(), service_macos.plist(PORT))
        with mock.patch.object(service_macos, "available", return_value=True):      # also where the tests run elsewhere
            self.assertTrue(service_macos.serves_this_folder())
        self.assertTrue((service_macos.app_dir() / "listlark" / "__init__.py").is_file())
        service_macos.disable()
        self.assertFalse(service_macos.is_installed())
        self.assertNotIn(["launchctl", "bootout", f"{self.domain}/local.listlark"], self.commands)
        self.assertNotIn(["launchctl", "bootstrap", self.domain, str(self.plist_path)], self.commands)

    def test_what_cannot_be_written_leaves_nothing(self):
        for port, problem, code in (("8765", None, "service_bad_port"),
                                    (PORT, OSError(28, "No space left"), "service_rejected")):
            self.configure(server={"port": port})
            with mock.patch.object(service_macos.plistlib, "dump", side_effect=problem), \
                    self.assertRaises(ListlarkError) as raised:
                service_macos.enable()
            self.assertEqual(raised.exception.code, code)
            self.assertFalse(service_macos.is_installed(), code)

    def test_the_one_launchd_still_has_is_known_by_its_data_folder(self):
        for folder, expected in ((str(paths.data_dir()), True), ("/somewhere/else", False)):
            said = subprocess.CompletedProcess([], 0, f"local.listlark = {{\n\t\tLISTLARK_DATA_DIR => {folder}\n}}", "")
            with mock.patch.object(service_macos.subprocess, "run", return_value=said), \
                    mock.patch.object(service_macos, "available", return_value=True):
                self.assertIs(service_macos.still_loaded(), expected)


class StopTest(DataDirCase):
    def test_a_port_that_is_none_in_the_settings_does_not_keep_it_running(self):
        """The server that runs left its own written."""
        self.configure(server={"port": "none"})
        with mock.patch.object(service_login, "running_port", return_value=PORT), \
                mock.patch.object(service_macos, "responds", return_value=True), \
                mock.patch("listlark.schedule.trigger.ask") as asked:
            service_login.stop_running()
        self.assertEqual([call.args for call in asked.call_args_list], [(PORT,)])


class LinuxSwitchTest(LinuxCase):
    def test_on_and_off_without_touching_what_runs(self):
        service_linux.enable()
        self.assertEqual(self.commands, ["daemon-reload", "enable listlark.service"])
        self.assertTrue(service_linux.serves_this_folder() and service_login.starter().is_file())
        with mock.patch.object(service_login, "starter", return_value=Path("/somewhere/else/app/x.py")):
            self.assertFalse(service_linux.serves_this_folder())
        self.commands.clear()
        service_linux.disable()
        self.assertEqual(self.commands, ["disable listlark.service", "daemon-reload"])
        self.assertFalse(service_linux.is_installed())


class WindowsSwitchTest(WindowsCase):
    def test_on_and_off_without_touching_what_runs(self):
        with mock.patch.object(service_windows, "pythonw", return_value="C:/pythonw.exe"), \
                mock.patch.object(service_login, "stop_running") as stopped, \
                mock.patch.object(service_login, "spawn") as spawned:
            service_windows.enable()
            self.assertTrue(service_windows.serves_this_folder() and service_login.starter().is_file())
            with mock.patch.object(service_login, "starter", return_value=Path("/somewhere/else/app/x.py")):
                self.assertFalse(service_windows.serves_this_folder())
            service_windows.disable()
        self.assertEqual(self.registry.values, {})
        stopped.assert_not_called()
        spawned.assert_not_called()


if __name__ == "__main__":
    unittest.main()
