"""The meters of any engine: settings and personal criteria, one question, what is shown, and the batches with their
policy (what runs by itself, what needs a confirmed estimate, the limits). The engine is a stand-in that answers each
question from what it is asked; nothing reaches a real one. Every offer, company and person is invented.
"""

import json
import logging
import threading
import time
from unittest import mock

from listlark import jsonstore, paths
from listlark import store as page_store
from listlark.ai import engine, language, prices
from listlark.errors import AIError, ListlarkError
from listlark.profile import profile
from listlark.scoring import assess, meters, results, runner, store, templates

from .support import DataDirCase, at, freeze_time

NOW = at(2026, 12, 20, 10)
STAMP = "2026-12-20T10:00:00+01:00"
LONG = "Leading a team of nurses on a paediatric ward, planning rotas and training new staff. " * 6
PROFILE = {"headline": "Paediatric nurse", "summary": "Eight years on wards.", "skills": ["Triage"],
           "seniority": "senior", "locations": ["Lisbon"]}
FIT = {"skills": 80, "role": 90, "seniority": 70, "sector": 60, "missing": "", "summary": "A good match.",
       "pros": ["Ward experience"], "cons": []}
COMPANY = {"identified_as": "Acme, a hospital group", "enough": True, "why": "", "treatment": 70, "stability": 80,
           "pay": None, "hiring": 50, "summary": "Well regarded.", "pros": ["4.1 out of 5"], "cons": [],
           "sources": [{"title": "Acme reviews", "url": "https://reviews.example.com/acme"}]}
SALARY = {"basis": "company", "min": 45000, "max": 52000, "currency": "EUR", "period": "year",
          "why": "Acme pays its nurses that.",
          "sources": [{"title": "Acme salaries", "url": "https://reviews.example.com/acme"}]}
IDLE = {"state": "idle", "phase": None, "done": 0, "total": 0, "failures": 0, "error": None, "reason": None,
        "batch": None}
BALANCE = {"id": "work_life_balance", "name": "Work–life balance", "description": "No night shifts.",
           "enabled": True, "visible": True}


def offer(ref, company="Acme", **changes):
    return {"id": f"ashby:{ref}", "url": f"https://jobs.example.com/{ref}", "site": "ashby", "title": "Staff Nurse",
            "company": company, "work_mode": "onsite", "locations": ["Lisbon"], "locations_more": 0,
            "salary": {"min": 30000, "max": 40000, "currency": "EUR", "period": "YEAR"}, "logo_url": "",
            "posted_date": "2026-12-20", "posted_at": "", "location_fit": "yes", "location_reason": "",
            "is_english": True, "roles": ["Staff Nurse"], "role_match": True, "is_new": False, "also_at": [],
            **changes}


class FakeAI(engine.Engine):
    """An engine that answers every question from what it is asked (a fit with its criteria, a company or a
    salary)."""

    def __init__(self, kind="claude_code", model="opus", billing=engine.SUBSCRIPTION, web_search=True,
                 failures=None, gate=None, usage=None, salary=None, searched=True):
        self.kind = kind
        super().__init__(model)
        self._caps = engine.Capabilities(web_search=web_search, reads_pdf=False, billing=billing)
        self.questions, self.failures, self.gate = [], dict(failures or {}), gate
        self.usage = usage or {"input_tokens": 1000, "output_tokens": 500}
        self.salary, self.searched = salary or SALARY, searched
        self.lock = threading.Lock()

    def capabilities(self):
        return self._caps

    def ask(self, question):
        with self.lock:
            self.questions.append(question)
        if self.gate:
            self.gate.wait(5)
        for marker, failure in self.failures.items():
            if marker in question.message:
                raise failure
        if question.name == "salary":
            data = dict(self.salary)
        elif question.search:
            data = dict(COMPANY)
        else:
            props = question.schema["properties"]
            data = {}
            if "fit" in props:
                data["fit"] = dict(FIT)
            if "criteria" in props:
                data["criteria"] = {cid: {"score": 72, "explanation": "Day shifts only."}
                                    for cid in props["criteria"]["properties"]}
        return engine.Answer(data=engine.checked(data, question, self.kind),
                             usage=engine.Usage(**self.usage, requests=1, reported=True), model=self.model,
                             sources=[{"title": "Acme reviews", "url": "https://reviews.example.com/acme"}]
                             if question.search else [], searched=self.searched if question.search else None)


class MetersCase(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, NOW)
        logger = logging.getLogger("listlark")
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.CRITICAL + 1)
        self.addCleanup(runner.status.update, dict(runner.status))
        runner.status.update(IDLE)

    def sync(self, *offers, texts=None):
        jsonstore.write(paths.state_file(paths.OFFERS), {"updated_at": STAMP, "roles": ["Staff Nurse"],
                                                         "offers": list(offers)})
        jsonstore.write(paths.state_file(paths.DESCRIPTIONS), texts if texts is not None else
                        {o["id"]: LONG for o in offers})

    def use(self, ai, enabled=True, criteria=(), **meter_settings):
        """Choose `ai` as the engine, with the meters on and these criteria."""
        self.configure(ai={"engine": ai.kind}, scoring={"enabled": enabled, "criteria": list(criteria),
                                                         **({"meters": meter_settings} if meter_settings else {})})
        patcher = mock.patch("listlark.ai.settings.current", return_value=ai)
        patcher.start()
        self.addCleanup(patcher.stop)
        return ai

    def wait(self):
        for _ in range(500):
            if not runner.is_running():
                return runner.snapshot()
            time.sleep(0.01)
        self.fail("the batch did not end")


