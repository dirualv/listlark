import email.message
import email.utils
import imaplib
import io
import logging
import urllib.error
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from listlark import timeutil
from listlark.errors import MailError
from listlark.sources import email_alerts

from .support import DataDirCase, at, freeze_time

NOW = at(2026, 12, 14)
ROLES = ["Staff Nurse", "Data Analyst"]
ACCOUNT, PASSWORD = "alerts@example.com", "abcdefghijklmnop"
LINKEDIN = "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>"
WELLFOUND = "Wellfound <team@hi.wellfound.com>"
JOPPY = "Joppy <hello@joppy.me>"
CRITERIA = ("SINCE", "12-Dec-2026", "OR", "OR", "FROM", "jobalerts-noreply@linkedin.com", "FROM", "wellfound.com",
            "FROM", "joppy.me")


def uuid(n):
    return f"33333333-aaaa-bbbb-cccc-{n:012d}"


def raw_mail(sender, subject, html=None, plain=None, hours_ago=1.0, date=True):
    """A mail as the server hands it over: bytes."""
    m = email.message.EmailMessage()
    if sender is not None:
        m["From"] = sender
    m["To"] = "Alex Example <alerts@example.com>"
    if subject is not None:
        m["Subject"] = subject
    if date:
        m["Date"] = email.utils.format_datetime(NOW - timedelta(hours=hours_ago))
    if plain is not None:
        m.set_content(plain)
        if html is not None:
            m.add_alternative(html, subtype="html")
    elif html is not None:
        m.set_content(html, subtype="html")
    return m.as_bytes()


def mail(*args, **kw):
    return email_alerts.open_message(raw_mail(*args, **kw))


# ---------- LinkedIn ----------

def since_stamp(hours_ago):
    return int((NOW - timedelta(hours=hours_ago)).timestamp())


def linkedin_card(number, title, company, place, *extra, logo=True):
    link = f"https://www.linkedin.com/comm/jobs/view/{number}/?trackingId=abc%3D%3D&amp;refId=xyz"
    image = f"https://media.licdn.com/dms/image/company-logo_100_100/{number}?e=1&amp;v=beta"
    cells = [f'<td><a href="{link}"><img src="{image}" alt="{company}" width="48"></a></td>'] if logo else []
    cells.append(f'<td><a href="{link}" style="color:#0a66c2"><span>{title[:3]}</span><b>{title[3:]}</b>\u200b</a>'
                 f"<p>{company} · {place}</p>" + "".join(f"<p><span>{line}</span></p>" for line in extra) + "</td>")
    return "<tr>" + "".join(cells) + "</tr>"


def linkedin_alert(*cards, since_hours_ago=3, keywords="staff nurse"):
    parts = ["<html><head><title>Your job alert</title><style>.a{color:red}</style></head><body><table>",
             '<tr><td><a href="https://www.linkedin.com/comm/feed/"><img src="https://static.licdn.com/logo.png"></a>'
             f"<p>Your job alert for {keywords}</p></td></tr>", *cards]
    if since_hours_ago is not None:
        search = (f"https://www.linkedin.com/comm/jobs/search?keywords={urllib.parse.quote(keywords)}"
                  f"&amp;f_TPR=a{since_stamp(since_hours_ago)}&amp;savedSearchId=1")
        parts.append(f'<tr><td><a href="{search}">See all jobs</a></td></tr>')
    parts.append('<tr><td><a href="https://www.linkedin.com/comm/psettings/email-unsubscribe">Unsubscribe</a> · '
                 '<a href="https://www.linkedin.com/help">Help</a></td></tr></table></body></html>')
    return "\n".join(parts)


def posted(hours_ago):
    """(day, moment) as the alert link says it, in the time zone of this computer."""
    moment = datetime.fromtimestamp(since_stamp(hours_ago)).astimezone()
    return moment.date().isoformat(), moment.isoformat(timespec="seconds")


# ---------- Wellfound ----------

def wellfound_entry(title, company, size, details, link, tags=None):
    return [title, f"{company} / {size} Employees", *([details] if details else []), *([tags] if tags else []),
            f"<{link}>"]


def wellfound_alert(*entries):
    paragraphs = ["Hi Alex,", "Here are new jobs that match your preferences:\nupdate them anytime."]
    for entry in entries:
        paragraphs += entry
    paragraphs += ["See all jobs <https://wellfound.com/jobs>", "Unsubscribe <https://wellfound.com/unsubscribe?t=abc>"]
    return "\n\n".join(paragraphs)


# ---------- Joppy ----------

_refusals = []


def _refusal(url, status, location=None):
    headers = email.message.Message()
    if location is not None:
        headers["Location"] = location
    _refusals.append(urllib.error.HTTPError(url, status, "answer", headers, io.BytesIO(b"")))
    return _refusals[-1]


def _close_refusals():
    while _refusals:
        _refusals.pop().close()


class FakeOpener:
    """What the link shortener would answer, without anything leaving: link → where it leads, or an exception."""

    def __init__(self):
        self.targets, self.asked = {}, []

    def wrap(self, target):
        link = f"https://links.joppy.me/ls/click?upn=u{len(self.targets):03d}-abc_DEF"
        self.targets[link] = target
        return link

    def open(self, request, timeout=None):
        url = request.full_url
        self.asked.append((url, dict(request.header_items()), timeout))
        target = self.targets.get(url)
        if isinstance(target, Exception):
            raise target
        if target is None:
            raise _refusal(url, 404)
        raise _refusal(url, 302, target)


def joppy_offer(n, company="acme"):
    return f"https://joppy.me/companies/{company}/{uuid(n)}"


# ---------- the mail server ----------

class Mailbox:
    """What there is in the account and how the server behaves."""

    def __init__(self, folders=None, login="ok", listing=None, on_connect=None, on_search=None, on_fetch=None,
                 closed=()):
        self.folders = folders or {}
        self.login, self.listing, self.closed = login, listing, closed
        self.on_connect, self.on_search, self.on_fetch = on_connect, on_search, on_fetch
        self.calls = []

    def connect(self, host="", port=imaplib.IMAP4_SSL_PORT, *, ssl_context=None, timeout=None):
        self.calls.append(("connect", host, port, ssl_context is not None, timeout))
        if self.on_connect:
            raise self.on_connect
        return FakeIMAP(self)


def server_day(raw):
    """The day a mail arrived on in the calendar of the server, which is in UTC: the one SINCE is compared with."""
    try:
        sent = email.utils.parsedate_to_datetime(email.message_from_bytes(raw)["Date"])
        return sent.astimezone(timezone.utc).date()
    except (AttributeError, TypeError, ValueError, OverflowError):      # it has no date, or an odd one
        return NOW.date()


