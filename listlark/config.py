"""Settings and secrets of the user.

Two files in the data folder, never in the repository:

    config.json    what the user has chosen. Only what differs from DEFAULTS needs to be there.
    secrets.json   tokens and passwords, readable by the user only.

`config.example.json` in the repository shows every setting with a safe example value.

The files are written by hand, so they are read with care. A file that is not there means "the defaults"; a file that
is there but cannot be read (a comma too many) also gives the defaults, but it is reported (`config.problem()`, and
once in the log) and never written over: `update`, `set`, `set_secret` and `delete_secret` raise `config_unreadable`.
A setting of the wrong type must never make the app fail: see `flag`, `strings` and `table`.

    config.get("search.max_age_hours")      a setting, by dotted path
    config.flag("scoring.enabled")          an on/off setting: only the value true switches it on
    config.strings(path), config.table(path)    a list of texts, an object: empty if the file says anything else
    config.update({"search": {...}})        change settings (merged into config.json)
    config.update(changes, replace=["search.location"])     … putting those values in place of what was there
    config.secret("apify_token")            a secret, or None
    config.set_secret("email", {...})       store a secret; config.delete_secret("email") removes it
"""

import copy
import json
import os
import threading

from . import __version__, jsonstore, log, paths
from .errors import ListlarkError

logger = log.get("config")

# Job sites whose postings the Google source looks for. A posting can only be read if `listlark.offers.links`
# recognises its address.
GOOGLE_SITES = ["jobs.ashbyhq.com", "boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co",
                "apply.workable.com", "ats.rippling.com", "jobs.personio.com", "wellfound.com/jobs"]

