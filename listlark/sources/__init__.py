"""Where job offers come from. Every source is optional.

A source runs in a sync only if it is switched on in the settings and has what it needs (a token, a mailbox). The
app works with none: applications can still be tracked and single postings read.

    boards           company job boards (Ashby, Greenhouse, Recruitee): public and free, no account needed
    google_apify     Google search through Apify: needs an Apify token
    linkedin_apify   LinkedIn's public job search through Apify: needs an Apify token
    email_alerts     job alerts that arrive in a mailbox: needs the mail account

Before switching on a source, read the terms of use of the sites it reads.
"""

from .. import config

NAMES = ("boards", "google_apify", "linkedin_apify", "email_alerts")
NEEDS_APIFY = ("google_apify", "linkedin_apify")


def enabled(name):
    """Has the user switched it on? Only the value true does: a text such as "false" must not start anything."""
    return config.flag(f"sources.{name}.enabled")


def apify_token():
    token = config.secret("apify_token")
    return token if isinstance(token, str) else ""


def mail_account():
    """{"account", "password"} of the mailbox with the alerts, or None."""
    account = config.secret("email")
    complete = isinstance(account, dict) and all(
        isinstance(account.get(key), str) and account[key] for key in ("account", "password"))
    return account if complete else None


def missing(name):
    """What an enabled source still needs: "apify_token", "mail_account" or None."""
    if name in NEEDS_APIFY and not apify_token():
        return "apify_token"
    if name == "email_alerts" and not mail_account():
        return "mail_account"
    return None


def available(name):
    """Switched on and with everything it needs."""
    return enabled(name) and missing(name) is None


def active():
    return [name for name in NAMES if available(name)]


def overview():
    """For the settings screen: {name: {"enabled", "available", "missing"}}."""
    return {name: {"enabled": enabled(name), "available": available(name),
                   "missing": missing(name) if enabled(name) else None} for name in NAMES}
