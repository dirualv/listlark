import json
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from listlark import config, http, salary, timeutil
from listlark.errors import OfferClosed, ReadError
from listlark.offers import links, places, readers
from listlark.schedule import notice

from .support import SAMPLE_LOCATION, DataDirCase, at, fixture_json, fixture_text, freeze_time

UUID = "0a1b2c3d-1111-2222-3333-444455556666"
NEXT_DATA = '<script id="__NEXT_DATA__" type="application/json">'
OFFER_KEYS = ["id", "url", "site", "title", "company", "work_mode", "locations", "salary", "logo_url", "posted_date",
              "posted_at", "location_fit", "location_reason", "is_english", "roles", "role_match", "description"]


def candidate(url, **more):
    found = links.identify(url)
    assert found, url
    return {**found, **more}


def next_page(props):
    return f"<html><body>{NEXT_DATA}{json.dumps({'props': {'pageProps': props}})}</script></body></html>"


class ReadersCase(DataDirCase):
    """Site readers with a made-up location profile and a web that only exists in the test."""

    def setUp(self):
        super().setUp()
        self.configure(search={"location": SAMPLE_LOCATION})
        self.pages, self.calls = {}, []
        for target, stand_in in (("listlark.http.fetch", self._fetch),
                                 ("listlark.http.opener.open", AssertionError("the tests must stay offline"))):
            patcher = mock.patch(target, side_effect=stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        readers._joppy_sitemap.cache_clear()
        self.addCleanup(readers._joppy_sitemap.cache_clear)

    def _fetch(self, url, attempts=1):
        """What `http.fetch` would give: the page set for that address, or its error. Anything else is gone."""
        self.calls.append((url, attempts))
        answer = self.pages.get(url, OfferClosed())
        if isinstance(answer, Exception):
            raise answer
        return answer

    def serve(self, url, answer):
        self.pages[url] = answer if isinstance(answer, (str, Exception)) else json.dumps(answer)

    def no_profile(self):
        self.configure(search={"location": None})


class ResultTest(ReadersCase):
    def test_every_field_has_a_default(self):
        self.assertEqual(readers._result(), {
            "title": "", "company": "", "locations": [], "countries": [], "work_mode": "", "date": "", "posted_at": "",
            "salary": None, "logo": "", "description": ""})

    def test_fields_given_replace_the_defaults(self):
        d = readers._result(title="Nurse", location_fit=("maybe", "joppy_account_only"))
        self.assertEqual(d["title"], "Nurse")
        self.assertEqual(d["location_fit"], ("maybe", "joppy_account_only"))
        self.assertEqual(d["locations"], [])

    def test_every_call_gets_its_own_lists(self):
        readers._result()["locations"].append("Lisbon")
        self.assertEqual(readers._result()["locations"], [])

    def test_there_is_a_reader_for_every_site(self):
        self.assertEqual(sorted(readers.READERS), ["ashby", "greenhouse", "joppy", "lever", "linkedin", "personio",
                                                   "recruitee", "rippling", "wellfound", "workable"])
        self.assertLessEqual(set(links.SITES), set(readers.READERS))

    def test_pace(self):
        self.assertEqual(readers.PARALLEL, {"workable": 2, "wellfound": 2, "joppy": 2})
        self.assertEqual(readers.ATTEMPTS, 3)


class JsonAfterTest(ReadersCase):
    def test_the_value_after_the_mark(self):
        self.assertEqual(readers._json_after('x = 1; data =  \n {"a": [1, 2]}; more', "data ="), {"a": [1, 2]})

    def test_nothing_to_read(self):
        self.assertIsNone(readers._json_after("no mark here", "data ="))
        self.assertIsNone(readers._json_after("data = {broken", "data ="))
        self.assertIsNone(readers._json_after("data =", "data ="))


class AshbyTest(ReadersCase):
    def setUp(self):
        super().setUp()
        self.c = candidate(f"https://jobs.ashbyhq.com/acme-health/{UUID}/application")
        self.page = fixture_text("offers/ashby_page.html")

    def test_posting_and_page_data(self):
        self.serve(self.c["url"], self.page)
        self.assertEqual(readers.READERS["ashby"](self.c), {
            "title": "Staff Nurse (Night shift)", "company": "Acme Health",
            "locations": ["Remote - Portugal", "Lisbon"], "countries": ["Portugal", "Germany"], "work_mode": "remote",
            "date": "2026-12-12", "posted_at": "",
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": "YEAR"},
            "logo": "https://cdn.example.com/acme/logo.png",
            "description": "We are looking for a nurse who can work with our team. Night shifts & weekends"})
        self.assertEqual(self.calls, [(f"https://jobs.ashbyhq.com/acme-health/{UUID}", 3)])

    def test_only_the_posting(self):
        self.serve(self.c["url"], self.page.split("<script>window.__appData")[0])
        d = readers.READERS["ashby"](self.c)
        self.assertEqual(d["title"], "Staff Nurse")
        self.assertEqual(d["locations"], ["Porto, Portugal"])       # the country by its name, not by its code
        self.assertEqual(d["work_mode"], "remote")

    def test_only_the_page_data(self):
        data = {"organization": {"name": "Acme Health"},
                "posting": {"title": "Staff Nurse", "locationName": "Berlin", "workplaceType": "OnSite"}}
        self.serve(self.c["url"], f"<html><script>window.__appData = {json.dumps(data)};</script></html>")
        d = readers.READERS["ashby"](self.c)
        self.assertEqual((d["title"], d["company"], d["locations"], d["work_mode"]),
                         ("Staff Nurse", "Acme Health", ["Berlin"], "onsite"))
        self.assertEqual((d["date"], d["salary"], d["description"]), ("", None, ""))

    def test_an_unknown_workplace_type_keeps_what_the_posting_says(self):
        self.serve(self.c["url"], self.page.replace('"workplaceType": "Remote"', '"workplaceType": null'))
        self.assertEqual(readers.READERS["ashby"](self.c)["work_mode"], "remote")
        self.serve(self.c["url"], self.page.replace('"workplaceType": "Remote"', '"workplaceType": "Hybrid"'))
        self.assertEqual(readers.READERS["ashby"](self.c)["work_mode"], "hybrid")

    def test_a_page_without_the_offer_means_it_is_closed(self):
        self.serve(self.c["url"], "<html><head><title>Jobs at Acme Health</title></head></html>")
        with self.assertRaises(OfferClosed):
            readers.READERS["ashby"](self.c)

    def test_countries_only_count_when_it_is_remote(self):
        self.serve(self.c["url"], self.page.split("<script>window.__appData")[0].replace("TELECOMMUTE", "ONSITE"))
        d = readers.READERS["ashby"](self.c)
        self.assertEqual((d["work_mode"], d["countries"]), ("", []))


class GreenhouseTest(ReadersCase):
    API = "https://boards-api.greenhouse.io/v1/boards/acmehealth/jobs/4567890?pay_transparency=true"

    def setUp(self):
        super().setUp()
        self.c = candidate("https://job-boards.eu.greenhouse.io/acmehealth/jobs/4567890?gh_src=x")
        self.job = fixture_json("offers/greenhouse_job.json")

    def test_the_public_api(self):
        self.serve(self.API, self.job)
        self.assertEqual(readers.READERS["greenhouse"](self.c), {
            "title": "Staff Nurse", "company": "Acme Health",
            # the place is a bare "Remote": the offices that name a place say more
            "locations": ["Remote - Portugal"], "countries": [], "work_mode": "",
            "date": "2026-12-13T10:15:00-05:00", "posted_at": "",
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": ""},
            "logo": "", "description": "We are a team of nurses & doctors."})
        self.assertEqual(self.calls, [(self.API, 3)])       # also for the European boards: there is one API

    def test_several_places_in_one_text(self):
        self.serve(self.API, {**self.job, "location": {"name": "Lisbon; Berlin | Remote"}})
        self.assertEqual(readers.READERS["greenhouse"](self.c)["locations"], ["Lisbon", "Berlin", "Remote"])

    def test_a_bare_remote_stays_when_the_offices_say_nothing(self):
        self.serve(self.API, {**self.job, "offices": [{"name": "Remote"}]})
        self.assertEqual(readers.READERS["greenhouse"](self.c)["locations"], ["Remote"])
        self.serve(self.API, {**self.job, "offices": None, "location": "Remote"})
        self.assertEqual(readers.READERS["greenhouse"](self.c)["locations"], ["Remote"])

    def test_only_the_title_of_the_pay_range_says_by_what_it_is_paid(self):
        def pay(title, low=3850, high=5200):
            ranges = [{"min_cents": low, "max_cents": high, "currency_type": "USD", "title": title}]
            self.serve(self.API, {**self.job, "pay_input_ranges": ranges})
            return readers.READERS["greenhouse"](self.c)["salary"]

        hourly = {"min": 38.5, "max": 52.0, "currency": "USD", "period": "HOUR"}
        for title in ("Hourly pay range", "Pay per hour (USD)"):
            self.assertEqual(pay(title), hourly, title)
        for title in ("Pay range", "Night/Day shift pay range", "Pay range (40 hours per week)", None):
            self.assertEqual(pay(title), {"text": "38.5–52 USD"}, title)
        self.assertEqual(pay("Annual salary", 9000000, 12000000)["period"], "YEAR")
        self.assertEqual(pay("Zone A", 9000000, 12000000)["period"], "")

    def test_without_pay_ranges_there_is_no_salary(self):
        for ranges in (None, [], [{"min_cents": 0, "max_cents": None}]):
            self.serve(self.API, {**self.job, "pay_input_ranges": ranges})
            self.assertIsNone(readers.READERS["greenhouse"](self.c)["salary"], ranges)

    def test_missing_fields(self):
        self.serve(self.API, {})
        d = readers.READERS["greenhouse"](self.c)
        self.assertEqual((d["title"], d["company"], d["locations"], d["date"], d["description"]),
                         (None, None, [], "", ""))

    def test_errors_are_passed_on(self):
        self.serve(self.API, "<html>not json</html>")
        with self.assertRaises(ReadError) as raised:
            readers.READERS["greenhouse"](self.c)
        self.assertEqual(raised.exception.code, "invalid_response")
        self.pages.clear()
        with self.assertRaises(OfferClosed):
            readers.READERS["greenhouse"](self.c)


class LeverTest(ReadersCase):
    def setUp(self):
        super().setUp()
        self.posting = fixture_json("offers/lever_posting.json")

    def test_the_public_api(self):
        c = candidate(f"https://jobs.eu.lever.co/acmehealth/{UUID}/apply", listed_title="Acme Health - Staff Nurse")
        api = f"https://api.eu.lever.co/v0/postings/acmehealth/{UUID}"
        self.serve(api, self.posting)
        self.assertEqual(readers.READERS["lever"](c), {
            "title": "Staff Nurse", "company": "Acme Health", "locations": ["Lisbon", "Berlin"],
            "countries": ["Portugal"], "work_mode": "hybrid", "date": "2026-12-13T08:00:00+00:00", "posted_at": "",
            "salary": {"min": 2500.0, "max": 3200.0, "currency": "EUR", "period": "MONTH"}, "logo": "",
            "description": "You will work with our team. We meet 3 days a week in the office."})
        self.assertEqual(self.calls, [(api, 3)])

    def read(self, changes=None, **more):
        c = candidate(f"https://jobs.lever.co/acme-health/{UUID}", **more)
        self.serve(f"https://api.lever.co/v0/postings/acme-health/{UUID}", {**self.posting, **(changes or {})})
        return readers.READERS["lever"](c)

    def test_the_company_comes_from_the_listed_title_only_if_it_is_about_this_job(self):
        self.assertEqual(self.read(listed_title="Acme Health - Staff Nurse")["company"], "Acme Health")
        self.assertEqual(self.read(listed_title="Acme Health - Night Porter")["company"], "Acme health")
        self.assertEqual(self.read(listed_title="Staff Nurse")["company"], "Acme health")
        self.assertEqual(self.read()["company"], "Acme health")

    def test_the_country(self):
        d = self.read({"categories": {"location": "Remote"}})
        self.assertEqual((d["locations"], d["countries"]), (["Remote"], ["Portugal"]))
        self.assertEqual(self.read({"country": "DE"})["countries"], ["Germany"])
        self.assertEqual(self.read({"country": None})["countries"], [])
        self.assertEqual(self.read({"categories": None})["locations"], [None])

    def test_missing_fields(self):
        d = self.read({"createdAt": None, "salaryRange": None, "workplaceType": "unspecified",
                       "descriptionPlain": None, "additionalPlain": None})
        self.assertEqual((d["date"], d["salary"], d["work_mode"], d["description"]), ("", None, "", ""))

    def test_by_what_it_is_paid(self):
        def pay(low, high, interval):
            pay_range = {"min": low, "max": high, "currency": "eur", "interval": interval}
            return self.read({"salaryRange": pay_range})["salary"]

        for low, high, interval, period in ((41000, 57000, "per-year-salary", "YEAR"),
                                            (1500, 1800, "per-week-salary", "WEEK"), (450, 500, "per-day-wage", "DAY"),
                                            (20.5, 25, "per-hour-wage", "HOUR"), (41000, 57000, None, "")):
            self.assertEqual(pay(low, high, interval),
                             {"min": float(low), "max": float(high), "currency": "EUR", "period": period}, interval)
        self.assertEqual(pay(2500, 3000, "semi-month-salary"), {"text": "2500–3000 EUR, semi-month-salary"})


class WorkableTest(ReadersCase):
    API = "https://apply.workable.com/api/v2/accounts/acme-health/jobs/A1B2C3D4E5"

    def setUp(self):
        super().setUp()
        self.job = fixture_json("offers/workable_job.json")

    def read(self, changes=None, **more):
        c = candidate("https://apply.workable.com/acme-health/j/A1B2C3D4E5/apply", **more)
        self.serve(self.API, {**self.job, **(changes or {})})
        return readers.READERS["workable"](c)

    def test_the_public_api(self):
        self.assertEqual(self.read(listed_title="Staff Nurse - Acme Health - Application"), {
            "title": "Staff Nurse", "company": "Acme Health", "locations": ["Porto, Portugal", "Bavaria, Germany"],
            "countries": [], "work_mode": "onsite", "date": "2026-12-13T00:00:00.000Z", "posted_at": "",
            "salary": {"min": 30000.0, "max": 38000.0, "currency": "EUR", "period": ""}, "logo": "",
            "description": "About the role A nursing degree Health insurance"})
        self.assertEqual(self.calls, [(self.API, 3)])

    def test_the_company_comes_from_the_listed_title(self):
        self.assertEqual(self.read(listed_title="Staff Nurse - Acme Health")["company"], "Acme Health")
        self.assertEqual(self.read(listed_title="STAFF NURSE - Acme Health | Workable")["company"],
                         "Acme Health | Workable")
        self.assertEqual(self.read(listed_title="Staff Nurse - Acme Health - Workable")["company"], "Acme Health")

    def test_or_from_the_address_when_the_listed_title_does_not_say_it(self):
        for listed in ("Staff Nurse - Acme He...", "Staff Nurse - Acme He…", "Night Porter - Acme Health",
                       "Staff Nurse", ""):
            self.assertEqual(self.read(listed_title=listed)["company"], "Acme health", listed)
        self.assertEqual(self.read()["company"], "Acme health")

    def test_an_offer_that_is_not_published_is_closed(self):
        for state in ("closed", "archived", "draft"):
            with self.assertRaises(OfferClosed):
                self.read({"state": state})
        self.assertEqual(self.read({"state": None})["title"], "Staff Nurse")

    def test_one_place_only(self):
        d = self.read({"locations": None, "location": {"city": None, "region": "Norte", "country": "Portugal"}})
        self.assertEqual(d["locations"], ["Norte, Portugal"])
        self.assertEqual(self.read({"locations": None, "location": None})["locations"], [])

    def test_work_modes_and_salaries_that_say_nothing(self):
        d = self.read({"workplace": "remote", "salary": "competitive"})
        self.assertEqual((d["work_mode"], d["salary"]), ("remote", None))
        d = self.read({"workplace": None, "salary": {}})
        self.assertEqual((d["work_mode"], d["salary"]), ("", None))


class RipplingTest(ReadersCase):
    def setUp(self):
        super().setUp()
        self.c = candidate(f"https://ats.rippling.com/en-US/acme-health/jobs/{UUID}")

    def test_the_data_embedded_in_the_page(self):
        self.serve(self.c["url"], fixture_text("offers/rippling_page.html"))
        self.assertEqual(readers.READERS["rippling"](self.c), {
            "title": "Staff Nurse", "company": "Acme Health", "locations": ["Remote (Portugal)", "Lisbon, Portugal"],
            "countries": [], "work_mode": "", "date": "2026-12-13T09:00:00.000Z", "posted_at": "", "salary": None,
            "logo": "", "description": "About Acme You will care for patients."})
        self.assertEqual(self.calls, [(f"https://ats.rippling.com/acme-health/jobs/{UUID}", 3)])

    def test_a_description_in_one_piece(self):
        self.serve(self.c["url"], next_page({"apiData": {"jobPost": {"name": "Nurse", "description": "<p>Care</p>"}}}))
        d = readers.READERS["rippling"](self.c)
        self.assertEqual((d["title"], d["locations"], d["description"]), ("Nurse", [], "Care"))

    def test_a_page_without_the_offer_means_it_is_closed(self):
        for page in (next_page({"apiData": {"jobPost": None}}), next_page({}), "<html>Jobs at Acme Health</html>"):
            self.serve(self.c["url"], page)
            with self.assertRaises(OfferClosed):
                readers.READERS["rippling"](self.c)


class PersonioTest(ReadersCase):
    def setUp(self):
        super().setUp()
        self.c = candidate("https://acme-health.jobs.personio.de/job/1234567?language=en")
        self.page = fixture_text("offers/personio_page.html")

    def page_with(self, job, head="<title>Staff Nurse | Acme Health</title>"):
        embedded = json.dumps(json.dumps({"job": job}, separators=(",", ":"), ensure_ascii=False), ensure_ascii=False)
        return f"<html><head>{head}</head><body><script>self.__next_f.push([1,{embedded}])</script></body></html>"

    def test_the_data_embedded_in_the_page(self):
        self.serve(self.c["url"], self.page)
        self.assertEqual(readers.READERS["personio"](self.c), {
            "title": "Staff Nurse", "company": "Acme Health",
            # the home country is not repeated after an office that already names a place in it
            "locations": ["Porto Office", "Headquarters, Berlin, Germany"], "countries": [], "work_mode": "",
            "date": "2026-12-13T08:30:00+00:00", "posted_at": "",
            "salary": {"min": 2500.0, "max": 3200.0, "currency": "EUR", "period": "MONTH"}, "logo": "",
            "description": "Staff Nurse | Acme Health Staff Nurse You will work with our team in the clinic."})
        self.assertEqual(self.calls, [("https://acme-health.jobs.personio.de/job/1234567", 3)])

    def test_without_a_profile_no_country_is_left_out(self):
        self.no_profile()
        self.serve(self.c["url"], self.page)
        self.assertEqual(readers.READERS["personio"](self.c)["locations"],
                         ["Porto Office, Portugal", "Headquarters, Berlin, Germany"])

    def test_the_home_country_is_added_when_the_office_does_not_say_it(self):
        self.serve(self.c["url"], self.page_with({"offices": [
            {"name": "Clinic", "city": "", "country": "PT"}, {"name": None, "city": "Faro", "country": "PT"},
            {"name": "Munich", "city": "München", "country": "DE"}, {"name": "Berlin hub", "city": "Berlin"}]}))
        self.assertEqual(readers.READERS["personio"](self.c)["locations"],
                         ["Clinic, Portugal", "Faro", "Munich, München, Germany", "Berlin hub"])

    def test_the_posting_is_used_for_what_the_page_data_lacks(self):
        posting = {"@type": "JobPosting", "title": "Nurse", "datePosted": "2026-12-10",
                   "hiringOrganization": {"name": "Acme Health GmbH"},
                   "jobLocation": {"address": {"addressLocality": "Porto", "addressCountry": "PT"}},
                   "baseSalary": {"currency": "EUR", "value": {"minValue": 30000, "maxValue": 38000}}}
        self.serve(self.c["url"], '<html><head><title>Staff Nurse (m/f/d) | Jobs</title>'
                                  f'<script type="application/ld+json">{json.dumps(posting)}</script></head></html>')
        d = readers.READERS["personio"](self.c)
        self.assertEqual((d["title"], d["company"], d["locations"], d["date"]),
                         ("Staff Nurse (m/f/d)", "Acme Health GmbH", ["Porto, Portugal"], "2026-12-10"))
        self.assertEqual(d["salary"], salary.make(30000, 38000, "EUR"))

    def test_the_company_comes_from_the_address_when_nothing_says_it(self):
        self.serve(self.c["url"], self.page_with({"offices": [{"name": "Lisbon"}]}, head=""))
        d = readers.READERS["personio"](self.c)
        self.assertEqual((d["title"], d["company"], d["locations"], d["date"], d["salary"]),
                         ("", "Acme health", ["Lisbon"], "", None))

    def test_a_page_without_the_offer_means_it_is_closed(self):
        self.serve(self.c["url"], "<html><head><title>Jobs | Acme Health</title></head></html>")
        with self.assertRaises(OfferClosed):
            readers.READERS["personio"](self.c)


class WellfoundTest(ReadersCase):
    ALERT = {"title": "Staff Nurse", "company": "Acme Health", "locations": ["Lisbon", "Remote"], "work_mode": "",
             "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": ""}}

    def setUp(self):
        super().setUp()
        self.c = candidate("https://wellfound.com/company/acme-health/jobs/1234567-staff-nurse")
        self.page = fixture_text("offers/wellfound_page.html")

    def test_the_posting_in_the_page(self):
        self.serve(self.c["url"], self.page)
        self.assertEqual(readers.READERS["wellfound"](self.c), {
            "title": "Staff Nurse", "company": "Acme Health",
            "locations": ["Europe"],        # where it hires remotely, not where the company is
            "countries": [], "work_mode": "remote", "date": "2026-12-13", "posted_at": "", "salary": None,
            "logo": "https://cdn.example.com/acme/wf.png",
            "description": "Join a small team that looks after patients at home."})
        self.assertEqual(self.calls, [("https://wellfound.com/jobs/1234567-staff-nurse", 3)])

    def test_the_remote_place_only_counts_for_remote_offers(self):
        self.serve(self.c["url"], self.page.replace("TELECOMMUTE", "ONSITE"))
        d = readers.READERS["wellfound"](self.c)
        self.assertEqual((d["locations"], d["work_mode"]), (["Berlin, Germany"], ""))

    def test_a_page_that_hides_the_offer_cannot_be_read(self):
        self.serve(self.c["url"], "<html><body>Please verify you are a human</body></html>")
        with self.assertRaises(ReadError) as raised:
            readers.READERS["wellfound"](self.c)
        self.assertEqual(raised.exception.code, "wellfound_blocked")
        self.assertNotIsInstance(raised.exception, OfferClosed)

    def test_the_mail_alert_is_used_when_the_page_cannot_be_read(self):
        c = {**self.c, "alert": dict(self.ALERT)}
        for answer in ("<html><body>Please verify you are a human</body></html>", ReadError("blocked", status=403),
                       ReadError("rate_limited")):
            self.serve(c["url"], answer)
            self.assertEqual(readers.READERS["wellfound"](c), {
                "title": "Staff Nurse", "company": "Acme Health", "locations": ["Lisbon", "Remote"], "countries": [],
                "work_mode": "", "date": "", "posted_at": "", "salary": self.ALERT["salary"], "logo": "",
                "description": ""})

    def test_the_page_wins_over_the_mail_alert(self):
        self.serve(self.c["url"], self.page)
        d = readers.READERS["wellfound"]({**self.c, "alert": dict(self.ALERT)})
        self.assertEqual((d["locations"], d["date"]), (["Europe"], "2026-12-13"))

    def test_a_closed_offer_is_closed_even_with_a_mail_alert(self):
        for c in (self.c, {**self.c, "alert": dict(self.ALERT)}):
            with self.assertRaises(OfferClosed):
                readers.READERS["wellfound"](c)

    def test_other_errors_are_passed_on_without_a_mail_alert(self):
        self.serve(self.c["url"], ReadError("blocked", status=403))
        with self.assertRaises(ReadError) as raised:
            readers.READERS["wellfound"](self.c)
        self.assertEqual(raised.exception.code, "blocked")


