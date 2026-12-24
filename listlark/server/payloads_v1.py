"""The answers of the neutral API (`/api/v1`): what the app knows, as data for a page in any language.

Nothing here is a sentence. Names are English, in snake_case. Whatever a person has to read is said with a code and
its details, and the page puts it into words in the language of its reader:

    an error                        {"code": "http_error", "params": {"status": 503}}
    why an offer may not fit        {"code": "not_in_target_cities", "params": {"cities_neg": "Lisbon or Porto", …}}
    a job site, a work mode         "greenhouse", "remote"
    where a posting was read from   "page_title"

Every answer has a fixed shape: each key is always there, with the kind of value the page expects, whatever the
files of the state folder hold (they are not taken on trust: a value of another kind counts as missing). The only
keys that come and go are the `fit`, the `reputation`, the `criteria` and the `salary_lookup` of an offer, which are
there once the AI meters have looked at it.

This module only gives shape. It does not start anything and does not look at how a sync or the AI meters are doing:
whoever calls it passes their state and results in.
"""

import math

from .. import config, jsonstore, log, paths, sources, timeutil, urls
from ..errors import ReadError, ListlarkError
from ..offers import links, places

# The company job boards that are read directly, and the job sites whose alerts are read from the mailbox, in the
# order they are listed
BOARD_SITES = ("ashby", "greenhouse", "recruitee")
ALERT_SITES = ("linkedin", "wellfound", "joppy")

# How the user calls their own places: the `labels` of the location profile of the settings
LABELS = ("home", "region", "cities_neg")

# What the AI meters say (see `listlark.scoring`): the parts of a fit and of a reputation, why a result might be worth
# assessing again, the level of a criterion and what the pay of an offer rests on
FIT_SECTIONS = ("skills", "role", "seniority", "sector")
REPUTATION_SECTIONS = ("treatment", "stability", "pay", "hiring")
OUTDATED_REASONS = ("language", "profile", "criterion")
LEVELS = ("high", "medium", "low")
SALARY_BASES = ("offer", "company", "market", "unknown")

_PROGRESS_COUNTS = ("google_pages", "done", "total", "linkedin_done", "linkedin_total", "percent")
_POSTING_TEXTS = ("company", "title", "location", "work_mode")
_BATCH_KINDS = ("offers", "companies", "salaries")      # what a batch of the meters is made of


# ---------- the answers that say no ----------

def refused(code, **params):
    """What to answer when something cannot be done: its code and its details, as in `error`."""
    return {"error": {"code": code, "params": params}}


def settings_problem():
    """None, or what to answer while a settings file is there but cannot be read: nothing may be written to the
    settings then (it would be written over what the user has in that file)."""
    problem = config.problem()
    return (500, refused("config_unreadable", **problem)) if problem else None


# ---------- values of the kind the page expects ----------

def _text(value):
    """A text, or "" for anything else."""
    return value if isinstance(value, str) else ""


def _texts(value):
    """A list of texts: its texts, or [] if it is anything else."""
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _number(value):
    """A number, or None for anything else. True and false are not numbers, and neither is what JSON cannot carry
    (an infinite, or the "not a number" a file may hold)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if isinstance(value, int) or math.isfinite(value) else None


def _count(value):
    """How many of something: a whole number from zero up, or 0 for anything else."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _text_or_none(value):
    """A text that is not empty, or None."""
    return value if isinstance(value, str) and value else None


# ---------- errors ----------

def _params(params):
    """The details of an error as JSON can carry them: texts, numbers, true, false and null stay as they are, and
    anything else is written out."""
    if not isinstance(params, dict):
        return {}
    return {str(name): value if value is None or isinstance(value, (str, bool)) or _number(value) is not None
            else str(value) for name, value in params.items()}


def error(e):
    """An error as it goes out: {"code", "params"}, or None when there is none.

    `e`: a `ListlarkError`, its stored form ({"code", "params"}) or None. Any other exception is something nobody
    foresaw: it goes out as `unexpected`, with its own words as the detail and without the folders of this computer
    in them.
    """
    if isinstance(e, ListlarkError):
        return {"code": e.code, "params": _params(e.params)}
    if isinstance(e, dict):
        code = e.get("code")
        return {"code": code, "params": _params(e.get("params"))} if isinstance(code, str) and code else None
    if isinstance(e, BaseException):
        return {"code": "unexpected", "params": {"detail": log.private(e) or type(e).__name__}}
    return None


