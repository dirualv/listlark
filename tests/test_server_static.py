"""The files of the page: what is served, what never is, and the data the page starts with."""

import json
import os
import re
import unicodedata
import unittest
from unittest import mock
from urllib.parse import quote

from listlark import extensions, paths
from listlark.errors import ListlarkError
from listlark.server import static

from .support import error, symlink
from .test_server_security import EVIL, INDEX, SECRET, ServerCase

POLICY = ("default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
          "img-src 'self' https: data:; connect-src 'self'; font-src 'self'; manifest-src 'self'; "
          "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
DECOY = "decoy-outside-7a2e"            # what the files outside the web folder hold
BOOT_SCRIPT = re.compile(r'<script nonce="([^"]*)">window\.__LISTLARK_BOOT__ = (.*?);</script>', re.S)


def nonce_of(headers):
    return re.search(r"script-src 'self' 'nonce-([^']+)'", headers["Content-Security-Policy"])[1]


class ScriptJsonTest(unittest.TestCase):
    """Data written into the page must stay data, whatever it contains."""

    NASTY = {
        "close": "</script><script>alert(1)</script>",
        "comment": "<!-- <script> -->",
        "entity": "&lt;&amp;",
        "cdata": "]]>",
        "lines": "a\u2028b\u2029c",
        "words": "se\u00f1al \u65e5\u672c \U0001f600",
        "quotes": "\"'\\",
        "</script>": ["<", ">", "&"],
    }

    def test_round_trip(self):
        for value in (self.NASTY, [], {}, "", None, 3.5, True, {"a": {"b": [1, "</SCRIPT>"]}}):
            self.assertEqual(json.loads(static.script_json(value)), value)

    def test_nothing_that_can_leave_the_script(self):
        text = static.script_json(self.NASTY)
        for forbidden in ("<", ">", "&", "\u2028", "\u2029"):
            self.assertNotIn(forbidden, text)
        self.assertTrue(text.isascii())
        self.assertIn("\\u003c/script\\u003e", text)
        self.assertIn("a\\u2028b\\u2029c", text)
        self.assertIn("\\u0026lt;", text)

    def test_boot_script(self):
        script = static.boot_script({"a": "</script>"}, "abc123")
        self.assertEqual(script, '<script nonce="abc123">window.__LISTLARK_BOOT__ = '
                                 '{"a": "\\u003c/script\\u003e"};</script>')

    def test_render_index(self):
        page = static.render_index("<body><!--LISTLARK:BOOT--><script src=\"/app.js\"></script></body>", {"n": 1}, "N")
        self.assertEqual(page, '<body><script nonce="N">window.__LISTLARK_BOOT__ = {"n": 1};</script>'
                               '<script src="/app.js"></script></body>')

    def test_the_marker_is_filled_once_and_data_cannot_bring_its_own(self):
        marker = static.BOOT_MARKER
        page = static.render_index(f"<p>{marker}</p><p>{marker}</p>", {"text": marker}, "N")
        self.assertEqual(page.count("<script"), 1)
        self.assertEqual(page.count(marker), 1, "only the first marker is the place for the data")
        self.assertIn("\\u003c!--LISTLARK:BOOT--\\u003e", page)

    def test_a_page_without_marker_is_served_as_it_is(self):
        with self.assertLogs("listlark.server.static", level="WARNING"):
            self.assertEqual(static.render_index("<p>plain</p>", {"secret": SECRET}, "N"), "<p>plain</p>")

    def test_nonces_are_long_and_never_repeat(self):
        nonces = {static.new_nonce() for _ in range(200)}
        self.assertEqual(len(nonces), 200)
        for nonce in nonces:
            self.assertRegex(nonce, r"^[A-Za-z0-9_-]{22,}$")


class JsonResponseTest(unittest.TestCase):
    def test_utf8_json(self):
        for payload in ({"error": "se\u00f1al \u65e5\u672c \U0001f600"}, {"a": [1, None, True, "\"\\\n"]}, {}, [], "x"):
            response = static.json_response(200, payload)
            self.assertEqual(response.body, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            self.assertEqual(json.loads(response.body), payload)
            self.assertEqual(response.content_type, "application/json; charset=utf-8")

    def test_half_a_character_does_not_stop_the_answer(self):
        """Text read from a web page can end in the middle of an emoji: it has to be sent anyway."""
        response = static.json_response(200, {"titulo": "Night Nurse \ud83d", "\udc00": ["\ud800x"]})
        self.assertEqual(json.loads(response.body), {"titulo": "Night Nurse ?", "?": ["?x"]})
        self.assertEqual(response.all_headers()["Content-Length"], str(len(response.body)))

    def test_redirect(self):
        response = static.redirect("http://127.0.0.1:5000/")
        self.assertEqual((response.status, response.body), (302, b""))
        headers = response.all_headers()
        self.assertEqual(headers["Location"], "http://127.0.0.1:5000/")
        self.assertEqual(headers["Content-Length"], "0")
        for name, value in static.COMMON_HEADERS.items():
            self.assertEqual(headers[name], value)


class PolicyTest(unittest.TestCase):
    def test_images_only_from_the_app_or_over_https(self):
        """Plain http is how this computer and the devices of the local network answer: a logo address taken from
        somebody else's page must not make the browser ask them."""
        rules = dict(rule.strip().split(" ", 1) for rule in static.CONTENT_POLICY.split(";"))
        self.assertEqual(rules["img-src"], "'self' https: data:")
        self.assertNotIn("http:", static.CONTENT_POLICY.replace("https:", ""))
        self.assertEqual(rules["default-src"], "'none'")
        self.assertEqual(rules["connect-src"], "'self'")


class PageTest(ServerCase):
    def page(self, path="/", headers=None):
        status, answer_headers, body = self.request("GET", path, headers)
        self.assertEqual(status, 200)
        return answer_headers, body.decode("utf-8")

    def test_the_page_carries_its_starting_data(self):
        for path in ("/", "/index.html", "/?tab=offers", "/index.html?x=1"):
            headers, page = self.page(path)
            self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
            self.assertNotIn(static.BOOT_MARKER, page)
            found = BOOT_SCRIPT.search(page)
            self.assertEqual(json.loads(found[2]), self.boot_data, path)
            self.assertLessEqual(found.end(), page.index('<script src="/app.js">'), "the data comes first")

    def test_the_nonce_of_the_policy_is_the_nonce_of_the_page(self):
        headers, page = self.page()
        nonce = nonce_of(headers)
        self.assertEqual(BOOT_SCRIPT.search(page)[1], nonce)
        self.assertEqual(headers["Content-Security-Policy"], POLICY.format(nonce=nonce))
        self.assertEqual(headers.get_all("Content-Security-Policy"), [POLICY.format(nonce=nonce)])
        self.assertEqual(page.count("nonce="), 1)

    def test_every_answer_gets_a_new_nonce(self):
        nonces = set()
        for _ in range(5):
            headers, page = self.page()
            self.assertEqual(BOOT_SCRIPT.search(page)[1], nonce_of(headers))
            nonces.add(nonce_of(headers))
        self.assertEqual(len(nonces), 5)

    def test_page_headers(self):
        headers, _ = self.page()
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_data_cannot_break_out_of_its_script(self):
        self.boot_data = {"version": "test", "store": dict(ScriptJsonTest.NASTY)}
        headers, page = self.page()
        self.assertEqual(page.count("<script"), INDEX.count("<script") + 1)
        self.assertEqual(page.lower().count("</script>"), INDEX.count("</script>") + 1)
        self.assertNotIn("alert(1)</script>", page)
        self.assertNotIn("\u2028", page)
        self.assertNotIn("\u2029", page)
        self.assertNotIn("<!-- <script>", page)
        found = BOOT_SCRIPT.search(page)
        self.assertTrue(found[2].isascii())
        self.assertNotRegex(found[2], r"[<>&]")
        self.assertEqual(json.loads(found[2]), self.boot_data)
        self.assertEqual(found[1], nonce_of(headers))

    def test_the_data_is_read_for_every_answer(self):
        self.boot_data = {"n": 1}
        self.assertEqual(json.loads(BOOT_SCRIPT.search(self.page()[1])[2]), {"n": 1})
        self.boot_data = {"n": 2}
        self.assertEqual(json.loads(BOOT_SCRIPT.search(self.page()[1])[2]), {"n": 2})

    def test_only_the_page_itself_gets_the_data(self):
        for headers in ({"Origin": EVIL}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Sec-Fetch-Site": "same-site"}):
            self.assertRefused(self.request("GET", "/", headers), headers)
        self.assertRefused(self.request("GET", "/", host="evil.example"))

    def test_no_page_no_answer(self):
        (self.web / "index.html").unlink()
        for path in ("/", "/index.html"):
            self.assertEqual(self.json("GET", path), (404, error("not_found")))

    def test_the_page_has_one_spelling(self):
        """Many disks open INDEX.HTML as index.html. The page must never go out that way: it would arrive without
        its data, start empty, and its first save would replace what the user had."""
        for path in ("/INDEX.HTML", "/Index.html", "/index.HTML", "/index.Html?x=1", "/index.html.", "/index.html%20",
                     "/INDEX.HTML#offers", "/index%2Ehtml%2E", "/Index.htm", "/INDEX~1.HTM", "/index.html::$DATA"):
            status, headers, body = self.request("GET", path)
            self.assertEqual((status, json.loads(body)), (404, error("not_found")), path)
            self.assertNotIn(static.BOOT_MARKER.encode(), body, path)
        for path in ("/index.html", "/index%2Ehtml", "/"):
            self.assertIsNotNone(BOOT_SCRIPT.search(self.page(path)[1]), path)

    def test_no_other_name_of_its_file_reaches_the_page(self):
        symlink(self, self.web / "index.html", self.web / "home.html")
        symlink(self, "index.html", self.web / "start.html")
        os.link(self.web / "index.html", self.web / "copy.html")
        (self.web / "sub").mkdir()
        symlink(self, self.web / "index.html", self.web / "sub" / "index.html")
        for path in ("/home.html", "/start.html", "/copy.html", "/sub/index.html"):
            status, headers, body = self.request("GET", path)
            self.assertEqual((status, json.loads(body)), (404, error("not_found")), path)
        with self.assertRaises(ListlarkError) as raised:
            static.serve("/home.html", lambda: {})
        self.assertEqual(raised.exception.code, "not_found")
        self.assertIsNotNone(BOOT_SCRIPT.search(self.page("/index.html")[1]))

    def test_other_pages_get_the_page_headers_but_no_data(self):
        (self.web / "about.html").write_text(f"<p>about</p>{static.BOOT_MARKER}", "utf-8")
        status, headers, body = self.request("GET", "/about.html")
        self.assertEqual(status, 200)
        self.assertEqual(body.decode(), f"<p>about</p>{static.BOOT_MARKER}")
        self.assertEqual(headers["Content-Security-Policy"], POLICY.format(nonce=nonce_of(headers)))
        self.assertEqual(headers["X-Frame-Options"], "DENY")

    def test_the_page_of_the_app_has_one_place_for_the_data(self):
        real = paths.package_dir().parent / "web"
        self.assertEqual((real / "index.html").read_text("utf-8").count(static.BOOT_MARKER), 1)
        with mock.patch("listlark.paths.web_dir", return_value=real):
            headers, page = self.page()
        self.assertNotIn(static.BOOT_MARKER, page)
        self.assertEqual(json.loads(BOOT_SCRIPT.search(page)[2]), self.boot_data)
        self.assertEqual(BOOT_SCRIPT.search(page)[1], nonce_of(headers))


class InstallableTest(ServerCase):
    """What a browser asks for before it offers to install the app in a window of its own."""

    def setUp(self):
        super().setUp()
        real = paths.package_dir().parent / "web"
        patcher = mock.patch("listlark.paths.web_dir", return_value=real)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path, kind):
        status, headers, body = self.request("GET", path, {"Sec-Fetch-Site": "same-origin"})
        self.assertEqual((status, headers["Content-Type"]), (200, kind), path)
        return body

    def png_size(self, path):
        body = self.get(path, "image/png")
        self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n", path)
        return int.from_bytes(body[16:20], "big"), int.from_bytes(body[20:24], "big")

    def test_the_page_names_a_manifest_its_policy_lets_in(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("manifest-src 'self';", headers["Content-Security-Policy"])
        self.assertIn('<link rel="manifest" href="/app.webmanifest">', body.decode("utf-8"))

    def test_the_manifest_opens_the_page_in_its_own_window(self):
        manifest = json.loads(self.get("/app.webmanifest", "application/manifest+json; charset=utf-8"))
        self.assertEqual((manifest["name"], manifest["display"]), ("Listlark", "standalone"))
        self.assertEqual((manifest["id"], manifest["start_url"], manifest["scope"]), ("/", "/", "/"))
        purposes = {(icon["sizes"], icon["purpose"]) for icon in manifest["icons"]}
        self.assertLessEqual({("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")}, purposes)
        for icon in manifest["icons"]:
            self.assertEqual("{}x{}".format(*self.png_size(icon["src"])), icon["sizes"], icon["src"])

    def test_the_icon_safari_uses(self):
        self.assertEqual(self.png_size("/icons/apple-touch-icon.png"), (180, 180))

    def test_the_icon_of_the_tab(self):
        """A drawing that follows the browser's light or dark, and a picture for the browsers that take no drawings."""
        page = self.request("GET", "/")[2].decode("utf-8")
        named = re.findall(r'<link rel="icon" href="([^"]+)"', page)
        self.assertEqual(named, ["/icons/favicon.ico", "/icons/favicon.svg"])
        self.assertEqual(self.get(named[0], "image/x-icon")[:4], b"\0\0\1\0")
        self.assertIn(b"prefers-color-scheme: dark", self.get(named[1], "image/svg+xml"))


class PageSourceTest(unittest.TestCase):
    """What the files of the page must hold for the server's side of these rules to mean anything. How the page
    behaves is tested where a browser can be imitated (tests/js); here only that the pieces are in place."""

    @classmethod
    def setUpClass(cls):
        web = paths.package_dir().parent / "web"
        cls.web = web
        cls.page = (web / "index.html").read_text("utf-8")
        cls.style = (web / "app.css").read_text("utf-8")
        cls.scripts = {file.relative_to(web).as_posix(): file.read_text("utf-8") for file in sorted(web.rglob("*.js"))}
        cls.script = "\n".join(cls.scripts.values())

    def function(self, file, name):
        """The text of a top-level function of one of the scripts."""
        found = re.search(rf"^(?:export )?(?:async )?function {name}\(.*?^}}$", self.scripts[file], re.M | re.S)
        self.assertIsNotNone(found, f"{name} in {file}")
        return found[0]

    def test_every_module_imports_what_it_calls_of_the_others(self):
        """There is no build step: a forgotten import would only be noticed when its line runs."""
        code = {file: re.sub(r"/\*.*?\*/", "", re.sub(r"(?m)//.*$", "", text), flags=re.S)
                for file, text in self.scripts.items()}
        exported = {name for text in code.values()
                    for name in re.findall(r"^export (?:async )?(?:function|const|let|class) ([\w$]+)", text, re.M)}
        self.assertIn("keepFocus", exported)
        for file, text in code.items():
            for name in exported & set(re.findall(r"(?<![.\w$])([\w$]+)\(", text)):
                n = re.escape(name) + r"(?![\w$])"
                its_own = rf"(?:function|const|let|class|as) {n}|[({{,]\s*{n}\s*[,)}}=(]|(?<![\w$]){n} =>"
                self.assertRegex(text, its_own, f"{name} in {file}")

    def test_the_page_does_not_run_without_its_starting_data(self):
        """Running with nothing would be working on empty lists and saving them over the real ones."""
        boot = self.scripts["js/boot.js"]
        self.assertIn("export const BOOT = window.__LISTLARK_BOOT__;", boot)
        self.assertRegex(boot, r"if \(!BOOT \|\| typeof BOOT\.store !== 'object' \|\| BOOT\.store === null\) \{"
                               r"[^}]*throw new Error")
        self.assertNotIn("__LISTLARK_BOOT__ ||", self.script)
        # Nobody else reads it from the window (but the script that sets the theme before anything is drawn, which
        # saves nothing), and the only store there is is made from it
        readers = sorted(name for name, text in self.scripts.items() if "__LISTLARK_BOOT__" in text)
        self.assertEqual(readers, ["js/boot.js", "js/early.js"])
        makers = sorted(name for name, text in self.scripts.items() if "createStore(" in text and name != "js/store.js")
        self.assertEqual(makers, ["js/state.js"])
        self.assertIn("import { BOOT } from './boot.js';", self.scripts["js/state.js"])
        self.assertIn("createStore(BOOT,", self.scripts["js/state.js"])
        self.assertNotRegex(self.scripts["js/early.js"], r"fetch|setItem|import ")

    def test_the_data_reaches_the_page_before_any_of_its_scripts(self):
        marker = self.page.index(static.BOOT_MARKER)
        tags = [found.start() for found in re.finditer(r"<script\b", self.page)]
        self.assertEqual(len(tags), 2)
        self.assertTrue(all(marker < tag for tag in tags), "the data comes first")
        self.assertRegex(self.page, r'<script src="/js/early\.js"></script>')
        self.assertRegex(self.page, r'<script type="module" src="/js/main\.js"></script>')

    def test_every_save_says_which_version_it_was_made_on(self):
        store = self.scripts["js/store.js"]
        self.assertIn("boot.store_versions", store)
        self.assertRegex(store, r"base: version\.get\(key\) \?\? ''")
        self.assertRegex(store, r"answer\.status === 409")
        self.assertIn("'X-Listlark-Request': '1'", store)
        self.assertIn("'X-Listlark-Request': '1'", self.scripts["js/api.js"])

    def test_the_page_only_talks_to_its_own_server(self):
        """Nothing is asked of another site: no script, style, font or picture of the page comes from elsewhere,
        and the only requests its code makes are to its own server (the logos of companies are the one exception,
        and they have their own test)."""
        for found in re.finditer(r'\s(?:src|href|action|data|poster)="([^"]*)"', self.page):
            self.assertRegex(found[1], r"^(?:/(?!/)|#|data:)", found[0])
        self.assertNotRegex(self.style, r"@import|url\(\s*['\"]?(?!data:)")
        askers = sorted(name for name, text in self.scripts.items() if re.search(r"\bfetch\(", text))
        self.assertEqual(askers, ["js/api.js", "js/store.js"])
        for name in askers:
            self.assertNotRegex(self.scripts[name], r"fetch\(\s*['\"`]https?:")
        self.assertNotRegex(self.script, r"XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts")
        self.assertNotRegex(self.script, r"\bimport\s*\(\s*['\"`]https?:|from\s+['\"]https?:")

    def test_the_page_says_everything_with_its_own_words(self):
        """What goes wrong comes from the server as a code, never as a sentence."""
        self.assertIn("const V1 = '/api/v1';", self.scripts["js/api.js"])
        self.assertIn("const ADDRESS = '/api/v1/store';", self.scripts["js/store.js"])
        self.assertIn("errorText(error)", self.function("js/api.js", "answerError"))

    def test_a_token_or_a_password_typed_in_the_page_is_never_kept_in_sight(self):
        connections = self.scripts["js/settings/connections.js"]
        for field in ("apify-token", "mail-password"):
            self.assertRegex(connections, rf'id="{field}" type="password" autocomplete="off"')
        self.assertRegex(connections, r'id="mail-account" type="email" autocomplete="off"')
        self.assertIn("const SECRETS = ['apify-token', 'mail-account', 'mail-password'];", connections)
        self.assertRegex(self.function("js/settings/connections.js", "mount"), r"addEventListener\('close'[\s\S]*input\.value = ''")
        # and they are only sent to the app's own server
        self.assertNotRegex(connections, r"\bfetch\(")

    def test_an_api_key_typed_in_the_page_is_never_kept_in_sight(self):
        """The key of an AI engine paid per use is only ever written: hidden while typed, not remembered by the
        browser, emptied when the settings close, and sent to the app's own server only."""
        engine = self.scripts["js/settings/engine.js"]
        self.assertRegex(engine, r'id="engine-key" type="password" autocomplete="off"')
        self.assertIn("const SECRETS = ['engine-key'];", engine)
        self.assertRegex(self.function("js/settings/engine.js", "mount"), r"addEventListener\('close'[\s\S]*input\.value = ''")
        # once saved, the field is emptied, and nothing ever writes a key back into it
        self.assertRegex(engine, r"save\(\{ api_key: key \}\)\.then\(saved => \{\s+if \(!saved\) return;\s+"
                                 r"for \(const each of \[input, \$\('#engine-key'\)\]\) if \(each\) each\.value = '';")
        self.assertNotRegex(engine, r"engine-key[^\n]*value=\"\$\{")
        for name in ("js/settings/engine.js", "js/settings/curriculum.js", "js/settings/meters.js", "js/settings/searches.js", "js/ai.js"):
            self.assertNotRegex(self.scripts[name], r"\bfetch\(", name)

    def test_links_to_other_sites_open_apart_from_the_page(self):
        """A posting, a job site or the steps to get a token open in a tab of their own that cannot reach back into
        the page, and are not told where they were opened from."""
        blank = [(name, found) for name, text in self.scripts.items()
                 for found in re.findall(r'<a [^>]*target="_blank"[^>]*>', text)]
        self.assertGreater(len(blank), 4)
        for name, tag in blank:
            self.assertIn('rel="noopener noreferrer"', tag, f"{name}: {tag}")
        for name, text in self.scripts.items():
            for call in re.findall(r"window\.open\([^)]*\);[^\n]*\n[^\n]*", text):
                self.assertIn("opener = null", call, name)

    def test_nothing_in_the_page_needs_a_looser_content_policy(self):
        """Scripts run only from the app's own files: no script written into the page, no handler in an attribute."""
        self.assertNotRegex(self.page, r"<script(?![^>]*\ssrc=)")
        self.assertNotRegex(self.page, r"\son[a-z]+\s*=")
        self.assertNotIn("javascript:", self.page + self.script)
        self.assertNotRegex(self.script, r"\beval\(|new Function\(|setTimeout\(\s*['\"`]")

    def test_every_module_is_announced_to_the_browser(self):
        """The modules are asked for all at once instead of one after another as each one names the next."""
        announced = sorted(re.findall(r'<link rel="modulepreload" href="/([^"]+)">', self.page))
        self.assertEqual(announced, sorted(name for name in self.scripts if name != "js/early.js"))

    def test_the_logo_of_the_header_goes_with_the_theme(self):
        """It is drawn in the page, with the two colours of the theme: right from the first paint, and at once when the
        user changes it. The name is part of the drawing, so the link says it for whoever cannot see it."""
        link = re.search(r'<a class="brand"([^>]*)>(.*?)</a>', self.page, re.S)
        self.assertIn('data-i18n-label="nav.home"', link[1])
        self.assertTrue(link[2].startswith('<svg width="148" height="30" viewBox="0 0 890 180" fill="var(--logo-1)" '
                                           'aria-hidden="true">'))
        self.assertEqual(re.findall(r'fill="([^"]+)"', link[2]), ["var(--logo-1)", "var(--logo-2)"])
        self.assertEqual(re.findall(r"--logo-1: (#\w+); --logo-2: (#\w+);", self.style),
                         [("#214960", "#d96b4b"), ("#ffffff", "#d96b4b")])

    def test_the_web_folder_only_holds_the_page(self):
        kinds = sorted({file.suffix for file in self.web.rglob("*") if file.is_file() and file.name != ".DS_Store"})
        self.assertEqual(kinds, [".css", ".html", ".ico", ".js", ".png", ".svg", ".webmanifest"])
        # Pictures and data, only for the icon of the tab and for what installing the app takes: no others
        others = sorted(file.relative_to(self.web).as_posix() for file in self.web.rglob("*")
                        if file.is_file() and file.name != ".DS_Store" and file.suffix not in (".css", ".html", ".js"))
        self.assertEqual(others, ["app.webmanifest", "icons/apple-touch-icon.png", "icons/favicon.ico",
                                  "icons/favicon.svg", "icons/icon-192.png", "icons/icon-512.png",
                                  "icons/icon-maskable-512.png"])
        self.assertEqual(sorted(file.name for file in self.web.iterdir() if file.name != ".DS_Store"),
                         ["app.css", "app.webmanifest", "icons", "index.html", "js"])

    def test_logos_are_only_asked_from_public_sites_over_https(self):
        public = self.function("js/model.js", "publicLogo")
        self.assertIn(r"/^https:\/\//i.test(", public)
        for name in ("local", "lan", "internal", r"home\.arpa", "localhost"):
            self.assertIn(name, public)
        shown = self.function("js/parts.js", "logo")
        self.assertIn("publicLogo(url)", shown)
        self.assertNotIn("https?", shown)
        self.assertIn('referrerpolicy="no-referrer"', shown)
        # … and that is the only picture the page ever asks for
        pictures = sorted(name for name, text in self.scripts.items() if re.search(r"<img\b|new Image\(|\.src\s*=", text))
        self.assertEqual(pictures, ["js/parts.js"])
        self.assertEqual(self.scripts["js/parts.js"].count("<img"), 1)
        self.assertNotRegex(self.page + self.script, r"<img[^>]*src=\"http:")
        self.assertNotIn("<img", self.page)

    def test_no_fixed_number_of_hours_is_written_in_the_page(self):
        """How old an offer may be is a setting of the server (`settings.max_age_hours` of the starting data, and
        what each sync says): the screen that shows the offers has to read it from there."""
        catalogues = sorted(name for name in self.scripts if name.startswith("js/i18n/"))
        self.assertIn("js/i18n/es.js", catalogues)
        texts = self.page + "".join(self.scripts[name] for name in catalogues)
        self.assertNotRegex(texts, r"\b\d+ (?:horas|hours|Stunden)\b")

    def test_the_english_filter_starts_as_the_settings_say(self):
        state = self.scripts["js/state.js"]
        self.assertIn("onlyEnglish: BOOT.ui?.english_only_default === true,", state)
        self.assertIn("data.onlyEnglish = saved === null ? defaults.onlyEnglish : saved !== '0';", state)

    def test_of_its_starting_data_the_page_only_needs_what_it_saved(self):
        """The rest may be missing: nothing is read from it without asking first whether it is there."""
        self.assertNotRegex(self.script, r"BOOT\.(?:profile|ui|features|settings|offers|extensions|problems|version)\.")
        self.assertIn("showProblems(BOOT.problems);", self.scripts["js/main.js"])
        self.assertIn("(Array.isArray(problems) ? problems : [])", self.function("js/ui.js", "showProblems"))
        self.assertIn("loadExtensions(BOOT.extensions);", self.scripts["js/main.js"])
        self.assertIn("(Array.isArray(extensions) ? extensions : [])", self.function("js/extensions.js", "loadExtensions"))
        self.assertIn("if (BOOT.features?.auto_logo_recovery)", self.scripts["js/main.js"])

    def test_extensions_are_only_loaded_from_the_app_itself(self):
        loader = self.function("js/extensions.js", "loadExtensions")
        self.assertIn("address.startsWith('/x/')", loader)
        self.assertEqual(loader.count("own(extension.script)"), 2)
        self.assertEqual(loader.count("own(extension.style)"), 2)
        self.assertIn('id="ext-panels"', self.page)


class FilesTest(ServerCase):
    def setUp(self):
        super().setUp()
        (self.web / "sub").mkdir()
        (self.web / "sub" / "pic.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", "utf-8")

    def test_known_kinds_of_file(self):
        kinds = {
            "page.html": "text/html; charset=utf-8", "code.js": "text/javascript; charset=utf-8",
            "look.css": "text/css; charset=utf-8", "pic.svg": "image/svg+xml", "pic.png": "image/png",
            "icon.ico": "image/x-icon", "data.json": "application/json; charset=utf-8", "font.woff2": "font/woff2",
            "app.webmanifest": "application/manifest+json; charset=utf-8", "UPPER.JS": "text/javascript; charset=utf-8",
        }
        self.assertEqual(sorted(static.TYPES), sorted([".html", ".js", ".css", ".svg", ".png", ".ico", ".json",
                                                       ".woff2", ".webmanifest"]))
        for name, kind in kinds.items():
            (self.web / name).write_bytes(b"content of " + name.encode())
            status, headers, body = self.request("GET", f"/{name}")
            self.assertEqual((status, body), (200, b"content of " + name.encode()), name)
            self.assertEqual(headers["Content-Type"], kind, name)
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff", name)

    def test_other_kinds_are_never_served(self):
        for name in ("notes.txt", "module.py", "app.js.map", "data.xml", "README", "page.htm", "archive.zip",
                     "page.html.bak", "script.mjs", "photo.jpg", "cv.pdf", "app.js~"):
            (self.web / name).write_text(SECRET, "utf-8")
            status, headers, body = self.request("GET", f"/{name}")
            self.assertEqual((status, json.loads(body)), (404, error("not_found")), name)

    def test_hidden_files_and_folders_are_never_served(self):
        (self.web / ".hidden.js").write_text(SECRET, "utf-8")
        (self.web / ".git").mkdir()
        (self.web / ".git" / "config.json").write_text(SECRET, "utf-8")
        for path in ("/.hidden.js", "/.git/config.json", "/sub/.hidden.js", "/%2ehidden.js"):
            self.assertEqual(self.json("GET", path), (404, error("not_found")), path)

    def test_folders_and_missing_files(self):
        for path in ("/sub", "/sub/", "/sub/nothing.svg", "/nothing.js", "/app.js/", "/app.js/x.js", "/files",
                     "/files/", "/x", "/x/"):
            self.assertEqual(self.json("GET", path), (404, error("not_found")), path)

    def test_subfolders_names_with_spaces_and_queries(self):
        (self.web / "my file.js").write_text("spaced", "utf-8")
        self.assertEqual(self.request("GET", "/sub/pic.svg")[0], 200)
        self.assertEqual(self.request("GET", "/my%20file.js")[2], b"spaced")
        self.assertEqual(self.request("GET", "/app.js?v=3&x=../../secrets.json")[2], b"console.log('app');")

    def test_files_are_read_at_every_request(self):
        (self.web / "app.js").write_text("changed();", "utf-8")
        self.assertEqual(self.request("GET", "/app.js")[2], b"changed();")

    def test_only_under_the_name_they_have_on_the_disk(self):
        """A disk that does not tell capitals apart would open them all; the server does tell them apart."""
        (self.web / "Mixed.Json").write_text("{}", "utf-8")
        for path in ("/APP.JS", "/App.js", "/app.JS", "/APP.CSS", "/SUB/pic.svg", "/sub/PIC.SVG", "/Sub/Pic.Svg",
                     "/mixed.json", "/MIXED.JSON", "/app.js.", "/app.js%20", "/sub./pic.svg"):
            self.assertEqual(self.json("GET", path), (404, error("not_found")), path)
        for path in ("/app.js", "/app.css", "/sub/pic.svg", "/Mixed.Json"):
            self.assertEqual(self.request("GET", path)[0], 200, path)

    def test_spelled_as_on_disk(self):
        root = self.web.resolve()
        self.assertTrue(static._spelled_as_on_disk(root, ["app.js"]))
        self.assertTrue(static._spelled_as_on_disk(root, ["sub", "pic.svg"]))
        for parts in (["APP.JS"], ["App.js"], ["app.js."], ["app.js "], ["SUB", "pic.svg"], ["sub", "PIC.SVG"],
                      ["sub", "nothing.svg"], ["nothing", "pic.svg"], ["app.js", "x"]):
            self.assertFalse(static._spelled_as_on_disk(root, parts), parts)

    def test_accents_stored_either_way_are_the_same_name(self):
        """Some disks keep "é" as one character and some as "e" plus an accent, whatever was asked for."""
        composed, decomposed = (unicodedata.normalize(form, "caf\u00e9.js") for form in ("NFC", "NFD"))
        self.assertNotEqual(composed, decomposed)
        (self.web / composed).write_text("coffee", "utf-8")
        root = self.web.resolve()
        self.assertTrue(static._spelled_as_on_disk(root, [composed]))
        self.assertTrue(static._spelled_as_on_disk(root, [decomposed]))
        self.assertFalse(static._spelled_as_on_disk(root, [composed.upper()]))
        self.assertFalse(static._spelled_as_on_disk(root, ["cafe.js"]))
        self.assertEqual(self.request("GET", "/" + quote(composed))[2], b"coffee")


class TraversalTest(ServerCase):
    """Nothing outside the web folder can be reached through it. The decoys are files of kinds that would be served."""

    def setUp(self):
        super().setUp()
        (self.web / "sub").mkdir()
        (self.web / "sub" / "pic.svg").write_text("<svg/>", "utf-8")
        for name in ("secrets.json", "outside.js"):
            (self.data_dir / name).write_text(json.dumps({"token": DECOY}), "utf-8")
        self.assertEqual(self.web.parent, self.data_dir)

    def assertNothing(self, answer, what):
        head, _, body = answer.partition(b"\r\n\r\n")
        self.assertRegex(head.split(b"\r\n")[0], rb"^HTTP/1\.0 (404|400) ", what)
        self.assertNotIn(DECOY.encode(), answer, what)
        self.assertNotIn(SECRET.encode(), answer, what)
        self.assertIn(json.loads(body), (error("not_found"), error("bad_request")), what)

    def get(self, target):
        return self.raw(b"GET " + target + b" HTTP/1.1\r\nHost: " + self.host.encode() + b"\r\n\r\n")

    def test_no_way_out_of_the_web_folder(self):
        outside = str(self.data_dir / "secrets.json")
        targets = [
            "/../secrets.json", "/../outside.js", "/%2e%2e/secrets.json", "/%2E%2E/outside.js", "/..%2fsecrets.json",
            "/..%2Foutside.js", "/%2e%2e%2fsecrets.json", "/.%2e/secrets.json", "/%2e./outside.js",
            "/sub/../../secrets.json", "/sub/%2e%2e/%2e%2e/outside.js", "/sub/..%2f..%2fsecrets.json",
            "/app.js/../../secrets.json", "/./../outside.js", "/sub/./../../outside.js",
            "/..\\secrets.json", "/..%5csecrets.json", "/%5c..%5coutside.js", "/sub/..%5c..%5coutside.js",
            "/sub\\..\\..\\outside.js", "/%252e%252e/secrets.json", "/..%252fsecrets.json",
            "/%25%32%65%25%32%65/outside.js",
            "/....//secrets.json", "/..../secrets.json", "/..;/secrets.json", "/.../secrets.json",
            "/%c0%ae%c0%ae/secrets.json", "/%c0%ae%c0%ae%c0%afsecrets.json", "/%ef%bc%8e%ef%bc%8e/secrets.json",
            "/..%00/secrets.json", "/../secrets.json%00.js", "/%00/../secrets.json", "/..%0a/secrets.json",
            "//../secrets.json", "///../outside.js", "/?/../secrets.json", "/app.js?/../../secrets.json#",
            f"/{quote(outside, safe='')}", f"/{outside}", f"//{outside}", f"/sub/{quote(outside, safe='')}",
            f"/file://{outside}", f"/%2f%2f{outside}", "/~/secrets.json", "/sub/../app.js", "/sub/../sub/pic.svg",
        ]
        for target in targets:
            answer = self.get(target.encode())
            if target in ("/?/../secrets.json", "/app.js?/../../secrets.json#"):    # a query is not part of the path
                self.assertTrue(answer.startswith(b"HTTP/1.0 200 "), target)
                self.assertNotIn(DECOY.encode(), answer, target)
            else:
                self.assertNothing(answer, target)

    def test_raw_bytes_in_the_path(self):
        for target in (b"/..\xff/secrets.json", b"/\xc0\xae\xc0\xae/secrets.json", b"/..\x00/secrets.json",
                       b"/\xe2\x80\xae../secrets.json", b"/sub/..\x5c..\x5coutside.js"):
            self.assertNothing(self.get(target), target)

    def test_links_that_lead_outside_are_not_followed(self):
        symlink(self, self.data_dir / "secrets.json", self.web / "link.json")
        symlink(self, self.data_dir, self.web / "out")
        symlink(self, self.data_dir / "secrets.json", self.web / "sub" / "link.js")
        symlink(self, self.web / "app.js", self.web / "alias.js")
        for path in ("/link.json", "/out/secrets.json", "/out/outside.js", "/sub/link.js"):
            status, headers, body = self.request("GET", path)
            self.assertEqual((status, json.loads(body)), (404, error("not_found")), path)
        self.assertEqual(self.request("GET", "/alias.js")[2], b"console.log('app');", "a link that stays inside works")

    def test_a_link_cannot_change_what_kind_of_file_is_served(self):
        (self.web / "notes.txt").write_text(SECRET, "utf-8")
        symlink(self, self.web / "notes.txt", self.web / "notes.js")
        self.assertEqual(self.request("GET", "/notes.js")[0], 404)

    def test_file_in(self):
        self.assertEqual(static.file_in(self.web, "app.js"), (self.web / "app.js").resolve())
        self.assertEqual(static.file_in(self.web, "sub/pic.svg"), (self.web / "sub" / "pic.svg").resolve())
        for relative in ("", "/", ".", "..", "../secrets.json", "sub/../../secrets.json", "sub//pic.svg", "/app.js",
                         "sub/", "sub", "..\\secrets.json", "app.js\x00", "./app.js", "nothing.js", ".hidden.js",
                         "APP.JS", "App.js", "SUB/pic.svg", "sub/PIC.SVG", "app.js.", "app.js ",
                         str(self.data_dir / "secrets.json")):
            self.assertIsNone(static.file_in(self.web, relative), relative)
        self.assertIsNone(static.file_in(self.web / "missing", "app.js"))
        self.assertIsNone(static.file_in(self.data_dir, "secrets.json", types={".js": "x"}))
        self.assertIsNotNone(static.file_in(self.data_dir, "secrets.json", types=None))

    def test_serve_refuses_on_its_own(self):
        """The same answers without the server in front."""
        for path in ("/../secrets.json", "/%2e%2e/secrets.json", "/..%2fsecrets.json", "/files/../secrets.json",
                     "/x/../secrets.json", "/nothing.js"):
            with self.assertRaises(ListlarkError) as raised:
                static.serve(path, lambda: {})
            self.assertEqual(raised.exception.code, "not_found", path)


class DownloadTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.files = paths.ensure_private_dir(paths.files_dir())
        (self.files / "cv.pdf").write_bytes(b"%PDF-1.4 the cv")
        (self.data_dir / "secrets.json").write_text(SECRET, "utf-8")

    def test_the_cv_is_sent_as_a_download(self):
        self.configure(profile={"cv": {"file": "cv.pdf", "name": "Ada Example - CV.pdf"}})
        status, headers, body = self.request("GET", "/files/cv")
        self.assertEqual((status, body), (200, b"%PDF-1.4 the cv"))
        self.assertEqual(headers["Content-Type"], "application/pdf")
        self.assertEqual(headers["Content-Disposition"],
                         "attachment; filename=\"Ada Example - CV.pdf\"; filename*=UTF-8''Ada%20Example%20-%20CV.pdf")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Content-Security-Policy", headers)

    def test_no_cv_configured(self):
        for cv in (None, {}, {"name": "CV.pdf"}, {"file": 5}, {"file": ""}, "cv.pdf", ["cv.pdf"]):
            self.configure(profile={"cv": cv})
            self.assertEqual(self.json("GET", "/files/cv"), (404, error("not_found")), cv)

    def test_the_file_has_to_be_in_the_files_folder(self):
        (self.files / ".hidden.pdf").write_bytes(b"hidden")
        symlink(self, self.data_dir / "secrets.json", self.files / "link.pdf")
        for file in ("../secrets.json", "..", "/etc/hosts", str(self.data_dir / "secrets.json"), "missing.pdf",
                     "sub/../../secrets.json", "..\\secrets.json", ".hidden.pdf", "link.pdf", "cv.pdf/", "./cv.pdf"):
            self.configure(profile={"cv": {"file": file, "name": "CV.pdf"}})
            status, headers, body = self.request("GET", "/files/cv")
            self.assertEqual((status, json.loads(body)), (404, error("not_found")), file)

    def test_the_name_cannot_add_headers(self):
        self.configure(profile={"cv": {"file": "cv.pdf", "name": "a\"b\\c\r\nSet-Cookie: x=1\n/../d \u00f1.pdf"}})
        status, headers, body = self.request("GET", "/files/cv")
        self.assertEqual(status, 200)
        self.assertNotIn("Set-Cookie", headers)
        disposition = headers["Content-Disposition"]
        self.assertTrue(disposition.isascii())
        self.assertNotRegex(disposition, r"[\r\n]")
        self.assertTrue(disposition.startswith('attachment; filename="a_b_c__Set-Cookie: x=1__.._d _.pdf"; '))
        self.assertTrue(disposition.endswith("filename*=UTF-8''a%22b_c__Set-Cookie%3A%20x%3D1__.._d%20%C3%B1.pdf"))

    def test_without_a_name_the_file_name_is_used(self):
        (self.files / "letter.docx").write_bytes(b"PK")
        for name in (None, "", "   ", 7):
            self.configure(profile={"cv": {"file": "letter.docx", "name": name}})
            status, headers, body = self.request("GET", "/files/cv")
            self.assertEqual((status, body), (200, b"PK"))
            self.assertEqual(headers["Content-Type"], "application/octet-stream")
            self.assertIn('filename="letter.docx"', headers["Content-Disposition"])

    def test_the_setting_has_to_name_the_file_as_it_is_on_the_disk(self):
        for file in ("CV.pdf", "cv.PDF", "Cv.Pdf", "cv.pdf.", "cv.pdf "):
            self.configure(profile={"cv": {"file": file, "name": "CV.pdf"}})
            self.assertEqual(self.json("GET", "/files/cv"), (404, error("not_found")), file)

    def test_nothing_else_under_files(self):
        self.configure(profile={"cv": {"file": "cv.pdf", "name": "CV.pdf"}})
        for path in ("/files/cv.pdf", "/files/cv/", "/files/cv/x", "/files/", "/files/..%2fsecrets.json", "/files/CV",
                     "/files/%2e%2e/secrets.json"):
            self.assertEqual(self.json("GET", path), (404, error("not_found")), path)

    def test_only_the_page_may_download_it(self):
        self.configure(profile={"cv": {"file": "cv.pdf", "name": "CV.pdf"}})
        for headers in ({"Origin": EVIL}, {"Sec-Fetch-Site": "cross-site"}):
            self.assertRefused(self.request("GET", "/files/cv", headers), headers)
        self.assertRefused(self.request("GET", "/files/cv", host="evil.example"))


class ExtensionFilesTest(ServerCase):
    def setUp(self):
        super().setUp()
        extensions.reset()
        self.addCleanup(extensions.reset)
        for name in ("sample", "other"):
            web = paths.extensions_dir() / name / "web"
            web.mkdir(parents=True)
            (web / "main.js").write_text(f"// {name}", "utf-8")
            (web / "style.css").write_text(f"/* {name} */", "utf-8")
            (web.parent / "settings.json").write_text(json.dumps({"token": SECRET}), "utf-8")
            (web.parent / "extension.py").write_text("def register(app):\n    pass\n", "utf-8")
        (self.data_dir / "secrets.json").write_text(SECRET, "utf-8")
        self.configure(extensions=["sample"])

    def test_web_files_of_an_enabled_extension(self):
        status, headers, body = self.request("GET", "/x/sample/main.js")
        self.assertEqual((status, body, headers["Content-Type"]), (200, b"// sample", "text/javascript; charset=utf-8"))
        status, headers, body = self.request("GET", "/x/sample/style.css?v=2")
        self.assertEqual((status, body, headers["Content-Type"]), (200, b"/* sample */", "text/css; charset=utf-8"))
        for name, value in static.COMMON_HEADERS.items():
            self.assertEqual(headers[name], value)

    def test_an_extension_that_is_not_enabled_serves_nothing(self):
        for path in ("/x/other/main.js", "/x/other/style.css", "/x/missing/main.js"):
            self.assertEqual(self.json("GET", path), (404, error("not_found")), path)
        self.configure(extensions=["sample", "other"])
        self.assertEqual(self.request("GET", "/x/other/main.js")[2], b"// other")
        self.configure(extensions=[])
        self.assertEqual(self.request("GET", "/x/sample/main.js")[0], 404)

    def test_only_the_web_folder_of_the_extension(self):
        (paths.extensions_dir() / "sample" / "web" / "tool.py").write_text(SECRET, "utf-8")
        symlink(self, self.data_dir / "secrets.json", paths.extensions_dir() / "sample" / "web" / "link.json")
        paths_to_try = [
            "/x/sample/settings.json", "/x/sample/extension.py", "/x/sample/tool.py", "/x/sample/link.json",
            "/x/sample/../settings.json", "/x/sample/%2e%2e/settings.json", "/x/sample/..%2fsettings.json",
            "/x/sample/..%2f..%2f..%2fsecrets.json", "/x/sample/../../../secrets.json", "/x/sample/..%5csettings.json",
            "/x/sample/../web/main.js", "/x/sample/web/main.js", "/x/sample/../../other/web/main.js",
            "/x/sample%2f..%2fother/main.js", "/x/sample/..%2f..%2fother%2fweb%2fmain.js", "/x/../secrets.json",
            "/x/%2e%2e/secrets.json", "/x/..%2fsecrets.json", "/x/sample", "/x/sample/", "/x/sample//main.js",
            "/x//sample/main.js", "/x/Sample/main.js", "/x/sample%00/main.js", "/x/sample/main.js%00",
            "/x/./sample/main.js",
            "/x/sample/.hidden.js", "/x/sample/%252e%252e/settings.json",
        ]
        for path in paths_to_try:
            status, headers, body = self.request("GET", path)
            self.assertEqual((status, json.loads(body)), (404, error("not_found")), path)
            self.assertNotIn(SECRET.encode(), body, path)

    def test_only_under_the_name_they_have_on_the_disk(self):
        for path in ("/x/sample/MAIN.JS", "/x/sample/Main.js", "/x/sample/main.JS", "/x/sample/STYLE.CSS",
                     "/x/sample/main.js.", "/x/SAMPLE/main.js"):
            self.assertEqual(self.json("GET", path), (404, error("not_found")), path)
        self.assertEqual(self.request("GET", "/x/sample/main.js")[0], 200)

    def test_a_second_name_of_the_page_is_not_served_from_an_extension_either(self):
        os.link(self.web / "index.html", paths.extensions_dir() / "sample" / "web" / "page.html")
        self.assertEqual(self.json("GET", "/x/sample/page.html"), (404, error("not_found")))
        (paths.extensions_dir() / "sample" / "web" / "own.html").write_text("<p>own</p>", "utf-8")
        self.assertEqual(self.request("GET", "/x/sample/own.html")[2], b"<p>own</p>")

    def test_names_that_are_not_names(self):
        self.configure(extensions=["sample", "..", "../other", "Other", "a b", "", ".", "other/web"])
        with self.assertLogs("listlark.extensions", level="WARNING"):
            for path in ("/x/../other/web/main.js", "/x/Other/main.js", "/x/other/main.js", "/x/./main.js",
                         "/x/other%2fweb/main.js"):
                self.assertEqual(self.json("GET", path), (404, error("not_found")), path)
        self.assertEqual(self.request("GET", "/x/sample/main.js")[0], 200)

    def test_only_the_page_may_load_them(self):
        for headers in ({"Origin": EVIL}, {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "script"}):
            self.assertRefused(self.request("GET", "/x/sample/main.js", headers), headers)
        self.assertRefused(self.request("GET", "/x/sample/main.js", host=f"evil.example:{self.port}"))


if __name__ == "__main__":
    unittest.main()
