"""The settings page and the welcome guide in the neutral API: `GET/PUT /api/v1/settings`, `GET /api/v1/countries`,
and what the page starts with. Every value is invented."""

import json
from pathlib import Path
from unittest import mock

from listlark import config, jsonstore, paths, store, timeutil
from listlark.offers import location, places
from listlark.schedule import notify
from listlark.server import api_settings_v1, api_v1

from .support import SAMPLE_LOCATION, error
from .test_api_v1 import ACCOUNT, NO_SCHEDULE, NOW, PASSWORD, TOKEN, ApiCase, ServerCase, ask, last_sync

CHOICES = {"country": "PT", "remote_home": True, "remote_region": True, "remote_world": False,
           "cities": ["Lisbon", "Porto"]}
NO_FILTERS = {"max_roles": 15, "max_age_hours": 168, "max_age_choices": [24, 72, 168, 336, 720], "min_salary": None,
              "without_salary": "show", "location": {"mode": "any", "choices": None, "summary": None}}
SALARY = {"amount": 40000, "currency": "EUR", "period": "year"}
FIELDS = [{"label": "E-mail", "value": "alex@example.com", "display": ""},
          {"label": "Phone", "value": "+351000000000", "display": "+351 000 000 000"}]


def invalid(field):
    return 422, error("invalid_value", field=field)


class SettingsCase(ApiCase):
    def get(self):
        status, payload = ask("GET", "/api/v1/settings")
        self.assertEqual(status, 200)
        return payload

    def put(self, body):
        return ask("PUT", "/api/v1/settings", body)

    def saved(self):
        """What config.json holds, or None if there is none."""
        return jsonstore.read(paths.config_file(), None)

    def assertRefused(self, body, field):
        before = paths.config_file().read_bytes() if paths.config_file().exists() else None
        self.assertEqual(self.put(body), invalid(field), body)
        after = paths.config_file().read_bytes() if paths.config_file().exists() else None
        self.assertEqual(after, before, f"nothing is written: {body}")


