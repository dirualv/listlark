"""Assessing in the background, and deciding what may run: the meters of any engine.

**What a batch is** (`plan`). The offers of the last sync worth assessing (they fit by location, or are to be
checked, and their company is not excluded), one offer of each company still to be looked up, and the offers that
publish no salary and whose pay is still to be found out (only the ones the page lists to review: each one takes
several searches, and the rest are looked up if the user comes to show them); companies and salaries, the ones of the
offers that fit best first. A batch is either `pending` (what has never been assessed, the new criteria, and what was
only tentative, for lack of a description that is known by now) or `again`, for a scope the user chose:

    all         every offer, company and salary, whatever they have; what was assessed the longest ago first, so that
                the next batch goes on with what this one does not reach
    outdated    whatever is out of date for any reason (another language, an older profile, or a criterion whose
                description changed)
    language    whatever was written in another language than the app's
    profile     the fits assessed with an older profile

The offers are asked about first, then the companies and then the salaries: what a company pays is easier to find
out once it is known which company it is. Results are stored one by one as they arrive, so stopping halfway loses
nothing.

**What may run** (the policy):

- the meters must be switched on (`scoring.enabled`) and an engine chosen and usable. A batch that is running stops
  as soon as the user switches off what it is at: the meters, its engine (for another one, or none) or the meter that
  is being looked up;
- an engine used with a subscription, or a model on this computer, runs by itself after every sync (`after_sync`)
  and whenever the page asks for what is pending (`request`);
- a pay-per-use engine never runs by itself: the page asks for an estimate (`estimate`), shows it, and starts the
  batch with the token of that estimate (`start(confirm=…)`). If what would be assessed has changed since, the batch
  does not start (`ai_estimate_changed`) and a new estimate comes back. A batch never takes more than
  `ai.max_items_per_batch` items nor, when the price of the model is known, more than the estimate of
  `ai.max_cost_per_batch` dollars (what does not fit is left for the next one); and it stops as soon as what the
  engine reports having used reaches that sum (notice `ai_budget_reached`).
"""

import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from .. import jsonstore, log, paths, timeutil
from ..ai import cost, language, prices
from ..ai import engine as engines
from ..ai import settings as ai_settings
from ..errors import AIError, ListlarkError, ends_batch
from ..offers import links
from ..profile import profile as profiles
from ..schedule import notice
from . import assess, meters, results, salaries, store

PARALLEL = 3                    # questions asked at the same time
SCOPES = ("all", "outdated", "language", "profile")
KINDS = ("offers", "companies", "salaries")     # what a batch is made of, in the order it is asked
LOOKED_UP = {"companies": "reputation", "salaries": "salary"}       # the meters that search the internet for it

logger = log.get("scoring.runner")

# state: idle | scoring | done | error.  phase: "offers" | "companies" | "salaries".  error: None | {"code", "params"}.
# reason: "missing" | "login" | "limit" | "connection" | "other" | None.  batch: None or what the last batch was.
status = {"state": "idle", "phase": None, "done": 0, "total": 0, "failures": 0, "error": None, "reason": None,
          "batch": None}
_lock = threading.Lock()
_one_at_a_time = threading.Lock()
_running = 0
_starting = threading.Lock()    # deciding to start a batch and starting it happen as one step
_look_again = False             # something asked for what is pending while a batch was running
_stop = threading.Event()
_selection = None               # the engine chosen when the batch started (see ai.settings.selection)


def is_running():
    return bool(_running)


def is_fitting():
    """May what is running still say how well an offer fits? Not once a batch is down to its last phase, what the
    offers pay, unless another one follows it."""
    return bool(_running) and (status["phase"] != "salaries" or _look_again)


# ---------- what a batch is ----------

class Plan:
    def __init__(self, kind, scope, offers, companies, to_price, code, engine):
        self.kind, self.scope, self.code, self.engine = kind, scope, code, engine
        self.offers = offers            # [(offer, with_fit, [criterion ids])]
        self.companies = companies      # [offer]: one per company
        self.salaries = to_price        # [offer]
        self.left_out = {"offers": 0, "companies": 0, "salaries": 0}

    def counts(self):
        return {kind: len(getattr(self, kind)) for kind in KINDS}

    def size(self):
        return sum(self.counts().values())

    def key(self):
        """What tells this batch from any other: what it assesses (in any order), with which engine, model and address,
        at what prices, in which language. It is the token of its estimate: confirming it later is still confirming
        this very batch."""
        what = [sorted([o["id"], with_fit, ids] for o, with_fit, ids in self.offers),
                sorted(assess.company_key(o.get("company")) for o in self.companies),
                sorted(o["id"] for o in self.salaries),
                self.engine.kind, self.engine.model, getattr(self.engine, "base_url", None),
                ai_settings.prices_of(self.engine), self.code, self.kind, self.scope]
        return hashlib.sha256(json.dumps(what, sort_keys=True).encode("utf-8")).hexdigest()


