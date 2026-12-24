// What the page knows about the AI, as data: the engines that can be chosen and how they are called, the services an
// OpenAI-compatible engine can be pointed at, what was used each month, the CV as a file to send, the profile as its
// form edits it, the personal criteria, and which meters the list of offers shows.
//
// Nothing here touches the page or asks the server: every function takes what it needs and returns data (the few
// words it gives come from the catalogue, in the language in use). The server's side is listlark/ai, listlark/profile
// and listlark/scoring; the shapes it answers with are in listlark/server/payloads_v1.py and api_ai_v1.py.

import { t } from './i18n.js';

/** The five choices of the settings: two subscriptions, two APIs paid per use, and any other service that speaks
 *  OpenAI's language (a model on this computer, Gemini, OpenRouter…). "openai" and "compatible" are both the engine
 *  "openai_compatible": the first one at OpenAI's own address. */
export const CHOICES = ['claude_code', 'codex', 'anthropic', 'openai', 'compatible'];

/** What each choice costs: "subscription" (the user's plan), "pay_per_use" or "depends" (on the service). */
export const CHOICE_BILLING = { claude_code: 'subscription', codex: 'subscription', anthropic: 'pay_per_use', openai: 'pay_per_use', compatible: 'depends' };

/** The services the server offers as starting points (GET /api/v1/ai/engine, `presets`), by their code. Names, not
 *  words: they are written the same in every language. */
export const SERVICE_NAMES = { openai: 'OpenAI', gemini: 'Gemini', openrouter: 'OpenRouter', ollama: 'Ollama', lm_studio: 'LM Studio' };
const PRODUCT_NAMES = { claude_code: 'Claude Code', codex: 'Codex', anthropic: 'Anthropic' };

/** The programs an engine runs on this computer: how to install them and how to sign in, to be copied into a
 *  terminal (the server only gives the command of a missing Python package). */
const onWindows = /Windows/.test(globalThis.navigator?.userAgent || '');
export const COMMANDS = {
  claude_code: { install: onWindows ? 'irm https://claude.ai/install.ps1 | iex' : 'curl -fsSL https://claude.ai/install.sh | bash', login: 'claude auth login' },
  codex: { install: '', login: 'codex login' },
};

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const text = value => typeof value === 'string' ? value : '';
const texts = value => (Array.isArray(value) ? value : []).filter(item => typeof item === 'string');

// ---------- engines and services ----------

/** The same address however it is written: without a final "/", the scheme and host in lower case. */
export function addressKey(url) {
  const plain = text(url).trim().replace(/\/+$/, '');
  try {
    const parsed = new URL(plain);
    return `${parsed.protocol}//${parsed.host}${parsed.pathname.replace(/\/+$/, '')}`.toLowerCase();
  } catch { return plain.toLowerCase(); }
}

/** The preset an address is (its code), or "" for any other address. */
export function presetOf(baseUrl, presets) {
  if (!text(baseUrl).trim()) return '';
  const key = addressKey(baseUrl);
  return Object.entries(isObject(presets) ? presets : {}).find(([, url]) => addressKey(url) === key)?.[0] || '';
}

/** "host:port" of an address, to name a service that is not one of the presets; "" if it is not an address. */
export function hostOf(url) {
  try { return new URL(text(url).trim()).host; } catch { return ''; }
}

/** Which of the five choices the settings are (GET /api/v1/ai/engine); "" when no engine is chosen. */
export function choiceOf(engine) {
  const kind = isObject(engine) ? engine.engine : null;
  if (kind !== 'openai_compatible') return CHOICES.includes(kind) ? kind : '';
  return presetOf(engine.base_url, engine.presets) === 'openai' ? 'openai' : 'compatible';
}

/** What to send (PUT /api/v1/ai/engine) to make a choice. Another compatible service starts where it was, or on a
 *  model of this computer (Ollama): nothing leaves it until the user points it elsewhere. A compatible service at
 *  another address starts without a model: the one chosen for the address before is not one this service has. */
export function choiceRequest(choice, engine) {
  const presets = isObject(engine?.presets) ? engine.presets : {};
  const at = url => ({ engine: 'openai_compatible', base_url: url || null, ...(addressKey(url) === addressKey(engine?.base_url) ? {} : { model: null }) });
  if (choice === 'openai') return at(presets.openai);
  if (choice === 'compatible') return at(engine?.base_url && presetOf(engine.base_url, presets) !== 'openai' ? engine.base_url : presets.ollama);
  return { engine: choice };
}

