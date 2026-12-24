"""Which engine the user has chosen, and how it is set up.

In config.json (see `config.DEFAULTS["ai"]`):

    "ai": {
        "engine": "anthropic",              // "claude_code" | "codex" | "anthropic" | "openai_compatible" | null
        "models": {"anthropic": "claude-sonnet-5-5"},   // the model chosen for each engine (none: its default)
        "base_url": "http://127.0.0.1:11434/v1",        // the address of the OpenAI-compatible service
        "language": "es",                   // the last language the page asked for (see `language`)
        "max_cost_per_batch": 2.0,          // pay-per-use engines of a known price: the most dollars of one batch
        "max_items_per_batch": 100,         // pay-per-use engines: the most questions of one batch
        "prices": null                      // {"input", "output"}: dollars per million tokens of the
                                            // OpenAI-compatible model in use, forgotten when another one is
                                            // chosen (the other engines have their table)
    }

Keys live in secrets.json, readable by the user only, and never leave it: no answer carries them (only whether
there is one), no log line names them, no error detail repeats them.

    "ai_keys": {"anthropic": "…", "openai_compatible": {"https://api.openai.com/v1": "…"}}

An OpenAI-compatible key belongs to the address it was saved for: another address gets no key.
"""

import math
import re

from .. import config
from ..errors import AIError, ListlarkError
from . import anthropic_api, claude_code, codex, language, openai_compat, prices

ENGINES = {"claude_code": claude_code.ClaudeCode, "codex": codex.Codex, "anthropic": anthropic_api.Anthropic,
           "openai_compatible": openai_compat.OpenAICompatible}
KINDS = tuple(ENGINES)
SECRETS = "ai_keys"
MAX_COST = 1000.0               # the highest cap a batch can be given, in dollars
MAX_ITEMS = 1000
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}")      # never starts like an option of a program
_KEY = re.compile(r"[\x21-\x7e]{8,500}")


def checked_key(key):
    """The key as it can be sent (one line of plain characters), or ListlarkError `invalid_value`: a key that cannot
    be sent would end up inside the error of whoever tried."""
    if not isinstance(key, str) or not _KEY.fullmatch(key.strip()):
        raise _invalid("api_key")
    return key.strip()


def _invalid(field):
    return ListlarkError("invalid_value", field=field)


def chosen():
    """The kind of engine chosen, or None. A kind that does not exist counts as one (the page is told)."""
    kind = config.get("ai.engine")
    return kind if isinstance(kind, str) and kind else None


def model_for(kind):
    models = config.table("ai.models")
    model = models.get(kind)
    return model if isinstance(model, str) and _MODEL.fullmatch(model) else None


def base_url():
    url = config.get("ai.base_url")
    return url if isinstance(url, str) and url.strip() else None


def _normal_url(url):
    try:
        return openai_compat.parse_base_url(url)[0]
    except AIError:
        return None


def api_key(kind, url=None):
    """The key saved for `kind` (for an OpenAI-compatible engine, for its address), or None."""
    keys = config.secret(SECRETS)
    keys = keys if isinstance(keys, dict) else {}
    if kind == "openai_compatible":
        by_address = keys.get(kind) if isinstance(keys.get(kind), dict) else {}
        found = by_address.get(_normal_url(url or base_url()) or "")
    else:
        found = keys.get(kind)
    return found if isinstance(found, str) and found else None


def _write_key(kind, key, url=None):
    keys = config.secret(SECRETS)
    keys = keys if isinstance(keys, dict) else {}
    if kind == "openai_compatible":
        address = _normal_url(url or base_url())
        if not address:
            raise AIError("missing", "ai_base_url_missing")
        by_address = dict(keys.get(kind)) if isinstance(keys.get(kind), dict) else {}
        if key:
            by_address[address] = key
        else:
            by_address.pop(address, None)
        keys[kind] = by_address
    elif key:
        keys[kind] = key
    else:
        keys.pop(kind, None)
    # Saved whole: merging into what is there could not take a key away
    config.delete_secret(SECRETS)
    if keys:
        config.set_secret(SECRETS, keys)


def build(kind, model=None, url=None, key=None):
    """An engine of `kind` with these settings (the saved ones for what is not given)."""
    if kind not in ENGINES:
        raise AIError("missing", "ai_engine_unknown", engine=str(kind)[:40])
    model = model or model_for(kind)
    if kind == "anthropic":
        return anthropic_api.Anthropic(model, api_key=key or api_key(kind))
    if kind == "openai_compatible":
        url = url or base_url()
        return openai_compat.OpenAICompatible(model, base_url=url, api_key=key or api_key(kind, url))
    return ENGINES[kind](model)


def selection():
    """What tells the engine chosen from any other: its kind, its model and, if it has them, its address and its key."""
    kind = chosen()
    return kind, model_for(kind), base_url() if kind == "openai_compatible" else None, api_key(kind)


def current():
    """The engine chosen, with its settings. AIError `ai_engine_not_chosen` if there is none yet."""
    kind = chosen()
    if not kind:
        raise AIError("missing", "ai_engine_not_chosen")
    return build(kind)


