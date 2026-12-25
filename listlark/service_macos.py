"""Start Listlark on demand, as a background service of macOS.

Once installed, macOS (launchd) listens on the port and starts the server by itself when the page asks for it; the
server stops after some minutes without use and comes back with the next request, also after a restart of the
computer.

    python3 -m listlark service install      install or update (run it again after changing the code)
    python3 -m listlark service uninstall    remove it; the data stays
    python3 -m listlark service status

The code is copied into the data folder (`app/`) and runs from there: macOS does not let background services read
some folders of the user (Desktop, Documents, Downloads) without special permissions, wherever the code was put.

With the automatic sync switched on (`schedule` in the settings, see `listlark.schedule`), a second job,
`local.listlark.schedule`, runs `python3 -m listlark scheduled-sync` from the same copy of the code, with the same data
folder and port, at the chosen times (`StartCalendarInterval`: launchd runs a time missed while the computer slept
once it wakes). It is written, changed or removed whenever those settings change and by `service install`
(`update_schedule`), and removed by `service uninstall`. Only the service installed for this data folder is ever
looked at or changed (`installed_service`): the label is the same for every data folder of the user.

Failures are ListlarkError with the codes `service_bad_port`, `service_port_busy` (port), `service_rejected` (detail),
`service_not_responding` (log) and `schedule_rejected` (detail); the command line puts them into words.
"""

import contextlib
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import namedtuple
from pathlib import Path

from . import bundle, config, paths
from .errors import ListlarkError

LABEL = "local.listlark"
SCHEDULE_LABEL = "local.listlark.schedule"
HOST = "127.0.0.1"
LOG_NAME = "service.log"        # what the service writes outside the app's own log (a crash at start, mostly)
WEEKDAYS = (1, 2, 3, 4, 5)      # Monday to Friday, as launchd counts them (0 and 7: Sunday)

Service = namedtuple("Service", "python port")
_job_lock = threading.Lock()


def available():
    return sys.platform == "darwin"


def plist_file():
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def schedule_plist_file():
    """The job of the automatic sync, next to the service's."""
    return plist_file().with_name(f"{SCHEDULE_LABEL}.plist")


def is_installed():
    return plist_file().exists()


def app_dir():
    """Where the copy of the code that the service runs lives."""
    return paths.data_dir() / "app"


def domain():
    return f"gui/{os.getuid()}"


def port():
    """The port of the settings; ListlarkError `service_bad_port` if it is not one the server would start with."""
    number = config.get("server.port")
    if not config.is_port(number):
        raise ListlarkError("service_bad_port")
    return number


MINIMUM_PYTHON = (3, 11)
REMOVE_TRIES = 20               # looks, a quarter of a second apart, at a copy that cannot be removed yet


