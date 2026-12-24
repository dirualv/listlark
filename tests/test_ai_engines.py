"""The AI engines behind one interface: checking answers, and each adapter with what stands in for its engine.

Nothing here reaches a real service. Claude Code is replaced (`subprocess.run`), Codex by a fake program written for
each test, the Anthropic package by a fake module (the real one is not even installed), and OpenAI-compatible services
by a small server on this computer. Only `RealLocalModelTest` talks to a real model, and only when LISTLARK_TEST_OLLAMA
names one of the Ollama of this computer (otherwise it is skipped). Every key, name and address is invented.
"""

import json
import logging
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from listlark import config, jsonstore, packages, paths, store
from listlark.ai import anthropic_api, claude_cli, claude_code, codex, cost, engine, language, openai_compat, prices, schema
from listlark.ai import settings as ai_settings
from listlark.errors import AIError, ListlarkError

from .support import DataDirCase, at, freeze_time

_LEVEL = {}


def setUpModule():
    """Failures are provoked on purpose here: what the app logs about them is not shown."""
    logger = logging.getLogger("listlark")
    _LEVEL["listlark"] = logger.level
    logger.setLevel(logging.CRITICAL + 1)


def tearDownModule():
    logging.getLogger("listlark").setLevel(_LEVEL["listlark"])


KEY = "invented-test-key-one"
OTHER_KEY = "invented-test-key-two"
SIMPLE = {"type": "object", "properties": {"color": {"type": "string"},
                                           "count": {"type": "integer", "minimum": 0, "maximum": 10}},
          "required": ["color", "count"], "additionalProperties": False}


def question(**changes):
    return engine.Question(**{"system": "You count invented apples.", "message": "Three green apples.",
                              "schema": SIMPLE, **changes})


def used_in_vain(testcase, e, **changes):
    """Ask the engine `e` a question that ends in an AIError: (its code, what was used in spite of it or None)."""
    with testcase.assertRaises(AIError) as raised:
        e.ask(question(**changes))
    usage = raised.exception.usage
    return raised.exception.code, usage and (usage.input_tokens, usage.output_tokens, usage.requests)


class SchemaTest(unittest.TestCase):
    def test_numbers_written_as_text_become_numbers(self):
        self.assertEqual(schema.coerce({"color": "green", "count": "3"}, SIMPLE), {"color": "green", "count": 3})
        self.assertEqual(schema.coerce({"count": "72%"}, SIMPLE), {"count": 72})
        self.assertEqual(schema.coerce({"count": "many"}, SIMPLE), {"count": "many"})
        nested = {"type": "object", "properties": {"items": {"type": "array", "items": SIMPLE}}}
        self.assertEqual(schema.coerce({"items": [{"count": "2"}]}, nested), {"items": [{"count": 2}]})

    def test_validation_checks_types_and_keys_but_not_limits(self):
        schema.validate({"color": "green", "count": 3}, SIMPLE)
        schema.validate({"color": "green", "count": 30}, SIMPLE)          # above the maximum: trimmed later
        schema.validate({"color": "green", "count": 3.0}, SIMPLE)         # a whole number all the same
        for bad, where in (({"color": "green"}, "count"), ({"color": 5, "count": 3}, "color"),
                           ({"color": "g", "count": 3, "extra": 1}, "extra"), ({"color": "g", "count": 2.5}, "count"),
                           ({"color": "g", "count": True}, "count"), ([], ""),
                           ({"color": "g", "count": 10 ** 400}, "count"),       # no float can hold it
                           ({"color": "g", "count": float("nan")}, "count"), ({"color": "g", "count": float("inf")}, "count")):
            with self.assertRaises(schema.SchemaError) as raised:
                schema.validate(bad, SIMPLE)
            self.assertEqual(raised.exception.path, where)
        with self.assertRaises(schema.SchemaError):
            schema.validate("x", {"type": "string", "enum": ["a", "b"]})
        schema.validate(None, {"type": ["integer", "null"]})

    def test_a_property_of_the_schema_for_apis_may_be_called_like_a_limit(self):
        # as a personal criterion called "Format" is
        points, names = {"type": "integer", "minimum": 0, "maximum": 100}, ["format", "maximum", "properties"]
        stripped = schema.for_api({"type": "object", "properties": dict.fromkeys(names, points), "required": names})
        self.assertEqual(stripped, {"type": "object", "properties": dict.fromkeys(names, {"type": "integer"}),
                                    "required": names})

    def test_the_schema_for_apis_has_no_limits(self):
        stripped = schema.for_api({**SIMPLE, "properties": {**SIMPLE["properties"],
                                                            "tags": {"type": "array", "maxItems": 3,
                                                                     "items": {"type": "string", "maxLength": 9}}}})
        self.assertNotIn("minimum", json.dumps(stripped))
        self.assertNotIn("maxItems", json.dumps(stripped))
        self.assertEqual(stripped["properties"]["count"], {"type": "integer"})
        self.assertIn("maximum", json.dumps(SIMPLE), "the original is left as it was")

    def test_the_json_object_in_a_text(self):
        self.assertEqual(schema.json_object('{"a": 1}'), {"a": 1})
        self.assertEqual(schema.json_object('Here it is:\n```json\n{"a": 1}\n```\nDone.'), {"a": 1})
        self.assertEqual(schema.json_object('Sure! {"a": {"b": 2}} Hope it helps.'), {"a": {"b": 2}})
        for nothing in (None, "", "no json", "[1, 2]", 5, "{broken"):
            self.assertIsNone(schema.json_object(nothing))

    def test_a_question_carries_its_schema_into_the_prompt_when_needed(self):
        prompt = question().prompt_with_schema()
        self.assertTrue(prompt.startswith("You count invented apples."))
        self.assertIn('"maximum":10', prompt)

    def test_an_answer_is_checked_against_the_question(self):
        self.assertEqual(engine.checked({"color": "g", "count": "4"}, question(), "codex"), {"color": "g", "count": 4})
        for bad in (None, [], {"color": "g"}):
            with self.assertRaises(AIError) as raised:
                engine.checked(bad, question(), "codex")
            self.assertEqual(raised.exception.as_dict(), {"code": "ai_bad_answer", "params": {"engine": "codex"}})


# ---------- Claude Code ----------

