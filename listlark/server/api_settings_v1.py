"""The routes of the neutral API for the settings page and the welcome guide. They are part of `/api/v1` (see
`listlark.server.api_v1`), under the same checks, and answer the same way: English names, and errors as
{"error": {"code", "params"}}.

    GET  /api/v1/settings           what the settings page shows (see `describe`)
    PUT  /api/v1/settings           change any part of it: checked as a whole and written at once, or nothing is
                                    written (422 `invalid_value` with `field`, the dotted name of what is wrong);
                                    the answer is the whole of it again
    GET  /api/v1/countries          the countries the user can say they live in (?language=en|de|es)

The automatic sync (`schedule`, see `listlark.schedule`) is changed here too: its settings are checked as the page
sends them (any of them; each one as a whole) and, when the ones that say when it runs change, the macOS job is
brought in line (`listlark.schedule.runner.settings_changed`). What it says about itself (`last_run`, `next_run`,
`how`, `notifications`) is read-only.

The page itself filters the offers by salary, as it already reads each offer's salary: the server only keeps the
minimum and what to do with offers that say none, and passes them on (here and in the data the page starts with).

Where the user can work is kept as simple choices (see `listlark.offers.places`) together with the profile built from
them, which is what the classifier reads. A profile written by hand is never replaced unasked: it is shown as
"custom" and can only be kept as it is, or replaced by sending other choices (or none, "any"); the one replaced is
kept in `search.location_custom_backup`.

Nothing secret goes out: whether the Apify token and the mailbox are there (`ready`), never what they are. The data
folder is shown with "~" for the home folder, so no answer carries the name of the user's account.
"""

import json
from pathlib import Path

from .. import config, jsonstore, log, paths, sources, store, sync, timeutil
from ..errors import ListlarkError
from ..offers import places
from ..schedule import runner as schedule_runner
from ..schedule import settings as schedule_settings
from . import handler, payloads_v1

logger = log.get("server.api_settings_v1")

MAX_AGE_CHOICES = (24, 72, 168, 336, 720)       # hours: a day, three days, a week, two weeks, a month
PERIODS = ("year", "month", "day", "hour")
WITHOUT_SALARY = ("show", "last", "hide")
MAX_SALARY = 1_000_000_000
APPLICATIONS = "tracking-aplicaciones-v1"       # where the page keeps the applications (see web/js/model.js)
MAX_FIELDS, MAX_LABEL, MAX_VALUE, MAX_DISPLAY = 50, 100, 2000, 200
MAX_EXCLUDED, MAX_COMPANY, MAX_REASON = 5000, 200, 500
SETTINGS_BODY = 1024 * 1024

# What the GET gives that cannot be changed: sent back, it is let through and left as it is
READ_ONLY = {"": ("data_folder",), "search": ("max_roles", "max_age_choices"), "search.location": ("summary",),
             "sources.*": ("ready",), "setup": ("completed_at", "show_welcome"),
             "schedule": ("last_run", "next_run", "how", "notifications")}


def _invalid(field):
    return ListlarkError("invalid_value", field=field)


# ---------- what the page is shown ----------

def _location():
    """{"mode": "any" | "simple" | "custom", "choices", "summary"}: how the offers are told apart by where they are.

    "any": no profile, every offer fits (`choices`: the last choices, if there are any, for the form to start
    from; `summary`: None). "simple": the profile was built from the choices. "custom": it was written by hand (or
    by another version of the builder): `choices` is None, and the summary says what can be known of it.

    summary: {"country": its code, if the table knows it, "region": the region of that country, if the profile
    takes remote offers of a region at all, "cities": the cities of the choices ([] for a custom profile),
    "home_label", "region_label": how a custom profile calls the country and the region (its `labels`), or None}.
    """
    profile, choices = config.get("search.location"), places.stored_choices()
    if not isinstance(profile, dict) or not profile:
        return {"mode": "any", "choices": choices, "summary": None}
    if choices and places.is_built(profile):
        c = places.country(choices["country"])
        return {"mode": "simple", "choices": choices,
                "summary": {"country": c.code, "region": c.region, "cities": list(choices["cities"]),
                            "home_label": None, "region_label": None}}
    code, labels = profile.get("home_code"), payloads_v1.location_labels()
    c = places.country(code.strip().upper()) if isinstance(code, str) and code.strip() else None
    region = profile.get("region")
    takes_region = isinstance(region, str) and region.strip() not in ("", places.NEVER)
    return {"mode": "custom", "choices": None,
            "summary": {"country": c.code if c else None, "region": c.region if c and takes_region else None,
                        "cities": [], "home_label": labels["home"] or _text_or_none(profile.get("home_label")),
                        "region_label": labels["region"]}}


