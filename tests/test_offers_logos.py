import threading
from unittest import mock

from listlark.errors import ReadError
from listlark.offers import logos

from .support import DataDirCase, at, at_once, freeze_time

PNG = b"\x89PNG\r\n"


def image(url, kind="image/png"):
    return PNG, url, kind


def page(html, final):
    return html.encode("utf-8"), final, "text/html"


class LogosCase(DataDirCase):
    """Looking for logos on a web that only exists in the test."""

    def setUp(self):
        super().setUp()
        self.web, self.opened = {}, []
        for target, stand_in in (("listlark.http.open_raw", self._open),
                                 ("listlark.http.fetch", AssertionError("logos are not looked up with fetch")),
                                 ("listlark.http.opener.open", AssertionError("the tests must stay offline"))):
            patcher = mock.patch(target, side_effect=stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _open(self, url, limit, timeout=10):
        """What `http.open_raw` would give: (content, final address, content type), or None for anything not set."""
        self.opened.append((url, limit))
        answer = self.web.get(url)
        return (answer[0][:limit], answer[1], answer[2]) if answer else None


class LogoFromPageTest(LogosCase):
    LEVER = "https://jobs.lever.co/acme-health/1"
    OWN = "https://careers.acme.example/jobs/1"

    def test_an_image_named_as_the_logo_of_the_company(self):
        html = '<img alt="Team photo" src="/team.jpg"><img src="/assets/logo.png" alt="Acme Health logo">'
        self.assertEqual(logos.logo_from_page(html, self.LEVER, "Acme Health"), "https://jobs.lever.co/assets/logo.png")

    def test_the_name_is_compared_without_case_accents_or_spaces(self):
        html = "<IMG ALT='Logo of  ACMÉ &amp; HEALTH' SRC='https://cdn.example.com/a.svg'>"
        self.assertEqual(logos.logo_from_page(html, self.LEVER, "acme & health"), "https://cdn.example.com/a.svg")

    def test_lazy_images_and_images_that_are_not_addresses(self):
        html = ('<img alt="Acme Health logo" src="data:image/gif;base64,R0lGOD">'
                '<img alt="Acme Health logo" data-src="/lazy/logo.webp">')
        self.assertEqual(logos.logo_from_page(html, self.LEVER, "Acme Health"), "https://jobs.lever.co/lazy/logo.webp")

    def test_an_image_of_something_else_is_not_the_logo(self):
        for html in ('<img alt="logo" src="/x.png">', '<img alt="Acme Health team" src="/x.png">',
                     '<img alt="Globex logo" src="/x.png">', '<img src="/logo.png">'):
            self.assertEqual(logos.logo_from_page(html, self.LEVER, "Acme Health"), "", html)

    def test_without_a_usable_company_name_no_image_is_taken(self):
        html = '<img alt="A logo" src="/x.png">'
        for company in ("", None, "A"):
            self.assertEqual(logos.logo_from_page(html, self.LEVER, company), "")

    def test_the_icon_of_a_platform_or_a_job_portal_is_not_the_logo(self):
        html = '<link rel="icon" sizes="192x192" href="/icon.png">'
        for url in (self.LEVER, "https://acme.recruitee.com/o/nurse", "https://www.linkedin.com/jobs/view/1",
                    "https://acme.jobs.personio.de/job/1", "https://wellfound.com/jobs/1"):
            self.assertEqual(logos.logo_from_page(html, url, "Acme Health"), "", url)

    def test_the_biggest_icon_of_the_company_site(self):
        html = ('<link rel="stylesheet" href="/app-512x512.css"><link rel="mask-icon" href="/mask-999x999.svg">'
                '<link rel="icon" href="/favicon.ico"><link rel="icon" sizes="32x32" href="/icon-32.png">'
                '<link rel="apple-touch-icon" href="/apple.png"><link rel="icon" href="/icons/icon-96x96.png">')
        self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"), "https://careers.acme.example/apple.png")
        html += '<link rel="shortcut icon" sizes="16x16 256x256" href="/multi.ico">'
        self.assertEqual(logos.logo_from_page(html, self.OWN, ""), "https://careers.acme.example/multi.ico")

    def test_an_icon_with_an_absurd_size_does_not_stop_the_reading(self):
        for size in ("1" * 5_000 + "x1", "1" * 60_000, "x" * 60_000):
            html = f'<link rel="icon" sizes="{size}" href="/icon.png">'
            with at_once(self, size[:9]):
                self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"),
                                 "https://careers.acme.example/icon.png")
                self.assertLessEqual(len(logos._icons(html, self.OWN)), 1)

    def test_the_image_wins_over_the_icon(self):
        html = '<link rel="icon" href="/favicon.ico"><img alt="Acme Health logo" src="/logo.svg">'
        self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"), "https://careers.acme.example/logo.svg")
        self.assertEqual(logos.logo_from_page(html, self.OWN, "Globex"), "https://careers.acme.example/favicon.ico")

    def test_on_workable_the_icon_is_the_company_one_but_not_the_apple_icon(self):
        url = "https://apply.workable.com/acme-health/j/A1/"
        html = '<link rel="apple-touch-icon" sizes="180x180" href="/apple.png"><link rel="icon" href="/company.png">'
        self.assertEqual(logos.logo_from_page(html, url, ""), "https://apply.workable.com/company.png")

    def test_a_logo_that_points_at_this_computer_or_the_local_network_is_not_one(self):
        for src in ("http://192.168.1.1/cgi-bin/luci?reboot=1", "http://127.0.0.1:631/admin?op=x",
                    "//10.0.0.5:8080/x.png", "http://localhost:8765/api/x", "http://printer.local/x.png"):
            html = f'<img alt="Acme Health logo" src="{src}">'
            self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"), "", src)
            html = f'<link rel="icon" sizes="64x64" href="{src}">'
            self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"), "", src)
            self.assertEqual(logos._icons(html, self.OWN), [], src)
        # The next usable one is taken instead
        html = ('<img alt="Acme Health logo" src="http://192.168.1.1/a.png">'
                '<img alt="Acme Health logo" src="https://cdn.example.com/a.png">')
        self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"), "https://cdn.example.com/a.png")

    def test_pages_made_to_take_for_ever_take_no_time(self):
        for html in ("<img " * 80_000, "<link " * 80_000, '<link rel="icon" href="/a.png"' * 20_000, "<" * 400_000):
            with at_once(self, html[:12]):
                logos.logo_from_page(html, self.OWN, "Acme Health")
                logos._icons(html, self.OWN)

    def test_the_tags_of_a_page_are_found(self):
        html = ('<LINK REL="icon" HREF="/upper.png" sizes="48x48"><link\nrel="icon"\nhref="/lines.png" sizes="64x64">'
                '<linker rel="icon" href="/not-a-link.png" sizes="500x500"><link rel="icon" href="/unclosed.png"')
        self.assertEqual(logos._icons(html, self.OWN), ["https://careers.acme.example/lines.png",
                                                        "https://careers.acme.example/upper.png"])
        self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"), "https://careers.acme.example/lines.png")
        html = '<IMG\nALT="Acme Health logo"\nSRC="/upper.png"><imgx alt="Acme Health logo" src="/no.png">'
        self.assertEqual(logos.logo_from_page(html, self.OWN, "Acme Health"), "https://careers.acme.example/upper.png")

    def test_a_page_without_anything(self):
        self.assertEqual(logos.logo_from_page("<html></html>", self.OWN, "Acme Health"), "")
        self.assertEqual(logos.logo_from_page('<link rel="icon" href="data:image/png;base64,AAA">', self.OWN, ""), "")


