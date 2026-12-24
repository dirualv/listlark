"""What an address says by itself: which job site it belongs to and which company it is about."""

import html
import ipaddress
import re
import urllib.parse

from .text import norm

# Large job sites → how the source of an application is called. Anything else counts as the company's own site. A name
# that ends in a dot is the same site in every country: glassdoor.de, glassdoor.co.uk…
JOB_SITES = {
    # Of many countries
    "linkedin.com": "LinkedIn", "lnkd.in": "LinkedIn", "indeed.": "Indeed", "glassdoor.": "Glassdoor",
    "monster.": "Monster", "stepstone.": "StepStone", "adzuna.": "Adzuna", "jooble.org": "Jooble",
    "talent.com": "Talent.com", "careerjet.": "Careerjet", "jobtoday.com": "JOB TODAY",
    "welcometothejungle.com": "Welcome to the Jungle", "wellfound.com": "Wellfound", "angel.co": "Wellfound",
    "weworkremotely.com": "We Work Remotely", "idealist.org": "Idealist", "reliefweb.int": "ReliefWeb",
    # North America
    "ziprecruiter.": "ZipRecruiter", "careerbuilder.com": "CareerBuilder", "usajobs.gov": "USAJOBS", "dice.com": "Dice",
    "higheredjobs.com": "HigherEdJobs", "jobbank.gc.ca": "Job Bank",
    # United Kingdom and Ireland
    "reed.co.uk": "Reed", "totaljobs.com": "Totaljobs", "cv-library.co.uk": "CV-Library", "jobs.nhs.uk": "NHS Jobs",
    "jobs.ac.uk": "jobs.ac.uk", "tes.com": "Tes", "caterer.com": "Caterer.com", "irishjobs.ie": "IrishJobs",
    # Germany, Austria and Switzerland
    "xing.com": "XING", "arbeitsagentur.de": "Arbeitsagentur", "stellenanzeigen.de": "stellenanzeigen.de",
    "interamt.de": "Interamt", "hotelcareer.": "Hotelcareer", "karriere.at": "karriere.at", "jobs.ch": "jobs.ch",
    # Spain, Portugal and Latin America
    "infojobs.": "InfoJobs", "infoempleo.com": "Infoempleo", "tecnoempleo.com": "Tecnoempleo", "joppy.me": "Joppy",
    "getmanfred.com": "Manfred", "net-empregos.com": "Net-Empregos", "computrabajo.": "Computrabajo",
    "bumeran.": "Bumeran", "occ.com.mx": "OCC", "catho.com.br": "Catho",
    # The rest of Europe
    "hellowork.com": "HelloWork", "francetravail.fr": "France Travail", "apec.fr": "Apec", "vdab.be": "VDAB",
    "nationalevacaturebank.nl": "Nationale Vacaturebank", "jobindex.dk": "Jobindex", "finn.no": "FINN",
    "arbetsformedlingen.se": "Arbetsförmedlingen", "pracuj.pl": "Pracuj.pl", "jobs.cz": "Jobs.cz",
    "profesia.sk": "Profesia", "profession.hu": "Profession.hu", "ejobs.ro": "eJobs",
    # Asia, Oceania and Africa
    "seek.com.au": "SEEK", "seek.co.nz": "SEEK", "naukri.com": "Naukri", "jobstreet.": "Jobstreet",
    "jobsdb.com": "JobsDB", "bayt.com": "Bayt", "pnet.co.za": "PNet", "jobberman.": "Jobberman",
}
COMPANY_SITE = "company_site"

# Hiring platforms used by companies: where the company name goes in the address
ATS_IN_PATH = ("ashbyhq.com", "lever.co", "greenhouse.io", "workable.com", "smartrecruiters.com")
ATS_IN_SUBDOMAIN = ("recruitee.com", "teamtailor.com", "personio.de", "personio.com", "bamboohr.com",
                    "breezy.hr", "factorialhr.com", "myworkdayjobs.com", "join.com")

# Words in a page title that name the careers site ("Karriere beim Klinikum"), not the job ("Karriere-Coach", "Job
# Coach", "Hiring Manager")
SITE_WORDS = (r"\b(?:(?:careers?|jobs?|hiring)(?! (?:advis[eo]r|coach|consultant|coordinator|counsell?or|lead|manager"
              r"|officer|partner|specialist)s?\b)|empleos?|trabaja con nosotros|trabaja en|work with us|join us"
              r"|vacantes?|ofertas?|^karriere(?!-)|karriere(?= bei|$)|stellenangebote|arbeiten beim?)\b")

