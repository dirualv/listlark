"""The employers' replies read in the mail (listlark.replies), on invented mails and applications: which mails are
worth opening, what is read in them (their text, their calendar invitation and its time), what the AI is asked and
what is kept of its answer, whole readings with pretend mailboxes and a pretend engine, the providers of mail and
how a mailbox is logged in to, and the routes.

No mailbox is opened and no engine is asked: `mailbox.read` and the engine are replaced by ones that answer from
what each test gives them."""

import email
import email.policy
import email.utils
import imaplib
import json
import logging
import os
import re
import threading
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from unittest import mock

from listlark import config, jsonstore, paths, store
from listlark.ai import engine, language
from listlark.errors import AIError, MailError, ListlarkError
from listlark.replies import mailbox, mails, providers, question, runner
from listlark.server import api_v1, handler

from .support import DataDirCase, at_once

TODAY = date.today()            # what is kept is cleaned by the real date: the mails are dated around it
WHERE = {"account": "me@example.com", "password": "pass-word", "host": "imap.example.com", "port": 993}
ALERTS = dict(WHERE, mailbox="alerts", account="alerts@example.com")
OWN = dict(WHERE, mailbox="own")
ANSWER = {"application": "", "kind": "other", "step": "", "date": "", "time": "", "zone": "", "offset": "", "minutes": 0,
          "needs_answer": False, "summary": "", "evidence": ""}


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


def saved(*applications):
    """What the page keeps, in its own words: (id, company, role, state, day sent, [later steps (state, day)])."""
    out = []
    for ident, company, role, state, sent, *later in applications:
        history = [{"estado": "aplicado", "fecha": sent}] + [{"estado": s, "fecha": d} for s, d in (later[0] if later else [])]
        out.append({"id": ident, "empresa": company, "puesto": role, "estado": state, "fecha": sent, "historial": history})
    return json.dumps(out)


APPLICATIONS = saved(("a1", "Acme Spain S.L.", "Product Manager", "aplicado", day(-20)),
                     ("a2", "Beta GmbH", "Head of Product", "entrevista", day(-30), [("entrevista", day(-10))]),
                     ("a3", "Gamma", "Designer", "rechazado", day(-25)),
                     ("a4", "", "Without a company", "aplicado", day(-5)),
                     ("a5", "Delta", "Sent long ago", "aplicado", day(-300)),
                     ("a6", "Epsilon", "Saved for later", "guardado", ""))


def message(sender, subject, text="", sent=None, html=None, ics=None, ics_file=None, message_id=True):
    """A mail as the mailbox hands it over (parsed back from its bytes). `sent`: days before today (2 by default; it
    is sent at noon, local time), or a datetime."""
    m = EmailMessage()
    m["From"], m["Subject"] = sender, subject
    when = sent if isinstance(sent, datetime) else datetime.combine(TODAY - timedelta(days=2 if sent is None else sent),
                                                                    datetime.min.time())
    when = when.replace(hour=12)
    m["Date"] = email.utils.format_datetime(when if when.tzinfo else when.astimezone())
    if message_id:
        m["Message-ID"] = email.utils.make_msgid(domain="example.com")
    if html and not text:
        m.set_content(html, subtype="html")
    else:
        m.set_content(text or "(empty)")
        if html:
            m.add_alternative(html, subtype="html")
    if ics:
        if ics_file:
            m.add_attachment(ics.encode(), maintype="application", subtype="octet-stream", filename=ics_file)
        else:
            m.add_alternative(ics, subtype="calendar")
    return email.message_from_bytes(m.as_bytes(), policy=email.policy.default)


def calendar(*lines):
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", *lines, "END:VCALENDAR", ""])


def event(*lines):
    return calendar("BEGIN:VEVENT", *lines, "END:VEVENT")


def zone(name, *blocks):
    """The lines that describe a time zone in a calendar file. Each block: (its first moment, the offset before it, the
    offset from then on, its rule or another line)."""
    lines = ["BEGIN:VTIMEZONE", f"TZID:{name}"]
    for start, before, after, rule in blocks:
        kind = "DAYLIGHT" if int(after) > int(before) else "STANDARD"
        lines += [f"BEGIN:{kind}", f"DTSTART:{start}", f"TZOFFSETFROM:{before}", f"TZOFFSETTO:{after}", rule,
                  f"END:{kind}"]
    return "\r\n".join([*lines, "END:VTIMEZONE"])


def quiet(testcase):
    """What a reading reports is not what these tests look at, and failures are provoked on purpose."""
    for name in ("listlark.replies", "listlark.server.api_replies_v1"):
        logger = logging.getLogger(name)
        testcase.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.CRITICAL)


def local_zone(testcase, name):
    """The computer's own time zone is `name` until the end of the test."""
    if not hasattr(time, "tzset"):
        testcase.skipTest("this system cannot change its time zone in a test")
    patcher = mock.patch.dict(os.environ, {"TZ": name})
    patcher.start()
    time.tzset()

    def restore():
        patcher.stop()
        time.tzset()
    testcase.addCleanup(restore)


class Engine(engine.Engine):
    """An engine that answers with the first answer whose marker is in the question (ANSWER if none is), or fails
    with the first failure whose marker is."""
    kind = "claude_code"

    def __init__(self, answers=(), failures=None):
        super().__init__("opus")
        self.answers, self.failures, self.questions = list(answers), dict(failures or {}), []

    def capabilities(self):
        return engine.Capabilities(web_search=False, reads_pdf=False, billing=engine.SUBSCRIPTION)

    def ask(self, q):
        self.questions.append(q)
        for marker, failure in self.failures.items():
            if marker in q.message:
                raise failure
        data = next((dict(ANSWER, **found) for marker, found in self.answers if marker in q.message), dict(ANSWER))
        return engine.Answer(data=engine.checked(data, q, self.kind), model=self.model,
                             usage=engine.Usage(input_tokens=900, output_tokens=60, requests=1, reported=True))


def hand_over(messages, since, wanted, keep, opened):
    """What `mailbox.read` does with the mails of a mailbox: the headers of each one that has arrived since `since` to
    `wanted`, the whole of the ones it keeps to `keep`. A mail arrives the day it is sent, unless it has an `arrived`."""
    out = []
    for m in messages:
        if getattr(m, "arrived", m["Date"].datetime.date()) < since:
            continue
        sender, subject = str(m["From"] or ""), str(m["Subject"] or "")
        key = mails.key_of(m["Message-ID"], str(m["Date"] or ""), re.sub(r"\s+", " ", sender).strip(),
                           re.sub(r"\s+", " ", subject).strip())
        if wanted(sender, subject, key):
            opened.append(subject)
            found = keep(m)
            if found is not None:
                out.append(found)
    return out


class Mailbox:
    """A pretend mailbox that holds these mails, read as `mailbox.read` reads one: first the headers of each, then the
    whole of the ones `wanted` keeps."""

    def __init__(self, testcase, *messages):
        self.messages, self.since, self.opened = list(messages), [], []
        patcher = mock.patch("listlark.replies.mailbox.read", side_effect=self.read)
        patcher.start()
        testcase.addCleanup(patcher.stop)

    def read(self, where, since, wanted, keep):
        self.since.append(since)
        return hand_over(self.messages, since, wanted, keep, self.opened)


class Mailboxes:
    """Pretend mailboxes, by name ("alerts", "own"): the mails each one holds, or the MailError it fails with."""

    def __init__(self, testcase, **held):
        self.held, self.opened = held, []
        patcher = mock.patch("listlark.replies.mailbox.read", side_effect=self.read)
        patcher.start()
        testcase.addCleanup(patcher.stop)

    def read(self, where, since, wanted, keep):
        held = self.held[where["mailbox"]]
        if isinstance(held, Exception):
            raise held
        opened = []
        out = hand_over(held, since, wanted, keep, opened)
        self.opened += [(where["mailbox"], subject) for subject in opened]
        return out


class Server:
    """imaplib's IMAP4_SSL replaced by a server with these mails in its inbox and its spam folder (each one a message,
    or its bytes), which are read as real ones are, by `mailbox.read`. `uid_last`: it writes the UID of a mail after
    the mail, instead of before."""

    def __init__(self, testcase, inbox=(), spam=(), uid_last=False):
        self.folders = {name: [m if isinstance(m, bytes) else m.as_bytes() for m in held]
                        for name, held in (("INBOX", inbox), ("Spam", spam))}
        self.uid_last, self.folder = uid_last, None
        patcher = mock.patch("imaplib.IMAP4_SSL", return_value=self)
        patcher.start()
        testcase.addCleanup(patcher.stop)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def login(self, user, password):
        return "OK", [b""]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Junk) "/" "Spam"']

    def select(self, folder, readonly=False):
        self.folder = folder.strip('"')
        return "OK", [b"1"]

    def uid(self, command, *args):
        held = self.folders[self.folder]
        if command == "SEARCH":
            return "OK", [" ".join(str(n + 1) for n in range(len(held))).encode()]
        answer = []
        for n in args[0].split(","):
            content, name = held[int(n) - 1], b"BODY[]"
            if "HEADER" in args[1]:
                content, name = re.split(rb"\r?\n\r?\n", content)[0] + b"\r\n\r\n", b"BODY[HEADER.FIELDS (FROM)]"
            size = b"{%d}" % len(content)
            if self.uid_last:
                answer += [(b"%s (%s %s" % (n.encode(), name, size), content), b" UID %s)" % n.encode()]
            else:
                answer += [(b"%s (UID %s %s %s" % (n.encode(), n.encode(), name, size), content), b")"]
        return "OK", answer


# ---------- the mails, without a mailbox ----------

class Applications(unittest.TestCase):
    def test_only_the_applications_waiting_for_an_answer(self):
        found = mails.open_applications(APPLICATIONS, TODAY)
        self.assertEqual([a["id"] for a in found], ["a1", "a2"])
        self.assertEqual(found[0], {"id": "a1", "company": "Acme Spain S.L.", "role": "Product Manager",
                                    "status": "applied", "sent": day(-20), "last": day(-20)})
        self.assertEqual((found[1]["status"], found[1]["last"]), ("interview", day(-10)))

    def test_what_the_page_saved_may_be_anything(self):
        for text in (None, "", "not json", "{}", "[1, null, \"x\", {\"empresa\": \"No id\"}]"):
            self.assertEqual(mails.open_applications(text, TODAY), [], text)


