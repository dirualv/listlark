"""What the web page asks the server, route by route, and the data it starts with: the neutral API.

    GET     /api/v1/sync             how the sync is going
    POST    /api/v1/sync             start a sync for the target roles the page sends ({"roles", "language"})
    GET     /api/v1/offers           the offers of the last sync, with what the AI meters have said about them
    GET     /api/v1/sources          where offers are looked for, and which of those sources are in use
    GET     /api/v1/scoring          how the AI meters are going, and what they have said so far
    POST    /api/v1/scoring          assess whatever is pending ({"language"}), if that may be done unasked (see
                                     listlark.scoring)
    POST    /api/v1/apify-token      keep the Apify token, once Apify has accepted it
    POST    /api/v1/mail-account     keep the mailbox the job alerts arrive in, once it has been entered
    POST    /api/v1/read-posting     read one posting from its address, to fill in the form of an application
    GET     /api/v1/store            the version of each thing the page keeps for itself
    GET     /api/v1/store/<key>      one of those things, with its version
    PUT     /api/v1/store/<key>      save one, if what is saved is still what the page had seen
    DELETE  /api/v1/store/<key>      forget it

The routes of the AI (its engine, the CV, the profile, searches, meters and batches) are in `api_ai_v1`; those of
the settings page and the welcome guide (`/api/v1/settings`, `/api/v1/countries`), in `api_settings_v1`; the one the
macOS job calls to start the automatic sync (`/api/v1/schedule/run`) and the sample notice of the settings page
(`/api/v1/schedule/notice-test`), in `api_schedule_v1`; those of the employers' replies (`/api/v1/replies`), in
`api_replies_v1`; and the one that ends a server which runs in the background, in `api_service_v1`.

It is the API of a page that can be shown in any language: every name is English and nothing is answered in words.

A route function receives the request (see `listlark.server.handler`) and returns `(status, payload)`. Nothing is
decided here: the work is done by `sync`, the AI meters, the sources and the reader, and `payloads_v1` gives every
answer its shape. Whatever goes wrong is answered as `{"error": {"code", "params"}}` with the status that fits it
(400: the request makes no sense; 409: something else got there first; 422: what was sent is not accepted; 500:
the app itself cannot do it), next to whatever else the page needs to carry on.

`boot()` is what the page knows from the start: it is written into the page when it is served.
"""

import re

from .. import __version__, config, extensions, jsonstore, log, paths, sources, store, sync, timeutil
from ..ai import language
from ..errors import ApifyError, MailError, ReadError, ListlarkError
from ..offers import reader
from ..scoring import results as meter_results
from ..scoring import runner
from ..sources import apify, email_alerts
from . import api_ai_v1, api_replies_v1, api_schedule_v1, api_service_v1, api_settings_v1, handler, payloads_v1, static

logger = log.get("server.api_v1")

API = 1                         # which API this is, for the page to tell whether the server is the one it was made for
# A saved value may take up to 5 MB (`store.MAX_BYTES`); inside a JSON body, with its quotes escaped, it takes more
MAX_STORE_BODY = 6 * 1024 * 1024
CV_ADDRESS = "/files/cv"


def _last_sync():
    """(what the last sync stored, or None if there has been none; its offers).

    The file is not taken on trust: an entry that is not an offer (not an object, or without the text that tells it
    from the others) is left out, so that one odd entry does not leave the page without all the rest.
    """
    data = jsonstore.read(paths.state_file(paths.OFFERS), None)
    if not isinstance(data, dict) or not data:
        return None, []
    found = data.get("offers")
    return data, [o for o in found if payloads_v1.is_offer(o)] if isinstance(found, list) else []


# ---------- the sync ----------

def sync_status(request):
    return 200, payloads_v1.sync_status(sync.status)


def start_sync(request):
    """Start a sync for the roles of the body (`roles`) and answer how it is going. While one is running no other
    is started: the answer, 409, carries how that one is going (`status`)."""
    body = request.json()
    language.remember(body.get("language"))         # for what the AI writes once the sync has ended
    outcome, status = sync.start(body.get("roles"))
    if outcome == "no_roles":
        return 400, payloads_v1.refused("no_roles")
    if outcome == "already_running":
        return 409, {**payloads_v1.refused("sync_already_running"), "status": payloads_v1.sync_status(status)}
    return 202, payloads_v1.sync_status(status)


