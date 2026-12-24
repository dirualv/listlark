"""Reads the job offers of the alert e-mails that LinkedIn, Wellfound and Joppy send.

LinkedIn does not let anyone search from outside what a member sees when signed in, but it does e-mail the new
offers of the searches saved as alerts. Those mails arrive in a mailbox kept just for this, and a sync reads them
there over IMAP without touching them (the folders are opened read-only). For LinkedIn what the mail says is enough
(title, company and place), so its site is not visited; the offers of Wellfound and Joppy are read on their own
sites afterwards, like the ones found by the other sources.

A Gmail mailbox needs an app password: https://myaccount.google.com/apppasswords
"""

import email
import email.message
import email.policy
import email.utils
import imaplib
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html.parser import HTMLParser
from itertools import count

from .. import config, http, log, salary, text, timeutil, urls
from ..errors import MailError
from ..offers import links
from ..offers import roles as role_names

logger = log.get("sources.email_alerts")

TIMEOUT = 30                    # seconds to wait for each answer of the mail server
# What is read of a mail: anybody can send one, and Python takes minutes with the ones made to be slow
LONGEST_HEADER = 2_000          # characters of each header
LONGEST_KIND = 500              # and of the ones that say what a piece is
MOST_PARTS = 100                # a mail in more pieces than this is not opened
# Who sends the alerts. LinkedIn writes from other addresses about applications, messages…: those are not read
SENDERS = {"jobalerts-noreply@linkedin.com": "linkedin", "wellfound.com": "wellfound", "joppy.me": "joppy"}
# Mail providers whose app passwords are always 16 letters and digits
_APP_PASSWORD_HOSTS = ("gmail.com", "googlemail.com")
# Joppy's mails to sign in or to verify the account (it writes in English or Spanish): they are not alerts, and
# their links are never followed
_ACCOUNT_MAIL = r"\blog ?in\b|\bsign ?in\b|\bverif(?:y|ica)|\bpassword\b|\bcontraseña\b|\biniciar? sesión"
# The text of a link that is a button, not the job title (in either language)
_BUTTON = (r"(?:ver|see|view|check|show|open|abrir|apply|aplicar|start|go|ir|more|más|discover|descubr\w+|read|leer"
           r"|quiero|me interesa|i'm|interested|yes|sí)\b.{0,30}")
# Subjects of the mails that are about offers
_ABOUT_OFFERS = r"\bjobs?\b|\broles?\b|hiring|\boffers?\b|\bofertas?\b|\bmatch(?:es)?\b"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# ---------- the mailbox ----------
# The mailbox of the replies (listlark.replies.mailbox) is opened with these same pieces

def check_credentials(account, password, host):
    """Raises MailError if these cannot be a mail account and its password."""
    if not re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", account, re.A):
        raise MailError("mail_account_format")
    wants_app_password = any(host == h or host.endswith("." + h) for h in _APP_PASSWORD_HOSTS)
    if not (re.fullmatch(r"[a-zA-Z0-9]{16}", password) if wants_app_password else password):
        raise MailError("mail_password_format")


def port_of(value):
    """The port the settings say, or the usual one of IMAP if that is not a port."""
    return value if config.is_port(value) else imaplib.IMAP4_SSL_PORT


def sign_in(imap, name, password):
    """Sign in to a server. Raises MailError if it turns the account down."""
    try:
        imap.login(name, password)
    except imaplib.IMAP4.abort:             # the connection was cut: that says nothing of the account
        raise
    except imaplib.IMAP4.error as e:
        if "web login" in str(e).lower():
            raise MailError("mail_web_login_required") from None
        raise MailError("mail_login_failed") from None
    except ValueError:
        # The account and the password can only be sent in plain ASCII letters: a password with any other
        # one (UnicodeError) cannot be the right one. Nothing of what was typed is kept in the error
        raise MailError("mail_login_failed") from None


def folders(imap):
    """The folders to read: the inbox and, if the server marks one, the spam folder (mail providers sometimes put there
    mails that are not spam)."""
    # Only that mark and the name of that folder matter: the names of the others may come in any encoding
    marked = (re.search(r'\\Junk\b[^)]*\) "." (.+)', line.decode("utf-8", "replace"))
              for line in imap.list()[1] or [] if isinstance(line, bytes))
    return ["INBOX", *(found[1] for found in marked if found)]


def arrived_since(day):
    """What asks a server for the mails that have arrived since `day` (a date)."""
    return "SINCE", f"{day.day}-{MONTHS[day.month - 1]}-{day.year}"