class Candidates(unittest.TestCase):
    APPS = [{"id": "a1", "company": "Acme Spain S.L."}, {"id": "a2", "company": "ING"},
            {"id": "a3", "company": "Hello Fresh"}]

    def test_which_mails_are_worth_opening(self):
        for sender, subject, expected in (
                ("Acme Talent <talent@acme.com>", "Next steps", True),            # the first word of the company
                ("Recruiting <jobs@acmesolutions.com>", "Hello", False),          # another company
                ("Ashby <no-reply@ashbyhq.com>", "Thank you for applying", True),  # a recruiting system
                ("Someone <someone@example.com>", "Meeting tomorrow", False),      # "ing" inside a word
                ("Someone <someone@example.com>", "Your application at ING", True),
                ("Team <team@example.com>", "An update from HelloFresh", True),    # written together
                ("Team <team@example.com>", "Acme Spain: your interview", True),
                ("LinkedIn <jobalerts-noreply@linkedin.com>", "Acme Spain is hiring", False),
                ("LinkedIn <jobs-noreply@linkedin.com>", "Your application was sent to Acme Spain", False),
                ("LinkedIn <jobs-noreply@linkedin.com>", "Se ha enviado tu solicitud a Acme Spain", False),
                ("Me <me@example.com>", "Acme Spain: notes", False),               # the user, to themselves
                ("", "Acme Spain", False)):
            self.assertIs(mails.is_candidate(sender, subject, self.APPS, "ME@example.com"), expected, (sender, subject))

    def check(self, *cases):
        for company, sender, subject, expected in cases:
            self.assertIs(mails.is_candidate(sender, subject, [{"id": "a1", "company": company}]), expected,
                          (company, sender, subject))

    def test_a_private_mail_that_names_no_company_stays_out(self):
        self.check(("Globex Spain", "Globex Pensions <info@globex-pensions.com>", "Your pension", False),
                   ("News Acme", "Your clinic <results@news.example.com>", "Your results", False),
                   ("Mail Acme", "A friend <friend@mail.com>", "Dinner", False),        # a mail provider
                   ("Posteo", "A friend <friend@posteo.de>", "Dinner", False),          # the same, with that very name
                   ("Posteo", "Posteo Talent <talent@posteo.de>", "Next steps", True),
                   ("Orange", "A friend <friend@orange.fr>", "Dinner", False),
                   ("Orange", "Talent <talent@orange.com>", "Next steps", True),
                   ("Live Acme", "A friend <friend@live.nl>", "Dinner", False),
                   ("Reply", "No Reply <no-reply@example.com>", "Please do not reply", False),
                   ("Reply", "Talent <no-reply@reply.com>", "Next steps", True),
                   ("HP", "Your printer <info@hp-service.example.com>", "Your repair", False))

    def test_the_first_word_of_a_name_may_be_its_domain(self):
        self.check(("Abc Portugal", "Talent <talent@jobs.abc.pt>", "Next steps", True),
                   ("Ab Portugal", "Shop <shop@ab.pt>", "Your order", False),
                   ("Abc Portugal", "Shop <shop@abcdef.pt>", "Your order", False))

    def test_the_article_before_a_name_does_not_count(self):
        self.check(("The Acme Group", "Talent <talent@acme.com>", "Next steps", True),
                   ("The Acme-Globex Company", "Talent <talent@acme-globex.com>", "Next steps", True),
                   ("The Acme-Globex Company", "Talent <talent@example.com>", "Your application at Acme-Globex", True),
                   ("Die Brise", "Karriere <karriere@brise.de>", "Ihre Bewerbung", True),
                   ("Die Brise", "A friend <friend@example.com>", "Eine Brise Salz", False),      # any other word
                   ("El Yo", "News <news@yo.com>", "Hello", False),
                   ("The Company Ltd", "A friend <friend@example.com>", "The dinner", False))

    def test_letters_an_address_does_not_have(self):
        self.check(*[(company, f"Alex Example <alex@{domain}>", "Next steps", True) for company, domain in (
            ("Müller & Söhne GmbH", "mueller-soehne.de"), ("Müller & Söhne GmbH", "mullersohne.com"),
            ("Mu\u0308ller & So\u0308hne GmbH", "mueller-soehne.de"),       # each umlaut written as two characters
            ("Weiß Bau GmbH", "weiss-bau.de"), ("Øresand", "oresand.com"), ("Łódka", "lodka.pl"),
            ("Café Société", "cafesociete.fr"))])
        self.check(("Müller & Söhne GmbH", "Talent <talent@example.com>", "Bewerbung bei Mueller & Soehne", True))

    def test_a_name_in_a_script_without_spaces_may_be_part_of_a_longer_word(self):
        for company, subject in (("アクメ", "アクメ採用チームより"), ("艾克米", "艾克米公司面试通知"),
                                 ("แอคมี", "ร่วมงานกับแอคมีวันนี้")):
            self.check((company, "Talent <talent@example.com>", subject, True),
                       (company, "A friend <friend@example.com>", "今晚一起吃饭吗", False))

    def test_what_any_of_the_mailboxes_sends_is_not_a_reply(self):
        mine = {"alerts@example.com", "Me@Example.com"}
        for sender in ("Me <me@example.com>", "Alerts <ALERTS@example.com>"):
            self.assertIs(mails.is_candidate(sender, "Acme Spain: notes", self.APPS, mine), False, sender)
        self.assertIs(mails.is_candidate("Acme <talent@acme.com>", "Acme Spain: notes", self.APPS, mine), True)

    def test_the_text_of_a_recruiting_system_must_name_the_company(self):
        apps = [{"id": "a1", "company": "Acme Spain S.L."}, {"id": "a2", "company": "Beta GmbH"},
                {"id": "a3", "company": "Personio"}]        # which writes for the others from its own domain
        about_acme = mails.read(message("Talent <no-reply@m.personio.de>", "Your application",
                                        "Thank you for your interest in Acme Spain."))
        self.assertEqual([a["id"] for a in mails.named(about_acme, apps)], ["a1"])
        news = mails.read(message("Ashby <news@ashbyhq.com>", "New features", "Our product got better."))
        self.assertEqual(mails.named(news, apps), [])
        own_domain = mails.read(message("Acme Talent <talent@acme.com>", "Next steps", "Hello!"))
        self.assertEqual([a["id"] for a in mails.named(own_domain, apps)], ["a1"])


class Reading(unittest.TestCase):
    def test_the_text_of_a_mail(self):
        html = ("<html><head><style>p {color: red}</style><title>Hidden</title></head><body><p>Hello&nbsp;Ana,</p>"
                "<div>We would like to <b>invite you</b>\u200b to an interview.</div><script>x()</script></body></html>")
        mail = mails.read(message("Acme <talent@acme.com>", "Interview", html=html))
        self.assertEqual(mail.text, "Hello Ana,\n\nWe would like to invite you to an interview.")
        both = mails.read(message("Acme <talent@acme.com>", "Interview", "Plain\n> quoted\n>> more\nend",
                                  html="<p>Plain</p><p>end</p><p>Rich</p>"))
        self.assertEqual(both.text, "Plain\nend")                      # the text version, without what is quoted
        long = mails.read(message("Acme <talent@acme.com>", "Long", "word " * 5000))
        self.assertEqual(len(long.text), mails.MAX_TEXT)

    def test_the_html_is_read_too_when_the_text_version_leaves_out_what_it_says(self):
        def read(text, html):
            return mails.read(message("Acme <talent@acme.com>", "Interview", text, html=html)).text
        said = "Acme would like to invite you to an interview on 5 January."
        notice, footer = "Your e-mail program does not support HTML.", "This message is confidential. " * 400
        self.assertEqual(read(" ", f"<p>{said}</p>"), said)
        self.assertEqual(read(notice, f"<p>{said}</p>"), f"{notice}\n\n{said}")
        self.assertEqual(read("", f"<head><title>Hidden</title><body><p>{said}</p>"), said, "a head nobody closed")
        self.assertEqual(read(said, f"<p>{said}</p><a>Open in the browser</a>"), said, "the text says nearly all of it")
        self.assertEqual(read("See you on Monday.", f"<p>{footer}</p>")[:30], "See you on Monday.\n\nThis messa")
        mail = message("Acme <talent@acme.com>", "Interview", html=f"<p>{said}</p>")
        mail.add_attachment("Sent by Acme.", disposition="inline")       # a line some servers add at the end
        self.assertEqual(mails.read(mail).text, f"Sent by Acme.\n\n{said}")

    def test_who_sent_it_and_when(self):
        sent = datetime(2026, 3, 10, 9, 30, tzinfo=timezone(timedelta(hours=1)))
        mail = mails.read(message("Acme  Talent\t<Talent@Acme.com>", "Next   steps", "Hi", sent=sent))
        self.assertEqual((mail.sender, mail.address, mail.subject), ("Acme Talent <Talent@Acme.com>", "talent@acme.com",
                                                                     "Next steps"))
        self.assertEqual(mail.sent, sent.replace(hour=12))
        future = message("Acme <talent@acme.com>", "Later", "Hi", sent=datetime(2100, 1, 1, tzinfo=timezone.utc))
        now = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
        self.assertEqual(mails.read(future, now=now).sent, now)     # a mail cannot be sent after it arrives

    def test_a_date_that_gives_no_zone_is_utc(self):
        local_zone(self, "America/New_York")
        for zone in ("+0000", "-0000", ""):         # "-0000" is how many programs write it
            mail = email.message_from_string(f"Date: Tue, 22 Dec 2026 23:30:00 {zone}\n\nHi", policy=email.policy.default)
            sent = mails.sent_at(mail, now=datetime(2026, 12, 24, tzinfo=timezone.utc))
            self.assertEqual(sent.strftime("%Y-%m-%d %H:%M"), "2026-12-22 18:30", zone)

    def test_a_mail_has_the_same_key_wherever_it_is(self):
        one = message("Acme <talent@acme.com>", "Interview", "Hi")
        self.assertEqual(mails.read(one).key, mails.read(one).key)
        self.assertNotEqual(mails.read(one).key, mails.read(message("Acme <talent@acme.com>", "Interview", "Hi")).key)
        bare = message("Acme <talent@acme.com>", "Interview", "Hi", message_id=False)
        self.assertEqual(mails.read(bare).key, mails.key_of("", str(bare["Date"]), "Acme <talent@acme.com>", "Interview"))


def invited(text):
    """What a calendar file sets: its event, or None (also when the file takes it away)."""
    found, cancelled = mails.event_of(text)
    return None if cancelled else found


