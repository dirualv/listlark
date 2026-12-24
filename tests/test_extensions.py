"""Private extensions: which ones are loaded, what they may mount, and what happens when one is broken."""

import sys
import types
import unittest
from unittest import mock

from listlark import extensions, paths
from listlark.server import handler

from .support import DataDirCase, error, quiet_log
from .test_server_security import EVIL, ServerCase

GOOD = '''
from pathlib import Path


def data(request):
    return 200, {"hello": request.query.get("who", "world")}


def save(request):
    return 201, {"id": request.params["id"], "saved": request.json()}


def register(app):
    with open(app.folder / "loaded.txt", "a") as f:
        f.write(f"{app.name} {app.log.name}\\n")
    app.route("GET", "/data", data)
    app.route("post", "/items/<id>", save)
    app.route("GET", "", data)
'''

BROKEN = {
    "syntax": "def register(app:\n",
    "at_import": "raise RuntimeError('boom')\n",
    "no_register": "x = 1\n",
    "not_callable": "register = 5\n",
    "register_fails": "def register(app):\n    app.route('GET', '/ok', lambda r: (200, {}))\n    raise KeyError('x')\n",
    "exits": "import sys\nsys.exit(3)\n",
    "bad_method": "def register(app):\n    app.route('PATCH', '/x', lambda request: (200, {}))\n",
    "bad_path": "def register(app):\n    app.route('GET', '/../../state', lambda request: (200, {}))\n",
    "no_function": "def register(app):\n    app.route('GET', '/x', None)\n",
}


class ExtensionsMixin:
    def prepare_extensions(self):
        extensions.reset()
        self.addCleanup(extensions.reset)
        self.addCleanup(self.forget_modules)

    def forget_modules(self):
        for name in [name for name in sys.modules if name.startswith("listlark_extension_")]:
            del sys.modules[name]

    def write(self, name, code=None, script=None, style=None):
        folder = paths.extensions_dir() / name
        folder.mkdir(parents=True, exist_ok=True)
        if code is not None:
            (folder / "extension.py").write_text(code, "utf-8")
        for file, content in (("main.js", script), ("style.css", style)):
            if content is not None:
                (folder / "web").mkdir(exist_ok=True)
                (folder / "web" / file).write_text(content, "utf-8")
        return folder

    def loads(self, name):
        """How many times the good extension `name` has been loaded."""
        file = paths.extensions_dir() / name / "loaded.txt"
        return len(file.read_text().splitlines()) if file.exists() else 0