def _can_run_the_app(python):
    """Is this interpreter there, and new enough? It is asked: an old one would start, answer, and then read the
    dates of the offers wrongly."""
    question = f"import sys; print(sys.version_info[:2] >= {MINIMUM_PYTHON!r})"
    try:
        answer = subprocess.run([python, "-c", question], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return answer.returncode == 0 and answer.stdout.strip() == "True"


def python3():
    """The interpreter the service runs with: the first of the usual places with a Python that can run the app (a
    service does not see the PATH of a terminal, nor the folders macOS keeps from it), else the one running now. If
    Listlark came with its own, that one."""
    own = bundle.python_of(app_dir())
    if own:
        return own
    candidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", shutil.which("python3")]
    for candidate in dict.fromkeys(c for c in candidates if c):
        if Path(candidate).exists() and _can_run_the_app(candidate):
            return candidate
    return sys.executable


def port_in_use(number, timeout=1):
    """Is anything listening on the port?"""
    try:
        with socket.create_connection((HOST, number), timeout=timeout):
            return True
    except OSError:
        return False


def running_version(number, timeout=2):
    """The version of the Listlark server that answers on the port ("" if it does not say), or None if none does. Asking
    is also what makes macOS start the service."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))       # straight to this computer
    try:
        with opener.open(f"http://{HOST}:{number}/api/health", timeout=timeout) as answer:
            said = json.loads(answer.read(10_000)) if answer.status == 200 else {}
            return str(said.get("version") or "") if said.get("app") == "listlark" else None
    except (OSError, ValueError, AttributeError):
        return None


def responds(number, timeout=2):
    """Does a Listlark server answer on the port?"""
    return running_version(number, timeout) is not None


def stop(label=LABEL):
    """Take the service (or another of its jobs) out of launchd, which also stops what it runs."""
    subprocess.run(["launchctl", "bootout", f"{domain()}/{label}"], capture_output=True)
    time.sleep(0.5)


def copy_app():
    """Put a fresh copy of the code and of the page in the data folder (and of the Python that came with them, if one
    did), replacing the one before."""
    target = app_dir()
    if paths.package_dir().is_relative_to(target.resolve()):
        return target               # already running from that copy
    paths.ensure_private_dir(paths.data_dir())
    fresh = target.with_name(target.name + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", ".*")
    shutil.copytree(paths.package_dir(), fresh / "listlark", ignore=skip)
    shutil.copytree(paths.web_dir(), fresh / "web", ignore=skip)
    bundle.copy_into(fresh)
    remove_copy()
    os.replace(fresh, target)
    return target


def remove_copy():
    """Remove the copy of the code. Windows keeps the files of a program that is only just ending: it is given a
    moment."""
    for _ in range(REMOVE_TRIES):
        shutil.rmtree(app_dir(), ignore_errors=True)
        if not app_dir().exists():
            return
        time.sleep(0.25)


def plist(number):
    """What launchd is told about the service."""
    log_file = str(paths.logs_dir() / LOG_NAME)
    return {
        "Label": LABEL,
        "ProgramArguments": [python3(), "-m", "listlark", "run", "--launchd"],
        "WorkingDirectory": str(app_dir()),
        # The service uses the data folder it was installed from, wherever that is
        "EnvironmentVariables": {"LISTLARK_DATA_DIR": str(paths.data_dir())},
        # macOS listens on the port and starts the server when the first request arrives
        "Sockets": {"Listeners": {
            "SockNodeName": HOST,
            "SockServiceName": str(number),
            "SockType": "stream",
            "SockFamily": "IPv4",
        }},
        "StandardOutPath": log_file,
        "StandardErrorPath": log_file,
        "ProcessType": "Background",
    }


def _refused(detail):
    """The error of a service that could not be installed. Nothing of it is left behind: its file is what says that it
    is installed."""
    with contextlib.suppress(OSError):
        remove_schedule()
        plist_file().unlink(missing_ok=True)
    return ListlarkError("service_rejected", detail=detail)


def install():
    """Install the service, or update it, and the job of the automatic sync with it. Returns the port it listens
    on."""
    number = port()
    stop()
    if port_in_use(number):
        raise ListlarkError("service_port_busy", port=number)
    target = plist_file()
    try:
        copy_app()
        paths.ensure_private_dir(paths.logs_dir())
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as f:
            plistlib.dump(plist(number), f)
    except OSError as e:            # a folder that cannot be written, a full disk
        raise _refused(str(e)) from None
    result = subprocess.run(["launchctl", "bootstrap", domain(), str(target)], capture_output=True, text=True)
    if result.returncode != 0:
        raise _refused((result.stderr or "").strip() or str(result.returncode))
    # Before the first request starts the server, which would look at the job too
    from .schedule import job
    job.update()
    if not responds(number, timeout=10):
        raise ListlarkError("service_not_responding", log=str(paths.logs_dir() / LOG_NAME))
    return number


def enable():
    """Have macOS start Listlark from the next login on, without touching the server that runs now (which may be the
    one that is asked)."""
    number = port()
    try:
        copy_app()
        paths.ensure_private_dir(paths.logs_dir())
        plist_file().parent.mkdir(parents=True, exist_ok=True)
        with open(plist_file(), "wb") as f:
            plistlib.dump(plist(number), f)
    except OSError as e:
        raise _refused(str(e)) from None
    from .schedule import job
    job.update()


def still_loaded():
    """Does launchd still have the service of the data folder in use? (`disable` leaves it there until the session
    ends.)"""
    if not available():
        return False
    found = subprocess.run(["launchctl", "print", f"{domain()}/{LABEL}"], capture_output=True, text=True)
    return found.returncode == 0 and any(line.strip() == f"LISTLARK_DATA_DIR => {paths.data_dir()}"
                                         for line in (found.stdout or "").splitlines())


def disable():
    """The opposite of `enable`: what runs now goes on until the session ends."""
    remove_schedule()
    plist_file().unlink(missing_ok=True)


def uninstall():
    """Remove the service, the job of the automatic sync and the copy of the code. Settings and data are not
    touched."""
    stop()
    remove_schedule()
    plist_file().unlink(missing_ok=True)
    remove_copy()


# ---------- the job of the automatic sync ----------

def _read_plist(path):
    try:
        with open(path, "rb") as f:
            found = plistlib.load(f)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    return found if isinstance(found, dict) else None


def installed_service():
    """Service(python, port) of the service installed for the data folder in use, or None: on another system, without
    the service, or with the service of another data folder."""
    if not available():
        return None
    found = _read_plist(plist_file())
    if not found or found.get("Label") != LABEL:
        return None
    environment = found.get("EnvironmentVariables")
    if not isinstance(environment, dict) or environment.get("LISTLARK_DATA_DIR") != str(paths.data_dir()):
        return None
    arguments = found.get("ProgramArguments")
    listeners = (found.get("Sockets") or {}).get("Listeners") if isinstance(found.get("Sockets"), dict) else None
    try:
        number = int(listeners["SockServiceName"])
    except (TypeError, KeyError, ValueError):
        return None
    if not isinstance(arguments, list) or not arguments or not isinstance(arguments[0], str) \
            or not config.is_port(number):
        return None
    return Service(arguments[0], number)


def serves_this_folder():
    """Is the service installed, and for the data folder in use?"""
    return installed_service() is not None


def calendar(times, days):
    """The `StartCalendarInterval` of these times ("HH:MM") on these days ("every_day" or "weekdays")."""
    moments = [(int(t[:2]), int(t[3:])) for t in times]
    if days == "weekdays":
        return [{"Weekday": day, "Hour": hour, "Minute": minute} for day in WEEKDAYS for hour, minute in moments]
    return [{"Hour": hour, "Minute": minute} for hour, minute in moments]


def schedule_plist(python, number, data_dir, times, days):
    """What launchd is told about the job of the automatic sync: run `scheduled-sync` against the server on port
    `number`, from the copy of the code in `data_dir`, at those times."""
    data_dir = Path(data_dir)
    log_file = str(data_dir / "logs" / LOG_NAME)
    return {
        "Label": SCHEDULE_LABEL,
        "ProgramArguments": [python, "-m", "listlark", "scheduled-sync", "--port", str(number)],
        "WorkingDirectory": str(data_dir / "app"),
        "EnvironmentVariables": {"LISTLARK_DATA_DIR": str(data_dir)},
        "StartCalendarInterval": calendar(times, days),
        "StandardOutPath": log_file,
        "StandardErrorPath": log_file,
        "ProcessType": "Background",
    }


def remove_schedule():
    """Take the job of the automatic sync out of launchd and remove its file (nothing if there is none)."""
    stop(SCHEDULE_LABEL)
    schedule_plist_file().unlink(missing_ok=True)


def update_schedule(schedule):
    """Make the job of the automatic sync say what `schedule` says ({"enabled", "times", "days"}, as
    `listlark.schedule.settings.current` gives them), if the service is installed for this data folder.

    Returns "written", "removed", "unchanged" (it already says that: launchd is not asked anything) or "no_service".
    Raises ListlarkError `schedule_rejected` (detail) when launchd does not take the job; its file is then removed, so
    the next change tries again.
    """
    with _job_lock:
        service = installed_service()
        if not service:
            return "no_service"
        target = schedule_plist_file()
        if not schedule.get("enabled"):
            if not target.exists():
                return "unchanged"
            remove_schedule()
            return "removed"
        wanted = schedule_plist(service.python, service.port, paths.data_dir(), schedule["times"], schedule["days"])
        if _read_plist(target) == wanted:
            return "unchanged"
        if target.exists():
            stop(SCHEDULE_LABEL)
        paths.ensure_private_dir(paths.logs_dir())
        fresh = target.with_name(target.name + ".new")
        with open(fresh, "wb") as f:
            plistlib.dump(wanted, f)
        os.replace(fresh, target)
        result = subprocess.run(["launchctl", "bootstrap", domain(), str(target)], capture_output=True, text=True)
        if result.returncode != 0:
            target.unlink(missing_ok=True)
            raise ListlarkError("schedule_rejected", detail=(result.stderr or "").strip() or str(result.returncode))
        return "written"


def status():
    """{"installed", "loaded", "port", "where", "app"}, without waking the server up."""
    loaded = subprocess.run(["launchctl", "print", f"{domain()}/{LABEL}"], capture_output=True).returncode == 0
    return {"installed": is_installed(), "loaded": loaded, "port": port(), "where": str(plist_file()),
            "app": str(app_dir())}