/** What to send, one after another, to undo a choice (`engine`: the settings before it). There is one compatible service
 *  at a time, so choosing OpenAI or another one loses the address, the model and the prices of the one there was: they
 *  go back first, and then the engine in use, if it was another. */
export function undoRequests(choice, engine) {
  const service = { engine: 'openai_compatible', base_url: engine.base_url, model: engineSummary(engine, 'openai_compatible')?.chosen_model || null, prices: engine.prices?.custom || null };
  const back = { engine: engine.engine };
  if (choice !== 'openai' && choice !== 'compatible') return [back];
  return engine.engine === 'openai_compatible' ? [service] : [service, back];
}

/** What to send to point a compatible service at another address: without the model of the one before. */
export function addressRequest(url, engine) {
  return addressKey(url) === addressKey(engine?.base_url) ? { base_url: url } : { base_url: url, model: null };
}

// The engine the settings have, so that an error can name it: which compatible service it is pointed at
let known = { kind: null, baseUrl: null, presets: {} };

/** Note down the engine settings the server described, for engineName(). */
export function rememberEngine(engine) {
  if (!isObject(engine)) return;
  known = { kind: engine.engine || null, baseUrl: engine.base_url || null, presets: isObject(engine.presets) ? engine.presets : {} };
}

/** How the page calls an engine: "Claude Code", "Codex", "Anthropic"; an OpenAI-compatible one by its service
 *  ("Ollama", "OpenAI"…) or, if it is none of those, by its host. `baseUrl`: the address of a compatible service (by
 *  default the one of the settings). A name, used as one in every sentence. */
export function engineName(kind, baseUrl) {
  if (PRODUCT_NAMES[kind]) return PRODUCT_NAMES[kind];
  if (kind === 'openai_compatible') {
    const url = baseUrl === undefined ? known.baseUrl : baseUrl;
    return SERVICE_NAMES[presetOf(url, known.presets)] || hostOf(url) || t('ai.engine.compatible_name');
  }
  return kind ? String(kind) : t('ai.engine.compatible_name');
}

/** The name of the engine of the settings (GET /api/v1/ai/engine); "" when none is chosen. */
export function chosenName(engine) {
  return isObject(engine) && engine.engine ? engineName(engine.engine, engine.base_url ?? null) : '';
}

/** The summary of one engine in the settings (`engines` of GET /api/v1/ai/engine), or null. */
export function engineSummary(engine, kind) {
  return (Array.isArray(engine?.engines) ? engine.engines : []).find(entry => isObject(entry) && entry.kind === kind) || null;
}

/** Whether an engine that is set up may still lack a key: the server knows of none, but the API of Anthropic can use a
 *  sign-in instead, and a service of the user's own may need none. Only the connection test can tell. */
export function mayLackKey(engine) {
  return engine?.ready === true && engineSummary(engine, engine.engine)?.needs_key === true && !engine.key_source;
}

/** The models to offer for an engine: [{ value, isDefault }], the default first ("" stands for it when the engine
 *  has a list), or [] when any name goes (Codex, a compatible service: typed, or picked from what the test found). */
export function modelChoices(summary) {
  const models = texts(summary?.models);
  return models.map((model, index) => ({ value: index === 0 ? '' : model, model, isDefault: index === 0 }));
}

// ---------- what was used ----------

const COUNTS = ['input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens', 'searches', 'requests'];

/** What the engines used in one month ("2026-12") of GET /api/v1/ai/usage: { lines, total }. Each line, and the
 *  total: { kind, model, requests, tokens (input, cached included, and output), searches, cost (dollars, or null when
 *  no price was known for any of it), priced (every part of it had a price) }. */
export function monthUsage(usage, month) {
  const entries = isObject(usage?.months?.[month]) ? usage.months[month] : {};
  const sum = (into, entry) => {
    const count = name => Number.isFinite(entry[name]) && entry[name] > 0 ? entry[name] : 0;
    into.requests += count('requests');
    into.tokens += count('input_tokens') + count('cache_read_tokens') + count('cache_write_tokens') + count('output_tokens');
    into.searches += count('searches');
    if (Number.isFinite(entry.cost)) into.cost = (into.cost ?? 0) + entry.cost;
    else if (COUNTS.some(name => count(name))) into.priced = false;
    return into;
  };
  const blank = () => ({ requests: 0, tokens: 0, searches: 0, cost: null, priced: true });
  const lines = Object.entries(entries).filter(([, entry]) => isObject(entry)).map(([key, entry]) => {
    const [kind, ...model] = key.split(':');
    return { kind, model: model.join(':'), ...sum(blank(), entry) };
  }).sort((a, b) => b.requests - a.requests);
  const total = lines.reduce((into, line) => {
    sum(into, { requests: line.requests, input_tokens: line.tokens, searches: line.searches, ...(line.cost === null ? {} : { cost: line.cost }) });
    if (!line.priced) into.priced = false;
    return into;
  }, blank());
  return { lines, total };
}

