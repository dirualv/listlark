"""Does an offer fit where the user wants to work?

Search engines cannot filter by this, so it is worked out from what each job site says. An offer fits if it is

  · remote, and it expressly names the user's country, the wider region around it, or the whole world
    (a remote offer that does not say from where does not count), or
  · on site or hybrid in one of the user's target cities.

`classify` puts every offer in one of three groups, with a reason code:

    "yes"    it fits
    "maybe"  it names the right places but contradicts itself or leaves something out: shown, to be checked by hand
    "no"     it does not fit

Which country, cities and region those are is a preference of the user: the profile in the setting
`search.location`. Without a profile every offer fits. The profile is a dictionary of regular expressions, all of
them matched against lower-case text without accents (`listlark.text.norm`):

    home_code        "PT"         the country code some sites use; in a place name it means the home country. With it,
                                  a city of another country called like one of the user's is told apart
    home_label       "Portugal"   how that code is shown in place names
    home_token       "portugal"   a word matched by `home`, put in place of the bare code
    target_cities    regex        on-site and hybrid offers only fit here
    home             regex        the home country and its cities
    home_name        fragment     the country named as such: "(?:portugal)"
    remote_in_home   regex        a description saying the job is remote inside the home country
    region           regex        the wider region that also works
    region_partial   regex        parts of the region that do not include the home country
    region_countries regex        countries (names and codes) of the region
    region_hours     regex        optional: a description saying the working hours or time zones are the region's
    other_places_in_title  regex  other places recognised in a title, where not every word is a place
    here, there      fragments    places that are fine, and places that are not, inside the description hints
    utc_window       [lo, hi]     a range of UTC offsets works if it overlaps this one
    world, remote, filler  regex  optional: replace the generic patterns below
    home_code_in_places  bool     optional, true by default: false when the code is also something else in place
                                  names ("CA" is California in "San Francisco, CA"). A bare code is still the country
                                  (`country_label`), but no place is read as being in it because it ends in the code
    remote_wanted    bool         optional, true by default: false when no remote offer fits, wherever it can be
                                  done from (only the target cities count)
    labels           {...}        words for the messages shown to the user; not used here

A profile can be written by hand or built from a few simple choices (`listlark.offers.places`).

Zones: what a short text such as "Remote - Worldwide" names is a subset of {"home", "region", "world", "other"}.

Reason codes: title_other_region, title_mentions_home_or_region, check_remote_from_home, remote_not_from_home,
description_mentions_home, remote_region_unspecified, check_city_in_home, title_mentions_home, not_in_target_cities,
remote_unspecified, location_unspecified; "" when it fits.
"""

import hashlib
import json
import re

from .. import config, log
from ..errors import ListlarkError
from ..text import HYBRID, HYBRID_WORK, NOT_DENIED, ON_SITE_WORK, REMOTE_WORK, norm, work_mode_from_text
from .places import country, is_elsewhere, says_home

# ---------- generic patterns: knowledge about how offers are written, not preferences ----------

WORLD = r"\b(?:world ?wide|global|globally|anywhere|everywhere|international|mundo|mundial|weltweit)\b"
REMOTE = rf"{REMOTE_WORK}|\banywhere\b|\beverywhere\b"
# Words around a place name that are not a place
FILLER = (rf"{REMOTE_WORK}|{HYBRID_WORK}|{ON_SITE_WORK}|\b(?:distributed|offices?|oficinas?|home|work|working|only|solo"
          r"|first|friendly|fully|full|part|time|timezones?|zones?|based|within|in|the|of|and|or|from|to|with|for|any"
          r"|all|multiple|various|several|other|locations?|hq|headquarters|flexible|preferred|optional|possible|hours?"
          r"|overlap|countries|country|regions?|area|utc|gmt|de|del|en|la|el|desde|community|comunidad|hires|mobiles"
          r"|arbeiten|standorte?|und|oder|im|von|bei|ganz|cualquier|lugar|todo|toda|sede|oficina|travail|praca)\b")

# What a description says when the job has an office to go to, and when it is done remotely
_OFFICE_HINTS = (rf"#li-(?:hybrid|onsite)|{HYBRID}"
                 r"|\bdays? (?:a|per|each) week\b[^.;]{0,30}\boffice\b"
                 r"|\boffice\b[^.;]{0,30}\bdays? (?:a|per|each) week\b"
                 r"|\bin[- ]person\b|\bon-?site\b|\bin[- ]office\b|\bpresencial"
                 # "2 days a week from home": the others are at the office
                 r"|\b(?:[1-4]|one|two|three|four|un|dos|tres|cuatro|eine?|zwei|drei|vier) (?:days?|dias?|tage?)"
                 r"(?: (?:a|per|each|of|de|la|por|al|en|im|pro|week|semana|woche|work|working|trabajo)){0,5}"
                 r" (?:remot\w*|teletrabajo|home ?office|from home|desde casa)\b")
