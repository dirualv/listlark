import http.client
import io
import json
import os
import ssl
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from listlark.errors import ApifyError, ReadError
from listlark.sources import apify

from . import test_http

TOKEN = "apify_api_InventedTokenForTests0001"


def answer(data):
    """What urlopen gives back for a good answer: something to use in a `with` and to read."""
    body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = body
    return response


def cut(failure):
    """An answer that starts well and fails while it is being read."""
    response = mock.MagicMock()
    response.__enter__.return_value.read.side_effect = failure
    return response


_refusals = []


def http_error(status, body=None):
    raw = body if isinstance(body, bytes) else json.dumps(body if body is not None else {}).encode("utf-8")
    _refusals.append(urllib.error.HTTPError("https://api.apify.com/x", status, "error", {}, io.BytesIO(raw)))
    return _refusals[-1]


def _close_refusals():
    while _refusals:
        _refusals.pop().close()


def message(text):
    return {"error": {"type": "some-type", "message": text}}


class NetworkCase(unittest.TestCase):
    """No request leaves the computer and nobody really sleeps: `self.net` answers and `self.sleep` records."""

    def setUp(self):
        patcher = mock.patch("listlark.http.urlopen")
        self.net = patcher.start()
        self.addCleanup(patcher.stop)
        # Nothing may ask the network by another way
        patcher = mock.patch("urllib.request.urlopen", side_effect=AssertionError("the tests must stay offline"))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("listlark.sources.apify.time.sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(_close_refusals)

    def script(self, *steps):
        self.net.side_effect = list(steps)

    def requests(self):
        return [call.args[0] for call in self.net.call_args_list]

    def failure(self, *args, **kwargs):
        with self.assertRaises(ApifyError) as caught:
            apify.call(*args, **kwargs)
        return caught.exception


class CallTest(NetworkCase):
    def test_returns_the_content_of_the_data_envelope(self):
        self.script(answer({"data": {"id": "run1", "status": "READY"}}))
        self.assertEqual(apify.call("GET", "/v2/actor-runs/run1", TOKEN), {"id": "run1", "status": "READY"})

    def test_an_answer_without_envelope_is_returned_as_it_is(self):
        self.script(answer([{"jobId": "1"}]), answer({"itemCount": 3}), answer({"data": None}))
        self.assertEqual(apify.call("GET", "/v2/datasets/d/items", TOKEN), [{"jobId": "1"}])
        self.assertEqual(apify.call("GET", "/v2/datasets/d", TOKEN), {"itemCount": 3})
        self.assertIsNone(apify.call("GET", "/v2/datasets/d", TOKEN))

    def test_the_request_carries_the_token_in_a_header_and_the_body_as_json(self):
        self.script(answer({"data": {"id": "run1"}}))
        apify.call("POST", "/v2/acts/acme~reader/runs?timeout=60", TOKEN, {"queries": "café", "pages": 2})
        request = self.requests()[0]
        self.assertEqual(request.full_url, "https://api.apify.com/v2/acts/acme~reader/runs?timeout=60")
        self.assertNotIn(TOKEN, request.full_url)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), f"Bearer {TOKEN}")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(json.loads(request.data.decode("utf-8")), {"queries": "café", "pages": 2})
        self.assertEqual(self.net.call_args.kwargs, {"timeout": apify.TIMEOUT})

    def test_a_request_without_body_sends_none(self):
        self.script(answer({"data": {}}))
        apify.call("GET", "/v2/users/me", TOKEN)
        self.assertIsNone(self.requests()[0].data)
        self.assertEqual(self.requests()[0].get_method(), "GET")

    def test_reading_is_tried_again_when_apify_fails_or_is_busy(self):
        self.script(http_error(500), http_error(429), answer({"data": {"ok": True}}))
        self.assertEqual(apify.call("GET", "/v2/users/me", TOKEN), {"ok": True})
        self.assertEqual(self.net.call_count, 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [2, 4])

    def test_reading_is_tried_again_when_apify_cannot_be_reached(self):
        self.script(urllib.error.URLError("no route"), TimeoutError(), answer({"data": 7}))
        self.assertEqual(apify.call("GET", "/v2/users/me", TOKEN), 7)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [2, 4])

    def test_reading_is_tried_again_when_the_answer_is_not_json(self):
        self.script(answer(b"<html>busy</html>"), answer({"data": 1}))
        self.assertEqual(apify.call("GET", "/v2/users/me", TOKEN), 1)

    def test_reading_gives_up_after_the_attempts(self):
        self.script(ConnectionResetError(), urllib.error.URLError("down"), TimeoutError())
        e = self.failure("GET", "/v2/users/me", TOKEN)
        self.assertEqual(e.as_dict(), {"code": "apify_unreachable", "params": {}})
        self.assertEqual(self.net.call_count, 3)

        self.net.reset_mock()
        self.script(http_error(503), http_error(503))
        e = self.failure("GET", "/v2/users/me", TOKEN, attempts=2)
        self.assertEqual(e.as_dict(), {"code": "apify_error", "params": {"detail": "503"}})
        self.assertEqual(self.net.call_count, 2)

    def test_starting_a_run_is_not_repeated_after_a_failure(self):
        # It might have started all the same, and a second run would be charged too
        self.script(http_error(500, message("Internal error")))
        e = self.failure("POST", "/v2/acts/acme~reader/runs", TOKEN, {})
        self.assertEqual(e.as_dict(), {"code": "apify_error", "params": {"detail": "Internal error"}})
        self.assertEqual(self.net.call_count, 1)

        for broken in (urllib.error.URLError("down"), TimeoutError(), ConnectionResetError(), answer(b"not json")):
            self.net.reset_mock()
            self.script(broken)
            self.assertEqual(self.failure("POST", "/v2/acts/acme~reader/runs", TOKEN, {}).code, "apify_unreachable")
            self.assertEqual(self.net.call_count, 1)
        self.sleep.assert_not_called()

    def test_a_connection_that_fails_while_the_answer_is_read_is_apify_out_of_reach(self):
        failures = (http.client.IncompleteRead(b"{"), http.client.BadStatusLine("''"), http.client.RemoteDisconnected(),
                    ssl.SSLError("decryption failed"), ssl.SSLEOFError("EOF in violation of protocol"),
                    OSError("something below"), ReadError("not_public"), ReadError("host_not_found", host="x"))
        for failure in failures:
            for step in (cut(failure), failure):        # while reading, or already when asking
                self.net.reset_mock()
                self.script(step)
                e = self.failure("POST", "/v2/acts/acme~reader/runs", TOKEN, {})
                self.assertEqual(e.as_dict(), {"code": "apify_unreachable", "params": {}}, repr(failure))
                self.assertTrue(e.__suppress_context__)
                self.assertEqual(self.net.call_count, 1)        # a run is never started twice
        self.sleep.assert_not_called()

    def test_reading_is_tried_again_after_a_cut_answer(self):
        self.script(cut(http.client.IncompleteRead(b"{")), cut(ssl.SSLError("bad record")), answer({"data": 3}))
        self.assertEqual(apify.call("GET", "/v2/users/me", TOKEN), 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [2, 4])
        self.net.reset_mock()
        self.script(*[cut(http.client.IncompleteRead(b"{"))] * 3)
        self.assertEqual(self.failure("GET", "/v2/users/me", TOKEN).code, "apify_unreachable")
        self.assertEqual(self.net.call_count, 3)

    def test_a_refusal_whose_explanation_cannot_be_read(self):
        refusal = http_error(402)
        refusal.read = mock.MagicMock(side_effect=http.client.IncompleteRead(b""))
        self.script(refusal)
        e = self.failure("POST", "/v2/acts/acme~reader/runs", TOKEN, {})
        self.assertEqual(e.as_dict(), {"code": "apify_no_credit", "params": {"detail": "error 402"}})

    def test_starting_a_run_is_repeated_only_when_apify_says_it_is_busy(self):
        self.script(http_error(429), http_error(429), answer({"data": {"id": "run1"}}))
        self.assertEqual(apify.call("POST", "/v2/acts/acme~reader/runs", TOKEN, {}), {"id": "run1"})
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [2, 4])

    def test_still_busy_at_the_last_attempt_is_an_error(self):
        self.script(http_error(429), http_error(429), http_error(429, message("Rate limit exceeded")))
        e = self.failure("POST", "/v2/acts/acme~reader/runs", TOKEN, {})
        self.assertEqual(e.as_dict(), {"code": "apify_error", "params": {"detail": "Rate limit exceeded"}})

    def test_a_refused_token(self):
        self.script(http_error(401, message("User was not found or authentication token is not valid")))
        e = self.failure("GET", "/v2/users/me", TOKEN)
        self.assertEqual(e.as_dict(), {"code": "apify_token_invalid", "params": {}})
        self.assertTrue(e.key_problem)
        self.assertTrue(e.stops_everything)
        self.assertEqual(self.net.call_count, 1)

    def test_no_credit_left(self):
        self.script(http_error(402, message("Monthly usage hard limit exceeded")), http_error(402, b"nothing"))
        e = self.failure("POST", "/v2/acts/acme~reader/runs", TOKEN, {})
        self.assertEqual(e.as_dict(), {"code": "apify_no_credit",
                                       "params": {"detail": "Monthly usage hard limit exceeded"}})
        self.assertFalse(e.key_problem)
        self.assertTrue(e.stops_everything)
        e = self.failure("GET", "/v2/users/me", TOKEN)
        self.assertEqual(e.as_dict(), {"code": "apify_no_credit", "params": {"detail": "error 402"}})

    def test_what_apify_says_never_carries_a_token(self):
        """Its words are shown on the page and stored with the result of the sync."""
        said = f"The token {TOKEN} is not allowed to run apify_api_AnotherInvented0002, sorry"
        for status, code in ((402, "apify_no_credit"), (403, "apify_error")):
            self.net.reset_mock()
            self.script(http_error(status, message(said)))
            e = self.failure("GET", "/v2/users/me", TOKEN)
            self.assertEqual(e.as_dict(), {"code": code, "params": {
                "detail": "The token apify_api_… is not allowed to run apify_api_…, sorry"}})
            self.assertNotIn(TOKEN, str(e))

    def test_what_apify_says_is_cleaned_whatever_the_shape_of_the_token(self):
        odd = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"                 # accepted as a token, without the usual beginning
        self.assertEqual(apify.clean(f"Bearer {odd} refused", odd), "Bearer … refused")
        self.assertEqual(apify.clean("APIFY_API_AbC-123_x is over its limit"), "apify_api_… is over its limit")
        self.assertEqual(apify.clean(None), "")
        self.assertEqual(apify.clean(402), "402")
        self.assertEqual(apify.clean(f"failed in {Path.home() / 'x'}"), "failed in ~" + os.sep + "x")

    def test_any_other_refusal_carries_what_apify_says_or_the_status(self):
        for body, detail in ((message("Actor was not found"), "Actor was not found"), ({}, "404"), (b"", "404"),
                             (b"<html>", "404"), ({"error": "a plain text"}, "404"), ([1, 2], "404"),
                             ({"error": {"message": ""}}, "404"), ({"error": {"message": 12}}, "12")):
            self.net.reset_mock()
            self.script(http_error(404, body))
            e = self.failure("GET", "/v2/acts/acme~gone", TOKEN)
            self.assertEqual(e.as_dict(), {"code": "apify_error", "params": {"detail": detail}}, body)
            self.assertFalse(e.key_problem)
            self.assertFalse(e.stops_everything)
            self.assertEqual(self.net.call_count, 1)

    def test_without_attempts_there_is_no_answer(self):
        e = self.failure("GET", "/v2/users/me", TOKEN, attempts=0)
        self.assertEqual(e.as_dict(), {"code": "apify_no_answer", "params": {}})
        self.net.assert_not_called()

    def test_the_token_never_ends_up_in_an_error(self):
        for step in (http_error(401), http_error(402), http_error(400, message("Bad input")), http_error(500),
                     urllib.error.URLError("down")):
            self.net.reset_mock()
            self.script(step)
            e = self.failure("POST", "/v2/acts/acme~reader/runs", TOKEN, {})
            self.assertNotIn(TOKEN, str(e))
            self.assertNotIn(TOKEN, json.dumps(e.as_dict()))
            self.assertIsNone(e.__cause__)
            self.assertTrue(e.__suppress_context__)


