"""One scheduled run, and the clock that starts it while Listlark is open.

A run (`start`, in the background; `run` does the work):

1. it takes the target roles the page keeps (`tracking-roles-objetivo-v1`, or the starting ones of the settings, as
   the page sends them), and does not run without any, nor while another sync is running;
2. it decides whether the paid sources (Google and LinkedIn through Apify) take part (`paid_decision`): with
   "free" they never do; with "all", only while this month's Apify use, as Apify says it, is under the cap (if it
   cannot be read, they do not);
3. it runs the same sync as the page's button (`listlark.sync`), which starts the AI meters by itself when they may
   run unasked, and waits for both (the meters until they have said how well the offers fit, for `SCORING_WAIT` at
   most: what the offers pay, which comes last, does not count for the notice);
4. it counts the new offers the page would list and the ones that fit well (`listlark.schedule.notice`), shows the
   notice of the system if the settings ask for it and any fits well, and keeps how it ended (`last_run`).

While a run lasts, the server does not stop for lack of use (`listlark.server.app.busy`).

The clock (`Scheduler`) runs inside the server everywhere but where the macOS job does the work (see
`listlark.schedule`): it looks every `TICK` seconds, and at once when the server starts, whether a run is due
(`settings.due`).
"""

import threading
import time

from .. import config, log, service, service_login, service_macos, sources, store, sync, timeutil
from ..ai import language
from ..errors import ListlarkError
from ..scoring import runner as scoring
from ..sources import apify
from . import job, notice, notify, settings, state

logger = log.get("schedule.runner")

ROLES = "tracking-roles-objetivo-v1"        # where the page keeps the target roles (web/js/model.js)
POLL = 2                                    # seconds between looks at the sync and the meters
SCORING_WAIT = 20 * 60                      # seconds the notice waits for the AI meters, at most
TICK = 30                                   # seconds between looks of the clock
TIMING_KEYS = ("enabled", "times", "days")  # the settings that say when it runs

_lock = threading.Lock()
_running = False
_scheduler = None


def is_running():
    return _running


# ---------- what a run needs ----------

def target_roles():
    """The target roles as the page sends them to a sync, cleaned as a sync cleans them."""
    text, _ = store.get(ROLES)
    found = notice._parse(text)         # noqa: SLF001 — the same reading as the rest of what the page keeps
    if isinstance(found, list):
        roles = [notice.js_text(item) for item in found
                 if isinstance(item, str) or (isinstance(item, (int, float)) and not isinstance(item, bool))]
    else:
        roles = config.strings("ui.default_roles")
    return sync.clean_roles(roles)


def paid_decision(choice, cap, paid_active, read_credit):
    """Why the paid sources are left out of this run ("free_only", "unknown_credit", "cap"), or None if they take
    part (or none is in use). `read_credit()`: this month's Apify use, {"used", "max"} in dollars, or None; it is
    only asked when it matters."""
    if not paid_active:
        return None
    if choice != "all":
        return "free_only"
    try:
        credit = read_credit()
    except Exception:  # noqa: BLE001 — not knowing it is an answer too
        credit = None
    used = credit.get("used") if isinstance(credit, dict) else None
    if isinstance(used, bool) or not isinstance(used, (int, float)) or used != used:
        return "unknown_credit"
    return "cap" if used >= cap else None


def _credit():
    return apify.credit(sources.apify_token())


def _wait_for_scoring(wait, clock, poll, limit):
    """Until the meters that started after the sync have finished, or `limit` seconds. Two looks in a row must find
    them stopped: a batch that ends may start the next one a moment later."""
    started, idle = clock(), 0
    while clock() - started < limit:
        idle = idle + 1 if not scoring.is_fitting() else 0
        if idle >= 2:
            return True
        wait(poll)
    return not scoring.is_fitting()


# ---------- a run ----------

def start():
    """Start a scheduled run in the background. Returns "started", "already_running" or "disabled"."""
    global _running
    if not settings.current()["enabled"]:
        return "disabled"
    with _lock:
        if _running:
            return "already_running"
        _running = True
    try:
        state.note(last_attempt=timeutil.now_iso())
        threading.Thread(target=_run_and_finish, daemon=True, name="listlark-schedule").start()
    except BaseException:
        _running = False
        raise
    return "started"


def _run_and_finish():
    global _running
    try:
        run()
    finally:
        _running = False


def run(wait=time.sleep, clock=time.monotonic, poll=POLL, scoring_wait=SCORING_WAIT):
    """One whole run. It never raises: how it ended is kept in `last_run` and returned."""
    result = {"at": timeutil.now_iso(), "trigger": "schedule", "new": 0, "good": 0, "skipped_paid": None,
              "error": None}
    try:
        chosen = settings.current()
        unreadable = config.problem()
        if unreadable:
            raise ListlarkError("config_unreadable", **unreadable)
        roles = target_roles()
        if not roles:
            raise ListlarkError("no_roles")
        if sync.is_running():
            raise ListlarkError("sync_already_running")
        _sync_and_count(result, chosen, roles, wait, clock, poll, scoring_wait)
    except ListlarkError as e:
        result["error"] = e.code
    except Exception:  # noqa: BLE001 — a run must always leave how it ended
        logger.exception("The automatic sync failed")
        result["error"] = "unexpected"
    state.note(last_run=result)
    logger.info("Automatic sync: %d new, %d with a good fit%s%s", result["new"], result["good"],
                f", paid sources left out ({result['skipped_paid']})" if result["skipped_paid"] else "",
                f", {result['error']}" if result["error"] else "")
    return result


