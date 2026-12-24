"""Search LinkedIn's public job search, without signing in to any account, for the offers of the target roles
published since the last time.

It cannot be done with the user's own account: LinkedIn forbids it and may close the account. And the public search
answers "too many requests" (error 429) to a computer that asks it directly. So Apify does it from its connections,
with a reader from its store: https://apify.com/valig/linkedin-jobs-scraper ($0.0004 per offer and $0.001 per search
on the free plan, with limited permissions: it cannot touch anything else in the Apify account). It finds nearly the
same offers, with the same date, description and salary, as the most used reader of that store, which costs five
times as much. It does not bring the company logo: the logo is asked for afterwards, only for the companies that do
not have one yet, from an even cheaper reader (LOGO_ACTOR, about $0.0001 per offer), which returns the one LinkedIn
shows for an offer number. The same reader is asked when the offers that only arrived in a mail alert were published:
LinkedIn's mails do not say it (`dates`).

Without a session LinkedIn does not understand abbreviations and does not personalise. So each role is searched with
its full name and its other names (`listlark.offers.roles`), and the reader only keeps the offers that have one of
them in the title: the ones that only name it in the description are not paid for. The search covers the whole place
of the settings (a country, usually), because without a session LinkedIn does not filter by remote, hybrid or on
site: that is decided later, from the description.

So that no offer is paid for twice, each role is only searched since the last time it was searched (with a margin),
skipping the offers already found, which are kept in the state file until they are older than the allowed age. The
first time, and when the place changes or the allowed age grows, the whole allowed age is searched and it takes
longer: what there is no time for is searched in the next sync. LinkedIn only gives the day of publication, but it
also says "2 hours ago": with that the time is known.
"""

import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from .. import config, jsonstore, log, text, timeutil
from ..errors import ApifyError
from ..offers import links, places
from ..offers import roles as role_names
from . import apify

ACTOR = "valig~linkedin-jobs-scraper"
PARALLEL = 4                    # searches at a time: Apify's free plan allows 5, and one is the Google search
MAX_SECONDS = 840               # how long LinkedIn is waited for in each sync
MAX_PER_SEARCH = 400            # offers of each role in each search, at most
MAX_SPEND = 0.2                 # dollars per search, just in case (400 offers are $0.16)
OVERLAP = 2 * 3600              # seconds of the previous search that are repeated, in case LinkedIn showed some late
REPEAT_AFTER = 30 * 60          # seconds: a role searched more recently is not searched again
FIELDS = "id,title,companyName,location,postedDate,postedTimeAgo,descriptionHtml,description,salary"
# Brings the company logo from the number of an offer, in a few seconds. Its links to media.licdn.com do not
# expire. Like the other reader: no LinkedIn account, limited permissions in Apify
LOGO_ACTOR = "kaix~linkedin-jobs-scraper"
MAX_LOGOS = 300                 # companies per sync
LOGO_SECONDS = 180
MAX_DATES = 300                 # offers per sync whose date is asked for (see `dates`)
DATES_SECONDS = 180
KEEP_DATES_DAYS = 14            # what LinkedIn said of an offer's date is kept this long: it is never paid for twice

logger = log.get("sources.linkedin")


def query(role):
    """What LinkedIn is asked for a role: '"Marketing Manager" OR "Head of Marketing" OR …'."""
    return " OR ".join(f'"{name}"' for name in role_names.names(role))


def _titles(role):
    """For the reader to keep only the offers with the role in the title: its names in lower case, also with spaces
    instead of hyphens ("front desk agent" for "Front-desk Agent")."""
    names = role_names.names(role)
    return list(dict.fromkeys(v for name in names for v in (name.lower(), name.lower().replace("-", " "))))


# What every record of an offer has (see _storable): the readers of the offers count on it
_RECORD_TEXTS = ("title", "company", "place", "date", "salary_text", "description")


def _is_text(value):
    return isinstance(value, str)


def _is_record(value):
    return (isinstance(value, dict) and all(isinstance(value.get(key), str) for key in _RECORD_TEXTS)
            and all(isinstance(v, str) for v in value.values()))


