import re
import unittest
from unittest import mock

from listlark.offers import links, readers

from .support import DataDirCase

UUID = "0a1b2c3d-1111-2222-3333-444455556666"


class SitesTest(unittest.TestCase):
    def test_every_site_has_a_pattern_and_a_clean_address(self):
        self.assertEqual(list(links.SITES), ["ashby", "greenhouse", "lever", "workable", "rippling", "personio",
                                             "wellfound", "linkedin", "joppy"])
        for site, (pattern, clean) in links.SITES.items():
            re.compile(pattern)
            self.assertTrue(clean.startswith("https://"), site)
            self.assertIn("{ref}", clean, site)
            self.assertIn(site, readers.READERS)


class IdentifyTest(DataDirCase):
    def check(self, url, site, clean, **parts):
        found = links.identify(url)
        self.assertIsNotNone(found, url)
        self.assertEqual(found["site"], site)
        self.assertEqual(found["url"], clean)
        for key, value in parts.items():
            self.assertEqual(found[key], value, key)
        return found

    def test_ashby(self):
        found = self.check(f"https://jobs.ashbyhq.com/acme/{UUID}/application?utm_source=x", "ashby",
                           f"https://jobs.ashbyhq.com/acme/{UUID}", company="acme", ref=UUID)
        self.assertEqual(found["id"], f"ashby:{UUID}")
        self.assertEqual(sorted(found), ["company", "id", "ref", "site", "url"])

    def test_greenhouse_keeps_its_host(self):
        for host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io",
                     "job-boards.eu.greenhouse.io"):
            found = self.check(f"https://{host}/acme/jobs/4567890?gh_src=abc", "greenhouse",
                               f"https://{host}/acme/jobs/4567890", host=host, company="acme", ref="4567890")
            self.assertEqual(found["id"], "greenhouse:4567890")

    def test_lever_in_both_regions(self):
        self.check(f"https://jobs.lever.co/acme-labs/{UUID}/apply", "lever", f"https://jobs.lever.co/acme-labs/{UUID}",
                   host="jobs.lever.co", company="acme-labs")
        self.check(f"https://jobs.eu.lever.co/acme/{UUID}", "lever", f"https://jobs.eu.lever.co/acme/{UUID}",
                   host="jobs.eu.lever.co")

    def test_workable(self):
        found = self.check("https://apply.workable.com/acme/j/1A2B3C4D5E/apply/", "workable",
                           "https://apply.workable.com/acme/j/1A2B3C4D5E/", company="acme", ref="1A2B3C4D5E")
        self.assertEqual(found["id"], "workable:1a2b3c4d5e")

    def test_rippling_without_the_language(self):
        clean = f"https://ats.rippling.com/acme/jobs/{UUID}"
        self.check(f"https://ats.rippling.com/en-US/acme/jobs/{UUID}", "rippling", clean, company="acme")
        self.check(f"https://ats.rippling.com/acme/jobs/{UUID}/apply", "rippling", clean, company="acme")

    def test_personio_keeps_its_ending(self):
        self.check("https://acme.jobs.personio.de/job/12345?language=en", "personio",
                   "https://acme.jobs.personio.de/job/12345", company="acme", tld="de", ref="12345")
        self.check("https://acme.jobs.personio.com/job/12345", "personio", "https://acme.jobs.personio.com/job/12345",
                   tld="com")

    def test_wellfound(self):
        clean = "https://wellfound.com/jobs/3456789-staff-nurse"
        self.check("https://wellfound.com/jobs/3456789-staff-nurse", "wellfound", clean, ref="3456789",
                   rest="-staff-nurse")
        self.check("https://wellfound.com/company/acme/jobs/3456789-staff-nurse", "wellfound", clean)
        self.check("https://www.wellfound.com/jobs/3456789", "wellfound", "https://wellfound.com/jobs/3456789", rest="")

    def test_wellfound_link_of_an_alert_mail(self):
        found = self.check("https://wellfound.com/jobs?job_listing_slug=3456789-staff-nurse&utm_medium=email",
                           "wellfound", "https://wellfound.com/jobs/3456789-staff-nurse")
        self.assertEqual(found["id"], "wellfound:3456789")
        self.assertIsNone(links.identify("https://wellfound.com/jobs?utm_medium=email"))
        self.assertIsNone(links.identify("https://wellfound.com/jobs"))

    def test_linkedin_in_all_its_forms(self):
        clean = "https://www.linkedin.com/jobs/view/4001002003/"
        for url in ("https://www.linkedin.com/jobs/view/4001002003/?trackingId=abc",
                    "https://pt.linkedin.com/jobs/view/staff-nurse-at-acme-4001002003",
                    "https://www.linkedin.com/comm/jobs/view/4001002003/",
                    "https://linkedin.com/jobs/view/4001002003"):
            found = self.check(url, "linkedin", clean, ref="4001002003")
            self.assertEqual(found["id"], "linkedin:4001002003")
            self.assertNotIn("company", found)

    def test_joppy_public_page_and_app_page(self):
        public = self.check(f"https://www.joppy.me/en/companies/acme/{UUID}", "joppy",
                            f"https://joppy.me/companies/acme/{UUID}", host="joppy.me", company="acme",
                            path="companies/acme")
        self.assertEqual(public["id"], f"joppy:{UUID}")
        for path in ("jobs", "job", "offer", "explorer/offers/abc"):
            app = self.check(f"https://app.joppy.me/{path}/{UUID}", "joppy", f"https://app.joppy.me/{path}/{UUID}",
                             host="app.joppy.me", path=path, company="")
            self.assertEqual(app["id"], f"joppy:{UUID}")

    def test_the_id_is_in_lower_case_but_the_address_is_kept(self):
        upper = UUID.upper()
        found = self.check(f"HTTPS://JOBS.LEVER.CO/Acme/{upper}", "lever", f"https://jobs.lever.co/Acme/{upper}",
                           company="Acme", ref=upper)
        self.assertEqual(found["id"], f"lever:{UUID}")

    def test_anything_else_is_not_an_offer(self):
        for url in ("", "not an address", "https://example.com/jobs/1", "https://jobs.ashbyhq.com/acme",
                    "https://jobs.ashbyhq.com/acme/not-a-uuid", f"https://jobs.lever.co/acme/{UUID}extra",
                    "https://boards.greenhouse.io/acme", "https://boards.greenhouse.io/embed/job_app?for=acme&token=1",
                    "https://apply.workable.com/acme/", "https://www.linkedin.com/company/acme",
                    "https://www.linkedin.com/jobs/search/?currentJobId=4001002003", "https://wellfound.com/l/abc",
                    f"https://app.joppy.me/settings/{UUID}", "https://acme.recruitee.com/o/staff-nurse",
                    "mailto:someone@example.com"):
            self.assertIsNone(links.identify(url), url)


