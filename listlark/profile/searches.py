"""Searches proposed from the profile: target roles, and the other names employers publish each one under.

The AI proposes; the user decides. Nothing proposed is used until the page accepts it:

- the role names go into the page's own list of target roles (the page keeps it, in its store);
- the other names go into the settings, `search.role_synonyms` ({"role in lower case": ["Other name", …]}), where a
  sync uses them (see `listlark.offers.roles`): `accept` merges them in, without losing the ones there were.
"""

import re

from .. import config
from ..ai import cost, engine, language, prompts
from ..ai import settings as ai_settings
from ..errors import ListlarkError
from . import profile

MAX_ROLES = 8
MAX_OTHER_NAMES = 5
MAX_NAME = 60

_TEXT = {"type": "string"}
SCHEMA = {
    "type": "object",
    "properties": {"roles": {"type": "array", "maxItems": MAX_ROLES, "items": {
        "type": "object",
        "properties": {"name": _TEXT, "other_names": {"type": "array", "items": _TEXT, "maxItems": MAX_OTHER_NAMES},
                       "why": _TEXT},
        "required": ["name", "other_names", "why"], "additionalProperties": False}}},
    "required": ["roles"], "additionalProperties": False,
}


def _name(value):
    """A role name as a search can use it: one line, not too long, with at least one letter; "" otherwise."""
    name = " ".join(value.split()) if isinstance(value, str) else ""
    return name if 1 < len(name) <= MAX_NAME and re.search(r"[^\W\d_]", name) else ""


def _clean(answer):
    roles, seen = [], set()
    for entry in answer.get("roles") or []:
        name = _name(entry.get("name"))
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        others = []
        for other in entry.get("other_names") or []:
            other = _name(other)
            if other and other.lower() != name.lower() and other.lower() not in (o.lower() for o in others):
                others.append(other)
        roles.append({"name": name, "other_names": others[:MAX_OTHER_NAMES],
                      "why": " ".join(str(entry.get("why") or "").split())[:240]})
    return roles[:MAX_ROLES]


def propose(current_roles=None, requested_language=None, ai=None):
    """{"roles": [{"name", "other_names", "why"}], "language", "usage"}: what the AI proposes from the profile.
    `current_roles`: the roles the user already searches for (so that the proposal can build on them).

    Raises ListlarkError `profile_missing`, or AIError when the engine does not answer.
    """
    content = profile.require()
    ai = ai or ai_settings.current()
    ai.check()
    code = language.current(requested_language)
    current = [r for r in (_name(role) for role in current_roles or []) if r][:30]
    question = engine.Question(
        system=prompts.render("searches_system", language=language.name(code)),
        message=prompts.render("searches_message", profile=profile.as_text(content),
                               current_roles=", ".join(current), language=language.name(code)),
        schema=SCHEMA, name="searches", max_output_tokens=8000)
    price = ai_settings.prices_of(ai)
    answer = cost.ask(ai, question, price)
    return {"roles": _clean(answer.data), "language": code,
            "usage": {**answer.usage.as_dict(), "cost": cost.cost_of(answer.usage, price)}}


def accept(roles):
    """Merge the other names of the accepted roles into `search.role_synonyms`. `roles`: [{"name", "other_names"}].
    Returns the synonyms as they are now. Raises ListlarkError `invalid_value` (field)."""
    if not isinstance(roles, list) or not roles or len(roles) > 30:
        raise ListlarkError("invalid_value", field="roles")
    table = config.table("search.role_synonyms")
    for i, entry in enumerate(roles):
        name = _name(entry.get("name")) if isinstance(entry, dict) else ""
        others = entry.get("other_names", []) if isinstance(entry, dict) else None
        if not name or not isinstance(others, list) or len(others) > 20:
            raise ListlarkError("invalid_value", field=f"roles[{i}]")
        key = name.lower()
        known = [o for o in table.get(key, []) if isinstance(o, str)] if isinstance(table.get(key), list) else []
        for other in others:
            other = _name(other)
            if other and other.lower() != key and other.lower() not in (k.lower() for k in known):
                known.append(other)
        if known:
            table[key] = known
    config.set("search.role_synonyms", table)
    return table
