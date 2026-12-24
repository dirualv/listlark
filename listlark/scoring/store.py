"""What the meters have said, as it is kept in the state folder.

`assessments_v2.json`, one entry per offer (by its id):

    {
      "fit": {"skills": 80, "role": 90, "seniority": 70, "sector": 60,       // each from 0 to 100
              "missing": "", "summary": "…", "pros": ["…"], "cons": ["…"]},
      "tentative": false,                   // assessed without a description (assessed again once it is known)
      "language": "es", "profile": "<fingerprint of the profile>", "assessed_at": "…",
      "engine": "…", "model": "…",
      "criteria": {
        "<criterion id>": {"score": 72, "explanation": "…", "description": "<fingerprint of its description>",
                           "language": "es", "assessed_at": "…"}
      },
      "salary": {                           // of an offer that publishes none (see `listlark.scoring.salaries`)
        "basis": "company",                 // "offer" (its text says it), "company", "market" or "unknown"
        "min": 45000, "max": 55000, "currency": "EUR", "period": "YEAR",            // null and "" when unknown
        "only": "min",                      // just when the offer gives one end alone ("from 45,000")
        "why": "…", "sources": [{"title": "…", "url": "https://…"}],
        "tentative": false,                 // looked up without a description (looked up again once it is known)
        "language": "es", "assessed_at": "…", "engine": "…", "model": "…"
      }
    }

`reputation_v2.json`, one entry per company (by `listlark.scoring.assess.company_key`):

    {
      "treatment": 70, "stability": 80, "pay": null, "hiring": 50,         // 0 to 100, or null: nothing known
      "enough": true, "why": "…", "identified_as": "…", "summary": "…", "pros": ["…"], "cons": ["…"],
      "sources": [{"title": "…", "url": "https://…"}],
      "language": "es", "assessed_at": "…", "engine": "…", "model": "…"
    }

Entries are written one by one as they arrive (stopping halfway loses nothing), and forgotten after KEEP_DAYS.
The files are not taken on trust when they are read: an entry that is not an object is no entry.
"""

import threading
from datetime import timedelta

from .. import jsonstore, paths, timeutil

KEEP_DAYS = 60

_lock = threading.Lock()


def offers_file():
    return paths.state_file(paths.ASSESSMENTS_V2)


def companies_file():
    return paths.state_file(paths.REPUTATION_V2)


def load(path):
    data = jsonstore.read(path, {})
    return {key: entry for key, entry in data.items() if isinstance(entry, dict)} if isinstance(data, dict) else {}


def _recent(entry, limit):
    moments = [entry.get("assessed_at")]
    criteria, salary = entry.get("criteria"), entry.get("salary")
    if isinstance(criteria, dict):
        moments += [c.get("assessed_at") for c in criteria.values() if isinstance(c, dict)]
    if isinstance(salary, dict):
        moments.append(salary.get("assessed_at"))
    return any(isinstance(moment, str) and moment >= limit for moment in moments)


def update(path, key, change):
    """Let `change(entry)` (the entry kept under `key`, or {}) return the new entry, and write it. Entries older
    than KEEP_DAYS are forgotten at the same time."""
    with _lock, jsonstore.lock_for(path):
        everything = load(path)
        everything[key] = change(dict(everything.get(key) or {}))
        limit = (timeutil.now() - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
        jsonstore.write(path, {k: v for k, v in everything.items() if _recent(v, limit)})


def save_offer(offer_id, fit=None, criteria=None, **about):
    """Note down what was said about an offer: its `fit` (with `about`: tentative, language, profile, engine…),
    and/or the results of some `criteria` ({id: result}), which join the ones it already had."""
    def change(entry):
        if fit is not None:
            entry.update(fit=fit, **about)
        if criteria:
            entry["criteria"] = {**(entry.get("criteria") if isinstance(entry.get("criteria"), dict) else {}),
                                 **criteria}
        return entry

    update(offers_file(), offer_id, change)


def save_salary(offer_id, salary):
    """Note down what was found out about the pay of an offer, next to whatever else was said about it."""
    update(offers_file(), offer_id, lambda entry: {**entry, "salary": salary})


def save_company(key, entry):
    update(companies_file(), key, lambda _: entry)