def _messages(account, password, since):
    """The alert mails that have arrived in the mailbox since the day before `since` (YYYY-MM-DD), as they arrived
    (bytes)."""
    host = str(config.get("sources.email_alerts.host") or "").strip().lower()
    port = port_of(config.get("sources.email_alerts.port"))
    check_credentials(account, password, host)
    if not host:
        raise MailError("mail_unreachable")
    # What is compared is the day the server wrote when a mail arrived: in its calendar it may be the one before
    day = date.fromisoformat(since) - timedelta(days=1)
    criteria = (*arrived_since(day), *["OR"] * (len(SENDERS) - 1),
                *(x for sender in SENDERS for x in ("FROM", sender)))
    try:
        with imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT) as imap:
            sign_in(imap, account, password)
            raw = []
            for folder in folders(imap):
                if imap.select(folder, readonly=True)[0] != "OK":
                    continue
                numbers = (imap.uid("SEARCH", *criteria)[1][0] or b"").decode().split()
                for i in range(0, len(numbers), 20):
                    parts = imap.uid("FETCH", ",".join(numbers[i:i + 20]), "(BODY.PEEK[])")[1]
                    raw += [p[1] for p in parts if isinstance(p, tuple)]
    except (OSError, imaplib.IMAP4.error) as e:
        logger.warning("The mailbox could not be read (%s)", type(e).__name__)
        logger.debug("Mail server error: %r", e)
        raise MailError("mail_unreachable") from None
    return raw


@lru_cache(256)
def _kind_header(name, value):
    return email.policy.default.header_fetch_parse(name, value)


class _Policy(email.policy.EmailPolicy):
    """How a mail is read: as Python does, but only the beginning of each header, and only once the ones that say what
    a piece is, which are asked for again and again."""

    def header_fetch_parse(self, name, value):
        if type(value) is not str:
            return value
        if name.lower().startswith("content-"):
            return _kind_header(name, value[:LONGEST_KIND])
        return super().header_fetch_parse(name, value[:LONGEST_HEADER])


_POLICY = _Policy()


def open_message(raw_bytes):
    """A mail as it arrives (or as saved in an .eml file) → a message `read_message` understands. Raises ValueError for
    one in more than MOST_PARTS pieces."""
    pieces = count()

    def piece(policy):
        if next(pieces) > MOST_PARTS:
            raise ValueError("a mail in too many pieces")
        return email.message.EmailMessage(policy)

    return email.message_from_bytes(raw_bytes, policy=_POLICY.clone(message_factory=piece))


def content_of(part):
    """The text of a part of a mail; "" for one that is made of others."""
    payload = part.get_payload(decode=True)
    return text.decode(payload, part.get_content_charset()) if isinstance(payload, bytes) else ""


# ---------- the offers of one mail ----------

_INLINE = {"span", "b", "strong", "i", "em", "u", "font", "small"}       # tags that do not break the line


def _plain(content):
    # Mails carry invisible characters as separators
    return re.sub(r"\s+", " ", re.sub("[\u00ad\u034f\u200b-\u200f\u2060\ufeff]", "", content)).strip()


def feed(parser, code):
    """Hand the HTML of a mail to a parser of Python's. Never with its close(): up to Python 3.13 it looks at the rest again
    from every tag that is not finished, and a small mail can be nothing else. The line end is for a text that ends like
    a character by its name ("R&D")."""
    parser.feed(code + "\n")


class _Lines(HTMLParser):
    """Splits a mail into lines: (text, address of the image, link they are inside of)."""

    def __init__(self, code):
        super().__init__()
        self.lines, self._pieces, self._links, self._muted = [], [], [], False
        feed(self, code)
        self._cut()

    def _note(self, content, image):
        self.lines.append((content, image, self._links[-1] if self._links else ""))

    def _cut(self):
        content = _plain("".join(self._pieces))
        self._pieces = []
        if content:
            self._note(content, "")

    def handle_starttag(self, tag, attrs):
        if tag in _INLINE:
            return
        self._cut()
        attrs = dict(attrs)
        if tag == "a":
            self._links.append(attrs.get("href") or "")
        elif tag == "img":
            self._note("", attrs.get("src") or "")
        elif tag in ("style", "script", "title"):
            self._muted = True

    def handle_endtag(self, tag):
        if tag in _INLINE:
            return
        self._cut()
        if tag == "a" and self._links:
            self._links.pop()
        elif tag in ("style", "script", "title"):
            self._muted = False

    def handle_data(self, data):
        if not self._muted:
            self._pieces.append(data)