class FakeIMAP:
    def __init__(self, box):
        self.box, self.folder = box, None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.box.calls.append(("logout",))
        return False

    def login(self, account, password):
        self.box.calls.append(("login", account, password))
        for argument in (account, password):        # as imaplib does: what it sends has to be plain ASCII
            bytes(argument, "ascii")
        if self.box.login == "rejected":
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")
        if self.box.login == "web":
            raise imaplib.IMAP4.error(b"[ALERT] Web login required: https://support.example.com/answer (Failure)")
        if self.box.login == "cut":
            raise imaplib.IMAP4.abort("socket error: EOF")
        return "OK", [b"Logged in"]

    def list(self):
        self.box.calls.append(("list",))
        if self.box.listing is not None:
            return "OK", self.box.listing
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
                      b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"', (b"a literal", b"odd"),
                      b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"']

    def select(self, folder, readonly=False):
        self.box.calls.append(("select", folder, readonly))
        self.folder = folder
        return ("NO", [b"no such folder"]) if folder in self.box.closed else ("OK", [b"1"])

    def uid(self, command, *args):
        self.box.calls.append(("uid", command, *args))
        mails = self.box.folders.get(self.folder, [])
        if command == "SEARCH":
            if self.box.on_search:
                raise self.box.on_search
            day, month, year = args[1].split("-")
            since = date(int(year), email_alerts.MONTHS.index(month) + 1, int(day))
            found = [str(i) for i, raw in enumerate(mails, 1) if server_day(raw) >= since]
            return "OK", [" ".join(found).encode() if found else None]
        if self.box.on_fetch:
            raise self.box.on_fetch
        parts = []
        for number in args[0].split(","):
            content = mails[int(number) - 1]
            parts += [(f"{number} (UID {number} BODY[] {{{len(content)}}}".encode(), content), b")"]
        return "OK", parts


