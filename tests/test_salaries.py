"""What an offer that publishes no salary pays: reading it in the text of the offer, tidying what the engine answers,
the batches that find it out with their policy, and what reaches the page. The engine is a stand-in; every offer,
company and figure is invented.
"""

import json
import threading
from datetime import timedelta

from listlark import jsonstore, paths, timeutil
from listlark import store as store_of_the_page
from listlark.ai import engine
from listlark.ai import settings as ai_settings
from listlark.errors import AIError
from listlark.profile import profile
from listlark.schedule import notice
from listlark.scoring import results, runner, salaries, store
from listlark.server import payloads_v1

from .support import DataDirCase, at, at_once, freeze_time
from .test_scoring import FIT, LONG, NOW, PROFILE, SALARY, STAMP, FakeAI, MetersCase, offer

FIGURES = {"min": 45000.0, "max": 52000.0, "currency": "EUR", "period": "YEAR"}
UNKNOWN = {"basis": "unknown", "min": None, "max": None, "currency": "", "period": "year",
           "why": "Nobody says what it pays.", "sources": []}


def unpaid(ref, company="Acme", **changes):
    """An offer that publishes no salary."""
    return offer(ref, company, **{"salary": None, **changes})


def kept(**changes):
    """What was found out about an offer, as it is kept."""
    return {"basis": "company", **FIGURES, "why": "Acme pays its nurses that.", "sources": SALARY["sources"],
            "tentative": False, "language": "es", "assessed_at": STAMP, "engine": "claude_code", "model": "opus",
            **changes}


class StatedTest(DataDirCase):
    def test_a_figure_however_it_is_written(self):
        for amount, text in ((61250, "61.250 - 74.900 € gross"), (74900, "€61,250–74,900"), (30000, "30 000 €"),
                             (60000, "Nurse | 60–80 K€"), (80000, "Nurse | 60–80 K€"), (60000, "60k-80k"),
                             (55500, "55.5k"), (55000, "about 55K a year"), (12.5, "12,50 €/h"),
                             (4000, "4.000 € al mes"),
                             (35000, "entre 35 y 42 mil euros"), (42000, "entre 35 y 42 mil euros"),
                             (45000, "45-50 Tsd. Euro"), (1200000, "₹12,00,000 – ₹18,00,000 a year")):
            self.assertTrue(salaries.stated(amount, text), (amount, text))

    def test_what_is_not_written(self):
        for amount, text in ((45000, "40000-50000 €"), (40000, "40 countries and 3k people"), (67000, "since 2027"),
                             (200_000_000, "$200 million raised"), (45000, ""), (45000, None)):
            self.assertFalse(salaries.stated(amount, text), (amount, text))

    def test_a_long_run_of_figures_is_read_at_once(self):
        for text in ("1," * 15_000, "1." * 15_000, "1" * 30_000, "1 " * 15_000):
            with at_once(self, text[:4]):
                salaries.stated(5, text)


