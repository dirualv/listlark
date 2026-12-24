"""What a batch will cost before it runs, and what was really used once it has.

**The estimate** (pay-per-use engines only). Each question is counted before it is asked: its stable part (the
instructions and the profile, the same for every offer), its own part (the offer) and the answer it will get.

    input tokens     the characters of the question / CHARS_PER_TOKEN (a cautious rule of thumb: real text has
                     about 4 characters per token in English, fewer in other languages)
    output tokens    OUTPUT_PER_OFFER for an offer (its JSON and the thinking before it), plus OUTPUT_PER_CRITERION
                     for each personal criterion; REPUTATION_OUTPUT for a company
    a company        also REPUTATION_INPUT tokens of what its web searches bring, and SEARCHES_PER_COMPANY searches
    a salary         the same with SALARY_INPUT, SALARY_OUTPUT and SEARCHES_PER_SALARY (an offer whose own text says
                     what it pays needs no search and costs far less, but that is not known beforehand)
    caching          on an engine that caches (Anthropic), the stable part is paid in full once (a little more, to
                     write it) and at a small part of the price on every later question, if it is at least MIN_CACHED
                     tokens long (shorter ones are not cached by the API)

    cost = input × input price + output × output price + searches × search price   (prices: `listlark.ai.prices`)

It is an approximation and is always shown as one ("about"). Without a known price there are tokens and no cost.

**What was used**: each answer brings the tokens the engine reported (`listlark.ai.engine.Usage`), also one that
cannot be taken (cut short, refused…), which counts all the same; with a known price they become a cost. A service
with a price that reports nothing is counted by the length of the texts, or the cap of a batch would never be
reached. They are added up per month and per engine in `ai_usage.json` (state folder), for the page to show; the last
twelve months are kept.
"""

import json
import math
import threading

from .. import jsonstore, log, paths, timeutil
from ..errors import AIError, ListlarkError
from . import engine, prices as price_table

logger = log.get("ai.cost")

CHARS_PER_TOKEN = 3.5
OUTPUT_PER_OFFER = 1500
OUTPUT_PER_CRITERION = 150
REPUTATION_INPUT = 30000
REPUTATION_OUTPUT = 2000
SEARCHES_PER_COMPANY = 3
SALARY_INPUT = 30000
SALARY_OUTPUT = 1500
SEARCHES_PER_SALARY = 4
MIN_CACHED = 2048
USAGE_FILE = paths.AI_USAGE
MONTHS_KEPT = 12

_lock = threading.Lock()


def tokens(text):
    """About how many tokens a text takes (rounded up)."""
    return math.ceil(len(text or "") / CHARS_PER_TOKEN)


def question(stable, own, output, searches=0, extra_input=0):
    """The count of one question: {"stable", "input", "output", "searches"} in tokens (and searches). `stable` and
    `own`: the texts of its two parts."""
    return {"stable": tokens(stable), "input": tokens(own) + extra_input, "output": output, "searches": searches,
            "same_as": hash(stable)}


def estimate(questions, prices, caches=False):
    """{"input_tokens", "output_tokens", "searches", "cost"} of a list of `question` counts. `prices`: {"input",
    "output", "search"} (per million tokens, and per search), or None when not known (no cost then). `caches`:
    the engine keeps the stable part cached between questions."""
    total_in = total_out = searches = 0
    cost = 0.0
    seen_stable = set()
    for q in questions:
        total_in += q["stable"] + q["input"]
        total_out += q["output"]
        searches += q["searches"]
        if prices is None:
            continue
        stable_price = prices["input"]
        if caches and q["stable"] >= MIN_CACHED:
            # The first question with this stable part writes it to the cache; the next ones read it
            first = q.get("same_as") not in seen_stable
            seen_stable.add(q.get("same_as"))
            stable_price = stable_price * price_table.CACHE_WRITE_FACTOR if first else price_table.cache_read(prices)
        cost += (q["stable"] * stable_price + q["input"] * prices["input"] + q["output"] * prices["output"]) / 1e6
        cost += q["searches"] * prices.get("search", 0.0)
    return {"input_tokens": total_in, "output_tokens": total_out, "searches": searches,
            "cost": round(cost, 4) if prices is not None else None}


def cost_of(usage, prices):
    """What `usage` (an `engine.Usage`) cost with these prices, in dollars; None when the prices are not known or the
    engine reported nothing."""
    if prices is None or not usage.reported:
        return None
    paid = (usage.input_tokens * prices["input"] + usage.output_tokens * prices["output"]
            + usage.cache_write_tokens * prices["input"] * price_table.CACHE_WRITE_FACTOR
            + usage.cache_read_tokens * price_table.cache_read(prices)) / 1e6
    return round(paid + usage.searches * prices.get("search", 0.0), 6)


# ---------- what was used ----------

def ask(e, question, prices, account=None):
    """The answer of the engine `e` to `question`, with what it used noted down (`record`), also when the answer cannot
    be taken. `account(usage, cost)` is told of it too. Raises AIError, like the engine."""
    def used(usage, data=None):
        if prices is not None and not usage.reported:
            usage = engine.Usage(input_tokens=tokens(question.system) + tokens(question.message), requests=1,
                                 output_tokens=tokens(json.dumps(data, ensure_ascii=False)), reported=True)
        spent = cost_of(usage, prices)
        record(e.kind, e.model, usage, spent)
        if account:
            account(usage, spent)

    try:
        answer = e.ask(question)
    except AIError as failure:
        if failure.usage:
            used(failure.usage)
        raise
    used(answer.usage, answer.data)
    return answer


def _file():
    return paths.state_file(USAGE_FILE)


def record(engine_kind, model, usage, cost):
    """Add what one answer used to the count of this month."""
    month = timeutil.now().strftime("%Y-%m")
    key = f"{engine_kind}:{model}" if model else engine_kind

    def change(data):
        data = data if isinstance(data, dict) else {}
        months = data.get("months") if isinstance(data.get("months"), dict) else {}
        this = months.get(month) if isinstance(months.get(month), dict) else {}
        entry = this.get(key) if isinstance(this.get(key), dict) else {}
        for name, value in usage.as_dict().items():
            entry[name] = (entry.get(name) if isinstance(entry.get(name), int) else 0) + value
        if cost is not None:
            known = entry.get("cost")
            entry["cost"] = round((known if isinstance(known, (int, float)) else 0) + cost, 6)
        this[key] = entry
        months[month] = this
        return {"months": {m: months[m] for m in sorted(months)[-MONTHS_KEPT:]}}

    try:
        with _lock:
            jsonstore.update(_file(), {}, change)
    except (ListlarkError, OSError) as e:        # the answer is worth more than its count
        logger.warning("What the AI used could not be noted down: %s",
                       e if isinstance(e, ListlarkError) else type(e).__name__)


def summary():
    """{"currency", "months": {"2026-12": {"engine:model": {"input_tokens", "output_tokens", "cache_read_tokens",
    "cache_write_tokens", "searches", "requests", "cost" (only where a price was known)}}}}."""
    data = jsonstore.read(_file(), {})
    months = data.get("months") if isinstance(data, dict) and isinstance(data.get("months"), dict) else {}
    shown = {}
    for month, engines in months.items():
        if not isinstance(engines, dict):
            continue
        shown[str(month)] = {str(key): {name: value for name, value in entry.items()
                                        if isinstance(value, (int, float)) and not isinstance(value, bool)}
                             for key, entry in engines.items() if isinstance(entry, dict)}
    return {"currency": price_table.CURRENCY, "months": shown}
