import unittest

from listlark.offers import roles

from .support import DataDirCase

SYNONYMS = {
    "marketing manager": ["Head of Marketing", "Marketing Lead", "Growth Manager"],
    "E-commerce Manager": ["Ecommerce Operations Manager", "e commerce manager"],
    "cmo": ["Chief Marketing Officer", "VP of Marketing"],
}
# Words written in several ways and titles with a short form, as the settings give them
SPELLINGS = {"ecommerce": ["e-commerce"], "frontdesk": ["front-desk"], "cmo": ["chief marketing officer"]}


class CleanRoleTest(unittest.TestCase):
    def test_seniority_is_dropped_from_the_start(self):
        self.assertEqual(roles.clean_role("Senior Staff Nurse"), "Staff Nurse")
        self.assertEqual(roles.clean_role("sr. Staff Nurse"), "Staff Nurse")
        self.assertEqual(roles.clean_role("SR Staff Nurse"), "Staff Nurse")
        self.assertEqual(roles.clean_role("Staff Nurse Senior"), "Staff Nurse Senior")
        self.assertEqual(roles.clean_role("Seniority Analyst"), "Seniority Analyst")

    def test_quotes_brackets_and_spaces_are_cleaned(self):
        self.assertEqual(roles.clean_role('  "Staff   Nurse" (night) | x '), "Staff Nurse night x")
        self.assertEqual(roles.clean_role("“Senior Lawyer”"), "Lawyer")
        self.assertEqual(roles.clean_role(""), "")

    def test_the_marks_of_gender_of_an_advert_are_dropped(self):
        for typed, role in (
                ("Pflegefachkraft (m/w/d)", "Pflegefachkraft"), ("Pflegefachkraft (d/w/m)", "Pflegefachkraft"),
                ("Pflegefachkraft (m|w|x)", "Pflegefachkraft"), ("Pflegefachkraft - m/w/divers", "Pflegefachkraft"),
                ("Pflegefachkraft (gn)", "Pflegefachkraft"), ("Staff Nurse (all genders)", "Staff Nurse"),
                ("Senior Staff Nurse (f/m/d), Night Shift", "Staff Nurse, Night Shift"),
                ("Infirmier (H/F)", "Infirmier"), ("Infirmier F/H", "Infirmier"), ("Infirmier(e)", "Infirmier"),
                ("Infirmier·ère de nuit", "Infirmier de nuit"), ("Verpleegkundige (m/v/x)", "Verpleegkundige"),
                ("Enfermero/a", "Enfermero"), ("Enfermeros/as de urgencias", "Enfermeros de urgencias"),
                ("Lehrer/in", "Lehrer"), ("Lehrer:in", "Lehrer"), ("Lehrer*innen", "Lehrer"), ("Lehrer(in)", "Lehrer"),
                ("Kaufmann/-frau", "Kaufmann"), ("Mitarbeiter/In", "Mitarbeiter"), ("Contable/A", "Contable"),
                ("Medizinische/r Fachangestellte/r", "Medizinische Fachangestellte"), ("Beamte(r)", "Beamte"),
                ("INFIRMIER/ÈRE (H/F)", "INFIRMIER"), ("LEHRER/IN", "LEHRER"), ("Étudiant.e.s", "Étudiant")):
            self.assertEqual(roles.clean_role(typed), role)

    def test_what_only_looks_like_a_mark_of_gender_stays(self):
        for role in ("H/W Engineer", "F/X Trader", "I/O Specialist", "Sales/e-commerce Manager", "C/C++ Developer",
                     "Camarero y/o Cocinero", "Nurse/Midwife", "24/7 Support Agent", "Walk-in Clinic Nurse",
                     "Linux/OS Engineer", "Node.js Developer", "SQL/R Analyst", "SAS/R PROGRAMMER", "Engineer I, II",
                     "Lawyer, M&A Team"):
            self.assertEqual(roles.clean_role(role), role)


