"""Any service that speaks OpenAI's chat completions, as an engine: OpenAI itself, Gemini's compatible address,
OpenRouter, or a model running on this very computer (Ollama, LM Studio). One code path for all of them, in plain HTTP.

    POST {base_url}/chat/completions    a question
    GET  {base_url}/models              the connection test: it checks the address and the key, and costs nothing

The answer is asked for as JSON in the best way the service accepts, tried in this order and remembered for each
address and model: a JSON schema (`response_format` "json_schema"), JSON mode ("json_object"), and plain text with
the schema written into the instructions. Whatever comes back is checked against the schema here.

Where it may connect. A service on the internet is reached like any public site (`listlark.http`: public addresses
only, also on redirects). A model on this computer is the one exception, and only for this engine: an address whose
host is this computer (127.0.0.1, ::1 or localhost) is reached through a connection of its own that refuses anything
that is not this computer, without any proxy and without following redirects. Any other private address (the local
network) is refused (`ai_base_url_not_allowed`): the checks that keep the rest of the app on public sites are not
weakened at all.

Billing: a model on this computer is free ("local"); any other service is paid per use. OpenAI's own service can read
a PDF; the others are not asked to. None of them searches the internet here, so with this engine the reputation of
companies is not assessed, nor what an offer pays when it publishes no salary.
"""

import base64
import http.client
import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request

from .. import __version__, log
from .. import http as public
from ..errors import AIError, ReadError
from . import engine
from . import schema as schemas
from .engine import Answer, Capabilities, Engine, Usage, whole

TIMEOUT = 300                   # seconds: a model on this computer can be slow
TEST_TIMEOUT = 15
MAX_ANSWER = 5_000_000          # bytes of an answer
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")
OPENAI_HOST = "api.openai.com"
MODES = ("json_schema", "json_object", "text")
# Addresses to start from, for the settings screen
PRESETS = {
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openrouter": "https://openrouter.ai/api/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "lm_studio": "http://127.0.0.1:1234/v1",
}
# The services of the list that are not on this computer always want a key; one at any other address may need none
KEYED_HOSTS = {urllib.parse.urlsplit(url).hostname for url in PRESETS.values()} - set(LOCAL_HOSTS)

logger = log.get("ai.openai_compatible")
_modes = {}                     # (address, model) → the first way of asking for JSON that worked there


def parse_base_url(url):
    """(the address without a final "/", its host, whether it is this computer). AIError if it cannot be used."""
    if not isinstance(url, str) or not url.strip():
        raise AIError("missing", "ai_base_url_missing")
    url = url.strip().rstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise AIError("missing", "ai_base_url_invalid") from None
    if parts.scheme not in ("http", "https") or not host or parts.query or parts.fragment or "@" in parts.netloc \
            or any(c.isspace() or c in "\\%" for c in parts.netloc):
        raise AIError("missing", "ai_base_url_invalid")
    host = host.lower()
    # However it is typed, its key is found
    url = urllib.parse.urlunsplit(parts._replace(netloc=parts.netloc.lower()))
    if host in LOCAL_HOSTS:
        return url, host, True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return url, host, False             # a name: where it leads is checked when connecting
    if address.is_loopback:
        return url, host, True
    if not address.is_global:
        raise AIError("missing", "ai_base_url_not_allowed", host=host)
    return url, host, False


# ---------- connections to this computer only ----------

def _connect_loopback(address, *options):
    """Like `socket.create_connection`, but only to this computer: every address the name has must be a loopback
    address, and the connection goes to one of those very addresses."""
    host, port = address
    try:
        found = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ReadError("host_not_found", host=host) from None
    addresses = list(dict.fromkeys(i[4][0] for i in found))
    if not addresses or not all(ipaddress.ip_address(a.split("%")[0]).is_loopback for a in addresses):
        raise ReadError("not_public")
    failure = OSError(f"{host} has no address")
    for checked in addresses:
        try:
            return socket.create_connection((checked, port), *options)
        except OSError as e:
            failure = e
    raise failure


