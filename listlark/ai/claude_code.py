"""Claude Code as an engine: the program on this computer, with the session the user opened with `claude auth login`.

Every question goes through `listlark.ai.claude_cli`, which starts the program and keeps the safety rules: no tools but
the web search (and that one only when it is asked for), an empty folder, a clean environment without any API key, the
instructions in a private file that is removed at once. Nothing is paid apart: every question counts against the
limits of the user's plan, so no cost is ever estimated for it.
"""

from ..errors import AIError
from . import claude_cli, engine
from .engine import Answer, Capabilities, Engine, Usage, whole

TEST_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
               "additionalProperties": False}


def usage_of(answer):
    """What Claude Code says a question used: tokens (as the API reports them) and web searches. A question that was
    never answered (the plan has reached its limit, there is no session) does not count as one."""
    used = answer.get("usage") if isinstance(answer.get("usage"), dict) else {}
    per_model = answer.get("modelUsage") if isinstance(answer.get("modelUsage"), dict) else {}
    tools = used.get("server_tool_use") if isinstance(used.get("server_tool_use"), dict) else {}
    searches = whole(tools.get("web_search_requests")) or sum(
        whole(model.get("webSearchRequests")) for model in per_model.values() if isinstance(model, dict))
    return Usage(input_tokens=whole(used.get("input_tokens")), output_tokens=whole(used.get("output_tokens")),
                 cache_read_tokens=whole(used.get("cache_read_input_tokens")),
                 cache_write_tokens=whole(used.get("cache_creation_input_tokens")), searches=searches,
                 requests=1 if answer.get("structured_output") or whole(used.get("output_tokens")) else 0,
                 reported=bool(used))


class ClaudeCode(Engine):
    kind = claude_cli.KIND
    MODELS = ("opus", "sonnet", "haiku")        # the names Claude Code knows; the first is the default

    def capabilities(self):
        return Capabilities(web_search=True, reads_pdf=False, billing=engine.SUBSCRIPTION)

    @classmethod
    def installed(cls):
        return bool(claude_cli.binary())

    def check(self):
        if not self.installed():
            raise AIError("missing", "ai_engine_missing")

    def _ask(self, question, used):
        answer = claude_cli.ask(question.system, question.message, question.schema, search=question.search,
                                model=self.model, must_search=question.must_search,
                                heard=lambda said: used.add(usage_of(said)))
        models = answer.get("modelUsage") if isinstance(answer.get("modelUsage"), dict) else {}
        searches = claude_cli.searches(answer)
        return Answer(data=engine.checked(answer.get("structured_output"), question, self.kind), usage=used,
                      model=next(iter(models), self.model),
                      searched=True if used.searches else None if searches is None else False)

    def test(self):
        """A question as small as can be: it counts, very little, against the limits of the plan."""
        self.check()
        claude_cli.ask("Answer exactly as you are asked.", 'Answer {"ok": true}.', TEST_SCHEMA, model=self.model)
        return {"model": self.model, "models": list(self.MODELS)}