def _load(path):
    """{"place", "max_age": where the searches looked and how far back (seconds), "searches": {query: when it was
    searched completely}, "attempts": {query: when a search of it was started}, "offers": {LinkedIn number: what is
    kept of the offer}}

    Whatever in the file does not have that shape is left out: a file that has been damaged must not make every
    sync fail."""
    data = jsonstore.read(path, None)
    data = data if isinstance(data, dict) else {}

    def table(key, fits):
        found = data.get(key)
        return {k: v for k, v in found.items() if fits(v)} if isinstance(found, dict) else {}

    max_age = data.get("max_age")
    return {"place": data.get("place"), "max_age": max_age if isinstance(max_age, (int, float)) else 0,
            "searches": table("searches", _is_text), "attempts": table("attempts", _is_text),
            "offers": table("offers", _is_record)}


def _recent(saved):
    """{offer id: its record} of the offers saved that are still within the allowed age."""
    return {f"linkedin:{number}": o for number, o in saved["offers"].items()
            if timeutil.is_recent(o["date"], o.get("posted_at", ""))}


def found_before(path):
    """The records `search` would give of the offers of earlier searches, for a sync that does not search LinkedIn."""
    return _recent(_load(path))


def _start(actor_input, token, deadline, stop):
    """Start the reader, or None if it could not. If Apify is busy with other searches (the free plan only allows 5
    at a time), wait for one of them to end."""
    while not stop() and time.monotonic() < deadline - 90:      # with less time it would find next to nothing
        try:
            seconds = int(deadline - time.monotonic())
            return apify.call("POST", f"/v2/acts/{ACTOR}/runs?timeout={seconds}&maxTotalChargeUsd={MAX_SPEND}", token,
                              actor_input)
        except ApifyError as e:
            busy = re.search(r"concurren|parallel|memory|at the same time", str(e.params.get("detail", "")), re.I)
            if e.key_problem or not busy:
                raise
            time.sleep(15)
    return None


def _search_role(role, place, seconds_back, skip, token, deadline, stop, unfinished=None):
    """(offers LinkedIn has found, whether the search got to the end). `stop()` says whether to give up. When the
    search does not finish, how it ended is added to the list `unfinished`."""
    actor_input = {"keywords": query(role)}
    if place:
        actor_input["location"] = place
    actor_input.update({"urlParam": [{"key": "f_TPR", "value": f"r{seconds_back}"}], "limit": MAX_PER_SEARCH,
                        "titleInclude": _titles(role), "skipJobId": skip})
    run = _start(actor_input, token, deadline, stop)
    if not run:
        return [], False
    while run.get("status") in ("READY", "RUNNING", "TIMING-OUT", "ABORTING"):
        if stop() or time.monotonic() > deadline + 60:
            try:
                apify.call("POST", f"/v2/actor-runs/{run['id']}/abort", token)
            except ApifyError:
                pass
            break
        run = apify.call("GET", f"/v2/actor-runs/{run['id']}?waitForFinish=20", token)
    found = apify.call("GET", f"/v2/datasets/{run['defaultDatasetId']}/items?clean=true&format=json&fields={FIELDS}",
                       token)
    if run.get("status") != "SUCCEEDED":
        # Which role it was stays out of the log, unless details are asked for: it says what the user is looking for
        logger.debug("LinkedIn, %s: the search did not finish (%s: %s)", role, run.get("status"),
                     run.get("statusMessage"))
        if unfinished is not None:
            unfinished.append(str(run.get("status"))[:40])
    return found, run.get("status") == "SUCCEEDED" and len(found) < MAX_PER_SEARCH


def _by_numbers(numbers, fields, token, seconds):
    """What LOGO_ACTOR finds for some LinkedIn offer numbers: the items of its run, with only `fields`."""
    run = apify.call("POST", f"/v2/acts/{LOGO_ACTOR}/runs?timeout={seconds}&maxTotalChargeUsd=0.05", token,
                     {"jobIds": numbers})
    while run.get("status") in ("READY", "RUNNING"):
        run = apify.call("GET", f"/v2/actor-runs/{run['id']}?waitForFinish=20", token)
    return apify.call("GET", f"/v2/datasets/{run['defaultDatasetId']}/items?clean=true&format=json&fields={fields}",
                      token)


