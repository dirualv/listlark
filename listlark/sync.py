"""A sync: look for offers of the target roles in every source that is switched on, read each one, and keep the
recent ones that are worth showing.

    start(raw_roles)    start a sync in the background (one at a time)
    status              how it is going; the page asks for it while it waits

The automatic sync (`listlark.schedule`) starts the same sync, and may leave some sources out of it (`skip`: the paid
ones, when its settings say so); the page's own sync never leaves any out.

Every source is optional (`listlark.sources`): the ones that are switched off, or lack what they need, simply
contribute nothing. If one of them fails, the sync goes on with what the others found; only when nothing at all is
found does it end in an error, and then the list of the last sync is left as it was.

What a sync leaves in the state folder: the offers (`offers.json`), when each one was first seen, the descriptions
of the ones the AI meters may assess, the logos looked up, and whatever each source keeps for itself.

A source that is switched on but lacks its token or its mailbox cannot run. If none can, the sync ends saying what
is missing; if others can, it goes on and `offers.json` says which ones were left out (`skipped_sources`).
"""

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from . import config, jsonstore, log, paths, sources, timeutil
from .errors import ApifyError, MailError, ListlarkError
from .offers import dedupe, links, location, logos, readers
from .offers import roles as role_names
from .replies import runner as replies
from .scoring import runner
from .sources import apify, boards, email_alerts, google, linkedin

KEEP_FIRST_SEEN_DAYS = 60       # how long it is remembered when an offer was first seen
# What a sync takes from the ones before it, and writes again
KEPT = (paths.OFFERS, paths.DESCRIPTIONS, paths.FIRST_SEEN, paths.LOGOS, paths.COMPANIES, paths.LINKEDIN,
        paths.LINKEDIN_DATES)
# About how long each source takes to search, and reading the offers found afterwards, in seconds. Only for the
# percentage: what matters is how they compare, not the figures themselves
USUAL_SECONDS = {"boards": 600, "linkedin_apify": 300, "google_apify": 180, "email_alerts": 20}
READING_SECONDS = 60

logger = log.get("sync")

# state: idle | syncing | done | error.  error: None | {"code", "params"}.
# needs_apify_token: the searches through Apify could not run because its token is missing or not valid.
# progress, while syncing: {"phase": "searching" | "reading", "google_pages": pages of results read,
#   "done" and "total": company boards asked while searching, offers read while reading,
#   "linkedin_done" and "linkedin_total": LinkedIn searches, "percent": how far the whole sync has got, 0 to 99}
status = {"state": "idle", "progress": None, "started_at": None, "error": None, "needs_apify_token": False}
_lock = threading.Lock()


def is_running():
    return status["state"] == "syncing"


def percent(searched, read=0):
    """About how far a sync has got, from 0 to 99 (100 is for when it has ended).

    `searched`: {source: how much of its search is done, from 0 to 1}, with every source of the sync; `read`: how much
    of the reading of the offers is done, once they have been searched. The sources search at the same time, so the
    one with the most left to do sets the pace: the others being done does not bring the end any closer.
    """
    whole = max(USUAL_SECONDS[name] for name in searched)
    left = max(USUAL_SECONDS[name] * (1 - part) for name, part in searched.items())
    return min(99, int(100 * (whole - left + READING_SECONDS * read) / (whole + READING_SECONDS)))


def _part(done, total):
    """How much of something is done, from 0 to 1 (0 while it is not known how much there is)."""
    return min(1, done / total) if total else 0


def max_roles():
    """How many target roles a sync searches for, at most: each one is a search that may be paid for."""
    maximum = config.get("search.max_roles")
    if isinstance(maximum, int) and not isinstance(maximum, bool) and maximum > 0:
        return maximum
    return config.DEFAULTS["search"]["max_roles"]


def clean_roles(raw):
    """The target roles as they are searched: cleaned, without repeats (ignoring case) and not more than
    `max_roles`. A name without any letter or digit is not a role: every offer would be one of it. The page only
    takes the names that are searched (`checkRole`, in web/js/model.js)."""
    names = {}
    for role in raw if isinstance(raw, list) else []:
        name = role_names.clean_role(role)
        if 1 < len(name) <= 60 and re.search(r"[^\W_]", name):
            names.setdefault(name.lower(), name)
    return list(names.values())[:max_roles()]