DEFAULTS = {
    "server": {
        "port": 8765,
        "idle_shutdown_minutes": 15,        # only when the operating system starts the server on demand
    },
    "http": {
        # How Listlark introduces itself to the job sites it reads
        "user_agent": f"Listlark/{__version__} (personal job-search organizer)",
        "accept_language": "en",
    },
    "profile": {
        "fields": [],                       # [{"label": "E-mail", "value": "…", "display": "…"}]: copied by a click
        "cv": None,                         # {"file": "cv.pdf", "name": "My CV.pdf"}: a file in files/ (data folder)
    },
    "search": {
        "max_age_hours": 168,               # offers published (or republished) longer ago are left out
        "max_roles": 15,
        "role_synonyms": {},                # {"role in lower case": ["Other name", …]}
        "role_spellings": {},               # {"ecommerce": ["e-commerce"]}: ways of writing one word (offers.roles)
        "excluded_companies": [],           # [{"name": "…", "reason": "…"}]: never shown, from any source
        "location": None,                   # None: every offer fits. Otherwise a profile for offers.location
        "location_choices": None,           # {"country": "PT", "remote_home": true, "remote_region": true,
                                            # "remote_world": false, "cities": ["Lisbon"]}: the simple choices the
                                            # page offers, which builds `location` from them as it saves them (see
                                            # offers.places): written here, they change nothing by themselves
        "location_custom_backup": None,     # the `location` written by hand that simple choices replaced, kept
        # The page leaves out the offers whose salary is known, in the same currency, and below this one (the top of
        # their range, brought to a year: a month x12, a day x220, an hour x1760). Different currencies, and salaries
        # that cannot be read, are never left out. {"amount": 40000, "currency": "EUR", "period": "year"} or None;
        # period: "year" | "month" | "day" | "hour"
        "min_salary": None,
        "without_salary": "show",           # offers that say no salary: "show" (marked), "last" (after the ones
                                            # that say it) or "hide"
    },
    "sources": {
        "boards": {"enabled": True, "user_agent": None},
        # Where the searches look: "" is worked out from search.location_choices (see offers.places); a text written
        # here is used as it is
        "google_apify": {"enabled": False, "sites": GOOGLE_SITES, "location_terms": "", "country_code": "",
                         "language_code": "", "pages": 2},
        "linkedin_apify": {"enabled": False, "location": "", "fetch_logos": True},
        "email_alerts": {"enabled": False, "host": "imap.gmail.com", "port": 993},
    },
    "schedule": {                           # the automatic sync: see listlark.schedule
        "enabled": False,
        "times": ["08:00"],                 # 1 to 4 local times, "HH:MM"
        "days": "every_day",                # "every_day" | "weekdays"
        "sources": "free",                  # "free": company job boards and mail alerts only; "all": Apify too
        "apify_monthly_cap": 4.5,           # dollars: paid sources are left out once this month's Apify use reaches it
        "notify": True,                     # a notice of the system when good offers arrive
        "notify_min_fit": 70,               # a fit (%) at or above this is a good offer
    },
    "replies": {                            # employers' replies read in the mail at every sync: see listlark.replies
        "enabled": False,                   # they send the mails that name a company of an application to the AI
        "mailboxes": ["alerts"],            # where they are looked for: "alerts" (the job alerts'), "own" (the one
                                            # entered for them), both or none
        "host": "",                         # the IMAP server of the "own" mailbox ("": worked out from its address)
        "port": 993,
        "max_per_check": 20,                # mails handed to the AI in one reading (the rest wait for the next)
        "days_back": 60,                    # how far back the first reading looks, and one with a new application or
                                            # mailbox
    },
    "reader": {
        "auto_logo_recovery": False,        # read saved applications again, unasked, to find their company logo
    },
    "scoring": {
        "enabled": False,                   # AI meters: they send the profile and the offers to the AI engine
        "locale": None,                     # the LANG the AI engine is started with; None: the one of this computer
        "meters": {                         # see listlark.scoring.meters
            "fit": {"visible": True},
            # only with engines that search the internet; with a pay-per-use engine, only if `with_paid_engines`
            "reputation": {"enabled": True, "visible": True, "with_paid_engines": False},
            "salary": {"enabled": True, "visible": True, "with_paid_engines": False},   # the same, one offer at a time
        },
        "criteria": [],                     # personal criteria: [{"id", "name", "description", "enabled", "visible"}]
    },
    "ai": {                                 # the AI engine: see listlark.ai.settings
        "engine": None,                     # "claude_code" | "codex" | "anthropic" | "openai_compatible"
        "models": {},                       # {engine: model}; an engine without one uses its default
        "base_url": None,                   # the address of an OpenAI-compatible service
        "language": None,                   # the language the AI writes in, as the page last said it
        "max_cost_per_batch": 2.0,          # pay-per-use engines of a known price: the most dollars of one batch
        "max_items_per_batch": 100,         # pay-per-use engines: the most questions of one batch
        "prices": None,                     # {"input", "output"}: dollars per million tokens (OpenAI-compatible)
    },
    "ui": {                                 # what the web page starts with, and the user's own words for places
        "english_only_default": False,      # does the list of offers start showing only the ones written in English?
        "default_roles": [],                # the target roles until the user changes them in the page
        "default_job_sites": [],            # the same for the job sites to keep at hand: [{"name", "url"}]
        "default_phrases": [],              # the same for the phrases of Summary (none: the ones the page brings)
        "location_summary": "",             # how the page words where the offers must be from
        "location_no_fit": "",              # the hint of the filter with the offers that do not fit
        "location_placeholder": "",         # the hint inside the location field of an application
        "home_country_pattern": "",         # a place that ends like this is shown by its city alone
        "place_aliases": [],                # [[pattern, shown as, pattern flags]] for short place names
        "place_labels": {},                 # {"Portugal": "all of Portugal"}: how a search location is worded
    },
    "extensions": [],                       # names of private extensions in the data folder to load
    "setup": {
        "completed_at": None,               # when the welcome guide was finished or skipped (ISO); None: not yet
        "autostart_offered": False,         # the launcher has already asked whether Listlark should start by itself
    },
}

_lock = threading.RLock()
_cache = {}             # which file → (its stamp, its content, whether it is there but cannot be read)
_merged = None          # (which config.json and its stamp, the defaults with its content on top)
_reported = {}          # which unreadable file → the stamp it had when the log said so


def _merge(base, extra):
    """`base` with `extra` on top. Dictionaries are merged key by key; anything else is replaced."""
    result = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _stamp(path):
    try:
        s = path.stat()
        return s.st_mtime_ns, s.st_size, s.st_mode
    except OSError:
        return None


def _load(path):
    """(the content of a JSON object file, whether it is there but cannot be read). A file saved "with BOM" is as
    good as one without."""
    try:
        content = jsonstore.read_bytes(path)
        data = {} if content is None else json.loads(content)
    except (ListlarkError, ValueError):
        return {}, True
    return (data, False) if isinstance(data, dict) else ({}, True)


