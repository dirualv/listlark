"""The routes of the AI in the neutral API: the engine, the CV, the profile, searches, meters and batches, and what
the page reads about them in `GET /api/v1/scoring` and `GET /api/v1/offers`. The engine is a stand-in; the tests at
the end go through the server itself, with its checks and its size limits. Every key and person is invented.
"""

import json
import logging
import threading
from unittest import mock

from listlark import config, jsonstore, packages, paths
from listlark.ai import engine, openai_compat
from listlark.errors import AIError
from listlark.profile import profile
from listlark.scoring import runner, store
from listlark.server import api_ai_v1, handler

from .support import error, make_docx
from .test_api_v1 import ApiCase, ServerCase, an_offer, ask
from .test_scoring import BALANCE, FIT, IDLE, LONG, PROFILE, FakeAI

KEY = "invented-test-key-one"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PROFILE_ANSWER = {"headline": "Paediatric nurse", "summary": "", "experience": [], "skills": ["Triage"],
                  "sectors": [], "languages": [], "seniority": "senior", "years_experience": 8, "wants": [],
                  "avoids": [], "locations": ["Lisbon"]}


def upload(data, content_type, name=None):
    """What `PUT /api/v1/cv` answers to a file sent as the page sends it."""
    headers = {"Content-Type": content_type, **({"X-Listlark-Filename": name} if name else {})}
    function, params = handler.find_route(api_ai_v1.routes(), "PUT", "/api/v1/cv")
    return function(handler.Request("PUT", "/api/v1/cv", params, {}, headers, {}, data))


