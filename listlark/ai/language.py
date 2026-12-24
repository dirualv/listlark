"""The language everything the AI writes comes out in: the language of the app.

The page keeps the user's choice in its own settings (`tracking-settings-v1`, {"language": "es" | "en" | "de" | ""});
"" means "the browser's", which only the page knows. So the language is taken, in this order, from:

1. the request itself: the page sends `language` with what it asks the AI to write, and with a sync;
2. the page's own setting, when it names a language;
3. the last language a request sent, which is kept in the settings (`ai.language`) for what runs unasked (the
   meters and the replies of employers, after a sync);
4. English.

Every prompt asks for its text in this language, and every result notes down the language it was written in, so
that the page can tell what was written in another one and offer to assess it again. Changing the language never
assesses anything again by itself.
"""

import json

from .. import config, log, store
from ..errors import ListlarkError

LANGUAGES = {"es": "Spanish", "en": "English", "de": "German"}     # the app's languages, as a prompt names them
DEFAULT = "en"
PAGE_SETTINGS = "tracking-settings-v1"

logger = log.get("ai.language")


def normal(value):
    """"es", "en" or "de" from what may be one ("es", "ES", "es-ES", "de_AT"); None otherwise."""
    if not isinstance(value, str):
        return None
    code = value.strip().replace("_", "-").split("-")[0].lower()
    return code if code in LANGUAGES else None


def _page_choice():
    try:
        text, _ = store.get(PAGE_SETTINGS)
        settings = json.loads(text) if isinstance(text, str) else None
    except (ListlarkError, ValueError, OSError):
        return None
    return normal(settings.get("language")) if isinstance(settings, dict) else None


def current(requested=None):
    """The language to write in now. `requested`: what the request said, if anything; a valid one is also kept as
    the language for what runs unasked."""
    asked = normal(requested)
    if asked:
        remember(asked)
        return asked
    return _page_choice() or normal(config.get("ai.language")) or DEFAULT


def remember(requested):
    """Keep the language a request said, if it said one, for what runs unasked (only if it changes: settings are not
    written for nothing, and never over a settings file that cannot be read)."""
    code = normal(requested)
    if not code or normal(config.get("ai.language")) == code or config.problem():
        return
    try:
        config.set("ai.language", code)
    except (ListlarkError, OSError):
        logger.warning("The language of the AI could not be kept in the settings")


def name(code):
    """The name of a language as a prompt says it: "Spanish"."""
    return LANGUAGES.get(normal(code) or DEFAULT)
