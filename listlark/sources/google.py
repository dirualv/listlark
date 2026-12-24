"""Search Google, through Apify, for offers of the target roles on the job sites Listlark can read.

Why Apify: Google's own API for this (Programmable Search) is closed to new customers and is switched off on
1 January 2027. Apify runs the search on google.com and returns the results a browser would show:
https://apify.com/apify/google-search-scraper

One search per role: "role", on any of the job sites at once, with the location words of the settings, and only among
pages of the last days. What Google cannot narrow down (the exact date and time, and whether the job can really be
done from where the user lives) is checked afterwards, by reading each offer.

Apify charges $0.0045 per page of results and its free plan includes $5 a month: a sync asks for at most
`pages` pages per role (with five roles and 2 pages each, 10 pages: about $0.05).
"""

import time
from datetime import timedelta

from .. import config, log, timeutil
from ..errors import ApifyError
from ..offers import places
from . import apify

ACTOR = "apify~google-search-scraper"
MAX_SECONDS = 900       # how long Apify is given in each sync
MAX_SPEND = 0.5         # dollars per sync, just in case (the lowest limit Apify accepts)

logger = log.get("sources.google")


def _setting(name):
    if name in places.DERIVED["google_apify"]:       # the settings, or what the user's choices of place say
        return places.source_setting("google_apify", name)
    return config.get(f"sources.google_apify.{name}")


def _pages():
    """Pages of results per search, at most."""
    pages = _setting("pages")
    if isinstance(pages, int) and not isinstance(pages, bool) and pages > 0:
        return pages
    return config.DEFAULTS["sources"]["google_apify"]["pages"]


def queries(roles):
    """{text searched in Google: role}"""
    sites = " OR ".join(f"site:{site}" for site in config.strings("sources.google_apify.sites"))
    # Google only filters by day: one day more, in case its date is not the exact one. The time is checked later, when
    # each offer is read. The date goes here (after:) and not in the actor's own option (quickDateRange) because with
    # that one many pages come back empty
    since = timeutil.cutoff().date() - timedelta(days=1)
    fixed = [str(_setting("location_terms") or "").strip(), f"({sites})" if sites else "", f"after:{since}"]
    return {" ".join(part for part in (f'"{role.lower()}"', *fixed) if part): role for role in roles}


def search(roles, token, progress=lambda pages, maximum: None):
    """Search Google for the roles. Returns (results, incomplete).

    Each result is {"role", "title", "url"}, in Google's order. `incomplete` is True if Apify did not get to the end
    and there is only a part. Raises ApifyError.
    """
    by_text = queries(roles)
    pages = _pages()
    maximum = len(by_text) * pages
    progress(0, maximum)
    actor_input = {"queries": "\n".join(by_text), "maxPagesPerQuery": pages}
    for name, setting in (("countryCode", "country_code"), ("languageCode", "language_code")):
        if _setting(setting):
            actor_input[name] = _setting(setting)
    actor_input["saveHtmlToKeyValueStore"] = False
    run = apify.call("POST", f"/v2/acts/{ACTOR}/runs?timeout={MAX_SECONDS}&maxTotalChargeUsd={MAX_SPEND}", token,
                     actor_input)
    run_id, dataset = run["id"], run["defaultDatasetId"]

    deadline = time.monotonic() + MAX_SECONDS + 60
    while run.get("status") in ("READY", "RUNNING", "TIMING-OUT", "ABORTING"):
        if time.monotonic() > deadline:
            break
        run = apify.call("GET", f"/v2/actor-runs/{run_id}?waitForFinish=4", token)
        progress(apify.call("GET", f"/v2/datasets/{dataset}", token).get("itemCount") or 0, maximum)

    found = apify.call("GET", f"/v2/datasets/{dataset}/items?clean=true&format=json", token)
    incomplete = run.get("status") != "SUCCEEDED"
    if not found and incomplete:
        said = str(run.get("statusMessage") or run.get("status"))
        raise ApifyError("google_search_failed", detail=apify.clean(said))
    results = _results(found, by_text)
    logger.info("Google: %d results in %d pages for %d roles%s", len(results), len(found), len(by_text),
                " (the search did not finish)" if incomplete else "")
    return results, incomplete


def _results(pages, by_text):
    out = []
    # The searches finish in any order: sorted by page number, to keep Google's order
    for page in sorted(pages, key=lambda p: (p.get("searchQuery") or {}).get("page") or 1):
        term = (page.get("searchQuery") or {}).get("term") or ""
        role = by_text.get(term) or next((r for r in by_text.values() if f'"{r.lower()}"' in term.lower()), None)
        if not role:
            continue
        for result in page.get("organicResults") or []:
            if result.get("url"):
                out.append({"role": role, "title": result.get("title") or "", "url": result["url"]})
    return out