def start(raw_roles, skip=()):
    """Start a sync for these roles in the background. `skip`: sources left out of this sync even if they are in use.

    Returns ("started" | "already_running" | "no_roles", a copy of the status).
    """
    roles = clean_roles(raw_roles)
    if not roles:
        return "no_roles", dict(status)
    with _lock:
        if status["state"] == "syncing":
            return "already_running", dict(status)
        before = dict(status)
        status.update(state="syncing", started_at=timeutil.now_iso(), error=None, needs_apify_token=False,
                      progress=None)
        snapshot = dict(status)
    try:
        threading.Thread(target=run, args=(roles, tuple(skip)), daemon=True, name="listlark-sync").start()
    except BaseException:
        # No thread, no sync: left as "syncing" it would stay so for ever, and no other could ever start
        with _lock:
            status.update(before)
        raise
    return "started", snapshot


def _unexpected(e):
    """An unexpected failure as an error to show and to store: its own words, without anything personal in the
    paths they may carry."""
    return {"code": "unexpected", "params": {"detail": log.private(e)}}


def _from_boards(roles, since, companies_file, progress, pace):
    """(offers of the companies' own job boards, how many boards could not be read, the error if it failed). If it
    fails, the rest goes on."""
    try:
        return (*boards.search(roles, since, companies_file, progress, pace=pace), None)
    except ListlarkError as e:
        logger.warning("The company job boards could not be searched: %s", e.code)
        return [], 0, e.as_dict()
    except Exception as e:  # noqa: BLE001
        logger.exception("The search in the company job boards failed")
        return [], 0, _unexpected(e)


def _from_linkedin(roles, token, progress):
    """(offers of LinkedIn's public search, summary for the page, records of everything it has found). If it fails,
    the rest goes on."""
    try:
        return linkedin.search(roles, token, paths.state_file(paths.LINKEDIN), progress)
    except Exception as e:  # noqa: BLE001
        logger.exception("The LinkedIn search failed")
        return [], {"new": 0, "offers": 0, "incomplete": True, "error": _unexpected(e)}, {}


def _date_mail_alerts(candidates, token):
    """The LinkedIn offers that only came in a mail alert do not say when they were published: Apify is asked for it,
    as for the rest of LinkedIn (never the user's account). What it says wins over the mail's guess. If it fails, the
    offers keep what the mail says. Without a `token` (LinkedIn is not searched this time), what it said before
    counts."""
    alone = {offer_id.split(":", 1)[1]: c for offer_id, c in candidates.items()
             if c["site"] == "linkedin" and "public" not in c and ":" in offer_id}
    if not alone:
        return
    try:
        known = linkedin.dates(list(alone), token, paths.state_file(paths.LINKEDIN_DATES))
    except Exception:  # noqa: BLE001 — a date that cannot be known must not stop the sync
        logger.exception("The dates of the LinkedIn mail alerts could not be asked for")
        return
    for number, when in known.items():
        if number in alone:
            alone[number].update(date=when["date"], posted_at=when["posted_at"])


def _from_email(roles, since):
    """(offers of the alerts that have arrived by mail, summary for the page). If the mailbox fails, the rest goes
    on."""
    account = sources.mail_account()
    try:
        found, sites = email_alerts.search(account["account"], account["password"], roles=roles, since=since)
        return found, {"sites": sites, "error": None}
    except MailError as e:
        return [], {"sites": {}, "error": e.as_dict()}
    except Exception as e:  # noqa: BLE001
        logger.exception("Reading the mail alerts failed")
        return [], {"sites": {}, "error": _unexpected(e)}


def _skipped():
    """The sources the user has switched on that cannot run, with what each one lacks: {name: "apify_token" |
    "mail_account"}."""
    lacking = {name: sources.missing(name) for name in sources.NAMES if sources.enabled(name)}
    return {name: what for name, what in lacking.items() if what}


def _nothing_found(google_error, linkedin_summary, email_summary, boards_error):
    """Why a sync that found nothing ended like that: the first failure among its sources (the ones that need an
    account first: theirs is the failure the user can do something about), or simply that there is no recent offer.
    The failures that are not the one reported are left in the log, by their code."""
    failures = [(name, error) for name, error in (
        ("google", google_error), ("linkedin", (linkedin_summary or {}).get("error")),
        ("email", (email_summary or {}).get("error")), ("boards", boards_error))
        if isinstance(error, dict) and error.get("code")]
    for name, error in failures[1:]:
        logger.warning("Sync: the %s source failed too: %s", name, error["code"])
    if not failures:
        return ListlarkError("no_recent_offers").as_dict()
    name, error = failures[0]
    logger.warning("Sync: nothing found, and the %s source failed: %s", name, error["code"])
    return error


