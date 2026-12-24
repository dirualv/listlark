"""`listlark.http`: only public addresses are reached, and the look-up that is checked is the one that is used.

Nothing leaves this computer. Names are answered by `FakeInternet` (an invented name service), and what is sent to
the "public" addresses it is told about arrives at listeners that the tests start on 127.0.0.1.
"""

import gc
import http.client
import http.server
import socket
import ssl
import threading
import unittest
import urllib.error
import urllib.request
import warnings
from unittest import mock

from listlark import config
from listlark import http as web
from listlark.errors import OfferClosed, ReadError

from .support import DataDirCase

PUBLIC = "93.184.216.34"        # addresses that count as public: nothing is ever sent to them
PUBLIC_2 = "93.184.216.35"
LOCAL = "127.0.0.1"


class FakeInternet:
    """In place of the name service and of the network.

    `names`: host → the addresses it has; a list of lists answers each look-up with the next one (the last one
    repeats), which is how a name that changes its address between two look-ups is played. `here`: the public
    addresses played by this computer: what is sent to one of them arrives at the same port of 127.0.0.1.
    Connections to anything else fail.
    """

    def __init__(self, testcase, names=None, here=()):
        self.names, self.here = dict(names or {}), set(here)
        self.lookups, self.connections = [], []
        self._getaddrinfo, self._connect = socket.getaddrinfo, socket.create_connection
        for target, stand_in in (("socket.getaddrinfo", self.getaddrinfo),
                                 ("socket.create_connection", self.create_connection)):
            patcher = mock.patch(target, stand_in)
            patcher.start()
            testcase.addCleanup(patcher.stop)

    def getaddrinfo(self, host, port, *args, **kwargs):
        host = host.lower() if isinstance(host, str) else host
        if host in self.names:
            self.lookups.append(host)
            answers = self.names[host]
            if answers and isinstance(answers[0], list):
                answers = answers[min(self.lookups.count(host), len(answers)) - 1]
            if not answers:
                raise socket.gaierror(socket.EAI_NONAME, "unknown name")
            return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port or 0))
                    for a in answers]
        try:        # an address written in numbers needs nobody to be asked
            return self._getaddrinfo(host, port, *args, **{**kwargs, "flags": socket.AI_NUMERICHOST})
        except socket.gaierror:
            self.lookups.append(host)
            raise

    def create_connection(self, address, *args, **kwargs):
        self.connections.append(address)
        if address[0] in self.here:
            return self._connect((LOCAL, address[1]), *args, **kwargs)
        raise ConnectionRefusedError(f"the tests stay offline: {address}")


