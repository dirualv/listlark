"""Who may talk to the server: the app's own page, opened from this computer, and no other page.

What this does not do: tell one program of this computer from another. Any program run on this computer, by this
user or by another account of it, can ask the server what the page asks (the server listens on 127.0.0.1, which all
of them share, and has no password). The files of the data folder are closed to other accounts; the port is not.
On a computer used by one person that is the same thing; on a shared one it is not.

Any page open in the browser can send requests to 127.0.0.1, so listening on this computer only is not enough.
Four rules, applied to every request before anything else is looked at:

1. `Host` must be this server's own address, 127.0.0.1 and its port. A hostile site can point its own name at
   127.0.0.1 (DNS rebinding) and then counts, for the browser, as the same site as itself; but the browser still
   sends that name in `Host`.
2. `Origin`, when the browser sends it, must be the app's own page. `null` (a file opened from disk, a sandboxed
   frame) is refused like any other.
3. `Sec-Fetch-Site`, when the browser sends it, must say the request comes from the app's own page (`same-origin`)
   or from the user (`none`: the address bar, a bookmark). That also keeps other sites from loading the page, its
   scripts or its data as a frame, a script or an image.
4. Requests that change or start something must carry a header no HTML form can add (`X-Listlark-Request: 1`), and
   prove where they come from: an `Origin` that is the very address they are sent to or, if the browser sent none,
   `Sec-Fetch-Site: same-origin`.

No CORS header is ever sent, so no other origin is ever told it may read an answer, and every preflight fails.

The page has one address only. For a browser `http://localhost:<port>` is another site than
`http://127.0.0.1:<port>`: two pages opened under the two names would not hear of each other's changes. So whoever
asks for the page as `localhost` is sent to the one address (`moved`), and nothing else is answered under that name.
"""

from ..errors import ListlarkError

HOSTS = ("127.0.0.1",)
OTHER_NAMES = ("localhost",)            # this computer too, but not an address the app answers under
PAGE_PATHS = ("/", "/index.html")
MUTATING = ("POST", "PUT", "DELETE")
REQUEST_HEADER = "X-Listlark-Request"
OWN_FETCH_SITES = ("same-origin", "none")


def authorities(port):
    """The `Host` values that mean this server."""
    names = [f"{host}:{port}" for host in HOSTS]
    if port == 80:              # browsers leave the default port out
        names += HOSTS
    return names


def origins(port):
    """The `Origin` values that mean the app's own page."""
    return [f"http://{name}" for name in authorities(port)]


def _one(headers, name):
    """The value of a header in lower case: "" if it is absent, None if it comes more than once (two values let a
    request show one face to a proxy or a filter and another to the server)."""
    values = headers.get_all(name) or []
    if len(values) > 1:
        return None
    return values[0].strip().lower() if values else ""


def _refuse(rule):
    return ListlarkError("forbidden", rule=rule)


def moved(handler, method, path):
    """The address to send the browser to when it asks for the page under another name of this computer; None for
    every other request. Only a request that would have been answered under the right name is sent on: one that
    another site makes (its `Origin`, or what the browser says in `Sec-Fetch-Site`) is not."""
    if method != "GET" or path not in PAGE_PATHS:
        return None
    port = handler.server.server_address[1]
    headers = handler.headers
    host = _one(headers, "Host")
    names = [f"{name}:{port}" for name in OTHER_NAMES] + (list(OTHER_NAMES) if port == 80 else [])
    if host not in names:
        return None
    origin, site = _one(headers, "Origin"), _one(headers, "Sec-Fetch-Site")
    if origin is None or (origin and origin not in origins(port) + [f"http://{name}" for name in names]):
        return None
    if site is None or (site and site not in OWN_FETCH_SITES):
        return None
    return f"http://{HOSTS[0]}:{port}/"


def check(handler, mutating):
    """None if the request may go on; otherwise the error to answer with (403). `mutating`: it changes or starts
    something (POST, PUT, DELETE)."""
    port = handler.server.server_address[1]
    headers = handler.headers

    host = _one(headers, "Host")
    if host not in authorities(port):
        return _refuse("host")

    origin = _one(headers, "Origin")
    if origin is None or (origin and origin not in origins(port)):
        return _refuse("origin")

    site = _one(headers, "Sec-Fetch-Site")
    if site is None or (site and site not in OWN_FETCH_SITES):
        return _refuse("fetch_site")

    if mutating:
        if _one(headers, REQUEST_HEADER) != "1":
            return _refuse("request_header")
        if origin:
            if origin != f"http://{host}":
                return _refuse("origin")
        elif site != "same-origin":
            return _refuse("origin")
    return None
