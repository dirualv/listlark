"""The notice of the operating system when an automatic sync brings offers that fit well.

    "3 new jobs with a good fit · Product Manager at Acme and 2 more"

macOS shows it through a tiny app of Listlark's own (below), which opens the page when the notice is clicked; Linux
through `notify-send` (when it is installed), which only shows it; Windows gets none (`channel()` says "none"). The
settings page can show a sample one (`sample`, through `POST /api/v1/schedule/notice-test`), so the user sees how they
look and macOS asks whether Listlark may show them.

The texts are written here, in the small table below, and not in the page's catalogues: the notice is shown when no
page is open to word it. They are in the app's language (`listlark.ai.language`: the page's own choice, else the last
one it said, else English), with the words the page uses (the headers of web/js/i18n/en.js and de.js say which).

macOS only shows the notices of an app the user has allowed to show them, and asks the first time one comes. A notice
of `osascript` belongs to Script Editor, and one sent from the background service (a launchd job) is never asked
about: macOS drops it without a word. So Listlark makes, the first time it needs it, an app that shows them as its own:

    <data folder>/notifier/Listlark.app      outside `app/`, which `service install` replaces
    <data folder>/notifier/notice.txt       the notice to show: UTF-8, its title on the first line, its text after

It is built with the system's tools: `osacompile` turns a fixed AppleScript (`NOTIFIER_SCRIPT`) into an app; its
Info.plist then gets Listlark's identifier and name, no icon in the Dock and our marker (`MARKER`: the version of this
code's notifier and of its script, and `MESSAGE_KEY`: the file it reads), and `codesign` signs it again with no
identity ("ad hoc"), since editing the Info.plist breaks the signature `osacompile` gave it. It is built in a folder
of its own next to it and only then put in place, so a half-built app is never left there. A notice is written to
the message file (readable by the user only) and the app started with `open -g`, which takes the focus from nobody:
it reads the file, shows the notice and quits. The first one makes macOS ask whether "Listlark" may send
notifications; once allowed, they show as Listlark's.

The app is built again when it is missing or damaged (its Info.plist cannot be read, a part of it is missing, or its
signature does not hold), or when its marker or its message file are not the ones this code would give it. If it
cannot be built or started, the reason is logged and the notice goes through `osascript`.

Nothing of the offer is ever part of a script: the app's script is fixed but for the path of its message file, which
is written as an AppleScript string (its backslashes and quotes escaped; a path with control characters is refused),
and the notice itself only ever goes to that file; `osascript` gets a fixed script and the texts as its arguments,
and `notify-send` gets them after "--", so no title or company name can be read as code or as an option.

Set LISTLARK_NOTIFICATIONS=none to show no notice at all (for demos and servers started to try the page):
`channel()` then says "none".
"""

import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .. import config, jsonstore, log, paths

logger = log.get("schedule.notify")

TITLE = "Listlark"
OSASCRIPT = "/usr/bin/osascript"
OSACOMPILE = "/usr/bin/osacompile"
CODESIGN = "/usr/bin/codesign"
OPEN = "/usr/bin/open"
# The texts come as the arguments of the script (item 1: the title, item 2: the text): never inside it
SCRIPT = ("on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run")
MAX_NAME = 60           # characters of a title or a company name
MAX_TEXT = 220          # characters of the whole text
TIMEOUT = 15            # seconds
BUILD_TIMEOUT = 60      # seconds for each step of building the app
SWITCH = "LISTLARK_NOTIFICATIONS"    # "none": no notice at all

# The app that shows the notices on macOS
NOTIFIER = "Listlark.app"
MESSAGE = "notice.txt"
NOTIFIER_ID = "local.listlark.notifier"
NOTIFIER_VERSION = 2                # raise it when the app is made in another way: the ones there are built again
MARKER = "ListlarkNotifier"          # our keys in its Info.plist: which notifier it is,
MESSAGE_KEY = "ListlarkNoticeFile"   # and the message file it reads
PATH_PLACE = "{notice_path}"
PAGE_PLACE = "{page_address}"
# Its script. The path of the message file and the page's address are the only things put into it, as AppleScript
# strings; the notice is read from that file when the app runs, and the file is removed once read. macOS opens the app
# again when its notice is clicked: then there is no file, and the app opens Listlark's offers instead of showing the
# notice once more. It waits a moment before it quits, for macOS to take the notice (or to ask whether Listlark may show
# them, the first time)
NOTIFIER_SCRIPT = (
    "on run",
    f"    set noticePath to {PATH_PLACE}",
    f"    set pageAddress to {PAGE_PLACE}",
    '    set noticeText to ""',
    "    try",
    "        set noticeText to read (POSIX file noticePath) as «class utf8»",
    "    end try",
    "    try",
    '        do shell script "/bin/rm -f " & quoted form of noticePath',
    "    end try",
    '    if noticeText is "" then',
    "        open location pageAddress",
    "        return",
    "    end if",
    "    set noticeLines to paragraphs of noticeText",
    "    if (count of noticeLines) is 0 then return",
    "    set noticeTitle to item 1 of noticeLines",
    '    set noticeBody to ""',
    "    if (count of noticeLines) > 1 then",
    "        set savedDelimiters to AppleScript's text item delimiters",
    "        set AppleScript's text item delimiters to linefeed",
    "        set noticeBody to (items 2 thru -1 of noticeLines) as text",
    "        set AppleScript's text item delimiters to savedDelimiters",
    "    end if",
    "    display notification noticeBody with title noticeTitle",
    "    delay 2",
    "end run",
)