class _Site(http.server.BaseHTTPRequestHandler):
    """Answers what `self.server.pages` says for a path: (status, headers, body). Notes every request."""

    def do_GET(self):
        self.server.seen.append((self.headers.get("Host"), self.path, dict(self.headers.items())))
        status, headers, body = self.server.pages.get(self.path, (404, {}, b"gone"))
        self.send_response(status)
        for name, value in {"Content-Length": str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def start_site(testcase, pages=None):
    """A listener on a free port of this computer, closed when the test ends."""
    server = http.server.ThreadingHTTPServer((LOCAL, 0), _Site)
    server.daemon_threads = True
    server.pages, server.seen = dict(pages or {}), []
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(5)

    testcase.addCleanup(stop)
    return server


def code_of(testcase, call, *args):
    with testcase.assertRaises(ReadError) as caught:
        call(*args)
    refusal = caught.exception.__context__
    if isinstance(refusal, urllib.error.HTTPError):     # the answer of the site, which nobody is going to read
        refusal.close()
    return caught.exception.code


class HeadersTest(DataDirCase):
    def test_the_defaults(self):
        self.assertEqual(web.headers(), {"User-Agent": config.DEFAULTS["http"]["user_agent"], "Accept": web.ACCEPT,
                                         "Accept-Language": "en"})

    def test_the_settings_are_used_as_they_are(self):
        self.configure(http={"user_agent": "TestAgent/1.0 (café)", "accept_language": "pt-PT,pt;q=0.9"})
        self.assertEqual(web.headers(), {"User-Agent": "TestAgent/1.0 (café)", "Accept": web.ACCEPT,
                                         "Accept-Language": "pt-PT,pt;q=0.9"})
        self.assertEqual(list(web.headers()), ["User-Agent", "Accept", "Accept-Language"])

    def test_a_setting_that_cannot_be_a_header_gives_the_default(self):
        default = config.DEFAULTS["http"]
        for odd in (None, "", "   ", 7, True, ["Agent"], {"a": 1}, "Agent\r\nX-Injected: 1", "Agent\nmore",
                    "Agent\ttab", "Агент", "Agent\x00", "Agent\x7f", "Agent\x85"):
            self.configure(http={"user_agent": odd, "accept_language": "en-GB"})
            self.assertEqual(web.headers()["User-Agent"], default["user_agent"], repr(odd))
        for odd in (7, False, ["en"], "en\r\nX-Injected: 1", "日本語"):
            self.configure(http={"user_agent": "TestAgent/1.0", "accept_language": odd})
            self.assertEqual(web.headers()["Accept-Language"], default["accept_language"], repr(odd))

    def test_no_language_preference_leaves_the_header_out(self):
        for nothing in (None, "", "   "):
            self.configure(http={"accept_language": nothing})
            self.assertEqual(web.headers(), {"User-Agent": config.DEFAULTS["http"]["user_agent"],
                                             "Accept": web.ACCEPT}, repr(nothing))

    def test_no_setting_of_the_wrong_kind_makes_a_request_fail(self):
        """urllib refuses a header that is not text, has a line break or cannot be written in Latin-1."""
        for settings in ({"user_agent": None, "accept_language": None},
                         {"user_agent": "Агент\n", "accept_language": 5}):
            self.configure(http=settings)
            request = urllib.request.Request("https://jobs.public.test/", headers=web.headers())
            connection = http.client.HTTPConnection("jobs.public.test")
            connection.sock = mock.MagicMock()      # nothing is sent: only how the request is written matters
            connection.request("GET", "/", headers=dict(request.header_items()))
            connection.close()

    def test_header_text(self):
        self.assertEqual(web.header_text("Agent/1.0"), "Agent/1.0")
        self.assertEqual(web.header_text("Agent\n", "default"), "default")
        self.assertEqual(web.header_text(None), "")


class CheckPublicUrlTest(unittest.TestCase):
    def setUp(self):
        self.net = FakeInternet(self, names={"jobs.public.test": [PUBLIC], "intranet.test": ["192.168.1.10"],
                                             "both.test": [PUBLIC, "10.0.0.7"], "six.public.test": ["2606:2800::1"],
                                             "nowhere.test": [], "localhost": [LOCAL]})

    def test_a_public_site_passes(self):
        for url in ("https://jobs.public.test/offer/1?x=1#top", "http://jobs.public.test:8080/",
                    "HTTPS://Jobs.Public.Test", "https://six.public.test/", f"http://{PUBLIC}/"):
            web.check_public_url(url)

    def test_what_is_not_public_is_refused(self):
        for url in ("http://intranet.test/", "http://both.test/", "http://127.0.0.1/", "http://localhost/",
                    "http://[::1]/", "http://192.168.1.1:8080/admin", "http://169.254.169.254/", "http://10.0.0.1/",
                    "http://0.0.0.0/", "http://[fc00::1]/", "http://[::ffff:127.0.0.1]/"):
            self.assertEqual(code_of(self, web.check_public_url, url), "not_public", url)

    def test_an_unknown_site(self):
        with self.assertRaises(ReadError) as caught:
            web.check_public_url("https://nowhere.test/x")
        self.assertEqual((caught.exception.code, caught.exception.params), ("host_not_found", {"host": "nowhere.test"}))

    def test_what_is_not_a_web_address(self):
        for url in ("", "jobs.public.test", "//jobs.public.test/", "ftp://jobs.public.test/", "file:///etc/hosts",
                    "http:///path", "mailto:someone@example.com", "javascript:alert(1)"):
            self.assertEqual(code_of(self, web.check_public_url, url), "invalid_url", url)

    def test_malformed_addresses_are_refused_and_never_raise_anything_else(self):
        for url in ("http://[::1", "http://[zz]/x", "https://exa℀mple.com/", "http://jobs.public.test:99999/",
                    "http://jobs.public.test:abc/"):
            self.assertEqual(code_of(self, web.check_public_url, url), "invalid_url", url)

    def test_hosts_that_can_be_read_in_two_ways_are_refused(self):
        """The host that is checked must be the host that is asked: percent signs are decoded by one reader and not
        by another, and the same goes for backslashes, blanks and user information."""
        self.net.names.update({"a%2eb.public.test": [PUBLIC], "a.b.public.test": [LOCAL]})
        for url in ("http://a%2eb.public.test/admin", "http://jobs.public.test%2f@127.0.0.1/",
                    "http://jobs.public.test@127.0.0.1/", "http://127.0.0.1:80@jobs.public.test/",
                    "http://user:secret@jobs.public.test/", "http://@jobs.public.test/",
                    "http://jobs.public.test\\@127.0.0.1/", "http://127.0.0.1\\.jobs.public.test/",
                    "http://127.0.0.1\t.jobs.public.test/", "http://127.0.0.1%09.jobs.public.test/",
                    "http://jobs.public.test /", "http://jobs .public.test/", "http://jobs.public.test\x00/",
                    "http://jobs.public.test\x7f/", "http://[fe80::1%25lo0]/"):
            self.assertEqual(code_of(self, web.check_public_url, url), "invalid_url", repr(url))
        self.assertEqual(self.net.lookups, [])      # refused before asking anybody

    def test_what_comes_after_the_host_does_not_confuse_it(self):
        web.check_public_url("http://jobs.public.test#@127.0.0.1/")
        web.check_public_url("http://jobs.public.test/a@b?c=%2e&d=e\\f")
        self.assertEqual(code_of(self, web.check_public_url, "http://127.0.0.1#@jobs.public.test/"), "not_public")
        self.assertEqual(code_of(self, web.check_public_url, "http://127.0.0.1?@jobs.public.test/"), "not_public")


class ConnectionTest(unittest.TestCase):
    """The connections of the opener look the name up, check it and connect to what they checked, in one step."""

    def open(self, url, **kwargs):
        with web.urlopen(urllib.request.Request(url, **kwargs), timeout=5) as r:
            return r.read()

    def test_a_public_site_is_reached_at_the_address_that_was_checked(self):
        site = start_site(self, {"/offer": (200, {}, b"the offer")})
        net = FakeInternet(self, names={"jobs.public.test": [PUBLIC]}, here=[PUBLIC])
        self.assertEqual(self.open(f"http://jobs.public.test:{site.server_port}/offer"), b"the offer")
        self.assertEqual(net.connections, [(PUBLIC, site.server_port)])     # the number, never the name again
        self.assertEqual(net.lookups, ["jobs.public.test"])                 # one look-up: the one that was checked
        self.assertEqual(site.seen[0][:2], (f"jobs.public.test:{site.server_port}", "/offer"))

    def test_a_name_that_changes_its_address_after_the_check_gains_nothing(self):
        """Public for whoever checks, this computer for whoever connects next (DNS rebinding)."""
        site = start_site(self, {"/admin": (200, {}, b"internal")})
        net = FakeInternet(self, names={"rebind.public.test": [[PUBLIC], [LOCAL]]}, here=[PUBLIC])
        url = f"http://rebind.public.test:{site.server_port}/admin"
        web.check_public_url(url)                                   # first look-up: public
        self.assertEqual(code_of(self, web.fetch, url), "not_public")          # the look-up of the connection: local
        self.assertEqual(code_of(self, self.open, url), "not_public")
        net.lookups.clear()
        self.assertIsNone(web.open_raw(url, 200))                   # the same in one call: check, then connect
        self.assertEqual(site.seen, [])
        self.assertEqual(net.connections, [])

    def test_the_other_way_round_it_connects_to_the_public_address_it_checked(self):
        net = FakeInternet(self, names={"rebind.public.test": [[PUBLIC], [LOCAL]]})
        with self.assertRaises(urllib.error.URLError):              # nobody listens there in the tests
            self.open("http://rebind.public.test:8123/admin")
        self.assertEqual(net.connections, [(PUBLIC, 8123)])
        self.assertEqual(net.lookups, ["rebind.public.test"])

    def test_a_name_with_any_address_that_is_not_public_is_refused_before_connecting(self):
        net = FakeInternet(self, names={"both.test": [PUBLIC, "192.168.1.10"], "intranet.test": ["10.0.0.7"],
                                        "six.test": ["::1"], "localhost": [LOCAL]})
        for url in ("http://both.test/", "http://intranet.test:8080/x", "https://intranet.test/x", "http://six.test/",
                    "http://localhost:631/", "http://127.0.0.1:631/", "http://[::1]:631/", "https://192.168.1.1/"):
            self.assertEqual(code_of(self, self.open, url), "not_public", url)
        self.assertEqual(net.connections, [])

    def test_the_name_that_is_looked_up_is_the_one_the_request_is_sent_to(self):
        """urllib decodes percent signs in the host: the connection checks the decoded name, which is the one used."""
        site = start_site(self)
        net = FakeInternet(self, names={"a%2eb.public.test": [PUBLIC], "a.b.public.test": [LOCAL]}, here=[PUBLIC])
        self.assertEqual(code_of(self, self.open, f"http://a%2eb.public.test:{site.server_port}/admin"), "not_public")
        self.assertEqual((net.lookups, net.connections, site.seen), (["a.b.public.test"], [], []))

    def test_an_unknown_name(self):
        FakeInternet(self, names={"nowhere.test": []})
        with self.assertRaises(ReadError) as caught:
            self.open("http://nowhere.test/")
        self.assertEqual((caught.exception.code, caught.exception.params), ("host_not_found", {"host": "nowhere.test"}))

    def test_every_checked_address_is_tried_in_order(self):
        site = start_site(self, {"/": (200, {}, b"hello")})
        net = FakeInternet(self, names={"two.public.test": [PUBLIC_2, PUBLIC, PUBLIC_2]}, here=[PUBLIC])
        self.assertEqual(self.open(f"http://two.public.test:{site.server_port}/"), b"hello")
        self.assertEqual(net.connections, [(PUBLIC_2, site.server_port), (PUBLIC, site.server_port)])

    def test_when_no_address_answers_it_is_a_connection_failure(self):
        FakeInternet(self, names={"jobs.public.test": [PUBLIC]})
        with self.assertRaises(urllib.error.URLError):
            self.open("http://jobs.public.test/")
        with self.assertRaises(ReadError) as caught:
            web.fetch("http://jobs.public.test/")
        self.assertEqual((caught.exception.code, caught.exception.params),
                         ("connection_failed", {"host": "jobs.public.test"}))

    def test_the_time_limit_reaches_the_connection(self):
        FakeInternet(self, names={"jobs.public.test": [PUBLIC]})
        with mock.patch("socket.create_connection", side_effect=ConnectionRefusedError("offline")) as connect:
            with self.assertRaises(urllib.error.URLError):
                self.open("http://jobs.public.test/")
        self.assertEqual(connect.call_args_list, [mock.call((PUBLIC, 80), 5, None)])


class SecureConnectionTest(unittest.TestCase):
    def test_https_checks_the_address_too_and_the_certificate_against_the_name(self):
        net = FakeInternet(self, names={"jobs.public.test": [PUBLIC]})
        plain, secure = mock.MagicMock(name="socket"), mock.MagicMock(name="tls socket")
        context = mock.MagicMock(name="context")
        context.wrap_socket.return_value = secure
        connection = web._PublicHTTPSConnection("jobs.public.test", timeout=7, context=context)
        with mock.patch("socket.create_connection", return_value=plain) as connect:
            connection.connect()
        self.assertEqual(net.lookups, ["jobs.public.test"])
        self.assertEqual(connect.call_args.args[:2], ((PUBLIC, 443), 7))
        context.wrap_socket.assert_called_once_with(plain, server_hostname="jobs.public.test")
        self.assertIs(connection.sock, secure)

    def test_https_to_a_name_that_is_not_public_never_connects(self):
        net = FakeInternet(self, names={"intranet.test": ["192.168.1.10"]})
        connection = web._PublicHTTPSConnection("intranet.test", context=mock.MagicMock())
        self.assertEqual(code_of(self, connection.connect), "not_public")
        self.assertEqual(net.connections, [])

    def test_the_opener_uses_the_checked_connections_with_the_default_verification(self):
        FakeInternet(self, names={"jobs.public.test": [PUBLIC]})
        made = []

        def connect(connection):
            made.append(connection)
            raise OSError("far enough")

        with mock.patch.object(web._PublicHTTPSConnection, "connect", connect), \
                mock.patch.object(web._PublicHTTPConnection, "connect", connect):
            for url in ("https://jobs.public.test/x", "http://jobs.public.test/x"):
                with self.assertRaises(urllib.error.URLError):
                    web.urlopen(url, timeout=3)
        secure, plain = made
        self.assertIsInstance(secure, web._PublicHTTPSConnection)
        self.assertIsInstance(plain, web._PublicHTTPConnection)
        for connection in made:
            self.assertIs(connection._create_connection, web._connect_public)
            self.assertEqual((connection.host, connection.timeout), ("jobs.public.test", 3))
        self.assertEqual(secure._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(secure._context.check_hostname)

    def test_the_standard_connections_still_use_the_hook_this_module_replaces(self):
        """If a new Python stops calling it, this fails here instead of the check silently not being made."""
        connection = http.client.HTTPConnection("jobs.public.test", timeout=4)
        connection._create_connection = mock.MagicMock()
        connection.connect()
        connection._create_connection.assert_called_once_with(("jobs.public.test", 80), 4, None)


class ProxyTest(unittest.TestCase):
    """Through a proxy the connection goes to the proxy, which is the one that looks the name up."""

    def classes(self, handler, method, request):
        handler.do_open = mock.MagicMock()
        getattr(handler, method)(request)
        return handler.do_open.call_args.args[0]

    def test_http(self):
        direct = urllib.request.Request("http://jobs.public.test/x")
        proxied = urllib.request.Request("http://jobs.public.test/x")
        proxied.set_proxy("proxy.example:3128", "http")
        self.assertIs(self.classes(web._PublicHTTP(), "http_open", direct), web._PublicHTTPConnection)
        self.assertIs(self.classes(web._PublicHTTP(), "http_open", proxied), http.client.HTTPConnection)

    def test_https(self):
        direct = urllib.request.Request("https://jobs.public.test/x")
        proxied = urllib.request.Request("https://jobs.public.test/x")
        proxied.set_proxy("proxy.example:3128", "http")
        self.assertIs(self.classes(web._PublicHTTPS(), "https_open", direct), web._PublicHTTPSConnection)
        self.assertIs(self.classes(web._PublicHTTPS(), "https_open", proxied), http.client.HTTPSConnection)


class RedirectTest(DataDirCase):
    def setUp(self):
        super().setUp()
        self.site = start_site(self)
        self.port = self.site.server_port
        self.net = FakeInternet(self, here=[PUBLIC], names={
            "a.public.test": [PUBLIC], "b.public.test": [PUBLIC], "intranet.test": [LOCAL], "localhost": [LOCAL],
            "rebind.public.test": [[PUBLIC], [LOCAL]]})

    def url(self, host, path):
        return f"http://{host}:{self.port}{path}"

    def redirect(self, path, target, status=302):
        self.site.pages[path] = (status, {"Location": target}, b"")

    def paths(self):
        return [(host.split(":")[0], path) for host, path, _ in self.site.seen]

    def test_a_redirect_to_another_public_site_is_followed(self):
        self.redirect("/old", self.url("b.public.test", "/new"))
        self.site.pages["/new"] = (200, {"Content-Type": "text/html; charset=latin-1"},
                                   "Crème brûlée".encode("latin-1"))
        self.assertEqual(web.fetch(self.url("a.public.test", "/old")), "Crème brûlée")
        self.assertEqual(self.paths(), [("a.public.test", "/old"), ("b.public.test", "/new")])
        self.assertEqual(web.open_raw(self.url("a.public.test", "/old"), 4),
                         (b"Cr\xe8m", self.url("b.public.test", "/new"), "text/html"))

    def test_a_redirect_to_this_computer_or_the_local_network_is_refused(self):
        for target in (f"http://127.0.0.1:{self.port}/secret", f"http://localhost:{self.port}/secret",
                       self.url("intranet.test", "/secret"), "http://192.168.1.1/secret", "http://[::1]/secret"):
            self.redirect("/go", target)
            self.assertEqual(code_of(self, web.fetch, self.url("a.public.test", "/go")), "not_public", target)
            self.assertIsNone(web.open_raw(self.url("a.public.test", "/go"), 100), target)
        self.assertEqual(set(self.paths()), {("a.public.test", "/go")})

    def test_a_redirect_to_a_name_that_changes_its_address_is_refused(self):
        self.site.pages["/secret"] = (200, {}, b"internal")
        self.redirect("/go", self.url("rebind.public.test", "/secret"))
        self.assertEqual(code_of(self, web.fetch, self.url("a.public.test", "/go")), "not_public")
        self.assertEqual(self.paths(), [("a.public.test", "/go")])

    def test_a_redirect_to_something_that_is_not_a_web_address(self):
        for target in ("http://[::1", "http://[zz]/x", "http://user@b.public.test/", "http://b%2epublic.test/",
                       "ftp://b.public.test/file"):
            self.redirect("/go", target)
            self.assertEqual(code_of(self, web.fetch, self.url("a.public.test", "/go")), "invalid_url", target)
            self.assertIsNone(web.open_raw(self.url("a.public.test", "/go"), 100), target)
        # urllib itself gives up on the first two, and leaves the answer that sent it there to be closed when it is
        # forgotten: it is forgotten here, where the warning about it is not news
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)
            gc.collect()

    def sent_on(self, target):
        """The private headers that arrive at the end of a redirect to `target`."""
        self.site.seen.clear()
        self.redirect("/start", target)
        self.site.pages["/end"] = (200, {}, b"{}")
        request = urllib.request.Request(self.url("a.public.test", "/start"), headers={
            "Authorization": "Bearer invented-token", "Cookie": "session=invented", "Proxy-Authorization": "Basic eA==",
            "Accept": "application/json", "User-Agent": "TestAgent/1.0"})
        with web.urlopen(request, timeout=5) as r:
            self.assertEqual(r.read(), b"{}")
        first, last = self.site.seen[0][2], self.site.seen[-1][2]
        self.assertEqual(first["Authorization"], "Bearer invented-token")
        self.assertEqual((last["Accept"], last["User-Agent"]), ("application/json", "TestAgent/1.0"))
        return sorted({name.lower() for name in last} & {"authorization", "cookie", "proxy-authorization"})

    def test_what_identifies_the_user_does_not_follow_a_redirect_to_another_site(self):
        self.assertEqual(self.sent_on(self.url("b.public.test", "/end")), [])
        self.assertEqual(self.paths(), [("a.public.test", "/start"), ("b.public.test", "/end")])

    def test_nor_to_another_port_of_the_same_site(self):
        other = start_site(self, {"/end": (200, {}, b"{}")})
        self.redirect("/start", f"http://a.public.test:{other.server_port}/end")
        request = urllib.request.Request(self.url("a.public.test", "/start"),
                                         headers={"Authorization": "Bearer invented-token"})
        with web.urlopen(request, timeout=5) as r:
            self.assertEqual(r.read(), b"{}")
        self.assertEqual(self.site.seen[0][2].get("Authorization"), "Bearer invented-token")
        self.assertEqual(len(other.seen), 1)
        self.assertNotIn("Authorization", other.seen[0][2])

    def test_it_does_follow_a_redirect_within_the_same_site(self):
        kept = ["authorization", "cookie", "proxy-authorization"]
        self.assertEqual(self.sent_on(self.url("a.public.test", "/end")), kept)
        self.assertEqual(self.sent_on("/end"), kept)
        self.assertEqual(self.sent_on(self.url("A.PUBLIC.TEST", "/end")), kept)

    def test_same_site(self):
        same = (("https://api.example.com/a", "https://api.example.com/b"),
                ("https://api.example.com/a", "https://API.example.com:443/b"),
                ("http://api.example.com/a", "http://api.example.com:80/b"),
                ("http://api.example.com/a", "https://api.example.com/b"),
                ("http://api.example.com:8080/a", "http://api.example.com:8080/b"))
        different = (("https://api.example.com/a", "https://files.example.com/b"),
                     ("https://api.example.com/a", "https://example.com/b"),
                     ("https://api.example.com/a", "https://api.example.com.evil.test/b"),
                     ("https://api.example.com/a", "http://api.example.com/b"),
                     ("https://api.example.com/a", "https://api.example.com:8443/b"),
                     ("http://api.example.com:8080/a", "https://api.example.com/b"),
                     ("http://api.example.com/a", "http://api.example.com:8080/b"))
        for old, new in same:
            self.assertTrue(web._same_site(old, new), (old, new))
        for old, new in different:
            self.assertFalse(web._same_site(old, new), (old, new))


class FetchTest(DataDirCase):
    def setUp(self):
        super().setUp()
        self.site = start_site(self)
        self.net = FakeInternet(self, names={"jobs.public.test": [PUBLIC]}, here=[PUBLIC])
        self.base = f"http://jobs.public.test:{self.site.server_port}"

    def test_the_page_is_asked_for_with_the_headers_of_the_settings(self):
        self.configure(http={"user_agent": "TestAgent/1.0", "accept_language": "pt"})
        self.site.pages["/offer"] = (200, {"Content-Type": "text/html; charset=utf-8"}, "Olá".encode("utf-8"))
        self.assertEqual(web.fetch(self.base + "/offer"), "Olá")
        sent = self.site.seen[0][2]
        self.assertEqual((sent["User-Agent"], sent["Accept"], sent["Accept-Language"]),
                         ("TestAgent/1.0", web.ACCEPT, "pt"))

    def test_an_address_with_letters_of_any_language_is_asked_for_as_a_browser_does(self):
        for typed, asked in (("/empleo/diseñador", "/empleo/dise%C3%B1ador"),
                             ("/empleo/dise%C3%B1ador", "/empleo/dise%C3%B1ador"),
                             ("/jobs?q=München&page=2", "/jobs?q=M%C3%BCnchen&page=2"),
                             ("/a+b/c;d=1,2?x=%20y", "/a+b/c;d=1,2?x=%20y")):
            self.site.pages = {asked: (200, {}, b"found")}
            self.assertEqual(web.fetch(self.base + typed), "found", typed)
            self.assertEqual(web.open_raw(self.base + typed, 100)[0], b"found", typed)

    def test_statuses_become_codes(self):
        for status, code in ((404, "offer_closed"), (410, "offer_closed"), (403, "blocked"), (429, "rate_limited"),
                             (500, "http_error")):
            self.site.pages["/offer"] = (status, {}, b"")
            self.assertEqual(code_of(self, web.fetch, self.base + "/offer"), code)
        with self.assertRaises(OfferClosed) as caught:
            web.fetch(self.base + "/missing")
        caught.exception.__context__.close()

    def test_an_address_urllib_cannot_send_is_not_a_valid_one(self):
        for url in ("//jobs.public.test/x", "jobs.public.test/x", "http://[::1", ""):
            self.assertEqual(code_of(self, web.fetch, url), "invalid_url", url)
        self.assertEqual(self.site.seen, [])

    def test_fetch_json(self):
        self.site.pages["/data"] = (200, {}, b'{"a": 1}')
        self.site.pages["/page"] = (200, {}, b"<html>")
        self.assertEqual(web.fetch_json(self.base + "/data"), {"a": 1})
        self.assertEqual(code_of(self, web.fetch_json, self.base + "/page"), "invalid_response")


class UrlopenTest(unittest.TestCase):
    def test_it_goes_through_the_opener_of_this_module(self):
        with mock.patch.object(web.opener, "open", return_value="answer") as opened:
            self.assertEqual(web.urlopen("request", timeout=40), "answer")
            self.assertEqual(web.urlopen("request"), "answer")
        self.assertEqual(opened.call_args_list, [mock.call("request", timeout=40), mock.call("request")])

    def test_the_opener_checks_redirects_and_connections(self):
        kinds = [type(handler) for handler in web.opener.handlers]
        for kind in (web._CheckedRedirects, web._PublicHTTP, web._PublicHTTPS):
            self.assertIn(kind, kinds)
        # The standard ones, which would connect without checking, are not there
        self.assertNotIn(urllib.request.HTTPHandler, kinds)
        self.assertNotIn(urllib.request.HTTPSHandler, kinds)
        self.assertNotIn(urllib.request.HTTPRedirectHandler, kinds)


if __name__ == "__main__":
    unittest.main()