def _last_sync():
    data = jsonstore.read(paths.state_file(paths.OFFERS), {})
    data = data if isinstance(data, dict) else {}
    found = data.get("offers")
    roles = data.get("roles")
    offers = [o for o in found if isinstance(o, dict) and isinstance(o.get("id"), str) and o["id"]] \
        if isinstance(found, list) else []
    texts = jsonstore.read(paths.state_file(paths.DESCRIPTIONS), {})
    return offers, [r for r in roles if isinstance(r, str)] if isinstance(roles, list) else [], \
        texts if isinstance(texts, dict) else {}


def looks_up(e, meter):
    """Is this `meter` ("reputation" of companies, or "salary" of offers) looked up with this engine? Only if it can
    search the internet, the meter is on, and (with a pay-per-use engine) the user has allowed it."""
    settings = meters.settings()[meter]
    return settings["enabled"] and e.capabilities().web_search and (
        e.capabilities().billing != engines.PAY_PER_USE or settings["with_paid_engines"])


def _not_looked_up(e, meter):
    """Why `meter` is not looked up with this engine though it is on, as an error; None if it is, or if it is off."""
    about = {"engine": e.kind}
    if looks_up(e, meter) or not meters.settings()[meter]["enabled"]:
        return None
    if not e.capabilities().web_search:
        return {"code": "ai_no_web_search", "params": about}
    if meter == "reputation":
        return {"code": "ai_reputation_not_allowed", "params": about}
    return {"code": "ai_salary_not_allowed", "params": about}


def plan(e, scope=None, code=None):
    """The batch that would run now with engine `e`: what is pending (scope None) or what to assess again."""
    if scope is not None and scope not in SCOPES:
        raise ListlarkError("invalid_value", field="scope")
    code = code or language.current()
    offers, _, texts = _last_sync()
    excluded = links.excluded_keys()
    offers = [o for o in offers if o.get("location_fit") != "no" and not links.is_excluded(o.get("company"), excluded)]
    context = results.Context(code)
    enabled = [c for c in context.criteria if c["enabled"]]
    current = store.load(store.offers_file())
    shown = results.results(offers, context) if scope else None
    to_assess = []
    if profiles.content():
        for o in offers:
            if scope is None:
                with_fit, ids = _pending_offer(current.get(o["id"]) or {}, enabled,
                                               bool(assess.description(texts.get(o["id"]))))
            else:
                with_fit, ids = _again_offer(shown, o["id"], enabled, scope)
            if with_fit or ids:
                to_assess.append((o, with_fit, ids))
    companies, to_price = [], []
    if scope != "profile" and (looks_up(e, "reputation") or looks_up(e, "salary")):
        offers = _best_first(offers, shown or results.results(offers, context))
        companies = _companies(offers, scope, code) if looks_up(e, "reputation") else []
        to_price = _salaries(offers, scope, current, texts, code) if looks_up(e, "salary") else []
        if to_price:
            listed = notice.to_review()
            to_price = [o for o in to_price if o["id"] in listed]
    p = Plan("again" if scope else "pending", scope, to_assess, companies, to_price, code, e)
    if scope == "all":
        when = _last_assessed()
        for kind in KINDS:
            getattr(p, kind).sort(key=lambda item: when(kind, item))
    return p


def _last_assessed():
    """A function, `when(kind, item)`: the moment something of a batch was last assessed, "" if it never was."""
    offers, companies = store.load(store.offers_file()), store.load(store.companies_file())

    def when(kind, item):
        if kind == "companies":
            entry = companies.get(assess.company_key(item.get("company")))
        elif kind == "salaries":
            entry = offers.get(item["id"], {}).get("salary")
        else:
            entry = offers.get(item[0]["id"])
        moment = entry.get("assessed_at") if isinstance(entry, dict) else None
        return moment if isinstance(moment, str) else ""

    return when


