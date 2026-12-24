"""Codex as an engine: the program on this computer, with the session the user opened with `codex login`.

It is run as `codex exec`, without a terminal and with the same safety rules as Claude Code (`listlark.ai.cli`):

- the question (instructions, profile, offer) goes in through its standard input, never as an argument, where every
  program and account of the computer could read it;
- it cannot run commands or open images (`features.shell_tool` and `features.view_image` switched off), its sandbox
  is read-only, its own configuration, rules and project files are ignored, and nothing of the session is kept;
- it searches the web only when the question asks for it (`web_search="live"`; otherwise `"disabled"`);
- the shape of the answer and the answer itself travel in private files of an empty work folder, removed as soon as
  the answer has been read, and swept away if a run is cut short;
- it starts with a clean environment: no API key, so every question counts against the user's plan and nothing is
  charged apart. Where Codex keeps its sign-in (`CODEX_HOME`) is passed on when it is set.

What Codex says about how much it used (`turn.completed`) is noted down, but no cost is ever estimated for it.
"""

import json
import re
import subprocess
import threading
from pathlib import Path

from .. import log, paths
from ..errors import AIError
from . import cli, engine
from . import schema as schemas
from .engine import Answer, Capabilities, Engine, Usage, whole

KNOWN_PLACES = (Path.home() / ".local" / "bin" / "codex", Path("/opt/homebrew/bin/codex"),
                Path("/usr/local/bin/codex"), Path.home() / ".npm-global" / "bin" / "codex")
MAX_SECONDS = 300               # how long each answer is waited for
TEST_SECONDS = 30
FOLDER = "codex"                # its work folder, inside the data folder's work folder
PREFIX = "codex"                # the start of the name of every file handed to it
_NOT_FOUND = 127

logger = log.get("ai.codex")
_lock = threading.Lock()
_asking = 0                     # questions being asked right now by this process


def binary():
    return cli.find("codex", KNOWN_PLACES)


def _environment(program):
    return cli.environment(program, keep=("CODEX_HOME",))


def command(program, folder, schema_file, answer_file, search, model):
    """The arguments Codex is started with: nothing personal in them."""
    return [program, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
            "--ignore-rules", "--sandbox", "read-only", "--color", "never", "-C", str(folder),
            "-c", "features.shell_tool=false", "-c", "features.view_image=false",
            "-c", 'web_search="live"' if search else 'web_search="disabled"',
            "--output-schema", schema_file, "-o", answer_file, *(["-m", model] if model else []), "-"]


def sweep():
    """Remove what earlier runs left behind (called when the app starts)."""
    try:
        folder = paths.data_dir() / "work" / FOLDER
        if folder.is_dir():
            with _lock:
                cli.sweep(folder, PREFIX, MAX_SECONDS, idle=not _asking)
    except OSError:
        pass


def _events(stdout):
    """The JSON lines Codex printed, as objects (anything else it printed is left out)."""
    found = []
    for line in str(stdout or "").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            found.append(event)
    return found


def _usage(events):
    used = Usage()
    for event in events:
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            u = event["usage"]
            cached = whole(u.get("cached_input_tokens"))
            used.add(Usage(input_tokens=max(whole(u.get("input_tokens")) - cached, 0), cache_read_tokens=cached,
                           output_tokens=whole(u.get("output_tokens")) + whole(u.get("reasoning_output_tokens")),
                           requests=1, reported=True))
    return used


def _searched(events):
    """True if an event tells of a web search; None otherwise (Codex does not promise to tell of every one)."""
    return True if any(isinstance(event.get("item"), dict) and event["item"].get("type") == "web_search"
                       for event in events) else None


def _last_message(events):
    """The text of the last message of the agent, from the events (in case the answer file stayed empty)."""
    text = None
    for event in events:
        item = event.get("item")
        if event.get("type") == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
            text = item.get("text")
    return text


def _complaints(events, stderr):
    """What Codex said went wrong: the messages of its error events, then its error output."""
    said = []
    for event in events:
        if event.get("type") == "error" and isinstance(event.get("message"), str):
            said.append(event["message"])
        error = event.get("error")
        if event.get("type") == "turn.failed" and isinstance(error, dict) and isinstance(error.get("message"), str):
            said.append(error["message"])
    said.append(str(stderr or ""))
    return "\n".join(part.strip() for part in said if part and part.strip())


