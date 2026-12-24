"""The files of the page, the data it starts with, and the headers every answer carries.

    GET /                      the page, with its starting data written into it
    GET /<file>                a file of the web folder
    GET /files/cv              the user's CV, as a download
    GET /x/<extension>/<file>  a web file of a private extension that is switched on

Only files with a known ending are served, only from inside their folder, and only under the exact name they have
there. The page gets a strict content policy: scripts run only if they come from this server or carry the one-time
code (nonce) of this answer, so text that ends up in the page by mistake cannot run as a script.

The page is never sent without its starting data: it would start empty, and its first save would replace what the
user had. So it has one address (`/`, or `/index.html`), and no other spelling or link reaches its file.
"""

import json
import os
import re
import secrets
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote

from .. import config, log, paths
from ..errors import ListlarkError

logger = log.get("server.static")

# The only kinds of file a web folder may serve, and what the browser is told they are
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json; charset=utf-8",
}
JSON_TYPE = TYPES[".json"]
DOWNLOAD_TYPES = {".pdf": "application/pdf"}        # anything else is sent as plain bytes

BOOT_MARKER = "<!--LISTLARK:BOOT-->"

# On every answer: the browser must not guess types, must not tell other sites where it comes from, must not let
# other sites embed the answer, and must not keep a copy
COMMON_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}
# Images (the logos of the companies) only over https: an address taken from somebody else's page must not make the
# browser ask this computer or the devices of the local network, which answer over plain http
CONTENT_POLICY = ("default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
                  "img-src 'self' https: data:; connect-src 'self'; font-src 'self'; manifest-src 'self'; "
                  "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

_EXTENSION_NAME = re.compile(r"[a-z0-9_]{1,64}")
_UNSAFE_IN_SCRIPT = re.compile("[<>&\\u2028\\u2029]")


class Response:
    """An answer ready to send: status, body in bytes, its type and any headers besides the common ones."""

    def __init__(self, status, body, content_type, headers=None):
        self.status = status
        self.body = body
        self.content_type = content_type
        self.headers = dict(headers or {})

    def all_headers(self):
        return {"Content-Type": self.content_type, "Content-Length": str(len(self.body)), **COMMON_HEADERS,
                **self.headers}


def json_response(status, payload):
    # "replace": text read from a web page can hold half of a character that takes two units (a cut emoji), which
    # cannot be sent; every other text gives the same bytes as without it
    return Response(status, json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace"), JSON_TYPE)


def redirect(address):
    """The answer that sends the browser to `address`."""
    return Response(302, b"", "text/plain; charset=utf-8", {"Location": address})


def html_headers(nonce):
    """What only pages carry: the content policy, and that no site may frame them or keep a handle on their window."""
    return {
        "Content-Security-Policy": CONTENT_POLICY.format(nonce=nonce),
        "X-Frame-Options": "DENY",
        "Cross-Origin-Opener-Policy": "same-origin",
    }


def new_nonce():
    return secrets.token_urlsafe(18)


def script_json(value):
    """`value` as JSON that is safe inside a <script> element: nothing in it can close the element, open a comment
    or an entity, or end a line. The result is plain ASCII."""
    return _UNSAFE_IN_SCRIPT.sub(lambda found: f"\\u{ord(found[0]):04x}", json.dumps(value))


def boot_script(boot, nonce):
    return f'<script nonce="{nonce}">window.__LISTLARK_BOOT__ = {script_json(boot)};</script>'


def render_index(page, boot, nonce):
    """The page with its starting data in the place the marker reserves."""
    if BOOT_MARKER not in page:
        logger.warning("index.html has no %s marker: the page gets no starting data", BOOT_MARKER)
    return page.replace(BOOT_MARKER, boot_script(boot, nonce), 1)


def _same_form(name):
    """A name whatever way its accented letters are stored (as one character or as letter plus accent: some disks
    keep names one way, some the other, and both are the same name)."""
    return unicodedata.normalize("NFC", name)


def _spelled_as_on_disk(root, parts):
    """Is every part the name its folder really lists? Many disks open "APP.JS", "app.js." or a short alias as
    "app.js", and the path that comes back keeps the spelling that was asked for, so only the folder can tell."""
    folder = root
    for part in parts:
        try:
            names = os.listdir(folder)
        except OSError:
            return False
        if part not in names and _same_form(part) not in map(_same_form, names):
            return False
        folder = folder / part
    return True


def file_in(folder, relative, types=TYPES):
    """The file that `relative` (parts joined by "/") names inside `folder`, or None.

    None too for hidden files, for anything that would leave the folder (also through a link), for a name that is
    not spelled exactly as it is on the disk (other capitals, for one) and, when `types` is given, for kinds of file
    that are not in it.
    """
    if not relative or "\\" in relative or "\x00" in relative:
        return None
    parts = relative.split("/")
    if any(not part or part.startswith(".") for part in parts):     # "", ".", ".." and hidden files
        return None
    try:
        root = Path(folder).resolve(strict=True)
        if not _spelled_as_on_disk(root, parts):
            return None
        file = root.joinpath(*parts).resolve(strict=True)
    except (OSError, ValueError):
        return None
    if not file.is_relative_to(root) or not file.is_file():
        return None
    if types is not None and (Path(parts[-1]).suffix.lower() not in types or file.suffix.lower() not in types):
        return None
    return file


def _not_found():
    return ListlarkError("not_found")


def _is_the_page(file):
    """Is `file` the page itself, reached under another name (a link to it, a second name of the same file)?"""
    try:
        return file.samefile(paths.web_dir() / "index.html")
    except OSError:
        return False


def _web_file(folder, relative):
    file = file_in(folder, relative)
    if not file or _is_the_page(file):      # the page is only ever sent with its starting data: see `_index`
        raise _not_found()
    kind = TYPES[file.suffix.lower()]
    return Response(200, file.read_bytes(), kind, html_headers(new_nonce()) if file.suffix.lower() == ".html" else None)


def _index(boot):
    file = file_in(paths.web_dir(), "index.html")
    if not file:
        raise _not_found()
    nonce = new_nonce()
    page = render_index(file.read_text("utf-8"), boot(), nonce)
    return Response(200, page.encode("utf-8"), TYPES[".html"], html_headers(nonce))


def _header_text(text):
    """`text` as it can go between quotes in a header: plain ASCII, nothing that could end the value or the line."""
    return re.sub(r'[^\x20-\x7e]|["\\]', "_", text)


def _cv():
    """The CV the settings name (`profile.cv`), a file of the user's files folder, as a download."""
    cv = config.get("profile.cv")
    if not isinstance(cv, dict) or not isinstance(cv.get("file"), str):
        raise _not_found()
    file = file_in(paths.files_dir(), cv["file"], types=None)
    if not file:
        raise _not_found()
    name = cv.get("name") if isinstance(cv.get("name"), str) and cv.get("name").strip() else file.name
    name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", name.strip())
    disposition = f"attachment; filename=\"{_header_text(name)}\"; filename*=UTF-8''{quote(name, safe='')}"
    kind = DOWNLOAD_TYPES.get(file.suffix.lower(), "application/octet-stream")
    return Response(200, file.read_bytes(), kind, {"Content-Disposition": disposition})


def _extension_file(rest):
    from .. import extensions       # only needed when an extension is asked for

    name, _, relative = rest.partition("/")
    if not _EXTENSION_NAME.fullmatch(name) or name not in extensions.enabled():
        raise _not_found()
    return _web_file(extensions.folder(name) / "web", relative)


def serve(path, boot):
    """The answer to GET `path` (without query). `boot()` gives the data the page starts with.

    Raises ListlarkError("not_found") for anything that is not there or may not be served.
    """
    path = unquote(path)
    if path in ("/", "/index.html"):
        return _index(boot)
    if path == "/files/cv":
        return _cv()
    if path.startswith("/files/"):
        raise _not_found()
    if path.startswith("/x/"):
        return _extension_file(path[3:])
    return _web_file(paths.web_dir(), path[1:])
