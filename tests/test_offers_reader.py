import json
import socket
from unittest import mock

from listlark import urls
from listlark.errors import OfferClosed, ReadError
from listlark.offers import reader

from .support import DataDirCase, at_once, fixture_json, fixture_text

LINKEDIN = "https://www.linkedin.com/jobs/view/4000000001/"
LINKEDIN_LOGO = "https://media.licdn.com/dms/image/v2/abc/company-logo_100_100/0/1700000000000?e=1&v=beta&t=xyz"
GREENHOUSE = "https://job-boards.greenhouse.io/acmehealth/jobs/4567890"
GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/4567890?pay_transparency=true"
WORKABLE = "https://apply.workable.com/acme-health/j/A1B2C3D4E5/"
WORKABLE_API = "https://apply.workable.com/api/v2/accounts/acme-health/jobs/A1B2C3D4E5"
WORKABLE_WIDGET = "https://apply.workable.com/api/v1/widget/accounts/acme-health"
WORKDAY = "https://acme.wd3.myworkdayjobs.com/en-US/Careers/job/Portugal-Lisbon/Staff-Nurse_R123"
WORKDAY_API = "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Careers/job/Portugal-Lisbon/Staff-Nurse_R123"
COMPANY = "https://careers.acme.example/jobs/staff-nurse"


def _addresses(host, *args, **kwargs):
    """A name service that only exists in the test: *.invalid is unknown, intranet.* is private, the rest is public."""
    if host.endswith(".invalid"):
        raise socket.gaierror(8, "unknown host")
    if host.startswith("intranet."):
        return [(2, 1, 6, "", ("10.0.0.7", 0))]
    return [(2, 1, 6, "", ("93.184.216.34", 0))]


