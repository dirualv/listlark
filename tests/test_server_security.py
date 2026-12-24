"""Who may talk to the server: only the app's own page, on this computer.

`ServerCase` starts the real server on a free port of 127.0.0.1 with a throw-away data folder and web folder; the
other server tests use it too.
"""

import ctypes
import http.client
import inspect
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from pathlib import Path
from unittest import mock

from listlark.errors import ListlarkError
from listlark.server import app, security

from .support import DataDirCase, error, quiet_log

INDEX = ("<!doctype html><html><head><link rel=\"stylesheet\" href=\"/app.css\"></head><body><h1>Test page</h1>"
         "<!--LISTLARK:BOOT--><script src=\"/app.js\"></script></body></html>")
SECRET = "private-note-4f1c"            # something only the owner's page may ever see
EVIL = "https://evil.example"


class ServerCase(DataDirCase):
    """A running server per test: `self.request(...)` talks to it over HTTP, header by header."""

    boot_data = {"version": "test", "store": {"tracking-notes": SECRET}}

    def setUp(self):
        super().setUp()
        quiet_log(self)

        self.web = Path(tempfile.mkdtemp(prefix="listlark-web-", dir=self.data_dir))
        (self.web / "index.html").write_text(INDEX, "utf-8")
        (self.web / "app.js").write_text("console.log('app');", "utf-8")
        (self.web / "app.css").write_text("body { margin: 0 }", "utf-8")
        patcher = mock.patch("listlark.paths.web_dir", return_value=self.web)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.calls = []
        self.routes = {
            ("GET", "/api/items"): self.record,
            ("POST", "/api/items"): self.record,
            ("PUT", "/api/items/<key>"): self.record,
            ("DELETE", "/api/items/<key>"): self.record,
        }
        self.server = app.Server((app.HOST, 0), routes=lambda: self.routes, boot=lambda: self.boot_data)
        self.port = self.server.server_port
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self._stop, thread)

    def _stop(self, thread):
        self.server.shutdown()
        self.server.server_close()
        thread.join(5)

    def record(self, request):
        self.calls.append(request)
        return 200, {"secret": SECRET, "method": request.method, "params": request.params, "query": request.query,
                     "body": request.json()}

    # ---------- talking to the server ----------

    @property
    def host(self):
        return f"127.0.0.1:{self.port}"

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.port}"

    def own(self, **extra):
        """The headers the app's own page sends with a request that changes something."""
        return {"Origin": self.origin, "X-Listlark-Request": "1", **extra}

    def request(self, method, path, headers=None, body=None, host=True):
        """(status, headers, body). `headers`: a dict or a list of pairs. `host`: True for the server's own name,
        None to send no Host header at all, or the value to send."""
        pairs = list(headers.items()) if isinstance(headers, dict) else list(headers or [])
        if host is True:
            host = self.host
        if host is not None:
            pairs.insert(0, ("Host", host))
        if body is not None and not any(name.lower() == "content-length" for name, _ in pairs):
            pairs.append(("Content-Length", str(len(body))))
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in pairs:
                connection.putheader(name, value)
            connection.endheaders(body)
            answer = connection.getresponse()
            return answer.status, answer.headers, answer.read()
        finally:
            connection.close()

    def raw(self, data, half_close=True):
        """Send bytes as they are and return everything the server answers."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as connection:
            connection.sendall(data)
            if half_close:
                connection.shutdown(socket.SHUT_WR)
            chunks = []
            while chunk := connection.recv(65536):
                chunks.append(chunk)
        return b"".join(chunks)

    def json(self, method, path, headers=None, body=None, host=True):
        status, answer_headers, content = self.request(method, path, headers, body, host)
        return status, json.loads(content)

    def assertRefused(self, answer, what=""):
        status, headers, body = answer
        self.assertEqual(status, 403, what)
        self.assertEqual(json.loads(body), error("forbidden"), what)
        self.assertNotIn(SECRET.encode(), body, what)
        self.assertEqual([name for name in headers if name.lower().startswith("access-control-")], [], what)


def fake_handler(port, pairs):
    headers = Message()
    for name, value in pairs:
        headers[name] = value
    return types.SimpleNamespace(headers=headers, server=types.SimpleNamespace(server_address=("127.0.0.1", port)))


class CheckTest(unittest.TestCase):
    """The rules on their own, without a server."""

    def rule(self, pairs, mutating=False, port=5000):
        refused = security.check(fake_handler(port, pairs), mutating)
        if refused is None:
            return None
        self.assertIsInstance(refused, ListlarkError)
        self.assertEqual(refused.code, "forbidden")
        return refused.params["rule"]

    def test_the_page_itself_may_read(self):
        self.assertIsNone(self.rule([("Host", "127.0.0.1:5000")]))
        self.assertIsNone(self.rule([("Host", "127.0.0.1:5000"), ("Origin", "http://127.0.0.1:5000"),
                                     ("Sec-Fetch-Site", "same-origin")]))
        self.assertIsNone(self.rule([("Host", "127.0.0.1:5000"), ("Sec-Fetch-Site", "none")]))

    def test_one_address_only(self):
        self.assertEqual(security.HOSTS, ("127.0.0.1",))
        self.assertEqual(security.authorities(5000), ["127.0.0.1:5000"])
        self.assertEqual(security.origins(5000), ["http://127.0.0.1:5000"])

    def test_host_must_be_this_server(self):
        for host in ("evil.example:5000", "evil.example", "127.0.0.1", "localhost", "127.0.0.1:5001", "127.0.0.2:5000",
                     "127.0.0.1:5000.evil.example", "evil.example:5000@127.0.0.1:5000", "[::1]:5000", "0.0.0.0:5000",
                     "127.0.0.1:05000", "", "localhost:5000", "LOCALHOST:5000", "localhost.:5000",
                     "localhost.localdomain:5000"):
            self.assertEqual(self.rule([("Host", host)]), "host", host)
        # The other name of this computer is another site for the browser: nothing is answered under it, whatever
        # the request says about where it comes from
        for more in ([("Origin", "http://localhost:5000")], [("Sec-Fetch-Site", "same-origin")],
                     [("Origin", "http://127.0.0.1:5000")]):
            self.assertEqual(self.rule([("Host", "localhost:5000"), *more]), "host", more)
            self.assertEqual(self.rule([("Host", "localhost:5000"), ("X-Listlark-Request", "1"), *more], mutating=True),
                             "host", more)
        self.assertEqual(self.rule([]), "host")
        self.assertEqual(self.rule([("Host", "127.0.0.1:5000"), ("Host", "evil.example")]), "host")
        self.assertEqual(self.rule([("Host", "127.0.0.1:5000"), ("Host", "127.0.0.1:5000")]), "host")

    def test_the_default_port_may_be_left_out(self):
        self.assertIsNone(self.rule([("Host", "127.0.0.1")], port=80))
        self.assertIsNone(self.rule([("Host", "127.0.0.1:80"), ("Origin", "http://127.0.0.1")], port=80))
        self.assertEqual(self.rule([("Host", "evil.example")], port=80), "host")
        self.assertEqual(self.rule([("Host", "localhost")], port=80), "host")

    def test_origin_must_be_the_page(self):
        host = ("Host", "127.0.0.1:5000")
        for origin in ("null", EVIL, "http://evil.example:5000", "http://127.0.0.1:5001", "http://localhost:5001",
                       "https://127.0.0.1:5000", "http://127.0.0.1", "http://127.0.0.1:5000/", "file://",
                       "http://127.0.0.1:5000.evil.example", "http://evil.example#http://127.0.0.1:5000"):
            self.assertEqual(self.rule([host, ("Origin", origin)]), "origin", origin)
        self.assertEqual(self.rule([host, ("Origin", "http://127.0.0.1:5000"), ("Origin", EVIL)]), "origin")
        self.assertIsNone(self.rule([host, ("Origin", "http://127.0.0.1:5000")]))
        self.assertEqual(self.rule([host, ("Origin", "http://localhost:5000")]), "origin")

    def test_fetch_site_must_be_the_page_or_the_user(self):
        host = ("Host", "127.0.0.1:5000")
        for site in ("cross-site", "same-site", "other", "same-origin, none"):
            self.assertEqual(self.rule([host, ("Sec-Fetch-Site", site)]), "fetch_site", site)
        self.assertEqual(self.rule([host, ("Sec-Fetch-Site", "none"), ("Sec-Fetch-Site", "cross-site")]), "fetch_site")
        for site in ("same-origin", "none", "Same-Origin"):
            self.assertIsNone(self.rule([host, ("Sec-Fetch-Site", site)]), site)

    def test_changes_need_the_header_and_a_proven_origin(self):
        host, origin = ("Host", "127.0.0.1:5000"), ("Origin", "http://127.0.0.1:5000")
        mark = ("X-Listlark-Request", "1")
        self.assertIsNone(self.rule([host, origin, mark], mutating=True))
        self.assertIsNone(self.rule([host, mark, ("Sec-Fetch-Site", "same-origin")], mutating=True))
        self.assertEqual(self.rule([host, origin], mutating=True), "request_header")
        for value in ("0", "true", "", "11", "1, 1"):
            self.assertEqual(self.rule([host, origin, ("X-Listlark-Request", value)], mutating=True), "request_header")
        self.assertEqual(self.rule([host, origin, mark, mark], mutating=True), "request_header")
        # Without Origin only the browser's own word counts; "none" (typed by the user) is not enough to change things
        self.assertEqual(self.rule([host, mark], mutating=True), "origin")
        self.assertEqual(self.rule([host, mark, ("Sec-Fetch-Site", "none")], mutating=True), "origin")
        # The origin has to be the very address the request is sent to
        self.assertEqual(self.rule([host, ("Origin", "http://localhost:5000"), mark], mutating=True), "origin")
        self.assertEqual(self.rule([host, ("Origin", "null"), mark], mutating=True), "origin")
        self.assertEqual(self.rule([host, ("Origin", EVIL), mark], mutating=True), "origin")
        self.assertEqual(self.rule([host, origin, mark, ("Sec-Fetch-Site", "cross-site")], mutating=True), "fetch_site")


class MovedTest(unittest.TestCase):
    """Whoever asks for the page under the other name of this computer is sent to its one address."""

    def moved(self, pairs, method="GET", path="/", port=5000):
        return security.moved(fake_handler(port, pairs), method, path)

    def test_the_page_under_the_other_name(self):
        for host in ("localhost:5000", "LocalHost:5000"):
            for path in ("/", "/index.html"):
                self.assertEqual(self.moved([("Host", host)], path=path), "http://127.0.0.1:5000/", (host, path))
        self.assertEqual(self.moved([("Host", "localhost:5000"), ("Sec-Fetch-Site", "none")]), "http://127.0.0.1:5000/")
        self.assertEqual(self.moved([("Host", "localhost")], port=80), "http://127.0.0.1:80/")
        self.assertEqual(self.moved([("Host", "localhost:80")], port=80), "http://127.0.0.1:80/")

    def test_only_the_page(self):
        host = [("Host", "localhost:5000")]
        for path in ("/app.js", "/api/health", "/api/almacen", "/files/cv", "/INDEX.HTML", "/index.html/", "//", ""):
            self.assertIsNone(self.moved(host, path=path), path)
        for method in ("POST", "PUT", "DELETE", "HEAD", "OPTIONS"):
            self.assertIsNone(self.moved(host, method=method), method)

    def test_only_that_name_and_this_port(self):
        for host in ("127.0.0.1:5000", "localhost:5001", "localhost", "evil.example:5000", "evil.example",
                     "localhost.evil.example:5000", "localhost:5000.evil.example", "[::1]:5000", "localhost.:5000", ""):
            self.assertIsNone(self.moved([("Host", host)]), host)
        self.assertIsNone(self.moved([]))
        self.assertIsNone(self.moved([("Host", "localhost:5000"), ("Host", "localhost:5000")]))
        self.assertIsNone(self.moved([("Host", "localhost:5000"), ("Host", "evil.example")]))

    def test_never_for_a_request_another_site_makes(self):
        host = ("Host", "localhost:5000")
        for origin in ("null", EVIL, "http://evil.example:5000", "http://localhost:5001", "https://localhost:5000"):
            self.assertIsNone(self.moved([host, ("Origin", origin)]), origin)
        for site in ("cross-site", "same-site", "other"):
            self.assertIsNone(self.moved([host, ("Sec-Fetch-Site", site)]), site)
        self.assertIsNone(self.moved([host, ("Sec-Fetch-Site", "none"), ("Sec-Fetch-Site", "none")]))
        self.assertIsNone(self.moved([host, ("Origin", "http://localhost:5000"), ("Origin", EVIL)]))


class HostTest(ServerCase):
    PATHS = ("/", "/index.html", "/app.js", "/api/health", "/api/items", "/files/cv", "/nothing")

    def test_the_own_address_is_answered(self):
        for path in ("/", "/app.js", "/api/health", "/api/items"):
            self.assertEqual(self.request("GET", path, host=f"127.0.0.1:{self.port}")[0], 200, path)

    def test_the_page_under_the_other_name_is_sent_to_its_one_address(self):
        for host in (f"localhost:{self.port}", f"LocalHost:{self.port}"):
            for path in ("/", "/index.html", "/?a=1", "/index.html?next=//evil.example"):
                for headers in (None, {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"}):
                    status, answer_headers, body = self.request("GET", path, headers, host=host)
                    self.assertEqual((status, answer_headers["Location"], body),
                                     (302, f"http://127.0.0.1:{self.port}/", b""), (host, path))
                    self.assertEqual(answer_headers["Cache-Control"], "no-store")
                    self.assertEqual(answer_headers["X-Content-Type-Options"], "nosniff")
                    self.assertNotIn("Set-Cookie", answer_headers)

    def test_nothing_else_is_answered_under_the_other_name(self):
        host = f"localhost:{self.port}"
        for path in ("/app.js", "/app.css", "/api/health", "/api/items", "/files/cv", "/nothing", "/INDEX.HTML"):
            self.assertRefused(self.request("GET", path, host=host), path)
        # Nor the page, to a request that another site makes
        for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": EVIL}, {"Origin": "null"},
                        {"Sec-Fetch-Site": "same-site"}):
            for path in ("/", "/index.html"):
                self.assertRefused(self.request("GET", path, headers, host=host), (headers, path))
        for method, path in (("POST", "/api/items"), ("PUT", "/api/items/a"), ("DELETE", "/api/items/a"),
                             ("POST", "/")):
            self.assertRefused(self.request(method, path, self.own(Origin=f"http://{host}"), b"{}", host=host), method)
        self.assertEqual(self.calls, [])

    def test_any_other_name_is_refused_whatever_it_asks_for(self):
        """DNS rebinding: a hostile name that points to this computer still shows in Host."""
        others = ("evil.example", f"evil.example:{self.port}", "127.0.0.1", "localhost", f"127.0.0.1:{self.port + 1}",
                  f"localhost:{self.port + 1}", f"127.0.0.1.evil.example:{self.port}", f"[::1]:{self.port}",
                  f"0.0.0.0:{self.port}", "127.0.0.1:8080", f"localhost.evil.example:{self.port}",
                  f"localhost.:{self.port}")
        for host in others:
            for path in self.PATHS:
                self.assertRefused(self.request("GET", path, host=host), (host, path))
        self.assertRefused(self.request("POST", "/api/items", self.own(), b"{}", host=others[1]))
        self.assertEqual(self.calls, [])

    def test_missing_host_is_refused(self):
        for path in self.PATHS:
            self.assertRefused(self.request("GET", path, host=None), path)
        answer = self.raw(b"GET / HTTP/1.0\r\n\r\n")
        self.assertTrue(answer.startswith(b"HTTP/1.0 403 "), answer[:40])
        self.assertNotIn(SECRET.encode(), answer)

    def test_two_hosts_are_refused(self):
        self.assertRefused(self.request("GET", "/", [("Host", "evil.example")]))
        self.assertRefused(self.request("GET", "/", [("Host", self.host)]))


class OriginTest(ServerCase):
    def test_reading(self):
        cases = {
            "absent": (None, 200),
            "own address": (self.origin, 200),
            "the other name of this computer": (f"http://localhost:{self.port}", 403),
            "a file opened from disk": ("null", 403),
            "another site": (EVIL, 403),
            "another site on the same port": (f"http://evil.example:{self.port}", 403),
            "another port": (f"http://127.0.0.1:{self.port + 1}", 403),
            "another port of the same name": (f"http://localhost:{self.port + 1}", 403),
            "another scheme": (f"https://127.0.0.1:{self.port}", 403),
            "no port": ("http://127.0.0.1", 403),
        }
        for what, (origin, expected) in cases.items():
            for path in ("/", "/app.js", "/api/health", "/api/items"):
                answer = self.request("GET", path, {"Origin": origin} if origin else None)
                if expected == 200:
                    self.assertEqual(answer[0], 200, (what, path))
                else:
                    self.assertRefused(answer, (what, path))

    def test_sec_fetch_site(self):
        for site, expected in (("same-origin", 200), ("none", 200), ("same-site", 403), ("cross-site", 403),
                               ("anything", 403)):
            for path in ("/", "/app.css", "/api/items"):
                answer = self.request("GET", path, {"Sec-Fetch-Site": site})
                if expected == 200:
                    self.assertEqual(answer[0], 200, (site, path))
                else:
                    self.assertRefused(answer, (site, path))

    def test_another_page_cannot_embed_or_load_anything(self):
        """What a browser sends when another site uses the page as a frame, a script, an image or a fetch."""
        for mode, dest in (("navigate", "iframe"), ("no-cors", "script"), ("no-cors", "image"), ("cors", "empty")):
            headers = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": mode, "Sec-Fetch-Dest": dest}
            if mode == "cors":
                headers["Origin"] = EVIL
            for path in ("/", "/app.js", "/api/items", "/files/cv"):
                self.assertRefused(self.request("GET", path, headers), (dest, path))


class MutatingTest(ServerCase):
    def attempts(self):
        return (("POST", "/api/items"), ("PUT", "/api/items/a"), ("DELETE", "/api/items/a"))

    def test_the_page_may_change_things(self):
        for method, path in self.attempts():
            status, data = self.json(method, path, self.own(), b'{"a": 1}')
            self.assertEqual((status, data["method"], data["body"]), (200, method, {"a": 1}))
        self.assertEqual(len(self.calls), 3)

    def test_nothing_can_be_changed_under_the_other_name(self):
        """Two names would be two sites for the browser, whose pages would not hear of each other's changes."""
        host = f"localhost:{self.port}"
        for method, path in self.attempts():
            self.assertRefused(self.request(method, path, self.own(Origin=f"http://{host}"), b"{}", host=host), method)
        self.assertEqual(self.calls, [])

    def test_without_origin_the_browser_has_to_say_same_origin(self):
        headers = {"X-Listlark-Request": "1", "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.request("POST", "/api/items", headers, b"{}")[0], 200)

    def test_refused(self):
        cases = {
            "no request header": {"Origin": self.origin},
            "wrong request header": self.own(**{"X-Listlark-Request": "yes"}),
            "no origin at all": {"X-Listlark-Request": "1"},
            "typed by the user is not enough": {"X-Listlark-Request": "1", "Sec-Fetch-Site": "none"},
            "a file opened from disk": self.own(Origin="null"),
            "another site": self.own(Origin=EVIL),
            "another port": self.own(Origin=f"http://127.0.0.1:{self.port + 1}"),
            "the other name of the server": self.own(Origin=f"http://localhost:{self.port}"),
            "own origin, but the browser says cross-site": self.own(**{"Sec-Fetch-Site": "cross-site"}),
            "own origin, but the browser says same-site": self.own(**{"Sec-Fetch-Site": "same-site"}),
            "a plain form from another site": {"Origin": EVIL, "Content-Type": "application/x-www-form-urlencoded"},
            "a text/plain form with a JSON body": {"Origin": EVIL, "Content-Type": "text/plain"},
        }
        for what, headers in cases.items():
            for method, path in self.attempts():
                self.assertRefused(self.request(method, path, headers, b'{"roles": ["x"]}'), (what, method))
        self.assertEqual(self.calls, [], "no refused request may reach a route")

    def test_refused_before_the_route_is_even_looked_up(self):
        self.assertRefused(self.request("POST", "/api/does-not-exist", {"Origin": EVIL}, b"{}"))
        self.assertEqual(self.request("POST", "/api/does-not-exist", self.own(), b"{}")[0], 404)

    def test_a_refused_request_with_a_large_body_still_gets_its_answer(self):
        self.assertRefused(self.request("POST", "/api/items", {"Origin": EVIL}, b"x" * 300_000))
        self.assertEqual(self.calls, [])


class NoCorsTest(ServerCase):
    def test_options_is_always_refused(self):
        preflight = {"Origin": EVIL, "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "content-type, x-listlark-request",
                     "Access-Control-Request-Private-Network": "true"}
        for headers in (None, preflight, {**preflight, "Origin": self.origin}, {**preflight, "Origin": "null"}):
            for path in ("/", "/api/items", "/api/items/a", "/api/health", "*"):
                self.assertRefused(self.request("OPTIONS", path, headers), (headers, path))
        self.assertEqual(self.calls, [])

    def test_no_answer_ever_carries_a_cors_header(self):
        answers = [
            self.request("GET", "/", {"Origin": self.origin}),
            self.request("GET", "/api/items", {"Origin": self.origin}),
            self.request("GET", "/api/items", {"Origin": EVIL}),
            self.request("GET", "/api/items", {"Origin": "null"}),
            self.request("POST", "/api/items", self.own(), b"{}"),
            self.request("POST", "/api/items", self.own(Origin=EVIL), b"{}"),
            self.request("OPTIONS", "/api/items", {"Origin": self.origin}),
            self.request("GET", "/nothing", {"Origin": self.origin}),
        ]
        for status, headers, _ in answers:
            names = [name.lower() for name in headers]
            self.assertEqual([n for n in names if n.startswith("access-control-") or n == "timing-allow-origin"], [])


class BindTest(DataDirCase):
    """The server listens on 127.0.0.1 and on nothing else."""

    def setUp(self):
        super().setUp()
        quiet_log(self)

    def test_refuses_any_other_address(self):
        for host in ("0.0.0.0", "", "localhost", "::", "::1", "127.0.0.2", "192.168.1.10", "example.com"):
            with self.assertRaises(ValueError, msg=host):
                app.Server((host, 0), routes={})

    def test_binds_the_loopback_address(self):
        server = app.Server((app.HOST, 0), routes={})
        self.addCleanup(server.server_close)
        self.assertEqual(server.socket.getsockname()[0], "127.0.0.1")
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.assertGreater(server.server_port, 0)
        self.assertNotEqual(server.server_port, 8765)
        self.assertTrue(server.daemon_threads)

    def test_the_address_cannot_be_changed_behind_its_back(self):
        server = app.Server((app.HOST, 0), routes={})
        self.addCleanup(server.server_close)
        server.server_address = ("0.0.0.0", 0)
        with self.assertRaises(ValueError):
            server.server_bind()

    def test_the_host_is_not_a_setting(self):
        self.assertEqual(app.HOST, "127.0.0.1")
        self.assertEqual(list(inspect.signature(app.serve).parameters),
                         ["port", "launchd", "open_browser", "background"])
        self.configure(server={"host": "0.0.0.0", "address": "0.0.0.0", "bind": "0.0.0.0"})
        made = []

        class Fake:
            server_port = 1

            def __init__(self, address, **kwargs):
                made.append(address)

            def serve_forever(self):
                pass

            def server_close(self):
                pass

        with mock.patch.object(app, "Server", Fake), redirect_stdout(io.StringIO()):
            self.assertEqual(app.serve(port=0), 0)
        self.assertEqual(made, [("127.0.0.1", 0)])

    def test_refuses_an_inherited_socket_on_another_address(self):
        for address in ("0.0.0.0", "192.168.1.10", "127.0.0.2"):
            listener = types.SimpleNamespace(family=socket.AF_INET, getsockname=lambda: (address, 4000))
            with self.assertRaises(ValueError, msg=address):
                app.Server((app.HOST, 4000), routes={}, listener=listener)
        if socket.has_ipv6:
            other = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            self.addCleanup(other.close)
            with self.assertRaises(ValueError):
                app.Server((app.HOST, 4000), routes={}, listener=other)

    def test_a_busy_port_is_reported_not_shared(self):
        taken = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(taken.close)
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        errors = io.StringIO()
        with redirect_stderr(errors), mock.patch.object(app.webbrowser, "open") as browser:
            self.assertEqual(app.serve(port=taken.getsockname()[1], open_browser=True), 1)
        self.assertIn("in use", errors.getvalue())
        browser.assert_not_called()

    def test_the_port_is_not_shared_on_windows_either(self):
        """There "reuse address" lets a second program listen on a port that is in use: it is not asked for, and
        the port is taken for this program alone before it is bound."""
        self.assertEqual(app.WINDOWS, os.name == "nt")
        self.assertEqual(app.Server.allow_reuse_address, os.name != "nt")
        self.assertFalse(app.Server.allow_reuse_port)

        listener = mock.Mock()
        with mock.patch.object(socket, "SO_EXCLUSIVEADDRUSE", 0xFFFB, create=True):
            app.take_port_alone(listener)
        listener.setsockopt.assert_called_once_with(socket.SOL_SOCKET, 0xFFFB, 1)

        steps = []

        def port_of(sock):
            try:
                steps.append(sock.getsockname()[1])
            except OSError:                 # what Windows answers when it has none yet
                steps.append(0)

        with mock.patch.object(app, "WINDOWS", True), mock.patch.object(app, "take_port_alone", side_effect=port_of):
            server = app.Server((app.HOST, 0), routes={})
            self.addCleanup(server.server_close)
        self.assertEqual(steps, [0], "asked once, before the socket has a port")
        self.assertGreater(server.server_port, 0)

    def test_elsewhere_the_port_is_taken_as_always(self):
        with mock.patch.object(app, "WINDOWS", False), mock.patch.object(app, "take_port_alone") as alone:
            server = app.Server((app.HOST, 0), routes={})
            self.addCleanup(server.server_close)
        alone.assert_not_called()

    def test_a_port_that_is_not_a_port_is_refused(self):
        for port in (70000, -1, "80", True):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(app.serve(port=port), 1, port)


class LaunchdTest(DataDirCase):
    """Started by macOS on demand: it takes the socket that is already open and stops when nobody uses it."""

    def setUp(self):
        super().setUp()
        quiet_log(self)

    def listener(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(5)
        return listener

    def test_no_sockets_when_the_system_library_is_not_there(self):
        with mock.patch.object(ctypes, "CDLL", side_effect=OSError):
            self.assertEqual(app.launchd_sockets(), [])
        with mock.patch.object(ctypes, "CDLL", return_value=types.SimpleNamespace()):
            self.assertEqual(app.launchd_sockets(), [])

    def test_a_python_without_ctypes_can_still_run_the_server(self):
        """Some builds of Python lack it; only the hand-over of sockets by macOS needs it."""
        self.assertFalse(hasattr(app, "ctypes"), "ctypes must not be imported when the module is")
        with mock.patch.dict(sys.modules, {"ctypes": None}):        # what makes `import ctypes` fail
            self.assertEqual(app.launchd_sockets(), [])
            with mock.patch.object(app, "Server") as server, redirect_stdout(io.StringIO()):
                self.assertEqual(app.serve(port=0, launchd=True), 0)
        self.assertIsNone(server.call_args.kwargs["listener"])

    def test_no_sockets_when_not_started_by_the_system(self):
        def activate(name, descriptors, count):
            return 3        # what macOS answers to a program it did not start

        with mock.patch.object(ctypes, "CDLL", return_value=types.SimpleNamespace(launch_activate_socket=activate)):
            self.assertEqual(app.launchd_sockets(), [])

    def test_takes_the_sockets_the_system_hands_over(self):
        listener = self.listener()
        self.addCleanup(listener.close)
        handed = (ctypes.c_int * 1)(socket.dup(listener.fileno()))
        freed = []

        def activate(name, descriptors, count):
            self.assertEqual(name, b"Listeners")
            pointer = ctypes.cast(handed, ctypes.POINTER(ctypes.c_int))
            ctypes.memmove(ctypes.addressof(descriptors._obj), ctypes.addressof(pointer), ctypes.sizeof(pointer))
            count._obj.value = 1
            return 0

        library = types.SimpleNamespace(launch_activate_socket=activate, free=freed.append)
        with mock.patch.object(ctypes, "CDLL", return_value=library):
            sockets = app.launchd_sockets()
        self.assertEqual(len(sockets), 1)
        self.addCleanup(sockets[0].close)
        self.assertEqual(sockets[0].getsockname(), listener.getsockname())
        self.assertEqual(len(freed), 1)

    def test_serves_on_the_inherited_socket_and_watches_for_idleness(self):
        listener = self.listener()
        port = listener.getsockname()[1]
        servers, watched = [], threading.Event()

        class Kept(app.Server):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, routes={}, **kwargs)
                servers.append(self)

        with mock.patch.object(app, "launchd_sockets", return_value=[listener]), \
                mock.patch.object(app, "Server", Kept), \
                mock.patch.object(app, "watch_idle", side_effect=lambda server: watched.set()), \
                mock.patch.object(app.webbrowser, "open") as browser:
            result = []
            thread = threading.Thread(target=lambda: result.append(app.serve(port=1, launchd=True)), daemon=True)
            thread.start()
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            connection.request("GET", "/api/health")
            answer = connection.getresponse()
            self.assertEqual((answer.status, json.loads(answer.read())["app"]), (200, "listlark"))
            connection.close()
            self.assertTrue(watched.wait(5))
            self.assertEqual(servers[0].server_port, port, "the port is the one of the socket, not the one asked for")
            servers[0].shutdown()
            thread.join(5)
        self.assertEqual(result, [0])
        browser.assert_not_called()

    def test_without_an_inherited_socket_it_opens_its_own_and_does_not_watch(self):
        servers = []

        class Kept(app.Server):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, routes={}, **kwargs)
                servers.append(self)

            def serve_forever(self, poll_interval=0.5):
                pass

        with mock.patch.object(app, "launchd_sockets", return_value=[]), mock.patch.object(app, "Server", Kept), \
                mock.patch.object(app, "watch_idle") as watch, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(app.serve(port=0, launchd=True), 0)
        watch.assert_not_called()
        self.assertEqual(servers[0].server_address[0], "127.0.0.1")
        self.assertIn(f"http://127.0.0.1:{servers[0].server_port}", out.getvalue())

    def test_opens_the_browser_only_when_asked(self):
        class Quick(app.Server):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, routes={}, **kwargs)

            def serve_forever(self, poll_interval=0.5):
                time.sleep(0.05)

        with mock.patch.object(app, "Server", Quick), redirect_stdout(io.StringIO()), \
                mock.patch.object(app.webbrowser, "open") as browser:
            app.serve(port=0)
            browser.assert_not_called()
            app.serve(port=0, open_browser=True)
            time.sleep(0.05)
        self.assertEqual(browser.call_count, 1)
        self.assertRegex(browser.call_args.args[0], r"^http://127\.0\.0\.1:\d+$")


