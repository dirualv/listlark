"""Where the user can work, from a few simple choices: the table of countries, the profile built for the classifier,
and what the searches are told. The classifier itself is tested in test_offers_location.py; here the profiles it is
given are the built ones, and the places are those offers typically give."""

import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

from listlark import config, paths, text
from listlark.errors import ApifyError, ListlarkError
from listlark.offers import location, places
from listlark.server import payloads_v1
from listlark.sources import google, linkedin

from .support import SAMPLE_LOCATION, DataDirCase


def result(locations=(), work_mode="", title="Staff Nurse", description="", countries=()):
    return {"title": title, "locations": list(locations), "countries": list(countries), "work_mode": work_mode,
            "description": description}


def choices(country, home=True, region=False, world=False, cities=()):
    return {"country": country, "remote_home": home, "remote_region": region, "remote_world": world,
            "cities": list(cities)}


# Every key the classifier reads (see the docstring of listlark.offers.location)
PROFILE_KEYS = {"home_code", "home_label", "home_token", "target_cities", "home", "home_name", "remote_in_home",
                "region", "region_partial", "region_countries", "region_hours", "other_places_in_title", "here",
                "there", "utc_window", "labels"}


class TableTest(unittest.TestCase):
    def test_the_same_choices_give_the_same_patterns_in_every_process(self):
        """The order of a set changes from one to the next, and other patterns are taken for another place."""
        code = ("import json; from listlark.offers.places import build_profile; "
                "home = dict(remote_home=True, remote_region=True, remote_world=True, cities=[]); "
                "print(json.dumps([build_profile({**home, 'country': c}) for c in ('ES', 'KN')]))")
        said = {subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONHASHSEED": seed}, check=True,
                               capture_output=True, cwd=paths.package_dir().parent).stdout for seed in ("1", "2", "3")}
        self.assertEqual(len(said), 1)

    def test_every_country_is_complete(self):
        codes = [c.code for c in places.COUNTRIES]
        self.assertEqual(len(codes), len(set(codes)))
        for c in places.COUNTRIES:
            self.assertRegex(c.code, r"^[A-Z]{2}$")
            self.assertIn(c.region, places.REGIONS, c.code)
            self.assertLessEqual(c.utc[0], c.utc[1], c.code)
            self.assertTrue(-12 <= c.utc[0] and c.utc[1] <= 14, c.code)
            for language in places.LANGUAGES:
                self.assertTrue(places.name(c, language).strip(), (c.code, language))
            self.assertTrue(c.language, c.code)
            self.assertIs(places.country(c.code), c)

    def test_it_holds_europe_the_americas_and_the_main_english_speaking_and_asia_pacific_countries(self):
        europe = {"AD", "AL", "AT", "BA", "BE", "BG", "BY", "CH", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GB",
                  "GR", "HR", "HU", "IE", "IS", "IT", "LI", "LT", "LU", "LV", "MC", "MD", "ME", "MK", "MT", "NL", "NO",
                  "PL", "PT", "RO", "RS", "SE", "SI", "SK", "SM", "UA"}
        americas = {"US", "CA", "MX", "GT", "HN", "SV", "NI", "CR", "PA", "CU", "DO", "PR", "JM", "CO", "VE", "EC",
                    "PE", "BO", "CL", "AR", "UY", "PY", "BR"}
        others = {"AU", "NZ", "IN", "SG", "JP", "KR", "CN", "HK", "TW", "PH", "MY", "ID", "TH", "VN", "ZA", "IL",
                  "AE", "NG", "KE", "EG"}
        self.assertLessEqual(europe | americas | others, set(places.BY_CODE))
        for code in europe:
            self.assertEqual(places.country(code).region, places.EUROPE, code)
        self.assertEqual(places.country("US").region, places.NORTH_AMERICA)
        self.assertEqual(places.country("MX").region, places.LATIN_AMERICA)
        self.assertEqual(places.country("AU").region, places.ASIA_PACIFIC)
        self.assertEqual(places.country("AE").region, places.MIDDLE_EAST_AFRICA)

    def test_codes_are_found_whatever_they_are_given_as(self):
        self.assertEqual(places.country("PT").code, "PT")
        for wrong in ("pt", "XX", "", None, 5, "Portugal"):
            self.assertIsNone(places.country(wrong), wrong)

    def test_the_list_for_the_page_is_sorted_by_name_in_its_language(self):
        for language in places.LANGUAGES:
            listed = places.countries(language)
            self.assertEqual(len(listed), len(places.COUNTRIES))
            self.assertEqual([text.norm(c["name"]) for c in listed], sorted(text.norm(c["name"]) for c in listed))
            self.assertEqual(set(listed[0]), {"code", "name", "region"})
        spanish = {c["code"]: c for c in places.countries("es")}
        self.assertEqual(spanish["ES"], {"code": "ES", "name": "España", "region": "europe"})
        self.assertEqual(spanish["DE"]["name"], "Alemania")
        german = {c["code"]: c["name"] for c in places.countries("de")}
        self.assertEqual((german["DE"], german["ES"], german["US"]), ("Deutschland", "Spanien", "Vereinigte Staaten"))
        english = {c["code"]: c["name"] for c in places.countries("en")}
        self.assertEqual((english["DE"], english["GB"]), ("Germany", "United Kingdom"))
        # Any other language: English
        self.assertEqual(places.countries("xx"), places.countries("en"))
        self.assertEqual(places.countries(None), places.countries("en"))