class CleanTest(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)

    def clean(self, searched=True, text=LONG, title="Staff Nurse", **answer):
        return salaries.clean({**SALARY, **answer}, [], searched, unpaid("a", title=title), text, "es", "claude_code",
                              "opus")

    def figures(self, **answer):
        found = self.clean(**answer)
        return found["basis"], found["min"], found["max"], found["currency"], found["period"]

    def test_an_estimate_as_it_is_kept(self):
        self.assertEqual(self.clean(), kept(assessed_at=timeutil.now_iso()))

    def test_figures_that_need_tidying(self):
        self.assertEqual(self.figures(min=52000, max=45000), ("company", 45000, 52000, "EUR", "YEAR"))
        self.assertEqual(self.figures(min=None, max=52000), ("company", 52000, 52000, "EUR", "YEAR"))
        self.assertEqual(self.figures(min=45, max=52), ("company", 45000, 52000, "EUR", "YEAR"), "in thousands")
        self.assertEqual(self.figures(min=18, max=25, period="hour"), ("company", 18, 25, "EUR", "HOUR"))
        self.assertEqual(self.figures(min=44600, max=52400), ("company", 45000, 52000, "EUR", "YEAR"), "rounded")
        self.assertEqual(self.figures(currency="€")[3], "EUR")
        self.assertEqual(self.figures(currency="CA$")[3], "CAD")
        self.assertEqual(self.figures(currency=" gbp ")[3], "GBP")

    def test_without_figures_that_can_be_read_nothing_is_known(self):
        nothing = ("unknown", None, None, "", "")
        self.assertEqual(self.figures(min=None, max=None), nothing)
        self.assertEqual(self.figures(min=0, max=0), nothing)
        self.assertEqual(self.figures(min=0.2, max=0.5), nothing, "nobody is paid 500 a year")
        self.assertEqual(self.figures(currency="euros a year"), nothing)
        self.assertEqual(self.figures(basis="unknown"), nothing, "the engine itself says it does not know")

    def test_what_the_offer_says_must_be_in_the_offer(self):
        said = LONG + " Salary: 45.000 – 52.000 € a year."
        found = self.clean(basis="offer", text=said, searched=False)
        self.assertEqual((found["basis"], found["min"], found["max"], found["sources"]), ("offer", 45000, 52000, []))
        exact = self.clean(basis="offer", min=45120, max=52340, text=LONG + " From 45.120 to 52.340 €.")
        self.assertEqual((exact["min"], exact["max"]), (45120, 52340), "what the offer says is never rounded")
        self.assertEqual(self.clean(basis="offer", text="", title="Nurse | 45–52K €")["basis"], "offer")
        self.assertEqual(self.clean(basis="offer", searched=False)["basis"], "company",
                         "a figure that is not in the offer stays an estimate")

    def test_an_estimate_without_searching_is_no_answer(self):
        for basis in ("company", "market", "unknown"):
            with self.assertRaises(AIError) as raised:
                self.clean(basis=basis, searched=False)
            self.assertEqual(raised.exception.as_dict(), {"code": "ai_search_failed",
                                                          "params": {"engine": "claude_code", "detail": ""}})
        self.assertEqual(self.clean(searched=None)["basis"], "company", "an engine that does not say is believed")

    def test_an_offer_that_gives_one_end_alone(self):
        text = LONG + " We pay CHF 88'000 or more a year."
        found = self.clean(basis="offer", min=88000, max=None, text=text)
        self.assertEqual((found["basis"], found["min"], found["max"], found["only"]), ("offer", 88000, 88000, "min"))
        found = self.clean(basis="offer", min=None, max=88000, text=text)
        self.assertEqual((found["min"], found["max"], found["only"]), (88000, 88000, "max"))
        self.assertNotIn("only", self.clean(basis="offer", min=88000, max=88000, text=text), "an exact figure")
        self.assertNotIn("only", self.clean(basis="company", min=88000, max=None), "an estimate says no such thing")

    def test_without_a_description_it_is_tentative(self):
        self.assertTrue(self.clean(text="")["tentative"])

    def test_entries_as_they_are_kept(self):
        self.assertTrue(salaries.usable(kept()))
        self.assertTrue(salaries.usable({"basis": "unknown"}))
        for odd in (None, [], {}, {"basis": "horoscope", "min": 1}, {"basis": "company"},
                    {"basis": "market", "min": "x"}):
            self.assertFalse(salaries.usable(odd), odd)
        self.assertTrue(salaries.has_figures({"min": 1, "max": 2}))
        for none in (None, {}, {"text": "Competitive"}, {"min": True}, {"min": None, "max": None}, "30k"):
            self.assertFalse(salaries.has_figures(none), none)


