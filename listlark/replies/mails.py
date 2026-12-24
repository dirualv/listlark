"""What a mail that may be an employer's reply looks like, without opening any mailbox or asking anything.

    open_applications(saved)        the applications a reply may be about, from what the page saved
    is_candidate(sender, subject, applications, own)    worth opening? (only its headers are known)
    read(message)                   a Mail: who sent it, when, its subject, its text and its calendar invitation
    named(mail, applications)       the applications whose company the mail names
    local_moment(day, time, …)      a day and time said in some time zone, as the wall time of this computer

A mail may be a reply when the company of an open application appears in its sender or its subject, or when it comes
from a recruiting system (Ashby, Greenhouse, Lever…, which write for many companies): then its text must name the
company. A company is named when its words appear in that order as whole words (so "ING" is not found inside
"meeting"), or written together ("HelloFresh" for "Hello Fresh"), or as the domain the sender writes from, which may be
just its first word ("acme.com" for "Acme Spain"). The legal form ("GmbH", "S.L.", "Inc.") does not count, nor does the
article before a name ("The Acme Group"), and umlauts may be spelled out ("Müller", "Mueller"). When in doubt a mail
stays out, because what names a company is handed to the AI: a name of fewer than three letters, or of one word without
its article ("Die Zeit"), is only found as a domain.
"""

import calendar
import email.utils
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html.parser import HTMLParser
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .. import urls
from ..sources import email_alerts
from ..text import company_words, words
from . import providers

MAX_TEXT = 8000                 # characters of a mail handed to the AI
OPEN_STATUSES = ("applied", "interview")
OPEN_FOR_DAYS = 240             # an application sent longer ago than this is not waited on any more
MAX_MINUTES = 12 * 60

# How the page writes a state in the store, and what it is (web/js/model.js)
_STORED = {"guardado": "saved", "aplicado": "applied", "entrevista": "interview", "oferta": "offer",
           "rechazado": "rejected"}

# Senders that write for many companies: their mails count only if their text names one
RECRUITING_DOMAINS = (
    "ashbyhq.com", "greenhouse.io", "greenhouse-mail.io", "lever.co", "workablemail.com", "workable.com",
    "personio.de", "personio.com", "recruitee.com", "smartrecruiters.com", "smartrecruiters.eu", "teamtailor.com",
    "teamtailor-mail.com", "join.com", "bamboohr.com", "myworkday.com", "workday.com", "successfactors.com",
    "successfactors.eu", "icims.com", "jobvite.com", "breezy.hr", "homerun.co", "rippling.com", "softgarden.io",
    "softgarden.de", "dvinci-mail.com", "pinpointhq.com", "comeet.co", "comeet.com", "jazzhr.com",
    "applytojob.com", "factorial.co", "factorialhr.com", "talentlyft.com", "manatal.com", "taleo.net",
    "oraclecloud.com", "recruitcrm.io", "hirehive.com", "freshteam.com", "zohorecruit.com", "linkedin.com",
    "indeed.com", "indeedemail.com", "wellfound.com", "angel.co", "welcometothejungle.com", "otta.com",
    "infojobs.net", "stepstone.de", "xing.com", "calendly.com", "goodtime.io", "cal.com", "joppy.me",
    "getmanfred.com",
)
# Mails of those senders that are never replies: the job alerts, and LinkedIn's notes that an application was sent
# or seen
_NOT_REPLIES = ("jobalerts-noreply@linkedin.com",)
_ONLY_A_NOTE = re.compile(
    r"\byour application was (?:sent|viewed)\b|\bapplication (?:was|has been) viewed\b|\bse ha enviado tu solicitud"
    r"|\bhan visto tu solicitud|\bbewerbung wurde (?:gesendet|angesehen|versendet)\b|\bjob alert\b|\balerta de empleo"
    r"|\bjobalarm|\bjob-alarm", re.I)

_ARTICLES = {"the", "der", "die", "das", "el", "la", "los", "las", "le", "les", "il"}

