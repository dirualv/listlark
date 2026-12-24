// Settings: the AI engine. Which AI writes the profile, proposes searches and assesses the offers: Claude Code or
// Codex with the user's subscription, the APIs of Anthropic and OpenAI paid per use, or any other service that speaks
// OpenAI's language (a model on this computer, Gemini, OpenRouter…). A section of the settings page and of the
// welcome guide (see views/settings.js and views/welcome.js), drawn from what the server says (GET /api/v1/ai/engine)
// and changed the moment the user chooses.
//
// It says plainly that the CV, the profile and the offers are sent to the engine chosen; for an engine paid per use,
// what it costs, the most a batch may spend and the date of the prices; and what the engines used this month.
//
// The API key is only ever written: the field hides what is typed, the browser is asked not to remember it, it is
// emptied once saved and when the page that shows it is closed, and the server never sends a key back (only whether
// there is one, and where it comes from).

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { forgetEngineKey, getEngine, getUsage, saveEngine, testEngine } from '../api.js';
import { CHOICES, CHOICE_BILLING, COMMANDS, SERVICE_NAMES, addressRequest, choiceOf, choiceRequest, chosenName, engineName, engineSummary, mayLackKey, modelChoices, monthOf, monthUsage, presetOf, rememberEngine, undoRequests } from '../ai.js';
import { errorText } from '../errors.js';
import { feed, metersChanged } from '../feed.js';
import { command } from '../parts.js';
import { $, icon, toast, undoable } from '../ui.js';
import { mustWait } from '../press.js';
import { failure, keepFocus, sayIn } from './shared.js';

const SECRETS = ['engine-key'];
const CHOICE_NAMES = { anthropic: 'ai.choice.anthropic', openai: 'ai.choice.openai', compatible: 'ai.choice.compatible' };
const CHOICE_TEXTS = { claude_code: 'ai.choice.claude_code.text', codex: 'ai.choice.codex.text', anthropic: 'ai.choice.api.text', openai: 'ai.choice.api.text', compatible: 'ai.choice.compatible.text' };
const BILLING_NAMES = { subscription: 'ai.billing.subscription', pay_per_use: 'ai.billing.pay_per_use', depends: 'ai.billing.depends' };
const SERVICES = ['ollama', 'lm_studio', 'gemini', 'openrouter'];        // OpenAI itself is a choice of its own
const KEY_SOURCES = { saved: 'ai.key.saved', environment: 'ai.key.environment' };
const INSTALL = { claude_code: 'ai.install.claude_code', codex: 'ai.install.codex' };

let engine = null;          // what the server said (GET /api/v1/ai/engine), or null while it is not known
let usage = null;           // GET /api/v1/ai/usage
let custom = false;         // the user is typing an address of their own for a compatible service
let tested = null;          // the last connection test: { ok, text, models }
let testing = false;
let outdated = false;       // the service, or its key, is another one since the test under way began
let asked = 0;              // the number of the last time the server was asked: an answer to an earlier one is dropped
let guided = false;         // drawn in the welcome guide: what the engines used is left out
const listeners = new Set();

/** The engine settings as the server last described them, or null. */
export function currentEngine() {
  return engine;
}

/** listener(engine) whenever the engine settings change (other sections say what the engine can do). */
export function onEngineChange(listener) {
  listeners.add(listener);
}

function changed(described) {
  if (['engine', 'base_url', 'key_source'].some(name => described[name] !== engine?.[name])) forgetTest();
  engine = described;
  rememberEngine(described);
  for (const listener of listeners) listener(engine);
}

/** Once, when the page starts. */
export function mount() {
  // the page that shows the field says it is closed when the user leaves it (see views/settings.js)
  $('main').addEventListener('close', () => {
    for (const id of SECRETS) { const input = document.getElementById(id); if (input) input.value = ''; }
  });
}

/** The section, for the settings page and the welcome guide (`guide`: drawn there). Once it is on the page, paint()
 *  fills it in. */
export function section({ guide = false } = {}) {
  guided = guide;
  return html`<section class="section" id="set-engine"><h3>${t('ai.engine.title')}</h3><p>${t('ai.engine.text')}</p>
    <div class="ai-body" id="engine-body"><span class="none">${t('settings.sources.loading')}</span></div></section>`;
}

