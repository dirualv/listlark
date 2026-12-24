"""Text helpers shared by every reader: cleaning HTML, comparing without accents, picking values out of markup.

Whole pages written by strangers go through here, so nothing in this module may take more than one pass over its
input: a pattern such as `<[^>]+>` looks innocent, but on a page that is mostly "<" it starts again from every one
of them, and the seconds become hours. The scanning below gives exactly what those patterns gave, in one pass.
"""

import codecs
import html
import re
import unicodedata

MAX_DESCRIPTION = 30_000        # characters of a job description that are kept and looked at
MAX_TAG = 100_000               # a single "tag" longer than this is not markup: it is left alone
_PIECE = 300                    # characters whose accents are taken apart at a time (see `decomposed`)
# The letters that are not a plain one with an accent
_PLAIN = str.maketrans({"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})
# Legal forms and words that do not tell one company from another ("de", of "S.A. de C.V."); web/js/postings.js has the
# same list
LEGAL_FORMS = frozenset((
    "gmbh", "ggmbh", "ag", "se", "kg", "kgaa", "ug", "ohg", "gbr", "ev", "sl", "slu", "sa", "sau", "cb", "sas",
    "sarl", "srl", "spa", "bv", "nv", "inc", "llc", "llp", "ltd", "limited", "plc", "co", "corp", "corporation",
    "company", "oy", "oyj", "ab", "as", "aps", "kft", "sp", "zoo", "sro", "doo", "pty", "pte", "pvt", "lda", "ltda",
    "ek", "eg", "eu", "lp", "na", "ca", "sc", "cv", "kk", "gk", "de"))

_CLOSERS = {"script": re.compile(r"</script>", re.I), "style": re.compile(r"</style>", re.I),
            "title": re.compile(r"</title>", re.I)}


def decode(data, charset=""):
    """Bytes as text, in the encoding whoever sends them says; in UTF-8 if it says none or one that is not for texts
    (Punycode, for the names of sites, takes hours with a long one)."""
    try:
        name = codecs.lookup(charset or "utf-8").name
        return data.decode("utf-8" if name == "punycode" else name, "replace")
    except (LookupError, ValueError):
        return data.decode("utf-8", "replace")


def strip_tags(text):
    """`text` with every tag replaced by a space: what `re.sub(r"<[^>]+>", " ", text)` gives, in one pass."""
    out, start = [], 0
    while True:
        opening = text.find("<", start)
        closing = text.find(">", opening + 1) if opening >= 0 else -1
        if closing < 0:                     # no ">" ahead: nothing else can be a tag
            out.append(text[start:])
            return "".join(out)
        if closing == opening + 1:          # "<>" is not a tag: the "<" stays
            out.append(text[start:opening + 1])
            start = opening + 1
            continue
        out.append(text[start:opening])
        out.append(" ")
        start = closing + 1


def tags(page, name):
    """Every `<name …>` tag of a page, as written: what `re.findall(rf"<{name}\\b[^>]*>", page, re.I)` gives, in
    one pass. Tags longer than MAX_TAG are left out."""
    found, end = [], -1
    for opening in re.finditer(rf"<{re.escape(name)}\b", page, re.I):
        if opening.start() <= end:          # inside the tag before
            continue
        closing = page.find(">", opening.end())
        if closing < 0:
            break
        end = closing
        if closing - opening.start() < MAX_TAG:
            found.append(page[opening.start():closing + 1])
    return found


def title_of(page):
    """What is between `<title…>` and `</title>` in a page ("" if there is no title): group 1 of
    `<title[^>]*>(.*?)</title>`, in one pass."""
    opening = re.search(r"<title", page, re.I)
    closing = page.find(">", opening.end()) if opening else -1
    if closing < 0:
        return ""
    end = _CLOSERS["title"].search(page, closing + 1)
    return page[closing + 1:end.start()] if end else ""


def clean(text, limit=200):
    """Remove HTML tags, entities and surplus white space."""
    if text is None:
        return ""
    cleaned = re.sub(r"\s+", " ", html.unescape(strip_tags(str(text)))).strip()
    return cleaned[:limit].rstrip()


def decomposed(text, form="NFD"):
    """`text` with every accent apart from its letter ("é" as "e" and "´"), for whoever takes the accents out. In
    pieces: the time it takes grows with the square of a run of accents, and a hostile page or mail can be just that."""
    if len(text) <= _PIECE:
        return unicodedata.normalize(form, text)
    return "".join(unicodedata.normalize(form, text[i:i + _PIECE]) for i in range(0, len(text), _PIECE))


def norm(text):
    """Lower case and without accents, to compare."""
    return "".join(c for c in decomposed(str(text or "").lower()) if unicodedata.category(c) != "Mn")


def find(pattern, text, group=1):
    m = re.search(pattern, text, re.S | re.I)
    return m.group(group) if m else ""


def meta(page, name):
    """The value of <meta property|name="name" content="…"> (attributes may come in any order)."""
    for tag in tags(page, "meta"):
        if re.search(rf"""(?:property|name)\s*=\s*["']{re.escape(name)}["']""", tag, re.I):
            m = re.search(r"""content\s*=\s*(["'])(.*?)\1""", tag, re.S | re.I)
            if m:
                return clean(m.group(2))
    return ""


def attribute(tag, name):
    m = re.search(rf"""\b{name}\s*=\s*(["'])(.*?)\1""", tag, re.S | re.I)
    return m.group(2) if m else ""


def as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def name_of(x):
    """The text of a value that may be text or an object {"name": …}."""
    if isinstance(x, dict):
        return clean(x.get("name") or x.get("@value") or "")
    if isinstance(x, list):
        return name_of(x[0]) if x else ""
    return clean(x)


def join_unique(parts, sep=", "):
    seen, out = set(), []
    for part in parts:
        part = clean(part)
        if part and norm(part) not in seen:
            seen.add(norm(part))
            out.append(part)
    return sep.join(out)


def short_list(items, limit=3):
    """Up to `limit` different items joined with " / ", and " / …" if there are more."""
    items = [i for i in dict.fromkeys(clean(i) for i in items) if i]
    text = " / ".join(items[:limit])
    return text + (" / …" if len(items) > limit else "")


def without_code(page):
    """`page` with every script and style block replaced by a space: what
    `re.sub(r"<(script|style)\\b.*?</\\1>", " ", page, flags=re.S | re.I)` gives, in one pass."""
    out, start, unclosed = [], 0, set()
    for opening in re.finditer(r"<(script|style)\b", page, re.I):
        name = opening.group(1).lower()
        if opening.start() < start or name in unclosed:      # inside a block already left out, or never closed
            continue
        closing = _CLOSERS[name].search(page, opening.end())
        if not closing:
            unclosed.add(name)
            continue
        out.append(page[start:opening.start()])
        out.append(" ")
        start = closing.end()
    out.append(page[start:])
    return "".join(out)


def words(value):
    """The words of a text: lower case, in plain letters (é → e, ß → ss), letters and digits only."""
    value = decomposed(str(value or "").lower().translate(_PLAIN), "NFKD")
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", value)


def company_words(name):
    """The words that name a company, without its legal form ("Acme Spain GmbH & Co. KG" → ["acme", "spain"])."""
    found = words(name)
    while True:
        # "S.L.U." comes as single letters
        form = next((n for n in range(1, len(found)) if "".join(found[n:]) in LEGAL_FORMS
                     and (n == len(found) - 1 or all(len(word) == 1 for word in found[n:]))), None)
        if form is None:
            return found
        found = found[:form]


def shorten(value, limit):
    """A text in one line, cut with "…" when it is longer than `limit`; "" for nothing."""
    line = " ".join(str(value or "").split())
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def html_to_text(code, limit=MAX_DESCRIPTION):
    """A job description as plain text, without scripts or styles."""
    return clean(without_code(code or ""), limit)


# How a place or a title says where the job is done, in the languages sites are written in, once through `norm`. Not
# what the job is about: remote sensing, a hybrid cloud, or advising customers "à distance" (by phone). One that is "not
# remote" is on site
NOT_DENIED = r"(?<!\bnot )(?<!\bno )(?<!\bnon[ -])"       # what goes before: "not remote", "no remoto", "non-remote"
REMOTE_WORK = (rf"{NOT_DENIED}\bremot\w*\b"
               r"(?![ -](?:sensing|(?:patient )?monitoring|control(?:led)?)\b)|\bhome[ -]?office\b|\bwfh\b"
               r"|\bwork\w* from home\b|\btele(?:commut|work|trabaj|trabalh|travail|lavor|arbeit)\w*"
               r"|(?:^|[(,/%–-] ?|\b(?:tra[bv]a|lavor)\w+ )l?a distan\w+|\bdistans\w*|\bop afstand\b|\bthuiswerk\w*"
               r"|\bzdaln\w*|\bfjern(?:arbe|job)\w*|\betatyo\w*|\bna dalku\b|\btavmunka\b")
HYBRID = r"\bh[iy]br[iy]d\w*\b(?![ -](?:clouds?|infrastructures?|vehicles?|cars?|apps?)\b)"
HYBRID_WORK = HYBRID + r"|\bibrid\w*|\bsemi[ -]?presencial\w*"
ON_SITE_WORK = (r"presencial|\bon[- ]?site\b|\bin[- ]office\b|\bvor ort\b|\bsur site\b|\bop locatie\b|\bin sede\b"
                r"|\bpa plats\b|\bstacjonarn\w*|\b(?:not?|non)[ -]remot\w*")


def work_mode_from_text(text):
    """"hybrid", "remote", "onsite" or "" from a short text such as a location or a title."""
    t = norm(text)
    for mode, words in (("hybrid", HYBRID_WORK), ("remote", REMOTE_WORK), ("onsite", ON_SITE_WORK)):
        if re.search(words, t):
            return mode
    return ""
