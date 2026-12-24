"""Small JSON files, written safely.

A file is always replaced in one step, and only after its new content has reached the disk, so neither a crash nor a
power cut leaves it empty or half written. It is created readable by the user only, in folders that only the user can
enter. `update` holds a lock per file while it reads, changes and writes, so two threads cannot lose each other's
changes.

A file that is there and cannot be read is never taken for one that is not: whoever did would go on with nothing and
write over all it holds.
"""

import json
import os
import threading
import time
from pathlib import Path

from . import paths
from .errors import ListlarkError

# Windows refuses to read or to replace a file while another program (an antivirus, an indexer) or another thread has
# it open. That lasts an instant: it is tried again after each of these pauses, in seconds.
PAUSES = (0.02, 0.05, 0.1, 0.2)

_locks = {}
_locks_guard = threading.Lock()


def lock_for(path):
    key = str(Path(path))
    with _locks_guard:
        return _locks.setdefault(key, threading.RLock())


def read_bytes(path):
    """What the file `path` holds, or None if there is none. Raises ListlarkError `file_unreadable` (file) for one that
    is there and cannot be read (it belongs to another account, say), once it has been tried for a moment."""
    path = Path(path)
    for pause in (*PAUSES, None):
        try:
            return path.read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            if pause is None:
                raise ListlarkError("file_unreadable", file=path.name) from None
            time.sleep(pause)


def read(path, default=None):
    """The content of `path`, or `default` if there is no such file or it is not valid JSON. Raises what `read_bytes`
    does."""
    data = read_bytes(path)
    try:
        return default if data is None else json.loads(data)
    except ValueError:
        return default


def _discard(tmp):
    try:
        os.unlink(tmp)
    except OSError:
        pass


def replace(tmp, path):
    """Put the file `tmp` in the place of `path`, in one step. If the system does not allow it right now (see
    PAUSES) it is tried again for a moment; if it cannot be done at all, `tmp` is removed and the error raised."""
    for pause in (*PAUSES, None):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if pause is None:
                _discard(tmp)
                raise
            time.sleep(pause)
        except OSError:
            _discard(tmp)
            raise


def encode(text):
    """The text as it is written (bytes). A site or a browser can send half of a character that takes two units (a title
    cut in the middle of an emoji): that cannot be written down, so it becomes the replacement character."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8")


def write_text(path, text):
    write_bytes(path, encode(text))


def write_bytes(path, data):
    """Write `data` (bytes) to `path` safely: readable by the user only, and in one step."""
    path = Path(path)
    if not path.parent.is_dir():
        paths.ensure_private_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    # 0600: nobody but the user can read it (some of these files hold tokens, passwords or personal notes)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    try:
        with open(os.open(tmp, flags, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())        # on the disk before it takes the place of the file there was
    except BaseException:
        _discard(tmp)
        raise
    replace(tmp, path)


def write(path, data, indent=1):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=indent))


def update(path, default, change):
    """Read `path`, let `change(data)` modify it (or return a replacement) and write it back. Returns the result."""
    with lock_for(path):
        data = read(path, default)
        replaced = change(data)
        data = data if replaced is None else replaced
        write(path, data)
        return data
