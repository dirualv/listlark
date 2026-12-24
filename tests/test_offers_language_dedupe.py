import unittest

from listlark.offers import dedupe, language

ENGLISH = ("We are looking for a staff nurse to join our team in the clinic. You will work with the doctors and you "
           "will be responsible for the care of our patients. This is a full time job with a great team that is "
           "growing fast, and we offer a good salary to the right person who can start soon.")
GERMAN = ("Wir suchen eine Pflegekraft für unser Team in der Klinik. Sie arbeiten eng mit den Ärzten zusammen und "
          "sind verantwortlich für die Versorgung unserer Patienten. Es handelt sich um eine Vollzeitstelle in einem "
          "tollen Team, das schnell wächst, und wir bieten ein gutes Gehalt für die richtige Person mit Erfahrung.")


class IsEnglishTest(unittest.TestCase):
    def test_a_long_description_decides(self):
        self.assertTrue(language.is_english("Pflegekraft", ENGLISH))
        self.assertFalse(language.is_english("Staff Nurse", GERMAN))

    def test_a_short_description_does_not_count(self):
        short = " ".join(GERMAN.split()[:20])
        self.assertTrue(language.is_english("Staff Nurse", short))
        self.assertTrue(language.is_english("Staff Nurse", ""))
        self.assertTrue(language.is_english("Staff Nurse", None))

    def test_forty_words_are_enough(self):
        self.assertFalse(language.is_english("Staff Nurse", "wort " * 40))
        self.assertTrue(language.is_english("Staff Nurse", "wort " * 39))
        # one common word in ten is the limit
        self.assertTrue(language.is_english("Staff Nurse", "the " * 4 + "wort " * 36))
        self.assertFalse(language.is_english("Staff Nurse", "the " * 3 + "wort " * 37))

    def test_numbers_are_not_words(self):
        self.assertTrue(language.is_english("Staff Nurse", "wort 1 2 3 " * 13))

    def test_job_words_of_other_languages_in_the_title(self):
        for title in ("Softwareentwickler (m/w/d)", "Leiterin Pflege", "Développeur Web", "Desenvolvedor Backend",
                      "Engenheiro Civil", "Ingenieur Maschinenbau"):
            self.assertFalse(language.is_english(title, ""), title)
        for title in ("Staff Nurse", "Lead Developer", "Head of Product", "Civil Engineer"):
            self.assertTrue(language.is_english(title, ""), title)

    def test_the_everyday_jobs_of_spanish_and_german_in_the_title(self):
        for title in ("Enfermera", "Enfermero/a", "Contable", "Camarero/a", "Cocinero", "Dependienta", "Médico",
                      "Abogado laboralista", "Profesor", "Vendedora", "Auxiliar administrativo", "Director Comercial",
                      "Recepcionista", "Krankenschwester", "Pflegefachkraft", "Altenpflegerin", "Verkäufer (m/w/d)",
                      "Grundschullehrer", "Buchhalterin", "Sachbearbeiter", "Vertriebsmitarbeiter", "Projektleiter",
                      "Erzieher", "Rechtsanwalt", "Fachärztin", "LKW-Fahrer", "Steuerfachangestellte", "Kundenberater",
                      "Elektriker", "Reinigungskraft", "Bauingenieur", "Kellner im Hotel", "Ausbildung zum Koch"):
            self.assertFalse(language.is_english(title, ""), title)

    def test_english_titles_that_look_a_little_like_another_language(self):
        for title in ("Staff Nurse (m/w/d)", "Marketing Manager (w/m/x)", "Professor of Nursing", "Auxiliary Nurse",
                      "Administrative Assistant", "Commercial Director", "Medico-legal Secretary", "Vendor Manager",
                      "Medico Legal Adviser", "Kraft Paper Buyer", "Bus Conductor", "Chef de Partie",
                      "Demi chef de partie", "CHEF DE RANG", "Commis Chef de Rang", "Chef de Cuisine",
                      "Staff Nurse, Aix-en-Provence", "Nurse Île-de-France"):
            self.assertTrue(language.is_english(title, ""), title)

    def test_link_words_of_other_languages_in_the_title(self):
        for title in ("Chef de projet", "Pflege und Betreuung", "Responsable pour la région", "Nurse für Kinder",
                      "Director de Marketing", "Chef de partie en restauration"):
            self.assertFalse(language.is_english(title, ""), title)

    def test_short_words_in_capitals_are_codes(self):
        self.assertTrue(language.is_english("Staff Nurse DE", ""))
        self.assertFalse(language.is_english("Staff Nurse de noite", ""))


def offer(offer_id, site, fit="yes", company="Acme", title="Staff Nurse"):
    return {"id": offer_id, "site": site, "url": f"https://example.com/{offer_id}", "company": company, "title": title,
            "location_fit": fit}