# ---------- how a sync is going ----------

def sync_status(status):
    """How the sync is going, from the status kept by `listlark.sync`.

    {"state": "idle" | "syncing" | "done" | "error", "started_at": the moment (ISO) or None, "error": an error or
    None, "needs_apify_token": the searches through Apify could not run because its token is missing or not valid,
    "progress": None or, while syncing, {"phase": "searching" | "reading", "google_pages": pages of results read,
    "done" and "total": company boards asked while searching and offers read while reading, "linkedin_done" and
    "linkedin_total": LinkedIn searches, "percent": how far the whole sync has got, from 0 to 99}}
    """
    progress = status.get("progress")
    if isinstance(progress, dict):
        progress = {"phase": progress.get("phase"), **{key: _count(progress.get(key)) for key in _PROGRESS_COUNTS}}
    else:
        progress = None
    return {
        "state": status.get("state"),
        "started_at": status.get("started_at"),
        "progress": progress,
        "error": error(status.get("error")),
        "needs_apify_token": bool(status.get("needs_apify_token")),
    }


# ---------- offers ----------

def salary(value):
    """A salary as data (see `listlark.salary`): {"min", "max", "currency", "period"}, with "only" ("min" or "max")
    when the offer gives that end alone, or {"text"} when the site publishes something that is not a figure, or None.
    How it is written (thousands, symbols, "per month") is for the page to decide."""
    if not isinstance(value, dict):
        return None
    if "text" in value:
        return {"text": value["text"]} if _text(value["text"]) else None
    low, high = _number(value.get("min")), _number(value.get("max"))
    if low is None or high is None:
        return None
    return {"min": low, "max": high, "currency": _text(value.get("currency")), "period": _text(value.get("period")),
            **({"only": value["only"]} if value.get("only") in ("min", "max") else {})}


def location_labels():
    """How the user calls their own places, to word with them why an offer may not fit: {"home", "region",
    "cities_neg"}. `cities_neg` is the form that completes "not in …". A name the location profile of the settings
    does not give is None: the page then says it in its own generic words ("your country")."""
    own = config.get("search.location.labels")
    own = own if isinstance(own, dict) else {}
    return {name: own[name] if isinstance(own.get(name), str) and own[name] else None for name in LABELS}


def is_offer(entry):
    """Is it an offer as a sync stores them? At least an object with the text that tells it from the others."""
    return isinstance(entry, dict) and isinstance(entry.get("id"), str) and bool(entry["id"])


def _copies(value):
    """The copies of an offer on other sites that were left out for it: [{"id", "site", "url"}]."""
    return [{"id": copy["id"], "site": _text(copy.get("site")),
             "url": copy["url"] if urls.is_web_url(copy.get("url")) else ""}
            for copy in (value if isinstance(value, list) else []) if is_offer(copy)]


def offer(o, labels=None):
    """An offer of the last sync (see `listlark.offers.readers`), under the names it is stored with.

    `site` and `work_mode` are codes ("greenhouse"; "remote", "hybrid", "onsite" or ""), the salary is data (see
    `salary`) and the places are a list, the ones that matter first: `locations_more` says how many more the offer
    has that are not in it. `location_fit` is "yes", "maybe" or "no", and `location_reason` says why it is not a
    plain yes: a code with the user's own names for their places (`labels`: what `location_labels()` gave, if it
    is already read), or None when there is nothing to say. `is_english` is None when it is not known. `also_at`:
    the copies of the same offer on other sites, which are not listed apart.
    """
    reason, known = _text(o.get("location_reason")), o.get("is_english")
    if reason:
        reason = {"code": reason, "params": dict(location_labels() if labels is None else labels)}
    return {
        "id": _text(o.get("id")),
        "url": o["url"] if urls.is_web_url(o.get("url")) else "",       # only web addresses are shown as links
        "site": _text(o.get("site")),
        "title": _text(o.get("title")),
        "company": _text(o.get("company")),
        "work_mode": _text(o.get("work_mode")),
        "locations": _texts(o.get("locations")),
        "locations_more": _count(o.get("locations_more")),
        "salary": salary(o.get("salary")),
        "logo_url": _text(o.get("logo_url")),
        "posted_date": _text(o.get("posted_date")),
        "posted_at": _text(o.get("posted_at")),
        "location_fit": _text(o.get("location_fit")),
        "location_reason": reason or None,
        "is_english": known if isinstance(known, bool) else None,
        "roles": _texts(o.get("roles")),
        "role_match": o.get("role_match") is True,
        "is_new": o.get("is_new") is True,
        "also_at": _copies(o.get("also_at")),
    }