# ---------- settings and criteria ----------

class MetersTest(MetersCase):
    def test_everything_starts_switched_off(self):
        self.assertFalse(meters.switched_on())
        self.assertEqual(meters.settings(), {"fit": {"visible": True},
                                             "reputation": {"enabled": True, "visible": True,
                                                            "with_paid_engines": False},
                                             "salary": {"enabled": True, "visible": True,
                                                        "with_paid_engines": False}})
        self.assertEqual(meters.criteria(), [])
        described = meters.describe("es")
        self.assertEqual(described["levels"], {"high": 60, "medium": 35, "low": 0})
        self.assertEqual(described["templates"][0]["name"], "Equilibrio con la vida personal")
        self.assertEqual({t["id"] for t in described["templates"]}, {t["id"] for t in templates.TEMPLATES})
        for code in ("en", "es", "de"):
            for t in templates.in_language(code):
                self.assertTrue(t["name"] and t["description"])
                # as on the page, a posting is never an "offer" (nor an "Angebot"): that is what an application gets
                self.assertNotRegex(t["description"].lower(), r"\boffers?\b|angebot")

    def test_saving_criteria(self):
        meters.update({"enabled": True, "meters": {"reputation": {"visible": False}}, "criteria": [
            {"name": "Work–life  balance", "description": " No night shifts. ", "template": "work_life_balance"},
            {"name": "Leading people", "description": "A team of my own.", "enabled": True},
            {"name": "Leading people", "description": "Again", "visible": False}]})
        self.assertTrue(meters.switched_on())
        self.assertEqual(meters.settings()["reputation"], {"enabled": True, "visible": False,
                                                           "with_paid_engines": False})
        self.assertEqual(meters.criteria(), [
            {"id": "work_life_balance", "name": "Work–life balance", "description": "No night shifts.",
             "enabled": False, "visible": True, "template": "work_life_balance"},
            {"id": "leading_people", "name": "Leading people", "description": "A team of my own.", "enabled": True,
             "visible": True},
            {"id": "leading_people_2", "name": "Leading people", "description": "Again", "enabled": False,
             "visible": False}])
        self.assertEqual([c["id"] for c in meters.enabled_criteria()], ["leading_people"])

    def test_what_is_refused(self):
        good = {"name": "A", "description": "B"}
        cases = (({"enabled": "yes"}, "enabled"), ({"meters": {"horoscope": {}}}, "meters.horoscope"),
                 ({"meters": {"salary": {"enabled": "no"}}}, "meters.salary.enabled"),
                 ({"meters": {"fit": {"enabled": True}}}, "meters.fit.enabled"),
                 ({"meters": {"fit": {"visible": 1}}}, "meters.fit.visible"),
                 ({"criteria": "x"}, "criteria"), ({"criteria": [{"name": "", "description": "B"}]}, "criteria[0].name"),
                 ({"criteria": [{"name": "A" * 61, "description": "B"}]}, "criteria[0].name"),
                 ({"criteria": [{"name": "A", "description": "B" * 1001}]}, "criteria[0].description"),
                 ({"criteria": [{**good, "id": "Bad Id"}]}, "criteria[0].id"),
                 ({"criteria": [{**good, "id": "a"}, {**good, "id": "a"}]}, "criteria[1].id"),
                 ({"criteria": [{**good, "enabled": "true"}]}, "criteria[0].enabled"),
                 ({"criteria": [{**good, "template": "nonsense"}]}, "criteria[0].template"))
        for body, field in cases:
            with self.assertRaises(ListlarkError) as raised:
                meters.update(body)
            self.assertEqual(raised.exception.as_dict(), {"code": "invalid_value", "params": {"field": field}}, body)
        with self.assertRaises(ListlarkError) as raised:
            meters.update({"criteria": [good] * 11})
        self.assertEqual(raised.exception.as_dict(), {"code": "criteria_too_many", "params": {"max": 10}})
        self.assertFalse(paths.config_file().exists(), "nothing was written")

    def test_criteria_written_by_hand_are_read_with_care(self):
        self.configure(scoring={"criteria": [5, {"name": "A", "description": "B", "enabled": "yes"},
                                             {"name": "", "description": "B"},
                                             {"id": "x", "name": "C", "description": "D", "enabled": True},
                                             {"id": "x", "name": "E", "description": "F", "other": "dropped"}]})
        self.assertEqual(meters.criteria(), [
            {"id": "a", "name": "A", "description": "B", "enabled": False, "visible": True},
            {"id": "x", "name": "C", "description": "D", "enabled": True, "visible": True},
            {"id": "e", "name": "E", "description": "F", "enabled": False, "visible": True}])
        self.configure(scoring={"meters": {"fit": {"visible": "no"}}})
        self.assertIs(meters.settings()["fit"]["visible"], True)

    def test_levels(self):
        self.assertEqual([meters.level(n) for n in (100, 60, 59, 35, 34, 0)],
                         ["high", "high", "medium", "medium", "low", "low"])
        self.assertIsNone(meters.level(None))
        self.assertIsNone(meters.level(True))


# ---------- one question ----------