TEXTS = {
    "en": {"one": "1 new job with a good fit", "many": "{count} new jobs with a good fit",
           "offer": "{title} at {company}", "more": "{offer} and {more} more",
           "sample": "This is how Listlark's notifications look"},
    "es": {"one": "1 oferta nueva que encaja bien", "many": "{count} ofertas nuevas que encajan bien",
           "offer": "{title} en {company}", "more": "{offer} y {more} más",
           "sample": "Así se ven los avisos de Listlark"},
    "de": {"one": "1 neue Stelle, die gut passt", "many": "{count} neue Stellen, die gut passen",
           "offer": "{title} bei {company}", "more": "{offer} und {more} weitere",
           "sample": "So sehen die Benachrichtigungen von Listlark aus"},
}

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_lock = threading.Lock()        # one notice at a time: they share the app and its message file


class BuildFailed(Exception):
    """The app could not be built: the step that failed."""


def plain(text, limit=MAX_TEXT):
    """A text fit for a notice: one line, without control characters, not too long, and never starting with "-"."""
    text = re.sub(r"\s+", " ", _CONTROL.sub(" ", str(text or ""))).strip().lstrip("-").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _words(language):
    return TEXTS.get(language) or TEXTS["en"]


def text(good, best, language="en"):
    """The text of the notice: how many good offers, and the one that fits best (with how many more)."""
    words = _words(language)
    said = words["one"] if good == 1 else words["many"].format(count=good)
    title, company = (plain((best or {}).get(key), MAX_NAME) for key in ("title", "company"))
    offer = words["offer"].format(title=title, company=company) if title and company else title or company
    if offer and good > 1:
        offer = words["more"].format(offer=offer, more=good - 1)
    return plain(f"{said} · {offer}" if offer else said)


def sample(language="en"):
    """The text of the sample notice the settings page asks for."""
    return plain(_words(language)["sample"])


def _switched_off():
    return os.environ.get(SWITCH, "").strip().lower() == "none"


def channel(platform=None):
    """"system" if this computer can show the notice, else "none"."""
    platform = platform or sys.platform
    if _switched_off():
        return "none"
    if platform == "darwin":
        return "system" if os.path.exists(OSASCRIPT) else "none"
    if platform.startswith(("win", "cygwin")):
        return "none"
    return "system" if shutil.which("notify-send") else "none"


