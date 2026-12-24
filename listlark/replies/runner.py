"""Reading the replies in the background, one reading at a time, and what has been found.

    after_sync()        when a sync ends: a reading, if the replies are switched on and can be read
    start()             a reading now, because the user asked; raises ListlarkError if it cannot run
    status              {"state": idle | reading | done | error, "done", "total", "failures", "error", "reason",
                         "mailbox_errors": {mailbox: error of one that could not be read while another was}}
    overview()          what the page shows, and the replies it has not brought into the applications yet
    handled(ids)        the page has brought these into the applications: they are not handed over again

A reading looks in every mailbox the user chose (see `mailbox`), and a mail that is in two of them is read once.
If one cannot be opened, the others are read all the same, and the next reading looks again as far back for it.
It looks at what has arrived since the last one (three days before it, as a mailbox only searches by day), skipping
every mail already read. The first time, and whenever there is an application or a mailbox the last one did not know,
it starts the day the oldest application it did not look for was sent, at most `replies.days_back` days ago. Of the
mails that name an open application's company, at most `replies.max_per_check` are handed to the AI engine, the oldest
first; the rest wait for the next reading, which then starts where this one did. So do the ones not handed over yet
when the user switches the replies off, or chooses another engine, while it reads; and a mail whose answer made no
sense, which is asked about once more.

The last word about an application is the one that counts. The page takes the replies in the order they were sent;
one that turns up late (its mailbox could not be opened until now) is not handed over once the page has taken a later
one that says where the interview stands: it would bring back a day that no longer holds, or take away the new one.

It runs with the AI engine chosen for the meters, whatever it is: with one paid per use, switching the replies on
(where the page says what every sync may pay for) is the user's consent, and every question is noted down with its
cost like any other.

What is kept in the state folder (`replies.json`):

    {"since": the day the next reading starts at, for the "mailboxes" (a key of the account of each) and the
     "applications" ({id: [company, the day it was sent]}) of the last one, "checked_at": when one last ended well,
     "seen": {mail key: the day it was read}, "unnamed": the same, of the mails that name none of those applications,
     "tries": {mail key: failed questions}, "found": [see `question`], "handled": {id: when the page took it}}
"""

import threading
from datetime import date, timedelta

from .. import config, jsonstore, log, paths, store, timeutil
from ..ai import cost, language
from ..ai import settings as ai_settings
from ..errors import AIError, MailError, ListlarkError, ends_batch
from . import mailbox, mails, providers, question

APPLICATIONS = "tracking-aplicaciones-v1"       # where the page keeps the applications (web/js/model.js)
OVERLAP_DAYS = 3
KEEP_DAYS = 120                 # how long a mail read, or a reply found, is remembered (more if `days_back` is more)
SHOWN_DAYS = 30                 # replies the page has not taken are handed over for this long after they are found
TRIES = 2                       # a mail the engine could not make sense of is asked about this many times

logger = log.get("replies.runner")

status = {"state": "idle", "done": 0, "total": 0, "failures": 0, "error": None, "reason": None, "started_at": None,
          "mailbox_errors": {}}
_lock = threading.Lock()
_running = False


# ---------- what is kept ----------

def _file():
    return paths.state_file(paths.REPLIES)


def _state():
    found = jsonstore.read(_file(), {})
    found = found if isinstance(found, dict) else {}
    out = {"since": found.get("since") if isinstance(found.get("since"), str) else "",
           "checked_at": found.get("checked_at") if isinstance(found.get("checked_at"), str) else None,
           "mailboxes": [m for m in found.get("mailboxes") or [] if isinstance(m, str)]}
    for name in ("applications", "seen", "unnamed", "tries", "handled"):
        value = found.get(name)
        out[name] = {str(k): v for k, v in value.items()} if isinstance(value, dict) else {}
    out["found"] = [f for f in found.get("found") or [] if isinstance(f, dict) and isinstance(f.get("id"), str)]
    return out


def _found_day(entry):
    """The day a reply was found."""
    return str(entry.get("found_at") or "")[:10]


def _save(state):
    # A mail is remembered for as long as a reading may come across it, or it would be asked about again
    oldest = (date.today() - timedelta(days=max(KEEP_DAYS, days_back() + OVERLAP_DAYS))).isoformat()
    for name in ("seen", "unnamed"):
        state[name] = {k: v for k, v in state[name].items() if isinstance(v, str) and v >= oldest}
    state["tries"] = {k: v for k, v in state["tries"].items() if k not in state["seen"]}
    state["found"] = [f for f in state["found"] if _found_day(f) >= oldest]
    ids = {f["id"] for f in state["found"]}
    state["handled"] = {k: v for k, v in state["handled"].items() if k in ids}
    jsonstore.write(_file(), state)


# ---------- settings ----------

def _whole(path, low, high, default):
    value = config.get(path)
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else default


def enabled():
    return config.flag("replies.enabled")


def max_per_check():
    return _whole("replies.max_per_check", 1, 100, 20)