/** The month of a moment, as the server keys it: "2026-12". */
export function monthOf(now = new Date()) {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

// ---------- the CV ----------

/** The largest CV the server takes. */
export const CV_MAX_BYTES = 10 * 1024 * 1024;
const WORD = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const CV_TYPES = { pdf: 'application/pdf', docx: WORD, txt: 'text/plain', md: 'text/markdown' };

/** The type to send a CV file with (PUT /api/v1/cv): the one the browser gives if the server takes it, otherwise the
 *  one of its extension; "" for a file that is none of a PDF, a Word document (.docx) or a text. */
export function cvContentType(name, type = '') {
  const given = text(type).split(';')[0].trim().toLowerCase();
  if (Object.values(CV_TYPES).includes(given)) return given;
  const extension = text(name).toLowerCase().match(/\.([a-z0-9]+)$/)?.[1];
  return CV_TYPES[extension] || '';
}

// ---------- the profile ----------

/** The levels of experience a profile can say, in order. */
export const SENIORITY = ['entry', 'junior', 'mid', 'senior', 'lead', 'executive'];
/** What the server takes for each part of a profile (listlark/profile/profile.py): texts by their length, lists by
 *  how many lines and how long each one, entries by how many and the length of each field. */
export const PROFILE_TEXTS = { headline: 200, summary: 1200, notes: 4000 };
export const PROFILE_LISTS = { skills: [40, 80], sectors: [15, 80], wants: [10, 200], avoids: [10, 200], locations: [10, 120] };
export const PROFILE_ENTRIES = {
  experience: [12, { role: 120, organisation: 120, period: 60, summary: 400 }],
  languages: [10, { language: 40, level: 40 }],
};
export const MAX_YEARS = 70;

/** A profile with every part, from whatever the server sent (null: an empty one). */
export function readProfile(profile) {
  const given = isObject(profile) ? profile : {};
  const out = {};
  for (const name of Object.keys(PROFILE_TEXTS)) out[name] = text(given[name]);
  for (const name of Object.keys(PROFILE_LISTS)) out[name] = texts(given[name]);
  for (const [name, [, fields]] of Object.entries(PROFILE_ENTRIES)) {
    out[name] = (Array.isArray(given[name]) ? given[name] : []).filter(isObject)
      .map(entry => Object.fromEntries(Object.keys(fields).map(field => [field, text(entry[field])])));
  }
  out.seniority = SENIORITY.includes(given.seniority) ? given.seniority : '';
  out.years_experience = Number.isInteger(given.years_experience) ? given.years_experience : null;
  return out;
}

/** The lines of a box where a list is written one item per line: trimmed, without empty ones, each once whatever
 *  its case. */
export function linesOf(value) {
  const seen = new Set();
  return text(value).split('\n').map(line => line.replace(/\s+/g, ' ').trim()).filter(line => {
    const key = line.toLowerCase();
    if (!line || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** The profile as the form holds it, ready to send: `form` has the texts, the lists as one box each (a line per
 *  item), the entries as lists of their fields, the level and the years as typed. Entries with nothing in them are
 *  left out. */
export function profileFromForm(form) {
  const out = {};
  for (const name of Object.keys(PROFILE_TEXTS)) out[name] = name === 'notes' ? text(form[name]).trim() : text(form[name]).replace(/\s+/g, ' ').trim();
  for (const name of Object.keys(PROFILE_LISTS)) out[name] = linesOf(form[name]);
  for (const [name, [, fields]] of Object.entries(PROFILE_ENTRIES)) {
    out[name] = (Array.isArray(form[name]) ? form[name] : [])
      .map(entry => Object.fromEntries(Object.keys(fields).map(field => [field, text(entry?.[field]).replace(/\s+/g, ' ').trim()])))
      .filter(entry => Object.values(entry).some(Boolean));
  }
  out.seniority = SENIORITY.includes(form.seniority) ? form.seniority : '';
  const years = text(String(form.years_experience ?? '')).trim();
  out.years_experience = years === '' ? null : Number(years);
  return out;
}

/** The first part of a profile the server would refuse, as the page can say it before sending: { field (the name
 *  of the part, as the server names it: "skills", "experience[2].role"…), kind: "length" | "count" | "years",
 *  max }; null if there is none. */
export function profileProblem(profile) {
  for (const [name, max] of Object.entries(PROFILE_TEXTS)) {
    if (profile[name].length > max) return { field: name, kind: 'length', max };
  }
  for (const [name, [count, max]] of Object.entries(PROFILE_LISTS)) {
    if (profile[name].length > count) return { field: name, kind: 'count', max: count };
    const long = profile[name].findIndex(item => item.length > max);
    if (long >= 0) return { field: `${name}[${long}]`, kind: 'length', max };
  }
  for (const [name, [count, fields]] of Object.entries(PROFILE_ENTRIES)) {
    if (profile[name].length > count) return { field: name, kind: 'count', max: count };
    for (const [index, entry] of profile[name].entries()) {
      for (const [field, max] of Object.entries(fields)) {
        if (entry[field].length > max) return { field: `${name}[${index}].${field}`, kind: 'length', max };
      }
    }
  }
  const years = profile.years_experience;
  if (years !== null && !(Number.isInteger(years) && years >= 0 && years <= MAX_YEARS)) return { field: 'years_experience', kind: 'years', max: MAX_YEARS };
  return null;
}

// ---------- the personal criteria ----------

/** How long the name and the description of a criterion may be, and how many there may be (the server says the
 *  last one too: `max_criteria`). */
export const CRITERION_NAME = 60, CRITERION_DESCRIPTION = 1000, MAX_CRITERIA = 10;

/** A new criterion, from a template ({ id, name, description }) or blank. Switched off until the user says so. */
export function newCriterion(template = null) {
  return template
    ? { id: null, name: text(template.name), description: text(template.description), enabled: false, visible: true, template: template.id }
    : { id: null, name: '', description: '', enabled: false, visible: true };
}

/** Has a criterion what the server needs to keep it: a name and a description, neither too long? */
export function criterionReady(criterion) {
  const name = text(criterion?.name).trim(), description = text(criterion?.description).trim();
  return !!name && name.length <= CRITERION_NAME && !!description && description.length <= CRITERION_DESCRIPTION;
}

/** The criteria as they are sent (PUT /api/v1/meters, `criteria`): the ones that are ready, with what each one
 *  carries (the template it was started from is kept as it came). */
export function criteriaToSend(criteria) {
  return criteria.filter(criterionReady).map(criterion => ({
    id: criterion.id || null, name: criterion.name.replace(/\s+/g, ' ').trim(), description: criterion.description.trim(),
    enabled: criterion.enabled === true, visible: criterion.visible !== false,
    ...(criterion.template ? { template: criterion.template } : {}),
  }));
}

// ---------- what the list of offers shows ----------

/** Which meters the list of offers shows, from GET /api/v1/meters (null while it is not known: the fit, the
 *  reputation and the salaries): { fit, reputation, salary (the estimates of what offers that publish no
 *  salary pay), criteria: the criteria shown in the detail of an offer, criterion: the one with a column (the first of
 *  them), or null }. A criterion is shown if it is visible and is either switched on
 *  or has something to show. */
export function shownMeters(meters, offers = []) {
  if (!isObject(meters)) return { fit: true, reputation: true, salary: true, criteria: [], criterion: null };
  const visible = (name, flag = 'visible') => meters.meters?.[name]?.[flag] !== false;
  const criteria = (Array.isArray(meters.criteria) ? meters.criteria : []).filter(criterion => isObject(criterion) && criterion.id
    && criterion.visible !== false && (criterion.enabled === true || offers.some(offer => isObject(offer.criteria?.[criterion.id]))));
  return { fit: visible('fit'), reputation: visible('reputation'), salary: visible('salary'), criteria, criterion: criteria[0] || null };
}

/** What a criterion said of an offer: { score, level (0 low, 1 medium, 2 high), explanation, outdated, assessed_at,
 *  language }, or null. */
export function criterionResult(offer, criterion) {
  const found = offer.criteria?.[criterion.id];
  if (!isObject(found) || !Number.isFinite(found.score)) return null;
  const level = { low: 0, medium: 1, high: 2 }[found.level] ?? (found.score >= 60 ? 2 : found.score >= 35 ? 1 : 0);
  return { score: found.score, level, explanation: text(found.explanation), outdated: texts(found.outdated),
    assessed_at: found.assessed_at || null, language: found.language || null };
}