def _number(value, field, low, high, whole=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high or (whole and int(value) != value):
        raise _invalid(field)
    return int(value) if whole else float(value)


def _prices(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"input", "output"}:
        raise _invalid("prices")
    return {name: _number(value.get(name), f"prices.{name}", 0, 10_000) for name in ("input", "output")}


def update(body):
    """Change the engine settings with what the page sent (any of "engine", "model", "base_url", "api_key",
    "language", "max_cost_per_batch", "max_items_per_batch", "prices"). Raises ListlarkError `invalid_value`
    (field) or AIError for an address that cannot be used; nothing is written then.

    `model` is for the engine being chosen (or the one already chosen); "" or null goes back to its default.
    `api_key` is only ever written: "" or null removes the saved one.
    `prices` are the ones of the OpenAI-compatible model in use: another model, or another address, is left without
    them unless they come in the same body.
    """
    if not isinstance(body, dict):
        raise _invalid("body")
    changes, kind = {}, chosen()
    if "engine" in body:
        kind = body["engine"]
        if kind is not None and kind not in ENGINES:
            raise _invalid("engine")
        changes["engine"] = kind
    url = base_url()
    if "base_url" in body:
        url = body["base_url"]
        if url in (None, ""):
            url = None
        else:
            if not isinstance(url, str) or len(url) > 300:
                raise _invalid("base_url")
            url = openai_compat.parse_base_url(url)[0]      # AIError when it cannot be used
        changes["base_url"] = url
    if "model" in body:
        model = body["model"]
        if not kind:
            raise _invalid("engine")
        if model in (None, ""):
            model = None
        elif not isinstance(model, str) or not _MODEL.fullmatch(model.strip()) \
                or (kind == "anthropic" and model.strip() not in anthropic_api.Anthropic.MODELS):
            raise _invalid("model")
        else:
            model = model.strip()
        changes["models"] = {kind: model}
    if "language" in body:
        code = language.normal(body["language"])
        if not code:
            raise _invalid("language")
        changes["language"] = code
    if "max_cost_per_batch" in body:
        changes["max_cost_per_batch"] = _number(body["max_cost_per_batch"], "max_cost_per_batch", 0, MAX_COST)
    if "max_items_per_batch" in body:
        changes["max_items_per_batch"] = _number(body["max_items_per_batch"], "max_items_per_batch", 1, MAX_ITEMS,
                                                 whole=True)
    if "prices" in body:
        changes["prices"] = _prices(body["prices"])
    else:
        before = _normal_url(base_url()), model_for("openai_compatible")
        after = _normal_url(url), changes.get("models", {}).get("openai_compatible", before[1])
        if any(was and was != now for was, now in zip(before, after)):      # not the first address or model chosen
            changes["prices"] = None
    key = None
    if "api_key" in body:
        key = body["api_key"]
        if key in (None, ""):
            key = ""
        else:
            key = checked_key(key)
        if kind not in ("anthropic", "openai_compatible"):
            raise _invalid("api_key")
    if changes:
        config.update({"ai": changes})
    if key is not None:
        _write_key(kind, key, url)


def limits():
    """{"max_cost_per_batch": dollars, "max_items_per_batch"}: the settings, or their defaults when they say
    something else."""
    defaults = config.DEFAULTS["ai"]
    cost, items = config.get("ai.max_cost_per_batch"), config.get("ai.max_items_per_batch")
    try:
        cost = _number(cost, "", 0, MAX_COST)
    except ListlarkError:
        cost = defaults["max_cost_per_batch"]
    try:
        items = _number(items, "", 1, MAX_ITEMS, whole=True)
    except ListlarkError:
        items = defaults["max_items_per_batch"]
    return {"max_cost_per_batch": cost, "max_items_per_batch": items}


def custom_prices():
    try:
        return _prices(config.get("ai.prices"))
    except ListlarkError:
        return None


def prices_of(e):
    """{"input", "output", "search"} per million tokens (and per search) for an engine as it is set up, or None:
    nothing for subscriptions and models on this computer, and None when the price is not known."""
    if e.capabilities().billing != "pay_per_use":
        return None
    return prices.of(e.kind, e.model, custom_prices() if e.kind == "openai_compatible" else None)


def _engine_summary(kind):
    e = build(kind)
    cls = ENGINES[kind]
    return {"kind": kind, "installed": cls.installed(), "models": list(cls.MODELS),
            "default_model": cls.default_model() or None, "chosen_model": model_for(kind),
            "needs_key": bool(e.needs_key), "needs_base_url": cls.needs_base_url,
            "has_key": bool(api_key(kind)) if kind in ("anthropic", "openai_compatible") else False,
            "capabilities": e.capabilities().as_dict()}


def describe():
    """The engine settings as the page shows them (never a key: only whether there is one)."""
    kind, problem, e = chosen(), None, None
    try:
        e = current()
        e.check()
    except AIError as failure:
        problem = failure.as_dict()
    custom = custom_prices()
    return {
        "engine": kind,
        "model": (e.model or None) if e else None,
        "base_url": base_url(),
        "has_key": bool(e and api_key(e.kind)),
        "key_source": e.key_source if isinstance(e, anthropic_api.Anthropic) else ("saved" if e and api_key(e.kind)
                                                                                    else None),
        "capabilities": e.capabilities().as_dict() if e else None,
        "ready": e is not None and problem is None,
        "problem": problem,
        "language": language.current(),
        "limits": {**limits(), "currency": prices.CURRENCY},
        "prices": {**prices.table(kind or ""), "custom": custom},
        "engines": [_engine_summary(name) for name in KINDS],
        "presets": dict(openai_compat.PRESETS),
    }
