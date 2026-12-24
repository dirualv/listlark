"""What the automatic sync keeps in the state folder (`schedule.json`):

    last_run       how the last scheduled run ended, as the page is shown it (see `last_run`), or None
    last_attempt   when the last scheduled run started, whatever came of it (ISO), or None
    armed_at       when the settings that say when it runs last changed (ISO): a time that had passed by then is not
                   a missed one
    job_error      why the macOS job could not be set up ({"code", "params"}), or None

The file is not taken on trust: a value of another kind counts as missing.
"""

from .. import jsonstore, paths

SKIPPED_PAID = ("cap", "unknown_credit", "free_only")


def file():
    return paths.state_file(paths.SCHEDULE)


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _text(value):
    return value if isinstance(value, str) and value else None


def last_run(value):
    """{"at": when it started (ISO; the `updated_at` of the offers it stored, if it stored any), "trigger":
    "schedule", "new": the new offers the page lists, "good": those of them that fit well, "skipped_paid": why the
    paid sources were left out ("cap", "unknown_credit", "free_only") or None, "error": a code or None}, or None."""
    if not isinstance(value, dict) or not _text(value.get("at")):
        return None
    skipped = value.get("skipped_paid")
    return {"at": value["at"], "trigger": "schedule", "new": _count(value.get("new")),
            "good": _count(value.get("good")), "skipped_paid": skipped if skipped in SKIPPED_PAID else None,
            "error": _text(value.get("error"))}


def read():
    data = jsonstore.read(file(), {})
    data = data if isinstance(data, dict) else {}
    error = data.get("job_error")
    return {"last_run": last_run(data.get("last_run")), "last_attempt": _text(data.get("last_attempt")),
            "armed_at": _text(data.get("armed_at")),
            "job_error": error if isinstance(error, dict) and _text(error.get("code")) else None}


def note(**changes):
    """Change some of what is kept, in one write."""
    def change(data):
        data = data if isinstance(data, dict) else {}
        data.update(changes)
        return data
    jsonstore.update(file(), {}, change)