class Invitations(unittest.TestCase):
    def setUp(self):
        local_zone(self, "Europe/Berlin")

    def test_an_invitation_in_a_zone_of_windows(self):
        found = invited(event("DTSTART;TZID=W. Europe Standard Time:20270105T100000",
                                      "DTEND;TZID=W. Europe Standard Time:20270105T104500",
                                      "SUMMARY:Interview\\, Beta"))
        self.assertEqual(found, {"at": "2027-01-05T10:00", "minutes": 45, "title": "Interview, Beta"})

    def test_an_invitation_in_utc_with_a_length(self):
        self.assertEqual(invited(event("DTSTART:20270105T090000Z", "DURATION:PT30M", "SUMMARY:Call")),
                         {"at": "2027-01-05T10:00", "minutes": 30, "title": "Call"})
        self.assertEqual(invited(event("DTSTART;TZID=America/New_York:20270105T100000",
                                               "DTEND;TZID=America/New_York:20270105T110000"))["at"], "2027-01-05T16:00")

    def starts(self, described, name, *moments):
        """When an event at each of these moments of the zone `name` starts here, by a file that describes these zones."""
        return [invited(calendar(described, "BEGIN:VEVENT", f"DTSTART;TZID={name}:{moment}", "END:VEVENT"))["at"]
                for moment in moments]

    def test_a_zone_the_calendar_file_describes(self):
        yearly = "RRULE:FREQ=YEARLY;INTERVAL=1;BYDAY={};BYMONTH={}".format
        israel = zone("Israel Standard Time", ("16010101T020000", "+0300", "+0200", yearly("-1SU", 10)),
                      ("16010101T020000", "+0200", "+0300", yearly("4FR", 3)))
        self.assertEqual(self.starts(israel, "Israel Standard Time", "20270105T140000", "20270705T140000",
                                     "20270327T140000"),        # its summer time starts a day before the one here
                         ["2027-01-05T13:00", "2027-07-05T13:00", "2027-03-27T12:00"])
        sydney = zone("AUS Eastern Standard Time", ("16010101T030000", "+1100", "+1000", yearly("1SU", 4)),
                      ("16010101T020000", "+1000", "+1100", yearly("1SU", 10)))
        self.assertEqual(self.starts(sydney, "AUS Eastern Standard Time", "20270105T140000", "20270705T140000"),
                         ["2027-01-05T04:00", "2027-07-05T06:00"])
        both = f"{israel}\r\n{sydney}"
        self.assertEqual([self.starts(both, name, "20270105T140000") for name in (
            "Israel Standard Time", "AUS Eastern Standard Time")], [["2027-01-05T13:00"], ["2027-01-05T04:00"]])
        custom = zone("Customized Time Zone", ("16010101T000000", "-0500", "-0500", "TZNAME:Mine"))
        self.assertEqual(self.starts(custom, "Customized Time Zone", "20270105T140000"), ["2027-01-05T20:00"])

    def test_a_zone_both_the_file_and_this_computer_know(self):
        for name, expected in (("CST", "2027-01-05T07:00"),              # it means several things: the file says which
                               ("Europe/Lisbon", "2027-01-05T15:00")):   # and this one: the computer is surer
            described = zone(name, ("16010101T000000", "+0800", "+0800", "TZNAME:Eight"))
            self.assertEqual(self.starts(described, name, "20270105T140000"), [expected])

    def test_the_ways_to_say_the_last_sunday_of_a_month(self):
        for last_sunday in ("BYDAY=-1SU", "BYDAY=SU;BYSETPOS=-1", "BYDAY=SU;BYMONTHDAY=25,26,27,28,29,30,31"):
            office = zone("Head office",
                          ("19700329T010000", "+0000", "+0100", f"RRULE:FREQ=YEARLY;BYMONTH=3;{last_sunday}"),
                          ("19701025T020000", "+0100", "+0000", f"RRULE:FREQ=YEARLY;BYMONTH=10;{last_sunday}"))
            self.assertEqual(self.starts(office, "Head office", "20270310T100000", "20270401T100000", "20271010T100000"),
                             ["2027-03-10T11:00", "2027-04-01T11:00", "2027-10-10T11:00"], last_sunday)

    def test_a_zone_whose_changes_have_changed(self):
        rules = zone("Head office", ("19670430T020000", "-0500", "-0400",
                                     "RRULE:FREQ=YEARLY;UNTIL=20060402T070000Z;BYMONTH=4;BYDAY=1SU"),
                     ("20070311T020000", "-0500", "-0400", "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU"),
                     ("19671029T020000", "-0400", "-0500",
                      "RRULE:FREQ=YEARLY;UNTIL=20061029T060000Z;BYMONTH=10;BYDAY=-1SU"),
                     ("20071104T020000", "-0400", "-0500",
                      "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=SU;BYMONTHDAY=1,2,3,4,5,6,7"))
        self.assertEqual(self.starts(rules, "Head office", "20270320T100000", "20271102T100000", "20061030T100000",
                                     "20060705T100000", "20060320T100000"),
                         ["2027-03-20T15:00", "2027-11-02T15:00", "2006-10-30T16:00", "2006-07-05T16:00",
                          "2006-03-20T16:00"])
        dates = zone("Head office", ("20270328T020000", "+0000", "+0100", "RDATE:20280326T020000,20290325T020000"),
                     ("20271031T020000", "+0100", "+0000", "RDATE:20281029T020000"))
        self.assertEqual(self.starts(dates, "Head office", "20270105T100000", "20270705T100000", "20280105T100000",
                                     "20280705T100000"),
                         ["2027-01-05T11:00", "2027-07-05T11:00", "2028-01-05T11:00", "2028-07-05T11:00"])

    def test_a_zone_with_a_colon_in_its_name(self):
        described = zone("(UTC+02:00) Helsinki\\, Kyiv", ("16010101T000000", "+0200", "+0200", "TZNAME:Two"))
        for name in ('"(UTC+02:00) Helsinki, Kyiv"', "(UTC+02:00) Helsinki, Kyiv"):
            lines = [described, "BEGIN:VEVENT", f"DTSTART;TZID={name}:20270105T140000",
                     f"DTEND;TZID={name}:20270105T143000", 'SUMMARY;ALTREP="https://example.com/1":Interview', "END:VEVENT"]
            expected = {"at": "2027-01-05T13:00", "minutes": 30, "title": "Interview"}
            self.assertEqual(mails.event_of(calendar(*lines)), (expected, False))
            self.assertEqual(mails.event_of(calendar("METHOD:CANCEL", *lines)), (expected, True))

    def test_without_its_zone_a_calendar_file_only_fixes_the_day(self):
        odd = zone("Mine", ("20260101T020000", "+0200", "+0200", "RRULE:FREQ=YEARLY;INTERVAL=2;BYMONTH=1;BYDAY=1SU"))
        for name, described in (("Mars/Olympus", ""), ("Mine", ""), ("Mine", odd), ("Mine", zone("Mine"))):
            found = invited(calendar(described, "BEGIN:VEVENT", f"DTSTART;TZID={name}:20270105T140000",
                                     f"DTEND;TZID={name}:20270105T143000", "SUMMARY:Interview", "END:VEVENT"))
            self.assertEqual(found, {"at": "2027-01-05", "minutes": None, "title": "Interview"}, (name, described))

    def test_where_python_knows_no_zones(self):         # it finds none on Windows
        new_york = zone("America/New_York",
                        ("20070311T020000", "-0500", "-0400", "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU"),
                        ("20071104T020000", "-0400", "-0500", "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU"))
        with mock.patch("listlark.replies.mails.ZoneInfo", side_effect=mails.ZoneInfoNotFoundError):
            self.assertEqual(self.starts(new_york, "America/New_York", "20270105T100000"), ["2027-01-05T16:00"])
            self.assertEqual(self.starts("", "America/New_York", "20270105T100000"), ["2027-01-05"])
            self.assertEqual(mails.local_moment("2027-01-05", "10:00", "America/New_York"), "2027-01-05")
            self.assertEqual(mails.local_moment("2027-01-05", "10:00", "-05:00"), "2027-01-05T16:00")
            self.assertEqual(mails.local_moment("2027-01-05", "10:00", "America/New_York", "-05:00"), "2027-01-05T16:00")
            self.assertEqual(mails.local_moment("2027-01-05", "10:00", "EST"), "2027-01-05T16:00")
        self.assertEqual(mails.local_moment("2027-01-05", "10:00", "America/New_York", "+09:00"), "2027-01-05T16:00",
                         "a name that is known wins")

    def test_a_whole_day_and_a_folded_title(self):
        self.assertEqual(invited(event("DTSTART;VALUE=DATE:20270105", "DTEND;VALUE=DATE:20270106",
                                               "SUMMARY:Case study\r\n  with the team")),
                         {"at": "2027-01-05", "minutes": None, "title": "Case study with the team"})

    def test_the_alarm_of_an_event_is_not_the_event(self):
        alarm = ("BEGIN:VALARM", "ACTION:EMAIL", "TRIGGER:-PT15M", "DURATION:PT5M", "SUMMARY:Reminder", "END:VALARM")
        for lines in ((*alarm, "DURATION:PT45M", "SUMMARY:Interview"), ("DURATION:PT45M", "SUMMARY:Interview", *alarm)):
            self.assertEqual(invited(event("DTSTART:20270105T090000Z", *lines)),
                             {"at": "2027-01-05T10:00", "minutes": 45, "title": "Interview"})

    def test_what_is_not_an_invitation(self):
        for text in (calendar("METHOD:CANCEL", "BEGIN:VEVENT", "DTSTART:20270105T090000Z", "END:VEVENT"),
                     event("DTSTART:20270105T090000Z", "STATUS:CANCELLED"), event("SUMMARY:No day"),
                     event("DTSTART:tomorrow"), event("DTSTART:20270231T100000"), "", "nonsense"):
            self.assertIsNone(invited(text), text)

    def test_the_event_a_calendar_file_takes_away(self):
        for text in (calendar("METHOD:CANCEL", "BEGIN:VEVENT", "DTSTART:20270105T090000Z", "DURATION:PT50M",
                              "SUMMARY:Interview", "END:VEVENT"),
                     event("DTSTART:20270105T090000Z", "DURATION:PT50M", "SUMMARY:Interview", "STATUS:CANCELLED")):
            self.assertEqual(mails.event_of(text), ({"at": "2027-01-05T10:00", "minutes": 50, "title": "Interview"}, True))
        self.assertEqual(mails.event_of(event("DTSTART:20270105T090000Z", "STATUS:CONFIRMED"))[1], False)
        self.assertEqual(mails.event_of(calendar("METHOD:CANCEL")), (None, False))
        self.assertEqual(mails.event_of("nonsense"), (None, False))

    def test_a_length_that_cannot_be_one_is_left_out(self):
        self.assertIsNone(invited(event("DTSTART:20270105T090000Z", "DTEND:20270105T080000Z"))["minutes"])
        self.assertIsNone(invited(event("DTSTART:20270105T090000Z", "DURATION:P2D"))["minutes"])

    def test_the_invitation_of_a_mail(self):
        ics = event("DTSTART:20270105T093000", "DTEND:20270105T101500", "SUMMARY:Interview")
        for mail in (message("Acme <talent@acme.com>", "Invitation", "See you", ics=ics),
                     message("Acme <talent@acme.com>", "Invitation", "See you", ics=ics, ics_file="invite.ics")):
            self.assertEqual(mails.read(mail).invite, {"at": "2027-01-05T09:30", "minutes": 45, "title": "Interview"})
        plain = mails.read(message("Acme <talent@acme.com>", "No invitation", "See you"))
        self.assertEqual((plain.invite, plain.called_off), (None, None))

    def test_the_cancellation_of_a_mail(self):
        ics = calendar("METHOD:CANCEL", "BEGIN:VEVENT", "DTSTART:20270105T093000", "DTEND:20270105T101500",
                       "SUMMARY:Interview", "END:VEVENT")
        for mail in (message("Acme <talent@acme.com>", "Canceled: Interview", ics=ics),
                     message("Acme <talent@acme.com>", "Canceled: Interview", ics=ics, ics_file="invite.ics")):
            found = mails.read(mail)
            self.assertEqual((found.invite, found.called_off),
                             (None, {"at": "2027-01-05T09:30", "minutes": 45, "title": "Interview"}))

    def test_a_day_and_a_time_said_in_a_zone(self):
        for args, expected in ((("2027-01-05", "10:00", "America/New_York"), "2027-01-05T16:00"),
                               (("2027-01-05", "9.30", "CET"), "2027-01-05T09:30"),
                               (("2027-07-05", "10:00", "CET"), "2027-07-05T10:00"),        # as people write it in July
                               (("2027-07-05", "10:00", "EST"), "2027-07-05T16:00"),
                               (("2027-07-05", "10:00", "GMT"), "2027-07-05T12:00"),
                               (("2027-07-05", "10:00", "UTC+2"), "2027-07-05T10:00"),
                               (("2027-01-05", "10:00", "+05:30"), "2027-01-05T05:30"),
                               (("2027-01-05", "23:30", "PST"), "2027-01-06T08:30"),
                               (("2027-01-05", "9h20", "Mars/Olympus"), "2027-01-05"),     # unknown: only the day
                               (("2027-01-05", "9h20", ""), "2027-01-05T09:20"),
                               (("2027-01-05", "", "PST"), "2027-01-05"),
                               (("2027-01-05", "25:00", ""), "2027-01-05"),
                               (("5 January", "10:00", ""), ""), (("", "", ""), "")):
            self.assertEqual(mails.local_moment(*args), expected, args)