class CleanChoicesTest(unittest.TestCase):
    FIELD = "search.location.choices"

    def refused(self, value, field):
        with self.assertRaises(ListlarkError) as raised:
            places.clean_choices(value)
        self.assertEqual((raised.exception.code, raised.exception.params), ("invalid_value", {"field": field}))

    def test_choices_are_kept_tidy(self):
        self.assertEqual(places.clean_choices({"country": " pt ", "remote_home": True,
                                               "cities": ["  Lisbon ", "Porto", "lisbon", "Lisboa", "São  Paulo"]}),
                         {"country": "PT", "remote_home": True, "remote_region": False, "remote_world": False,
                          "cities": ["Lisbon", "Porto", "Lisboa", "São Paulo"]})
        # Any city can be named, also one the table does not know
        self.assertEqual(places.clean_choices(choices("DE", home=False, cities=["Kleinstadt am See"]))["cities"],
                         ["Kleinstadt am See"])

    def test_what_is_not_accepted_is_named(self):
        cases = [
            (None, self.FIELD), ([], self.FIELD), ("PT", self.FIELD),
            ({**choices("PT"), "extra": 1}, f"{self.FIELD}.extra"),
            ({**choices("PT"), "country": "XX"}, f"{self.FIELD}.country"),
            ({**choices("PT"), "country": None}, f"{self.FIELD}.country"),
            ({**choices("PT"), "country": 5}, f"{self.FIELD}.country"),
            ({"remote_home": True}, f"{self.FIELD}.country"),
            ({**choices("PT"), "remote_home": "yes"}, f"{self.FIELD}.remote_home"),
            ({**choices("PT"), "remote_region": 1}, f"{self.FIELD}.remote_region"),
            ({**choices("PT"), "remote_world": None}, f"{self.FIELD}.remote_world"),
            ({**choices("PT"), "cities": "Lisbon"}, f"{self.FIELD}.cities"),
            ({**choices("PT"), "cities": [f"City {i}" for i in range(places.MAX_CITIES + 1)]}, f"{self.FIELD}.cities"),
            ({**choices("PT"), "cities": ["Lisbon", 5]}, f"{self.FIELD}.cities[1]"),
            ({**choices("PT"), "cities": ["  "]}, f"{self.FIELD}.cities[0]"),
            ({**choices("PT"), "cities": ["x" * (places.MAX_CITY_LENGTH + 1)]}, f"{self.FIELD}.cities[0]"),
            ({**choices("PT"), "cities": ["Porto", "!!!"]}, f"{self.FIELD}.cities[1]"),
            # with no remote box and no city, no offer could ever fit
            (choices("PT", home=False), self.FIELD),
        ]
        for value, field in cases:
            self.refused(value, field)
        self.assertEqual(len(places.clean_choices({**choices("PT"),
                                                   "cities": [f"City {i}" for i in range(places.MAX_CITIES)]})["cities"]),
                         places.MAX_CITIES)


class BuildProfileTest(DataDirCase):
    def test_the_profile_has_what_the_classifier_reads(self):
        profile = places.build_profile(choices("PT", region=True, world=True, cities=["Lisbon", "Porto"]))
        self.assertLessEqual(PROFILE_KEYS, set(profile))
        self.assertEqual((profile["home_code"], profile["home_label"], profile["home_token"]),
                         ("PT", "Portugal", "portugal"))
        self.assertEqual(profile["labels"], {}, "the page words the messages with its own words")
        self.assertEqual(profile["from_choices"], places.BUILDER)
        self.assertTrue(places.is_built(profile))
        self.assertFalse(places.is_built(SAMPLE_LOCATION))
        self.assertFalse(places.is_built(None))
        self.assertEqual(json.loads(json.dumps(profile)), profile, "it is kept in config.json")
        self.assertEqual(places.build_profile(choices("PT", region=True, world=True, cities=["Lisbon", "Porto"])),
                         profile, "the same choices always give the same profile")
        self.configure(search={"location": profile})
        self.assertEqual(location.profile(), profile)

    def test_every_country_gives_a_profile_that_works(self):
        for c in places.COUNTRIES:
            for boxes in ((True, False, False), (False, False, False), (True, True, True)):
                profile = places.build_profile(choices(c.code, *boxes, cities=["Capital"]))
                for key, value in profile.items():
                    if isinstance(value, str) and key not in ("home_code", "home_label", "home_token"):
                        re.compile(value)
            config.update({"search": {"location": profile}}, replace=["search.location"])     # the last one
            # also a name with "and" in it, which offers that list places cut in two; but not a name that is a
            # word of another language ("Island", German for Iceland) or a city ("Granada")
            for place in (f"Remote - {c.en}", f"{c.en} (Remote)", *([f"Remote - {c.de}"] if c.code != "IS" else [])):
                self.assertEqual(location.classify(result([place])), ("yes", ""), place)
            self.assertEqual(location.classify(result(["Capital"], work_mode="onsite")), ("yes", ""), c.code)

    def test_what_is_not_wanted_is_never_recognised_as_working(self):
        only_home = places.build_profile(choices("DE"))
        self.assertEqual((only_home["region"], only_home["world"]), (places.NEVER, places.NEVER))
        self.assertNotIn("remote_wanted", only_home)
        no_remote = places.build_profile(choices("DE", home=False, cities=["Berlin"]))
        self.assertIs(no_remote["remote_wanted"], False)
        with_all = places.build_profile(choices("DE", region=True, world=True))
        self.assertNotEqual(with_all["region"], places.NEVER)
        self.assertNotIn("world", with_all, "the generic words for the whole world")

    def test_a_code_that_is_also_part_of_place_names_is_not_read_in_them(self):
        """"CA" is California in "San Francisco, CA", "IN" Indiana, "AR" Arkansas, "DE" Delaware…"""
        self.assertIs(places.build_profile(choices("CA"))["home_code_in_places"], False)
        self.assertIs(places.build_profile(choices("IN"))["home_code_in_places"], False)
        self.assertNotIn("home_code_in_places", places.build_profile(choices("PT")))

    def test_the_choices_are_checked_first(self):
        with self.assertRaises(ListlarkError):
            places.build_profile(choices("XX"))


