"""Target roles and the other names they are published under.

A role can have synonyms in the settings (`search.role_synonyms`: {"role in lower case": ["Other name", …]}). An
offer with any of them in its title counts as an offer of the role, on every site, and the LinkedIn search looks for
all of them. The Google search only looks for the role's own name: its searches have a limit of words, and each one is
paid for. Broad names (a bare "Manager" or "Team Lead") make poor synonyms: they bring in many offers of other jobs.

Some words of job titles are written in several ways ("E-commerce", "Ecommerce", "E commerce"), and some titles have
a short form ("Chief Marketing Officer", "CMO"). The setting `search.role_spellings` says which ones count as the
same word: {"ecommerce": ["e-commerce"], "cmo": ["chief marketing officer"]}. The key is the word everything is
turned into; in a spelling, a hyphen stands for a hyphen, a space or nothing at all, and a space for a space. With
that, `matches` and the synonym table take every spelling as one. LinkedIn, which looks for what is written, does
not: for its search a spelling is worth listing as a synonym.
"""

import re
from functools import lru_cache

from .. import config
from ..text import norm

_rules = ("", ())           # the spellings of the settings as last read, and what they compile to

# How an advert says that a job is for every gender (web/js/model.js has the same): letters, as in "(m/w/d)" or "H/F";
# a few words; or a second ending of the word, as in "Enfermero/a", "Lehrer:in" or "Infirmier(e)"
_LETTERS = re.compile(r"(?:^|[\s,(\[–-]{1,4})(\w{1,2}(?:\s*[/|,]\s*(?:\w{1,2}|\*|divers))+)(?![\w/])"
                      r"(?:\s*[)\]])?", re.I)
_WORDS = re.compile(r"[\s,(\[–-]{0,4}\b(?:(?:all|any) genders?|alle geschlechter|gn(?=[)\]]))\b[)\]]?", re.I)
# ("Angestellte/r": the "r" only after an "e", as in capitals "SAS/R" is something else)
_ENDINGS = r"(?:[iI]n(?:nen)?|[aoeAOE]s?|[ns]e|[eè]re|euse|t?rice|frau|mann|s)"
_APART = r"(?:[:*_·•.]|/-?)"
_SECOND_ENDING = (rf"(?:([^\W\d_]{{2}}e)(?:{_APART}r|\(r\))"
                  rf"|([^\W\d_]{{3}})(?:{_APART}{_ENDINGS}|\({_ENDINGS}\))+)(?![\w-])")


def without_gender(name):
    """"Pflegefachkraft (m/w/d)" → "Pflegefachkraft", "Infirmier H/F" → "Infirmier", "Enfermero/a" → "Enfermero"."""
    def unless_other(found):
        letters = set(re.findall(r"\w+", found[1].lower()))      # a man's and a woman's: not "H/W", "I/O" or "C/C++"
        return "" if "m" in letters and letters & set("wfvkh") or {"h", "f"} <= letters else found[0]

    name = _WORDS.sub("", _LETTERS.sub(unless_other, str(name or "")))
    return re.sub(_SECOND_ENDING, r"\1\2", name, flags=re.I if name.isupper() else 0).strip(" ,/–-")


def plain(title):
    """A job title to compare it with others: lower case, without accents or marks of gender, and with C, C++ and C#
    as different words."""
    title = re.sub(r"\b([a-z])\+\+\d*", r"\1pp", norm(without_gender(title)))
    return re.sub(r"\b([a-z])#\d*", r"\1sharp", title)


def clean_role(role):
    """"Senior Staff Nurse (m/f/d)" → "Staff Nurse": that way the offers that say neither come up too."""
    cleaned = re.sub(r"\s+", " ", re.sub(r"[\"“”()|]", " ", without_gender(str(role)))).strip()
    return re.sub(r"^(?:senior|sr\.?)\s+", "", cleaned, flags=re.I)


def _spellings():
    """(the state of the settings these rules were read in; ((pattern, word), …) in the order of the setting).

    Read every time, compiled only when it changes. The setting is written by hand: whatever in it is not a word
    with a list of spellings is left out.
    """
    global _rules
    state = config.version()            # cheap: this is asked for every title of every offer
    if state != _rules[0]:
        rules = []
        for word, spellings in config.table("search.role_spellings").items():
            word = plain(word).strip()
            for spelling in spellings if re.search(r"\w", word) and isinstance(spellings, list) else []:
                pieces = [piece for piece in plain(spelling).strip().split("-") if piece] \
                    if isinstance(spelling, str) else []
                if len(re.findall(r"\w", "".join(pieces))) >= 3:     # shorter than that, it would be found everywhere
                    # Whole words only (also in the plural or with -ing, like the roles themselves): "e commerce"
                    # must not be found in "wholesale commerce"
                    rules.append((re.compile(r"(?<!\w)" + r"[\s-]?".join(map(re.escape, pieces))
                                             + r"(?=(?:s|ing)?(?!\w))"), word))
        _rules = (state, tuple(rules))
    return _rules


def _joined(text):
    """A title or a role to compare it, with the words that are written in several ways in one piece."""
    t = plain(text)
    for pattern, word in _spellings()[1]:
        t = pattern.sub(lambda found, word=word: word, t)       # the word as it is, whatever signs it has
    return t


def _synonyms(role):
    """The other names of a role, from the settings. Read every time: settings can change while the server runs.
    A role is in them as it was typed ("senior staff nurse"), and is searched clean ("Staff Nurse").
    The setting is written by hand: whatever in it is not a list of names is left out (a plain text in the place of
    a list would otherwise be taken letter by letter)."""
    role = _joined(clean_role(role))
    return [without_gender(other) for name, others in config.table("search.role_synonyms").items()
            if isinstance(others, list) and _joined(clean_role(name)) == role
            for other in others if isinstance(other, str) and other.strip()]


def names(role):
    """The role and its other names, without repeats: "Marketing Manager", "Head of Marketing", "Marketing Lead"…"""
    seen = {}
    for name in [role, *_synonyms(role)]:
        seen.setdefault(norm(name), name)
    return list(seen.values())


def _phrase(text):
    """Letters and digits only, separated by one space: "Head of Sales & Marketing" → "head of sales marketing"."""
    return re.sub(r"[^\w]+", " ", _joined(text)).strip()


@lru_cache(256)
def _phrase_pattern(name, spellings):
    """`spellings`: the state of the setting the name is read with, so that a change of it is not missed."""
    return r"\b" + r"\s+".join(map(re.escape, _phrase(name).split())) + r"(?:s|ing)?\b"


def matches(title, role):
    """Is the offer one of the role? Yes, if the title has every word of the role, in any order, or one of its other
    names as it is written: with "Marketing Lead" as another name of "Marketing Manager", "Marketing Lead - EMEA" is
    one, but "Lead Marketing Analyst" is not."""
    t, words = _joined(title), re.findall(r"\w+", _joined(role))
    if not words:           # "&&" is not a role: without this, every title would have "all its words"
        return False
    if all(re.search(rf"\b{re.escape(word)}(?:s|ing)?\b", t) for word in words):
        return True
    others = _synonyms(role)
    state = _spellings()[0]
    return bool(others) and any(re.search(_phrase_pattern(name, state), _phrase(title)) for name in others)