# ---------- the question and what is kept of its answer ----------

class Questions(unittest.TestCase):
    APPS = mails.open_applications(APPLICATIONS, TODAY)
    SENT = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)

    def mail(self, invite=None, called_off=None):
        return mails.Mail(key="k1", sent=self.SENT, sender="Acme Talent <talent@acme.com>", address="talent@acme.com",
                          subject="Next steps", text="We would like to invite you.", invite=invite,
                          called_off=called_off)

    def found(self, answer, invite=None, called_off=None):
        numbers = {"1": self.APPS[0], "2": self.APPS[1]}
        return question.found_in(dict(ANSWER, **answer), self.mail(invite, called_off), numbers, "es",
                                 mails.local_moment)

    def test_what_the_ai_is_asked(self):
        q, numbers = question.ask_about(self.mail({"at": "2027-01-05T09:30", "minutes": 45, "title": "Interview"}),
                                        self.APPS, "de")
        self.assertEqual(numbers, {"1": self.APPS[0], "2": self.APPS[1]})
        self.assertEqual((q.name, q.schema, q.cache, q.search), ("reply", question.SCHEMA, True, False))
        self.assertIn(f"1. Acme Spain S.L. — Product Manager (sent on {day(-20)})", q.message)
        self.assertIn(f"2. Beta GmbH — Head of Product (sent on {day(-30)}, interviewing)", q.message)
        self.assertIn("Calendar invitation in the e-mail: 2027-01-05 at 09:30 (the person's own time), 45 minutes — "
                      "Interview", q.message)
        self.assertIn("Sent: 2026-12-18", q.message)
        self.assertIn("We would like to invite you.", q.message)
        self.assertIn("German", q.message)
        plain, _ = question.ask_about(self.mail(), self.APPS, "es")
        self.assertNotIn("Calendar invitation", plain.message)
        self.assertNotIn("calendar file cancels", plain.message)
        off, _ = question.ask_about(self.mail(called_off={"at": "2027-01-05T09:30", "minutes": None, "title": ""}),
                                    self.APPS, "es")
        self.assertIn("The e-mail's calendar file cancels: 2027-01-05 at 09:30 (the person's own time)\n", off.message)

    def test_an_invitation_with_its_day_and_time(self):
        found = self.found({"application": "1", "kind": "interview", "step": "call", "date": "2027-01-05",
                            "time": "10h30", "minutes": 45, "needs_answer": True, "summary": "A first call",
                            "evidence": "invite you"})
        self.assertEqual({k: found[k] for k in ("id", "application", "kind", "step", "at", "minutes", "was",
                                                 "needs_answer", "mail_day", "mail_at", "company", "role", "language",
                                                 "summary")},
                         {"id": "k1", "application": "a1", "kind": "interview", "step": "call", "at": "2027-01-05T10:30",
                          "minutes": 45, "was": "", "needs_answer": False, "mail_day": "2026-12-18",
                          "mail_at": "2026-12-18T12:00:00+00:00", "company": "Acme Spain S.L.",
                          "role": "Product Manager", "language": "es", "summary": "A first call"})

    def test_without_a_day_who_has_to_move(self):
        for said in (True, False):
            found = self.found({"application": "1", "kind": "interview", "needs_answer": said})
            self.assertEqual((found["kind"], found["at"], found["needs_answer"]), ("interview", "", said))

    def test_a_cancellation(self):
        for said in (True, False):
            found = self.found({"application": "2", "kind": "cancellation", "step": "call", "date": "2026-12-22",
                                "time": "09:30", "minutes": 50, "needs_answer": said,
                                "summary": "Beta cancels the call and will send a new invitation"})
            self.assertEqual({k: found[k] for k in ("application", "kind", "step", "at", "minutes", "was",
                                                     "needs_answer")},
                             {"application": "a2", "kind": "cancellation", "step": "call", "at": "", "minutes": None,
                              "was": "2026-12-22T09:30", "needs_answer": said})
        self.assertEqual(self.found({"application": "2", "kind": "cancellation"})["was"], "")

    def test_a_calendar_file_that_takes_the_event_away_wins(self):
        off = {"at": "2026-12-22T09:30", "minutes": 50, "title": "Interview"}
        # taken for an invitation, with the day of the event it takes away or with none
        for said in ({}, {"date": "2026-12-22"}, {"date": "2026-12-22", "time": "09:30"}):
            found = self.found(dict(said, application="2", kind="interview", step="call"), called_off=off)
            self.assertEqual((found["kind"], found["at"], found["was"]), ("cancellation", "", "2026-12-22T09:30"), said)
        # the same when the calendar only says the day of that event
        found = self.found({"application": "2", "kind": "interview", "date": "2026-12-22", "time": "09:30"},
                           called_off=dict(off, at="2026-12-22"))
        self.assertEqual((found["kind"], found["at"], found["was"]), ("cancellation", "", "2026-12-22"))
        # the day it was set for is the one of the calendar, whatever was read in the text
        found = self.found({"application": "2", "kind": "cancellation", "date": "2026-12-23"}, called_off=off)
        self.assertEqual((found["kind"], found["was"]), ("cancellation", "2026-12-22T09:30"))
        # moved: the old day is taken away, and the text sets the new one
        found = self.found({"application": "2", "kind": "interview", "date": "2027-01-07", "time": "10:00"},
                           called_off=off)
        self.assertEqual((found["kind"], found["at"], found["was"]), ("interview", "2027-01-07T10:00", ""))

    def test_a_day_without_a_time_keeps_no_length(self):
        found = self.found({"application": "1.", "kind": "interview", "date": "2027-01-05", "minutes": 45})
        self.assertEqual((found["at"], found["minutes"], found["step"]), ("2027-01-05", None, "interview"))

    def test_a_day_long_before_the_mail_is_not_the_day_of_the_interview(self):
        self.assertEqual(self.found({"application": "1", "kind": "interview", "date": "2026-11-30",
                                     "time": "10:00"})["at"], "")
        self.assertEqual(self.found({"application": "1", "kind": "interview", "date": "2026-12-01",
                                     "time": "10:00"})["at"], "2026-12-01T10:00")
        self.assertEqual(self.found({"application": "1", "kind": "interview", "date": "next Tuesday"})["at"], "")

    def test_the_calendar_invitation_wins(self):
        found = self.found({"application": "2", "kind": "interview", "date": "2027-01-07", "time": "16:00",
                            "minutes": 20}, invite={"at": "2027-01-05T09:30", "minutes": 45, "title": "Interview"})
        self.assertEqual((found["application"], found["at"], found["minutes"]), ("a2", "2027-01-05T09:30", 45))

    def test_the_text_may_give_the_hour_a_calendar_file_does_not_fix(self):
        local_zone(self, "Europe/Berlin")
        only_the_day = {"at": "2027-01-05", "minutes": None, "title": "Interview"}
        for day_said, hour, zone_said, expected in (
                ("2027-01-05", "10:00", "EST", ("2027-01-05T16:00", 45)),
                ("2027-01-05", "17:00", "PST", ("2027-01-06T02:00", 45)),       # already the next day here
                ("2027-01-05", "10:00", "", ("2027-01-05", None)),              # in which zone?
                ("2027-01-05", "", "EST", ("2027-01-05", None)),
                ("2027-01-04", "17:00", "PST", ("2027-01-05", None))):          # another day there
            found = self.found({"application": "1", "kind": "interview", "date": day_said, "time": hour,
                                "zone": zone_said, "minutes": 45}, invite=only_the_day)
            self.assertEqual((found["at"], found["minutes"]), expected, (day_said, hour, zone_said))

    def test_a_rejection(self):
        found = self.found({"application": "2", "kind": "rejection", "date": "2027-01-05", "time": "10:00",
                            "summary": "Beta chose another candidate"})
        self.assertEqual((found["kind"], found["step"], found["at"], found["minutes"]), ("rejection", "", "", None))
        self.assertEqual((found["was"], found["needs_answer"]), ("", False))

    def test_what_is_not_kept(self):
        self.assertIsNone(self.found({"application": "1", "kind": "other"}))
        self.assertIsNone(self.found({"application": "", "kind": "rejection"}))
        self.assertIsNone(self.found({"application": "7", "kind": "interview"}))
        with self.assertRaises(AIError) as raised:
            question.found_in({"application": "1"}, self.mail(), {"1": self.APPS[0]}, "es", mails.local_moment)
        self.assertEqual(raised.exception.code, "ai_bad_answer")


# ---------- readings ----------

class RepliesCase(DataDirCase):
    def setUp(self):
        super().setUp()
        store.put(runner.APPLICATIONS, APPLICATIONS)
        quiet(self)
        self.addCleanup(self.reset)
        self.reset()

    @staticmethod
    def reset():
        runner.status.update(state="idle", done=0, total=0, failures=0, error=None, reason=None, started_at=None)
        runner._running = False

    def state(self):
        return jsonstore.read(paths.state_file(paths.REPLIES), {})


INTERVIEW = ("invite you to a first interview", {"application": "1", "kind": "interview", "step": "interview",
                                                 "date": day(5), "time": "10:00", "minutes": 45,
                                                 "summary": "Acme invites you to a first interview",
                                                 "evidence": "invite you to a first interview"})
REJECTION = ("Unfortunately", {"application": "1", "kind": "rejection", "summary": "Beta will not go on",
                               "evidence": "Unfortunately"})
CANCELLATION = ("have to call off", {"application": "1", "kind": "cancellation", "step": "interview", "date": day(5),
                                   "time": "10:00", "summary": "Acme cancels the interview and will send a new date",
                                   "evidence": "have to call off"})


def acme_invites(sent=2):
    return message("Acme Talent <talent@acme.com>", "Next steps",
                   f"Hi! We would like to invite you to a first interview on {day(5)} at 10:00.", sent=sent)


def acme_cancels(sent=1):
    return message("Acme Talent <talent@acme.com>", "Re: Next steps",
                   "We have to call off the interview of Thursday. We will write again with another day.", sent=sent)


def beta_says_no(sent=1):
    return message("Beta via Ashby <no-reply@ashbyhq.com>", "Your application",
                   "Thank you for applying to Beta. Unfortunately we will not move forward.", sent=sent)


