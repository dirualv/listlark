"""One question to the engine: an offer (its fit and the personal criteria it lacks), or a company (its reputation).

**An offer.** The engine reads the whole offer and answers, in one question, its fit (unless it already has one) and
the personal criteria still missing. The stable part of the question (the instructions, the profile and every
criterion switched on) is the same for every offer, so engines that cache it pay it once. A question calls the criteria
"c1", "c2"… (see `called`).

    fit score   the average of its sections with FIT_WEIGHTS; at most CAP when something essential is missing
    criterion   0 to 100 as the engine gives it, and its level (`meters.level`)

An offer without a real description (fewer than MIN_TEXT characters: an offer known only from a mail alert) gets a
tentative fit, assessed again once its description is known.

**A company.** The engine searches the internet and answers four sections (each 0 to 100, or null when nothing
reliable was found) and where it read it. The score is the average of the known sections with REPUTATION_WEIGHTS,
with the worst of SERIOUS counted on its own too (a company that lays off a lot is not made up for by its pay).
Without enough information there is no score, and that is noted down so that it is not looked up again. Only the
data of the company and of the offer go to the engine, never the user's.
"""

import hashlib
import re
import urllib.parse

from .. import timeutil, urls
from ..ai import engine, language, prompts
from ..errors import AIError
from ..profile import profile as profiles
from ..text import shorten

FIT_WEIGHTS = {"skills": 35, "role": 30, "seniority": 20, "sector": 15}
CAP = 35                                    # the highest score when something essential is missing
MAX_TEXT = 30_000                           # characters of the description that are handed over
MIN_TEXT = 300                              # with fewer there is no real description: the fit is tentative
REPUTATION_WEIGHTS = {"treatment": 40, "stability": 30, "pay": 20, "hiring": 10}
SERIOUS, WORST_WEIGHT = ("treatment", "stability", "pay"), 0.4
MIN_SECTIONS = 2
MAX_SOURCES = 5

_POINTS = {"type": "integer", "minimum": 0, "maximum": 100}
_TEXT = {"type": "string"}
_PHRASES = {"type": "array", "items": _TEXT, "maxItems": 3}


def _object(fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


FIT_SCHEMA = _object({**{k: _POINTS for k in FIT_WEIGHTS}, "missing": _TEXT, "summary": _TEXT, "pros": _PHRASES,
                      "cons": _PHRASES})
CRITERION_SCHEMA = _object({"score": _POINTS, "explanation": _TEXT})
REPUTATION_SCHEMA = _object({
    "identified_as": _TEXT, "enough": {"type": "boolean"}, "why": _TEXT,
    **{k: {"type": ["integer", "null"], "minimum": 0, "maximum": 100} for k in REPUTATION_WEIGHTS},
    "summary": _TEXT, "pros": _PHRASES, "cons": _PHRASES,
    "sources": {"type": "array", "maxItems": MAX_SOURCES, "items": _object({"title": _TEXT, "url": _TEXT})},
})


# ---------- tidying what the engine answers ----------

def phrases(items, count=3, limit=200):
    return [shorten(x, limit) for x in items or [] if isinstance(x, str) and x.strip()][:count]


def points(n):
    return max(0, min(100, round(float(n))))


def description_fingerprint(criterion):
    """What tells one wording of a criterion from another (its description changed: its results are older)."""
    return hashlib.sha256(criterion["description"].encode("utf-8")).hexdigest()[:12]


# ---------- an offer ----------

def called(criteria):
    """{criterion id: what the questions call it}. Its id is made from the name the user gave it, and the shape of an
    answer goes in the command line of Claude Code, which every account of the computer can see."""
    return {c["id"]: f"c{n}" for n, c in enumerate(criteria, 1)}


def offer_schema(with_fit, asked):
    """The shape of the answer about an offer. `asked`: the criteria to assess, as the question calls them."""
    fields = {}
    if with_fit:
        fields["fit"] = FIT_SCHEMA
    if asked:
        fields["criteria"] = _object({name: CRITERION_SCHEMA for name in asked})
    return _object(fields)


def _criteria_block(criteria):
    if not criteria:
        return ""
    names = called(criteria)
    listed = "\n".join(f"- {names[c['id']]}: {c['name']} — {' '.join(c['description'].split())}" for c in criteria)
    return prompts.render("offer_criteria", criteria_list=listed)


def system(content, roles, criteria, code):
    """The stable part of the questions about offers."""
    return prompts.render("offer_system", language=language.name(code), profile=profiles.as_text(content),
                          roles=", ".join(roles), criteria=_criteria_block(criteria))


def _salary(value):
    if not isinstance(value, dict):
        return ""
    if isinstance(value.get("text"), str):
        return value["text"]
    low, high = value.get("min"), value.get("max")
    if not all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in (low, high)):
        return ""
    amount = f"{low:g}" if low == high else f"{low:g}–{high:g}"
    return " ".join(x for x in (amount, str(value.get("currency") or ""), str(value.get("period") or "").lower()) if x)


def message(offer, text, with_fit=True, asked=(), code=None):
    """What the engine is told about one offer (as a sync stores it). `asked`: as in `offer_schema`."""
    where = " · ".join(x for x in (offer.get("work_mode"), ", ".join(offer.get("locations") or [])) if x)
    said = prompts.render("offer_message", title=offer.get("title") or "—", company=offer.get("company") or "—",
                          where=where, salary=_salary(offer.get("salary")), source=offer.get("site") or "",
                          description=text or prompts.text("offer_no_description"), language=language.name(code))
    wanted = []
    if not with_fit:
        wanted.append("This time only the person's own criteria are asked for.")
    if asked:
        wanted.append("Criteria to assess: " + ", ".join(asked) + ".")
    return said + ("\n\n" + " ".join(wanted) if wanted else "")