class AssessTest(MetersCase):
    def test_the_questions_about_an_offer(self):
        self.assertEqual(list(assess.offer_schema(True, ["a", "b"])["properties"]), ["fit", "criteria"])
        self.assertEqual(list(assess.offer_schema(False, ["a"])["properties"]), ["criteria"])
        self.assertEqual(assess.offer_schema(True, [])["required"], ["fit"])
        q = assess.offer_question(offer("1"), LONG.strip(), profile.clean(PROFILE), ["Staff Nurse"], [BALANCE],
                                  True, ["c1"], "de")
        self.assertTrue(q.cache)
        self.assertIn("Headline: Paediatric nurse", q.system)
        self.assertIn("- c1: Work–life balance — No night shifts.", q.system)
        self.assertIn("Write every text in German", q.system)
        self.assertIn("Title: Staff Nurse\nCompany: Acme\nWhere: onsite · Lisbon\nSalary: 30000–40000 EUR year",
                      q.message)
        self.assertIn("Criteria to assess: c1.", q.message)
        self.assertNotIn("Headline", q.message, "the profile is in the stable part only")
        only = assess.message(offer("1", salary=None), "", False, ["c2"], "en")
        self.assertIn("There is no description", only)
        self.assertNotIn("Salary", only)
        self.assertIn("This time only the person's own criteria are asked for.", only)
        no_criteria = assess.system(profile.clean(PROFILE), [], [], "en")
        self.assertNotIn("own criteria", no_criteria)

    def test_the_question_about_a_company_has_nothing_of_the_user(self):
        profile.save({**PROFILE, "headline": "Secret headline"})
        q = assess.company_question(offer("1", company="Acme (via Jobsite)"), "es")
        self.assertTrue(q.search)
        self.assertIn("Name: Acme\n", q.message)
        self.assertIn("Today is 2026-12-20.", q.message)
        self.assertNotIn("Secret headline", q.system + q.message)

    def test_what_the_engine_says_is_tidied(self):
        self.assertEqual(assess.clean_fit({**FIT, "skills": 150, "role": -3, "summary": " x  y "}),
                         {**FIT, "skills": 100, "role": 0, "summary": "x y"})
        result = assess.clean_criterion({"score": 72.4, "explanation": "Fine"}, BALANCE, "es")
        self.assertEqual({k: result[k] for k in ("score", "explanation", "language", "assessed_at")},
                         {"score": 72, "explanation": "Fine", "language": "es", "assessed_at": STAMP})
        self.assertEqual(result["description"], assess.description_fingerprint(BALANCE))
        with self.assertRaises(AIError):
            assess.clean_criterion({"explanation": "no score"}, BALANCE, "es")

    def test_a_company_needs_enough_information(self):
        seen = [{"title": "Acme reviews", "url": "https://reviews.example.com/acme"},
                {"title": "Acme news", "url": "https://news.example.org/acme"}]
        kept = assess.clean_company({**COMPANY, "sources": [
            {"title": "Made up", "url": "https://invented.example.net/"},
            {"title": "", "url": "https://news.example.org/acme"}, {"title": "x", "url": "ftp://x"}]},
            seen, "es", "anthropic", "claude-opus-5-5")
        self.assertEqual(kept["sources"], [{"title": "news.example.org", "url": "https://news.example.org/acme"},
                                           {"title": "Acme reviews", "url": "https://reviews.example.com/acme"}],
                         "only pages the search really read")
        self.assertTrue(kept["enough"])
        self.assertEqual(assess.reputation_score(kept), round(((70 * 40 + 80 * 30 + 50 * 10) / 80) * 0.6 + 70 * 0.4))
        for odd in ({"enough": False}, {"treatment": None, "stability": None, "pay": None},
                    {"treatment": None, "stability": None, "pay": None, "hiring": 90}):
            self.assertFalse(assess.clean_company({**COMPANY, **odd}, [], "es", "x", "y")["enough"], odd)
        without_seen = assess.clean_company(COMPANY, [], "es", "codex", "")
        self.assertEqual(without_seen["sources"], COMPANY["sources"], "an engine that reports no pages")
        for title in ("", "Acme careers"):
            odd = {**COMPANY, "sources": [{"title": title, "url": "https://www.[company].com/careers"},
                                          {"title": title, "url": "https://?acme"}, *COMPANY["sources"]]}
            self.assertEqual(assess.clean_company(odd, [], "es", "codex", "")["sources"], COMPANY["sources"],
                             "an address that leads nowhere is no source")

    def test_the_fit_score(self):
        self.assertEqual(assess.fit_score(FIT), round((80 * 35 + 90 * 30 + 70 * 20 + 60 * 15) / 100))
        self.assertEqual(assess.fit_score({**FIT, "missing": "A licence"}), assess.CAP)


# ---------- what is shown ----------

class ResultsTest(MetersCase):
    def test_results_say_when_they_are_out_of_date(self):
        o = offer("1")
        profile.save(PROFILE)
        self.configure(scoring={"criteria": [BALANCE]})
        store.save_offer(o["id"], fit=FIT, criteria={"work_life_balance": assess.clean_criterion(
            {"score": 40, "explanation": "Some nights"}, BALANCE, "en")}, tentative=False, language="en",
            profile=profile.current_fingerprint(), assessed_at=STAMP, engine="claude_code", model="opus")
        shown = results.results([o])
        fit = shown["fit"][o["id"]]
        self.assertEqual((fit["score"], fit["outdated"], fit["language"], fit["engine"], fit["assessed_at"]),
                         (assess.fit_score(FIT), [], "en", "claude_code", STAMP))
        self.assertEqual(shown["criteria"][o["id"]]["work_life_balance"]["level"], "medium")
        # Another language, another profile, another wording of the criterion
        page_store.put("tracking-settings-v1", json.dumps({"language": "es"}))
        profile.save({**PROFILE, "headline": "Nurse coordinator"})
        self.configure(scoring={"criteria": [{**BALANCE, "description": "Day shifts only."}]})
        shown = results.results([o])
        self.assertEqual(shown["fit"][o["id"]]["outdated"], ["language", "profile"])
        self.assertEqual(shown["criteria"][o["id"]]["work_life_balance"]["outdated"], ["language", "criterion"])

    def test_companies(self):
        known, unknown, nameless, away = offer("1"), offer("2", "Globex"), offer("3", ""), offer("4", location_fit="no")
        store.save_company("acme", {**assess.clean_company(COMPANY, [], "en", "claude_code", "opus")})
        store.save_company("globex", {**assess.clean_company({**COMPANY, "enough": False}, [], "en", "x", "y")})
        shown = results.reputations([known, unknown, nameless, away])
        self.assertEqual(shown[known["id"]]["source_links"], COMPANY["sources"])
        self.assertEqual(shown[known["id"]]["sources"], ["Acme reviews"])
        self.assertIsNone(shown[unknown["id"]], "looked up: not enough is known")
        self.assertIsNone(shown[nameless["id"]], "no company to look up")
        self.assertNotIn(away["id"], shown)