def offers(request):
    data, found = _last_sync()
    return 200, payloads_v1.offers_payload(data, meter_results.results(found))


def sources_overview(request):
    return 200, payloads_v1.sources_payload()


# ---------- the AI meters ----------

def scoring_status(request):
    status = runner.snapshot()          # before the results: if it says it has finished, all of them must be there
    return 200, payloads_v1.scoring_payload(status, api_ai_v1.policy(), meter_results.results(_last_sync()[1]))


def start_scoring(request):
    """Assess what is pending, unless that is already being done or the meters may not do it unasked (they are
    off, or the engine is paid per use: then a batch is estimated and confirmed through `api_ai_v1`). Either way,
    the answer is how they are going, without the results."""
    language.remember(request.json().get("language"))
    return 202, payloads_v1.scoring_payload(runner.request(), api_ai_v1.policy())


# ---------- connecting the sources that need an account ----------

def save_apify_token(request):
    """Keep the Apify token of the body (`token`) if Apify accepts it.

    The page offers the token as the way to search with Apify, so if neither of the sources that use it was
    switched on, both are. If the user had chosen one of them, that choice stays.
    """
    token = str(request.json().get("token") or "").strip()
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    try:
        apify.check_token(token)
    except ApifyError as e:
        return 422, {"error": payloads_v1.error(e)}
    config.set_secret("apify_token", token)
    if not any(sources.enabled(name) for name in sources.NEEDS_APIFY):
        config.update({"sources": {name: {"enabled": True} for name in sources.NEEDS_APIFY}})
        logger.info("Apify token stored; the sources that use it are now switched on")
    else:
        logger.info("Apify token stored")
    return 200, {"ok": True}


def save_mail_account(request):
    """Keep the mailbox of the body (`account` and `password`) if it can be entered, and switch its source on.

    The answer says which alert mails are already there (`sites`), so the page can tell the user it works.
    """
    body = request.json()
    # Mail providers show an app password in groups of four letters
    account, password = (re.sub(r"\s", "", str(body.get(key) or "")) for key in ("account", "password"))
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    try:
        _, sites = email_alerts.search(account, password, roles=[], since=timeutil.first_day())
    except MailError as e:
        return 422, {"error": payloads_v1.error(e)}
    config.set_secret("email", {"account": account, "password": password})
    if not sources.enabled("email_alerts"):
        config.set("sources.email_alerts.enabled", True)
    logger.info("Mailbox of the job alerts stored; its source is switched on")
    return 200, {"ok": True, "sites": payloads_v1.mail_sites(sites)}


# ---------- reading one posting ----------

def read_posting(request):
    """What the posting at the address of the body (`url`) says, for the form of the page."""
    url = str(request.json().get("url") or "").strip()
    if not url:
        return 400, payloads_v1.refused("missing_url")
    try:
        return 200, payloads_v1.reader_payload(reader.read(url))
    except ReadError as e:
        return 422, payloads_v1.reader_error(e, url)    # even so, the source is told: the address is enough for that
    except Exception as e:  # noqa: BLE001 — whatever fails is told to the page
        logger.exception("Reading a posting failed")
        return 500, payloads_v1.reader_error(e, url)


# ---------- what the page keeps for itself ----------

def store_versions(request):
    """The version of every saved value: how a window of the page finds out what another one has changed."""
    return 200, {"versions": store.versions()}


def get_value(request):
    """What is saved under the key of the address (`value`: null if nothing is) and its version."""
    value, version = store.get(request.params.get("key"))
    return 200, {"value": value, "version": version}


def put_value(request):
    """Save the text of the body (`value`) under the key of the address.

    `base` in the body is the version the page made its change on. If what is saved has another version by now
    (another window changed it), nothing is saved and the answer, 409, carries what is there (`value` and
    `version`). Without `base` the value is saved whatever is there. A key that is not one of the page's, or a value
    that is not a text or is too big, is a request that makes no sense (400).
    """
    body = request.json()
    try:
        version = store.put(request.params.get("key"), body.get("value"), body.get("base"))
    except store.Conflict as e:
        return 409, {"error": payloads_v1.error(e), "version": e.version, "value": e.value}
    return 200, {"ok": True, "version": version}


