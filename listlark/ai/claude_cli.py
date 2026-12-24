"""Asks Claude Code one question and returns its answer: the program behind the engine of `listlark.ai.claude_code`.

It is used with the session the user has opened with `claude auth login`: nothing is paid apart, but every question
counts against the limits of the user's plan. It is started without tools (or with the web search only), in an empty
folder and with a clean environment, so it cannot touch anything on the computer: it reads the text it is given and
answers in the shape it is asked for.
"""

import json
import re
import subprocess
import threading
from pathlib import Path

from .. import log, paths
from ..errors import AIError
from . import cli
from .engine import no_credit

KIND = "claude_code"                            # how the engine is called in the settings and in the errors
MODEL, FALLBACK_MODEL = "opus", "sonnet"        # the fallback, only when the main one is overloaded
MAX_SECONDS = 300                               # how long each answer is waited for
# Where the engine may be: the official installer leaves it in ~/.local/bin, which is not in the PATH of a service
KNOWN_PLACES = (Path.home() / ".local" / "bin" / "claude", Path("/opt/homebrew/bin/claude"),
                Path("/usr/local/bin/claude"))
# The system prompt carries the user's profile, and the arguments of a running program can be seen by every other
# program and account of the computer: it is handed over in a private file, never as an argument. An engine too
# old to know that option is not used at all (AIError `ai_engine_too_old`).
_FILE_OPTION = "--system-prompt-file"
_FOLDER, _PREFIX = "claude", "system"           # its work folder, and the start of the name of every file handed to it
_NOT_FOUND = 127                                # the exit status of a program whose interpreter is not there

logger = log.get("ai.claude")

_lock = threading.Lock()
_asking = 0             # questions being asked right now by this process


def binary():
    """The path of the engine, or None if it is not installed."""
    return cli.find("claude", KNOWN_PLACES)


def _models(model):
    """The model options: the one asked for (MODEL if none) and, for MODEL, its fallback. A model cannot be its own
    fallback, so another one goes without."""
    model = model or MODEL
    return ["--model", model, *(["--fallback-model", FALLBACK_MODEL] if model != FALLBACK_MODEL else [])]


def _command(engine, schema, search, system_arguments, model=None):
    return [engine, "-p", *_models(model), "--output-format", "json",
            "--json-schema", json.dumps(schema), *system_arguments,
            # at most, the web search: no MCP servers and nothing of the engine's own configuration on this computer
            *(["--tools", "WebSearch", "--allowedTools", "WebSearch"] if search else ["--tools", ""]),
            "--strict-mcp-config", "--safe-mode", "--disable-slash-commands",
            "--permission-mode", "dontAsk", "--no-session-persistence"]


def _execute(command, message, folder):
    # The engine speaks UTF-8 whatever the locale of this computer says: with the locale's own encoding an offer
    # with a character outside it could not even be sent
    return subprocess.run(command, input=message, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=MAX_SECONDS, cwd=folder, env=cli.environment(command[0]), **cli.NO_WINDOW)


def _run(engine, system, message, schema, search, folder, model=None):
    name = cli.private_file(folder, _PREFIX, ".md", system)
    try:
        return _execute(_command(engine, schema, search, [_FILE_OPTION, name], model), message, folder)
    finally:
        cli.remove(name)


def sweep():
    """Remove what earlier runs left behind. Called when the app starts: the system prompt of a question that was
    cut short must not wait for the next question, which may never come."""
    try:
        folder = paths.data_dir() / "work" / _FOLDER
        if folder.is_dir():
            with _lock:
                cli.sweep(folder, _PREFIX, MAX_SECONDS, idle=not _asking)
    except OSError:
        pass


def _rejects_file_option(result):
    """An engine that does not know the option says so and does nothing else."""
    complaint = str(result.stderr or "")
    return _FILE_OPTION.lstrip("-") in complaint and bool(re.search(r"unknown|unrecogni[sz]ed", complaint, re.I))


