"""One request: the security checks, then the route that answers it.

`/api/...` goes to route tables `{(method, path pattern): function}` collected from the API of the page (under
`/api/v1`) and from the private extensions that are switched on. A path pattern may name parts, as in
`/api/things/<key>`. A route function receives a `Request` and returns `(status, payload)`; the payload is sent as
JSON.

    request.method, request.path     "PUT", "/api/things/a%20b" (as it came, without the query)
    request.params                   {"key": "a b"}: the named parts of the pattern, decoded
    request.query                    {"name": "value"} from the query string
    request.json()                   the body, always a JSON object ({} when there is none)
    request.raw                      the body as bytes, for a route that takes a file (b"" for any other)
    request.header("Name")           a request header, or ""

A route function may carry three attributes: `max_body`, the largest body it accepts in bytes (default 100 KB),
`polling = True` for routes the page asks all the time, which are logged at DEBUG only, and `raw_body = True` for a
route that takes a file as it is (its `Content-Type` says what it is) instead of a JSON object. A file goes through
every check a JSON body goes through; one larger than the route accepts is refused (`file_too_large`, 413).

Everything else is a file of the page (`static`). Nothing is answered in words, not even an error: it goes out as
`{"error": {"code", "params"}}`, for the page to say it in the language of its reader. `GET /api/health` is answered
here: it tells whoever started the server that it is up.
"""

import json
import logging
import re
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qsl, unquote

from .. import __version__, log
from ..errors import ListlarkError
from . import payloads_v1, security, static

logger = log.get("server")

MAX_BODY = 100_000                  # bytes of a request body, unless the route says otherwise
MAX_DEPTH = 100                     # objects and lists of a request body, one inside another: the page sends a handful
DRAIN_LIMIT = 16 * 1024 * 1024      # an unwanted body up to this size is read and thrown away before answering
STATUS = {"bad_request": 400, "forbidden": 403, "not_found": 404, "file_too_large": 413}
HEALTH = "/api/health"
API = "/api/v1"                     # where the routes of the page are
OLDEST_PROTOCOL = "HTTP/0.9"          # a request line without a version: never answered with content

_LENGTH = re.compile(r"[0-9]{1,12}")
_NAMED_PART = re.compile(r"<([a-z_][a-z0-9_]*)>")


def too_deep(value):
    """Are there more than MAX_DEPTH objects and lists in it, one inside another? How many Python can go through
    before it fails depends on its version and on the system, and also on what is done with them."""
    level = [value]
    for _ in range(MAX_DEPTH):
        level = [inside for each in level for inside in (each.values() if isinstance(each, dict) else each)
                 if isinstance(inside, (dict, list))]
        if not level:
            return False
    return True


def max_body(limit):
    """Decorator for a route function that accepts bodies of up to `limit` bytes."""
    def mark(function):
        function.max_body = limit
        return function
    return mark


def raw_body(limit):
    """Decorator for a route function that takes a file of up to `limit` bytes as its body (`request.raw`)."""
    def mark(function):
        function.max_body = limit
        function.raw_body = True
        return function
    return mark


def default_routes():
    """The routes of the page, and those of the extensions (which cannot replace any of the page's)."""
    from .. import extensions
    from . import api_v1
    return {**extensions.routes(), **api_v1.routes()}


def default_boot():
    """The data the page starts with."""
    from . import api_v1
    return api_v1.boot()


@lru_cache(maxsize=256)
def _compiled(pattern):
    parts = _NAMED_PART.split(pattern)
    return re.compile("".join(re.escape(part) if i % 2 == 0 else f"(?P<{part}>[^/]+)" for i, part in enumerate(parts)))


def find_route(routes, method, path):
    """(function, params) of the route that answers `method path`, or (None, None)."""
    if "<" not in path and (method, path) in routes:
        return routes[(method, path)], {}
    for (route_method, pattern), function in routes.items():
        if route_method != method or "<" not in pattern:
            continue
        found = _compiled(pattern).fullmatch(path)
        if found:
            try:
                return function, {name: unquote(value, errors="strict") for name, value in found.groupdict().items()}
            except UnicodeDecodeError:
                return None, None
    return None, None


def _printable(text, limit=200):
    """`text` as it can be written to the log: one line, plain characters, not too long."""
    text = str(text).encode("ascii", "backslashreplace").decode("ascii")
    return re.sub(r"[\x00-\x1f\x7f]", "?", text)[:limit]


class Request:
    """What a route function receives."""

    def __init__(self, method, path, params, query, headers, body, raw=b""):
        self.method = method
        self.path = path
        self.params = params
        self.query = query
        self._headers = headers
        self._body = body
        self.raw = raw

    def header(self, name, default=""):
        return self._headers.get(name, default)

    def json(self):
        return self._body