class IconsTest(LogosCase):
    def test_best_first_and_without_the_small_ones(self):
        html = ('<link rel="icon" sizes="16x16" href="/tiny.png"><link rel="icon" href="/plain.png">'
                '<link rel="icon" type="image/svg+xml" href="/vector.svg">'
                '<link rel="apple-touch-icon" href="/apple.png">'
                '<link rel="icon" href="/icons/icon-192x192.png"><link rel="mask-icon" href="/mask.svg">'
                '<link rel="icon" sizes="48x48" href="/medium.png"><link rel="preload" href="/font-64x64.woff2">'
                '<link rel="icon" href="data:image/png;base64,AAA">')
        self.assertEqual(logos._icons(html, "https://acme.example/jobs/1"), [
            "https://acme.example/icons/icon-192x192.png", "https://acme.example/apple.png",
            "https://acme.example/vector.svg", "https://acme.example/medium.png", "https://acme.example/plain.png"])

    def test_no_icons(self):
        self.assertEqual(logos._icons("", "https://acme.example/"), [])
        self.assertEqual(logos._icons('<link rel="icon" sizes="16x16" href="/tiny.png">', "https://acme.example/"), [])


class CompanySiteTest(LogosCase):
    def test_the_site_the_platform_names(self):
        html = ('<script>window.__appData = {"organization":{"name":"Acme",'
                '"publicWebsite":"https://www.acme.example/en"}}</script>')
        self.assertEqual(logos._company_site(html, "Whatever"), "https://www.acme.example/en")
        html = r'<div data-props="{&quot;logo&quot;:{&quot;href&quot;:&quot;https:\/\/acme.example\/&quot;}}"></div>'
        self.assertEqual(logos._company_site(html, "Whatever"), "https://acme.example/")

    def test_a_named_site_on_a_platform_does_not_count(self):
        html = ('<script>{"publicWebsite":"https://www.linkedin.com/company/acme"}</script>'
                '<a href="https://www.acmehealth.example/about">About us</a>')
        self.assertEqual(logos._company_site(html, "Acme Health"), "https://acmehealth.example/")

    def test_a_link_named_like_the_company(self):
        html = ('<a href="https://twitter.example/acmehealth">T</a><a href="https://example.org/">Other</a>'
                '<a href="https://jobs.lever.co/acmehealth">Jobs</a><a href="https://shop.acme-health.co.uk/x">Shop</a>'
                '<a href="https://www.AcmeHealth.io/careers">Careers</a>')
        self.assertEqual(logos._company_site(html, "Acme Health"), "https://acmehealth.io/")
        for form in ("GmbH", "SE", "GmbH & Co. KG", "S.L.U.", "SAS", "plc"):
            self.assertEqual(logos._company_site(html, f"Acme Health {form}"), "https://acmehealth.io/", form)
        self.assertEqual(logos._company_site(html, "Acme-Health.co.uk"), "https://acme-health.co.uk/")
        self.assertEqual(logos._company_site(html, "Globex"), "")
        self.assertEqual(logos._company_site(html, ""), "")

    def test_a_company_named_like_its_domain(self):
        self.assertEqual(logos._company_site('<a href="https://acme.group/team">Team</a>', "acme.group"),
                         "https://acme.group/")