class CheckTokenTest(NetworkCase):
    def test_what_does_not_look_like_a_token_is_refused_without_asking(self):
        for token in (None, "", "short", "a" * 19, "a" * 201, "with spaces in the middle of it", "a" * 30 + "\n",
                      "a" * 25 + "/../x", "a" * 25 + "?x=1"):
            with self.assertRaises(ApifyError) as caught:
                apify.check_token(token)
            self.assertEqual(caught.exception.as_dict(), {"code": "apify_token_format", "params": {}}, token)
            self.assertTrue(caught.exception.key_problem)
        self.net.assert_not_called()

    def test_a_good_token_is_checked_with_apify(self):
        self.script(answer({"data": {"username": "someone"}}))
        self.assertIsNone(apify.check_token(TOKEN))
        self.assertEqual(self.requests()[0].full_url, "https://api.apify.com/v2/users/me")
        self.assertEqual(self.requests()[0].get_header("Authorization"), f"Bearer {TOKEN}")

    def test_a_token_apify_does_not_know(self):
        self.script(http_error(401))
        with self.assertRaises(ApifyError) as caught:
            apify.check_token(TOKEN)
        self.assertEqual(caught.exception.code, "apify_token_invalid")

    def test_apify_out_of_reach(self):
        self.script(*[urllib.error.URLError("down")] * 3)
        with self.assertRaises(ApifyError) as caught:
            apify.check_token(TOKEN)
        self.assertEqual(caught.exception.code, "apify_unreachable")
        self.assertFalse(caught.exception.key_problem)


