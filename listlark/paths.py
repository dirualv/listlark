"""Where things live.

The code never keeps user data next to itself: settings, secrets, job offers and everything the user creates go to a
per-user data folder, outside any checkout of the repository.

    macOS    ~/Library/Application Support/Listlark
    Windows  %APPDATA%\\Listlark
    Linux    $XDG_DATA_HOME/listlark  (or ~/.local/share/listlark)

Set LISTLARK_DATA_DIR, or start with --data-dir, to use another folder (tests and demos do).
"""

import os
import sys
from pathlib import Path

APP_NAME = "Listlark"

# Files inside state_dir()
OFFERS = "offers.json"                  # the result of the last sync
FIRST_SEEN = "first_seen.json"          # when each offer was first found, to flag the new ones
COMPANIES = "companies.json"            # the companies whose job boards are read directly
LINKEDIN = "linkedin.json"              # what the public LinkedIn search already returned, so it is not paid twice
LINKEDIN_DATES = "linkedin_dates.json"  # when the offers of LinkedIn's mail alerts were published, as Apify said
LOGOS = "logos.json"                    # company logos already looked up
REPLIES = "replies.json"                # the replies of employers read in the mail (listlark.replies)
DESCRIPTIONS = "descriptions.json"      # descriptions of the offers the AI may assess
PROFILE = "profile.json"                # the profile the AI wrote from the CV, as the user left it
ASSESSMENTS_V2 = "assessments_v2.json"  # AI assessments per offer: fit, personal criteria and salary (listlark.scoring)
REPUTATION_V2 = "reputation_v2.json"    # AI assessments per company (listlark.scoring)
AI_USAGE = "ai_usage.json"              # what the AI engines used, month by month
SCHEDULE = "schedule.json"              # the automatic sync: its last run, and when it last started (listlark.schedule)
SCHEDULE_TOKEN = "schedule.token"       # the key shown by the commands that ask the server for something
                                        # (listlark.schedule.trigger), readable by the user only

_override = None


def set_data_dir(path):
    """Use `path` as the data folder from now on (None: back to the default)."""
    global _override
    _override = Path(path).expanduser().resolve() if path else None


def data_dir():
    if _override:
        return _override
    env = os.environ.get("LISTLARK_DATA_DIR")
    if env:
        return Path(env).expanduser().resolve()
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / APP_NAME.lower()


def ensure_private_dir(path):
    """Create `path` if needed, with every folder above it that is missing; only the user can enter them (has no
    effect on Windows). Folders that were already there above `path` are left as they are."""
    path = Path(path)
    missing, level = [], path
    while not level.exists() and level.parent != level:
        missing.append(level)
        level = level.parent
    for level in [*reversed(missing), path]:
        level.mkdir(mode=0o700, exist_ok=True)
        try:
            os.chmod(level, 0o700)
        except OSError:
            pass
    return path


def config_file():
    return data_dir() / "config.json"


def secrets_file():
    return data_dir() / "secrets.json"


def state_dir():
    return data_dir() / "data"


def state_file(name):
    return state_dir() / name


def store_dir():
    """What the web page itself saves (applications, notes, target roles…), one file per key."""
    return state_dir() / "store"


def backups_dir():
    return data_dir() / "backups"


def logs_dir():
    return data_dir() / "logs"


def files_dir():
    """Files of the user, such as the CV."""
    return data_dir() / "files"


def extensions_dir():
    return data_dir() / "extensions"


def notifier_dir():
    """The little app that shows Listlark's notices on macOS, and the notice it shows (see
    `listlark.schedule.notify`). Outside the copy of the code that `service install` replaces."""
    return data_dir() / "notifier"


def work_dir(name):
    """An empty folder to run an external program in, so it has nothing to read."""
    return ensure_private_dir(data_dir() / "work" / name)


def package_dir():
    return Path(__file__).resolve().parent


def web_dir():
    return package_dir().parent / "web"