class RecruiteeTest(ReadersCase):
    API = "https://acmehealth.recruitee.com/api/offers/staff-nurse"
    C = {"id": "recruitee:acmehealth-staff-nurse", "site": "recruitee", "company": "acmehealth", "ref": "staff-nurse",
         "url": "https://acmehealth.recruitee.com/o/staff-nurse", "listed_title": "Staff Nurse"}

    def setUp(self):
        super().setUp()
        self.offer = fixture_json("offers/recruitee_offer.json")["offer"]

    def read(self, **changes):
        self.serve(self.API, {"offer": {**self.offer, **changes}})
        return readers.READERS["recruitee"](dict(self.C))

    def test_the_public_api(self):
        self.assertEqual(self.read(), {
            "title": "Staff Nurse", "company": "Acme Health", "locations": ["Porto, Portugal", "Remote"],
            "countries": [], "work_mode": "remote", "date": "2026-12-14 09:30:00 UTC", "posted_at": "",
            "salary": {"min": 30000.0, "max": 38000.0, "currency": "EUR", "period": "YEAR"}, "logo": "",
            "description": "About the role A nursing degree"})
        self.assertEqual(self.calls, [(self.API, 3)])

    def test_work_modes(self):
        self.assertEqual(self.read(hybrid=True, remote=True, on_site=True)["work_mode"], "hybrid")
        self.assertEqual(self.read(hybrid=False, remote=False, on_site=True)["work_mode"], "onsite")
        self.assertEqual(self.read(hybrid=None, remote=None, on_site=None)["work_mode"], "")

    def test_the_single_place_is_used_when_there_is_no_list(self):
        self.assertEqual(self.read(locations=[])["locations"], ["Porto, Portugal"])
        self.assertEqual(self.read(locations=None, location=None)["locations"], [None])

    def test_an_offer_that_is_not_published_is_closed(self):
        with self.assertRaises(OfferClosed):
            self.read(status="archived")
        self.assertEqual(self.read(status=None)["title"], "Staff Nurse")

    def test_a_salary_that_is_not_data(self):
        self.assertIsNone(self.read(salary="see below")["salary"])
        self.assertIsNone(self.read(salary=None)["salary"])