class ReaderCase(DataDirCase):
    """Reading one posting from a web that only exists in the test."""

    def setUp(self):
        super().setUp()
        self.pages, self.calls = {}, []
        for target, stand_in in (("listlark.http.fetch", self._fetch),
                                 ("listlark.http.socket.getaddrinfo", _addresses),
                                 ("listlark.http.opener.open", AssertionError("the tests must stay offline"))):
            patcher = mock.patch(target, side_effect=stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _fetch(self, url, attempts=1):
        """What `http.fetch` would give: the page set for that address, or its error. Anything else is gone."""
        self.calls.append((url, attempts))
        answer = self.pages.get(url, OfferClosed())
        if isinstance(answer, Exception):
            raise answer
        return answer

    def serve(self, url, answer):
        self.pages[url] = answer if isinstance(answer, (str, Exception)) else json.dumps(answer)

    def assertFails(self, url, code, **params):
        with self.assertRaises(ReadError) as raised:
            reader.read(url)
        self.assertEqual((raised.exception.code, raised.exception.params), (code, params))
        return raised.exception


class LinkedInTest(ReaderCase):
    def test_the_public_page(self):
        self.serve(LINKEDIN, fixture_text("offers/linkedin_page.html"))
        result = reader.read("https://es.linkedin.com/jobs/view/staff-nurse-at-acme-health-4000000001?trk=mail")
        self.assertEqual(result, {"origin": "linkedin", "data": {
            "company": "Acme Health", "title": "Staff Nurse", "location": "Lisbon, Portugal",
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": "YEAR"},
            "logo": LINKEDIN_LOGO,          # the first company logo in the page: the one of the company that publishes
            "source": "LinkedIn", "link": LINKEDIN}})
        self.assertEqual(list(result["data"]), ["company", "title", "location", "salary", "logo", "source", "link"])
        self.assertEqual(self.calls, [(LINKEDIN, 2)])       # the canonical page, and nothing else

    def test_the_canonical_address_is_not_repeated_as_link(self):
        self.serve(LINKEDIN, fixture_text("offers/linkedin_page.html"))
        self.assertNotIn("link", reader.read(LINKEDIN)["data"])

    def test_the_offer_selected_in_a_search_page(self):
        self.serve(LINKEDIN, fixture_text("offers/linkedin_page.html"))
        data = reader.read("https://www.linkedin.com/jobs/search/?currentJobId=4000000001&keywords=nurse")["data"]
        self.assertEqual((data["title"], data["link"]), ("Staff Nurse", LINKEDIN))

    def test_the_page_that_asks_to_sign_in_still_names_the_offer(self):
        for title in ("Acme Health hiring Staff Nurse (Remote) in Lisbon, Portugal | LinkedIn",
                      "Acme Health busca Staff Nurse (Remote) en Lisbon, Portugal | LinkedIn",
                      "Acme Health contrata a Staff Nurse (Remote) en Lisbon, Portugal | LinkedIn"):
            self.serve(LINKEDIN, f'<html><head><meta property="og:title" content="{title}"></head></html>')
            self.assertEqual(reader.read(LINKEDIN), {"origin": "linkedin", "data": {
                "company": "Acme Health", "title": "Staff Nurse (Remote)", "location": "Lisbon, Portugal",
                "work_mode": "remote", "source": "LinkedIn"}}, title)

    def test_the_company_without_a_link_and_a_salary_without_figures(self):
        self.serve(LINKEDIN, '<h1 class="topcard__title">Nurse</h1><span class="topcard__flavor">Acme Health</span>'
                             '<span class="topcard__flavor topcard__flavor--bullet"> </span>'
                             '<span class="topcard__flavor topcard__flavor--bullet">Porto</span>'
                             '<div class="compensation__salary"> Competitive </div>')
        self.assertEqual(reader.read(LINKEDIN)["data"], {
            "company": "Acme Health", "title": "Nurse", "location": "Porto", "salary": {"text": "Competitive"},
            "source": "LinkedIn"})

    def test_an_address_of_the_site_that_is_not_an_offer(self):
        self.assertFails("https://www.linkedin.com/company/acme-health/jobs", "no_offer_data")
        self.assertEqual(self.calls, [])

    def test_errors(self):
        self.assertIsInstance(self.assertFails(LINKEDIN, "offer_closed"), OfferClosed)
        self.serve(LINKEDIN, ReadError("blocked", status=999))
        self.assertFails(LINKEDIN, "blocked", status=999)
        self.serve(LINKEDIN, "<html><head><title>Sign in | LinkedIn</title></head></html>")
        self.assertFails(LINKEDIN, "no_offer_data")


class GreenhouseTest(ReaderCase):
    def setUp(self):
        super().setUp()
        self.api = GREENHOUSE_API.format(board="acmehealth")
        self.serve(self.api, fixture_json("offers/greenhouse_job.json"))

    def test_the_public_api(self):
        result = reader.read(GREENHOUSE + "?gh_src=x#app")
        self.assertEqual(result, {"origin": "greenhouse", "data": {
            "company": "Acme Health", "title": "Staff Nurse", "location": "Remote",
            "work_mode": "remote",          # the site does not say it: it is read in the title and the place
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": ""}, "source": urls.COMPANY_SITE}})
        # the page is still asked for, to look for the logo
        self.assertEqual(self.calls, [(self.api, 1), (GREENHOUSE + "?gh_src=x#app", 4)])

    def test_the_logo_comes_from_the_page(self):
        self.serve(GREENHOUSE, '<html><link rel="icon" href="/favicon.ico"><img alt="Team" src="/team.jpg">'
                               '<img alt="Acme Health Logo" src="/assets/logo.png"></html>')
        self.assertEqual(reader.read(GREENHOUSE)["data"]["logo"], "https://job-boards.greenhouse.io/assets/logo.png")

    def test_the_first_pay_range_with_figures_is_the_salary(self):
        job = {**fixture_json("offers/greenhouse_job.json"),
               "pay_input_ranges": [{"min_cents": 0, "max_cents": None},
                                    {"min_cents": 250000, "max_cents": 320000, "currency_type": "EUR",
                                     "title": "Monthly pay"}]}
        self.serve(self.api, job)
        self.assertEqual(reader.read(GREENHOUSE)["data"]["salary"],
                         {"min": 2500.0, "max": 3200.0, "currency": "EUR", "period": "MONTH"})
        self.serve(self.api, {**job, "pay_input_ranges": None})
        self.assertNotIn("salary", reader.read(GREENHOUSE)["data"])

    def test_without_the_api_the_title_of_the_page_is_used(self):
        self.serve(self.api, "<html>not json</html>")
        self.serve(GREENHOUSE, "<html><title>Job Application for Staff Nurse at Acme Health</title></html>")
        self.assertEqual(reader.read(GREENHOUSE), {"origin": "page_title", "data": {
            "company": "Acme Health", "title": "Staff Nurse", "source": urls.COMPANY_SITE}})

    def test_an_offer_embedded_in_the_site_of_the_company(self):
        url = "https://careers.acme.example/jobs/nurse?gh_jid=4567890"
        self.serve(url, '<html><head><title>Careers</title><link rel="icon" sizes="64x64" href="/icon-64.png"></head>'
                        '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acmehealth"></script></html>')
        result = reader.read(url)
        self.assertEqual(result, {"origin": "greenhouse", "data": {
            "company": "Acme Health", "title": "Staff Nurse", "location": "Remote", "work_mode": "remote",
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": ""},
            "logo": "https://careers.acme.example/icon-64.png", "source": urls.COMPANY_SITE}})
        self.assertEqual(self.calls, [(url, 4), (self.api, 1)])

    def test_the_board_may_be_named_like_the_site(self):
        url = "https://careers.acme.example/jobs/nurse?gh_jid=4567890"
        self.serve(url, '<html><iframe src="https://boards.greenhouse.io/embed/job_app?for=acmegroup"></iframe></html>')
        self.serve(GREENHOUSE_API.format(board="acme"), {"title": "Night Nurse", "company_name": "Acme"})
        self.assertEqual(reader.read(url)["data"]["title"], "Night Nurse")
        self.assertEqual(self.calls, [(url, 4), (GREENHOUSE_API.format(board="acmegroup"), 1),
                                      (GREENHOUSE_API.format(board="acme"), 1)])

    def test_an_embedded_offer_without_a_number_is_not_looked_up(self):
        self.assertEqual(reader._greenhouse("https://careers.acme.example/jobs?gh_jid=abc", "<html></html>"), {})
        self.assertEqual(reader._greenhouse("https://careers.acme.example/jobs", ""), {})
        self.assertEqual(self.calls, [])


class WorkableTest(ReaderCase):
    def setUp(self):
        super().setUp()
        self.serve(WORKABLE_API, fixture_json("offers/workable_job.json"))
        self.serve(WORKABLE_WIDGET, {"name": "Acme Health"})

    def test_the_public_api(self):
        self.serve(WORKABLE, '<html><head><link rel="apple-touch-icon" sizes="180x180" href="/apple.png">'
                             '<link rel="icon" sizes="64x64" href="https://d1.cloudfront.net/accounts/9/favicon.png">'
                             '</head></html>')
        result = reader.read(WORKABLE)
        self.assertEqual(result, {"origin": "workable", "data": {
            "company": "Acme Health", "title": "Staff Nurse", "location": "Porto, Portugal / Bavaria, Germany",
            "work_mode": "onsite", "salary": {"min": 30000.0, "max": 38000.0, "currency": "EUR", "period": ""},
            # the icon the company set; the "apple" icon of this site is the site's own
            "logo": "https://d1.cloudfront.net/accounts/9/favicon.png", "source": urls.COMPANY_SITE}})
        self.assertEqual(self.calls, [(WORKABLE_API, 1), (WORKABLE_WIDGET, 1), (WORKABLE, 4)])

    def test_without_the_name_of_the_company_the_address_gives_it(self):
        self.serve(WORKABLE_WIDGET, ReadError("http_error", status=500))
        result = reader.read(WORKABLE + "apply?utm=x")
        self.assertEqual((result["origin"], result["data"]["company"]), ("workable", "Acme health"))

    def test_more_than_three_places(self):
        places = [{"city": city, "country": "Portugal"} for city in ("Lisbon", "Porto", "Braga", "Faro")]
        self.serve(WORKABLE_API, {"title": "Nurse", "locations": places, "workplace": "hybrid", "salary": "ask"})
        data = reader.read(WORKABLE)["data"]
        self.assertEqual(data["location"], "Lisbon, Portugal / Porto, Portugal / Braga, Portugal / …")
        self.assertEqual(data["work_mode"], "hybrid")
        self.assertNotIn("salary", data)

    def test_an_error_is_forgiven_if_the_page_names_the_offer(self):
        self.serve(WORKABLE_API, ReadError("rate_limited"))
        self.serve(WORKABLE, "<html><head><title>Staff Nurse - Acme Health</title></head></html>")
        result = reader.read(WORKABLE)
        self.assertEqual(result, {"origin": "page_title", "data": {
            "company": "Acme Health", "title": "Staff Nurse", "source": urls.COMPANY_SITE}})
        self.assertEqual(self.calls, [(WORKABLE_API, 1), (WORKABLE, 4)])

    def test_the_first_error_is_the_one_reported(self):
        self.serve(WORKABLE_API, ReadError("rate_limited"))
        self.assertFails(WORKABLE, "rate_limited")         # and not that the page is gone
        self.serve(WORKABLE_API, "{not json")
        self.assertFails(WORKABLE, "invalid_response")

    def test_another_address_of_the_site(self):
        url = "https://apply.workable.com/acme-health/"
        self.serve(url, "<html><head><title>Acme Health - Current Openings</title></head></html>")
        result = reader.read(url)
        self.assertEqual(result, {"origin": "page_title", "data": {
            "company": "Acme Health", "title": "Current Openings", "source": urls.COMPANY_SITE}})
        self.assertEqual(self.calls, [(url, 4)])


class WorkdayTest(ReaderCase):
    def test_the_public_api(self):
        self.serve(WORKDAY_API, fixture_json("offers/workday_job.json"))
        result = reader.read(WORKDAY + "?source=mail")
        self.assertEqual(result, {"origin": "workday", "data": {
            "company": "Acme Health Lda.", "title": "Staff Nurse", "location": "Lisbon, Portugal / Porto, Portugal",
            "work_mode": "hybrid", "source": urls.COMPANY_SITE}})
        # it turns down many requests at random, so it is asked several times; its page adds nothing
        self.assertEqual(self.calls, [(WORKDAY_API, 6)])

    def location(self, place, country="", *others):
        self.serve(WORKDAY_API, {"hiringOrganization": {"name": "A"}, "jobPostingInfo": {
            "title": "Nurse", "location": place, "country": {"descriptor": country}, "additionalLocations": others}})
        return reader.read(WORKDAY)["data"]["location"]

    def test_places_as_the_site_writes_them(self):
        self.assertEqual(self.location("Portugal-Porto"), "Porto, Portugal")
        self.assertEqual(self.location("Portugal - Porto", "Portugal"), "Porto, Portugal")
        self.assertEqual(self.location("PT-Porto", "Portugal"), "Porto, Portugal")
        self.assertEqual(self.location("PRT-Porto"), "Porto, PRT")
        self.assertEqual(self.location("Lisbon, Portugal"), "Lisbon, Portugal")
        self.assertEqual(self.location("Lisbon", "", "Porto", "Lisbon", "Faro", "Braga"), "Lisbon / Porto / Faro / …")

    def test_a_hyphen_may_be_part_of_the_name_of_a_place(self):
        for place, country in (("Boulogne-Billancourt", "France"), ("Winston-Salem", "United States of America"),
                               ("Baden-Baden", "Germany"), ("Tel-Aviv", "Israel"), ("Remote - Portugal", "Portugal")):
            self.assertEqual(self.location(place, country), place)

    def test_the_country_of_the_posting_is_the_one_of_its_first_place(self):
        self.assertEqual(self.location("PT-Lisbon", "Portugal", "PT-Porto", "Germany-Berlin"),
                         "Lisbon, Portugal / Porto, Portugal / Berlin, Germany")
        self.assertEqual(self.location("Portugal-Lisbon", "Portugal", "DE-Berlin"), "Lisbon, Portugal / Berlin, DE")

    def test_without_the_api_the_page_is_tried(self):
        self.serve(WORKDAY_API, ReadError("rate_limited"))
        self.serve(WORKDAY, "<html><head><title>Staff Nurse</title></head></html>")
        result = reader.read(WORKDAY)
        self.assertEqual(result, {"origin": "page_title", "data": {
            "company": "Acme", "title": "Staff Nurse", "source": urls.COMPANY_SITE}})
        self.assertEqual(self.calls, [(WORKDAY_API, 6), (WORKDAY, 4)])

    def test_the_error_of_the_api_is_reported_when_nothing_else_works(self):
        self.serve(WORKDAY_API, ReadError("rate_limited"))
        self.serve(WORKDAY, "")
        self.assertFails(WORKDAY, "rate_limited")

    def test_another_address_of_the_site(self):
        url = "https://acme.wd3.myworkdayjobs.com/Careers"
        self.serve(url, "<html></html>")
        self.assertEqual(reader.read(url), {"origin": "url", "data": {"company": "Acme", "source": urls.COMPANY_SITE}})


class AnySiteTest(ReaderCase):
    def test_a_posting_embedded_in_the_page(self):
        self.serve(COMPANY, fixture_text("offers/company_page.html"))
        result = reader.read(COMPANY)
        self.assertEqual(result, {"origin": "job_data", "data": {
            "company": "Acme Health", "title": "Staff Nurse", "location": "Lisbon, Portugal / Porto, Portugal",
            "work_mode": "remote", "salary": {"min": 2500.0, "max": 3200.0, "currency": "EUR", "period": "MONTH"},
            "logo": "https://careers.acme.example/img/acme-logo.svg", "source": urls.COMPANY_SITE}})
        self.assertEqual(list(result["data"]),
                         ["company", "title", "location", "work_mode", "salary", "logo", "source"])
        self.assertEqual(self.calls, [(COMPANY, 4)])

    def test_only_the_title_of_the_page(self):
        page = fixture_text("offers/company_page.html")
        start, end = page.index('<script type="application/ld+json">'), page.index("</script>") + len("</script>")
        self.serve(COMPANY, page[:start] + page[end:])
        self.assertEqual(reader.read(COMPANY), {"origin": "page_title", "data": {
            "company": "Acme Health", "title": "Staff Nurse",
            "logo": "https://careers.acme.example/icons/icon-96x96.png",        # the biggest icon of the site
            "source": urls.COMPANY_SITE}})

    def test_what_the_posting_lacks_comes_from_the_title(self):
        self.serve(COMPANY, '<html><head><title>Staff Nurse (hybrid) | Acme Health</title>'
                            '<script type="application/ld+json">{"@type": "JobPosting", "hiringOrganization": '
                            '{"name": "Acme Health Ltd"}, "jobLocation": {"name": "Porto"}}</script></head></html>')
        self.assertEqual(reader.read(COMPANY), {"origin": "job_data", "data": {
            "company": "Acme Health Ltd", "title": "Staff Nurse (hybrid)", "location": "Porto", "work_mode": "hybrid",
            "source": urls.COMPANY_SITE}})

    def test_only_the_address(self):
        self.serve(COMPANY, "<html><body>Nothing to see</body></html>")
        self.assertEqual(reader.read(COMPANY), {"origin": "url", "data": {"company": "Acme",
                                                                         "source": urls.COMPANY_SITE}})

    def test_an_address_without_scheme_or_with_blanks(self):
        self.serve(COMPANY, fixture_text("offers/company_page.html"))
        self.assertEqual(reader.read("  careers.acme.example/jobs/staff-nurse \n")["data"]["title"], "Staff Nurse")
        self.assertEqual(self.calls, [(COMPANY, 4)])

    def test_the_source_is_the_job_site_or_the_company(self):
        page = "<html><head><title>Staff Nurse - Remote</title></head></html>"
        for url, source in (("https://wellfound.com/jobs/123-staff-nurse", "Wellfound"),
                            ("https://uk.indeed.com/viewjob?jk=abc", "Indeed"),
                            ("https://jobs.ashbyhq.com/acme-health/abc", urls.COMPANY_SITE),
                            ("http://acme.example/jobs/1", urls.COMPANY_SITE)):
            self.serve(url, page)
            data = reader.read(url)["data"]
            self.assertEqual((data["source"], data["title"], data["work_mode"]),
                             (source, "Staff Nurse - Remote", "remote"))

    def test_a_job_site_is_not_the_company_nor_part_of_the_title(self):
        for url, site, source in (("https://www.stepstone.de/stellenangebote--1.html", "StepStone", "StepStone"),
                                  ("https://www.glassdoor.de/job-listing/1", "Glassdoor", "Glassdoor"),
                                  ("https://www.reed.co.uk/jobs/staff-nurse/1", "Reed.co.uk", "Reed"),
                                  ("https://www.xing.com/jobs/berlin-1", "XING Jobs", "XING"),
                                  ("https://www.jobs.nhs.uk/candidate/1", "NHS Jobs", "NHS Jobs")):
            self.serve(url, f'<html><head><meta property="og:site_name" content="{site}">'
                            f'<title>Staff Nurse (m/w/d) job in Berlin | Acme | {site}</title>'
                            '<link rel="icon" href="/icon-96x96.png"></head></html>')
            self.assertEqual(reader.read(url), {"origin": "page_title", "data": {
                "title": "Staff Nurse (m/w/d) job in Berlin - Acme", "source": source}}, url)

    def test_the_company_of_an_address_under_an_ending_in_several_parts(self):
        for url, title, found in (
                ("https://jobs.example.ac.uk/1", "Research Assistant - University of Example",
                 ("University of Example", "Research Assistant")),
                ("https://careers.example.edu.au/job/1", "Education Officer | Example University",
                 ("Example University", "Education Officer")),
                ("https://www.oakwood.kent.sch.uk/1", "Teacher of Maths - Oakwood School",
                 ("Oakwood School", "Teacher of Maths")),
                ("https://jobs.example.nhs.uk/1", "Staff Nurse", ("Example", "Staff Nurse"))):
            self.serve(url, f"<html><head><title>{title}</title></head></html>")
            data = reader.read(url)["data"]
            self.assertEqual((data["company"], data["title"]), found, url)

    def test_on_a_hiring_platform_the_company_is_in_the_address_and_the_icon_is_not_its_logo(self):
        url = "https://jobs.ashbyhq.com/acme-health/abc"
        self.serve(url, '<html><head><title>Staff Nurse</title><link rel="icon" href="/favicon.ico"></head></html>')
        self.assertEqual(reader.read(url), {"origin": "page_title", "data": {
            "company": "Acme health", "title": "Staff Nurse", "source": urls.COMPANY_SITE}})

    def test_addresses_that_are_not_read(self):
        self.assertFails("", "invalid_url")
        self.assertFails(None, "invalid_url")
        self.assertFails("https://", "invalid_url")
        self.assertFails("https://intranet.example/jobs/1", "not_public")
        self.assertFails("https://nowhere.invalid/jobs/1", "host_not_found", host="nowhere.invalid")
        self.assertEqual(self.calls, [])

    def test_an_address_of_another_kind_is_refused_without_looking_anything_up(self):
        """ftp://, file://…: with https:// in front, the name of the kind would be looked up as if it were a site."""
        with mock.patch("listlark.http.socket.getaddrinfo", side_effect=AssertionError("nothing is looked up")):
            for url in ("ftp://files.acme.example/jobs.txt", "file:///home/someone/offer.html", "FTP://ACME.EXAMPLE/",
                        "gopher://acme.example/", "ws://acme.example/socket", "view-source://acme.example/",
                        " sftp://a.example "):
                self.assertFails(url, "invalid_url")
        self.assertEqual(self.calls, [])
        # An address without its kind, also one that gives a port, is still read as a web page
        self.serve("https://careers.acme.example:8443/jobs/1", "<html><head><title>Staff Nurse</title></head></html>")
        self.assertEqual(reader.read("careers.acme.example:8443/jobs/1")["data"]["title"], "Staff Nurse")

    def test_a_page_that_is_gone_or_cannot_be_read(self):
        self.assertIsInstance(self.assertFails(COMPANY, "offer_closed"), OfferClosed)
        self.serve(COMPANY, ReadError("blocked", status=403))
        self.assertFails(COMPANY, "blocked", status=403)
        self.serve(COMPANY, ReadError("connection_failed", host="careers.acme.example"))
        self.assertFails(COMPANY, "connection_failed", host="careers.acme.example")

    def test_a_page_without_any_data(self):
        url = "https://www.getmanfred.com/offers/1"         # a job site: its address does not name the company
        self.serve(url, "<html><body>Nothing to see</body></html>")
        self.assertFails(url, "no_offer_data")
        self.serve(url, "")
        self.assertFails(url, "no_offer_data")


class FromMetaTest(ReaderCase):
    URL = "https://careers.acme.example/jobs/1"

    def meta(self, head, url=URL):
        return reader._from_meta(f"<html><head>{head}</head></html>", url)

    def test_no_title_no_data(self):
        self.assertEqual(self.meta(""), {})
        self.assertEqual(self.meta("<title> </title>"), {})

    def test_application_pages(self):
        expected = {"title": "Staff Nurse", "company": "Acme Health"}
        self.assertEqual(self.meta("<title>Job Application for Staff Nurse at Acme Health</title>"), expected)
        self.assertEqual(self.meta("<title>Apply for Staff Nurse at Acme Health</title>"), expected)

    def test_the_name_of_the_site_is_the_company(self):
        head = '<meta property="og:site_name" content="Careers at Acme Health"><title>{}</title>'
        self.assertEqual(self.meta(head.format("Staff Nurse | Acme Health | Lisbon")),
                         {"title": "Staff Nurse - Lisbon", "company": "Acme Health"})
        self.assertEqual(self.meta(head.format("Acme Health · Join us · Staff Nurse")),
                         {"title": "Staff Nurse", "company": "Acme Health"})
        self.assertEqual(self.meta("<title>Pflegefachkraft (m/w/d) | Karriere bei Acme Health</title>"),
                         {"title": "Pflegefachkraft (m/w/d)", "company": "Acme Health"})
        self.assertEqual(self.meta("<title>Stellenangebote | Pflegefachkraft (m/w/d) | Acme Health</title>"),
                         {"title": "Pflegefachkraft (m/w/d)", "company": "Acme Health"})
        for title, company in (("Staff Nurse at Acme Health", "Acme Health"),
                               ("Staff Nurse bei Acme Health GmbH", "Acme Health GmbH")):
            self.assertEqual(self.meta(f"<title>{title}</title>", "https://www.acme-health.example/jobs/1"),
                             {"title": "Staff Nurse", "company": company})
        for title in ("Careers at Acme Health: Staff Nurse", "Karriere bei Acme Health: Staff Nurse | Acme Health"):
            self.assertEqual(self.meta(f"<title>{title}</title>", "https://www.acme-health.example/jobs/1"),
                             {"title": "Staff Nurse", "company": "Acme Health"})
        self.assertEqual(self.meta("<title>Staff Nurse | Look at Me</title>", "https://www.look-at-me.example/jobs/1"),
                         {"title": "Staff Nurse", "company": "Look at Me"})
        self.assertEqual(self.meta("<title>Pflegefachkraft (m/w/d) | Karriere beim Klinikum</title>"),
                         {"title": "Pflegefachkraft (m/w/d)", "company": ""})
        for job in ("Stellenangebot Pflegefachkraft (m/w/d)", "Karriere-Coach (m/w/d)", "Referent Karriere und Beruf",
                    "Job Coach", "Hiring Manager"):
            self.assertEqual(self.meta(f"<title>{job} | Berlin | Acme Health</title>"),
                             {"title": f"{job} - Berlin", "company": "Acme Health"})
        self.assertEqual(self.meta("<title>Pflegefachkraft (m/w/d) | Acme Health GmbH</title>",
                                   "https://jobs.acme-health.example/stelle/12"),
                         {"title": "Pflegefachkraft (m/w/d)", "company": "Acme Health GmbH"})

    def test_the_name_of_a_job_portal_is_not_the_company(self):
        head = '<meta property="og:site_name" content="LinkedIn"><title>Staff Nurse - Night shift</title>'
        self.assertEqual(self.meta(head, "https://www.linkedin.com/jobs/view/1"),
                         {"title": "Staff Nurse - Night shift", "company": ""})

    def test_the_company_named_in_the_address(self):
        self.assertEqual(self.meta("<title>Staff Nurse @ Acme Jobs</title>"),
                         {"title": "Staff Nurse", "company": "Acme"})
        lever = "https://jobs.lever.co/acmehealth/1"
        self.assertEqual(self.meta("<title>AcmeHealth — Staff Nurse</title>", lever),
                         {"title": "Staff Nurse", "company": "AcmeHealth"})
        self.assertEqual(self.meta("<title>Acme Health Careers | Staff Nurse | Porto</title>", lever),
                         {"title": "Staff Nurse - Porto", "company": "Acme Health"})
        # no part of the title is named like the address: all of it is the job title, joined again with hyphens
        self.assertEqual(self.meta("<title>Globex – Staff Nurse</title>", lever),
                         {"title": "Globex - Staff Nurse", "company": ""})

    def test_which_title_is_used(self):
        head = ('<title>Third</title><meta name="twitter:title" content="Second">'
                '<meta content="First &amp; best" property="og:title">')
        self.assertEqual(self.meta(head)["title"], "First & best")
        self.assertEqual(self.meta(head.replace("og:title", "og:other"))["title"], "Second")
        self.assertEqual(self.meta("<title>\n Third \n</title>")["title"], "Third")

    def test_a_title_that_is_all_about_the_site(self):
        self.assertEqual(self.meta("<title>Careers | Join us</title>"), {"title": "Careers", "company": ""})

    def test_the_title_is_found_however_the_tag_is_written(self):
        head = '<TITLE lang="en">Staff\nNurse</Title><title>Second</title>'
        self.assertEqual(self.meta(head)["title"], "Staff Nurse")
        self.assertEqual(self.meta("<title>Never closed"), {})

    def test_a_page_made_to_take_for_ever_takes_no_time(self):
        for page in ("<title" * 100_000, "<title>" + "<" * 400_000, "<title " * 50_000 + ">x</title>"):
            with at_once(self, page[:12]):
                reader._from_meta(page, self.URL)


class ValueTest(ReaderCase):
    def test_texts_are_cleaned(self):
        self.assertEqual(reader._value("title", " <b>Staff</b>  Nurse "), "Staff Nurse")
        self.assertEqual(reader._value("company", None), "")

    def test_salaries_stay_data(self):
        pay = {"min": 1.0, "max": 2.0, "currency": "EUR", "period": ""}
        self.assertIs(reader._value("salary", pay), pay)
        self.assertEqual(reader._value("salary", {"text": " <i>Competitive</i> "}), {"text": "Competitive"})
        for empty in (None, "", {}, {"text": " "}):
            self.assertIsNone(reader._value("salary", empty))
