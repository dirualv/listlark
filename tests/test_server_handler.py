"""One request through the server: routes, bodies, errors, headers and the log."""

import json
import socket
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from listlark import __version__, config, paths
from listlark.errors import ListlarkError
from listlark.server import handler, static

from .support import error
from .test_server_security import EVIL, SECRET, ServerCase

COMMON = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class FindRouteTest(unittest.TestCase):
    def setUp(self):
        self.routes = {("GET", "/api/items"): "list", ("PUT", "/api/items/<key>"): "put",
                       ("GET", "/api/items/<key>/parts/<part>"): "part", ("GET", "/api/a.b"): "dot"}

    def test_exact_and_named_parts(self):
        self.assertEqual(handler.find_route(self.routes, "GET", "/api/items"), ("list", {}))
        self.assertEqual(handler.find_route(self.routes, "PUT", "/api/items/tracking-notes"),
                         ("put", {"key": "tracking-notes"}))
        self.assertEqual(handler.find_route(self.routes, "GET", "/api/items/a/parts/b"),
                         ("part", {"key": "a", "part": "b"}))

    def test_named_parts_are_decoded(self):
        self.assertEqual(handler.find_route(self.routes, "PUT", "/api/items/a%20b%2Fc")[1], {"key": "a b/c"})
        self.assertEqual(handler.find_route(self.routes, "PUT", "/api/items/%ff"), (None, None))

    def test_no_match(self):
        for method, path in (("POST", "/api/items"), ("GET", "/api/items/"), ("PUT", "/api/items/a/b"),
                             ("PUT", "/api/items/"), ("PUT", "/api/items"), ("GET", "/api/items/a/parts/"),
                             ("GET", "/api/aXb"), ("GET", "/api/ITEMS"), ("GET", "/api/items/../items")):
            self.assertEqual(handler.find_route(self.routes, method, path), (None, None), (method, path))

    def test_a_pattern_is_not_its_own_address(self):
        self.assertEqual(handler.find_route(self.routes, "PUT", "/api/items/<key>"), ("put", {"key": "<key>"}))


