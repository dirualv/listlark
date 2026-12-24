// The settings the server keeps (GET /api/v1/settings) as the settings page and the welcome guide work with them:
// read with care, and turned back into what is sent (PUT /api/v1/settings, any part of the same shape). Nothing
// here touches the page.
//
//     search     { max_roles, max_age_hours, max_age_choices, min_salary, without_salary,
//                location: { mode, choices, summary } } (`max_roles`: how many target roles a sync looks for, at most)
//     sources    { boards, google_apify, linkedin_apify, email_alerts }: each { enabled, ready } (only those the
//                server names; `ready`: what it needs is saved, an Apify key or a mailbox)
//     personal   { fields: [{ label, value, display? }] }
//     excluded_companies  [{ name, reason }]: the server's own list
//     setup      { completed_at, show_welcome }
//     data_folder         where the data of this installation are kept, or ""
//     schedule   the automatic sync (see autosync.js), or null while the server says nothing of it
//
// Where the user can work is given as simple choices (`location.choices`: the country they live in, three kinds of
// remote work, and cities for on-site or hybrid work), or not at all (mode "any": every offer fits). They may also be
// rules written by hand in the settings file (mode "custom"): those are kept until the user replaces them.

import { companyKey, normalize } from './model.js';
import { readMinimum, readPolicy } from './salaryfilter.js';
import { readSchedule } from './autosync.js';

/** The sources of offers, in the order the settings show them. */
export const SOURCES = ['boards', 'google_apify', 'linkedin_apify', 'email_alerts'];
/** What each source needs before it can be switched on: null, or the connection that gives it. */
export const SOURCE_NEEDS = { boards: null, google_apify: 'apify', linkedin_apify: 'apify', email_alerts: 'mail' };
/** How old an offer may be, in hours, when the server does not list the choices itself. */
export const AGE_CHOICES = [24, 72, 168, 336, 720];
export const LOCATION_MODES = ['any', 'simple', 'custom'];
/** The regions a country belongs to (the server's table of countries, listlark/offers/places.py). */
export const REGIONS = ['europe', 'latin_america', 'north_america', 'asia_pacific', 'middle_east_africa'];
/** The steps of the welcome guide, in order. */
export const WELCOME_STEPS = ['welcome', 'search', 'sources', 'ai', 'ready'];

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const text = value => typeof value === 'string' ? value.trim() : '';
const countryCode = value => /^[A-Za-z]{2}$/.test(text(value)) ? text(value).toUpperCase() : '';
const positive = value => Number.isInteger(value) && value > 0 ? value : null;

/** A list of cities as it is kept: texts, trimmed, each once however it is written. */
export function cleanCities(list) {
  const kept = [];
  for (const city of Array.isArray(list) ? list : []) {
    const name = text(city).replace(/\s+/g, ' ');
    if (name && !kept.some(other => normalize(other) === normalize(name))) kept.push(name);
  }
  return kept;
}

/** The simple choices of where the user can work, checked; null if there are none. */
export function readChoices(value) {
  if (!isObject(value)) return null;
  return {
    country: countryCode(value.country),
    remote_home: value.remote_home === true, remote_region: value.remote_region === true, remote_world: value.remote_world === true,
    cities: cleanCities(value.cities),
  };
}

function readLocation(value) {
  const location = isObject(value) ? value : {};
  const summary = isObject(location.summary) ? {
    country: countryCode(location.summary.country), region: REGIONS.includes(location.summary.region) ? location.summary.region : '',
    cities: cleanCities(location.summary.cities),
    // how rules written by hand call the user's own places (their own words, or "" when they give none)
    home_label: text(location.summary.home_label), region_label: text(location.summary.region_label),
  } : null;
  return { mode: LOCATION_MODES.includes(location.mode) ? location.mode : null, choices: readChoices(location.choices), summary };
}

/** GET /api/v1/settings (or the part of it the page starts with), safe to work with. What is missing takes its
 *  default; a source the server does not name is left out. */
