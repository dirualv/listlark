"""Every error code of the AI layer, the CV, the profile and the meters, with the details each one carries.

The page puts each code into words in the language of its reader (see `listlark.errors`). This table is what it can
count on; the tests check that nothing outside it is raised. `engine` is always the kind of engine ("claude_code",
"codex", "anthropic", "openai_compatible"): its name is for the page to write.
"""

# code → the names of its details
CODES = {
    # Claude Code (`listlark.ai.claude_cli`): these are only its own, so they do not name the engine
    "ai_engine_missing": (),                            # it is not installed on this computer
    "ai_engine_failed_to_start": ("detail",),           # it is installed but cannot be started
    "ai_engine_too_old": (),                            # it does not know the options it needs to be used safely
    "ai_no_session": (),                                # it has no open session (`claude auth login`)
    "ai_limit": ("detail",),                            # the user's plan has reached its limit
    # choosing and reaching the engine
    "ai_engine_not_chosen": (),                         # no engine has been chosen yet
    "ai_engine_unknown": ("engine",),                   # the settings name an engine that does not exist
    "ai_cli_missing": ("engine",),                      # the program (Codex) is not installed on this computer
    "ai_cli_failed_to_start": ("engine", "detail"),     # it is installed but cannot be started
    "ai_missing_package": ("engine", "package", "command"),  # an optional Python package is not installed
    "ai_no_key": ("engine",),                           # the engine needs an API key and has none
    "ai_key_invalid": ("engine",),                      # the service does not accept the key
    "ai_permission_denied": ("engine",),                # the key is accepted, but may not do this
    "ai_not_signed_in": ("engine",),                    # the program has no open session (`codex login`)
    "ai_model_not_found": ("engine", "model"),          # the service does not know that model
    "ai_rate_limited": ("engine",),                     # too many requests right now: try again later
    "ai_quota_exceeded": ("engine",),                   # the account has no credit or quota left
    "ai_unreachable": ("engine", "host"),               # no connection to the service (or the local server is off)
    "ai_http_error": ("engine", "status"),              # the service answered with an error status
    "ai_refusal": ("engine",),                          # the model declined to answer
    "ai_answer_cut": ("engine",),                       # the answer was cut short before it was complete
    "ai_base_url_missing": (),                          # an OpenAI-compatible engine needs its address
    "ai_base_url_invalid": (),                          # the address is not an http(s) address that can be used
    "ai_base_url_not_allowed": ("host",),               # a private address that is not this very computer
    "ai_no_web_search": ("engine",),                    # a notice: this engine cannot search the internet, so neither
                                                        # the reputation of companies nor the salaries that offers do
                                                        # not publish are looked up with it
    "ai_reputation_not_allowed": ("engine",),           # a notice: a pay-per-use engine, and the user has not
                                                        # allowed the reputation with it (`with_paid_engines`)
    "ai_salary_not_allowed": ("engine",),               # a notice: the same, for the salaries offers do not publish
    "ai_timeout": ("engine",),
    "ai_no_answer": ("engine", "detail"),
    "ai_bad_answer": ("engine",),
    "ai_search_failed": ("engine", "detail"),
    # running the meters
    "ai_not_enabled": (),                               # the meters are switched off in the settings
    "ai_already_running": (),                           # an assessment is already going on
    "ai_confirmation_required": (),                     # a pay-per-use engine: the estimate must be confirmed first
    "ai_estimate_changed": (),                          # what was confirmed is no longer what would be assessed
    "ai_budget_reached": ("spent", "cap", "currency"),  # a batch stopped at the most it may spend (a notice)
    "ai_cap_too_low": ("engine",),                      # not even one score fits in what a batch may spend
    # the CV and the profile
    "cv_missing": (),
    "file_too_large": ("max_bytes",),                   # a file larger than the route accepts (status 413)
    "cv_type_unsupported": ("content_type",),
    "cv_empty": (),
    "cv_unreadable": ("kind",),                         # kind: "pdf", "docx" or "text"
    "cv_text_needed": (),                               # a PDF that can only be read if the user pastes its text
    "cv_text_too_long": ("max_chars",),
    "profile_missing": (),
    # what the page sends
    "invalid_value": ("field",),                        # field: the name of the value, as in the request
    "criteria_too_many": ("max",),
}
