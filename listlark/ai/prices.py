"""What the pay-per-use models cost: one table, with the date the prices were taken. Edit it here when they change.

Prices are in US dollars per million tokens. Engines used with a subscription (Claude Code, Codex) and models running
on this computer have no price: nothing is paid apart for them, and no cost is ever shown for them.

Every figure built from this table is an approximation, and is shown as one: the tokens of a question are counted
before it is asked by a rule of thumb (`cost.tokens`), and a model that thinks before it answers uses an amount of
output nobody knows in advance.

OpenAI-compatible services have no entry: their models and prices are too many and change too often. The user can
give the price of the model they use in the settings (`ai.prices`: {"input": dollars per million input tokens,
"output": dollars per million output tokens}); without it, a batch shows its tokens and no cost, and the most a
batch may spend is enforced by its number of items alone.
"""

DATE = "2026-12-23"                 # when the prices below were taken
CURRENCY = "USD"

# engine → model → dollars per million tokens of input, of output and, where it is not CACHE_READ_FACTOR times the
# input, of input read from the cache
PER_MILLION = {
    "anthropic": {
        "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20},
        "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10},
        # up to 100K tokens of prompt (the questions of this app are far below that)
        "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
    },
}

# Prompt caching: input written to the cache costs this many times the input price, and input read from it this many
# times unless the model has a price of its own for it (see `cache_read`)
CACHE_WRITE_FACTOR = 1.25
CACHE_READ_FACTOR = 0.10

# A web search, apart from its tokens (Anthropic: 10 dollars per 1,000 searches)
PER_SEARCH = {"anthropic": 0.01}


def _price(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def of(engine, model, custom=None):
    """{"input", "output", "search"} (and "cache_read" for some models) in dollars per million tokens (and per
    search) for this engine and model, or None when it is not known. `custom`: the prices the user gave in the
    settings, used for engines without a table of their own."""
    table = PER_MILLION.get(engine)
    if table is not None:
        known = table.get(model)
        return {**known, "search": PER_SEARCH.get(engine, 0.0)} if known else None
    custom = custom if isinstance(custom, dict) else {}
    given = _price(custom.get("input")), _price(custom.get("output"))
    return {"input": given[0], "output": given[1], "search": 0.0} if None not in given else None


def cache_read(prices):
    """What a million tokens read from the cache cost with these prices (the ones `of` gives)."""
    return prices.get("cache_read", prices["input"] * CACHE_READ_FACTOR)


def table(engine):
    """The prices of an engine as the page shows them: {"date", "currency", "models": {model: {"input",
    "output"}}}."""
    return {"date": DATE, "currency": CURRENCY, "models": {model: {"input": prices["input"], "output": prices["output"]}
                                                          for model, prices in PER_MILLION.get(engine, {}).items()}}
