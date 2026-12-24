"""Recognise the address of a job offer on the sites Listlark can read.

    identify("https://jobs.lever.co/acme/<uuid>/apply?lang=en")
    → {"id": "lever:<uuid>", "site": "lever", "url": "https://jobs.lever.co/acme/<uuid>", "company": "acme", …}

Anything else (the front page of a company, a search page, an offer of an excluded company) gives None.
"""

import re
import urllib.parse

from .. import config
from ..urls import slug_key

_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"

# site → (host and path of an offer, its clean address: without /apply, language or parameters)
SITES = {
    "ashby": (rf"jobs\.ashbyhq\.com/(?P<company>[^/]+)/(?P<ref>{_UUID})",
              "https://jobs.ashbyhq.com/{company}/{ref}"),
    "greenhouse": (r"(?P<host>(?:job-)?boards(?:\.eu)?\.greenhouse\.io)/(?P<company>[^/]+)/jobs/(?P<ref>\d+)",
                   "https://{host}/{company}/jobs/{ref}"),
    "lever": (rf"(?P<host>jobs(?:\.eu)?\.lever\.co)/(?P<company>[^/]+)/(?P<ref>{_UUID})",
              "https://{host}/{company}/{ref}"),
    "workable": (r"apply\.workable\.com/(?P<company>[^/]+)/j/(?P<ref>\w+)",
                 "https://apply.workable.com/{company}/j/{ref}/"),
    "rippling": (rf"ats\.rippling\.com/(?:[a-z]{{2}}-[A-Z]{{2}}/)?(?P<company>[^/]+)/jobs/(?P<ref>{_UUID})",
                 "https://ats.rippling.com/{company}/jobs/{ref}"),
    "personio": (r"(?P<company>[\w-]+)\.jobs\.personio\.(?P<tld>com|de)/job/(?P<ref>\d+)",
                 "https://{company}.jobs.personio.{tld}/job/{ref}"),
    "wellfound": (r"wellfound\.com/(?:company/[^/]+/)?jobs/(?P<ref>\d+)(?P<rest>-[^/]*)?",
                  "https://wellfound.com/jobs/{ref}{rest}"),
    "linkedin": (r"(?:\w+\.)?linkedin\.com/(?:comm/)?jobs/view/(?:[^/]*-)?(?P<ref>\d+)",
                 "https://www.linkedin.com/jobs/view/{ref}/"),
    # The public page of the offer, or the page inside the site's own app, which does not name the company
    "joppy": (rf"(?P<host>(?:app\.)?joppy\.me)/(?:(?:en|es)/)?"
              rf"(?P<path>companies/(?P<company>[^/]+)|jobs?|offer|explorer/offers/[^/]+)/(?P<ref>{_UUID})",
              "https://{host}/{path}/{ref}"),
}


def excluded_keys():
    """The companies the user never wants to see, as `slug_key` prefixes. Read from the settings at every call: whoever
    has many addresses to look at reads them once and passes them on as `excluded`."""
    entries = config.get("search.excluded_companies")
    if not isinstance(entries, list):       # written by hand: a plain text here must not be taken letter by letter
        return ()
    names = (entry.get("name") if isinstance(entry, dict) else entry for entry in entries)
    return tuple(key for key in (slug_key(name) for name in names if isinstance(name, str)) if key)


def is_excluded(company, excluded=None):
    """Is it one of the excluded companies? It is enough that its name (or the name in its link) starts like one of
    them, ignoring case, accents, spaces and punctuation. `excluded`: what `excluded_keys()` gave, if already read."""
    return slug_key(company).startswith(excluded_keys() if excluded is None else tuple(excluded))


def identify(url, excluded=None):
    """The candidate {"id", "site", "url", …} if the address is a job offer; None if it is anything else. `excluded`:
    what `excluded_keys()` gave, if already read. What cannot be an address is a ValueError or a TypeError."""
    if not isinstance(url, str):        # not every version of Python complains about None
        raise TypeError("an address is a text")
    u = urllib.parse.urlsplit(url)
    where = (u.hostname or "").lower().removeprefix("www.") + u.path
    if where.rstrip("/") == "wellfound.com/jobs":       # in Wellfound's mails the offer goes in the parameters
        slug = urllib.parse.parse_qs(u.query).get("job_listing_slug", [""])[0]
        where = "wellfound.com/jobs/" + urllib.parse.quote(slug)
    for site, (pattern, clean) in SITES.items():
        m = re.match(pattern + r"(?:/|$)", where)
        if m:
            parts = {k: v or "" for k, v in m.groupdict().items()}
            if is_excluded(parts.get("company"), excluded):
                return None
            return {**parts, "id": f"{site}:{parts['ref'].lower()}", "site": site, "url": clean.format(**parts)}
    return None
