"""Claude Code as a program (`listlark.ai.claude_cli`): how it is started, what it is handed, what it answers and how
what goes wrong is told. It is never started here: `subprocess.run` is replaced."""

import json
import logging
import os
import stat
import subprocess
import sys
import time
import types
from pathlib import Path
from unittest import mock

from listlark import paths
from listlark.ai import claude_cli, cli
from listlark.errors import AIError

from .support import DataDirCase, symlink


class FakeEngine:
    """Stands in for `subprocess.run`: notes what it was started with and answers what the test scripted."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, command, **how):
        call = {"command": list(command), **how}
        if "--system-prompt-file" in command:
            file = Path(command[command.index("--system-prompt-file") + 1])
            call.update(system_file=file, system=file.read_text("utf-8"), mode=stat.S_IMODE(file.stat().st_mode))
        self.calls.append(call)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        stdout, stderr, status = (*answer, 0)[:3] if isinstance(answer, tuple) else (answer, "", 0)
        return types.SimpleNamespace(stdout=stdout if isinstance(stdout, str) else json.dumps(stdout), stderr=stderr,
                                     returncode=status)


def answered(structured, **more):
    return {"type": "result", "is_error": False, "structured_output": structured, **more}


class Asking(DataDirCase):
    def setUp(self):
        super().setUp()
        logger = logging.getLogger("listlark.ai.claude")
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.CRITICAL)           # failures are provoked on purpose here
        engine = self.data_dir / "bin" / "claude"
        engine.parent.mkdir()
        engine.write_text("", "utf-8")
        self.engine_path = str(engine)
        self.patch("listlark.ai.claude_cli.KNOWN_PLACES", new=(self.data_dir / "nowhere" / "claude", engine))
        self.patch("listlark.ai.claude_cli._asking", new=0)

    def patch(self, target, **how):
        patcher = mock.patch(target, **how)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def engine(self, *answers):
        return self.patch("subprocess.run", new=FakeEngine(*answers))

    def test_without_the_engine_nothing_is_started(self):
        self.patch("listlark.ai.claude_cli.KNOWN_PLACES", new=())
        self.patch("shutil.which", return_value=None)
        engine = self.engine(answered({"a": 1}))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {})
        self.assertEqual((raised.exception.reason, raised.exception.code), ("missing", "ai_engine_missing"))
        self.assertTrue(raised.exception.stops_batch)
        self.assertEqual(engine.calls, [])

    def test_the_engine_is_looked_for_in_the_path_too(self):
        self.patch("listlark.ai.claude_cli.KNOWN_PLACES", new=())
        self.patch("shutil.which", return_value="/somewhere/claude")
        self.assertEqual(claude_cli.binary(), "/somewhere/claude")

    def test_the_program_as_it_is_called_on_windows(self):
        program = self.data_dir / "bin" / "claude.exe"
        Path(self.engine_path).rename(program)
        self.assertEqual(claude_cli.binary(), str(program))

    def test_how_the_engine_is_started(self):
        engine = self.engine(answered({"a": 1}))
        schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-invented", "LANG": "pt_PT.UTF-8"}):
            self.assertEqual(claude_cli.ask("The system prompt", "The message", schema)["structured_output"], {"a": 1})
        (call,) = engine.calls
        command = call["command"]
        self.assertEqual(command[:9], [self.engine_path, "-p", "--model", "opus", "--fallback-model", "sonnet",
                                       "--output-format", "json", "--json-schema"])
        self.assertEqual(json.loads(command[9]), schema)
        self.assertEqual(command[10], "--system-prompt-file")
        self.assertEqual(command[12:], ["--tools", "", "--strict-mcp-config", "--safe-mode", "--disable-slash-commands",
                                        "--permission-mode", "dontAsk", "--no-session-persistence"])
        self.assertEqual((call["input"], call["capture_output"], call["timeout"]), ("The message", True, 300))
        # The engine speaks UTF-8, whatever the locale of this computer says
        self.assertEqual((call["encoding"], call["errors"]), ("utf-8", "replace"))
        self.assertNotIn("text", call)
        # It runs in an empty folder of the data folder, with nothing of the user's environment but the basics
        self.assertEqual(call["cwd"], paths.data_dir() / "work" / "claude")
        self.assertLessEqual(set(call["env"]),
                             {"HOME", "USER", "LOGNAME", "PATH", "LANG", "TMPDIR", *cli.WINDOWS_BASICS})
        self.assertEqual(call["env"]["LANG"], "pt_PT.UTF-8")
        # Its own folder first: an engine installed as a script finds its interpreter there and nowhere else
        own = str(Path(self.engine_path).parent)
        folders = dict.fromkeys([own, os.path.realpath(own)])       # once, unless the folder is behind a link
        self.assertEqual(call["env"]["PATH"], os.pathsep.join([*folders, cli.SYSTEM_PATH]))

    def test_an_engine_behind_a_link_also_gets_the_folder_it_really_lives_in(self):
        real = self.data_dir / "versions" / "1.2.3" / "claude"
        real.parent.mkdir(parents=True)
        real.write_text("", "utf-8")
        link = self.data_dir / "links" / "claude"
        link.parent.mkdir()
        symlink(self, real, link)
        self.patch("listlark.ai.claude_cli.KNOWN_PLACES", new=(link,))
        engine = self.engine(answered({"a": 1}))
        claude_cli.ask("system", "message", {})
        self.assertEqual(engine.calls[0]["env"]["PATH"],
                         os.pathsep.join([str(link.parent), str(real.parent.resolve()), cli.SYSTEM_PATH]))

    def test_what_windows_tells_every_program_is_passed_on(self):
        engine = self.engine(answered({"a": 1}))
        with mock.patch.dict(os.environ, {"SystemRoot": r"C:\Windows", "APPDATA": r"C:\Users\sam\AppData\Roaming",
                                          "SOMETHING_ELSE": "of the user"}):
            claude_cli.ask("system", "message", {})
        env = engine.calls[0]["env"]
        self.assertEqual((env["SystemRoot"], env["APPDATA"]), (r"C:\Windows", r"C:\Users\sam\AppData\Roaming"))
        self.assertNotIn("SOMETHING_ELSE", env)

    def test_the_language_the_engine_is_started_with_can_be_a_setting(self):
        engine = self.engine(answered({"a": 1}))
        with mock.patch.dict(os.environ, {"LANG": "pt_PT.UTF-8"}):
            self.configure(scoring={"locale": "es_ES.UTF-8"})
            claude_cli.ask("system", "message", {})
            for nothing in (None, "", "  ", 5, ["es_ES.UTF-8"]):        # not set, or not a text: the computer's
                self.configure(scoring={"locale": nothing})
                claude_cli.ask("system", "message", {})
        self.assertEqual([call["env"]["LANG"] for call in engine.calls], ["es_ES.UTF-8"] + ["pt_PT.UTF-8"] * 5)

    def test_an_account_without_a_name_does_not_stop_the_engine(self):
        engine = self.engine(answered({"a": 1}))
        with mock.patch("getpass.getuser", side_effect=KeyError("getpwuid(): uid not found: 1234")):
            self.assertEqual(claude_cli.ask("system", "message", {})["structured_output"], {"a": 1})
        self.assertNotIn("USER", engine.calls[0]["env"])
        self.assertNotIn("LOGNAME", engine.calls[0]["env"])

    def test_system_prompts_left_behind_by_an_interrupted_question_are_removed(self):
        folder = paths.work_dir("claude")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])            # a process that has already ended
        gone.wait()
        mine, dead = f"system-{os.getpid()}-aaaa.md", f"system-{gone.pid}-bbbb.md"
        other, unnamed, old = f"system-{os.getppid()}-cccc.md", "system-dddd.md", "system-eeee.md"
        for name in (mine, dead, other, unnamed, old, "notes.md", "system-1-x.txt"):
            (folder / name).write_text("You assess offers for someone with a profile.", "utf-8")
        long_ago = time.time() - 2 * claude_cli.MAX_SECONDS - 5
        os.utime(folder / old, (long_ago, long_ago))
        self.engine(answered({"a": 1}), answered({"a": 1}))
        # While this process is asking something else: only what is certainly a leftover goes (its writer is gone,
        # or it is too old to belong to any question)
        with mock.patch("listlark.ai.claude_cli._asking", 1):
            claude_cli.ask("system", "message", {})
        kept = sorted(p.name for p in folder.iterdir())
        # On Windows there is no safe way to ask whether a process is gone: its file waits until it is too old
        unknown = [dead] if os.name == "nt" else []
        self.assertEqual(kept, sorted([mine, other, unnamed, "notes.md", "system-1-x.txt", *unknown]))
        # With no question of its own in progress, its own files are leftovers too. The file of another process
        # that is still running may belong to a question it is asking right now: it stays
        claude_cli.ask("system", "message", {})
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         sorted([other, unnamed, "notes.md", "system-1-x.txt", *unknown]))
        self.assertEqual(claude_cli._asking, 0)

    def test_leftovers_are_removed_when_the_app_starts(self):
        """A system prompt left by a run that was cut short must not wait for the next question."""
        claude_cli.sweep()                                              # no work folder yet: nothing happens
        self.assertFalse((paths.data_dir() / "work").exists())
        folder = paths.work_dir("claude")
        (folder / f"system-{os.getpid()}-aaaa.md").write_text("profile", "utf-8")
        (folder / "notes.md").write_text("kept", "utf-8")
        claude_cli.sweep()
        self.assertEqual([p.name for p in folder.iterdir()], ["notes.md"])

    def test_the_file_of_a_question_says_which_process_wrote_it(self):
        engine = self.engine(answered({"a": 1}))
        claude_cli.ask("system", "message", {})
        self.assertRegex(engine.calls[0]["system_file"].name, rf"^system-{os.getpid()}-\w+\.md$")

    def test_what_the_engine_says_is_passed_on_without_the_folders_of_the_user(self):
        said = f"Error: cannot read {Path.home() / '.local' / 'bin' / 'claude'} and {paths.data_dir() / 'work'}"
        self.engine(({"is_error": True, "result": said}, "", 1))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {})
        detail = raised.exception.params["detail"]
        self.assertIn("~", detail)
        self.assertIn("<data>", detail)
        self.assertNotIn(str(Path.home()), detail)

    def test_a_question_that_fails_does_not_count_as_still_being_asked(self):
        self.engine(subprocess.TimeoutExpired("claude", 1), OSError(13, "Permission denied"), ("", ""))
        for _ in range(3):
            with self.assertRaises(AIError):
                claude_cli.ask("system", "message", {})
            self.assertEqual(claude_cli._asking, 0)

    def test_the_system_prompt_travels_in_a_private_file_that_is_removed(self):
        engine = self.engine(answered({"a": 1}))
        claude_cli.ask("The system prompt, with the profile", "The message", {})
        (call,) = engine.calls
        self.assertEqual(call["system"], "The system prompt, with the profile")
        self.assertEqual(call["system_file"].parent, paths.data_dir() / "work" / "claude")
        if os.name != "nt":
            self.assertEqual(call["mode"], 0o600)
        self.assertNotIn("The system prompt, with the profile", call["command"])
        self.assertFalse(call["system_file"].exists())
        self.assertEqual(list((paths.data_dir() / "work" / "claude").iterdir()), [])

    def test_the_file_is_removed_when_the_engine_fails_too(self):
        engine = self.engine(subprocess.TimeoutExpired("claude", 300))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {})
        self.assertEqual((raised.exception.reason, raised.exception.code), ("other", "ai_timeout"))
        self.assertFalse(engine.calls[0]["system_file"].exists())

    def test_without_a_language_in_the_environment_a_neutral_one_is_used(self):
        engine = self.engine(answered({"a": 1}))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LANG", None)
            claude_cli.ask("system", "message", {})
        self.assertEqual(engine.calls[0]["env"]["LANG"], "en_US.UTF-8")

    def test_with_search_only_the_web_search_is_allowed(self):
        engine = self.engine(answered({"a": 1}, modelUsage={"m": {"webSearchRequests": 4}}))
        claude_cli.ask("system", "message", {}, search=True)
        command = engine.calls[0]["command"]
        self.assertEqual(command[12:16], ["--tools", "WebSearch", "--allowedTools", "WebSearch"])

    def test_an_engine_that_does_not_know_the_file_option_is_not_used(self):
        """The other way to hand it the prompt, which carries the profile, is as an argument, and the arguments of
        a program can be read by every other program and account of the computer."""
        engine = self.engine(("", "error: unknown option '--system-prompt-file'\n"), answered({"a": 1}))
        with self.assertLogs("listlark.ai.claude", level="WARNING") as logged:
            with self.assertRaises(AIError) as raised:
                claude_cli.ask("The system prompt", "message", {})
        self.assertEqual((raised.exception.reason, raised.exception.code, raised.exception.params),
                         ("missing", "ai_engine_too_old", {}))
        self.assertEqual(len(engine.calls), 1, "it is not started again")
        for call in engine.calls:
            self.assertNotIn("The system prompt", call["command"])
            self.assertNotIn("--system-prompt", call["command"])
        self.assertNotIn("The system prompt", " ".join(logged.output))
        self.assertEqual(list(paths.work_dir("claude").iterdir()), [])

    def test_another_complaint_is_not_taken_for_an_unknown_option(self):
        engine = self.engine(("", "error: the file given to --system-prompt-file is too large\n"))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {})
        self.assertEqual(raised.exception.code, "ai_no_answer")
        self.assertEqual(len(engine.calls), 1)

    def test_an_engine_that_cannot_be_started(self):
        self.engine(PermissionError(13, "Permission denied"))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {})
        self.assertEqual((raised.exception.reason, raised.exception.code), ("missing", "ai_engine_failed_to_start"))
        self.assertIn("Permission denied", raised.exception.params["detail"])

    def failure(self, stdout, stderr="", search=False):
        self.engine((stdout, stderr))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {}, search=search)
        e = raised.exception
        return e.reason, e.code, e.params

    def test_an_answer_that_is_json_but_not_an_object_is_no_answer(self):
        for stdout in ('[{"type": "result", "structured_output": {"a": 1}}]', "null", "7", '"text"', "true", "[]"):
            self.assertEqual(self.failure(stdout),
                             ("other", "ai_no_answer", {"engine": "claude_code", "detail": ""}), stdout)
        self.assertEqual(self.failure("[1, 2]", "it said this\nand this"),
                         ("other", "ai_no_answer", {"engine": "claude_code", "detail": "it said this"}))

    def test_a_usage_report_of_another_shape_is_not_looked_at(self):
        for usage in ("x", [1], 5, {"m1": "x", "m2": None, "m3": {"webSearchRequests": "many"}}):
            self.engine(answered({"a": 1}, modelUsage=usage))
            self.assertEqual(claude_cli.ask("system", "message", {}, search=True)["structured_output"], {"a": 1}, usage)
        nothing = answered({"a": 1}, modelUsage={"m1": "x", "m2": {"webSearchRequests": 0}})
        self.assertEqual(self.failure(nothing, search=True), ("other", "ai_search_failed", {"engine": "claude_code"}))

    def test_what_the_engine_said_never_goes_to_the_log(self):
        prose = "Alex Example (alex@example.com, 12 years as a nurse in Lisbon) would fit this Acme offer because"
        everywhere = {"is_error": True, "api_error": prose, "api_error_status": prose, "result": prose}
        for stdout, stderr in (({"is_error": False, "result": prose}, ""), ("not json", prose), (everywhere, prose)):
            self.engine((stdout, stderr))
            logging.getLogger("listlark.ai.claude").setLevel(logging.WARNING)
            with self.assertLogs("listlark.ai.claude", logging.WARNING) as logged, \
                    self.assertRaises(AIError) as raised:
                claude_cli.ask("system", "message", {})
            self.assertEqual(raised.exception.params["detail"], prose)       # the page does get it
            (line,) = logged.output
            for word in ("Alex", "example.com", "nurse", "Lisbon", "Acme"):
                self.assertNotIn(word, line)
            self.assertIn(f"{len(prose)} characters", line)
        self.engine(({"is_error": True, "api_error": "rate_limit", "api_error_status": 429, "result": "Slow down"}, ""))
        with self.assertLogs("listlark.ai.claude", logging.WARNING) as logged, self.assertRaises(AIError):
            claude_cli.ask("system", "message", {})
        self.assertIn("kind rate_limit, status 429", logged.output[0])       # what kind of failure, that is said
        self.assertNotIn("Slow down", logged.output[0])

    def test_an_engine_whose_interpreter_is_missing_cannot_start(self):
        expected = ("missing", "ai_engine_failed_to_start", {"detail": "env: node: No such file or directory"})
        self.assertEqual(self.failure("", "env: node: No such file or directory\n"), expected)
        self.engine(("", "env: node: No such file or directory\n", 127))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {})
        self.assertEqual((raised.exception.reason, raised.exception.code, raised.exception.params), expected)
        self.assertTrue(raised.exception.stops_batch)                # the rest of the questions would fail the same way
        self.engine(("", "", 127))
        with self.assertRaises(AIError) as raised:
            claude_cli.ask("system", "message", {})
        self.assertEqual((raised.exception.reason, raised.exception.code), ("missing", "ai_engine_failed_to_start"))
        # An engine that did start and answers with those words is another matter
        for said in ("env: node: No such file or directory", "Acme Limited is not a company I know"):
            self.assertEqual(self.failure({"is_error": True, "result": said})[:2], ("other", "ai_no_answer"))
        self.engine((answered({"a": 1}), "", 127))
        self.assertEqual(claude_cli.ask("system", "message", {})["structured_output"], {"a": 1})

    def test_no_open_session(self):
        expected = ("login", "ai_no_session", {})
        for answer in ({"is_error": True, "api_error": "no_credential", "result": "Something"},
                       {"is_error": True, "api_error": "authentication_failed"},
                       {"is_error": True, "api_error": "oauth_org_not_allowed"},
                       {"is_error": True, "api_error_status": 401}, {"is_error": True, "api_error_status": 403},
                       {"is_error": True, "result": "Not logged in · Please run /login"},
                       {"is_error": True, "result": "Invalid API key · Please run /login"}):
            self.assertEqual(self.failure(answer), expected, answer)
        self.assertEqual(self.failure("", "Not Logged In\nmore"), expected)

    def test_the_plan_has_reached_its_limit(self):
        for answer, detail in (({"api_error": "rate_limit", "result": "Slow down\nplease"}, "Slow down"),
                               ({"result": 'API Error: {"type":"rate_limit_error"}'}, 'API Error: {"type":"rate_limit_error"}'),
                               ({"api_error": "account_on_hold", "result": "On hold"}, "On hold"),
                               ({"api_error_status": 429, "result": "Too many"}, "Too many"),
                               ({"result": "Usage LIMIT reached"}, "Usage LIMIT reached")):
            failure = self.failure({"is_error": True, **answer})
            self.assertEqual(failure, ("limit", "ai_limit", {"detail": detail}), answer)

    def test_the_account_has_no_credit_left(self):
        for answer in ({"api_error": "billing_error"}, {"api_error_status": 402, "result": "Payment required"},
                       {"result": "Credit balance is too low"}):
            failure = self.failure({"is_error": True, **answer})
            self.assertEqual(failure, ("limit", "ai_quota_exceeded", {"engine": "claude_code"}), answer)

    def test_any_other_failure_carries_the_first_line_the_engine_said(self):
        self.assertEqual(self.failure({"is_error": True, "result": "  Overloaded\nTry later"}),
                         ("other", "ai_no_answer", {"engine": "claude_code", "detail": "Overloaded"}))
        self.assertEqual(self.failure("not json at all", "x" * 300 + "\nsecond line"),
                         ("other", "ai_no_answer", {"engine": "claude_code", "detail": "x" * 200}))
        self.assertEqual(self.failure("", ""), ("other", "ai_no_answer", {"engine": "claude_code", "detail": ""}))
        # An answer that is marked as an error is one, whatever it carries; and so is one without the answer
        self.assertEqual(self.failure(answered({"a": 1}, is_error=True, result="Refused"))[1], "ai_no_answer")
        self.assertEqual(self.failure(answered({}, result="Empty"))[1], "ai_no_answer")
        self.assertFalse(AIError("other", "ai_no_answer").stops_batch)

    def test_having_to_search_and_not_being_able_to_is_a_failure(self):
        nothing = answered({"a": 1}, modelUsage={"m1": {"webSearchRequests": 0}, "m2": {"inputTokens": 9}})
        self.assertEqual(self.failure(nothing, search=True), ("other", "ai_search_failed", {"engine": "claude_code"}))
        # Without search, or when the engine does not say how many searches it made, the answer is taken
        self.engine(nothing)
        self.assertEqual(claude_cli.ask("system", "message", {})["structured_output"], {"a": 1})
        self.engine(answered({"a": 1}, modelUsage={"m2": {"inputTokens": 9}}))
        self.assertEqual(claude_cli.ask("system", "message", {}, search=True)["structured_output"], {"a": 1})
