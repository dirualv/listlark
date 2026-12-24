import logging
import re
import unittest
from unittest import mock

from listlark.errors import ListlarkError
from listlark.offers import location

from .support import SAMPLE_LOCATION, DataDirCase


def result(locations=(), work_mode="", title="Staff Nurse", description="", countries=()):
    """What a site reader returns, as far as the location goes."""
    return {"title": title, "locations": list(locations), "countries": list(countries), "work_mode": work_mode,
            "description": description}


class WithProfile(DataDirCase):
    """Someone who works from Portugal: on site only in Lisbon or Porto, remote from Portugal, Europe or anywhere."""

    def setUp(self):
        super().setUp()
        self.configure(search={"location": SAMPLE_LOCATION})

    def fits(self, expected, **fields):
        self.assertEqual(location.classify(result(**fields)), expected)


class ProfileTest(DataDirCase):
    def test_there_is_no_profile_by_default(self):
        self.assertIsNone(location.profile())

    def test_the_profile_is_the_setting(self):
        self.configure(search={"location": SAMPLE_LOCATION})
        self.assertEqual(location.profile(), SAMPLE_LOCATION)

    def test_an_empty_or_wrong_setting_is_no_profile(self):
        self.configure(search={"location": {}})
        self.assertIsNone(location.profile())
        self.configure(search={"location": "Lisbon"})
        self.assertIsNone(location.profile())
        self.assertEqual(location.classify(result(["Berlin"], "onsite")), ("yes", ""))


class CountryNamesTest(WithProfile):
    def test_country_label(self):
        self.assertEqual(location.country_label("PT"), "Portugal")
        self.assertEqual(location.country_label("DE"), "Germany")
        for other in ("Portugal", "pt", "ZZ", ""):
            self.assertEqual(location.country_label(other), other)
        self.assertEqual(location.country_label(None), "")

    def test_the_label_of_the_profile_comes_first(self):
        self.configure(search={"location": {"home_label": "Portugal continental"}})
        self.assertEqual(location.country_label("PT"), "Portugal continental")
        self.assertEqual(location.country_label("DE"), "Germany")


class ZonesTest(WithProfile):
    def test_home(self):
        for place in ("Portugal", "Lisbon", "Braga, Portugal", "Remote - Portugal", "Lisboa", "Coimbra (Hybrid)"):
            self.assertEqual(location.zones(place), {"home"}, place)

    def test_the_country_code_counts_only_in_capitals(self):
        self.assertEqual(location.zones("Remote, PT"), {"home"})
        self.assertEqual(location.zones("Braga, PT"), {"home"})
        self.assertEqual(location.zones("Remote, pt"), {"other"})

    def test_region_and_world(self):
        self.assertEqual(location.zones("Remote - EMEA"), {"region"})
        self.assertEqual(location.zones("Europe"), {"region"})
        self.assertEqual(location.zones("Worldwide"), {"world"})
        self.assertEqual(location.zones("Anywhere in the world"), {"world", "other"})
        self.assertEqual(location.zones("Portugal or anywhere in Europe"), {"home", "region", "world"})

    def test_other_places(self):
        self.assertEqual(location.zones("Berlin, Germany"), {"other"})
        self.assertEqual(location.zones("Anywhere in the USA"), {"world", "other"})
        self.assertEqual(location.zones("Europe or Canada"), {"region", "other"})

    def test_a_part_of_the_region_without_the_home_country_is_another_place(self):
        self.assertEqual(location.zones("Eastern Europe"), {"other"})
        self.assertEqual(location.zones("Remote - CEE"), {"other"})
        self.assertEqual(location.zones("Central Europe or Portugal"), {"home", "other"})

    def test_words_that_are_not_places(self):
        for place in ("Remote", "Hybrid", "Fully remote", "Flexible locations", "", None, "On-site only"):
            self.assertEqual(location.zones(place), set(), place)

    def test_a_range_of_utc_offsets(self):
        self.assertIn("region", location.zones("UTC-3 to UTC+3"))
        self.assertIn("region", location.zones("GMT+1"))
        self.assertIn("region", location.zones("GMT -1"))
        self.assertNotIn("region", location.zones("UTC+5 to UTC+8"))
        self.assertIn("other", location.zones("UTC+5 to UTC+8"))
        self.assertNotIn("region", location.zones("UTC -8 to -5"))
        self.assertNotIn("region", location.zones("GMT+2"))

    def test_works(self):
        self.assertTrue(location.works({"home"}))
        self.assertTrue(location.works({"region", "other"}))
        self.assertTrue(location.works({"world"}))
        self.assertFalse(location.works({"world", "other"}))
        self.assertFalse(location.works({"other"}))
        self.assertFalse(location.works(set()))


