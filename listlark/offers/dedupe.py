"""The same offer found twice: on a job portal and on the company's own job site, or twice on portals."""

from ..text import company_words
from ..urls import slug_key
from .roles import plain

# Sites that publish offers which are often on the company's own job site too
PORTALS = ("linkedin", "wellfound", "joppy")


def _key(offer):
    """The company without its legal form, which a portal often adds ("Acme GmbH"), and the title without the marks
    of gender, which each site writes its own way."""
    return "".join(company_words(offer["company"])), slug_key(plain(offer["title"]))


def without_duplicates(offers):
    """The offers without the portal copies of one that is already there (same company and title).

    The one that stays is the one that fits by location, and among those, the one on the company's site. Every offer
    that stays gets `also_at`: the copies that were dropped for it, as [{"id", "site", "url"}], in list order ([] if
    none). Offers are changed in place; the ones that stay are returned in their original order.
    """
    seen, dropped = set(), set()
    # First the ones that can be shown; among them, the company's own site before a portal, and what fits before a doubt
    by_preference = sorted(offers, key=lambda o: (o["location_fit"] == "no", o["site"] in PORTALS,
                                                  o["location_fit"] != "yes"))
    for o in by_preference:
        key = _key(o)
        # Without a company there is nothing to tell two offers apart by: several offers of a mail alert that only
        # brings a generic title are different offers, not copies of the first
        if key[0] and key in seen and o["site"] in PORTALS:
            dropped.add(o["id"])
        seen.add(key)

    copies = {}
    for o in offers:
        if o["id"] in dropped:
            copies.setdefault(_key(o), []).append({"id": o["id"], "site": o["site"], "url": o.get("url", "")})
    kept = [o for o in offers if o["id"] not in dropped]
    for o in kept:
        o["also_at"] = list(copies.get(_key(o), []))
    return kept