class Readings(RepliesCase):
    def setUp(self):
        super().setUp()
        self.configure(replies={"enabled": True})

    def test_a_reading_finds_an_invitation_and_a_rejection(self):
        inbox = Mailbox(self, acme_invites(), beta_says_no(),
                        message("A friend <friend@example.com>", "Dinner on Friday?", "See you!"),
                        message("LinkedIn <jobs-noreply@linkedin.com>", "Your application was sent to Acme Spain", "."),
                        message("Ashby <news@ashbyhq.com>", "What is new in Ashby", "Our new features."))
        e = Engine([INTERVIEW, REJECTION])
        self.assertEqual(runner.read_once(e, WHERE, TODAY), 2)
        self.assertEqual(inbox.since, [TODAY - timedelta(days=30)])            # the oldest open application
        self.assertEqual(sorted(inbox.opened), ["Next steps", "What is new in Ashby", "Your application"])
        self.assertEqual(len(e.questions), 2)               # Ashby's news names no company: nobody is asked about it
        state = self.state()
        found = {f["application"]: f for f in state["found"]}
        self.assertEqual({k: found["a1"][k] for k in ("kind", "step", "at", "minutes", "mail_day", "company")},
                         {"kind": "interview", "step": "interview", "at": f"{day(5)}T10:00", "minutes": 45,
                          "mail_day": day(-2), "company": "Acme Spain S.L."})
        self.assertEqual({k: found["a2"][k] for k in ("kind", "at", "minutes", "mail_day")},
                         {"kind": "rejection", "at": "", "minutes": None, "mail_day": day(-1)})
        self.assertEqual((len(state["seen"]), len(state["unnamed"])), (2, 1))
        self.assertEqual(state["since"], day(-3))
        self.assertTrue(state["checked_at"])
        self.assertEqual((runner.status["done"], runner.status["total"], runner.status["failures"]), (2, 2, 0))

    def test_a_reading_finds_an_invitation_and_then_its_cancellation(self):
        Mailbox(self, acme_cancels(sent=1), acme_invites(sent=2))
        self.assertEqual(runner.read_once(Engine([CANCELLATION, INTERVIEW]), WHERE, TODAY), 2)
        found = self.state()["found"]
        self.assertEqual([(f["kind"], f["at"], f["was"], f["needs_answer"], f["mail_day"]) for f in found],
                         [("interview", f"{day(5)}T10:00", "", False, day(-2)),
                          ("cancellation", "", f"{day(5)}T10:00", False, day(-1))])
        self.assertLess(found[0]["mail_at"], found[1]["mail_at"])
        self.assertEqual([f["kind"] for f in runner.overview()["found"]], ["interview", "cancellation"])

    def test_what_the_ai_is_asked_names_only_the_applications_the_mail_names(self):
        Mailbox(self, beta_says_no())
        e = Engine([REJECTION])
        runner.read_once(e, WHERE, TODAY)
        self.assertIn("1. Beta GmbH", e.questions[0].message)
        self.assertNotIn("Acme", e.questions[0].message)

    def test_a_second_reading_asks_about_nothing_again(self):
        inbox = Mailbox(self, acme_invites(), beta_says_no())
        e = Engine([INTERVIEW, REJECTION])
        runner.read_once(e, WHERE, TODAY)
        self.assertEqual(runner.read_once(e, WHERE, TODAY), 0)
        self.assertEqual(len(e.questions), 2)
        self.assertEqual(inbox.since, [TODAY - timedelta(days=30), TODAY - timedelta(days=3)])
        self.assertEqual(len(self.state()["found"]), 2)

    def test_the_first_reading_looks_back_no_further_than_days_back(self):
        store.put(runner.APPLICATIONS, saved(("a1", "Acme Spain S.L.", "Product Manager", "aplicado", day(-200))))
        inbox = Mailbox(self)
        runner.read_once(Engine(), WHERE, TODAY)
        self.assertEqual(inbox.since, [TODAY - timedelta(days=60)])
        self.configure(replies={"days_back": 7})
        self.reset_since()
        runner.read_once(Engine(), WHERE, TODAY)
        self.assertEqual(inbox.since[-1], TODAY - timedelta(days=7))

    def reset_since(self):
        state = self.state()
        state["since"] = ""
        jsonstore.write(paths.state_file(paths.REPLIES), state)

    def test_what_one_reading_cannot_take_waits_for_the_next(self):
        self.configure(replies={"max_per_check": 1})
        inbox = Mailbox(self, beta_says_no(sent=1), acme_invites(sent=2))
        e = Engine([INTERVIEW, REJECTION])
        self.assertEqual(runner.read_once(e, WHERE, TODAY), 1)
        self.assertIn("invite you", e.questions[0].message)           # the oldest first
        self.assertEqual(self.state()["since"], day(-30))             # the next reading starts where this one did
        self.assertEqual(runner.read_once(e, WHERE, TODAY), 1)
        self.assertIn("Unfortunately", e.questions[1].message)
        self.assertEqual(self.state()["since"], day(-3))
        self.assertEqual(runner.read_once(e, WHERE, TODAY), 0)
        self.assertEqual(len(e.questions), 2)
        self.assertEqual(inbox.since, [TODAY - timedelta(days=30)] * 2 + [TODAY - timedelta(days=3)])

    def test_a_mail_the_engine_cannot_make_sense_of_is_asked_about_twice(self):
        Mailbox(self, acme_invites(), beta_says_no())
        e = Engine([REJECTION], failures={"invite you": AIError("other", "ai_bad_answer")})
        self.assertEqual(runner.read_once(e, WHERE, TODAY), 1)
        self.assertEqual(runner.status["failures"], 1)
        self.assertEqual(len(e.questions), 2)
        runner.read_once(e, WHERE, TODAY)
        self.assertEqual(len(e.questions), 3)                         # asked once more
        runner.read_once(e, WHERE, TODAY)
        self.assertEqual(len(e.questions), 3)                         # and then left alone
        self.assertEqual([f["application"] for f in self.state()["found"]], ["a2"])

    def test_an_engine_that_cannot_go_on_stops_the_reading_and_nothing_is_lost(self):
        news = message("Ashby <news@ashbyhq.com>", "What is new in Ashby", "Our new features.")
        inbox = Mailbox(self, acme_invites(sent=2), beta_says_no(sent=1), news)
        stopped = Engine([REJECTION], failures={"invite you": AIError("limit", "ai_limit_reached")})
        with self.assertRaises(AIError):
            runner.read_once(stopped, WHERE, TODAY)
        self.assertEqual(len(stopped.questions), 1)
        self.assertEqual(self.state()["since"], day(-30))             # the next reading starts at the same place
        e = Engine([INTERVIEW, REJECTION])
        self.assertEqual(runner.read_once(e, WHERE, TODAY), 2)
        self.assertEqual(inbox.opened.count("What is new in Ashby"), 1, "what names no company is not opened again")

    def test_switching_them_off_stops_a_reading_and_what_it_leaves_waits(self):
        for change in ({"replies": {"enabled": False}}, {"ai": {"engine": None}}):
            self.configure(replies={"enabled": True}, ai={"engine": "claude_code"})
            jsonstore.write(paths.state_file(paths.REPLIES), {})
            Mailbox(self, acme_invites(sent=2), beta_says_no(sent=1))
            e = Engine([INTERVIEW, REJECTION])
            answer = e.ask

            def switched_off_meanwhile(question):
                self.configure(**change)
                return answer(question)
            e.ask = switched_off_meanwhile
            self.assertEqual(runner.read_once(e, WHERE, TODAY), 1)
            self.assertEqual(len(e.questions), 1, "the other mail is not handed to the AI")
            self.assertEqual(self.state()["since"], day(-30), "the next reading starts where this one did")

    def test_without_open_applications_no_mailbox_is_opened(self):
        store.put(runner.APPLICATIONS, saved(("a3", "Gamma", "Designer", "rechazado", day(-25))))
        with mock.patch("listlark.replies.mailbox.read") as read:
            self.assertEqual(runner.read_once(Engine(), WHERE, TODAY), 0)
        read.assert_not_called()
        self.assertEqual(self.state()["since"], "")                   # nothing has been looked for yet

    def test_what_the_user_sends_is_not_a_reply(self):
        inbox = Mailbox(self, message("Me <me@example.com>", "Acme Spain: what to ask", "Notes for the interview"))
        e = Engine()
        runner.read_once(e, WHERE, TODAY)
        self.assertEqual((inbox.opened, e.questions), ([], []))

    def test_the_time_of_a_calendar_invitation_wins(self):
        ics = event(f"DTSTART:{day(6).replace('-', '')}T093000", f"DTEND:{day(6).replace('-', '')}T100000",
                    "SUMMARY:Interview")
        Mailbox(self, message("Acme Talent <talent@acme.com>", "Invitation",
                              "Hi! We would like to invite you to a first interview.", ics=ics))
        runner.read_once(Engine([INTERVIEW]), WHERE, TODAY)
        found = self.state()["found"][0]
        self.assertEqual((found["at"], found["minutes"]), (f"{day(6)}T09:30", 30))

    def test_the_cost_of_every_question_is_noted_down(self):
        Mailbox(self, acme_invites(), beta_says_no())
        cut = AIError("other", "ai_answer_cut", engine="claude_code")       # an answer, though it cannot be taken
        cut.usage = engine.Usage(output_tokens=4000, requests=1, reported=True)
        with mock.patch("listlark.ai.cost.record") as record:
            runner.read_once(Engine([INTERVIEW], failures={"Unfortunately": cut}), WHERE, TODAY)
        self.assertEqual([(*call.args[:2], call.args[2].output_tokens) for call in record.call_args_list],
                         [("claude_code", "opus", 60), ("claude_code", "opus", 4000)])


class TwoMailboxes(RepliesCase):
    def setUp(self):
        super().setUp()
        self.configure(replies={"enabled": True})

    def test_both_are_read_and_a_mail_in_both_is_asked_about_once(self):
        invitation = acme_invites()
        boxes = Mailboxes(self, alerts=[invitation, beta_says_no(), message("Me <me@example.com>", "Acme Spain: notes")],
                          own=[invitation])
        e = Engine([INTERVIEW, REJECTION])
        self.assertEqual(runner.read_once(e, [ALERTS, OWN], TODAY), 2)
        self.assertEqual(len(e.questions), 2)
        # the copy in the other mailbox is not opened again, and what the user sends from either is no reply
        self.assertEqual(boxes.opened, [("alerts", "Next steps"), ("alerts", "Your application")])
        self.assertEqual(runner.status["mailbox_errors"], {})
        self.assertEqual(self.state()["since"], day(-3))

    def test_one_that_cannot_be_read_does_not_stop_the_other(self):
        Mailboxes(self, alerts=MailError("mail_unreachable"), own=[acme_invites()])
        self.assertEqual(runner.read_once(Engine([INTERVIEW]), [ALERTS, OWN], TODAY), 1)
        self.assertEqual(runner.status["mailbox_errors"], {"alerts": {"code": "mail_unreachable", "params": {}}})
        self.assertEqual(self.state()["since"], day(-30))      # the next reading looks in it again from as far back

    def test_when_none_can_be_read_the_reading_fails(self):
        Mailboxes(self, alerts=MailError("mail_unreachable"), own=MailError("mail_login_failed"))
        with self.assertRaises(MailError) as raised:
            runner.read_once(Engine(), [ALERTS, OWN], TODAY)
        self.assertEqual(raised.exception.code, "mail_unreachable")
        self.assertEqual(sorted(runner.status["mailbox_errors"]), ["alerts", "own"])
        self.assertEqual(self.state(), {})

    def test_a_reading_ends_saying_which_mailbox_could_not_be_read(self):
        Mailboxes(self, alerts=[acme_invites()], own=MailError("mail_login_failed"))
        runner._running = True
        runner._run(Engine([INTERVIEW]), [ALERTS, OWN])
        self.assertEqual((runner.status["state"], runner.status["mailbox_errors"]),
                         ("done", {"own": {"code": "mail_login_failed", "params": {}}}))