def _fill_logos(saved, token, fetch):
    """Give a logo to the saved offers without one: the logo of another offer of the same company or, if there is
    none and `fetch` is true, the one LOGO_ACTOR brings when asked for one offer of each company. An empty "logo": it
    was asked for and there is none; no "logo": it has not been asked for yet."""
    def company(o):
        return text.norm(o["company"])

    known = {company(o): o["logo"] for o in saved["offers"].values() if o.get("logo")}
    missing = {}        # company → number of one of its offers
    for number, o in saved["offers"].items():
        if "logo" not in o:
            if company(o) in known:
                o["logo"] = known[company(o)]
            else:
                missing.setdefault(company(o), number)
    numbers = list(missing.values())[:MAX_LOGOS]
    if not fetch or not numbers:
        return
    try:
        fetched = _by_numbers(numbers, "jobId,companyLogoUrl", token, LOGO_SECONDS)
        logos = {str(i.get("jobId")): str(i.get("companyLogoUrl") or "") for i in fetched}
    except ApifyError as e:         # without a logo the page shows the initial: nothing to stop for
        logger.warning("LinkedIn logos: could not be asked for (%s)", e.code)      # not Apify's own words
        return
    except Exception as e:  # noqa: BLE001 — nor for an answer that is not what was expected, or anything else
        logger.warning("LinkedIn logos: could not be read (%s)", type(e).__name__)
        logger.debug("LinkedIn logos: %r", e)
        return
    for number in numbers:
        if number in logos:         # if it has not come back, it is asked for again next time
            logo = logos[number] if logos[number].startswith("https://media.licdn.com/") else ""
            for o in saved["offers"].values():
                if "logo" not in o and company(o) == company(saved["offers"][number]):
                    o["logo"] = logo


_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}


def _posted_at(ago, when):
    """"2 hours ago" (or "Reposted 2 hours ago"), seen at `when` (ISO) → when it was published (ISO), or "" if it does
    not say.

    LinkedIn rounds down: "2 hours ago" is between 2 and 3 hours before. With days or weeks the time is not known, but
    it is known that it was at least that long ago: "1 day ago" is already more than 24 hours old."""
    m = re.search(r"\b(\d+|an?)\s+(second|minute|hour|day|week|month)s?\s+ago\b", str(ago or ""), re.I)
    if not m:
        return when if re.search(r"\bjust now\b|\bmoments? ago\b", str(ago or ""), re.I) else ""
    count = int(m[1]) if m[1].isdigit() else 1
    try:
        moment = datetime.fromisoformat(when) - timedelta(seconds=count * _SECONDS[m[2].lower()])
        return moment.isoformat(timespec="seconds")
    except (ValueError, TypeError):
        return ""


def _is_date(value):
    return isinstance(value, dict) and all(isinstance(value.get(k), str) for k in ("date", "posted_at", "asked_at"))


def _dated(item, when):
    """What LOGO_ACTOR says of when an offer was published (or republished), read at `when` → {"date", "posted_at"}
    ("" what it does not say). "postedDate" is a day or an exact moment; "postedTimeAgo" ("2 hours ago") gives the
    time when the day is all there is."""
    day, moment = timeutil.parse_moment(item.get("postedDate"))
    ago = _posted_at(item.get("postedTimeAgo"), when)
    return {"date": day or timeutil.parse_moment(ago)[0], "posted_at": moment or ago}