def _site(message):
    """Whose alert it is: "linkedin", "wellfound", "joppy" or None."""
    address = email.utils.parseaddr(str(message["From"] or ""))[1].lower()
    site = SENDERS.get(address) or SENDERS.get(urls.domain_of(address.rpartition("@")[2]))
    return None if site == "joppy" and re.search(_ACCOUNT_MAIL, str(message["Subject"] or ""), re.I) else site


def _version(message, kind):
    """The mail as "html", or as text only ("plain")."""
    part = message.get_body((kind,))
    return "" if part is None else content_of(part)


def _arrival(message):
    now = timeutil.now()
    try:
        when = message["Date"].datetime
        # "-0000" is UTC too, but comes without a zone (RFC 5322, 3.3)
        when = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone()
    # It has no date, or one that cannot be understood, or one at either end of the calendar
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        when = now
    return min(when, now)


def _posted_since(message):
    """(day, moment in ISO) from which the offers of a LinkedIn alert were published, or republished. If it is not
    known, ("", "").

    The mail does not say it for each offer, but the link to see them all says since when that alert searches. The
    alert that arrives when it is created searches from a week before: some of its offers may be too old, and there
    is no way of knowing which. That moment is the earliest the offer can have been published: if it is longer ago
    than the allowed age, the offer is left out.
    """
    seconds = text.find(r"\bf_TPR=a(\d{10})\b", _version(message, "html"))
    if not seconds:
        return "", ""
    since = datetime.fromtimestamp(int(seconds)).astimezone()
    if not timedelta(0) <= _arrival(message) - since <= timedelta(hours=timeutil.max_age_hours()):
        return "", ""
    return since.date().isoformat(), since.isoformat(timespec="seconds")


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


_opener = urllib.request.build_opener(_NoRedirects)


@lru_cache(2000)
def _redirect_target(link):
    try:
        with _opener.open(urllib.request.Request(link, headers=http.headers()), timeout=http.TIMEOUT):
            return ""
    except urllib.error.HTTPError as e:
        if e.code >= 400:
            raise
        return e.headers.get("Location") or ""


def _destination(link):
    """The links in Joppy's mails go through links.joppy.me: each one is asked where it leads, without going there."""
    try:
        u = urllib.parse.urlsplit(link)
        if (u.scheme, u.hostname, u.path) != ("https", "links.joppy.me", "/ls/click"):
            return link
        target = urllib.parse.unquote(_redirect_target(link))
    except (OSError, ValueError) as e:
        logger.warning("Could not find out where a Joppy link leads (%s)", type(e).__name__)
        return link
    # The offer may be wrapped in another address, one that also signs the user in: only the offer is taken
    return next((x for x in re.findall(r"https://[^\s?&#]+", target) if _identify(x)), target)


def _identify(link):
    try:
        return links.identify(link)
    except ValueError:          # not a valid address
        return None


# Title, "Acme / 11-50 Employees", "€60–100k | Onsite or remote, Lisbon, Remote (Everywhere) | …", tags and link
_WELLFOUND_ENTRY = r"(?m)^([^<\n]+)\n([^<\n]+) / [\d,.+–-]+ Employees\n([^<]*)<(https://[^<>\s]+)>"


def _read_wellfound(message, roles):
    """The text version is read: there the links lead to the offer; in the other one they first go through an
    address that counts the click."""
    # Paragraphs are separated by blank lines, and the long ones take several lines
    content = "\n".join(_plain(p) for p in re.split(r"\n\s*\n", _version(message, "plain")))
    candidates = []
    for title, company, details, link in re.findall(_WELLFOUND_ENTRY, content):
        offer = _identify(link)
        if not offer:           # an ad: to know which offer it is it would have to be opened, and the company pays
            continue            # for the click
        details = [d.strip() for d in re.split(r"[|\n]", details)]
        pay = next((d for d in details if salary.has_money(d)), "")
        where = next((d for d in details if re.match(r"remote|on-?site|in[- ]office|hybrid", d, re.I)), "")
        mode, *places = re.split(r",\s*(?![^()]*\))", where)
        # What the mail says, in case the offer cannot be read on its site later
        alert = {"title": title, "company": company, "locations": places,
                 "work_mode": "" if any("remote" in p.lower() for p in places) else text.work_mode_from_text(mode),
                 "salary": salary.from_text(pay) if pay else None}
        candidates.append({**offer, "listed_title": title,
                           "roles": [r for r in roles if role_names.matches(title, r)], "alert": alert})
    return candidates