class RoutesTest(ServerCase):
    def test_health(self):
        status, headers, body = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "app": "listlark", "version": __version__})
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")

    def test_many_requests_at_the_same_instant(self):
        """What several windows opened at once ask for: none may be turned down."""
        together, answers = threading.Barrier(48), []

        def ask():
            together.wait()
            try:
                answers.append(self.request("GET", "/api/health")[0])
            except OSError as e:
                answers.append(repr(e))

        threads = [threading.Thread(target=ask) for _ in range(together.parties)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(answers, [200] * len(threads))

    def test_health_is_only_a_get(self):
        self.assertEqual(self.request("POST", "/api/health", self.own(), b"{}")[0], 404)

    def test_a_route_gets_the_request(self):
        status, data = self.json("GET", "/api/items?page=2&q=a%20b&empty=&page=3")
        self.assertEqual(status, 200)
        self.assertEqual(data["query"], {"page": "3", "q": "a b", "empty": ""})
        self.assertEqual(data["body"], {})
        request = self.calls[0]
        self.assertEqual((request.method, request.path, request.params), ("GET", "/api/items", {}))
        self.assertEqual(request.header("Host"), self.host)
        self.assertEqual(request.header("X-Missing"), "")
        self.assertEqual(request.header("X-Missing", None), None)

    def test_named_parts_reach_the_route_decoded(self):
        status, data = self.json("PUT", "/api/items/tracking-notes%20x", self.own(), b'{"valor": "a"}')
        self.assertEqual((status, data["params"], data["body"]), (200, {"key": "tracking-notes x"}, {"valor": "a"}))
        status, data = self.json("DELETE", "/api/items/k", self.own())
        self.assertEqual((status, data["method"], data["body"]), (200, "DELETE", {}))

    def test_the_status_of_the_route_is_the_status_of_the_answer(self):
        self.routes[("POST", "/api/start")] = lambda request: (202, {"state": "started"})
        self.routes[("POST", "/api/busy")] = lambda request: (409, {**error("busy"), "extra": 1})
        self.assertEqual(self.json("POST", "/api/start", self.own(), b"{}"), (202, {"state": "started"}))
        self.assertEqual(self.json("POST", "/api/busy", self.own(), b"{}"), (409, {**error("busy"), "extra": 1}))

    def test_answers_are_utf8_json(self):
        self.routes[("GET", "/api/words")] = lambda request: (200, {"text": "señal — 日本"})
        status, headers, body = self.request("GET", "/api/words")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertIn("señal — 日本".encode("utf-8"), body)
        self.assertEqual(int(headers["Content-Length"]), len(body))

    def test_text_with_half_a_character_is_still_answered(self):
        """A title cut in the middle of an emoji (it happens in what the job sites send) must not become an error."""
        self.routes[("GET", "/api/words")] = lambda request: (200, {"titulo": "Night Nurse \ud83d", "ok": "señal"})
        with self.assertNoLogs("listlark.server", level="ERROR"):
            status, headers, body = self.request("GET", "/api/words")
        self.assertEqual((status, json.loads(body)), (200, {"titulo": "Night Nurse ?", "ok": "señal"}))
        self.assertEqual(int(headers["Content-Length"]), len(body))

    def test_the_page_asked_for_under_the_other_name_is_sent_on_before_anything_else(self):
        boots = []
        self.server.boot = lambda: boots.append(1) or {"store": {}}
        status, headers, body = self.request("GET", "/?q=1", host=f"localhost:{self.port}")
        self.assertEqual((status, headers["Location"], body), (302, f"http://127.0.0.1:{self.port}/", b""))
        self.assertEqual(boots, [], "the data of the page is not even prepared")
        for name, value in static.COMMON_HEADERS.items():
            self.assertEqual(headers[name], value)
        self.assertNotIn("Content-Security-Policy", headers)

    def test_unknown_routes(self):
        for method, path, headers, body in (
                ("GET", "/api/nothing", None, None), ("GET", "/api", None, None), ("GET", "/api/", None, None),
                ("GET", "/api/items/", None, None), ("GET", "/api/items/a", None, None),
                ("POST", "/api/nothing", self.own(), b"{}"), ("PUT", "/api/items", self.own(), b"{}"),
                ("DELETE", "/api/items", self.own(), None), ("POST", "/", self.own(), b"{}"),
                ("PUT", "/app.js", self.own(), b"{}"), ("DELETE", "/index.html", self.own(), None),
                ("GET", "/API/items", None, None), ("GET", "/api/items%2F", None, None)):
            status, data = self.json(method, path, headers, body)
            self.assertEqual((status, data), (404, error("not_found")), (method, path))
        self.assertEqual(self.calls, [])

    def test_an_absolute_address_is_not_a_path(self):
        for target in (f"http://127.0.0.1:{self.port}/api/items", "//evil.example/api/items", "api/items", "*"):
            answer = self.raw(f"GET {target} HTTP/1.1\r\nHost: {self.host}\r\n\r\n".encode())
            self.assertTrue(answer.startswith(b"HTTP/1.0 404 "), (target, answer[:60]))
        self.assertEqual(self.calls, [])

    def test_routes_are_read_at_every_request(self):
        self.assertEqual(self.request("GET", "/api/late")[0], 404)
        self.routes[("GET", "/api/late")] = lambda request: (200, {})
        self.assertEqual(self.request("GET", "/api/late")[0], 200)


class BodyTest(ServerCase):
    def post(self, body, headers=None, path="/api/items"):
        return self.json("POST", path, self.own(**(headers or {})), body)

    def test_an_object(self):
        status, data = self.post('{"roles": ["Data Analyst"], "ñ": "é"}'.encode("utf-8"))
        self.assertEqual((status, data["body"]), (200, {"roles": ["Data Analyst"], "ñ": "é"}))

    def test_no_body_is_an_empty_object(self):
        self.assertEqual(self.post(b"")[1]["body"], {})
        self.assertEqual(self.post(None)[1]["body"], {})

    def test_only_objects(self):
        for body in (b"[]", b'[{"a": 1}]', b'"text"', b"3", b"null", b"true", b" "):
            self.assertEqual(self.post(body), (400, error("bad_request")), body)
        self.assertEqual(self.calls, [])

    def test_not_json(self):
        for body in (b"{", b"roles=a&b=c", b"{'a': 1}", b'{"a": 1} trailing', b"\xff\xfe{}", b'{"a": "\xff"}',
                     b"<xml/>"):
            self.assertEqual(self.post(body), (400, error("bad_request")), body)
        self.assertEqual(self.calls, [])

    def test_too_deep_is_a_bad_request_not_a_crash(self):
        def nested(levels, opening=b'{"a":', closing=b"}"):
            return opening * levels + b"1" + closing * levels

        self.assertEqual(self.post(b"[" * 90_000), (400, error("bad_request")))
        for levels in (15_000, handler.MAX_DEPTH + 1):      # one Python cannot always read, and one that it can
            self.assertEqual(self.post(nested(levels)), (400, error("bad_request")), levels)
        self.assertEqual(self.post(b'{"a":' + nested(handler.MAX_DEPTH, b"[", b"]") + b"}"), (400, error("bad_request")))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.post(nested(handler.MAX_DEPTH))[0], 200)
        self.assertEqual(self.post(b'{"a":' + nested(handler.MAX_DEPTH - 1, b"[", b"]") + b"}")[0], 200)
        self.assertEqual(self.request("GET", "/api/health")[0], 200)

    def test_the_limit(self):
        def body_of(size):
            return b'{"a": "' + b"x" * (size - 9) + b'"}'

        self.assertEqual(len(body_of(handler.MAX_BODY)), 100_000)
        self.assertEqual(self.post(body_of(100_000))[0], 200)
        self.assertEqual(self.post(body_of(100_001)), (400, error("bad_request")))
        self.assertEqual(self.post(body_of(2_000_000)), (400, error("bad_request")))
        self.assertEqual(len(self.calls), 1)

    def test_a_route_may_declare_a_larger_limit(self):
        @handler.max_body(300_000)
        def big(request):
            return 200, {"size": len(request.json()["valor"])}

        def other(request):
            return 200, {}

        other.max_body = 50
        self.routes[("PUT", "/api/big/<key>")] = big
        self.routes[("POST", "/api/small")] = other
        body = json.dumps({"valor": "x" * 250_000}).encode()
        self.assertEqual(self.json("PUT", "/api/big/k", self.own(), body), (200, {"size": 250_000}))
        self.assertEqual(self.json("PUT", "/api/big/k", self.own(), json.dumps({"valor": "x" * 300_000}).encode())[0],
                         400)
        self.assertEqual(self.post(body)[0], 400, "the larger limit is only for that route")
        self.assertEqual(self.post(b'{"a": "' + b"x" * 60 + b'"}', path="/api/small")[0], 400)

    def test_a_body_far_too_large_is_not_read(self):
        """Only the size is announced: the server answers without waiting for the rest."""
        request = (f"POST /api/items HTTP/1.1\r\nHost: {self.host}\r\nOrigin: {self.origin}\r\n"
                   f"X-Listlark-Request: 1\r\nContent-Length: 999999999\r\n\r\n").encode()
        answer = self.raw(request + b"{", half_close=False)
        self.assertTrue(answer.startswith(b"HTTP/1.0 400 "), answer[:60])
        self.assertEqual(self.calls, [])

    def test_a_length_that_is_not_a_number(self):
        for length in ("abc", "-1", "1e3", "12 34", "0x10", "", "²"):
            status, data = self.json("POST", "/api/items", self.own(**{"Content-Length": length}))
            self.assertEqual((status, data), (400, error("bad_request")), length)
        pairs = [*self.own().items(), ("Content-Length", "2"), ("Content-Length", "2")]
        self.assertEqual(self.request("POST", "/api/items", pairs, b"{}")[0], 400)
        self.assertEqual(self.calls, [])

    def test_a_body_sent_in_pieces_is_refused(self):
        status, data = self.json("POST", "/api/items", self.own(**{"Transfer-Encoding": "chunked"}))
        self.assertEqual((status, data), (400, error("bad_request")))

    def test_a_body_cut_short(self):
        request = (f"POST /api/items HTTP/1.1\r\nHost: {self.host}\r\nOrigin: {self.origin}\r\n"
                   f"X-Listlark-Request: 1\r\nContent-Length: 50\r\n\r\n").encode()
        answer = self.raw(request + b'{"a": 1}')
        self.assertTrue(answer.startswith(b"HTTP/1.0 400 "), answer[:60])
        self.assertEqual(self.calls, [])

    def test_a_get_never_reads_a_body(self):
        status, data = self.json("GET", "/api/items", None, b"[1, 2, 3]")
        self.assertEqual((status, data["body"]), (200, {}))


