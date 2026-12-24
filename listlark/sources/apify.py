"""A small client for Apify, the service that runs the Google and the LinkedIn searches.

Apify runs scrapers ("actors") from its own connections and keeps what they find in a dataset. A search is three
kinds of request: start a run of an actor, ask how the run is going, and read the items of its dataset. All of them
carry the user's token, which is never logged and never put into an error. They go through `listlark.http.urlopen`:
if Apify ever answers with a redirect to another site, the token is not sent there.

Apify has a free plan with a monthly credit; every run is started with a spending limit of its own.
"""

import json
import re
import time
import urllib.error
import urllib.request
from http.client import HTTPException

from .. import http, log
from ..errors import ApifyError, ReadError

API = "https://api.apify.com"
TIMEOUT = 60        # seconds for one request


def clean(said, token=""):
    """What Apify says about a failure, fit to be shown and stored: without anything shaped like a token, without
    the token in use (whoever repeats it, whatever its shape) and without the folders of this computer."""
    said = re.sub(r"apify_api_[\w-]+", "apify_api_…", str(said or ""), flags=re.I)
    if isinstance(token, str) and len(token) >= 8:
        said = said.replace(token, "…")
    return log.private(said)


def call(method, path, token, body=None, attempts=3):
    """What the Apify API answers to one request: the content of its "data" envelope when there is one.

    Raises ApifyError. Reading (GET) is tried again when Apify is busy, fails or cannot be reached. Starting a run
    (POST) is only tried again when Apify says it is busy (429): repeating it after any other failure could be
    charged twice.
    """
    data = json.dumps(body).encode("utf-8") if body is not None else None
    for attempt in range(attempts):
        request = urllib.request.Request(API + path, data=data, method=method, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with http.urlopen(request, timeout=TIMEOUT) as r:
                answer = json.loads(r.read().decode("utf-8"))
            return answer.get("data", answer) if isinstance(answer, dict) else answer
        except urllib.error.HTTPError as e:
            if (e.code == 429 or (e.code >= 500 and method == "GET")) and attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
                continue
            try:
                detail = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
            except (ValueError, AttributeError, OSError, HTTPException):
                detail = ""
            detail = clean(detail, token)
            if e.code == 401:
                raise ApifyError("apify_token_invalid") from None
            if e.code == 402:
                raise ApifyError("apify_no_credit", detail=detail or "error 402") from None
            raise ApifyError("apify_error", detail=detail or str(e.code)) from None
        # Whatever happens to the connection, also while the answer is being read (a cut, a TLS error, half an
        # answer: OSError covers URLError, time-outs and ssl.SSLError), and an address that cannot be reached
        except (OSError, HTTPException, ReadError, ValueError):
            if method == "GET" and attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise ApifyError("apify_unreachable") from None
    raise ApifyError("apify_no_answer")


def check_token(token):
    """Raise ApifyError if the token is not valid."""
    if not re.fullmatch(r"[\w-]{20,200}", token or ""):
        raise ApifyError("apify_token_format")
    call("GET", "/v2/users/me", token)


def credit(token):
    """{"used", "max"} in dollars this month, or None if Apify does not say."""
    try:
        d = call("GET", "/v2/users/me/limits", token)
        return {"used": round(float(d["current"]["monthlyUsageUsd"]), 2),
                "max": round(float(d["limits"]["maxMonthlyUsageUsd"]), 2)}
    except Exception:  # noqa: BLE001 — the credit is only shown: not knowing it must never stop anything
        return None