class GetTest(SettingsCase):
    def test_nothing_configured(self):
        found = self.get()
        self.assertEqual(set(found), {"search", "sources", "personal", "excluded_companies", "setup", "schedule",
                                      "data_folder"})
        self.assertEqual(found["search"], NO_FILTERS)
        self.assertEqual(found["sources"], {"boards": {"enabled": True, "ready": True},
                                            "google_apify": {"enabled": False, "ready": False},
                                            "linkedin_apify": {"enabled": False, "ready": False},
                                            "email_alerts": {"enabled": False, "ready": False}})
        self.assertEqual(found["personal"], {"fields": []})
        self.assertEqual(found["excluded_companies"], [])
        self.assertEqual(found["setup"], {"completed_at": None, "show_welcome": True})
        self.assertEqual(found["schedule"], {**NO_SCHEDULE, "notifications": notify.channel()})
        self.assertEqual(Path(found["data_folder"]).expanduser(), paths.data_dir())
        self.assertFalse(paths.config_file().exists(), "reading writes nothing")

    def test_what_the_sources_lack_is_said_but_never_the_secrets(self):
        config.set_secret("apify_token", TOKEN)
        found = self.get()
        self.assertEqual((found["sources"]["google_apify"]["ready"], found["sources"]["linkedin_apify"]["ready"],
                          found["sources"]["email_alerts"]["ready"]), (True, True, False))
        config.set_secret("email", {"account": ACCOUNT, "password": PASSWORD})
        found = self.get()
        self.assertTrue(found["sources"]["email_alerts"]["ready"])
        for secret in (TOKEN, ACCOUNT, PASSWORD):
            self.assertNotIn(secret, json.dumps(found))

    def test_the_data_folder_does_not_carry_the_name_of_the_account(self):
        for home in (self.data_dir.parent, paths.data_dir().parent):        # as it is given, and the real place
            with mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(self.get()["data_folder"], str(Path("~") / self.data_dir.name))
        self.assertNotIn("data_folder", api_v1.boot()["settings"])

    def test_the_settings_as_they_are(self):
        self.configure(search={"max_age_hours": 72, "min_salary": {**SALARY, "amount": 2500, "period": "month"},
                               "without_salary": "last", "excluded_companies": [{"name": "Example Aggregator",
                                                                                 "reason": "Reposts"}]},
                       profile={"fields": [{"label": "E-mail", "value": "alex@example.com"},
                                           {"label": "Phone", "value": "+351000000000",
                                            "display": "+351 000 000 000"},
                                           {"label": "", "value": "no label"}, "not an entry"]},
                       sources={"google_apify": {"enabled": True}})
        found = self.get()
        self.assertEqual(found["search"]["max_age_hours"], 72)
        self.assertEqual(found["search"]["min_salary"], {"amount": 2500, "currency": "EUR", "period": "month"})
        self.assertEqual(found["search"]["without_salary"], "last")
        self.assertEqual(found["excluded_companies"], [{"name": "Example Aggregator", "reason": "Reposts"}])
        self.assertEqual(found["personal"]["fields"], FIELDS)
        self.assertEqual(found["sources"]["google_apify"], {"enabled": True, "ready": False})

    def test_values_written_by_hand_that_are_not_valid_are_shown_as_the_default(self):
        self.configure(search={"min_salary": {"amount": "lots"}, "without_salary": "sometimes"})
        found = self.get()
        self.assertEqual((found["search"]["min_salary"], found["search"]["without_salary"]), (None, "show"))

    def test_where_the_user_can_work(self):
        self.configure(search={"location_choices": CHOICES})
        self.assertEqual(self.get()["search"]["location"], {"mode": "any", "choices": CHOICES, "summary": None},
                         "the last choices stay for the form, even when every offer fits")
        self.configure(search={"location": places.build_profile(CHOICES)})
        self.assertEqual(self.get()["search"]["location"], {
            "mode": "simple", "choices": CHOICES,
            "summary": {"country": "PT", "region": "europe", "cities": ["Lisbon", "Porto"], "home_label": None,
                        "region_label": None}})

    def test_rules_written_by_hand(self):
        self.configure(search={"location": SAMPLE_LOCATION})
        self.assertEqual(self.get()["search"]["location"], {
            "mode": "custom", "choices": None,
            "summary": {"country": "PT", "region": "europe", "cities": [],
                        "home_label": SAMPLE_LOCATION["labels"]["home"],
                        "region_label": SAMPLE_LOCATION["labels"]["region"]}})
        # Built by another version of the builder, or with choices that are not there: also custom
        config.update({"search": {"location": {**places.build_profile(CHOICES), "from_choices": 99},
                                  "location_choices": CHOICES}}, replace=["search.location"])
        self.assertEqual(self.get()["search"]["location"]["mode"], "custom")
        config.update({"search": {"location": places.build_profile(CHOICES), "location_choices": None}},
                      replace=["search.location"])
        self.assertEqual(self.get()["search"]["location"]["mode"], "custom")
        # A profile of a country the table does not know, without labels
        config.update({"search": {"location": {"home_code": "QQ", "home": "nowhere"}}}, replace=["search.location"])
        self.assertEqual(self.get()["search"]["location"]["summary"],
                         {"country": None, "region": None, "cities": [], "home_label": None, "region_label": None})