export function readSettings(payload) {
  const found = isObject(payload) ? payload : {}, search = isObject(found.search) ? found.search : {};
  const choices = (Array.isArray(search.max_age_choices) ? search.max_age_choices : []).map(positive).filter(Boolean);
  const sources = {};
  for (const name of SOURCES) {
    const source = found.sources?.[name];
    if (isObject(source)) sources[name] = { enabled: source.enabled === true, ready: source.ready === true };
  }
  const setup = isObject(found.setup) ? found.setup : {};
  return {
    search: {
      max_roles: positive(search.max_roles),
      max_age_hours: positive(search.max_age_hours),
      max_age_choices: choices.length ? choices : [...AGE_CHOICES],
      min_salary: readMinimum(search.min_salary),
      without_salary: readPolicy(search.without_salary),
      location: readLocation(search.location),
    },
    sources,
    personal: { fields: (Array.isArray(found.personal?.fields) ? found.personal.fields : []).filter(isObject)
      .filter(field => text(field.label) && text(field.value))
      .map(field => ({ label: text(field.label), value: text(field.value), ...(text(field.display) ? { display: text(field.display) } : {}) })) },
    excluded_companies: (Array.isArray(found.excluded_companies) ? found.excluded_companies : [])
      .map(entry => isObject(entry) ? entry : { name: entry }).filter(entry => companyKey(text(entry.name)))
      .map(entry => ({ name: text(entry.name), reason: text(entry.reason) })),
    setup: { completed_at: text(setup.completed_at) || null, show_welcome: setup.show_welcome === true },
    data_folder: text(found.data_folder),
    schedule: readSchedule(found.schedule),
  };
}

// ---------- how old an offer may be ----------

/** How a choice of age is said: { unit: "hours" | "days", count }. Whole days from two days up. */
export function ageChoice(value) {
  return value >= 48 && value % 24 === 0 ? { unit: 'days', count: value / 24 } : { unit: 'hours', count: value };
}

// ---------- where the user can work ----------

/** The choices the form starts with when there are none yet: remote from home and from the region. */
export function defaultChoices() {
  return { country: '', remote_home: true, remote_region: true, remote_world: false, cities: [] };
}

/** The simple choices that come closest to rules written by hand, from what the server says of them: the same
 *  country and cities, remote from home, and from the region when the rules name one. */
export function choicesFromSummary(summary) {
  return { ...defaultChoices(), country: countryCode(summary?.country), remote_region: !!summary?.region, cities: cleanCities(summary?.cities) };
}

/** What is sent for where the user can work: { mode: "any" } or { mode: "simple", choices }; null while the simple
 *  choices lack the country (nothing can be built without it). Rules written by hand are never sent. */
export function locationRequest(mode, choices) {
  if (mode === 'any') return { mode: 'any' };
  const clean = readChoices(choices);
  if (mode !== 'simple' || !clean?.country) return null;
  return { mode: 'simple', choices: clean };
}

/** The country of the list that was typed: by its name in the list (however it is written) or by its code. */
export function findCountry(countries, typed) {
  const wanted = normalize(typed).trim();
  if (!wanted) return null;
  const list = Array.isArray(countries) ? countries : [];
  return list.find(country => normalize(country.name).trim() === wanted) || list.find(country => country.code.toLowerCase() === wanted) || null;
}

/** The countries of GET /api/v1/countries, checked: [{ code, name, region }]. */
export function readCountries(payload) {
  return (Array.isArray(payload?.countries) ? payload.countries : []).filter(isObject)
    .map(country => ({ code: countryCode(country.code), name: text(country.name), region: REGIONS.includes(country.region) ? country.region : '' }))
    .filter(country => country.code && country.name);
}

/** Add a city to the list: { cities, added } (not added: empty, or already there however it is written). */
export function addCity(cities, typed) {
  const before = cleanCities(cities), after = cleanCities([...before, typed]);
  return { cities: after, added: after.length > before.length };
}

// ---------- the companies whose offers are not shown ----------

/** One list from the page's own (excluded from an offer: [{ name, since }]) and the server's (its settings:
 *  [{ name, reason }]): each company once, by its name, with where it is excluded. */
