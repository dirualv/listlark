"""Showing Listlark in a window of its own, and saying what goes wrong where there is no terminal to say it in.

The window is the one that Chrome, Edge and the other browsers made from Chromium open for a single page (`--app`):
without tabs or an address bar. The user's usual browser is taken if it is one of them; if not, any of them that is
installed. With none (only Safari or Firefox), the page opens in a tab of the usual browser, as any other.

Set LISTLARK_WINDOW=none to open nothing at all (for tests and for trying the program out).
"""

import os
import plistlib
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import log

SWITCH = "LISTLARK_WINDOW"
SIZE = "1440,940"
OPEN, OSASCRIPT = "/usr/bin/open", "/usr/bin/osascript"

# The browsers that can open such a window, the most common first. macOS: their identifier and the name of the app
MAC = (("com.google.chrome", "Google Chrome.app"),
       ("com.microsoft.edgemac", "Microsoft Edge.app"),
       ("com.brave.browser", "Brave Browser.app"),
       ("com.vivaldi.vivaldi", "Vivaldi.app"),
       ("org.chromium.chromium", "Chromium.app"))
# Windows: how the start of their name in the registry goes, and the program Windows knows them by
WINDOWS = (("chromehtml", "chrome.exe"), ("msedgehtm", "msedge.exe"), ("bravehtml", "brave.exe"),
           ("vivaldihtm", "vivaldi.exe"))
# Linux: what the name of their desktop file starts with, and their commands
LINUX = (("google-chrome", ("google-chrome", "google-chrome-stable")), ("chromium", ("chromium", "chromium-browser")),
         ("microsoft-edge", ("microsoft-edge", "microsoft-edge-stable")), ("brave", ("brave-browser", "brave")),
         ("vivaldi", ("vivaldi", "vivaldi-stable")))

logger = log.get("window")


def _first(browsers):
    """The program of the usual browser, if it is one of `browsers` ([(whether it is the usual one, its program or
    None)]); else the first one there is; else None."""
    there = [(is_usual, program) for is_usual, program in browsers if program]
    return next((program for is_usual, program in there if is_usual), there[0][1] if there else None)


# ---------- macOS ----------

def _mac_usual():
    """The identifier of the browser that opens the links ("" if none was ever chosen: Safari)."""
    file = Path.home() / "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
    try:
        with open(file, "rb") as f:
            handlers = plistlib.load(f).get("LSHandlers") or []
        return next((str(h.get("LSHandlerRoleAll") or "").lower() for h in handlers
                     if h.get("LSHandlerURLScheme") == "https"), "")
    except (OSError, ValueError, AttributeError, plistlib.InvalidFileException):
        return ""


def _mac():
    usual, folders = _mac_usual(), (Path("/Applications"), Path.home() / "Applications")
    return _first([(name == usual, next((str(f / app) for f in folders if (f / app).is_dir()), None))
                   for name, app in MAC])


# ---------- Windows ----------

def _registry(root, path, name=None):
    import winreg

    try:
        with winreg.OpenKey(getattr(winreg, root), path) as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


def _windows():
    usual = _registry("HKEY_CURRENT_USER", r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https"
                                           r"\UserChoice", "ProgId").lower()
    apps = r"Software\Microsoft\Windows\CurrentVersion\App Paths" + "\\"
    found = []
    for name, program in WINDOWS:
        paths = [_registry(root, apps + program).strip('"') for root in ("HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE")]
        found.append((usual.startswith(name), next((p for p in paths if p and os.path.isfile(p)), None)))
    return _first(found)


# ---------- Linux ----------

def _linux_usual():
    try:
        return subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True,
                              timeout=5).stdout.strip().lower()
    except (OSError, subprocess.SubprocessError):
        return ""


def _linux():
    usual = _linux_usual()
    return _first([(usual.startswith(name), next(filter(None, map(shutil.which, commands)), None))
                   for name, commands in LINUX])


# ---------- the window ----------

def browser(platform=None):
    """The program that can open the page in a window of its own, or None."""
    platform = platform or sys.platform
    return _mac() if platform == "darwin" else _windows() if platform == "win32" else _linux()


def show(address):
    """Open the page. Returns "window", "tab" or "none" (nothing was to be opened, or nothing could be)."""
    if os.environ.get(SWITCH, "").strip().lower() == "none":
        return "none"
    program = browser()
    if program:
        command = [program, f"--app={address}", f"--window-size={SIZE}"]
        if sys.platform == "darwin":        # through macOS, so that the browser belongs to nobody but the user
            command = [OPEN, "-n", "-a", program, "--args", *command[1:]]
        try:
            # On its own: the window stays when whoever opens it ends
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return "window"
        except OSError as e:
            logger.warning("The window could not be opened: %s", type(e).__name__)
    return "tab" if webbrowser.open(address) else "none"


# ---------- what goes wrong ----------

def tell(text):
    """Say something to a user who has no terminal in sight. Returns whether there was a way."""
    print(text, file=sys.stderr)
    if os.environ.get(SWITCH, "").strip().lower() == "none":
        return False
    try:
        if sys.platform == "darwin":
            # The text goes as an argument: nothing in it is read as part of the script
            script = 'on run argv\ndisplay alert "Listlark" message (item 1 of argv) as warning\nend run'
            return subprocess.run([OSASCRIPT, "-e", script, text], capture_output=True).returncode == 0
        if sys.platform == "win32":
            import ctypes
            return bool(ctypes.windll.user32.MessageBoxW(None, text, "Listlark", 0x30))      # with a warning sign
        for command in (["zenity", "--warning", "--no-markup", "--title=Listlark", f"--text={text}"],
                        ["kdialog", "--title", "Listlark", "--sorry", text],
                        ["notify-send", "--app-name=Listlark", "Listlark", text]):
            if shutil.which(command[0]):
                return subprocess.run(command, capture_output=True).returncode == 0
    except OSError:
        pass
    return False
