"""The summarised profile: what the AI wrote from the CV, in the app's language, as the user reviewed and edited it.

It is kept in the state folder (`profile.json`), readable by the user only:

    {
      "version": 1,
      "profile": {
        "headline": "Paediatric nurse with eight years on hospital wards",
        "summary": "…",
        "experience": [{"role", "organisation", "period", "summary"}],      // the most recent first, at most 12
        "skills": ["…"], "sectors": ["…"],
        "languages": [{"language": "Portuguese", "level": "native"}],
        "seniority": "entry" | "junior" | "mid" | "senior" | "lead" | "executive" | "",
        "years_experience": 8 | null,
        "wants": ["…"], "avoids": ["…"], "locations": ["…"],
        "notes": "…"                       // anything else the user wants the AI to know (written by the user)
      },
      "language": "es",                    // the language it was written in
      "source": {"cv_sha256": "…", "cv_name": "My CV.pdf"} | null,     // the CV it was written from
      "generated_at": "…", "edited_at": "…" | null, "engine": "…", "model": "…"
    }

`out_of_date` (in `describe`) says that the CV has changed since the profile was written: the page offers to write it
again, and nothing is written again by itself. The fit of each offer notes the `fingerprint` of the profile it was
assessed with, so that the page can tell which offers were assessed with an older profile.
"""

import hashlib
import json

from .. import jsonstore, log, paths, timeutil
from ..ai import cost, engine, language, prompts
from ..ai import settings as ai_settings
from ..errors import ListlarkError
from . import curriculum as cv

VERSION = 1
SENIORITY = ("entry", "junior", "mid", "senior", "lead", "executive")
TEXTS = {"headline": 200, "summary": 1200, "notes": 4000}
LISTS = {"skills": (40, 80), "sectors": (15, 80), "wants": (10, 200), "avoids": (10, 200), "locations": (10, 120)}
EXPERIENCE = (12, {"role": 120, "organisation": 120, "period": 60, "summary": 400})
LANGUAGES = (10, {"language": 40, "level": 40})

logger = log.get("profile")

_TEXT = {"type": "string"}


def _strings(count):
    return {"type": "array", "items": _TEXT, "maxItems": count}


