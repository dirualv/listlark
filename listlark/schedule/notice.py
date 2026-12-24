"""How many of the new offers of a sync the user would see in the page's list, and how many of them fit well.

The page decides where every offer goes (`web/js/postings.js`, with what `web/js/feed.js` and `web/js/state.js` give
it); this module makes the same decisions in Python, from the same data: the offers as `GET /api/v1/offers` answers
them (with what the AI meters said), what the page keeps in the store, and the settings as the page receives them.
An offer is counted as new when the page would list it "to review" and mark it as new (`whyNotShown` is null and
`isFresh` is true):

- not among the applications already (by its link or any of its copies' links, or by its company and title, without
  the legal form of the one and the marks of gender of the other);
- not past the allowed age (the lower of the last sync's and the settings'), counted from the moment it was
  published or, if only its day is known, valid all of the day the limit falls on;
- of one of the target roles, when the page's switch "only my roles" is on;
- not known to be in another language, when the page's switch "only in English" is on (until it is touched, the
  setting `ui.english_only_default` says);
- not discarded by the user (under any of its ids), nor of a company excluded in the page or in the settings;
- not one that cannot be done from where the user can work (`location_fit` "no": "maybe" is listed, to check);
- not below the minimum salary, nor without a salary when the settings hide those (what the AI estimates an offer
  pays is not a salary the offer says: it neither hides an offer nor brings it back);
- new since the sync before, and not opened yet.

Of those, the good ones have a fit at or above the minimum of the settings (an offer without a fit is not one).

The AI meters ask here too which offers the page lists (`to_review`): finding out what an offer pays takes several
searches, so they only do it for the ones the user sees.

What cannot be mirrored exactly (all of it rare, and none of it changes a count unless the data is odd):

- the page reads dates with the browser's `Date.parse`; here only ISO moments are read (the server only ever writes
  those), a date without a time counting from midnight UTC as the browser does;
- "lower case without accents" is the browser's `toLowerCase` and `\\p{Diacritic}`; here `str.lower` and the
  combining marks of Unicode, which differ for a few unusual characters (spacing modifier letters, for one);
- the browser's `new URL()` also tidies an address (percent-encoding, international domain names) before its key is
  taken; here the address is only split;
- what the page has not saved yet (a window without a connection), the filters and the search of the moment (the
  count is of the whole list to review, as the notice after a sync is), and whatever the user changes between the run
  and the moment they look.
"""

import json
import re
import unicodedata
import urllib.parse
from datetime import datetime, timedelta, timezone

from .. import config, jsonstore, paths, store, timeutil
from ..offers.roles import without_gender
from ..text import company_words, decomposed

# The keys the page keeps these things under (web/js/model.js)
APPLICATIONS = "tracking-aplicaciones-v1"
DISCARDED = "tracking-ofertas-descartadas-v1"
VISITED = "tracking-ofertas-visitadas-v1"
ONLY_ROLE_MATCHES = "tracking-ofertas-solo-coinciden-v1"
ONLY_ENGLISH = "tracking-ofertas-solo-ingles-v1"
EXCLUDED = "tracking-excluded-companies-v1"

WITHOUT_SALARY = ("show", "last", "hide")
SALARY_PERIODS = ("year", "month", "day", "hour")
PER_YEAR = {"year": 1, "month": 12, "week": 44, "day": 220, "hour": 1760}

_HTTP = re.compile(r"^https?://", re.I)
_LINKEDIN_ID = re.compile(r"(?:jobs/view/(?:[^/?#]*-)?|currentJobId=)(\d+)")
# What says which posting it is in an address that has it after the "?" (`POSTING_PARAMETERS`)
_POSTING_PARAMETERS = ("gh_jid", "jk", "vjk", "ashby_jid", "job", "jobid", "job_id", "career_job_req_id")
_DAY = re.compile(r"^\d{4}-\d\d-\d\d$")
_CURRENCY = re.compile(r"^[A-Za-z]{3}$")


# ---------- values as the page reads them ----------

def _is_number(value):
    """`Number.isFinite`: a number that is not true or false, nor infinite."""
    return not isinstance(value, bool) and isinstance(value, (int, float)) and value == value \
        and value not in (float("inf"), float("-inf"))