def _pending_offer(entry, enabled, description_known):
    """(is the fit of an offer still to be assessed?, [the criteria that still are]). Both are, whatever they have,
    when they were judged without the description that is known now."""
    blind = bool(entry.get("tentative")) and description_known
    kept = entry.get("criteria") if isinstance(entry.get("criteria"), dict) else {}
    return blind or not assess.fit_usable(entry.get("fit")), [
        c["id"] for c in enabled if blind or not assess.criterion_usable(kept.get(c["id"]))]


def _wanted(result, scope):
    """Is a result (None: there is none) in the scope of a batch that assesses again?"""
    if scope == "all":
        return True
    reasons = result["outdated"] if result else []
    return bool(reasons) if scope == "outdated" else scope in reasons


def _again_offer(shown, offer_id, enabled, scope):
    said = shown["criteria"].get(offer_id, {})
    ids = [c["id"] for c in enabled if scope != "profile" and _wanted(said.get(c["id"]), scope)]
    return _wanted(shown["fit"].get(offer_id), scope), ids


def _best_first(offers, shown):
    fits = {offer_id: fit["score"] for offer_id, fit in shown["fit"].items()
            if isinstance(fit.get("score"), (int, float))}
    return sorted(offers, key=lambda o: -fits.get(o["id"], 0))


def _looked_up_in(scope, reasons):
    """Is something in the batch of this scope? `reasons`: why it might be worth looking up again; None if it has
    never been looked up."""
    return (scope is None and reasons is None) or scope == "all" \
        or (scope in ("outdated", "language") and bool(reasons))


def _companies(offers, scope, code):
    """One offer of each company to look up, in the order of `offers`."""
    current, chosen = store.load(store.companies_file()), {}
    for o in offers:
        key = assess.company_key(o.get("company"))
        if not key or key in chosen:
            continue
        entry, reasons = current.get(key), None         # None: never looked up
        if assess.company_usable(entry):
            reasons = {"language"} if language.normal(entry.get("language")) != code else set()
        if _looked_up_in(scope, reasons):
            chosen[key] = o
    return list(chosen.values())


def _pay_unknown(offer, entry, description_known):
    """Is the pay of an offer still to be found out? It publishes none, and it has not been looked up, or only
    without the description that is known now."""
    found = entry.get("salary")
    return not salaries.has_figures(offer.get("salary")) and (
        not salaries.usable(found) or (found.get("tentative") is True and description_known))


def _salaries(offers, scope, current, texts, code):
    """The offers whose pay is to be found out, in the order of `offers`."""
    chosen = []
    for o in offers:
        if salaries.has_figures(o.get("salary")):
            continue
        entry = current.get(o["id"]) or {}
        if _pay_unknown(o, entry, bool(assess.description(texts.get(o["id"])))):
            reasons = None
        else:
            reasons = {"language"} if language.normal(entry["salary"].get("language")) != code else set()
        if _looked_up_in(scope, reasons):
            chosen.append(o)
    return chosen


# ---------- estimates and limits ----------

def _questions(p):
    """The count of every question of a batch, in its order: {"offers": […], "companies": […],
    "salaries": […]}."""
    content = profiles.content()
    _, roles, texts = _last_sync()
    enabled = meters.enabled_criteria()
    counts = {kind: [] for kind in KINDS}
    if content:
        stable, names = assess.system(content, roles, enabled, p.code), assess.called(enabled)
        for o, with_fit, ids in p.offers:
            text = assess.description(texts.get(o["id"]))
            output = (cost.OUTPUT_PER_OFFER if with_fit else 0) + cost.OUTPUT_PER_CRITERION * len(ids)
            message = assess.message(o, text, with_fit, [names[cid] for cid in ids], p.code)
            counts["offers"].append(cost.question(stable, message, output))
    for o in p.companies:
        q = assess.company_question(o, p.code)
        counts["companies"].append(cost.question(q.system, q.message, cost.REPUTATION_OUTPUT,
                                                 cost.SEARCHES_PER_COMPANY, cost.REPUTATION_INPUT))
    for o in p.salaries:
        q = salaries.question(o, assess.description(texts.get(o["id"])), p.code)
        counts["salaries"].append(cost.question(q.system, q.message, cost.SALARY_OUTPUT, cost.SEARCHES_PER_SALARY,
                                                cost.SALARY_INPUT))
    return counts