def use(chosen):
    """Put the profile built from the choices in the settings, in the place of the one before."""
    config.update({"search": {"location": places.build_profile(chosen), "location_choices": chosen}},
                  replace=["search.location", "search.location_choices"])


class BuiltCase(DataDirCase):
    CHOICES = None

    def setUp(self):
        super().setUp()
        use(self.CHOICES)

    def check(self, cases):
        for case, expected in cases:
            given = result([case]) if isinstance(case, str) else result(**case)
            self.assertEqual(location.classify(given), expected, case)


YES = ("yes", "")
NOT_FROM_HOME = ("no", "remote_not_from_home")
NOT_IN_CITIES = ("no", "not_in_target_cities")
UNSPECIFIED = ("no", "remote_region_unspecified")


class PortugalEuropeLisbonPortoTest(BuiltCase):
    """Lives in Portugal; remote from Portugal, Europe or anywhere; on site or hybrid in Lisbon or Porto."""

    CHOICES = choices("PT", region=True, world=True, cities=["Lisbon", "Porto"])

    def test_typical_places(self):
        self.check([
            ("Remote - Portugal", YES), ("Remote (EU)", YES), ("Lisbon, Portugal (Hybrid)", YES), ("Porto", YES),
            ("Lisboa", YES), ("Porto, PT", YES), ("Remote, PT", YES), ("Worldwide", YES), ("Remote - Anywhere", YES),
            ("Remote - Europe", YES), ("Remote (EMEA)", YES), ("Remote (UTC-3 to UTC+3)", YES),
            ("Remote - US only", NOT_FROM_HOME), ("Remote - Spain", NOT_FROM_HOME), ("Remote - UK", NOT_FROM_HOME),
            ("Remote - LATAM", NOT_FROM_HOME), ("Remote - Brazil", NOT_FROM_HOME),
            ("Remote - Eastern Europe", NOT_FROM_HOME), ("Remote - Germany, Spain", NOT_FROM_HOME),
            ("Madrid, Spain", NOT_IN_CITIES), ("Braga, Portugal", NOT_IN_CITIES),
            ("Porto Alegre, Brazil", NOT_IN_CITIES),
            ({"locations": ["Remote, Spain or Portugal"]}, ("maybe", "check_remote_from_home")),
            ({"locations": ["Portugal"], "work_mode": "hybrid"}, ("maybe", "check_city_in_home")),
        ])

    def test_what_the_title_the_description_and_the_country_field_say(self):
        self.check([
            ({"locations": ["Remote"]}, UNSPECIFIED),
            ({"locations": ["Remote"], "description": "Must be based in Portugal."}, YES),
            ({"locations": ["Remote"], "description": "Candidates must be based in the US."}, NOT_FROM_HOME),
            ({"locations": ["Remote"], "title": "Staff Nurse (EMEA)"}, YES),
            ({"locations": ["Remote"], "title": "Staff Nurse - US"}, NOT_FROM_HOME),
            ({"locations": ["Lisbon"], "work_mode": "onsite"}, YES),
            ({"locations": ["Madrid"], "work_mode": "remote"}, NOT_FROM_HOME),
            ({"locations": ["Remote"], "countries": ["PT"]}, YES),
            ({"locations": ["Remote"], "countries": ["ES"]}, UNSPECIFIED),
        ])

    def test_the_tests_of_the_hand_written_profile_hold_for_the_built_one(self):
        """The profile the classifier's own tests use was written by hand for the same choices: what they expect
        of it holds for the built one too (but one hint the built profile adds on purpose: the working hours of
        the region say where a bare "Remote" can be done from)."""
        from tests import test_offers_location as written

        names = ("CountryNamesTest", "ZonesTest", "TitleZoneTest", "ClassifyOnSiteTest", "ClassifyRemoteTest",
                 "ClassifyUnknownModeTest", "DisplayTest")
        suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(getattr(written, name))
                                   for name in names)
        built = places.build_profile(self.CHOICES)
        outcome = unittest.TestResult()
        with mock.patch.dict(SAMPLE_LOCATION, built, clear=True):
            suite.run(outcome)
        self.assertEqual(outcome.errors, [])
        self.assertEqual([test.id().rsplit(".", 1)[1] for test, _ in outcome.failures],
                         ["test_working_hours_of_the_region_are_an_optional_hint"])
        self.assertGreater(outcome.testsRun, 30)


