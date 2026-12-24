"""Company logos for the offers that come without one (nearly all of them, except on a few sites).

`find` opens the page of the offer and tries, in this order:
  1. the icon the company has set on the job site (Workable and Recruitee)
  2. the icon of the company's own site, if the page leads to it: it is square, so it looks better in a table
  3. the logo in the page of the offer
Each company is looked up once: `fill` keeps what was found in the dictionary it is given, which the caller saves.
"""

import html
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta

from .. import http, log, text, timeutil, urls
from ..errors import ReadError

PARALLEL = 6
MAX_SECONDS = 45            # if a site does not answer, the offer stays without a logo: there is no more waiting
RETRY_AFTER_DAYS = 14       # until the logo of a company that had none is looked for again
MIN_ICON = 32               # pixels: a smaller icon looks blurred
MAX_PAGE = 3_000_000
PLATFORMS = {*urls.ATS_IN_PATH, *urls.ATS_IN_SUBDOMAIN, "rippling.com", "greenhouse.com"}

logger = log.get("offers.logos")


def _sizes(link, href):
    """The widths an icon says it has, in its tag or in its address ("32x32 180x180" → [32, 180])."""
    return [int(n) for n in re.findall(r"(\d{1,5})x\d", text.attribute(link, "sizes") + " " + href)]


def is_own_site(domain):
    """Is it the site of a company, and not the one of a hiring platform or a job site?"""
    return domain not in PLATFORMS and not urls.job_site(domain)


# ---------- the logo in a page that is already read ----------

def logo_from_page(page, url, company):
    """The company logo in a page that does not carry its data in order, or ""."""
    # 1) An image "<company> logo" (Greenhouse, Lever, Recruitee…)
    name = text.norm(company).replace(" ", "")
    if len(name) > 1:
        for img in text.tags(page, "img"):
            alt = text.norm(html.unescape(text.attribute(img, "alt"))).replace(" ", "")
            if "logo" in alt and name in alt:
                logo = urls.logo_url(text.attribute(img, "src") or text.attribute(img, "data-src"), url)
                if logo:
                    return logo

    # 2) The icon of the site, only if the site is the company's own (on a hiring platform it would be the
    #    platform's). Workable does set each company's icon, but its "apple-touch-icon" is Workable's own.
    domain = urls.domain_of(urllib.parse.urlsplit(url).hostname)
    if domain != "workable.com" and not is_own_site(domain):
        return ""
    best, best_size = "", 0
    for link in text.tags(page, "link"):
        rel = text.attribute(link, "rel").lower()
        if "icon" not in rel or "mask" in rel or (domain == "workable.com" and "apple" in rel):
            continue
        href = text.attribute(link, "href")
        sizes = _sizes(link, href)
        size = max(sizes) if sizes else (180 if "apple" in rel else 16)
        logo = urls.logo_url(href, url)
        if logo and size > best_size:
            best, best_size = logo, size
    return best


# ---------- looking for it ----------

def _page(url):
    """(the text of a page, its final address), or ("", url) if it cannot be read."""
    r = http.open_raw(url, MAX_PAGE)
    return (r[0].decode("utf-8", "replace"), r[1]) if r else ("", url)


def _is_image(url):
    r = url and http.open_raw(url, 200)
    return bool(r) and r[2].startswith("image/")


def _domain(url):
    return urls.domain_of(urllib.parse.urlsplit(url).hostname)


def _icons(page, base):
    """The icons of a page, from the one that looks best to the worst, without the ones that are too small."""
    icons = []
    for link in text.tags(page, "link"):
        rel, href = text.attribute(link, "rel").lower(), text.attribute(link, "href")
        url = urls.logo_url(href, base)
        if "icon" not in rel or "mask" in rel or not url:
            continue
        sizes = _sizes(link, href)
        svg = urllib.parse.urlsplit(url).path.lower().endswith(".svg")
        size = max(sizes) if sizes else 180 if "apple" in rel else 150 if svg else MIN_ICON
        if size >= MIN_ICON:
            icons.append((size, url))
    return [url for _, url in sorted(icons, key=lambda icon: -icon[0])]


def _site_icon(page, url):
    """The icon of a company's site, from one of its pages already read (or from its address alone)."""
    front = f"https://{_domain(url)}/"
    for attempt in (lambda: _icons(page, url), lambda: _icons(*_page(front)),
                    lambda: [urllib.parse.urljoin(front, "/favicon.ico")]):
        icon = next((i for i in attempt()[:3] if _is_image(i)), "")
        if icon:
            return icon
    return ""


