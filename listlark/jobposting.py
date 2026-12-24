"""Job postings in schema.org "JobPosting" format, the one search engines read.

Many job sites and company pages embed it in a <script type="application/ld+json"> block.
"""

import json
import re

from . import salary
from .text import as_list, clean, join_unique, name_of, short_list


_LD_JSON = re.compile(r"""type\s*=\s*["']application/ld\+json["']""", re.I)
_END_OF_SCRIPT = re.compile(r"</script>", re.I)


def ld_json_blocks(page):
    """What is inside every `<script type="application/ld+json">` of a page: what
    `re.findall(r"<script[^>]*type\\s*=\\s*[\"']application/ld\\+json[\"'][^>]*>(.*?)</script>", page, re.S | re.I)`
    gives, in one pass over the page."""
    blocks, start = [], 0
    for opening in re.finditer(r"<script", page, re.I):
        if opening.start() < start:         # inside the block before
            continue
        end_of_tag = page.find(">", opening.end())
        if end_of_tag < 0:
            break
        if not _LD_JSON.search(page, opening.end(), end_of_tag):
            start = end_of_tag              # another "<script" inside this same tag says nothing new
            continue
        closing = _END_OF_SCRIPT.search(page, end_of_tag + 1)
        if not closing:
            break
        blocks.append(page[end_of_tag + 1:closing.start()])
        start = closing.end()
    return blocks


def find_node(page):
    """The JobPosting object embedded in a page, or {}."""
    def nodes(d):
        if isinstance(d, list):
            for x in d:
                yield from nodes(x)
        elif isinstance(d, dict):
            yield d
            yield from nodes(d.get("@graph"))

    for block in ld_json_blocks(page):
        block = block.strip().removeprefix("<!--").removesuffix("-->").strip()
        block = block.removeprefix("//<![CDATA[").removesuffix("//]]>").strip()
        try:
            d = json.loads(block, strict=False)
        except ValueError:
            continue
        for node in nodes(d):
            if "JobPosting" in as_list(node.get("@type")):
                return node
    return {}


def locations(node, label=str):
    """Where the job is, one text per place: ["Berlin, DE", "Lisbon, PT"]. `label` turns the country of an address into
    how it is written there."""
    places = []
    for place in as_list(node.get("jobLocation")):
        address = place.get("address") if isinstance(place, dict) else place
        if isinstance(address, dict):
            locality = name_of(address.get("addressLocality"))
            country = label(name_of(address.get("addressCountry")))
            region = name_of(address.get("addressRegion"))
            places.append(join_unique([locality or region, country]))
        elif isinstance(place, dict) and place.get("name"):
            places.append(name_of(place))
        else:
            places.append(name_of(address))
    return [p for p in places if p]


def basic_data(node):
    """{"title", "company", "location"} and, when the posting says them, "logo", "work_mode" and "salary"."""
    data = {"title": clean(node.get("title")), "company": name_of(node.get("hiringOrganization"))}
    organization = node.get("hiringOrganization")
    if isinstance(organization, dict):
        logo = organization.get("logo")
        data["logo"] = logo.get("url") or logo.get("contentUrl") if isinstance(logo, dict) else logo

    places = locations(node) or [name_of(p) for p in as_list(node.get("applicantLocationRequirements"))]
    data["location"] = short_list(places)

    if any("TELECOMMUTE" in str(t).upper() for t in as_list(node.get("jobLocationType"))):
        data["work_mode"] = "remote"

    for key in ("baseSalary", "estimatedSalary"):
        for s in as_list(node.get(key)):
            if not isinstance(s, dict):
                continue
            value = s.get("value")
            if isinstance(value, dict):
                found = salary.make(value.get("minValue", value.get("value")), value.get("maxValue"),
                                    s.get("currency") or value.get("currency"),
                                    value.get("unitText") or s.get("unitText"))
            else:
                found = salary.make(value, None, s.get("currency"), s.get("unitText"))
            if found:
                data["salary"] = found
                break
        if data.get("salary"):
            break
    return data


def from_page(page):
    node = find_node(page)
    return basic_data(node) if node else {}
