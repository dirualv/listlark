"""How old an offer may be, and what the dates published by job sites mean.

Only offers published (or republished) within the last `search.max_age_hours` hours are kept. When a site says the
exact moment, that is compared; when it only says the day, the offer is kept if that day is the one the limit falls
on or a later one: better one too many than one missing. Without any date the offer is kept too, to be checked by
the user.
"""

import math
import re
from datetime import datetime, timedelta

from . import config

MAX_AGE_LIMIT = 24 * 366 * 10       # hours. Ten years is "everything", and the calendar has a beginning


def max_age_hours():
    """The setting, or the default when it says anything that is not a number of hours above zero (a text, true,
    nothing at all, zero, a negative number)."""
    hours = config.get("search.max_age_hours")
    if isinstance(hours, bool) or not isinstance(hours, (int, float)):
        return config.DEFAULTS["search"]["max_age_hours"]
    # Whole numbers are compared as they are: one too long to be a float would fail in any check made for floats
    if (isinstance(hours, int) or math.isfinite(hours)) and hours > 0:
        return min(hours, MAX_AGE_LIMIT)
    return config.DEFAULTS["search"]["max_age_hours"]


def now():
    """This moment, in the local time zone."""
    return datetime.now().astimezone()


def now_iso():
    return now().isoformat(timespec="seconds")


def cutoff():
    """The moment from which offers matter."""
    return now() - timedelta(hours=max_age_hours())


def first_day():
    """The day (YYYY-MM-DD) the cutoff falls on: for what is only known by day."""
    return cutoff().date().isoformat()


def is_recent(day, posted_at=""):
    """Was it published within the allowed age?

    `posted_at` is the exact moment (ISO, with time and zone) if the site says it; `day` is YYYY-MM-DD or "".
    """
    if posted_at:
        try:
            return datetime.fromisoformat(posted_at) >= cutoff()
        except (ValueError, TypeError):
            pass
    return not day or day >= first_day()


def parse_moment(text):
    """What a site says about when it published → (day YYYY-MM-DD, exact moment in ISO or "" if it gives no time),
    in local time. A time of exactly 00:00:00 does not count as a time: that is how some sites write plain dates."""
    text = re.sub(r"\s*\bUTC$", "+00:00", str(text or "").strip()[:40])      # Recruitee: "2026-12-14 09:30:00 UTC"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return (text[:10] if re.match(r"\d{4}-\d\d-\d\d\b", text) else ""), ""
    if len(text) <= 10 or moment.time() == datetime.min.time():
        return moment.date().isoformat(), ""
    try:
        local = moment.astimezone()     # without a zone, it is taken as local time
    except (ValueError, OverflowError, OSError):
        # A date at either end of the calendar (a site's placeholder), or one the system cannot place in a zone
        return moment.date().isoformat(), ""
    return local.date().isoformat(), local.isoformat(timespec="seconds")