/** Ask the server and draw the section (each time the page is drawn). */
export async function paint() {
  const number = ++asked;
  try {
    const [described, used] = await Promise.all([getEngine(), getUsage().catch(() => null)]);
    if (number !== asked) return;
    usage = used;
    changed(described);
    draw();
  } catch (error) {
    if (number !== asked || !$('#engine-body')) return;
    render($('#engine-body'), html`<p class="said error">${failure(error)}</p>`);
  }
}

// ---------- drawing ----------

function choiceName(choice) {
  return CHOICE_NAMES[choice] ? t(CHOICE_NAMES[choice]) : engineName(choice);
}

function choiceRow(choice, chosen) {
  const kind = choice === 'openai' || choice === 'compatible' ? 'openai_compatible' : choice;
  const summary = engineSummary(engine, kind);
  // a program missing on this computer, or (for the API of Anthropic) the Python package that reaches it
  const state = summary && summary.installed === false
    ? html`<span class="state missing">${t(kind === 'anthropic' ? 'ai.engine.no_package' : 'ai.engine.not_installed')}</span>`
    : html`<span class="state off">${t(BILLING_NAMES[CHOICE_BILLING[choice]])}</span>`;
  return html`<label class="engine${choice === chosen ? ' on' : ''}"><input type="radio" name="engine-choice" id="engine-choice-${choice}" value="${choice}"${choice === chosen ? html` checked` : ''}>
    <span class="t"><b>${choiceName(choice)}</b><span>${t(CHOICE_TEXTS[choice])}</span></span>${state}</label>`;
}

// What is sent where: said before anything else
function warning() {
  if (!engine?.engine) return html`<p class="ai-note">${icon('alert')}<span>${t('ai.engine.none')}</span></p>`;
  const local = engine.capabilities?.billing === 'local';
  return html`<p class="ai-note">${icon('alert')}<span>${t(local ? 'ai.engine.sent_local' : 'ai.engine.sent', { engine: chosenName(engine) })}</span></p>`;
}

function draw() {
  const body = $('#engine-body');
  if (!body || !engine || mustWait(draw)) return;
  const chosen = choiceOf(engine);
  keepFocus(body, () => render(body, html`${warning()}
    <div class="engines" role="radiogroup" aria-label="${t('ai.engine.title')}">${CHOICES.map(choice => html`${choiceRow(choice, chosen)}${choice === chosen ? setup(choice) : ''}`)}</div>
    ${chosen ? '' : html`<p class="said" id="engine-said" role="status"></p>`}
    ${guided ? '' : usageLines()}`));
}

// How the engine chosen is set up: right under its name, before the other engines
function setup(choice) {
  const kind = engine.engine, summary = engineSummary(engine, kind) || {};
  const paid = engine.capabilities?.billing === 'pay_per_use';
  return html`<div class="engine-setup">
    ${choice === 'compatible' ? services() : ''}
    ${model(kind, summary)}
    ${kind === 'anthropic' || (kind === 'openai_compatible' && summary.needs_key) ? keyForm(kind) : ''}
    ${state(kind, summary)}
    ${paid ? costs(kind) : ''}
    <p class="said" id="engine-said" role="status"></p></div>`;
}

function services() {
  const preset = presetOf(engine.base_url, engine.presets), own = custom || (!!engine.base_url && !preset);
  const buttons = SERVICES.filter(name => engine.presets?.[name]).map(name => html`<button type="button" data-service="${name}" id="engine-service-${name}" class="${!own && preset === name ? 'on' : ''}" aria-pressed="${String(!own && preset === name)}">${SERVICE_NAMES[name]}</button>`);
  return html`<div class="group"><span id="engine-service-label">${t('ai.service.label')}</span>
    <div class="seg wrap-seg" role="group" aria-labelledby="engine-service-label">${buttons}<button type="button" data-service="" id="engine-service-custom" class="${own ? 'on' : ''}" aria-pressed="${String(own)}">${t('ai.service.custom')}</button></div>
    ${own ? html`<form class="secret" id="form-engine-url" autocomplete="off"><label><span>${t('ai.service.address')}</span><input class="in" id="engine-url" type="url" value="${engine.base_url || ''}" placeholder="https://…/v1" spellcheck="false" required></label>
      <button class="btn">${t('ai.service.save')}</button></form><p class="fine">${t('ai.service.address.text')}</p>`
      : engine.base_url ? html`<p class="fine">${t('ai.service.at', { address: engine.base_url })}</p>` : ''}</div>`;
}

