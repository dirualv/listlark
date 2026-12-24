"""What each job site says about an offer.

Every offer a source has found (a search, a company job board, a mail alert) is read on its own site: through the
site's public API where there is one, and from the data embedded in its page where there is not. Each site has a
reader that takes the candidate (`listlark.offers.links.identify` plus what the source knew) and returns the same
fields for all of them (`_result`). `complete` turns that into the offer that is stored: where it is, whether it fits
the user's location, when it was published, which target roles it belongs to.

Offers that are not published any more (search engines take a while to notice) are dropped: `complete` gives None.
An offer that cannot be read is kept, marked as unreadable, so that the user can look at it by hand.
"""

import html
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from functools import lru_cache

from .. import http, jobposting, log, salary, text, timeutil, urls
from ..errors import OfferClosed, ReadError
from . import language, location
from .roles import matches

PARALLEL = {"workable": 2, "wellfound": 2, "joppy": 2}      # offers of one site read at the same time
PARALLEL_DEFAULT = 6                                        # for every other site
ATTEMPTS = 3                                                # when a site asks for calm, wait and ask again

logger = log.get("offers.readers")

_WORK_MODES = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite", "on_site": "onsite"}
_NEXT_DATA = '<script id="__NEXT_DATA__" type="application/json">'


def _result(**fields):
    """What a site reader returns.

    `locations`: where the job is. `countries`: where it can be done from when it is remote, if the site says so.
    `work_mode`: "remote", "hybrid", "onsite" or "". `date`: when it was published, as the site writes it (the day
    alone, or with the time); `posted_at`: the exact moment, when it is known some other way (LinkedIn).
    `salary`: a `listlark.salary` value or None. A reader may add `location_fit`: (fit, reason code), to decide
    by itself whether the offer fits instead of leaving it to `location.classify`.
    """
    return {"title": "", "company": "", "locations": [], "countries": [], "work_mode": "", "date": "", "posted_at": "",
            "salary": None, "logo": "", "description": "", **fields}


def _json_after(page, mark):
    """The JSON value that comes right after `mark`, or None."""
    i = page.find(mark)
    if i < 0:
        return None
    i += len(mark)
    while i < len(page) and page[i].isspace():
        i += 1
    try:
        return json.JSONDecoder(strict=False).raw_decode(page, i)[0]
    except ValueError:
        return None


def _home_label():
    """How the user's own country is written in place names, or "" when there is no location profile."""
    return str((location.profile() or {}).get("home_label") or "")


def _from_jobposting(node):
    base = jobposting.basic_data(node)
    remote = base.get("work_mode") == "remote"
    countries = [text.name_of(c) for c in text.as_list(node.get("applicantLocationRequirements"))]
    return _result(
        title=base["title"], company=base["company"], logo=base.get("logo") or "", salary=base.get("salary"),
        locations=jobposting.locations(node, location.country_label),
        countries=[location.country_label(c) for c in countries if c] if remote else [],
        work_mode=base.get("work_mode", ""), date=str(node.get("datePosted") or ""),
        description=text.html_to_text(node.get("description")))


# ---------- one reader per site ----------

def _ashby(c):
    page = http.fetch(c["url"], ATTEMPTS)
    node = jobposting.find_node(page)
    data = _json_after(page, "window.__appData =") or {}
    posting = data.get("posting") or {}
    if not node and not posting:
        raise OfferClosed()
    d = _from_jobposting(node) if node else _result(company=(data.get("organization") or {}).get("name") or "")
    if posting:
        d["title"] = posting.get("title") or d["title"]
        d["work_mode"] = _WORK_MODES.get(str(posting.get("workplaceType")).lower()) or d["work_mode"]
        if d["work_mode"] == "remote":      # the company's own names for its places may not say the country
            d["countries"] = d["countries"] or d["locations"]
        d["locations"] = [posting.get("locationName"), *(posting.get("secondaryLocationNames") or [])]
    return d


def greenhouse_pay(job):
    """What a job of Greenhouse's API pays: the first of its ranges that has figures. Only the title of a range says
    by what it is paid ("Hourly pay range"), if it is said at all."""
    ranges = (salary.make((pay.get("min_cents") or 0) / 100, (pay.get("max_cents") or 0) / 100,
                          pay.get("currency_type"), salary.period_named(pay.get("title")))
              for pay in job.get("pay_input_ranges") or [])
    return next((found for found in ranges if found), None)