def _credit(token):
    """What has been spent in Apify this month, or None: it is only a figure for the page, never worth a failure."""
    try:
        return apify.credit(token)
    except Exception:  # noqa: BLE001
        logger.warning("The Apify credit could not be asked")
        return None


def _last_list():
    """What the last sync left in `offers.json`, or {} if there is nothing usable."""
    last = jsonstore.read(paths.state_file(paths.OFFERS), {})
    return last if isinstance(last, dict) else {}


def _kept_from(last, roles, place, found, excluded):
    """The offers of the last list that `found` does not have and are still recent, without their `also_at` (which
    the dedupe works out again: what it had is returned apart, to be put back if nothing replaces it). Nothing is
    kept if the roles or the place where the user can work changed since (which of those offers would still match or
    fit cannot be known without their sources), nor from excluded companies."""
    offers = last.get("offers")
    if not isinstance(offers, list) or last.get("roles") != roles or last.get("location") != place:
        return [], {}
    found_ids = {o["id"] for o in found}
    kept, also_at = [], {}
    for o in offers:
        if not isinstance(o, dict) or not isinstance(o.get("id"), str) or o["id"] in found_ids:
            continue
        if not all(isinstance(o.get(k), str) for k in ("company", "title", "site", "location_fit")):
            continue
        if (not timeutil.is_recent(o.get("posted_date"), o.get("posted_at"))
                or links.is_excluded(o["company"], excluded)):
            continue
        o = dict(o)
        if isinstance(o.get("also_at"), list) and o["also_at"]:
            also_at[o["id"]] = o["also_at"]
        o.pop("also_at", None)
        kept.append(o)
    return kept, also_at


def _descriptions(offers, texts):
    """{offer id: description}, for the AI meters: of every offer they may assess (never one that does not fit by
    location), assessed already or not, and whether they are switched on or not: switching them on later, a new
    criterion or assessing again must not need another sync. An offer that this sync read without its description
    (`texts`; a mail alert does not bring it), or did not read, keeps the one that was saved."""
    saved = jsonstore.read(paths.state_file(paths.DESCRIPTIONS), {})
    saved = saved if isinstance(saved, dict) else {}
    found = {o["id"]: texts.get(o["id"]) or saved.get(o["id"]) for o in offers if o["location_fit"] != "no"}
    return {offer_id: text for offer_id, text in found.items() if isinstance(text, str)}