_REMOTE_HINTS = (r"#li-remote|\b(?:fully|100 ?%|full|completely|permanently)[ -]remote\b"
                 r"|\bremote[ -](?:first|only|position|role|job|company|team|work)\b|\bwork(?:ing)? (?:\w+ )?remotely\b"
                 r"|\bremote (?:within|from|in|across|anywhere)\b|\b100 ?% (?:en )?remoto\b|\bteletrabajo\b"
                 r"|\bfully distributed\b|\bdistributed company\b"
                 r"|\b(?:hybrid|office|on-?site)(?: or |/)(?:fully )?remote\b|\bremote(?: or |/)hybrid\b")

# "It is not possible to work remotely", "remote work is not possible", "sin opción de teletrabajo", "no hybrid": what
# a description denies is taken out before those are looked for. Only with the words such sentences have in between: the
# lists of a job page come without their line ends ("No night shifts Fully remote", "Sponsorship not available Remote
# position"). "Remote work is not allowed outside Spain" denies nothing to somebody in it
_WAY = r"\b(?:remot\w*|teletrabajo|hybrid|hibrid[oa]|on-?site|in[- ](?:person|office)|presencial)\b"
_WAYS = rf"{_WAY}(?:(?:/| or | nor | o | ni )(?:fully )?{_WAY}){{0,2}}"
_NOT = r"(?:no[nt]?|nicht|cannot|\w+n['’]t)"
_DENIED = re.compile(
    rf"\b(?:(?:{_NOT}|never|unable|without|sin|keine?)(?: (?:an?|any|the|to|for|of|as|be|fully|completely|100 ?%"
    r"|currently|able|open|eligible|suitable|(?:available|possible|offered)(?= (?:to|for|as) )|offer(?:ing)?|provide"
    r"|support|allow|permit|accommodate|consider|need|have|options?|possibility|done|performed|work|se|hay|es|un|puesto"
    r"|trabajo|el|la|en|de|con|\w+mos|tiene|cuenta|ofrece\w*|existe|incluye|admite|permite|contempla|posible"
    rf"|posibilidad|opcion)){{0,5}}[ -]{_WAYS}"
    rf"|{_WAYS}(?: (?:work\w*|options?|arrangements?|presence|in \w+|for this \w+|is|are|can|will|\w+ly|es|ist"
    rf"|leider)){{0,4}}:? {_NOT}(?: (?:be|currently|esta|es))? (?:possible|posible|moglich|available|disponible"
    r"|offered|allowed|permitted|supported|considered|required|an option|una opcion))\b"
    r"(?!(?: \w+){0,3} (?:outside|following|fuera)\b)")

# Sentences of a description that say from where the job can be done, for when the location says nothing. HERE and
# THERE stand for the profile's fragments `here` (places that are fine) and `there` (places that are not)
_HINTS_YES_HERE = (
    r"\b(?:remote(?:ly)?|based|located|live|living|reside|candidates|anyone|hire|hiring|work(?:ing)? from)\b"
    r"[^.;:!?]{0,60}\b(?:in|within|from|across)\W{1,2}HERE\b",
    r"\b(?:remote|anywhere in|work(?:ing)? from)\W{1,3}HERE\b",
)
_HINTS_YES = (
    r"\b(?:work|working|remote(?:ly)?|live|based) (?:from )?"
    r"(?:anywhere(?! (?:in|within) (?:the )?(?:u|americas|canada|north|latam))|worldwide|globally)\b",
    r"\banywhere in the world\b",
)
_HINTS_NO_THERE = (
    r"\b(?:must|need to|required to|have to|should|only|currently)\b[^.;:!?]{0,60}"
    r"\b(?:based|located|reside|residing|live|living|residents?|citizens?|hire|hiring)\b[^.;:!?]{0,30}"
    r"\b(?:in|within|of) THERE",
    r"\b(?:remote|anywhere)\W{1,3}(?:(?:in|within|across|from)\W{1,2})?THERE",
    r"\b(?:authori[sz]ed|eligible|legally able|right|authorization|permission) to work (?:\w+ ){0,2}in THERE",
)
_HINTS_NO = (
    r"\bu\.?s\.?[- ](?:based|only|citizens?|persons?)\b",      # not a hint against it for someone who lives there
)
_US_IN_TITLE = re.compile(r"\bUS\b|\bU\.S\.")
_OFFICE, _REMOTELY = re.compile(_OFFICE_HINTS), re.compile(_REMOTE_HINTS)

