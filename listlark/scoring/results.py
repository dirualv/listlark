"""What the meters have said about the offers of the last sync, as the page needs it, from what is kept in `store`.

Every result comes out with:

    language        the language it was written in
    assessed_at     when
    outdated        why it might be worth assessing again, if anything: "language" (written in another language than
                    the app's), "profile" (assessed with an older profile), "criterion" (the description of the
                    criterion has changed since). A company's reputation and an offer's pay are about them, not about
                    whoever reads it: the profile plays no part, so only their language counts.
                    Nothing is assessed again by itself: the page offers it (`runner.start` with a scope)
"""

from ..ai import language
from ..profile import profile as profiles
from . import assess, meters, salaries, store


class Context:
    """What the results of one moment are compared with: the app's language, the profile, the criteria."""

    def __init__(self, code=None):
        self.language = language.normal(code) or language.current()
        self.profile = profiles.current_fingerprint()
        self.criteria = meters.criteria()

    def outdated(self, entry, fit=False, criterion=None):
        """Why what is kept in `entry` might be worth assessing again. `fit`: it is the fit of an offer; `criterion`:
        it is what that criterion said."""
        reasons = []
        if language.normal(entry.get("language")) != self.language:
            reasons.append("language")
        if fit and self.profile and entry.get("profile") != self.profile:
            reasons.append("profile")
        if criterion and entry.get("description") != assess.description_fingerprint(criterion):
            reasons.append("criterion")
        return reasons


def _text(value):
    return value if isinstance(value, str) else ""


def _pages(entry):
    return [page for page in entry.get("sources") or [] if isinstance(page, dict)]


# ---------- one result ----------

def fit_result(entry, context):
    fit = entry["fit"]
    return {"score": assess.fit_score(fit), "tentative": entry.get("tentative") is True,
            "sections": {k: fit[k] for k in assess.FIT_WEIGHTS}, "missing": _text(fit.get("missing")),
            "summary": _text(fit.get("summary")), "pros": fit.get("pros"), "cons": fit.get("cons"),
            "language": language.normal(entry.get("language")), "assessed_at": entry.get("assessed_at"),
            "outdated": context.outdated(entry, fit=True), "engine": entry.get("engine")}


def criterion_result(result, criterion, context):
    return {"score": result["score"], "level": meters.level(result["score"]),
            "explanation": _text(result.get("explanation")), "language": language.normal(result.get("language")),
            "assessed_at": result.get("assessed_at"), "outdated": context.outdated(result, criterion=criterion)}


def company_result(entry, context):
    """What is known of a company, or None when there is not enough information."""
    if not entry["enough"]:
        return None
    return {"score": assess.reputation_score(entry), "sections": {k: entry.get(k) for k in assess.REPUTATION_WEIGHTS},
            "identified_as": _text(entry.get("identified_as")), "summary": _text(entry.get("summary")),
            "pros": entry.get("pros"), "cons": entry.get("cons"),
            "sources": [page.get("title") or page.get("url") for page in _pages(entry)],
            "source_links": _pages(entry), "language": language.normal(entry.get("language")),
            "assessed_at": entry.get("assessed_at"), "outdated": context.outdated(entry),
            "engine": entry.get("engine")}


def salary_result(entry, context):
    """What was found out about the pay of an offer. "salary" is None when nothing was."""
    return {"basis": entry["basis"],
            "salary": {k: entry.get(k) for k in ("min", "max", "currency", "period", "only") if k in entry}
            if entry["basis"] != "unknown" else None,
            "why": _text(entry.get("why")), "source_links": _pages(entry),
            "tentative": entry.get("tentative") is True, "language": language.normal(entry.get("language")),
            "assessed_at": entry.get("assessed_at"), "outdated": context.outdated(entry),
            "engine": entry.get("engine")}


# ---------- all of them ----------

def results(offers, context=None):
    """{"fit": {offer id: fit}, "reputation": {offer id: reputation, or None when there is not enough information
    (or no company to look up)}, "criteria": {offer id: {criterion id: result}}, "salary": {offer id: what was found
    out about its pay, for the offers that publish none}}. Offers that have not been assessed, and companies that
    have not been looked up, are not there. Shown even with the meters switched off. `context`: what to compare them
    with (by default, the app's language and profile as they are now)."""
    context = context or Context()
    current = store.load(store.offers_file())
    fits, criteria, pay = {}, {}, {}
    for o in offers:
        entry = current.get(o["id"]) or {}
        if assess.fit_usable(entry.get("fit")):
            fits[o["id"]] = fit_result(entry, context)
        kept = entry.get("criteria") if isinstance(entry.get("criteria"), dict) else {}
        said = {c["id"]: criterion_result(kept[c["id"]], c, context) for c in context.criteria
                if assess.criterion_usable(kept.get(c["id"]))}
        if said:
            criteria[o["id"]] = said
        if salaries.usable(entry.get("salary")) and not salaries.has_figures(o.get("salary")):
            pay[o["id"]] = salary_result(entry["salary"], context)
    return {"fit": fits, "reputation": reputations(offers, context), "criteria": criteria, "salary": pay}


def reputations(offers, context=None):
    context = context or Context()
    current, by_id = store.load(store.companies_file()), {}
    for o in offers:
        if o.get("location_fit") == "no":
            continue
        key = assess.company_key(o.get("company"))
        if not key:
            by_id[o["id"]] = None           # no company to look up
        elif assess.company_usable(current.get(key)):
            by_id[o["id"]] = company_result(current[key], context)
    return by_id