class GermanyRemoteOnlyTest(BuiltCase):
    """Lives in Germany and only works remotely from there."""

    CHOICES = choices("DE")

    def test_typical_places(self):
        self.check([
            ("Remote - Germany", YES), ("Berlin, Germany (Remote)", YES), ("Remote - Deutschland", YES),
            ("Deutschlandweit (Remote)", YES),
            ({"locations": ["Remote"], "title": "Staff Nurse (Germany)"}, YES),
            ({"locations": ["Remote"], "description": "You must be based in Germany."}, YES),
            ("Remote (EU)", NOT_FROM_HOME), ("Remote - Worldwide", NOT_FROM_HOME), ("Remote - DACH", NOT_FROM_HOME),
            ("Remote - US", NOT_FROM_HOME),
            ({"locations": ["Remote"], "description": "Candidates must be located in the United States."},
             NOT_FROM_HOME),
            ("Homeoffice", UNSPECIFIED), ("Remote, DE", UNSPECIFIED),
            ("Munich (Hybrid)", NOT_IN_CITIES), ("München", NOT_IN_CITIES), ("Berlin, DE", NOT_IN_CITIES),
            ({"locations": ["Hamburg"], "work_mode": "onsite"}, NOT_IN_CITIES),
        ])

    def test_with_its_region_too(self):
        wider = choices("DE", region=True, world=True, cities=["Berlin"])
        use(wider)
        self.check([
            ("Remote - DACH", YES), ("Remote - Europe", YES), ("Remote (EU)", YES), ("Remote - Central Europe", YES),
            ("Remote - Weltweit", YES), ("UTC+1", YES), ("Berlin (Hybrid)", YES),
            ("Remote - Eastern Europe", NOT_FROM_HOME), ("Remote - CEE", NOT_FROM_HOME),
            ("Remote - Spain", NOT_FROM_HOME), ("Remote (UTC-5)", NOT_FROM_HOME),
        ])


class MexicoWorldTest(BuiltCase):
    """Lives in Mexico; remote from Mexico or from anywhere in the world, not from the rest of Latin America."""

    CHOICES = choices("MX", world=True)

    def test_typical_places(self):
        self.check([
            ("Remote - Mexico", YES), ("Remote - México", YES), ("Ciudad de México (Remoto)", YES),
            ("Remote, MX", YES), ("Worldwide", YES), ("Remote - Anywhere", YES),
            ("Remote - LATAM", NOT_FROM_HOME), ("Remote - Americas", NOT_FROM_HOME),
            ("Remote - North America", NOT_FROM_HOME), ("Anywhere in the US", NOT_FROM_HOME),
            ({"locations": ["Remote"], "title": "Engineer (LATAM)"}, NOT_FROM_HOME),
            ("CDMX (Hybrid)", NOT_IN_CITIES),
        ])

    def test_new_mexico_is_not_mexico(self):
        self.check([("Remote - New Mexico", NOT_FROM_HOME), ("Albuquerque, New Mexico (Remote)", NOT_FROM_HOME)])

    def test_with_its_region_and_a_city(self):
        use(choices("MX", region=True, world=True, cities=["Guadalajara"]))
        self.check([
            ("Remote - LATAM", YES), ("Remote - Latin America", YES), ("Remote - Americas", YES),
            ("Guadalajara, Jalisco", YES), ("Remote (UTC-6)", YES),
            ("Remote - South America", NOT_FROM_HOME), ("Remote - North America", NOT_FROM_HOME),
            ("Remote (UTC+1)", NOT_FROM_HOME), ("Monterrey (Hybrid)", NOT_IN_CITIES),
        ])


