"""Private extensions: add-ons that live in the user's data folder, not in the app.

An extension is a folder `extensions/<name>/` in the data folder, loaded only if its name is listed in the setting
`extensions`. Names are lower-case letters, digits and underscores, 64 at most.

    extensions/<name>/extension.py     defines register(app) and mounts its routes there
    extensions/<name>/web/main.js      loaded by the page, if it exists
    extensions/<name>/web/style.css    loaded by the page, if it exists

    def register(app):
        app.route("GET", "/data", read_data)        # answers GET /api/x/<name>/data
        app.folder                                  # the folder of the extension (its own settings, its files)
        app.log.info("ready")                       # its own logger

A route function receives the request and returns `(status, payload)`, like the routes of the app (see
`listlark.server.handler`). What the script may use of the page is told in web/js/extensions.js. An extension runs with
the same rights as the app, so only switch on code you trust. One that fails to load is logged and left out; the app
goes on without it.
"""

import importlib.util
import re
import sys
import threading

from . import config, log, paths

logger = log.get("extensions")

METHODS = ("GET", "POST", "PUT", "DELETE")
_NAME = re.compile(r"[a-z0-9_]{1,64}")      # it becomes a folder name and part of an address
_PATH = re.compile(r"(?:/(?:[A-Za-z0-9_~-][A-Za-z0-9._~-]*|<[a-z_][a-z0-9_]*>))*")

_lock = threading.RLock()
_loaded = {}            # folder → (what was there when it was loaded, its routes or None if it is broken)
_refused = set()        # names already reported as not valid, so the log says it once


def reset():
    """Forget what has been loaded (tests; a changed extension.py is loaded again by itself)."""
    with _lock:
        _loaded.clear()
        _refused.clear()


def enabled():
    """The names switched on in the settings, without repeats. Anything that is not a valid name is left out."""
    names, listed = [], config.get("extensions")
    for name in listed if isinstance(listed, list) else []:
        if isinstance(name, str) and _NAME.fullmatch(name):
            if name not in names:
                names.append(name)
        elif repr(name) not in _refused:
            _refused.add(repr(name))
            logger.warning("%.60r is not a valid extension name (lower-case letters, digits and _): left out", name)
    return names


def folder(name):
    return paths.extensions_dir() / name


class App:
    """What an extension receives in `register(app)`."""

    def __init__(self, name):
        self.name = name
        self.folder = folder(name)
        self.log = log.get(f"extensions.{name}")
        self.routes = {}

    def route(self, method, path, function, max_body=None, polling=False):
        """Answer `method /api/x/<name><path>` with `function(request) -> (status, payload)`.

        `path` is "" or starts with "/", and may name parts: "/items/<id>". `max_body`: the largest request body
        accepted, in bytes (default 100 KB). `polling`: the page asks all the time; log it at DEBUG only.
        """
        method = str(method).upper()
        if method not in METHODS:
            raise ValueError(f"Unknown method {method!r}")
        if not isinstance(path, str) or not _PATH.fullmatch(path):
            raise ValueError(f"Not a valid route path: {path!r}")
        if not callable(function):
            raise ValueError(f"The route {method} {path} needs a function")
        if max_body is not None or polling:
            inner = function

            def function(request):
                return inner(request)

            if max_body is not None:
                function.max_body = int(max_body)
            function.polling = bool(polling)
        self.routes[(method, path)] = function


def _stamp(file):
    try:
        status = file.stat()
        return status.st_mtime_ns, status.st_size
    except OSError:
        return None


def _run(name, source):
    """The routes `extension.py` mounts, or None if it fails in any way."""
    app = App(name)
    module_name = f"listlark_extension_{name}"
    try:
        spec = importlib.util.spec_from_file_location(module_name, source)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        module.register(app)
    except (Exception, SystemExit):     # noqa: BLE001 — a broken extension must not take the app down with it
        sys.modules.pop(module_name, None)
        logger.exception("The extension %s could not be loaded: it is left out", name)
        return None
    logger.info("Extension %s loaded (%d routes)", name, len(app.routes))
    return app.routes


def _load(name):
    """The routes of an extension ({} if it only has web files), or None if it is missing or broken."""
    source, web = folder(name) / "extension.py", folder(name) / "web"
    key, stamp = str(folder(name)), (_stamp(source), web.is_dir())
    with _lock:
        cached = _loaded.get(key)
        if cached and cached[0] == stamp:
            return cached[1]
        if stamp[0]:
            routes = _run(name, source)
        elif stamp[1]:
            routes = {}
        else:
            logger.warning("The extension %s is switched on but is not in the extensions folder: left out", name)
            routes = None
        _loaded[key] = (stamp, routes)
        return routes


def routes():
    """{(method, "/api/x/<name><path>"): function} of every extension that is switched on and loads."""
    table = {}
    for name in enabled():
        for (method, path), function in (_load(name) or {}).items():
            table[(method, f"/api/x/{name}{path}")] = function
    return table


def assets():
    """What the page has to load for each working extension: its script and its style sheet, if they exist."""
    found = []
    for name in enabled():
        if _load(name) is None:
            continue
        web = folder(name) / "web"
        found.append({"name": name,
                      "script": f"/x/{name}/main.js" if (web / "main.js").is_file() else None,
                      "style": f"/x/{name}/style.css" if (web / "style.css").is_file() else None})
    return found
