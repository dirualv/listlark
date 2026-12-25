"""Listlark as a program that is downloaded: it brings its own Python, so nothing has to be installed first.

`packaging/build.py` makes it, and leaves a mark (`listlark-python.txt`) in the folder of that Python. Whatever runs
with it is the downloaded program, or the copy of it in the data folder: the code is copied there to run in the
background (`app/`, see `listlark.service_macos.copy_app`), and its Python goes along (`app/python`), as the program
itself may be opened from a disk image, moved or thrown away while Listlark runs.
"""

import os
import shutil
import sys
from pathlib import Path

MARK = "listlark-python.txt"
FOLDER = "python"               # its name in the copy


def runtime():
    """The folder of the Python that came with Listlark, if that is the one running this; else None."""
    folder = Path(sys.base_prefix)
    return folder if (folder / MARK).is_file() else None


def python_in(folder, window=True):
    """The interpreter of the Python in `folder`. `window`: on Windows, the one that opens a console."""
    folder = Path(folder)
    if os.name == "nt":
        return folder / ("python.exe" if window else "pythonw.exe")
    return folder / "bin" / "python3"


def copy_into(app):
    """Put the Python that came with Listlark next to the copy of the code; nothing if it runs with another one."""
    found = runtime()
    if found:
        shutil.copytree(found, Path(app) / FOLDER, symlinks=True)


def python_of(app, window=True):
    """The interpreter that runs the copy of the code in `app`: its own if Listlark came with one, else None."""
    return str(python_in(Path(app) / FOLDER, window)) if runtime() else None
