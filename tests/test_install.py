"""Installing and starting Listlark by people who double-click: `python3 -m listlark check`, the question the
launchers ask once (whether Listlark should start by itself), a second start while it is already running, and the
three launchers at the top of the checkout.

Nothing here installs anything or starts a real server: the service is replaced, and the launchers are given made-up
interpreters (small scripts) in throw-away folders instead of a real Python.
"""

import io
import os
import plistlib
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from listlark import (PYTHON, __version__, check, cli, config, packages, paths, service_linux, service_login,
                      service_macos, service_windows)
from listlark.errors import ListlarkError
from listlark.server import app

from .support import DataDirCase, quiet_log
from .test_cli_service import PORT, entry_point, run_cli

ROOT = paths.package_dir().parent


class CheckCase(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.configure(server={"port": PORT})
        self.busy, self.answering = False, False
        self.probed = []
        self.replace(service_macos, "available", lambda: False)
        self.replace(service_macos, "port_in_use", self.port_in_use)
        self.replace(service_macos, "responds", self.responds)
        self.replace(check, "claude_code", lambda: (check.OK, "Claude Code is installed (the AI can use it)", ""))
        self.replace(check, "codex", lambda: (check.OPTIONAL, "Codex is not installed", "only needed for that"))

    def replace(self, owner, name, value):
        patcher = mock.patch.object(owner, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def port_in_use(self, number, timeout=1):
        self.probed.append(number)
        return self.busy

    def responds(self, number, timeout=2):
        self.probed.append(number)
        return self.answering

    def run_check(self, *argv):
        return run_cli("check", *argv)

    def line(self, out, words):
        found = [line for line in out.splitlines() if words in line]
        self.assertEqual(len(found), 1, f"{words!r} in {out}")
        return found[0]


class CheckTest(CheckCase):
    def test_everything_needed_is_here(self):
        status, out, err = self.run_check()
        self.assertEqual((status, err), (0, ""))
        self.assertTrue(self.line(out, "Python 3.").strip().startswith("ok"))
        self.assertTrue(self.line(out, f"Port {PORT} is free").strip().startswith("ok"))
        self.assertTrue(self.line(out, "Settings can be read").strip().startswith("ok"))
        self.assertTrue(self.line(out, "The page is in place").strip().startswith("ok"))
        self.assertTrue(self.line(out, "Codex is not installed").strip().startswith("--"))
        self.assertIn("-> only needed for that", out)
        self.assertIn(f"Start it with: {PYTHON} -m listlark", out)
        self.assertEqual(self.probed, [PORT])

    def test_it_only_looks(self):
        """The data folder is not made, and no setting is written."""
        folder = self.data_dir / "not yet"
        status, out, _ = self.run_check("--data-dir", str(folder))
        self.assertEqual(status, 0)
        self.assertIn("(made the first time Listlark starts)", out)
        self.assertFalse(folder.exists())
        self.assertNotIn(str(Path.home()), self.line(out, "Data folder"), "the home folder is written as ~")

    def test_the_same_minimum_as_the_entry_point(self):
        self.assertEqual(check.MINIMUM, entry_point.MINIMUM_PYTHON)

    def test_a_python_that_is_too_old(self):
        with mock.patch.object(check, "MINIMUM", (99, 0)):
            status, out, _ = self.run_check()
        self.assertEqual(status, 1)
        self.assertTrue(self.line(out, "is too old").strip().startswith("MISSING"))
        self.assertIn("https://www.python.org/downloads/", out)
        self.assertIn("Listlark needs what is MISSING to start.", out)

    def test_another_program_on_the_port(self):
        self.busy = True
        status, out, _ = self.run_check()
        self.assertEqual(status, 1)
        self.assertTrue(self.line(out, f"Another program is using port {PORT}").strip().startswith("MISSING"))
        self.assertIn("--port", out)

    def test_listlark_already_running(self):
        self.busy = self.answering = True
        status, out, _ = self.run_check()
        self.assertEqual(status, 0)
        self.assertIn(f"Listlark is already running at http://127.0.0.1:{PORT}", out)

    def installed_service(self, port):
        plist = self.data_dir / "local.listlark.plist"
        plist.write_bytes(plistlib.dumps(service_macos.plist(port)))
        self.replace(service_macos, "available", lambda: True)
        self.replace(service_macos, "plist_file", lambda: plist)
        self.replace(service_macos, "python3", lambda: "/opt/example/bin/python3")

    def test_an_installed_service_is_not_woken_up(self):
        self.installed_service(PORT)
        status, out, _ = self.run_check()
        self.assertEqual(status, 0)
        self.assertIn(f"Listlark starts by itself at http://127.0.0.1:{PORT} (background service)", out)
        self.assertEqual(self.probed, [], "asking the port would start the service")

    def test_a_service_on_another_port_does_not_count(self):
        self.installed_service(PORT + 1)
        status, out, _ = self.run_check()
        self.assertIn(f"Port {PORT} is free", out)
        self.assertEqual(self.probed, [PORT])

    def test_a_port_that_is_not_one(self):
        self.configure(server={"port": "eighty"})
        status, out, _ = self.run_check()
        self.assertEqual(status, 1)
        self.assertIn("The port in the settings is not a number between 1 and 65535", out)

    def test_settings_that_cannot_be_read(self):
        paths.config_file().write_text("{not json", "utf-8")
        config.reset_cache()
        status, out, _ = self.run_check()
        self.assertEqual(status, 1)
        self.assertTrue(self.line(out, "The settings file config.json cannot be read").strip().startswith("MISSING"))

    def test_a_data_folder_that_cannot_be_used(self):
        a_file = self.data_dir / "a file"
        a_file.write_text("x", "utf-8")
        status, out, _ = self.run_check("--data-dir", str(a_file))
        self.assertEqual(status, 1)
        self.assertIn("The data folder cannot be written", out)

    def test_the_page_is_missing(self):
        empty = Path(tempfile.mkdtemp(prefix="listlark-web-"))
        self.addCleanup(shutil.rmtree, empty, ignore_errors=True)
        with mock.patch.object(paths, "web_dir", return_value=empty):
            status, out, _ = self.run_check()
        self.assertEqual(status, 1)
        self.assertIn("The page is not in", out)

    def test_a_check_that_breaks_does_not_stop_the_others(self):
        def codex():
            raise OSError("odd")

        out = io.StringIO()
        with mock.patch.object(check, "CHECKS", (codex, check.settings)):
            self.assertEqual(check.run(out), 0)
        self.assertIn("codex could not be checked", out.getvalue())
        self.assertIn("Settings can be read", out.getvalue())

    def test_optional_packages(self):
        with mock.patch("listlark.packages.installed", return_value=False):
            state, found, todo = check.pdf_reader()
        self.assertEqual((state, todo),
                         (check.OPTIONAL, f"only needed for that: {packages.install_command('pypdf')}"))
        with mock.patch("listlark.packages.installed", return_value=True):
            self.assertEqual(check.anthropic_package()[0], check.OK)

    def verify_paths(self, cafile=None, capath=None):
        """This Python looks for its root certificates there."""
        found = ssl.DefaultVerifyPaths(cafile, capath, "SSL_CERT_FILE", "/none/cert.pem", "SSL_CERT_DIR", "/none/certs")
        self.replace(ssl, "get_default_verify_paths", lambda: found)

    def test_a_python_without_root_certificates(self):
        """The one of python.org's installer for macOS, until a step of its own is run by hand."""
        self.verify_paths()
        with mock.patch.object(check.ssl, "create_default_context", return_value=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)):
            self.assertEqual(check.certificates()[0], check.MISSING)
            self.verify_paths(capath="/etc/ssl/certs")          # these are only read when they are needed
            self.assertEqual(check.certificates()[0], check.OK)

    def test_the_certificates_of_the_system_are_used_when_python_has_none(self):
        system = self.data_dir / "cert.pem"
        system.write_text("certificates", "utf-8")
        for cafile, theirs, wanted in ((None, None, str(system)), ("/python/cert.pem", None, None),
                                       (None, "/chosen/by/the/user.pem", "/chosen/by/the/user.pem")):
            self.verify_paths(cafile)
            chosen = {"SSL_CERT_FILE": theirs} if theirs else {}
            with mock.patch.dict(os.environ, chosen), mock.patch.object(cli, "SYSTEM_CERTIFICATES", (str(system),)):
                if not theirs:
                    os.environ.pop("SSL_CERT_FILE", None)
                cli._find_certificates()
                self.assertEqual(os.environ.get("SSL_CERT_FILE"), wanted)

    def test_the_command_line(self):
        self.assertEqual(cli.parse(["check"]).command, "check")
        self.assertEqual(cli.parse(["check", "--data-dir", "/tmp/x"]).data_dir, "/tmp/x")
        for argv in (["check", "extra"], ["check", "--port", "1"], ["--no-browser", "check"],
                     ["--offer-autostart", "check"], ["--offer-autostart", "paths"]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                cli.parse(argv)


class AutostartTest(DataDirCase):
    """The launchers run `python3 -m listlark run --offer-autostart`: the first time, in its terminal window,
    it is asked whether Listlark should start by itself from then on."""

    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.serve = self.replaced("listlark.server.app.serve", return_value=0)
        self.replaced("listlark.log.setup")
        self.install = self.replaced("listlark.service_macos.install", return_value=PORT)
        self.browser = self.replaced("webbrowser.open")
        self.replaced("listlark.service_macos.available", return_value=True)
        self.plist = self.data_dir / "LaunchAgents" / "local.listlark.plist"
        self.replaced("listlark.service_macos.plist_file", return_value=self.plist)
        self.tty = self.replaced("sys.stdin.isatty", return_value=True)
        self.answer = self.replaced("builtins.input", return_value="y")

    def replaced(self, target, **options):
        patcher = mock.patch(target, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def start(self, *more):
        return run_cli("run", "--offer-autostart", *more)

    def test_yes(self):
        status, out, err = self.start()
        self.assertEqual((status, err), (0, ""))
        self.answer.assert_called_once_with(cli.AUTOSTART_QUESTION)
        self.install.assert_called_once_with()
        self.serve.assert_not_called()
        self.browser.assert_called_once_with(f"http://127.0.0.1:{PORT}")
        self.assertIn("You can close this window", out)
        self.assertIs(config.get("setup.autostart_offered"), True)

    def test_no(self):
        for answer in ("n", "", "no", "later"):
            config.update({"setup": {"autostart_offered": False}})
            self.answer.return_value = answer
            self.serve.reset_mock()
            status, out, _ = self.start()
            self.assertEqual(status, 0)
            self.serve.assert_called_once_with(port=None, launchd=False, background=False, open_browser=True)
            self.assertIn(f"{PYTHON} -m listlark service install", out)
            self.assertIs(config.get("setup.autostart_offered"), True)
        self.install.assert_not_called()

    def test_it_is_only_asked_once(self):
        self.answer.return_value = "n"
        self.start()
        self.start()
        self.assertEqual(self.answer.call_count, 1)

    def assertNotAsked(self):
        self.assertEqual(self.start()[0], 0)
        self.answer.assert_not_called()
        self.install.assert_not_called()
        self.serve.assert_called_once()
        self.assertIs(config.get("setup.autostart_offered"), False)

    def test_not_in_a_terminal(self):
        self.tty.return_value = False
        self.assertNotAsked()

    def test_not_where_it_cannot_start_by_itself(self):
        self.replaced("listlark.service.here", return_value=None)
        self.assertNotAsked()

    def test_on_linux_and_windows_it_asks_about_the_login(self):
        for system in (service_linux, service_windows):
            self.answer.reset_mock()
            config.update({"setup": {"autostart_offered": False}})
            with mock.patch("listlark.service.here", return_value=system), \
                    mock.patch.object(system, "is_installed", return_value=False), \
                    mock.patch.object(system, "install", return_value=PORT) as install:
                status, out, err = self.start()
            self.assertEqual((status, err), (0, ""))
            self.answer.assert_called_once_with(cli.AT_LOGIN_QUESTION)
            install.assert_called_once_with()
            self.assertIn("You can close this window", out)
        self.install.assert_not_called()
        self.serve.assert_not_called()

    def test_on_linux_and_windows_not_once_installed(self):
        for system in (service_linux, service_windows):
            self.serve.reset_mock()
            with mock.patch("listlark.service.here", return_value=system), \
                    mock.patch.object(system, "is_installed", return_value=True):
                self.assertNotAsked()

    def test_already_installed(self):
        self.plist.parent.mkdir(parents=True)
        self.plist.write_text("<plist/>", "utf-8")
        self.assertNotAsked()

    def test_another_port_or_the_system_start_is_never_asked(self):
        self.start("--port", str(PORT + 1))
        self.answer.assert_not_called()

    def test_without_the_option_it_is_never_asked(self):
        run_cli("run")
        self.answer.assert_not_called()

    def test_closing_the_question_is_a_no(self):
        self.answer.side_effect = EOFError
        status, _, _ = self.start()
        self.assertEqual(status, 0)
        self.serve.assert_called_once()
        self.install.assert_not_called()

    def test_if_the_service_cannot_be_installed_it_runs_here(self):
        self.install.side_effect = ListlarkError("service_port_busy", port=PORT)
        status, out, err = self.start()
        self.assertEqual(status, 0)
        self.assertIn(f"port {PORT}", err)
        self.serve.assert_called_once()
        self.install.side_effect = None             # what was in the way has been put right: the next start asks again
        self.start()
        self.assertEqual((self.answer.call_count, self.install.call_count), (2, 2))
        self.serve.assert_called_once()

    def test_without_the_browser(self):
        self.start("--no-browser")
        self.install.assert_called_once_with()
        self.browser.assert_not_called()


class AlreadyRunningTest(DataDirCase):
    """Started a second time (a second double-click), Listlark opens the page of the one that runs."""

    def setUp(self):
        super().setUp()
        quiet_log(self)

    def test_the_page_of_the_one_that_runs_is_opened(self):
        server = app.Server((app.HOST, 0), routes={})
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(app.webbrowser, "open") as browser:
            self.assertEqual(app.serve(port=port, open_browser=True), 0)
        browser.assert_called_once_with(f"http://127.0.0.1:{port}")
        self.assertIn(f"Listlark is already running at http://127.0.0.1:{port}", out.getvalue())
        self.assertNotIn("version", out.getvalue())
        with redirect_stdout(io.StringIO()), mock.patch.object(app.webbrowser, "open") as browser:
            self.assertEqual(app.serve(port=port, open_browser=False), 0)
        browser.assert_not_called()

    def taken_port(self):
        """A port that a program which never answers has."""
        taken = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(taken.close)
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        return taken.getsockname()[1]

    def test_one_of_another_version_is_told_with_what_to_do(self):
        port = self.taken_port()
        for service, words in ((None, "Stop that one"),
                               (service_macos.Service("python3", port + 1), "Stop that one"),
                               (service_macos.Service("python3", port), f"{PYTHON} -m listlark service install")):
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.object(service_macos, "running_version", return_value="0.0.9"), \
                    mock.patch.object(service_macos, "installed_service", return_value=service):
                self.assertEqual(app.serve(port=port), 0)
            self.assertIn(f"It is version 0.0.9, and this one is {__version__}", out.getvalue())
            self.assertIn(words, out.getvalue())

    def test_so_is_one_that_started_by_itself_at_login(self):
        port = self.taken_port()
        for holds, words in ((port, "-m listlark service install"), (port + 1, "Stop that one")):
            with mock.patch.object(service_login, "running_port", return_value=holds):
                self.assertIn(words, app.how_to_update(port))

    def test_a_service_that_was_asleep_has_time_to_answer(self):
        with redirect_stdout(io.StringIO()), \
                mock.patch.object(service_macos, "running_version", return_value=__version__) as asked:
            port = self.taken_port()
            self.assertEqual(app.serve(port=port), 0)
        asked.assert_called_once_with(port, timeout=10)

    def test_another_program_is_still_an_error(self):
        errors = io.StringIO()
        with redirect_stderr(errors), mock.patch.object(app.webbrowser, "open") as browser, \
                mock.patch.object(app, "ANSWER_SECONDS", 0.2):
            self.assertEqual(app.serve(port=self.taken_port(), open_browser=True), 1)
        self.assertIn("in use", errors.getvalue())
        browser.assert_not_called()


# ---------- the launchers ----------

class LauncherCase:
    """What the three launchers share. The search for an interpreter is only ever given the made-up ones: the
    places it knows (Homebrew, python.org) are replaced by folders where there is none, so a real Python is never
    found, and a real Listlark never started, by these tests."""

    SCRIPT = None
    SHELL = None

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="listlark launcher "))        # a space, as in many folder names
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.bin = self.folder / "bin"
        self.bin.mkdir()
        self.record = self.folder / "record.txt"

    def python(self, where, new_enough=True, status=0):
        """A made-up interpreter: it answers the version question, and writes down where and how it was run."""
        where = Path(where)
        where.parent.mkdir(parents=True, exist_ok=True)
        where.write_text("#!/bin/sh\n"
                         f'if [ "$1" = "-c" ]; then exit {0 if new_enough else 1}; fi\n'
                         f'echo "$PWD|$*" > "{self.record}"\n'
                         f"exit {status}\n", "utf-8")
        where.chmod(0o755)
        return str(where)

    def loaded(self, then, extra=""):
        """A script that loads the launcher's functions, with only the made-up places, and then does `then`."""
        return (f'. "{ROOT / self.SCRIPT}"\n'
                f'LISTLARK_PLACES="{self.folder}/nowhere/python3"\n'
                f'LISTLARK_FRAMEWORKS="{self.folder}/no-frameworks"\n'
                f"{extra}\n{then}\n")

    def environment(self, **env):
        return {"PATH": str(self.bin), "HOME": str(self.folder), "LISTLARK_LAUNCHER_LOAD_ONLY": "1", **env}

    def find(self, extra="", **env):
        """What the launcher's search for an interpreter gives: (status, the path found)."""
        answer = subprocess.run([self.SHELL, "-c", self.loaded("listlark_find_python", extra)], capture_output=True,
                                text=True, timeout=30, stdin=subprocess.DEVNULL, env=self.environment(**env))
        return answer.returncode, answer.stdout.strip()

    def launch(self, *argv):
        """Run the launcher as a double-click does (from another folder, with no terminal to answer in)."""
        answer = subprocess.run([self.SHELL, "-c", self.loaded('listlark_main "$@"'), str(ROOT / self.SCRIPT), *argv],
                                capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                                cwd=self.folder, env=self.environment())
        return answer.returncode, answer.stdout + answer.stderr

    def test_it_is_executable_and_valid(self):
        path = ROOT / self.SCRIPT
        self.assertTrue(path.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(subprocess.run([self.SHELL, "-n", str(path)], capture_output=True).returncode, 0)
        self.assertNotIn(b"\r", path.read_bytes())

    def test_the_newest_name_that_is_new_enough(self):
        self.python(self.bin / "python3.13", new_enough=False)
        wanted = self.python(self.bin / "python3.12")
        self.python(self.bin / "python3")
        self.assertEqual(self.find(), (0, wanted))

    def test_the_plain_name(self):
        wanted = self.python(self.bin / "python3")
        self.assertEqual(self.find(), (0, wanted))

    def test_none_that_is_new_enough(self):
        self.python(self.bin / "python3", new_enough=False)
        self.python(self.bin / "python3.11", new_enough=False)
        self.assertEqual(self.find(), (1, ""))

    def test_the_one_chosen_by_hand_comes_first(self):
        self.python(self.bin / "python3.13")
        chosen = self.python(self.folder / "my python" / "python")
        self.assertEqual(self.find(LISTLARK_PYTHON=chosen), (0, chosen))
        self.python(self.folder / "my python" / "python", new_enough=False)
        self.assertEqual(self.find(LISTLARK_PYTHON=chosen), (0, str(self.bin / "python3.13")))

    def test_the_usual_places_outside_the_path(self):
        plain = Path(tempfile.mkdtemp(prefix="listlark-places-"))      # the places are a list split on spaces
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        wanted = self.python(plain / "homebrew" / "python3")
        self.assertEqual(self.find(f'LISTLARK_PLACES="/nowhere/python3 {wanted}"'), (0, wanted))

    def test_no_python_explains_where_to_get_one(self):
        self.python(self.bin / "python3", new_enough=False)
        status, out = self.launch()
        self.assertEqual(status, 1)
        self.assertIn("Listlark needs Python 3.11 or newer", out)
        self.assertIn("https://www.python.org/downloads/", out)
        self.assertFalse(self.record.exists())

    def test_it_starts_listlark_from_its_own_folder(self):
        self.python(self.bin / "python3")
        status, _ = self.launch("--port", "8801")
        self.assertEqual(status, 0)
        where, _, command = self.record.read_text("utf-8").strip().partition("|")
        self.assertEqual(Path(where).resolve(), ROOT.resolve())
        self.assertEqual(command, f"-m listlark run{self.RUN_OPTIONS} --port 8801")

    def test_the_minimum_is_the_one_of_the_entry_point(self):
        self.assertIn("sys.version_info >= (%d, %d)" % entry_point.MINIMUM_PYTHON, (ROOT / self.SCRIPT).read_text())


@unittest.skipIf(os.name == "nt", "a shell script")
class MacLauncherTest(LauncherCase, unittest.TestCase):
    SCRIPT = "Listlark.command"
    SHELL = "/bin/bash"         # the one macOS comes with (3.2)
    RUN_OPTIONS = " --offer-autostart"

    def test_the_python_frameworks_of_python_org(self):
        wanted = self.python(self.folder / "Frameworks" / "3.12" / "bin" / "python3")
        self.python(self.folder / "Frameworks" / "3.10" / "bin" / "python3", new_enough=False)
        self.assertEqual(self.find(f'LISTLARK_FRAMEWORKS="{self.folder}/Frameworks"'), (0, wanted))

    def test_the_python_of_the_system_is_not_run_without_the_developer_tools(self):
        """Without them it is only a front that opens a window offering to install them."""
        tools = self.bin / "xcode-select"
        for installed, missing in ((False, 0), (True, 1)):
            tools.write_text(f"#!/bin/sh\nexit {0 if installed else 2}\n", "utf-8")
            tools.chmod(0o755)
            script = (f'. "{ROOT / self.SCRIPT}"\nlistlark_system_python_missing /usr/bin/python3; echo $?\n'
                      "listlark_system_python_missing /opt/homebrew/bin/python3; echo $?\n")
            answer = subprocess.run([self.SHELL, "-c", script], capture_output=True, text=True,
                                    env={"PATH": str(self.bin), "LISTLARK_LAUNCHER_LOAD_ONLY": "1"})
            self.assertEqual(answer.stdout.split(), [str(missing), "1"], installed)

    def test_an_error_keeps_the_window_open_until_enter(self):
        self.python(self.bin / "python3", status=1)
        status, out = self.launch()
        self.assertEqual(status, 1)
        self.assertIn("Listlark stopped with an error", out)


@unittest.skipIf(os.name == "nt", "a shell script")
class LinuxLauncherTest(LauncherCase, unittest.TestCase):
    SCRIPT = "listlark.sh"
    SHELL = "/bin/sh"
    RUN_OPTIONS = " --offer-autostart"

    def test_it_says_how_to_install_python_on_linux(self):
        status, out = self.launch()
        self.assertEqual(status, 1)
        self.assertIn("package manager", out)


class WindowsLauncherTest(unittest.TestCase):
    """It cannot be run here: what can be checked is how it is written."""

    PATH = ROOT / "Listlark.bat"

    def setUp(self):
        self.raw = self.PATH.read_bytes()
        self.lines = self.raw.decode("ascii").split("\r\n")

    def test_windows_line_endings_only(self):
        self.assertTrue(self.raw.endswith(b"\r\n"))
        self.assertEqual(self.raw.count(b"\n"), self.raw.count(b"\r\n"))
        self.assertEqual(self.raw.count(b"\r"), self.raw.count(b"\r\n"))

    def test_what_it_tries_and_in_which_order(self):
        tries = [line.split("call :try ", 1)[1] for line in self.lines if "call :try " in line]
        self.assertEqual(tries, ['"%LISTLARK_PYTHON%"', "py -3", "python", "python3"])
        text = "\n".join(self.lines)
        minimum = "(%d, %d)" % entry_point.MINIMUM_PYTHON
        self.assertIn('%* -c "import sys; sys.exit(0 if sys.version_info >= ' + minimum + ' else 1)"', text)
        self.assertIn("%LISTLARK_PY% -m listlark run --offer-autostart %*", text)
        self.assertIn('cd /d "%~dp0"', text)
        self.assertEqual(self.lines[0], "@echo off")

    def test_every_label_it_goes_to_is_there(self):
        labels = {line[1:].strip() for line in self.lines if line.startswith(":")}
        targets = {word.split()[0].lstrip(":") for line in self.lines
                   for word in [line.split("goto ", 1)[1] if "goto " in line else
                                line.split("call :", 1)[1] if "call :" in line else ""] if word}
        self.assertEqual(targets - labels, set())
        self.assertEqual(labels, {"try", "nopython"})

    def test_without_python_it_says_where_to_get_it(self):
        text = "\n".join(self.lines)
        self.assertIn("https://www.python.org/downloads/windows/", text)
        self.assertIn('check "Add python.exe to PATH"', text)
        self.assertIn("pause", text)

    def test_the_lines_it_prints_hold_nothing_the_command_interpreter_would_read(self):
        for line in self.lines:
            words = line.strip()
            if words.lower().startswith("echo"):
                self.assertNotRegex(words[4:], r"[&|<>^%]", line)
                if line.startswith("    "):         # inside a block in brackets, a bracket would end it
                    self.assertNotRegex(words[4:], r"[()]", line)


if __name__ == "__main__":
    unittest.main()