# How the letters with an umlaut or a ring are spelled out where there are none, as in a domain
_SPELLED_OUT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "å": "aa", "ø": "oe"})
# Thai, Japanese and Chinese letters: a name in them may be part of a longer word
_NO_SPACES = re.compile("[\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff]")

# Abbreviations of time zones a mail may use, and their offsets (an abbreviation that means several things is not here)
_ZONES = {"utc": 0, "gmt": 0, "z": 0, "wet": 0, "west": 60, "bst": 60, "cet": 60, "cest": 120, "met": 60,
          "mez": 60, "mesz": 120, "eet": 120, "eest": 180, "msk": 180, "est": -300, "edt": -240, "cst": -360,
          "cdt": -300, "mst": -420, "mdt": -360, "pst": -480, "pdt": -420}
# The ones of winter that people write all year round: "10:00 CET" in July is ten o'clock in Berlin too
_ALL_YEAR = {"wet": "Europe/Lisbon", "cet": "Europe/Berlin", "met": "Europe/Berlin", "mez": "Europe/Berlin",
             "eet": "Europe/Bucharest", "est": "America/New_York", "cst": "America/Chicago", "mst": "America/Denver",
             "pst": "America/Los_Angeles"}
# Names Windows gives the zones, for the calendar files that do not describe theirs: the ones a European user meets most
_WINDOWS_ZONES = {"w. europe standard time": "Europe/Berlin", "romance standard time": "Europe/Paris",
                  "central europe standard time": "Europe/Budapest", "central european standard time": "Europe/Warsaw",
                  "gmt standard time": "Europe/London", "greenwich standard time": "Atlantic/Reykjavik",
                  "e. europe standard time": "Europe/Chisinau", "fle standard time": "Europe/Kiev",
                  "gtb standard time": "Europe/Bucharest", "eastern standard time": "America/New_York",
                  "central standard time": "America/Chicago", "mountain standard time": "America/Denver",
                  "pacific standard time": "America/Los_Angeles", "utc": "UTC", "coordinated universal time": "UTC"}
_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


# ---------- the applications ----------

def _status(stored):
    stored = stored if isinstance(stored, str) else ""
    return _STORED.get(stored) or (stored if stored in _STORED.values() else "applied")


def _day(value):
    value = value.strip()[:10] if isinstance(value, str) else ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def open_applications(saved, today):
    """[{"id", "company", "role", "status", "sent", "last"}] of the applications a reply may be about: sent (or with
    an interview), with a company, and not sent so long ago that nobody waits on them. `saved`: the text the page keeps
    them in; `today`: a date. `last` is the latest day of their history (when they last changed state)."""
    try:
        found = json.loads(saved) if isinstance(saved, str) else None
    except ValueError:
        found = None
    oldest = (today - timedelta(days=OPEN_FOR_DAYS)).isoformat()
    out = []
    for raw in found if isinstance(found, list) else []:
        if not isinstance(raw, dict) or raw.get("id") in (None, ""):
            continue
        status, company, sent = _status(raw.get("estado")), _text(raw.get("empresa")), _day(raw.get("fecha"))
        if status not in OPEN_STATUSES or not company_words(company) or (sent and sent < oldest):
            continue
        history = raw.get("historial") if isinstance(raw.get("historial"), list) else []
        days = [d for d in (_day(step.get("fecha")) for step in history if isinstance(step, dict)) if d]
        out.append({"id": str(raw["id"]), "company": company, "role": _text(raw.get("puesto")), "status": status,
                    "sent": sent, "last": max(days + [sent]) if days or sent else ""})
    return out


# ---------- names ----------

@lru_cache(maxsize=1024)
def _spellings(company):
    """The words of a company as it is written and with its umlauts spelled out; and the same without its article. Both
    are empty for a name that is nothing but an article ("The Company Ltd.")."""
    spelled_out = unicodedata.normalize("NFC", company.lower()).translate(_SPELLED_OUT)
    whole = [found for found in (company_words(company), company_words(spelled_out)) if set(found) - _ARTICLES]
    return whole, [found[1:] for found in whole if found[0] in _ARTICLES and len("".join(found[1:])) >= 4]


