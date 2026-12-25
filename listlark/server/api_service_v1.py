"""The routes about how Listlark runs on this computer. They are part of `/api/v1` (see `listlark.server.api_v1`) and
pass every check the page's requests pass (Host, Origin, `X-Listlark-Request`).

    GET  /api/v1/service                {"available": whether it can start by itself here, "enabled": whether it does,
                                        "can_quit": whether the page can end it}
    PUT  /api/v1/service                {"enabled": true | false}: from the next login on; the answer is the same as GET
        409 service_change_failed       the system did not take it (why is in the log)
        409 service_unavailable         it cannot start by itself here, or a Listlark with another data folder does
        422 invalid_value               (field)
    POST /api/v1/service/quit           end this server, for the user who asks in the settings page
        202 {"outcome": "stopping"}
        409 service_not_in_background   it was started by hand, or macOS starts it when its page is asked for
    POST /api/v1/service/stop           end this server (`Authorization: Bearer <key>`)
        202 {"outcome": "stopping"}
        403 forbidden                   without the key, or with another one (which rule refused it is only logged)
        409 service_not_in_background   it was started by hand: whoever started it ends it

What puts another version in the place of this one calls the last one (`listlark.service_login.stop_running`), with
the key of the data folder (`listlark.schedule.trigger`). The page never does: its button is `quit`, which needs no
key, as anything else the page does.
"""

from .. import log, service, service_login
from ..errors import ListlarkError
from ..schedule import trigger
from . import handler, payloads_v1

logger = log.get("server.api_service_v1")


def _system():
    """What starts Listlark on this computer; None if nothing can, or if it starts the Listlark of another data folder
    (which is not for this one to change)."""
    system = service.here()
    return system if system is not None and (system.serves_this_folder() or not system.is_installed()) else None


def describe():
    system = _system()
    return {"available": system is not None, "enabled": system is not None and system.serves_this_folder(),
            "can_quit": service_login.in_background()}


def get(request):
    return 200, describe()


def put(request):
    wanted, system = request.json().get("enabled"), _system()
    if not isinstance(wanted, bool):
        return 422, payloads_v1.refused("invalid_value", field="enabled")
    if system is None:
        return 409, payloads_v1.refused("service_unavailable")
    if wanted != system.serves_this_folder():
        try:
            system.enable() if wanted else system.disable()
        except (ListlarkError, OSError) as e:
            why = (e.params.get("detail") or e.code) if isinstance(e, ListlarkError) else type(e).__name__
            logger.warning("Starting by itself could not be changed: %s", log.private(why))
            return 409, payloads_v1.refused("service_change_failed")
        logger.info("Starting by itself was switched %s", "on" if wanted else "off")
    return 200, describe()


def _end():
    from . import app           # it loads the handler, which loads the routes

    if not service_login.in_background() or not app.stop_soon():
        return 409, payloads_v1.refused("service_not_in_background")
    return 202, {"outcome": "stopping"}


def quit(request):              # noqa: A001 — the name of what it does
    return _end()


def stop(request):
    if not trigger.accepts(request.header("Authorization")):
        raise ListlarkError("forbidden", rule="schedule_key")
    return _end()


def routes():
    at = f"{handler.API}/service"
    return {("GET", at): get, ("PUT", at): put, ("POST", f"{at}/quit"): quit, ("POST", f"{at}/stop"): stop}