def dates(numbers, token, path):
    """When the offers with these LinkedIn numbers were published: {number: {"date": "YYYY-MM-DD", "posted_at": ISO
    or ""}}, only for the ones LinkedIn says it of.

    For the offers that only arrived in a mail alert: LinkedIn's mails do not say it, and the offer's page only says
    it to whoever is signed in (and the user's account is never used). LOGO_ACTOR reads the public page of an offer by
    its number, and is asked once per offer: what it said, also that it said nothing, is kept in `path` for
    KEEP_DATES_DAYS days. An offer that does not come back is asked for again next time. If Apify fails, nothing is
    raised: the offers keep what the mail says. Without a `token` nobody is asked: only what is saved counts."""
    now = timeutil.now_iso()
    limit = (timeutil.now() - timedelta(days=KEEP_DATES_DAYS)).isoformat(timespec="seconds")
    found = jsonstore.read(path, None)
    saved = {k: v for k, v in found.items() if _is_date(v) and v["asked_at"] >= limit} if isinstance(found, dict) \
        else {}
    changed = found is not None and saved != found      # nothing to write when there was no file yet
    wanted = list(dict.fromkeys(str(n) for n in numbers if re.fullmatch(r"\d+", str(n))))
    missing = [n for n in wanted if n not in saved][:MAX_DATES]
    if missing and token:
        try:
            items = _by_numbers(missing, "jobId,postedDate,postedTimeAgo", token, DATES_SECONDS)
            told = {str(i.get("jobId")): _dated(i, now) for i in items if isinstance(i, dict)}
        except ApifyError as e:
            logger.warning("LinkedIn dates: could not be asked for (%s)", e.code)      # not Apify's own words
            told = {}
        except Exception as e:  # noqa: BLE001 — nor for an answer that is not what was expected, or anything else
            logger.warning("LinkedIn dates: could not be read (%s)", type(e).__name__)
            logger.debug("LinkedIn dates: %r", e)
            told = {}
        for number in missing:
            if number in told:
                saved[number] = {**told[number], "asked_at": now}
                changed = True
        logger.info("LinkedIn: the date of %d offers of the mail alerts was asked for, %d came back with one",
                    len(missing), sum(1 for n in missing if n in told and told[n]["date"]))
    if changed:
        jsonstore.write(path, saved)
    return {n: {"date": saved[n]["date"], "posted_at": saved[n]["posted_at"]} for n in wanted
            if n in saved and saved[n]["date"]}


def _storable(o, role, when):
    """What is kept of each offer: what is needed to show it without reading its page, and to assess it."""
    return {"title": text.clean(o.get("title")), "company": text.clean(o.get("companyName")),
            "place": str(o.get("location") or ""), "date": str(o.get("postedDate") or "")[:10],
            "posted_at": _posted_at(o.get("postedTimeAgo"), when), "salary_text": str(o.get("salary") or ""),
            "description": text.html_to_text(o.get("descriptionHtml") or o.get("description")),
            "role": role, "seen_at": when}