class LookingBack(RepliesCase):
    """What has not been looked for yet, or could not be understood, is looked for as far back as it takes."""
    ACME = ("a1", "Acme Spain S.L.", "Product Manager", "aplicado", day(-20))
    BETA = ("a2", "Beta GmbH", "Head of Product", "aplicado", day(-20))

    def setUp(self):
        super().setUp()
        self.configure(replies={"enabled": True})

    def read(self, e, *applications, wheres=WHERE):
        """How many replies a reading finds, with these applications."""
        store.put(runner.APPLICATIONS, saved(*applications))
        return runner.read_once(e, wheres, TODAY)

    def test_a_mailbox_connected_later_is_read_from_as_far_back_as_the_first(self):
        boxes = Mailboxes(self, alerts=[], own=[beta_says_no(sent=10)])
        e = Engine([REJECTION])
        self.assertEqual(self.read(e, self.ACME, self.BETA, wheres=[ALERTS]), 0)
        self.assertEqual(self.read(e, self.ACME, self.BETA, wheres=[ALERTS, OWN]), 1)
        another = dict(OWN, account="another@example.com")            # the same mailbox, with another account
        boxes.held["own"] = [acme_invites(sent=10)]
        self.assertEqual(self.read(Engine([INTERVIEW]), self.ACME, self.BETA, wheres=[ALERTS, another]), 1)
        self.assertNotIn("example.com", json.dumps({**self.state(), "found": []}), "the accounts are not kept")

    def test_an_application_added_later_is_looked_for_since_the_day_it_was_sent(self):
        inbox = Mailbox(self, beta_says_no(sent=10))
        e = Engine([REJECTION])
        self.assertEqual(self.read(e), 0)                             # with none, no mailbox is opened
        self.assertEqual(self.read(e, self.ACME), 0)
        self.assertEqual(self.read(e, self.ACME, ("a2", "Betta", *self.BETA[2:])), 0)
        self.assertEqual(self.read(e, self.ACME, self.BETA), 1)       # its name corrected
        self.assertEqual(self.read(e, self.ACME, self.BETA), 0)
        self.assertEqual(inbox.since, [TODAY - timedelta(days=n) for n in (20, 20, 20, 3)])

    def test_an_application_whose_date_is_corrected_is_looked_for_since_the_right_day(self):
        Mailbox(self, beta_says_no(sent=10))
        e = Engine([REJECTION])
        self.assertEqual(self.read(e, (*self.BETA[:4], day(0))), 0)   # typed with the day the page proposes
        self.assertEqual(self.read(e, self.BETA), 1)

    def test_a_mail_that_named_no_application_is_looked_at_again_for_a_new_one(self):
        self.configure(replies={"max_per_check": 1})
        inbox = Mailbox(self, acme_invites(sent=2), beta_says_no(sent=1))
        e = Engine([REJECTION, INTERVIEW])
        gamma = ("a3", "Gamma", "Designer", "aplicado", day(-20))
        self.assertEqual([self.read(e, gamma), self.read(e, gamma)], [0, 0])
        self.assertEqual(inbox.opened, ["Your application"])          # once: from a recruiting system, about others
        # with both new there is room for one, and the other waits for the next reading
        self.assertEqual([self.read(e, gamma, self.ACME, self.BETA) for _ in range(3)], [1, 1, 0])
        self.assertEqual(len(e.questions), 2)

    def test_a_mail_the_engine_failed_on_is_asked_about_again_however_old_it_is(self):
        inbox = Mailbox(self, acme_invites(sent=10))
        self.assertEqual(self.read(Engine(failures={"invite you": AIError("other", "ai_bad_answer")}), self.ACME), 0)
        self.assertEqual(self.read(Engine([INTERVIEW]), self.ACME), 1)
        self.assertEqual(self.read(Engine(), self.ACME), 0)
        self.assertEqual(inbox.since, [TODAY - timedelta(days=n) for n in (20, 20, 3)])

    def test_what_is_found_in_an_old_mail_is_handed_over(self):
        Mailbox(self, beta_says_no(sent=40))
        self.assertEqual(self.read(Engine([REJECTION]), (*self.BETA[:4], day(-50))), 1)
        found = runner.overview()
        self.assertEqual([(f["kind"], f["mail_day"]) for f in found["found"]], [("rejection", day(-40))])
        self.assertEqual(found["recent"], 0, "it is not one of the last 30 days")

    def test_each_mail_is_asked_about_once_however_far_back_the_first_reading_goes(self):
        self.configure(replies={"days_back": 240, "max_per_check": 1})
        wrong = acme_invites(sent=datetime(2015, 3, 1))
        wrong.arrived = TODAY                                         # sent by a computer with a wrong date
        Mailbox(self, acme_invites(sent=150), beta_says_no(sent=140), wrong)
        e = Engine([INTERVIEW, REJECTION])
        applications = [(*a[:4], day(-200)) for a in (self.ACME, self.BETA)]
        self.assertEqual([self.read(e, *applications) for _ in range(5)], [1, 1, 1, 0, 0])
        self.assertEqual(len(e.questions), 3)
        self.assertEqual(len(runner.overview()["found"]), 3)

    def test_a_mail_is_remembered_for_as_long_as_a_reading_may_come_across_it(self):
        self.configure(replies={"days_back": 240})
        asked, e = acme_invites(sent=150), Engine([INTERVIEW])
        jsonstore.write(paths.state_file(paths.REPLIES), {"seen": {mails.read(asked).key: day(-130)}})
        Mailbox(self, asked)
        acme, beta = [(*a[:4], day(-200)) for a in (self.ACME, self.BETA)]
        self.assertEqual([self.read(e, acme), self.read(e, acme, beta)], [0, 0])     # both go back 200 days
        self.assertEqual(e.questions, [])

    def test_what_no_reading_can_come_across_any_more_is_forgotten(self):
        kept = {"recent": day(-60), "old": day(-150)}
        jsonstore.write(paths.state_file(paths.REPLIES), {
            "seen": kept, "unnamed": kept, "found": [{"id": k, "found_at": found} for k, found in kept.items()]})
        self.assertEqual(self.read(Engine()), 0)
        state = self.state()
        self.assertEqual([list(state["seen"]), list(state["unnamed"]), [f["id"] for f in state["found"]]],
                         [["recent"]] * 3)

    def test_a_state_that_does_not_say_what_it_covers_covers_nothing(self):
        asked = acme_invites(sent=10)
        jsonstore.write(paths.state_file(paths.REPLIES), {"since": day(-3), "seen": {mails.read(asked).key: day(-10)}})
        Mailbox(self, asked, beta_says_no(sent=10))
        e = Engine([INTERVIEW, REJECTION])
        self.assertEqual(self.read(e, self.ACME, self.BETA), 1)
        self.assertEqual(len(e.questions), 1, "what was asked is not asked again")


class OddAnswers(RepliesCase):
    """An answer the app cannot digest costs its own mail, and no other."""

    def setUp(self):
        super().setUp()
        self.configure(replies={"enabled": True})

    def test_it_does_not_stop_the_mails_after_it(self):
        huge = ("invite you", dict(INTERVIEW[1], minutes=10 ** 400))
        for e in (Engine([huge, REJECTION]), Engine([REJECTION], failures={"invite you": ZeroDivisionError("odd")})):
            paths.state_file(paths.REPLIES).unlink(missing_ok=True)
            Mailbox(self, acme_invites(sent=2), beta_says_no(sent=1))
            self.assertEqual([runner.read_once(e, WHERE, TODAY) for _ in range(3)], [1, 0, 0])
            self.assertEqual(len(e.questions), 3, "the odd one is asked about twice, and then left alone")

    def test_a_disk_that_cannot_be_written_stops_the_reading(self):
        Mailbox(self, acme_invites(sent=2), beta_says_no(sent=1))
        full = OSError("disk full")
        for saves, asked in (([full], 0), ([None, full], 1)):         # from the start, or after the first answer
            e = Engine([INTERVIEW, REJECTION])
            with mock.patch("listlark.replies.runner._save", side_effect=saves), self.assertRaises(OSError):
                runner.read_once(e, WHERE, TODAY)
            self.assertEqual(len(e.questions), asked, "nobody pays for an answer that cannot be kept")


class ServerAnswers(RepliesCase):
    """Whole readings of a mailbox, from what its server answers."""

    def setUp(self):
        super().setUp()
        self.configure(replies={"enabled": True})

    def found(self, inbox, spam=(), **server):
        """How many replies a first reading of these mails finds."""
        paths.state_file(paths.REPLIES).unlink(missing_ok=True)
        Server(self, inbox, spam, **server)
        return runner.read_once(Engine([INTERVIEW]), WHERE, TODAY)

    def test_a_mail_that_cannot_be_read_does_not_hide_the_others(self):
        def mail(sender="Careers <x@us.greenhouse-mail.io>", when="Tue, 22 Dec 2026 10:00:00 +0100", key="<1@x>",
                 rest="Content-Type: text/plain\r\n\r\nHello"):
            return (f"From: {sender}\r\nSubject: Hello\r\nDate: {when}\r\nMessage-ID: {key}\r\nMIME-Version: 1.0\r\n"
                    f"{rest}\r\n").encode()
        calendar_file = event("DTSTART:20270105T090000Z", f"DURATION:P{'9' * 5000}D")
        self.assertEqual(self.found([acme_invites()]), 1)
        for name, odd in (
                ("a name that ends in a line break", mail(sender="=?utf-8?b?T25saW5lIFNob3AK?= <shop@example.com>")),
                ("a group before the address", mail(sender="Undisclosed recipients:; <x@example.com>")),
                ("a sender of a hundred thousand dots", mail(sender="\r\n ".join(["." * 900] * 110) + " <x@example.com>")),
                ("ninety pieces, each with a type of ten thousand semicolons",
                 mail(rest='Content-Type: multipart/mixed; boundary="B"\r\n\r\n'
                           + ("--B\r\nContent-Type: text/plain" + ";" * 10_000 + "\r\n\r\nx\r\n") * 90 + "--B--")),
                ("ten thousand pieces", mail(rest='Content-Type: multipart/mixed; boundary="B"\r\n\r\n'
                                                  + "--B\r\nContent-Type: text/plain\r\n\r\nx\r\n" * 10_000 + "--B--")),
                ("two hundred thousand tags that are not finished",
                 mail(rest="Content-Type: text/html\r\n\r\n" + "<a/" * 200_000)),
                ("ten thousand pieces of no type, with a name that has no end",
                 mail(rest='Content-Type: multipart/mixed; boundary="B"\r\n\r\n'
                           + ("--B\r\nContent-Disposition: " + "(a" * 249 + "\r\n\r\nx\r\n") * 10_000 + "--B--")),
                ("a million figures in Punycode",
                 mail(rest="Content-Type: text/plain; charset=punycode\r\n\r\n" + "9" * 1_000_000)),
                ("a second of sixty figures", mail(when=f"Tue, 22 Dec 2026 10:00:{'9' * 60} +0100")),
                ("a key of nothing but parentheses", mail(key="(" * 5000)),
                ("a length of five thousand figures", mail(rest=f"Content-Type: text/calendar\r\n\r\n{calendar_file}")),
                ("a type Python cannot take apart", mail(rest="Content-Type: text/plain; x*0*\r\n\r\nHello")),
                ("parts inside a part that has none",
                 mail(rest='Content-Type: multipart/mixed; boundary="B"\r\n\r\n--B\r\n'
                           "Content-Type: multipart/related\r\n\r\nx\r\n--B--"))):
            with at_once(self, name):
                self.assertEqual(self.found([odd, acme_invites()], [odd]), 1, name)

    def test_a_calendar_file_folded_a_million_times_is_read_at_once(self):
        with at_once(self):
            self.assertIsNone(invited(event("SUMMARY:x" + "\r\n y" * 1_000_000)))

    def test_the_server_may_write_the_uid_after_the_mail(self):
        self.assertEqual(self.found([message("A friend <friend@example.com>", "Dinner"), acme_invites()],
                                    uid_last=True), 1)


