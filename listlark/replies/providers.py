"""The mail providers most people use in Spain, Germany and the English-speaking world: the IMAP server of an address,
and what the provider asks of a program that reads the mail (`needs`), so that the page can say it before the user
tries. Any other provider works too: its server is the one the user types, or the first of imap.<domain> and
mail.<domain> that opens.

    needs   "app_password"   a password made for one program, in the security settings of the account (which ask for
                             two-step verification first): Gmail, Yahoo, AOL, iCloud, Fastmail
            "enable_imap"    access by IMAP must be allowed in the settings of the mail first: WEB.DE, GMX, freenet
            "mail_password"  the password of the mailbox, which is not always the one of the customer account
            "paid"           only on paid plans, allowed in the settings first: mail.com, Zoho
            "oauth"          no password at all, only signing in with the provider, which Listlark cannot do (Microsoft
                             turned passwords off for Outlook.com, Hotmail and Live in September 2024)
            "bridge"         only through the provider's own program, Proton Mail Bridge
            ""               the password of the mail, as it is
"""

import re
from dataclasses import dataclass

NEEDS = ("app_password", "enable_imap", "mail_password", "paid", "oauth", "bridge", "")
CANNOT_READ = ("oauth", "bridge")      # what Listlark cannot open: such an address is not even tried


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    host: str                   # "" when it has none a program can open
    needs: str
    domains: tuple
    link: str = ""              # where the password it asks for is made
    by_name: bool = False       # the server may want the name before the @ instead of the whole address (iCloud)


PROVIDERS = (
    Provider("gmail", "Gmail", "imap.gmail.com", "app_password", ("gmail.com", "googlemail.com"),
             "https://myaccount.google.com/apppasswords"),
    Provider("outlook", "Outlook", "outlook.office365.com", "oauth",
             ("outlook.com", "outlook.es", "outlook.de", "outlook.co.uk", "hotmail.com", "hotmail.es", "hotmail.de",
              "hotmail.co.uk", "live.com", "live.de", "live.co.uk", "msn.com")),
    Provider("yahoo", "Yahoo Mail", "imap.mail.yahoo.com", "app_password",
             ("yahoo.com", "yahoo.es", "yahoo.de", "yahoo.co.uk", "ymail.com", "rocketmail.com"),
             "https://login.yahoo.com/account/security"),
    Provider("icloud", "iCloud Mail", "imap.mail.me.com", "app_password", ("icloud.com", "me.com", "mac.com"),
             "https://account.apple.com", by_name=True),
    Provider("aol", "AOL Mail", "imap.aol.com", "app_password", ("aol.com",), "https://login.aol.com/account/security"),
    Provider("fastmail", "Fastmail", "imap.fastmail.com", "app_password", ("fastmail.com", "fastmail.fm")),
    Provider("proton", "Proton Mail", "", "bridge", ("proton.me", "protonmail.com", "protonmail.ch", "pm.me")),
    Provider("zoho", "Zoho Mail", "imap.zoho.com", "paid", ("zoho.com", "zohomail.com")),
    Provider("zoho_eu", "Zoho Mail", "imap.zoho.eu", "paid", ("zoho.eu", "zohomail.eu")),
    Provider("mail_com", "mail.com", "imap.mail.com", "paid", ("mail.com", "email.com")),
    Provider("gmx_com", "GMX", "imap.gmx.com", "enable_imap", ("gmx.com", "gmx.es", "gmx.us", "gmx.co.uk")),
    Provider("webde", "WEB.DE", "imap.web.de", "enable_imap", ("web.de",)),
    Provider("gmx", "GMX", "imap.gmx.net", "enable_imap", ("gmx.de", "gmx.net", "gmx.at", "gmx.ch")),
    Provider("tonline", "T-Online", "secureimap.t-online.de", "mail_password", ("t-online.de", "magenta.de")),
    Provider("freenet", "freenet", "mx.freenet.de", "enable_imap", ("freenet.de",)),
    Provider("vodafone", "Vodafone", "imap.vodafonemail.de", "mail_password",
             ("vodafone.de", "vodafonemail.de", "arcor.de", "kabelmail.de")),
    Provider("ionos", "IONOS", "imap.ionos.de", "", ("ionos.de",)),
    Provider("ionos_es", "IONOS", "imap.ionos.es", "", ("ionos.es",)),
    Provider("oneandone", "1&1", "imap.1und1.de", "", ("1und1.de",)),
    Provider("posteo", "Posteo", "posteo.de", "",
             ("posteo.de", "posteo.net", "posteo.eu", "posteo.at", "posteo.ch", "posteo.org")),
    Provider("mailbox_org", "mailbox.org", "imap.mailbox.org", "", ("mailbox.org",)),
    Provider("movistar", "Movistar", "imap.movistar.es", "mail_password", ("movistar.es",)),
    Provider("telefonica", "Movistar", "imap.telefonica.net", "mail_password", ("telefonica.net",)),
)

# Servers that take no password, whatever the address: Microsoft's, for its own domains and for the ones of companies
OAUTH_HOSTS = ("outlook.office365.com", "outlook.office.com", "imap-mail.outlook.com", "imap.outlook.com")

_BY_DOMAIN = {domain: p for p in PROVIDERS for domain in p.domains}
# Others that give an address to anybody: those of the table in more countries, and the largest internet companies
_FOR_ANYBODY = re.compile(
    r"(?:aol|gmx|hotmail|live|outlook|yahoo)\.(?:com?\.)?[a-z]{2}"
    r"|(?:bigpond|btinternet|ono|rogers|sky|virginmedia)\.com|(?:att|comcast|cox|laposte|talktalk|verizon)\.net"
    r"|(?:bbox|free|orange|sfr|wanadoo)\.fr|(?:alice|libero|tiscali|virgilio)\.it|(?:bol|terra|uol)\.com\.br"
    r"|(?:kpnmail|ziggo)\.nl|sapo\.pt|shaw\.ca|telenet\.be")
_DOMAIN = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")


def domain_of(address):
    """The domain of an address ("example.com"), or "" if it has none that could be one."""
    domain = str(address or "").rpartition("@")[2].strip().lower()
    return domain if "@" in str(address or "") and _DOMAIN.fullmatch(domain) else ""


def provider_of(address):
    """The Provider of an address, or None for one that is not in the table."""
    return _BY_DOMAIN.get(domain_of(address))


def gives_addresses(address):
    """Is its domain one that gives an address to anybody? Then a mail from it need not be from the company of that
    name (friend@orange.fr is not Orange)."""
    domain = domain_of(address)
    return domain in _BY_DOMAIN or bool(_FOR_ANYBODY.fullmatch(domain))


def candidates(address):
    """The servers to try for an address the user gave no server for: its provider's, or imap.<domain> and then
    mail.<domain> for any other ([] for a provider Listlark cannot open, or an address without a domain)."""
    known, domain = provider_of(address), domain_of(address)
    if known:
        return [known.host] if known.host and known.needs not in CANNOT_READ else []
    return [f"imap.{domain}", f"mail.{domain}"] if domain else []


def logins(address, host):
    """The names to log in with: the whole address, and for a server that may want only what is before the @
    (iCloud's), that too."""
    name = str(address).rpartition("@")[0]
    by_name = any(p.by_name and p.host == host for p in PROVIDERS)
    return [address, name] if by_name and name and name != address else [address]


def for_the_page():
    """The table, as the page shows it while an address is typed."""
    return [{"id": p.id, "name": p.name, "host": p.host, "needs": p.needs, "link": p.link, "domains": list(p.domains)}
            for p in PROVIDERS]