def ask(system, message, schema, search=False, model=None, must_search=True, heard=None):
    """What the engine answers, as Claude Code writes it: {"structured_output": the answer, in the shape `schema`
    says, "usage", "modelUsage", …}. `model`: one of the names Claude Code knows ("opus", "sonnet", "haiku"…); MODEL
    if none. With `search`, it searches the web first; without `must_search`, an answer for which it did not is taken
    too (`searches` says how many it made). `heard(answer)` is called with whatever it answers, also when it cannot be
    taken: what it used counts all the same.

    Raises AIError if it does not answer (or if it had to search and could not).
    """
    global _asking
    engine = binary()
    if not engine:
        raise AIError("missing", "ai_engine_missing")
    try:
        folder = paths.work_dir(_FOLDER)        # where the engine is started: a folder with nothing to read
        with _lock:
            cli.sweep(folder, _PREFIX, MAX_SECONDS, idle=not _asking)
            _asking += 1
        try:
            result = _run(engine, system, message, schema, search, folder, model)
        finally:
            with _lock:
                _asking -= 1
    except subprocess.TimeoutExpired:
        raise AIError("other", "ai_timeout", engine=KIND) from None
    except OSError as e:
        raise AIError("missing", "ai_engine_failed_to_start", detail=log.private(e)) from None
    if _rejects_file_option(result):
        # The only other way to hand it the prompt is as an argument, where everybody on the computer could read it
        logger.warning("The AI engine does not know %s: it is too old to be used", _FILE_OPTION)
        raise AIError("missing", "ai_engine_too_old")
    try:
        answer = json.loads(result.stdout)
    except (ValueError, TypeError):
        answer = None
    if not isinstance(answer, dict):            # a list, a number, nothing: not an answer
        answer = {}
    if heard:
        heard(answer)
    if not answer.get("structured_output") or answer.get("is_error"):
        raise _error(answer, result.stderr, result.returncode)
    if search and must_search and searches(answer) == 0:
        raise AIError("other", "ai_search_failed", engine=KIND)
    return answer


def searches(answer):
    """How many web searches the engine says it made for an answer; None if it does not say."""
    usage = answer.get("modelUsage")
    said = [model["webSearchRequests"] for model in (usage.values() if isinstance(usage, dict) else [])
            if isinstance(model, dict) and _is_number(model.get("webSearchRequests"))]
    return sum(said) if said else None


def _is_number(n):
    return isinstance(n, (int, float)) and not isinstance(n, bool)


def _error(answer, stderr, exit_status=None):
    """Why the engine did not answer. `detail` is the first line of what it said itself ("" if it said nothing).

    What it said goes to the page, for the user, and never to the log: when it answers in prose instead of in the
    shape it was asked for, that prose is about the user's profile.
    """
    kind, status = answer.get("api_error") or "", answer.get("api_error_status")
    said = str(answer.get("result") or stderr or "").strip()
    lines = said.splitlines()
    detail = log.private(lines[0][:200]) if lines else ""       # it names its own folder, under the user's home
    logger.warning("The AI engine did not answer: kind %s, status %s, exit status %s, %d characters said",
                   kind if isinstance(kind, str) and re.fullmatch(r"[\w.-]{1,40}", kind) else "-",
                   status if isinstance(status, int) else "-", exit_status, len(said))
    complaint = str(stderr or "")
    if not answer and (exit_status == _NOT_FOUND or re.search(r"^env: .*No such file or directory", complaint, re.M)):
        # It is installed but cannot start (its interpreter is missing): asking again will not change that
        return AIError("missing", "ai_engine_failed_to_start", detail=detail)
    if kind in ("no_credential", "authentication_failed", "oauth_org_not_allowed") or status in (401, 403) \
            or "not logged in" in detail.lower() or "/login" in detail:
        return AIError("login", "ai_no_session")
    if kind == "billing_error" or no_credit(status, detail):
        return AIError("limit", "ai_quota_exceeded", engine=KIND)
    if kind in ("rate_limit", "account_on_hold") or status == 429 or re.search(r"(?<![a-z])limits?(?![a-z])", detail, re.I):
        return AIError("limit", "ai_limit", detail=detail)
    return AIError("other", "ai_no_answer", engine=KIND, detail=detail)