_PATTERNS = ("target_cities", "home", "remote_in_home", "region", "region_partial", "region_countries", "region_hours",
             "other_places_in_title")                       # regular expressions; a missing one matches nothing
_GENERIC = (("world", WORLD), ("remote", REMOTE), ("filler", FILLER))       # a missing one is the generic pattern
_FRAGMENTS = ("home_name", "here", "there")                 # pieces of the patterns built here
_WORDS = ("home_code", "home_label", "home_token")          # plain text

logger = log.get("offers.location")


class _Profile:
    """The profile of the settings with the generic patterns filled in and every pattern compiled, once.

    A key that is missing matches nothing, and so does a pattern that is not a valid regular expression: its key is
    kept in `invalid`, for `check_profile` to say so before a sync starts.
    """

    def __init__(self, raw):
        raw = raw if isinstance(raw, dict) else {}
        self.exists = bool(raw)
        self.invalid = []

        def text(key):
            value = raw.get(key)
            return value if isinstance(value, str) and value else None

        for key in _WORDS:
            setattr(self, key, text(key))
        for key in _PATTERNS:
            setattr(self, key, self._compiled(key, text(key)))
        for key, default in _GENERIC:
            setattr(self, key, self._compiled(key, text(key) or default))
        home_name, here, there = (text(key) for key in _FRAGMENTS)
        self.home_name = home_name if self._compiled("home_name", home_name) else None
        # The country and nothing else ("Portugal", "(Portugal)"), and the country named inside a title
        self.only_home_name = self._compiled("home_name", home_name and rf"^\W*{home_name}\W*$")
        self.home_name_word = self._compiled("home_name", home_name and rf"\b{home_name}\b")
        # (what says the user can apply from where they are, what says only people elsewhere can)
        yes = [self._compiled("here", h.replace("HERE", here)) for h in _HINTS_YES_HERE] if here else []
        yes += [re.compile(h) for h in _HINTS_YES]
        no = [self._compiled("there", h.replace("THERE", there)) for h in _HINTS_NO_THERE] if there else []
        self.us_home = self.home_code == "US"
        no += [] if self.us_home else [re.compile(h) for h in _HINTS_NO]
        self.hints_yes = [h for h in [*yes, self.region_hours] if h is not None]
        self.hints_no = [h for h in no if h is not None]
        # The country code as it is written (in capitals), and the same in the text that is compared
        in_places = bool(self.home_code) and raw.get("home_code_in_places") is not False
        self.code_written = re.compile(rf"\b{re.escape(self.home_code)}\b") if in_places else None
        self.code_normalised = re.compile(rf"\b{re.escape(norm(self.home_code))}\b") if in_places else None
        self.remote_wanted = raw.get("remote_wanted") is not False
        window = raw.get("utc_window")
        numbers = isinstance(window, (list, tuple)) and all(isinstance(x, (int, float)) for x in window)
        self.utc_window = tuple(window) if numbers and len(window) == 2 else None
        self.invalid = [key for key in (*_WORDS, *_PATTERNS, *_FRAGMENTS, *(k for k, _ in _GENERIC))
                        if key in self.invalid]            # each key once, in the order they are documented

    def _compiled(self, key, pattern):
        if not pattern:
            return None
        try:
            return re.compile(pattern)
        except (re.error, RecursionError, OverflowError):
            self.invalid.append(key)
            return None


def profile():
    """The location profile of the settings, or None when the user has no preference."""
    raw = config.get("search.location")
    return raw if isinstance(raw, dict) and raw else None


def fingerprint():
    """The profile in force, in a few letters: whether an offer fits is worked out once, with the one there is when it
    is read."""
    return hashlib.sha256(json.dumps(profile(), sort_keys=True, default=repr).encode("utf-8")).hexdigest()[:16]


_last = ("", _Profile(None))        # the profile compiled last, with the settings it was made from (as text)


def _load():
    """The profile, compiled again only when its content changes: it is looked at for every place of every offer."""
    global _last
    raw = profile()
    content = json.dumps(raw, sort_keys=True, default=repr)
    known, compiled = _last
    if known != content:
        compiled = _Profile(raw)
        _last = (content, compiled)
    return compiled