class PutTest(SettingsCase):
    def test_every_part_can_be_changed_at_once(self):
        status, found = self.put({
            "search": {"max_age_hours": 24, "min_salary": {"amount": 40000, "currency": "eur", "period": "year"},
                       "without_salary": "hide", "location": {"mode": "simple", "choices": CHOICES}},
            "sources": {"google_apify": {"enabled": True}, "boards": {"enabled": False}},
            "personal": {"fields": FIELDS},
            "excluded_companies": [{"name": "Example Aggregator", "reason": ""}],
            "setup": {"completed": True},
        })
        self.assertEqual(status, 200)
        self.assertEqual(found, self.get(), "the answer is the whole of it again")
        self.assertEqual(found["search"], {**NO_FILTERS, "max_age_hours": 24, "min_salary": SALARY,
                                           "without_salary": "hide",
                                           "location": {"mode": "simple", "choices": CHOICES, "summary": {
                                               "country": "PT", "region": "europe", "cities": ["Lisbon", "Porto"],
                                               "home_label": None, "region_label": None}}})
        self.assertEqual(found["sources"]["google_apify"]["enabled"], True)
        self.assertEqual(found["sources"]["boards"]["enabled"], False)
        self.assertEqual(found["personal"]["fields"], FIELDS)
        self.assertEqual(found["excluded_companies"], [{"name": "Example Aggregator", "reason": ""}])
        self.assertEqual(found["setup"], {"completed_at": timeutil.now_iso(), "show_welcome": False})
        # As they are kept
        saved = self.saved()
        self.assertEqual(saved["search"]["location"], places.build_profile(CHOICES))
        self.assertEqual(saved["search"]["location_choices"], CHOICES)
        self.assertEqual(saved["profile"]["fields"], [{"label": "E-mail", "value": "alex@example.com"},
                                                      {"label": "Phone", "value": "+351000000000",
                                                       "display": "+351 000 000 000"}])
        self.assertEqual(saved["setup"]["completed_at"], NOW.isoformat(timespec="seconds"))
        self.assertEqual(timeutil.max_age_hours(), 24)
        self.assertEqual(location.profile(), places.build_profile(CHOICES))

    def test_what_the_page_was_given_can_be_sent_back_as_it_is(self):
        config.set_secret("apify_token", TOKEN)
        self.put({"search": {"min_salary": SALARY, "location": {"mode": "simple", "choices": CHOICES}},
                  "personal": {"fields": FIELDS}, "excluded_companies": [{"name": "Example", "reason": "Spam"}]})
        before, saved = self.get(), self.saved()
        status, after = self.put(before)
        self.assertEqual((status, after), (200, before))
        self.assertEqual(self.saved(), saved)

    def test_an_empty_body_changes_nothing(self):
        self.assertEqual(self.put({}), (200, self.get()))
        self.assertFalse(paths.config_file().exists())

    def test_only_what_changes_is_written(self):
        """A default sent back is not copied into the settings file, where it would stay if the default changed."""
        self.assertEqual(self.put({"search": {"max_age_hours": 168, "without_salary": "show", "min_salary": None},
                                   "sources": {"boards": {"enabled": True}}, "setup": {"completed": False}})[0], 200)
        self.assertFalse(paths.config_file().exists())
        self.put({"search": {"max_age_hours": 24, "without_salary": "show"}})
        self.assertEqual(self.saved(), {"search": {"max_age_hours": 24}})

    def test_lists_are_replaced_not_merged(self):
        self.put({"personal": {"fields": FIELDS}, "excluded_companies": [{"name": "A", "reason": ""},
                                                                          {"name": "B", "reason": ""}]})
        status, found = self.put({"personal": {"fields": FIELDS[1:]}, "excluded_companies": []})
        self.assertEqual((found["personal"]["fields"], found["excluded_companies"]), (FIELDS[1:], []))

    def test_how_old_offers_may_be(self):
        for hours in api_settings_v1.MAX_AGE_CHOICES:
            self.assertEqual(self.put({"search": {"max_age_hours": hours}})[1]["search"]["max_age_hours"], hours)
        for wrong in (25, 0, -24, "24", 24.0, True, None, 10_000):
            self.assertRefused({"search": {"max_age_hours": wrong}}, "search.max_age_hours")
        # A value written by hand in the settings file can be sent back unchanged
        self.configure(search={"max_age_hours": 48})
        self.assertEqual(self.put({"search": {"max_age_hours": 48}})[0], 200)
        self.assertRefused({"search": {"max_age_hours": 47}}, "search.max_age_hours")

    def test_the_minimum_salary(self):
        status, found = self.put({"search": {"min_salary": {"amount": 18.5, "currency": "gbp", "period": "hour"}}})
        self.assertEqual(found["search"]["min_salary"], {"amount": 18.5, "currency": "GBP", "period": "hour"})
        self.assertEqual(self.put({"search": {"min_salary": {**SALARY, "amount": 40000.0}}})[1]["search"]["min_salary"],
                         SALARY)
        # It replaces the one before as a whole
        self.configure(search={"min_salary": {"note": "kept by hand"}})
        self.put({"search": {"min_salary": SALARY}})
        self.assertEqual(self.saved()["search"]["min_salary"], SALARY)
        self.assertEqual(self.put({"search": {"min_salary": None}})[1]["search"]["min_salary"], None)
        cases = [({**SALARY, "amount": 0}, "amount"), ({**SALARY, "amount": -1}, "amount"),
                 ({**SALARY, "amount": "40000"}, "amount"), ({**SALARY, "amount": True}, "amount"),
                 ({**SALARY, "amount": 2_000_000_000}, "amount"), ({"currency": "EUR", "period": "year"}, "amount"),
                 ({**SALARY, "currency": "EU"}, "currency"), ({**SALARY, "currency": "€€€"}, "currency"),
                 ({**SALARY, "currency": 978}, "currency"), ({**SALARY, "currency": "E1R"}, "currency"),
                 ({**SALARY, "period": "week"}, "period"), ({**SALARY, "period": None}, "period"),
                 ({**SALARY, "extra": 1}, "extra")]
        for value, part in cases:
            self.assertRefused({"search": {"min_salary": value}}, f"search.min_salary.{part}")
        for value in (40000, "40000 EUR", []):
            self.assertRefused({"search": {"min_salary": value}}, "search.min_salary")

    def test_offers_without_salary(self):
        for choice in api_settings_v1.WITHOUT_SALARY:
            self.assertEqual(self.put({"search": {"without_salary": choice}})[1]["search"]["without_salary"], choice)
        for wrong in ("SHOW", "", None, True, "first"):
            self.assertRefused({"search": {"without_salary": wrong}}, "search.without_salary")

    def test_simple_choices_and_every_offer(self):
        status, found = self.put({"search": {"location": {"mode": "simple", "choices": {**CHOICES, "country": "pt"}}}})
        self.assertEqual(found["search"]["location"]["mode"], "simple")
        self.assertEqual(found["search"]["location"]["choices"], CHOICES)
        self.assertTrue(places.is_built(self.saved()["search"]["location"]))
        # Every offer: the profile goes, the choices stay for next time
        status, found = self.put({"search": {"location": {"mode": "any"}}})
        self.assertEqual(found["search"]["location"], {"mode": "any", "choices": CHOICES, "summary": None})
        self.assertIsNone(self.saved()["search"]["location"])
        self.assertIsNone(location.profile())
        # Other choices replace the profile as a whole: nothing of the one before is left
        other = {"country": "DE", "remote_home": True, "remote_region": False, "remote_world": False, "cities": []}
        self.put({"search": {"location": {"mode": "simple", "choices": CHOICES}}})
        self.put({"search": {"location": {"mode": "simple", "choices": other}}})
        self.assertEqual(self.saved()["search"]["location"], places.build_profile(other))
        self.assertEqual(self.saved()["search"]["location_choices"], other)
        self.assertIsNone(config.get("search.location_custom_backup"))

    def test_the_searches_follow_the_choices_unless_set_by_hand(self):
        self.put({"search": {"location": {"mode": "simple", "choices": CHOICES}}})
        self.assertEqual(places.source_setting("linkedin_apify", "location"), "Portugal")
        self.configure(sources={"linkedin_apify": {"location": "Lisbon Area"}})
        self.assertEqual(places.source_setting("linkedin_apify", "location"), "Lisbon Area")

    def test_rules_written_by_hand_are_kept_when_they_are_replaced(self):
        self.configure(search={"location": SAMPLE_LOCATION})
        # Sent back as they are: nothing changes
        self.assertEqual(self.put({"search": {"location": {"mode": "custom", "choices": None, "summary": {}}}})[0], 200)
        self.assertEqual(self.put({"search": {"location": self.get()["search"]["location"]}})[0], 200)
        self.assertEqual(self.saved()["search"]["location"], SAMPLE_LOCATION)
        self.assertRefused({"search": {"location": {"mode": "custom", "choices": CHOICES}}}, "search.location.mode")
        # Replaced by simple choices: the rules are put aside, whole
        status, found = self.put({"search": {"location": {"mode": "simple", "choices": CHOICES}}})
        self.assertEqual(found["search"]["location"]["mode"], "simple")
        self.assertEqual(self.saved()["search"]["location_custom_backup"], SAMPLE_LOCATION)
        self.assertEqual(self.saved()["search"]["location"], places.build_profile(CHOICES))
        # … and a later change does not touch them
        self.put({"search": {"location": {"mode": "any"}}})
        self.assertEqual(self.saved()["search"]["location_custom_backup"], SAMPLE_LOCATION)

    def test_rules_written_by_hand_replaced_by_every_offer(self):
        self.configure(search={"location": SAMPLE_LOCATION})
        self.assertEqual(self.put({"search": {"location": {"mode": "any"}}})[1]["search"]["location"]["mode"], "any")
        self.assertEqual(self.saved()["search"]["location_custom_backup"], SAMPLE_LOCATION)

    def test_where_the_user_can_work_is_checked(self):
        self.assertRefused({"search": {"location": {"mode": "custom"}}}, "search.location.mode")
        for mode in (None, "", "everything", 1):
            self.assertRefused({"search": {"location": {"mode": mode}}}, "search.location.mode")
        self.assertRefused({"search": {"location": {"choices": CHOICES}}}, "search.location.mode")
        self.assertRefused({"search": {"location": {"mode": "simple"}}}, "search.location.choices")
        self.assertRefused({"search": {"location": {"mode": "simple", "choices": {**CHOICES, "country": "XX"}}}},
                           "search.location.choices.country")
        self.assertRefused({"search": {"location": {"mode": "simple", "choices": {**CHOICES, "cities": ["", "x"]}}}},
                           "search.location.choices.cities[0]")
        self.assertRefused({"search": {"location": {"mode": "simple", "choices": {
            **CHOICES, "remote_home": False, "remote_region": False, "cities": []}}}}, "search.location.choices")
        self.assertRefused({"search": {"location": {"mode": "any", "extra": 1}}}, "search.location.extra")
        self.assertRefused({"search": {"location": "Lisbon"}}, "search.location")

    def test_sources_are_switched_on_and_off(self):
        status, found = self.put({"sources": {"linkedin_apify": {"enabled": True, "ready": True}}})
        self.assertEqual(found["sources"]["linkedin_apify"], {"enabled": True, "ready": False},
                         "a source can be switched on before its key is saved; ready cannot be sent")
        self.assertEqual(self.put({"sources": {"linkedin_apify": {}}})[0], 200)
        self.assertRefused({"sources": {"linkedin_apify": {"enabled": "yes"}}}, "sources.linkedin_apify.enabled")
        self.assertRefused({"sources": {"wellfound": {"enabled": True}}}, "sources.wellfound")
        self.assertRefused({"sources": {"boards": True}}, "sources.boards")
        self.assertRefused({"sources": {"boards": {"enabled": True, "pages": 3}}}, "sources.boards.pages")
        self.assertRefused({"sources": []}, "sources")

    def test_the_personal_data(self):
        status, found = self.put({"personal": {"fields": [{"label": "  Name ", "value": " Alex Example "}]}})
        self.assertEqual(found["personal"]["fields"], [{"label": "Name", "value": "Alex Example", "display": ""}])
        self.assertEqual(self.saved()["profile"]["fields"], [{"label": "Name", "value": "Alex Example"}])
        cases = [({"fields": "x"}, "personal.fields"), ({"fields": [{"label": "A", "value": "b"}] * 51}, "personal.fields"),
                 ({"fields": ["x"]}, "personal.fields[0]"),
                 ({"fields": [FIELDS[0], {"value": "b"}]}, "personal.fields[1].label"),
                 ({"fields": [{"label": " ", "value": "b"}]}, "personal.fields[0].label"),
                 ({"fields": [{"label": "A" * 101, "value": "b"}]}, "personal.fields[0].label"),
                 ({"fields": [{"label": "A", "value": ""}]}, "personal.fields[0].value"),
                 ({"fields": [{"label": "A", "value": 5}]}, "personal.fields[0].value"),
                 ({"fields": [{"label": "A", "value": "b" * 2001}]}, "personal.fields[0].value"),
                 ({"fields": [{"label": "A", "value": "b", "display": None}]}, "personal.fields[0].display"),
                 ({"fields": [{"label": "A", "value": "b", "secret": True}]}, "personal.fields[0].secret"),
                 ({"name": "Alex"}, "personal.name")]
        for body, field in cases:
            self.assertRefused({"personal": body}, field)
        self.assertEqual(self.put({"personal": {}})[0], 200, "nothing to change")

    def test_the_excluded_companies(self):
        status, found = self.put({"excluded_companies": [{"name": " Acme Example ", "reason": " Reposts "},
                                                         {"name": "Other Example"}]})
        self.assertEqual(found["excluded_companies"], [{"name": "Acme Example", "reason": "Reposts"},
                                                       {"name": "Other Example", "reason": ""}])
        for body, field in [("Acme", "excluded_companies"), ([{"reason": "x"}], "excluded_companies[0].name"),
                            ([{"name": ""}], "excluded_companies[0].name"),
                            ([{"name": "A", "reason": 5}], "excluded_companies[0].reason"),
                            ([{"name": "A", "since": "2026"}], "excluded_companies[0].since"),
                            ([{"name": "A"}, "B"], "excluded_companies[1]")]:
            self.assertRefused({"excluded_companies": body}, field)

    def test_the_welcome_guide_is_finished_or_shown_again(self):
        status, found = self.put({"setup": {"completed": True}})
        self.assertEqual(found["setup"], {"completed_at": NOW.isoformat(timespec="seconds"), "show_welcome": False})
        status, found = self.put({"setup": {"completed": False}})
        self.assertEqual(found["setup"], {"completed_at": None, "show_welcome": True})
        self.assertRefused({"setup": {"completed": "yes"}}, "setup.completed")
        self.assertRefused({"setup": {"completed_at": "2026-01-01T00:00:00Z", "autostart_offered": True}},
                           "setup.autostart_offered")
        # What the page was shown can be sent back
        self.assertEqual(self.put({"setup": {"completed_at": "anything", "show_welcome": False}})[0], 200)
        self.assertIsNone(self.get()["setup"]["completed_at"])

    def test_nothing_is_written_if_any_part_is_wrong(self):
        self.put({"search": {"without_salary": "last"}})
        self.assertRefused({"search": {"without_salary": "hide", "max_age_hours": 24},
                            "personal": {"fields": FIELDS}, "setup": {"completed": True},
                            "excluded_companies": [{"name": ""}]}, "excluded_companies[0].name")
        self.assertRefused({"search": {"location": {"mode": "simple", "choices": CHOICES}, "min_salary": "lots"}},
                           "search.min_salary")
        self.assertEqual(self.get()["search"]["without_salary"], "last")
        self.assertEqual(self.get()["search"]["location"]["mode"], "any")

    def test_what_cannot_be_changed_is_let_through_and_what_is_unknown_is_not(self):
        self.assertEqual(self.put({"data_folder": "/elsewhere",
                                   "search": {"max_roles": 99, "max_age_choices": [1]}})[0], 200)
        self.assertEqual(Path(self.get()["data_folder"]).expanduser(), paths.data_dir())
        self.assertEqual(self.get()["search"], NO_FILTERS)
        for body, field in [({"ai": {}}, "ai"), ({"server": {"port": 1}}, "server"), ({"search": {"roles": []}},
                            "search.roles"), ({"search": []}, "search"), ({"setup": None}, "setup"),
                            ({"search": {"location": {"mode": "any", "summary": {}, "built": 1}}},
                             "search.location.built")]:
            self.assertRefused(body, field)

    def test_how_many_roles_are_searched_is_what_a_sync_makes_of_the_setting(self):
        for written, searched in ((3, 3), ("many", 15), (0, 15)):
            self.configure(search={"max_roles": written})
            self.assertEqual(self.get()["search"]["max_roles"], searched, written)

    def test_settings_that_cannot_be_read_are_not_written_over(self):
        paths.ensure_private_dir(paths.data_dir())
        paths.config_file().write_text("{not json", "utf-8")
        config.reset_cache()
        self.assertEqual(self.put({"search": {"without_salary": "hide"}}),
                         (500, error("config_unreadable", file="config.json")))
        self.assertEqual(paths.config_file().read_text("utf-8"), "{not json")