class NamesTest(DataDirCase):
    def test_a_role_without_synonyms_has_one_name(self):
        self.assertEqual(roles.names("Staff Nurse"), ["Staff Nurse"])
        self.configure(search={"role_synonyms": SYNONYMS})
        self.assertEqual(roles.names("Staff Nurse"), ["Staff Nurse"])

    def test_the_role_comes_first_and_then_its_synonyms(self):
        self.configure(search={"role_synonyms": SYNONYMS})
        self.assertEqual(roles.names("Marketing Manager"),
                         ["Marketing Manager", "Head of Marketing", "Marketing Lead", "Growth Manager"])

    def test_the_role_is_found_however_it_is_written(self):
        self.configure(search={"role_synonyms": SYNONYMS, "role_spellings": SPELLINGS})
        for role in ("E-commerce Manager", "Ecommerce manager", "E-COMMERCE MANAGER"):
            self.assertEqual(roles.names(role), [role, "Ecommerce Operations Manager", "e commerce manager"], role)
        # a synonym written like the role itself is not a second name
        self.assertEqual(roles.names("E commerce Manager"), ["E commerce Manager", "Ecommerce Operations Manager"])
        self.assertEqual(roles.names("Chief Marketing Officer"), ["Chief Marketing Officer", "VP of Marketing"])

    def test_without_the_spellings_a_role_is_only_found_as_it_is_written(self):
        self.configure(search={"role_synonyms": SYNONYMS})
        self.assertEqual(roles.names("e-commerce manager"),
                         ["e-commerce manager", "Ecommerce Operations Manager", "e commerce manager"])
        self.assertEqual(roles.names("Ecommerce Manager"), ["Ecommerce Manager"])
        self.assertEqual(roles.names("Chief Marketing Officer"), ["Chief Marketing Officer"])

    def test_names_are_not_repeated(self):
        self.configure(search={"role_synonyms": {"lawyer": ["Lawyer", "LAWYER", "Attorney", "attorney", "Áttorney"]}})
        self.assertEqual(roles.names("Lawyer"), ["Lawyer", "Attorney"])

    def test_empty_synonyms_are_ignored(self):
        self.configure(search={"role_synonyms": {"lawyer": ["", "  ", None, "Attorney"], "nurse": None}})
        self.assertEqual(roles.names("Lawyer"), ["Lawyer", "Attorney"])
        self.assertEqual(roles.names("Nurse"), ["Nurse"])
        self.assertFalse(roles.matches("Staff Doctor", "Nurse"))

    def test_synonyms_are_read_every_time(self):
        self.assertEqual(roles.names("Lawyer"), ["Lawyer"])
        self.configure(search={"role_synonyms": {"lawyer": ["Attorney"]}})
        self.assertEqual(roles.names("Lawyer"), ["Lawyer", "Attorney"])

    def test_the_other_names_are_found_and_searched_without_the_marks_of_gender(self):
        self.configure(search={"role_synonyms": {"senior staff nurse": ["Ward Nurse"], "pflegefachkraft (m/w/d)":
                                                 ["Krankenpfleger/in (m/w/d)", "Altenpfleger"]}})
        role = roles.clean_role("Pflegefachkraft (m/w/d)")
        self.assertEqual(roles.names(role), ["Pflegefachkraft", "Krankenpfleger", "Altenpfleger"])
        self.assertTrue(roles.matches("Krankenpfleger (w/m/d) in Teilzeit", role))
        self.assertEqual(roles.names(roles.clean_role("Senior Staff Nurse")), ["Staff Nurse", "Ward Nurse"])

    def test_a_text_in_the_place_of_a_list_is_not_taken_letter_by_letter(self):
        self.configure(search={"role_synonyms": {"staff nurse": "Ward Nurse", "lawyer": 5, "doctor": {"a": 1},
                                                 "Midwife": ["Birth Assistant"]}})
        self.assertEqual(roles.names("Staff Nurse"), ["Staff Nurse"])
        self.assertEqual(roles.names("Lawyer"), ["Lawyer"])
        self.assertEqual(roles.names("Doctor"), ["Doctor"])
        self.assertEqual(roles.names("midwife"), ["midwife", "Birth Assistant"])
        self.assertFalse(roles.matches("A Warden", "Staff Nurse"))          # "a" and "W" are not names of the role
        self.assertTrue(roles.matches("Birth Assistant (nights)", "Midwife"))

    def test_synonyms_that_are_not_an_object_are_none_at_all(self):
        for value in ("x", ["Attorney"], 5, True, None):
            self.configure(search={"role_synonyms": None})
            self.configure(search={"role_synonyms": value})
            self.assertEqual(roles.names("Lawyer"), ["Lawyer"], value)
            self.assertTrue(roles.matches("Senior Lawyer", "Lawyer"), value)
            self.assertFalse(roles.matches("Attorney", "Lawyer"), value)