def search(roles, token, path, progress=lambda done, total: None):
    """(candidates to be read, summary for the page, records of every offer found)

    The candidates are the offers of the roles published within the allowed age: the ones found this time and the
    ones of earlier searches. The summary: {"new": the ones found this time, "offers": all of them, "incomplete":
    whether some role could not be searched to the end (it is finished next time), "error": why it could not be
    searched, as {"code", "params"}, or None}. The records (offer id → what is known about it) also cover the offers
    without the role in the title: if one of them arrives in an alert, they give it its date and its description.
    Apify failures are not raised: if LinkedIn fails, the sync goes on with the rest.
    """
    failed = threading.Event()          # Apify will not go on (token, credit)
    saved = _load(path)
    now, max_age = timeutil.now(), timeutil.max_age_hours() * 3600
    place = places.source_setting("linkedin_apify", "location")         # the settings, or what the choices say
    if place != saved["place"] or max_age > saved["max_age"]:
        saved["searches"] = {}          # they did not look there, or not so far back
    saved.update(place=place, max_age=max_age)
    # The ones that are not recent any more are forgotten (if an offer does not say its date, when it was found counts)
    saved["offers"] = {k: v for k, v in saved["offers"].items() if (v.get("date") or v.get("seen_at"))
                       and timeutil.is_recent(v.get("date") or v["seen_at"][:10], v.get("posted_at", ""))}
    expired = timeutil.cutoff().isoformat(timespec="seconds")
    for key in ("searches", "attempts"):
        saved[key] = {q: v for q, v in saved[key].items() if v >= expired}

    pending = []
    for role in roles:
        try:
            ago = (now - datetime.fromisoformat(saved["searches"][query(role)])).total_seconds()
        except (KeyError, ValueError, TypeError):
            ago = max_age           # never searched (or longer ago than the allowed age)
        if ago >= REPEAT_AFTER:
            pending.append((role, int(min(max_age, ago + OVERLAP))))
    # First the ones not tried for longest: the first time (the whole allowed age) there is no time for all of them,
    # and otherwise the first ones would always take it
    pending.sort(key=lambda p: saved["attempts"].get(query(p[0]), ""))

    summary = {"new": 0, "offers": 0, "incomplete": False, "error": None}
    lock, done, deadline = threading.Lock(), 0, time.monotonic() + MAX_SECONDS
    unfinished, odd = [], 0     # how the searches that did not get to the end ended; offers that were not understood
    skip = list(saved["offers"])
    progress(0, len(pending))

    def one(role, seconds_back):
        nonlocal done, odd
        started, found, complete = timeutil.now_iso(), [], False
        try:
            try:
                if not failed.is_set():
                    with lock:
                        saved["attempts"][query(role)] = started
                    found, complete = _search_role(role, place, seconds_back, skip, token, deadline, failed.is_set,
                                                   unfinished)
                    if not isinstance(found, list):
                        found, complete = [], False
            except ApifyError as e:
                with lock:
                    summary["error"] = summary["error"] or e.as_dict()
                if e.stops_everything:
                    failed.set()        # the other searches would fail the same way
            except Exception as e:  # noqa: BLE001 — a role that fails must not bring down the others
                unfinished.append(type(e).__name__)
                logger.debug("LinkedIn, %s: %r", role, e)
            with lock:
                for o in found:
                    try:        # one offer that is not what was expected must not cost the others, which are paid for
                        number = str(o.get("id") or "")
                        if re.fullmatch(r"\d+", number) and o.get("title") and number not in saved["offers"]:
                            saved["offers"][number] = _storable(o, role, started)
                            summary["new"] += 1
                    except Exception:  # noqa: BLE001
                        odd += 1
        finally:
            with lock:
                if complete:
                    saved["searches"][query(role)] = started
                else:
                    summary["incomplete"] = True
                done += 1
                progress(done, len(pending))

    with ThreadPoolExecutor(PARALLEL) as executor:
        for p in pending:
            executor.submit(one, *p)
    if unfinished:
        logger.warning("LinkedIn: searches that did not finish: %d (%s)", len(unfinished),
                       ", ".join(f"{n} {how}" for how, n in sorted(Counter(unfinished).items())))
    if odd:
        logger.warning("LinkedIn: %d of the offers found could not be understood and were left out", odd)
    # What has been found is paid for: it is kept before anything else can go wrong
    if pending:
        jsonstore.write(path, saved)
    before = json.dumps(saved, sort_keys=True)
    _fill_logos(saved, token, config.flag("sources.linkedin_apify.fetch_logos") and not failed.is_set())
    if json.dumps(saved, sort_keys=True) != before:
        jsonstore.write(path, saved)

    # Only the ones with one of the current roles (or of their other names) in the title: the Apify reader already
    # keeps only those, but it looks at loose words, and "Regional Sales Manager" is not "Regional Manager"
    candidates, records = [], _recent(saved)
    for offer_id, o in records.items():
        own = [r for r in roles if role_names.matches(o["title"], r)]
        c = own and links.identify(f"https://www.linkedin.com/jobs/view/{offer_id.partition(':')[2]}/")
        if c:
            candidates.append({**c, "listed_title": o["title"], "roles": own, "searched_roles": roles, "public": o})
    summary["offers"] = len(candidates)
    logger.info("LinkedIn: %d new offers, %d candidates, %d searches%s", summary["new"], len(candidates), len(pending),
                " (incomplete)" if summary["incomplete"] else "")
    return candidates, summary, records