def _names(company, haystack, domain):
    """Does a text (its words joined by spaces, with a space at either end) or a domain (its name) name the company?"""
    whole, bare = _spellings(company)
    for found in whole + bare:
        # the domain is the whole name, or its first word when that is a word of its own ("acme.com" for "Acme Spain")
        if domain == "".join(found) or (domain == found[0] and len(domain) >= 3):
            return True
    for found in whole + [found for found in bare if len(found) > 1]:
        together = "".join(found)
        if _NO_SPACES.search(together):
            if len(together) >= 2 and together in haystack.replace(" ", ""):
                return True
        elif len(together) >= 3 and (f" {' '.join(found)} " in haystack or f" {together} " in haystack):
            return True
    return False


def _haystack(*texts):
    found = " " + " ".join(w for t in texts for w in words(t)) + " "
    return re.sub(" not? reply(?= )", "", found)        # what automatic mails say, not the company called Reply


def _address(sender):
    return email.utils.parseaddr(str(sender or ""))[1].lower()


def from_recruiting_system(address):
    domain = address.rpartition("@")[2]
    return any(domain == d or domain.endswith("." + d) for d in RECRUITING_DOMAINS)


def _who(sender, address):
    """(what a sender says about who writes, the name of the domain they write from): for "Acme <jobs@hr.acme.com>",
    itself and "acme". Anybody may write from a recruiting system or a mail provider: their domains say nothing."""
    domain = urls.domain_of(address.rpartition("@")[2])
    if from_recruiting_system(address) or providers.gives_addresses(address):
        return re.sub(re.escape(domain), " ", sender, flags=re.I), ""
    return sender, re.sub(r"[^a-z0-9]", "", domain.split(".")[0])


def is_candidate(sender, subject, applications, own=()):
    """From its headers alone: may this mail be a reply about one of `applications`? `own`: the address of the
    mailbox, or of each mailbox read (what the user sends themselves is not a reply)."""
    address = _address(sender)
    own = {own.lower()} if isinstance(own, str) else {str(o).lower() for o in own}
    if not address or address in own or address in _NOT_REPLIES or _ONLY_A_NOTE.search(str(subject or "")):
        return False
    if from_recruiting_system(address):
        return True
    sender, domain = _who(str(sender), address)
    haystack = _haystack(sender, subject)
    return any(_names(a["company"], haystack, domain) for a in applications)


# ---------- a mail ----------

@dataclass
class Mail:
    key: str                # the same for the same mail, whatever folder it is in
    sent: datetime          # when it was sent, in this computer's time
    sender: str             # "Acme Talent <jobs@acme.com>"
    address: str
    subject: str
    text: str
    invite: dict            # {"at", "minutes", "title"} of its calendar invitation, or None
    called_off: dict = None     # the same of the event its calendar file takes away, or None

    @property
    def day(self):
        return self.sent.date().isoformat()


def key_of(message_id, sent="", sender="", subject=""):
    """A short key for a mail: of its Message-ID, or of what it says about itself if it has none."""
    basis = str(message_id or "").strip() or f"{sent}|{sender}|{subject}"
    return hashlib.sha256(basis.encode("utf-8", "replace")).hexdigest()[:20]


class _Text(HTMLParser):
    """The words of an HTML mail, a line for every block."""
    _BLOCKS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "title"):
            self._hidden += 1
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._hidden:
            self.parts.append(data)


def _version(message, kind):
    """What one version of a mail says ("plain" or "html"), as plain text; "" if it does not come in it."""
    part = message.get_body((kind,))
    content = email_alerts.content_of(part) if part is not None else ""
    if kind == "plain":
        return content
    parser = _Text()
    try:
        email_alerts.feed(parser, content)
    except Exception:  # noqa: BLE001 — what could be read is enough
        pass
    return "".join(parser.parts)


