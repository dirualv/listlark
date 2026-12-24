"""The AI meters: how well each offer fits the profile, what each company is like as a place to work, the user's
personal criteria, and what an offer that says no salary may pay. They work with any engine (`listlark.ai`) and any
profession.

    meters      which meters there are, which are on and shown, and the personal criteria (with templates)
    templates   example criteria in the three languages of the app
    assess      one question: an offer (fit and criteria) or a company (reputation), and tidying its answer
    salaries    one question: what an offer pays when it publishes no salary
    store       what the meters said, as it is kept (`assessments_v2.json`, `reputation_v2.json`)
    results     what has been said about the offers of the last sync, as the page needs it
    runner      assessing in the background: what is pending, or again; estimates, confirmations and limits

When they run (`runner`):

- with an engine used with a subscription, or a model on this computer: by themselves after every sync, once the
  user has switched them on (`scoring.enabled`);
- with a pay-per-use engine: never by themselves. The page asks for an estimate of the batch, the user confirms it,
  and only then does it run, within the limits of a batch (`ai.max_items_per_batch` and, when the price of the model
  is known, `ai.max_cost_per_batch`);
- changing the language, the profile or a criterion assesses nothing again by itself: results say why they may be
  out of date, and the page offers "assess again".
"""