class ExcludedCompaniesTest(DataDirCase):
    def exclude(self, *names):
        self.configure(search={"excluded_companies": [{"name": name, "reason": "test"} for name in names]})

    def test_nothing_is_excluded_by_default(self):
        self.assertFalse(links.is_excluded("Acme"))
        self.assertFalse(links.is_excluded(""))
        self.assertFalse(links.is_excluded(None))

    def test_a_name_that_starts_like_an_excluded_one(self):
        self.exclude("Example Aggregator", "Globex.io")
        for name in ("Example Aggregator", "example aggregator", "EXAMPLE-AGGREGATOR", "exampleaggregator-eu",
                     "Éxample Aggregátor Inc.", "Globex.io", "globexio", "Globex IO Careers"):
            self.assertTrue(links.is_excluded(name), name)
        for name in ("Acme", "The Example Aggregator", "Example", "Globex", "", None):
            self.assertFalse(links.is_excluded(name), name)

    def test_an_offer_of_an_excluded_company_is_not_identified(self):
        url = f"https://jobs.ashbyhq.com/example-aggregator/{UUID}"
        self.assertIsNotNone(links.identify(url))
        self.exclude("Example Aggregator")
        self.assertIsNone(links.identify(url))
        self.assertIsNotNone(links.identify(f"https://jobs.ashbyhq.com/acme/{UUID}"))
        # a site that does not name the company in the address cannot be excluded here
        self.assertIsNotNone(links.identify("https://www.linkedin.com/jobs/view/4001002003/"))

    def test_names_without_letters_exclude_nothing(self):
        self.configure(search={"excluded_companies": [{"name": ""}, {"name": " - "}, {"reason": "no name"}, ""]})
        self.assertFalse(links.is_excluded("Acme"))
        self.assertFalse(links.is_excluded(""))

    def test_plain_names_are_accepted_too(self):
        self.configure(search={"excluded_companies": ["Globex"]})
        self.assertTrue(links.is_excluded("Globex Corp"))

    def test_the_list_is_read_every_time(self):
        self.assertFalse(links.is_excluded("Globex"))
        self.exclude("Globex")
        self.assertTrue(links.is_excluded("Globex"))
        self.exclude()
        self.assertFalse(links.is_excluded("Globex"))

    def test_a_text_in_the_place_of_the_list_excludes_nothing(self):
        # Letter by letter, "Acme" would leave out every company that starts with a, c, m or e
        for value in ("Acme", 5, {"name": "Acme"}, True, None):
            self.configure(search={"excluded_companies": None})
            self.configure(search={"excluded_companies": value})
            self.assertEqual(links.excluded_keys(), (), value)
            for name in ("Acme", "Cyberdyne", "Massive Dynamic", "Example"):
                self.assertFalse(links.is_excluded(name), (value, name))
            self.assertIsNotNone(links.identify(f"https://jobs.ashbyhq.com/acme/{UUID}"), value)

    def test_entries_that_are_not_names_are_left_out(self):
        self.configure(search={"excluded_companies": [5, None, ["Initech"], {"name": 7}, {"name": ["Hooli"]}, True,
                                                      {"name": "Globex"}, "Acme"]})
        self.assertEqual(links.excluded_keys(), ("globex", "acme"))
        self.assertFalse(links.is_excluded("5 Guys"))
        self.assertFalse(links.is_excluded("True North"))
        self.assertTrue(links.is_excluded("Globex Corp"))

    def test_the_list_can_be_read_once_for_many_addresses(self):
        self.exclude("Example Aggregator")
        keys = links.excluded_keys()
        self.assertEqual(keys, ("exampleaggregator",))
        with mock.patch("listlark.config.get", side_effect=AssertionError("the settings were read again")):
            self.assertIsNone(links.identify(f"https://jobs.ashbyhq.com/example-aggregator/{UUID}", keys))
            self.assertIsNotNone(links.identify(f"https://jobs.ashbyhq.com/acme/{UUID}", keys))
            self.assertTrue(links.is_excluded("Example Aggregator EU", keys))
            self.assertFalse(links.is_excluded("Acme", list(keys)))
            self.assertIsNotNone(links.identify(f"https://jobs.ashbyhq.com/example-aggregator/{UUID}", ()))


if __name__ == "__main__":
    unittest.main()