class LinkedInTest(ReadersCase):
    LOGO = "https://media.licdn.com/dms/image/x/company-logo_100_100/0/1"
    PUBLIC = {"title": "Staff Nurse (Nights)", "company": "Acme Health Group", "place": "Lisbon, Portugal",
              "date": "2026-12-13", "posted_at": "2026-12-13T07:00:00+00:00", "salary_text": "€41,000 - €57,000",
              "description": "This is a fully remote position for a nurse.", "role": "Nurse",
              "seen_at": "2026-12-14T11:00:00+01:00"}

    def setUp(self):
        super().setUp()
        self.c = candidate("https://www.linkedin.com/comm/jobs/view/4000000001?trk=x", listed_title="Staff Nurse")
        self.alert = {"company": "Acme Health", "place": "Porto, Portugal (Hybrid)", "date": "2026-12-14",
                      "posted_at": "2026-12-14T09:00:00+01:00", "salary": salary.make(2500, 3200, "EUR", "MONTH"),
                      "logo": self.LOGO}

    def tearDown(self):
        self.assertEqual(self.calls, [])        # LinkedIn itself is never asked for anything
        super().tearDown()

    def test_from_a_mail_alert(self):
        self.assertEqual(readers.READERS["linkedin"]({**self.c, **self.alert}), {
            "title": "Staff Nurse", "company": "Acme Health", "locations": ["Porto, Portugal"], "countries": [],
            "work_mode": "hybrid", "date": "2026-12-14", "posted_at": "2026-12-14T09:00:00+01:00",
            "salary": {"min": 2500.0, "max": 3200.0, "currency": "EUR", "period": "MONTH"}, "logo": self.LOGO,
            "description": ""})

    def test_a_mail_alert_without_the_exact_moment(self):
        del self.alert["posted_at"]
        d = readers.READERS["linkedin"]({**self.c, **self.alert, "place": "Berlin", "salary": None})
        self.assertEqual((d["locations"], d["work_mode"], d["posted_at"], d["salary"]), (["Berlin"], "", "", None))

    def test_an_alert_in_the_language_of_the_member(self):
        for place, mode in (("Porto, Portugal (À distance)", "remote"), ("Porto, Portugal (Op afstand)", "remote"),
                            ("Porto, Portugal (Hybrydowo)", "hybrid"), ("Porto, Portugal (Vor Ort)", "onsite")):
            d = readers.READERS["linkedin"]({**self.c, **self.alert, "place": place})
            self.assertEqual((d["locations"], d["work_mode"]), (["Porto, Portugal"], mode))

    def test_from_the_public_search(self):
        self.assertEqual(readers.READERS["linkedin"]({**self.c, "public": dict(self.PUBLIC)}), {
            "title": "Staff Nurse (Nights)", "company": "Acme Health Group", "locations": ["Lisbon, Portugal"],
            "countries": [],
            "work_mode": "remote",      # the search does not say it: it is taken from the description
            "date": "2026-12-13", "posted_at": "2026-12-13T07:00:00+00:00",
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": ""}, "logo": "",
            "description": "This is a fully remote position for a nurse."})

    def test_the_public_search_with_its_own_logo_and_no_salary(self):
        public = {**self.PUBLIC, "salary_text": "", "logo": self.LOGO, "description": "Caring for patients."}
        del public["posted_at"]
        d = readers.READERS["linkedin"]({**self.c, "public": public})
        self.assertEqual((d["salary"], d["logo"], d["work_mode"], d["posted_at"]), (None, self.LOGO, "", ""))

    def test_from_both(self):
        public = {**self.PUBLIC, "logo": "https://media.licdn.com/dms/image/y/company-logo_200_200/0/2"}
        d = readers.READERS["linkedin"]({**self.c, **self.alert, "public": public})
        self.assertEqual(d, {
            "title": "Staff Nurse (Nights)", "company": "Acme Health Group", "locations": ["Lisbon, Portugal"],
            "countries": [], "work_mode": "hybrid",                 # from the mail
            "date": "2026-12-13", "posted_at": "2026-12-13T07:00:00+00:00",                     # from the search
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": ""},        # from the search
            "logo": self.LOGO,                                      # from the mail
            "description": "This is a fully remote position for a nurse."})

    def test_from_both_the_mail_fills_in_the_salary(self):
        d = readers.READERS["linkedin"]({**self.c, **self.alert, "public": {**self.PUBLIC, "salary_text": ""}})
        self.assertEqual(d["salary"], self.alert["salary"])