function model(kind, summary) {
  const choices = modelChoices(summary);
  if (choices.length) {
    const selected = summary.chosen_model && choices.some(choice => choice.value === summary.chosen_model) ? summary.chosen_model : '';
    return html`<label class="field-line"><span>${t('ai.model.label')}</span><span class="selw"><select class="in" id="engine-model">${choices.map(choice => html`<option value="${choice.value}"${choice.value === selected ? html` selected` : ''}>${choice.isDefault ? t('ai.model.default', { model: choice.model }) : choice.model}</option>`)}</select>${icon('down')}</span></label>`;
  }
  const found = tested?.models || [];
  return html`<label class="field-line"><span>${t('ai.model.label')}</span><input class="in" id="engine-model-input" list="engine-models" value="${summary.chosen_model || ''}" spellcheck="false" autocomplete="off"
      placeholder="${kind === 'codex' ? t('ai.model.codex_default') : t('ai.model.placeholder')}">
    <datalist id="engine-models">${found.map(name => html`<option value="${name}"></option>`)}</datalist></label>
    ${kind === 'openai_compatible' ? html`<p class="fine">${found.length ? t('ai.model.found', { count: found.length }) : t('ai.model.find')}</p>` : ''}
    ${found.length ? html`<div class="chips" role="group" aria-label="${t('ai.model.label')}">${found.slice(0, 12).map(name => html`<button type="button" class="chip" data-model="${name}" aria-pressed="${String(name === summary.chosen_model)}">${name === summary.chosen_model ? icon('check') : ''}${name}</button>`)}</div>` : ''}`;
}

function keyForm(kind) {
  const source = engine.key_source;
  const said = engine.has_key ? t('ai.key.saved') : KEY_SOURCES[source] ? t(KEY_SOURCES[source]) : t(kind === 'anthropic' ? 'ai.key.none_anthropic' : 'ai.key.none');
  return html`<form class="secret" id="form-engine-key" autocomplete="off">
      <label><span>${t('ai.key.label', { engine: chosenName(engine) })}</span><input class="in" id="engine-key" type="password" autocomplete="off" spellcheck="false" placeholder="${t('ai.key.placeholder')}" required></label>
      <button class="btn primary">${t('ai.key.save')}</button></form>
    <p class="said">${said}${engine.has_key ? html` <button type="button" class="go-link" id="engine-key-forget">${t('ai.key.forget')}</button>` : ''}</p>
    <p class="fine">${t('ai.key.kept')}</p>`;
}

// Whether it can be used, what is missing, and the connection test
function state(kind, summary) {
  const problem = engine.problem;
  // a compatible service with no model chosen yet: not an error, a step still to take
  const noModel = problem?.code === 'ai_model_not_found' && !problem.params?.model && kind === 'openai_compatible';
  const [tone, said] = mayLackKey(engine) && !tested?.ok ? ['warn', t('ai.engine.ready_no_key', { engine: chosenName(engine) })]
    : engine.ready ? ['ok', t('ai.engine.ready', { engine: chosenName(engine) })]
      : noModel ? ['warn', t('ai.model.choose')]
        : ['error', errorText(problem?.params?.command ? { ...problem, params: { ...problem.params, command: '' } } : problem) || t('ai.engine.not_ready')];
  let help = '';
  if (problem?.params?.command) help = command(problem.params.command);
  else if (problem && COMMANDS[kind]) {
    const steps = summary.installed === false ? COMMANDS[kind].install || COMMANDS[kind].login : COMMANDS[kind].login;
    help = html`<p class="fine">${t(summary.installed === false ? INSTALL[kind] : 'ai.install.login', { engine: engineName(kind) })}</p>${steps ? command(steps) : ''}`;
  }
  const result = testing ? html`<span class="muted">${t('ai.test.running')}</span>`
    : tested ? html`<span class="${tested.ok ? 'ok' : 'error'}">${tested.text}</span>` : '';
  return html`<div class="engine-state">
    <p class="said ${tone}">${said}</p>${help}
    <div class="line-of"><button type="button" class="btn sm" id="engine-test"${testing ? html` disabled` : ''}>${t('ai.test.button')}</button><p class="said test">${result}</p></div>
    ${engine.capabilities?.billing === 'subscription' ? html`<p class="fine">${t('ai.test.plan')}</p>` : ''}</div>`;
}