class CreditTest(NetworkCase):
    def test_used_and_maximum_in_dollars(self):
        self.script(answer({"data": {"current": {"monthlyUsageUsd": 1.23456}, "limits": {"maxMonthlyUsageUsd": 5}}}))
        self.assertEqual(apify.credit(TOKEN), {"used": 1.23, "max": 5.0})
        self.assertEqual(self.requests()[0].full_url, "https://api.apify.com/v2/users/me/limits")

    def test_numbers_written_as_text_count_too(self):
        self.script(answer({"data": {"current": {"monthlyUsageUsd": "0.5"}, "limits": {"maxMonthlyUsageUsd": "5"}}}))
        self.assertEqual(apify.credit(TOKEN), {"used": 0.5, "max": 5.0})

    def test_none_when_apify_does_not_say(self):
        for data in ({}, {"current": {}}, {"current": {"monthlyUsageUsd": 1}, "limits": {}}, None, [1],
                     {"current": {"monthlyUsageUsd": "a lot"}, "limits": {"maxMonthlyUsageUsd": 5}},
                     {"current": {"monthlyUsageUsd": None}, "limits": {"maxMonthlyUsageUsd": 5}}):
            self.script(answer({"data": data}))
            self.assertIsNone(apify.credit(TOKEN), data)

    def test_none_when_apify_fails(self):
        self.script(http_error(401))
        self.assertIsNone(apify.credit(TOKEN))
        self.script(*[urllib.error.URLError("down")] * 3)
        self.assertIsNone(apify.credit(TOKEN))

    def test_none_whatever_happens(self):
        """It is the last thing a sync asks, and only to show it: nothing about it may spoil the sync."""
        for failure in (http.client.IncompleteRead(b"{"), ssl.SSLError("bad record"), RuntimeError("unexpected"),
                        http.client.BadStatusLine("''")):
            self.script(*[cut(failure)] * 3)
            self.assertIsNone(apify.credit(TOKEN), repr(failure))
        with mock.patch.object(apify, "call", side_effect=RuntimeError("unexpected")):
            self.assertIsNone(apify.credit(TOKEN))
        with mock.patch.object(apify, "call", return_value={"current": {"monthlyUsageUsd": [1]},
                                                             "limits": {"maxMonthlyUsageUsd": {}}}):
            self.assertIsNone(apify.credit(TOKEN))