class WithoutDuplicatesTest(unittest.TestCase):
    def ids(self, offers):
        return [o["id"] for o in dedupe.without_duplicates(offers)]

    def test_portals(self):
        self.assertEqual(dedupe.PORTALS, ("linkedin", "wellfound", "joppy"))

    def test_nothing_to_do(self):
        self.assertEqual(dedupe.without_duplicates([]), [])
        offers = [offer("a", "ashby"), offer("b", "linkedin", title="Lawyer"), offer("c", "linkedin", company="Globex")]
        self.assertEqual(self.ids(offers), ["a", "b", "c"])
        self.assertEqual([o["also_at"] for o in offers], [[], [], []])

    def test_the_portal_copy_goes_and_is_remembered(self):
        offers = [offer("li", "linkedin"), offer("other", "lever", title="Lawyer"), offer("own", "ashby"),
                  offer("wf", "wellfound")]
        kept = dedupe.without_duplicates(offers)
        self.assertEqual([o["id"] for o in kept], ["other", "own"])
        self.assertIs(kept[1], offers[2])
        self.assertEqual(kept[1]["also_at"], [{"id": "li", "site": "linkedin", "url": "https://example.com/li"},
                                              {"id": "wf", "site": "wellfound", "url": "https://example.com/wf"}])
        self.assertEqual(kept[0]["also_at"], [])
        self.assertNotIn("also_at", offers[0])

    def test_names_are_compared_however_they_are_written(self):
        offers = [offer("own", "greenhouse", company="Acme Labs", title="Staff Nurse (Night)"),
                  offer("li", "linkedin", company="ACME-LABS", title="  staff nurse - night ")]
        self.assertEqual(self.ids(offers), ["own"])
        offers = [offer("own", "greenhouse", company="Ácme"), offer("li", "linkedin", company="Acme")]
        self.assertEqual(self.ids(offers), ["own"])

    def test_the_legal_form_of_a_company_does_not_make_another_one(self):
        for company in ("Acme GmbH", "Acme Inc.", "Acme, S.L.", "Acme Ltd", "ACME GmbH & Co. KG"):
            offers = [offer("own", "greenhouse"), offer("li", "linkedin", company=company)]
            self.assertEqual(self.ids(offers), ["own"], company)
            self.assertEqual([c["id"] for c in offers[0]["also_at"]], ["li"], company)
        offers = [offer("own", "greenhouse", company="Acme GmbH"), offer("li", "linkedin", company="Acme Labs GmbH")]
        self.assertEqual(self.ids(offers), ["own", "li"])

    def test_the_marks_of_gender_do_not_make_another_title(self):
        for own, copy in (("Staff Nurse", "Staff Nurse (m/f/d)"), ("Lehrer/in (m/w/d)", "Lehrer (w/m/d)"),
                          ("Infirmier H/F", "Infirmier(e)")):
            self.assertEqual(self.ids([offer("own", "greenhouse", title=own), offer("li", "linkedin", title=copy)]),
                             ["own"], (own, copy))

    def test_c_and_the_languages_called_after_it_are_different_jobs(self):
        titles = ("C++ Developer", "C# Developer", "C Developer", "F# Developer")
        self.assertEqual(self.ids([offer(title, "linkedin", title=title) for title in titles]), list(titles))
        self.assertEqual(self.ids([offer("own", "ashby", title="C++ Developer"),
                                   offer("li", "linkedin", title="C++  developer")]), ["own"])

    def test_between_two_portals_the_first_one_stays(self):
        self.assertEqual(self.ids([offer("li", "linkedin"), offer("jp", "joppy")]), ["li"])
        self.assertEqual(self.ids([offer("jp", "joppy"), offer("li", "linkedin")]), ["jp"])

    def test_between_two_portals_the_one_that_fits_stays(self):
        self.assertEqual(self.ids([offer("li", "linkedin", "maybe"), offer("jp", "joppy", "yes")]), ["jp"])
        self.assertEqual(self.ids([offer("li", "linkedin", "no"), offer("jp", "joppy", "maybe")]), ["jp"])
        offers = [offer("li", "linkedin", "no"), offer("jp", "joppy", "yes"), offer("wf", "wellfound", "maybe")]
        self.assertEqual(self.ids(offers), ["jp"])
        self.assertEqual([c["id"] for c in offers[1]["also_at"]], ["li", "wf"])

    def test_a_portal_copy_that_fits_survives_a_company_copy_that_does_not(self):
        offers = [offer("own", "ashby", "no"), offer("li", "linkedin", "yes")]
        self.assertEqual(self.ids(offers), ["own", "li"])
        self.assertEqual([o["also_at"] for o in offers], [[], []])

    def test_copies_on_company_sites_all_stay(self):
        offers = [offer("a", "ashby"), offer("g", "greenhouse"), offer("li", "linkedin")]
        self.assertEqual(self.ids(offers), ["a", "g"])
        self.assertEqual([[c["id"] for c in o["also_at"]] for o in offers[:2]], [["li"], ["li"]])

    def test_offers_without_a_company_are_never_copies_of_each_other(self):
        # Several offers of one mail alert that only brings a generic title: different offers, not one
        offers = [offer("jp1", "joppy", "maybe", company="", title="New offers for you"),
                  offer("jp2", "joppy", "maybe", company="", title="New offers for you"),
                  offer("li", "linkedin", company=" - ", title="New offers for you"),
                  offer("own", "ashby", company="", title="New offers for you")]
        self.assertEqual(self.ids(offers), ["jp1", "jp2", "li", "own"])
        self.assertEqual([o["also_at"] for o in offers], [[], [], [], []])
        # With a company, the same title is still a copy
        offers = [offer("jp1", "joppy", company="Acme", title=""), offer("jp2", "joppy", company="Acme", title="")]
        self.assertEqual(self.ids(offers), ["jp1"])

    def test_the_original_order_is_kept(self):
        offers = [offer("3", "linkedin", "no", title="C"), offer("1", "ashby", "yes", title="A"),
                  offer("2", "joppy", "maybe", title="B"), offer("4", "linkedin", "yes", title="A")]
        self.assertEqual(self.ids(offers), ["3", "1", "2"])


if __name__ == "__main__":
    unittest.main()
