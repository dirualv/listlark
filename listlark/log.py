"""One log for the whole app: dated lines, a size limit, and no paths that tell whose computer this is.

    from listlark import log
    logger = log.get("sources.boards")
    logger.warning("Could not read %s boards", count)

By default a line says what happened and where (a site, a count), not which posting: full addresses of job offers
are only written at DEBUG level.

Paths are written without what is personal in them (`private`): the home folder is "~" (the user name is part of
every path under it), the folder the app runs from is "<app>" and the data folder is "<data>" (their names and
places say what the user does and where it is kept). The same is done to the text of an unexpected error before it
is shown or stored: a log excerpt or a screenshot of an error is what ends up in a bug report.
"""

import functools
import logging
import logging.handlers
import os
import re
import sys
from pathlib import Path

from . import paths

_ROOT = "listlark"
_ready = False
# Windows writes the same folder as C:\Users\… and c:\users\…; on a Mac, too, upper and lower case name one folder
_IGNORE_CASE = os.name == "nt" or sys.platform == "darwin"
# A folder is only a folder where its path ends or goes on with a separator: "/data" is not part of "/database", nor
# of "example.com/data". (A full stop counts as an end only at the end of a sentence.)
_BEFORE, _AFTER = r"(?<!\w)", r"""(?=$|[/\\"'\s:;,)\]>}|&?#]|\.(?:\s|$))"""


def _spellings(*folders):
    """The ways a path to one of these folders may be written: as it is, with doubled backslashes (how Windows paths
    look inside an error message) and with forward slashes. Nothing for what is not a folder worth hiding (no folder
    at all, or the root of a disk)."""
    spellings = set()
    for folder in folders:
        if folder and folder.strip("/\\") and not re.fullmatch(r"[A-Za-z]:[/\\]*", folder):
            spellings.update((folder, folder.replace("\\", "\\\\"), folder.replace("\\", "/")))
    return spellings


@functools.lru_cache(8)
def _private_pattern(folders, ignore_case):
    """`folders`: ((folder, as the system really names it, the word written in its place), …), the first ones first.
    Returns (what matches any of them, the longest one first; {spelling: word}), or None."""
    words = {}
    for folder, resolved, word in folders:
        for spelling in _spellings(folder, resolved):
            words.setdefault(spelling.lower() if ignore_case else spelling, word)
    if not words:
        return None
    longest_first = sorted(words, key=len, reverse=True)
    pattern = _BEFORE + "(?:" + "|".join(map(re.escape, longest_first)) + ")" + _AFTER
    return re.compile(pattern, re.I if ignore_case else 0), words


@functools.lru_cache(8)
def _resolved(home):
    try:
        return str(Path(home).resolve())
    except (RuntimeError, OSError):
        return ""


def private(text):
    """`text` with "<app>" for the folder the app runs from, "<data>" for the data folder and "~" for the home
    folder, however their paths are written."""
    text = str(text)
    folders = []
    try:
        folders.append((str(paths.package_dir().parent), "<app>"))
        # also as it was written to start the app (through a link, for instance): tracebacks name files that way
        folders.append((os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "<app>"))
        folders.append((str(paths.data_dir()), "<data>"))
    except (RuntimeError, OSError):
        pass
    try:
        folders.append((str(Path.home()), "~"))
    except (RuntimeError, OSError):         # no home folder at all
        pass
    found = _private_pattern(tuple((folder, _resolved(folder), word) for folder, word in folders), _IGNORE_CASE)
    if not found:
        return text
    pattern, words = found
    return pattern.sub(lambda m: words[m.group(0).lower() if _IGNORE_CASE else m.group(0)], text)


class _PrivateFile(logging.handlers.RotatingFileHandler):
    """The log file, readable by the user only: also the new one that is started when the last one is full."""

    def _open(self):
        stream = super()._open()
        try:
            os.chmod(self.baseFilename, 0o600)
        except OSError:
            pass
        return stream


class _Formatter(logging.Formatter):
    """Nothing personal in the paths of a line or of a traceback (see `private`)."""

    def format(self, record):
        return private(super().format(record))


def setup(to_file=True):
    """Send the log to the terminal and, unless `to_file` is False, to logs/listlark.log in the data folder."""
    global _ready
    root = logging.getLogger(_ROOT)
    root.setLevel(logging.INFO)
    root.propagate = False
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    formatter = _Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(formatter)
    root.addHandler(stream)
    if to_file:
        try:
            paths.ensure_private_dir(paths.data_dir())
            folder = paths.ensure_private_dir(paths.logs_dir())
            file = _PrivateFile(folder / "listlark.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            file.setFormatter(formatter)
            root.addHandler(file)
        except OSError:
            root.warning("The log file cannot be written; logging to the terminal only")
    _ready = True


def get(name=""):
    if not _ready:
        setup(to_file=False)
    return logging.getLogger(f"{_ROOT}.{name}" if name else _ROOT)
