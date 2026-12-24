"""What the web page saves for itself: applications, phrases, target roles, filters.

The page keeps each thing as a text under a key, the way a browser's own storage works. Here every key is a file in the
store folder of the user's data, so nothing depends on one browser.

    snapshot()              ({key: text}, {key: version}, the problems) of all that is saved
    versions()              {key: version} of all that is saved
    get(key)                (text or None, version) of one value
    put(key, text, base)    save a value; returns its version
    delete(key)             forget it

Several windows of the page can be open at once, and each one saves whole values (the whole list of applications).
So that a window which has not seen another's change cannot wipe it out, every saved value has a version, a short
fingerprint of its content, and a window says which version its change was made on (`base`): if what is saved is
something else by then, nothing is written and `Conflict` tells what is there now.

This is the only copy of things the user wrote by hand, so a value is never replaced without a trace: the one that
was there is first copied to backups/store/<key>/<UTC time>.txt. To keep that small, a key is copied at most once
every ten minutes, unless the new value is under half the size of the old one (the sign of a loss, which is always
copied), and only the newest sixty copies of each key are kept. Values that can be asked for again (whatever the
page or an extension keeps under a key that starts with "tracking-cache-") are not copied.
"""

import hashlib
import re
import threading
from datetime import datetime, timedelta, timezone

from . import jsonstore, log, paths, timeutil
from .errors import ListlarkError

KEY = re.compile(r"tracking-[a-z0-9-]{1,80}")
MAX_BYTES = 5 * 1024 * 1024                 # of one value, as UTF-8
CACHE = "tracking-cache-"                   # keys that start like this are never copied
COPY_EVERY = timedelta(minutes=10)
COPIES_KEPT = 60

_SUFFIX = ".txt"
_STAMP = "%Y%m%dT%H%M%SZ"
_lock = threading.RLock()
logger = log.get("store")


class Conflict(ListlarkError):
    """What is saved is not what the change was made on. `value`: the text that is saved now (None if there is
    none); `version`: its version."""

    def __init__(self, value, version):
        super().__init__("store_conflict")
        self.value = value
        self.version = version


def version_of(data):
    """The version of a value as it is stored (bytes): the same content always has the same one. "" when there is
    no value (None)."""
    return "" if data is None else hashlib.sha256(data).hexdigest()[:16]


def _file(key):
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ListlarkError("bad_request")
    return paths.store_dir() / (key + _SUFFIX)


def _copies(folder):
    """The copies of a key, oldest first, as (moment, path)."""
    found = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return found
    for path in entries:
        try:
            moment = datetime.strptime(path.name, _STAMP + _SUFFIX).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        found.append((moment, path))
    return sorted(found)


def _back_up(key, old, new_size):
    """Copy the value that is about to be lost, if it is due (see the module docstring)."""
    if not old or key.startswith(CACHE):
        return
    folder = paths.backups_dir() / "store" / key
    now = timeutil.now().astimezone(timezone.utc).replace(microsecond=0)
    copies = _copies(folder)
    shrinks = new_size * 2 < len(old)
    if copies and not shrinks and timedelta(0) <= now - copies[-1][0] < COPY_EVERY:
        return
    paths.ensure_private_dir(paths.backups_dir())
    paths.ensure_private_dir(folder.parent)
    target = paths.ensure_private_dir(folder) / (now.strftime(_STAMP) + _SUFFIX)
    if target.exists():         # a second loss within the same second: the copy there is the older value, it stays
        return
    jsonstore.write_bytes(target, old)
    for _, path in copies[:max(0, len(copies) + 1 - COPIES_KEPT)]:
        try:
            path.unlink()
        except OSError:
            logger.warning("An old copy of a saved value could not be removed")


def _decode(data):
    return data.decode("utf-8", "replace")


def _stored():
    """({key: bytes} of all that is saved, [the error of each file that is there and cannot be read])."""
    saved, unread = {}, []
    with _lock:
        try:
            entries = sorted(paths.store_dir().iterdir())
        except FileNotFoundError:
            return saved, unread
        except OSError:
            return saved, [ListlarkError("file_unreadable", file=paths.store_dir().name)]
        for path in entries:
            if path.suffix != _SUFFIX or not KEY.fullmatch(path.stem):
                continue
            try:
                data = jsonstore.read_bytes(path)
            except ListlarkError as e:
                unread.append(e)
                continue
            if data is not None:
                saved[path.stem] = data
    return saved, unread


def versions():
    """The version of each thing the page has saved: {key: version}. Raises `file_unreadable` if anything cannot be
    read: left out, it would look as if it had been removed."""
    saved, unread = _stored()
    if unread:
        raise unread[0]
    return {key: version_of(data) for key, data in saved.items()}


def snapshot():
    """({key: text}, {key: version}, [errors]) of all that is saved, read at the same moment. What cannot be read is
    left out, and why is among the errors."""
    saved, unread = _stored()
    return ({key: _decode(data) for key, data in saved.items()},
            {key: version_of(data) for key, data in saved.items()}, unread)


def get(key):
    """(text, version) of what is saved under `key`; (None, "") if there is nothing.

    Raises ListlarkError: `bad_request` if the key is not one of the page's, `file_unreadable` if what is saved cannot
    be read (`put` and `delete` raise it too, and change nothing).
    """
    path = _file(key)
    with _lock:
        data = jsonstore.read_bytes(path)
    return (None if data is None else _decode(data)), version_of(data)


def put(key, text, base=None):
    """Save `text` under `key`. Returns the version of what is saved from now on.

    `base`: the version the change was made on, or None to save whatever is there. If it is given and what is saved
    has another version, nothing is written and `Conflict` is raised; unless `text` is exactly what is saved
    already, which is fine whatever the base (saving twice what is there does no harm, and writes nothing).

    Raises `ListlarkError("bad_request")` if the key is not one of the page's, the value is not a text or is too big,
    or the base is not a version.
    """
    path = _file(key)
    if not isinstance(text, str) or not (base is None or isinstance(base, str)):
        raise ListlarkError("bad_request")
    data = jsonstore.encode(text)
    if len(data) > MAX_BYTES:
        raise ListlarkError("bad_request")
    with _lock:
        old = jsonstore.read_bytes(path)
        if old == data:
            return version_of(old)
        if base is not None and base != version_of(old):
            raise Conflict(None if old is None else _decode(old), version_of(old))
        if old is not None:
            _back_up(key, old, len(data))
        jsonstore.write_bytes(path, data)
        return version_of(data)


def delete(key):
    """Forget what is saved under `key` (its last value is copied first). Returns whether there was anything."""
    path = _file(key)
    with _lock:
        old = jsonstore.read_bytes(path)
        if old is None:
            return False
        _back_up(key, old, 0)
        path.unlink()
        return True