def _object(fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


# What the AI is asked to answer: the profile without the user's own notes
SCHEMA = _object({
    "headline": _TEXT, "summary": _TEXT,
    "experience": {"type": "array", "maxItems": EXPERIENCE[0],
                   "items": _object({name: _TEXT for name in EXPERIENCE[1]})},
    "skills": _strings(LISTS["skills"][0]), "sectors": _strings(LISTS["sectors"][0]),
    "languages": {"type": "array", "maxItems": LANGUAGES[0], "items": _object({name: _TEXT for name in LANGUAGES[1]})},
    "seniority": {"type": "string", "enum": [*SENIORITY, ""]},
    "years_experience": {"type": ["integer", "null"], "minimum": 0, "maximum": 70},
    "wants": _strings(LISTS["wants"][0]), "avoids": _strings(LISTS["avoids"][0]),
    "locations": _strings(LISTS["locations"][0]),
})


def _file():
    return paths.state_file(paths.PROFILE)


# ---------- its shape ----------

def _short(value, limit):
    return " ".join(str(value).split())[:limit] if isinstance(value, str) else ""


def clean(given, strict=False):
    """The profile with every field of its shape, trimmed to its limits. `strict` (what the user sends): a value
    of the wrong kind, or too long, raises ListlarkError `invalid_value` (field) instead of being trimmed or left
    out. What the AI answers is trimmed."""
    if not isinstance(given, dict):
        raise ListlarkError("invalid_value", field="profile")

    def text(value, limit, field, keep_lines=False):
        if value is None and not strict:
            return ""
        if not isinstance(value, str) or (strict and len(value) > limit):
            if strict:
                raise ListlarkError("invalid_value", field=field)
            return ""
        return value.strip()[:limit] if keep_lines else _short(value, limit)

    def items(value, count, field):
        if value is None:
            return []
        if not isinstance(value, list) or (strict and len(value) > count):
            if strict:
                raise ListlarkError("invalid_value", field=field)
            return []
        return value

    out = {name: text(given.get(name, ""), limit, name, keep_lines=name == "notes") for name, limit in TEXTS.items()}
    for name, (count, limit) in LISTS.items():
        kept = {}
        for i, value in enumerate(items(given.get(name), count, name)):
            found = text(value, limit, f"{name}[{i}]")
            if found:
                kept.setdefault(found.lower(), found)       # once, whatever its case
        out[name] = list(kept.values())[:count]
    for name, (count, fields) in (("experience", EXPERIENCE), ("languages", LANGUAGES)):
        entries = []
        for i, entry in enumerate(items(given.get(name), count, name)):
            if not isinstance(entry, dict):
                if strict:
                    raise ListlarkError("invalid_value", field=f"{name}[{i}]")
                continue
            cleaned = {key: text(entry.get(key, ""), limit, f"{name}[{i}].{key}") for key, limit in fields.items()}
            if any(cleaned.values()):
                entries.append(cleaned)
        out[name] = entries[:count]
    seniority = given.get("seniority") or ""
    if seniority not in (*SENIORITY, ""):
        if strict:
            raise ListlarkError("invalid_value", field="seniority")
        seniority = ""
    out["seniority"] = seniority
    years = given.get("years_experience")
    if years is not None and (isinstance(years, bool) or not isinstance(years, (int, float)) or not 0 <= years <= 70):
        if strict:
            raise ListlarkError("invalid_value", field="years_experience")
        years = None
    out["years_experience"] = None if years is None else int(years)
    return out


def fingerprint(content):
    """What tells one profile from another: the first 16 hex digits of the SHA-256 of its JSON."""
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def as_text(content):
    """The profile as it is written into the AI's instructions: the same profile always gives the same text (so
    that it can be cached between questions)."""
    lines = []

    def add(label, value):
        if value:
            lines.append(f"{label}: {value}")

    add("Headline", content.get("headline"))
    add("Summary", content.get("summary"))
    add("Seniority", content.get("seniority"))
    if content.get("years_experience") is not None:
        add("Years of experience", content["years_experience"])
    if content.get("experience"):
        lines.append("Experience:")
        for e in content["experience"]:
            head = " — ".join(x for x in (e.get("role"), e.get("organisation"), e.get("period")) if x)
            lines.append(f"- {head}" + (f": {e['summary']}" if e.get("summary") else ""))
    for label, name in (("Skills", "skills"), ("Sectors", "sectors"), ("Wants", "wants"), ("Avoids", "avoids"),
                        ("Locations", "locations")):
        add(label, "; ".join(content.get(name) or []))
    add("Languages", "; ".join(" ".join(x for x in (entry.get("language"), f"({entry['level']})" if entry.get("level")
                                                    else "") if x) for entry in content.get("languages") or []))
    if content.get("notes"):
        lines.append(f"Notes from the person:\n{content['notes']}")
    return "\n".join(lines)


# ---------- what is kept ----------

def load():
    """What is kept ({"profile", "language", "source", …}), or None if there is no profile."""
    data = jsonstore.read(_file(), None)
    if not isinstance(data, dict) or not isinstance(data.get("profile"), dict):
        return None
    return {**data, "profile": clean(data["profile"])}


def content():
    """The profile itself, or None."""
    data = load()
    return data["profile"] if data else None


def current_fingerprint():
    found = content()
    return fingerprint(found) if found else None


def _store(content_, **more):
    data = {"version": VERSION, "profile": content_, **more}
    jsonstore.write(_file(), data)
    return data


def describe():
    """The profile as the page shows it: {"profile": the profile or None, "language", "generated_at",
    "edited_at", "engine", "model", "cv_name", "out_of_date": the CV changed since it was written, "fingerprint"}."""
    data = load()
    if not data:
        return {"profile": None, "language": None, "generated_at": None, "edited_at": None, "engine": None,
                "model": None, "cv_name": None, "out_of_date": False, "fingerprint": None}
    source = data.get("source") if isinstance(data.get("source"), dict) else {}
    now = cv.fingerprint()
    written_from = source.get("cv_sha256")
    return {"profile": data["profile"], "language": language.normal(data.get("language")),
            **{key: data.get(key) if isinstance(data.get(key), str) else None
               for key in ("generated_at", "edited_at", "engine", "model")},
            "cv_name": source.get("cv_name") if isinstance(source.get("cv_name"), str) else None,
            "out_of_date": bool(now and written_from and now != written_from),
            "fingerprint": fingerprint(data["profile"])}


def save(edited):
    """Keep the profile as the user edited it. Raises ListlarkError `invalid_value` (field)."""
    content_ = clean(edited, strict=True)
    before = load() or {}
    _store(content_, language=before.get("language"), source=before.get("source"),
           generated_at=before.get("generated_at"), edited_at=timeutil.now_iso(), engine=before.get("engine"),
           model=before.get("model"))
    return describe()


def delete():
    try:
        _file().unlink()
    except OSError:
        pass


def generate(requested_language=None, ai=None):
    """Ask the engine chosen (or `ai`) to write the profile from the CV, in the app's language, and keep it (the
    user's notes, if there were any, are kept). Returns (describe(), the usage as a dict).

    Raises ListlarkError `cv_missing` or `cv_text_needed`, or AIError when the engine does not answer.
    """
    ai = ai or ai_settings.current()
    ai.check()
    code = language.current(requested_language)
    # Taken before the text: a CV replaced from here on, while the AI writes, leaves the profile out of date
    source = {"cv_sha256": cv.fingerprint(), "cv_name": cv.name()}
    text, document = cv.text(), None
    if not text:
        if source["cv_sha256"] is None:
            raise ListlarkError("cv_missing")
        document = cv.document() if ai.capabilities().reads_pdf else None
        if document is None:
            raise ListlarkError("cv_text_needed")
    question = engine.Question(
        system=prompts.render("profile_system", language=language.name(code)),
        message=prompts.render("profile_message", cv=text, language=language.name(code)) if text
        else f"The CV is the attached document. Write the profile in {language.name(code)}.",
        schema=SCHEMA, name="profile", document=document, max_output_tokens=16000)
    price = ai_settings.prices_of(ai)
    answer = cost.ask(ai, question, price)
    before = load() or {}
    written = clean(answer.data)
    written["notes"] = (before.get("profile") or {}).get("notes", "")
    _store(written, language=code, source=source, generated_at=timeutil.now_iso(), edited_at=None, engine=ai.kind,
           model=ai.model or answer.model)
    logger.info("Profile written from the CV by %s", ai.kind)
    return describe(), {**answer.usage.as_dict(), "cost": cost.cost_of(answer.usage, price)}


def require():
    """The profile; ListlarkError `profile_missing` if there is none."""
    found = content()
    if not found:
        raise ListlarkError("profile_missing")
    return found