class FindTest(LogosCase):
    RECRUITEE = "https://acme.recruitee.com/o/staff-nurse"
    OWN = "https://careers.acme.example/jobs/1"
    ASHBY = "https://jobs.ashbyhq.com/acme-health/0a1b"
    CDN_ICON = "https://d3ii2lldyojfer.recruiteecdn.com/abc/images/favicon.png"

    def test_a_page_that_cannot_be_opened_is_an_error_not_a_missing_logo(self):
        for answer in (None, page("", self.OWN)):
            self.web[self.OWN] = answer
            with self.assertRaises(ReadError) as raised:
                logos.find("Acme Health", self.OWN)
            self.assertEqual(raised.exception.code, "logo_page_unreadable")

    def test_the_icon_the_company_set_on_the_job_site(self):
        self.web[self.RECRUITEE] = page(f'<link rel="icon" href="{self.CDN_ICON}">', self.RECRUITEE)
        self.web[self.CDN_ICON] = image(self.CDN_ICON)
        self.assertEqual(logos.find("Acme Health", self.RECRUITEE), self.CDN_ICON)
        self.assertEqual(self.opened, [(self.RECRUITEE, logos.MAX_PAGE), (self.CDN_ICON, 200)])

    def test_an_icon_that_is_not_an_image_is_passed_over(self):
        cloud = "https://d1.cloudfront.net/accounts/9/favicon.png"
        self.web[self.RECRUITEE] = page(f'<link rel="icon" sizes="64x64" href="{cloud}">'
                                        f'<link rel="icon" href="{self.CDN_ICON}">'
                                        '<img alt="Acme Health logo" src="/logo.png">', self.RECRUITEE)
        self.web[cloud] = page("<html>Not found</html>", cloud)
        self.assertEqual(logos.find("Acme Health", self.RECRUITEE), "https://acme.recruitee.com/logo.png")
        self.assertEqual(self.opened, [(self.RECRUITEE, logos.MAX_PAGE), (cloud, 200), (self.CDN_ICON, 200)])

    def test_the_icon_of_the_company_site_when_the_offer_is_there(self):
        self.web[self.OWN] = page('<link rel="icon" href="/favicon.ico">'
                                  '<link rel="icon" sizes="96x96" href="/icon-96.png">'
                                  '<img alt="Acme Health logo" src="/logo.png">', self.OWN)
        self.web["https://careers.acme.example/favicon.ico"] = image("https://careers.acme.example/favicon.ico",
                                                                     "image/x-icon")
        self.assertEqual(logos.find("Acme Health", self.OWN), "https://careers.acme.example/favicon.ico")
        self.assertEqual(self.opened, [(self.OWN, logos.MAX_PAGE), ("https://careers.acme.example/icon-96.png", 200),
                                       ("https://careers.acme.example/favicon.ico", 200)])

    def test_then_the_front_page_then_the_usual_icon_address_then_the_logo_in_the_page(self):
        self.web[self.OWN] = page('<img alt="Acme Health logo" src="/logo.png">', self.OWN)
        self.assertEqual(logos.find("Acme Health", self.OWN), "https://careers.acme.example/logo.png")
        self.assertEqual(self.opened, [(self.OWN, logos.MAX_PAGE), ("https://acme.example/", logos.MAX_PAGE),
                                       ("https://acme.example/favicon.ico", 200)])

        self.web["https://acme.example/favicon.ico"] = image("https://acme.example/favicon.ico",
                                                             "image/vnd.microsoft.icon")
        self.assertEqual(logos.find("Acme Health", self.OWN), "https://acme.example/favicon.ico")

        self.web["https://acme.example/"] = page('<link rel="apple-touch-icon" href="/apple.png">',
                                                 "https://acme.example/")
        self.web["https://acme.example/apple.png"] = image("https://acme.example/apple.png")
        self.assertEqual(logos.find("Acme Health", self.OWN), "https://acme.example/apple.png")

    def test_the_final_address_is_the_one_that_counts(self):
        # The link of the platform leads to the company's own site
        self.web[self.ASHBY] = page('<link rel="icon" sizes="64x64" href="/icon-64.png">', self.OWN)
        self.web["https://careers.acme.example/icon-64.png"] = image("https://careers.acme.example/icon-64.png")
        self.assertEqual(logos.find("Acme Health", self.ASHBY), "https://careers.acme.example/icon-64.png")

    def test_from_a_platform_to_the_site_of_the_company(self):
        self.web[self.ASHBY] = page('<link rel="icon" sizes="64x64" href="/platform-icon.png">'
                                    '<script>{"publicWebsite":"https://www.acme.example/en"}</script>', self.ASHBY)
        self.web["https://acme.example/"] = page('<link rel="icon" sizes="64x64" href="/home-64.png">',
                                                 "https://www.acme.example/")
        self.web["https://www.acme.example/home-64.png"] = image("https://www.acme.example/home-64.png",
                                                                 "image/svg+xml")
        self.assertEqual(logos.find("Acme Health", self.ASHBY), "https://www.acme.example/home-64.png")
        # the icon of the platform is never asked for
        self.assertEqual(self.opened, [(self.ASHBY, logos.MAX_PAGE), ("https://acme.example/", logos.MAX_PAGE),
                                       ("https://www.acme.example/home-64.png", 200)])

    def test_a_platform_page_that_leads_nowhere(self):
        self.web[self.ASHBY] = page('<link rel="icon" href="/platform-icon.png">'
                                    '<img alt="Acme Health logo" src="/l.png">', self.ASHBY)
        self.assertEqual(logos.find("Acme Health", self.ASHBY), "https://jobs.ashbyhq.com/l.png")
        self.assertEqual(logos.find("Globex", self.ASHBY), "")
        self.assertEqual({url for url, _ in self.opened}, {self.ASHBY})

    def test_at_most_three_icons_are_tried_per_step(self):
        links = "".join(f'<link rel="icon" sizes="{size}x{size}" href="/icon-{size}.png">'
                        for size in (40, 50, 60, 70))
        self.web[self.OWN] = page(links, self.OWN)
        self.web["https://careers.acme.example/icon-40.png"] = image("https://careers.acme.example/icon-40.png")
        # none of the icons tried turns out to be an image: what is left is the biggest icon the page names, unchecked
        self.assertEqual(logos.find("Acme Health", self.OWN), "https://careers.acme.example/icon-70.png")
        self.assertEqual([url for url, limit in self.opened if limit == 200], [
            "https://careers.acme.example/icon-70.png", "https://careers.acme.example/icon-60.png",
            "https://careers.acme.example/icon-50.png", "https://acme.example/favicon.ico"])