class UnitedStatesCityTest(BuiltCase):
    """Lives in Austin, Texas: on site there, or remote from anywhere in the United States."""

    CHOICES = choices("US", cities=["Austin"])

    def test_typical_places(self):
        self.check([
            ("Austin, TX", YES), ("Austin", YES), ("Remote - US", YES), ("Remote, USA", YES),
            ("United States (Remote)", YES), ("Remote - California", YES), ("Remote, US (East Coast)", YES),
            ({"locations": ["Remote"], "title": "Staff Nurse (US)"}, YES),
            ({"locations": ["Remote"], "description": "This role is US-based."}, YES),
            ({"locations": ["Remote"], "description": "You must be authorized to work in the United States."}, YES),
            ({"locations": ["Remote"], "description": "Candidates must be based in Canada."}, NOT_FROM_HOME),
            ("Remote - Canada", NOT_FROM_HOME), ("Remote - Mexico", NOT_FROM_HOME),
            ("Remote - Worldwide", NOT_FROM_HOME), ("Remote (EMEA)", NOT_FROM_HOME),
            ("Remote - North America", NOT_FROM_HOME),
            ("New York, NY", NOT_IN_CITIES), ("San Francisco, CA", NOT_IN_CITIES),
            ({"locations": ["New York, NY"], "work_mode": "hybrid"}, NOT_IN_CITIES),
            ("Round Rock, Texas (Hybrid)", NOT_IN_CITIES),
        ])

    def test_the_letters_of_a_state_after_a_city_are_the_country(self):
        for place in ("Tampa, FL", "Boise, ID", "Las Vegas, NV", "Reno, NV 89501", "Wilmington, DE", "Ontario, CA",
                      "Albany, NY", "Tampa, FL, US"):
            self.check([(f"{place} (Remote)", YES), ({"locations": [place], "work_mode": "remote"}, YES),
                        (f"{place} (Hybrid)", NOT_IN_CITIES)])
        self.check([("Remote, TX", YES), ("Remote - CA", YES), ("TX (Remote)", YES), ("Remote (CA, NY, WA)", YES)])

    def test_the_letters_of_another_country_are_not_those_of_a_state(self):
        for place in ("Berlin, DE", "Toronto, CA", "Bangalore, IN", "Toronto, ON", "Hamilton, ON", "London, UK",
                      "Guelph, ON, CA", "Alberta, CA", "Canada, CA", "Berlin, de", "San José, Costa Rica", "India (IN)",
                      "Germany, DE", "Ulm, Germany, DE"):
            self.check([(f"{place} (Remote)", NOT_FROM_HOME), (f"Remote - {place}", NOT_FROM_HOME)])
        self.check([("Georgia, US (Remote)", YES), ("Remote (Atlanta, Georgia, GA)", YES)])
        self.check([("Remote with us", NOT_FROM_HOME)])


