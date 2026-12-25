"""Start Listlark when the user logs in, as a service of the user, on Linux with systemd.

    python3 -m listlark service install      install or update (run it again after changing the code)
    python3 -m listlark service uninstall    remove it; the data stays
    python3 -m listlark service status

It is a unit of the user's own (`~/.config/systemd/user/listlark.service`): nothing needs the administrator, and no
other account is touched. systemd starts Listlark again if it fails, and gives up when it keeps failing. See
`listlark.service_login` for what it runs.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import bundle, service_login, service_macos
from .errors import ListlarkError

UNIT = "listlark.service"
BOOTED_WITH_SYSTEMD = Path("/run/systemd/system")       # how systemd says to tell (sd_booted)
USUAL_PYTHONS = ("/usr/bin/python3", "/usr/local/bin/python3")


def available():
    return sys.platform.startswith("linux") and BOOTED_WITH_SYSTEMD.is_dir() and shutil.which("systemctl") is not None


def unit_file():
    config = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config) if config else Path.home() / ".config") / "systemd" / "user" / UNIT


def python3():
    """The Python that is running this, by the name that will still be there when the system changes it for a newer
    one ("python3", not "python3.12") if it has one. The one of a virtual environment is kept as it is: it is the one
    with the user's packages. If Listlark came with its own, that one."""
    own = bundle.python_of(service_macos.app_dir())
    if own:
        return own
    if sys.prefix == sys.base_prefix:
        for candidate in USUAL_PYTHONS:
            try:
                if os.path.samefile(candidate, sys.executable):
                    return candidate
            except OSError:
                continue
    return sys.executable


def quoted(argument):
    """`argument` as one word of a command of a unit: systemd reads quotes, backslashes, "%" and "$" in it."""
    for sign, written in (("\\", "\\\\"), ('"', '\\"'), ("\n", "\\n"), ("%", "%%"), ("$", "$$")):
        argument = argument.replace(sign, written)
    return f'"{argument}"'


def unit():
    """What systemd is told about the service."""
    return f"""[Unit]
Description=Listlark, a private organizer for your job search
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
ExecStart={quoted(python3())} {quoted(str(service_login.starter()))}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""


def _systemctl(*arguments):
    return subprocess.run(["systemctl", "--user", *arguments], capture_output=True, text=True)


def _must(*arguments):
    result = _systemctl(*arguments)
    if result.returncode != 0:
        raise ListlarkError("service_rejected", detail=(result.stderr or "").strip() or str(result.returncode))


def is_installed():
    return unit_file().exists()


def serves_this_folder():
    """Is the service installed, and for the data folder in use?"""
    try:
        return quoted(str(service_login.starter())) in unit_file().read_text("utf-8")
    except (OSError, ValueError):
        return False


def enable():
    """Have it start from the next login on, without touching the server that runs now."""
    service_login.prepare()
    register()


def disable():
    """The opposite of `enable`: what runs now goes on until the session ends."""
    _systemctl("disable", UNIT)
    unit_file().unlink(missing_ok=True)
    _systemctl("daemon-reload")


def stop():
    if is_installed():
        _systemctl("stop", UNIT)


def register():
    """Write the unit and have systemd start it at every login. Refused, nothing of it is left."""
    target = unit_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(unit(), "utf-8")
    try:
        _must("daemon-reload")
        _must("enable", UNIT)
    except ListlarkError:
        target.unlink(missing_ok=True)
        raise


def start():
    _systemctl("reset-failed", UNIT)        # installing it several times in a row is not a service that keeps failing
    _must("start", UNIT)


def install():
    """Install the service, or update it, and start it. Returns the port it listens on."""
    return service_login.install(sys.modules[__name__])


def uninstall():
    """Remove the service and the copy of the code. Settings and data are not touched."""
    if is_installed():
        _systemctl("disable", "--now", UNIT)
        unit_file().unlink(missing_ok=True)
        _systemctl("daemon-reload")
    service_login.remove_app()


def status():
    """{"installed", "loaded" (running now), "port", "where", "app"}."""
    return {"installed": is_installed(), "loaded": _systemctl("is-active", "--quiet", UNIT).returncode == 0,
            "port": service_macos.port(), "where": str(unit_file()), "app": str(service_macos.app_dir())}