class ErrorsTest(ServerCase):
    """An error is answered as its code and its details, whatever was asked for: the page puts it into words."""

    def test_an_unexpected_error_is_answered_and_logged(self):
        def broken(request):
            raise RuntimeError("the disk is full")

        self.routes[("GET", "/api/broken")] = broken
        with self.assertLogs("listlark.server", level="ERROR") as logs:
            status, headers, body = self.request("GET", "/api/broken?token=abc")
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body), error("unexpected", detail="the disk is full"))
        self.assertIn("Traceback", logs.output[0])
        self.assertIn("RuntimeError: the disk is full", logs.output[0])
        self.assertNotIn("token", logs.output[0])
        self.assertEqual(self.request("GET", "/api/health")[0], 200, "the server goes on")

    def test_what_an_unexpected_error_says_is_answered_without_the_folders_of_the_user(self):
        """The text of a file error carries the whole path: the home folder (and with it the user name), the data
        folder, the folder the app runs from. The page shows it, and a screenshot of it ends up in a bug report."""
        places = {"home": Path.home() / "Documents" / "cv.pdf", "data": paths.data_dir() / "data" / "offers.json",
                  "app": paths.package_dir().parent / "listlark" / "sync.py"}

        def broken(request):
            place = places[request.query["where"]]
            raise PermissionError(13, "Permission denied", str(place))

        self.routes[("GET", "/api/broken")] = broken
        for where, shown in (("home", "~"), ("data", "<data>"), ("app", "<app>")):
            with self.assertLogs("listlark.server", level="ERROR"):      # the log has its own test (test_core)
                status, headers, body = self.request("GET", f"/api/broken?where={where}")
            said = json.loads(body)["error"]["params"]["detail"]
            self.assertEqual(status, 500)
            self.assertTrue(said.startswith(f"[Errno 13] Permission denied: '{shown}"), said)
            for folder in (Path.home(), paths.data_dir(), paths.package_dir().parent):
                self.assertNotIn(str(folder), body.decode(), where)

    def test_an_error_without_words_is_named_by_its_type(self):
        def broken(request):
            raise KeyError

        self.routes[("GET", "/api/broken")] = broken
        with self.assertLogs("listlark.server", level="ERROR"):
            self.assertEqual(self.json("GET", "/api/broken"), (500, error("unexpected", detail="KeyError")))

    def test_a_route_may_raise_the_errors_the_server_knows(self):
        def raising(code, **details):
            def route(request):
                raise ListlarkError(code, **details)
            return route

        for code, expected in (("not_found", 404), ("bad_request", 400), ("forbidden", 403)):
            self.routes[("GET", f"/api/{code}")] = raising(code)
            self.assertEqual(self.json("GET", f"/api/{code}"), (expected, error(code)))
        self.routes[("GET", "/api/other")] = raising("config_unreadable", file="config.json")
        self.routes[("GET", "/api/odd")] = raising("odd", where=Path("a"), count=3, nothing=None)
        with self.assertLogs("listlark.server", level="ERROR"):
            self.assertEqual(self.json("GET", "/api/other"), (500, error("config_unreadable", file="config.json")))
            self.assertEqual(self.json("GET", "/api/odd"), (500, error("odd", where="a", count=3, nothing=None)),
                             "whatever its details are")

    def test_a_refusal_keeps_its_rule_for_the_log(self):
        with self.assertLogs("listlark.server", level="WARNING") as logs:
            answers = [self.json("GET", "/api/items", {"Origin": EVIL}),
                       self.json("GET", "/api/items", host="evil.example"),
                       self.json("GET", "/api/items", {"Sec-Fetch-Site": "cross-site"}),
                       self.json("POST", "/api/items", {"Origin": self.origin}, b"{}"),
                       self.json("OPTIONS", "/api/items", {"Origin": EVIL})]
        self.assertEqual(answers, [(403, error("forbidden"))] * 5)
        self.assertEqual([record.getMessage() for record in logs.records], [
            "Refused GET /api/items (origin)", "Refused GET /api/items (host)",
            "Refused GET /api/items (fetch_site)", "Refused POST /api/items (request_header)",
            "Refused OPTIONS /api/items (options)"])
        self.assertEqual(self.calls, [])

    def test_a_route_that_answers_nonsense(self):
        self.routes[("GET", "/api/none")] = lambda request: None
        self.routes[("GET", "/api/set")] = lambda request: (200, {1, 2})
        with self.assertLogs("listlark.server", level="ERROR"):
            self.assertEqual(self.request("GET", "/api/none")[0], 500)
            self.assertEqual(self.request("GET", "/api/set")[0], 500)

    def test_failing_routes_and_boot_data(self):
        def failing():
            raise OSError("cannot read")

        self.server.routes = failing
        with self.assertLogs("listlark.server", level="ERROR"):
            self.assertEqual(self.json("GET", "/api/items"), (500, error("unexpected", detail="cannot read")))
        self.server.boot = failing
        with self.assertLogs("listlark.server", level="ERROR"):
            status, headers, body = self.request("GET", "/")
        self.assertEqual((status, json.loads(body)), (500, error("unexpected", detail="cannot read")))
        self.assertEqual(self.request("GET", "/app.js")[0], 200)

    def test_methods_nobody_handles(self):
        for method in ("PATCH", "TRACE", "CONNECT", "PROPFIND", "get"):
            status, headers, body = self.request(method, "/api/items", self.own())
            self.assertEqual((status, json.loads(body)), (501, error("bad_request")), method)
            self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        status, headers, body = self.request("HEAD", "/")
        self.assertEqual((status, body), (501, b""))
        self.assertEqual(self.calls, [])

    def test_requests_that_cannot_be_parsed(self):
        for data, expected in ((b"NONSENSE\r\n\r\n", b" 400 "), (b"GET / HTTP/9.9\r\n\r\n", b" 505 "),
                               (b"GET /a b c HTTP/1.1 extra\r\n\r\n", b" 400 "),
                               (b"GET /" + b"a" * 70_000 + b" HTTP/1.1\r\n\r\n", b" 414 "),
                               (b"GET / HTTP/1.1\r\nHost: " + b"a" * 70_000 + b"\r\n\r\n", b" 431 "),
                               (b"GET / HTTP/1.1\r\n" + b"".join(b"X-%d: 1\r\n" % i for i in range(150)) + b"\r\n",
                                b" 431 ")):
            answer = self.raw(data, half_close=False)
            head, _, body = answer.partition(b"\r\n\r\n")
            self.assertIn(expected, head.split(b"\r\n")[0], data[:30])
            self.assertEqual(json.loads(body), error("bad_request"), data[:30])
            for name, value in COMMON.items():
                self.assertIn(f"{name}: {value}".encode(), head, data[:30])
            self.assertNotIn(b"<html", answer.lower())
            self.assertNotIn(SECRET.encode(), answer)

    def test_requests_without_a_protocol_version_get_no_content(self):
        """The oldest form of HTTP has no headers: nothing to check the request by, and no protections on the answer."""
        for data in (b"GET /\r\n\r\n", b"GET /\r\nHost: " + self.host.encode() + b"\r\n\r\n",
                     b"GET /api/items\r\nHost: " + self.host.encode() + b"\r\n\r\n", b"GET /app.js\r\n\r\n"):
            answer = self.raw(data, half_close=False)
            head, _, body = answer.partition(b"\r\n\r\n")
            self.assertTrue(head.startswith(b"HTTP/1.0 400 "), data)
            self.assertEqual(json.loads(body), error("bad_request"), data)
            for name, value in COMMON.items():
                self.assertIn(f"{name}: {value}".encode(), head, data)
            self.assertNotIn(SECRET.encode(), answer)
        self.assertEqual(self.calls, [])

    def test_a_client_that_leaves_does_not_stop_the_server(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
            connection.sendall(b"GET / HTTP/1.1\r\nHost: " + self.host.encode())
        with socket.create_connection(("127.0.0.1", self.port), timeout=5):
            pass
        self.assertEqual(self.request("GET", "/api/health")[0], 200)


class DefaultsTest(unittest.TestCase):
    """Where the routes and the starting data come from when nobody replaces them."""

    def test_routes_of_the_page_and_of_the_extensions(self):
        def page(request):
            return 200, {}

        def extension(request):
            return 200, {}

        api = types.SimpleNamespace(routes=lambda: {("GET", "/api/v1/list"): page, ("GET", "/api/x/sample/data"): page},
                                    boot=lambda: {"version": "1"})
        import listlark.server

        with mock.patch.dict(sys.modules, {"listlark.server.api_v1": api}), \
                mock.patch.object(listlark.server, "api_v1", api, create=True), \
                mock.patch("listlark.extensions.routes", return_value={("GET", "/api/x/sample/data"): extension,
                                                                       ("GET", "/api/x/sample/own"): extension}):
            routes = handler.default_routes()
            self.assertEqual(handler.default_boot(), {"version": "1"})
        self.assertEqual(routes, {("GET", "/api/v1/list"): page, ("GET", "/api/x/sample/own"): extension,
                                  ("GET", "/api/x/sample/data"): page}, "an extension cannot replace a page's route")


class HeadersTest(ServerCase):
    def answers(self):
        def broken(request):
            raise RuntimeError("x")

        self.routes[("GET", "/api/broken")] = broken
        self.configure(profile={"cv": {"file": "cv.pdf", "name": "CV.pdf"}})
        paths.ensure_private_dir(paths.files_dir())
        (paths.files_dir() / "cv.pdf").write_bytes(b"%PDF-1.4 test")
        with self.assertLogs("listlark.server", level="ERROR"):
            broken_answer = self.request("GET", "/api/broken")
        return {
            "page": (200, self.request("GET", "/")),
            "script": (200, self.request("GET", "/app.js")),
            "style": (200, self.request("GET", "/app.css")),
            "download": (200, self.request("GET", "/files/cv")),
            "health": (200, self.request("GET", "/api/health")),
            "route": (200, self.request("GET", "/api/items")),
            "change": (200, self.request("POST", "/api/items", self.own(), b"{}")),
            "bad body": (400, self.request("POST", "/api/items", self.own(), b"[")),
            "wrong host": (403, self.request("GET", "/", host="evil.example")),
            "wrong origin": (403, self.request("POST", "/api/items", self.own(Origin=EVIL), b"{}")),
            "preflight": (403, self.request("OPTIONS", "/api/items", {"Origin": EVIL})),
            "no route": (404, self.request("GET", "/api/nothing")),
            "no file": (404, self.request("GET", "/nothing.js")),
            "traversal": (404, self.request("GET", "/../config.json")),
            "error": (500, broken_answer),
            "method": (501, self.request("PATCH", "/api/items")),
        }

    def test_every_kind_of_answer_carries_the_security_headers(self):
        for what, (expected, (status, headers, body)) in self.answers().items():
            self.assertEqual(status, expected, what)
            for name, value in COMMON.items():
                self.assertEqual(headers.get_all(name), [value], (what, name))
            self.assertEqual(int(headers["Content-Length"]), len(body), what)
            self.assertEqual(len(headers.get_all("Content-Type")), 1, what)
            self.assertEqual(headers["Server"], "Listlark", what)
            self.assertNotIn("python", str(headers).lower(), what)
            if expected >= 400:
                self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8", what)
                self.assertEqual(list(json.loads(body)), ["error"], what)

    def test_page_headers_only_on_pages(self):
        for what, (_, (status, headers, body)) in self.answers().items():
            for name in ("Content-Security-Policy", "X-Frame-Options", "Cross-Origin-Opener-Policy"):
                self.assertEqual(name in headers, what == "page", (what, name))

    def test_static_headers_come_from_one_place(self):
        self.assertEqual(static.COMMON_HEADERS, COMMON)
        response = static.json_response(200, {})
        self.assertEqual(response.all_headers(), {"Content-Type": "application/json; charset=utf-8",
                                                  "Content-Length": "2", **COMMON})


class LogTest(ServerCase):
    def lines(self, logs):
        return [f"{record.levelname} {record.getMessage()}" for record in logs.records]

    def test_requests_are_logged_without_their_query(self):
        with self.assertLogs("listlark.server", level="DEBUG") as logs:
            self.request("GET", "/api/items?q=private-search&token=abc")
            self.request("GET", "/?who=someone")
            self.request("POST", "/api/items", self.own(), b'{"password": "hunter2"}')
        self.assertEqual(self.lines(logs), ["INFO GET /api/items -> 200", "INFO GET / -> 200",
                                            "INFO POST /api/items -> 200"])
        self.assertNotIn("private-search", "".join(logs.output))
        self.assertNotIn("hunter2", "".join(logs.output))

    def test_polling_routes_are_logged_at_debug(self):
        def state(request):
            return 200, {}

        state.polling = True
        self.routes[("GET", "/api/state")] = state
        with self.assertLogs("listlark.server", level="DEBUG") as logs:
            self.request("GET", "/api/state")
            self.request("GET", "/api/health")
            self.request("GET", "/api/items")
        self.assertEqual(self.lines(logs), ["DEBUG GET /api/state -> 200", "DEBUG GET /api/health -> 200",
                                            "INFO GET /api/items -> 200"])

    def test_refusals_say_which_rule_but_not_what_was_sent(self):
        with self.assertLogs("listlark.server", level="DEBUG") as logs:
            self.request("GET", "/api/items?x=1", {"Origin": EVIL})
            self.request("GET", "/", host="evil.example")
            self.request("OPTIONS", "/api/items")
        self.assertEqual(self.lines(logs), [
            "WARNING Refused GET /api/items (origin)", "INFO GET /api/items -> 403",
            "WARNING Refused GET / (host)", "INFO GET / -> 403",
            "WARNING Refused OPTIONS /api/items (options)", "INFO OPTIONS /api/items -> 403"])

    def test_odd_paths_cannot_forge_log_lines(self):
        with self.assertLogs("listlark.server", level="DEBUG") as logs:
            self.raw(f"GET /a\x1b[31m\x07b\xff{'c' * 500} HTTP/1.1\r\nHost: {self.host}\r\n\r\n".encode("latin-1"))
        line = self.lines(logs)[-1]
        self.assertTrue(line.startswith("INFO GET /a?[31m?b\\xff"), line)
        self.assertLess(len(line), 260)

    def test_logger_of_the_app(self):
        self.assertEqual(handler.logger.name, "listlark.server")
        self.assertEqual(config.get("server.port"), 8765, "tests never use the default port")
        self.assertNotEqual(self.port, 8765)


if __name__ == "__main__":
    unittest.main()
