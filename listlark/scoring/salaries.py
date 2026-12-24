"""What an offer pays when it publishes no salary: one question to an engine that can search the internet.

**The question.** The engine reads the offer first. Many say what they pay somewhere in their text and nowhere else:
then that is the answer, and nothing is searched. Otherwise it searches the internet for what the company pays for
that job in that place and, failing that, for what similar employers pay there. Only the data of the offer and of its
company go to the engine, with the country the user searches from (`search.location`); never who they are.

    basis    "offer"     the offer itself says it
             "company"   an estimate from what the company pays
             "market"    an estimate from what similar employers pay there
             "unknown"   nothing to rest a figure on: there is none, and that is noted down so that it is not asked
                         again

**What is kept** (`clean`): {"basis", "min", "max", "currency", "period", "why", "sources", "tentative", "language",
"assessed_at", "engine", "model"}, the figures as `listlark.salary` writes them. An engine may say that the offer
states a figure that is not there: it is looked for in its text (`stated`), and one that is not found is kept as an
estimate. An offer that only says where its salary starts, or how far it goes, has `only` too (see `listlark.salary`).
What was estimated without the description of the offer is `tentative`: it is asked again once the description is
known.

**What it is worth to the page.** What the offer itself says is its salary, like a published one. An estimate is
always shown as one, and never hides an offer (see `listlark.server.payloads_v1`).
"""

import re

from .. import timeutil
from .. import salary as salaries
from ..ai import engine, language, prompts
from ..errors import AIError
from ..offers import location
from ..text import shorten
from . import assess

ESTIMATES = ("company", "market")
BASES = ("offer", *ESTIMATES, "unknown")
PERIODS = ("year", "month", "week", "day", "hour")

_AMOUNT = {"type": ["number", "null"], "minimum": 0}
SCHEMA = assess._object({       # noqa: SLF001 — the shape of every question of the meters
    "basis": {"type": "string", "enum": list(BASES)}, "min": _AMOUNT, "max": _AMOUNT,
    "currency": {"type": "string"}, "period": {"type": "string", "enum": list(PERIODS)}, "why": {"type": "string"},
    "sources": {"type": "array", "maxItems": assess.MAX_SOURCES, "items": assess._object(   # noqa: SLF001
        {"title": {"type": "string"}, "url": {"type": "string"}})},
})


def has_figures(salary):
    """Does an offer publish a salary with figures? ("Competitive" is not one.)"""
    return isinstance(salary, dict) and any(
        isinstance(salary.get(end), (int, float)) and not isinstance(salary.get(end), bool) for end in ("min", "max"))


def usable(entry):
    """Is it an entry as they are kept? One without figures (basis "unknown") is one too: it is not asked again."""
    return isinstance(entry, dict) and entry.get("basis") in BASES \
        and (entry["basis"] == "unknown" or has_figures(entry))


# ---------- the question ----------

def known(reputation):
    """What the reputation of a company (as `listlark.scoring.results` gives it, or None) tells of it."""
    said = reputation if isinstance(reputation, dict) else {}
    return " ".join(x for x in (said.get("identified_as"), said.get("summary")) if isinstance(x, str) and x)


def question(offer, text, code, about_company=""):
    """`text`: the description of the offer ("" if it is not known). `about_company`: what is known of its company."""
    where = " · ".join(x for x in (offer.get("work_mode"), ", ".join(offer.get("locations") or [])) if x)
    country = (location.profile() or {}).get("home_label")
    return engine.Question(
        system=prompts.render("salary_system", language=language.name(code)),
        message=prompts.render("salary_message", today=timeutil.now().date().isoformat(),
                               title=offer.get("title") or "—", company=offer.get("company") or "—", where=where,
                               country=country if isinstance(country, str) else "", url=offer.get("url") or "",
                               known=about_company, description=text or prompts.text("offer_no_description"),
                               language=language.name(code)),
        schema=SCHEMA, name="salary", search=True, must_search=False)


# ---------- tidying what the engine answers ----------

# A figure and, if it is in thousands ("61k", or the 61 of "61–74k"), what says so
_WRITTEN = re.compile(rf"{salaries.FIGURE}(?=(\s*(?:k|mil|tsd)\b|\D{{1,8}}\d[\d.,]{{0,12}}\s*(?:k|mil|tsd)\b)?)", re.I)


def stated(amount, text):
    """Is `amount` written in `text`, in any of the usual ways?"""
    for whole, decimals, thousands in _WRITTEN.findall(text or ""):
        n = salaries.figure(whole, decimals)
        if abs(n - amount) < 1 or (thousands and abs(n * 1000 - amount) < 1):
            return True
    return False


def _currency(said):
    said = str(said or "").strip()
    code = salaries.SIGNS.get(said, said).upper()
    return code if re.fullmatch(r"[A-Z]{3}", code) else ""


def _figures(answer):
    """The figures of an answer as a salary, or None if it gives none that can be read."""
    low, high = (n if isinstance(n, (int, float)) and not isinstance(n, bool) and n > 0 else None
                 for n in (answer.get("min"), answer.get("max")))
    currency = _currency(answer.get("currency"))
    if (low is None and high is None) or not currency:
        return None
    period = answer["period"] if answer.get("period") in PERIODS else "year"
    if period == "year" and max(low or 0, high or 0) < salaries.LEAST_A_YEAR:
        low, high = (n and n * 1000 for n in (low, high))
    figures = salaries.make(low, high, currency, period)
    return figures if has_figures(figures) else None


def clean(answer, seen, searched, offer, text, code, engine_kind, model):
    """The entry to keep for an answer. `seen`: the pages its searches read; `searched`: whether it searched (None:
    not known). An estimate given without searching anything is no answer: AIError `ai_search_failed`."""
    basis = answer.get("basis") if answer.get("basis") in BASES else "unknown"
    figures = _figures(answer) if basis != "unknown" else None
    if basis != "offer" and searched is False:
        raise AIError("other", "ai_search_failed", engine=engine_kind, detail="")
    if figures is None:
        basis = "unknown"
    elif basis == "offer":
        said = f"{offer.get('title') or ''}\n{text}"
        if not (stated(figures["min"], said) and stated(figures["max"], said)):
            basis = "company"
        elif not (answer.get("min") and answer.get("max")):
            figures["only"] = "min" if answer.get("min") else "max"
    if basis in ESTIMATES and figures["period"] == "YEAR" and figures["min"] >= 10_000:
        figures.update({end: float(round(figures[end], -3)) for end in ("min", "max")})
    return {"basis": basis, **(figures or {"min": None, "max": None, "currency": "", "period": ""}),
            "why": shorten(answer.get("why"), 400),
            "sources": [] if basis == "offer" else assess._links(answer.get("sources"), seen),    # noqa: SLF001
            "tentative": not text, "language": code, "assessed_at": timeutil.now_iso(), "engine": engine_kind,
            "model": model}
