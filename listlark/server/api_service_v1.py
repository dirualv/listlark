"""The route that ends a server which runs in the background. It is part of `/api/v1` (see `listlark.server.api_v1`)
and passes every check the page's requests pass (Host, Origin, `X-Listlark-Request`).

    POST /api/v1/service/stop           end this server (`Authorization: Bearer <key>`)
        202 {"outcome": "stopping"}
        403 forbidden                   without the key, or with another one (which rule refused it is only logged)
        409 service_not_in_background   it was started by hand: whoever started it ends it

`listlark service install` and `uninstall` call it on Windows (see `listlark.service_windows`), with the key of the data
folder (`listlark.schedule.trigger`). The page never does.
"""

from .. import service_login
from ..errors import ListlarkError
from ..schedule import trigger
from . import handler, payloads_v1


def stop(request):
    from . import app           # it loads the handler, which loads the routes

    if not trigger.accepts(request.header("Authorization")):
        raise ListlarkError("forbidden", rule="schedule_key")
    if not service_login.in_background() or not app.stop_soon():
        return 409, payloads_v1.refused("service_not_in_background")
    return 202, {"outcome": "stopping"}


def routes():
    return {("POST", f"{handler.API}/service/stop"): stop}
