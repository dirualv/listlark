"""Read the page of one job posting and take out the data of a new application.

Where the data comes from, best first:
  1. LinkedIn: the public page of the posting (without signing in).
  2. Greenhouse, Workable and Workday: their public APIs, because their pages do not carry the data in order.
  3. Any site that embeds the posting in schema.org "JobPosting" format, which is what search engines read for their
     job search: Ashby, Lever, Recruitee, Teamtailor, Personio, many company sites…
  4. Failing all that: the title of the page and the name of the site.
What one origin lacks is filled in from the next. The company logo comes from the same places or, failing that, from
a "logo" image of the page or from the icon of the company's own site.

    read("https://jobs.example.com/acme/123")
    → {"data": {"company": "Acme", "title": "Nurse", "location": "Lisbon", "work_mode": "hybrid",
                "salary": {...}, "logo": "https://…", "source": "company_site"}, "origin": "job_data"}

`origin` says where the first data came from: "linkedin", "greenhouse", "workable", "workday", "job_data" (the embedded
posting), "page_title", "url" or "".
"""

import re
import urllib.parse

from .. import http, jobposting, salary, text, urls
from ..errors import ReadError
from . import logos
from .places import COUNTRIES, names_of
from .readers import greenhouse_pay

FIELDS = ("company", "title", "location", "work_mode", "salary")
_COUNTRY_NAMES = {name for country in COUNTRIES for name in names_of(country)}


# ---------- where the data comes from ----------

def _from_meta(page, url):
    """Last resort: the title of the page and the name of the site."""
    title = (text.meta(page, "og:title") or text.meta(page, "twitter:title")
             or text.clean(text.title_of(page)))
    site = urls.clean_company_name(text.meta(page, "og:site_name"))
    if not title:
        return {}

    # Greenhouse: "Job Application for Staff Nurse at Acme"
    m = re.match(r"^(?:job application for|apply for)\s+(.+?)\s+at\s+(.+)$", title, re.I)
    if m:
        return {"title": m.group(1).strip(), "company": m.group(2).strip()}

    # "Careers at Acme: Staff Nurse"
    m = re.match(r"(?:careers|jobs|work|karriere)\s+(?:at|bei)\s+([^:|]{2,60}):\s+(.+)$", title, re.I)
    if m:
        site, title = site or m.group(1).strip(), m.group(2)

    parts = [p.strip() for p in re.split(r"\s+[|–—·•@-]\s+", title) if p.strip()]
    host = urllib.parse.urlsplit(url).hostname
    if urls.job_site(host):
        # Nothing says which part is the company: only the name of the job site is taken away
        its = {text.norm(urls.job_site(host)), urls.domain_of(host)}
        job = [p for p in parts if not its & {text.norm(p), text.norm(urls.clean_company_name(p))}]
        return {"title": " - ".join(job or parts[:1]), "company": ""}

    slug, company = urls.slug_key(urls.company_slug(url)), site

    def has_slug(part):             # "Acme Health GmbH", at acme-health.de
        return len(slug) > 2 and slug in urls.slug_key(part)

    def is_company(part):
        n = text.norm(part)
        return (company and text.norm(company) in n) or has_slug(part) or re.search(urls.SITE_WORDS, n)

    if not company:
        named = next(filter(has_slug, parts), "")
        after = re.split(r"\s(?:at|bei)\s", named)[-1]           # "Staff Nurse at Acme Health"
        company = urls.clean_company_name(after if has_slug(after) else named)
    job = " - ".join(p for p in parts if not is_company(p)) or (parts[0] if parts else "")
    if company:
        job = re.sub(rf"\s(?:at|bei)\s{re.escape(company)}$", "", job)
    return {"title": job, "company": company}