def body_text(message):
    """What a mail says, as plain text: its text version, and its HTML one too when the text leaves out most of its
    words (it is empty, a notice that the mail is in HTML, a footer); without quoted lines and invisible characters,
    and not longer than MAX_TEXT."""
    content, rich = _version(message, "plain"), _version(message, "html")
    shown = set(words(rich))
    if len(shown - set(words(content))) > len(shown) / 2:
        content = "\n\n".join(sorted((content, rich), key=len))      # the short one first: MAX_TEXT cuts the end off
    content = re.sub("[\u00ad\u034f\u200b-\u200f\u2060\ufeff]", "", content)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in content.splitlines()]
    lines = [line for line in lines if not line.startswith(">")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text[:MAX_TEXT]


def _ics_lines(text):
    """The content lines of a calendar file, unfolded."""
    out = []
    for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and out:
            out[-1].append(line[1:])
        elif line:
            out.append([line])
    return ["".join(pieces) for pieces in out]


def _zone(name):
    """A time zone from its name in a calendar or a mail: an IANA name, a Windows one, an abbreviation or an offset
    ("+01:00", "UTC+1"). None if it cannot be told."""
    name = str(name or "").strip().strip('"')
    if not name:
        return None
    lowered = name.lower()
    offset = re.fullmatch(r"(?:utc|gmt)?\s*([+-])(\d{1,2})(?::?(\d{2}))?", lowered)
    if offset:
        minutes = int(offset[2]) * 60 + int(offset[3] or 0)
        return timezone(timedelta(minutes=minutes if offset[1] == "+" else -minutes)) if minutes <= 14 * 60 else None
    fixed = timezone(timedelta(minutes=_ZONES[lowered])) if lowered in _ZONES else None
    if fixed and lowered not in _ALL_YEAR:
        return fixed
    name = _ALL_YEAR.get(lowered) or _WINDOWS_ZONES.get(lowered, name)
    if not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z0-9_+-]+)*", name):
        return fixed
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return fixed


def _wall(moment):
    """An aware moment as the wall time of this computer."""
    return moment.astimezone().replace(tzinfo=None)


def local_moment(day, time="", zone="", offset=""):
    """`day` ("2027-01-05") and `time` ("10:00", or "" for the whole day), said in `zone` (or in this computer's
    time if it is ""), as "2027-01-05T10:00" in this computer's time. `offset`: the one of that zone ("+01:00"), for
    when its name says nothing here (Python knows none on Windows). "2027-01-05" without a time, or if nobody knows the
    zone: no hour is better than a wrong one. "" if the day is not a day."""
    try:
        when = date.fromisoformat(str(day or "").strip())
    except ValueError:
        return ""
    found = re.fullmatch(r"([01]?\d|2[0-3])[:.h]([0-5]\d)", str(time or "").strip())
    tz = _zone(zone) or _zone(offset)
    if not found or (tz is None and (zone.strip() or offset.strip())):
        return when.isoformat()
    moment = datetime(when.year, when.month, when.day, int(found[1]), int(found[2]))
    if tz is not None:
        try:
            moment = _wall(moment.replace(tzinfo=tz))
        except (OverflowError, OSError, ValueError):
            pass
    return moment.strftime("%Y-%m-%dT%H:%M")


def _zone_name(text):
    """The name of a time zone of a calendar file, to compare it: without quotes or escapes, in lower case."""
    return re.sub(r'[\\"]', "", text).strip().lower()


def _described_zones(lines):
    """The time zones a calendar file describes (VTIMEZONE): {name: its STANDARD and DAYLIGHT blocks}, each block as
    {property: [its values]}."""
    zones, name, blocks = {}, "", []
    for line in lines:
        what, _, value = line.partition(":")
        what, value = what.partition(";")[0].upper(), value.strip()
        if what == "TZID":
            name = _zone_name(value)
        elif what == "BEGIN" and value.upper() in ("STANDARD", "DAYLIGHT"):
            blocks.append({})
        elif what == "END" and value.upper() == "VTIMEZONE":
            zones[name], blocks = blocks, []
        elif blocks:
            blocks[-1].setdefault(what, []).append(value)
    return zones