def _greenhouse(c):
    # This API also serves the offers of Greenhouse Europe (boards-api.eu.greenhouse.io does not exist)
    api = "https://boards-api.greenhouse.io"
    d = http.fetch_json(f"{api}/v1/boards/{c['company']}/jobs/{c['ref']}?pay_transparency=true", ATTEMPTS)
    places = [p.strip() for p in re.split(r"[;|]", text.name_of(d.get("location"))) if p.strip()]
    offices = [o for o in (text.name_of(o) for o in d.get("offices") or []) if location.zones(o)]
    return _result(
        title=d.get("title"), company=d.get("company_name"),
        # When the place is a bare "Remote", the offices say something more ("Remote - US and Canada")
        locations=places if any(location.zones(p) for p in places) else offices or places,
        date=str(d.get("first_published") or ""), salary=greenhouse_pay(d),
        description=text.html_to_text(html.unescape(d.get("content") or "")))


def _lever(c):
    api = "https://api.eu.lever.co" if ".eu." in c["host"] else "https://api.lever.co"
    d = http.fetch_json(f"{api}/v0/postings/{c['company']}/{c['ref']}", ATTEMPTS)
    categories, pay = d.get("categories") or {}, d.get("salaryRange") or {}
    places = categories.get("allLocations") or [categories.get("location")]
    # Search engines list it as "Company - Job title", and the API does not say the name of the company
    company, _, rest = c.get("listed_title", "").partition(" - ")
    if not rest or text.norm(rest)[:12] not in text.norm(d.get("text")):
        company = urls.company_from_slug(c["company"])
    created = d.get("createdAt")
    return _result(
        title=d.get("text"), company=company, locations=places,
        countries=[location.country_label(d["country"])] if d.get("country") else [],
        work_mode=_WORK_MODES.get(d.get("workplaceType"), ""),
        date=datetime.fromtimestamp((created or 0) / 1000, timezone.utc).isoformat() if created else "",
        salary=salary.make(pay.get("min"), pay.get("max"), pay.get("currency"), pay.get("interval")),
        description=text.html_to_text(" ".join(str(d.get(k) or "") for k in ("descriptionPlain", "additionalPlain"))))


def _workable(c):
    d = http.fetch_json(f"https://apply.workable.com/api/v2/accounts/{c['company']}/jobs/{c['ref']}", ATTEMPTS)
    if d.get("state") not in (None, "published"):
        raise OfferClosed()
    places = [text.join_unique([p.get("city") or p.get("region"), p.get("country")])
              for p in (d.get("locations") or [d.get("location")]) if isinstance(p, dict)]
    # Search engines list it as "Job title - Company"
    title, listed = text.clean(d.get("title")), c.get("listed_title", "")
    company = re.sub(r"\s+-\s+(?:application|workable)\s*$", "", listed[len(title):], flags=re.I).strip(" -|")
    if not text.norm(listed).startswith(text.norm(title)) or not company or re.search(r"\.\.\.|…", company):
        company = urls.company_from_slug(c["company"])
    pay = d.get("salary") if isinstance(d.get("salary"), dict) else {}
    return _result(
        title=title, company=company, locations=places, work_mode=_WORK_MODES.get(d.get("workplace"), ""),
        date=str(d.get("published") or ""),
        salary=salary.make(pay.get("salary_from"), pay.get("salary_to"), pay.get("salary_currency")),
        description=text.html_to_text(
            " ".join(str(d.get(k) or "") for k in ("description", "requirements", "benefits"))))


def _rippling(c):
    page = http.fetch(c["url"], ATTEMPTS)
    data = _json_after(page, _NEXT_DATA) or {}
    d = (((data.get("props") or {}).get("pageProps") or {}).get("apiData") or {}).get("jobPost")
    if not d:
        raise OfferClosed()         # a closed offer leads to the company's list of offers
    parts = d.get("description") or {}
    return _result(
        title=d.get("name"), company=d.get("companyName"), locations=d.get("workLocations") or [],
        date=str(d.get("createdOn") or ""),
        description=text.html_to_text(" ".join(str(p or "") for p in parts.values()) if isinstance(parts, dict)
                                      else str(parts)))


def _personio(c):
    page = http.fetch(c["url"], ATTEMPTS)
    node = jobposting.find_node(page)
    data = page.replace('\\"', '"')         # the data comes as JSON inside a JavaScript string
    offices = _json_after(data, '"office_addresses":') or _json_after(data, '"offices":') or []
    if not node and not offices:
        raise OfferClosed()
    d = _from_jobposting(node) if node else _result()
    if offices:
        home = _home_label()
        d["locations"] = []
        for office in offices:
            name, city = office.get("name") or "", office.get("city") or ""
            country = location.country_label(office.get("country"))
            # The home country is left out when the office or its city already say it
            repeated = bool(home) and country == home and "home" in location.zones(f"{name} {city}")
            d["locations"].append(text.join_unique([
                name, "" if text.norm(city) in text.norm(name) else city, "" if repeated else country]))
    pay = _json_after(data, '"salary_information":') or {}
    d["title"] = text.clean(text.title_of(page)).split(" | ")[0] or d["title"]
    d["company"] = (d["company"] or text.find(r'"company_name":"([^"]+)"', data)
                    or urls.company_from_slug(c["company"]))
    d["date"] = text.find(r'"published_at":"(\d{4}-\d\d-\d\d[^"]{0,40})"', data) or d["date"]
    d["salary"] = d["salary"] or salary.make(pay.get("min"), pay.get("max"), pay.get("currency_code"),
                                             pay.get("type"))
    d["description"] = text.html_to_text(page)
    return d