def check_profile():
    """Raise ListlarkError `location_profile_invalid` (key) if a pattern of the profile is not a valid regular
    expression. Called before a sync starts: everywhere else such a pattern simply matches nothing, which would
    quietly put every offer in the wrong group."""
    invalid = _load().invalid
    if invalid:
        logger.warning("The location profile has a pattern that is not a regular expression: %s", invalid[0])
        raise ListlarkError("location_profile_invalid", key=invalid[0])


def _hit(pattern, text):
    return pattern is not None and pattern.search(text) is not None


def _remove(pattern, text):
    """(the text without what the pattern matches, how many times it matched)"""
    return pattern.subn(" ", text) if pattern is not None else (text, 0)


# ---------- names of countries ----------

def country_label(code):
    """The country a site gives by its code, as it is shown in place names: "PT" → "Portugal". What is not the code of
    a country stays as it is."""
    p = _load()
    if code and code == p.home_code and p.home_label:
        return p.home_label
    known = country(code)
    return known.en if known else code or ""


# ---------- what a place names ----------

def _has(pattern, t, place, p):
    """Is a name of the user's (one of their cities, their country) in a place or a title (`t`: as it is compared), and
    not that of a city elsewhere called the same ("Cambridge, Massachusetts")?"""
    return pattern is not None and any(not is_elsewhere(found[0], place, p.home_code, _hit(p.home, found[0]))
                                       for found in pattern.finditer(t))


def _zones(place, p):
    t = norm(place)
    found = set()
    # The country code, as it is written (in capitals): in lower case it may be an ordinary word
    if p.code_written and p.home_token and p.code_written.search(str(place or "")):
        t = p.code_normalised.sub(lambda m: p.home_token, t)
    if re.search(r"\b(?:utc|gmt)", t):                  # "UTC-3 to UTC+3": fine if the user's own offset is inside
        hours = [int(h.replace(" ", "")) for h in re.findall(r"[+-] ?\d{1,2}", t)]
        if hours:
            inside = p.utc_window is not None and min(hours) <= p.utc_window[1] and max(hours) >= p.utc_window[0]
            found.add("region" if inside else "other")
    t, partial = _remove(p.region_partial, t)
    if partial:                                         # a part of the region where the home country is not
        found.add("other")
    if says_home(place, p.home_code) or _has(p.home, t, place, p):          # says_home: "Tampa, FL" too
        found.add("home")
    elif _hit(p.home, t):
        found.add("other")
    t = _remove(p.home, t)[0]
    for zone, pattern in (("region", p.region), ("world", p.world)):
        t, times = _remove(pattern, t)
        if times:
            found.add(zone)
    if re.search(r"[a-z]{2,}", _remove(p.filler, t)[0]):
        found.add("other")
    return found


def zones(place):
    """What a short text such as "Remote - Worldwide" names: a subset of {"home", "region", "world", "other"}.

    Without a profile only "world" and "other" can be told apart."""
    return _zones(place, _load())


def works(zones):
    """Can the user work from there? ("Anywhere in the US" is world + other: no.)"""
    return bool(zones & {"home", "region"}) or ("world" in zones and "other" not in zones)


def pieces(locations):
    """["Remote - Portugal; Berlin or Paris"] → ["Remote - Portugal", "Berlin", "Paris"]"""
    parts = (t.strip() for l in locations if l for t in re.split(r"[;|/·•\n]|\s(?:or|and|y|o)\s", str(l)))
    return list(dict.fromkeys(t for t in parts if t))


def _title_zone(title, p):
    """The zone a job title names: "home", "region" (also for worldwide), "other" or ""."""
    t = _remove(p.region_partial, norm(title))[0]
    if _has(p.home, t, title, p) or (p.us_home and _US_IN_TITLE.search(title)):
        return "home"
    if _hit(p.region, t) or re.search(r"\b(?:worldwide|anywhere)\b", t):
        return "region"
    return "other" if _hit(p.other_places_in_title, t) or _US_IN_TITLE.search(title) else ""


# ---------- hints in the description ----------

def work_mode_from_description(t):
    """"remote", "hybrid" or "" from a description already in lower case and without accents.

    Only when it speaks of one of the two and not of the other: many remote offers mention an office too."""
    t = _DENIED.sub(" ", t)
    office, remote = _hit(_OFFICE, t), _hit(_REMOTELY, t)
    return "" if office == remote else "remote" if remote else "hybrid"


# ---------- does it fit? ----------

