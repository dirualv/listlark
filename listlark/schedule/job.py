"""Keeping the macOS job of the automatic sync in step with the settings (see `listlark.service_macos`).

`update()` is called when the settings that say when it runs change, by `service install`, and when the server starts
(the settings may have been changed by hand). It only does something with the service installed for this data
folder, and only asks launchd when the job has to change. A failure is kept (`job_error`), so the page can say the
automatic sync cannot run here, and logged; it never stops what called it.
"""

from .. import log, service_macos
from ..errors import ListlarkError
from . import settings, state

logger = log.get("schedule.job")


def update():
    """Write, change or remove the job as the settings say. Returns what `service_macos.update_schedule` returned,
    or "failed"."""
    try:
        outcome = service_macos.update_schedule(settings.current())
    except ListlarkError as e:
        logger.warning("The job of the automatic sync could not be set up: %s", e.code)
        state.note(job_error=e.as_dict())
        return "failed"
    except OSError as e:
        logger.warning("The job of the automatic sync could not be written: %s", type(e).__name__)
        state.note(job_error={"code": "schedule_rejected", "params": {"detail": type(e).__name__}})
        return "failed"
    if outcome in ("written", "removed"):
        logger.info("The job of the automatic sync was %s", outcome)
    if state.read()["job_error"]:
        state.note(job_error=None)
    return outcome