def _yearly(rule, start, last):
    """The last two times, up to `last`, that a change of time happens by its rule: "the last Sunday of October, at the
    hour of `start`" is FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU (or BYDAY=SU;BYSETPOS=-1). Fails with a rule of another
    kind."""
    rule = dict(part.split("=") for part in rule.upper().split(";"))
    if rule["FREQ"] != "YEARLY" or rule.get("INTERVAL", "1") != "1":
        raise ValueError("not a yearly rule")
    if "UNTIL" in rule:         # in UTC: it may still be the day before
        last = min(last, datetime.strptime(rule["UNTIL"][:8], "%Y%m%d") + timedelta(days=2))
    nth, day_name = re.fullmatch(r"([+-]?\d)?(\w\w)", rule["BYDAY"]).groups(rule.get("BYSETPOS", "1"))
    month = int(rule["BYMONTH"])
    for year in (last.year - 1, last.year):
        days = [week[_WEEKDAYS.index(day_name)] for week in calendar.monthcalendar(year, month)]
        days = [day for day in days if day and str(day) in rule.get("BYMONTHDAY", str(day)).split(",")]
        when = start.replace(year=year, month=month, day=days[int(nth) - 1 if int(nth) > 0 else int(nth)])
        if start <= when <= last:
            yield when


def _described_offset(blocks, moment):
    """The offset of a described zone at `moment` (a wall time in it), as a timezone: the one of the block that began
    the latest. None if it cannot be told."""
    changes = []
    try:
        for block in blocks:
            listed = ",".join(block["DTSTART"] + block.get("RDATE", [])).split(",")
            begins = [datetime.strptime(when[:15], "%Y%m%dT%H%M%S") for when in listed]
            for rule in block.get("RRULE", []):
                begins += _yearly(rule, begins[0], moment)
            changes += [(when, block["TZOFFSETFROM"][0], block["TZOFFSETTO"][0]) for when in begins]
        changes.sort()
        begun = [after for when, _, after in changes if when <= moment]
        return _zone(begun[-1] if begun else changes[0][1])
    except (AttributeError, IndexError, KeyError, OverflowError, ValueError):
        return None


def _ics_moment(line, zones):
    """(wall time "YYYY-MM-DDTHH:MM" or day "YYYY-MM-DD", the datetime it is) of a DTSTART or DTEND line. `zones`: the
    ones its file describes. (Its day, None) if nobody knows its zone: no hour is better than a wrong one."""
    head, _, value = line.rpartition(":")               # the name of a zone may have a colon of its own
    value = value.strip()
    found = re.fullmatch(r"(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)(\d\d)?(Z)?)?", value)
    if not found:
        return "", None
    year, month, day_, hour, minute = (int(found[i]) if found[i] else None for i in range(1, 6))
    try:
        if hour is None:
            return date(year, month, day_).isoformat(), datetime(year, month, day_)
        moment = datetime(year, month, day_, hour, minute)
    except ValueError:
        return "", None
    said = re.search(r';TZID=("[^"]*"|[^;]*)', head, re.I)
    tz = timezone.utc if found[7] else None
    if said and tz is None:
        name = _zone_name(said[1])
        # what this computer knows of "Europe/Berlin" is surer than what a file says of it
        tz = ("/" in name and _zone(said[1])) or _described_offset(zones.get(name, []), moment) or _zone(said[1])
        if tz is None:
            return moment.date().isoformat(), None
    if tz is not None:
        try:
            moment = _wall(moment.replace(tzinfo=tz))
        except (OverflowError, OSError, ValueError):
            pass
    return moment.strftime("%Y-%m-%dT%H:%M"), moment