def _wellfound(c):
    try:
        page = http.fetch(c["url"], ATTEMPTS)
        node = jobposting.find_node(page)
        if not node:
            raise ReadError("wellfound_blocked")
    except OfferClosed:
        raise
    except ReadError:
        if "alert" not in c:
            raise
        return _result(**c["alert"])        # at least, what the mail alert says
    d = _from_jobposting(node)
    m = re.search(r"Hires remotely in (.{2,200}?) (?:Remote Work Policy|Company Location|Visa Sponsorship"
                  r"|Preferred Timezones|Collaboration Hours|Relocation|Skills)\b", text.html_to_text(page))
    if m and d["work_mode"] == "remote":
        d["locations"] = [m.group(1)]       # the place it gives when it is not the company's headquarters
    return d


def _recruitee(c):
    d = http.fetch_json(f"https://{c['company']}.recruitee.com/api/offers/{c['ref']}", ATTEMPTS).get("offer") or {}
    if d.get("status") not in (None, "published"):
        raise OfferClosed()
    pay = d.get("salary") if isinstance(d.get("salary"), dict) else {}
    places = [text.join_unique([p.get("city"), p.get("country")]) or p.get("name")
              for p in d.get("locations") or [] if isinstance(p, dict)]
    return _result(
        title=d.get("title"), company=d.get("company_name"), locations=places or [d.get("location")],
        work_mode=("hybrid" if d.get("hybrid") else "remote" if d.get("remote")
                   else "onsite" if d.get("on_site") else ""),
        date=str(d.get("published_at") or ""),
        salary=salary.make(pay.get("min"), pay.get("max"), pay.get("currency"), pay.get("period")),
        description=text.html_to_text(" ".join(str(d.get(k) or "") for k in ("description", "requirements"))))


def _linkedin(c):
    # Nothing is asked of LinkedIn here: the data comes from its public job search (the `public` record) or from the
    # mail alert. When an offer is in both, the search gives the date and the description, which the mail lacks, and
    # the mail gives the work mode, which the search lacks, and the logo
    p = c.get("public")
    if not p:
        return _result(
            title=c["listed_title"], company=c["company"], locations=[re.sub(r"\s*\([^()]*\)$", "", c["place"])],
            work_mode=text.work_mode_from_text(c["place"]), date=c["date"], posted_at=c.get("posted_at", ""),
            salary=c["salary"], logo=c["logo"])
    # Without an alert, the description says the work mode, if it says it at all (LinkedIn only shows it to people
    # who are signed in)
    work_mode = (text.work_mode_from_text(c.get("place") or "")
                 or location.work_mode_from_description(text.norm(p["description"])))
    return _result(
        title=p["title"], company=p["company"], locations=[p["place"]], work_mode=work_mode, date=p["date"],
        posted_at=p.get("posted_at", ""),
        salary=salary.from_text(p["salary_text"]) if p["salary_text"] else c.get("salary") or None,
        logo=c.get("logo") or p.get("logo") or "",
        description=p["description"])


@lru_cache(1)
def _joppy_sitemap(hour):
    """The site map of Joppy, downloaded once an hour at most (`hour` only identifies the hour)."""
    return http.fetch("https://www.joppy.me/sitemap.directory.xml", ATTEMPTS)


