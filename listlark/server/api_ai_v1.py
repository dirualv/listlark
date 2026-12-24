"""The routes of the neutral API for the AI: the engine, the CV, the profile, the searches, the meters and the
batches that assess offers. They are part of `/api/v1` (see `listlark.server.api_v1`), under the same checks, and
answer the same way: English names, and errors as {"error": {"code", "params"}} (codes: `listlark.ai.codes`).

    GET     /api/v1/ai/engine               the engine chosen and how it is set up; the engines there are
    PUT     /api/v1/ai/engine               change it: engine, model, base_url, api_key (only ever written),
                                            language, max_cost_per_batch, max_items_per_batch, prices
    DELETE  /api/v1/ai/engine/key           forget the key saved for the engine chosen
    POST    /api/v1/ai/engine/test          check that the engine answers (with the settings of the body, if any,
                                            unsaved, or the saved ones)
    GET     /api/v1/ai/usage                what the engines used, month by month
    GET     /api/v1/cv                      the CV (or null) and how its text is read
    PUT     /api/v1/cv                      upload it: the file itself as the body, with its Content-Type
                                            (application/pdf, the Word type, text/plain), its name in the header
                                            X-Listlark-Filename (URL-encoded); at most 10 MB
    PUT     /api/v1/cv/text                 the text of the CV, pasted by the user ({"text"})
    DELETE  /api/v1/cv                      forget the CV
    GET     /api/v1/profile                 the profile (or null), whether it is out of date
    POST    /api/v1/profile/generate        write it with the AI from the CV ({"language"})
    PUT     /api/v1/profile                 keep it as the user edited it ({"profile"})
    DELETE  /api/v1/profile                 forget it
    POST    /api/v1/searches/propose        target roles and other names for them, from the profile
                                            ({"language", "current_roles"})
    POST    /api/v1/searches/accept         merge the other names of the accepted roles into the settings
                                            ({"roles": [{"name", "other_names"}]})
    GET     /api/v1/meters                  the meters, the personal criteria and their templates (?language=es),
                                            and what keeps each meter from working: an error or null in `missing`
                                            ({"fit" (the criteria too), "reputation", "salary"})
    PUT     /api/v1/meters                  change them ({"enabled", "meters", "criteria"}; ?language=es)
    POST    /api/v1/assessment/estimate     what a batch would assess and cost ({"scope", "language"})
    POST    /api/v1/assessment/start        start a batch ({"scope", "confirm": the token of the estimate,
                                            "language"})
    POST    /api/v1/assessment/again        the same, to assess again ({"scope": "all" | "outdated" | "language" |
                                            "profile", …})
    POST    /api/v1/assessment/stop         stop the batch that is running

Whatever asks the AI something (writing the profile, proposing searches, testing the engine) waits for its answer:
the request may take a while, and the page shows that it is waiting.
"""

from urllib.parse import unquote

from .. import log
from ..ai import cost, language, openai_compat
from ..ai import settings as ai_settings
from ..ai.engine import PAY_PER_USE
from ..errors import AIError, ListlarkError
from ..profile import curriculum as cv
from ..profile import profile, searches
from ..scoring import meters, runner
from . import handler, payloads_v1

logger = log.get("server.api_ai_v1")

CV_MAX_BYTES = cv.MAX_BYTES
CV_TEXT_BODY = 300_000              # a pasted CV, inside a JSON body
PROFILE_BODY = 200_000


def _failure(e):
    """(status, payload) for an error of these routes: 422 for what the user can put right, 409 for what is going
    on already, 500 for settings that cannot be written."""
    status = {"bad_request": 400, "ai_already_running": 409, "config_unreadable": 500}.get(e.code, 422)
    return status, {"error": payloads_v1.error(e)}


def _guarded(work):
    """Run `work()` and answer its errors with their codes."""
    try:
        return work()
    except runner.ConfirmationNeeded as e:
        return 409, {"error": payloads_v1.error(ListlarkError(e.code)), "estimate": e.estimate}
    except ListlarkError as e:
        return _failure(e)


def _reads_pdf():
    try:
        return ai_settings.current().capabilities().reads_pdf
    except AIError:
        return False


# ---------- the engine ----------

def get_engine(request):
    return 200, ai_settings.describe()


