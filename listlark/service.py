"""Listlark starting by itself: the way each system has.

    macOS      service_macos      macOS starts it when its page is asked for, and it stops when nobody uses it
    Linux      service_linux      a service of the user (systemd), from the moment they log in
    Windows    service_windows    a program that starts when the user logs in, without a window

The three have the same functions: `available()`, `install()` (or update; returns the port), `uninstall()`,
`is_installed()`, `serves_this_folder()` and `status()`; and `enable()` and `disable()`, for the switch of the settings
page: they only say what happens from the next login on, and leave the server that runs alone. What Linux and Windows
share is in `service_login`.
"""

from . import service_linux, service_macos, service_windows


def here():
    """The module for this system, or None if Listlark cannot start by itself on it."""
    return next((system for system in (service_macos, service_linux, service_windows) if system.available()), None)
