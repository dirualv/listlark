"""Which mailboxes the replies are looked for in, and reading them.

The replies of employers arrive where the user gave the address they apply with, which is often not the mailbox of
the job alerts. So the replies are looked for in the mailbox of the alerts, in one of their own, or in both, as the
user chooses (`replies.mailboxes`):

    secrets.json    "replies_email": {"account", "password"}     (the alerts': "email")
    config.json     "replies": {"mailboxes": ["alerts", "own"], "host": "imap.example.com", "port": 993}

Its password stays in secrets.json, like every other one: no answer carries it, no log line names it. Its server is
the one of its provider (see `providers`), the one the user typed, or the first of imap.<domain> and mail.<domain>
that opens.

A mailbox is opened read-only (`EXAMINE`), and only `BODY.PEEK` is fetched, so nothing in it changes: not even
whether a mail has been read. First the headers of everything that has arrived since a day; then the whole of only
the mails `wanted` keeps (see `mails.is_candidate`). The inbox and the spam folder are read.
"""

import imaplib
import re
import ssl

from .. import config, log
from ..errors import MailError
from ..sources import email_alerts
from . import mails, providers

TIMEOUT = 30
HEADERS = "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])"
MAX_HEADERS = 3000              # mails looked at in one reading (the newest)

NAMES = ("alerts", "own")          # the mailboxes the replies may be looked for in, in this order
PROBE_TIMEOUT = 12               # a server that is only a guess gets less time to answer

logger = log.get("replies.mailbox")


def guess_host(account):
    """The server of an address's provider, or "" if it is not a known one (it is then looked for when connecting)."""
    known = providers.provider_of(account)
    return known.host if known else ""


def own_account():
    """{"account", "password"} of the mailbox entered for the replies, or None."""
    found = config.secret("replies_email")
    if isinstance(found, dict) and all(isinstance(found.get(k), str) and found[k] for k in ("account", "password")):
        return found
    return None


def chosen():
    """The mailboxes the user wants the replies looked for in: "alerts", "own", both or none."""
    value = config.get("replies.mailboxes")
    return [name for name in NAMES if isinstance(value, list) and name in value]


def settings(name):
    """{"mailbox", "account", "password", "host", "port"} of one mailbox ("alerts" or "own"), or None if it is not
    there."""
    if name == "own":
        account = own_account()
        host, port = config.get("replies.host"), config.get("replies.port")
        if account and not (isinstance(host, str) and host.strip()):
            host = guess_host(account["account"])
    else:
        from .. import sources
        account = sources.mail_account()
        host, port = config.get("sources.email_alerts.host"), config.get("sources.email_alerts.port")
    if not account or not isinstance(host, str) or not host.strip():
        return None
    return {"mailbox": name, "account": account["account"], "password": account["password"],
            "host": host.strip().lower(), "port": email_alerts.port_of(port)}


def readable():
    """The settings of the mailboxes the user chose that are there to be read."""
    return [where for where in map(settings, chosen()) if where]


def check_host(host):
    """The server as typed, if it looks like one ("imap.example.com"); MailError `mail_host_format` otherwise."""
    host = str(host or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host) or len(host) > 120:
        raise MailError("mail_host_format")
    return host


def _connect(where, timeout=TIMEOUT):
    if where["host"] in providers.OAUTH_HOSTS:
        raise MailError("mail_oauth_only")
    email_alerts.check_credentials(where["account"], where["password"], where["host"])
    names = providers.logins(where["account"], where["host"])
    for tried, name in enumerate(names, 1):
        imap = imaplib.IMAP4_SSL(where["host"], where["port"], ssl_context=ssl.create_default_context(),
                                 timeout=timeout)
        try:
            email_alerts.sign_in(imap, name, where["password"])
            return imap
        except (OSError, imaplib.IMAP4.error, MailError) as e:
            imap.shutdown()
            turned_down = isinstance(e, MailError) and e.code == "mail_login_failed"
            if tried == len(names) or not turned_down:
                raise                   # turned down with one name, the next is tried


def test(where, timeout=TIMEOUT):
    """Can this mailbox be opened? Raises MailError if not."""
    try:
        with _connect(where, timeout) as imap:
            if imap.select("INBOX", readonly=True)[0] != "OK":
                raise MailError("mail_unreachable")
    except (OSError, imaplib.IMAP4.error) as e:
        logger.warning("The mailbox of the replies could not be opened (%s)", type(e).__name__)
        raise MailError("mail_unreachable") from None


def first_that_opens(account, password, hosts, port):
    """The first of `hosts` where this mailbox opens. A server that does not answer is skipped; one that answers and
    turns the password down ends the search, as the next would not take it either. Raises MailError (when none
    answers, `mail_unreachable` with the servers tried)."""
    tried = []
    for host in hosts:
        try:
            test({"account": account, "password": password, "host": host, "port": port},
                 TIMEOUT if len(hosts) == 1 else PROBE_TIMEOUT)
            return host
        except MailError as e:
            if e.code != "mail_unreachable":
                raise
            tried.append(host)
    raise MailError("mail_unreachable", hosts=", ".join(tried))


def _chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _each(answer, do):
    """What `do(uid, message)` gives of every mail in an answer to FETCH, without the Nones. A mail that cannot be read
    is skipped: anybody can send one to the mailbox, and it must not hide the others."""
    out, answer = [], answer or []
    for part, after in zip(answer, [*answer[1:], b""]):
        if not isinstance(part, tuple):
            continue
        # The server writes the UID before the mail or after it, as it likes (RFC 3501, 7.4.2)
        uid = re.search(rb"UID (\d+)", part[0] + (after if isinstance(after, bytes) else b""))
        try:
            found = do(uid[1].decode(), email_alerts.open_message(part[1])) if uid else None
        except Exception as e:  # noqa: BLE001 — Python's own reader fails in many ways on an odd mail
            logger.warning("Skipped a mail that could not be read (%s)", type(e).__name__)
            continue
        if found is not None:
            out.append(found)
    return out


def read(where, since, wanted, keep):
    """The mails that have arrived since `since` (a date) that `wanted(sender, subject, key)` keeps, read whole with
    `keep(message)` (which turns each one into what the caller wants, or None). Raises MailError."""
    criteria = email_alerts.arrived_since(since)
    out = []

    def choose(uid, head):
        sender, subject = str(head["From"] or ""), str(head["Subject"] or "")
        key = mails.key_of(head["Message-ID"], str(head["Date"] or ""),
                           re.sub(r"\s+", " ", sender).strip(), re.sub(r"\s+", " ", subject).strip())
        return uid if wanted(sender, subject, key) else None

    try:
        with _connect(where) as imap:
            for folder in email_alerts.folders(imap):
                if imap.select(folder, readonly=True)[0] != "OK":
                    continue
                numbers = (imap.uid("SEARCH", *criteria)[1][0] or b"").decode().split()[-MAX_HEADERS:]
                chosen_uids = []
                for chunk in _chunks(numbers, 200):
                    chosen_uids += _each(imap.uid("FETCH", ",".join(chunk), HEADERS)[1], choose)
                for chunk in _chunks(chosen_uids, 20):
                    out += _each(imap.uid("FETCH", ",".join(chunk), "(BODY.PEEK[])")[1],
                                 lambda _, message: keep(message))
    except MailError:
        raise
    except (OSError, imaplib.IMAP4.error, ValueError) as e:
        logger.warning("The mailbox of the replies (%s) could not be read (%s)", where.get("mailbox", "alerts"),
                       type(e).__name__)
        logger.debug("Mail server error: %r", e)
        raise MailError("mail_unreachable") from None
    return out