def js_text(value):
    """`String(value)` of the page's `text()`: "" for nothing, and what JavaScript writes for the rest."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, list):
        return ",".join(js_text(item) for item in value)
    if isinstance(value, dict):
        return "[object Object]"
    return str(value)


def _text(value):
    return value if isinstance(value, str) else ""


def normalize(value):
    """Lower case and without accents, to compare (`normalize` of web/js/model.js)."""
    return "".join(c for c in decomposed(js_text(value).lower()) if not unicodedata.combining(c))


def _letter_or_digit(c):
    return unicodedata.category(c)[0] in ("L", "N")


def company_key(name):
    """A company's name however it is written: letters and digits only (`companyKey`)."""
    return "".join(c for c in normalize(name) if _letter_or_digit(c))


def _clean_words(value):
    """`normalize(value).replace(/[^\\p{L}\\p{N}#+]+/gu, ' ').trim()`."""
    out, gap = [], False
    for c in normalize(value):
        if _letter_or_digit(c) or c in "#+":
            if gap and out:
                out.append(" ")
            out.append(c)
            gap = False
        else:
            gap = True
    return "".join(out)


def job_key(company, title):
    """The same job however its company and title are written (`jobKey`)."""
    who = "".join(company_words(js_text(company)))
    what = _clean_words(without_gender(js_text(title)))
    return f"{who} · {what}" if who and what else ""


def safe_url(link):
    trimmed = js_text(link).strip()
    return trimmed if _HTTP.match(trimmed) else "https://" + trimmed


def link_key(link):
    """The same posting has the same key however its link is written (`linkKey`)."""
    found = _LINKEDIN_ID.search(js_text(link))
    if found:
        return "linkedin:" + found.group(1)
    try:
        parts = urllib.parse.urlsplit(safe_url(link))
        host = parts.hostname
        if not host or re.search(r"\s", host):
            raise ValueError("not an address")
        path = re.sub(r"/(application|apply)/?$", "", parts.path or "/", flags=re.I).rstrip("/")
        posting = next((f"?{name}={value}" for name, value in urllib.parse.parse_qsl(parts.query)
                        if name.lower() in _POSTING_PARAMETERS), "")
        return (re.sub(r"^www\.", "", host) + path + posting).lower()
    except ValueError:
        return js_text(link).strip().lower()


def _parse(text):
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def day_map(text):
    """{id: day} of the offers discarded or opened (`parseDayMap`)."""
    found = _parse(text)
    return {str(k): v for k, v in found.items() if isinstance(v, str)} if isinstance(found, dict) else {}


def excluded_list(text):
    """The names of the companies the page does not show (`parseExcluded`)."""
    found = _parse(text)
    names = []
    for entry in found if isinstance(found, list) else []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if isinstance(name, str) and company_key(name):
            names.append(name.strip())
    return names


def applications(text):
    """[(link, company, role)] of the saved applications (`parseApplications`)."""
    found = _parse(text)
    return [(js_text(a.get("enlace")), js_text(a.get("empresa")), js_text(a.get("puesto")))
            for a in (found if isinstance(found, list) else []) if isinstance(a, dict)]


def application_keys(saved):
    keys = set()
    for link, company, role in saved:
        keys.update(key for key in (link_key(link) if link else "", job_key(company, role)) if key)
    return keys


def read_minimum(value):
    """The minimum salary as the page reads it (`readMinimum`): {"amount", "currency", "period"} or None."""
    if not isinstance(value, dict):
        return None
    currency = value.get("currency")
    currency = currency.strip().upper() if isinstance(currency, str) and _CURRENCY.match(currency.strip()) else ""
    period = value["period"] if value.get("period") in SALARY_PERIODS else "year"
    amount = value.get("amount")
    return {"amount": amount, "currency": currency, "period": period} \
        if _is_number(amount) and amount > 0 and currency else None


def per_year(amount, period="year"):
    factor = PER_YEAR.get(js_text(period).strip().lower() or "year")
    return amount * factor if _is_number(amount) and factor else None


def has_salary(salary):
    if not isinstance(salary, dict):
        return False
    if isinstance(salary.get("text"), str):
        return salary["text"].strip() != ""
    return _is_number(salary.get("min")) and _is_number(salary.get("max"))