def days_back():
    return _whole("replies.days_back", 1, 365, 60)


def _since(kept, new, today):
    """The day a reading starts at: the one kept, or the day the oldest of the `new` applications was sent."""
    earliest = today - timedelta(days=days_back())
    starts = [date.fromisoformat(a["sent"]) if a["sent"] else earliest for a in new]
    try:
        starts.append(date.fromisoformat(kept))
    except ValueError:                  # the first reading
        pass
    return max(min(starts, default=earliest), earliest)


# ---------- for the page ----------

def snapshot():
    return dict(status)


def _sent(entry):
    """When the mail of a reply was sent, as a text that sorts."""
    return str(entry.get("mail_at") or "")


def _out_of_date(entry, taken):
    """Does a later reply about the same application, among the ones the page has taken, leave this one behind? An
    invitation that fixes a day still counts after one that only asks to pick it."""
    return any(later.get("kind") != "interview" or later.get("at") or entry.get("kind") != "interview"
               for later in taken
               if later.get("application") == entry.get("application") and _sent(later) > _sent(entry))


def overview():
    """{"enabled", "mailboxes": {"alerts": {"read", "set"}, "own": {"read", "set", "host", "port"}}, "ready",
    "engine": kind or None, "max_per_check": the most mails one reading hands to it, "status", "checked_at", "found":
    [what was found in SHOWN_DAYS and the page has not taken yet, unless a later one it has taken leaves it behind],
    "recent": how many replies were sent in SHOWN_DAYS, "providers": the mail providers the page knows of (see
    `providers`)}."""
    state = _state()
    shown_since = (date.today() - timedelta(days=SHOWN_DAYS)).isoformat()
    waiting = [f for f in state["found"] if _found_day(f) >= shown_since and f["id"] not in state["handled"]]
    taken = [f for f in state["found"] if f["id"] in state["handled"]]
    chosen, own = mailbox.chosen(), mailbox.settings("own")
    return {"enabled": enabled(),
            "mailboxes": {"alerts": {"read": "alerts" in chosen, "set": mailbox.settings("alerts") is not None},
                          "own": {"read": "own" in chosen, "set": own is not None,
                                  "host": own["host"] if own else "", "port": own["port"] if own else 993}},
            "ready": any(mailbox.settings(name) for name in chosen),
            "engine": ai_settings.chosen() or None, "max_per_check": max_per_check(), "status": snapshot(),
            "checked_at": state["checked_at"], "found": [f for f in waiting if not _out_of_date(f, taken)],
            "recent": sum(str(f.get("mail_day") or "") >= shown_since for f in state["found"]),
            "providers": providers.for_the_page()}


def handled(ids):
    """The page has taken these replies. Returns how many it had not taken before."""
    with _lock:
        state = _state()
        known = {f["id"] for f in state["found"]}
        new = [i for i in ids if isinstance(i, str) and i in known and i not in state["handled"]]
        for i in new:
            state["handled"][i] = timeutil.now_iso()
        if new:
            _save(state)
    return len(new)


# ---------- a reading ----------

def _engine():
    e = ai_settings.current()
    e.check()
    return e


def _ready():
    """(engine, [the settings of each mailbox]) of a reading, or raises ListlarkError: `replies_disabled`,
    `replies_no_mailbox`, or the AIError of an engine that cannot be used."""
    if not enabled():
        raise ListlarkError("replies_disabled")
    wheres = mailbox.readable()
    if not wheres:
        raise ListlarkError("replies_no_mailbox")
    return _engine(), wheres


def _launch(e, wheres):
    global _running
    with _lock:
        if _running:
            return False
        _running = True
        status.update(state="reading", done=0, total=0, failures=0, error=None, reason=None,
                      started_at=timeutil.now_iso(), mailbox_errors={})
    try:
        threading.Thread(target=_run, args=(e, wheres), daemon=True, name="listlark-replies").start()
    except BaseException:
        with _lock:
            _running = False
            status.update(state="idle")
        raise
    return True


def after_sync():
    """Called when a sync ends: read the replies, if they are switched on and everything they need is there. An engine
    that cannot be used is told like one that stops a reading."""
    if not enabled():
        return
    try:
        e, wheres = _ready()
    except ListlarkError as failure:
        logger.info("Replies not read: %s", failure.code)
        with _lock:
            if isinstance(failure, AIError) and not _running:
                status.update(state="error", error=failure.as_dict(), reason=failure.reason, mailbox_errors={})
        return
    _launch(e, wheres)


def start():
    """A reading now. Returns ("started" | "already_reading", status)."""
    e, wheres = _ready()
    return ("started" if _launch(e, wheres) else "already_reading"), snapshot()