class PiecesTest(unittest.TestCase):
    def test_places_are_split(self):
        self.assertEqual(location.pieces(["Remote - Portugal; Berlin or Paris"]),
                         ["Remote - Portugal", "Berlin", "Paris"])
        self.assertEqual(location.pieces(["Rome / Milan", "Oslo | Bergen", "Kyiv · Lviv • Odesa", "Nice\nLyon"]),
                         ["Rome", "Milan", "Oslo", "Bergen", "Kyiv", "Lviv", "Odesa", "Nice", "Lyon"])
        self.assertEqual(location.pieces(["Rome and Milan"]), ["Rome", "Milan"])

    def test_repeats_and_blanks_are_dropped(self):
        self.assertEqual(location.pieces(["Rome; Rome", None, "", " ; ", "Rome", 7]), ["Rome", "7"])
        self.assertEqual(location.pieces([]), [])

    def test_words_are_not_cut(self):
        self.assertEqual(location.pieces(["Portland, Oregon"]), ["Portland, Oregon"])


class TitleZoneTest(WithProfile):
    def zone(self, title):
        return location._title_zone(title, location._load())

    def test_zones_of_a_title(self):
        self.assertEqual(self.zone("Staff Nurse (Porto)"), "home")
        self.assertEqual(self.zone("Staff Nurse - EMEA"), "region")
        self.assertEqual(self.zone("Staff Nurse, Worldwide"), "region")
        self.assertEqual(self.zone("Work from anywhere: Staff Nurse"), "region")
        self.assertEqual(self.zone("Staff Nurse - Canada"), "other")
        self.assertEqual(self.zone("Staff Nurse (US)"), "other")
        self.assertEqual(self.zone("Staff Nurse, U.S. only"), "other")
        self.assertEqual(self.zone("Staff Nurse"), "")
        self.assertEqual(self.zone("Join us as a Staff Nurse"), "")

    def test_a_part_of_the_region_is_not_the_region(self):
        self.assertEqual(self.zone("Staff Nurse - Eastern Europe"), "")
        self.assertEqual(self.zone("Staff Nurse - Eastern Europe (Canada)"), "other")