class OtherCountriesTest(BuiltCase):
    CHOICES = choices("CA", region=True, cities=["Toronto"])

    def test_canada_is_not_california(self):
        self.check([
            ("Toronto, ON, Canada", YES), ("Remote - Canada", YES), ("Remote - North America", YES),
            ("Vancouver, BC (Remote)", YES), ("Remote - US", NOT_FROM_HOME), ("Remote, CA", NOT_FROM_HOME),
            ("San Francisco, CA", NOT_IN_CITIES),
        ])

    def test_the_letters_of_a_province_after_a_city_are_canada(self):
        for place in ("Hamilton, ON", "Laval, QC", "Kelowna, BC", "Gander, NL A1V 1W8"):
            self.check([(f"{place} (Remote)", YES), (place, NOT_IN_CITIES)])
        for place in ("Tampa, FL", "Vancouver, WA", "Amsterdam, NL", "Lima, PE", "Netherlands (NL)", "Peru (PE)"):
            self.check([(f"{place} (Remote)", NOT_FROM_HOME)])
        self.check([("Remote, AB", YES), ("Toronto, CA", YES), ("Toronto, OH", NOT_IN_CITIES)])

    def test_the_united_kingdom_is_in_europe_but_not_in_the_eu(self):
        use(choices("GB", region=True, world=True, cities=["London"]))
        self.check([
            ("Remote - UK", YES), ("Remote - United Kingdom", YES), ("London, England", YES), ("Remote - England", YES),
            ("Remote - Europe", YES), ("Remote (EMEA)", YES), ("Belfast, Northern Ireland (Remote)", YES),
            ("Remote - EU", NOT_FROM_HOME), ("Remote - European Union", NOT_FROM_HOME),
            ("Remote - Ireland", NOT_FROM_HOME), ("Sydney, New South Wales (Remote)", NOT_FROM_HOME),
            ("Manchester (Hybrid)", NOT_IN_CITIES),
        ])

    def test_ireland_is_not_northern_ireland(self):
        use(choices("IE", region=True, world=True))
        self.check([("Dublin, Ireland (Remote)", YES), ("Remote - Ireland", YES), ("Remote - UK & Ireland", YES),
                    ("Belfast, Northern Ireland (Remote)", NOT_FROM_HOME)])

    def test_india_is_not_indiana(self):
        use(choices("IN", region=True, world=True, cities=["Bangalore"]))
        self.check([("Bengaluru, Karnataka, India", YES), ("Remote - India", YES), ("Remote - APAC", YES),
                    ("Remote - South Asia", YES), ("Indianapolis, IN (Remote)", NOT_FROM_HOME),
                    ("Remote - Southeast Asia", NOT_FROM_HOME)])

    def test_australia_and_its_region(self):
        use(choices("AU", region=True, world=True, cities=["Sydney"]))
        self.check([("Remote - Australia", YES), ("Remote - APAC", YES), ("Remote - ANZ", YES),
                    ("Melbourne, VIC (Remote)", YES), ("Remote - Asia", NOT_FROM_HOME),
                    ("Remote - NZ", NOT_FROM_HOME)])

    def test_porto_is_not_porto_alegre(self):
        use(choices("PT", region=True, world=True, cities=["Porto"]))
        self.check([("Porto, Portugal", YES), ("Porto Alegre, Brazil (Hybrid)", NOT_IN_CITIES),
                    ("Porto-Alegre", NOT_IN_CITIES), ("Remote - Porto Alegre", NOT_FROM_HOME)])

    def test_a_city_of_another_country_called_like_one_of_the_users(self):
        for country, city, own, elsewhere in (
                ("GB", "Cambridge",
                 ("Cambridge", "Cambridge, England, United Kingdom", "Cambridge, Cambridgeshire", "Cambridge, GB"),
                 ("Cambridge, MA", "Cambridge, MA 02139", "Cambridge, Massachusetts, United States", "Cambridge (US)",
                  "Cambridge, Ontario, Canada", "Cambridge - New Zealand")),
                ("GB", "Durham", ("Durham, County Durham",), ("Durham, NC", "Durham, North Carolina, United States")),
                ("GB", "Dublin", ("Dublin, Ireland", "Dublin, County Dublin, Ireland"), ("Dublin, OH",)),
                ("IE", "Dublin", ("Dublin, Co. Dublin", "Dublin, D02"), ("Dublin, OH", "Dublin, California, USA")),
                ("ES", "Valencia", ("Valencia, Comunitat Valenciana, España", "Valencia/València"),
                 ("Valencia, Carabobo, Venezuela", "Valencia, California")),
                ("AR", "Córdoba", ("Córdoba, Argentina",), ("Córdoba, Andalucía, España",)),
                # known only elsewhere, but typed with the state or the country of the user
                ("US", "Cambridge, MA", ("Cambridge, Massachusetts, United States", "Cambridge"),
                 ("Cambridge, England, United Kingdom", "Cambridge, UK", "Cambridge, ON, CA")),
                ("CA", "London, Ontario", ("London, ON",), ("London, UK", "London, KY")),
                ("ES", "León, España", ("León, Castilla y León, España",), ("León, Guanajuato, México",)),
                ("GR", "Athens", ("Athens, Attica",), ("Athens, GA", "Athens, Georgia, United States")),
                ("CA", "Vancouver", ("Vancouver, British Columbia",), ("Vancouver, WA",)),
                ("PR", "San Juan", ("San Juan, PR 00901", "San Juan, US", "San Juan, Puerto Rico, United States"),
                 ("San Juan, Texas", "San Juan, TX 78589", "San Juan, New Mexico, USA", "San Juan, Argentina"))):
            use(choices(country, cities=[city]))
            for place in own:
                self.check([({"locations": [place], "work_mode": "onsite"}, YES)])
            for place in elsewhere:
                self.check([({"locations": [place], "work_mode": "onsite"}, NOT_IN_CITIES),
                            ({"locations": [place], "work_mode": "remote"}, NOT_FROM_HOME)])

    def test_a_city_of_the_country_called_like_one_of_another(self):
        use(choices("ES"))
        self.check([("Cartagena, Murcia (Remoto)", YES), ("Cartagena, Colombia (Remoto)", NOT_FROM_HOME),
                    ({"locations": ["Remote"], "title": "Staff Nurse - Cartagena, Colombia"}, NOT_FROM_HOME)])
        use(choices("MX"))
        self.check([("Mérida, Yucatán (Remoto)", YES), ("Mérida, Extremadura, España (Remoto)", NOT_FROM_HOME)])

    def test_the_name_of_the_country_is_enough_whatever_other_is_beside_it(self):
        for country, place in (("GB", "Remote UK, US"), ("DE", "Remote in Germany, USA"), ("PT", "Portugal HQ, Canada"),
                               ("ES", "Remoto, España, EE. UU."), ("US", "Remote Texas, Mexico")):
            use(choices(country))
            self.check([({"locations": [place], "work_mode": "remote"}, YES)])

    def test_not_remote_is_on_site(self):
        use(choices("PT", cities=["Porto"]))
        for place in ("Portugal", "Porto", "Berlin"):
            self.assertEqual(location.classify(result([f"{place} (not remote)"])),
                             location.classify(result([f"{place} (on-site)"])), place)

    def test_what_else_is_written_beside_a_city_does_not_take_it_away(self):
        for country, city, place in (
                # lists of cities, where the country is said of the last one
                ("GB", "London", "London, New York"), ("GB", "London", "London, New York, USA"),
                ("GB", "London", "London, NY"), ("US", "New York", "New York, London, UK"),
                ("ES", "Madrid", "Madrid, Paris, France"), ("DE", "Berlin", "Berlin, Austria, Switzerland"),
                ("GB", "London", "London, Paris, Bielefeld, Germany"), ("GB", "London", "London, Metz, France"),
                ("GB", "London", "London, Tampa, FL"), ("GB", "London", "Tampa, FL, London"),
                ("US", "San Francisco", "San Francisco, CA, Toronto, ON"),
                ("US", "San Francisco", "San Francisco, Bay Area, CA, Toronto"),
                # the letters or the names of its own country
                ("IT", "Milan", "Milano, MI"), ("ES", "Barcelona", "Barcelona, CT"), ("AU", "Perth", "Perth, WA"),
                ("MX", "Monterrey", "Monterrey, NL"), ("CA", "Toronto", "Toronto, CA"),
                ("AR", "Buenos Aires", "Florida, Buenos Aires"), ("US", "New York", "Brooklyn, New York"),
                ("PR", "San Juan", "San Juan, United States"),
                # a city of another country, written on purpose
                ("ES", "Lisbon", "Lisbon, Portugal"), ("ES", "Perpignan", "Perpignan, Occitanie, France"),
                ("MX", "Laredo", "Laredo, Texas, United States"), ("GB", "Cambridge, MA", "Cambridge, MA"),
                ("US", "Cambridge", "Cambridge, UK")):
            use(choices(country, cities=[city]))
            self.check([({"locations": [place], "work_mode": "onsite"}, YES)])

    def test_a_city_is_found_however_its_words_are_joined(self):
        for country, city, place in (
                ("FR", "Saint Etienne", "Saint-Étienne, Auvergne-Rhône-Alpes, France"),
                ("FR", "St-Étienne", "Saint Etienne"), ("FR", "Aix en Provence", "Aix-en-Provence, France"),
                ("GB", "Stoke on Trent", "Stoke-on-Trent, England"),
                ("GB", "Newcastle-upon-Tyne", "Newcastle, England"),
                ("US", "St. Louis", "St Louis, MO"), ("US", "St Louis", "St. Louis, Missouri, United States"),
                ("US", "Saint Paul", "St. Paul, MN"), ("US", "Ft. Worth", "Fort Worth, TX"),
                ("IT", "L'Aquila", "L’Aquila, Abruzzo, Italia"), ("CH", "Sankt-Gallen", "St. Gallen, Schweiz"),
                ("GB", "Kings Lynn", "King’s Lynn, England"), ("US", "Lee's Summit", "Lees Summit, MO"),
                ("RO", "Cluj Napoca", "Cluj, Romania"), ("GB", "Brighton and Hove", "Brighton and Hove, England"),
                ("GB", "Brighton & Hove", "Brighton and Hove, England"), ("GB", "Brighton and Hove", "Hove, England"),
                ("DE", "Frankfurt/Main", "Frankfurt am Main, Hessen, Deutschland"),
                ("CH", "Biel/Bienne", "Biel/Bienne, Bern, Schweiz")):
            use(choices(country, home=False, cities=[city]))
            self.check([({"locations": [place], "work_mode": "onsite"}, YES)])
        self.check([({"locations": ["Bern, Schweiz"], "work_mode": "onsite"}, NOT_IN_CITIES)])
        use(choices("CH", home=False, cities=["Biel/BE"]))
        self.check([("Biel", YES), ("Thun, BE", NOT_IN_CITIES)])
        found = places.search_parameters(choices("RO", home=False, cities=["Cluj Napoca"]))
        self.assertEqual(found["google_apify"]["location_terms"], '("cluj napoca" OR cluj)')

    def test_a_city_typed_with_its_state_or_its_country(self):
        for country, city, place in (
                ("US", "Austin, TX", "Austin, Texas, United States"), ("US", "Austin, Texas", "Austin, TX (Hybrid)"),
                ("US", "Austin, TX", "Austin"), ("PT", "Lisbon, Portugal", "Lisboa"),
                ("ES", "Lisbon, Portugal", "Lisboa, Portugal"), ("GB", "Brighton and Hove, England", "Hove"),
                ("ES", "Madrid (España)", "Madrid, Comunidad de Madrid")):
            use(choices(country, home=False, cities=[city]))
            self.check([({"locations": [place], "work_mode": "onsite"}, YES)])
        found = places.search_parameters(choices("US", home=False, cities=["Austin, TX", "Lisbon, Portugal"]))
        self.assertEqual(found["google_apify"]["location_terms"], "(austin OR lisbon OR lisboa OR lissabon)")

    def test_a_remote_job_of_the_country_in_its_own_language(self):
        for country, city, remote, office in (
                ("FR", "Annecy, Auvergne-Rhône-Alpes, France", "À distance", "Sur site"),
                ("NL", "Almere, Flevoland, Nederland", "Op afstand", "Op locatie"),
                ("PL", "Tychy, Śląskie, Polska", "Zdalnie", "Stacjonarnie"),
                ("PT", "Aveiro, Portugal", "Teletrabalho", "Presencial"),
                ("SE", "Umeå, Västerbotten, Sverige", "Distans", "På plats"),
                ("DE", "Bielefeld, Nordrhein-Westfalen, Deutschland", "Homeoffice", "Vor Ort")):
            use(choices(country))
            name = city.rsplit(", ", 1)[1]
            self.check([(f"{city} ({remote})", YES), (f"{name} ({remote})", YES), (f"{remote} - {name}", YES),
                        (remote, UNSPECIFIED), (f"{city} ({office})", NOT_IN_CITIES)])

    def test_a_bare_remote_is_from_the_places_written_beside_it(self):
        use(choices("DE", region=True))
        self.check([("Hamburg / Remote", YES), ("Remote / Europe", YES), ("Remote or Hamburg", YES), ("Remote", UNSPECIFIED),
                    ("Austin, TX / Remote", UNSPECIFIED)])
        self.assertEqual(location.classify(result(["Hamburg", "Remote"])), YES)

    def test_only_on_site_in_a_city(self):
        """No remote box: a remote offer never fits, wherever it can be done from."""
        use(choices("PT", home=False, cities=["Lisbon"]))
        self.check([("Lisbon (Hybrid)", YES), ("Lisboa", YES), ("Remote - Portugal", NOT_IN_CITIES),
                    ("Remote - Worldwide", NOT_IN_CITIES), ("Porto (Hybrid)", NOT_IN_CITIES),
                    ({"locations": ["Remote"], "description": "Work from anywhere."}, NOT_IN_CITIES)])