def _sync_and_count(result, chosen, roles, wait, clock, poll, scoring_wait):
    active = sources.active()
    paid = [name for name in active if name in sources.NEEDS_APIFY]
    reason = paid_decision(chosen["sources"], chosen["apify_monthly_cap"], bool(paid), _credit)
    result["skipped_paid"] = reason
    skip = tuple(paid) if reason else ()
    if active and all(name in skip for name in active):
        # every source that could run is a paid one, and this run leaves them out: nothing to search
        if reason == "free_only":
            raise ListlarkError("only_paid_sources")     # no run ever will, with these settings
        return
    outcome, status = sync.start(roles, skip=skip)
    if outcome == "already_running":
        raise ListlarkError("sync_already_running")
    if outcome != "started":
        raise ListlarkError("no_roles")
    result["at"] = status.get("started_at") or result["at"]
    while sync.status.get("state") == "syncing":
        wait(poll)
    if sync.status.get("state") == "error":
        error = sync.status.get("error")
        result["error"] = error.get("code") if isinstance(error, dict) and error.get("code") else "unexpected"
        return
    if not _wait_for_scoring(wait, clock, poll, scoring_wait):
        logger.info("Automatic sync: the AI meters are still at work; counting with what they have said so far")
    counted = notice.count_sync(result["at"], chosen["notify_min_fit"])
    result["new"], result["good"] = counted["new"], counted["good"]
    if chosen["notify"] and counted["good"]:
        notify.send(notify.text(counted["good"], counted["best"], language.current()))


# ---------- how it runs here, and what the page is shown ----------

def how_it_runs():
    """"service" (the macOS job, or the clock of a server that starts by itself and is always there), "while_open"
    (the clock of one started by hand) or "unavailable"."""
    if service_macos.installed_service():
        return "unavailable" if state.read()["job_error"] else "service"
    if not scheduler_running():
        return "unavailable"
    system = service.here() if service_login.in_background() else None
    return "service" if system is not None and system.serves_this_folder() else "while_open"


def describe(now=None):
    """The `schedule` of `GET /api/v1/settings`: the settings, and `last_run`, `next_run` (ISO, or None when it is
    switched off or cannot run here), `how` (see `how_it_runs`) and `notifications` ("system" or "none")."""
    chosen = settings.current()
    how = how_it_runs()
    upcoming = settings.next_slot(now or timeutil.now(), chosen) if how != "unavailable" else None
    return {**chosen, "last_run": state.read()["last_run"],
            "next_run": upcoming.isoformat(timespec="seconds") if upcoming else None, "how": how,
            "notifications": notify.channel()}


def settings_changed(changed):
    """The settings of the automatic sync have just been changed (`changed`: the ones that are different now)."""
    if set(changed) & set(TIMING_KEYS):
        state.note(armed_at=timeutil.now_iso())     # a time that has passed already is not a missed one
        job.update()


# ---------- the clock inside the server ----------

class Scheduler:
    """Starts a run when one is due. `clock`: the local moment now (an aware datetime); `launch`: what starts the run;
    `here`: whether this server is the one that keeps the times (not where the macOS job does)."""

    def __init__(self, clock=timeutil.now, launch=start, here=None, every=TICK):
        self.clock, self.launch, self.every = clock, launch, every
        self.here = here or (lambda: service_macos.installed_service() is None)

    def tick(self):
        """One look: starts the run if it is due. Returns what `launch` said, or None."""
        if not self.here() or is_running():
            return None
        kept = state.read()
        if settings.due(self.clock(), settings.current(), kept["last_attempt"], kept["armed_at"]) is None:
            return None
        return self.launch()

    def run_forever(self, stopped):
        while not stopped.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 — the clock must go on
                logger.exception("The clock of the automatic sync failed")
            stopped.wait(self.every)


def scheduler_running():
    return _scheduler is not None


def start_scheduler(scheduler=None):
    """Start the clock in the background, once. Returns the event that stops it."""
    global _scheduler
    if _scheduler is not None:
        return _scheduler[1]
    scheduler = scheduler or Scheduler()
    stopped = threading.Event()
    threading.Thread(target=scheduler.run_forever, args=(stopped,), daemon=True, name="listlark-scheduler").start()
    _scheduler = (scheduler, stopped)
    return stopped


def stop_scheduler():
    global _scheduler
    if _scheduler is not None:
        _scheduler[1].set()
        _scheduler = None


def server_started():
    """What the server does when it starts: the clock, and the macOS job brought in line with the settings."""
    start_scheduler()
    threading.Thread(target=job.update, daemon=True, name="listlark-schedule-job").start()