class WorkModeFromDescriptionTest(unittest.TestCase):
    def test_remote(self):
        for text in ("this is a fully remote position", "we are a remote-first company", "#li-remote",
                     "you will work fully remotely", "100% remote", "a fully distributed team"):
            self.assertEqual(location.work_mode_from_description(text), "remote", text)

    def test_hybrid(self):
        for text in ("#li-hybrid", "three days a week in the office", "the office is open two days per week",
                     "this is an in-person role", "on-site in our clinic", "hybrid model",
                     "2 days a week from home", "2 tage pro woche im home office"):
            self.assertEqual(location.work_mode_from_description(text), "hybrid", text)

    def test_both_or_neither_say_nothing(self):
        self.assertEqual(location.work_mode_from_description("hybrid or remote, you choose"), "")
        self.assertEqual(location.work_mode_from_description("fully remote, with an on-site week every quarter"), "")
        self.assertEqual(location.work_mode_from_description("2 dias de teletrabajo a la semana"), "")
        self.assertEqual(location.work_mode_from_description("we care for patients"), "")
        self.assertEqual(location.work_mode_from_description(""), "")

    def test_what_a_description_denies_does_not_count(self):
        for text in ("please note that this is not a remote position.", "this isn't a remote role",
                     "this is not a fully remote job", "there is no remote work.", "we do not offer remote work",
                     "we are unable to offer remote work at this time", "you cannot work remotely", "a non-remote job",
                     "unfortunately remote work is not possible for this role.", "remote work isn’t an option",
                     "remote work for this role is not currently available", "we don't offer hybrid or remote work",
                     "it is not possible to work remotely in this role", "remote work is unfortunately not possible",
                     "remote work: not available", "remote work options are not available",
                     "we do not permit remote work", "no se ofrece teletrabajo.", "puesto sin opcion de teletrabajo.",
                     "el teletrabajo no es posible", "no existe la posibilidad de teletrabajo",
                     "no contamos con teletrabajo", "el puesto no tiene teletrabajo", "no es un puesto 100% remoto",
                     "keine 100% remote stelle", "100% remote ist leider nicht moglich"):
            self.assertEqual(location.work_mode_from_description(text), "", text)
        self.assertEqual(location.work_mode_from_description("not a remote position: 3 days a week in the office"),
                         "hybrid")
        self.assertEqual(location.work_mode_from_description("fully remote: this is not a hybrid role"), "remote")
        self.assertEqual(location.work_mode_from_description("fully remote. you will run our hybrid cloud"), "remote")

    def test_a_negative_about_something_else_does_not_count(self):
        for text in ("no commute, fully remote", "we have no office and work remotely", "no office - fully remote",
                     "no night shifts fully remote", "fully remote no experience required",
                     "fully remote relocation is not offered", "a remote role and sponsorship is not available",
                     "sponsorship is not available remote position", "relocation is not offered remote position",
                     "not just a remote position", "not your typical remote job", "sin oficina: teletrabajo",
                     "no matter where you live, this is a remote role", "if you are not local you can work remotely"):
            self.assertEqual(location.work_mode_from_description(text), "remote", text)

    def test_what_is_denied_only_to_somebody_elsewhere_counts(self):
        for text in ("this remote position is not available to residents of texas",
                     "remote work is not allowed from outside spain", "you cannot work remotely outside the country",
                     "we are unable to offer remote work in the following states",
                     "el teletrabajo no esta disponible fuera de espana"):
            self.assertEqual(location.work_mode_from_description(text), "remote", text)


class ClassifyOnSiteTest(WithProfile):
    def test_a_job_that_is_said_not_to_be_remote_is_an_office_job(self):
        for text in ("This is not a remote position.", "Remote work in Portugal is not possible for this role.",
                     "This job cannot be done remote from Portugal."):
            for mode in ("", "onsite"):
                self.fits(("no", "not_in_target_cities"), locations=["Braga, Portugal"], work_mode=mode,
                          description=text)
        self.fits(("yes", ""), locations=["Braga, Portugal"], description="This is a remote position.")
        self.fits(("no", "not_in_target_cities"), locations=["Braga, Portugal"], title="Remote Sensing Analyst")

    def test_a_target_city_always_fits(self):
        self.fits(("yes", ""), locations=["Lisbon, Portugal"], work_mode="onsite")
        self.fits(("yes", ""), locations=["Berlin; Porto"], work_mode="hybrid")
        self.fits(("yes", ""), locations=["Lisboa"], title="Staff Nurse (US)")

    def test_the_bare_country_may_be_any_city(self):
        self.fits(("maybe", "check_city_in_home"), locations=["Portugal"], work_mode="hybrid")
        self.fits(("maybe", "check_city_in_home"), locations=["Berlin", "Hybrid - Portugal"], work_mode="onsite")

    def test_another_place_with_the_country_in_the_title(self):
        self.fits(("maybe", "title_mentions_home"), locations=["Berlin"], work_mode="onsite",
                  title="Staff Nurse (Portugal)")

    def test_another_city_of_the_country_with_a_remote_option_in_the_description(self):
        self.fits(("maybe", "check_remote_from_home"), locations=["Braga"], work_mode="hybrid",
                  description="This job can also be done remote from Portugal.")

    def test_anywhere_else_does_not_fit(self):
        self.fits(("no", "not_in_target_cities"), locations=["Berlin"], work_mode="onsite")
        self.fits(("no", "not_in_target_cities"), locations=["Braga"], work_mode="hybrid")
        self.fits(("no", "not_in_target_cities"), locations=["Europe"], work_mode="onsite")
        self.fits(("no", "not_in_target_cities"), locations=[], work_mode="onsite")

    def test_hybrid_said_by_the_location_or_the_description(self):
        self.fits(("no", "not_in_target_cities"), locations=["Berlin (Hybrid)"])
        self.fits(("no", "not_in_target_cities"), locations=["Berlin"],
                  description="We meet three days a week in the office.")