class JoppyTest(ReadersCase):
    SITEMAP = "https://www.joppy.me/sitemap.directory.xml"
    PUBLIC = f"https://www.joppy.me/companies/acme-health/{UUID}"

    def setUp(self):
        super().setUp()
        freeze_time(self, at(2026, 12, 14, 12))
        self.serve(self.SITEMAP, fixture_text("offers/joppy_sitemap.xml"))
        self.serve(self.PUBLIC, fixture_text("offers/joppy_page.html"))

    def test_the_public_page_and_the_date_of_the_site_map(self):
        c = candidate(f"https://www.joppy.me/en/companies/acme-health/{UUID}", listed_title="Staff Nurse")
        self.assertEqual(readers.READERS["joppy"](c), {
            "title": "Staff Nurse", "company": "Acme Health", "locations": ["Portugal", "Lisbon"], "countries": [],
            "work_mode": "remote", "date": "2026-12-13", "posted_at": "",
            "salary": {"min": 30000.0, "max": 38000.0, "currency": "EUR", "period": ""},
            "logo": "https://cdn.example.com/acme/joppy.png",
            "description": "You will care for patients. Skills: Triage, Paediatrics"})
        self.assertEqual(self.calls, [(self.SITEMAP, 3), (self.PUBLIC, 3)])

    def test_a_link_to_the_app_is_read_on_its_public_page(self):
        c = candidate(f"https://app.joppy.me/jobs/{UUID}", listed_title="See offer")
        d = readers.READERS["joppy"](c)
        self.assertEqual((d["title"], d["date"]), ("Staff Nurse", "2026-12-13"))
        self.assertEqual(self.calls, [(self.SITEMAP, 3), (self.PUBLIC, 3)])

    def test_a_link_to_the_app_without_a_public_page(self):
        other = "9f8e7d6c-0000-1111-2222-333344445555"
        c = candidate(f"https://app.joppy.me/explorer/offers/abc/{other}", listed_title="See offer")
        self.assertEqual(readers.READERS["joppy"](c),
                         readers._result(title="See offer", location_fit=("maybe", "joppy_account_only")))
        del c["listed_title"]
        self.assertEqual(readers.READERS["joppy"](c)["title"], "")
        self.assertEqual({url for url, _ in self.calls}, {self.SITEMAP})

    def test_without_the_site_map_the_public_link_is_read_as_it_is(self):
        self.serve(self.SITEMAP, ReadError("http_error", status=500))
        c = candidate(self.PUBLIC)
        self.serve(c["url"], fixture_text("offers/joppy_page.html"))
        d = readers.READERS["joppy"](c)
        self.assertEqual((d["title"], d["date"]), ("Staff Nurse", ""))
        self.assertEqual(self.calls, [(self.SITEMAP, 3), (c["url"], 3)])

    def test_the_site_map_is_downloaded_once_an_hour(self):
        c = candidate(f"https://app.joppy.me/jobs/{UUID}")
        readers.READERS["joppy"](c)
        readers.READERS["joppy"](c)
        self.assertEqual([url for url, _ in self.calls].count(self.SITEMAP), 1)
        with mock.patch("listlark.timeutil.now", return_value=at(2026, 12, 14, 13)):
            readers.READERS["joppy"](c)
        self.assertEqual([url for url, _ in self.calls].count(self.SITEMAP), 2)

    def test_a_site_map_that_failed_is_asked_for_again(self):
        self.serve(self.SITEMAP, ReadError("rate_limited"))
        c = candidate(f"https://app.joppy.me/jobs/{UUID}")
        self.assertIn("location_fit", readers.READERS["joppy"](c))
        self.serve(self.SITEMAP, fixture_text("offers/joppy_sitemap.xml"))
        self.assertEqual(readers.READERS["joppy"](c)["title"], "Staff Nurse")

    def test_a_page_without_the_offer_means_it_is_closed(self):
        for page in (next_page({"job": None, "company": {"name": "Acme Health"}}), "<html>nothing</html>"):
            self.serve(self.PUBLIC, page)
            with self.assertRaises(OfferClosed):
                readers.READERS["joppy"](candidate(self.PUBLIC))

    def test_places_and_work_modes(self):
        def read(place):
            self.serve(self.PUBLIC, next_page({"job": {"title": "Nurse", "place": place}, "company": None}))
            d = readers.READERS["joppy"](candidate(self.PUBLIC))
            return d["locations"], d["work_mode"]

        self.assertEqual(read({"located": "Portugal", "isHybrid": True, "cities": ["Porto"]}), (["Porto"], "hybrid"))
        self.assertEqual(read({"located": "Portugal", "isOffice": True, "cities": None}), ([], "onsite"))
        self.assertEqual(read({"located": None, "isRemote": True}), ([None], "remote"))
        self.assertEqual(read(None), ([], ""))

    def test_missing_fields(self):
        self.serve(self.PUBLIC, next_page({"job": {"title": "Nurse"}}))
        d = readers.READERS["joppy"](candidate(self.PUBLIC))
        self.assertEqual((d["company"], d["logo"], d["salary"], d["description"]), ("", "", None, "Skills:"))