def salary_verdict(offer, minimum):
    """"none", "unknown", "below" or "meets" (`salaryVerdict` of web/js/salaryfilter.js)."""
    salary = offer.get("salary")
    if not has_salary(salary):
        return "none"
    if not minimum:
        return "unknown"
    top = salary.get("max") if _is_number(salary.get("max")) else salary.get("min")
    yearly, floor = per_year(top, salary.get("period")), per_year(minimum["amount"], minimum["period"])
    currency = salary.get("currency")
    currency = currency.strip().upper() if isinstance(currency, str) and _CURRENCY.match(currency.strip()) else ""
    if yearly is None or floor is None or currency != minimum["currency"]:
        return "unknown"
    if yearly >= floor:
        return "meets"
    return "unknown" if salary.get("only") == "min" else "below"        # "from 50,000": nobody knows how far it goes


def published(text):
    """`Date.parse` of a moment the server wrote, or None. A day alone is midnight UTC, as for the browser."""
    if not isinstance(text, str) or not text:
        return None
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    if _DAY.match(text):
        return found.replace(tzinfo=timezone.utc)
    return found.astimezone() if found.tzinfo is None else found


# ---------- offers as the page keeps them ----------

def _is_offer(entry):
    return isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"] != ""


def read_offer(offer):
    """`readOffer`: the offer with its link, texts and copies checked."""
    return {**offer, "url": offer.get("url") if _HTTP.match(_text(offer.get("url"))) else "",
            "title": _text(offer.get("title")), "company": _text(offer.get("company")),
            "site": _text(offer.get("site")),
            "roles": [r for r in (offer.get("roles") if isinstance(offer.get("roles"), list) else [])
                      if isinstance(r, str)],
            "also_at": [{"id": c["id"], "site": _text(c.get("site")),
                         "url": c.get("url") if _HTTP.match(_text(c.get("url"))) else ""}
                        for c in (offer.get("also_at") if isinstance(offer.get("also_at"), list) else [])
                        if _is_offer(c)]}


def ids_of(offer):
    return [offer["id"], *(c["id"] for c in offer["also_at"])]


def dedupe(offers):
    """`dedupe`: the same offer once (same id, or the same posting at the same address); the rest become its copies."""
    kept, by_id, by_link = [], {}, {}

    def links(o):
        return [link_key(u) for u in [o["url"], *(c["url"] for c in o["also_at"])] if u]

    for offer in offers:
        same = next((by_id[i] for i in ids_of(offer) if i in by_id), None) \
            or next((by_link[k] for k in links(offer) if k in by_link), None)
        holder = same
        if same:
            known = set(ids_of(same))
            for copy in [{"id": offer["id"], "site": offer["site"], "url": offer["url"]}, *offer["also_at"]]:
                if copy["id"] not in known:
                    same["also_at"].append(copy)
                    known.add(copy["id"])
        else:
            holder = {**offer, "also_at": list(offer["also_at"])}
            kept.append(holder)
        for i in ids_of(holder):
            by_id.setdefault(i, holder)
        for k in links(holder):
            by_link.setdefault(k, holder)
    return kept


# ---------- where an offer goes ----------

class Context:
    """What decides where each offer goes (`makeContext`). `now`: an aware datetime."""

    def __init__(self, discarded=None, visited=None, excluded=(), applications_saved=(), only_role_matches=False,
                 only_english=False, max_age_hours=None, min_salary=None, without_salary="show", now=None):
        self.discarded, self.visited = discarded or {}, visited or {}
        self.excluded = [company_key(name) for name in excluded]
        self.applied = application_keys(applications_saved)
        self.only_role_matches, self.only_english = only_role_matches, only_english
        self.max_age_hours = max_age_hours
        self.min_salary = read_minimum(min_salary)
        self.without_salary = without_salary if without_salary in WITHOUT_SALARY else "show"
        self.now = now or timeutil.now()


def is_applied(offer, context):
    links = [u for u in [offer["url"], *(c["url"] for c in offer["also_at"])] if u]
    return (any(link_key(u) in context.applied for u in links)
            or job_key(offer["company"], offer["title"]) in context.applied)


def is_expired(offer, hours, now):
    """`isExpired`: past the allowed age? With the moment it was published, that; with its day, all of that day."""
    if not (_is_number(hours) and hours > 0):
        return False
    limit = now - timedelta(hours=hours)
    moment = published(offer.get("posted_at"))
    if offer.get("posted_at") and moment is not None:
        return moment < limit
    day = offer.get("posted_date")
    return bool(day) and isinstance(day, str) and day < limit.astimezone().date().isoformat()


