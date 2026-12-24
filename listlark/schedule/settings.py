"""The settings of the automatic sync, and the moments they say it runs.

    "schedule": {
      "enabled": false,
      "times": ["08:00"],               1 to 4 local times, "HH:MM", each once (kept in order)
      "days": "every_day" | "weekdays",
      "sources": "free" | "all",        free: company job boards and mail alerts only (nothing paid in Apify)
      "apify_monthly_cap": 4.5,         dollars: with "all", paid sources are left out once this month's use reaches it
      "notify": true,
      "notify_min_fit": 70              a fit (%) at or above this counts as a good offer
    }

`clean` checks what the page sends (ListlarkError `invalid_value` with the dotted name of what is wrong); `current`
gives the settings in force, where a value written by hand that the page could not have chosen counts as its default.

The moments are the ones the clock of this computer shows on each day, whatever its offset from UTC is that day. When
the clocks go back, a time that comes twice counts the first time; when they go forward, one that is skipped counts an
hour later.
"""

import math
import re
from datetime import datetime, time, timedelta

from .. import config
from ..errors import ListlarkError

FIELDS = ("enabled", "times", "days", "sources", "apify_monthly_cap", "notify", "notify_min_fit")
DAYS = ("every_day", "weekdays")
SOURCES = ("free", "all")
MAX_TIMES = 4
MAX_CAP = 1000          # dollars a month: more than anyone would spend on searches, and a typo of a few zeros less
TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
LOOK_AHEAD_DAYS = 8     # the next run is always within a week


def _invalid(field):
    return ListlarkError("invalid_value", field=field)


def _flag(value, field):
    if not isinstance(value, bool):
        raise _invalid(field)
    return value


def clean_times(value, field="schedule.times"):
    """The times, in order. Each one "HH:MM" (00:00 to 23:59) and only once; one to four of them."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_TIMES:
        raise _invalid(field)
    seen = []
    for i, moment in enumerate(value):
        if not isinstance(moment, str) or not TIME.fullmatch(moment) or moment in seen:
            raise _invalid(f"{field}[{i}]")
        seen.append(moment)
    return sorted(seen)


def _choice(value, field, choices):
    if value not in choices:
        raise _invalid(field)
    return value


def clean_cap(value, field="schedule.apify_monthly_cap"):
    """Dollars, from 0 (nothing paid) to MAX_CAP, to the cent."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not 0 <= value <= MAX_CAP:
        raise _invalid(field)
    value = round(float(value), 2)
    return int(value) if value.is_integer() else value


def clean_min_fit(value, field="schedule.notify_min_fit"):
    """A whole percentage, from 0 to 100."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not float(value).is_integer() or not 0 <= value <= 100:
        raise _invalid(field)
    return int(value)


_CLEANERS = {
    "enabled": _flag,
    "times": clean_times,
    "days": lambda value, field: _choice(value, field, DAYS),
    "sources": lambda value, field: _choice(value, field, SOURCES),
    "apify_monthly_cap": clean_cap,
    "notify": _flag,
    "notify_min_fit": clean_min_fit,
}


def clean(body):
    """The settings of the body (any of FIELDS, each checked). Raises ListlarkError `invalid_value` (field) for the
    first one that is not accepted; a key that is not a setting is the caller's to refuse."""
    return {name: _CLEANERS[name](body[name], f"schedule.{name}") for name in FIELDS if name in body}


def current():
    """The settings in force: what config.json says, each value that the page could not have chosen replaced by its
    default."""
    defaults = config.DEFAULTS["schedule"]
    found = {}
    for name in FIELDS:
        try:
            found[name] = _CLEANERS[name](config.get(f"schedule.{name}"), name)
        except ListlarkError:
            found[name] = _CLEANERS[name](defaults[name], name)
    return found


# ---------- when it runs ----------

def _is_chosen(day, settings):
    return settings["days"] == "every_day" or day.weekday() < 5


def slots_on(day, settings):
    """The chosen times of a day (a date) as local moments, in order; [] on a day that is not chosen."""
    if not _is_chosen(day, settings):
        return []
    times = (datetime.combine(day, time(int(t[:2]), int(t[3:]))) for t in settings["times"])
    # Through the timestamp: with some versions of Python, astimezone() moves a time that is skipped an hour back
    return sorted(datetime.fromtimestamp(t.timestamp()).astimezone() for t in times)


def latest_slot(now, settings):
    """The latest chosen time of today that is not after `now` (a local moment), or None."""
    passed = [slot for slot in slots_on(now.date(), settings) if slot <= now]
    return passed[-1] if passed else None


def next_slot(now, settings):
    """The first chosen time after `now` (a local moment), or None when the automatic sync is switched off."""
    if not settings["enabled"]:
        return None
    for ahead in range(LOOK_AHEAD_DAYS):
        for slot in slots_on(now.date() + timedelta(days=ahead), settings):
            if slot > now:
                return slot
    return None


def moment(text):
    """A moment written by this app (ISO), local if it says no zone; None if it is not one."""
    if not isinstance(text, str) or not text:
        return None
    try:
        return datetime.fromisoformat(text).astimezone()
    except (ValueError, OverflowError, OSError):        # the last two: a date at either end of the calendar
        return None


def due(now, settings, last_attempt=None, armed_at=None):
    """The chosen time a run is due for now, or None.

    It is the latest chosen time of today that is not after `now`, unless a scheduled run already started at it or
    later (`last_attempt`), or the settings that decide when it runs were changed at it or later (`armed_at`: a
    time chosen a moment ago, or switched on, is not "missed"). So a server that starts after a missed time runs it
    once, and one that runs at the time runs it once too.
    """
    if not settings["enabled"]:
        return None
    slot = latest_slot(now, settings)
    if slot is None:
        return None
    for text in (last_attempt, armed_at):
        before = moment(text)
        if before is not None and before >= slot:
            return None
    return slot