def _linkedin(url):
    ref = text.find(r"(?:jobs/view/(?:[^/?#]*-)?|currentJobId=)(\d+)", url)
    if not ref:
        return {}, url
    link = f"https://www.linkedin.com/jobs/view/{ref}/"
    page = http.fetch(link, attempts=2)
    bullets = (text.clean(t) for t in re.findall(r'topcard__flavor--bullet"[^>]*>(.*?)</span>', page, re.S))
    data = {
        "title": text.clean(text.find(r'topcard__title"?[^>]*>(.*?)</h[12]>', page)),
        "company": (text.clean(text.find(r'topcard__org-name-link[^>]*>(.*?)</a>', page))
                    or text.clean(text.find(r'topcard__flavor"?[^>]*>(.*?)</span>', page))),
        "location": next((b for b in bullets if b), ""),
        "salary": salary.from_text(text.clean(text.find(r'compensation__salary"?[^>]*>(.*?)</div>', page))),
        # The first "company-logo" image is the one of the company that publishes (these links do not expire)
        "logo": text.find(r'data-delayed-url="(https://media\.licdn\.com/[^"]*company-logo[^"]*)"', page),
    }
    if not data["title"]:
        # LinkedIn asks to sign in: "Company hiring Job title in Place | LinkedIn"
        m = re.match(r"^(.+?) (?:hiring|busca|contrata a?) (.+?) (?:in|en) (.+?) \| LinkedIn",
                     text.meta(page, "og:title") or "")
        if m:
            data.update(company=m.group(1), title=m.group(2), location=m.group(3))
    return data, link


def _greenhouse(url, page=""):
    """Greenhouse does not carry the data in the page, but its public API does."""
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    candidates = []
    m = re.match(r"^/([\w-]+)/jobs/(\d+)", u.path)
    if host.endswith("greenhouse.io") and m:
        candidates.append((m.group(1), m.group(2)))
    else:
        ref = (urllib.parse.parse_qs(u.query).get("gh_jid") or [""])[0]
        if not ref.isdigit():
            return {}
        board = text.find(r"greenhouse\.io/(?:embed/job_board(?:/js)?\?for=|embed/job_app\?for=|v1/boards/)([\w-]+)",
                          page)
        for name in dict.fromkeys(x for x in (board, urls.company_slug(url)) if x):
            candidates.append((name, ref))
    # This API also serves the offers of Greenhouse Europe (boards-api.eu.greenhouse.io does not exist)
    api = "https://boards-api.greenhouse.io"
    for board, ref in candidates:
        try:
            d = http.fetch_json(f"{api}/v1/boards/{board}/jobs/{ref}?pay_transparency=true")
        except ReadError:
            continue
        return {"title": text.clean(d.get("title")), "company": text.clean(d.get("company_name")),
                "location": text.name_of(d.get("location")), "salary": greenhouse_pay(d)}
    return {}


def _workable(url):
    """apply.workable.com/<company>/j/<code>: the page is built in the browser; the public API carries the data."""
    m = re.match(r"^/([\w-]+)/j/(\w+)", urllib.parse.urlsplit(url).path)
    if not m:
        return {}
    account, code = m.groups()
    d = http.fetch_json(f"https://apply.workable.com/api/v2/accounts/{account}/jobs/{code}")
    places = [text.join_unique([p.get("city") or p.get("region"), p.get("country")])
              for p in (d.get("locations") or [d.get("location") or {}]) if isinstance(p, dict)]
    data = {
        "title": text.clean(d.get("title")),
        "location": text.short_list(places),
        "work_mode": {"remote": "remote", "hybrid": "hybrid", "on_site": "onsite"}.get(d.get("workplace"), ""),
    }
    pay = d.get("salary") or {}
    if isinstance(pay, dict):
        data["salary"] = salary.make(pay.get("salary_from"), pay.get("salary_to"), pay.get("salary_currency"))
    try:
        widget = http.fetch_json(f"https://apply.workable.com/api/v1/widget/accounts/{account}")
        data["company"] = text.clean(widget.get("name"))
    except ReadError:
        pass
    return data


def _workday_places(info):
    """Where a job of Workday is. It usually writes "Country-City": "Portugal-Lisbon" and "PT-Lisbon" → "Lisbon,
    Portugal". A place that begins with neither a country nor a code in capitals has the hyphen in its own name:
    "Winston-Salem"."""
    places = [text.clean(place) for place in (info.get("location"), *(info.get("additionalLocations") or []))]
    first = places[0].partition("-")[0].strip()             # how the country of the first place is written in it…
    country = text.clean((info.get("country") or {}).get("descriptor")) or first            # … and its name

    def turned(place):
        m = re.fullmatch(r"([^,-]+?)\s*-\s*([^,-]+)", place)
        if not m or not (text.norm(m[1]) in _COUNTRY_NAMES or re.fullmatch(r"[A-Z]{2,3}", m[1])):
            return place
        return f"{m[2]}, {country if m[1] == first else m[1]}"

    return [turned(place) for place in places if place]