class MatchesTest(DataDirCase):
    def test_every_word_of_the_role_in_any_order(self):
        self.assertTrue(roles.matches("Senior Marketing Manager (m/f/d)", "Marketing Manager"))
        self.assertTrue(roles.matches("Manager, Product Marketing", "Marketing Manager"))
        self.assertFalse(roles.matches("Marketing Specialist", "Marketing Manager"))
        self.assertFalse(roles.matches("", "Marketing Manager"))

    def test_a_role_typed_like_an_advert_finds_the_ones_that_mark_the_genders_another_way(self):
        for typed, titles in (
                ("Pflegefachkraft (m/w/d)", ("Pflegefachkraft (w/m/d)", "Pflegefachkraft in Teilzeit",
                                             "Pflegefachkraft (all genders)", "Pflegefachkraft Intensivstation (gn)")),
                ("Infirmier (H/F)", ("Infirmier de nuit", "Infirmier F/H", "Infirmier(e)")),
                ("Enfermero/a", ("Enfermero", "Enfermero/a de urgencias", "Enfermeros/as"))):
            for title in titles:
                self.assertTrue(roles.matches(title, roles.clean_role(typed)), (typed, title))
        self.configure(search={"role_synonyms": {"head of sales": ["Leiter Vertrieb"]}})
        self.assertTrue(roles.matches("Leiter/in Vertrieb (m/w/d)", "Head of Sales"), "an ending inside another name")

    def test_c_and_the_languages_called_after_it_are_different_words(self):
        for title, role in (("C# Developer", "C++ Developer"), ("C++ Developer", "C# Developer"),
                            ("C Developer", "C++ Developer"), ("C++ Developer", "C Developer"),
                            ("C# Developer", "C Developer"), ("Objective-C Developer", "C++ Developer"),
                            ("F# Developer", "C# Developer")):
            self.assertFalse(roles.matches(title, role), (title, role))
        for title, role in (("Senior C++ Developer", "C++ Developer"), ("Developer (C#, .NET)", "C# Developer"),
                            ("C/C++ Developer", "C++ Developer"), ("C/C++ Developer", "C Developer"),
                            ("CPP Developer", "C++ Developer"), ("Nurse#2", "Nurse")):
            self.assertTrue(roles.matches(title, role), (title, role))
        self.configure(search={"role_synonyms": {"game programmer": ["C++ Developer"]}})
        self.assertTrue(roles.matches("C++ Developer (games)", "Game Programmer"))
        self.assertFalse(roles.matches("C# Developer (games)", "Game Programmer"))

    def test_plurals_and_ing_forms_count(self):
        self.assertTrue(roles.matches("Marketing Managers", "Marketing Manager"))
        self.assertTrue(roles.matches("Accounting Clerk", "Account Clerk"))
        self.assertFalse(roles.matches("Marketingmanager", "Marketing Manager"))
        self.assertFalse(roles.matches("Remarketing Manager", "Marketing Manager"))

    def test_words_written_in_several_ways_are_one_word(self):
        self.configure(search={"role_spellings": SPELLINGS})
        for title in ("E Commerce Manager", "E-Commerce Manager", "Ecommerce Manager", "Managers, E-commerce"):
            self.assertTrue(roles.matches(title, "E-commerce Manager"), title)
            self.assertTrue(roles.matches(title, "Ecommerce Manager"), title)
        for title in ("Front-Desk Agent (nights)", "Frontdesk agent", "Agent, front desk"):
            self.assertTrue(roles.matches(title, "Front Desk Agent"), title)
        self.assertTrue(roles.matches("Chief Marketing Officer", "CMO"))
        self.assertTrue(roles.matches("Chief Marketing Officers (two)", "CMO"))
        self.assertTrue(roles.matches("CMO", "Chief Marketing Officer"))
        self.assertFalse(roles.matches("Chief  Marketing Officer", "CMO"), "a space in a spelling is one space")
        self.assertFalse(roles.matches("Commerce Manager", "E-commerce Manager"))

    def test_a_spelling_is_a_whole_word(self):
        self.configure(search={"role_spellings": {"ecommerce": ["e-commerce"], "pr": ["public-relations"]}})
        # "e commerce" is not inside "wholesale commerce", nor "public relations" inside "republic relationship"
        self.assertTrue(roles.matches("Wholesale Commerce Manager", "Wholesale Manager"))
        self.assertFalse(roles.matches("Wholesale Commerce Manager", "Ecommerce Manager"))
        self.assertFalse(roles.matches("Republic Relationship Lead", "PR Lead"))
        self.assertTrue(roles.matches("Public-relations lead", "Public Relations Lead"))
        self.assertTrue(roles.matches("Public Relations Leads", "PR Lead"))
        # A word with signs of its own is put in as it is written
        self.configure(search={"role_spellings": {"r\\d": ["research-development"], "++": ["plus-plus"]}})
        self.assertTrue(roles.matches("Research Development Lead", "Research-Development Lead"))
        self.assertFalse(roles.matches("Research Lead", "Research-Development Lead"))
        self.assertTrue(roles.matches("Plus Plus Developer", "Plus Plus Developer"))    # "++" is no word: left out

    def test_without_the_setting_each_spelling_is_another_word(self):
        self.assertTrue(roles.matches("E-Commerce Manager", "E commerce Manager"))      # the same words
        self.assertFalse(roles.matches("Ecommerce Manager", "E-commerce Manager"))
        self.assertFalse(roles.matches("Chief Marketing Officer", "CMO"))

    def test_the_spellings_are_read_every_time(self):
        self.configure(search={"role_synonyms": {"shop manager": ["E-commerce Lead"]}})
        self.assertFalse(roles.matches("Ecommerce Manager", "E-commerce Manager"))
        self.assertFalse(roles.matches("Ecommerce Lead", "Shop Manager"))
        self.configure(search={"role_spellings": {"ecommerce": ["e-commerce"]}})
        self.assertTrue(roles.matches("Ecommerce Manager", "E-commerce Manager"))
        self.assertTrue(roles.matches("Ecommerce Lead", "Shop Manager"))
        self.configure(search={"role_spellings": None})
        self.assertFalse(roles.matches("Ecommerce Manager", "E-commerce Manager"))
        self.assertFalse(roles.matches("Ecommerce Lead", "Shop Manager"), "the synonym is read again as well")
        self.configure(search={"role_spellings": {"webshop": ["e-commerce"]}})
        self.assertTrue(roles.matches("Webshop Lead", "Shop Manager"))

    def test_spellings_that_make_no_sense_are_left_out(self):
        for value in ("x", ["e-commerce"], 5, True, None, {"ecommerce": "e-commerce"}, {"ecommerce": 7},
                      {"": ["e-commerce"]}, {"ecommerce": ["", "-", "e-", "--", "e-c", None, 5, ["e-commerce"]]},
                      {"x": ["("], "y": ["c++"]}):
            self.configure(search={"role_spellings": None})
            self.configure(search={"role_spellings": value})
            self.assertTrue(roles.matches("Senior Lawyer", "Lawyer"), value)
            self.assertFalse(roles.matches("Ecommerce Manager", "E-commerce Manager"), value)
            self.assertFalse(roles.matches("Teacher", "Lawyer"), value)
        # signs that mean something in a pattern are plain characters in a spelling
        self.configure(search={"role_spellings": None})
        self.configure(search={"role_spellings": {"dotnet": [".net"], "rnd": ["r&d (lab)"]}})
        self.assertTrue(roles.matches(".NET Developer", "Dotnet Developer"))
        self.assertFalse(roles.matches("Anet Developer", "Dotnet Developer"))
        self.assertTrue(roles.matches("R&D (Lab) Assistant", "RnD Assistant"))

    def test_a_synonym_counts_only_as_it_is_written(self):
        self.configure(search={"role_synonyms": SYNONYMS})
        self.assertTrue(roles.matches("Head of Marketing - Lisbon", "Marketing Manager"))
        self.assertTrue(roles.matches("Marketing Leads", "Marketing Manager"))
        self.assertTrue(roles.matches("Growth-Manager", "marketing manager"))
        self.assertFalse(roles.matches("Lead Marketing Writer", "Marketing Manager"))
        self.assertFalse(roles.matches("Head of Sales, Marketing", "Marketing Manager"))

    def test_synonyms_of_another_role_do_not_count(self):
        self.configure(search={"role_synonyms": SYNONYMS})
        self.assertFalse(roles.matches("Head of Marketing", "Staff Nurse"))
        self.assertFalse(roles.matches("Head of Marketing", "Lawyer"))

    def test_without_synonyms_only_the_words_count(self):
        self.assertFalse(roles.matches("Head of Marketing", "Marketing Manager"))

    def test_a_role_without_words_matches_nothing(self):
        for role in ("&&", "..", "--", "", "   ", "+"):
            self.assertFalse(roles.matches("Accountant", role), role)
            self.assertFalse(roles.matches("", role), role)
        self.assertTrue(roles.matches("C++ Developer", "C++"))          # this one has a word
        self.configure(search={"role_synonyms": {"&&": ["Accountant"]}})
        self.assertFalse(roles.matches("Accountant", "&&"))


if __name__ == "__main__":
    unittest.main()
