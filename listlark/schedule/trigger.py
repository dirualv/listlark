"""How the macOS job asks the server for a scheduled run: a key that only the user can read.

`python3 -m listlark scheduled-sync` (what the job runs) sends

    POST /api/v1/schedule/run
    Host: 127.0.0.1:<port>          Origin: http://127.0.0.1:<port>          X-Listlark-Request: 1
    Authorization: Bearer <key>

to the server, which launchd starts if it is not running. The request passes every rule the page's own requests
pass (`listlark.server.security`: none of them is relaxed for it), and the route also wants the key: a text of 256
random bits kept in the state folder (`schedule.token`), in a file only the user can read, inside a folder only the
user can enter. Other pages in the browser cannot read it (and are stopped by the Origin rule anyway), and neither
can the programs of the other accounts of the computer. The key never goes into an address, so it is never logged.

The server only reads the key: a file that is missing, is not a plain file of this user, or that others could read,
counts as no key, and every request is refused. Whoever runs the command creates the key when it is missing (and a
new one in place of one that others could have read).

The same key asks a server that runs in the background to end (`STOP_ROUTE`, see `listlark.service_windows`).

The request is made straight to 127.0.0.1, never through a proxy, and an answer that sends it elsewhere is not
followed: the key goes to this server or nowhere.
"""

import hmac
import http.client
import json
import os
import re
import secrets
import stat
import time

from .. import jsonstore, paths

ROUTE = "/api/v1/schedule/run"
STOP_ROUTE = "/api/v1/service/stop"
HOST = "127.0.0.1"
KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")
TIMEOUT = 120           # seconds: launchd may have to start the server first
ATTEMPTS = 3
PAUSE = 3               # seconds between attempts while nothing answers


def token_file():
    return paths.state_file(paths.SCHEDULE_TOKEN)


def _private(path):
    """Is it a plain file (not a link) of this user that nobody else can read or change?"""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        return False
    return True


def read_token():
    """The key, or None if there is none that can be trusted."""
    path = token_file()
    if not _private(path):
        return None
    try:
        found = path.read_text("ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return found if KEY.fullmatch(found) else None


def ensure_token():
    """The key, made now if there is none that can be trusted."""
    found = read_token()
    if found:
        return found
    jsonstore.write_text(token_file(), secrets.token_urlsafe(32))      # readable by the user only, in one step
    return read_token()


def accepts(authorization):
    """Does the `Authorization` header of a request carry the key? Compared in constant time."""
    expected = read_token()
    if not expected or not isinstance(authorization, str):
        return False
    scheme, _, given = authorization.strip().partition(" ")
    if scheme.lower() != "bearer" or not given.strip():
        return False
    return hmac.compare_digest(given.strip().encode("utf-8"), expected.encode("ascii"))


def ask(port, timeout=TIMEOUT, attempts=ATTEMPTS, pause=time.sleep, connect=http.client.HTTPConnection,
        route=ROUTE):
    """Ask the server on `port` for a scheduled run (or for what `route` does). Returns (status, answer as an
    object), or (None, {}) if nothing answered. `connect` and `pause` are what tests replace."""
    key = ensure_token()
    if not key:
        return None, {}
    headers = {"Content-Type": "application/json", "Origin": f"http://{HOST}:{port}", "X-Listlark-Request": "1",
               "Authorization": f"Bearer {key}"}
    for attempt in range(attempts):
        connection = connect(HOST, port, timeout=timeout)
        try:
            connection.request("POST", route, body=b"{}", headers=headers)
            answer = connection.getresponse()
            content = answer.read(100_000)
        except (OSError, http.client.HTTPException):
            if attempt < attempts - 1:
                pause(PAUSE)
            continue
        finally:
            connection.close()
        try:
            payload = json.loads(content or b"{}")
        except ValueError:
            payload = {}
        return answer.status, payload if isinstance(payload, dict) else {}
    return None, {}