class ClassifyRemoteTest(WithProfile):
    def test_remote_from_home_the_region_or_the_world(self):
        self.fits(("yes", ""), locations=["Portugal"], work_mode="remote")
        self.fits(("yes", ""), locations=["Braga; Berlin"], work_mode="remote")
        self.fits(("yes", ""), locations=["Remote - EMEA"])
        self.fits(("yes", ""), locations=["Remote (Worldwide)"])
        self.fits(("yes", ""), locations=["Berlin", "Remote - Europe"])

    def test_remote_from_a_country_the_site_lists(self):
        self.fits(("yes", ""), locations=[], work_mode="remote", countries=["Portugal", "Brazil"])
        self.fits(("yes", ""), locations=["Remote"], countries=["Europe"])

    def test_worldwide_but_the_title_names_another_place(self):
        self.fits(("no", "title_other_region"), locations=["Worldwide"], work_mode="remote", title="Staff Nurse (USA)")
        self.fits(("yes", ""), locations=["Europe"], work_mode="remote", title="Staff Nurse (USA)")

    def test_remote_somewhere_else(self):
        self.fits(("no", "remote_not_from_home"), locations=["Remote - Brazil"])
        self.fits(("no", "remote_not_from_home"), locations=["Brazil"], work_mode="remote")
        self.fits(("no", "remote_not_from_home"), locations=["Anywhere in the USA"], work_mode="remote")
        self.fits(("no", "remote_not_from_home"), locations=["Eastern Europe"], work_mode="remote")

    def test_remote_somewhere_else_but_the_title_names_home_or_the_region(self):
        self.fits(("maybe", "title_mentions_home_or_region"), locations=["Remote - Brazil"], title="Staff Nurse - EMEA")
        self.fits(("maybe", "title_mentions_home_or_region"), locations=["Brazil"], work_mode="remote",
                  title="Staff Nurse (Portugal)")

    def test_remote_somewhere_else_with_an_office_at_home(self):
        self.fits(("maybe", "check_remote_from_home"), locations=["Braga", "Remote - Brazil"])

    def test_a_bare_remote_with_the_place_in_the_title(self):
        self.fits(("yes", ""), locations=["Remote"], title="Staff Nurse (Europe)")
        self.fits(("yes", ""), locations=[], work_mode="remote", title="Staff Nurse - Portugal")
        self.fits(("no", "remote_not_from_home"), locations=["Remote"], title="Staff Nurse - Canada")

    def test_a_bare_remote_with_the_place_in_the_description(self):
        self.fits(("yes", ""), locations=["Remote"], description="We hire candidates based in Portugal.")
        self.fits(("yes", ""), locations=["Remote"], description="Remote (Europe). Great team.")
        self.fits(("yes", ""), locations=["Remote"], description="You can work from anywhere.")
        self.fits(("yes", ""), locations=[], work_mode="remote", description="Live anywhere in the world!")

    def test_a_bare_remote_that_the_description_keeps_for_other_places(self):
        self.fits(("no", "remote_not_from_home"), locations=["Remote"],
                  description="You must be based in the United States.")
        self.fits(("no", "remote_not_from_home"), locations=["Remote"], description="This role is US-based.")
        self.fits(("no", "remote_not_from_home"), locations=["Remote"],
                  description="You must be authorized to work in Canada.")
        # one sentence for, one against: against wins
        self.fits(("no", "remote_not_from_home"), locations=["Remote"],
                  description="Work from anywhere. Remote (USA) only.")

    def test_a_bare_remote_that_says_nothing_more(self):
        self.fits(("no", "remote_region_unspecified"), locations=["Remote"])
        self.fits(("no", "remote_region_unspecified"), locations=[], work_mode="remote",
                  description="We care for patients. Our clinics are in Lisbon and Berlin.")

    def test_the_description_fits_but_the_listed_countries_are_elsewhere(self):
        description = "We hire candidates based in Europe."
        self.fits(("maybe", "description_mentions_home"), locations=[], work_mode="remote", countries=["Brazil"],
                  description=description)
        self.fits(("yes", ""), locations=[], work_mode="remote", countries=["Germany"], description=description)

    def test_remote_said_only_by_the_description(self):
        self.fits(("yes", ""), locations=[],
                  description="This is a fully remote position, for people based in Portugal.")
        self.fits(("no", "remote_not_from_home"), locations=["Berlin"], description="This is a fully remote position.")

    def test_a_range_of_utc_offsets(self):
        self.fits(("yes", ""), locations=["Remote (UTC-1 to UTC+3)"])
        self.fits(("no", "remote_not_from_home"), locations=["Remote (UTC+5 to UTC+8)"])

    def test_working_hours_of_the_region_are_an_optional_hint(self):
        description = "We keep WET working hours."
        self.fits(("no", "remote_region_unspecified"), locations=["Remote"], description=description)
        self.configure(search={"location": {"region_hours": r"\b(?:wet|european) (?:working )?hours\b"}})
        self.fits(("yes", ""), locations=["Remote"], description=description)


