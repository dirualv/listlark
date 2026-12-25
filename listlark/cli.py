"""The command line.

    python3 -m listlark [run] [--port N] [--data-dir PATH] [--no-browser] [--launchd | --background]
                             [--offer-autostart]
    python3 -m listlark open
    python3 -m listlark service install|uninstall|status
    python3 -m listlark scheduled-sync [--port N] [--data-dir PATH]
    python3 -m listlark check
    python3 -m listlark paths
    python3 -m listlark --version

Without a command the server runs: it prints its address and opens the page in the browser (if Listlark is already
running on that port, it only opens the page). `open` is what the downloaded program does: it starts Listlark in the
background if it is not running, and shows its window (see `listlark.opening`). `check` says whether Listlark can run
here, and what to do if not.
`scheduled-sync` asks the server on that port (the one in the settings if none is given) to start the automatic
sync now, as the macOS job does at the chosen times (see `listlark.schedule.trigger`), and ends.
"""

import argparse
import logging
import os
import sys

from . import PYTHON, __version__, bundle, config, log, packages, paths
from .errors import ListlarkError

SERVICE_ACTIONS = ("install", "uninstall", "status")
RUN_ONLY = ("port", "no_browser", "launchd", "background", "offer_autostart")
WITH_PORT = ("run", "scheduled-sync")       # the commands that take --port

SERVICE_MESSAGES = {
    "service_port_busy": "Another program is using port {port} (did you start Listlark by hand?). "
                         "Stop it (Ctrl+C in its terminal window) and run this again.",
    "service_bad_port": "The port in the settings is not a number between 1 and 65535",
    "service_rejected": "The system has not accepted the service: {detail}",
    "service_not_responding": "The service is installed but does not answer. Look at the log: {log}",
    "service_store_python": "The Python of the Microsoft Store cannot make a program start by itself. Install the "
                            "one from https://www.python.org/downloads/windows/ and run this again.",
    "service_no_pythonw": "This Python came without pythonw.exe, which runs Listlark without a window. Install the "
                          "one from https://www.python.org/downloads/windows/ and run this again.",
    "schedule_rejected": "macOS has not accepted the job of the automatic sync: {detail}",
}

SCHEDULE_MESSAGES = {
    "no_data": "There is no data folder of Listlark there: nothing to do.",
    "no_answer": "Listlark does not answer at http://127.0.0.1:{port}: is it installed as a service, or running?",
    "forbidden": "Listlark refused to start the automatic sync: the key in its data folder is not the one sent. Is "
                 "this the data folder of the Listlark running on port {port}?",
    "schedule_disabled": "The automatic sync is switched off in the settings: nothing to do.",
    "schedule_already_running": "An automatic sync is already running.",
}


def _port(text):
    try:
        port = int(text)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("a port is a number between 1 and 65535")
    return port


def _add_options(parser, run, default, port=False):
    """The options of a command. In a sub-command `default` is SUPPRESS, so an option that is not given there does
    not erase the one given before the command."""
    parser.add_argument("--data-dir", metavar="PATH", default=default,
                        help="use this folder for settings and data instead of the usual one")
    if port:
        parser.add_argument("--port", type=_port, metavar="N", default=default,
                            help="the port Listlark listens on (default: the one in the settings)")
    if run:
        parser.add_argument("--port", type=_port, metavar="N", default=default,
                            help="port to listen on (default: the one in the settings)")
        parser.add_argument("--no-browser", action="store_true", default=default or False,
                            help="do not open the page in the browser")
        parser.add_argument("--launchd", action="store_true", default=default or False,
                            help="started by macOS on demand: use its socket and stop after a while without use")
        parser.add_argument("--background", action="store_true", default=default or False,
                            help="started by the system when the user logs in: no browser, and nothing but the log")
        parser.add_argument("--offer-autostart", action="store_true", default=default or False,
                            help="in a terminal: ask once whether Listlark should start by itself (the launchers do)")