def is_seen(offer, context):
    return any(i in context.visited for i in ids_of(offer))


def is_fresh(offer, context):
    return offer.get("is_new") is True and not is_seen(offer, context)


def is_out(offer, context):
    key = company_key(offer["company"])
    return any(i in context.discarded for i in ids_of(offer)) or (key != "" and key in context.excluded)


def why_not_shown(offer, context):
    """`whyNotShown`: the first reason an offer is not to review, or None if it is."""
    if is_applied(offer, context):
        return "applied"
    if is_expired(offer, context.max_age_hours, context.now):
        return "expired"
    if context.only_role_matches and offer.get("role_match") is not True:
        return "role"
    if context.only_english and offer.get("is_english") is False:
        return "language"
    if is_out(offer, context):
        return "discarded"
    if offer.get("location_fit") == "no":
        return "location"
    pay = salary_verdict(offer, context.min_salary)
    if pay == "below":
        return "salary"
    if pay == "none" and context.without_salary == "hide":
        return "no_salary"
    return None


def fit_score(offer):
    fit = offer.get("fit")
    score = fit.get("score") if isinstance(fit, dict) else None
    return score if _is_number(score) else None


def count(offers, context, min_fit):
    """{"new": the new offers to review, "good": those of them with a fit of `min_fit` or more, "best": the good
    one that fits best (the first of them on a tie), or None}. `offers`: as `GET /api/v1/offers` gives them."""
    found = {"new": 0, "good": 0, "best": None}
    best_score = None
    for offer in dedupe([read_offer(o) for o in offers if _is_offer(o)]):
        if why_not_shown(offer, context) is not None or not is_fresh(offer, context):
            continue
        found["new"] += 1
        score = fit_score(offer)
        if score is not None and score >= min_fit:
            found["good"] += 1
            if best_score is None or score > best_score:
                found["best"], best_score = offer, score
    return found


# ---------- with what the page and the server have now ----------

def _valid_hours(value):
    return value if _is_number(value) and value > 0 else None


def page_context(payload):
    """The context the page would make now (`feed.context()`), from the store and the settings. `payload`: the
    offers as `GET /api/v1/offers` gives them (for the allowed age the last sync applied)."""
    from ..server import api_settings_v1        # the settings exactly as the page receives them

    def saved(key):
        text, _ = store.get(key)
        return text

    search = api_settings_v1.search_part()
    synced, setting = _valid_hours(payload.get("max_age_hours")), _valid_hours(search.get("max_age_hours"))
    english = saved(ONLY_ENGLISH)
    return Context(
        discarded=day_map(saved(DISCARDED)), visited=day_map(saved(VISITED)), excluded=excluded_list(saved(EXCLUDED)),
        applications_saved=applications(saved(APPLICATIONS)), only_role_matches=saved(ONLY_ROLE_MATCHES) == "1",
        only_english=config.get("ui.english_only_default") is True if english is None else english != "0",
        max_age_hours=min(synced, setting) if synced and setting else synced or setting,
        min_salary=search.get("min_salary"), without_salary=search.get("without_salary"))


def offers_now():
    """What `GET /api/v1/offers` answers now (the offers of the last sync, with what the meters said)."""
    from ..scoring import results as meter_results
    from ..server import payloads_v1

    data = jsonstore.read(paths.state_file(paths.OFFERS), None)
    data = data if isinstance(data, dict) else {}
    found = data.get("offers")
    found = [o for o in found if payloads_v1.is_offer(o)] if isinstance(found, list) else []
    return payloads_v1.offers_payload(data, meter_results.results(found))


def to_review():
    """The ids of the offers the page lists to review now, and of the ones it leaves out only because they say no
    salary (their text may say it)."""
    payload = offers_now()
    context = page_context(payload)
    return {o["id"] for o in map(read_offer, payload["offers"]) if why_not_shown(o, context) in (None, "no_salary")}


def count_sync(started_at, min_fit):
    """The count of the sync that started at `started_at`, if the offers stored now are its offers; else nothing
    new (it stored nothing)."""
    payload = offers_now()
    if payload.get("updated_at") != started_at:
        return {"new": 0, "good": 0, "best": None}
    return count(payload["offers"], page_context(payload), min_fit)
