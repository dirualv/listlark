"""Downloading public web pages, and nothing else.

Every address must be http or https and lead to public addresses only, so the app cannot be used to reach this
computer or the local network. That is checked twice:

- `check_public_url` looks at an address before anything is asked for, and at every redirect;
- the connections of `opener` look the name up themselves, refuse it unless every address it has is public, and
  connect to exactly those addresses. A name whose owner answers "public" to one look-up and "local" to the next one
  gains nothing: the look-up that is checked is the one that is used.

When the system sends web traffic through a proxy, the proxy is the one that looks names up, and only the first check
applies.
"""

import http.client
import ipaddress
import json
import socket
import string
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config, text
from .errors import OfferClosed, ReadError

TIMEOUT = 15
MAX_BYTES = 5_000_000
ACCEPT = "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"
# Headers that say who is asking: they are not sent on when a redirect leads somewhere else
_PRIVATE_HEADERS = ("authorization", "proxy-authorization", "cookie")


def header_text(value, default=""):
    """`value` if it can travel in a request header (a text that is not empty, of printable Latin-1 characters and
    without line breaks); otherwise `default`. Settings are written by hand: one of the wrong kind must not make
    every request fail."""
    if isinstance(value, str) and value.strip() and all(" " <= c <= "~" or "\xa0" <= c <= "\xff" for c in value):
        return value
    return default


def headers():
    """What is sent with every request: who is asking, and in which language pages are preferred.

    An empty language setting ("" or null) means no preference: the header is left out.
    """
    default = config.DEFAULTS["http"]
    out = {"User-Agent": header_text(config.get("http.user_agent"), default["user_agent"]), "Accept": ACCEPT}
    language = config.get("http.accept_language")
    if not (language is None or (isinstance(language, str) and not language.strip())):
        out["Accept-Language"] = header_text(language, default["accept_language"])
    return out


def _is_public(address):
    return ipaddress.ip_address(address.split("%")[0]).is_global


def _odd(character):
    """Is it a character that has no place in the host part of an address? Browsers and libraries do not agree on
    how to read an address with one of them, so the host that is checked might not be the host that is asked."""
    return character in "%\\@" or character.isspace() or ord(character) < 0x20 or ord(character) == 0x7f


def check_public_url(url):
    """Raise ReadError unless `url` is a web address of a public site."""
    try:
        u = urllib.parse.urlsplit(url)
        host, _ = u.hostname, u.port            # both raise ValueError when they are malformed
        asked = urllib.request.Request(url).host        # the host as the library that sends the request reads it
    except ValueError:
        raise ReadError("invalid_url") from None
    if u.scheme not in ("http", "https") or not host:
        raise ReadError("invalid_url")
    # No user information (`user@host`) and no character that could be read in two ways; and the two readings of the
    # address must agree on the host
    if any(_odd(c) for c in u.netloc) or asked != u.netloc:
        raise ReadError("invalid_url")
    try:
        addresses = {i[4][0] for i in socket.getaddrinfo(host, None)}
    except (socket.gaierror, UnicodeError):
        raise ReadError("host_not_found", host=host) from None
    for address in addresses:
        if not _is_public(address):
            raise ReadError("not_public")


def _as_sent(url):
    """The address as a browser sends it: with the letters of its path and its query that are not plain ASCII (ñ, ü)
    escaped. What is escaped already stays as it is."""
    u = urllib.parse.urlsplit(url)
    escaped = {part: urllib.parse.quote(getattr(u, part), safe=string.punctuation) for part in ("path", "query")}
    return u._replace(**escaped).geturl()


def _connect_public(address, *options):
    """Stands in for `socket.create_connection` in the connections of `opener`: looks the name up, refuses it unless
    all its addresses are public, and connects to one of those very addresses (never to the name again)."""
    host, port = address
    try:
        found = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ReadError("host_not_found", host=host) from None
    addresses = list(dict.fromkeys(i[4][0] for i in found))
    if not all(_is_public(a) for a in addresses):
        raise ReadError("not_public")
    failure = OSError(f"{host} has no address")
    for checked in addresses:
        try:
            return socket.create_connection((checked, port), *options)
        except OSError as e:
            failure = e
    raise failure