# ---------- batches ----------

class PlanTest(MetersCase):
    def test_what_is_pending(self):
        a, b, c, d = offer("a"), offer("b", "Globex"), offer("c", "Initech"), offer("d", "Umbrella", location_fit="no")
        e = offer("e", "Excluded Co")
        self.configure(search={"excluded_companies": ["Excluded Co"]})
        self.sync(a, b, c, d, e, texts={a["id"]: LONG, b["id"]: LONG})
        profile.save(PROFILE)
        ai = self.use(FakeAI(), criteria=[BALANCE, {**BALANCE, "id": "off", "enabled": False}])
        store.save_offer(b["id"], fit={**FIT, "skills": 50}, tentative=False, language="en", assessed_at=STAMP)
        store.save_offer(c["id"], fit=FIT, tentative=True, language="en", assessed_at=STAMP)
        p = runner.plan(ai)
        self.assertEqual([(o["id"], with_fit, ids) for o, with_fit, ids in p.offers], [
            (a["id"], True, ["work_life_balance"]),
            (b["id"], False, ["work_life_balance"]),
            (c["id"], False, ["work_life_balance"])])       # tentative, but its description is not known yet
        # The companies of the offers that fit best first
        self.assertEqual([o["company"] for o in p.companies], ["Initech", "Globex", "Acme"])
        # A tentative fit whose description is known by now is assessed again
        self.sync(a, b, c)
        self.assertEqual([with_fit for o, with_fit, _ in runner.plan(ai).offers if o["id"] == c["id"]], [True])

    def test_what_was_said_without_a_description_is_said_again_once_it_is_known(self):
        self.sync(offer("a"), texts={})
        profile.save(PROFILE)
        ai = self.use(FakeAI(web_search=False), criteria=[BALANCE])
        runner.start()
        self.wait()
        self.assertEqual(runner.plan(ai).offers, [])
        self.sync(offer("a"))
        self.assertEqual([(with_fit, ids) for _, with_fit, ids in runner.plan(ai).offers],
                         [(True, ["work_life_balance"])], "the criteria as much as the fit")
        runner.start()
        self.wait()
        self.assertEqual(runner.plan(ai).offers, [])

    def test_without_a_profile_only_companies(self):
        self.sync(offer("a"))
        ai = self.use(FakeAI())
        p = runner.plan(ai)
        self.assertEqual((p.offers, len(p.companies)), ([], 1))

    def test_the_reputation_only_with_engines_that_search_and_paid_ones_only_if_allowed(self):
        self.sync(offer("a"))
        self.assertEqual(runner.plan(FakeAI(web_search=False)).companies, [])
        paid = FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE)
        self.assertEqual(runner.plan(paid).companies, [])
        self.configure(scoring={"meters": {"reputation": {"with_paid_engines": True}}})
        self.assertEqual(len(runner.plan(paid).companies), 1)
        self.configure(scoring={"meters": {"reputation": {"enabled": False}}})
        self.assertEqual(runner.plan(FakeAI()).companies, [])

    def test_assessing_again(self):
        a, b = offer("a"), offer("b", "Globex")
        self.sync(a, b)
        profile.save(PROFILE)
        ai = self.use(FakeAI(), criteria=[BALANCE])
        fingerprint = profile.current_fingerprint()
        store.save_offer(a["id"], fit=FIT, criteria={"work_life_balance": assess.clean_criterion(
            {"score": 50}, BALANCE, "en")}, language="en", profile=fingerprint, assessed_at=STAMP)
        store.save_offer(b["id"], fit=FIT, language="en", profile="an older one",
                         assessed_at="2026-12-19T10:00:00+01:00")
        store.save_company("acme", assess.clean_company(COMPANY, [], "en", "x", "y"))

        def what(scope):
            p = runner.plan(ai, scope, "en")
            return [(o["id"], f, ids) for o, f, ids in p.offers], [o["company"] for o in p.companies]

        self.assertEqual(what("all"), ([(b["id"], True, ["work_life_balance"]), (a["id"], True, ["work_life_balance"])],
                                       ["Globex", "Acme"]), "what was assessed the longest ago first, or never")
        self.assertEqual(what("outdated"), ([(b["id"], True, [])], []))
        self.assertEqual(what("profile"), ([(b["id"], True, [])], []))
        self.assertEqual(runner.plan(ai, "language", "es").offers[0][1:], (True, ["work_life_balance"]))
        self.assertEqual([o["company"] for o in runner.plan(ai, "language", "es").companies], ["Acme"])
        with self.assertRaises(ListlarkError):
            runner.plan(ai, "everything")

    def test_assessments_of_another_shape_count_as_not_made(self):
        a, b = offer("a"), offer("b")
        self.sync(a, b)
        profile.save(PROFILE)
        ai = self.use(FakeAI())
        for content in (None, [], "x", 123, {a["id"]: None, b["id"]: {"assessed_at": STAMP}}):
            jsonstore.write(store.offers_file(), content)
            self.assertEqual([o["id"] for o, _, _ in runner.plan(ai).offers], [a["id"], b["id"]], content)