class IdleTest(DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.server = types.SimpleNamespace(last_use=time.monotonic() - 16 * 60, stopped=0)
        self.server.shutdown = lambda: setattr(self.server, "stopped", self.server.stopped + 1)

    def test_stops_after_the_minutes_in_the_settings(self):
        self.assertTrue(app.should_stop(self.server))
        self.server.last_use = time.monotonic() - 14 * 60
        self.assertFalse(app.should_stop(self.server))
        self.configure(server={"idle_shutdown_minutes": 5})
        self.assertTrue(app.should_stop(self.server))

    def test_never_stops_while_something_is_at_work(self):
        for at_work in ("sync", "scoring.runner", "replies.runner", "schedule.runner"):
            with mock.patch(f"listlark.{at_work}.is_running", return_value=True):
                self.assertTrue(app.busy(), at_work)
                self.assertFalse(app.should_stop(self.server), at_work)
            self.assertFalse(app.busy())
            self.assertTrue(app.should_stop(self.server))

    def test_can_be_switched_off(self):
        for minutes in (0, None, -3, "15", True):
            self.configure(server={"idle_shutdown_minutes": minutes})
            self.assertIsNone(app.idle_seconds_allowed(), minutes)
            self.assertFalse(app.should_stop(self.server), minutes)

    def test_the_watcher_stops_the_server_once(self):
        self.server.last_use = time.monotonic()
        naps = []

        def nap(seconds):
            naps.append(seconds)
            if len(naps) == 3:
                self.server.last_use = time.monotonic() - 3600

        with mock.patch.object(app.time, "sleep", nap):
            app.watch_idle(self.server)
        self.assertEqual(naps, [30, 30, 30])
        self.assertEqual(self.server.stopped, 1)

    def test_every_request_counts_as_use(self):
        server = app.Server((app.HOST, 0), routes={})
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            server.last_use = 0
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            connection.request("GET", "/api/health")
            connection.getresponse().read()
            connection.close()
            self.assertGreater(server.last_use, 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    unittest.main()