def _caches(e):
    return e.kind == "anthropic"


def limit(p):
    """Trim a batch of a pay-per-use engine to its limits (items, and estimated cost): what does not fit is left for
    the next batch (`p.left_out`). Returns the counts of the questions that stay. ListlarkError `ai_cap_too_low` if
    there is something to ask and none of it does."""
    counts = _questions(p)
    if p.engine.capabilities().billing != engines.PAY_PER_USE:
        return [count for kind in KINDS for count in counts[kind]]
    caps, price = ai_settings.limits(), ai_settings.prices_of(p.engine)
    turns = [(kind, item, count) for kind in KINDS for item, count in zip(getattr(p, kind), counts[kind])]
    if p.scope == "all":        # whatever kind it is: the offers alone could fill every batch, and leave the rest out
        when = _last_assessed()
        turns.sort(key=lambda turn: when(*turn[:2]))
    kept, items = [], {kind: [] for kind in KINDS}
    for kind, item, count in turns:
        spent = cost.estimate([*kept, count], price, _caches(p.engine))["cost"]
        if len(kept) >= caps["max_items_per_batch"] or (spent is not None and spent > caps["max_cost_per_batch"]):
            p.left_out[kind] += 1
            continue
        items[kind].append(item)
        kept.append(count)
    if turns and not kept:
        raise ListlarkError("ai_cap_too_low", engine=p.engine.kind)
    for kind in KINDS:
        setattr(p, kind, items[kind])
    return kept


def estimate_of(p):
    """What the page shows before a batch of a pay-per-use engine: {"offers", "companies", "salaries", "left_out",
    "input_tokens", "output_tokens", "searches", "cost" (dollars, None if not known), "currency", "prices_date",
    "max_cost_per_batch" (None without a price: it cannot be kept to), "max_items_per_batch", "engine", "model",
    "billing", "language", "scope", "notices", "token"}. Subscriptions and local models get the counts, and neither
    a cost nor limits."""
    questions = limit(p)
    caps, price = ai_settings.limits(), ai_settings.prices_of(p.engine)
    billing = p.engine.capabilities().billing
    counted = cost.estimate(questions, price, _caches(p.engine))
    notices = []
    for meter in LOOKED_UP.values() if p.scope != "profile" else ():
        why = _not_looked_up(p.engine, meter)
        if why and why not in notices:          # an engine that cannot search looks neither up: said once
            notices.append(why)
    return {**p.counts(), "left_out": dict(p.left_out), **counted,
            "currency": prices.CURRENCY, "prices_date": prices.DATE,
            "max_cost_per_batch": caps["max_cost_per_batch"] if price else None,
            "max_items_per_batch": caps["max_items_per_batch"] if billing == engines.PAY_PER_USE else None,
            "engine": p.engine.kind, "model": p.engine.model or None, "billing": billing, "language": p.code,
            "scope": p.scope or "pending", "notices": notices, "token": p.key()}


# ---------- the policy ----------

def _engine():
    e = ai_settings.current()
    e.check()
    return e


def automatic(e=None):
    """Does the batch of what is pending run by itself (after a sync, or when the page asks)? Only with the meters on
    and an engine that can be used and is not paid per use."""
    if not meters.switched_on():
        return False
    try:
        e = e or _engine()
    except AIError:
        return False
    return e.capabilities().billing != engines.PAY_PER_USE


def missing():
    """What keeps each meter from saying anything new about the offers, though it is on: {"fit" (and the personal
    criteria), "reputation", "salary"}, each of them an error or None."""
    try:
        e = _engine()
    except AIError as failure:
        return dict.fromkeys(("fit", *LOOKED_UP.values()), failure.as_dict())
    return {"fit": None if profiles.content() else ListlarkError("profile_missing").as_dict(),
            **{meter: _not_looked_up(e, meter) for meter in LOOKED_UP.values()}}


def again_counts():
    """How much a batch of each scope would assess again now: {scope: {"offers", "companies", "salaries"}}. None while
    a batch is changing it, or when none can run (the meters are off, or their engine cannot be used)."""
    if _running or not meters.switched_on():
        return None
    try:
        e = _engine()
    except AIError:
        return None
    return {scope: plan(e, scope).counts() for scope in SCOPES}