class MailCase(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        self.configure(search={"max_age_hours": 24})
        self.opener = FakeOpener()
        patcher = mock.patch.object(email_alerts, "_opener", self.opener)
        patcher.start()
        self.addCleanup(patcher.stop)
        email_alerts._redirect_target.cache_clear()
        self.addCleanup(email_alerts._redirect_target.cache_clear)
        self.addCleanup(_close_refusals)
        # What the source reports is only looked at by the tests that use assertLogs
        level = email_alerts.logger.level
        email_alerts.logger.setLevel(logging.CRITICAL + 1)
        self.addCleanup(email_alerts.logger.setLevel, level)

    def use(self, box):
        patcher = mock.patch.object(email_alerts.imaplib, "IMAP4_SSL", box.connect)
        patcher.start()
        self.addCleanup(patcher.stop)
        return box

    def search(self, box, account=ACCOUNT, password=PASSWORD, roles=ROLES, since="2026-12-13"):
        self.use(box)
        return email_alerts.search(account, password, roles, since)

    def assert_mail_error(self, code, box, **kw):
        with self.assertRaises(MailError) as raised:
            self.search(box, **kw)
        self.assertEqual((raised.exception.code, raised.exception.params), (code, {}))


class SendersTest(MailCase):
    def test_senders(self):
        self.assertEqual(email_alerts.SENDERS, {"jobalerts-noreply@linkedin.com": "linkedin",
                                                "wellfound.com": "wellfound", "joppy.me": "joppy"})

    def test_whose_alert_it_is(self):
        cases = {LINKEDIN: "linkedin", "JobAlerts-NoReply@LinkedIn.com": "linkedin",
                 "LinkedIn <messages-noreply@linkedin.com>": None, "jobs-listings@linkedin.com": None,
                 WELLFOUND: "wellfound", "jobs@wellfound.com": "wellfound", "x@mail.joppy.me": "joppy", JOPPY: "joppy",
                 "x@notjoppy.me": None, "Someone <someone@example.com>": None, None: None}
        for sender, site in cases.items():
            self.assertEqual(email_alerts._site(mail(sender, "3 new jobs", html="<p>x</p>")), site, sender)

    def test_joppy_account_mails_are_not_alerts(self):
        for subject in ("Log in to Joppy", "Your login link", "Sign in link", "Verify your email", "Verifica tu correo",
                        "Reset your password"):
            self.assertIsNone(email_alerts._site(mail(JOPPY, subject, html="<p>x</p>")), subject)
        self.assertEqual(email_alerts._site(mail(JOPPY, "3 new offers for you", html="<p>x</p>")), "joppy")
        self.assertEqual(email_alerts._site(mail(LINKEDIN, "Sign in to see your jobs", html="<p>x</p>")), "linkedin")


class MessagePartsTest(MailCase):
    def test_lines_of_a_mail(self):
        code = ('<html><head><title>Hidden</title><style>p{color:red}</style></head><body>'
                '<p>Hel<b>lo</b> <span>there</span></p><a href="https://example.com/a">One<br>Two'
                '<img src="https://example.com/i.png"></a><div>Out\u200bside\u00ad</div><script>var x;</script>'
                '<a>No address</a></body></html>')
        self.assertEqual(email_alerts._Lines(code).lines, [
            ("Hello there", "", ""), ("One", "", "https://example.com/a"), ("Two", "", "https://example.com/a"),
            ("", "https://example.com/i.png", "https://example.com/a"), ("Outside", "", ""), ("No address", "", "")])

    def test_invisible_characters_and_spaces(self):
        self.assertEqual(email_alerts._plain(" a\u200b \u00adb\n\n c\ufeff\t"), "a b c")
        self.assertEqual(email_alerts._plain("\u200e\u200f \u2060"), "")

    def test_versions_of_a_mail(self):
        both = mail(WELLFOUND, "x", html="<p>rich</p>", plain="simple")
        self.assertEqual(email_alerts._version(both, "html").strip(), "<p>rich</p>")
        self.assertEqual(email_alerts._version(both, "plain").strip(), "simple")
        self.assertEqual(email_alerts._version(mail(WELLFOUND, "x", html="<p>rich</p>"), "plain"), "")
        self.assertEqual(email_alerts._version(mail(WELLFOUND, "x"), "html"), "")

    def test_a_mail_in_an_encoding_that_does_not_exist_is_read_anyway(self):
        raw = (b"From: jobalerts-noreply@linkedin.com\r\nSubject: x\r\nMIME-Version: 1.0\r\n"
               b'Content-Type: text/html; charset="x-no-such-charset"\r\nContent-Transfer-Encoding: 8bit\r\n\r\n'
               + "<p>Café</p>".encode("utf-8"))
        self.assertEqual(email_alerts._version(email_alerts.open_message(raw), "html").strip(), "<p>Café</p>")

    def test_a_date_at_the_end_of_the_calendar_counts_as_now(self):
        """It cannot be moved to this computer's time zone (OverflowError), or the system refuses to (OSError)."""
        raw = raw_mail(WELLFOUND, "New jobs for you", plain="x", date=False).replace(
            b"Subject:", b"Date: Fri, 31 Dec 9999 23:59:59 -1200\r\nSubject:", 1)
        self.assertEqual(email_alerts._arrival(email_alerts.open_message(raw)), NOW)
        odd = mock.MagicMock()
        for failure in (OverflowError("date value out of range"), OSError(22, "Invalid argument"), ValueError("year")):
            odd.__getitem__.return_value.datetime.astimezone.side_effect = failure
            self.assertEqual(email_alerts._arrival(odd), NOW, repr(failure))

    def test_arrival(self):
        self.assertEqual(email_alerts._arrival(mail(LINKEDIN, "x", html="", hours_ago=5)), NOW - timedelta(hours=5))
        self.assertEqual(email_alerts._arrival(mail(LINKEDIN, "x", html="", hours_ago=-2)), NOW)       # a wrong clock
        self.assertEqual(email_alerts._arrival(mail(LINKEDIN, "x", html="", date=False)), NOW)
        odd = raw_mail(LINKEDIN, "x", html="", date=False).replace(b"Subject:", b"Date: last monday\r\nSubject:", 1)
        self.assertEqual(email_alerts._arrival(email_alerts.open_message(odd)), NOW)

    def test_a_date_that_gives_no_zone_is_utc(self):
        for zone in (b"+0000", b"-0000", b""):      # "-0000" is how many programs write it
            raw = raw_mail(LINKEDIN, "x", html="", date=False).replace(
                b"Subject:", b"Date: Mon, 14 Dec 2026 08:30:00 " + zone + b"\r\nSubject:", 1)
            self.assertEqual(email_alerts._arrival(email_alerts.open_message(raw)), at(2026, 12, 14, 9, 30), zone)

    def test_posted_since_comes_from_the_link_to_see_all(self):
        message = mail(LINKEDIN, "x", html=linkedin_alert(since_hours_ago=3))
        self.assertEqual(email_alerts._posted_since(message), posted(3))
        moment = datetime.fromisoformat(email_alerts._posted_since(message)[1])
        self.assertEqual(moment, NOW - timedelta(hours=3))

    def test_posted_since_is_unknown_when_it_cannot_be_trusted(self):
        cases = {"no link": linkedin_alert(since_hours_ago=None),
                 "longer ago than the allowed age": linkedin_alert(since_hours_ago=30),
                 "a week, as in the first mail of an alert": linkedin_alert(since_hours_ago=24 * 7),
                 "after the mail arrived": linkedin_alert(since_hours_ago=0.5),
                 "relative, not a moment": linkedin_alert().replace(f"f_TPR=a{since_stamp(3)}", "f_TPR=r86400")}
        for name, html in cases.items():
            self.assertEqual(email_alerts._posted_since(mail(LINKEDIN, "x", html=html, hours_ago=1)), ("", ""), name)

    def test_the_allowed_age_comes_from_the_settings(self):
        message = mail(LINKEDIN, "x", html=linkedin_alert(since_hours_ago=30))
        self.configure(search={"max_age_hours": 48})
        self.assertEqual(email_alerts._posted_since(message), posted(30))


class LinkedInTest(MailCase):
    def test_an_alert_with_several_offers(self):
        html = linkedin_alert(
            linkedin_card(4000000001, "Staff Nurse", "Acme", "Lisbon, Portugal (Hybrid)",
                          "€60,000 - €80,000 / year", "2 connections"),
            linkedin_card(4000000002, "Reporting Specialist", "Globex Health", "Portugal (Remote)",
                          "Actively recruiting", logo=False),
            linkedin_card(4000000003, "Senior Data Analyst", "Initech · Labs", "Porto, Portugal", "Easy Apply",
                          "$50/hr - $70/hr"))
        subject = '"staff nurse": Acme - Staff Nurse and more'
        found = email_alerts.read_message(mail(LINKEDIN, subject, html=html), ROLES)
        day, moment = posted(3)
        self.assertEqual(found, [
            {"ref": "4000000001", "id": "linkedin:4000000001", "site": "linkedin",
             "url": "https://www.linkedin.com/jobs/view/4000000001/", "listed_title": "Staff Nurse",
             "roles": ["Staff Nurse"], "searched_roles": ROLES, "company": "Acme", "place": "Lisbon, Portugal (Hybrid)",
             "date": day, "posted_at": moment,
             "logo": "https://media.licdn.com/dms/image/company-logo_100_100/4000000001?e=1&v=beta",
             "salary": {"min": 60000.0, "max": 80000.0, "currency": "EUR", "period": "YEAR"}},
            {"ref": "4000000002", "id": "linkedin:4000000002", "site": "linkedin",
             "url": "https://www.linkedin.com/jobs/view/4000000002/", "listed_title": "Reporting Specialist",
             "roles": ["Staff Nurse"], "searched_roles": ROLES, "company": "Globex Health",
             "place": "Portugal (Remote)", "date": day, "posted_at": moment, "logo": "", "salary": None},
            {"ref": "4000000003", "id": "linkedin:4000000003", "site": "linkedin",
             "url": "https://www.linkedin.com/jobs/view/4000000003/", "listed_title": "Senior Data Analyst",
             "roles": ["Data Analyst"], "searched_roles": ROLES, "company": "Initech",
             "place": "Labs · Porto, Portugal", "date": day, "posted_at": moment,
             "logo": "https://media.licdn.com/dms/image/company-logo_100_100/4000000003?e=1&v=beta",
             "salary": {"min": 50.0, "max": 70.0, "currency": "USD", "period": "HOUR"}}])

    def test_roles_come_from_the_title_or_else_from_what_the_alert_searches(self):
        card = linkedin_card(4000000001, "Reporting Specialist", "Acme", "Portugal (Remote)")
        for subject, roles in (('"data analyst": Acme - Reporting Specialist', ["Data Analyst"]),
                               ("“Data Analyst”: 3 new jobs", ["Data Analyst"]),
                               ("«staff nurse» in Portugal", ["Staff Nurse"]),
                               ("New staff nurse jobs for you", ["Staff Nurse"]),       # no quotes: the whole subject
                               ('"cook": 2 new jobs', []), (None, [])):
            found = email_alerts.read_message(mail(LINKEDIN, subject, html=linkedin_alert(card)), ROLES)
            self.assertEqual([c["roles"] for c in found], [roles], subject)

    def test_without_roles(self):
        card = linkedin_card(4000000001, "Staff Nurse", "Acme", "Portugal (Remote)")
        found = email_alerts.read_message(mail(LINKEDIN, '"staff nurse": 1 new job', html=linkedin_alert(card)), [])
        self.assertEqual([(c["id"], c["roles"], c["searched_roles"]) for c in found], [("linkedin:4000000001", [], [])])

    def test_a_card_without_company_and_place_is_left_out(self):
        link = "https://www.linkedin.com/comm/jobs/view/{}/"
        html = linkedin_alert(
            f'<tr><td><a href="{link.format(4000000001)}">Staff Nurse</a><p>Acme, Lisbon</p></td></tr>',
            f'<tr><td><a href="{link.format(4000000002)}">Staff Nurse</a><p>a</p><p>b</p><p>c</p><p>Acme · Porto</p>'
            "</td></tr>",
            f'<tr><td><a href="{link.format(4000000003)}"><img src="https://media.licdn.com/x"></a></td></tr>',
            linkedin_card(4000000004, "Staff Nurse", "Acme", "Porto, Portugal"))
        found = email_alerts.read_message(mail(LINKEDIN, "x", html=html), ROLES)
        self.assertEqual([c["id"] for c in found], ["linkedin:4000000004"])

    def test_what_comes_after_another_link_is_not_of_the_offer(self):
        html = linkedin_alert(
            '<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4000000001/">Staff Nurse</a>'
            '<a href="https://www.linkedin.com/comm/jobs/search?keywords=x">Apply with your profile</a>'
            "<p>Acme · Lisbon</p></td></tr>")
        self.assertEqual(email_alerts.read_message(mail(LINKEDIN, "x", html=html), ROLES), [])

    def test_only_logos_from_the_site_s_own_image_server(self):
        html = linkedin_alert(
            '<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4000000001/">'
            '<img src="https://static.licdn.com/ghost.png"><img src="https://images.example.com/logo.png"></a>'
            '<a href="https://www.linkedin.com/jobs/view/4000000001">Staff Nurse</a><p>Acme · Lisbon</p></td></tr>')
        found = email_alerts.read_message(mail(LINKEDIN, "x", html=html), ROLES)
        self.assertEqual([(c["id"], c["logo"]) for c in found], [("linkedin:4000000001", "")])

    def test_salary_lines(self):
        cases = {"£70,000/yr - £90,000/yr": {"min": 70000.0, "max": 90000.0, "currency": "GBP", "period": "YEAR"},
                 "USD 100K": {"min": 100000.0, "max": 100000.0, "currency": "USD", "period": ""},
                 "45 EUR/hour": {"min": 45.0, "max": 45.0, "currency": "EUR", "period": "HOUR"},
                 "CHF 95,000/yr": {"min": 95000.0, "max": 95000.0, "currency": "CHF", "period": "YEAR"},
                 "₹12,00,000/yr - ₹18,00,000/yr": {"min": 1200000.0, "max": 1800000.0, "currency": "INR",
                                                   "period": "YEAR"},
                 "SEK 45,000/month": {"min": 45000.0, "max": 45000.0, "currency": "SEK", "period": "MONTH"},
                 "2 connections work here": None, "Actively recruiting": None, "60K–80K": None}
        for line, salary in cases.items():
            card = linkedin_card(4000000001, "Staff Nurse", "Acme", "Lisbon, Portugal", "Easy Apply", line)
            found = email_alerts.read_message(mail(LINKEDIN, "x", html=linkedin_alert(card)), ROLES)
            self.assertEqual(found[0]["salary"], salary, line)

    def test_the_date_is_unknown_when_the_alert_does_not_say_since_when(self):
        card = linkedin_card(4000000001, "Staff Nurse", "Acme", "Lisbon, Portugal")
        found = email_alerts.read_message(mail(LINKEDIN, "x", html=linkedin_alert(card, since_hours_ago=None)), ROLES)
        self.assertEqual((found[0]["date"], found[0]["posted_at"]), ("", ""))

    def test_a_mail_with_only_text_has_no_offers(self):
        message = mail(LINKEDIN, "x", plain="https://www.linkedin.com/comm/jobs/view/4000000001")
        self.assertEqual(email_alerts.read_message(message, ROLES), [])


class WellfoundTest(MailCase):
    def test_the_text_version_is_read_and_promoted_entries_are_skipped(self):
        plain = wellfound_alert(
            wellfound_entry("Staff Nurse", "Acme", "11-50",
                            "€60–100k | Onsite or remote, Lisbon, Remote (Everywhere) | Equity",
                            "https://wellfound.com/jobs?job_listing_slug=3000001-staff-nurse&utm_medium=email",
                            tags="Care • Night shift"),
            ["Promoted"],
            wellfound_entry("Data Analyst", "Globex", "51-200", "$90k – $120k | Remote only, Portugal",
                            "https://wellfound.com/l/promoted-abc"),
            wellfound_entry("Payroll Clerk", "Initech GmbH", "1,001-5,000", "In office, Lisbon",
                            "https://wellfound.com/jobs/3000002-payroll-clerk"),
            wellfound_entry("Lead Data\nAnalyst", "Umbrella", "10,001+",
                            "CHF 90k – 120k | Hybrid, Porto,\nBerlin (Mitte, Kreuzberg) | Visa sponsorship",
                            "https://wellfound.com/company/umbrella/jobs/3000003-lead?x=1"),
            wellfound_entry("Staff Nurse", "Hooli", "5000+", "", "https://wellfound.com/jobs/3000004-staff-nurse"))
        html = ('<a href="https://email.wellfound.com/c/xyz">View</a>'
                '<a href="https://wellfound.com/jobs/999-not-read">x</a>')
        found = email_alerts.read_message(mail(WELLFOUND, "New jobs for you", html=html, plain=plain), ROLES)
        self.assertEqual(found, [
            {"ref": "3000001", "rest": "-staff-nurse", "id": "wellfound:3000001", "site": "wellfound",
             "url": "https://wellfound.com/jobs/3000001-staff-nurse", "listed_title": "Staff Nurse",
             "roles": ["Staff Nurse"],
             "alert": {"title": "Staff Nurse", "company": "Acme", "locations": ["Lisbon", "Remote (Everywhere)"],
                       "work_mode": "", "salary": {"min": 60000.0, "max": 100000.0, "currency": "EUR", "period": ""}}},
            {"ref": "3000002", "rest": "-payroll-clerk", "id": "wellfound:3000002", "site": "wellfound",
             "url": "https://wellfound.com/jobs/3000002-payroll-clerk", "listed_title": "Payroll Clerk", "roles": [],
             "alert": {"title": "Payroll Clerk", "company": "Initech GmbH", "locations": ["Lisbon"],
                       "work_mode": "onsite", "salary": None}},
            {"ref": "3000003", "rest": "-lead", "id": "wellfound:3000003", "site": "wellfound",
             "url": "https://wellfound.com/jobs/3000003-lead", "listed_title": "Lead Data Analyst",
             "roles": ["Data Analyst"],
             "alert": {"title": "Lead Data Analyst", "company": "Umbrella",
                       "locations": ["Porto", "Berlin (Mitte, Kreuzberg)"], "work_mode": "hybrid",
                       "salary": {"min": 90000.0, "max": 120000.0, "currency": "CHF", "period": ""}}},
            {"ref": "3000004", "rest": "-staff-nurse", "id": "wellfound:3000004", "site": "wellfound",
             "url": "https://wellfound.com/jobs/3000004-staff-nurse", "listed_title": "Staff Nurse",
             "roles": ["Staff Nurse"],
             "alert": {"title": "Staff Nurse", "company": "Hooli", "locations": [], "work_mode": "", "salary": None}}])

    def test_the_html_version_alone_is_not_read(self):
        html = '<a href="https://wellfound.com/jobs/3000001-staff-nurse">Staff Nurse</a>'
        self.assertEqual(email_alerts.read_message(mail(WELLFOUND, "New jobs", html=html), ROLES), [])

    def test_remote_only_with_countries(self):
        plain = wellfound_alert(wellfound_entry("Staff Nurse", "Acme", "11-50", "Remote only, Portugal, Ireland",
                                                "https://wellfound.com/jobs/3000001-staff-nurse"))
        found = email_alerts.read_message(mail(WELLFOUND, "New jobs", plain=plain), ROLES)
        self.assertEqual(found[0]["alert"], {"title": "Staff Nurse", "company": "Acme", "salary": None,
                                             "locations": ["Portugal", "Ireland"], "work_mode": "remote"})


class JoppyTest(MailCase):
    def test_wrapped_links_are_asked_where_they_lead_without_going_there(self):
        wrapped = urllib.parse.quote(joppy_offer(2, "globex") + "?x=1", safe="")
        inside = "https://app.joppy.me/login?token=t0k3n&redirect=" + wrapped
        html = ("<html><head><title>Joppy</title></head><body>"
                '<div><a href="https://joppy.me/"><img src="https://joppy.me/logo.png"></a></div>'
                f'<div><a href="{self.opener.wrap(joppy_offer(1))}">Staff Nurse</a><p>Acme · 60-80k € · Remote</p>'
                "</div>"
                f'<div><h2>Data Analyst</h2><a href="{self.opener.wrap(inside)}">Ver oferta</a></div>'
                f'<div><a href="https://app.joppy.me/offer/{uuid(3)}">Payroll Clerk</a></div>'
                f'<div><a href="{self.opener.wrap("https://joppy.me/blog/news")}">Read our blog</a><p>News</p></div>'
                '<p><a href="https://joppy.me/settings">Preferences</a></p></body></html>')
        found = email_alerts.read_message(mail(JOPPY, "3 new offers: Data Analyst and more", html=html), ROLES)
        self.assertEqual(found, [
            {"host": "joppy.me", "path": "companies/acme", "company": "acme", "ref": uuid(1), "id": f"joppy:{uuid(1)}",
             "site": "joppy", "url": joppy_offer(1), "listed_title": "Staff Nurse", "roles": ["Staff Nurse"],
             "searched_roles": ROLES},
            {"host": "joppy.me", "path": "companies/globex", "company": "globex", "ref": uuid(2),
             "id": f"joppy:{uuid(2)}", "site": "joppy", "url": joppy_offer(2, "globex"),
             "listed_title": "3 new offers: Data Analyst and more", "roles": [], "searched_roles": ROLES},
            {"host": "app.joppy.me", "path": "offer", "company": "", "ref": uuid(3), "id": f"joppy:{uuid(3)}",
             "site": "joppy", "url": f"https://app.joppy.me/offer/{uuid(3)}", "listed_title": "Payroll Clerk",
             "roles": [], "searched_roles": ROLES}])
        self.assertEqual([url for url, _, _ in self.opener.asked], list(self.opener.targets))
        _, headers, timeout = self.opener.asked[0]
        self.assertEqual((headers["User-agent"], timeout), (email_alerts.http.headers()["User-Agent"], 15))

    def test_a_link_is_asked_only_once(self):
        link = self.opener.wrap(joppy_offer(1))
        html = f'<a href="{link}"><img src="https://joppy.me/c/acme.png"></a><a href="{link}">Staff Nurse</a>'
        for _ in range(2):
            found = email_alerts.read_message(mail(JOPPY, "New offers", html=html), ROLES)
            self.assertEqual([(c["id"], c["listed_title"]) for c in found], [(f"joppy:{uuid(1)}", "Staff Nurse")])
        self.assertEqual(len(self.opener.asked), 1)

    def test_a_link_that_cannot_be_followed_is_not_an_offer(self):
        failing = [urllib.error.URLError("offline"), TimeoutError("timed out"), None, ValueError("odd address")]
        html = "".join(f'<a href="{self.opener.wrap(target)}">Staff Nurse</a>' for target in failing)
        with self.assertLogs(email_alerts.logger, level="WARNING") as logs:
            self.assertEqual(email_alerts.read_message(mail(JOPPY, "New offers", html=html), ROLES), [])
        self.assertEqual(len(logs.output), len(failing))
        self.assertFalse(any("links.joppy.me" in line for line in logs.output))

    def test_only_the_shortener_is_ever_asked(self):
        html = ('<a href="http://links.joppy.me/ls/click?upn=plain-http">A</a>'
                '<a href="https://links.joppy.me/other/path?u=1">B</a>'
                '<a href="https://example.com/ls/click?upn=1">C</a>'
                f'<a href="{joppy_offer(1)}">Staff Nurse</a>')
        found = email_alerts.read_message(mail(JOPPY, "New offers", html=html), ROLES)
        self.assertEqual([c["id"] for c in found], [f"joppy:{uuid(1)}"])
        self.assertEqual(self.opener.asked, [])

    def test_the_title_is_the_subject_when_the_link_is_a_button_or_an_image(self):
        for text in ("Ver oferta", "See offer", "View job", "I'm interested", "Apply now", "Me interesa"):
            html = f'<a href="{joppy_offer(1)}">{text}</a>'
            found = email_alerts.read_message(mail(JOPPY, "Acme wants to meet you", html=html), ROLES)
            self.assertEqual([c["listed_title"] for c in found], ["Acme wants to meet you"], text)
        html = f'<a href="{joppy_offer(1)}"><img src="https://joppy.me/c/acme.png"></a>'
        found = email_alerts.read_message(mail(JOPPY, "New offer: Staff Nurse", html=html), ROLES)
        self.assertEqual([(c["listed_title"], c["roles"]) for c in found], [("New offer: Staff Nurse", [])])

    def test_links_of_account_mails_are_never_followed(self):
        html = f'<a href="{self.opener.wrap(joppy_offer(1))}">Log in</a>'
        self.assertEqual(email_alerts.read_message(mail(JOPPY, "Log in to Joppy", html=html), ROLES), [])
        self.assertEqual(self.opener.asked, [])

    def test_offers_of_excluded_companies_are_left_out(self):
        self.configure(search={"excluded_companies": [{"name": "Globex", "reason": "an agency"}]})
        html = (f'<a href="{self.opener.wrap(joppy_offer(1, "globex-labs"))}">Staff Nurse</a>'
                f'<a href="{joppy_offer(2)}">Staff Nurse</a>')
        found = email_alerts.read_message(mail(JOPPY, "New offers", html=html), ROLES)
        self.assertEqual([c["id"] for c in found], [f"joppy:{uuid(2)}"])


class MailboxTest(MailCase):
    def alerts(self):
        linkedin = raw_mail(LINKEDIN, '"staff nurse": 2 new jobs', html=linkedin_alert(
            linkedin_card(4000000001, "Staff Nurse", "Acme", "Lisbon, Portugal"),
            linkedin_card(4000000002, "Reporting Specialist", "Globex", "Portugal (Remote)")))
        wellfound = raw_mail(WELLFOUND, "New jobs for you", plain=wellfound_alert(
            wellfound_entry("Data Analyst", "Initech", "11-50", "Remote only, Portugal",
                            "https://wellfound.com/jobs/3000001-data-analyst")))
        joppy = raw_mail(JOPPY, "2 new offers", html=f'<a href="{self.opener.wrap(joppy_offer(1))}">Staff Nurse</a>')
        return [linkedin, wellfound, joppy]

    def test_reads_the_inbox_and_the_spam_folder_without_touching_them(self):
        linkedin, wellfound, joppy = self.alerts()
        box = Mailbox({"INBOX": [linkedin, wellfound], '"[Gmail]/Spam"': [joppy]})
        candidates, sites = self.search(box)
        self.assertEqual([c["id"] for c in candidates],
                         ["linkedin:4000000001", "linkedin:4000000002", "wellfound:3000001", f"joppy:{uuid(1)}"])
        self.assertEqual(sites, {"linkedin": {"mails": 1, "offers": 2}, "wellfound": {"mails": 1, "offers": 1},
                                 "joppy": {"mails": 1, "offers": 1}})
        self.assertEqual(box.calls, [
            ("connect", "imap.gmail.com", 993, True, 30), ("login", ACCOUNT, PASSWORD), ("list",),
            ("select", "INBOX", True), ("uid", "SEARCH", *CRITERIA), ("uid", "FETCH", "1,2", "(BODY.PEEK[])"),
            ("select", '"[Gmail]/Spam"', True), ("uid", "SEARCH", *CRITERIA), ("uid", "FETCH", "1", "(BODY.PEEK[])"),
            ("logout",)])

    def test_mails_are_fetched_twenty_at_a_time(self):
        box = Mailbox({"INBOX": self.alerts()[:1] * 45})
        candidates, sites = self.search(box)
        fetches = [call[2] for call in box.calls if call[:2] == ("uid", "FETCH")]
        self.assertEqual([len(numbers.split(",")) for numbers in fetches], [20, 20, 5])
        self.assertEqual((len(candidates), sites), (2, {"linkedin": {"mails": 45, "offers": 90}}))

    def test_an_empty_mailbox(self):
        box = Mailbox(listing=[b'(\\HasNoChildren) "/" "INBOX"'])
        self.assertEqual(self.search(box, roles=[], since=timeutil.first_day()), ([], {}))
        self.assertEqual([call[0] for call in box.calls], ["connect", "login", "list", "select", "uid", "logout"])

    def test_a_folder_that_cannot_be_opened_is_skipped(self):
        linkedin, wellfound, _ = self.alerts()
        box = Mailbox({"INBOX": [linkedin], "Junk": [wellfound]}, listing=[b'(\\HasNoChildren \\Junk) "." Junk'],
                      closed=("INBOX",))
        candidates, sites = self.search(box)
        self.assertEqual(([c["id"] for c in candidates], list(sites)), (["wellfound:3000001"], ["wellfound"]))

    def test_the_name_of_another_folder_may_come_in_any_encoding(self):
        linkedin, wellfound, _ = self.alerts()
        for listing in ([b'(\\HasNoChildren) "/" "Entw\xfcrfe"', b'(\\Junk) "/" "Spam"'], [b'(\\Junk) "/" "Spam"', None]):
            candidates, sites = self.search(Mailbox({"INBOX": [linkedin], '"Spam"': [wellfound]}, listing=listing))
            self.assertEqual((len(candidates), sorted(sites)), (3, ["linkedin", "wellfound"]), listing)
        self.assertEqual(len(self.search(Mailbox({"INBOX": [linkedin]}, listing=[None]))[0]), 2)

    def test_the_server_and_the_port_come_from_the_settings(self):
        self.configure(sources={"email_alerts": {"host": "imap.example.org", "port": 1993}})
        box = Mailbox({"INBOX": self.alerts()[:1]})
        candidates, _ = self.search(box, password="any password, of any length")
        self.assertEqual(box.calls[:2], [("connect", "imap.example.org", 1993, True, 30),
                                         ("login", ACCOUNT, "any password, of any length")])
        self.assertEqual(len(candidates), 2)
        for odd in ("1993", 0, 70_000, True, None):
            self.configure(sources={"email_alerts": {"host": "imap.example.org", "port": odd}})
            box = Mailbox()
            self.search(box)
            self.assertEqual(box.calls[0], ("connect", "imap.example.org", 993, True, 30), odd)

    def test_mails_older_than_the_allowed_age_do_not_count(self):
        card = linkedin_card(4000000009, "Staff Nurse", "Acme", "Lisbon, Portugal")
        old = raw_mail(LINKEDIN, "x", html=linkedin_alert(card, since_hours_ago=26), hours_ago=25)
        recent = raw_mail(LINKEDIN, "x", html=linkedin_alert(card, since_hours_ago=None), hours_ago=23)
        self.assertEqual(self.search(Mailbox({"INBOX": [old]})), ([], {}))
        candidates, sites = self.search(Mailbox({"INBOX": [old, recent]}))
        self.assertEqual(([c["id"] for c in candidates], sites),
                         (["linkedin:4000000009"], {"linkedin": {"mails": 1, "offers": 1}}))

    def test_no_alert_is_lost_when_the_day_of_the_server_is_behind_the_user_s(self):
        freeze_time(self, NOW.astimezone(timezone(timedelta(hours=13))))        # in New Zealand it is already the 15th
        card = linkedin_card(4000000009, "Staff Nurse", "Acme", "Lisbon, Portugal")
        alerts = [raw_mail(LINKEDIN, "x", html=linkedin_alert(card), hours_ago=hours) for hours in (1, 12, 23, 25)]
        _, sites = self.search(Mailbox({"INBOX": alerts}), since=timeutil.first_day())
        self.assertEqual(sites["linkedin"]["mails"], 3)

    def test_mails_from_anyone_else_are_ignored(self):
        html = f'<a href="https://jobs.ashbyhq.com/acme/{uuid(7)}">Staff Nurse</a>'
        others = [raw_mail("Someone <someone@example.com>", "3 new jobs", html=html),
                  raw_mail("LinkedIn <messages-noreply@linkedin.com>", "A new message", html=html),
                  raw_mail(JOPPY, "Log in to Joppy", html=html), b"\xff\xfe not a mail", b""]
        self.assertEqual(self.search(Mailbox({"INBOX": others})), ([], {}))

    def test_only_mails_about_offers_count(self):
        promoted = wellfound_alert(wellfound_entry("Staff Nurse", "Acme", "11-50", "Remote",
                                                   "https://wellfound.com/l/x"))
        mails = [raw_mail(WELLFOUND, "Someone viewed your profile", plain="Hello"),
                 raw_mail(JOPPY, "What is new this month", html="<p>News</p>"),
                 raw_mail(WELLFOUND, "New jobs for you", plain=promoted),           # about offers, all of them ads
                 raw_mail(JOPPY, "Acme is hiring", html="<p>Take a look</p>"),
                 raw_mail(LINKEDIN, "Your alert has been created", html="<p>Done</p>")]
        candidates, sites = self.search(Mailbox({"INBOX": mails}))
        self.assertEqual(candidates, [])
        self.assertEqual(sites, {"wellfound": {"mails": 1, "offers": 0}, "joppy": {"mails": 1, "offers": 0},
                                 "linkedin": {"mails": 1, "offers": 0}})

    def test_an_offer_in_several_alerts_is_one_with_all_its_roles_and_its_latest_moment(self):
        card = linkedin_card(4000000001, "Reporting Specialist", "Acme", "Lisbon, Portugal")
        mails = [raw_mail(LINKEDIN, '"staff nurse": 1 new job', html=linkedin_alert(card, since_hours_ago=5)),
                 raw_mail(LINKEDIN, '"data analyst": 1 new job', html=linkedin_alert(card, since_hours_ago=2)),
                 raw_mail(LINKEDIN, '"staff nurse": 1 new job', html=linkedin_alert(card, since_hours_ago=None)),
                 raw_mail(LINKEDIN, '"cook": 1 new job', html=linkedin_alert(card, since_hours_ago=4))]
        candidates, sites = self.search(Mailbox({"INBOX": mails}))
        self.assertEqual(sites, {"linkedin": {"mails": 4, "offers": 4}})
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["roles"], ["Staff Nurse", "Data Analyst"])
        self.assertEqual((candidates[0]["date"], candidates[0]["posted_at"]), posted(2))

    def test_a_mail_that_cannot_be_read_does_not_stop_the_others(self):
        linkedin, wellfound, joppy = self.alerts()
        real = email_alerts.read_message

        def read(message, roles):
            if email_alerts._site(message) != "wellfound":
                raise RuntimeError("an odd mail")
            return real(message, roles)

        with mock.patch.object(email_alerts, "read_message", read), \
                self.assertLogs(email_alerts.logger, level="WARNING") as logs:
            candidates, sites = self.search(Mailbox({"INBOX": [linkedin, wellfound, joppy]}))
        self.assertEqual([c["id"] for c in candidates], ["wellfound:3000001"])
        # LinkedIn's address only sends alerts, so its mail counts; the one of Joppy is about offers by its subject
        self.assertEqual(sites, {"linkedin": {"mails": 1, "offers": 0}, "wellfound": {"mails": 1, "offers": 1},
                                 "joppy": {"mails": 1, "offers": 0}})
        self.assertEqual(len(logs.output), 2)

    def test_a_mail_whose_headers_cannot_be_read_is_skipped(self):
        """Anybody can send one to the mailbox: it must not hide the alerts that are fine."""
        linkedin, wellfound, _ = self.alerts()
        no_sender = raw_mail(None, "3 new jobs", html="<p>x</p>").replace(
            b"To:", b"From: group:; <jobalerts-noreply@linkedin.com>\r\nTo:", 1)
        far_away = raw_mail(WELLFOUND, "New jobs for you", plain="nothing", date=False).replace(
            b"Subject:", b"Date: Fri, 31 Dec 9999 23:59:59 -1200\r\nSubject:", 1)
        # Python 3.15 can read them, and the first one turns out to come from nobody: there is nothing to warn about
        with mock.patch.object(email_alerts.logger, "warning"):
            candidates, sites = self.search(Mailbox({"INBOX": [no_sender, linkedin, far_away, wellfound]}))
        self.assertEqual([c["id"] for c in candidates],
                         ["linkedin:4000000001", "linkedin:4000000002", "wellfound:3000001"])
        self.assertEqual(sites["linkedin"], {"mails": 1, "offers": 2})

    def test_a_mail_that_cannot_be_opened_is_skipped(self):
        linkedin, wellfound, _ = self.alerts()
        opened = email_alerts.open_message

        def open_message(raw):
            if raw == linkedin:
                raise IndexError("list index out of range")
            return opened(raw)

        with mock.patch.object(email_alerts, "open_message", open_message), \
                self.assertLogs(email_alerts.logger, level="WARNING") as logs:
            candidates, sites = self.search(Mailbox({"INBOX": [linkedin, wellfound]}))
        self.assertEqual([c["id"] for c in candidates], ["wellfound:3000001"])
        self.assertNotIn("linkedin", sites)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Skipped a mail that could not be opened (IndexError)", logs.output[0])

    def test_a_mail_with_an_endless_header_does_not_hide_the_others(self):
        linkedin, wellfound, _ = self.alerts()
        odd = [raw_mail(LINKEDIN, "3 new jobs", html="<p>x</p>").replace(b"Content-Type: ", b"Content-Type: " + kind, 1)
               for kind in (b"text/html; name*" + b"1" * 5_000 + b"=x; ", b"(" * 3_000)]
        with mock.patch.object(email_alerts.logger, "warning"):
            candidates, _ = self.search(Mailbox({"INBOX": [odd[0], linkedin, odd[1], wellfound]}))
        self.assertEqual([c["id"] for c in candidates],
                         ["linkedin:4000000001", "linkedin:4000000002", "wellfound:3000001"])

    def test_a_mail_that_cannot_even_be_opened_is_skipped(self):
        linkedin, wellfound, _ = self.alerts()
        odd = b"Content-Type: text/plain; x*0*\r\nFrom: jobs@wellfound.com\r\nSubject: New jobs\r\n\r\nHello"
        candidates, sites = self.search(Mailbox({"INBOX": [linkedin, odd, wellfound]}))
        self.assertEqual((len(candidates), sorted(sites)), (3, ["linkedin", "wellfound"]))

    def test_whatever_fails_reading_the_headers_of_a_mail_only_costs_that_mail(self):
        linkedin, wellfound, joppy = self.alerts()
        for part in ("_site", "_arrival"):
            real = getattr(email_alerts, part)

            def odd(message, real=real):
                if "wellfound" in str(message["From"]):
                    raise IndexError("a header that cannot be understood")
                return real(message)

            with mock.patch.object(email_alerts, part, odd), \
                    self.assertLogs(email_alerts.logger, level="WARNING") as logs:
                candidates, sites = self.search(Mailbox({"INBOX": [linkedin, wellfound, joppy]}))
            self.assertEqual(sorted(sites), ["joppy", "linkedin"], part)
            self.assertEqual(len(candidates), 3, part)
            self.assertEqual(len(logs.output), 1, part)

    def test_search_reports_how_many_mails_and_offers(self):
        with self.assertLogs(email_alerts.logger, level="INFO") as logs:
            self.search(Mailbox({"INBOX": self.alerts()[:2]}))
        self.assertEqual(logs.output, ["INFO:listlark.sources.email_alerts:Mail alerts: linkedin 1 mails with 2 "
                                       "offers, wellfound 1 mails with 1 offers"])