class WelcomeTest(SettingsCase):
    """The guide is only for a new installation: one that is in use never sees it."""

    def show(self):
        return self.get()["setup"]["show_welcome"]

    def test_a_new_installation(self):
        self.assertTrue(self.show())
        store.put(api_settings_v1.APPLICATIONS, "[]")
        self.assertTrue(self.show(), "an empty list of applications")
        store.put(api_settings_v1.APPLICATIONS, "  ")
        self.assertTrue(self.show())

    def test_with_applications(self):
        store.put(api_settings_v1.APPLICATIONS, json.dumps([{"id": "a1", "empresa": "Acme Example"}]))
        self.assertFalse(self.show())

    def test_applications_that_cannot_be_read_count_as_some(self):
        store.put(api_settings_v1.APPLICATIONS, "[{not json")
        self.assertFalse(self.show())

    def test_after_a_sync(self):
        jsonstore.write(paths.state_file(paths.OFFERS), last_sync())
        self.assertFalse(self.show())

    def test_a_sync_file_that_cannot_be_read_counts_as_a_sync(self):
        paths.state_file(paths.OFFERS).parent.mkdir(parents=True, exist_ok=True)
        paths.state_file(paths.OFFERS).write_text("{cut", "utf-8")
        self.assertFalse(self.show())
        jsonstore.write(paths.state_file(paths.OFFERS), {})
        self.assertTrue(self.show(), "an empty file: no sync yet")

    def test_once_finished_or_skipped(self):
        self.configure(setup={"completed_at": "2026-03-01T10:00:00+01:00"})
        self.assertFalse(self.show())
        self.configure(setup={"completed_at": ""})
        self.assertTrue(self.show())