class FakeClaude:
    """Stands in for `subprocess.run` when Claude Code is started."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, command, **how):
        self.calls.append({"command": list(command), **how})
        return types.SimpleNamespace(stdout=json.dumps(self.answer), stderr="", returncode=0)


class ClaudeCodeTest(DataDirCase):
    def setUp(self):
        super().setUp()
        program = self.data_dir / "bin" / "claude"
        program.parent.mkdir()
        program.write_text("", "utf-8")
        for target, value in (("listlark.ai.claude_cli.KNOWN_PLACES", (program,)),
                              ("listlark.ai.claude_cli._asking", 0)):
            patcher = mock.patch(target, new=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake(self, structured, **more):
        fake = FakeClaude({"type": "result", "is_error": False, "structured_output": structured, **more})
        patcher = mock.patch("subprocess.run", new=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_the_model_chosen_is_asked_for_and_only_the_default_has_a_fallback(self):
        self.assertEqual(claude_cli._command("c", {}, False, [], None)[2:6], ["--model", "opus", "--fallback-model",
                                                                               "sonnet"])
        self.assertEqual(claude_cli._command("c", {}, False, [], "sonnet")[2:5], ["--model", "sonnet",
                                                                                  "--output-format"])
        self.assertEqual(claude_cli._command("c", {}, False, [], "haiku")[2:6], ["--model", "haiku",
                                                                                 "--fallback-model", "sonnet"])

    def test_an_answer_with_what_it_used(self):
        fake = self.fake({"color": "green", "count": "3"}, usage={
            "input_tokens": 100, "output_tokens": 20, "cache_read_input_tokens": 50, "cache_creation_input_tokens": 7},
            modelUsage={"claude-sonnet-5-5": {"webSearchRequests": 2}})
        answer = claude_code.ClaudeCode("sonnet").ask(question(search=True))
        self.assertEqual(answer.data, {"color": "green", "count": 3})
        self.assertEqual(answer.model, "claude-sonnet-5-5")
        self.assertEqual(answer.usage.as_dict(), {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 50,
                                                  "cache_write_tokens": 7, "searches": 2, "requests": 1})
        command = fake.calls[0]["command"]
        self.assertEqual(command[2:4], ["--model", "sonnet"])
        self.assertIn("WebSearch", command)
        self.assertNotIn("You count invented apples.", " ".join(command), "the instructions travel in a file")
        self.assertIs(answer.searched, True)

    def test_an_answer_given_without_searching(self):
        green = {"color": "green", "count": 3}
        self.fake(green, modelUsage={"claude-opus-5-5": {"webSearchRequests": 0}})
        with self.assertRaises(AIError) as raised:
            claude_code.ClaudeCode().ask(question(search=True))
        self.assertEqual(raised.exception.code, "ai_search_failed")
        answer = claude_code.ClaudeCode().ask(question(search=True, must_search=False))
        self.assertEqual((answer.data, answer.searched), (green, False), "taken, and it says it did not search")
        self.fake(green)
        self.assertIsNone(claude_code.ClaudeCode().ask(question(search=True)).searched, "an engine that does not say")

    def test_an_answer_that_is_not_taken_counts_all_the_same(self):
        used = {"usage": {"input_tokens": 100, "output_tokens": 20}}
        self.fake({"colour": "green"}, **used)
        self.assertEqual(used_in_vain(self, claude_code.ClaudeCode()), ("ai_bad_answer", (100, 20, 1)))
        self.fake(None, result="Three, all of them green.", **used)
        self.assertEqual(used_in_vain(self, claude_code.ClaudeCode()), ("ai_no_answer", (100, 20, 1)))
        self.fake({"color": "green", "count": 3}, modelUsage={"claude-opus-5-5": {"webSearchRequests": 0}}, **used)
        self.assertEqual(used_in_vain(self, claude_code.ClaudeCode(), search=True), ("ai_search_failed", (100, 20, 1)))
        self.fake(None, api_error="rate_limit", usage={"input_tokens": 0, "output_tokens": 0})
        self.assertEqual(used_in_vain(self, claude_code.ClaudeCode()), ("ai_limit", None), "nothing was answered")

    def test_what_it_can_do(self):
        e = claude_code.ClaudeCode()
        self.assertEqual((e.model, e.capabilities().as_dict()),
                         ("opus", {"web_search": True, "reads_pdf": False, "billing": "subscription"}))
        self.assertTrue(e.installed())
        with mock.patch("listlark.ai.claude_cli.KNOWN_PLACES", new=()), \
                mock.patch("shutil.which", return_value=None):
            with self.assertRaises(AIError) as raised:
                e.check()
        self.assertEqual(raised.exception.code, "ai_engine_missing")

    def test_the_connection_test_asks_the_smallest_question(self):
        fake = self.fake({"ok": True})
        self.assertEqual(claude_code.ClaudeCode().test(), {"model": "opus", "models": ["opus", "sonnet", "haiku"]})
        self.assertEqual(len(fake.calls), 1)

    def test_a_badly_shaped_answer(self):
        self.fake({"colour": "green"})
        with self.assertRaises(AIError) as raised:
            claude_code.ClaudeCode().ask(question())
        self.assertEqual(raised.exception.code, "ai_bad_answer")


# ---------- Codex ----------

FAKE_CODEX = r'''
import json, os, stat, sys, time
here = os.path.dirname(os.path.abspath(__file__))
scenario = json.load(open(os.path.join(here, "scenario.json")))
args = sys.argv[1:]
record = {"args": args, "env": dict(os.environ), "cwd": os.getcwd()}
if args[:2] == ["login", "status"]:
    json.dump(record, open(os.path.join(here, "record.json"), "w"))
    sys.exit(scenario.get("login_status", 0))
record["stdin"] = sys.stdin.read()
schema_file, answer_file = args[args.index("--output-schema") + 1], args[args.index("-o") + 1]
record["schema"] = json.load(open(schema_file))
record["modes"] = [stat.S_IMODE(os.stat(f).st_mode) for f in (schema_file, answer_file)]
record["files"] = [schema_file, answer_file]
json.dump(record, open(os.path.join(here, "record.json"), "w"))
mode = scenario["mode"]
if mode == "sleep":
    time.sleep(5)
if mode == "answer":
    open(answer_file, "w").write(json.dumps(scenario["answer"]))
    print(json.dumps({"type": "thread.started", "thread_id": "t"}))
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 400,
                                                         "output_tokens": 50, "reasoning_output_tokens": 30}}))
elif mode == "message_only":
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(scenario["answer"])}}))
elif mode == "error":
    print(json.dumps({"type": "turn.failed", "error": {"message": scenario["message"]}}))
    sys.exit(1)
elif mode == "garbage":
    print("not json at all")
    sys.exit(scenario.get("status", 0))
'''


class CodexTest(DataDirCase):
    def setUp(self):
        super().setUp()
        self.bin = self.data_dir / "bin"
        self.bin.mkdir()
        (self.bin / "fake_codex.py").write_text(FAKE_CODEX, "utf-8")
        program = self.bin / "codex"
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{self.bin / "fake_codex.py"}" "$@"\n', "utf-8")
        program.chmod(0o755)
        self.program = program
        patcher = mock.patch("listlark.ai.codex.KNOWN_PLACES", new=(self.data_dir / "nowhere", program))
        patcher.start()
        self.addCleanup(patcher.stop)

    def scenario(self, **what):
        if os.name == "nt":
            self.skipTest("the pretend Codex is a script of Unix")
        (self.bin / "scenario.json").write_text(json.dumps(what), "utf-8")

    def record(self):
        return json.loads((self.bin / "record.json").read_text("utf-8"))

    def test_a_question_and_how_codex_is_started(self):
        self.scenario(mode="answer", answer={"color": "green", "count": 3})
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": KEY, "CODEX_API_KEY": KEY, "CODEX_HOME": "/somewhere"}):
            answer = codex.Codex("gpt-invented").ask(question())
        self.assertEqual(answer.data, {"color": "green", "count": 3})
        self.assertEqual(answer.usage.as_dict(), {"input_tokens": 600, "output_tokens": 80, "cache_read_tokens": 400,
                                                  "cache_write_tokens": 0, "searches": 0, "requests": 1})
        seen = self.record()
        args = seen["args"]
        self.assertEqual(args[0], "exec")
        for flag in ("--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules"):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertIn("features.shell_tool=false", args)
        self.assertIn("features.view_image=false", args)
        self.assertIn('web_search="disabled"', args)
        self.assertEqual(args[args.index("-m") + 1], "gpt-invented")
        self.assertEqual(args[-1], "-", "the question comes through the standard input")
        # Nothing of the question is in the arguments, which any program of the computer can read
        self.assertNotIn("apples", " ".join(args))
        self.assertEqual(seen["stdin"], "You count invented apples.\n\nThree green apples.")
        # The shape of the answer goes without the limits APIs refuse; the files are private, and removed after
        self.assertEqual(seen["schema"]["properties"]["count"], {"type": "integer"})
        if os.name != "nt":
            self.assertEqual(seen["modes"], [0o600, 0o600])
        self.assertFalse(any(Path(f).exists() for f in seen["files"]))
        self.assertEqual(Path(seen["cwd"]).resolve(), (paths.data_dir() / "work" / "codex").resolve())
        # A clean environment: no API key (that would be charged apart), but where Codex keeps its sign-in
        self.assertNotIn("OPENAI_API_KEY", seen["env"])
        self.assertNotIn("CODEX_API_KEY", seen["env"])
        self.assertEqual(seen["env"]["CODEX_HOME"], "/somewhere")

    def test_with_search_and_without_a_model(self):
        self.scenario(mode="answer", answer={"color": "red", "count": 1})
        codex.Codex().ask(question(search=True))
        args = self.record()["args"]
        self.assertIn('web_search="live"', args)
        self.assertNotIn("-m", args)

    def test_whether_it_searched_as_far_as_it_says(self):
        self.assertIs(codex._searched([{"type": "item.completed", "item": {"type": "web_search", "query": "x"}}]), True)
        self.assertIsNone(codex._searched([{"type": "item.completed", "item": {"type": "agent_message"}}, {"item": 5}]))

    def test_an_answer_found_in_the_events_only(self):
        self.scenario(mode="message_only", answer={"color": "red", "count": 1})
        self.assertEqual(codex.Codex().ask(question()).data, {"color": "red", "count": 1})

    def test_what_goes_wrong(self):
        cases = ((dict(mode="error", message="401 Unauthorized: please log in"), "ai_not_signed_in", "login"),
                 (dict(mode="error", message="You've hit your usage limit."), "ai_quota_exceeded", "limit"),
                 (dict(mode="error", message="unexpected status 402 Payment Required"), "ai_quota_exceeded", "limit"),
                 (dict(mode="error", message="Your workspace is out of credits."), "ai_quota_exceeded", "limit"),
                 (dict(mode="error", message="The model 'x' does not exist"), "ai_model_not_found", "missing"),
                 (dict(mode="error", message="Stream closed (request 84014290)"), "ai_no_answer", "other"),
                 (dict(mode="garbage", status=2), "ai_no_answer", "other"))
        for scenario, code, reason in cases:
            self.scenario(**scenario)
            with self.assertRaises(AIError) as raised:
                codex.Codex().ask(question())
            self.assertEqual((raised.exception.code, raised.exception.reason, raised.exception.params["engine"]),
                             (code, reason, "codex"), scenario)

    def test_an_answer_that_is_not_taken_counts_all_the_same(self):
        self.scenario(mode="answer", answer={"colour": "green"})
        self.assertEqual(used_in_vain(self, codex.Codex()), ("ai_bad_answer", (600, 80, 1)))
        self.scenario(mode="answer", answer="Three, all of them green.")
        self.assertEqual(used_in_vain(self, codex.Codex()), ("ai_no_answer", (600, 80, 1)))
        self.scenario(mode="error", message="You've hit your usage limit.")
        self.assertEqual(used_in_vain(self, codex.Codex()), ("ai_quota_exceeded", None), "nothing was answered")

    def test_too_long_an_answer(self):
        self.scenario(mode="sleep")
        with mock.patch("listlark.ai.codex.MAX_SECONDS", 0.5), self.assertRaises(AIError) as raised:
            codex.Codex().ask(question())
        self.assertEqual(raised.exception.as_dict(), {"code": "ai_timeout", "params": {"engine": "codex"}})
        self.assertEqual(list((paths.data_dir() / "work" / "codex").glob("codex-*")), [], "its files are removed")

    def test_without_codex(self):
        with mock.patch("listlark.ai.codex.KNOWN_PLACES", new=()), mock.patch("shutil.which", return_value=None):
            self.assertFalse(codex.Codex.installed())
            for action in (codex.Codex().check, lambda: codex.Codex().ask(question()), codex.Codex().test):
                with self.assertRaises(AIError) as raised:
                    action()
                self.assertEqual((raised.exception.code, raised.exception.reason), ("ai_cli_missing", "missing"))

    def test_the_connection_test_asks_whether_there_is_a_session(self):
        self.scenario(mode="answer", login_status=0)
        self.assertEqual(codex.Codex().test(), {"model": "", "models": []})
        self.assertEqual(self.record()["args"], ["login", "status"])
        self.scenario(mode="answer", login_status=1)
        with self.assertRaises(AIError) as raised:
            codex.Codex().test()
        self.assertEqual(raised.exception.code, "ai_not_signed_in")

    def test_leftovers_are_swept(self):
        folder = paths.work_dir("codex")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        left = folder / f"codex-{gone.pid}-x.answer.json"
        left.write_text("{}", "utf-8")
        (folder / f"codex-{os.getpid()}-y.schema.json").write_text("{}", "utf-8")
        (folder / "notes.txt").write_text("kept", "utf-8")
        if os.name == "nt":         # there is no safe way to ask there whether a process is gone: only its age counts
            codex.sweep()
            self.assertTrue(left.exists())
            long_ago = time.time() - 2 * codex.MAX_SECONDS - 5
            os.utime(left, (long_ago, long_ago))
        codex.sweep()
        self.assertEqual([p.name for p in folder.iterdir()], ["notes.txt"])

    def test_what_it_can_do(self):
        self.assertEqual(codex.Codex().capabilities().as_dict(),
                         {"web_search": True, "reads_pdf": False, "billing": "subscription"})


# ---------- the Anthropic API ----------

def fake_sdk():
    """A stand-in for the `anthropic` package: the same error classes, a client that notes every call and answers
    what the test queued in `sdk.answers`."""
    sdk = types.ModuleType("anthropic")
    sdk.answers, sdk.calls, sdk.clients = [], [], []

    class AnthropicError(Exception):
        pass

    class APIError(AnthropicError):
        pass

    class APIStatusError(APIError):
        def __init__(self, status_code=500, error_code=None, message=""):
            super().__init__(f"Error code: {status_code} {message}")
            self.status_code, self.error_code = status_code, error_code

    class APIConnectionError(APIError):
        pass

    names = {"APIError": APIError, "APIStatusError": APIStatusError, "APIConnectionError": APIConnectionError,
             "AnthropicError": AnthropicError}
    for name, status in (("BadRequestError", 400), ("AuthenticationError", 401), ("PermissionDeniedError", 403),
                         ("NotFoundError", 404), ("RateLimitError", 429)):
        names[name] = type(name, (APIStatusError,), {"__init__": lambda self, error_code=None, message="", s=status:
                                                     APIStatusError.__init__(self, s, error_code, message)})
    names["APITimeoutError"] = type("APITimeoutError", (APIConnectionError,), {})
    for name, cls in names.items():
        setattr(sdk, name, cls)

    def answer(kind, kwargs):
        sdk.calls.append((kind, kwargs))
        found = sdk.answers.pop(0)
        if isinstance(found, BaseException):
            raise found
        return found

    class Client:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            sdk.clients.append(kwargs)
            self.messages = types.SimpleNamespace(create=lambda **kw: answer("messages", kw))
            self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **kw: answer("beta", kw)))
            self.models = types.SimpleNamespace(retrieve=lambda model: answer("models", {"model": model}))

    sdk.Anthropic = Client
    return sdk


def block(kind, **fields):
    return types.SimpleNamespace(type=kind, **fields)


def response(*content, stop="end_turn", model="claude-opus-5-5", **usage):
    used = {"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
            "server_tool_use": None, **usage}
    return types.SimpleNamespace(content=list(content), stop_reason=stop, model=model,
                                 usage=types.SimpleNamespace(**used))


ANSWER_TEXT = block("text", text='{"color": "green", "count": 3}', citations=None)


class AnthropicTest(DataDirCase):
    def setUp(self):
        super().setUp()
        self.sdk = fake_sdk()

    def engine(self, model=None, key=KEY):
        return anthropic_api.Anthropic(model, api_key=key, sdk=self.sdk)

    def test_a_question_as_the_documentation_says(self):
        self.sdk.answers.append(response(block("thinking", thinking=""), ANSWER_TEXT))
        answer = self.engine().ask(question(cache=True))
        self.assertEqual(answer.data, {"color": "green", "count": 3})
        (kind, sent), = self.sdk.calls
        self.assertEqual(kind, "beta", "through the beta messages, for the server-side fallback")
        self.assertEqual((sent["betas"], sent["fallbacks"]), (["server-side-fallback-2026-07-01"], "default"))
        self.assertEqual(sent["model"], "claude-opus-5-5")
        self.assertNotIn("thinking", sent)
        self.assertEqual(sent["output_config"]["effort"], "medium")
        self.assertEqual(sent["output_config"]["format"]["type"], "json_schema")
        self.assertEqual(sent["output_config"]["format"]["schema"]["properties"]["count"], {"type": "integer"})
        self.assertEqual(sent["system"], [{"type": "text", "text": "You count invented apples.",
                                           "cache_control": {"type": "ephemeral"}}])
        self.assertEqual(sent["messages"], [{"role": "user", "content": [{"type": "text",
                                                                          "text": "Three green apples."}]}])
        self.assertNotIn("tools", sent)
        self.assertEqual(self.sdk.clients, [{"api_key": KEY, "timeout": 300, "max_retries": 2}])

    def test_the_model_without_a_fallback_is_asked_plainly(self):
        self.sdk.answers.append(response(ANSWER_TEXT, model="claude-haiku-5-5"))
        self.engine("claude-haiku-5-5").ask(question())
        (kind, sent), = self.sdk.calls
        self.assertEqual(kind, "messages")
        self.assertNotIn("fallbacks", sent)
        self.assertNotIn("betas", sent)

    def test_without_a_saved_key_the_package_finds_its_own(self):
        self.sdk.answers.append(response(ANSWER_TEXT))
        e = anthropic_api.Anthropic(sdk=self.sdk)
        e.ask(question())
        self.assertEqual(self.sdk.clients, [{"timeout": 300, "max_retries": 2}])
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": KEY}):
            self.assertEqual(e.key_source, "environment")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(e.key_source)
        self.assertEqual(self.engine().key_source, "saved")

    def test_searching_the_web_with_its_sources(self):
        self.sdk.answers.append(response(
            block("server_tool_use", name="web_search", input={"query": "x"}),
            block("web_search_tool_result", content=[
                block("web_search_result", url="https://reviews.example.com/acme", title="Acme reviews"),
                block("web_search_result", url="https://news.example.org/acme", title="Acme news"),
                block("web_search_result", url="javascript:alert(1)", title="Odd")]),
            block("text", text='{"color": "green", "count": 3}', citations=[
                block("web_search_result_location", url="https://news.example.org/acme", title="Acme news")]),
            server_tool_use=types.SimpleNamespace(web_search_requests=1)))
        answer = self.engine().ask(question(search=True))
        sent = self.sdk.calls[0][1]
        self.assertEqual(sent["tools"], [{"type": "web_search_20260318", "name": "web_search", "max_uses": 5}])
        self.assertEqual(answer.sources, [{"title": "Acme news", "url": "https://news.example.org/acme"},
                                          {"title": "Acme reviews", "url": "https://reviews.example.com/acme"}])
        self.assertEqual(answer.usage.searches, 1)

    def test_a_search_that_fails_comes_back_inside_the_answer(self):
        self.sdk.answers.append(response(
            block("web_search_tool_result", content=block("web_search_tool_result_error",
                                                          error_code="too_many_requests")), ANSWER_TEXT))
        with self.assertRaises(AIError) as raised:
            self.engine().ask(question(search=True))
        self.assertEqual(raised.exception.as_dict(), {"code": "ai_search_failed",
                                                      "params": {"engine": "anthropic", "detail": "too_many_requests"}})
        # A question that only searches when it needs to takes the answer, which says that nothing was searched
        self.sdk.answers.append(response(ANSWER_TEXT))
        answer = self.engine().ask(question(search=True, must_search=False))
        self.assertEqual((answer.data["count"], answer.searched), (3, False))

    def test_a_paused_turn_is_resumed(self):
        paused = response(block("server_tool_use", name="web_search", input={}), stop="pause_turn")
        self.sdk.answers += [paused, response(block("web_search_tool_result", content=[]), ANSWER_TEXT,
                                              server_tool_use=types.SimpleNamespace(web_search_requests=2))]
        answer = self.engine().ask(question(search=True))
        self.assertEqual(answer.data["count"], 3)
        self.assertEqual(len(self.sdk.calls), 2)
        second = self.sdk.calls[1][1]["messages"]
        self.assertEqual([m["role"] for m in second], ["user", "assistant"])
        self.assertEqual(answer.usage.requests, 2)
        self.assertEqual(answer.usage.input_tokens, 200)

    def test_the_stop_reason_is_always_looked_at(self):
        for stop, code in (("refusal", "ai_refusal"), ("max_tokens", "ai_answer_cut")):
            self.sdk.answers.append(response(ANSWER_TEXT, stop=stop))
            with self.assertRaises(AIError) as raised:
                self.engine().ask(question())
            self.assertEqual(raised.exception.as_dict(), {"code": code, "params": {"engine": "anthropic"}})

    def test_an_answer_that_is_not_taken_counts_all_the_same(self):
        prose = block("text", text="Three, all of them green.", citations=None)
        for answer, code in ((response(ANSWER_TEXT, stop="refusal"), "ai_refusal"),
                             (response(ANSWER_TEXT, stop="max_tokens"), "ai_answer_cut"),
                             (response(prose), "ai_bad_answer")):
            self.sdk.answers.append(answer)
            self.assertEqual(used_in_vain(self, self.engine()), (code, (100, 40, 1)))
        self.sdk.answers.append(response(ANSWER_TEXT))
        self.assertEqual(used_in_vain(self, self.engine(), search=True), ("ai_search_failed", (100, 40, 1)))
        # A paused turn that cannot be resumed: the part that did come counts
        self.sdk.answers += [response(stop="pause_turn"), self.sdk.RateLimitError()]
        self.assertEqual(used_in_vain(self, self.engine()), ("ai_rate_limited", (100, 40, 1)))
        self.sdk.answers.append(self.sdk.RateLimitError())
        self.assertEqual(used_in_vain(self, self.engine()), ("ai_rate_limited", None), "nothing was answered")

    def test_errors_of_the_package_become_codes_the_most_specific_first(self):
        sdk = self.sdk
        cases = ((sdk.AuthenticationError(), "ai_key_invalid", "login", {}),
                 (sdk.PermissionDeniedError(), "ai_permission_denied", "login", {}),
                 (sdk.NotFoundError(), "ai_model_not_found", "missing", {"model": "claude-opus-5-5"}),
                 (sdk.RateLimitError(), "ai_rate_limited", "limit", {}),
                 (sdk.RateLimitError("enforced_spend_limit_reached"), "ai_quota_exceeded", "limit", {}),
                 (sdk.APIStatusError(402), "ai_quota_exceeded", "limit", {}),
                 (sdk.BadRequestError(message="Your credit balance is too low."), "ai_quota_exceeded", "limit", {}),
                 (sdk.BadRequestError(), "ai_http_error", "other", {"status": 400}),
                 (sdk.APIStatusError(529), "ai_http_error", "other", {"status": 529}),
                 (sdk.APITimeoutError(), "ai_timeout", "other", {}),
                 (sdk.APIConnectionError(), "ai_unreachable", "connection", {"host": "api.anthropic.com"}))
        for failure, code, reason, params in cases:
            sdk.answers.append(failure)
            with self.assertRaises(AIError) as raised:
                self.engine().ask(question())
            self.assertEqual((raised.exception.code, raised.exception.reason, raised.exception.params),
                             (code, reason, {"engine": "anthropic", **params}), type(failure).__name__)

    def test_without_the_package(self):
        with mock.patch.dict(sys.modules, {"anthropic": None}):
            for action in (lambda: anthropic_api.Anthropic().check(), lambda: anthropic_api.Anthropic().ask(question()),
                           lambda: anthropic_api.Anthropic().test()):
                with self.assertRaises(AIError) as raised:
                    action()
                self.assertEqual(raised.exception.as_dict(), {"code": "ai_missing_package", "params": {
                    "engine": "anthropic", "package": "anthropic", "command": packages.install_command("anthropic")}})
                self.assertEqual(raised.exception.reason, "missing")

    def test_a_client_that_cannot_be_made_has_no_key(self):
        def refuse(**kwargs):
            raise self.sdk.AnthropicError("no credentials")
        self.sdk.Anthropic = refuse
        with self.assertRaises(AIError) as raised:
            anthropic_api.Anthropic(sdk=self.sdk).ask(question())
        self.assertEqual((raised.exception.code, raised.exception.reason), ("ai_no_key", "login"))

    def test_a_pdf_is_handed_over_as_a_document(self):
        self.sdk.answers.append(response(ANSWER_TEXT))
        self.engine().ask(question(document={"data": b"%PDF-1.4 invented", "media_type": "application/pdf",
                                             "filename": "cv.pdf"}))
        content = self.sdk.calls[0][1]["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "document")
        self.assertEqual(content[0]["source"]["media_type"], "application/pdf")
        self.assertEqual(content[1], {"type": "text", "text": "Three green apples."})
        self.assertTrue(self.engine().capabilities().reads_pdf)

    def test_the_connection_test_looks_the_model_up_for_free(self):
        self.sdk.answers.append(types.SimpleNamespace(id="claude-sonnet-5-5"))
        self.assertEqual(self.engine("claude-sonnet-5-5").test()["model"], "claude-sonnet-5-5")
        self.assertEqual(self.sdk.calls, [("models", {"model": "claude-sonnet-5-5"})])

    def test_what_it_can_do(self):
        e = self.engine()
        self.assertEqual(e.capabilities().as_dict(), {"web_search": True, "reads_pdf": True, "billing": "pay_per_use"})
        with mock.patch("importlib.util.find_spec", return_value=None):
            self.assertFalse(anthropic_api.Anthropic.installed())
        with mock.patch("importlib.util.find_spec", return_value=object()):
            self.assertTrue(anthropic_api.Anthropic.installed())
        self.assertEqual(anthropic_api.Anthropic.MODELS, ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"))


# ---------- OpenAI-compatible services ----------

class FakeService(BaseHTTPRequestHandler):
    """An OpenAI-compatible service on this computer: it answers what the test queued and notes what it was asked."""
    answers, seen = [], []

    def log_message(self, *args):
        pass

    def _reply(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        type(self).seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                "body": body})
        status, payload = type(self).answers.pop(0)
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if status in (301, 302, 307):
            self.send_header("Location", payload)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _reply


def chat(content, finish="stop", **more):
    return {"id": "x", "model": "invented-model", "choices": [{"index": 0, "finish_reason": finish,
                                                              "message": {"role": "assistant", "content": content,
                                                                          **more}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 20}}}


class OpenAICompatibleTest(DataDirCase):
    def setUp(self):
        super().setUp()
        FakeService.answers, FakeService.seen = [], []
        self.server = HTTPServer(("127.0.0.1", 0), FakeService)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self._stop, thread)
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1"
        openai_compat._modes.clear()
        self.addCleanup(openai_compat._modes.clear)

    def _stop(self, thread):
        self.server.shutdown()
        self.server.server_close()
        thread.join(5)

    def engine(self, model="invented-model", key=None, base=None):
        return openai_compat.OpenAICompatible(model, base_url=base or self.base, api_key=key)

    def test_a_question_with_a_json_schema(self):
        FakeService.answers.append((200, chat('{"color": "green", "count": "3"}')))
        answer = self.engine(key=KEY).ask(question())
        self.assertEqual(answer.data, {"color": "green", "count": 3})
        self.assertEqual(answer.usage.as_dict(), {"input_tokens": 100, "output_tokens": 30, "cache_read_tokens": 20,
                                                  "cache_write_tokens": 0, "searches": 0, "requests": 1})
        (seen,) = FakeService.seen
        self.assertEqual((seen["method"], seen["path"]), ("POST", "/v1/chat/completions"))
        self.assertEqual(seen["headers"]["Authorization"], f"Bearer {KEY}")
        body = seen["body"]
        self.assertEqual(body["model"], "invented-model")
        self.assertEqual(body["messages"], [{"role": "system", "content": "You count invented apples."},
                                            {"role": "user", "content": "Three green apples."}])
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertEqual(body["response_format"]["json_schema"]["strict"], True)
        self.assertEqual(body["response_format"]["json_schema"]["schema"]["properties"]["count"], {"type": "integer"})

    def test_services_that_do_not_take_a_schema_get_json_mode_and_then_plain_text(self):
        FakeService.answers += [(400, {"error": {"message": "response_format json_schema is not supported"}}),
                                (400, {"error": {"message": "nor json_object"}}),
                                (200, chat('Sure:\n```json\n{"color": "red", "count": 1}\n```'))]
        self.assertEqual(self.engine().ask(question()).data, {"color": "red", "count": 1})
        formats = [seen["body"].get("response_format", {}).get("type") for seen in FakeService.seen]
        self.assertEqual(formats, ["json_schema", "json_object", None])
        self.assertIn("It must follow this JSON schema", FakeService.seen[2]["body"]["messages"][0]["content"])
        self.assertNotIn("Authorization", FakeService.seen[0]["headers"], "no key, no header")
        # The way that worked is remembered for this address and model
        FakeService.answers.append((200, chat('{"color": "red", "count": 2}')))
        self.engine().ask(question())
        self.assertNotIn("response_format", FakeService.seen[-1]["body"])

    def test_what_goes_wrong(self):
        cases = (((401, {}), KEY, "ai_key_invalid", "login", {}), ((401, {}), None, "ai_no_key", "login", {}),
                 ((403, {}), KEY, "ai_permission_denied", "login", {}),
                 ((404, {}), KEY, "ai_model_not_found", "missing", {"model": "invented-model"}),
                 ((429, {"error": {"code": "insufficient_quota"}}), KEY, "ai_quota_exceeded", "limit", {}),
                 ((429, {"error": {"type": "rate_limit"}}), KEY, "ai_rate_limited", "limit", {}),
                 ((402, {"error": {"code": 402, "message": "No credits"}}), KEY, "ai_quota_exceeded", "limit", {}),
                 ((400, {"error": {"message": "Your credit balance is too low."}}), KEY, "ai_quota_exceeded", "limit",
                  {}),
                 ((500, {}), KEY, "ai_http_error", "other", {"status": 500}),
                 ((200, chat("", finish="length")), KEY, "ai_answer_cut", "other", {}),
                 ((200, chat(None, refusal="I cannot help")), KEY, "ai_refusal", "other", {}),
                 ((200, chat("no json here")), KEY, "ai_bad_answer", "other", {}),
                 ((200, {"choices": []}), KEY, "ai_bad_answer", "other", {}))
        for answer, key, code, reason, params in cases:
            FakeService.answers.append(answer)
            with self.assertRaises(AIError) as raised:
                self.engine(key=key).ask(question())
            self.assertEqual((raised.exception.code, raised.exception.reason, raised.exception.params),
                             (code, reason, {"engine": "openai_compatible", **params}), answer)

    def test_an_answer_that_is_not_taken_counts_all_the_same(self):
        for answer, code in ((chat("", finish="length"), "ai_answer_cut"),
                             (chat(None, refusal="I cannot help"), "ai_refusal"),
                             (chat("Three, all of them green."), "ai_bad_answer")):
            FakeService.answers.append((200, answer))
            self.assertEqual(used_in_vain(self, self.engine()), (code, (100, 30, 1)))
        FakeService.answers.append((500, {}))
        self.assertEqual(used_in_vain(self, self.engine()), ("ai_http_error", None), "nothing was answered")

    def test_an_answer_in_parts(self):
        FakeService.answers.append((200, chat([{"type": "text", "text": '{"color": "blue",'},
                                               {"type": "text", "text": ' "count": 4}'}])))
        self.assertEqual(self.engine().ask(question()).data, {"color": "blue", "count": 4})

    def test_the_connection_test_lists_the_models(self):
        FakeService.answers.append((200, {"data": [{"id": "invented-model"}, {"id": "another"}, {"x": 1}]}))
        self.assertEqual(self.engine().test(), {"model": "invented-model", "models": ["another", "invented-model"]})
        self.assertEqual((FakeService.seen[0]["method"], FakeService.seen[0]["path"]), ("GET", "/v1/models"))
        FakeService.answers.append((200, {"data": [{"id": "another"}]}))
        with self.assertRaises(AIError) as raised:
            self.engine().test()
        self.assertEqual(raised.exception.code, "ai_model_not_found")

    def test_a_service_that_is_not_running(self):
        self.server.shutdown()
        self.server.server_close()
        with self.assertRaises(AIError) as raised:
            self.engine().ask(question())
        self.assertEqual((raised.exception.code, raised.exception.reason, raised.exception.params["host"]),
                         ("ai_unreachable", "connection", "127.0.0.1"))

    def test_this_computer_is_local_and_free(self):
        for base in ("http://127.0.0.1:11434/v1", "http://localhost:1234/v1/", "http://[::1]:8080/v1"):
            url, _, local = openai_compat.parse_base_url(base)
            self.assertTrue(local, base)
            self.assertFalse(url.endswith("/"))
            self.assertEqual(openai_compat.parse_base_url(base.replace("localhost", "LocalHost").replace("http", "HTTP"))[0],
                             url)
            self.assertEqual(self.engine(base=base).capabilities().billing, "local")
            self.assertFalse(self.engine(base=base).needs_key)
        self.assertEqual(self.engine(base="https://api.openai.com/v1").capabilities().as_dict(),
                         {"web_search": False, "reads_pdf": True, "billing": "pay_per_use"})
        self.assertFalse(self.engine(base="https://openrouter.ai/api/v1").capabilities().reads_pdf)

    def test_addresses_that_cannot_be_used(self):
        for base, code in (("", "ai_base_url_missing"), (None, "ai_base_url_missing"),
                           ("ftp://example.com/v1", "ai_base_url_invalid"),
                           ("http://user:pw@example.com/v1", "ai_base_url_invalid"),
                           ("https://example.com/v1?x=1", "ai_base_url_invalid"), ("not an address", "ai_base_url_invalid"),
                           ("http://192.168.1.20:11434/v1", "ai_base_url_not_allowed"),
                           ("http://10.0.0.5/v1", "ai_base_url_not_allowed"),
                           ("http://169.254.169.254/v1", "ai_base_url_not_allowed")):
            with self.assertRaises(AIError) as raised:
                openai_compat.parse_base_url(base)
            self.assertEqual(raised.exception.code, code, base)

    def test_a_name_that_leads_to_the_local_network_is_refused_when_connecting(self):
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.20", 443))]):
            with self.assertRaises(AIError) as raised:
                self.engine(base="https://models.example.com/v1").ask(question())
        self.assertEqual(raised.exception.as_dict(), {"code": "ai_base_url_not_allowed",
                                                      "params": {"host": "models.example.com"}})

    def test_the_local_connection_reaches_this_computer_only(self):
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 80))]):
            with self.assertRaises(AIError) as raised:
                self.engine(base="http://localhost:9/v1").ask(question())
        self.assertEqual(raised.exception.code, "ai_base_url_not_allowed")

    def test_the_local_connection_follows_no_redirect(self):
        FakeService.answers.append((302, "https://elsewhere.example.com/v1/chat/completions"))
        with self.assertRaises(AIError) as raised:
            self.engine().ask(question())
        self.assertEqual(raised.exception.as_dict()["code"], "ai_http_error")
        self.assertEqual(len(FakeService.seen), 1)

    def test_a_service_on_the_internet_goes_through_the_public_reader(self):
        class Answer:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, limit):
                return json.dumps(chat('{"color": "green", "count": 3}')).encode("utf-8")

        with mock.patch("listlark.http.check_public_url") as checked, \
                mock.patch("listlark.http.urlopen", return_value=Answer()) as opened:
            self.engine(base="https://api.example.com/v1", key=KEY).ask(question())
        checked.assert_called_once_with("https://api.example.com/v1/chat/completions")
        request = opened.call_args[0][0]
        self.assertEqual(request.full_url, "https://api.example.com/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), f"Bearer {KEY}")

    def test_a_pdf_only_for_openai_itself(self):
        document = {"data": b"%PDF-1.4 invented", "media_type": "application/pdf", "filename": "cv.pdf"}
        messages = self.engine(base="https://api.openai.com/v1")._messages(question(document=document), "json_schema")
        part = messages[1]["content"][0]
        self.assertEqual(part["type"], "file")
        self.assertTrue(part["file"]["file_data"].startswith("data:application/pdf;base64,"))
        with self.assertRaises(AIError):
            self.engine()._messages(question(document=document), "json_schema")

    def test_the_services_that_always_want_a_key_are_not_asked_without_one(self):
        for name in ("openai", "gemini", "openrouter"):
            self.engine(base=openai_compat.PRESETS[name], key=KEY).check()
            with self.assertRaises(AIError) as raised:
                self.engine(base=openai_compat.PRESETS[name]).check()
            self.assertEqual((raised.exception.code, raised.exception.reason), ("ai_no_key", "login"), name)
        for base in (openai_compat.PRESETS["ollama"], "https://models.example.com/v1"):
            self.engine(base=base).check()          # it may well need none

    def test_a_model_must_be_chosen(self):
        with self.assertRaises(AIError) as raised:
            self.engine(model="").check()
        self.assertEqual(raised.exception.as_dict(), {"code": "ai_model_not_found",
                                                      "params": {"engine": "openai_compatible", "model": ""}})


REAL_MODEL = os.environ.get("LISTLARK_TEST_OLLAMA")


@unittest.skipUnless(REAL_MODEL, "LISTLARK_TEST_OLLAMA does not name a model of the Ollama of this computer")
class RealLocalModelTest(DataDirCase):
    """Only when it is asked for: the adapter against a real model server (Ollama) that runs on this computer."""

    def test_a_real_connection_test_and_a_real_answer(self):
        e = openai_compat.OpenAICompatible(REAL_MODEL, base_url="http://127.0.0.1:11434/v1")
        self.assertIn(REAL_MODEL, e.test()["models"])
        answer = e.ask(question(message="There are three green apples. What colour are they, and how many?"))
        schema.validate(answer.data, SIMPLE)
        self.assertTrue(answer.usage.reported)


# ---------- the settings of the engine ----------

class SettingsTest(DataDirCase):
    def test_nothing_is_chosen_at_first(self):
        self.assertIsNone(ai_settings.chosen())
        with self.assertRaises(AIError) as raised:
            ai_settings.current()
        self.assertEqual((raised.exception.code, raised.exception.reason), ("ai_engine_not_chosen", "missing"))
        described = ai_settings.describe()
        self.assertEqual((described["engine"], described["ready"], described["problem"]["code"]),
                         (None, False, "ai_engine_not_chosen"))
        self.assertEqual([e["kind"] for e in described["engines"]],
                         ["claude_code", "codex", "anthropic", "openai_compatible"])
        self.assertEqual(described["limits"], {"max_cost_per_batch": 2.0, "max_items_per_batch": 100,
                                               "currency": "USD"})

    def test_choosing_an_engine_and_its_model(self):
        ai_settings.update({"engine": "anthropic", "model": "claude-sonnet-5-5"})
        self.assertEqual(config.get("ai"), {**config.DEFAULTS["ai"], "engine": "anthropic",
                                            "models": {"anthropic": "claude-sonnet-5-5"}})
        e = ai_settings.current()
        self.assertEqual((e.kind, e.model), ("anthropic", "claude-sonnet-5-5"))
        ai_settings.update({"model": None})
        self.assertEqual(ai_settings.current().model, "claude-opus-5-5")
        for body, field in (({"engine": "skynet"}, "engine"), ({"model": "claude-invented-9"}, "model"),
                            ({"model": "-rf"}, "model"), ({"max_cost_per_batch": -1}, "max_cost_per_batch"),
                            ({"max_cost_per_batch": True}, "max_cost_per_batch"),
                            ({"max_items_per_batch": 2.5}, "max_items_per_batch"), ({"language": "fr"}, "language"),
                            ({"prices": {"input": 1}}, "prices.output"), ({"api_key": "short"}, "api_key"),
                            ({"api_key": "has a space in it"}, "api_key")):
            with self.assertRaises(ListlarkError) as raised:
                ai_settings.update(body)
            self.assertEqual(raised.exception.as_dict(), {"code": "invalid_value", "params": {"field": field}}, body)
        ai_settings.update({"engine": "codex"})
        with self.assertRaises(ListlarkError):
            ai_settings.update({"api_key": KEY})                # a subscription has no key

    def test_a_key_is_only_ever_written(self):
        ai_settings.update({"engine": "anthropic", "api_key": KEY})
        self.assertEqual(config.secret("ai_keys"), {"anthropic": KEY})
        self.assertNotIn(KEY, paths.config_file().read_text("utf-8"))
        described = ai_settings.describe()
        self.assertNotIn(KEY, json.dumps(described))
        self.assertEqual((described["has_key"], described["key_source"]), (True, "saved"))
        self.assertEqual(ai_settings.current()._key, KEY)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(paths.secrets_file().stat().st_mode), 0o600)
        ai_settings.update({"api_key": ""})
        self.assertIsNone(config.secret("ai_keys"))

    def test_an_openai_compatible_key_belongs_to_its_address(self):
        ai_settings.update({"engine": "openai_compatible", "base_url": "https://api.openai.com/v1/",
                            "model": "gpt-invented", "api_key": KEY})
        self.assertEqual(config.get("ai.base_url"), "https://api.openai.com/v1")
        self.assertEqual(config.secret("ai_keys"), {"openai_compatible": {"https://api.openai.com/v1": KEY}})
        ai_settings.update({"base_url": "https://openrouter.ai/api/v1", "api_key": OTHER_KEY})
        self.assertEqual(ai_settings.current()._key, OTHER_KEY)
        ai_settings.update({"base_url": "http://127.0.0.1:11434/v1"})
        self.assertIsNone(ai_settings.current()._key, "another address gets no key")
        self.assertEqual(ai_settings.api_key("openai_compatible", "https://api.openai.com/v1"), KEY)
        with self.assertRaises(AIError) as raised:
            ai_settings.update({"base_url": "http://192.168.1.4/v1"})
        self.assertEqual(raised.exception.code, "ai_base_url_not_allowed")

    def test_a_service_that_lacks_its_key_is_not_ready(self):
        ai_settings.update({"engine": "openai_compatible", "base_url": "https://api.openai.com/v1",
                            "model": "gpt-invented"})
        described = ai_settings.describe()
        self.assertEqual((described["ready"], described["problem"]),
                         (False, {"code": "ai_no_key", "params": {"engine": "openai_compatible"}}))
        ai_settings.update({"api_key": KEY})
        self.assertTrue(ai_settings.describe()["ready"])

    def test_prices_only_for_pay_per_use(self):
        self.assertIsNone(ai_settings.prices_of(claude_code.ClaudeCode()))
        self.assertEqual(ai_settings.prices_of(anthropic_api.Anthropic("claude-haiku-5-5")),
                         {"input": 0.10, "output": 0.50, "search": 0.01})
        remote = openai_compat.OpenAICompatible("m", base_url="https://api.example.com/v1")
        self.assertIsNone(ai_settings.prices_of(remote), "not known until the user gives them")
        ai_settings.update({"prices": {"input": 1.5, "output": 6}})
        self.assertEqual(ai_settings.prices_of(remote), {"input": 1.5, "output": 6.0, "search": 0.0})
        local = openai_compat.OpenAICompatible("m", base_url="http://127.0.0.1:11434/v1")
        self.assertIsNone(ai_settings.prices_of(local))

    def test_the_prices_typed_go_with_their_model_and_their_service(self):
        router, typed = "https://openrouter.ai/api/v1", {"input": 0.05, "output": 0.2}
        ai_settings.update({"engine": "openai_compatible", "base_url": router, "prices": typed})
        for same in ({"model": "small-model"}, {"model": "small-model"}, {"base_url": f"{router}/"},
                     {"engine": "anthropic", "model": "claude-haiku-5-5"}, {"engine": "openai_compatible"}):
            ai_settings.update(same)
            self.assertEqual(ai_settings.custom_prices(), typed, same)
        for other in ({"model": "large-model"}, {"model": None}, {"base_url": "https://api.openai.com/v1"},
                      {"base_url": "https://api.openai.com/v1", "model": None}):
            ai_settings.update(other)
            self.assertIsNone(ai_settings.custom_prices(), other)
            ai_settings.update({"base_url": router, "model": "small-model", "prices": typed})       # undone
            self.assertEqual(ai_settings.custom_prices(), typed, other)

    def test_limits_written_by_hand_badly_are_the_defaults(self):
        self.configure(ai={"max_cost_per_batch": "a lot", "max_items_per_batch": -4})
        self.assertEqual(ai_settings.limits(), {"max_cost_per_batch": 2.0, "max_items_per_batch": 100})


class PricesTest(unittest.TestCase):
    def test_the_table_has_its_date_and_the_three_models(self):
        self.assertEqual(prices.table("anthropic"), {"date": prices.DATE, "currency": "USD", "models": {
            "claude-opus-5-5": {"input": 4.0, "output": 20.0}, "claude-sonnet-5-5": {"input": 2.0, "output": 10.0},
            "claude-haiku-5-5": {"input": 0.10, "output": 0.50}}})
        self.assertRegex(prices.DATE, r"^20\d\d-\d\d-\d\d$")
        self.assertIsNone(prices.of("anthropic", "claude-unknown"))
        self.assertEqual(prices.table("codex")["models"], {})

    def test_input_read_from_the_cache_has_its_own_price(self):
        read = {model: prices.cache_read(prices.of("anthropic", model)) for model in prices.PER_MILLION["anthropic"]}
        self.assertEqual({model: round(price, 4) for model, price in read.items()},
                         {"claude-opus-5-5": 0.2, "claude-sonnet-5-5": 0.1, "claude-haiku-5-5": 0.01})


class CostTest(DataDirCase):
    def test_counting_a_question(self):
        q = cost.question("x" * 7000, "y" * 350, 1500, searches=2, extra_input=10)
        self.assertEqual((q["stable"], q["input"], q["output"], q["searches"]), (2000, 110, 1500, 2))

    def test_an_estimate_with_and_without_caching(self):
        stable = "s" * int(3000 * cost.CHARS_PER_TOKEN)
        questions = [cost.question(stable, "o" * 350, 1000) for _ in range(3)]
        price = {"input": 4.0, "output": 20.0, "search": 0.01}
        plain = cost.estimate(questions, price)
        self.assertEqual((plain["input_tokens"], plain["output_tokens"]), (3 * 3100, 3000))
        self.assertAlmostEqual(plain["cost"], (9300 * 4 + 3000 * 20) / 1e6, places=4)
        cached = cost.estimate(questions, price, caches=True)
        expected = (3000 * 4 * 1.25 + 2 * 3000 * 4 * 0.1 + 300 * 4 + 3000 * 20) / 1e6
        self.assertAlmostEqual(cached["cost"], expected, places=4)
        self.assertIsNone(cost.estimate(questions, None)["cost"])
        short = [cost.question("tiny", "o", 10) for _ in range(2)]
        self.assertEqual(cost.estimate(short, price, caches=True)["cost"], cost.estimate(short, price)["cost"],
                         "too short to be cached")

    def test_what_an_answer_cost(self):
        used = engine.Usage(input_tokens=1000, output_tokens=500, cache_read_tokens=2000, cache_write_tokens=100,
                            searches=3, requests=1, reported=True)
        price = {"input": 4.0, "output": 20.0, "search": 0.01}
        self.assertAlmostEqual(cost.cost_of(used, price),
                               (1000 * 4 + 500 * 20 + 100 * 4 * 1.25 + 2000 * 4 * 0.1) / 1e6 + 0.03, places=6)
        self.assertIsNone(cost.cost_of(used, None))
        self.assertIsNone(cost.cost_of(engine.Usage(), price), "nothing reported")

    def test_a_paid_service_that_reports_nothing_is_counted_by_the_length_of_the_texts(self):
        asked = engine.Question(system="s" * 700, message="m" * 350, schema={})
        silent = mock.Mock(kind="openai_compatible", model="invented", ask=lambda q: engine.Answer({"a": "x" * 700}))
        told = []
        for prices in ({"input": 4.0, "output": 20.0}, None):
            cost.ask(silent, asked, prices, lambda usage, spent: told.append((usage.input_tokens, spent)))
        self.assertEqual(told, [(300, round((300 * 4 + cost.tokens("x" * 709) * 20) / 1e6, 6)), (0, None)])

    def test_what_was_used_is_added_up_by_month(self):
        freeze_time(self, at(2026, 12, 20))
        used = engine.Usage(input_tokens=10, output_tokens=5, requests=1, reported=True)
        with mock.patch.object(jsonstore, "write", side_effect=OSError(28, "No space left on device")), \
                self.assertLogs("listlark.ai.cost", "WARNING"):
            cost.record("anthropic", "claude-opus-5-5", used, 0.25)          # the answer is not lost for its count
        cost.record("anthropic", "claude-opus-5-5", used, 0.25)
        cost.record("anthropic", "claude-opus-5-5", used, 0.5)
        cost.record("claude_code", "opus", used, None)
        self.assertEqual(cost.summary(), {"currency": "USD", "months": {"2026-12": {
            "anthropic:claude-opus-5-5": {"input_tokens": 20, "output_tokens": 10, "cache_read_tokens": 0,
                                          "cache_write_tokens": 0, "searches": 0, "requests": 2, "cost": 0.75},
            "claude_code:opus": {"input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 0,
                                 "cache_write_tokens": 0, "searches": 0, "requests": 1}}}})
        jsonstore.write(paths.state_file(paths.AI_USAGE), {"months": {"2026-11": "odd", "2026-12": {"x": 5}}})
        self.assertEqual(cost.summary(), {"currency": "USD", "months": {"2026-12": {}}})


class LanguageTest(DataDirCase):
    def test_where_the_language_comes_from(self):
        self.assertEqual(language.current(), "en")
        self.configure(ai={"language": "de"})
        self.assertEqual(language.current(), "de")
        store.put(language.PAGE_SETTINGS, json.dumps({"language": "es", "theme": "dark"}))
        self.assertEqual(language.current(), "es", "the page's own choice")
        self.assertEqual(language.current("de-AT"), "de", "what the request says first")
        store.put(language.PAGE_SETTINGS, json.dumps({"language": ""}))
        self.assertEqual(language.current(), "de", "the browser's: the last one a request sent")
        store.put(language.PAGE_SETTINGS, "not json")
        self.assertEqual(language.current(), "de")

    def test_a_language_a_request_sends_is_kept_once(self):
        language.current("es")
        self.assertEqual(config.get("ai.language"), "es")
        before = paths.config_file().stat().st_mtime_ns
        time.sleep(0.01)
        language.current("es")
        self.assertEqual(paths.config_file().stat().st_mtime_ns, before, "not written again for nothing")
        self.assertEqual(language.current("xx"), "es")
        self.assertEqual((language.name("de"), language.name(None)), ("German", "English"))


class TemporaryFilesAreNotLeftTest(unittest.TestCase):
    def test_the_private_files_of_a_program(self):
        from listlark.ai import cli
        folder = tempfile.mkdtemp()
        try:
            name = cli.private_file(folder, "codex", ".json", "{}")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(os.stat(name).st_mode), 0o600)
            self.assertRegex(os.path.basename(name), rf"^codex-{os.getpid()}-")
            cli.remove(name, None, os.path.join(folder, "never-there"))
            self.assertEqual(os.listdir(folder), [])
        finally:
            os.rmdir(folder)