def run(roles, skip=()):
    """One whole sync for `roles` (already cleaned), without the sources of `skip`. It never raises: how it ended
    is left in `status`."""
    progress = {"phase": "searching", "google_pages": 0, "done": 0, "total": 0, "linkedin_done": 0, "linkedin_total": 0,
                "percent": 0}
    searched, noting = {}, threading.Lock()     # source → how much of its search is done, from 0 to 1
    needs_token = False

    def note(source=None, part=0, read=0, **changes):
        """Note how it is going (every source does, from its own threads). The percentage never goes back."""
        with noting:
            if source:
                searched[source] = max(searched[source], part)
            progress.update(changes)
            progress["percent"] = max(progress["percent"], percent(searched, read))
            status["progress"] = dict(progress)

    try:
        started = status["started_at"] = status["started_at"] or timeutil.now_iso()
        # With a settings file that cannot be read the defaults are in force, and those could switch on sources
        # the user had switched off: nothing is contacted until it is corrected
        unreadable = config.problem()
        if unreadable:
            raise ListlarkError("config_unreadable", **unreadable)
        for name in KEPT:                   # a file that cannot be read is said now: what is found needs all of them
            jsonstore.read_bytes(paths.state_file(name))
        location.check_profile()            # before anything is searched (and paid for), not after
        place = location.fingerprint()      # noted before anything is read: it may change while the sync runs
        since = timeutil.first_day()        # for the sources that only know of days; the time is looked at in the end
        active, skipped = [name for name in sources.active() if name not in skip], _skipped()
        if not active:
            if not skipped:
                raise ListlarkError("no_sources")
            needs_token = "apify_token" in skipped.values()
            raise ListlarkError("apify_token_missing" if needs_token else "mail_account_missing")
        if skipped:
            logger.info("Sync: switched on but left out, for lack of %s",
                        ", ".join(f"{what} ({name})" for name, what in skipped.items()))
        token = sources.apify_token()
        companies_file = paths.state_file(paths.COMPANIES)

        # At the same time: Google, the companies' own boards, LinkedIn and the mailbox
        searched.update(dict.fromkeys(active, 0))
        with ThreadPoolExecutor(4) as executor:
            def search_in(source, search, *arguments):
                future = executor.submit(search, *arguments)
                # However it ends (a failure too), there is nothing left to wait for from this source
                future.add_done_callback(lambda _: note(source, 1))
                return future

            searching = {}
            if "google_apify" in active:
                searching["google"] = search_in(
                    "google_apify", google.search, roles, token,
                    lambda done, total: note("google_apify", _part(done, total), google_pages=done))
            if "boards" in active:
                searching["boards"] = search_in(
                    "boards", _from_boards, roles, since, companies_file,
                    lambda done, total: note(done=done, total=total), lambda part: note("boards", part))
            if "linkedin_apify" in active:
                searching["linkedin"] = search_in(
                    "linkedin_apify", _from_linkedin, roles, token,
                    lambda done, total: note("linkedin_apify", _part(done, total), linkedin_done=done,
                                             linkedin_total=total))
            if "email_alerts" in active:
                searching["email"] = search_in("email_alerts", _from_email, roles, since)

            results, incomplete, google_error = [], False, None
            if "google" in searching:
                try:
                    results, incomplete = searching["google"].result()
                except ApifyError as e:         # at least, what the other sources find
                    results, incomplete, google_error, needs_token = [], True, e.as_dict(), e.key_problem
                except Exception as e:  # noqa: BLE001
                    logger.exception("The Google search failed")
                    results, incomplete, google_error = [], True, _unexpected(e)
            direct, unread, boards_error = searching["boards"].result() if "boards" in searching else ([], 0, None)
            from_linkedin, linkedin_summary, public = (
                searching["linkedin"].result() if "linkedin" in searching
                else ([], None, linkedin.found_before(paths.state_file(paths.LINKEDIN))))
            from_mail, email_summary = searching["email"].result() if "email" in searching else ([], None)

        if not results and not direct and not from_linkedin and not from_mail:
            # The list of the last sync is not overwritten because of a search that found nothing
            error = _nothing_found(google_error, linkedin_summary, email_summary, boards_error)
            status.update(state="error", error=error,
                          needs_apify_token=needs_token or error.get("code") in ApifyError.KEY_CODES)
            return

        candidates, excluded, odd = {}, links.excluded_keys(), 0
        for r in results:
            try:
                c = links.identify(r["url"], excluded)
            except (ValueError, TypeError, AttributeError):     # an address nobody can make sense of
                c, odd = None, odd + 1
            if c:
                c = candidates.setdefault(c["id"], {**c, "listed_title": r["title"], "roles": []})
                if r["role"] not in c["roles"]:
                    c["roles"].append(r["role"])
        if odd:
            logger.warning("Sync: %d results of the Google search have an address that cannot be read", odd)
        try:
            boards.note_companies(companies_file, candidates.values())
        except Exception:  # noqa: BLE001 — only a note for the next sync
            logger.exception("The companies found could not be noted down")
        # An offer that had already come up is merged, and what came first wins: of LinkedIn, what the search brings
        # (the date and the description) over what the mail brings (the work mode and the logo: the reader of
        # LinkedIn offers uses both)
        for found in [*direct, *from_linkedin, *from_mail]:
            c = candidates[found["id"]] = {**found, **candidates.get(found["id"], {})}
            c["roles"] = list(dict.fromkeys([*c["roles"], *found["roles"]]))
        for offer_id, c in candidates.items():      # from an alert, but the search found it for another role
            if c["site"] == "linkedin" and "public" not in c and offer_id in public:
                c["public"] = public[offer_id]
        _date_mail_alerts(candidates, token if "linkedin_apify" in active else "")

        published, closed = readers.complete_all(
            list(candidates.values()),
            lambda done, total: note(read=_part(done, total), phase="reading", done=done, total=total))
        published = [o for o in published if not links.is_excluded(o["company"], excluded)]
        texts = {o["id"]: o.pop("description") for o in published}
        # What counts is when it was published (or republished), not when the mail arrived: within the allowed age,
        # by the hour if it is known. If not even the day is known, it stays, to be checked
        all_recent = [o for o in published if timeutil.is_recent(o["posted_date"], o["posted_at"])]
        # An automatic sync that left sources out must not take their offers off the list: what the last list had
        # and this sync did not find stays while it is still recent, whatever source found it (that is not kept),
        # until the page's sync replaces the list
        last = _last_list() if skip else {}
        kept, kept_also_at = _kept_from(last, roles, place, all_recent, excluded) if skip else ([], {})
        recent = dedupe.without_duplicates(all_recent + kept)
        for o in recent:
            if not o["also_at"] and o["id"] in kept_also_at:
                o["also_at"] = kept_also_at[o["id"]]

        # Everything that is paid for in Apify is over by now. Asked before anything is written: this last request
        # is only a figure for the page, and must not get in the way of what has been found
        uses_apify = bool(token) and any(name in active for name in sources.NEEDS_APIFY)
        credit = _credit(token) if uses_apify else None
        if skip:        # what the sources left out said last time is still what the page should show about them
            credit = credit if credit is not None else last.get("apify_credit")
            linkedin_summary = linkedin_summary if linkedin_summary is not None else last.get("linkedin")

        logos_file = paths.state_file(paths.LOGOS)
        saved_logos = jsonstore.read(logos_file, {})
        saved_logos = saved_logos if isinstance(saved_logos, dict) else {}
        logos.fill(recent, saved_logos)
        jsonstore.write(logos_file, saved_logos)

        first_seen_file = paths.state_file(paths.FIRST_SEEN)
        first_seen = jsonstore.read(first_seen_file, {})
        first_seen = {k: v for k, v in first_seen.items() if isinstance(v, str)} if isinstance(first_seen, dict) else {}
        first_time = not first_seen     # the first time all of them would be new: none is flagged
        for o in recent:
            o["is_new"] = first_seen.setdefault(o["id"], started) == started and not first_time
        limit = (timeutil.now() - timedelta(days=KEEP_FIRST_SEEN_DAYS)).isoformat(timespec="seconds")
        first_seen = {k: v for k, v in first_seen.items() if v >= limit or k in candidates}

        descriptions = _descriptions(recent, texts)
        # The offers first: if anything after them fails, the list is already the new one
        jsonstore.write(paths.state_file(paths.OFFERS), {
            "updated_at": started, "roles": roles, "location": place, "offers": recent, "closed_count": closed,
            "too_old_count": len(published) - len(all_recent), "max_age_hours": timeutil.max_age_hours(),
            "incomplete": incomplete, "google_error": google_error, "unread_boards": unread,
            "boards_error": boards_error, "email": email_summary, "linkedin": linkedin_summary, "apify_credit": credit,
            "synonyms": {role: role_names.names(role)[1:] for role in roles}, "sources": list(active),
            "skipped_sources": skipped})
        jsonstore.write(paths.state_file(paths.DESCRIPTIONS), descriptions)
        jsonstore.write(first_seen_file, first_seen)
        logger.info("Sync: %d offers shown, %d closed, %d too old, from %s%s", len(recent), closed,
                    len(published) - len(all_recent), ", ".join(active), " (incomplete)" if incomplete else "")
        runner.after_sync()
        status.update(state="done", error=None, needs_apify_token=needs_token)
    except ListlarkError as e:
        logger.warning("Sync: %s", e.code)
        status.update(state="error", error=e.as_dict(),
                      needs_apify_token=needs_token or (isinstance(e, ApifyError) and e.key_problem))
    except Exception as e:  # noqa: BLE001 — whatever fails is shown to the user
        logger.exception("The sync failed")
        status.update(state="error", error=_unexpected(e))
    finally:
        status["progress"] = None
        _look_for_replies()


def _look_for_replies():
    """The replies of employers are looked for after every sync that has run (one that found nothing included: the
    mail may still hold an answer), in the background, without making the sync any longer. Not with a settings file
    that cannot be read: nothing is contacted until it is corrected."""
    try:
        if status["state"] in ("done", "error") and (status.get("error") or {}).get("code") != "config_unreadable":
            replies.after_sync()
    except Exception:  # noqa: BLE001 — the offers are what the sync is for
        logger.exception("The replies could not be looked for")