class Runs(RepliesCase):
    def own_mailbox(self):
        config.set_secret("replies_email", {"account": "someone@gmx.net", "password": "Hunter2-Secret"})
        self.configure(replies={"mailboxes": ["own"]})

    def test_a_reading_says_what_it_lacks(self):
        for prepare, code in ((lambda: None, "replies_disabled"),
                              (lambda: self.configure(replies={"enabled": True}), "replies_no_mailbox"),
                              (self.own_mailbox, "ai_engine_not_chosen")):
            prepare()
            with self.assertRaises(ListlarkError) as raised:
                runner.start()
            self.assertEqual(raised.exception.code, code)
        self.assertFalse(runner.is_running())

    def test_after_a_sync_a_reading_starts_only_if_everything_is_there(self):
        with mock.patch("listlark.replies.runner._launch") as launch:
            runner.after_sync()                                       # switched off
            self.configure(replies={"enabled": True})
            runner.after_sync()                                       # no mailbox
            self.own_mailbox()
            runner.after_sync()                                       # no engine
            launch.assert_not_called()
            e = Engine()
            with mock.patch("listlark.replies.runner._engine", return_value=e):
                runner.after_sync()
        launch.assert_called_once()
        self.assertEqual([(w["mailbox"], w["host"]) for w in launch.call_args.args[1]], [("own", "imap.gmx.net")])

    def test_an_engine_that_cannot_be_used_is_told_after_a_sync(self):
        self.configure(replies={"enabled": True}, ai={"engine": "openai_compatible", "models": {"openai_compatible": "m"},
                                                      "base_url": "https://api.openai.com/v1"})
        runner.after_sync()
        self.assertEqual(runner.status["state"], "idle", "no mailbox: the settings say it by themselves")
        self.own_mailbox()
        with mock.patch.dict(runner.status, mailbox_errors={"own": {"code": "mail_unreachable", "params": {}}}):
            runner.after_sync()
            self.assertEqual({name: runner.status[name] for name in ("state", "reason", "error", "mailbox_errors")},
                             {"state": "error", "reason": "login", "mailbox_errors": {},
                              "error": {"code": "ai_no_key", "params": {"engine": "openai_compatible"}}})
            runner._running = True
            runner.status.update(state="reading", error=None)
            runner.after_sync()
            self.assertEqual(runner.status["state"], "reading", "the one under way tells its own end")

    def test_every_mailbox_chosen_that_is_there_is_read(self):
        config.set_secret("email", {"account": "alerts@example.com", "password": "abcdabcdabcdabcd"})
        config.set_secret("replies_email", {"account": "someone@gmx.net", "password": "Hunter2-Secret"})
        self.configure(replies={"enabled": True, "mailboxes": ["alerts", "own"]})
        with mock.patch("listlark.replies.runner._launch") as launch, \
                mock.patch("listlark.replies.runner._engine", return_value=Engine()):
            runner.after_sync()
            self.configure(replies={"mailboxes": ["alerts"]})
            runner.after_sync()
        self.assertEqual([[(w["mailbox"], w["account"], w["host"]) for w in call.args[1]] for call in launch.call_args_list],
                         [[("alerts", "alerts@example.com", "imap.gmail.com"), ("own", "someone@gmx.net", "imap.gmx.net")],
                          [("alerts", "alerts@example.com", "imap.gmail.com")]])

    def test_one_reading_at_a_time(self):
        self.configure(replies={"enabled": True})
        self.own_mailbox()
        gate, ran = threading.Event(), threading.Event()

        def slow_run(e, where):
            gate.wait(5)
            runner._running = False
            runner.status.update(state="done")
            ran.set()
        with mock.patch("listlark.replies.runner._engine", return_value=Engine()), \
                mock.patch("listlark.replies.runner._run", side_effect=slow_run):
            self.assertEqual(runner.start()[0], "started")
            self.assertEqual(runner.status["state"], "reading")
            self.assertEqual(runner.start()[0], "already_reading")
            gate.set()
            self.assertTrue(ran.wait(5))
        self.assertFalse(runner.is_running())

    def test_how_a_reading_ends(self):
        for failure, state, reason, code in ((MailError("mail_login_failed"), "error", "mailbox", "mail_login_failed"),
                                             (AIError("login", "ai_login_needed"), "error", "login", "ai_login_needed"),
                                             (RuntimeError("odd"), "error", "other", "unexpected"),
                                             (None, "done", None, None)):
            with mock.patch("listlark.replies.runner.read_once", side_effect=failure, return_value=0):
                runner._running = True
                runner._run(Engine(), WHERE)
            self.assertEqual((runner.status["state"], runner.status.get("reason")), (state, reason), failure)
            self.assertEqual((runner.status.get("error") or {}).get("code"), code, failure)
            self.assertFalse(runner.is_running())
            self.reset()


class Overview(RepliesCase):
    def test_what_the_page_is_told_never_carries_the_account_or_its_password(self):
        config.set_secret("replies_email", {"account": "someone@gmx.net", "password": "Hunter2-Secret"})
        self.configure(replies={"mailboxes": ["alerts", "own"]})
        found = runner.overview()
        self.assertEqual((found["mailboxes"], found["ready"]),
                         ({"alerts": {"read": True, "set": False},
                           "own": {"read": True, "set": True, "host": "imap.gmx.net", "port": 993}}, True))
        self.assertNotIn("someone", json.dumps(found))
        self.assertNotIn("Hunter2", json.dumps(found))

    def test_the_mailbox_of_the_alerts_unless_the_user_chooses(self):
        found = runner.overview()
        self.assertEqual((found["enabled"], found["ready"], found["engine"]), (False, False, None))
        self.assertEqual(found["mailboxes"], {"alerts": {"read": True, "set": False},
                                              "own": {"read": False, "set": False, "host": "", "port": 993}})
        config.set_secret("email", {"account": "alerts@example.com", "password": "abcdabcdabcdabcd"})
        self.assertEqual((runner.overview()["mailboxes"]["alerts"]["set"], runner.overview()["ready"]), (True, True))
        self.configure(replies={"mailboxes": ["own"]})                  # chosen, but never entered
        self.assertEqual((runner.overview()["mailboxes"]["own"]["read"], runner.overview()["ready"]), (True, False))

    def test_the_page_is_told_the_providers_it_knows_of(self):
        known = {p["id"]: p for p in runner.overview()["providers"]}
        self.assertEqual({k: known["gmail"][k] for k in ("host", "needs")}, {"host": "imap.gmail.com", "needs": "app_password"})
        self.assertIn("hotmail.es", known["outlook"]["domains"])

    def test_the_page_is_told_the_most_mails_one_reading_hands_to_the_engine(self):
        self.assertEqual(runner.overview()["max_per_check"], 20)
        self.configure(replies={"max_per_check": 5})
        self.assertEqual(runner.overview()["max_per_check"], 5)

    def test_the_page_takes_each_reply_once(self):
        entries = [{"id": ident, "application": application, "kind": kind, "mail_day": day(offset),
                    "mail_at": f"{day(offset)}T10:00:00+01:00", "found_at": f"{day(offset)}T11:00:00+01:00"}
                   for ident, application, kind, offset in (("x1", "a1", "rejection", -2), ("x2", "a2", "interview", -5),
                                                            ("x3", "a2", "interview", -45))]
        jsonstore.write(paths.state_file(paths.REPLIES), {"found": entries})
        found = runner.overview()
        self.assertEqual(([f["id"] for f in found["found"]], found["recent"]), (["x1", "x2"], 2))
        self.assertEqual(runner.handled(["x1", "unknown", 5, None]), 1)
        self.assertEqual([f["id"] for f in runner.overview()["found"]], ["x2"])
        self.assertEqual(runner.handled(["x1"]), 0)
        self.assertEqual(runner.overview()["recent"], 2)


    def test_what_a_later_reply_leaves_behind_is_not_handed_over(self):
        def entry(ident, kind, offset, at="", application="a1", hour="10"):
            return {"id": ident, "application": application, "kind": kind, "at": at, "mail_day": day(offset),
                    "mail_at": f"{day(offset)}T{hour}:00:00+01:00", "found_at": f"{day(offset)}T23:00:00+01:00"}
        later = {"asks": entry("asks", "interview", -2), "fixes": entry("fixes", "interview", -2, f"{day(9)}T10:00"),
                 "cancels": entry("cancels", "cancellation", -2), "rejects": entry("rejects", "rejection", -2)}
        fixed, picks = entry("x1", "interview", -3, f"{day(5)}T10:00"), entry("x2", "interview", -3)
        cancels, rejects = entry("x3", "cancellation", -3), entry("x4", "rejection", -3)
        for name, left in (("asks", ["x1", "x2"]), ("fixes", []), ("cancels", []), ("rejects", [])):
            # the mailbox where the others were could not be read until now
            jsonstore.write(paths.state_file(paths.REPLIES), {"found": [later[name], fixed, picks, cancels, rejects],
                                                              "handled": {name: "2026-12-21T10:00:00+01:00"}})
            self.assertEqual([f["id"] for f in runner.overview()["found"]], left, name)
        # what came after it, on the same day too, or is about another application, is handed over
        jsonstore.write(paths.state_file(paths.REPLIES),
                        {"found": [later["fixes"], entry("x5", "cancellation", -2, hour="12"), entry("x6", "rejection", -1),
                                   entry("x7", "cancellation", -3, application="a2"),
                                   entry("x8", "cancellation", -2, hour="08")],       # the same day, but before it
                         "handled": {"fixes": "2026-12-21T10:00:00+01:00"}})
        self.assertEqual([f["id"] for f in runner.overview()["found"]], ["x5", "x6", "x7"])


# ---------- the providers of mail, and logging in ----------

