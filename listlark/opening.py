"""`listlark open`: what a double click on the downloaded program does.

If Listlark is running, its window is shown. If it is not, it is started first: a copy of the program goes to the data
folder and runs from there, in the background and on its own (see `listlark.service_login.launch`), so whoever opened
it can end. An older version that is running is changed for this one; a newer one is left as it is. Where Listlark
already starts by itself with this data folder, it is that service that is started again or brought up to date.

There is no terminal to say anything in: what goes wrong is told in a window of the system.
"""

import contextlib
import os
import re

from . import __version__, paths, service, service_login, service_macos, window
from .errors import ListlarkError

ANSWER_SECONDS = 10             # what a service that was asleep is given to answer

WORDS = {
    "en": {"service_port_busy": "Another program is using port {port}, the one Listlark needs. Close it and open "
                                "Listlark again.",
           "service_bad_port": "The port in Listlark's settings is not a number between 1 and 65535.",
           "service_not_responding": "Listlark has started, but it does not answer. What went wrong is in {log}",
           "other": "Listlark could not start: {detail}"},
    "es": {"service_port_busy": "Otro programa está usando el puerto {port}, el que necesita Listlark. Ciérralo y "
                                "vuelve a abrir Listlark.",
           "service_bad_port": "El puerto de los ajustes de Listlark no es un número entre 1 y 65535.",
           "service_not_responding": "Listlark ha arrancado, pero no responde. Lo que ha fallado está en {log}",
           "other": "Listlark no ha podido arrancar: {detail}"},
    "de": {"service_port_busy": "Ein anderes Programm nutzt den Port {port}, den Listlark braucht. Beende es und öffne "
                                "Listlark noch einmal.",
           "service_bad_port": "Der Port in den Einstellungen von Listlark ist keine Zahl zwischen 1 und 65535.",
           "service_not_responding": "Listlark wurde gestartet, antwortet aber nicht. Was schiefging, steht in {log}",
           "other": "Listlark konnte nicht starten: {detail}"},
}


def _number(version):
    """A version as it is compared: "0.10.2" → (0, 10, 2)."""
    return tuple(int(part) for part in re.findall(r"\d+", version or ""))


def is_older(running, this=__version__):
    return _number(running) < _number(this)


def in_words(error):
    from .ai import language

    words = WORDS.get(language.current()) or WORDS["en"]
    said = words.get(error.code) or words["other"]
    return said.format(**{"detail": error.params.get("detail") or error.code, **error.params})


def start():
    """Start Listlark, or put this version in the place of the one that runs. Returns the port."""
    system = service.here()
    if system is not None and system.serves_this_folder():
        return system.install()
    return service_login.launch()


@contextlib.contextmanager
def _one_at_a_time():
    """A second double click waits for the first one to end, and then finds Listlark running."""
    folder = paths.ensure_private_dir(paths.data_dir() / "work")
    with open(folder / "opening.lock", "a+b") as file:
        if os.name == "nt":
            import msvcrt
            file.seek(0)
            while True:
                try:
                    msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)        # it gives up after ten seconds
                    break
                except OSError:
                    continue
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX)
        yield                       # closing the file lets the next one go on


def run():
    """Returns the exit status."""
    try:
        with _one_at_a_time():
            number = _running()
    except ListlarkError as e:
        window.tell(in_words(e))
        return 1
    except Exception as e:  # noqa: BLE001 — there is nobody else to say it
        window.tell(in_words(ListlarkError("unexpected", detail=f"{type(e).__name__}: {e}")))
        return 1
    window.show(f"http://{service_macos.HOST}:{number}")
    return 0


def _running():
    """Have this version, or a newer one, running. Returns its port."""
    number = service_macos.port()
    running = service_macos.running_version(number, timeout=ANSWER_SECONDS)
    if running is None or is_older(running):
        try:
            start()
        except ListlarkError as e:
            # An older one that somebody started by hand does not end for this one: it is as good a Listlark
            if running is None or e.code != "service_port_busy":
                raise
    return number