class QuestionTest(DataDirCase):
    def test_what_the_engine_is_told(self):
        freeze_time(self, NOW)
        self.configure(search={"location": {"home_code": "PT", "home_label": "Portugal"}})
        profile.save(PROFILE)
        about = salaries.known({"identified_as": "Acme, a hospital group", "summary": "Well regarded."})
        q = salaries.question(unpaid("a"), LONG, "es", about)
        self.assertEqual((q.search, q.must_search, q.name), (True, False, "salary"))
        self.assertIn("in Spanish", q.system)
        for told in ("Today is 2026-12-20", "Title: Staff Nurse", "Company: Acme", "Where: onsite · Lisbon",
                     LONG.strip(), "the one that counts: Portugal", "Acme, a hospital group Well regarded."):
            self.assertIn(told, q.message)
        for private in ("Paediatric", "Triage", "Eight years"):
            self.assertNotIn(private, q.system + q.message.replace(LONG, ""), "nothing about the person")

    def test_without_a_country_a_company_known_or_a_description(self):
        q = salaries.question(unpaid("a"), "", "en")
        self.assertNotIn("the one that counts", q.message)
        self.assertNotIn("already known of the company", q.message)
        self.assertIn("There is no description", q.message)
        self.assertEqual(salaries.known(None), "")