class LoaderTest(ExtensionsMixin, DataDirCase):
    def setUp(self):
        super().setUp()
        quiet_log(self)
        self.prepare_extensions()

    def test_none_by_default(self):
        self.write("demo", GOOD, script="//")
        self.assertEqual(extensions.enabled(), [])
        self.assertEqual(extensions.routes(), {})
        self.assertEqual(extensions.assets(), [])
        self.assertEqual(self.loads("demo"), 0, "an extension that is not switched on is not even run")
        self.assertNotIn("listlark_extension_demo", sys.modules)

    def test_a_good_extension(self):
        folder = self.write("demo", GOOD, script="//", style="/**/")
        self.configure(extensions=["demo"])
        routes = extensions.routes()
        self.assertEqual(sorted(routes), [("GET", "/api/x/demo"), ("GET", "/api/x/demo/data"),
                                          ("POST", "/api/x/demo/items/<id>")])
        request = types.SimpleNamespace(query={"who": "me"})
        self.assertEqual(routes[("GET", "/api/x/demo/data")](request), (200, {"hello": "me"}))
        self.assertEqual((folder / "loaded.txt").read_text(), "demo listlark.extensions.demo\n")
        self.assertEqual(extensions.assets(), [{"name": "demo", "script": "/x/demo/main.js",
                                                "style": "/x/demo/style.css"}])
        self.assertIn("listlark_extension_demo", sys.modules)

    def test_what_register_receives(self):
        app = extensions.App("demo")
        self.assertEqual(app.name, "demo")
        self.assertEqual(app.folder, paths.extensions_dir() / "demo")
        self.assertEqual(app.log.name, "listlark.extensions.demo")
        self.assertEqual(app.routes, {})

    def test_assets_are_the_web_files_that_exist(self):
        self.write("both", GOOD, script="//", style="/**/")
        self.write("script_only", GOOD, script="//")
        self.write("style_only", GOOD, style="/**/")
        self.write("neither", GOOD)
        self.write("web_only", script="//")
        self.write("off", GOOD, script="//")
        self.configure(extensions=["both", "script_only", "style_only", "neither", "web_only"])
        self.assertEqual(extensions.assets(), [
            {"name": "both", "script": "/x/both/main.js", "style": "/x/both/style.css"},
            {"name": "script_only", "script": "/x/script_only/main.js", "style": None},
            {"name": "style_only", "script": None, "style": "/x/style_only/style.css"},
            {"name": "neither", "script": None, "style": None},
            {"name": "web_only", "script": "/x/web_only/main.js", "style": None},
        ])
        self.assertEqual([path for _, path in extensions.routes() if "/web_only" in path], [])

    def test_only_the_names_in_the_settings(self):
        self.write("demo", GOOD)
        self.write("other", GOOD)
        self.configure(extensions=["other"])
        self.assertEqual({path.split("/")[3] for _, path in extensions.routes()}, {"other"})
        self.assertEqual((self.loads("demo"), self.loads("other")), (0, 1))

    def test_names_that_are_not_names_are_left_out(self):
        self.write("demo", GOOD)
        outside = paths.data_dir() / "outside"
        outside.mkdir()
        (outside / "extension.py").write_text("raise SystemExit('must never run')", "utf-8")
        listed = ["../outside", "..", "Demo", "de-mo", "de mo", "", ".", "demo/../../outside", "demo\n", 5, None,
                  ["demo"], {"demo": 1}, "x" * 300, "demo"]
        self.configure(extensions=listed)
        with self.assertLogs("listlark.extensions", level="WARNING") as logs:
            self.assertEqual(extensions.enabled(), ["demo"])
        self.assertEqual(len(logs.records), len(listed) - 1)
        for record in logs.records:
            self.assertLess(len(record.getMessage()), 200)
        with self.assertNoLogs("listlark.extensions", level="WARNING"):      # said once, not at every request
            self.assertEqual(sorted(extensions.routes()), [("GET", "/api/x/demo"), ("GET", "/api/x/demo/data"),
                                                           ("POST", "/api/x/demo/items/<id>")])
        self.assertEqual(extensions.enabled(), ["demo"])

    def test_a_setting_that_is_not_a_list(self):
        self.write("demo", GOOD)
        for value in ("demo", {"demo": True}, None, 3, True):
            self.configure(extensions=value)
            self.assertEqual((extensions.enabled(), extensions.routes(), extensions.assets()), ([], {}, []), value)
        self.assertEqual(self.loads("demo"), 0)

    def test_a_name_listed_twice_is_loaded_once(self):
        self.write("demo", GOOD)
        self.configure(extensions=["demo", "demo"])
        self.assertEqual(extensions.enabled(), ["demo"])
        self.assertEqual(len(extensions.assets()), 1)
        self.assertEqual(self.loads("demo"), 1)

    def test_an_extension_that_is_not_there(self):
        self.configure(extensions=["ghost"])
        with self.assertLogs("listlark.extensions", level="WARNING") as logs:
            self.assertEqual((extensions.routes(), extensions.assets()), ({}, []))
        self.assertEqual(len(logs.records), 1, "said once")
        self.assertIn("ghost", logs.records[0].getMessage())

    def test_broken_extensions_are_logged_and_skipped(self):
        self.write("demo", GOOD, script="//")
        for name, code in BROKEN.items():
            self.write(name, code, script="//")
        names = list(BROKEN)
        self.configure(extensions=[*names[:4], "demo", *names[4:]])
        with self.assertLogs("listlark.extensions", level="ERROR") as logs:
            routes = extensions.routes()
        self.assertEqual({path.split("/")[3] for _, path in routes}, {"demo"}, "the others go on")
        self.assertEqual(len(logs.records), len(BROKEN))
        for record, name in zip(logs.records, names):
            self.assertIn(name, record.getMessage())
            self.assertIsNotNone(record.exc_info, "with the traceback, to find the mistake")
        self.assertEqual(extensions.assets(), [{"name": "demo", "script": "/x/demo/main.js", "style": None}],
                         "the page does not load the files of an extension that does not work")
        for name in BROKEN:
            self.assertNotIn(f"listlark_extension_{name}", sys.modules)

    def test_a_broken_extension_mounts_nothing_at_all(self):
        self.write("register_fails", BROKEN["register_fails"])
        self.configure(extensions=["register_fails"])
        with self.assertLogs("listlark.extensions", level="ERROR"):
            self.assertEqual(extensions.routes(), {})

    def test_loaded_once_until_its_file_changes(self):
        folder = self.write("demo", GOOD)
        self.configure(extensions=["demo"])
        for _ in range(3):
            extensions.routes()
            extensions.assets()
        self.assertEqual(self.loads("demo"), 1)
        (folder / "extension.py").write_text(GOOD + "\n# changed\n", "utf-8")
        self.assertEqual(len(extensions.routes()), 3)
        self.assertEqual(self.loads("demo"), 2)

    def test_a_broken_one_is_reported_once_and_loaded_again_when_fixed(self):
        folder = self.write("demo", BROKEN["at_import"])
        self.configure(extensions=["demo"])
        with self.assertLogs("listlark.extensions", level="ERROR") as logs:
            for _ in range(3):
                self.assertEqual(extensions.routes(), {})
        self.assertEqual(len(logs.records), 1)
        (folder / "extension.py").write_text(GOOD, "utf-8")
        self.assertEqual(len(extensions.routes()), 3)

    def test_reset_forgets_what_was_loaded(self):
        self.write("demo", GOOD)
        self.configure(extensions=["demo"])
        extensions.routes()
        extensions.reset()
        extensions.routes()
        self.assertEqual(self.loads("demo"), 2)


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.app = extensions.App("demo")

    def answer(self, request):
        return 200, {}

    def test_methods(self):
        for method in ("GET", "POST", "PUT", "DELETE", "get", "Post"):
            self.app.route(method, f"/{method.lower()}", self.answer)
        self.assertEqual(sorted(self.app.routes), [("DELETE", "/delete"), ("GET", "/get"), ("POST", "/post"),
                                                   ("PUT", "/put")])
        for method in ("PATCH", "OPTIONS", "HEAD", "TRACE", "", None, 5):
            with self.assertRaises(ValueError, msg=method):
                self.app.route(method, "/x", self.answer)

    def test_paths_stay_under_the_extension(self):
        for path in ("", "/data", "/items/<id>", "/a/b-c/d_e.json", "/items/<id>/parts/<part_2>", "/~x"):
            self.app.route("GET", path, self.answer)
        for path in ("data", "/", "/data/", "//data", "/../other", "/..", "/.", "/.hidden", "/a/../b", "/a b", "/a?b=1",
                     "/a#b", "/%2e%2e", "/a\\b", "/<id", "/<Id>", "/<1>", "/a<id>", "/ñ", None, 5, "/a\n"):
            with self.assertRaises(ValueError, msg=path):
                self.app.route("GET", path, self.answer)

    def test_it_needs_a_function(self):
        for function in (None, "answer", 5, {}):
            with self.assertRaises(ValueError):
                self.app.route("GET", "/x", function)

    def test_options_of_a_route(self):
        self.app.route("PUT", "/big", self.answer, max_body=6_000_000)
        self.app.route("GET", "/state", self.answer, polling=True)
        self.app.route("GET", "/plain", self.answer)
        big, state, plain = (self.app.routes[key] for key in (("PUT", "/big"), ("GET", "/state"), ("GET", "/plain")))
        self.assertEqual((big.max_body, big.polling), (6_000_000, False))
        self.assertEqual((getattr(state, "max_body", None), state.polling), (None, True))
        self.assertEqual(big("request"), (200, {}))
        self.assertFalse(hasattr(plain, "max_body") or hasattr(plain, "polling"))
        self.assertFalse(hasattr(self.answer, "max_body"), "the function of the extension is left as it was")