def offer(id_, company="Acme Health", **more):
    site = id_.partition(":")[0]
    return {"id": id_, "site": site, "url": f"https://example.com/{id_}", "company": company, "logo_url": "",
            "location_fit": "yes", **more}


class FillTest(LogosCase):
    LOGO = "https://cdn.example.com/acme.png"

    def setUp(self):
        super().setUp()
        freeze_time(self, at(2026, 12, 14))
        patcher = mock.patch("listlark.offers.logos.find", side_effect=self._find)
        self.find = patcher.start()
        self.addCleanup(patcher.stop)
        self.found = {}

    def _find(self, company, url):
        answer = self.found.get(company, "")
        if isinstance(answer, Exception):
            raise answer
        return answer

    def looked_up(self):
        return sorted(call.args for call in self.find.call_args_list)

    def test_offers_without_a_logo_get_one_and_it_is_remembered(self):
        self.found = {"Acme Health": self.LOGO}
        offers, saved = [offer("ashby:1"), offer("ashby:2", company="Globex")], {}
        self.assertIsNone(logos.fill(offers, saved))
        self.assertEqual([o["logo_url"] for o in offers], [self.LOGO, ""])
        self.assertEqual(saved, {"ashby:acme health": {"logo": self.LOGO, "day": "2026-12-14"},
                                 "ashby:globex": {"logo": "", "day": "2026-12-14"}})
        self.assertEqual(self.looked_up(), [("Acme Health", "https://example.com/ashby:1"),
                                            ("Globex", "https://example.com/ashby:2")])

    def test_which_offers_are_looked_up(self):
        offers = [offer("ashby:1", logo_url="https://cdn.example.com/own.png"), offer("ashby:2", location_fit="no"),
                  offer("ashby:3", company=""), offer("linkedin:4"), offer("lever:5", location_fit="maybe")]
        saved = {}
        logos.fill(offers, saved)
        self.assertEqual(self.looked_up(), [("Acme Health", "https://example.com/lever:5")])
        self.assertEqual(list(saved), ["lever:acme health"])
        self.assertEqual(offers[0]["logo_url"], "https://cdn.example.com/own.png")

    def test_a_company_is_looked_up_once_per_site(self):
        self.found = {"Acme Health": self.LOGO, "ACME  HEALTH": "https://cdn.example.com/other.png"}
        offers = [offer("ashby:1"), offer("ashby:2", company="Acmé Health"), offer("lever:3"), offer("ashby:4")]
        saved = {}
        logos.fill(offers, saved)
        self.assertEqual(self.looked_up(), [("Acme Health", "https://example.com/ashby:1"),
                                            ("Acme Health", "https://example.com/lever:3")])
        self.assertEqual([o["logo_url"] for o in offers], [self.LOGO] * 4)
        self.assertEqual(sorted(saved), ["ashby:acme health", "lever:acme health"])

    def test_what_is_remembered_is_not_looked_up_again(self):
        saved = {"ashby:acme health": {"logo": self.LOGO, "day": "2026-01-01"},
                 "ashby:globex": {"logo": "", "day": "2026-12-05"},          # none found, a few days ago
                 "ashby:initech": {"logo": "", "day": "2026-11-30"}}         # none found, exactly two weeks ago
        before = {key: dict(entry) for key, entry in saved.items()}
        offers = [offer("ashby:1"), offer("ashby:2", company="Globex"), offer("ashby:3", company="Initech")]
        logos.fill(offers, saved)
        self.find.assert_not_called()
        self.assertEqual([o["logo_url"] for o in offers], [self.LOGO, "", ""])
        self.assertEqual(saved, before)

    def test_a_company_without_logo_is_tried_again_after_two_weeks(self):
        self.found = {"Globex": "https://cdn.example.com/globex.png"}
        saved = {"ashby:globex": {"logo": "", "day": "2026-11-29"}}
        offers = [offer("ashby:2", company="Globex")]
        logos.fill(offers, saved)
        self.assertEqual(offers[0]["logo_url"], "https://cdn.example.com/globex.png")
        self.assertEqual(saved, {"ashby:globex": {"logo": "https://cdn.example.com/globex.png", "day": "2026-12-14"}})

    def test_a_lookup_that_fails_is_not_remembered(self):
        self.found = {"Acme Health": ReadError("logo_page_unreadable"), "Globex": RuntimeError("boom")}
        offers, saved = [offer("ashby:1"), offer("lever:2", company="Globex"), offer("lever:3", company="Initech")], {}
        with self.assertLogs("listlark.offers.logos", level="WARNING") as logged:
            logos.fill(offers, saved)
        self.assertEqual([o["logo_url"] for o in offers], ["", "", ""])
        self.assertEqual(saved, {"lever:initech": {"logo": "", "day": "2026-12-14"}})
        # the log says on which site and what kind of failure, not which company or offer
        self.assertEqual(len(logged.output), 2)
        self.assertEqual(sorted(line.rpartition(" on ")[2] for line in logged.output),
                         ["ashby: ReadError", "lever: RuntimeError"])

    def test_linkedin_offers_take_the_logo_known_for_the_company(self):
        self.found = {"Initech": "https://cdn.example.com/initech.png"}
        saved = {"greenhouse:acme health": {"logo": self.LOGO, "day": "2026-12-01"},
                 "ashby:hooli": {"logo": "", "day": "2026-12-10"}}
        offers = [offer("linkedin:1", company="ACME Health"), offer("linkedin:2", company="Globex", location_fit="no"),
                  offer("wellfound:3", company="Globex", logo_url="https://cdn.example.com/globex.png"),
                  offer("linkedin:4", company="Initech"), offer("ashby:5", company="Initech"),
                  offer("linkedin:6", company="Hooli"), offer("linkedin:7", company="Umbrella")]
        logos.fill(offers, saved)
        self.assertEqual([o["logo_url"] for o in offers], [
            self.LOGO, "https://cdn.example.com/globex.png", "https://cdn.example.com/globex.png",
            "https://cdn.example.com/initech.png", "https://cdn.example.com/initech.png", "", ""])
        self.assertEqual(self.looked_up(), [("Initech", "https://example.com/ashby:5")])     # never on LinkedIn

    def test_nothing_to_do(self):
        saved = {}
        logos.fill([], saved)
        self.assertEqual(saved, {})
        self.find.assert_not_called()

    def test_what_is_noted_down_in_another_shape_counts_as_not_there(self):
        self.found = {"Acme Health": self.LOGO, "Globex": "", "Initech": ReadError("logo_page_unreadable")}
        saved = {"ashby:acme health": {"logo": "https://cdn.example.com/old.png"},       # without its day
                 "ashby:globex": "https://cdn.example.com/globex.png", "ashby:initech": None,
                 "ashby:hooli": {"logo": 5, "day": "2026-12-01"}, "ashby:umbrella": {"logo": "", "day": 20261201},
                 "lever:soylent": ["x"], "greenhouse:acme health": {"day": "2026-12-01"}}
        offers = [offer("ashby:1"), offer("ashby:2", company="Globex"), offer("ashby:3", company="Initech"),
                  offer("linkedin:4", company="Hooli"), offer("linkedin:5", company="Soylent"),
                  offer("linkedin:6", company="Acme Health")]
        with self.assertLogs("listlark.offers.logos", level="WARNING"):
            logos.fill(offers, saved)
        self.assertEqual([o["logo_url"] for o in offers], [self.LOGO, "", "", "", "", self.LOGO])
        self.assertEqual(self.looked_up(), [("Acme Health", "https://example.com/ashby:1"),
                                            ("Globex", "https://example.com/ashby:2"),
                                            ("Initech", "https://example.com/ashby:3")])
        self.assertEqual(saved["ashby:acme health"], {"logo": self.LOGO, "day": "2026-12-14"})
        self.assertEqual(saved["ashby:globex"], {"logo": "", "day": "2026-12-14"})
        self.assertIsNone(saved["ashby:initech"])           # its lookup failed: it is tried again next time

    def test_a_site_that_does_not_answer_does_not_hold_everything_up(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(company, url):
            if company == "Globex":
                release.wait(10)
            return self.LOGO

        self.find.side_effect = slow
        offers, saved = [offer("ashby:1"), offer("ashby:2", company="Globex")], {}
        with mock.patch("listlark.offers.logos.MAX_SECONDS", 0.2):
            logos.fill(offers, saved)
        self.assertEqual([o["logo_url"] for o in offers], [self.LOGO, ""])
        self.assertEqual(list(saved), ["ashby:acme health"])        # the other one is tried again next time

    def test_limits(self):
        self.assertEqual((logos.PARALLEL, logos.MAX_SECONDS, logos.RETRY_AFTER_DAYS, logos.MIN_ICON), (6, 45, 14, 32))
        for domain in ("linkedin.com", "glassdoor.de", "greenhouse.io", "rippling.com"):
            self.assertFalse(logos.is_own_site(domain), domain)
        self.assertTrue(logos.is_own_site("acme.example"))