// What it costs: a notice, the prices and their date, and the most a batch may spend
function costs(kind) {
  const prices = engine.prices || {}, model = engine.model, listed = prices.models?.[model], currency = prices.currency || 'USD';
  const money = value => format.money(value, currency, 2);
  const priceLine = listed
    ? t('ai.cost.prices', { model, input: money(listed.input), output: money(listed.output), date: format.shortDate(prices.date) })
    : '';
  const limits = engine.limits || {};
  const own = kind === 'openai_compatible' ? html`<div class="fields3 two">
      <label><span>${t('ai.cost.price_input')}</span><input class="in" id="engine-price-input" type="number" min="0" max="10000" step="0.01" inputmode="decimal" value="${prices.custom?.input ?? ''}"></label>
      <label><span>${t('ai.cost.price_output')}</span><input class="in" id="engine-price-output" type="number" min="0" max="10000" step="0.01" inputmode="decimal" value="${prices.custom?.output ?? ''}"></label></div>
    <p class="fine">${prices.custom ? t('ai.cost.own_prices') : t('ai.cost.no_prices')}</p>` : '';
  return html`<div class="engine-costs"><p>${t('ai.cost.notice', { engine: chosenName(engine) })}</p>${priceLine ? html`<p class="fine">${priceLine}</p>` : ''}${own}
    <div class="fields3 two">
      <label><span>${t('ai.cost.max_cost', { currency: format.currencySymbol(limits.currency || currency) })}</span><input class="in" id="engine-max-cost" type="number" min="0" max="1000" step="0.5" inputmode="decimal" value="${limits.max_cost_per_batch ?? ''}"></label>
      <label><span>${t('ai.cost.max_items')}</span><input class="in" id="engine-max-items" type="number" min="1" max="1000" step="1" inputmode="numeric" value="${limits.max_items_per_batch ?? ''}"></label></div></div>`;
}

// What the engines used this month
function usageLines() {
  const { lines, total } = monthUsage(usage, monthOf());
  if (!lines.length) return html`<div class="engine-usage"><p class="fine">${t('ai.usage.none')}</p></div>`;
  const currency = usage?.currency || 'USD';
  const line = entry => {
    const cost = Number.isFinite(entry.cost) ? t('ai.usage.cost', { cost: format.money(entry.cost, currency, 2) })
      : entry.kind === 'claude_code' || entry.kind === 'codex' ? t('ai.usage.plan') : '';
    return html`<li><b>${engineName(entry.kind, null)}</b>${entry.model ? html` · ${entry.model}` : ''}: ${[t('ai.usage.requests', { count: entry.requests }),
      t('ai.usage.tokens', { tokens: format.number(entry.tokens, { notation: 'compact', maximumFractionDigits: 1 }) }), cost].filter(Boolean).join(' · ')}</li>`;
  };
  return html`<div class="engine-usage"><h4>${t('ai.usage.title')}</h4><ul>${lines.map(line)}</ul>
    ${Number.isFinite(total.cost) && lines.length > 1 ? html`<p class="fine">${t('ai.usage.total', { cost: format.money(total.cost, currency, 2) })}</p>` : ''}</div>`;
}

// ---------- changing it ----------

const say = (text, tone) => sayIn($('#engine-said'), text, tone);

// Save a change and draw the section again with what the server says now. Returns whether it was saved
async function save(patch) {
  try {
    changed(await saveEngine(patch, language()));
    if (tested) tested.text = '';           // it was about the settings of before; the models it found still serve
    draw();
    metersChanged();
    return true;
  } catch (error) {
    draw();
    say(failure(error), 'error');
    return false;
  }
}