class _LoopbackHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_loopback


class _LoopbackHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_loopback


class _LoopbackHTTP(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_LoopbackHTTPConnection, req)


class _LoopbackHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_LoopbackHTTPSConnection, req, context=getattr(self, "_context", None))


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None             # the redirect is answered as the error it is


# No proxy: this computer is never reached through one
loopback_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects, _LoopbackHTTP,
                                              _LoopbackHTTPS)


# ---------- the engine ----------

class OpenAICompatible(Engine):
    kind = "openai_compatible"
    MODELS = ()                 # any model the service offers: the user chooses (the connection test lists them)
    needs_base_url = True

    def __init__(self, model=None, base_url=None, api_key=None):
        super().__init__(model)
        self.base_url = base_url
        self._key = api_key if isinstance(api_key, str) and api_key.strip() else None

    def _address(self):
        return parse_base_url(self.base_url)

    @property
    def is_local(self):
        try:
            return self._address()[2]
        except AIError:
            return False

    @property
    def needs_key(self):
        return not self.is_local

    def capabilities(self):
        try:
            _, host, local = self._address()
        except AIError:
            host, local = "", False
        return Capabilities(web_search=False, reads_pdf=host == OPENAI_HOST,
                            billing=engine.LOCAL if local else engine.PAY_PER_USE)

    def check(self):
        _, host, _ = self._address()
        if not self.model:
            raise AIError("missing", "ai_model_not_found", engine=self.kind, model="")
        if host in KEYED_HOSTS and not self._key:
            raise AIError("login", "ai_no_key", engine=self.kind)

    # ---------- HTTP ----------

    def _headers(self):
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "User-Agent": f"Listlark/{__version__}"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        return headers

    def _open(self, path, body=None, timeout=TIMEOUT):
        """(status, the JSON it answered) of a request to `path` under the address. AIError if it cannot be made."""
        base, host, local = self._address()
        url = base + path
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=self._headers(), method="GET" if data is None
                                         else "POST")
        try:
            if local:
                response = loopback_opener.open(request, timeout=timeout)
            else:
                public.check_public_url(url)
                response = public.urlopen(request, timeout=timeout)
            with response:
                raw = response.read(MAX_ANSWER)
                status = response.status
        except urllib.error.HTTPError as e:
            raise self._http_failure(e, path) from None
        except ReadError as e:
            raise self._read_failure(e, host) from None
        except (TimeoutError, socket.timeout):
            raise AIError("other", "ai_timeout", engine=self.kind) from None
        except (urllib.error.URLError, ConnectionError, http.client.HTTPException, OSError) as e:
            reason = getattr(e, "reason", None)
            if isinstance(reason, ReadError):
                raise self._read_failure(reason, host) from None
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise AIError("other", "ai_timeout", engine=self.kind) from None
            raise AIError("connection", "ai_unreachable", engine=self.kind, host=host) from None
        try:
            return status, json.loads(raw)
        except ValueError:
            raise AIError("other", "ai_bad_answer", engine=self.kind) from None

    def _read_failure(self, e, host):
        if e.code == "not_public":
            return AIError("missing", "ai_base_url_not_allowed", host=host)
        if e.code == "invalid_url":
            return AIError("missing", "ai_base_url_invalid")
        return AIError("connection", "ai_unreachable", engine=self.kind, host=host)

    def _http_failure(self, e, path):
        try:
            said = json.loads(e.read(65536) or b"{}")
        except (ValueError, OSError):
            said = {}
        e.close()
        error = said.get("error") if isinstance(said, dict) else None
        error = error if isinstance(error, dict) else {}
        code = error.get("code") if isinstance(error.get("code"), str) else error.get("type")
        logger.warning("The OpenAI-compatible service answered %s to %s", e.code, path)
        if e.code == 401:
            return AIError("login", "ai_key_invalid" if self._key else "ai_no_key", engine=self.kind)
        if e.code == 403:
            return AIError("login", "ai_permission_denied", engine=self.kind)
        if e.code == 404 and path == "/chat/completions":
            return AIError("missing", "ai_model_not_found", engine=self.kind, model=self.model)
        if e.code == 429:
            if code == "insufficient_quota":
                return AIError("limit", "ai_quota_exceeded", engine=self.kind)
            return AIError("limit", "ai_rate_limited", engine=self.kind)
        if engine.no_credit(e.code, str(error.get("message"))):
            return AIError("limit", "ai_quota_exceeded", engine=self.kind)
        return AIError("other", "ai_http_error", engine=self.kind, status=e.code)

    # ---------- a question ----------

    def _messages(self, question, mode):
        system = question.system if mode == "json_schema" else question.prompt_with_schema()
        if question.document:
            if not self.capabilities().reads_pdf:
                raise AIError("other", "ai_bad_answer", engine=self.kind)
            data = base64.standard_b64encode(question.document["data"]).decode("ascii")
            user = [{"type": "file", "file": {"filename": question.document.get("filename") or "document.pdf",
                                              "file_data": f"data:application/pdf;base64,{data}"}},
                    {"type": "text", "text": question.message}]
        else:
            user = question.message
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def _body(self, question, mode):
        body = {"model": self.model, "messages": self._messages(question, mode)}
        if mode == "json_schema":
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": question.name, "schema": schemas.for_api(question.schema), "strict": True}}
        elif mode == "json_object":
            body["response_format"] = {"type": "json_object"}
        return body

    def _ask(self, question, used):
        self.check()
        key = (self._address()[0], self.model)
        modes = MODES[MODES.index(_modes[key]):] if key in _modes else MODES
        for mode in modes:
            try:
                _, answer = self._open("/chat/completions", self._body(question, mode))
            except AIError as e:
                # A service that does not know this way of asking for JSON refuses the request: the next way is tried
                if e.code == "ai_http_error" and e.params.get("status") in (400, 422) and mode != MODES[-1]:
                    continue
                raise
            _modes[key] = mode
            used.add(_usage(answer))
            return self._answer(answer, question, used)
        raise AIError("other", "ai_no_answer", engine=self.kind, detail="")

    def _answer(self, answer, question, used):
        choices = answer.get("choices") if isinstance(answer, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        if isinstance(message.get("refusal"), str) and message["refusal"].strip() \
                or choice.get("finish_reason") == "content_filter":
            raise AIError("other", "ai_refusal", engine=self.kind)
        if choice.get("finish_reason") == "length":
            raise AIError("other", "ai_answer_cut", engine=self.kind)
        content = message.get("content")
        if isinstance(content, list):           # some services answer in parts
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict)
                              and isinstance(part.get("text"), str))
        return Answer(data=engine.checked(schemas.json_object(content), question, self.kind), usage=used,
                      model=str(answer.get("model") or self.model))

    def test(self):
        """The models the service offers (`GET /models`): it checks the address and the key, and costs nothing. If a
        model is chosen and the service lists its models, the chosen one must be among them."""
        _, answer = self._open("/models", timeout=TEST_TIMEOUT)
        listed = answer.get("data") if isinstance(answer, dict) else None
        models = sorted({str(m["id"]) for m in listed if isinstance(m, dict) and isinstance(m.get("id"), str)}) \
            if isinstance(listed, list) else []
        if self.model and models and self.model not in models:
            raise AIError("missing", "ai_model_not_found", engine=self.kind, model=self.model)
        return {"model": self.model, "models": models[:200]}


def _usage(answer):
    used = answer.get("usage") if isinstance(answer, dict) and isinstance(answer.get("usage"), dict) else {}
    details = used.get("prompt_tokens_details") if isinstance(used.get("prompt_tokens_details"), dict) else {}
    cached = whole(details.get("cached_tokens"))
    return Usage(input_tokens=max(whole(used.get("prompt_tokens")) - cached, 0), cache_read_tokens=cached,
                 output_tokens=whole(used.get("completion_tokens")), requests=1, reported=bool(used))