export function mergeExcluded(page, server) {
  const byKey = new Map();
  const entry = name => {
    const key = companyKey(name);
    if (!byKey.has(key)) byKey.set(key, { name, since: '', reason: '', inPage: false, inServer: false });
    return byKey.get(key);
  };
  for (const item of Array.isArray(page) ? page : []) if (companyKey(item?.name)) Object.assign(entry(item.name), { since: item.since || '', inPage: true });
  for (const item of Array.isArray(server) ? server : []) if (companyKey(item?.name)) Object.assign(entry(item.name), { reason: item.reason || '', inServer: true });
  return [...byKey.values()].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
}

/** The server's list without that company. */
export function withoutCompany(list, name) {
  const key = companyKey(name);
  return (Array.isArray(list) ? list : []).filter(entry => companyKey(entry.name) !== key);
}

// ---------- the user's own data ----------

/** The user's data as the rows of the form have them ([{ label, value, display }]): { fields, half }. `fields`:
 *  the complete rows (a row with nothing written is no row); `half`: the index of the first row that has only its
 *  name or only its value (-1 if none), which is not saved until it is complete. */
export function fieldsFromRows(rows) {
  const fields = [];
  let half = -1;
  (Array.isArray(rows) ? rows : []).forEach((row, index) => {
    const label = text(row?.label), value = text(row?.value), display = text(row?.display);
    if (label && value) fields.push({ label, value, ...(display ? { display } : {}) });
    else if ((label || value) && half < 0) half = index;
  });
  return { fields, half };
}

/** The list with one item moved `step` places (-1 up, 1 down); the same list if it cannot move. */
export function moveItem(list, index, step) {
  const to = index + step;
  if (index < 0 || index >= list.length || to < 0 || to >= list.length) return list;
  const moved = [...list];
  [moved[index], moved[to]] = [moved[to], moved[index]];
  return moved;
}

// ---------- the groups of the settings page and their addresses ----------

/** The groups of the settings page, in the order of its navigation. Each one has an address of its own,
 *  #settings/<group>; #settings alone is the first. */
export const SETTINGS_GROUPS = ['general', 'you', 'search', 'sources', 'ai', 'data'];

// The widgets of each group, by the id the page gives them: where the rest of the page sends the user ("Edit my
// details" goes to set-personal, a sync that needs the Apify token to set-apify…)
const GROUP_PARTS = {
  general: ['pref-language', 'pref-theme', 'pref-goal', 'set-shortcuts'],
  you: ['set-personal', 'set-cv', 'set-phrases', 'set-profile'],
  search: ['set-roles', 'set-location', 'set-salary', 'set-age', 'set-english'],
  sources: ['source-boards', 'set-mail', 'source-google', 'source-linkedin', 'source-apify', 'set-apify', 'set-schedule', 'set-sites', 'set-excluded', 'sources-last'],
  ai: ['set-engine', 'set-meters', 'set-replies'],
  data: ['set-data', 'set-about', 'set-welcome'],
};

/** The group an address of the settings page names (what follows "settings/"): one of SETTINGS_GROUPS, however it
 *  is written; none, or one it does not know, is the first. */
export function settingsGroup(name) {
  const wanted = typeof name === 'string' ? name.trim().toLowerCase() : '';
  return SETTINGS_GROUPS.includes(wanted) ? wanted : SETTINGS_GROUPS[0];
}

/** The address of a group of the settings page, without its "#": "settings/search". */
export function settingsAddress(group) {
  return `settings/${settingsGroup(group)}`;
}

/** Where a way into the settings leads: { group, part }. `target`: a group ("search"), or the id of one of its widgets
 *  ("set-salary", then `part` is that id, to bring into view). Anything else, or nothing, is the top of the first
 *  group. */
export function settingsTarget(target) {
  const wanted = typeof target === 'string' ? target.trim() : '';
  if (SETTINGS_GROUPS.includes(wanted)) return { group: wanted, part: '' };
  const group = SETTINGS_GROUPS.find(each => GROUP_PARTS[each].includes(wanted));
  return group ? { group, part: wanted } : { group: SETTINGS_GROUPS[0], part: '' };
}

/** The ids of the widgets of a group (for whoever checks that every way in leads somewhere). */
export function groupParts(group) {
  return [...(GROUP_PARTS[settingsGroup(group)] || [])];
}