def _company_site(page, company):
    """The address in the page that belongs to the company itself, or ""."""
    plain = html.unescape(html.unescape(page)).replace("\\/", "/")
    # Ashby and Greenhouse say which one it is
    for pattern in (r'"publicWebsite":"(https?://[^"]+)"', r'"logo":\{"href":"(https?://[^"]+)"'):
        site = text.find(pattern, plain)
        if site and is_own_site(_domain(site)):
            return site
    # Otherwise, a link named like the company: "Acme" → acme.example, "acme.group" → acme.group
    name = re.sub(r"[\W_]", "", text.norm(company))
    names = {name, "".join(text.company_words(company))} - {""}
    for host in re.findall(r"https?://([\w.-]+\.[a-z]{2,})", plain, re.I):
        domain = urls.domain_of(host)
        if is_own_site(domain) and names & {domain.split(".")[0], re.sub(r"\W", "", domain)}:
            return f"https://{domain}/"
    return ""


def find(company, url):
    """The address of the company's logo, or "". Raises ReadError if the page of the offer cannot be opened."""
    page, final = _page(url)
    if not page:            # not noted down as "no logo": it is tried again in the next sync
        raise ReadError("logo_page_unreadable")
    domain = _domain(final)
    # On these two sites, the icons that sit on their image servers were set by the company
    own = [i for i in _icons(page, final) if re.search(r"cloudfront\.net/accounts/|recruiteecdn\.com/.*/images/", i)]
    icon = next((i for i in own[:2] if _is_image(i)), "")
    if icon:
        return icon
    if is_own_site(domain):     # the offer is on it
        return _site_icon(page, final) or logo_from_page(page, final, company)
    site = _company_site(page, company)
    return (_site_icon("", site) if site else "") or logo_from_page(page, final, company)


def _key(offer):
    return f"{offer['site']}:{text.norm(offer['company'])}"


def _known(saved, key):
    """What is noted down about a company, or None. The file may have been written by anything: an entry that is
    not {"logo": text, "day": text} counts as not there."""
    entry = saved.get(key)
    valid = isinstance(entry, dict) and isinstance(entry.get("logo"), str) and isinstance(entry.get("day"), str)
    return entry if valid else None


def fill(offers, saved):
    """Give a logo to the offers that fit and come without one.

    `saved` ({"<site>:<company>": {"logo", "day"}}) is updated with what is found, also when nothing is found, so
    that a company is not looked up again for a while.
    """
    # Not the ones of LinkedIn: its site is never opened (the ones from mail alerts bring their logo; the rest, below)
    missing = [o for o in offers
               if not o["logo_url"] and o["location_fit"] != "no" and o["company"] and o["site"] != "linkedin"]
    expired = (timeutil.now().date() - timedelta(days=RETRY_AFTER_DAYS)).isoformat()
    pending = {}
    for o in missing:
        known = _known(saved, _key(o))
        if not known or (not known["logo"] and known["day"] < expired):
            pending.setdefault(_key(o), o)
    if pending:
        executor = ThreadPoolExecutor(PARALLEL)
        futures = {executor.submit(find, o["company"], o["url"]): key for key, o in pending.items()}
        done, _ = wait(futures, timeout=MAX_SECONDS)
        executor.shutdown(wait=False, cancel_futures=True)
        for f in done:
            if f.exception():
                logger.warning("No logo could be looked up on %s: %s", futures[f].partition(":")[0],
                               type(f.exception()).__name__)
                logger.debug("Logo of %s: %r", futures[f], f.exception())
            else:
                saved[futures[f]] = {"logo": f.result(), "day": timeutil.now().date().isoformat()}
    for o in missing:
        o["logo_url"] = (_known(saved, _key(o)) or {}).get("logo", "")
    # The ones of LinkedIn that still have none (the public search asks for it separately, and that can fail): the
    # logo already known for that company from another offer or from another site
    by_company = {}
    for key in saved:
        entry = _known(saved, key)
        if entry and entry["logo"]:
            by_company[key.partition(":")[2]] = entry["logo"]
    by_company.update({text.norm(o["company"]): o["logo_url"] for o in offers if o["logo_url"] and o["company"]})
    for o in offers:
        if not o["logo_url"] and o["site"] == "linkedin":
            o["logo_url"] = by_company.get(text.norm(o["company"]), "")