def mail_sites(sites):
    """{job site: {"mails": how many of its alert mails arrived within the allowed age, "offers": how many offers
    they brought}}, from what `listlark.sources.email_alerts.search` counts."""
    sites = sites if isinstance(sites, dict) else {}
    return {str(site): {"mails": _count(counts.get("mails")), "offers": _count(counts.get("offers"))}
            for site, counts in sites.items() if isinstance(counts, dict)}


def _email_summary(summary):
    if not isinstance(summary, dict):
        return None
    return {"sites": mail_sites(summary.get("sites")), "error": error(summary.get("error"))}


def _linkedin_summary(summary):
    if not isinstance(summary, dict):
        return None
    return {"new": _count(summary.get("new")), "offers": _count(summary.get("offers")),
            "incomplete": summary.get("incomplete") is True, "error": error(summary.get("error"))}


def _credit(credit):
    """What has been spent in Apify this month and the most that can be, in dollars; None if it is not known."""
    if not isinstance(credit, dict) or _number(credit.get("used")) is None or _number(credit.get("max")) is None:
        return None
    return {"used": credit["used"], "max": credit["max"]}


def _table(value, convert):
    """An object of the state file with each of its values converted; {} if it is anything else."""
    return {str(key): convert(item) for key, item in value.items()} if isinstance(value, dict) else {}


def _skipped(value):
    """The sources a sync left out although they were switched on, each with what it lacked: {source:
    "apify_token" | "mail_account"}."""
    return {name: lacking for name, lacking in _table(value, _text).items() if lacking}


def offers_payload(data, results=None):
    """The offers of the last sync with what the AI meters have already said about them.

    `data`: the content of the offers file (None or empty if there has been no sync yet: `updated_at` is then
    None and everything else is empty). `results`: what `listlark.scoring.results.results` gives; an offer gets
    `fit`, `reputation`, `criteria` and `salary_lookup` only when its id is there (see the functions with those
    names). An offer that publishes no salary next to its title but says it in its text gets it as its `salary` too:
    the offer itself says it. An estimate never does, so nothing that looks at the salaries offers publish (the
    minimum of the settings, for one) takes it for one.

    Besides the offers: the roles they were searched for and the other names of each (`synonyms`), the allowed age
    the sync applied (`max_age_hours`, None if it is not known), the sources that ran and the ones that were
    switched on but lacked their token or their mailbox (`skipped_sources`: {source: "apify_token" |
    "mail_account"}), how many offers were left out for being closed or too old, how many company boards did not
    answer (and, if none did, why: `boards_error`), whether something is missing (`incomplete`), the error of the
    Google search, what came of the mailbox and of LinkedIn (None for a source that did not run) and what has been
    spent in Apify this month.

    A company the user has just excluded disappears here, without waiting for the next sync.
    """
    data = data if isinstance(data, dict) else {}
    results = results or {}
    fits, reputations = results.get("fit") or {}, results.get("reputation") or {}
    criteria_of = results.get("criteria") if isinstance(results.get("criteria"), dict) else {}
    pay_of = results.get("salary") if isinstance(results.get("salary"), dict) else {}

    shown, offers = [], data.get("offers")
    labels, excluded = location_labels(), links.excluded_keys()
    for o in offers if isinstance(offers, list) else []:
        if not is_offer(o) or links.is_excluded(o.get("company"), excluded):
            continue
        presented = offer(o, labels)
        if o["id"] in fits:
            presented["fit"] = fit(fits[o["id"]])
        if o["id"] in reputations:
            presented["reputation"] = reputation(reputations[o["id"]])
        if isinstance(criteria_of.get(o["id"]), dict) and criteria_of[o["id"]]:
            presented["criteria"] = criteria(criteria_of[o["id"]])
        if isinstance(pay_of.get(o["id"]), dict):
            presented["salary_lookup"] = salary_lookup(pay_of[o["id"]])
            if presented["salary_lookup"]["basis"] == "offer":
                presented["salary"] = presented["salary_lookup"]["salary"]
        shown.append(presented)

    hours = _number(data.get("max_age_hours"))
    return {
        "updated_at": data.get("updated_at") if isinstance(data.get("updated_at"), str) else None,
        "roles": _texts(data.get("roles")),
        "synonyms": _table(data.get("synonyms"), _texts),
        "max_age_hours": hours if hours and hours > 0 else None,
        "sources": _texts(data.get("sources")),
        "skipped_sources": _skipped(data.get("skipped_sources")),
        "incomplete": data.get("incomplete") is True,
        "closed_count": _count(data.get("closed_count")),
        "too_old_count": _count(data.get("too_old_count")),
        "unread_boards": _count(data.get("unread_boards")),
        "google_error": error(data.get("google_error")),
        "boards_error": error(data.get("boards_error")),
        "email": _email_summary(data.get("email")),
        "linkedin": _linkedin_summary(data.get("linkedin")),
        "apify_credit": _credit(data.get("apify_credit")),
        "offers": shown,
    }