def read_message(message, roles):
    """The offers of one mail, as candidates to be read."""
    site = _site(message)
    if site == "wellfound":
        return _read_wellfound(message, roles)
    # Everything from the first link to an offer up to the first link to something else belongs to that offer
    cards, card = {}, None
    for line, image, link in _Lines(_version(message, "html")).lines:
        if site == "joppy":
            link = _destination(link)
        offer = _identify(link)
        if offer:
            card = cards.setdefault(offer["id"], {"offer": offer, "texts": [], "logo": ""})
        elif link:
            card = None
        if not card:
            continue
        if line and (offer or card["texts"]):       # it starts with the title, which is inside the link
            card["texts"].append(line)
        elif offer and not card["logo"] and image.startswith("https://media.licdn.com/"):
            card["logo"] = image

    # The subject of LinkedIn's mails quotes what the alert searches: "staff nurse": Acme - Night Shift Nurse
    subject = str(message["Subject"] or "")
    searched = text.find(r'["“«](.+?)["”»]', subject) or subject
    from_the_alert = [r for r in roles if role_names.matches(searched, r)] if site == "linkedin" else []

    candidates = []
    for card in cards.values():
        title, *rest = card["texts"] or [""]
        c = {**card["offer"], "listed_title": title,
             "roles": [r for r in roles if role_names.matches(title, r)] or from_the_alert, "searched_roles": roles}
        if c["site"] == "joppy":
            c["listed_title"] = subject if re.fullmatch(_BUTTON, title, re.I) else title or subject
        if c["site"] == "linkedin":
            # Under the title it says "Company · Place (Remote)"
            details = next((t for t in rest[:3] if " · " in t), "")
            company, _, place = details.partition(" · ")
            if not (title and company and place):
                continue
            pay = next((t for t in rest[:6] if salary.has_money(t)), "")
            day, posted_at = _posted_since(message)
            c.update(company=company, place=place, date=day, posted_at=posted_at, logo=card["logo"],
                     salary=salary.from_text(pay) if pay else None)
        candidates.append(c)
    return candidates


# ---------- all together ----------

def search(account, password, roles, since):
    """(candidates to be read, {site: {"mails": how many arrived within the allowed age, "offers": how many they
    brought}})

    Raises MailError if the mailbox cannot be entered.
    """
    candidates, sites, before = {}, {}, timeutil.cutoff()
    for raw in _messages(account, password, since):
        try:
            message = open_message(raw)
            site = _site(message)
            # What a mail brings was published before it arrived: if it arrived longer ago than the allowed age, it
            # is old by now (if the offer has been republished, it will come in another mail)
            if not site or _arrival(message) < before:
                continue
            try:
                theirs = read_message(message, roles)
            except Exception as e:  # noqa: BLE001 — one odd mail must not bring the others down
                logger.warning("Could not read a mail of %s (%s)", site, type(e).__name__)
                logger.debug("Mail that could not be read: %r", e)
                theirs = []
            # Wellfound and Joppy send everything from the same address: mails that are not about offers (messages,
            # news…) do not count
            subject = str(message["Subject"] or "")
            if not theirs and site != "linkedin" and not re.search(_ABOUT_OFFERS, subject, re.I):
                continue
        except Exception as e:  # noqa: BLE001 — nor one that cannot even be opened, or without a sender or a date
            logger.warning("Skipped a mail that could not be opened (%s)", type(e).__name__)
            logger.debug("Mail that could not be opened: %r", e)
            continue
        summary = sites.setdefault(site, {"mails": 0, "offers": 0})
        summary["mails"] += 1
        summary["offers"] += len(theirs)
        for c in theirs:        # it may come in several alerts
            first = candidates.setdefault(c["id"], c)
            first["roles"] = list(dict.fromkeys([*first["roles"], *c["roles"]]))
            if c.get("posted_at", "") > first.get("posted_at", ""):     # republished, or its moment is known now
                first.update(date=c["date"], posted_at=c["posted_at"])
    logger.info("Mail alerts: %s", ", ".join(f"{s} {n['mails']} mails with {n['offers']} offers"
                                             for s, n in sites.items()) or "none")
    return list(candidates.values()), sites
