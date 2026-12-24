"""The AI engine the user has chosen, behind one common way of asking it something.

Whatever the app asks an AI (summarise a CV, propose searches, assess an offer, look up a company) goes through one
interface, whatever engine answers it:

    claude_code         Claude Code, used with the user's own subscription (a program on this computer)
    codex               Codex, used with the user's own subscription (a program on this computer)
    anthropic           the Anthropic API, paid per use (the optional `anthropic` package, and an API key)
    openai_compatible   any service that speaks OpenAI's chat completions: OpenAI itself, Gemini's compatible
                        address, OpenRouter, or a model on this very computer (Ollama, LM Studio)

    engine          the shared shapes: a question, an answer, what was used, what an engine can do
    prompts         the instructions the AI is given, and the files with which the user can replace them
    schema          checking that an answer has the shape it was asked for, and preparing schemas for each engine
    cli             what the two programs on this computer share: finding them, a clean environment, leftovers
    claude_cli      starting Claude Code with one question, and reading what it answers
    claude_code     the Claude Code engine
    codex           the Codex engine
    anthropic_api   the Anthropic API engine (the official SDK, imported only when it is used)
    openai_compat   the OpenAI-compatible engine (plain HTTP)
    settings        which engine is chosen, with which model and address; its key, which is never shown again
    language        the language everything the AI writes comes out in
    prices          what each pay-per-use model costs, in one table with the date it was taken
    cost            estimating a batch before it runs, and keeping count of what was really used
    codes           every error code of this layer, with the details it carries

Nothing an engine says is ever passed on as a sentence: errors are codes with details (`listlark.errors.AIError`),
and answers are JSON that is checked against the schema it was asked for. The CV, the profile and the offers are
sent to the chosen engine only when the user has asked for something that needs them.
"""