def build_parser():
    parser = argparse.ArgumentParser(prog="listlark", description="Listlark: a private, local organizer for your "
                                     "job search. Without a command, the server runs.")
    parser.add_argument("--version", action="version", version=f"listlark {__version__}")
    _add_options(parser, run=True, default=None)
    commands = parser.add_subparsers(dest="command", metavar="{run,open,service,scheduled-sync,check,paths}")
    _add_options(commands.add_parser("run", help="run the server (the default)"), run=True, default=argparse.SUPPRESS)
    _add_options(commands.add_parser("open", help="start it in the background if it is not running, and show its "
                                     "window"), run=False, default=argparse.SUPPRESS)
    service = commands.add_parser("service", help="have Listlark start by itself, without a window")
    service.add_argument("action", choices=SERVICE_ACTIONS)
    _add_options(service, run=False, default=argparse.SUPPRESS)
    _add_options(commands.add_parser("scheduled-sync", help="ask the running Listlark to start the automatic sync now "
                                     "(what the macOS job runs)"), run=False, default=argparse.SUPPRESS, port=True)
    _add_options(commands.add_parser("check", help="say whether Listlark can run here, and what to do if not"),
                 run=False, default=argparse.SUPPRESS)
    _add_options(commands.add_parser("paths", help="show where settings, data and logs are"), run=False,
                 default=argparse.SUPPRESS)
    return parser


def parse(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.command = args.command or "run"
    if args.command != "run" and any(getattr(args, name) for name in RUN_ONLY
                                     if name != "port" or args.command not in WITH_PORT):
        parser.error("--port, --no-browser, --launchd, --background and --offer-autostart are options of 'run' (and "
                     "--port of 'scheduled-sync')")
    return args


def _show_paths():
    for label, path in (("data folder", paths.data_dir()), ("settings", paths.config_file()),
                        ("secrets", paths.secrets_file()), ("state", paths.state_dir()), ("files", paths.files_dir()),
                        ("extensions", paths.extensions_dir()), ("backups", paths.backups_dir()),
                        ("logs", paths.logs_dir()), ("web page", paths.web_dir()), ("code", paths.package_dir())):
        print(f"{label:<12} {path}")
    return 0


def _log_to_file_only():
    """Without a terminal (launchd, or in the background) everything written to it ends up in a file that never
    shrinks: once the app's own log (which has a size limit) is being written, stop repeating every line there."""
    root = logging.getLogger("listlark")
    if any(isinstance(h, logging.FileHandler) for h in root.handlers):
        for h in [h for h in root.handlers if not isinstance(h, logging.FileHandler)]:
            root.removeHandler(h)


def _keep_data_private(create):
    """Only the user can enter the data folder, whoever made it and however (a `mkdir` by hand leaves it open to
    the other accounts of the computer). It is not created just to say where it would be."""
    folder = paths.data_dir()
    try:
        if create or folder.is_dir():
            paths.ensure_private_dir(folder)
    except OSError:
        pass                    # it will be said by whatever needs the folder next


# macOS and the BSDs; Debian, Ubuntu and Arch; Fedora and Red Hat; openSUSE
SYSTEM_CERTIFICATES = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                       "/etc/ssl/ca-bundle.pem")


def _find_certificates():
    """The Python of python.org's installer for macOS has no root certificates until a step of its own is run by hand,
    and without them no job site can be reached; and the Python that comes with Listlark looks for them in one place,
    which is not where every Linux keeps them: the ones of the system are used then."""
    import ssl      # only now: most commands do not need it

    known = ssl.get_default_verify_paths()
    if known.cafile or (known.capath and not bundle.runtime()):
        return
    found = next(filter(os.path.isfile, SYSTEM_CERTIFICATES), None)
    if found:
        os.environ.setdefault(known.openssl_cafile_env, found)