class MissingTest(MetersCase):
    """Why a meter that is on says nothing new of the offers: the page tells it instead of promising a result."""

    def test_nothing(self):
        profile.save(PROFILE)
        self.use(FakeAI())
        self.assertEqual(runner.missing(), {"fit": None, "reputation": None, "salary": None})

    def test_the_profile(self):
        self.use(FakeAI())
        self.assertEqual(runner.missing(), {"fit": {"code": "profile_missing", "params": {}}, "reputation": None,
                                            "salary": None})

    def test_the_engine(self):
        profile.save(PROFILE)
        self.configure(scoring={"enabled": True})
        self.assertEqual(runner.missing(), dict.fromkeys(("fit", "reputation", "salary"),
                                                         {"code": "ai_engine_not_chosen", "params": {}}))

    def test_an_engine_that_cannot_look_things_up(self):
        profile.save(PROFILE)
        blind = {"code": "ai_no_web_search", "params": {"engine": "openai_compatible"}}
        self.use(FakeAI("openai_compatible", billing=engine.LOCAL, web_search=False))
        self.assertEqual(runner.missing(), {"fit": None, "reputation": blind, "salary": blind})
        self.configure(scoring={"meters": {"salary": {"enabled": False}}})
        self.assertIsNone(runner.missing()["salary"], "it is switched off: nothing is missing")

    def test_an_engine_paid_per_use_that_may_not(self):
        profile.save(PROFILE)
        self.use(FakeAI("anthropic", billing=engine.PAY_PER_USE), salary={"with_paid_engines": True})
        self.assertEqual(runner.missing(), {"fit": None, "salary": None, "reputation": {
            "code": "ai_reputation_not_allowed", "params": {"engine": "anthropic"}}})


class AgainCountsTest(MetersCase):
    """How much there is to assess again, which the page says before the user asks for it: neither more nor less than
    what the batch would take."""

    def setUp(self):
        super().setUp()
        self.sync(offer("a", salary=None), offer("b", "Globex", salary=None), offer("c", "Globex"))
        profile.save(PROFILE)
        self.use(FakeAI(), criteria=[BALANCE])
        self.assess("all")
        language.remember("de")         # all of it is in another language

    def assess(self, scope):
        """What the batch of this scope took."""
        outcome, status = runner.start(scope)
        self.wait()
        return {kind: status["batch"][kind] if outcome == "started" else 0 for kind in runner.KINDS}

    def test_every_scope(self):
        self.assertEqual(runner.again_counts(), {
            "all": {"offers": 3, "companies": 2, "salaries": 2},
            "outdated": {"offers": 3, "companies": 2, "salaries": 2},
            "language": {"offers": 3, "companies": 2, "salaries": 2},
            "profile": {"offers": 0, "companies": 0, "salaries": 0}})
        for scope in ("profile", "language", "outdated", "all"):
            self.assertEqual(runner.again_counts()[scope], self.assess(scope), scope)

    def test_what_a_batch_would_leave_as_it_is_does_not_count(self):
        nothing = {"offers": 0, "companies": 0, "salaries": 0}
        off = {"enabled": False}
        for changes in ({"criteria": [{**BALANCE, **off}]}, {"meters": {"reputation": off, "salary": off}}):
            language.remember({"de": "es"}.get(language.current(), "de"))
            self.configure(scoring={"criteria": [BALANCE], **changes})
            self.assess("outdated")
            self.assertEqual(runner.again_counts()["outdated"], nothing, changes)

    def test_not_while_it_cannot_be_done(self):
        gate = threading.Event()
        self.use(FakeAI(gate=gate))
        runner.start("all")
        self.assertIsNone(runner.again_counts(), "a batch is changing it")
        gate.set()
        self.wait()
        self.assertIsNotNone(runner.again_counts())
        self.configure(scoring={"enabled": False})
        self.assertIsNone(runner.again_counts())
        self.configure(scoring={"enabled": True})
        with mock.patch.object(FakeAI, "check", side_effect=AIError("missing", "ai_engine_missing")):
            self.assertIsNone(runner.again_counts())