def _text_or_none(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _min_salary():
    try:
        return _clean_salary(config.get("search.min_salary"), "search.min_salary")
    except ListlarkError:            # written by hand, and not one: no minimum
        return None


def search_part():
    """The part of the settings that decides which offers are listed."""
    without = config.get("search.without_salary")
    return {
        "max_roles": sync.max_roles(),
        "max_age_hours": timeutil.max_age_hours(),
        "max_age_choices": list(MAX_AGE_CHOICES),
        "min_salary": _min_salary(),
        "without_salary": without if without in WITHOUT_SALARY else "show",
        "location": _location(),
    }


def _has_applications():
    """Has the user saved any application? What cannot be read counts as yes: an installation in use must never
    be greeted as a new one."""
    try:
        text, _ = store.get(APPLICATIONS)
    except ListlarkError:
        return True
    if text is None or not text.strip():
        return False
    try:
        return json.loads(text) != []
    except ValueError:
        return True


def _has_synced():
    """Has a sync ever stored its offers? A file that cannot be read counts as yes, like the applications."""
    path = paths.state_file(paths.OFFERS)
    try:
        return path.exists() and jsonstore.read(path, "unreadable") != {}
    except ListlarkError:
        return True


def setup_part():
    """{"completed_at": when the welcome guide was finished or skipped, or None, "show_welcome": whether to show
    it: only to someone who has not finished it, has no application and has never synced (so an installation that
    is already in use never sees it)}."""
    done = config.get("setup.completed_at")
    done = done if isinstance(done, str) and done else None
    return {"completed_at": done, "show_welcome": done is None and not _has_applications() and not _has_synced()}


def _personal_fields():
    """The user's own data that the page lets them copy: [{"label", "value", "display"}] (display: "" when the
    value is shown as it is). An entry without a label or a value is left out."""
    listed, fields = config.get("profile.fields"), []
    for entry in listed if isinstance(listed, list) else []:
        if not isinstance(entry, dict) or entry.get("label") in (None, "") or entry.get("value") in (None, ""):
            continue
        display = entry.get("display")
        fields.append({"label": str(entry["label"]), "value": str(entry["value"]),
                       "display": "" if display in (None, "") else str(display)})
    return fields


def data_folder():
    """Where the data folder is, with "~" for the home folder."""
    folder = paths.data_dir()
    try:
        homes = (Path.home(), Path.home().resolve())
    except (RuntimeError, OSError):
        return str(folder)
    for home in homes:
        if folder.is_relative_to(home):
            return str(Path("~") / folder.relative_to(home))
    return str(folder)


def _schedule_part(problems):
    """What the automatic sync says of itself, or None if what it keeps cannot be read, with why added to `problems`:
    the rest of the settings can be seen and changed all the same."""
    try:
        return schedule_runner.describe()
    except ListlarkError as e:
        problems.append(e)
        return None


def describe():
    """Everything the settings page shows, as `GET /api/v1/settings` answers it."""
    return {
        "search": search_part(),
        "sources": {name: {"enabled": sources.enabled(name), "ready": sources.missing(name) is None}
                    for name in sources.NAMES},
        "personal": {"fields": _personal_fields()},
        "excluded_companies": payloads_v1.excluded_companies(),
        "setup": setup_part(),
        "schedule": _schedule_part([]),              # why it cannot be read was told when the page opened
        "data_folder": data_folder(),
    }


def boot_part(problems):
    """What the page starts with: {"search", "setup", "schedule"}, as `describe` gives them (the last automatic
    sync is told when the page opens, without asking). What cannot be read is added to `problems`."""
    return {"search": search_part(), "setup": setup_part(), "schedule": _schedule_part(problems)}


# ---------- checking what the page sends ----------

def _object(value, field, allowed, read_only=()):
    """`value` if it is an object with no key but the allowed ones (and the read-only ones, which are dropped)."""
    if not isinstance(value, dict):
        raise _invalid(field)
    for key in value:
        if key not in allowed and key not in read_only:
            raise _invalid(f"{field}.{key}" if field else key)
    return {key: item for key, item in value.items() if key in allowed}


def _text(value, field, limit, empty=False):
    if not isinstance(value, str):
        raise _invalid(field)
    value = value.strip()
    if (not value and not empty) or len(value) > limit:
        raise _invalid(field)
    return value


def _clean_salary(value, field):
    if value is None:
        return None
    value = _object(value, field, ("amount", "currency", "period"))
    amount = value.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not 0 < amount <= MAX_SALARY:
        raise _invalid(f"{field}.amount")
    currency = value.get("currency")
    if not isinstance(currency, str) or not (len(currency) == 3 and currency.isascii() and currency.isalpha()):
        raise _invalid(f"{field}.currency")
    if value.get("period") not in PERIODS:
        raise _invalid(f"{field}.period")
    return {"amount": int(amount) if float(amount).is_integer() else amount, "currency": currency.upper(),
            "period": value["period"]}


def _search(body, changes, replace):
    body = _object(body, "search", ("max_age_hours", "min_salary", "without_salary", "location"),
                   READ_ONLY["search"])
    found = changes.setdefault("search", {})
    if "max_age_hours" in body:
        hours = body["max_age_hours"]
        # one of the choices, or what the settings already say (a value written by hand that the page sends back)
        if isinstance(hours, bool) or not isinstance(hours, int) or (
                hours not in MAX_AGE_CHOICES and hours != timeutil.max_age_hours()):
            raise _invalid("search.max_age_hours")
        found["max_age_hours"] = hours
    if "min_salary" in body:
        found["min_salary"] = _clean_salary(body["min_salary"], "search.min_salary")
        replace.append("search.min_salary")
    if "without_salary" in body:
        if body["without_salary"] not in WITHOUT_SALARY:
            raise _invalid("search.without_salary")
        found["without_salary"] = body["without_salary"]
    if "location" in body:
        _where(body["location"], found, replace)


def _where(body, found, replace):
    """Where the user can work. A profile written by hand that is replaced (by choices, or by none) is kept."""
    body = _object(body, "search.location", ("mode", "choices"), READ_ONLY["search.location"])
    mode, current = body.get("mode"), _location()["mode"]
    choices = body.get("choices")
    if mode == "custom":
        # it cannot be chosen, only kept: what the page sends back unchanged
        if current != "custom" or choices is not None:
            raise _invalid("search.location.mode")
        return
    if mode not in ("any", "simple"):
        raise _invalid("search.location.mode")
    if mode == "simple" or choices is not None:
        found["location_choices"] = places.clean_choices(choices)
        replace.append("search.location_choices")
    if current == "custom":
        found["location_custom_backup"] = config.get("search.location")
        replace.append("search.location_custom_backup")
    found["location"] = places.build_profile(found["location_choices"]) if mode == "simple" else None
    replace.append("search.location")


def _sources(body, changes):
    body = _object(body, "sources", sources.NAMES)
    for name, value in body.items():
        value = _object(value, f"sources.{name}", ("enabled",), READ_ONLY["sources.*"])
        if "enabled" in value:
            if not isinstance(value["enabled"], bool):
                raise _invalid(f"sources.{name}.enabled")
            changes.setdefault("sources", {}).setdefault(name, {})["enabled"] = value["enabled"]


def _personal(body, changes, replace):
    body = _object(body, "personal", ("fields",))
    if "fields" not in body:
        return
    fields = body["fields"]
    if not isinstance(fields, list) or len(fields) > MAX_FIELDS:
        raise _invalid("personal.fields")
    kept = []
    for i, entry in enumerate(fields):
        at = f"personal.fields[{i}]"
        entry = _object(entry, at, ("label", "value", "display"))
        field = {"label": _text(entry.get("label"), f"{at}.label", MAX_LABEL),
                 "value": _text(entry.get("value"), f"{at}.value", MAX_VALUE)}
        display = _text(entry.get("display", ""), f"{at}.display", MAX_DISPLAY, empty=True)
        if display:
            field["display"] = display
        kept.append(field)
    changes.setdefault("profile", {})["fields"] = kept
    replace.append("profile.fields")


def _excluded(body, changes, replace):
    if not isinstance(body, list) or len(body) > MAX_EXCLUDED:
        raise _invalid("excluded_companies")
    kept = []
    for i, entry in enumerate(body):
        at = f"excluded_companies[{i}]"
        entry = _object(entry, at, ("name", "reason"))
        kept.append({"name": _text(entry.get("name"), f"{at}.name", MAX_COMPANY),
                     "reason": _text(entry.get("reason", ""), f"{at}.reason", MAX_REASON, empty=True)})
    changes.setdefault("search", {})["excluded_companies"] = kept
    replace.append("search.excluded_companies")


def _schedule(body, changes):
    """The settings of the automatic sync: any of them, each one checked as a whole (`schedule.times` is the whole
    list of times)."""
    body = _object(body, "schedule", schedule_settings.FIELDS, READ_ONLY["schedule"])
    found = schedule_settings.clean(body)
    if found:
        changes["schedule"] = found


def _setup(body, changes):
    body = _object(body, "setup", ("completed",), READ_ONLY["setup"])
    if "completed" in body:
        if not isinstance(body["completed"], bool):
            raise _invalid("setup.completed")
        changes["setup"] = {"completed_at": timeutil.now_iso() if body["completed"] else None}


def changes_from(body):
    """(the changes to the settings that the body asks for, the paths they replace). Raises ListlarkError
    `invalid_value` (field) for the first thing that is not accepted; nothing is written here."""
    body = _object(body, "", ("search", "sources", "personal", "excluded_companies", "setup", "schedule"),
                   READ_ONLY[""])
    changes, replace = {}, []
    if "search" in body:
        _search(body["search"], changes, replace)
    if "sources" in body:
        _sources(body["sources"], changes)
    if "personal" in body:
        _personal(body["personal"], changes, replace)
    if "excluded_companies" in body:
        _excluded(body["excluded_companies"], changes, replace)
    if "setup" in body:
        _setup(body["setup"], changes)
    if "schedule" in body:
        _schedule(body["schedule"], changes)
    return _only_what_changes(changes, replace)


def _leaves(changes, replace, prefix=""):
    """{dotted path: value} of the changes: each value that is not an object, and each replaced one as a whole."""
    found = {}
    for key, value in changes.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and path not in replace:
            found.update(_leaves(value, replace, f"{path}."))
        else:
            found[path] = value
    return found


def _only_what_changes(changes, replace):
    """The changes without what the settings already say, so that sending back what the page was shown writes
    nothing, and a default is not copied into the settings file (where it would stay if the default changed)."""
    kept, paths_kept = {}, []
    for path, value in _leaves(changes, replace).items():
        if config.get(path) == value:
            continue
        node = kept
        *parents, last = path.split(".")
        for part in parents:
            node = node.setdefault(part, {})
        node[last] = value
        if path in replace:
            paths_kept.append(path)
    return kept, paths_kept


# ---------- the routes ----------

def get_settings(request):
    return 200, describe()


@handler.max_body(SETTINGS_BODY)
def put_settings(request):
    """Change what the body says (any part of what `GET` answers) and answer the whole of it again."""
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    try:
        changes, replace = changes_from(request.json())
        if changes:
            config.update(changes, replace=replace)
            logger.info("Settings changed: %s", ", ".join(sorted(changes)))
    except ListlarkError as e:
        if e.code == "config_unreadable":
            return 500, {"error": payloads_v1.error(e)}
        return 422, {"error": payloads_v1.error(e)}
    if "schedule" in changes:
        schedule_runner.settings_changed(changes["schedule"])
    return 200, describe()


def get_countries(request):
    """{"countries": [{"code", "name", "region"}]}, by name in the language asked for (English for any other)."""
    return 200, {"countries": places.countries(request.query.get("language") or "en")}


def routes():
    at = handler.API
    return {
        ("GET", f"{at}/settings"): get_settings,
        ("PUT", f"{at}/settings"): put_settings,
        ("GET", f"{at}/countries"): get_countries,
    }
