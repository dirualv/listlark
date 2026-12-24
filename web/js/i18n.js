// Every word the page shows comes from here: t('key', { name: value }).
//
// A catalogue (i18n/<language>.js) maps keys to texts. A text may have named places, "{company}", and a key may have
// one text per plural form of the language, chosen by the parameter `count` with Intl.PluralRules:
//
//     'chart.week.sent': { one: '{count} candidatura', other: '{count} candidaturas' }
//
// A form named `zero`, if a key has one, is used when count is exactly 0 ("ninguna esta semana"). Numbers given as
// parameters are written the way the language writes them. Sentences are never put together from pieces: what
// changes inside a sentence is a parameter, so every language can order its words as it needs.
//
// A text may carry simple markup (<b>, <kbd>, <small>): those keys are read with tHtml(), which escapes the
// parameters and returns markup for html`…` (see html.js). t() returns plain text.
//
// To add a language: copy i18n/es.js (the complete one), translate the texts keeping the keys, import it below and
// add it to CATALOGUES and LANGUAGE_NAMES (and its file to the modulepreload links of index.html). A key that a
// catalogue lacks is shown in Spanish; tests/js/i18n.test.js checks that none lacks any.
//
// Which language is used: the one of the settings; else the first of the browser's that has a catalogue; else
// English.

import de from './i18n/de.js';
import en from './i18n/en.js';
import es from './i18n/es.js';
import { SafeHtml, esc } from './html.js';

// In the order the list of the settings shows them: by their own names
const CATALOGUES = { de, en, es };
/** Each language under its own name, for the list in the settings. */
export const LANGUAGE_NAMES = { de: 'Deutsch', en: 'English', es: 'Español' };
const COMPLETE = 'es';
const DEFAULT = 'en';

let current = COMPLETE;
let currentLocale = COMPLETE;
const warned = new Set();
const rules = {};
const numberFormats = {};

function base(tag) {
  return String(tag).toLowerCase().split(/[-_]/)[0];
}

function valid(tag) {
  try { return typeof tag === 'string' && tag !== '' && Intl.getCanonicalLocales(tag).length === 1; } catch { return false; }
}

/** The language to use, given the one of the settings ("" or nothing: no choice made) and the browser's list. */
export function pickLanguage(setting, preferred = []) {
  for (const tag of [setting, ...preferred, DEFAULT]) {
    if (valid(tag) && CATALOGUES[base(tag)]) return base(tag);
  }
  return COMPLETE;
}

/** How dates and numbers are written: as the user's browser does for that language (es-MX, de-AT…) if it says so,
 *  and otherwise as the language does in general. */
export function pickLocale(language, preferred = []) {
  return preferred.find(tag => valid(tag) && base(tag) === language) || language;
}

function browserLanguages() {
  const browser = globalThis.navigator;
  return browser?.languages?.length ? [...browser.languages] : browser?.language ? [browser.language] : [];
}

/** Use the language of the settings (or, without one, the browser's). Returns the language now in use.
 *  `locale` forces how dates and numbers are written (the tests do that). */
export function setLanguage(setting, locale) {
  const preferred = browserLanguages();
  current = pickLanguage(setting, preferred);
  currentLocale = valid(locale) ? locale : pickLocale(current, preferred);
  return current;
}

export function language() { return current; }
export function locale() { return currentLocale; }
export function languages() {
  return Object.keys(CATALOGUES).map(code => ({ code, name: LANGUAGE_NAMES[code] || code }));
}

/** The text of a key (one without places or plural forms) in every language, to recognise what the page wrote in one
 *  of them before the user chose another. */
export function inEveryLanguage(key) {
  return Object.values(CATALOGUES).map(catalogue => catalogue[key]).filter(text => typeof text === 'string');
}

function pluralRules(code) {
  return rules[code] || (rules[code] = new Intl.PluralRules(code));
}

/** The text of a key before its places are filled in: the plural form that `params.count` asks for, if it has
 *  several. An unknown key gives the key itself, so the gap is seen. */
function lookup(key, params) {
  const code = key in CATALOGUES[current] ? current : COMPLETE;
  const entry = CATALOGUES[code][key];
  if (entry === undefined) {
    if (!warned.has(key)) { warned.add(key); console.warn(`i18n: no text for "${key}"`); }
    return key;
  }
  if (typeof entry === 'string') return entry;
  const count = Number(params?.count);
  if (count === 0 && typeof entry.zero === 'string') return entry.zero;
  return entry[pluralRules(code).select(Number.isFinite(count) ? count : 0)] ?? entry.other ?? key;
}

function written(value) {
  if (typeof value !== 'number') return String(value ?? '');
  const format = numberFormats[currentLocale] || (numberFormats[currentLocale] = new Intl.NumberFormat(currentLocale, { maximumFractionDigits: 1 }));
  return format.format(value);
}

function fill(text, params, convert) {
  if (!params) return text;
  return text.replace(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g, (place, name) => name in params ? convert(params[name]) : place);
}

/** The text of `key` in the language in use, with its places filled in. Plain text. */
export function t(key, params) {
  return fill(lookup(key, params), params, written);
}

/** The same for a key whose text carries markup: the parameters are escaped, the markup of the catalogue is kept.
 *  `shown`: markup to write in the place of some parameters (a figure in its own element); the plural form still
 *  follows the parameter. */
export function tHtml(key, params, shown) {
  return new SafeHtml(fill(lookup(key, params), shown ? { ...params, ...shown } : params, value => value instanceof SafeHtml ? value.text : esc(written(value))));
}