def _entry(path):
    """(stamp, content, unreadable) of a settings file, read again only when it changes on disk."""
    with _lock:
        stamp = _stamp(path)
        if stamp and stamp[2] & 0o077 and os.name != "nt" and not path.is_symlink():
            # Tokens and passwords are for the user alone, and so are the settings (the profile, the target roles,
            # the excluded companies): a file that others can read (one written by hand, or copied from the example)
            # stops being so the first time it is read
            try:
                os.chmod(path, stamp[2] & 0o700)        # what the user had; nothing for anybody else
            except OSError:
                pass
            stamp = _stamp(path)
        cached = _cache.get(str(path))
        if cached and cached[0] == stamp:
            return cached
        data, unreadable = _load(path) if stamp else ({}, False)
        if unreadable and _reported.get(str(path)) != stamp:
            # Said once for each state of the file, and by its name alone: where it is depends on who the user is
            _reported[str(path)] = stamp
            logger.error("%s cannot be read: it is not valid JSON, or not a JSON object, or this account may not open "
                         "it. Until it is corrected the default settings are used and nothing is saved in it",
                         path.name)
        _cache[str(path)] = (stamp, data, unreadable)
        return _cache[str(path)]


def _file(path):
    """The content of a JSON object file ({} if it is missing or cannot be read)."""
    return _entry(path)[1]


def _writable(path):
    """The content of a settings file that is about to be changed. A file that is there but cannot be read is never
    written over: what the user wrote in it would be lost for one comma too many."""
    _, data, unreadable = _entry(path)
    if unreadable:
        raise ListlarkError("config_unreadable", file=path.name)
    return data


def version():
    """Something that is different whenever the settings may be different (one look at the file, no reading)."""
    file = paths.config_file()
    return str(file), _stamp(file)


def reset_cache():
    global _merged
    with _lock:
        _cache.clear()
        _merged = None


def _dig(data, path, default=None):
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            return default
        data = data[part]
    return data


def _nested(path, value):
    for part in reversed(path.split(".")):
        value = {part: value}
    return value


# ---------- settings ----------

def _settings():
    """All settings, merged once for each state of config.json. Shared: whoever gets it must not change it."""
    global _merged
    with _lock:
        path = paths.config_file()
        stamp, data, _ = _entry(path)
        key = (str(path), stamp)
        if _merged is None or _merged[0] != key:
            _merged = (key, _merge(DEFAULTS, data))
        return _merged[1]


def get(path, default=None):
    """One setting, by dotted path. Settings are asked for all the time (for every offer of a sync), so only the
    value returned is copied."""
    return copy.deepcopy(_dig(_settings(), path, default))


def flag(path):
    """Is this on/off setting switched on? Only the value true counts: a text such as "false" does not."""
    return _dig(_settings(), path) is True


def is_port(value):
    """Is a value of the settings the number of a port? (True is a number for Python.)"""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def strings(path):
    """A setting that is a list of texts: its non-empty texts, or [] if it is anything else."""
    value = _dig(_settings(), path)
    return [item for item in value if isinstance(item, str) and item.strip()] if isinstance(value, list) else []


def table(path):
    """A setting that is an object: the object, or {} if it is anything else."""
    value = _dig(_settings(), path)
    return copy.deepcopy(value) if isinstance(value, dict) else {}


def problem():
    """None, or {"file": name} of the settings file that is there but cannot be read (not JSON, not an object)."""
    for path in (paths.config_file(), paths.secrets_file()):
        if _entry(path)[2]:
            return {"file": path.name}
    return None


def update(changes, replace=()):
    """Merge `changes` into the user's config.json, in one write. Objects are merged key by key; the dotted paths
    in `replace` (each of them in `changes`) take the value `changes` gives them as it is, whatever was there: an
    object that must not keep the keys it had. Raises ListlarkError `config_unreadable` (file) instead of writing
    over a file that cannot be read."""
    with _lock:
        merged = _merge(_writable(paths.config_file()), changes)
        for path in replace:            # each one is in `changes`, so the objects above it are there too
            *parents, last = path.split(".")
            node = merged
            for part in parents:
                node = node[part]
            node[last] = copy.deepcopy(_dig(changes, path))
        paths.ensure_private_dir(paths.data_dir())
        jsonstore.write(paths.config_file(), merged)
        reset_cache()


def set(path, value):       # noqa: A001 — reads naturally as config.set("a.b", value)
    update(_nested(path, value))


# ---------- secrets ----------

def secret(path, default=None):
    return copy.deepcopy(_dig(_file(paths.secrets_file()), path, default))


def set_secret(path, value):
    with _lock:
        merged = _merge(_writable(paths.secrets_file()), _nested(path, value))
        paths.ensure_private_dir(paths.data_dir())
        jsonstore.write(paths.secrets_file(), merged)
        reset_cache()


def delete_secret(path):
    with _lock:
        data = copy.deepcopy(_writable(paths.secrets_file()))
        *parents, last = path.split(".")
        node = data
        for part in parents:
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict) and last in node:
            del node[last]
            jsonstore.write(paths.secrets_file(), data)
            reset_cache()