class SearchParametersTest(DataDirCase):
    def test_what_the_searches_are_told(self):
        self.assertEqual(places.search_parameters(choices("PT", region=True, world=True, cities=["Lisbon", "Porto"])), {
            "linkedin_apify": {"location": "Portugal"},
            "google_apify": {"location_terms": "(lisbon OR lisboa OR lissabon OR porto OR oporto OR portugal OR europe "
                                               "OR worldwide)",
                             "country_code": "pt", "language_code": "pt"}})
        self.assertEqual(places.search_parameters(choices("GB", region=True, cities=["London"]))["google_apify"],
                         {"location_terms": '(london OR londres OR londra OR "united kingdom" OR europe)',
                          "country_code": "uk", "language_code": "en"})
        self.assertEqual(places.search_parameters(choices("US", region=True, cities=["New York"]))["google_apify"]
                         ["location_terms"], '("new york" OR "new york city" OR nyc OR "united states" OR '
                                             '"north america")')
        self.assertEqual(places.search_parameters(choices("MX", world=True))["google_apify"]["location_terms"],
                         "(mexico OR worldwide)")

    def test_with_no_remote_box_only_the_cities_are_searched(self):
        found = places.search_parameters(choices("DE", home=False, cities=["München"]))
        self.assertEqual(found["google_apify"]["location_terms"], "(münchen OR munich OR muenchen)")
        self.assertEqual(found["linkedin_apify"]["location"], "Germany")