class CountriesTest(ApiCase):
    def ask(self, query):
        from listlark.server import handler
        function, params = handler.find_route(api_v1.routes(), "GET", "/api/v1/countries")
        return function(handler.Request("GET", "/api/v1/countries", params, query, {}, {}))

    def test_named_and_sorted_in_the_language_asked_for(self):
        status, found = self.ask({"language": "es"})
        self.assertEqual(status, 200)
        self.assertEqual(found, {"countries": places.countries("es")})
        self.assertIn({"code": "ES", "name": "España", "region": "europe"}, found["countries"])
        self.assertEqual(self.ask({})[1], {"countries": places.countries("en")})
        self.assertEqual(self.ask({"language": "de"})[1], {"countries": places.countries("de")})
        self.assertEqual(self.ask({"language": "<script>"})[1], {"countries": places.countries("en")})


class BootTest(ApiCase):
    def test_the_page_starts_with_the_search_settings_and_the_welcome_guide(self):
        self.configure(search={"without_salary": "hide", "min_salary": SALARY, "location": places.build_profile(CHOICES),
                               "location_choices": CHOICES})
        settings = api_v1.boot()["settings"]
        found = ask("GET", "/api/v1/settings")[1]
        self.assertEqual(settings, {"max_age_hours": 168, "search": found["search"], "setup": found["setup"],
                                    "schedule": found["schedule"]})


