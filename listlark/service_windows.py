"""Start Listlark when the user logs in to Windows, without a window.

    py -m listlark service install      install or update (run it again after changing the code)
    py -m listlark service uninstall    remove it; the data stays
    py -m listlark service status

It is an entry of the programs that start with the user's session (`HKEY_CURRENT_USER\\...\\Run`): it needs no
administrator, touches no other account, and shows in Task Manager › Startup apps, where the user can switch it off.
It runs `pythonw.exe`, the Python without a window that comes next to `python.exe`. See `listlark.service_login` for
what it runs.

Windows has no way to tell a program without a window to end by itself, so the server is asked over HTTP
(`POST /api/v1/service/stop`), with the key only the user can read (`listlark.schedule.trigger`).

Besides the failures of `listlark.service_login`: `service_store_python`, with the Python of the Microsoft Store (what
it writes to the registry only it can see, so Windows would never start anything), and `service_no_pythonw`.
"""

import os
import subprocess
import sys
from pathlib import Path

from . import paths, service_login, service_macos
from .errors import ListlarkError

try:
    import winreg
except ImportError:             # any other system
    winreg = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "Listlark"
MAX_COMMAND = 260               # what Windows takes in an entry of that key
# On its own: not in the console of the window that installs it, which can then be closed
ON_ITS_OWN = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def available():
    return os.name == "nt" and winreg is not None


def pythonw():
    """The Python without a window that goes with the one running this."""
    if "\\windowsapps\\" in f"{sys.base_prefix}\\{sys.executable}".lower():
        raise ListlarkError("service_store_python")
    found = Path(sys.executable).with_name("pythonw.exe")
    if not found.is_file():
        raise ListlarkError("service_no_pythonw")
    return str(found)


def _entry():
    """The command Windows runs at login for Listlark, or None."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, NAME)[0]
    except OSError:
        return None


def is_installed():
    return _entry() is not None


def stop():
    """Ask the server in the background to end. One started by hand, or that uses another data folder, does not."""
    from .schedule import trigger

    ports = [service_login.running_port()]
    try:
        ports.append(service_macos.port())
    except ListlarkError:                        # the one in the settings is not a port: nothing listens there
        pass
    for number in dict.fromkeys(filter(None, ports)):
        # The key only goes to a Listlark: another program may have the port by now
        if service_macos.responds(number):
            trigger.ask(number, route=trigger.STOP_ROUTE, timeout=10, attempts=1)


def register():
    command = f'"{pythonw()}" "{service_login.starter()}"'
    if len(command) > MAX_COMMAND:
        raise ListlarkError("service_rejected", detail=f"the folder names are too long ({len(command)} characters, and "
                                                      f"Windows takes {MAX_COMMAND})")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command)


def start():
    subprocess.Popen([pythonw(), str(service_login.starter())], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, cwd=str(paths.data_dir()), creationflags=ON_ITS_OWN)


def install():
    """Install the service, or update it, and start it. Returns the port it listens on."""
    pythonw()                   # said before anything is stopped or copied
    return service_login.install(sys.modules[__name__])


def uninstall():
    """Remove the entry and the copy of the code. Settings and data are not touched."""
    stop()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, NAME)
    except FileNotFoundError:
        pass
    service_login.remove_app()


def status():
    """{"installed", "loaded" (running now), "port", "where", "app"}."""
    number = service_macos.port()
    return {"installed": is_installed(), "loaded": service_macos.responds(number), "port": number,
            "where": f"HKEY_CURRENT_USER\\{RUN_KEY}\\{NAME}", "app": str(service_macos.app_dir())}