async function choose(choice) {
  const undo = undoRequests(choice, engine);
  custom = false;
  if (!await save(choiceRequest(choice, engine))) return;
  undoable(t('ai.engine.chosen', { engine: choiceName(choice) }), () => {
    (async () => { for (const patch of undo) await save(patch); })();
    return true;
  });
}

// What a connection test says (also the one under way) only holds for the service and the key it was made with
function forgetTest() {
  tested = null;
  outdated = true;
}

async function test() {
  testing = true;
  outdated = false;
  tested = null;
  draw();
  let result, described;
  try {
    const found = await testEngine(language());
    const models = Array.isArray(found.models) ? found.models : [];
    result = { ok: true, models, text: [t('ai.test.ok', { engine: chosenName(engine) }), found.model ? t('ai.test.model', { model: found.model }) : ''].filter(Boolean).join(' ') };
    described = await getEngine();          // its program may have been installed since the section was drawn
  } catch (error) {
    result ??= { ok: false, models: [], text: failure(error) };
  }
  testing = false;
  if (!outdated) tested = result;
  if (described) changed(described);
  draw();
  if (tested?.ok && feed.meters?.missing?.fit) metersChanged();         // the meters were waiting for it
}

function number(id) {
  const value = $('#' + id)?.value.trim();
  return value === '' || value === undefined ? null : Number(value);
}

// A number below or above what its field takes is not sent: the field says which its limit is
function outOfRange(field) {
  if (field.type !== 'number' || !(field.validity.rangeUnderflow || field.validity.rangeOverflow)) return false;
  field.reportValidity();
  return true;
}

/** A change inside the page: true if it was one of this section's. */
export function change(event) {
  const target = event.target;
  if (target.closest('#engine-body') && outOfRange(target)) return true;
  if (target.name === 'engine-choice') { choose(target.value); return true; }
  if (target.id === 'engine-model') { save({ model: target.value || null }); return true; }
  if (target.id === 'engine-model-input') { save({ model: target.value.trim() || null }); return true; }
  if (target.id === 'engine-max-cost') {
    const value = number('engine-max-cost');
    if (value !== null) save({ max_cost_per_batch: value });
    else target.value = engine.limits?.max_cost_per_batch ?? '';        // there is always a cap: emptied, it stays as it was
    return true;
  }
  if (target.id === 'engine-max-items') {
    const value = number('engine-max-items');
    if (value !== null) save({ max_items_per_batch: Math.round(value) });
    else target.value = engine.limits?.max_items_per_batch ?? '';
    return true;
  }
  if (target.id === 'engine-price-input' || target.id === 'engine-price-output') {
    const input = number('engine-price-input'), output = number('engine-price-output');
    if (input === null && output === null) save({ prices: null });
    else if (input !== null && output !== null) save({ prices: { input, output } });
    return true;
  }
  return false;
}

/** A click inside the page: true if it was one of this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('[data-model]')) { save({ model: on('[data-model]').dataset.model }); return true; }
  if (on('[data-service]')) {
    const name = on('[data-service]').dataset.service;
    if (!name) { custom = true; draw(); $('#engine-url')?.focus(); return true; }
    custom = false;
    save(addressRequest(engine.presets[name], engine));
    return true;
  }
  if (on('#engine-test')) { test(); return true; }
  if (on('#engine-key-forget')) {
    forgetEngineKey().then(described => { changed(described); draw(); metersChanged(); toast(t('ai.key.forgotten')); }).catch(error => say(failure(error), 'error'));
    return true;
  }
  return false;
}

/** A form of this section sent: true if it was one of them. */
export function submit(form) {
  if (form.id === 'form-engine-url') {
    const url = $('#engine-url').value.trim();
    if (url) save(addressRequest(url, engine)).then(saved => { if (saved) custom = false; });
    return true;
  }
  if (form.id === 'form-engine-key') {
    const input = $('#engine-key'), key = input.value.trim();
    if (!key) { input.focus(); return true; }
    forgetTest();           // one key in place of another does not change what the server describes
    save({ api_key: key }).then(saved => {
      if (!saved) return;
      for (const each of [input, $('#engine-key')]) if (each) each.value = '';       // the field may have been drawn again
      toast(t('ai.key.saved_toast'));
    });
    return true;
  }
  return false;
}