def delete_value(request):
    """Forget what is saved under the key of the address. Forgetting what is not there is fine too."""
    store.delete(request.params.get("key"))
    return 200, {"ok": True}


# The page asks these all the time: two while a sync or the meters are at work, the third whenever its window is
# looked at again
store_versions.polling = True
sync_status.polling = True
scoring_status.polling = True
put_value.max_body = MAX_STORE_BODY


def routes():
    """{(method, path pattern): function} of everything the page asks."""
    at = handler.API
    return {
        **api_ai_v1.routes(),
        **api_settings_v1.routes(),
        **api_schedule_v1.routes(),
        **api_service_v1.routes(),
        **api_replies_v1.routes(),
        ("GET", f"{at}/sync"): sync_status,
        ("POST", f"{at}/sync"): start_sync,
        ("GET", f"{at}/offers"): offers,
        ("GET", f"{at}/sources"): sources_overview,
        ("GET", f"{at}/scoring"): scoring_status,
        ("POST", f"{at}/scoring"): start_scoring,
        ("POST", f"{at}/apify-token"): save_apify_token,
        ("POST", f"{at}/mail-account"): save_mail_account,
        ("POST", f"{at}/read-posting"): read_posting,
        ("GET", f"{at}/store"): store_versions,
        ("GET", f"{at}/store/<key>"): get_value,
        ("PUT", f"{at}/store/<key>"): put_value,
        ("DELETE", f"{at}/store/<key>"): delete_value,
    }


# ---------- what the page starts with ----------

def _profile_fields():
    """The user's own data that the page offers to copy: [{"label", "value"[, "display"]}], as the settings list
    them. An entry without a label or a value is left out."""
    fields, listed = [], config.get("profile.fields")
    for entry in listed if isinstance(listed, list) else []:
        if not isinstance(entry, dict) or entry.get("label") in (None, "") or entry.get("value") in (None, ""):
            continue
        field = {"label": str(entry["label"]), "value": str(entry["value"])}
        if entry.get("display") not in (None, ""):
            field["display"] = str(entry["display"])
        fields.append(field)
    return fields


def _cv():
    """{"name", "url"} of the CV the settings name, or None if there is none or its file is not there (the page
    then shows no link, instead of one that fails)."""
    cv = config.get("profile.cv")
    if not isinstance(cv, dict) or not isinstance(cv.get("file"), str):
        return None
    file = static.file_in(paths.files_dir(), cv["file"], types=None)
    if not file:
        return None
    name = cv.get("name")
    return {"name": name.strip() if isinstance(name, str) and name.strip() else file.name, "url": CV_ADDRESS}


def _offers_now(problems):
    """What `GET /api/v1/offers` answers at this moment, or None if that fails: the page then asks for it as
    usual, which is better than no page at all. A file that cannot be read is added to `problems`."""
    try:
        return offers(None)[1]
    except ListlarkError as e:
        problems.append(e)
    except Exception:       # noqa: BLE001 — the page has to load whatever state the files are in
        logger.exception("The offers of the last sync could not be prepared for the page")
    return None


def boot():
    """Everything the page needs before it asks anything: which API this is, what it had saved and the version of
    each value, the offers of the last sync, the user's data, the texts and starting lists of the settings, the
    settings it words its own texts with and filters the offers by (`search`, as `GET /api/v1/settings` gives it)
    and whether to show the welcome guide (`setup`), what may run unasked, the extensions to load, and the problems
    the user should know about at once (each one a code with its details, like an error)."""
    ui = config.get("ui")
    saved, versions, problems = store.snapshot()
    unreadable = config.problem()
    if unreadable:
        problems.insert(0, ListlarkError("config_unreadable", **unreadable))
    return {
        "api": API,
        "version": __version__,
        "store": saved,
        "store_versions": versions,
        "offers": _offers_now(problems),
        "profile": {"fields": _profile_fields(), "cv": _cv()},
        "ui": ui if isinstance(ui, dict) else {},
        "settings": {"max_age_hours": timeutil.max_age_hours(), **api_settings_v1.boot_part(problems)},
        "features": {"auto_logo_recovery": config.flag("reader.auto_logo_recovery"),
                     "scoring": runner.automatic()},
        "extensions": extensions.assets(),
        "problems": [payloads_v1.error(e) for e in problems],
    }