class RunTest(MetersCase):
    def setUp(self):
        super().setUp()
        self.a, self.b = offer("a"), offer("b", "Globex")
        self.sync(self.a, self.b)
        profile.save(PROFILE)

    def test_the_name_of_a_criterion_is_not_in_the_shape_of_the_answer(self):
        """Claude Code takes it in its command line, which every account of the computer can see."""
        added = {**BALANCE, "id": "no_night_shifts", "name": "No night shifts"}
        ai = self.use(FakeAI(), criteria=[BALANCE])
        runner.start()
        self.wait()
        self.configure(scoring={"criteria": [BALANCE, added]})
        runner.start()
        self.wait()
        last = ai.questions[-1]
        self.assertEqual(list(last.schema["properties"]["criteria"]["properties"]), ["c2"], "only the new one")
        self.assertIn("- c2: No night shifts — ", last.system)
        shapes = " ".join(json.dumps(question.schema) for question in ai.questions)
        self.assertNotIn("night", shapes)
        self.assertNotIn("balance", shapes)
        for o in (self.a, self.b):
            kept = store.load(store.offers_file())[o["id"]]["criteria"]
            self.assertEqual({cid: said["score"] for cid, said in kept.items()},
                             {"work_life_balance": 72, "no_night_shifts": 72})

    def test_a_batch_with_a_subscription(self):
        ai = self.use(FakeAI(), criteria=[BALANCE])
        outcome, status = runner.start(requested_language="es")
        self.assertEqual((outcome, status["state"], status["batch"]["billing"]), ("started", "scoring", "subscription"))
        done = self.wait()
        self.assertEqual((done["state"], done["failures"], done["batch"]["cost"]), ("done", 0, None))
        self.assertEqual(done["batch"]["usage"]["requests"], 4)
        kept = store.load(store.offers_file())[self.a["id"]]
        self.assertEqual((kept["fit"], kept["language"], kept["engine"], kept["tentative"]),
                         (FIT, "es", "claude_code", False))
        self.assertEqual(kept["criteria"]["work_life_balance"]["score"], 72)
        self.assertEqual(kept["profile"], profile.current_fingerprint())
        companies = store.load(store.companies_file())
        self.assertEqual(sorted(companies), ["acme", "globex"])
        self.assertEqual(companies["acme"]["sources"], COMPANY["sources"])
        self.assertEqual(len(ai.questions), 4)
        self.assertTrue(all("Spanish" in q.system for q in ai.questions))
        usage = jsonstore.read(paths.state_file(paths.AI_USAGE), {})
        self.assertEqual(usage["months"]["2026-12"]["claude_code:opus"]["requests"], 4)
        # Nothing left: a new batch has nothing to do
        self.assertEqual(runner.start()[0], "nothing")
        found = results.results([self.a, self.b])
        self.assertEqual([found["reputation"][o["id"]]["outdated"] for o in (self.a, self.b)], [[], []])
        # A new profile dates the fit, never a company's reputation: it is about the company, not about the reader
        profile.save({**PROFILE, "headline": "Paediatric nurse and ward lead"})
        found = results.results([self.a, self.b])
        self.assertEqual(found["fit"][self.a["id"]]["outdated"], ["profile"])
        self.assertEqual([found["reputation"][o["id"]]["outdated"] for o in (self.a, self.b)], [[], []])
        self.assertEqual(runner.plan(self.use(FakeAI(), criteria=[BALANCE]), "outdated", "es").companies, [])

    def test_nothing_runs_with_the_meters_switched_off_or_twice_at_once(self):
        self.use(FakeAI(), enabled=False)
        with self.assertRaises(ListlarkError) as raised:
            runner.start()
        self.assertEqual(raised.exception.code, "ai_not_enabled")
        gate = threading.Event()
        self.use(FakeAI(gate=gate))
        runner.start()
        with self.assertRaises(ListlarkError) as raised:
            runner.start()
        self.assertEqual(raised.exception.code, "ai_already_running")
        gate.set()
        self.wait()

    def test_a_pay_per_use_engine_needs_a_confirmed_estimate(self):
        ai = self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE))
        with self.assertRaises(runner.ConfirmationNeeded) as raised:
            runner.start()
        estimate = raised.exception.estimate
        self.assertEqual(raised.exception.code, "ai_confirmation_required")
        self.assertEqual((estimate["offers"], estimate["companies"], estimate["billing"], estimate["currency"],
                          estimate["prices_date"], estimate["max_cost_per_batch"], estimate["max_items_per_batch"]),
                         (2, 0, "pay_per_use", "USD", prices.DATE, 2.0, 100))
        self.assertGreater(estimate["cost"], 0)
        self.assertEqual(estimate["notices"], [{"code": code, "params": {"engine": "anthropic"}}
                                               for code in ("ai_reputation_not_allowed", "ai_salary_not_allowed")])
        self.assertEqual(ai.questions, [], "nothing was asked")
        self.assertEqual(runner.start(confirm=estimate["token"])[0], "started")
        done = self.wait()
        self.assertGreater(done["batch"]["cost"], 0)
        self.assertEqual(done["batch"]["cap"], 2.0)

    def test_an_estimate_can_be_confirmed_long_after_it_was_asked_for(self):
        self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE))
        token = runner.estimate()["token"]
        self.sync(self.b, self.a)           # a sync since then has found the same offers, in another order
        with mock.patch("time.time", return_value=time.time() + 24 * 3600):
            self.assertEqual(runner.start(confirm=token)[0], "started", "what it would assess is still the same")
            self.wait()

    def test_without_the_price_of_the_model_only_the_number_of_items_is_limited(self):
        """And nobody is told of a limit in dollars that cannot be kept."""
        self.use(FakeAI("openai_compatible", "some-model", billing=engine.PAY_PER_USE, web_search=False))
        self.configure(ai={"max_items_per_batch": 1, "max_cost_per_batch": 0.0001})
        estimate = runner.estimate()
        self.assertEqual((estimate["offers"], estimate["left_out"]["offers"], estimate["cost"]), (1, 1, None))
        self.assertEqual((estimate["max_cost_per_batch"], estimate["max_items_per_batch"]), (None, 1))
        runner.start(confirm=estimate["token"])
        batch = self.wait()["batch"]
        self.assertEqual((batch["cost"], batch["cap"], batch["notice"]), (None, None, None))
        # With its price, both
        self.configure(ai={"max_items_per_batch": 100, "max_cost_per_batch": 2.0, "prices": {"input": 1, "output": 5}})
        estimate = runner.estimate()
        self.assertGreater(estimate["cost"], 0)
        self.assertEqual((estimate["max_cost_per_batch"], estimate["max_items_per_batch"]), (2.0, 100))

    def test_a_confirmation_is_for_what_was_estimated(self):
        self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE))
        token = runner.estimate()["token"]
        self.sync(self.a, self.b, offer("c", "Initech"))           # a new offer since
        with self.assertRaises(runner.ConfirmationNeeded) as raised:
            runner.start(confirm=token)
        self.assertEqual((raised.exception.code, raised.exception.estimate["offers"]), ("ai_estimate_changed", 3))
        token = raised.exception.estimate["token"]
        with self.assertRaises(runner.ConfirmationNeeded, msg="in another language"):
            runner.start(confirm=token, requested_language="de")
        self.use(FakeAI("anthropic", "claude-sonnet-5-5", billing=engine.PAY_PER_USE))
        with self.assertRaises(runner.ConfirmationNeeded, msg="with another model"):
            runner.start(confirm=token, requested_language="en")
        self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE), criteria=[BALANCE])
        with self.assertRaises(runner.ConfirmationNeeded, msg="with one more criterion"):
            runner.start(confirm=token, requested_language="en")
        service = self.use(FakeAI("openai_compatible", "a-model", billing=engine.PAY_PER_USE))
        service.base_url = "https://ai.example.com/v1"
        self.configure(ai={"prices": {"input": 1, "output": 5}})
        token = runner.estimate()["token"]
        self.configure(ai={"prices": {"input": 2, "output": 5}})
        with self.assertRaises(runner.ConfirmationNeeded, msg="at other prices") as raised:
            runner.start(confirm=token)
        service.base_url = "https://ai.example.org/v1"
        with self.assertRaises(runner.ConfirmationNeeded, msg="at another address"):
            runner.start(confirm=raised.exception.estimate["token"])

    def test_the_limits_of_a_batch(self):
        self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE))
        self.configure(ai={"max_items_per_batch": 1})
        estimate = runner.estimate()
        self.assertEqual((estimate["offers"], estimate["left_out"]),
                         (1, {"offers": 1, "companies": 0, "salaries": 0}))
        for cap in (0, 0.0001):         # not even one fits: it is said, and not that there is nothing to assess
            self.configure(ai={"max_items_per_batch": 100, "max_cost_per_batch": cap})
            for ask in (runner.estimate, runner.start):
                with self.assertRaises(ListlarkError) as raised:
                    ask()
                self.assertEqual(raised.exception.as_dict(), {"code": "ai_cap_too_low", "params": {"engine": "anthropic"}})

    def test_assessing_everything_again_takes_what_the_last_batch_left_out(self):
        ai = self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE),
                      reputation={"with_paid_engines": True})
        self.configure(ai={"max_items_per_batch": 2})
        before = "2026-12-19T10:00:00+01:00"
        companies = ["Acme", "Globex", "Hooli", "Initech", "Umbrella"]
        self.sync(*(offer(company, company) for company in companies))
        for company in companies:
            store.save_offer(f"ashby:{company}", fit=FIT, language="en", assessed_at=before)
            store.save_company(company.lower(), {**assess.clean_company(COMPANY, [], "en", "x", "y"),
                                                 "assessed_at": before})
        for _ in range(5):
            runner.start("all", confirm=runner.estimate("all")["token"])
            self.wait()
        asked = [(q.name, company) for q in ai.questions for company in companies if company in q.message]
        self.assertEqual(sorted(asked), sorted((what, company) for what in ("offer", "reputation")
                                               for company in companies), "each one once, the companies too")

    def test_a_batch_stops_when_it_has_spent_what_it_may(self):
        ai = self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE,
                             usage={"input_tokens": 500_000, "output_tokens": 0}))
        self.configure(ai={"max_cost_per_batch": 2.5})
        with mock.patch("listlark.scoring.runner.PARALLEL", 1):
            runner.start(confirm=runner.estimate()["token"])
            done = self.wait()
        self.assertEqual(done["batch"]["notice"], {"code": "ai_budget_reached",
                                                   "params": {"spent": 4.0, "cap": 2.5, "currency": "USD"}})
        self.assertTrue(done["batch"]["stopped"])
        self.assertEqual(len(ai.questions), 2, "the second answer reached the sum: nothing more was asked")

    def test_answers_that_cannot_be_taken_count_towards_what_a_batch_may_spend(self):
        cut = AIError("other", "ai_answer_cut", engine="anthropic")
        cut.usage = engine.Usage(input_tokens=500_000, requests=1, reported=True)
        ai = self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE, failures={"Company:": cut}))
        self.sync(*(offer(str(n), f"Company {n}") for n in range(6)))
        self.configure(ai={"max_cost_per_batch": 2.5})
        with mock.patch("listlark.scoring.runner.PARALLEL", 1):
            runner.start(confirm=runner.estimate()["token"])
            done = self.wait()
        self.assertEqual((done["batch"]["cost"], done["batch"]["usage"]["requests"], done["failures"]), (4.0, 2, 2))
        self.assertEqual(done["batch"]["notice"]["code"], "ai_budget_reached")
        self.assertEqual(len(ai.questions), 2, "the second answer reached the sum: nothing more was asked")
        month = jsonstore.read(paths.state_file(paths.AI_USAGE), {})["months"]["2026-12"]
        self.assertEqual((month["anthropic:claude-opus-5-5"]["requests"], month["anthropic:claude-opus-5-5"]["cost"]),
                         (2, 4.0))

    def test_stopping_a_batch(self):
        gate = threading.Event()
        ai = self.use(FakeAI(gate=gate))
        with mock.patch("listlark.scoring.runner.PARALLEL", 1):
            runner.start()
            for _ in range(500):            # the first question is being asked
                if ai.questions:
                    break
                time.sleep(0.01)
            runner.stop()
            gate.set()
            done = self.wait()
        self.assertEqual((done["state"], done["batch"]["stopped"]), ("done", True))
        self.assertEqual(len(ai.questions), 1)

    def test_a_batch_stops_when_what_it_is_at_is_switched_off(self):
        """The meters and the engine are tried in test_api_ai_v1; here, another model, another address of the service,
        and the meters that are looked up, each one while the batch is at it."""
        self.sync(offer("a", salary=None), offer("b", "Globex", salary=None))
        for name, ai, change in (
                ("offer", FakeAI(), {"ai": {"models": {"claude_code": "haiku"}}}),
                ("offer", FakeAI("openai_compatible"), {"ai": {"base_url": "http://127.0.0.1:1234/v1"}}),
                ("reputation", FakeAI(), {"scoring": {"meters": {"reputation": {"enabled": False}}}}),
                ("salary", FakeAI(), {"scoring": {"meters": {"salary": {"enabled": False}}}})):
            self.use(ai, reputation={"enabled": True})
            answer = ai.ask

            def switched_off_meanwhile(question):
                if question.name == name:
                    self.configure(**change)
                return answer(question)
            ai.ask = switched_off_meanwhile
            with mock.patch("listlark.scoring.runner.PARALLEL", 1):
                runner.start("all")
                done = self.wait()
            self.assertEqual((done["state"], done["batch"]["stopped"]), ("done", True), name)
            self.assertEqual([q.name for q in ai.questions].count(name), 1, "the other one is not asked about")

    def test_what_goes_wrong(self):
        self.use(FakeAI(failures={"Company: Globex": AIError("other", "ai_bad_answer", engine="codex")}))
        runner.start()
        done = self.wait()
        self.assertEqual((done["state"], done["failures"]), ("done", 1))
        self.use(FakeAI(failures={"Company:": AIError("login", "ai_not_signed_in", engine="codex")}))
        jsonstore.write(paths.state_file(paths.ASSESSMENTS_V2), {})
        runner.start()
        done = self.wait()
        self.assertEqual((done["state"], done["reason"], done["error"]),
                         ("error", "login", {"code": "ai_not_signed_in", "params": {"engine": "codex"}}))

    def test_an_answer_that_breaks_something_costs_only_its_own_item(self):
        ai = self.use(FakeAI(failures={"Globex": ZeroDivisionError("odd")}))
        runner.start()
        done = self.wait()
        self.assertEqual((done["state"], done["failures"], done["batch"]["stopped"]), ("done", 2, False))
        self.assertEqual(len(ai.questions), 4, "the other offer and the companies had their turn")
        self.assertEqual((list(store.load(store.offers_file())), list(store.load(store.companies_file()))),
                         ([self.a["id"]], ["acme"]))

    def test_a_disk_that_cannot_be_written_stops_the_batch(self):
        self.sync(*[offer(str(n)) for n in range(12)])
        ai = self.use(FakeAI())
        with mock.patch("listlark.scoring.store.save_offer", side_effect=OSError("disk full")):
            runner.start()
            done = self.wait()
        self.assertEqual((done["state"], done["error"]["code"]), ("error", "unexpected"))
        self.assertLessEqual(len(ai.questions), runner.PARALLEL, "what cannot be kept is not asked")