class BatchTest(MetersCase):
    def setUp(self):
        super().setUp()
        profile.save(PROFILE)

    def run_all(self, **how):
        outcome, _ = runner.start(**{"requested_language": "es", **how})
        return outcome, self.wait()

    def kept(self, o):
        return (store.load(store.offers_file()).get(o["id"]) or {}).get("salary")

    def priced(self, ai):
        """The offers whose pay was asked about, by their link, in that order."""
        return [q.message.split("Link: https://jobs.example.com/")[1].split("\n")[0]
                for q in ai.questions if q.name == "salary"]

    def test_the_offers_without_a_salary_come_last_in_a_batch(self):
        a, b = unpaid("a"), offer("b", "Globex")
        self.sync(a, b)
        ai = self.use(FakeAI())
        _, done = self.run_all()
        self.assertEqual((done["state"], done["phase"], done["failures"]), ("done", "salaries", 0))
        self.assertEqual({k: done["batch"][k] for k in ("offers", "companies", "salaries")},
                         {"offers": 2, "companies": 2, "salaries": 1})
        self.assertEqual([q.name for q in ai.questions][-1], "salary", "once its company is known")
        self.assertIn("Acme, a hospital group Well regarded.", ai.questions[-1].message)
        self.assertEqual(self.kept(a), kept(assessed_at=timeutil.now_iso()))
        self.assertEqual(store.load(store.offers_file())[a["id"]]["fit"], FIT, "next to its fit")
        self.assertIsNone(self.kept(b), "it publishes one")
        self.assertEqual(runner.start()[0], "nothing")

    def test_the_notice_of_an_automatic_sync_does_not_wait_for_them(self):
        """It counts how well the offers fit, and that is known by then."""
        asked, gate = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        class SlowWithPay(FakeAI):
            def ask(self, question):
                if question.name == "salary":
                    asked.set()
                    gate.wait(5)
                return super().ask(question)
        self.assertFalse(runner.is_fitting())
        self.sync(unpaid("a"))
        self.use(SlowWithPay())
        runner.start()
        self.assertTrue(asked.wait(5))
        self.assertEqual((runner.is_running(), runner.is_fitting()), (True, False))
        runner.after_sync()
        self.assertTrue(runner.is_fitting(), "a batch with the offers of that sync will follow")
        gate.set()
        for thread in [t for t in threading.enumerate() if t.name == "listlark-scoring"]:
            thread.join(5)
        self.assertEqual((runner.is_running(), runner.is_fitting()), (False, False))

    def test_which_offers_are_asked_about(self):
        self.configure(search={"excluded_companies": [{"name": "Umbrella", "reason": ""}]})
        self.sync(unpaid("a"), unpaid("far", location_fit="no"), unpaid("out", "Umbrella"),
                  offer("text", salary={"text": "Competitive"}), offer("paid"))
        ai = self.use(FakeAI())
        self.run_all()
        self.assertEqual(sorted(self.priced(ai)), ["a", "text"])

    def test_only_the_ones_the_page_lists(self):
        """Each one takes several searches; the rest are asked about if the user comes to show them."""
        offers = [unpaid("listed"), unpaid("german", is_english=False), unpaid("gone"),
                  unpaid("old", posted_date="2026-12-10"), unpaid("applied"), unpaid("other_role", role_match=False)]
        store_of_the_page.put(notice.ONLY_ENGLISH, "1")
        store_of_the_page.put(notice.ONLY_ROLE_MATCHES, "1")
        store_of_the_page.put(notice.DISCARDED, json.dumps({"ashby:gone": "2026-12-19"}))
        store_of_the_page.put(notice.APPLICATIONS, json.dumps([{"enlace": "https://jobs.example.com/applied"}]))
        self.configure(search={"max_age_hours": 48})
        self.sync(*offers)
        self.use(FakeAI())
        self.assertEqual([o["id"] for o in runner.plan(self.ai()).salaries], ["ashby:listed"])
        self.assertEqual(len(runner.plan(self.ai()).offers), 6, "how well they fit is assessed for all of them")
        store_of_the_page.put(notice.ONLY_ENGLISH, "0")
        store_of_the_page.put(notice.ONLY_ROLE_MATCHES, "0")
        self.assertEqual([o["id"] for o in runner.plan(self.ai()).salaries],
                         ["ashby:listed", "ashby:german", "ashby:other_role"])
        self.configure(search={"without_salary": "hide"})
        self.assertEqual(len(runner.plan(self.ai()).salaries), 3, "the text of a hidden one may say what it pays")

    def ai(self):
        return ai_settings.current()

    def test_the_best_fits_first(self):
        offers = [unpaid(ref) for ref in "abc"]
        self.sync(*offers)
        for o, skills in zip(offers, (10, 90, 50)):
            store.save_offer(o["id"], fit={**FIT, "skills": skills}, tentative=False, language="es",
                             profile=profile.current_fingerprint(), assessed_at=STAMP)
        self.assertEqual([o["id"] for o in runner.plan(self.use(FakeAI())).salaries], ["ashby:b", "ashby:c", "ashby:a"])

    def test_what_is_not_known_is_noted_down(self):
        a = unpaid("a")
        self.sync(a)
        self.use(FakeAI(salary=UNKNOWN))
        self.run_all()
        self.assertEqual((self.kept(a)["basis"], self.kept(a)["why"]), ("unknown", "Nobody says what it pays."))
        self.assertEqual(runner.start()[0], "nothing", "it is not asked again")

    def test_an_answer_without_a_search_is_asked_again(self):
        a = unpaid("a")
        self.sync(a)
        ai = self.use(FakeAI(searched=False))
        self.assertEqual(self.run_all()[1]["failures"], 1)
        self.assertIsNone(self.kept(a))
        ai.searched = True
        self.assertEqual(self.run_all()[1]["failures"], 0)
        self.assertEqual(self.priced(ai), ["a", "a"])

    def test_a_tentative_one_waits_for_the_description(self):
        a = unpaid("a")
        self.sync(a, texts={})
        ai = self.use(FakeAI())
        self.run_all()
        self.assertTrue(self.kept(a)["tentative"])
        self.assertEqual(runner.start()[0], "nothing")
        self.sync(a)
        self.run_all()
        self.assertFalse(self.kept(a)["tentative"])
        self.assertEqual(self.priced(ai), ["a", "a"])

    def test_without_a_profile(self):
        profile.delete()
        self.sync(unpaid("a"))
        ai = self.use(FakeAI())
        self.run_all()
        self.assertEqual([q.name for q in ai.questions], ["reputation", "salary"])

    def test_assessing_again(self):
        a = unpaid("a")
        self.sync(a)
        ai = self.use(FakeAI())
        self.run_all()

        def again(scope, code="es"):
            return len(runner.plan(ai, scope, code).salaries)

        self.assertEqual([again(s) for s in ("all", "outdated", "language", "profile")], [1, 0, 0, 0])
        self.assertEqual([again(s, "en") for s in ("all", "outdated", "language", "profile")], [1, 1, 1, 0])
        profile.save({**PROFILE, "headline": "Ward lead"})
        self.assertEqual(again("outdated"), 0, "what an offer pays does not depend on the profile")
        self.assertEqual(results.results([a], results.Context("en"))["salary"][a["id"]]["outdated"], ["language"])

    def test_what_may_look_it_up(self):
        self.sync(unpaid("a"))
        off = self.use(FakeAI(), salary={"enabled": False})
        self.assertEqual(runner.plan(off).salaries, [])
        self.configure(scoring={"meters": {"salary": {"enabled": True}}})
        self.assertEqual(len(runner.plan(off).salaries), 1)
        blind = FakeAI("openai_compatible", "small", billing=engine.LOCAL, web_search=False)
        self.assertEqual(runner.plan(blind).salaries, [])
        self.assertEqual(runner.estimate_of(runner.plan(blind))["notices"],
                         [{"code": "ai_no_web_search", "params": {"engine": "openai_compatible"}}], "said once")

    def test_an_engine_paid_per_use(self):
        self.sync(unpaid("a"), unpaid("b", "Globex"))
        ai = self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE))
        without = runner.estimate()
        self.assertEqual((without["salaries"], without["searches"]), (0, 0))
        self.assertIn({"code": "ai_salary_not_allowed", "params": {"engine": "anthropic"}}, without["notices"])
        self.configure(scoring={"meters": {"salary": {"with_paid_engines": True}}})
        estimate = runner.estimate()
        self.assertEqual((estimate["offers"], estimate["companies"], estimate["salaries"], estimate["searches"]),
                         (2, 0, 2, 8))
        self.assertGreater(estimate["cost"], without["cost"])
        self.assertEqual([n["code"] for n in estimate["notices"]], ["ai_reputation_not_allowed"])
        self.configure(ai={"max_items_per_batch": 3})
        trimmed = runner.estimate()
        self.assertEqual((trimmed["offers"], trimmed["salaries"], trimmed["left_out"]),
                         (2, 1, {"offers": 0, "companies": 0, "salaries": 1}))
        self.assertEqual(self.run_all(confirm=trimmed["token"], requested_language=None)[0], "started")
        self.assertEqual(self.priced(ai), ["a"])

    def test_how_long_it_is_kept(self):
        old, recent = (at(2026, 12, 20, 10) - timedelta(days=days) for days in (61, 59))
        jsonstore.write(paths.state_file(paths.ASSESSMENTS_V2), {
            "x:old": {"salary": kept(assessed_at=old.isoformat(timespec="seconds"))},
            "x:recent": {"salary": kept(assessed_at=recent.isoformat(timespec="seconds"))}})
        store.save_salary("x:new", kept())
        self.assertEqual(sorted(store.load(store.offers_file())), ["x:new", "x:recent"])