def put_engine(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable

    def work():
        ai_settings.update(request.json())
        logger.info("AI engine settings changed")
        return 200, ai_settings.describe()
    return _guarded(work)


def delete_engine_key(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable

    def work():
        kind = ai_settings.chosen()
        if kind in ("anthropic", "openai_compatible"):
            ai_settings.update({"api_key": None})
        return 200, ai_settings.describe()
    return _guarded(work)


def test_engine(request):
    """Check the engine of the body ({"engine", "model", "base_url", "api_key"}: nothing of it is saved) or, for what
    the body does not give, the saved settings. Answers {"ok": true, "engine", "model", "models"}. An OpenAI-compatible
    service can be tested before a model is chosen: that is how the page lists the models it offers."""
    body = request.json()

    def work():
        kind = body.get("engine") or ai_settings.chosen()
        if not kind:
            raise AIError("missing", "ai_engine_not_chosen")
        if kind not in ai_settings.KINDS:
            raise ListlarkError("invalid_value", field="engine")
        model, url, key = (body.get(name) if isinstance(body.get(name), str) and body.get(name).strip() else None
                           for name in ("model", "base_url", "api_key"))
        e = ai_settings.build(kind, model=model, url=url, key=key and ai_settings.checked_key(key))
        if kind == "openai_compatible" and not e.model:
            # the test is how the models a service offers are found: it needs a usable address, not a model yet
            openai_compat.parse_base_url(e.base_url)
        else:
            e.check()
        found = e.test()
        return 200, {"ok": True, "engine": kind, "model": found.get("model") or None,
                     "models": [m for m in found.get("models") or [] if isinstance(m, str)],
                     "capabilities": e.capabilities().as_dict()}
    return _guarded(work)


def usage(request):
    return 200, cost.summary()


# ---------- the CV ----------

def _cv_payload():
    """{"cv": the CV as `curriculum.describe` gives it, or None; "pdf_library": {"installed", "package",
    "command"}: whether PDFs can be read on this computer, and how to make it possible}."""
    return {"cv": cv.describe(_reads_pdf()), "pdf_library": cv.pdf_library()}


def get_cv(request):
    return 200, _cv_payload()


def put_cv(request):
    """The CV as the body. Its name comes in `X-Listlark-Filename`, URL-encoded (headers carry plain text only)."""
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    name = unquote(request.header("X-Listlark-Filename") or "", errors="replace")

    def work():
        cv.save(request.raw, request.header("Content-Type"), name)
        return 200, _cv_payload()
    return _guarded(work)


def put_cv_text(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable

    def work():
        cv.save_text(request.json().get("text"))
        return 200, _cv_payload()
    return _guarded(work)


def delete_cv(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    cv.delete()
    return 200, _cv_payload()


# ---------- the profile ----------

def get_profile(request):
    return 200, profile.describe()


def generate_profile(request):
    def work():
        described, used = profile.generate(request.json().get("language"))
        return 200, {**described, "usage": used}
    return _guarded(work)


def put_profile(request):
    def work():
        return 200, profile.save(request.json().get("profile"))
    return _guarded(work)


def delete_profile(request):
    profile.delete()
    return 200, profile.describe()


# ---------- searches ----------

def propose_searches(request):
    body = request.json()

    def work():
        roles = body.get("current_roles")
        return 200, searches.propose(roles if isinstance(roles, list) else [], body.get("language"))
    return _guarded(work)


def accept_searches(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable

    def work():
        return 200, {"role_synonyms": searches.accept(request.json().get("roles"))}
    return _guarded(work)


# ---------- the meters ----------

def get_meters(request):
    code = language.normal(request.query.get("language")) or language.current()
    return 200, {**meters.describe(code),
                 "missing": {meter: payloads_v1.error(why) for meter, why in runner.missing().items()}}


def put_meters(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable

    def work():
        meters.update(request.json())
        return get_meters(request)
    return _guarded(work)


# ---------- batches ----------

def _scope(body, default=None):
    scope = body.get("scope", default)
    if scope in (None, "pending"):
        return None
    if scope not in runner.SCOPES:
        raise ListlarkError("invalid_value", field="scope")
    return scope


def _status():
    return payloads_v1.scoring_payload(runner.snapshot(), policy())


def policy():
    """How a batch may start with the engine chosen, and what there is to assess again: {"automatic",
    "needs_confirmation", "again"} (see `payloads_v1.scoring_payload`)."""
    try:
        paid = ai_settings.current().capabilities().billing == PAY_PER_USE
    except AIError:
        paid = False
    return {"automatic": runner.automatic(), "needs_confirmation": paid, "again": runner.again_counts()}


def estimate(request):
    body = request.json()

    def work():
        return 200, runner.estimate(_scope(body), body.get("language"))
    return _guarded(work)


def start(request, default_scope=None, scope_required=False):
    body = request.json()

    def work():
        scope = _scope(body, default_scope)
        if scope_required and scope is None:
            raise ListlarkError("invalid_value", field="scope")
        outcome, _ = runner.start(scope, body.get("confirm"), body.get("language"))
        return 202, {**_status(), "outcome": outcome}
    return _guarded(work)


def again(request):
    return start(request, default_scope="outdated", scope_required=True)


def stop(request):
    runner.stop()
    return 200, _status()


put_cv.max_body = CV_MAX_BYTES
put_cv.raw_body = True
put_cv_text.max_body = CV_TEXT_BODY
put_profile.max_body = PROFILE_BODY


def routes():
    at = handler.API
    return {
        ("GET", f"{at}/ai/engine"): get_engine,
        ("PUT", f"{at}/ai/engine"): put_engine,
        ("DELETE", f"{at}/ai/engine/key"): delete_engine_key,
        ("POST", f"{at}/ai/engine/test"): test_engine,
        ("GET", f"{at}/ai/usage"): usage,
        ("GET", f"{at}/cv"): get_cv,
        ("PUT", f"{at}/cv"): put_cv,
        ("PUT", f"{at}/cv/text"): put_cv_text,
        ("DELETE", f"{at}/cv"): delete_cv,
        ("GET", f"{at}/profile"): get_profile,
        ("POST", f"{at}/profile/generate"): generate_profile,
        ("PUT", f"{at}/profile"): put_profile,
        ("DELETE", f"{at}/profile"): delete_profile,
        ("POST", f"{at}/searches/propose"): propose_searches,
        ("POST", f"{at}/searches/accept"): accept_searches,
        ("GET", f"{at}/meters"): get_meters,
        ("PUT", f"{at}/meters"): put_meters,
        ("POST", f"{at}/assessment/estimate"): estimate,
        ("POST", f"{at}/assessment/start"): start,
        ("POST", f"{at}/assessment/again"): again,
        ("POST", f"{at}/assessment/stop"): stop,
    }