class MailboxErrorsTest(MailCase):
    def test_account_format(self):
        for account in ("", "no-at-sign", "a@b", "a b@example.com", "Alex <alex@example.com>", "alex@example.com\n",
                        "@example.com", "alex@.com"):
            box = Mailbox()
            self.assert_mail_error("mail_account_format", box, account=account)
            self.assertEqual(box.calls, [], account)

    def test_app_passwords_have_sixteen_letters_or_digits(self):
        for password in ("", "short", "abcd efgh ijkl mnop", "abcdefghijklmno", "abcdefghijklmnopq",
                         "abcdefghijklmno!"):
            box = Mailbox()
            self.assert_mail_error("mail_password_format", box, password=password)
            self.assertEqual(box.calls, [], password)
        for password in ("abcdefghijklmnop", "ABCDEFGH12345678"):
            self.assertEqual(self.search(Mailbox(), password=password), ([], {}))

    def test_the_sixteen_character_rule_is_only_for_gmail(self):
        for host, strict in (("imap.gmail.com", True), ("IMAP.Gmail.com", True), ("imap.googlemail.com", True),
                             ("gmail.com", True), ("imap.example.org", False), ("mail.example.com", False)):
            self.configure(sources={"email_alerts": {"host": host}})
            if strict:
                self.assert_mail_error("mail_password_format", Mailbox(), password="not sixteen")
            else:
                self.assertEqual(self.search(Mailbox(), password="not sixteen"), ([], {}), host)
            self.assert_mail_error("mail_password_format", Mailbox(), password="")

    def test_without_a_server_nothing_is_tried(self):
        self.configure(sources={"email_alerts": {"host": ""}})
        box = Mailbox()
        self.assert_mail_error("mail_unreachable", box)
        self.assertEqual(box.calls, [])

    def test_login_refused(self):
        box = Mailbox(login="rejected")
        self.assert_mail_error("mail_login_failed", box)
        self.assertEqual([call[0] for call in box.calls], ["connect", "login", "logout"])

    def test_a_password_that_cannot_be_sent_is_a_refused_login(self):
        """Only plain ASCII can be sent. Nothing of the password may end up in the error or in the log."""
        self.configure(sources={"email_alerts": {"host": "mail.example.org"}})
        for password in ("pässwörd-secret", "пароль", "pass\u2003word"):
            box = Mailbox()
            with self.assertNoLogs(email_alerts.logger, level="DEBUG"):
                with self.assertRaises(MailError) as raised:
                    self.search(box, password=password)
            e = raised.exception
            self.assertEqual((e.code, e.params), ("mail_login_failed", {}), password)
            self.assertIsNone(e.__cause__)
            self.assertTrue(e.__suppress_context__)
            self.assertEqual([call[0] for call in box.calls], ["connect", "login", "logout"])

    def test_the_provider_wants_a_login_in_the_browser_first(self):
        self.assert_mail_error("mail_web_login_required", Mailbox(login="web"))

    def test_connection_problems(self):
        for box in (Mailbox(on_connect=OSError("no route to host")), Mailbox(on_connect=TimeoutError("timed out")),
                    Mailbox(login="cut"), Mailbox(on_search=imaplib.IMAP4.error("SEARCH command error: BAD")),
                    Mailbox({"INBOX": [b"x"]}, on_fetch=imaplib.IMAP4.abort("socket error"))):
            with self.assertLogs(email_alerts.logger, level="DEBUG") as logs:
                self.assert_mail_error("mail_unreachable", box)
            self.assertFalse(any(PASSWORD in line or ACCOUNT in line for line in logs.output))
            self.assertEqual([record.levelname for record in logs.records], ["WARNING", "DEBUG"])

    def test_the_search_starts_a_day_before_the_date(self):
        box = Mailbox()
        self.search(box, since="2026-01-01")
        self.assertEqual(box.calls[4][:4], ("uid", "SEARCH", "SINCE", "31-Dec-2025"))