def after_sync():
    """Start what is pending if it may run unasked: called when a sync has stored its offers. While a batch is
    running, it is looked at again when that batch ends (a sync that ends in the middle of a batch loses nothing)."""
    global _look_again
    with _starting:
        if _running:
            _look_again = True
            return
        try:
            e = _engine()
            if automatic(e):
                p = plan(e)
                if p.size():
                    launch(p)
        except (AIError, ListlarkError):
            pass


def request():
    """What the page asks for when it sees offers without results (`POST /api/v1/scoring`): the same as after a sync.
    Returns how it is going."""
    after_sync()
    return snapshot()


def _asked_for(e, scope, code):
    """The batch the user asks for. ListlarkError `profile_missing` if there is nothing in it for lack of a profile."""
    p = plan(e, scope, code)
    if not p.size():
        profiles.require()
    return p


def start(scope=None, confirm=None, requested_language=None):
    """Start a batch (what is pending, or `scope` again) because the user asked. Returns ("started" | "nothing",
    status) or raises: ListlarkError `ai_not_enabled`, `ai_already_running`, `profile_missing`… AIError when the
    engine cannot be used; `ConfirmationNeeded` (with a new estimate) for a pay-per-use engine without the token of
    the estimate of this batch (`confirm`)."""
    if not meters.switched_on():
        raise ListlarkError("ai_not_enabled")
    with _starting:
        if _running:
            raise ListlarkError("ai_already_running")
        e = _engine()
        code = language.current(requested_language)
        p = _asked_for(e, scope, code)
        paid = e.capabilities().billing == engines.PAY_PER_USE
        if paid:
            limit(p)
        if not p.size():
            return "nothing", snapshot()
        if paid and confirm != p.key():
            raise ConfirmationNeeded("ai_estimate_changed" if confirm else "ai_confirmation_required",
                                     estimate_of(plan(e, scope, code)))
        launch(p)
        return "started", snapshot()


def estimate(scope=None, requested_language=None):
    """What the batch the user asks for would assess and cost (see `estimate_of`). Raises as `start` does."""
    return estimate_of(_asked_for(_engine(), scope, language.current(requested_language)))


def stop():
    """Stop the batch that is running after the questions already asked (what they bring is kept)."""
    if _running:
        _stop.set()
    return snapshot()


class ConfirmationNeeded(ListlarkError):
    def __init__(self, code, estimate):
        super().__init__(code)
        self.estimate = estimate


# ---------- running a batch ----------

def snapshot():
    """How the meters are going, as it is at this moment."""
    return {**status, "batch": dict(status["batch"]) if status["batch"] else None}


def launch(p):
    """Run batch `p` in the background."""
    global _running, _selection
    e = p.engine
    price = ai_settings.prices_of(e)
    cap = ai_settings.limits()["max_cost_per_batch"] if price else None
    with _lock:
        _running += 1
        _stop.clear()
        _selection = ai_settings.selection()
        status.update(state="scoring", phase="offers", done=0, total=0, failures=0, error=None, reason=None,
                      batch={"kind": p.kind, "scope": p.scope, "engine": e.kind, "model": e.model or None,
                             "billing": e.capabilities().billing, "language": p.code,
                             "started_at": timeutil.now_iso(),
                             **p.counts(), "left_out": dict(p.left_out),
                             "usage": engines.Usage().as_dict(), "cost": 0.0 if price else None, "cap": cap,
                             "stopped": False, "notice": None})
    threading.Thread(target=_run, args=(p, price, cap), daemon=True, name="listlark-scoring").start()


def _progress(done, total):
    status.update(done=done, total=total)


def _account(usage, spent, cap):
    """Add what a question used (and its cost) to the batch; stop it when it reaches the most it may spend."""
    with _lock:
        batch = status["batch"]
        used = engines.Usage(**batch["usage"], reported=True).add(usage)
        batch["usage"] = used.as_dict()
        if spent is not None:
            batch["cost"] = round((batch["cost"] or 0) + spent, 6)
        if cap is not None and batch["cost"] is not None and batch["cost"] >= cap:
            batch["notice"] = {"code": "ai_budget_reached", "params": {"spent": batch["cost"], "cap": cap,
                                                                        "currency": "USD"}}
            _stop.set()