def _error(events, stderr, status):
    """Why Codex did not answer. What it said goes to the page (as a detail, without the user's folders) and never
    to the log: it may be about the profile."""
    said = _complaints(events, stderr)
    lowered = said.lower()
    first = said.splitlines()[0][:200] if said else ""
    detail = log.private(first)
    logger.warning("Codex did not answer: exit status %s, %d characters said", status, len(said))
    if status == _NOT_FOUND or "unexpected argument" in lowered or "unrecognized" in lowered:
        return AIError("missing", "ai_cli_failed_to_start", engine="codex", detail=detail)
    if re.search(r"\b401\b|unauthorized|not logged in|log in|login", lowered):
        return AIError("login", "ai_not_signed_in", engine="codex")
    if re.search(r"\b429\b|usage limit|rate limit|quota|402 payment|out of credits", lowered):
        return AIError("limit", "ai_quota_exceeded", engine="codex")
    if "model" in lowered and any(word in lowered for word in ("not found", "does not exist", "not supported")):
        return AIError("missing", "ai_model_not_found", engine="codex", model="")
    return AIError("other", "ai_no_answer", engine="codex", detail=detail)


class Codex(Engine):
    kind = "codex"
    MODELS = ()                 # any model the user's plan offers; none chosen: Codex's own default

    def capabilities(self):
        return Capabilities(web_search=True, reads_pdf=False, billing=engine.SUBSCRIPTION)

    @classmethod
    def installed(cls):
        return bool(binary())

    def check(self):
        if not self.installed():
            raise AIError("missing", "ai_cli_missing", engine=self.kind)

    def _run(self, program, folder, question):
        schema_file = cli.private_file(folder, PREFIX, ".schema.json", json.dumps(schemas.for_api(question.schema)))
        answer_file = cli.private_file(folder, PREFIX, ".answer.json", "")
        try:
            result = subprocess.run(command(program, folder, schema_file, answer_file, question.search, self.model),
                                    input=f"{question.system}\n\n{question.message}", capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=MAX_SECONDS, cwd=folder,
                                    env=_environment(program), **cli.NO_WINDOW)
            try:
                written = Path(answer_file).read_text("utf-8")
            except OSError:
                written = ""
            return result, written
        finally:
            cli.remove(schema_file, answer_file)

    def _ask(self, question, used):
        global _asking
        program = binary()
        if not program:
            raise AIError("missing", "ai_cli_missing", engine=self.kind)
        try:
            folder = paths.work_dir(FOLDER)
            with _lock:
                cli.sweep(folder, PREFIX, MAX_SECONDS, idle=not _asking)
                _asking += 1
            try:
                result, written = self._run(program, folder, question)
            finally:
                with _lock:
                    _asking -= 1
        except subprocess.TimeoutExpired:
            raise AIError("other", "ai_timeout", engine=self.kind) from None
        except OSError as e:
            raise AIError("missing", "ai_cli_failed_to_start", engine=self.kind, detail=log.private(e)) from None
        events = _events(result.stdout)
        used.add(_usage(events))
        data = schemas.json_object(written) or schemas.json_object(_last_message(events))
        if data is None:
            raise _error(events, result.stderr, result.returncode)
        return Answer(data=engine.checked(data, question, self.kind), usage=used, model=self.model,
                      searched=_searched(events))

    def test(self):
        """`codex login status`: it says whether there is a session, and asks nothing of the plan."""
        program = binary()
        if not program:
            raise AIError("missing", "ai_cli_missing", engine=self.kind)
        try:
            result = subprocess.run([program, "login", "status"], capture_output=True, encoding="utf-8",
                                    errors="replace", timeout=TEST_SECONDS, cwd=paths.work_dir(FOLDER),
                                    env=_environment(program), **cli.NO_WINDOW)
        except subprocess.TimeoutExpired:
            raise AIError("other", "ai_timeout", engine=self.kind) from None
        except OSError as e:
            raise AIError("missing", "ai_cli_failed_to_start", engine=self.kind, detail=log.private(e)) from None
        if result.returncode == _NOT_FOUND:
            raise AIError("missing", "ai_cli_failed_to_start", engine=self.kind, detail="")
        if result.returncode != 0:
            raise AIError("login", "ai_not_signed_in", engine=self.kind)
        return {"model": self.model, "models": []}
