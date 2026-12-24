"""What Linux and Windows share: Listlark starts when the user logs in, and goes on running in the background.

(macOS can do better: it starts Listlark when its page is asked for. See `listlark.service_macos`, from which the copy
of the code and the questions to the port are taken.)

What the system starts is one small file, `listlark_background.py`, written next to the copy of the code in the data
folder (`app/`). It works out everything from its own place, so the system only has to be told two paths: a Python
and that file. It sends what would go to a terminal to `logs/service.log`, started anew each time (it only ever
holds what the app's own log cannot: a failure at the very start), and runs `listlark run --background`.

A server that runs this way keeps the times of the automatic sync with its own clock (`listlark.schedule.runner`),
and leaves its port in `work/background.port`, so it can be asked to stop even after the port in the settings has
been changed.

Failures are ListlarkError with the codes of `listlark.service_macos`: `service_bad_port`, `service_port_busy` (port),
`service_rejected` (detail) and `service_not_responding` (log).
"""

import shutil
import time

from . import config, jsonstore, paths, service_macos
from .errors import ListlarkError

STARTER = "listlark_background.py"
STARTER_TEXT = '''"""Starts Listlark in the background. Written by `service install`: see listlark/service_login.py."""

import os
import sys

app = os.path.dirname(os.path.abspath(__file__))
data = os.path.dirname(app)
logs = os.path.join(data, "logs")
os.makedirs(logs, mode=0o700, exist_ok=True)
# Without a terminal there may be nowhere to write to at all (pythonw.exe)
sys.stdout = sys.stderr = open(os.path.join(logs, "service.log"), "w", encoding="utf-8", errors="backslashreplace",
                               buffering=1)
if app not in sys.path:
    sys.path.insert(0, app)

from listlark.__main__ import end
from listlark.cli import main

end(main(["run", "--background", "--data-dir", data]))
'''
PAUSE = 0.25            # seconds between looks at the port
UNTIL_FREE = 5          # seconds a server that was told to stop is given
UNTIL_ANSWER = 20       # and one that was told to start

_background = False


# ---------- the server that runs in the background ----------

def port_file():
    return paths.data_dir() / "work" / "background.port"


def started(port):
    """This server was started by the system when the user logged in, and listens on `port`."""
    global _background
    _background = True
    try:
        jsonstore.write_text(port_file(), str(port))
    except OSError:
        pass                    # only needed to stop it after the port in the settings has changed


def ended():
    global _background
    _background = False
    port_file().unlink(missing_ok=True)


def in_background():
    """Is this server the one the system starts by itself?"""
    return _background


def running_port():
    """The port the background server said it listens on, or None. (It may be gone: a computer that is switched off
    leaves the file behind.)"""
    try:
        number = int(port_file().read_text("ascii"))
    except (OSError, ValueError):
        return None
    return number if config.is_port(number) else None


# ---------- installing it ----------

def starter():
    return service_macos.app_dir() / STARTER


def _until(happens, seconds):
    """Look until `happens()` is true, for some seconds. Returns whether it was."""
    end = time.monotonic() + seconds            # a look takes its time too: Windows needs two seconds to say no
    while not happens():
        if time.monotonic() >= end:
            return False
        time.sleep(PAUSE)
    return True


def install(system):
    """Install the service, or update it, and start it now. `system` has `stop()`, `register()` and `start()`.
    Returns the port it listens on."""
    number = service_macos.port()
    system.stop()
    if not _until(lambda: not service_macos.port_in_use(number), UNTIL_FREE):
        raise ListlarkError("service_port_busy", port=number)
    try:
        service_macos.copy_app()
        starter().write_text(STARTER_TEXT, "utf-8")
        paths.ensure_private_dir(paths.logs_dir())
        system.register()
        system.start()
    except OSError as e:
        raise ListlarkError("service_rejected", detail=f"{type(e).__name__}: {e.strerror or e}") from None
    if not _until(lambda: service_macos.responds(number), UNTIL_ANSWER):
        raise ListlarkError("service_not_responding", log=str(paths.logs_dir() / service_macos.LOG_NAME))
    return number


def remove_app():
    """The copy of the code. Settings and data are not touched."""
    shutil.rmtree(service_macos.app_dir(), ignore_errors=True)
    port_file().unlink(missing_ok=True)