class ClassifyUnknownModeTest(WithProfile):
    def test_the_region_or_the_world_is_not_an_office(self):
        self.fits(("yes", ""), locations=["Europe"])
        self.fits(("yes", ""), locations=["Berlin", "EMEA"])
        self.fits(("yes", ""), locations=["Worldwide"])

    def test_the_bare_country_does_not_say_if_it_is_remote(self):
        self.fits(("maybe", "remote_unspecified"), locations=["Portugal"])

    def test_another_city_of_the_country(self):
        self.fits(("no", "not_in_target_cities"), locations=["Braga"])
        self.fits(("no", "not_in_target_cities"), locations=["Faro, Portugal"])

    def test_another_place(self):
        self.fits(("no", "not_in_target_cities"), locations=["Berlin"])
        self.fits(("no", "not_in_target_cities"), locations=["Europe - Canada"])
        self.fits(("yes", ""), locations=["Europe or Canada"])
        self.fits(("maybe", "title_mentions_home"), locations=["Berlin"], title="Staff Nurse for our Porto clinic")

    def test_no_place_at_all(self):
        self.fits(("no", "location_unspecified"), locations=[])
        self.fits(("no", "location_unspecified"), locations=["", None])
        self.fits(("no", "location_unspecified"), locations=["Flexible"])


class DisplayTest(WithProfile):
    def test_the_places_that_matter_come_first(self):
        self.assertEqual(location.display_locations(result(["Berlin", "Worldwide", "Europe", "Braga", "Porto"])),
                         ["Porto", "Braga", "Worldwide", "Europe", "Berlin"])

    def test_remote_is_not_repeated_in_the_places(self):
        d = result(["Portugal (Remote)", "Remote - Berlin", "Fully remote in Europe", "Remote", "(Paris)",
                    "100% Remote"])
        self.assertEqual(location.display_locations(d), ["Portugal", "Europe", "Berlin", "Paris"])

    def test_places_are_not_repeated_and_the_ones_that_matter_come_first(self):
        d = result(["Berlin", "Remote - Europe", "Braga", "Berlin", "Lisbon", "Oslo"])
        self.assertEqual(location.display_locations(d), ["Lisbon", "Braga", "Europe", "Berlin", "Oslo"])

    def test_a_place_that_says_it_is_not_remote(self):
        self.assertEqual(location.display_locations(result(["Porto (not remote)", "Lisbon (remote)", "Braga, non-remote"])),
                         ["Porto (not remote)", "Lisbon", "Braga, non-remote"])

    def test_without_places_the_countries_are_shown(self):
        self.assertEqual(location.display_locations(result(["Remote"], countries=["Brazil", "Portugal", "", "Brazil"])),
                         ["Portugal", "Brazil"])
        self.assertEqual(location.display_locations(result([], countries=[])), [])
        self.assertEqual(location.display_locations(result(["Oslo"], countries=["Portugal"])), ["Oslo"])

    def test_the_list_is_not_cut(self):
        places = ["Oslo", "Rome", "Paris", "Vienna", "Porto"]
        self.assertEqual(location.display_locations(result(places)), ["Porto", "Oslo", "Rome", "Paris", "Vienna"])