def _markup(text):
    """`notify-send` may read the text of a notice as markup: what looks like it is shown as it is."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def command(title, body, platform=None):
    """What would show the notice here without Listlark's own app, as a list of arguments; None where there is no
    way."""
    platform = platform or sys.platform
    if _switched_off():
        return None
    title, body = plain(title, MAX_NAME), plain(body)
    if platform == "darwin":
        return [OSASCRIPT, *(part for line in SCRIPT for part in ("-e", line)), title, body] \
            if os.path.exists(OSASCRIPT) else None
    if platform.startswith(("win", "cygwin")):
        return None
    found = shutil.which("notify-send")
    return [found, "--app-name=Listlark", "--", title, _markup(body)] if found else None


# ---------- Listlark's own app, on macOS ----------

def notifier_app():
    return paths.notifier_dir() / NOTIFIER


def message_file():
    return paths.notifier_dir() / MESSAGE


def applescript_text(value):
    """`value` as an AppleScript string literal: between double quotes, with its backslashes and double quotes
    escaped. A text with a control character (a line break, a tab…) cannot be written safely: ValueError."""
    value = str(value)
    if _CONTROL.search(value):
        raise ValueError("a control character cannot go into the script")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def page_address():
    """Where a click on a notice takes the user: the offers of this Listlark."""
    port = config.get("server.port")
    return f"http://127.0.0.1:{port if config.is_port(port) else 8765}/#offers"


def notifier_script(message, page=None):
    """The script of the app that shows what the file `message` says, and opens `page` (the offers of this Listlark,
    by default) when it is opened with nothing to show: when its notice is clicked."""
    lines = []
    for line in NOTIFIER_SCRIPT:
        if PATH_PLACE in line:
            line = line.replace(PATH_PLACE, applescript_text(message), 1)
        elif PAGE_PLACE in line:
            line = line.replace(PAGE_PLACE, applescript_text(page or page_address()), 1)
        lines.append(line)
    return "\n".join(lines)


def marker(script):
    """What the Info.plist of the app built from `script` says under `MARKER`: the version of the notifier and a
    digest of its script, so a change to either has it built again."""
    return f"{NOTIFIER_VERSION}-{hashlib.sha256(script.encode('utf-8')).hexdigest()[:16]}"


def _info_file(app):
    return app / "Contents" / "Info.plist"


def _run(arguments, timeout):
    """The exit status of a program of the system; None if it could not be run (or did not end in time)."""
    try:
        return subprocess.run(arguments, capture_output=True, timeout=timeout).returncode
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("%s could not be run: %s", os.path.basename(arguments[0]), type(e).__name__)
        return None


def is_ready(app, message, wanted):
    """Is `app` the notifier this code builds for the file `message` (`wanted`: its marker), whole and with its
    signature holding?"""
    if app.is_symlink() or not app.is_dir():
        return False
    try:
        with open(_info_file(app), "rb") as f:
            info = plistlib.load(f)
    except Exception:  # noqa: BLE001 — whatever is wrong with it, it is built again
        return False
    if not isinstance(info, dict) or info.get("CFBundleIdentifier") != NOTIFIER_ID or info.get(MARKER) != wanted \
            or info.get(MESSAGE_KEY) != str(message):
        return False
    executable = info.get("CFBundleExecutable")
    contents = app / "Contents"
    if not isinstance(executable, str) or not executable or "/" in executable \
            or not (contents / "MacOS" / executable).is_file() \
            or not (contents / "Resources" / "Scripts" / "main.scpt").is_file():
        return False
    return _run([CODESIGN, "--verify", str(app)], TIMEOUT) == 0


def _step(name, arguments):
    status = _run(arguments, BUILD_TIMEOUT)
    if status != 0:
        raise BuildFailed(name if status is None else f"{name} (exit status {status})")


def _remove(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def build(app, message):
    """Build the app at `app` for the message file `message`, in place of whatever is there. Raises BuildFailed
    (the step), ValueError (a path that cannot go into the script) or OSError."""
    script = notifier_script(message)
    folder = paths.ensure_private_dir(app.parent)
    work = tempfile.mkdtemp(prefix=".build-", dir=folder)
    try:
        fresh = Path(work) / app.name
        _step("osacompile", [OSACOMPILE, "-o", str(fresh), "-e", script])
        try:
            with open(_info_file(fresh), "rb") as f:
                info = plistlib.load(f)
        except Exception as e:  # noqa: BLE001 — what osacompile made cannot be used
            raise BuildFailed(f"Info.plist ({type(e).__name__})") from None
        if not isinstance(info, dict):
            raise BuildFailed("Info.plist")
        info.update({"CFBundleIdentifier": NOTIFIER_ID, "CFBundleName": TITLE, "CFBundleDisplayName": TITLE,
                     "LSUIElement": True, MARKER: marker(script), MESSAGE_KEY: str(message)})
        with open(_info_file(fresh), "wb") as f:
            plistlib.dump(info, f)
        _step("codesign", [CODESIGN, "--force", "--sign", "-", str(fresh)])
        _remove(app)
        os.replace(fresh, app)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def ensure_notifier():
    """The app, built (or built again) if it has to be; None if it cannot be had (why is logged)."""
    app, message = notifier_app(), message_file()
    try:
        wanted = marker(notifier_script(message))
    except ValueError:
        logger.warning("Listlark's notifier app cannot be built: the path of its folder has control characters")
        return None
    if is_ready(app, message, wanted):
        return app
    try:
        build(app, message)
    except (BuildFailed, ValueError, OSError) as e:
        logger.warning("Listlark's notifier app could not be built (%s): the notice goes through osascript",
                       e if isinstance(e, BuildFailed) else type(e).__name__)
        return None
    logger.info("Listlark's notifier app is built")
    return app


def _through_the_notifier(title, body):
    """Show the notice with Listlark's own app. Returns whether it was started; if not, why is logged."""
    app = ensure_notifier()
    if not app:
        return False
    try:
        jsonstore.write_text(message_file(), f"{plain(title, MAX_NAME)}\n{plain(body)}")
    except OSError as e:
        logger.warning("The notice could not be written for Listlark's notifier app (%s): it goes through osascript",
                       type(e).__name__)
        return False
    status = _run([OPEN, "-g", str(app)], TIMEOUT)
    if status != 0:
        logger.warning("Listlark's notifier app could not be started (%s): the notice goes through osascript",
                       "not run" if status is None else f"exit status {status}")
        return False
    return True


def send(body, title=TITLE, platform=None):
    """Show the notice. Returns whether it was handed to the system; a failure is only logged."""
    platform = platform or sys.platform
    if _switched_off():
        return False
    if platform == "darwin":
        with _lock:
            if _through_the_notifier(title, body):
                return True
    arguments = command(title, body, platform)
    if not arguments:
        return False
    try:
        result = subprocess.run(arguments, capture_output=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("The notice could not be shown: %s", type(e).__name__)
        return False
    if result.returncode != 0:
        logger.warning("The notice could not be shown (exit status %s)", result.returncode)
        return False
    return True
