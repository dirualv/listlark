"""The optional Python packages: `pypdf` reads a CV in PDF and `anthropic` reaches the AI with an API key.

The user installs them with the command that the page and `python3 -m listlark check` show. It puts them in a folder of
Listlark's own (`packages`, in the data folder) with the Python that is running it: many Pythons do not let anything be
installed into them (Homebrew's, Debian's), and the `python3` of a terminal may not be the one Listlark runs with. One
that this Python has already is just as good, and is looked for first.
"""

import importlib
import importlib.util
import os
import shlex
import subprocess
import sys
from pathlib import Path

from . import paths


def folder():
    return paths.data_dir() / "packages"


def use_folder():
    """Let the packages of the folder be imported from now on (even if they are installed later)."""
    if str(folder()) not in sys.path:
        sys.path.append(str(folder()))


def installed(name):
    """Is the package there? (Looked for, not imported.)"""
    importlib.invalidate_caches()           # it may have been installed a moment ago
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _python():
    """The Python that is running this, as it can be used in a terminal: in the background, Windows runs the one that
    never writes anything there (`listlark.service_windows`)."""
    running = Path(sys.executable)
    return str(running.with_name("python.exe")) if running.name.lower() == "pythonw.exe" else sys.executable


def install_command(name):
    """What to type in a terminal to install it."""
    words = [_python(), "-m", "pip", "install", "--upgrade", "--target", str(folder()), name]
    return subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)