class RedirectTest(unittest.TestCase):
    """The real opener, with an invented internet: two sites played by listeners on this computer."""

    def setUp(self):
        self.api = test_http.start_site(self)
        self.elsewhere = test_http.start_site(self, {"/v2/moved": (200, {}, b'{"data": {"from": "elsewhere"}}')})
        self.net = test_http.FakeInternet(self, here=[test_http.PUBLIC], names={
            "api.public.test": [test_http.PUBLIC], "files.public.test": [test_http.PUBLIC],
            "intranet.test": ["192.168.1.10"]})
        patcher = mock.patch.object(apify, "API", f"http://api.public.test:{self.api.server_port}")
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("listlark.sources.apify.time.sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_token_is_not_sent_on_when_apify_redirects_to_another_site(self):
        target = f"http://files.public.test:{self.elsewhere.server_port}/v2/moved"
        self.api.pages["/v2/users/me"] = (302, {"Location": target}, b"")
        self.assertEqual(apify.call("GET", "/v2/users/me", TOKEN), {"from": "elsewhere"})   # still followed
        self.assertEqual(self.api.seen[0][2]["Authorization"], f"Bearer {TOKEN}")
        (host, path, headers), = self.elsewhere.seen
        self.assertEqual((host.split(":")[0], path), ("files.public.test", "/v2/moved"))
        self.assertNotIn(TOKEN, json.dumps(headers))
        self.assertEqual(headers["Accept"], "application/json")

    def test_it_is_sent_on_within_apify(self):
        self.api.pages["/v2/users/me"] = (302, {"Location": "/v2/users/me2"}, b"")
        self.api.pages["/v2/users/me2"] = (200, {}, b'{"data": {"username": "someone"}}')
        self.assertEqual(apify.call("GET", "/v2/users/me", TOKEN), {"username": "someone"})
        self.assertEqual([seen[2].get("Authorization") for seen in self.api.seen], [f"Bearer {TOKEN}"] * 2)

    def test_a_redirect_to_the_local_network_is_not_followed(self):
        for target in (f"http://127.0.0.1:{self.elsewhere.server_port}/v2/moved",
                       f"http://intranet.test:{self.elsewhere.server_port}/v2/moved"):
            self.api.pages["/v2/users/me"] = (302, {"Location": target}, b"")
            with self.assertRaises(ApifyError) as caught:
                apify.call("GET", "/v2/users/me", TOKEN)
            self.assertEqual(caught.exception.as_dict(), {"code": "apify_unreachable", "params": {}}, target)
        self.assertEqual(self.elsewhere.seen, [])

    def test_an_address_that_is_not_public_is_never_asked(self):
        with mock.patch.object(apify, "API", f"http://127.0.0.1:{self.api.server_port}"):
            with self.assertRaises(ApifyError) as caught:
                apify.call("POST", "/v2/acts/acme~reader/runs", TOKEN, {})
        self.assertEqual(caught.exception.code, "apify_unreachable")
        self.assertEqual(self.api.seen, [])


if __name__ == "__main__":
    unittest.main()
