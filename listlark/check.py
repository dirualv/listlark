"""`python3 -m listlark check`: can Listlark run here? Plain words, and what to do about each thing that is missing.

Each check gives (state, what was found, what to do): state "ok", "missing" (Listlark cannot start without it: the
command ends with status 1) or "optional" (only some features need it). Nothing is changed: the data folder is not
created, no setting is written, and a background service that is installed is not woken up to ask whether it
answers.
"""

import os
import platform
import plistlib
import ssl
import sys
from pathlib import Path

from . import PYTHON, config, packages, paths

OK, MISSING, OPTIONAL = "ok", "missing", "optional"
MINIMUM = (3, 11)
PYTHON_DOWNLOAD = "https://www.python.org/downloads/"


def _shown(path):
    """A path with "~" for the home folder."""
    try:
        return str(Path("~") / Path(path).relative_to(Path.home()))
    except (ValueError, RuntimeError, OSError):
        return str(path)


def python():
    found = ".".join(str(n) for n in sys.version_info[:3])
    if sys.version_info[:2] >= MINIMUM:
        return OK, f"Python {found}", ""
    return MISSING, f"Python {found} is too old", f"install Python 3.11 or newer from {PYTHON_DOWNLOAD}"


def certificates():
    if ssl.create_default_context().cert_store_stats()["x509_ca"] or ssl.get_default_verify_paths().capath:
        return OK, "Secure connections can be made", ""
    return MISSING, "This Python has no root certificates: no job site can be reached", \
        "on a Mac, open 'Install Certificates.command' in the Python folder of Applications; elsewhere, install the " \
        "ca-certificates package of the system"


def _port():
    port = config.get("server.port")
    return port if config.is_port(port) else None


def _service_port():
    """The port of the background service that is installed (macOS), or None. Read from its file: asking the port
    would start it."""
    from . import service_macos

    try:
        with service_macos.plist_file().open("rb") as f:
            return int(plistlib.load(f)["Sockets"]["Listeners"]["SockServiceName"])
    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException):
        return None


def port():
    from . import service, service_macos

    number = _port()
    if number is None:
        return MISSING, "The port in the settings is not a number between 1 and 65535", \
            f"fix server.port in {_shown(paths.config_file())}"
    address = f"http://127.0.0.1:{number}"
    if service_macos.available() and _service_port() == number:
        return OK, f"Listlark starts by itself at {address} (background service)", ""
    if not service_macos.port_in_use(number):
        return OK, f"Port {number} is free", ""
    if service_macos.responds(number):
        system = service.here()
        if system not in (None, service_macos) and system.is_installed():
            return OK, f"Listlark starts by itself when you log in, and is running at {address}", ""
        return OK, f"Listlark is already running at {address}", ""
    return MISSING, f"Another program is using port {number}", \
        f"close it, or start Listlark on another port: {PYTHON} -m listlark --port 8766"


def data_folder():
    folder = paths.data_dir()
    shown = _shown(folder)
    if folder.exists():
        if folder.is_dir() and os.access(folder, os.W_OK | os.X_OK):
            return OK, f"Data folder: {shown}", ""
        return MISSING, f"The data folder cannot be written: {shown}", \
            "check that it is a folder and that your account can write in it, or choose another with --data-dir"
    parent = next((p for p in folder.parents if p.exists()), None)
    if parent is not None and parent.is_dir() and os.access(parent, os.W_OK | os.X_OK):
        return OK, f"Data folder: {shown} (made the first time Listlark starts)", ""
    return MISSING, f"The data folder cannot be made: {shown}", "choose another one with --data-dir"


def settings():
    problem = config.problem()
    if problem:
        return MISSING, f"The settings file {problem['file']} cannot be read", \
            f"fix it or move it away (it is in {_shown(paths.data_dir())})"
    return OK, "Settings can be read", ""


def page():
    if (paths.web_dir() / "index.html").is_file():
        return OK, "The page is in place", ""
    return MISSING, f"The page is not in {_shown(paths.web_dir())}", \
        "download Listlark again: the web folder must be next to the listlark folder"


def claude_code():
    from .ai import claude_cli

    if claude_cli.binary():
        return OK, "Claude Code is installed (the AI can use it)", ""
    return OPTIONAL, "Claude Code is not installed", "only needed to use the AI with a Claude subscription"


def codex():
    from .ai import codex as engine

    if engine.binary():
        return OK, "Codex is installed (the AI can use it)", ""
    return OPTIONAL, "Codex is not installed", "only needed to use the AI with a ChatGPT subscription"


def _package(name, words):
    if packages.installed(name):
        return OK, f"{words}: {name} is installed", ""
    return OPTIONAL, f"{words}: {name} is not installed", f"only needed for that: {packages.install_command(name)}"


def pdf_reader():
    from .profile import curriculum

    return _package(curriculum.PDF_PACKAGE, "Reading a CV in PDF")


def anthropic_package():
    from .ai import anthropic_api

    return _package(anthropic_api.PACKAGE, "Using the AI with an Anthropic API key")


CHECKS = (python, certificates, port, data_folder, settings, page, claude_code, codex, pdf_reader, anthropic_package)
MARKS = {OK: "ok", MISSING: "MISSING", OPTIONAL: "--"}


def run(out=None):
    """Print every check. Returns the exit status: 0, or 1 if anything Listlark needs is missing."""
    out = out or sys.stdout
    print(f"Listlark on {platform.system() or 'this system'} with {sys.executable}", file=out)
    failed = False
    for check in CHECKS:
        try:
            state, found, todo = check()
        except Exception as e:       # noqa: BLE001 — a check that breaks is said, and the others still run
            what = getattr(check, "__name__", "something").replace("_", " ")
            state, found, todo = OPTIONAL, f"{what} could not be checked", type(e).__name__
        failed = failed or state == MISSING
        print(f"  {MARKS[state]:<8}{found}", file=out)
        if todo:
            print(f"  {'':<8}-> {todo}", file=out)
    print("Listlark needs what is MISSING to start." if failed else
          f"Everything Listlark needs is here. Start it with: {PYTHON} -m listlark", file=out)
    return 1 if failed else 0