class CountryOfTheSiteTest(ReadersCase):
    """A site that gives the country apart from the city says which one it is, also when its letters are those of a
    state somewhere else ("DE" is Delaware, "CA" is California) and when the city is one that nobody has heard of."""

    HOMES = (("DE", "Bielefeld", "Germany"), ("NL", "Almere", "Netherlands"), ("IN", "Indore", "India"),
             ("CA", "Kelowna", "Canada"), ("ES", "Gijón", "Spain"), ("US", "Tampa", "United States"))

    def live_in(self, country):
        chosen = {"country": country, "remote_home": True, "remote_region": False, "remote_world": False, "cities": []}
        config.update({"search": {"location": places.build_profile(chosen)}}, replace=["search.location"])

    def complete(self, url, answer, api=None):
        c = candidate(url)
        self.serve(api or c["url"], answer)
        o = readers.complete(c)
        return o["location_fit"], o["location_reason"], o["locations"]

    def posting(self, **address):
        node = {"@type": "JobPosting", "title": "Staff Nurse", "datePosted": "2026-12-13",
                "jobLocationType": "TELECOMMUTE", "jobLocation": {"address": address}}
        return f'<html><script type="application/ld+json">{json.dumps(node)}</script></html>'

    def test_the_posting_in_a_page(self):
        url = "https://wellfound.com/jobs/1234567-staff-nurse"
        for country, city, name in self.HOMES:
            page = self.posting(addressLocality=city, addressCountry=country)
            self.live_in(country)
            self.assertEqual(self.complete(url, page), ("yes", "", [f"{city}, {name}"]))
            self.assertEqual(self.complete(url, self.posting(addressCountry={"name": country})), ("yes", "", [name]))
            for other in {"US", "GB", "CA", "DE"} - {country}:
                self.live_in(other)
                self.assertEqual(self.complete(url, page), ("no", "remote_not_from_home", [f"{city}, {name}"]), other)

    def test_lever(self):
        url, api = (f"https://{host}.lever.co/{folder}acme-health/{UUID}"
                    for host, folder in (("jobs", ""), ("api", "v0/postings/")))
        posting = {**fixture_json("offers/lever_posting.json"), "workplaceType": "remote"}
        for country, city, name in self.HOMES:
            self.live_in(country)
            posting.update(country=country, categories={"location": city})
            self.assertEqual(self.complete(url, posting, api), ("yes", "", [city]))
            self.assertEqual(self.complete(url, {**posting, "workplaceType": "onsite"}, api),
                             ("no", "not_in_target_cities", [city]))
            self.assertEqual(self.complete(url, {**posting, "categories": {"location": "Remote"}}, api),
                             ("yes", "", [name]))
            self.live_in("GB")
            self.assertEqual(self.complete(url, posting, api), ("no", "remote_not_from_home", [city]))

    def test_ashby_gives_its_places_the_names_of_the_company(self):
        url = f"https://jobs.ashbyhq.com/acme-health/{UUID}"
        for country, city, _ in self.HOMES:
            page = self.posting(addressLocality=city, addressCountry=country)
            data = {"posting": {"title": "Staff Nurse", "locationName": city, "workplaceType": "Remote"}}
            page = page.replace("</html>", f"<script>window.__appData = {json.dumps(data)};</script></html>")
            self.live_in(country)
            self.assertEqual(self.complete(url, page), ("yes", "", [city]))
            self.live_in("GB")
            self.assertEqual(self.complete(url, page), ("no", "remote_not_from_home", [city]))