def _duration(value):
    found = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?)?", str(value or "").strip())
    if not found:
        return None
    return int(found[1] or 0) * 1440 + int(found[2] or 0) * 60 + int(found[3] or 0)


def event_of(text):
    """(event, cancelled) of the first event of a calendar file: {"at", "minutes", "title"}, or None if there is none,
    and whether the file takes it away instead of setting it."""
    lines, event, inside, alarm = _ics_lines(text), {}, False, False
    zones = _described_zones(lines)
    for line in lines:
        upper = line.upper()
        if upper.startswith("BEGIN:VEVENT"):
            inside = True
        elif upper.startswith("END:VEVENT"):
            break
        elif inside and upper.startswith(("BEGIN:", "END:")):       # an alarm: it has a length and a title of its own
            alarm = upper.startswith("BEGIN:")
        elif inside and not alarm:
            name = upper.split(":", 1)[0].split(";", 1)[0]
            if name in ("DTSTART", "DTEND", "DURATION", "SUMMARY", "STATUS") and name not in event:
                event[name] = line
    at, start = _ics_moment(event["DTSTART"], zones) if "DTSTART" in event else ("", None)
    if not at:
        return None, False
    minutes = None
    if "T" in at:
        if "DTEND" in event:
            _, end = _ics_moment(event["DTEND"], zones)
            if end is not None:
                minutes = round((end - start).total_seconds() / 60)
        elif "DURATION" in event:
            minutes = _duration(event["DURATION"].partition(":")[2])
        minutes = minutes if minutes and 0 < minutes <= MAX_MINUTES else None
    title = re.sub(r'^(?:"[^"]*"|[^":])*:', "", event.get("SUMMARY", ""))      # a colon between quotes is a parameter's
    title = re.sub(r"\\([,;\\])", r"\1", title).replace("\\n", " ").replace("\\N", " ").strip()[:200]
    cancelled = (any(line.upper().startswith("METHOD:CANCEL") for line in lines)
                 or event.get("STATUS", "").upper().endswith(":CANCELLED"))
    return {"at": at, "minutes": minutes, "title": title}, cancelled


def _events(message):
    """The event the calendar files of a mail set, and the one they take away (each None if there is none)."""
    found = {False: None, True: None}
    for part in message.walk():
        name = str(part.get_filename() or "").lower()
        if part.get_content_type() == "text/calendar" or name.endswith(".ics"):
            event, cancelled = event_of(email_alerts.content_of(part))
            found[cancelled] = found[cancelled] or event
    return found[False], found[True]


def sent_at(message, now=None):
    """When a mail was sent, in this computer's time (the moment it is read if it does not say, or says a moment
    still to come)."""
    now = now or datetime.now().astimezone()
    try:
        when = email.utils.parsedate_to_datetime(str(message["Date"]))
        # "-0000" is UTC too, but comes without a zone (RFC 5322, 3.3)
        when = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone()
    except (TypeError, ValueError, OverflowError, OSError, IndexError):
        return now
    return min(when, now)


def read(message, now=None):
    """The Mail of an e-mail message (as `email_alerts.open_message` gives it)."""
    sender = re.sub(r"\s+", " ", str(message["From"] or "")).strip()
    subject = re.sub(r"\s+", " ", str(message["Subject"] or "")).strip()
    sent = sent_at(message, now)
    invite, called_off = _events(message)
    return Mail(key=key_of(message["Message-ID"], str(message["Date"] or ""), sender, subject), sent=sent,
                sender=sender[:200], address=_address(sender), subject=subject[:300], text=body_text(message),
                invite=invite, called_off=called_off)


def named(mail, applications):
    """The applications whose company the mail names, in its sender, its subject or its text."""
    sender, domain = _who(mail.sender, mail.address)
    haystack = _haystack(sender, mail.subject, mail.text)
    return [a for a in applications if _names(a["company"], haystack, domain)]