# ---------- what the AI meters say ----------

def _about(a):
    """What every result says about itself: {"language": the language it was written in or None, "assessed_at",
    "outdated": why it might be worth assessing again ("language", "profile", "criterion")}."""
    return {"language": _text_or_none(a.get("language")), "assessed_at": _text_or_none(a.get("assessed_at")),
            "outdated": [r for r in _texts(a.get("outdated")) if r in OUTDATED_REASONS]}


def fit(a):
    """How well an offer fits (`listlark.scoring.results`).

    {"score": how well it fits the user, in % (the higher, the better), "tentative": it was assessed without its
    description, "sections": its parts, each from 0 to 100 ("skills", "role", "seniority" and "sector"), "missing":
    something essential the offer demands and the user lacks ("" if nothing: with it the score is capped), "summary",
    "pros", "cons", "engine": the engine that assessed it, and what `_about` lists}
    """
    a = a if isinstance(a, dict) else {}
    sections = a.get("sections") if isinstance(a.get("sections"), dict) else {}
    return {
        "score": _number(a.get("score")),
        "tentative": a.get("tentative") is True,
        "sections": {name: _number(sections.get(name)) for name in FIT_SECTIONS},
        "missing": _text(a.get("missing")),
        "summary": _text(a.get("summary")),
        "pros": _texts(a.get("pros")),
        "cons": _texts(a.get("cons")),
        "engine": _text_or_none(a.get("engine")),
        **_about(a),
    }


def _link(page):
    return {"title": _text(page.get("title")), "url": page["url"]} \
        if isinstance(page, dict) and urls.is_web_url(page.get("url")) else None


def reputation(a):
    """What is known of a company as a place to work (`listlark.scoring.results`); None when it was looked up and
    there is not enough information.

    {"score": from 0 to 100, "sections": the four parts of it, each from 0 to 100 or None if nothing is known of
    it, "identified_as": which company the meter understood it to be, "summary", "pros", "cons", "sources": the
    names of where it read all that, "source_links": [{"title", "url"}] of those pages, "ai_generated": always
    true (it is an opinion the AI wrote), "engine", and what `_about` lists: `assessed_at` is the date the opinion
    was made}
    """
    if not isinstance(a, dict):
        return None
    sections = a.get("sections") if isinstance(a.get("sections"), dict) else {}
    links = a.get("source_links") if isinstance(a.get("source_links"), list) else []
    return {
        "score": _number(a.get("score")),
        "sections": {name: _number(sections.get(name)) for name in REPUTATION_SECTIONS},
        "identified_as": _text(a.get("identified_as")),
        "summary": _text(a.get("summary")),
        "pros": _texts(a.get("pros")),
        "cons": _texts(a.get("cons")),
        "sources": _texts(a.get("sources")),
        "source_links": [link for link in map(_link, links) if link],
        "ai_generated": True,
        "engine": _text_or_none(a.get("engine")),
        **_about(a),
    }


def criteria(found):
    """The results of the personal criteria of an offer: {criterion id: {"score": 0 to 100, "level": "high",
    "medium" or "low", "explanation", and what `_about` lists}}."""
    shown = {}
    for cid, a in (found.items() if isinstance(found, dict) else []):
        if not isinstance(a, dict) or _number(a.get("score")) is None:
            continue
        shown[str(cid)] = {"score": _number(a.get("score")),
                           "level": a.get("level") if a.get("level") in LEVELS else None,
                           "explanation": _text(a.get("explanation")), **_about(a)}
    return shown


