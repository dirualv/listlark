"""The routes of the automatic sync that are not its settings. They are part of `/api/v1` (see `listlark.server.api_v1`)
and pass every check the page's requests pass (Host, Origin, `X-Listlark-Request`).

    POST /api/v1/schedule/run           start a scheduled run now (`Authorization: Bearer <key>`)
        202 {"outcome": "started"}
        403 forbidden                   without the key, or with another one (which rule refused it is only logged)
        409 schedule_disabled           the automatic sync is switched off
        409 schedule_already_running    a scheduled run is going on

    POST /api/v1/schedule/notice-test   show a sample notice of the system, in the app's language
        200 {"sent": true | false, "channel": "system"}
        409 notifications_unavailable   this computer cannot show any (with "sent": false, "channel": "none")

The first is the one the macOS job calls; on top of the page's checks it wants the key of the data folder (see
`listlark.schedule.trigger`). The page never calls it: its own sync is `POST /api/v1/sync`, and what the run brings is
told through `GET /api/v1/settings` (`schedule.last_run`).

The second is the button of the settings page that tests the notice: the notice says how Listlark's look
(`listlark.schedule.notify.sample`), in the language the page sends (`language`, which is then kept for the notices
that come unasked, as for anything else that runs unasked: see `listlark.ai.language`), or else the app's. On macOS
the first one also makes the system ask whether Listlark may show notices. `sent` says whether it was handed to the
system, not whether it was seen: the system may still keep it to itself (notifications not allowed, Do Not Disturb).
"""

from ..ai import language
from ..errors import ListlarkError
from ..schedule import notify, runner, trigger
from . import handler, payloads_v1


def run_now(request):
    if not trigger.accepts(request.header("Authorization")):
        raise ListlarkError("forbidden", rule="schedule_key")
    outcome = runner.start()
    if outcome == "disabled":
        return 409, payloads_v1.refused("schedule_disabled")
    if outcome == "already_running":
        return 409, payloads_v1.refused("schedule_already_running")
    return 202, {"outcome": "started"}


def notice_test(request):
    if notify.channel() == "none":
        return 409, {**payloads_v1.refused("notifications_unavailable"), "sent": False, "channel": "none"}
    sent = notify.send(notify.sample(language.current(request.json().get("language"))))
    return 200, {"sent": bool(sent), "channel": "system"}


def routes():
    return {("POST", f"{handler.API}/schedule/run"): run_now,
            ("POST", f"{handler.API}/schedule/notice-test"): notice_test}