class WithoutProfileTest(DataDirCase):
    def test_everything_fits(self):
        for d in (result(["Berlin"], "onsite"), result(["Remote - Brazil"]), result([]), result(["Remote"], title=None),
                  result(["Anywhere in the USA"], "remote", title="Staff Nurse (US)")):
            self.assertEqual(location.classify(d), ("yes", ""))

    def test_zones_only_tell_the_world_from_a_place(self):
        self.assertEqual(location.zones("Remote - Worldwide"), {"world"})
        self.assertEqual(location.zones("Lisbon, Portugal"), {"other"})
        self.assertEqual(location.zones("Remote - EMEA"), {"other"})
        self.assertEqual(location.zones("Anywhere in the USA"), {"world", "other"})
        self.assertEqual(location.zones("UTC-3 to UTC+3"), {"other"})
        self.assertEqual(location.zones("Remote"), set())

    def test_the_places_that_matter_come_first(self):
        d = result(["Berlin", "Anywhere", "Lisbon"])
        self.assertEqual(location.display_locations(d), ["Anywhere", "Berlin", "Lisbon"])

    def test_countries_are_named_all_the_same(self):
        self.assertEqual(location.country_label("PT"), "Portugal")
        self.assertEqual(location.country_label(None), "")


class PartialProfileTest(DataDirCase):
    def test_a_profile_with_only_target_cities(self):
        self.configure(search={"location": {"target_cities": r"\b(?:lisbon|porto)\b"}})
        self.assertEqual(location.classify(result(["Lisbon"], "onsite")), ("yes", ""))
        self.assertEqual(location.classify(result(["Berlin"], "onsite")), ("no", "not_in_target_cities"))
        self.assertEqual(location.classify(result(["Remote - Worldwide"])), ("yes", ""))
        self.assertEqual(location.classify(result(["Remote"])), ("no", "remote_region_unspecified"))
        self.assertEqual(location.classify(result(["Remote"], description="You can work from anywhere.")), ("yes", ""))
        self.assertEqual(location.display_locations(result(["Berlin", "Porto"])), ["Porto", "Berlin"])
        self.assertEqual(location.country_label("PT"), "Portugal")

    def test_the_generic_patterns_can_be_replaced(self):
        self.configure(search={"location": {"target_cities": r"\blisbon\b", "world": r"\bplanet\b",
                                            "remote": r"\bfrom home\b", "filler": r"\b(?:from|home|the|whole)\b"}})
        self.assertEqual(location.zones("From home - the whole planet"), {"world"})
        self.assertEqual(location.zones("Worldwide"), {"other"})
        self.assertEqual(location.classify(result(["From home - the whole planet"])), ("yes", ""))

    def test_the_profile_is_read_every_time(self):
        self.assertEqual(location.classify(result(["Berlin"], "onsite")), ("yes", ""))
        self.configure(search={"location": SAMPLE_LOCATION})
        self.assertEqual(location.classify(result(["Berlin"], "onsite")), ("no", "not_in_target_cities"))
        self.configure(search={"location": {"target_cities": r"\b(?:lisbon|porto|berlin)\b"}})
        self.assertEqual(location.classify(result(["Berlin"], "onsite")), ("yes", ""))