class Handler(BaseHTTPRequestHandler):
    server_version = "Listlark"
    sys_version = ""
    timeout = 30                    # seconds a connection may stay silent while it is being read or written
    _unread = 0                     # bytes of the request body nobody has read yet

    def version_string(self):
        """What the answer says about the server: its name, not what it is built with."""
        return self.server_version

    # ---------- what comes in ----------

    def handle_one_request(self):
        self.server.last_use = time.monotonic()
        super().handle_one_request()

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_OPTIONS(self):
        """Always refused: the page never needs a preflight, because it only talks to its own server."""
        self._unread = self._declared_length() or 0
        logger.warning("Refused OPTIONS %s (options)", self._log_path())
        self._send(self._error(ListlarkError("forbidden", rule="options")))

    def _handle(self, method):
        self._unread = self._declared_length() or 0
        quiet = False
        try:
            response, quiet = self._answer(method)
        except ListlarkError as e:
            if e.code not in STATUS:
                logger.error("%s %s failed: %s", method, self._log_path(), e.code)
            elif e.code == "forbidden":
                logger.warning("Refused %s %s (%s)", method, self._log_path(), e.params.get("rule") or "forbidden")
            response = self._error(e)
        except Exception as e:      # noqa: BLE001 — whatever fails, the page gets an answer it can show
            logger.exception("Unexpected error answering %s %s", method, self._log_path())
            response = self._error(ListlarkError("unexpected", detail=log.private(e) or type(e).__name__), 500)
        self._send(response, quiet)

    def _answer(self, method):
        """(response, whether it is a route that is asked all the time)."""
        if self.request_version == OLDEST_PROTOCOL:     # it carries no headers: there is nothing to check it by
            raise ListlarkError("bad_request")
        mutating = method in security.MUTATING
        path, _, query = self.path.partition("?")
        elsewhere = security.moved(self, method, path)
        if elsewhere:           # the page, asked for under another name of this computer: it has one address only
            return static.redirect(elsewhere), False
        refused = security.check(self, mutating)
        if refused:
            raise refused
        if not path.startswith("/"):
            raise ListlarkError("not_found")
        if path == HEALTH and method == "GET":
            return static.json_response(200, {"ok": True, "app": "listlark", "version": __version__}), True
        if path.startswith("/api/"):
            function, params = find_route(self.server.routes(), method, path)
            if not function:
                raise ListlarkError("not_found")
            limit = getattr(function, "max_body", MAX_BODY)
            body, raw = {}, b""
            if mutating and getattr(function, "raw_body", False):
                raw = self._raw(limit)
            elif mutating:
                body = self._body(limit)
            request = Request(method, path, params, dict(parse_qsl(query, keep_blank_values=True)), self.headers, body,
                              raw)
            status, payload = function(request)
            return static.json_response(status, payload), bool(getattr(function, "polling", False))
        if method == "GET":
            return static.serve(path, self.server.boot), False
        raise ListlarkError("not_found")

    def _declared_length(self):
        """The Content-Length of the request: 0 if it has none, None if it is not a plain number."""
        headers = getattr(self, "headers", None)
        declared = headers.get_all("Content-Length") if headers else None
        if not declared:
            return 0
        if len(declared) > 1 or not _LENGTH.fullmatch(declared[0].strip()):
            return None
        return int(declared[0])

    def _raw(self, limit):
        """The body of the request as it came (a file). A body that is larger than `limit` is refused with
        `file_too_large`; one cut short, sent in pieces or without a length is a bad request."""
        length = self._declared_length()
        if length is None or self.headers.get("Transfer-Encoding"):
            raise ListlarkError("bad_request")
        if length > limit:
            raise ListlarkError("file_too_large", max_bytes=limit)
        raw = self.rfile.read(length) if length else b""
        self._unread = 0
        if len(raw) < length:
            raise ListlarkError("bad_request")
        return raw

    def _body(self, limit):
        """The body of the request as a JSON object ({} if there is none). Anything else is a bad request: a body
        that is too long, cut short, sent in pieces, not JSON, or JSON that is not an object or is nested too deep."""
        length = self._declared_length()
        if length is None or length > limit or self.headers.get("Transfer-Encoding"):
            raise ListlarkError("bad_request")
        raw = self.rfile.read(length) if length else b""
        self._unread = 0
        if len(raw) < length:
            raise ListlarkError("bad_request")
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            raise ListlarkError("bad_request") from None
        if not isinstance(body, dict) or too_deep(body):
            raise ListlarkError("bad_request")
        return body

    # ---------- what goes out ----------

    def _error(self, error, status=None):
        """The answer for an error: its code and its details."""
        # Which rule refused a request is written to the log, and is not told to whoever made it
        told = ListlarkError(error.code) if error.code == "forbidden" else error
        return static.json_response(status or STATUS.get(error.code, 500), {"error": payloads_v1.error(told)})

    def _discard_unread(self):
        """Read and throw away the body nobody wanted. Closing a connection with data still unread makes the system
        reset it, and the client may then never see the answer."""
        left, self._unread = self._unread, 0
        if left > DRAIN_LIMIT:
            return
        while left > 0:
            chunk = self.rfile.read(min(left, 65536))
            if not chunk:
                return
            left -= len(chunk)

    def _send(self, response, quiet=False):
        if self.request_version == OLDEST_PROTOCOL:
            # The base class answers those requests with the body alone. No browser makes them, and an answer
            # without its headers is an answer without its protections: it gets a status line and headers anyway
            self.request_version = "HTTP/1.0"
        try:
            self._discard_unread()
            # Logged before the first byte goes out, so whoever receives the answer finds its line already written
            logger.log(logging.DEBUG if quiet else logging.INFO, "%s %s -> %s", _printable(self.command or "-", 12),
                       self._log_path(), response.status)
            self.send_response(response.status)
            for name, value in response.all_headers().items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(response.body)
        except TimeoutError:
            raise                   # the base class closes the connection
        except OSError:
            logger.debug("The client left before the answer to %s", self._log_path())
            self.close_connection = True

    def send_error(self, code, message=None, explain=None):
        """What the base class answers on its own (a request it cannot parse, a method nobody handles): the same
        kind of answer as everything else, with the same headers, instead of its page of HTML."""
        self.close_connection = True
        self._unread = 0
        self._send(self._error(ListlarkError("bad_request"), int(code)))

    # ---------- the log ----------

    def _log_path(self):
        """The path of the request without its query, which may carry data."""
        return _printable(str(getattr(self, "path", "") or "-").partition("?")[0])

    def log_request(self, code="-", size="-"):
        """Requests are logged once, by `_send`, with the path only."""

    def log_message(self, format, *args):       # noqa: A002 — the name the base class uses
        logger.debug("%s", _printable(format % args, 500))
