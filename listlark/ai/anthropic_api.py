"""The Anthropic API as an engine: paid per use, through the official `anthropic` Python package.

The package is optional: it is imported only when this engine is used, and without it the engine says so
(`ai_missing_package`, with the command that installs it). The rest of the app works without it.

Who pays: an API key the user saved in the app (kept in secrets.json, never shown again and never logged) or, without
one, whatever the package finds by itself (the `ANTHROPIC_API_KEY` variable, or a sign-in made with `ant auth login`).

How it is asked (as the package's documentation says for these models):

- the answer comes as JSON through structured outputs (`output_config.format`), never by starting the answer for it;
  the schema goes without the limits the API refuses (`listlark.ai.schema.for_api`), and the answer is checked
  against the whole schema here;
- thinking is always on in these models: `thinking` is left out and `output_config.effort` is set to "medium";
- the stable part of a question (instructions and profile) is cached when many offers are assessed in a row;
- the web search is the server tool `web_search_20260318`, at most MAX_SEARCHES searches per question. Its errors
  come back inside the answer, as a result block, not as an exception: a question that had to search and could not
  ends in `ai_search_failed` (one that only searches when it needs to says in its answer whether it did);
- `stop_reason` is always looked at: "refusal" ends in `ai_refusal`, "max_tokens" in `ai_answer_cut`, "pause_turn"
  (a long search) is resumed a few times;
- a declined request is retried by the API itself on another model (server-side fallback: the beta
  `server-side-fallback-2026-07-01` with `fallbacks="default"`), except on the model that has no fallback;
- the package's typed errors are caught from the most specific to the most general, and become codes.
"""

import base64
import os

from .. import log, packages
from ..errors import AIError
from . import engine
from . import schema as schemas
from .engine import Answer, Capabilities, Engine, Usage, whole

PACKAGE = "anthropic"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
NO_FALLBACK = ("claude-haiku-5-5",)             # the API has no server-side fallback for it: none is asked for
SEARCH_TOOL = "web_search_20260318"
MAX_SEARCHES = 5
EFFORT = "medium"
TIMEOUT = 300                                    # seconds for one request
RESUMES = 3                                      # how many times a paused turn (a long search) is resumed
KEY_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

logger = log.get("ai.anthropic")


def load_sdk():
    """The `anthropic` package, imported now; AIError `ai_missing_package` if it is not installed."""
    try:
        import anthropic
    except ImportError:
        raise AIError("missing", "ai_missing_package", engine="anthropic", package=PACKAGE,
                      command=packages.install_command(PACKAGE)) from None
    return anthropic


def _get(thing, name, default=None):
    """An attribute of an object of the package, or a key of a plain dict (what a test hands in)."""
    if isinstance(thing, dict):
        return thing.get(name, default)
    return getattr(thing, name, default)