def offer_question(offer, text, content, roles, criteria, with_fit, asked, code):
    """`criteria`: every criterion switched on; `asked`: as in `offer_schema`."""
    return engine.Question(system=system(content, roles, criteria, code),
                           message=message(offer, text, with_fit, asked, code),
                           schema=offer_schema(with_fit, asked), name="offer", cache=True)


def clean_fit(answer):
    try:
        sections = {k: points(answer[k]) for k in FIT_WEIGHTS}
    except (KeyError, TypeError, ValueError):
        raise AIError("other", "ai_bad_answer") from None
    return {**sections, "missing": shorten(answer.get("missing"), 240), "summary": shorten(answer.get("summary"), 240),
            "pros": phrases(answer.get("pros")), "cons": phrases(answer.get("cons"))}


def clean_criterion(answer, criterion, code):
    try:
        score = points(answer["score"])
    except (KeyError, TypeError, ValueError):
        raise AIError("other", "ai_bad_answer") from None
    return {"score": score, "explanation": shorten(answer.get("explanation"), 240),
            "description": description_fingerprint(criterion), "language": code, "assessed_at": timeutil.now_iso()}


def description(text):
    """The description as it is handed over; "" if it is so short that it is not really one."""
    text = " ".join(str(text or "").split())[:MAX_TEXT]
    return text if len(text) >= MIN_TEXT else ""


def fit_score(fit):
    n = round(sum(fit[k] * weight for k, weight in FIT_WEIGHTS.items()) / sum(FIT_WEIGHTS.values()))
    return min(n, CAP) if fit.get("missing") else n


def fit_usable(fit):
    return isinstance(fit, dict) and all(isinstance(fit.get(k), (int, float)) and not isinstance(fit.get(k), bool)
                                         for k in FIT_WEIGHTS)


def criterion_usable(result):
    score = result.get("score") if isinstance(result, dict) else None
    return isinstance(score, (int, float)) and not isinstance(score, bool)


# ---------- a company ----------

def company_name(company):
    """"Acme (via Jobsite)" → "Acme"."""
    return re.sub(r"\s*\(v[ií]a [^)]*\)", "", str(company or ""), flags=re.I).strip()


def company_key(company):
    """What each company is stored under, however its name is written."""
    return urls.slug_key(company_name(company))


def company_question(offer, code):
    where = ", ".join(offer.get("locations") or [])
    return engine.Question(
        system=prompts.render("reputation_system", language=language.name(code)),
        message=prompts.render("reputation_message", today=timeutil.now().date().isoformat(),
                               name=company_name(offer.get("company")), title=offer.get("title") or "",
                               place=where, url=offer.get("url") or "", language=language.name(code)),
        schema=REPUTATION_SCHEMA, name="reputation", search=True)


def _host(url):
    """The host of a web address, "" if it has none that can be read ("https://www.[company].com")."""
    try:
        return urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _links(listed, seen):
    """The sources the engine named, as {"title", "url"} with a web address; when the engine reports the pages its
    searches read (`seen`), a named address must be among them, and those pages fill in what it did not name."""
    known = {page["url"] for page in seen}
    found = {}
    for item in listed or []:
        url = item.get("url") if isinstance(item, dict) else None
        if isinstance(url, str) and url.startswith(("https://", "http://")) and len(url) <= 500 \
                and (not known or url in known) and _host(url):
            found.setdefault(url, {"title": shorten(item.get("title"), 120) or _host(url), "url": url})
    for page in seen:
        if len(found) >= MAX_SOURCES:
            break
        found.setdefault(page["url"], {"title": shorten(page.get("title"), 120), "url": page["url"]})
    return list(found.values())[:MAX_SOURCES]


def clean_company(answer, seen, code, engine_kind, model):
    try:
        sections = {k: None if answer[k] is None else points(answer[k]) for k in REPUTATION_WEIGHTS}
    except (KeyError, TypeError, ValueError):
        raise AIError("other", "ai_bad_answer") from None
    enough = answer.get("enough") is True and sum(n is not None for n in sections.values()) >= MIN_SECTIONS \
        and any(sections[k] is not None for k in SERIOUS)
    return {**sections, "enough": enough, "why": shorten(answer.get("why"), 240),
            "identified_as": shorten(answer.get("identified_as"), 120), "summary": shorten(answer.get("summary"), 240),
            "pros": phrases(answer.get("pros")), "cons": phrases(answer.get("cons")),
            "sources": _links(answer.get("sources"), seen), "language": code, "assessed_at": timeutil.now_iso(),
            "engine": engine_kind, "model": model}


def reputation_score(entry):
    known = {k: weight for k, weight in REPUTATION_WEIGHTS.items() if entry.get(k) is not None}
    average = sum(entry[k] * weight for k, weight in known.items()) / sum(known.values())
    worst = min(entry[k] for k in SERIOUS if entry.get(k) is not None)
    return round(average * (1 - WORST_WEIGHT) + worst * WORST_WEIGHT)


def company_usable(entry):
    """Is it an entry as they are kept? Without enough information it is one too (no score, not looked up again)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("enough"), bool):
        return False
    if not all(entry.get(k) is None or (isinstance(entry.get(k), (int, float)) and not isinstance(entry.get(k), bool))
               for k in REPUTATION_WEIGHTS):
        return False
    return not entry["enough"] or any(entry.get(k) is not None for k in SERIOUS)
