"""`python3 -m listlark`: see `listlark.cli`."""

import os
import sys

MINIMUM_PYTHON = (3, 11)


def too_old(version=None):
    """None, or what to tell whoever starts the app with a Python that cannot run it. Looked at before anything
    else of the app is loaded (and written so that an old Python understands this file): an older one would load
    the app, and then read the dates of the offers wrongly."""
    major, minor = tuple(version or sys.version_info)[:2]
    if (major, minor) >= MINIMUM_PYTHON:
        return None
    return ("Listlark needs Python %d.%d or newer, and this is Python %d.%d. Start it with a newer one, for example: "
            "python3.12 -m listlark" % (MINIMUM_PYTHON + (major, minor)))


def main():
    problem = too_old()
    if problem:
        print(problem, file=sys.stderr)
        return 1
    from .cli import main as run        # only now: see too_old

    return run()


def end(status):
    """End the program now. After Ctrl+C a sync or the AI may still be at work, and Python would wait for every job they
    have in line, which can take minutes. They can be cut short at any moment: what they keep is written in one step
    (see `listlark.jsonstore`)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (AttributeError, OSError, ValueError):       # nobody is reading it any more
            pass
    os._exit(status)


if __name__ == "__main__":
    end(main())