def salary_lookup(a):
    """What the AI found out about the pay of an offer that publishes none (`listlark.scoring.results`).

    {"basis": "offer" (the offer says it in its text), "company" or "market" (an estimate, from what the company or
    similar employers pay for that job there) or "unknown" (nothing to rest a figure on), "salary": the figures (see
    `salary`), None when unknown, "why": what they rest on, "source_links": [{"title", "url"}] of the pages it read,
    "tentative": it was looked up without the description of the offer, "ai_generated": always true, "engine", and
    what `_about` lists}
    """
    a = a if isinstance(a, dict) else {}
    basis, found = a.get("basis"), salary(a.get("salary"))
    if basis not in SALARY_BASES or basis == "unknown" or not found or "text" in found:
        basis, found = "unknown", None
    links = a.get("source_links") if isinstance(a.get("source_links"), list) else []
    return {
        "basis": basis,
        "salary": found,
        "why": _text(a.get("why")),
        "source_links": [link for link in map(_link, links) if link],
        "tentative": a.get("tentative") is True,
        "ai_generated": True,
        "engine": _text_or_none(a.get("engine")),
        **_about(a),
    }


def _batch(batch):
    """A batch of the meters as the page follows it, or None."""
    if not isinstance(batch, dict):
        return None
    usage = batch.get("usage") if isinstance(batch.get("usage"), dict) else {}
    left = batch.get("left_out") if isinstance(batch.get("left_out"), dict) else {}
    return {
        "kind": batch.get("kind") if batch.get("kind") in ("pending", "again") else "pending",
        "scope": _text_or_none(batch.get("scope")),
        "engine": _text_or_none(batch.get("engine")),
        "model": _text_or_none(batch.get("model")),
        "billing": _text_or_none(batch.get("billing")),
        "language": _text_or_none(batch.get("language")),
        "started_at": _text_or_none(batch.get("started_at")),
        **{kind: _count(batch.get(kind)) for kind in _BATCH_KINDS},
        "left_out": {kind: _count(left.get(kind)) for kind in _BATCH_KINDS},
        "usage": {name: _count(usage.get(name)) for name in ("input_tokens", "output_tokens", "cache_read_tokens",
                                                             "cache_write_tokens", "searches", "requests")},
        "cost": _number(batch.get("cost")),
        "cap": _number(batch.get("cap")),
        "stopped": batch.get("stopped") is True,
        "notice": error(batch.get("notice")),
    }


def scoring_payload(status, policy, results=None):
    """How the AI meters are going, from the status kept by their runner, and what they have said so far.

    {"state": "idle" | "scoring" | "done" | "error", "phase": None, "offers" (how well they fit), "companies" (their
    reputation) or "salaries" (what the offers that publish none pay), "done" and "total": of that phase,
    "failures": how many could not be assessed, "error": an error or None, "reason": why the meters stopped
    ("missing": the AI engine cannot be used, "login": it has no session or key, "limit": the plan or the credit has
    reached its limit, "connection": it cannot be reached, "other") or None, "automatic": the meters assess what is
    pending by themselves, after every sync and when the page asks (they are switched on, with an engine that can be
    used and is not paid per use), "needs_confirmation": the engine is paid per use, so every batch is estimated and
    confirmed first (`POST /api/v1/assessment/estimate`, then `start`), "again": how much there is to assess again,
    {scope: {"offers", "companies", "salaries"}} for each scope of `POST /api/v1/assessment/again`, or None while
    nothing can be, "batch": the batch that is running or ran last (see `_batch`), or None}

    `policy`: {"automatic", "needs_confirmation", "again"} (see `listlark.server.api_ai_v1.policy`). `results` as
    `listlark.scoring.results.results` gives them: they go out as `results`: {"fit": {offer id: fit}, "reputation":
    {offer id: reputation or None}, "criteria": {offer id: {criterion id: result}}, "salary": {offer id: what was
    found out about its pay}}. With None only the progress is returned: what the page gets when it asks for the
    pending assessments to be made.
    """
    payload = {
        "state": status.get("state"),
        "phase": status.get("phase"),
        "done": _count(status.get("done")),
        "total": _count(status.get("total")),
        "failures": _count(status.get("failures")),
        "error": error(status.get("error")),
        "reason": status.get("reason"),
        "automatic": policy["automatic"],
        "needs_confirmation": policy["needs_confirmation"],
        "again": policy["again"],
        "batch": _batch(status.get("batch")),
    }
    if results is not None:
        payload["results"] = {"fit": _table(results.get("fit"), fit),
                              "reputation": _table(results.get("reputation"), reputation),
                              "criteria": _table(results.get("criteria"), criteria),
                              "salary": _table(results.get("salary"), salary_lookup)}
    return payload


