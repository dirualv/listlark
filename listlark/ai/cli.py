"""What the engines that are programs on this computer (`claude_cli`, `codex`) share, with their safety rules:

- the program is looked for in the places its installers use (a service does not have them in its PATH);
- it is started without a shell, with a list of arguments, never with anything of the user's in them: what is
  personal (the profile, an offer) goes in through its standard input or a private file;
- it runs in an empty folder of the data folder, with a clean environment: nothing of the user's own environment
  but the basics, and no API key (it would be charged apart, outside the user's plan);
- on Windows it gets no window of its own: Listlark may be running without one, and each question would open and
  close one in front of the user (`NO_WINDOW`);
- the files it is handed are readable by the user only (0600, in a folder only the user can enter), carry the
  number of the process that wrote them, and are removed as soon as the answer arrives; what a run cut short leaves
  behind is swept away (`sweep`).
"""

import getpass
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .. import config

# Where the programs of the system are. On Windows that is not the same everywhere: the PATH of this computer says it
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin" if os.name != "nt" else os.environ.get("PATH", "")
# What Windows tells every program, and only Windows: without some of it they cannot even open a connection
WINDOWS_BASICS = ("SystemRoot", "SystemDrive", "ComSpec", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP",
                  "TMP")
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def find(name, known_places):
    """The path of the program, or None if it is not installed."""
    files = (Path(f"{place}{ending}") for place in known_places for ending in ("", ".exe"))         # .exe: Windows
    return next((str(file) for file in files if file.exists()), None) or shutil.which(name)


def _user():
    try:
        return getpass.getuser()
    except (ImportError, KeyError, OSError):        # an account without a name (some containers)
        return ""


def _path(program):
    """The system's folders and, before them, the program's own folder and the one it really lives in: a program
    installed as a script needs its interpreter, which sits next to it (`#!/usr/bin/env node`)."""
    own = [os.path.dirname(os.path.abspath(program)), os.path.dirname(os.path.realpath(program))]
    return os.pathsep.join([*dict.fromkeys(own), SYSTEM_PATH])


def _locale():
    """The LANG a program is started with: the setting `scoring.locale`, else the one of this computer."""
    chosen = config.get("scoring.locale")
    return chosen if isinstance(chosen, str) and chosen.strip() else os.environ.get("LANG") or "en_US.UTF-8"


def environment(program, keep=()):
    """A clean environment for `program`: home, path, language, user and temporary folder, what Windows needs, and the
    variables of `keep` that are set (where a program keeps its own sign-in, for instance). Never an API key."""
    env = {"HOME": str(Path.home()), "PATH": _path(program), "LANG": _locale()}
    user = _user()
    if user:
        env.update(USER=user, LOGNAME=user)
    for name in ("TMPDIR", *WINDOWS_BASICS, *keep):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def private_file(folder, prefix, suffix, text):
    """Write `text` to a new file of `folder` that only the user can read; returns its path. Its name starts with
    `prefix`, the number of this process and a random part, so that a leftover can be told from a file in use."""
    handle, name = tempfile.mkstemp(prefix=f"{prefix}-{os.getpid()}-", suffix=suffix, dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
    except BaseException:
        remove(name)
        raise
    return name


def remove(*names):
    for name in names:
        try:
            os.unlink(name)
        except (OSError, TypeError):
            pass


def _gone(pid):
    """Is it certain that the process is no longer running? (Where that cannot be asked safely, it is not.)"""
    if os.name == "nt":
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def sweep(folder, prefix, max_seconds, idle):
    """Remove the files `private_file` left behind in `folder` (they may carry the profile). A file is a leftover
    when the process that wrote it is gone, when it is this process and it is asking nothing (`idle`), or when it
    is older than any question can last."""
    limit = time.time() - 2 * max_seconds
    try:
        leftovers = list(Path(folder).glob(f"{prefix}-*"))
    except OSError:
        return
    for leftover in leftovers:
        written_by = re.match(rf"{re.escape(prefix)}-(\d{{1,10}})-", leftover.name)
        pid = int(written_by.group(1)) if written_by else None
        try:
            if (pid == os.getpid() and idle) or (pid not in (None, os.getpid()) and _gone(pid)) \
                    or leftover.stat().st_mtime < limit:
                leftover.unlink()
        except OSError:
            pass
