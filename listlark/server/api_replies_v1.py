"""The routes of the employers' replies (see `listlark.replies`). They are part of `/api/v1` (see
`listlark.server.api_v1`), under the same checks, and answer the same way.

    GET    /api/v1/replies              how they are set up, how the last reading went, and the replies the page has
                                        not brought into the applications yet (see `replies.runner.overview`)
    PUT    /api/v1/replies              {"enabled"?, "mailboxes"?: ["alerts", "own"]}: switch them on or off,
                                        choose the mailboxes they are looked for in. Answers like GET
    POST   /api/v1/replies/read         {"language"}: read now: 202 {"outcome": "started" | "already_reading",
                                        "status"}; 409 `replies_disabled`, `replies_no_mailbox`, or the error of the
                                        engine
    POST   /api/v1/replies/handled      {"ids": [...]}: the page has brought these into the applications
    POST   /api/v1/replies/mailbox      {"account", "password", "host"?, "port"?}: a mailbox of their own, kept
                                        (and read from then on) once it opens; without a server, the one of its
                                        provider, or the first of imap.<domain> and mail.<domain> that opens. 422
                                        with the error of the mailbox if it does not, `mail_oauth_only` or
                                        `mail_bridge_only` for a provider no program can open with a password
    DELETE /api/v1/replies/mailbox      forget it

Nothing secret goes out: whether the own mailbox is there and its server, never its account or its password.
"""

import re

from .. import config, log
from ..ai import language
from ..errors import AIError, MailError, ListlarkError
from ..replies import mailbox, providers, runner
from . import handler, payloads_v1

logger = log.get("server.api_replies_v1")


def get_replies(request):
    return 200, runner.overview()


def put_replies(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    body = request.json()
    changes = {}
    if "enabled" in body:
        if not isinstance(body["enabled"], bool):
            return 422, payloads_v1.refused("invalid_value", field="enabled")
        changes["enabled"] = body["enabled"]
    if "mailboxes" in body:
        wanted = body["mailboxes"]
        if not isinstance(wanted, list) or any(name not in mailbox.NAMES for name in wanted):
            return 422, payloads_v1.refused("invalid_value", field="mailboxes")
        changes["mailboxes"] = [name for name in mailbox.NAMES if name in wanted]
    if changes:
        config.update({"replies": changes}, replace=("replies.mailboxes",) if "mailboxes" in changes else ())
        logger.info("Replies: settings changed (%s)", ", ".join(sorted(changes)))
    return 200, runner.overview()


def read_now(request):
    language.remember(request.json().get("language"))
    try:
        outcome, status = runner.start()
    except AIError as e:
        return 409, {"error": payloads_v1.error(e), "reason": e.reason}
    except ListlarkError as e:
        return 409, {"error": payloads_v1.error(e)}
    return 202, {"outcome": outcome, "status": status}


def mark_handled(request):
    ids = request.json().get("ids")
    if not isinstance(ids, list) or len(ids) > 500:
        return 422, payloads_v1.refused("invalid_value", field="ids")
    return 200, {"ok": True, "taken": runner.handled(ids)}


def save_mailbox(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    body = request.json()
    # Mail providers show an app password in groups of four letters: spaces are not part of it
    account = re.sub(r"\s", "", str(body.get("account") or ""))
    password = str(body.get("password") or "")
    if re.fullmatch(r"[a-zA-Z0-9]{4}(?: [a-zA-Z0-9]{4}){3}", password):
        password = password.replace(" ", "")
    port = body.get("port", 993)
    if not config.is_port(port):
        return 422, payloads_v1.refused("invalid_value", field="port")
    try:
        host = mailbox.first_that_opens(account, password, _servers(account, body.get("host")), port)
    except MailError as e:
        return 422, {"error": payloads_v1.error(e)}
    config.set_secret("replies_email", {"account": account, "password": password})
    read = [name for name in mailbox.NAMES if name in mailbox.chosen() or name == "own"]
    config.update({"replies": {"mailboxes": read, "host": host, "port": port}}, replace=("replies.mailboxes",))
    logger.info("Replies: a mailbox of their own is stored")
    return 200, runner.overview()


def _servers(account, typed):
    """The servers to try for a mailbox: the one typed, or the ones of its address (see `providers.candidates`).
    Raises MailError: `mail_host_format`, or `mail_oauth_only` / `mail_bridge_only` for a provider that takes no
    password."""
    if typed:
        return [mailbox.check_host(typed)]
    known = providers.provider_of(account)
    if known and known.needs == "oauth":
        raise MailError("mail_oauth_only")
    if known and known.needs == "bridge":
        raise MailError("mail_bridge_only")
    found = providers.candidates(account)
    if not found:
        raise MailError("mail_host_format")
    return [mailbox.check_host(host) for host in found]


def forget_mailbox(request):
    unreadable = payloads_v1.settings_problem()
    if unreadable:
        return unreadable
    if mailbox.own_account():
        config.delete_secret("replies_email")
    read = [name for name in mailbox.chosen() if name != "own"]
    config.update({"replies": {"mailboxes": read, "host": ""}}, replace=("replies.mailboxes",))
    logger.info("Replies: their own mailbox is forgotten")
    return 200, runner.overview()


def routes():
    at = handler.API
    return {("GET", f"{at}/replies"): get_replies,
            ("PUT", f"{at}/replies"): put_replies,
            ("POST", f"{at}/replies/read"): read_now,
            ("POST", f"{at}/replies/handled"): mark_handled,
            ("POST", f"{at}/replies/mailbox"): save_mailbox,
            ("DELETE", f"{at}/replies/mailbox"): forget_mailbox}


get_replies.polling = True