class ThroughTheServerTest(ExtensionsMixin, ServerCase):
    def setUp(self):
        super().setUp()
        self.prepare_extensions()
        self.write("demo", GOOD, script="// demo")
        self.write("off", GOOD)
        self.configure(extensions=["demo"])
        self.server.routes = extensions.routes

    def test_routes_are_mounted_under_their_extension(self):
        self.assertEqual(self.json("GET", "/api/x/demo/data?who=me"), (200, {"hello": "me"}))
        self.assertEqual(self.json("GET", "/api/x/demo"), (200, {"hello": "world"}))
        self.assertEqual(self.json("POST", "/api/x/demo/items/7", self.own(), b'{"a": 1}'),
                         (201, {"id": "7", "saved": {"a": 1}}))

    def test_nothing_outside(self):
        for method, path in (("GET", "/api/data"), ("GET", "/api/x/data"), ("GET", "/api/x/demo/nothing"),
                             ("GET", "/api/x/off/data"), ("GET", "/api/x/demo/data/"), ("GET", "/api/x/Demo/data"),
                             ("GET", "/api/x/demo/../demo/data"), ("GET", "/api/x/demo/items/7")):
            self.assertEqual(self.json(method, path), (404, error("not_found")), path)
        self.assertEqual(self.loads("off"), 0)

    def test_the_same_rules_as_every_route(self):
        self.assertRefused(self.request("GET", "/api/x/demo/data", {"Origin": EVIL}))
        self.assertRefused(self.request("GET", "/api/x/demo/data", {"Sec-Fetch-Site": "cross-site"}))
        self.assertRefused(self.request("GET", "/api/x/demo/data", host="evil.example"))
        self.assertRefused(self.request("POST", "/api/x/demo/items/7", {"Origin": self.origin}, b"{}"))
        self.assertRefused(self.request("POST", "/api/x/demo/items/7", self.own(Origin=EVIL), b"{}"))
        self.assertEqual(self.json("POST", "/api/x/demo/items/7", self.own(), b"[1]"), (400, error("bad_request")))

    def test_switching_off_takes_effect_without_a_restart(self):
        self.assertEqual(self.request("GET", "/api/x/demo/data")[0], 200)
        self.configure(extensions=[])
        self.assertEqual(self.request("GET", "/api/x/demo/data")[0], 404)
        self.assertEqual(self.request("GET", "/x/demo/main.js")[0], 404)

    def test_a_failing_route_does_not_stop_the_server(self):
        self.write("fails", "def register(app):\n    app.route('GET', '/data', lambda request: 1 / 0)\n")
        self.configure(extensions=["demo", "fails"])
        with self.assertLogs("listlark.server", level="ERROR"):
            self.assertEqual(self.request("GET", "/api/x/fails/data")[0], 500)
        self.assertEqual(self.request("GET", "/api/x/demo/data")[0], 200)

    def test_an_extension_cannot_take_a_route_of_the_page(self):
        def page(request):
            return 200, {"from": "page"}

        api = types.SimpleNamespace(routes=lambda: {("GET", "/api/x/demo/data"): page, ("GET", "/api/list"): page},
                                    boot=lambda: {})
        import listlark.server

        with mock.patch.dict(sys.modules, {"listlark.server.api_v1": api}), \
                mock.patch.object(listlark.server, "api_v1", api, create=True):
            self.server.routes = handler.default_routes
            self.assertEqual(self.json("GET", "/api/x/demo/data"), (200, {"from": "page"}))
            self.assertEqual(self.json("GET", "/api/x/demo"), (200, {"hello": "world"}))
            self.assertEqual(self.json("GET", "/api/list"), (200, {"from": "page"}))


if __name__ == "__main__":
    unittest.main()