class ThroughTheServerTest(ServerCase):
    def test_only_the_page_itself_may_change_the_settings(self):
        body = {"search": {"without_salary": "hide"}, "setup": {"completed": True}}
        for headers in (None, {"Origin": "https://evil.example", "X-Listlark-Request": "1"},
                        {"Origin": self.origin}, {"X-Listlark-Request": "1", "Sec-Fetch-Site": "cross-site"}):
            status, _, answer = self.request("PUT", "/api/v1/settings", headers, body)
            self.assertEqual((status, answer), (403, error("forbidden")), headers)
        self.assertFalse(paths.config_file().exists())
        status, _, answer = self.request("PUT", "/api/v1/settings", self.own(), body)
        self.assertEqual(status, 200)
        self.assertEqual(answer["search"]["without_salary"], "hide")
        self.assertEqual(self.request("GET", "/api/v1/settings")[2], answer)

    def test_the_answers_hold_no_secret_and_no_path_of_the_account(self):
        config.set_secret("apify_token", TOKEN)
        config.set_secret("email", {"account": ACCOUNT, "password": PASSWORD})
        with mock.patch.object(Path, "home", return_value=self.data_dir.parent):
            for path in ("/api/v1/settings", "/api/v1/countries?language=de"):
                status, _, answer = self.request("GET", path)
                self.assertEqual(status, 200)
                for secret in (TOKEN, ACCOUNT, PASSWORD, str(self.data_dir)):
                    self.assertNotIn(secret, json.dumps(answer), path)

    def test_a_long_list_of_companies_fits_but_not_more_than_that(self):
        companies = [{"name": f"Example Company {i}", "reason": "x" * 100} for i in range(4000)]
        status, _, answer = self.request("PUT", "/api/v1/settings", self.own(), {"excluded_companies": companies})
        self.assertEqual((status, len(answer["excluded_companies"])), (200, 4000))
        too_big = {"personal": {"fields": [{"label": "A", "value": "b" * 2000}] * 50},
                   "excluded_companies": [{"name": "c" * 200, "reason": "r" * 500}] * 2000}
        self.assertEqual(self.request("PUT", "/api/v1/settings", self.own(), too_big)[:3:2],
                         (400, error("bad_request")))