class SourceSettingTest(DataDirCase):
    CHOICES = choices("PT", region=True, cities=["Lisbon"])

    def use_choices(self):
        self.configure(search={"location": places.build_profile(self.CHOICES), "location_choices": self.CHOICES})

    def test_nothing_by_default(self):
        for source, keys in places.DERIVED.items():
            for key in keys:
                self.assertEqual(places.source_setting(source, key), "", (source, key))

    def test_the_choices_fill_in_what_was_not_written_by_hand(self):
        self.use_choices()
        self.assertEqual(places.source_setting("linkedin_apify", "location"), "Portugal")
        self.assertEqual(places.source_setting("google_apify", "location_terms"), "(lisbon OR lisboa OR lissabon OR "
                                                                                  "portugal OR europe)")
        self.assertEqual(places.source_setting("google_apify", "country_code"), "pt")
        self.assertEqual(places.source_setting("google_apify", "language_code"), "pt")

    def test_a_text_written_in_the_settings_wins(self):
        self.use_choices()
        self.configure(sources={"linkedin_apify": {"location": "  Lisbon Metropolitan Area "},
                                "google_apify": {"country_code": "es", "location_terms": "   "}})
        self.assertEqual(places.source_setting("linkedin_apify", "location"), "Lisbon Metropolitan Area")
        self.assertEqual(places.source_setting("google_apify", "country_code"), "es")
        self.assertEqual(places.source_setting("google_apify", "location_terms"), "(lisbon OR lisboa OR lissabon OR "
                                                                                  "portugal OR europe)",
                         "blank is the same as empty")

    def test_only_while_the_profile_in_use_is_built_from_the_choices(self):
        self.configure(search={"location": SAMPLE_LOCATION, "location_choices": self.CHOICES})
        self.assertEqual(places.source_setting("linkedin_apify", "location"), "", "rules written by hand")
        self.configure(search={"location": None})
        self.assertEqual(places.source_setting("linkedin_apify", "location"), "", "every offer fits")
        self.configure(search={"location": places.build_profile(self.CHOICES), "location_choices": {"country": "XX"}})
        self.assertEqual(places.source_setting("linkedin_apify", "location"), "", "choices that are not valid")

    def test_the_searches_and_the_page_use_them(self):
        self.use_choices()
        self.configure(sources={"google_apify": {"sites": ["jobs.example.com"]}})
        query = next(iter(google.queries(["Nurse"])))
        self.assertIn("(lisbon OR lisboa OR lissabon OR portugal OR europe)", query)
        self.assertEqual(google._setting("country_code"), "pt")
        self.assertEqual(google._setting("pages"), config.get("sources.google_apify.pages"))
        sent = []

        def call(method, path, token, body=None):
            sent.append(body)
            raise ApifyError("apify_token_invalid")

        with mock.patch.object(linkedin.apify, "call", side_effect=call):
            linkedin.search(["Nurse"], "token", paths.state_file(paths.LINKEDIN))
        self.assertEqual(sent[0]["location"], "Portugal")
        shown = payloads_v1.sources_payload()["sources"]
        self.assertEqual(shown["linkedin_apify"]["location"], "Portugal")
        self.assertEqual(shown["google_apify"]["location_terms"], "(lisbon OR lisboa OR lissabon OR portugal OR "
                                                                  "europe)")


if __name__ == "__main__":
    unittest.main()