# Endings in several parts, which the companies, universities, hospitals… of a country share: .co.uk, .edu.au, .on.ca.
# The one of a public school says its county or its state too: .kent.sch.uk, .k12.ca.us
_SHARED_ENDING = re.compile(
    r"(?:ac|asso|co|com|edu|go|gob|gouv|gov|govt|gv|mil|ne|net|nhs|or|org|police|sch|school)\.(?:[a-z]{2}|scot|wales)"
    r"|(?:ab|bc|gc|mb|nb|ns|on|qc|sk)\.ca|(?:scot|wales)\.nhs\.uk|[^.]+\.sch\.uk|k12\.[a-z]{2}\.us")


def domain_of(host):
    """"jobs.example.co.uk" → "example.co.uk"; "boards.greenhouse.io" → "greenhouse.io"."""
    parts = (host or "").lower().removeprefix("www.").split(".")
    ending = next((n for n in (3, 2) if _SHARED_ENDING.fullmatch(".".join(parts[-n:]))), 1)
    return ".".join(parts[-ending - 1:])


def job_site(host):
    """The name of the job site a host belongs to, or ""."""
    host, domain = (host or "").lower(), domain_of(host)
    return next((name for site, name in JOB_SITES.items()
                 if (domain.startswith(site) if site.endswith(".") else f".{host}".endswith(f".{site}"))), "")


def source_of_url(url):
    """The name of the job site an address belongs to, or COMPANY_SITE."""
    try:
        return job_site(urllib.parse.urlsplit(url).hostname) or COMPANY_SITE
    except ValueError:              # not even an address
        return COMPANY_SITE


def company_slug(url):
    """How the company is identified in the address: "acme" in jobs.ashbyhq.com/acme/…"""
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    domain = domain_of(host)
    if domain in ATS_IN_PATH:
        first = next((p for p in u.path.split("/") if p), "")
        return "" if first in ("embed", "jobs", "j") else first
    if domain in ATS_IN_SUBDOMAIN:
        sub = host[: -len(domain)].rstrip(".").split(".")
        return sub[0] if sub and sub[0] not in ("www", "jobs", "careers", "apply") else ""
    return "" if job_site(host) else domain.split(".")[0]


def company_from_slug(slug):
    """"acme-labs" → "Acme labs"."""
    slug = re.sub(r"[-_]+", " ", slug or "").strip()
    return slug[:1].upper() + slug[1:] if slug else ""


def clean_company_name(name):
    """"Careers at Globex" → "Globex", "Your career at Globex" → "Globex", "Acme Jobs" → "Acme"."""
    n = re.sub(r"^\s*((your|deine|tu|jobs (and|&|und)) )?"
               r"(careers?|jobs?|empleos?|trabaja|work|karriere|stellenangebote|arbeiten)"
               r"\s+(at|en|in|con|with|bei(m| de[mnr])?)\s+", "", name, flags=re.I)
    n = re.sub(r"\s+(careers?|jobs?|empleos?|job board|karriere|stellenangebote)\s*$", "", n, flags=re.I)
    return n.strip(" -–—|·•")


# Names that only mean something inside a home or an office network
_LOCAL_SUFFIXES = (".local", ".lan", ".internal", ".home.arpa", ".localhost")


def _is_public_host(host):
    """Does the name look like a site of the internet, by itself (nothing is looked up)? Not this computer, not an
    address of a home or office network, not a name without a dot."""
    host = (host or "").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Browsers also read "127.1" and "0x7f.0.0.1" as addresses: a name that ends in a number is not a site
        return "." in host and not re.fullmatch(r"\d+|0x[0-9a-f]*", host.rsplit(".", 1)[-1])
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_global


def logo_url(src, base):
    """The absolute, usable address of an image, or "".

    A logo is shown by the browser every time the offers are listed, and its address comes from a page written by
    strangers: one that points at this computer or at the local network is not a logo, it is a way of making the
    browser ask things there."""
    if not isinstance(src, str):
        return ""
    src = html.unescape(src.strip())
    if not src or src.startswith("data:"):
        return ""
    try:
        absolute = urllib.parse.urljoin(base, src)
        host = urllib.parse.urlsplit(absolute).hostname
    except ValueError:
        return ""
    if not re.match(r"^https?://", absolute, re.I) or len(absolute) > 1000:
        return ""
    return absolute if _is_public_host(host) else ""


def is_web_url(url):
    """Only http and https addresses are ever shown as links or opened."""
    return isinstance(url, str) and re.match(r"^https?://[^\s/]+", url, re.I) is not None


def slug_key(text):
    """Letters and digits only, lower case and without accents: to compare names however they are written."""
    return re.sub(r"\W", "", norm(text))