class _PublicHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public       # what connect() calls to get its socket


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    """The certificate is still checked against the name: only the socket underneath is opened differently."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public


def _through_proxy(req):
    return req.has_proxy() or bool(req._tunnel_host)        # noqa: SLF001 — urllib has no public name for it


class _PublicHTTP(urllib.request.HTTPHandler):
    def http_open(self, req):
        if _through_proxy(req):         # the connection goes to the proxy, and the proxy looks the name up
            return super().http_open(req)
        return self.do_open(_PublicHTTPConnection, req)


class _PublicHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        if _through_proxy(req):
            return super().https_open(req)
        # The handler's own context where it has one; without it the connection makes the standard one. Either way
        # certificates and names are verified as they are by default
        return self.do_open(_PublicHTTPSConnection, req, context=getattr(self, "_context", None))


def _same_site(old, new):
    """Does a redirect stay on the same host and port, without leaving https?"""
    a, b = urllib.parse.urlsplit(old), urllib.parse.urlsplit(new)
    if (a.hostname or "").lower() != (b.hostname or "").lower() or (a.scheme == "https" and b.scheme != "https"):
        return False
    ports = [u.port or (443 if u.scheme == "https" else 80) for u in (a, b)]
    return ports[0] == ports[1] or (a.scheme, b.scheme, *ports) == ("http", "https", 80, 443)


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            check_public_url(newurl)
        except ReadError:
            fp.close()          # the answer that pointed there is not going to be read
            raise
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not _same_site(req.full_url, newurl):
            # A token or a cookie is for the site it was sent to, not for wherever that site points
            for sent in (new.headers, new.unredirected_hdrs):
                for name in [n for n in sent if n.lower() in _PRIVATE_HEADERS]:
                    del sent[name]
        return new


opener = urllib.request.build_opener(_CheckedRedirects, _PublicHTTP, _PublicHTTPS)


def fetch(url, attempts=1):
    """The text of a page. Raises OfferClosed if it is gone (404, 410) and ReadError for anything else.

    The caller is expected to have checked the address with check_public_url; redirects are checked here, and no
    connection is made to an address that is not public.
    """
    for attempt in range(attempts):
        try:
            with opener.open(urllib.request.Request(_as_sent(url), headers=headers()), timeout=TIMEOUT) as r:
                return text.decode(r.read(MAX_BYTES), r.headers.get_content_charset())
        except urllib.error.HTTPError as e:
            if e.code in (429, 999) and attempt < attempts - 1:
                time.sleep(3)
                continue
            if e.code in (404, 410):
                raise OfferClosed() from None
            if e.code in (401, 403, 999):
                raise ReadError("blocked", status=e.code) from None
            if e.code == 429:
                raise ReadError("rate_limited") from None
            raise ReadError("http_error", status=e.code) from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, http.client.HTTPException) as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, ReadError):
                raise reason from None
            raise ReadError("connection_failed", host=urllib.parse.urlsplit(url).hostname) from None
        except ValueError:          # an address the library cannot even send (unknown kind, characters it cannot write)
            raise ReadError("invalid_url") from None
    raise ReadError("download_failed")


def urlopen(request, timeout=None):
    """Like `urllib.request.urlopen`, through this app's opener: only public addresses are reached, on redirects
    too, and what identifies the user (a token, a cookie) does not follow a redirect to another site.

    Raises what urllib raises, and ReadError when an address is not public or cannot be found."""
    if timeout is None:
        return opener.open(request)
    return opener.open(request, timeout=timeout)


def fetch_json(url, attempts=1):
    try:
        return json.loads(fetch(url, attempts))
    except ValueError:
        raise ReadError("invalid_response") from None


def open_raw(url, limit, timeout=10):
    """(content, final address, content type) of anything public, or None if it cannot be read."""
    try:
        check_public_url(url)
        with opener.open(urllib.request.Request(_as_sent(url), headers=headers()), timeout=timeout) as r:
            return r.read(limit), r.geturl(), r.headers.get_content_type()
    except (ReadError, OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return None
