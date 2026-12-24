"""What every engine shares: the question it is asked, the answer it gives, what it used, and what it can do.

    question = Question(system="You assess…", message="<offer>…</offer>", schema={...}, cache=True)
    answer = engine.ask(question)       # Answer: .data (checked against the schema), .usage, .model, .sources

An engine raises `listlark.errors.AIError` when it does not answer: with a code and details, never a sentence (and
with what was used, if it did answer and the answer cannot be taken).

`system` is the part of a question that stays the same from one question to the next (the instructions and the
profile): the engines that can keep it cached between questions do (`cache`). `message` is what changes (one offer).
`document` hands over a file the engine reads itself: only engines that `reads_pdf` get one.

A question with `search` is one for the internet, and an answer given without searching is not taken
(`ai_search_failed`). When searching is only needed for some answers, the question says so (`must_search=False`):
then the answer says whether the engine searched (`Answer.searched`), and whoever asked decides what that is worth.

What an engine can do (`Capabilities`):

    web_search  it can search the internet (only then are the reputation of companies and the salaries that
                offers do not publish looked up)
    reads_pdf   it can read a PDF itself (a CV that no library on this computer can turn into text)
    billing     "subscription" (the user's plan, nothing paid apart), "pay_per_use" (every question is paid for)
                or "local" (a model running on this computer: free)
"""

from dataclasses import dataclass, field

from ..errors import AIError
from . import schema as schemas

SUBSCRIPTION, PAY_PER_USE, LOCAL = "subscription", "pay_per_use", "local"


@dataclass(frozen=True)
class Capabilities:
    web_search: bool
    reads_pdf: bool
    billing: str

    def as_dict(self):
        return {"web_search": self.web_search, "reads_pdf": self.reads_pdf, "billing": self.billing}


@dataclass
class Question:
    system: str
    message: str
    schema: dict
    name: str = "answer"                    # a name for the schema, for the engines that want one
    search: bool = False                    # search the internet before answering
    must_search: bool = True                # with `search`: an answer given without searching is not taken
    document: dict = None                   # {"data": bytes, "media_type": "application/pdf", "filename": "cv.pdf"}
    max_output_tokens: int = 16000          # thinking included, on the engines that think
    cache: bool = False                     # `system` is asked many times in a row: keep it cached if possible

    def prompt_with_schema(self):
        """`system` followed by the shape of the answer, for engines that cannot be handed the schema."""
        return (f"{self.system}\n\nAnswer with one JSON object and nothing else. It must follow this JSON schema:\n"
                f"{schemas.described(self.schema)}")


@dataclass
class Usage:
    """What a question (or a batch of them) used, as the engine reported it. Engines that report nothing leave
    zeros: `reported` says whether anything came."""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0              # input served from the cache (cheaper)
    cache_write_tokens: int = 0             # input written to the cache (a little dearer, once)
    searches: int = 0                       # web searches (paid apart by some services)
    requests: int = 0
    reported: bool = False

    def add(self, other):
        for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "searches",
                     "requests"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.reported = self.reported or other.reported
        return self

    def as_dict(self):
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cache_read_tokens": self.cache_read_tokens, "cache_write_tokens": self.cache_write_tokens,
                "searches": self.searches, "requests": self.requests}


@dataclass
class Answer:
    data: dict
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    sources: list = field(default_factory=list)     # [{"title", "url"}]: what a web search read
    searched: bool = None                   # did it search the internet? None: the engine does not say


def whole(n):
    """A count reported by an engine, or 0 if it is not one."""
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0


def no_credit(status, said):
    """Does this error of a service (its HTTP status, and what it says) mean that the account has no credit left? 402
    is the status for it, but Anthropic also says it with a 400 that only its message tells apart."""
    return status == 402 or "credit balance" in said.lower()


def checked(data, question, engine):
    """`data` if it has the shape of the question's schema (numbers written as text are turned into numbers);
    otherwise AIError `ai_bad_answer`."""
    if not isinstance(data, dict):
        raise AIError("other", "ai_bad_answer", engine=engine)
    data = schemas.coerce(data, question.schema)
    try:
        schemas.validate(data, question.schema)
    except schemas.SchemaError:
        raise AIError("other", "ai_bad_answer", engine=engine) from None
    return data


class Engine:
    """One engine. Subclasses set `kind`, `MODELS` (the models offered to choose from, the default first; empty when
    any name goes) and implement `capabilities`, `check`, `_ask` and `test`."""

    kind = ""
    MODELS = ()
    needs_key = False
    needs_base_url = False

    def __init__(self, model=None):
        chosen = model.strip() if isinstance(model, str) else ""
        self.model = chosen or self.default_model()

    @classmethod
    def default_model(cls):
        return cls.MODELS[0] if cls.MODELS else ""

    def capabilities(self):
        raise NotImplementedError

    def check(self):
        """Raise AIError if it is plain, without asking anything over the network, that the engine cannot be used
        (not installed, a package missing, no key)."""

    def ask(self, question):
        """The answer to `question` (an `Answer`). Raises AIError."""
        used = Usage()
        try:
            return self._ask(question, used)
        except AIError as failure:
            if used.requests:
                failure.usage = used
            raise

    def _ask(self, question, used):
        """What `ask` returns. Whatever the question uses is added to `used` as soon as the engine says it, before
        looking at whether its answer can be taken."""
        raise NotImplementedError

    def test(self):
        """Check that the engine answers with the settings it has: {"model", "models"} (the models it offers, when
        it says). Raises AIError. As cheap as the engine allows: nothing at all where it can be asked for free."""
        raise NotImplementedError

    @classmethod
    def installed(cls):
        """For the programs on this computer: are they there? Engines reached over the network always are."""
        return True