class BrokenPatternsTest(DataDirCase):
    """The profile is written by hand, and in JSON, where a regular expression is easy to get wrong."""

    def setUp(self):
        super().setUp()
        logger = logging.getLogger("listlark.offers.location")
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.CRITICAL)

    def broken(self, **changes):
        self.configure(search={"location": None})
        self.configure(search={"location": {**SAMPLE_LOCATION, **changes}})

    def invalid_key(self):
        with self.assertRaises(ListlarkError) as raised:
            location.check_profile()
        self.assertEqual(raised.exception.code, "location_profile_invalid")
        self.assertEqual(list(raised.exception.params), ["key"])
        return raised.exception.params["key"]

    def test_a_good_profile_or_none_passes_the_check(self):
        location.check_profile()
        self.configure(search={"location": SAMPLE_LOCATION})
        location.check_profile()
        self.configure(search={"location": {"target_cities": r"\blisbon\b"}})
        location.check_profile()

    def test_the_check_names_the_key_that_does_not_compile(self):
        for key in ("target_cities", "home", "remote_in_home", "region", "region_partial", "region_countries",
                    "region_hours", "other_places_in_title", "world", "remote", "filler", "home_name", "here", "there"):
            self.broken(**{key: "(unbalanced"})
            self.assertEqual(self.invalid_key(), key)

    def test_a_fragment_that_only_breaks_the_pattern_it_goes_into(self):
        # Valid on its own, but not in the middle of another pattern
        self.broken(here="portugal(?i)")
        self.assertEqual(self.invalid_key(), "here")
        self.broken(there="x)|(y")
        self.assertEqual(self.invalid_key(), "there")

    def test_the_first_broken_key_is_the_one_reported(self):
        self.broken(filler="(", region="(", home="[")
        self.assertEqual(self.invalid_key(), "home")

    def test_values_that_are_not_text_are_ignored(self):
        self.broken(region_hours=5, home_name=None, utc_window="x")
        location.check_profile()
        self.assertEqual(location.classify(result(["Lisbon"], "onsite")), ("yes", ""))

    def test_nothing_else_ever_raises_because_of_a_broken_pattern(self):
        offers = [result(["Lisbon"], "onsite"), result(["Remote - Portugal"]), result(["Remote"], description="work "
                  "from anywhere in Portugal"), result(["Berlin"], "hybrid", title="Nurse (Portugal)"),
                  result(["Portugal"], "onsite"), result(["Remote - EMEA", "UTC+1"], "remote", countries=["PT", "DE"]),
                  result([], title="Nurse - Europe"), result(["Porto, PT"], "")]
        for key in ("target_cities", "home", "remote_in_home", "region", "region_partial", "region_countries",
                    "region_hours", "other_places_in_title", "world", "remote", "filler", "home_name", "here", "there"):
            self.broken(**{key: "(unbalanced"})
            for d in offers:
                fit, reason = location.classify(d)
                self.assertIn(fit, ("yes", "maybe", "no"), key)
                location.display_locations(d)
                for place in d["locations"]:
                    location.zones(place)
            location.country_label("PT")

    def test_a_broken_pattern_matches_nothing(self):
        self.broken(target_cities="(")
        self.assertEqual(location.classify(result(["Lisbon"], "onsite")), ("no", "not_in_target_cities"))
        self.broken(filler="(")             # nothing is filler: every other word is a place
        self.assertEqual(location.zones("Remote - Portugal"), {"home", "other"})
        self.broken(home_name="(")
        self.assertEqual(location.classify(result(["Portugal"], "onsite")), ("no", "not_in_target_cities"))


class CompiledOnceTest(DataDirCase):
    def test_the_patterns_are_compiled_once_for_each_profile(self):
        self.configure(search={"location": SAMPLE_LOCATION})
        location.classify(result(["Lisbon"]))
        with mock.patch.object(re, "compile", side_effect=AssertionError("compiled again")):
            for _ in range(50):
                self.assertEqual(location.classify(result(["Remote - Portugal"])), ("yes", ""))
                self.assertEqual(location.zones("Remote - Worldwide"), {"world"})
        # A profile that says something else is another profile
        self.configure(search={"location": {"target_cities": r"\bberlin\b"}})
        self.assertEqual(location.classify(result(["Berlin"], "onsite")), ("yes", ""))
        self.assertEqual(location.classify(result(["Lisbon"], "onsite")), ("no", "not_in_target_cities"))


if __name__ == "__main__":
    unittest.main()