def _plain_output():
    """A folder name can hold characters the terminal (or the file the output is sent to) cannot show: they are
    written as \\x.. instead of ending the command with an error."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (OSError, ValueError):
                pass


AUTOSTART_QUESTION = ("Listlark can start by itself whenever you open its page, without this window. "
                      "Do you want that? [y/N] ")
AT_LOGIN_QUESTION = ("Listlark can start by itself when you log in to this computer, without this window. "
                     "Do you want that? [y/N] ")


def _on_demand(system):
    """Does this system start Listlark when its page is asked for (macOS), and not when the user logs in?"""
    from . import service_macos

    return system is service_macos


def _offer_autostart(args):
    """The launchers ask once, in their terminal window, whether Listlark should start by itself from now on (the
    background service). Returns the exit status if the service now runs it, or None to run it here."""
    from . import service

    system = service.here()
    if args.launchd or args.background or args.port is not None or system is None or not sys.stdin.isatty() \
            or config.get("setup.autostart_offered") is True or system.is_installed():
        return None
    try:
        answer = input(AUTOSTART_QUESTION if _on_demand(system) else AT_LOGIN_QUESTION)
    except (EOFError, KeyboardInterrupt):
        print()
        answer = ""
    try:
        config.update({"setup": {"autostart_offered": True}})
    except ListlarkError:
        return None                 # settings that cannot be read: said when the page opens
    if answer.strip().lower() not in ("y", "yes", "s", "si", "sí"):
        print("Fine: Listlark runs while this window is open. To change it later: "
              f"{PYTHON} -m listlark service install")
        return None
    try:
        number = system.install()
    except ListlarkError as e:
        print(SERVICE_MESSAGES.get(e.code, e.code).format(**e.params), file=sys.stderr)
        config.update({"setup": {"autostart_offered": False}})     # the next start asks again: it may be put right
        return None
    address = f"http://127.0.0.1:{number}"
    print(f"Done: Listlark starts by itself at {address}. You can close this window.")
    if not args.no_browser:
        import webbrowser
        webbrowser.open(address)
    return 0


def _run(args):
    if args.offer_autostart:
        status = _offer_autostart(args)
        if status is not None:
            return status
    log.setup(to_file=True)
    if args.launchd or args.background:
        _log_to_file_only()
    from .ai import claude_cli, codex
    from .server import app         # only now: the other commands do not need the server

    claude_cli.sweep()              # what a run that was cut short left in the work folders
    codex.sweep()

    return app.serve(port=args.port, launchd=args.launchd, background=args.background,
                     open_browser=not (args.no_browser or args.launchd or args.background))


def _tell_refused_job():
    """Listlark is installed, but macOS may have refused the job of the automatic sync that goes with it."""
    from .schedule import state

    refused = state.read()["job_error"]
    if refused:
        print(SERVICE_MESSAGES[refused["code"]].format(**refused["params"]), file=sys.stderr)


def _service(action):
    from . import service

    system = service.here()
    if system is None:
        print("Listlark cannot start by itself on this system (on Linux, that takes systemd). Start it with: "
              f"{PYTHON} -m listlark", file=sys.stderr)
        return 1
    try:
        if action == "install":
            port = system.install()
            address = f"http://127.0.0.1:{port}"
            if _on_demand(system):
                print(f"Installed: Listlark starts by itself when you open {address}")
                _tell_refused_job()
            else:
                print(f"Installed: Listlark starts by itself when you log in. It is now at {address}")
        elif action == "uninstall":
            system.uninstall()
            print("Service removed. Your settings and data are still in place.")
        else:
            state = system.status()
            print(f"installed    {'yes' if state['installed'] else 'no'}  ({state['where']})")
            print(f"loaded       {'yes' if state['loaded'] else 'no'}")
            print(f"address      http://127.0.0.1:{state['port']}")
            print(f"code         {state['app']}")
            return 0 if state["installed"] and state["loaded"] else 1
    except ListlarkError as e:
        print(SERVICE_MESSAGES.get(e.code, e.code).format(**e.params), file=sys.stderr)
        return 1
    return 0


def _scheduled_sync(port):
    """Ask the server for the automatic sync, as the macOS job does. 0 if it started."""
    from .schedule import trigger

    if not paths.data_dir().is_dir():           # nothing is created just to ask: no Listlark uses that folder
        print(SCHEDULE_MESSAGES["no_data"], file=sys.stderr)
        return 1
    if port is None:
        port = config.get("server.port")
        if not config.is_port(port):
            print("The port in the settings is not a number between 1 and 65535", file=sys.stderr)
            return 1
    status, answer = trigger.ask(port)
    if status == 202:
        print("Automatic sync started")
        return 0
    error = answer.get("error") if isinstance(answer.get("error"), dict) else {}
    code = "no_answer" if status is None else error.get("code") or f"status {status}"
    said = SCHEDULE_MESSAGES.get(code, "Listlark did not start the automatic sync: {code}").format(port=port, code=code)
    if code in ("schedule_disabled", "schedule_already_running"):     # nothing went wrong: there is nothing to do
        print(said)
        return 0
    print(said, file=sys.stderr)
    return 1


def main(argv=None):
    """Run the command line. Returns the exit status."""
    _plain_output()
    args = parse(argv)
    if args.data_dir:
        paths.set_data_dir(args.data_dir)
        config.reset_cache()
    if args.command in ("run", "check"):
        _find_certificates()
        packages.use_folder()
    if args.command == "check":         # it only looks: not even the folder's permissions are touched
        from . import check
        return check.run()
    _keep_data_private(create=args.command in ("run", "open"))
    if args.command == "open":
        from . import opening
        return opening.run()
    if args.command == "paths":
        return _show_paths()
    if args.command == "service":
        return _service(args.action)
    if args.command == "scheduled-sync":
        return _scheduled_sync(args.port)
    return _run(args)
