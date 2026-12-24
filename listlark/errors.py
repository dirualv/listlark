"""Errors carry a stable code and parameters, never a sentence.

The web page puts them into words (web/js/errors.js), so no module has to know which language the user reads.
"""


class ListlarkError(Exception):
    """`code`: what went wrong, as a stable identifier. `params`: the details needed to explain it."""

    def __init__(self, code, **params):
        super().__init__(code)
        self.code = code
        self.params = params

    def __str__(self):
        details = ", ".join(f"{k}={v!r}" for k, v in self.params.items())
        return f"{self.code} ({details})" if details else self.code

    def as_dict(self):
        return {"code": self.code, "params": dict(self.params)}


class ReadError(ListlarkError):
    """A job posting, or any other web page, could not be read."""


class OfferClosed(ReadError):
    """The job posting does not exist any more."""

    def __init__(self, code="offer_closed", **params):
        super().__init__(code, **params)


class ApifyError(ListlarkError):
    """Apify refused or failed. `key_problem`: the token is missing or wrong, so retrying is pointless."""

    KEY_CODES = ("apify_token_invalid", "apify_token_format")
    NO_CREDIT = "apify_no_credit"

    @property
    def key_problem(self):
        return self.code in self.KEY_CODES

    @property
    def stops_everything(self):
        """Neither the token nor an empty balance get better by asking again."""
        return self.key_problem or self.code == self.NO_CREDIT


class MailError(ListlarkError):
    """The mailbox with the job alerts could not be read."""


class AIError(ListlarkError):
    """The AI engine did not answer.

    `reason`: "missing" (the engine is not installed, or lacks a package or a setting), "login" (no open session, no
    key or a key that is refused), "limit" (the plan or the quota is used up), "connection" (the engine cannot be
    reached at all) or "other". With all but the last there is no point in asking again in the same batch.
    `usage`: what was used (a `listlark.ai.engine.Usage`) when there was an answer, but one that cannot be taken (cut
    short, refused, badly shaped…): it counts like any other. None if there was none.
    """

    STOPPING = ("missing", "login", "limit", "connection")
    usage = None

    def __init__(self, reason, code, **params):
        super().__init__(code, **params)
        self.reason = reason

    @property
    def stops_batch(self):
        return self.reason in self.STOPPING


def ends_batch(failure):
    """Does what went wrong with one question end the whole batch? An engine's error says so itself. Of any other, only
    what is wrong with the app's own files does: nothing could be kept of the rest either. Anything else is something
    that one answer broke."""
    if isinstance(failure, AIError):
        return failure.stops_batch
    return isinstance(failure, (OSError, ListlarkError))