def _workday(url):
    """<company>.wdN.myworkdayjobs.com/[language/]<site>/job/<place>/<title>_<reference>: the page is built in the
    browser and sometimes arrives empty; its public API carries the data. Workday turns down (429) about half of the
    requests, at random: that is why it is asked several times."""
    u = urllib.parse.urlsplit(url)
    company = (u.hostname or "").split(".")[0]
    m = re.match(r"^/(?:[a-z]{2}(?:-[A-Z]{2})?/)?([^/]+)/(job/.+?)/?$", u.path)
    if not m:
        return {}
    site, path = m.groups()
    d = http.fetch_json(f"https://{u.hostname}/wday/cxs/{company}/{site}/{path}", attempts=6)
    info = d.get("jobPostingInfo") or {}
    return {
        "title": text.clean(info.get("title")),
        # "Acme Ltd. [Portugal]" → "Acme Ltd."
        "company": re.sub(r"\s*\[[^\]]*\]$", "", text.clean((d.get("hiringOrganization") or {}).get("name"))),
        "location": text.short_list(_workday_places(info)),
        "work_mode": text.work_mode_from_text(info.get("remoteType") or ""),
    }


# ---------- all together ----------

def _value(key, value):
    """A value as it is kept: texts cleaned; a salary stays a salary (None if it turns out to be empty)."""
    if key != "salary":
        return text.clean(value)
    if isinstance(value, dict) and "text" in value:
        plain = text.clean(value["text"])
        return {"text": plain} if plain else None
    return value or None


def read(url):
    """{"data": {company, title, location, work_mode, salary, logo, source[, link]}, "origin": …}

    Only the data that was found is there, except `source`, which always is: the name of the job site the address
    belongs to, or `urls.COMPANY_SITE`. `link` is the canonical address of the posting when it is not the one given.
    Raises ReadError when the page cannot be read or has no data of a posting.
    """
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        # An address of another kind (ftp://, file://…) is not a web page. Putting https:// in front of it would
        # turn the name of its kind into the name of a site to look for
        if re.match(r"^[a-z][a-z0-9+.\-]*://", url, re.I):
            raise ReadError("invalid_url")
        url = "https://" + url
    http.check_public_url(url)
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    domain = urls.domain_of(host)

    data, origin, error = {}, "", None

    def fill(new, where, base=url):
        nonlocal origin
        logo = urls.logo_url((new or {}).get("logo"), base)
        if logo and not data.get("logo"):
            data["logo"] = logo
        contributed = False
        for key in FIELDS:
            value = _value(key, (new or {}).get(key))
            if value and not data.get(key):
                data[key] = value
                contributed = True
        if contributed and not origin:
            origin = where

    def complete():
        return all(data.get(key) for key in ("title", "company", "location"))

    link = None
    page = ""
    try:
        if domain == "linkedin.com":
            new, link = _linkedin(url)
            fill(new, "linkedin")
        elif domain == "greenhouse.io":
            fill(_greenhouse(url), "greenhouse")
        elif domain == "workable.com":
            fill(_workable(url), "workable")
        elif domain == "myworkdayjobs.com":
            fill(_workday(url), "workday")
    except ReadError as e:
        error = e

    # The page of Workday adds nothing: it answers this request with a JSON that only redirects (and it is just as
    # likely to turn it down)
    if ((not complete() or not data.get("logo")) and domain != "linkedin.com"
            and not (domain == "myworkdayjobs.com" and complete())):
        try:
            page = http.fetch(url, attempts=4)      # some sites turn down (429) a good share of the requests, at random
        except ReadError as e:
            error = error or e
        if page:
            fill(jobposting.from_page(page), "job_data")
            if "gh_jid=" in url and not complete():
                fill(_greenhouse(url, page), "greenhouse")
            fill(_from_meta(page, url), "page_title")
            fill({"logo": logos.logo_from_page(page, url, data.get("company", ""))}, "")

    if not data.get("company"):
        fill({"company": urls.company_from_slug(urls.company_slug(url))}, "url")
    if not data.get("work_mode"):
        data["work_mode"] = text.work_mode_from_text(f"{data.get('title', '')} {data.get('location', '')}")

    if not data.get("title") and error:
        raise error
    if not data.get("title") and not data.get("company"):
        raise ReadError("no_offer_data")

    found = {key: data[key] for key in (*FIELDS, "logo") if data.get(key)}
    found["source"] = urls.source_of_url(url)
    if link and link != url:
        found["link"] = link
    return {"data": found, "origin": origin}
