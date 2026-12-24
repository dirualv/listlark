"""Which meters there are, which are switched on, which are shown, and the user's personal criteria.

Four kinds of meter, which never repeat each other's information:

    fit          how well an offer matches the profile (skills, role, seniority, sector), for any profession
    reputation   what the company is like as a place to work: an opinion the AI writes from what it finds on the
                 internet, with its sources and its date. Only with engines that can search; with a pay-per-use
                 engine only once the user has allowed it (`with_paid_engines`)
    salary       what an offer that publishes no salary pays: read in its text or, if it is not there, estimated from
                 what the AI finds on the internet, always shown as an estimate and with its sources. It needs the
                 same as the reputation
    criteria     the user's own criteria, described in plain words: each offer gets 0 to 100 and a short reason

Any of them can be hidden (`visible`): a hidden meter is not shown, but whatever it already said is kept.

In config.json:

    "scoring": {
        "enabled": false,                       // nothing is assessed until the user switches the meters on
        "meters": {
            "fit": {"visible": true},
            "reputation": {"enabled": true, "visible": true, "with_paid_engines": false},
            "salary": {"enabled": true, "visible": true, "with_paid_engines": false}
        },
        "criteria": [
            {
                "id": "work_life_balance",      // [a-z0-9_], at most 40; unique. Results are kept under it
                "name": "Work–life balance",    // at most 60 characters: how the page calls it
                "description": "What the posting says about reasonable hours, flexibility, shifts, on-call duty
                                and travel.",       // at most 1000 characters: what the AI is told to judge
                "enabled": false,               // assessed only when switched on (off by default)
                "visible": true,                // shown in the list of offers
                "template": "work_life_balance" // optional: the example it was started from
            }
        ]
    }

At most MAX_CRITERIA criteria. The level of a score: "high" from 60, "medium" from 35, "low" below (as the page
draws it).
"""

import re

from .. import config
from ..errors import ListlarkError
from . import templates

MAX_CRITERIA = 10
MAX_NAME, MAX_DESCRIPTION = 60, 1000
LEVELS = (("high", 60), ("medium", 35), ("low", 0))
_ID = re.compile(r"[a-z0-9_]{1,40}")


def _invalid(field):
    return ListlarkError("invalid_value", field=field)


def level(score):
    """"high", "medium" or "low" for a score from 0 to 100; None without one."""
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    return next(name for name, start in LEVELS if score >= start)


def switched_on():
    """Has the user switched the meters on? Only the value true does."""
    return config.flag("scoring.enabled")


def settings():
    """{"fit": {"visible"}, "reputation": {"enabled", "visible", "with_paid_engines"}, "salary": {the same}}, from the
    settings (a value of the wrong kind counts as its default)."""
    defaults = config.DEFAULTS["scoring"]["meters"]
    given = config.table("scoring.meters")
    out = {}
    for meter, fields in defaults.items():
        own = given.get(meter) if isinstance(given.get(meter), dict) else {}
        out[meter] = {name: own[name] if isinstance(own.get(name), bool) else default
                      for name, default in fields.items()}
    return out


def _criterion(entry, index, strict):
    """A criterion as it is kept, or None (or ListlarkError `invalid_value`, when `strict`) if it is not one."""
    field = f"criteria[{index}]"

    def fail(name):
        if strict:
            raise _invalid(f"{field}.{name}")
        return None

    if not isinstance(entry, dict):
        return fail("") if strict else None
    name = entry.get("name")
    description = entry.get("description")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME:
        return fail("name")
    if not isinstance(description, str) or not description.strip() or len(description.strip()) > MAX_DESCRIPTION:
        return fail("description")
    cid = entry.get("id")
    if cid is not None and (not isinstance(cid, str) or not _ID.fullmatch(cid)):
        return fail("id")
    out = {"id": cid, "name": " ".join(name.split()), "description": description.strip()}
    for flag, default in (("enabled", False), ("visible", True)):
        value = entry.get(flag, default)
        if not isinstance(value, bool):
            fail(flag)                  # raises when strict; otherwise the default is taken
            value = default
        out[flag] = value
    template = entry.get("template")
    if template is not None:
        if template not in {t["id"] for t in templates.TEMPLATES}:
            if strict:
                raise _invalid(f"{field}.template")
        else:
            out["template"] = template
    return out


def _new_id(name, taken):
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30] or "criterion"
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}_{n}", n + 1
    return candidate


def _complete(found, strict):
    """Give every criterion an id (a new one is made from its name), and check that ids are unique."""
    taken, seen = {c["id"] for c in found if c["id"]}, set()
    for i, c in enumerate(found):
        if c["id"] is not None and c["id"] in seen:
            if strict:
                raise _invalid(f"criteria[{i}].id")
            c["id"] = None
        if c["id"] is None:
            # a new criterion: the id of its template if it is free, otherwise one made from its name
            c["id"] = c["template"] if c.get("template") and c["template"] not in taken else _new_id(c["name"], taken)
            taken.add(c["id"])
        seen.add(c["id"])
    return found


def criteria():
    """The personal criteria of the settings (whatever in them is not a criterion is left out)."""
    listed = config.get("scoring.criteria")
    found = [c for c in (_criterion(entry, i, False) for i, entry in
                         enumerate(listed if isinstance(listed, list) else [])) if c]
    return _complete(found[:MAX_CRITERIA], strict=False)


def enabled_criteria():
    return [c for c in criteria() if c["enabled"]]


def update(body):
    """Change the meters with what the page sent: any of "enabled" (true or false), "meters" (as `settings`
    returns it, or a part of it) and "criteria" (the whole list). Raises ListlarkError `invalid_value` (field) or
    `criteria_too_many` (max); nothing is written then."""
    if not isinstance(body, dict):
        raise _invalid("body")
    changes = {}
    if "enabled" in body:
        if not isinstance(body["enabled"], bool):
            raise _invalid("enabled")
        changes["enabled"] = body["enabled"]
    if "meters" in body:
        given, defaults, meters = body["meters"], config.DEFAULTS["scoring"]["meters"], {}
        if not isinstance(given, dict):
            raise _invalid("meters")
        for meter, fields in given.items():
            if meter not in defaults or not isinstance(fields, dict):
                raise _invalid(f"meters.{meter}")
            for name, value in fields.items():
                if name not in defaults[meter] or not isinstance(value, bool):
                    raise _invalid(f"meters.{meter}.{name}")
            meters[meter] = dict(fields)
        changes["meters"] = meters
    if "criteria" in body:
        listed = body["criteria"]
        if not isinstance(listed, list):
            raise _invalid("criteria")
        if len(listed) > MAX_CRITERIA:
            raise ListlarkError("criteria_too_many", max=MAX_CRITERIA)
        found = _complete([_criterion(entry, i, True) for i, entry in enumerate(listed)], strict=True)
        changes["criteria"] = found
    if changes:
        config.update({"scoring": changes})


def describe(code):
    """The meters as the page shows them: {"enabled", "meters", "criteria", "templates" (in the language `code`),
    "max_criteria", "levels"}."""
    return {"enabled": switched_on(), "meters": settings(), "criteria": criteria(),
            "templates": templates.in_language(code), "max_criteria": MAX_CRITERIA,
            "levels": {name: start for name, start in LEVELS}}