def classify(d):
    """("yes" | "maybe" | "no", reason code) for what a site reader returned: its `locations`, `countries`, `work_mode`,
    `title` and `description`."""
    p = _load()
    if not p.exists:
        return "yes", ""
    places = pieces(d["locations"])
    if any(_has(p.target_cities, norm(l), l, p) for l in places):
        return "yes", ""

    title, description = _title_zone(d["title"], p), _DENIED.sub(" ", norm(d["description"]))
    found, countries = [_zones(l, p) for l in places], [_zones(c, p) for c in d["countries"]]
    hint_yes = any(_hit(h, description) for h in p.hints_yes)
    hint_no = any(_hit(h, description) for h in p.hints_no)
    in_home = any("home" in z for z in found)
    # The country and nothing else, without a city: it may be one of the target cities or any other
    only_country = p.only_home_name is not None and any(
        z == {"home"} and _hit(p.only_home_name, _remove(p.filler, norm(l))[0])
        for z, l in zip(found, places))

    # Which of those places are remote? If the site does not give the work mode, the ones that say "remote"
    mode, remote = d["work_mode"], []
    if mode == "remote":
        remote = found
    elif not mode:
        remote = [z for z, l in zip(found, places) if _hit(p.remote, norm(l))]
        if not remote:
            mode = work_mode_from_text(" ".join([*places, d["title"]])) or work_mode_from_description(description)
        if mode == "remote" or not all(remote):         # "Hamburg / Remote": from where, the other places say
            remote = found

    if remote or mode == "remote":
        if not p.remote_wanted:
            return "no", "not_in_target_cities"
        good = [z for z in [*remote, *countries] if works(z)]
        if good:
            if title == "other" and not any(z & {"home", "region"} for z in good):
                return "no", "title_other_region"
            return "yes", ""
        if (remote and all(remote)) or any("other" in z and _hit(p.remote, norm(l)) for z, l in zip(found, places)):
            # It names a specific place that is not the user's
            if title in ("home", "region"):
                return "maybe", "title_mentions_home_or_region"
            return ("maybe", "check_remote_from_home") if in_home else ("no", "remote_not_from_home")
        # A bare "Remote": it only counts if the title or the description say from where
        if title:
            return ("no", "remote_not_from_home") if title == "other" else ("yes", "")
        if hint_yes and not hint_no:
            if countries and not any(_hit(p.region_countries, norm(c)) for c in d["countries"]):
                return "maybe", "description_mentions_home"
            return "yes", ""
        return "no", "remote_not_from_home" if hint_no else "remote_region_unspecified"

    if mode:        # hybrid or on site, and not in a target city
        if only_country:
            return "maybe", "check_city_in_home"
        if _hit(p.home_name_word, norm(d["title"])):
            return "maybe", "title_mentions_home"
        if in_home and _hit(p.remote_in_home, description):
            return "maybe", "check_remote_from_home"
        return "no", "not_in_target_cities"

    if any(z & {"region", "world"} and "other" not in z for z in found):
        return "yes", ""        # it says the region or the world: that is not an office
    if in_home:
        return ("maybe", "remote_unspecified") if only_country else ("no", "not_in_target_cities")
    if any("other" in z for z in found):
        return ("maybe", "title_mentions_home") if title == "home" else ("no", "not_in_target_cities")
    return "no", "location_unspecified"


# ---------- how places are shown ----------

def _interest(place, p):
    """To show first the places that matter: 0 a target city, 1 the home country, 2 anywhere else that works, 3 the
    rest."""
    z = _zones(place, p)
    return 0 if _has(p.target_cities, norm(place), place, p) else 1 if "home" in z else 2 if works(z) else 3


def display_locations(d):
    """Where the job is, short and without repeating "Remote" ("Portugal (Remote)" → "Portugal"): the places without
    repeats, or the countries it can be done from if there are none, the ones that matter first."""
    cleaned = []
    for l in d["locations"] or []:
        l = re.sub(NOT_DENIED + r"\b(?:100 ?% |fully )?(?:remotely|remote|en remoto|remoto)\b(?:\s+(?:in|from|within)\b)?",
                   "", str(l or ""), flags=re.I)
        l = re.sub(r"\s+", " ", re.sub(r"\(\s*\)", "", l)).strip(" -–—,;:/|·")
        if l.startswith("(") and l.endswith(")"):
            l = l[1:-1].strip()
        cleaned.append(l)
    cleaned = [l for l in dict.fromkeys(cleaned) if l] or list(dict.fromkeys(c for c in d["countries"] if c))
    p = _load()
    cleaned.sort(key=lambda l: _interest(l, p))
    return cleaned
