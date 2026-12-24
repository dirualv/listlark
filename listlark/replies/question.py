"""What the AI is asked about a mail, and what is kept of its answer.

The engine is handed the mail (who sent it, when, its subject, its text, and the event its calendar file sets or takes
away if it has one) and the applications it may be about, each with a short number. It says which one, if any, and
what the mail is: an invitation to an interview (with the day and time it fixes, if it fixes them), one that was set
and is called off, a rejection, or something else. The instructions are `replies_system` and `replies_message` (see
`listlark.ai.prompts`: a user can rewrite them).

What is kept (`found`) is what the page needs to bring the application up to date:

    {"id", "application", "kind": "interview" | "cancellation" | "rejection",
     "step": "interview" | "call" | "test" | "", "at": "2027-01-05T10:00" | "2027-01-05" | "", "minutes": 45 | None,
     "was": like `at`, "needs_answer": bool, "mail_day", "mail_at": the moment the mail was sent, "sender",
     "subject", "summary", "evidence", "company", "role", "language", "found_at"}

A day the mail does not fix is never made up: an invitation that asks the user to pick a time has no `at`, and
neither has a cancellation (an interview moved to another day the mail fixes is an "interview", on its new day).
Without a day, `needs_answer` says who has to move: the user (pick a time, say when they are free), or the company,
and then there is nothing to do but wait. `was` is the day a cancellation was set for, if the mail says it: a company
may call off the old day after it has set the new one.

What a calendar file says wins over what the engine read in the text: it is what the calendar will say. One that only
fixes the day (nobody knows its time zone, or it is for the whole day) leaves the hour to a text that gives it with its
zone.
"""

import re
from datetime import date

from .. import timeutil
from ..ai import engine, language, prompts
from ..errors import AIError
from ..text import shorten

KINDS = ("interview", "cancellation", "rejection", "other")
STEPS = ("interview", "call", "test", "")

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["application", "kind", "step", "date", "time", "zone", "offset", "minutes", "needs_answer",
                 "summary", "evidence"],
    "properties": {
        "application": {"type": "string", "maxLength": 8},
        "kind": {"type": "string", "enum": list(KINDS)},
        "step": {"type": "string", "enum": list(STEPS)},
        "date": {"type": "string", "maxLength": 10},
        "time": {"type": "string", "maxLength": 5},
        "zone": {"type": "string", "maxLength": 40},
        "offset": {"type": "string", "maxLength": 40},
        "minutes": {"type": "integer", "minimum": 0, "maximum": 720},
        "needs_answer": {"type": "boolean"},
        "summary": {"type": "string", "maxLength": 240},
        "evidence": {"type": "string", "maxLength": 240},
    },
}

def _numbered(applications):
    """The applications as the engine sees them, numbered from 1, and {number: application}."""
    numbers = {str(i): a for i, a in enumerate(applications, 1)}
    lines = []
    for number, a in numbers.items():
        what = " — ".join(x for x in (shorten(a["company"], 80), shorten(a["role"], 120)) if x)
        sent = f"sent on {a['sent']}" if a.get("sent") else "sent"
        lines.append(f"{number}. {what} ({sent}{', interviewing' if a.get('status') == 'interview' else ''})")
    return "\n".join(lines), numbers


def _event_text(event):
    if not event:
        return ""
    at = event["at"].replace("T", " at ")
    length = f", {event['minutes']} minutes" if event.get("minutes") else ""
    title = f" — {event['title']}" if event.get("title") else ""
    return f"{at} (the person's own time){length}{title}"


def ask_about(mail, applications, code):
    """The question about `mail` (a mails.Mail) and the applications it may be about. Returns (question, numbers)."""
    listed, numbers = _numbered(applications)
    name = language.LANGUAGES.get(code, language.LANGUAGES[language.DEFAULT])
    message = prompts.render("replies_message", applications=listed, sent=mail.sent.strftime("%Y-%m-%d %H:%M (%a)"),
                             sender=mail.sender, subject=mail.subject, invite=_event_text(mail.invite),
                             called_off=_event_text(mail.called_off), text=mail.text or "(no text)", language=name)
    question = engine.Question(system=prompts.render("replies_system", language=name), message=message,
                               schema=SCHEMA, name="reply", max_output_tokens=4000, cache=True)
    return question, numbers


def _clean_time(value):
    found = re.fullmatch(r"([01]?\d|2[0-3])[:.h]([0-5]\d)", str(value or "").strip())
    return f"{int(found[1]):02d}:{found[2]}" if found else ""


def _zone_said(answer):
    """The time zone an answer gives: its name, and its offset (for a computer that does not know that name)."""
    return tuple(str(answer.get(name) or "") for name in ("zone", "offset"))


def _day_said(answer, mail, local_moment):
    """The day (and time) an answer gives, in this computer's time; "" if it gives none, or one long before the mail
    was sent: that is not the day of an interview it writes about."""
    try:
        day = date.fromisoformat(str(answer.get("date") or "").strip()).isoformat()
    except ValueError:
        return ""
    if day < mail.sent.date().replace(day=1).isoformat():
        return ""
    return local_moment(day, _clean_time(answer.get("time")), *_zone_said(answer))


def found_in(answer, mail, numbers, code, local_moment):
    """What to keep of an answer (its `data`): a `found` entry, or None when the mail is not an invitation, a
    cancellation or a rejection about one of the applications. `local_moment(day, time, zone, offset)` turns what the
    mail says into this computer's time (see `mails.local_moment`). Raises AIError `ai_bad_answer` for an answer that
    makes no sense."""
    try:
        kind, number = answer["kind"], str(answer["application"]).strip().rstrip(".")
    except (KeyError, TypeError):
        raise AIError("other", "ai_bad_answer") from None
    application = numbers.get(number)
    if kind not in ("interview", "cancellation", "rejection") or application is None:
        return None
    at, minutes, was, step = "", None, "", ""
    if kind != "rejection":
        step = answer.get("step") if answer.get("step") in ("interview", "call", "test") else "interview"
        at, gone = _day_said(answer, mail, local_moment), mail.called_off["at"] if mail.called_off else ""
        given = answer.get("minutes")
        minutes = given if isinstance(given, int) and not isinstance(given, bool) and 0 < given <= 720 else None
        if kind == "interview" and mail.invite:
            # unless it only fixes the day, and the text says an hour of that day with its zone
            if not (answer.get("date") == mail.invite["at"] and any(_zone_said(answer)) and "T" in at):
                at, minutes = mail.invite["at"], mail.invite.get("minutes")
        elif kind == "interview" and gone and (at in ("", gone, gone[:10]) or answer.get("date") == gone):
            kind = "cancellation"       # the event the calendar takes away, taken for one it sets
        if kind == "cancellation":
            at, was = "", gone or at
        minutes = minutes if "T" in at else None
    return {"id": mail.key, "application": application["id"], "kind": kind, "step": step, "at": at,
            "minutes": minutes, "was": was,
            "needs_answer": kind != "rejection" and not at and answer.get("needs_answer") is True,
            "mail_day": mail.day, "mail_at": mail.sent.isoformat(timespec="seconds"),
            "sender": shorten(mail.sender, 120), "subject": shorten(mail.subject, 160),
            "summary": shorten(answer.get("summary"), 240), "evidence": shorten(answer.get("evidence"), 240),
            "company": application["company"], "role": application["role"], "language": code,
            "found_at": timeutil.now_iso()}