class Anthropic(Engine):
    kind = "anthropic"
    MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")
    needs_key = True

    def __init__(self, model=None, api_key=None, sdk=None):
        super().__init__(model)
        self._key = api_key if isinstance(api_key, str) and api_key.strip() else None
        self._sdk = sdk                     # the package, or what a test hands in instead

    def capabilities(self):
        return Capabilities(web_search=True, reads_pdf=True, billing=engine.PAY_PER_USE)

    @classmethod
    def installed(cls):
        """Is the optional package there?"""
        return packages.installed(PACKAGE)

    @property
    def key_source(self):
        """Where the credentials come from: "saved" (in the app), "environment" or None (perhaps a sign-in made
        with `ant auth login`, which only the package can tell)."""
        if self._key:
            return "saved"
        return "environment" if any(os.environ.get(name) for name in KEY_VARIABLES) else None

    def sdk(self):
        if self._sdk is None:
            self._sdk = load_sdk()
        return self._sdk

    def check(self):
        self.sdk()

    def _client(self):
        sdk = self.sdk()
        try:
            if self._key:
                return sdk.Anthropic(api_key=self._key, timeout=TIMEOUT, max_retries=2)
            return sdk.Anthropic(timeout=TIMEOUT, max_retries=2)     # the key of the environment, or a sign-in
        except Exception as e:  # noqa: BLE001 — without any credential, the client may refuse to be made
            logger.warning("The Anthropic client could not be made: %s", type(e).__name__)
            raise AIError("login", "ai_no_key", engine=self.kind) from None

    def _failure(self, e):
        """The code for an error of the package, from the most specific kind to the most general."""
        sdk = self.sdk()

        def kind(name):
            found = getattr(sdk, name, None)
            return found if isinstance(found, type) else ()

        if isinstance(e, kind("AuthenticationError")):
            return AIError("login", "ai_key_invalid", engine=self.kind)
        if isinstance(e, kind("PermissionDeniedError")):
            return AIError("login", "ai_permission_denied", engine=self.kind)
        if isinstance(e, kind("NotFoundError")):
            return AIError("missing", "ai_model_not_found", engine=self.kind, model=self.model)
        if isinstance(e, kind("RateLimitError")):
            if _get(e, "error_code") == "enforced_spend_limit_reached":       # the monthly cap, not a rate limit
                return AIError("limit", "ai_quota_exceeded", engine=self.kind)
            return AIError("limit", "ai_rate_limited", engine=self.kind)
        if isinstance(e, kind("APIStatusError")):
            status = _get(e, "status_code")
            if engine.no_credit(status, str(e)):
                return AIError("limit", "ai_quota_exceeded", engine=self.kind)
            return AIError("other", "ai_http_error", engine=self.kind, status=status if isinstance(status, int) else 0)
        if isinstance(e, kind("APITimeoutError")):          # a kind of connection error: told apart first
            return AIError("other", "ai_timeout", engine=self.kind)
        if isinstance(e, kind("APIConnectionError")):
            return AIError("connection", "ai_unreachable", engine=self.kind, host="api.anthropic.com")
        if isinstance(e, TypeError):        # the package could not find any credential
            return AIError("login", "ai_no_key", engine=self.kind)
        return None

    def _call(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except AIError:
            raise
        except Exception as e:  # noqa: BLE001 — the package's own errors are told apart in _failure
            failure = self._failure(e)
            if failure is None:
                raise
            logger.warning("The Anthropic API did not answer: %s", failure.code)
            raise failure from None

    def _content(self, question):
        parts = []
        if question.document:
            parts.append({"type": "document", "source": {
                "type": "base64", "media_type": question.document.get("media_type", "application/pdf"),
                "data": base64.standard_b64encode(question.document["data"]).decode("ascii")}})
        parts.append({"type": "text", "text": question.message})
        return parts

    def request(self, question):
        """The parameters of the request for `question` (without the conversation)."""
        system = {"type": "text", "text": question.system}
        if question.cache:
            system["cache_control"] = {"type": "ephemeral"}
        params = {"model": self.model, "max_tokens": question.max_output_tokens, "system": [system],
                  "output_config": {"effort": EFFORT, "format": {"type": "json_schema",
                                                                 "schema": schemas.for_api(question.schema)}}}
        if question.search:
            params["tools"] = [{"type": SEARCH_TOOL, "name": "web_search", "max_uses": MAX_SEARCHES}]
        return params

    def _send(self, client, params, messages):
        if self.model in NO_FALLBACK:
            return self._call(client.messages.create, messages=messages, **params)
        return self._call(client.beta.messages.create, betas=[FALLBACK_BETA], fallbacks="default",
                          messages=messages, **params)

    def _ask(self, question, used):
        client = self._client()
        params = self.request(question)
        messages = [{"role": "user", "content": self._content(question)}]
        response = self._send(client, params, messages)
        used.add(_usage(response))
        content = list(_get(response, "content") or [])
        for _ in range(RESUMES):            # a long search can pause the turn: it is sent back to carry on
            if _get(response, "stop_reason") != "pause_turn":
                break
            messages = [*messages, {"role": "assistant", "content": _get(response, "content")}]
            response = self._send(client, params, messages)
            used.add(_usage(response))
            content += list(_get(response, "content") or [])
        stop = _get(response, "stop_reason")
        if stop == "refusal":
            raise AIError("other", "ai_refusal", engine=self.kind)
        if stop in ("max_tokens", "pause_turn"):
            raise AIError("other", "ai_answer_cut", engine=self.kind)
        sources, found, failures = _searched(content)
        searched = bool(found or used.searches)
        if question.search and question.must_search and not searched:
            raise AIError("other", "ai_search_failed", engine=self.kind, detail=failures[0] if failures else "")
        data = None
        for block in reversed(content):     # the JSON is the answer's text (after thinking and searching)
            if _get(block, "type") == "text":
                data = schemas.json_object(_get(block, "text"))
                if data is not None:
                    break
        return Answer(data=engine.checked(data, question, self.kind), usage=used,
                      model=str(_get(response, "model") or self.model), sources=sources, searched=searched)

    def test(self):
        """Looks the model up (the Models API): it checks the key and the model, and costs nothing."""
        client = self._client()
        found = self._call(client.models.retrieve, self.model)
        return {"model": str(_get(found, "id") or self.model), "models": list(self.MODELS)}


def _usage(response):
    u = _get(response, "usage")
    if u is None:
        return Usage(requests=1)
    tools = _get(u, "server_tool_use")
    return Usage(input_tokens=whole(_get(u, "input_tokens")), output_tokens=whole(_get(u, "output_tokens")),
                 cache_read_tokens=whole(_get(u, "cache_read_input_tokens")),
                 cache_write_tokens=whole(_get(u, "cache_creation_input_tokens")),
                 searches=whole(_get(tools, "web_search_requests")) if tools is not None else 0,
                 requests=1, reported=True)


def _page(item):
    url = _get(item, "url")
    return {"title": str(_get(item, "title") or ""), "url": url} \
        if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def _searched(content):
    """(the pages the web search read, [{"title", "url"}], the ones the answer cited first; whether any search found
    anything; the error codes of the searches that failed)."""
    cited, read, found, failures = {}, {}, False, []
    for block in content:
        kind = _get(block, "type")
        if kind == "web_search_tool_result":
            result = _get(block, "content")
            if isinstance(result, (list, tuple)):
                found = True
                for page in filter(None, map(_page, result)):
                    read.setdefault(page["url"], page)
            elif result is not None:
                code = _get(result, "error_code")
                failures.append(code if isinstance(code, str) else "unavailable")
        elif kind == "text":
            for page in filter(None, map(_page, _get(block, "citations") or [])):
                cited.setdefault(page["url"], page)
    return [*cited.values(), *(page for url, page in read.items() if url not in cited)], found, failures