def _joppy(c):
    # The offer does not say when it was published: the site map does say when it was last updated
    try:
        sitemap = _joppy_sitemap(f"{timeutil.now():%Y-%m-%d %H}")
    except ReadError:
        sitemap = ""
    m = re.search(rf"<loc>(https://www\.joppy\.me/companies/[^/<]+/{c['ref']})</loc>\s*<lastmod>(\d{{4}}-\d\d-\d\d)",
                  sitemap, re.I)
    url, date = m.groups() if m else (c["url"] if c["company"] else "", "")
    if not url:         # the link goes to the site's own app, and that offer has no public page
        return _result(title=c.get("listed_title", ""), location_fit=("maybe", "joppy_account_only"))
    data = _json_after(http.fetch(url, ATTEMPTS), _NEXT_DATA) or {}
    props = (data.get("props") or {}).get("pageProps") or {}
    d, company = props.get("job"), props.get("company") or {}
    if not d:
        raise OfferClosed()
    place = d.get("place") or {}
    skills = ", ".join(text.name_of(s) for s in d.get("skills") or [])
    return _result(
        # Some company names come with zero-width spaces in them
        title=d.get("title"), company=str(company.get("name") or "").replace("\u200b", ""),
        logo=company.get("logo") or "",
        locations=[*([place.get("located")] if place.get("isRemote") else []), *(place.get("cities") or [])],
        work_mode=("remote" if place.get("isRemote") else "hybrid" if place.get("isHybrid")
                   else "onsite" if place.get("isOffice") else ""),
        date=date, salary=salary.make(d.get("salaryMin"), d.get("salaryMax"), "EUR"),
        description=text.html_to_text(f"{d.get('description') or ''} Skills: {skills}"))


READERS = {"ashby": _ashby, "greenhouse": _greenhouse, "lever": _lever, "workable": _workable, "rippling": _rippling,
           "personio": _personio, "wellfound": _wellfound, "recruitee": _recruitee, "linkedin": _linkedin,
           "joppy": _joppy}


# ---------- from what the site says to the offer that is stored ----------

def complete(candidate):
    """Read the offer of a candidate and return what is stored of it, or None if it is not published any more."""
    c = candidate
    if not urls.is_web_url(c.get("url")):       # only web addresses are ever opened or shown as links
        return None
    try:
        d = READERS[c["site"]](c)
        fit, reason = d.get("location_fit") or location.classify(d)
        return _offer(c, d, fit, reason)
    except OfferClosed:
        return None
    except Exception as e:      # noqa: BLE001 — one offer that cannot be read must never stop the rest
        # Also when the site answered, but with something nobody expects (a number where the places go): what is
        # stored is worked out from it, and that must not fail either
        logger.warning("Could not read an offer of %s: %s", c.get("site"), type(e).__name__)
        logger.debug("Could not read %s: %r", c.get("url"), e)
        d = _result(title=c.get("listed_title", ""), company=urls.company_from_slug(c.get("company", "")))
        return _offer(c, d, "no", "unreadable")


def _offer(c, d, fit, reason):
    """What is stored of an offer: the candidate `c` with what its site says (`d`) and whether it fits."""
    title = text.clean(d["title"] or c.get("listed_title", ""))
    day, posted_at = timeutil.parse_moment(d["date"])
    posted_at = d.get("posted_at") or posted_at
    if not posted_at and c.get("listed_at"):    # the offer only says the day, but the company's list says the time
        listed_day, listed_moment = timeutil.parse_moment(c["listed_at"])
        if listed_moment:
            day, posted_at = listed_day, listed_moment
    if fit == "yes" and not day:
        fit = "maybe"           # without a reason: where it is shown, the missing date already says why
    # In a mail alert the link may not say the job title ("See offer"): until the offer is read, its roles are unknown
    roles = c.get("roles") or [role for role in c.get("searched_roles", []) if matches(title, role)]
    work_mode = d["work_mode"] or text.work_mode_from_text(" ".join(str(p or "") for p in [*d["locations"], title]))
    return {
        "id": c["id"], "url": c["url"], "site": c["site"], "title": title, "company": text.clean(d["company"]),
        "work_mode": work_mode, "locations": location.display_locations(d), "salary": d["salary"],
        "logo_url": urls.logo_url(d["logo"], c["url"]),
        "posted_date": day, "posted_at": posted_at, "location_fit": fit, "location_reason": reason,
        "is_english": language.is_english(title, d["description"]),
        "roles": roles, "role_match": any(matches(title, role) for role in roles),
        "description": d["description"],        # to assess the offer; removed before the offers are saved
    }


def complete_all(candidates, progress=lambda done, total: None):
    """Read every offer (several at a time, each site at its own pace) → (the published ones, how many are closed)."""
    by_site = defaultdict(list)
    for c in candidates:
        by_site[c["site"]].append(c)
    progress(0, len(candidates))
    executors = {site: ThreadPoolExecutor(max_workers=PARALLEL.get(site, PARALLEL_DEFAULT)) for site in by_site}
    try:
        futures = [executors[site].submit(complete, c) for site, group in by_site.items() for c in group]
        for i, _ in enumerate(as_completed(futures), 1):
            progress(i, len(futures))
    finally:
        for executor in executors.values():
            executor.shutdown(wait=False, cancel_futures=True)
    read = [f.result() for f in futures]
    published = [o for o in read if o]
    return published, len(read) - len(published)
