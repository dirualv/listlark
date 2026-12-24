"""The command line and the macOS background service.

Nothing here installs anything: the commands for launchd are recorded instead of run, and the file that would go to
the user's LaunchAgents folder is written to a throw-away folder.
"""

import importlib.util
import io
import json
import logging
import os
import plistlib
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import listlark
from listlark import __version__, cli, config, paths, service, service_macos
from listlark.errors import ListlarkError
from listlark.server import app

from .support import DataDirCase, quiet_log

PORT = 5123         # only ever written into settings and files: nothing listens on it and nothing connects to it


def load_entry_point():
    """What `python3 -m listlark` runs, loaded under another name: the real one must not be loaded before it is run."""
    spec = importlib.util.spec_from_file_location("listlark.entry_point_under_test",
                                                  Path(listlark.__file__).with_name("__main__.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


entry_point = load_entry_point()


def run_cli(*argv):
    """(exit status, what it printed, what it printed as errors)."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            status = cli.main(list(argv))
        except SystemExit as e:
            status = e.code
    return status, out.getvalue(), err.getvalue()


class ParseTest(unittest.TestCase):
    def parse(self, *argv):
        with redirect_stderr(io.StringIO()):
            return cli.parse(list(argv))

    def refused(self, *argv):
        with self.assertRaises(SystemExit) as raised, redirect_stderr(io.StringIO()) as err:
            cli.parse(list(argv))
        self.assertEqual(raised.exception.code, 2, argv)
        return err.getvalue()

    def test_without_arguments_the_server_runs(self):
        args = self.parse()
        self.assertEqual((args.command, args.port, args.data_dir, args.no_browser, args.launchd),
                         ("run", None, None, False, False))
        self.assertEqual(vars(self.parse("run")), vars(args))

    def test_options_of_run(self):
        for argv in (("run", "--port", "5000", "--no-browser", "--launchd", "--data-dir", "/tmp/x"),
                     ("--port", "5000", "--no-browser", "--launchd", "--data-dir", "/tmp/x"),
                     ("--port=5000", "--data-dir=/tmp/x", "run", "--no-browser", "--launchd"),
                     ("--data-dir", "/tmp/x", "--launchd", "run", "--port", "5000", "--no-browser")):
            args = self.parse(*argv)
            self.assertEqual((args.command, args.port, args.data_dir, args.no_browser, args.launchd),
                             ("run", 5000, "/tmp/x", True, True), argv)

    def test_an_option_before_the_command_is_not_lost(self):
        self.assertEqual(self.parse("--port", "5000", "run").port, 5000)
        self.assertEqual(self.parse("--data-dir", "/tmp/x", "run").data_dir, "/tmp/x")
        self.assertEqual(self.parse("--data-dir", "/tmp/x", "paths").data_dir, "/tmp/x")
        self.assertEqual(self.parse("--data-dir", "/tmp/x", "service", "status").data_dir, "/tmp/x")
        self.assertTrue(self.parse("--no-browser", "run").no_browser)
        self.assertEqual(self.parse("--port", "5000", "run", "--port", "6000").port, 6000, "the last one wins")

    def test_ports(self):
        self.assertEqual(self.parse("--port", "1").port, 1)
        self.assertEqual(self.parse("--port", "65535").port, 65535)
        for port in ("0", "65536", "-1", "abc", "80.5", "", "0x50", "8 0"):
            self.assertIn("port", self.refused("--port", port), port)

    def test_service(self):
        for action in ("install", "uninstall", "status"):
            args = self.parse("service", action)
            self.assertEqual((args.command, args.action), ("service", action))
        self.assertEqual(self.parse("service", "status", "--data-dir", "/tmp/x").data_dir, "/tmp/x")
        self.refused("service")
        self.refused("service", "start")
        self.refused("service", "install", "now")
        self.refused("service", "install", "--port", "5000")

    def test_paths(self):
        self.assertEqual(self.parse("paths").command, "paths")
        self.assertEqual(self.parse("paths", "--data-dir", "/tmp/x").data_dir, "/tmp/x")
        self.refused("paths", "extra")

    def test_run_options_are_only_for_run(self):
        for argv in (("--port", "5000", "paths"), ("--no-browser", "paths"), ("--launchd", "service", "status"),
                     ("--port", "5000", "service", "install"), ("paths", "--no-browser"), ("paths", "--launchd")):
            self.refused(*argv)

    def test_unknown_things(self):
        for argv in (("start",), ("--host", "0.0.0.0"), ("run", "--host", "0.0.0.0"), ("--bind", "0.0.0.0"),
                     ("run", "extra"), ("--data-dir",), ("--port",)):
            self.refused(*argv)

    def test_there_is_no_option_for_the_address(self):
        options = [option for action in cli.build_parser()._actions for option in action.option_strings]
        self.assertEqual(sorted(options), ["--background", "--data-dir", "--help", "--launchd", "--no-browser",
                                           "--offer-autostart", "--port", "--version", "-h"])

    def test_version(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit) as raised, redirect_stdout(out):
            cli.parse(["--version"])
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"listlark {__version__}")


class MainTest(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.serve = self.replaced("listlark.server.app.serve")
        self.log_setup = self.replaced("listlark.log.setup")

    def replaced(self, target):
        patcher = mock.patch(target, return_value=0)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_run_opens_the_page(self):
        self.assertEqual(run_cli()[0], 0)
        self.serve.assert_called_once_with(port=None, launchd=False, background=False, open_browser=True)
        self.log_setup.assert_called_once_with(to_file=True)

    def test_run_with_options(self):
        self.assertEqual(run_cli("run", "--port", str(PORT), "--no-browser")[0], 0)
        self.serve.assert_called_once_with(port=PORT, launchd=False, background=False, open_browser=False)

    def test_started_by_the_system_no_browser_is_opened(self):
        with mock.patch.object(cli, "_log_to_file_only") as file_only:
            run_cli("--launchd")
        self.serve.assert_called_once_with(port=None, launchd=True, background=False, open_browser=False)
        file_only.assert_called_once_with()

    def test_by_hand_the_log_also_goes_to_the_terminal(self):
        with mock.patch.object(cli, "_log_to_file_only") as file_only:
            run_cli("run")
        file_only.assert_not_called()

    def test_the_exit_status_is_the_one_of_the_server(self):
        self.serve.return_value = 1
        self.assertEqual(run_cli("run")[0], 1)

    def test_the_data_folder_is_set_before_anything_else(self):
        other = Path(tempfile.mkdtemp(prefix="listlark-other-"))
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        (other / "config.json").write_text(json.dumps({"server": {"port": PORT}}), "utf-8")
        seen = []

        def serve(**options):
            seen.append(("serve", paths.data_dir(), config.get("server.port")))
            return 0

        self.log_setup.side_effect = lambda **options: seen.append(("log", paths.data_dir()))
        self.serve.side_effect = serve
        self.assertEqual(run_cli("--data-dir", str(other), "run")[0], 0)
        self.assertEqual(seen, [("log", other.resolve()), ("serve", other.resolve(), PORT)])

    def test_paths(self):
        status, out, err = run_cli("paths")
        self.assertEqual((status, err), (0, ""))
        lines = {line[:12].strip(): line[13:] for line in out.splitlines()}
        self.assertEqual(lines["data folder"], str(self.data_dir.resolve()))
        self.assertEqual(lines["settings"], str(paths.config_file()))
        self.assertEqual(lines["secrets"], str(paths.secrets_file()))
        self.assertEqual(lines["logs"], str(paths.logs_dir()))
        self.assertEqual(lines["extensions"], str(paths.extensions_dir()))
        self.assertEqual(lines["web page"], str(paths.web_dir()))
        self.serve.assert_not_called()
        self.assertFalse(paths.config_file().exists(), "showing where things are creates nothing")

    def test_paths_of_another_folder(self):
        other = Path(tempfile.mkdtemp(prefix="listlark-other-"))
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        status, out, _ = run_cli("paths", "--data-dir", str(other))
        self.assertIn(str(other.resolve() / "config.json"), out)
        self.assertNotIn(str(self.data_dir), out)

    def test_module_entry_point(self):
        out = io.StringIO()
        with mock.patch("sys.argv", ["listlark", "--version"]), redirect_stdout(out), \
                self.assertRaises(SystemExit) as raised:
            runpy.run_module("listlark", run_name="__main__")
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"listlark {__version__}")
        self.serve.assert_not_called()

    def test_stopping_does_not_wait_for_the_work_in_line(self):
        """Ctrl+C in the middle of a sync: the server stops, and the program with it."""
        script = ("import runpy, sys, time\n"
                  "from concurrent.futures import ThreadPoolExecutor\n"
                  "from listlark.server import app\n"
                  "def serve(**options):\n"
                  "    pool = ThreadPoolExecutor(1)\n"
                  "    for _ in range(100):\n"
                  "        pool.submit(time.sleep, 1)\n"
                  "    print('stopped')\n"
                  "    return 7\n"
                  "app.serve = serve\n"
                  "sys.argv = ['listlark', 'run', '--data-dir', sys.argv[1]]\n"
                  "runpy.run_module('listlark', run_name='__main__')\n")
        done = subprocess.run([sys.executable, "-c", script, str(self.data_dir)], capture_output=True, text=True,
                              timeout=30, cwd=paths.package_dir().parent)
        self.assertEqual((done.returncode, done.stdout.strip().splitlines()[-1:]), (7, ["stopped"]), done.stderr)


class StartTest(DataDirCase):
    """What the command line does before anything else."""

    def setUp(self):
        super().setUp()
        quiet_log(self)
        for target in ("listlark.server.app.serve", "listlark.log.setup"):
            patcher = mock.patch(target, return_value=0)
            patcher.start()
            self.addCleanup(patcher.stop)

    @unittest.skipIf(os.name == "nt", "folder permissions are a POSIX thing")
    def test_running_makes_the_data_folder_private(self):
        os.chmod(self.data_dir, 0o755)                      # as a `mkdir` by hand leaves it
        self.assertEqual(run_cli("run", "--no-browser")[0], 0)
        self.assertEqual(stat.S_IMODE(self.data_dir.stat().st_mode), 0o700)

    @unittest.skipIf(os.name == "nt", "folder permissions are a POSIX thing")
    def test_running_creates_a_data_folder_that_is_private_from_the_start(self):
        other = self.data_dir / "not" / "there" / "yet"
        old_mask = os.umask(0o022)
        self.addCleanup(os.umask, old_mask)
        self.assertEqual(run_cli("--data-dir", str(other), "--no-browser")[0], 0)
        for level in (other, other.parent, other.parent.parent):
            self.assertEqual(stat.S_IMODE(level.stat().st_mode), 0o700, level)

    @unittest.skipIf(os.name == "nt", "folder permissions are a POSIX thing")
    def test_the_other_commands_close_a_folder_that_exists_but_create_none(self):
        os.chmod(self.data_dir, 0o755)
        self.assertEqual(run_cli("paths")[0], 0)
        self.assertEqual(stat.S_IMODE(self.data_dir.stat().st_mode), 0o700)
        other = self.data_dir / "not-there"
        self.assertEqual(run_cli("paths", "--data-dir", str(other))[0], 0)
        self.assertFalse(other.exists(), "showing where things are creates nothing")

    def test_a_folder_name_the_terminal_cannot_show_does_not_end_the_command(self):
        other = self.data_dir / "Łukasz 日本"
        for encoding in ("ascii", "latin-1", "cp1252"):
            raw_out, raw_err = io.BytesIO(), io.BytesIO()
            out, err = io.TextIOWrapper(raw_out, encoding=encoding), io.TextIOWrapper(raw_err, encoding=encoding)
            with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
                status = cli.main(["paths", "--data-dir", str(other)])
                out.flush()
            self.assertEqual(status, 0, encoding)
            shown = raw_out.getvalue().decode(encoding)
            self.assertIn("data folder", shown)
            self.assertIn("\\u0141ukasz \\u65e5\\u672c", shown)             # written as codes instead of failing
            self.assertEqual((out.errors, err.errors), ("backslashreplace", "backslashreplace"))

    def test_output_that_cannot_be_reconfigured_is_left_alone(self):
        status, out, err = run_cli("paths")                 # io.StringIO has no encoding to speak of
        self.assertEqual((status, err), (0, ""))
        broken = mock.Mock(reconfigure=mock.Mock(side_effect=ValueError("detached")))
        with mock.patch("sys.stdout", broken), mock.patch("sys.stderr", broken):
            cli._plain_output()
        self.assertEqual(broken.reconfigure.call_count, 2)


class OldPythonTest(unittest.TestCase):
    def test_a_python_that_cannot_run_the_app_is_told_so_in_one_sentence(self):
        for version in ((3, 10), (3, 9, 6), (3, 6), (2, 7)):
            sentence = entry_point.too_old(version)
            self.assertIn("Python 3.11 or newer", sentence)
            self.assertIn("this is Python %d.%d" % version[:2], sentence)
            self.assertNotIn("\n", sentence)
        for version in ((3, 11), (3, 11, 0, "final", 0), (3, 12), (3, 14), (4, 0)):
            self.assertIsNone(entry_point.too_old(version))
        self.assertIsNone(entry_point.too_old())             # the one running these tests

    def test_it_refuses_to_start_before_loading_anything_else(self):
        err = io.StringIO()
        with mock.patch.object(entry_point.sys, "version_info", (3, 9, 6, "final", 0)), redirect_stderr(err), \
                mock.patch("listlark.cli.main", side_effect=AssertionError("the command line was run")):
            self.assertEqual(entry_point.main(), 1)
        self.assertEqual(err.getvalue().count("\n"), 1)
        self.assertIn("Listlark needs Python 3.11 or newer, and this is Python 3.9", err.getvalue())

    def test_the_entry_point_itself_is_understood_by_an_old_python(self):
        import ast
        source = Path(entry_point.__file__).read_text("utf-8")
        ast.parse(source, feature_version=(3, 6))           # no syntax newer than that
        self.assertLess(source.index("too_old()"), source.index("from .cli import"))

    def test_with_a_python_that_can_run_it_the_command_line_runs(self):
        with mock.patch("listlark.cli.main", return_value=7) as main:
            self.assertEqual(entry_point.main(), 7)
        main.assert_called_once_with()


class LogToFileOnlyTest(unittest.TestCase):
    def setUp(self):
        self.root = logging.getLogger("listlark")
        before = list(self.root.handlers)
        self.addCleanup(setattr, self.root, "handlers", before)
        self.folder = Path(tempfile.mkdtemp(prefix="listlark-log-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.stream = logging.StreamHandler(io.StringIO())

    def test_with_a_log_file_the_terminal_is_left_alone(self):
        file = logging.FileHandler(self.folder / "listlark.log", encoding="utf-8")
        self.addCleanup(file.close)
        self.root.handlers = [self.stream, file]
        cli._log_to_file_only()
        self.assertEqual(self.root.handlers, [file])

    def test_without_a_log_file_the_terminal_is_all_there_is(self):
        self.root.handlers = [self.stream]
        cli._log_to_file_only()
        self.assertEqual(self.root.handlers, [self.stream])


@unittest.skipUnless(hasattr(os, "getuid"), "launchd is for macOS")
class ServiceCase(DataDirCase):
    """`service_macos` with everything that would touch the system replaced: launchctl is recorded, not run."""

    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.home = Path(tempfile.mkdtemp(prefix="listlark-home-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.plist_path = self.home / "Library" / "LaunchAgents" / "local.listlark.plist"
        self.code = self.home / "checkout"
        (self.code / "listlark" / "server").mkdir(parents=True)
        (self.code / "listlark" / "__init__.py").write_text("# package", "utf-8")
        (self.code / "listlark" / "server" / "app.py").write_text("# server", "utf-8")
        (self.code / "web").mkdir()
        (self.code / "web" / "index.html").write_text("<p>page</p>", "utf-8")

        self.commands, self.seen_at_bootstrap, self.answers = [], {}, {}
        self.busy, self.answering = False, True
        self.replace(service_macos, "subprocess", types.SimpleNamespace(run=self.launchctl))
        self.replace(service_macos, "time", mock.Mock())
        self.replace(service_macos, "plist_file", lambda: self.plist_path)
        self.replace(service_macos, "port_in_use", lambda number, timeout=1: self.busy)
        self.replace(service_macos, "responds", lambda number, timeout=2: self.answering)
        self.replace(service_macos, "python3", lambda: "/opt/example/bin/python3")
        self.replace(paths, "package_dir", lambda: self.code / "listlark")
        self.replace(paths, "web_dir", lambda: self.code / "web")
        self.configure(server={"port": PORT})
        self.domain = f"gui/{os.getuid()}"

    def replace(self, owner, name, value):
        patcher = mock.patch.object(owner, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def launchctl(self, command, **options):
        self.assertEqual(command[0], "launchctl")
        self.commands.append(command)
        if command[1] == "bootstrap":
            self.seen_at_bootstrap = {"plist": self.plist_path.exists(),
                                      "code": (service_macos.app_dir() / "listlark" / "__init__.py").exists()}
        code, errors = self.answers.get(command[1], (0, ""))
        return subprocess.CompletedProcess(command, code, "", errors if options.get("text") else errors.encode())

    def written(self):
        with open(self.plist_path, "rb") as f:
            return plistlib.load(f)


class PlistTest(ServiceCase):
    def test_what_launchd_is_told(self):
        self.assertEqual(service_macos.plist(PORT), {
            "Label": "local.listlark",
            "ProgramArguments": ["/opt/example/bin/python3", "-m", "listlark", "run", "--launchd"],
            "WorkingDirectory": str(self.data_dir.resolve() / "app"),
            "EnvironmentVariables": {"LISTLARK_DATA_DIR": str(self.data_dir.resolve())},
            "Sockets": {"Listeners": {"SockNodeName": "127.0.0.1", "SockServiceName": str(PORT), "SockType": "stream",
                                      "SockFamily": "IPv4"}},
            "StandardOutPath": str(paths.logs_dir() / "service.log"),
            "StandardErrorPath": str(paths.logs_dir() / "service.log"),
            "ProcessType": "Background",
        })

    def test_it_is_a_valid_property_list(self):
        description = service_macos.plist(PORT)
        self.assertEqual(plistlib.loads(plistlib.dumps(description)), description)

    def test_the_socket_is_only_on_this_computer(self):
        self.configure(server={"host": "0.0.0.0", "port": PORT})
        listeners = service_macos.plist(service_macos.port())["Sockets"]["Listeners"]
        self.assertEqual((listeners["SockNodeName"], listeners["SockFamily"]), ("127.0.0.1", "IPv4"))
        self.assertEqual(service_macos.HOST, "127.0.0.1")

    def test_the_command_is_the_one_the_command_line_understands(self):
        arguments = service_macos.plist(PORT)["ProgramArguments"][2:]
        self.assertEqual(arguments[0], "listlark")
        args = cli.parse(arguments[1:])
        self.assertEqual((args.command, args.launchd, args.port), ("run", True, None))

    def test_names(self):
        self.assertEqual(service_macos.LABEL, "local.listlark")
        self.assertEqual(service_macos.app_dir(), self.data_dir.resolve() / "app")
        self.assertEqual(service_macos.domain(), self.domain)
        self.assertEqual(service_macos.port(), PORT)


class RealNamesTest(unittest.TestCase):
    """The functions the other tests replace."""

    def test_where_the_plist_goes(self):
        self.assertEqual(service_macos.plist_file(), Path.home() / "Library" / "LaunchAgents" / "local.listlark.plist")

    def python3(self, there, good, which=None):
        """The interpreter chosen when the ones in `there` exist and the ones in `good` can run the app."""
        asked = []

        def can_run(python):
            asked.append(python)
            return python in good

        with mock.patch.object(service_macos.Path, "exists", lambda path: path.as_posix() in there), \
                mock.patch.object(service_macos.shutil, "which", return_value=which), \
                mock.patch.object(service_macos, "_can_run_the_app", side_effect=can_run):
            return service_macos.python3(), asked

    def test_python3_prefers_the_usual_places(self):
        homebrew, local, other = "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/somewhere/python3"
        everything = (homebrew, local, other)
        self.assertEqual(self.python3(everything, everything, other), (homebrew, [homebrew]))
        self.assertEqual(self.python3((local, other), everything, other), (local, [local]))
        self.assertEqual(self.python3((other,), everything, other), (other, [other]))

    def test_python3_passes_over_an_interpreter_too_old_to_run_the_app(self):
        homebrew, local, system = "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"
        everything = (homebrew, local, system)
        self.assertEqual(self.python3(everything, (local, system), system), (local, [homebrew, local]))
        self.assertEqual(self.python3(everything, (system,), system), (system, [homebrew, local, system]))
        # None of them can: the one that is running this, which can
        self.assertEqual(self.python3(everything, (), system), (sys.executable, [homebrew, local, system]))
        self.assertEqual(self.python3((), (), None), (sys.executable, []))
        # The one found in the PATH is not asked twice when it is one of the usual ones
        self.assertEqual(self.python3(everything, (), homebrew)[1], [homebrew, local])

    def test_an_interpreter_is_asked_whether_it_can_run_the_app(self):
        def answers(stdout, returncode=0):
            return mock.patch.object(service_macos.subprocess, "run",
                                     return_value=subprocess.CompletedProcess([], returncode, stdout, ""))

        with answers("True\n") as run:
            self.assertTrue(service_macos._can_run_the_app("/somewhere/python3"))
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["/somewhere/python3", "-c"])
        self.assertIn("sys.version_info[:2] >= (3, 11)", command[2])
        for stdout, returncode in (("False\n", 0), ("", 1), ("True\n", 1), ("Python 2.7\n", 0)):
            with answers(stdout, returncode):
                self.assertFalse(service_macos._can_run_the_app("/somewhere/python3"), (stdout, returncode))
        for failure in (FileNotFoundError(2, "No such file"), PermissionError(13, "Permission denied"),
                        subprocess.TimeoutExpired("python3", 10)):
            with mock.patch.object(service_macos.subprocess, "run", side_effect=failure):
                self.assertFalse(service_macos._can_run_the_app("/somewhere/python3"), failure)

    def test_the_interpreter_running_this_can_run_the_app(self):
        self.assertTrue(service_macos._can_run_the_app(sys.executable))         # asked for real: it only prints a word

    def test_available_on_macos_only(self):
        for platform, expected in (("darwin", True), ("linux", False), ("win32", False)):
            with mock.patch.object(service_macos.sys, "platform", platform):
                self.assertEqual(service_macos.available(), expected, platform)

    @unittest.skipUnless(hasattr(os, "getuid"), "launchd is for macOS")
    def test_stop_asks_launchd_to_drop_the_service(self):
        with mock.patch.object(service_macos.subprocess, "run") as run, mock.patch.object(service_macos.time, "sleep"):
            service_macos.stop()
        run.assert_called_once_with(["launchctl", "bootout", f"gui/{os.getuid()}/local.listlark"], capture_output=True)


class CopyTest(ServiceCase):
    def test_copies_the_code_and_the_page(self):
        target = service_macos.copy_app()
        self.assertEqual(target, self.data_dir.resolve() / "app")
        self.assertEqual((target / "listlark" / "__init__.py").read_text(), "# package")
        self.assertEqual((target / "listlark" / "server" / "app.py").read_text(), "# server")
        self.assertEqual((target / "web" / "index.html").read_text(), "<p>page</p>")

    def test_leaves_out_what_is_not_code(self):
        (self.code / "listlark" / "__pycache__").mkdir()
        (self.code / "listlark" / "__pycache__" / "x.cpython-311.pyc").write_bytes(b"\0")
        (self.code / "listlark" / "old.pyc").write_bytes(b"\0")
        (self.code / "listlark" / ".DS_Store").write_bytes(b"\0")
        (self.code / "web" / ".hidden").write_text("x", "utf-8")
        (self.code / "config.json").write_text("{}", "utf-8")
        target = service_macos.copy_app()
        names = sorted(str(path.relative_to(target)) for path in target.rglob("*"))
        self.assertEqual(names, ["listlark", "listlark/__init__.py", "listlark/server", "listlark/server/app.py", "web",
                                 "web/index.html"])

    def test_replaces_the_copy_before(self):
        old = service_macos.app_dir()
        (old / "listlark").mkdir(parents=True)
        (old / "listlark" / "removed_module.py").write_text("# old", "utf-8")
        (old.with_name("app.new") / "half").mkdir(parents=True)
        service_macos.copy_app()
        self.assertFalse((old / "listlark" / "removed_module.py").exists())
        self.assertTrue((old / "listlark" / "__init__.py").exists())
        self.assertFalse(old.with_name("app.new").exists())

    def test_running_from_the_copy_nothing_is_copied(self):
        target = service_macos.copy_app()
        (target / "listlark" / "marker.py").write_text("# still here", "utf-8")
        self.replace(paths, "package_dir", lambda: target / "listlark")
        self.replace(paths, "web_dir", lambda: target / "web")
        self.assertEqual(service_macos.copy_app(), target)
        self.assertTrue((target / "listlark" / "marker.py").exists())

    def test_only_the_user_can_enter_the_data_folder(self):
        service_macos.copy_app()
        self.assertEqual(self.data_dir.stat().st_mode & 0o777, 0o700)


class InstallTest(ServiceCase):
    def test_install(self):
        self.assertEqual(service_macos.install(), PORT)
        self.assertEqual(self.commands, [["launchctl", "bootout", f"{self.domain}/local.listlark"],
                                         ["launchctl", "bootstrap", self.domain, str(self.plist_path)]])
        self.assertEqual(self.seen_at_bootstrap, {"plist": True, "code": True}, "everything is in place before")
        self.assertEqual(self.written(), service_macos.plist(PORT))
        self.assertTrue(paths.logs_dir().is_dir())
        self.assertTrue((service_macos.app_dir() / "web" / "index.html").is_file())

    def test_installing_again_updates(self):
        service_macos.install()
        (self.code / "listlark" / "__init__.py").write_text("# newer", "utf-8")
        self.configure(server={"port": PORT + 1})
        self.assertEqual(service_macos.install(), PORT + 1)
        self.assertEqual(self.written()["Sockets"]["Listeners"]["SockServiceName"], str(PORT + 1))
        self.assertEqual((service_macos.app_dir() / "listlark" / "__init__.py").read_text(), "# newer")
        self.assertEqual([command[1] for command in self.commands], ["bootout", "bootstrap"] * 2)

    def test_a_port_in_use_stops_it_before_anything_is_written(self):
        self.busy = True
        with self.assertRaises(ListlarkError) as raised:
            service_macos.install()
        self.assertEqual(raised.exception.as_dict(), {"code": "service_port_busy", "params": {"port": PORT}})
        self.assertEqual([command[1] for command in self.commands], ["bootout"])
        self.assertFalse(self.plist_path.exists())
        self.assertFalse(service_macos.app_dir().exists())

    def test_launchd_refuses(self):
        service_macos.schedule_plist_file().parent.mkdir(parents=True, exist_ok=True)
        service_macos.schedule_plist_file().write_text("the job of the version before", "utf-8")
        self.answers["bootstrap"] = (5, "Bootstrap failed: 5: Input/output error\n")
        with self.assertRaises(ListlarkError) as raised:
            service_macos.install()
        self.assertEqual(raised.exception.as_dict(), {"code": "service_rejected",
                                                      "params": {"detail": "Bootstrap failed: 5: Input/output error"}})
        self.assertFalse(service_macos.is_installed())          # so the launcher offers it again
        self.assertFalse(service_macos.schedule_plist_file().exists())
        self.answers["bootstrap"] = (37, "")
        with self.assertRaises(ListlarkError) as raised:
            service_macos.install()
        self.assertEqual(raised.exception.params, {"detail": "37"})

    def test_a_port_the_server_would_not_start_with(self):
        for number in ("8765", None, 70000, 0, 8765.5, True):
            self.configure(server={"port": number})
            for action in (service_macos.install, service_macos.status):
                with self.assertRaises(ListlarkError) as raised:
                    action()
                self.assertEqual(raised.exception.as_dict(), {"code": "service_bad_port", "params": {}}, number)
        self.assertFalse(self.plist_path.exists())

    def test_a_folder_that_cannot_be_written(self):
        with mock.patch.object(service_macos.plistlib, "dump", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(ListlarkError) as raised:
                service_macos.install()
        self.assertEqual(raised.exception.code, "service_rejected")
        self.assertIn("Permission denied", raised.exception.params["detail"])
        self.assertFalse(service_macos.is_installed())
        self.assertNotIn("bootstrap", [command[1] for command in self.commands])

    def test_installed_but_silent(self):
        self.answering = False
        with self.assertRaises(ListlarkError) as raised:
            service_macos.install()
        self.assertEqual(raised.exception.as_dict(), {"code": "service_not_responding",
                                                      "params": {"log": str(paths.logs_dir() / "service.log")}})

    def test_it_asks_the_health_route_and_waits_for_the_first_start(self):
        asked = []
        self.replace(service_macos, "responds", lambda number, timeout=2: asked.append((number, timeout)) or True)
        service_macos.install()
        self.assertEqual(asked, [(PORT, 10)])

    def test_uninstall_keeps_the_data(self):
        service_macos.install()
        self.commands.clear()
        (paths.state_dir()).mkdir(parents=True, exist_ok=True)
        (paths.state_dir() / "offers.json").write_text("{}", "utf-8")
        service_macos.uninstall()
        self.assertEqual(self.commands, [["launchctl", "bootout", f"{self.domain}/local.listlark"],
                                         ["launchctl", "bootout", f"{self.domain}/local.listlark.schedule"]])
        self.assertFalse(self.plist_path.exists())
        self.assertFalse(service_macos.app_dir().exists())
        self.assertTrue(paths.config_file().exists())
        self.assertTrue((paths.state_dir() / "offers.json").exists())
        service_macos.uninstall()       # nothing left to remove: not an error

    def test_status(self):
        self.answers["print"] = (113, "Could not find service")
        self.assertEqual(service_macos.status(), {"installed": False, "loaded": False, "port": PORT,
                                                  "where": str(self.plist_path), "app": str(service_macos.app_dir())})
        self.assertEqual(self.commands, [["launchctl", "print", f"{self.domain}/local.listlark"]])
        service_macos.install()
        self.answers["print"] = (0, "")
        status = service_macos.status()
        self.assertEqual((status["installed"], status["loaded"]), (True, True))


class ProbeTest(DataDirCase):
    """The two questions the installer asks the port, against real sockets on free ports."""

    def setUp(self):
        super().setUp()
        quiet_log(self)

    def serving(self, server):
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(stop)
        return server.server_address[1]

    def free_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]

    def test_port_in_use(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.assertTrue(service_macos.port_in_use(listener.getsockname()[1]))
        self.assertFalse(service_macos.port_in_use(self.free_port()))

    def test_a_listlark_server_responds(self):
        port = self.serving(app.Server((app.HOST, 0), routes={}))
        self.assertTrue(service_macos.responds(port))
        self.assertEqual(service_macos.running_version(port), __version__)

    def test_another_program_on_the_port_is_not_listlark(self):
        class Other(BaseHTTPRequestHandler):
            body = b'{"ok": true, "app": "something else"}'

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(self.body)))
                self.end_headers()
                self.wfile.write(self.body)

            def log_message(self, *args):
                pass

        class NotJson(Other):
            body = b"<html>hello</html>"

        class List(Other):
            body = b'["listlark"]'

        for handler_class in (Other, NotJson, List):
            port = self.serving(HTTPServer(("127.0.0.1", 0), handler_class))
            self.assertFalse(service_macos.responds(port), handler_class.__name__)

    def test_nothing_on_the_port(self):
        self.assertFalse(service_macos.responds(self.free_port(), timeout=1))

    def test_it_never_goes_through_a_proxy(self):
        port = self.serving(app.Server((app.HOST, 0), routes={}))
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}):
            self.assertTrue(service_macos.responds(port))


class ServiceCommandTest(ServiceCase):
    def test_on_other_systems_it_explains_itself(self):
        with mock.patch.object(service, "here", return_value=None), \
                mock.patch.object(service_macos, "install") as install:
            for action in ("install", "uninstall", "status"):
                status, out, err = run_cli("service", action)
                self.assertEqual((status, out), (1, ""))
                self.assertIn("cannot start by itself on this system", err)
                self.assertIn("python3 -m listlark", err)
        install.assert_not_called()
        self.assertEqual(self.commands, [])
        self.assertFalse(self.plist_path.exists())

    def test_install(self):
        with mock.patch.object(service_macos, "available", return_value=True):
            status, out, err = run_cli("service", "install")
        self.assertEqual((status, err), (0, ""))
        self.assertIn(f"http://127.0.0.1:{PORT}", out)
        self.assertEqual([command[1] for command in self.commands], ["bootout", "bootstrap"])
        self.assertEqual(self.written()["Label"], "local.listlark")

    def test_install_for_another_data_folder(self):
        other = Path(tempfile.mkdtemp(prefix="listlark-other-"))
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        (other / "config.json").write_text(json.dumps({"server": {"port": PORT + 2}}), "utf-8")
        with mock.patch.object(service_macos, "available", return_value=True):
            status, out, err = run_cli("service", "install", "--data-dir", str(other))
        self.assertEqual(status, 0)
        written = self.written()
        self.assertEqual(written["EnvironmentVariables"], {"LISTLARK_DATA_DIR": str(other.resolve())})
        self.assertEqual(written["WorkingDirectory"], str(other.resolve() / "app"))
        self.assertEqual(written["Sockets"]["Listeners"]["SockServiceName"], str(PORT + 2))
        self.assertTrue((other / "app" / "listlark" / "__init__.py").is_file())

    def test_a_refused_automatic_sync_is_told_and_the_rest_works(self):
        def refusing(command, **options):
            answer = self.launchctl(command, **options)
            if command[1] == "bootstrap" and command[-1].endswith("schedule.plist"):
                answer.returncode, answer.stderr = 5, "Bootstrap failed: 5: Input/output error"
            return answer
        self.configure(server={"port": PORT}, schedule={"enabled": True})
        with mock.patch.object(service_macos, "available", return_value=True):
            with mock.patch.object(service_macos.subprocess, "run", refusing):
                status, out, err = run_cli("service", "install")
            self.assertEqual(status, 0)
            self.assertIn(f"http://127.0.0.1:{PORT}", out)
            self.assertIn("the automatic sync: Bootstrap failed: 5", err)
            self.assertEqual(run_cli("service", "install")[2], "", "this time it is accepted")

    def test_failures_are_put_into_words(self):
        cases = (
            (ListlarkError("service_bad_port"), "between 1 and 65535"),
            (ListlarkError("service_port_busy", port=PORT), f"port {PORT}"),
            (ListlarkError("service_rejected", detail="Bootstrap failed: 5"), "Bootstrap failed: 5"),
            (ListlarkError("service_not_responding", log="/tmp/x/service.log"), "/tmp/x/service.log"),
            (ListlarkError("something_new"), "something_new"),
        )
        for error, words in cases:
            with mock.patch.object(service_macos, "available", return_value=True), \
                    mock.patch.object(service_macos, "install", side_effect=error):
                status, out, err = run_cli("service", "install")
            self.assertEqual((status, out), (1, ""), error.code)
            self.assertIn(words, err)
            self.assertNotIn("Traceback", err)

    def test_uninstall(self):
        with mock.patch.object(service_macos, "available", return_value=True):
            run_cli("service", "install")
            status, out, err = run_cli("service", "uninstall")
        self.assertEqual((status, err), (0, ""))
        self.assertIn("removed", out)
        self.assertFalse(self.plist_path.exists())

    def test_status(self):
        with mock.patch.object(service_macos, "available", return_value=True):
            self.answers["print"] = (113, "")
            status, out, _ = run_cli("service", "status")
            self.assertEqual(status, 1)
            self.assertRegex(out, r"installed\s+no")
            self.assertRegex(out, r"loaded\s+no")
            run_cli("service", "install")
            self.answers["print"] = (0, "")
            status, out, _ = run_cli("service", "status")
        self.assertEqual(status, 0)
        self.assertRegex(out, r"installed\s+yes")
        self.assertRegex(out, r"loaded\s+yes")
        self.assertIn(f"http://127.0.0.1:{PORT}", out)
        self.assertIn(str(self.plist_path), out)


if __name__ == "__main__":
    unittest.main()