# ---------- where the offers come from ----------

def _how_many(table):
    return len(table) if isinstance(table, (dict, list)) else 0


def excluded_companies():
    """The companies whose offers are never shown, as the settings list them ({"name", "reason"}, or just the
    name): [{"name", "reason"}]. An entry without a name leaves nothing out, and is not listed."""
    listed, shown = config.get("search.excluded_companies"), []
    for entry in listed if isinstance(listed, list) else []:
        name, reason = (entry.get("name"), entry.get("reason")) if isinstance(entry, dict) else (entry, "")
        if isinstance(name, str) and name.strip():
            shown.append({"name": name, "reason": _text(reason)})
    return shown


def sources_payload():
    """Where offers are looked for: the allowed age, the companies that are left out and, of every source (see
    `listlark.sources`), whether the user has switched it on (`enabled`), what it still lacks to run (`missing`:
    "apify_token", "mail_account" or None, whether it is switched on or not), whether it runs in a sync
    (`available`: switched on and lacking nothing) and where it searches:

        boards            "companies": how many companies are known on each job board that is read directly
        google_apify      "sites": the job sites it looks on, "location_terms": the words added to every search
        linkedin_apify    "location": the place its searches cover

    (the place and the words are those of the settings, or, where those are empty, what the choices of where the
    user can work say: see `listlark.offers.places.source_setting`)
        email_alerts      "sites": the job sites whose alerts are read from the mailbox

    Tokens, accounts and passwords never go out: only whether they are missing. Settings are written by hand: one
    of the wrong kind is shown as if it were empty, and never makes this fail.
    """
    companies = jsonstore.read(paths.state_file(paths.COMPANIES), {})
    companies = companies if isinstance(companies, dict) else {}
    searched = {
        "boards": {"companies": {site: _how_many(companies.get(site)) for site in BOARD_SITES}},
        "google_apify": {"sites": config.strings("sources.google_apify.sites"),
                         "location_terms": places.source_setting("google_apify", "location_terms")},
        "linkedin_apify": {"location": places.source_setting("linkedin_apify", "location")},
        "email_alerts": {"sites": list(ALERT_SITES)},
    }
    return {
        "max_age_hours": timeutil.max_age_hours(),
        "excluded_companies": excluded_companies(),
        "sources": {name: {"enabled": sources.enabled(name), "available": sources.available(name),
                           "missing": sources.missing(name), **searched.get(name, {})} for name in sources.NAMES},
    }


# ---------- reading one posting ----------

def posting(data):
    """The data of one posting, for the form of an application: {"company", "title", "location", "work_mode",
    "salary", "logo", "source", "link"}. What was not found is "" (None for the salary). `source` is the name of
    the job site the address belongs to, or "company_site"; `link`, the address to keep instead of the one that
    was given, when the posting has a better one."""
    data = data if isinstance(data, dict) else {}
    return {**{key: _text(data.get(key)) for key in _POSTING_TEXTS}, "salary": salary(data.get("salary")),
            "logo": _text(data.get("logo")), "source": _text(data.get("source")), "link": _text(data.get("link"))}


def reader_payload(result):
    """What reading a posting found (`listlark.offers.reader.read`): its `data` (see `posting`) and `origin`, where
    the first of it was taken from: "linkedin", "greenhouse", "workable", "workday", "job_data" (the posting
    embedded in the page), "page_title", "url" or ""."""
    return {"data": posting(result.get("data")), "origin": _text(result.get("origin"))}


def reader_error(e, url):
    """What the page gets when a posting cannot be read.

    When it is the page of the posting that could not be read (a `ReadError`), the source is still told, in a
    `data` with nothing else in it: it is known from the address alone. Anything else is an unexpected failure.
    """
    if isinstance(e, ReadError):
        return {"error": error(e), "data": posting({"source": urls.source_of_url(url)})}
    return {"error": {"code": "reader_unexpected", "params": {"detail": log.private(e) or type(e).__name__}}}