def stub(**fields):
    """A site reader that answers with these fields, whatever the candidate."""
    return lambda c: readers._result(**fields)


class CompleteTest(ReadersCase):
    C = {"id": "ashby:1", "site": "ashby", "url": "https://jobs.ashbyhq.com/acme-health/1", "company": "acme-health",
         "ref": "1", "listed_title": "Staff Nurse @ Acme Health", "roles": ["Nurse"]}

    def complete(self, reader=None, **more):
        with mock.patch.dict(readers.READERS, {"ashby": reader} if reader else {}):
            return readers.complete({**self.C, **more})

    def test_the_offer_that_is_stored(self):
        c = candidate(f"https://jobs.ashbyhq.com/acme-health/{UUID}", listed_title="Staff Nurse @ Acme Health",
                      roles=["Nurse"])
        self.serve(c["url"], fixture_text("offers/ashby_page.html"))
        o = readers.complete(c)
        self.assertEqual(o, {
            "id": f"ashby:{UUID}", "url": f"https://jobs.ashbyhq.com/acme-health/{UUID}", "site": "ashby",
            "title": "Staff Nurse (Night shift)", "company": "Acme Health", "work_mode": "remote",
            "locations": ["Lisbon", "Portugal"],        # without "Remote", and the target city first
            "salary": {"min": 41000.0, "max": 57000.0, "currency": "EUR", "period": "YEAR"},
            "logo_url": "https://cdn.example.com/acme/logo.png", "posted_date": "2026-12-12", "posted_at": "",
            "location_fit": "yes", "location_reason": "", "is_english": True, "roles": ["Nurse"], "role_match": True,
            "description": "We are looking for a nurse who can work with our team. Night shifts & weekends"})
        self.assertEqual(list(o), OFFER_KEYS)

    def test_what_is_not_paid_by_the_year_is_never_taken_for_a_year_s_pay(self):
        """The offer would be set aside as below the user's minimum salary."""
        greenhouse = candidate("https://job-boards.greenhouse.io/acme/jobs/1")
        lever = candidate(f"https://jobs.lever.co/acme/{UUID}")
        workable = candidate("https://apply.workable.com/acme-health/j/A1B2C3D4E5/")
        linkedin = candidate("https://www.linkedin.com/jobs/view/4000000001/")

        def verdict(c, currency):
            return notice.salary_verdict(readers.complete({**c, "roles": ["Nurse"]}),
                                         {"amount": 40000, "currency": currency, "period": "year"})

        for title, found in (("Hourly pay range", "meets"), ("Pay range", "unknown")):
            self.serve("https://boards-api.greenhouse.io/v1/boards/acme/jobs/1?pay_transparency=true", {
                "title": "Nurse", "pay_input_ranges": [
                    {"min_cents": 3850, "max_cents": 5200, "currency_type": "USD", "title": title}]})
            self.assertEqual(verdict(greenhouse, "USD"), found, title)
        for low, high, interval, found in (
                (450, 500, "per-day-wage", "meets"), (1500, 1800, "per-week-salary", "meets"),
                (30, 40, "per-hour-wage", "meets"), (150, 170, "per-day-wage", "below"),
                (2500, 3000, "bi-week-salary", "unknown")):
            self.serve(f"https://api.lever.co/v0/postings/acme/{UUID}", {
                "text": "Nurse", "salaryRange": {"min": low, "max": high, "currency": "GBP", "interval": interval}})
            self.assertEqual(verdict(lever, "GBP"), found, interval)
        for low, high, found in ((12000, 15000, "unknown"), (144000, 180000, "meets"), (50000, None, "meets")):
            self.serve(WorkableTest.API, {**fixture_json("offers/workable_job.json"), "salary": {
                "salary_from": low, "salary_to": high, "salary_currency": "PLN"}})
            self.assertEqual(verdict(workable, "PLN"), found, "Workable never says by what it is paid")
        for written, currency, found in (
                ("£450.00/day - £500.00/day", "GBP", "meets"), ("$1,500.00/week - $1,800.00/week", "USD", "meets"),
                ("$45 - $60 an hour", "USD", "meets"), ("3.200 €/Monat - 3.800 €/Monat", "EUR", "meets"),
                ("€60–100k", "EUR", "meets"), ("CHF 100'000 - 120'000", "CHF", "meets"), ("$1.2M", "USD", "unknown"),
                ("CA$35,000/yr", "CAD", "below"), ("CA$45,000/yr", "USD", "unknown"), ("$45 - $60", "USD", "unknown")):
            public = {"title": "Nurse", "company": "Acme", "place": "London", "date": "2026-12-13", "description": "",
                      "salary_text": written}
            self.assertEqual(verdict({**linkedin, "public": public}, currency), found, written)

    def test_a_closed_offer_gives_nothing(self):
        self.assertIsNone(readers.complete(dict(self.C)))       # the web of the test answers "gone" by default

        def closed(c):
            raise OfferClosed()
        self.assertIsNone(self.complete(closed))

    def test_an_offer_that_cannot_be_read_is_kept_as_unreadable(self):
        self.serve(self.C["url"], ReadError("blocked", status=403))
        with self.assertLogs("listlark.offers.readers", level="WARNING"):
            o = readers.complete(dict(self.C))
        self.assertEqual(o, {
            "id": "ashby:1", "url": self.C["url"], "site": "ashby", "title": "Staff Nurse @ Acme Health",
            "company": "Acme health", "work_mode": "", "locations": [], "salary": None, "logo_url": "",
            "posted_date": "", "posted_at": "", "location_fit": "no", "location_reason": "unreadable",
            "is_english": True, "roles": ["Nurse"], "role_match": True, "description": ""})

    def test_any_failure_while_reading_counts_as_unreadable(self):
        def broken(c):
            raise RuntimeError("boom")

        for reader in (broken, stub(title="Nurse", locations=7), lambda c: None, stub(title=None)):
            with self.assertLogs("listlark.offers.readers", level="WARNING") as logged:
                o = self.complete(reader)
            self.assertEqual((o["location_fit"], o["location_reason"]), ("no", "unreadable"))
            self.assertEqual((o["title"], o["company"]), ("Staff Nurse @ Acme Health", "Acme health"))
            # the log says which site and what kind of failure, not which offer
            self.assertEqual(len(logged.output), 1)
            self.assertIn("ashby", logged.output[0])
            self.assertNotIn("jobs.ashbyhq.com", logged.output[0])
        self.assertIn("RuntimeError", self.complete_log(broken))

    def complete_log(self, reader):
        with self.assertLogs("listlark.offers.readers", level="WARNING") as logged:
            self.complete(reader)
        return logged.output[0]

    def test_the_address_of_an_unreadable_offer_is_only_logged_for_debugging(self):
        def broken(c):
            raise ReadError("rate_limited")

        with self.assertLogs("listlark.offers.readers", level="DEBUG") as logged:
            self.complete(broken)
        self.assertEqual([line.split(":")[0] for line in logged.output], ["WARNING", "DEBUG"])
        self.assertNotIn(self.C["url"], logged.output[0])
        self.assertIn(self.C["url"], logged.output[1])

    def test_a_site_without_a_reader_is_unreadable_too(self):
        with self.assertLogs("listlark.offers.readers", level="WARNING"):
            o = readers.complete({**self.C, "site": "unknown"})
        self.assertEqual((o["site"], o["location_reason"]), ("unknown", "unreadable"))

    def test_only_web_addresses_are_read(self):
        reader = mock.Mock(side_effect=stub(title="Nurse", locations=["Lisbon"], date="2026-12-14"))
        for url in ("javascript:alert(1)", "ftp://files.example.com/offer", "file:///etc/hosts", "", None,
                    "//example.com/offer", "data:text/html,offer"):
            self.assertIsNone(self.complete(reader, url=url), url)
        reader.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertIsNotNone(self.complete(reader, url="http://example.com/offer"))

    def test_a_reader_may_decide_the_fit_by_itself(self):
        o = self.complete(stub(title="Nurse", location_fit=("maybe", "joppy_account_only")))
        self.assertEqual((o["location_fit"], o["location_reason"]), ("maybe", "joppy_account_only"))
        self.assertEqual(list(o), OFFER_KEYS)

    def test_the_location_decides_the_fit(self):
        o = self.complete(stub(title="Nurse", locations=["Berlin"], work_mode="onsite", date="2026-12-14"))
        self.assertEqual((o["location_fit"], o["location_reason"]), ("no", "not_in_target_cities"))
        o = self.complete(stub(title="Nurse", locations=["Remote"], date="2026-12-14"))
        self.assertEqual((o["location_fit"], o["location_reason"]), ("no", "remote_region_unspecified"))
        o = self.complete(stub(title="Nurse", locations=["Portugal"], work_mode="hybrid", date="2026-12-14"))
        self.assertEqual((o["location_fit"], o["location_reason"]), ("maybe", "check_city_in_home"))

    def test_without_a_profile_every_offer_fits(self):
        self.no_profile()
        o = self.complete(stub(title="Nurse", locations=["Berlin"], work_mode="onsite", date="2026-12-14"))
        self.assertEqual((o["location_fit"], o["location_reason"], o["locations"]), ("yes", "", ["Berlin"]))

    def test_an_offer_that_fits_but_has_no_date_is_a_doubt(self):
        o = self.complete(stub(title="Nurse", locations=["Lisbon"]))
        self.assertEqual((o["location_fit"], o["location_reason"], o["posted_date"]), ("maybe", "", ""))
        o = self.complete(stub(title="Nurse", locations=["Lisbon"], date="last week"))
        self.assertEqual((o["location_fit"], o["posted_date"], o["posted_at"]), ("maybe", "", ""))
        o = self.complete(stub(title="Nurse", locations=["Berlin"], work_mode="onsite"))
        self.assertEqual(o["location_fit"], "no")

    def test_dates(self):
        o = self.complete(stub(title="Nurse", locations=["Lisbon"], date="2026-12-13T09:30:00+00:00"))
        self.assertEqual((o["posted_date"], o["posted_at"]), timeutil.parse_moment("2026-12-13T09:30:00+00:00"))
        self.assertTrue(o["posted_at"])
        o = self.complete(stub(title="Nurse", locations=["Lisbon"], date="2026-12-13T00:00:00"))
        self.assertEqual((o["posted_date"], o["posted_at"]), ("2026-12-13", ""))

    def test_a_date_at_the_end_of_the_calendar_does_not_stop_anything(self):
        # Placeholders some sites publish. Whether they can be written as local time depends on the time zone of the
        # computer: everywhere, the offer is read and keeps the day the site wrote
        for date in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:01Z", "0001-01-01T00:00:01"):
            o = self.complete(stub(title="Nurse", locations=["Lisbon"], date=date))
            self.assertEqual((o["posted_date"], o["location_fit"]), (date[:10], "yes"), date)
            self.assertIn(o["posted_at"][:10], ("", date[:10]), date)
        # Outside the calendar in every time zone there is: the day, and no moment
        for date in ("9999-12-31T23:59:59-23:59", "0001-01-01T00:00:01+23:59"):
            o = self.complete(stub(title="Nurse", locations=["Lisbon"], date=date))
            self.assertEqual((o["posted_date"], o["posted_at"], o["location_fit"]), (date[:10], "", "yes"), date)
        o = self.complete(stub(title="Nurse", locations=["Lisbon"], date="2026-12-13"),
                          listed_at="9999-12-31T23:59:59-23:59")
        self.assertEqual((o["posted_date"], o["posted_at"]), ("2026-12-13", ""))

    def test_an_answer_of_another_shape_is_unreadable_also_without_a_profile(self):
        # Without a profile nobody looks at the places before the offer is put together: that must not fail either
        self.no_profile()
        for reader in (stub(title="Nurse", locations=7), stub(title="Nurse", locations=True)):
            with self.assertLogs("listlark.offers.readers", level="WARNING") as logged:
                o = self.complete(reader)
            self.assertEqual((o["location_fit"], o["location_reason"]), ("no", "unreadable"))
            self.assertEqual((o["title"], o["company"], o["locations"]),
                             ("Staff Nurse @ Acme Health", "Acme health", []))
            self.assertEqual(list(o), OFFER_KEYS)
            self.assertEqual(len(logged.output), 1)

    def test_the_moment_a_reader_knows_wins(self):
        o = self.complete(stub(title="Nurse", date="2026-12-14", posted_at="2026-12-14T09:00:00+01:00"),
                          listed_at="2026-12-14 08:15:00 UTC")
        self.assertEqual((o["posted_date"], o["posted_at"]), ("2026-12-14", "2026-12-14T09:00:00+01:00"))

    def test_the_time_in_the_company_list_completes_a_plain_day(self):
        listed = "2026-12-14 08:15:00 UTC"
        o = self.complete(stub(title="Nurse", date="2026-12-13"), listed_at=listed)
        self.assertEqual((o["posted_date"], o["posted_at"]), timeutil.parse_moment(listed))
        self.assertTrue(o["posted_at"])
        # a list that only says the day adds nothing, and an offer with its own time keeps it
        o = self.complete(stub(title="Nurse", date="2026-12-13"), listed_at="2026-12-14")
        self.assertEqual((o["posted_date"], o["posted_at"]), ("2026-12-13", ""))
        o = self.complete(stub(title="Nurse", date="2026-12-13T09:30:00+00:00"), listed_at=listed)
        self.assertEqual((o["posted_date"], o["posted_at"]), timeutil.parse_moment("2026-12-13T09:30:00+00:00"))
        o = self.complete(stub(title="Nurse"), listed_at=listed)
        self.assertEqual((o["posted_date"], o["posted_at"]), timeutil.parse_moment(listed))

    def test_titles_and_companies_are_cleaned(self):
        o = self.complete(stub(title=" <b>Staff</b>  Nurse &amp; Lead ", company="Acme&nbsp;Health <i>Ltd</i>"))
        self.assertEqual((o["title"], o["company"]), ("Staff Nurse & Lead", "Acme Health Ltd"))
        o = self.complete(stub(title="", company=None))
        self.assertEqual((o["title"], o["company"]), ("Staff Nurse @ Acme Health", ""))
        o = self.complete(stub(), listed_title=None)
        self.assertEqual(o["title"], "")

    def test_roles(self):
        reader = stub(title="Staff Nurse")
        self.assertEqual(self.complete(reader, roles=["Midwife"])["roles"], ["Midwife"])
        self.assertFalse(self.complete(reader, roles=["Midwife"])["role_match"])
        self.assertTrue(self.complete(reader, roles=["Midwife", "Nurse"])["role_match"])
        # a mail alert may not say the job title: the roles are worked out once the offer is read
        o = self.complete(reader, roles=[], searched_roles=["Midwife", "Nurse", "Staff Nurse"],
                          listed_title="See offer")
        self.assertEqual((o["roles"], o["role_match"]), (["Nurse", "Staff Nurse"], True))
        o = self.complete(reader, roles=[], searched_roles=["Midwife"])
        self.assertEqual((o["roles"], o["role_match"]), ([], False))
        without_roles = {key: value for key, value in self.C.items() if key != "roles"}
        with mock.patch.dict(readers.READERS, {"ashby": reader}):
            self.assertEqual(readers.complete(without_roles)["roles"], [])

    def test_role_synonyms_count(self):
        self.configure(search={"role_synonyms": {"nurse": ["Registered Carer"]}})
        o = self.complete(stub(title="Registered Carer (nights)"), roles=[], searched_roles=["Nurse", "Midwife"])
        self.assertEqual((o["roles"], o["role_match"]), (["Nurse"], True))

    def test_the_work_mode_is_read_in_the_places_and_the_title_when_the_site_does_not_say_it(self):
        o = self.complete(stub(title="Nurse", locations=["Remote (Portugal)", None]))
        self.assertEqual(o["work_mode"], "remote")
        self.assertEqual(self.complete(stub(title="Hybrid Nurse", locations=["Lisbon"]))["work_mode"], "hybrid")
        self.assertEqual(self.complete(stub(title="Nurse", locations=["Lisbon"]))["work_mode"], "")
        o = self.complete(stub(title="Remote Nurse", locations=["Lisbon"], work_mode="onsite"))
        self.assertEqual(o["work_mode"], "onsite")

    def test_places_are_shown_short_and_by_interest(self):
        o = self.complete(stub(title="Nurse", work_mode="remote", date="2026-12-14",
                               locations=["Berlin", "Remote - Europe", "Remote (Portugal)", "Porto", "Berlin", None]))
        self.assertEqual(o["locations"], ["Porto", "Portugal", "Europe", "Berlin"])
        o = self.complete(stub(title="Nurse", work_mode="remote", locations=["Remote"], countries=["Portugal", "DE"]))
        self.assertEqual(o["locations"], ["Portugal", "DE"])

    def test_the_logo_becomes_a_full_web_address(self):
        for logo, address in (("/img/logo.svg", "https://jobs.ashbyhq.com/img/logo.svg"),
                              ("//cdn.example.com/l.png", "https://cdn.example.com/l.png"),
                              ("https://cdn.example.com/a.png?x=1&amp;y=2", "https://cdn.example.com/a.png?x=1&y=2")):
            self.assertEqual(self.complete(stub(logo=logo))["logo_url"], address)
        for logo in ("data:image/png;base64,AAAA", "javascript:alert(1)", "", None, 5):
            self.assertEqual(self.complete(stub(logo=logo))["logo_url"], "", logo)

    def test_the_language(self):
        english = "we are looking for a nurse who can work with our team and you will be the one that " * 3
        other = "wir suchen eine pflegekraft für unser team in einer modernen klinik mit vielen netten kollegen " * 4
        self.assertTrue(self.complete(stub(title="Krankenpfleger", description=english))["is_english"])
        self.assertFalse(self.complete(stub(title="Nurse", description=other))["is_english"])
        self.assertFalse(self.complete(stub(title="Leiter Pflegedienst"))["is_english"])

    def test_the_salary_and_the_description_are_passed_on(self):
        pay = salary.make(30000, 38000, "EUR")
        o = self.complete(stub(title="Nurse", salary=pay, description="Care for patients."))
        self.assertEqual((o["salary"], o["description"]), (pay, "Care for patients."))

    def test_the_candidate_is_not_changed(self):
        c = {**self.C, "searched_roles": ["Nurse"]}
        before = json.dumps(c, sort_keys=True)
        with mock.patch.dict(readers.READERS, {"ashby": stub(title="Nurse", locations=["Lisbon"])}):
            readers.complete(c)
        self.assertEqual(json.dumps(c, sort_keys=True), before)