class AiApiCase(ApiCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(runner.status.update, dict(runner.status))
        runner.status.update(IDLE)

    def use(self, ai, enabled=True, criteria=()):
        self.configure(ai={"engine": ai.kind}, scoring={"enabled": enabled, "criteria": list(criteria)})
        for target in ("listlark.ai.settings.current", "listlark.ai.settings.build"):
            patcher = mock.patch(target, return_value=ai)
            patcher.start()
            self.addCleanup(patcher.stop)
        return ai

    def wait(self):
        import time
        for _ in range(500):
            if not runner.is_running():
                return
            time.sleep(0.01)
        self.fail("the batch did not end")


class EngineRoutesTest(AiApiCase):
    def test_nothing_chosen_yet(self):
        status, payload = ask("GET", "/api/v1/ai/engine")
        self.assertEqual((status, payload["engine"], payload["ready"]), (200, None, False))
        self.assertEqual(payload["problem"], {"code": "ai_engine_not_chosen", "params": {}})
        self.assertEqual(list(payload), ["engine", "model", "base_url", "has_key", "key_source", "capabilities",
                                         "ready", "problem", "language", "limits", "prices", "engines", "presets"])
        self.assertEqual(payload["presets"]["ollama"], "http://127.0.0.1:11434/v1")

    def test_choosing_an_engine_with_a_key_that_never_comes_back(self):
        with self.assertLogs("listlark", level="DEBUG") as logs:
            logging.getLogger("listlark").debug("start")
            status, payload = ask("PUT", "/api/v1/ai/engine", {"engine": "anthropic", "model": "claude-haiku-5-5",
                                                               "api_key": KEY, "max_cost_per_batch": 0.5})
        self.assertEqual((status, payload["engine"], payload["model"], payload["has_key"], payload["key_source"]),
                         (200, "anthropic", "claude-haiku-5-5", True, "saved"))
        self.assertEqual(payload["limits"]["max_cost_per_batch"], 0.5)
        self.assertEqual(payload["prices"]["models"]["claude-haiku-5-5"], {"input": 0.10, "output": 0.50})
        self.assertEqual(payload["capabilities"]["billing"], "pay_per_use")
        self.assertNotIn(KEY, json.dumps(payload))
        self.assertNotIn(KEY, json.dumps(ask("GET", "/api/v1/ai/engine")[1]))
        self.assertNotIn(KEY, "\n".join(logs.output))
        self.assertEqual(ask("DELETE", "/api/v1/ai/engine/key")[1]["has_key"], False)
        self.assertIsNone(config.secret("ai_keys"))

    def test_what_is_refused(self):
        self.assertEqual(ask("PUT", "/api/v1/ai/engine", {"engine": "skynet"}),
                         (422, error("invalid_value", field="engine")))
        self.assertEqual(ask("PUT", "/api/v1/ai/engine", {"engine": "openai_compatible",
                                                         "base_url": "http://192.168.1.4:11434/v1"}),
                         (422, error("ai_base_url_not_allowed", host="192.168.1.4")))
        self.assertIsNone(config.get("ai.engine"), "nothing was written")
        paths.config_file().write_text("{broken", "utf-8")
        config.reset_cache()
        self.assertEqual(ask("PUT", "/api/v1/ai/engine", {"engine": "codex"}),
                         (500, error("config_unreadable", file="config.json")))

    def test_the_connection_test(self):
        ai = self.use(FakeAI("openai_compatible", "m", billing=engine.LOCAL, web_search=False))
        ai.test = lambda: {"model": "m", "models": ["m", "n"]}
        self.assertEqual(ask("POST", "/api/v1/ai/engine/test", {}), (200, {
            "ok": True, "engine": "openai_compatible", "model": "m", "models": ["m", "n"],
            "capabilities": {"web_search": False, "reads_pdf": False, "billing": "local"}}))

        def refuse():
            raise AIError("connection", "ai_unreachable", engine="openai_compatible", host="127.0.0.1")
        ai.test = refuse
        self.assertEqual(ask("POST", "/api/v1/ai/engine/test", {"engine": "openai_compatible"}),
                         (422, error("ai_unreachable", engine="openai_compatible", host="127.0.0.1")))
        self.assertEqual(ask("POST", "/api/v1/ai/engine/test", {"engine": "nope"}),
                         (422, error("invalid_value", field="engine")))

    def test_a_key_that_cannot_be_sent_is_refused_and_not_told(self):
        """Pasted with a line break inside, it would come back in the error of the request, and go to the log."""
        broken = KEY[:9] + "\n" + KEY[9:]
        for engine_kind, url in (("openai_compatible", "http://127.0.0.1:9/v1"), ("anthropic", None)):
            with self.assertLogs("listlark", level="DEBUG") as logs:
                logging.getLogger("listlark").debug("start")
                answer = ask("POST", "/api/v1/ai/engine/test", {"engine": engine_kind, "base_url": url, "model": "m",
                                                                 "api_key": broken})
            self.assertEqual(answer, (422, error("invalid_value", field="api_key")))
            self.assertNotIn(KEY[9:], "\n".join(logs.output))

    def test_a_compatible_service_lists_its_models_before_one_is_chosen(self):
        self.configure(ai={"engine": "openai_compatible", "base_url": "http://127.0.0.1:11434/v1"})
        self.assertEqual(ask("GET", "/api/v1/ai/engine")[1]["problem"]["code"], "ai_model_not_found")
        listed = (200, {"data": [{"id": "model-b"}, {"id": "model-a"}]})
        with mock.patch.object(openai_compat.OpenAICompatible, "_open", return_value=listed) as asked:
            status, payload = ask("POST", "/api/v1/ai/engine/test", {"language": "es"})
        self.assertEqual((status, payload["model"], payload["models"]), (200, None, ["model-a", "model-b"]))
        self.assertEqual(asked.call_args[0][0], "/models")
        # an address that cannot be used is still refused before anything is asked
        with mock.patch.object(openai_compat.OpenAICompatible, "_open") as asked:
            self.assertEqual(ask("POST", "/api/v1/ai/engine/test", {"base_url": "http://192.168.1.4:11434/v1"}),
                             (422, error("ai_base_url_not_allowed", host="192.168.1.4")))
        asked.assert_not_called()

    def test_without_any_engine_the_test_says_so(self):
        self.assertEqual(ask("POST", "/api/v1/ai/engine/test", {}), (422, error("ai_engine_not_chosen")))

    def test_usage(self):
        self.assertEqual(ask("GET", "/api/v1/ai/usage"), (200, {"currency": "USD", "months": {}}))


class CvAndProfileRoutesTest(AiApiCase):
    def test_uploading_reading_and_forgetting_the_cv(self):
        library = {"installed": False, "package": "pypdf", "command": packages.install_command("pypdf")}
        with mock.patch("importlib.util.find_spec", return_value=None):
            self.assertEqual(ask("GET", "/api/v1/cv"), (200, {"cv": None, "pdf_library": library}))
        status, payload = upload(make_docx("Ana Example", "Registered nurse"), DOCX, "Ana%20Example%20CV.docx")
        self.assertEqual((status, payload["cv"]["name"], payload["cv"]["kind"], payload["cv"]["reading"]),
                         (200, "Ana Example CV.docx", "docx", "text"))
        self.assertEqual(upload(b"\x89PNG", "image/png"), (422, error("cv_type_unsupported", content_type="image/png")))
        self.assertEqual(ask("PUT", "/api/v1/cv/text", {"text": "Ana Example, nurse"})[1]["cv"]["text"]["method"],
                         "pasted")
        self.assertEqual(ask("PUT", "/api/v1/cv/text", {"text": ""}), (422, error("cv_empty")))
        self.assertIsNone(ask("DELETE", "/api/v1/cv")[1]["cv"])

    def test_the_profile(self):
        self.assertEqual(ask("GET", "/api/v1/profile")[1]["profile"], None)
        self.use(FakeAI())
        self.assertEqual(ask("POST", "/api/v1/profile/generate", {}), (422, error("cv_missing")))
        upload(make_docx("Ana Example", "Registered nurse"), DOCX)
        ai = self.use(FakeAI())
        ai.ask = lambda q: engine.Answer(data=engine.checked(dict(PROFILE_ANSWER), q, "claude_code"),
                                         usage=engine.Usage(requests=1, reported=True), model="opus")
        status, payload = ask("POST", "/api/v1/profile/generate", {"language": "de"})
        self.assertEqual((status, payload["profile"]["headline"], payload["language"], payload["usage"]["requests"]),
                         (200, "Paediatric nurse", "de", 1))
        status, payload = ask("PUT", "/api/v1/profile", {"profile": {**PROFILE_ANSWER, "notes": "Mine"}})
        self.assertEqual((status, payload["profile"]["notes"]), (200, "Mine"))
        self.assertEqual(ask("PUT", "/api/v1/profile", {"profile": {"seniority": "guru"}}),
                         (422, error("invalid_value", field="seniority")))
        self.assertEqual(ask("DELETE", "/api/v1/profile")[1]["profile"], None)

    def test_an_engine_that_fails_while_writing_the_profile(self):
        upload(make_docx("Ana Example"), DOCX)
        ai = self.use(FakeAI())

        def fail(question):
            raise AIError("limit", "ai_quota_exceeded", engine="anthropic")
        ai.ask = fail
        self.assertEqual(ask("POST", "/api/v1/profile/generate", {}),
                         (422, error("ai_quota_exceeded", engine="anthropic")))

    def test_searches(self):
        self.assertEqual(ask("POST", "/api/v1/searches/propose", {}), (422, error("profile_missing")))
        profile.save(PROFILE)
        ai = self.use(FakeAI())
        ai.ask = lambda q: engine.Answer(data={"roles": [{"name": "Nurse Coordinator", "other_names": ["Charge Nurse"],
                                                          "why": "Fits"}]}, usage=engine.Usage(), model="opus")
        status, payload = ask("POST", "/api/v1/searches/propose", {"current_roles": ["Staff Nurse"]})
        self.assertEqual((status, payload["roles"]), (200, [{"name": "Nurse Coordinator",
                                                            "other_names": ["Charge Nurse"], "why": "Fits"}]))
        self.assertEqual(ask("POST", "/api/v1/searches/accept", {"roles": payload["roles"]}),
                         (200, {"role_synonyms": {"nurse coordinator": ["Charge Nurse"]}}))
        self.assertEqual(ask("POST", "/api/v1/searches/accept", {"roles": []}),
                         (422, error("invalid_value", field="roles")))


class MetersAndBatchesRoutesTest(AiApiCase):
    def setUp(self):
        super().setUp()
        self.write_last_sync(an_offer())
        jsonstore.write(paths.state_file(paths.DESCRIPTIONS), {an_offer()["id"]: LONG})
        profile.save(PROFILE)

    def test_the_meters(self):
        status, payload = ask("GET", "/api/v1/meters")
        self.assertEqual((status, payload["enabled"], payload["criteria"], payload["max_criteria"]),
                         (200, False, [], 10))
        function, params = handler.find_route(api_ai_v1.routes(), "GET", "/api/v1/meters")
        german = function(handler.Request("GET", "/api/v1/meters", params, {"language": "de"}, {}, {}))[1]
        self.assertEqual(german["templates"][0]["name"], "Vereinbarkeit von Beruf und Privatleben")
        status, payload = ask("PUT", "/api/v1/meters", {"enabled": True, "criteria": [BALANCE]})
        self.assertEqual((status, payload["enabled"], payload["criteria"][0]["id"]), (200, True, "work_life_balance"))
        function, params = handler.find_route(api_ai_v1.routes(), "PUT", "/api/v1/meters")
        saved = function(handler.Request("PUT", "/api/v1/meters", params, {"language": "de"}, {}, {"enabled": True}))[1]
        self.assertEqual(saved, {**payload, "templates": german["templates"]}, "saving answers in the same language")
        self.assertEqual(ask("PUT", "/api/v1/meters", {"criteria": [{"name": ""}]}),
                         (422, error("invalid_value", field="criteria[0].name")))

    def test_a_pay_per_use_batch_from_estimate_to_end(self):
        ai = self.use(FakeAI("anthropic", "claude-opus-5-5", billing=engine.PAY_PER_USE), criteria=[BALANCE])
        status, estimate = ask("POST", "/api/v1/assessment/estimate", {"language": "es"})
        self.assertEqual((status, estimate["offers"], estimate["language"], estimate["scope"]),
                         (200, 1, "es", "pending"))
        status, payload = ask("POST", "/api/v1/assessment/start", {})
        self.assertEqual((status, payload["error"]["code"], payload["estimate"]["offers"]),
                         (409, "ai_confirmation_required", 1))
        self.assertEqual(ai.questions, [])
        scoring = ask("GET", "/api/v1/scoring")[1]
        self.assertEqual((scoring["automatic"], scoring["needs_confirmation"]), (False, True))
        self.assertEqual(ask("POST", "/api/v1/scoring")[1]["state"], "idle", "never by itself")
        status, payload = ask("POST", "/api/v1/assessment/start", {"confirm": estimate["token"], "language": "es"})
        self.assertEqual((status, payload["outcome"], payload["batch"]["billing"]), (202, "started", "pay_per_use"))
        self.wait()
        scoring = ask("GET", "/api/v1/scoring")[1]
        self.assertEqual((scoring["state"], scoring["batch"]["offers"], scoring["batch"]["stopped"]), ("done", 1, False))
        self.assertGreater(scoring["batch"]["cost"], 0)
        offer_id = an_offer()["id"]
        self.assertEqual(scoring["results"]["criteria"][offer_id]["work_life_balance"]["level"], "high")
        self.assertEqual(scoring["results"]["fit"][offer_id]["sections"]["skills"], FIT["skills"])
        shown = ask("GET", "/api/v1/offers")[1]["offers"][0]
        self.assertEqual(shown["criteria"]["work_life_balance"]["score"], 72)
        self.assertEqual(shown["fit"]["sections"]["skills"], FIT["skills"])

    def test_a_subscription_batch_and_assessing_again(self):
        ai = self.use(FakeAI())
        status, payload = ask("POST", "/api/v1/assessment/start", {})
        self.assertEqual((status, payload["outcome"]), (202, "started"))
        self.wait()
        self.assertEqual(ask("POST", "/api/v1/assessment/start", {})[1]["outcome"], "nothing")
        asked = len(ai.questions)
        status, payload = ask("POST", "/api/v1/assessment/again", {"scope": "all"})
        self.assertEqual((status, payload["outcome"], payload["batch"]["kind"], payload["batch"]["scope"]),
                         (202, "started", "again", "all"))
        self.wait()
        self.assertEqual(len(ai.questions), 2 * asked)
        self.assertEqual(ask("POST", "/api/v1/assessment/again", {"scope": "pending"}),
                         (422, error("invalid_value", field="scope")))
        self.assertEqual(ask("POST", "/api/v1/assessment/start", {"scope": "everything"}),
                         (422, error("invalid_value", field="scope")))
        self.assertEqual(ask("POST", "/api/v1/assessment/stop", {})[0], 200)

    def test_switched_off(self):
        self.use(FakeAI(), enabled=False)
        self.assertEqual(ask("POST", "/api/v1/assessment/start", {}), (422, error("ai_not_enabled")))
        self.assertEqual(ask("POST", "/api/v1/assessment/estimate", {})[0], 200, "an estimate is only words")

    def test_switching_the_ai_off_stops_the_batch_that_is_running(self):
        """The page says at once that no more jobs are sent to it."""
        config.set_secret("ai_keys", {"anthropic": KEY})
        for method, path, change in (("PUT", "/api/v1/meters", {"enabled": False}),
                                     ("PUT", "/api/v1/ai/engine", {"engine": None}),
                                     ("DELETE", "/api/v1/ai/engine/key", {})):
            self.write_last_sync(*(an_offer(f"{n:08d}-2222-3333-4444-555555555555") for n in range(20)))
            jsonstore.write(store.offers_file(), {})
            gate = threading.Event()
            ai = self.use(FakeAI("anthropic", gate=gate))
            ask("POST", "/api/v1/assessment/start", {})
            self.assertEqual(ask(method, path, change)[0], 200)
            gate.set()
            self.wait()
            scoring = ask("GET", "/api/v1/scoring")[1]
            self.assertEqual((scoring["state"], scoring["batch"]["stopped"]), ("done", True), path)
            self.assertLessEqual(len(ai.questions), runner.PARALLEL, "only the ones that were being asked already")

    def test_without_a_profile_it_is_said_instead_of_nothing_to_assess(self):
        """No offer can be compared with a profile that does not exist."""
        ask("DELETE", "/api/v1/profile")
        for ai in (FakeAI("openai_compatible", billing=engine.LOCAL, web_search=False),
                   FakeAI("anthropic", billing=engine.PAY_PER_USE)):
            self.use(ai)
            for path, body in (("start", {}), ("again", {"scope": "all"}), ("estimate", {})):
                self.assertEqual(ask("POST", f"/api/v1/assessment/{path}", body), (422, error("profile_missing")), path)
        self.assertEqual(ask("GET", "/api/v1/meters")[1]["missing"], {
            "fit": {"code": "profile_missing", "params": {}},
            "reputation": {"code": "ai_reputation_not_allowed", "params": {"engine": "anthropic"}},
            "salary": {"code": "ai_salary_not_allowed", "params": {"engine": "anthropic"}}})
        ai = self.use(FakeAI())             # what does not depend on the profile is looked up all the same
        self.assertEqual(ask("POST", "/api/v1/assessment/start", {})[1]["outcome"], "started")
        self.wait()
        self.assertEqual([q.name for q in ai.questions], ["reputation"])
        self.assertEqual(ask("POST", "/api/v1/assessment/start", {}), (422, error("profile_missing")))

    def test_already_running(self):
        gate = threading.Event()
        self.use(FakeAI(gate=gate))
        ask("POST", "/api/v1/assessment/start", {})
        self.assertEqual(ask("POST", "/api/v1/assessment/start", {}), (409, error("ai_already_running")))
        gate.set()
        self.wait()

    def test_without_an_engine(self):
        self.configure(scoring={"enabled": True})
        self.assertEqual(ask("POST", "/api/v1/assessment/start", {}), (422, error("ai_engine_not_chosen")))


class ThroughTheServerAiTest(ServerCase):
    def test_uploading_a_cv(self):
        data = make_docx("Ana Example", "Registered nurse")
        status, _, payload = self.request("PUT", "/api/v1/cv", self.own(**{
            "Content-Type": DOCX, "X-Listlark-Filename": "Ana%20CV.docx"}), data)
        self.assertEqual((status, payload["cv"]["name"]), (200, "Ana CV.docx"))
        self.assertEqual(self.call("GET", "/api/v1/cv")[1]["cv"]["kind"], "docx")

    def test_a_file_too_large_is_refused_before_it_is_read(self):
        with mock.patch.object(api_ai_v1.put_cv, "max_body", 1000):
            status, _, payload = self.request("PUT", "/api/v1/cv", self.own(**{"Content-Type": "text/plain"}),
                                              b"x" * 1001)
        self.assertEqual((status, payload), (413, error("file_too_large", max_bytes=1000)))
        self.assertIsNone(self.call("GET", "/api/v1/cv")[1]["cv"])

    def test_a_json_route_still_takes_json_only(self):
        status, _, payload = self.request("PUT", "/api/v1/cv/text", self.own(), b"not json")
        self.assertEqual((status, payload), (400, error("bad_request")))

    READING = ("/api/v1/ai/engine", "/api/v1/ai/usage", "/api/v1/cv", "/api/v1/profile", "/api/v1/meters")

    def changes(self):
        return (("PUT", "/api/v1/ai/engine", {"engine": "codex"}), ("DELETE", "/api/v1/ai/engine/key", None),
                ("POST", "/api/v1/ai/engine/test", {}), ("PUT", "/api/v1/cv", make_docx("Ana")),
                ("PUT", "/api/v1/cv/text", {"text": "Ana"}), ("DELETE", "/api/v1/cv", None),
                ("POST", "/api/v1/profile/generate", {}), ("PUT", "/api/v1/profile", {"profile": PROFILE}),
                ("DELETE", "/api/v1/profile", None), ("POST", "/api/v1/searches/propose", {}),
                ("POST", "/api/v1/searches/accept", {"roles": [{"name": "Nurse", "other_names": ["RN"]}]}),
                ("PUT", "/api/v1/meters", {"enabled": True}), ("POST", "/api/v1/assessment/estimate", {}),
                ("POST", "/api/v1/assessment/start", {}), ("POST", "/api/v1/assessment/again", {"scope": "all"}),
                ("POST", "/api/v1/assessment/stop", {}))

    def test_every_route_is_tried_here(self):
        tried = {("GET", path) for path in self.READING} | {(method, path) for method, path, _ in self.changes()}
        self.assertEqual(tried, set(api_ai_v1.routes()))

    def test_only_the_page_itself_may_read_or_change_anything(self):
        profile.save(PROFILE)
        before = paths.config_file().read_bytes() if paths.config_file().exists() else None
        for path in self.READING:
            for headers in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
                status, answer_headers, payload = self.request("GET", path, headers)
                self.assertEqual((status, payload), (403, error("forbidden")), (path, headers))
        for method, path, body in self.changes():
            for headers in ({"Origin": self.origin}, self.own(Origin="https://evil.example"),
                            {"X-Listlark-Request": "1"}):
                status, _, payload = self.request(method, path, headers, body)
                self.assertEqual((status, payload), (403, error("forbidden")), (method, path, headers))
        self.assertEqual(paths.config_file().read_bytes() if paths.config_file().exists() else None, before)
        self.assertEqual(profile.content()["headline"], PROFILE["headline"])
        self.assertFalse(paths.files_dir().exists())
        self.assertEqual(store.load(store.offers_file()), {})