def read_once(e, wheres, today=None):
    """One whole reading (what the thread runs) of these mailboxes (the settings of one, or a list of them). Returns
    how many replies it found. Raises MailError when none of them can be read (a mailbox that cannot be while another
    can is in `status["mailbox_errors"]`), and the AIError that stops it (no engine, no session, no credit, no
    connection)."""
    wheres = [wheres] if isinstance(wheres, dict) else list(wheres)
    today, selection = today or date.today(), ai_settings.selection()
    saved, _ = store.get(APPLICATIONS)
    applications = mails.open_applications(saved, today)
    with _lock:
        state = _state()
    if not applications:
        with _lock:
            state = _state()
            state["checked_at"] = timeutil.now_iso()
            _save(state)
        return 0
    own = {where["account"].lower() for where in wheres}
    boxes = sorted(mails.key_of(account) for account in own)
    looked_for = {a["id"]: [a["company"], a["sent"]] for a in applications}
    known = state["applications"] if set(boxes) <= set(state["mailboxes"]) else {}
    new = [a for a in applications if known.get(a["id"]) != looked_for[a["id"]]]    # not yet in all these mailboxes
    since = _since(state["since"], new, today)
    seen, unnamed = state["seen"], {} if new else state["unnamed"]
    pending, problems = {}, {}

    def is_known(key):
        return key in seen or key in unnamed or key in pending

    def wanted(sender, subject, key):
        return not is_known(key) and mails.is_candidate(sender, subject, applications, own)

    def keep(message):
        mail = mails.read(message)
        if is_known(mail.key):
            return None
        about = mails.named(mail, applications)
        if not about:
            unnamed[mail.key] = today.isoformat()   # nothing to ask about it until there is another application
            return None
        pending[mail.key] = (mail, about)
        return mail.key

    for where in wheres:
        try:
            mailbox.read(where, since, wanted, keep)
        except MailError as failure:
            problems[where.get("mailbox", "alerts")] = failure
    status["mailbox_errors"] = {name: failure.as_dict() for name, failure in problems.items()}
    if problems and len(problems) == len(wheres):
        raise next(iter(problems.values()))
    with _lock:             # before anything is asked: a reading that stops halfway does not open it all again
        state = _state()
        state.update(since=since.isoformat(), mailboxes=boxes, applications=looked_for, unnamed=unnamed)
        _save(state)
    todo = sorted(pending.values(), key=lambda item: item[0].sent)
    left = todo[max_per_check():]
    todo = todo[:max_per_check()]
    status.update(total=len(todo), done=0)
    code = language.current()
    found = 0

    def remember(key, entry=None, failed=False):
        with _lock:
            state = _state()
            if failed:
                state["tries"][key] = int(state["tries"].get(key) or 0) + 1
                if state["tries"][key] < TRIES:
                    _save(state)
                    return
            state["seen"][key] = today.isoformat()
            if entry:
                state["found"] = [f for f in state["found"] if f["id"] != entry["id"]] + [entry]
            _save(state)

    for n, (mail, about) in enumerate(todo):
        # switched off while it reads, or another engine chosen (or none): no more mails are handed to this one
        if not enabled() or ai_settings.selection() != selection:
            left = todo[n:]
            break
        q, numbers = question.ask_about(mail, about, code)
        try:
            answer = cost.ask(e, q, ai_settings.prices_of(e))
            entry = question.found_in(answer.data, mail, numbers, code, mails.local_moment)
        except Exception as failure:  # noqa: BLE001 — whatever an odd answer breaks costs only its own mail
            if ends_batch(failure):
                raise
            logger.warning("A mail could not be assessed: %s", getattr(failure, "code", type(failure).__name__))
            status["failures"] += 1
            remember(mail.key, failed=True)
        else:
            found += 1 if entry else 0
            remember(mail.key, entry)
        status["done"] += 1
    with _lock:
        state = _state()
        # what was left for later, or is to be asked about once more, or a mailbox that could not be read, is read from
        # where this reading started; otherwise from a little before today
        if not (left or problems or any(mail.key in state["tries"] for mail, _ in todo)):
            state["since"] = (today - timedelta(days=OVERLAP_DAYS)).isoformat()
        state["checked_at"] = timeutil.now_iso()
        _save(state)
    return found


def _run(e, wheres):
    global _running
    try:
        found = read_once(e, wheres)
        end = {"state": "done"}
        logger.info("Replies: %d found, %d could not be read%s", found, status["failures"],
                    "".join(f"; the mailbox {name} could not be opened" for name in status["mailbox_errors"]))
    except MailError as failure:
        end = {"state": "error", "error": failure.as_dict(), "reason": "mailbox"}
    except AIError as failure:
        logger.warning("Replies stopped: %s", failure.code)
        end = {"state": "error", "error": failure.as_dict(), "reason": failure.reason}
    except Exception as failure:  # noqa: BLE001 — whatever fails is shown to the user
        logger.exception("Reading the replies failed")
        end = {"state": "error", "error": {"code": "unexpected", "params": {"detail": log.private(failure)}},
               "reason": "other"}
    with _lock:
        _running = False
        status.update(end)


def is_running():
    return _running