class PolicyTest(MetersCase):
    def setUp(self):
        super().setUp()
        self.sync(offer("a"))
        profile.save(PROFILE)

    def test_after_a_sync_a_subscription_runs_by_itself(self):
        ai = self.use(FakeAI())
        self.assertTrue(runner.automatic())
        runner.after_sync()
        self.wait()
        self.assertEqual(len(ai.questions), 2)

    def test_a_sync_that_ends_during_a_batch_loses_nothing(self):
        gate = threading.Event()
        ai = self.use(FakeAI(gate=gate, web_search=False))
        runner.after_sync()
        self.sync(offer("a"), offer("b", "Globex"))            # the next sync ends while the batch is running
        runner.after_sync()
        gate.set()
        for _ in range(500):
            if len(store.load(store.offers_file())) == 2 and not runner.is_running():
                break
            time.sleep(0.01)
        self.assertEqual(sorted(store.load(store.offers_file())), ["ashby:a", "ashby:b"])
        self.assertEqual(len(ai.questions), 2)

    def test_after_a_sync_a_pay_per_use_engine_does_not(self):
        ai = self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE))
        self.assertFalse(runner.automatic())
        runner.after_sync()
        self.assertEqual(runner.request()["state"], "idle")
        self.assertFalse(runner.is_running())
        self.assertEqual(ai.questions, [])

    def test_a_model_on_this_computer_runs_by_itself(self):
        self.assertTrue(runner.automatic(FakeAI("openai_compatible", "m", billing=engine.LOCAL)) is False,
                        "not until the meters are on")
        ai = self.use(FakeAI("openai_compatible", "m", billing=engine.LOCAL, web_search=False))
        self.assertTrue(runner.automatic())
        runner.request()
        self.wait()
        self.assertEqual(len(ai.questions), 1)

    def test_with_the_meters_off_nothing_runs(self):
        ai = self.use(FakeAI(), enabled=False)
        runner.after_sync()
        runner.request()
        self.assertEqual(ai.questions, [])