def _switched_off():
    """Has the user switched off what the batch is at, since it started: the meters, its engine (for another one, or
    none), or the meter its phase looks up?"""
    meter = LOOKED_UP.get(status["phase"])
    return (not meters.switched_on() or ai_settings.selection() != _selection
            or meter is not None and not looks_up(ai_settings.current(), meter))


def _run_all(items, do):
    """Call `do` with each item, several at a time, until all are done or the batch is stopped. Returns how many
    failed; raises what ends a batch: the AIError of an engine that cannot go on (no session, no credit, no
    connection…), or whatever is wrong with the app's own files."""
    lock, count, errors = threading.Lock(), {"done": 0, "failures": 0}, []
    _progress(0, len(items))

    def one(item):
        if _switched_off():
            _stop.set()
        if _stop.is_set():
            return
        try:
            do(item)
        except Exception as e:  # noqa: BLE001 — whatever an odd answer breaks costs only its own item
            if ends_batch(e):
                errors.append(e)
                _stop.set()
                return
            logger.warning("Something could not be assessed: %s", getattr(e, "code", type(e).__name__))
            with lock:
                count["failures"] += 1
        with lock:
            count["done"] += 1
            _progress(count["done"], len(items))

    with ThreadPoolExecutor(PARALLEL) as executor:
        list(executor.map(one, items))
    if errors:
        raise errors[0]
    return count["failures"]


def _run(p, price, cap):
    global _running, _look_again
    e, code = p.engine, p.code
    try:
        with _one_at_a_time:
            content = profiles.content()
            fingerprint = profiles.fingerprint(content) if content else None
            _, roles, texts = _last_sync()
            enabled = meters.enabled_criteria()
            by_id, names = {c["id"]: c for c in enabled}, assess.called(enabled)

            def ask(question):
                return cost.ask(e, question, price, lambda usage, spent: _account(usage, spent, cap))

            def one_offer(item):
                o, with_fit, ids = item
                text = assess.description(texts.get(o["id"]))
                answer = ask(assess.offer_question(o, text, content, roles, enabled, with_fit,
                                                   [names[cid] for cid in ids], code))
                fit = assess.clean_fit(answer.data["fit"]) if with_fit else None
                said = {cid: assess.clean_criterion(answer.data["criteria"][names[cid]], by_id[cid], code)
                        for cid in ids}
                store.save_offer(o["id"], fit=fit, criteria=said, tentative=not text, language=code,
                                 profile=fingerprint, assessed_at=timeutil.now_iso(), engine=e.kind,
                                 model=e.model or answer.model)

            def one_company(o):
                answer = ask(assess.company_question(o, code))
                store.save_company(assess.company_key(o.get("company")),
                                   assess.clean_company(answer.data, answer.sources, code, e.kind,
                                                        e.model or answer.model))

            def one_salary(o):
                text = assess.description(texts.get(o["id"]))
                answer = ask(salaries.question(o, text, code, salaries.known(reputations.get(o["id"]))))
                store.save_salary(o["id"], salaries.clean(answer.data, answer.sources, answer.searched, o, text, code,
                                                          e.kind, e.model or answer.model))

            failures = _run_all([item for item in p.offers if content], one_offer)
            status.update(phase="companies")
            if not _stop.is_set():
                failures += _run_all(p.companies, one_company)
            if p.salaries and not _stop.is_set():
                status.update(phase="salaries")
                reputations = results.reputations(p.salaries, results.Context(code))
                failures += _run_all(p.salaries, one_salary)
        end = {"state": "done", "failures": failures}
        logger.info("AI meters: batch done, %d could not be assessed", failures)
    except AIError as failure:
        logger.warning("AI meters stopped: %s", failure.code)
        end = {"state": "error", "error": failure.as_dict(), "reason": failure.reason}
    except Exception as failure:  # noqa: BLE001 — whatever fails is shown to the user
        logger.exception("AI meters failed")
        end = {"state": "error", "error": {"code": "unexpected", "params": {"detail": log.private(failure)}},
               "reason": "other"}
    with _starting:
        with _lock:
            _running -= 1
            if status["batch"]:
                status["batch"]["stopped"] = _stop.is_set() and end["state"] == "done"
            if not _running:
                status.update(end)
        again, _look_again = _look_again and end["state"] == "done" and not _stop.is_set(), False
    if again:
        after_sync()