class Providers(unittest.TestCase):
    def test_the_servers_tried_for_an_address(self):
        for address, expected in (("me@gmail.com", ["imap.gmail.com"]), ("Me@WEB.DE", ["imap.web.de"]),
                                  ("me@gmx.de", ["imap.gmx.net"]), ("me@t-online.de", ["secureimap.t-online.de"]),
                                  ("me@telefonica.net", ["imap.telefonica.net"]), ("me@icloud.com", ["imap.mail.me.com"]),
                                  ("me@example.org", ["imap.example.org", "mail.example.org"]),
                                  ("me@hotmail.es", []), ("me@proton.me", []), ("me", []), ("me@localhost", [])):
            self.assertEqual(providers.candidates(address), expected, address)

    def test_what_each_provider_asks_for(self):
        for address, needs in (("me@gmail.com", "app_password"), ("me@yahoo.es", "app_password"),
                               ("me@web.de", "enable_imap"), ("me@t-online.de", "mail_password"),
                               ("me@movistar.es", "mail_password"), ("me@live.com", "oauth"), ("me@pm.me", "bridge")):
            self.assertEqual(providers.provider_of(address).needs, needs, address)
        self.assertIsNone(providers.provider_of("me@example.org"))

    def test_the_table_holds_together(self):
        seen = set()
        for p in providers.PROVIDERS:
            self.assertIn(p.needs, providers.NEEDS, p.id)
            self.assertTrue(p.host or p.needs in providers.CANNOT_READ, p.id)
            self.assertTrue(not p.link or p.link.startswith("https://"), p.id)
            for domain in p.domains:
                self.assertNotIn(domain, seen, domain)
                seen.add(domain)
                self.assertEqual(providers.domain_of(f"me@{domain}"), domain)
        self.assertEqual(len({p.id for p in providers.PROVIDERS}), len(providers.PROVIDERS))
        self.assertEqual([p["id"] for p in providers.for_the_page()], [p.id for p in providers.PROVIDERS])

    def test_icloud_may_want_only_the_name(self):
        self.assertEqual(providers.logins("someone@icloud.com", "imap.mail.me.com"), ["someone@icloud.com", "someone"])
        self.assertEqual(providers.logins("someone@web.de", "imap.web.de"), ["someone@web.de"])


class LoggingIn(unittest.TestCase):
    def servers(self, takes):
        """imaplib's IMAP4_SSL replaced by servers that take these user names (and any password)."""
        made = []

        class Server:
            def __init__(self, host, port, ssl_context=None, timeout=None):
                self.host, self.users = host, []
                made.append(self)

            def login(self, user, password):
                self.users.append(user)
                if user not in takes:
                    raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")

            def shutdown(self):
                pass
        patcher = mock.patch("imaplib.IMAP4_SSL", Server)
        patcher.start()
        self.addCleanup(patcher.stop)
        return made

    def test_icloud_is_asked_with_the_name_when_the_address_is_turned_down(self):
        made = self.servers(takes={"someone"})
        mailbox._connect({"account": "someone@icloud.com", "password": "abcd-efgh-ijkl-mnop", "host": "imap.mail.me.com",
                          "port": 993})
        self.assertEqual([server.users for server in made], [["someone@icloud.com"], ["someone"]])

    def test_any_other_server_is_asked_once(self):
        made = self.servers(takes=set())
        with self.assertRaises(MailError) as raised:
            mailbox._connect({"account": "someone@gmx.net", "password": "pw", "host": "imap.gmx.net", "port": 993})
        self.assertEqual((raised.exception.code, [server.users for server in made]),
                         ("mail_login_failed", [["someone@gmx.net"]]))

    def test_a_server_of_microsoft_is_never_given_a_password(self):
        made = self.servers(takes={"me@example.com"})
        with self.assertRaises(MailError) as raised:
            mailbox._connect({"account": "me@example.com", "password": "pw", "host": "outlook.office365.com", "port": 993})
        self.assertEqual((raised.exception.code, made), ("mail_oauth_only", []))


# ---------- the routes ----------

def ask(method, path, body=None):
    function, params = handler.find_route(api_v1.routes(), method, path)
    assert function, f"no route for {method} {path}"
    return function(handler.Request(method, path, params, {}, {}, {} if body is None else body))


class Routes(RepliesCase):
    def test_switching_them_on_and_off(self):
        status, found = ask("GET", "/api/v1/replies")
        self.assertEqual((status, found["enabled"]), (200, False))
        self.assertEqual(ask("PUT", "/api/v1/replies", {"enabled": "yes"}),
                         (422, {"error": {"code": "invalid_value", "params": {"field": "enabled"}}}))
        status, found = ask("PUT", "/api/v1/replies", {"enabled": True})
        self.assertEqual((status, found["enabled"], config.flag("replies.enabled")), (200, True, True))

    def test_choosing_the_mailboxes(self):
        for wrong in ("own", ["alerts", "elsewhere"], None):
            self.assertEqual(ask("PUT", "/api/v1/replies", {"mailboxes": wrong}),
                             (422, {"error": {"code": "invalid_value", "params": {"field": "mailboxes"}}}))
        status, found = ask("PUT", "/api/v1/replies", {"mailboxes": ["own", "alerts", "own"]})
        self.assertEqual((status, config.get("replies.mailboxes")), (200, ["alerts", "own"]))
        self.assertEqual((found["mailboxes"]["alerts"]["read"], found["mailboxes"]["own"]["read"]), (True, True))
        status, found = ask("PUT", "/api/v1/replies", {"mailboxes": []})
        self.assertEqual((config.get("replies.mailboxes"), found["ready"]), ([], False))

    def test_a_mailbox_of_their_own(self):
        with mock.patch("listlark.replies.mailbox.test") as tested:
            status, found = ask("POST", "/api/v1/replies/mailbox",
                                {"account": " someone@gmx.net ", "password": "abcd efgh ijkl mnop"})
        self.assertEqual(status, 200)
        tested.assert_called_once_with({"account": "someone@gmx.net", "password": "abcdefghijklmnop",
                                        "host": "imap.gmx.net", "port": 993}, mailbox.TIMEOUT)
        self.assertEqual(config.secret("replies_email"), {"account": "someone@gmx.net", "password": "abcdefghijklmnop"})
        self.assertEqual((config.get("replies.mailboxes"), config.get("replies.host")), (["alerts", "own"], "imap.gmx.net"))
        self.assertEqual(found["mailboxes"]["own"], {"read": True, "set": True, "host": "imap.gmx.net", "port": 993})
        self.assertNotIn("someone", json.dumps(found))
        status, found = ask("DELETE", "/api/v1/replies/mailbox")
        self.assertEqual((status, found["mailboxes"]["own"]["set"], config.get("replies.mailboxes")),
                         (200, False, ["alerts"]))
        self.assertIsNone(config.secret("replies_email"))

    def test_the_server_of_an_address_of_no_provider_known_is_looked_for(self):
        tried = []

        def answer(where, timeout):
            tried.append((where["host"], timeout))
            if where["host"] == "imap.example.org":
                raise MailError("mail_unreachable")
        with mock.patch("listlark.replies.mailbox.test", side_effect=answer):
            status, found = ask("POST", "/api/v1/replies/mailbox", {"account": "me@example.org", "password": "x"})
        self.assertEqual((status, found["mailboxes"]["own"]["host"]), (200, "mail.example.org"))
        self.assertEqual(tried, [("imap.example.org", mailbox.PROBE_TIMEOUT), ("mail.example.org", mailbox.PROBE_TIMEOUT)])

    def test_when_no_server_answers_the_page_is_told_which_were_tried(self):
        with mock.patch("listlark.replies.mailbox.test", side_effect=MailError("mail_unreachable")):
            self.assertEqual(ask("POST", "/api/v1/replies/mailbox", {"account": "me@example.org", "password": "x"}),
                             (422, {"error": {"code": "mail_unreachable",
                                              "params": {"hosts": "imap.example.org, mail.example.org"}}}))
        self.assertIsNone(config.secret("replies_email"))

    def test_a_password_turned_down_ends_the_search(self):
        with mock.patch("listlark.replies.mailbox.test", side_effect=MailError("mail_login_failed")) as tested:
            self.assertEqual(ask("POST", "/api/v1/replies/mailbox", {"account": "me@example.org", "password": "x"})
                             [1]["error"]["code"], "mail_login_failed")
        tested.assert_called_once()

    def test_outlook_and_proton_are_not_even_tried(self):
        with mock.patch("listlark.replies.mailbox.test") as tested:
            for account, code in (("me@hotmail.es", "mail_oauth_only"), ("me@outlook.com", "mail_oauth_only"),
                                  ("me@proton.me", "mail_bridge_only")):
                self.assertEqual(ask("POST", "/api/v1/replies/mailbox", {"account": account, "password": "x"}),
                                 (422, {"error": {"code": code, "params": {}}}), account)
        tested.assert_not_called()
        self.assertIsNone(config.secret("replies_email"))

    def test_a_password_with_spaces_that_is_not_an_app_password_keeps_them(self):
        with mock.patch("listlark.replies.mailbox.test") as tested:
            ask("POST", "/api/v1/replies/mailbox", {"account": "someone@gmx.net", "password": "my pass phrase",
                                                    "host": "IMAP.Gmx.net"})
        self.assertEqual((tested.call_args.args[0]["password"], tested.call_args.args[0]["host"]),
                         ("my pass phrase", "imap.gmx.net"))

    def test_a_mailbox_that_does_not_open_is_not_kept(self):
        with mock.patch("listlark.replies.mailbox.test", side_effect=MailError("mail_login_failed")):
            self.assertEqual(ask("POST", "/api/v1/replies/mailbox", {"account": "someone@gmx.net", "password": "x"}),
                             (422, {"error": {"code": "mail_login_failed", "params": {}}}))
        self.assertIsNone(config.secret("replies_email"))
        with mock.patch("listlark.replies.mailbox.test") as tested:
            self.assertEqual(ask("POST", "/api/v1/replies/mailbox", {"account": "someone@gmx.net", "password": "x",
                                                                     "host": "not a server"})[1]["error"]["code"],
                             "mail_host_format")
            self.assertEqual(ask("POST", "/api/v1/replies/mailbox", {"account": "someone", "password": "x"})[1]
                             ["error"]["code"], "mail_host_format")
            self.assertEqual(ask("POST", "/api/v1/replies/mailbox", {"account": "someone@gmx.net", "password": "x",
                                                                     "port": "993"})[0], 422)
        tested.assert_not_called()

    def test_reading_now_writes_in_the_language_of_the_page(self):
        with mock.patch("listlark.replies.runner.start", return_value=("started", {})) as start:
            self.assertEqual(ask("POST", "/api/v1/replies/read", {"language": "de"}),
                             (202, {"outcome": "started", "status": {}}))
        start.assert_called_once_with()
        self.assertEqual(language.current(), "de")

    def test_reading_now_and_what_the_page_took(self):
        self.assertEqual(ask("POST", "/api/v1/replies/read"),
                         (409, {"error": {"code": "replies_disabled", "params": {}}}))
        self.assertEqual(ask("POST", "/api/v1/replies/handled", {"ids": "x1"})[0], 422)
        self.assertEqual(ask("POST", "/api/v1/replies/handled", {"ids": []}), (200, {"ok": True, "taken": 0}))


if __name__ == "__main__":
    unittest.main()