class PageTest(MetersCase):
    def payload(self, *offers):
        self.sync(*offers)
        data = jsonstore.read(paths.state_file(paths.OFFERS), {})
        return {o["id"].split(":")[1]: o for o in
                payloads_v1.offers_payload(data, results.results(data["offers"]))["offers"]}

    def test_what_the_page_gets(self):
        for ref, found in (("said", kept(basis="offer", sources=[])), ("guess", kept()),
                           ("nothing", kept(basis="unknown", min=None, max=None, currency="", period="")),
                           ("paid", kept())):
            store.save_salary(f"ashby:{ref}", found)
        paid = offer("paid")
        shown = self.payload(unpaid("said"), unpaid("guess"), unpaid("nothing"), paid, unpaid("new"))
        self.assertEqual((shown["said"]["salary"], shown["said"]["salary_lookup"]["basis"]), (FIGURES, "offer"),
                         "the offer itself says it")
        self.assertIsNone(shown["guess"]["salary"], "an estimate is never the salary of the offer")
        self.assertEqual(shown["guess"]["salary_lookup"], {
            "basis": "company", "salary": FIGURES, "why": "Acme pays its nurses that.",
            "source_links": SALARY["sources"], "tentative": False, "ai_generated": True, "engine": "claude_code",
            "language": "es", "assessed_at": STAMP, "outdated": ["language"]})
        self.assertEqual((shown["nothing"]["salary_lookup"]["basis"], shown["nothing"]["salary_lookup"]["salary"]),
                         ("unknown", None))
        self.assertEqual(shown["paid"]["salary"], paid["salary"])
        self.assertNotIn("salary_lookup", shown["paid"], "what an offer publishes needs nothing else")
        self.assertNotIn("salary_lookup", shown["new"])
        followed = payloads_v1.scoring_payload(runner.snapshot(), {"automatic": True, "needs_confirmation": False,
                                                                  "again": None},
                                               results.results([unpaid("guess")]))
        self.assertEqual(followed["results"]["salary"], {"ashby:guess": shown["guess"]["salary_lookup"]})

    def test_from_a_figure_on(self):
        """Nobody knows how far it goes: it is never below the minimum of the settings."""
        ends = {"min": 88000.0, "max": 88000.0}
        store.save_salary("ashby:from", kept(basis="offer", sources=[], only="min", **ends))
        store.save_salary("ashby:up_to", kept(basis="offer", sources=[], only="max", **ends))
        store.save_salary("ashby:odd", kept(basis="offer", sources=[], only="half", **ends))
        shown = self.payload(unpaid("from"), unpaid("up_to"), unpaid("odd"))
        self.assertEqual(shown["from"]["salary"], {**FIGURES, **ends, "only": "min"})
        self.assertEqual(shown["up_to"]["salary_lookup"]["salary"]["only"], "max")
        self.assertNotIn("only", shown["odd"]["salary"])
        for minimum, verdicts in ((90000, ("unknown", "below", "below")), (80000, ("meets", "meets", "meets"))):
            wanted = notice.read_minimum({"amount": minimum, "currency": "EUR", "period": "year"})
            self.assertEqual(tuple(notice.salary_verdict(shown[ref], wanted) for ref in ("from", "up_to", "odd")),
                             verdicts)

    def test_what_is_kept_is_not_taken_on_trust(self):
        nothing = {"basis": "unknown", "salary": None, "why": "", "source_links": [], "tentative": False,
                   "ai_generated": True, "engine": None, "language": None, "assessed_at": None, "outdated": []}
        for odd in (None, {}, {"basis": "offer"}, {"basis": "company", "salary": {"text": "a lot"}},
                    {"basis": 5, "salary": FIGURES, "source_links": [{"url": "javascript:alert(1)"}, 3]}):
            self.assertEqual(payloads_v1.salary_lookup(odd), nothing, odd)

    def test_an_estimate_neither_hides_an_offer_nor_brings_it_back(self):
        store.save_salary("ashby:said", kept(basis="offer", sources=[]))
        store.save_salary("ashby:guess", kept())
        shown = self.payload(unpaid("said"), unpaid("guess"))
        said, guess = (notice.read_offer(shown[ref]) for ref in ("said", "guess"))
        demanding = notice.Context(min_salary={"amount": 90000, "currency": "EUR", "period": "year"}, now=NOW)
        self.assertEqual((notice.why_not_shown(said, demanding), notice.why_not_shown(guess, demanding)),
                         ("salary", None))
        strict = notice.Context(without_salary="hide", now=NOW)
        self.assertEqual((notice.why_not_shown(said, strict), notice.why_not_shown(guess, strict)), (None, "no_salary"))