class CompleteAllTest(ReadersCase):
    def candidates(self):
        return [{"id": f"{site}:{n}", "site": site, "url": f"https://example.com/{site}/{n}", "company": "acme",
                 "ref": str(n), "listed_title": f"Nurse {n}", "roles": ["Nurse"]}
                for site, n in (("ashby", 1), ("lever", 2), ("ashby", 3), ("workable", 4), ("lever", 5))]

    def reader(self, closed=()):
        def read(c):
            if c["id"] in closed:
                raise OfferClosed()
            if c["ref"] == "5":
                raise ReadError("rate_limited")
            return readers._result(title=c["listed_title"], locations=["Lisbon"], date="2026-12-14")
        return {site: read for site in ("ashby", "lever", "workable")}

    def test_offers_come_back_site_by_site_in_their_order(self):
        with mock.patch.dict(readers.READERS, self.reader()), self.assertLogs("listlark.offers.readers", "WARNING"):
            offers, closed = readers.complete_all(self.candidates())
        self.assertEqual([o["id"] for o in offers], ["ashby:1", "ashby:3", "lever:2", "lever:5", "workable:4"])
        self.assertEqual(closed, 0)
        self.assertEqual([o["location_fit"] for o in offers], ["yes", "yes", "yes", "no", "yes"])
        self.assertEqual(offers[3]["location_reason"], "unreadable")

    def test_one_odd_offer_does_not_stop_the_others(self):
        self.no_profile()

        def read(c):
            if c["ref"] == "3":
                return readers._result(title="Odd", locations=7, date="9999-12-31T23:59:59Z")
            return readers._result(title=c["listed_title"], locations=["Lisbon"], date="9999-12-31T23:59:59Z")

        with mock.patch.dict(readers.READERS, {site: read for site in ("ashby", "lever", "workable")}), \
                self.assertLogs("listlark.offers.readers", "WARNING"):
            offers, closed = readers.complete_all(self.candidates())
        self.assertEqual([o["id"] for o in offers], ["ashby:1", "ashby:3", "lever:2", "lever:5", "workable:4"])
        self.assertEqual([o["location_reason"] for o in offers], ["", "unreadable", "", "", ""])
        self.assertEqual(closed, 0)

    def test_closed_offers_are_counted_and_left_out(self):
        with mock.patch.dict(readers.READERS, self.reader(closed=("ashby:3", "workable:4"))), \
                self.assertLogs("listlark.offers.readers", "WARNING"):
            offers, closed = readers.complete_all(self.candidates())
        self.assertEqual([o["id"] for o in offers], ["ashby:1", "lever:2", "lever:5"])
        self.assertEqual(closed, 2)

    def test_candidates_that_are_not_web_addresses_count_as_closed(self):
        candidates = self.candidates()[:2]
        candidates[1]["url"] = "javascript:alert(1)"
        with mock.patch.dict(readers.READERS, self.reader()):
            offers, closed = readers.complete_all(candidates)
        self.assertEqual(([o["id"] for o in offers], closed), (["ashby:1"], 1))

    def test_progress_is_reported(self):
        seen = []
        with mock.patch.dict(readers.READERS, self.reader()), self.assertLogs("listlark.offers.readers", "WARNING"):
            readers.complete_all(self.candidates(), lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(0, 5), (1, 5), (2, 5), (3, 5), (4, 5), (5, 5)])

    def test_nothing_to_read(self):
        seen = []
        self.assertEqual(readers.complete_all([], lambda done, total: seen.append((done, total))), ([], 0))
        self.assertEqual(seen, [(0, 0)])
        self.assertEqual(readers.complete_all([]), ([], 0))

    def test_each_site_is_read_at_its_own_pace(self):
        with mock.patch.dict(readers.READERS, self.reader()), self.assertLogs("listlark.offers.readers", "WARNING"), \
                mock.patch("listlark.offers.readers.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pool:
            readers.complete_all(self.candidates())
        self.assertEqual([call.kwargs["max_workers"] for call in pool.call_args_list], [6, 6, 2])

    def test_through_the_site_readers(self):
        # Nothing here replaces the readers: the answers come from the web of the test, through `http.fetch`
        self.assertIsInstance(http.fetch, mock.Mock)
        c = candidate(f"https://jobs.ashbyhq.com/acme-health/{UUID}", roles=["Nurse"])
        self.serve(c["url"], fixture_text("offers/ashby_page.html"))
        gone = candidate(f"https://jobs.lever.co/acme-health/{UUID}", roles=["Nurse"])
        offers, closed = readers.complete_all([gone, c])
        self.assertEqual(([o["id"] for o in offers], closed), ([f"ashby:{UUID}"], 1))
        self.assertEqual(sorted(self.calls), [(f"https://api.lever.co/v0/postings/acme-health/{UUID}", 3),
                                              (c["url"], 3)])
