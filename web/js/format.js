// Dates, numbers and "how long ago", written by Intl the way the language in use writes them.
//
// Days are the texts the page stores ("2031-03-04", see dates.js). Nothing here knows a word of any language: the
// names of months and days, the decimal comma, "ayer" or "yesterday" all come from the browser.

import { language, locale } from './i18n.js';
import { daysBetween, localDay, toDate } from './dates.js';

const cache = new Map();

/** One Intl object per locale and set of options: making them is slow, and the lists make hundreds of calls. */
function intl(Kind, options = {}) {
  const key = `${Kind.name}|${locale()}|${JSON.stringify(options)}`;
  if (!cache.has(key)) cache.set(key, new Kind(locale(), options));
  return cache.get(key);
}

/** 8.5 → "8,5": at most one decimal. */
export function number(value, options = { maximumFractionDigits: 1 }) {
  return intl(Intl.NumberFormat, options).format(value);
}

/** The short signs that several currencies share, and the ones that some country writes with just that sign. */
const SHARED_SIGNS = {
  $: ['USD', 'ARS', 'AUD', 'BBD', 'BMD', 'BSD', 'BZD', 'CAD', 'CLP', 'COP', 'CUP', 'FJD', 'GYD', 'JMD', 'KYD', 'LRD', 'MXN',
    'NAD', 'NZD', 'SBD', 'SGD', 'TTD', 'UYU', 'XCD'],
  '£': ['GBP', 'FKP', 'GIP', 'SHP', 'SSP'], '¥': ['JPY'], '₩': ['KRW'], '₱': ['PHP'], kr: [], Kr: [], Rs: [], L: [], K: [],
};
const signOf = format => format.formatToParts(0).find(part => part.type === 'currency')?.value;

/** The currency that is written with just a shared sign: the country's own ("$" is the Canadian dollar in Canada) or,
 *  where none of them is, the first. */
function ownerOf(sign) {
  const key = `${sign}|${locale()}`, sharing = SHARED_SIGNS[sign];
  const symbol = currency => signOf(intl(Intl.NumberFormat, { style: 'currency', currency }));
  if (!cache.has(key)) cache.set(key, sharing.find(code => symbol(code) === sign) ?? sharing[0]);
  return cache.get(key);
}

/** The format of the amounts of a currency (its code): with its short sign ("€", "$") or, when others share it, with
 *  the one that says whose it is ("CA$" or "CAD", "SEK"). */
function currencyFormat(code, options = {}) {
  const format = currencyDisplay => intl(Intl.NumberFormat, { style: 'currency', currency: code, currencyDisplay, ...options });
  const short = format('narrowSymbol'), sign = signOf(short);
  return !SHARED_SIGNS[sign] || ownerOf(sign) === code ? short : format('symbol');
}

/** The sign of a currency as the language writes it: "EUR" → "€", "USD" → "$", "CAD" → "CA$". What is not a currency
 *  code (a sign already, or nothing) is given back as it is. */
export function currencySymbol(code) {
  const text = String(code ?? '').trim();
  if (!/^[A-Za-z]{3}$/.test(text)) return text;
  try { return signOf(currencyFormat(text.toUpperCase())) || text; } catch { return text; }
}

/** An amount of money: "1,37 $", "40.000 €". Without a currency code, the figure followed by whatever sign there is. */
export function money(amount, currency, maximumFractionDigits = 2) {
  const code = String(currency ?? '').trim();
  if (/^[A-Za-z]{3}$/.test(code)) {
    try {
      return currencyFormat(code.toUpperCase(), { minimumFractionDigits: 0, maximumFractionDigits }).format(amount);
    } catch { /* not a currency the browser knows: written below */ }
  }
  return [number(amount, { maximumFractionDigits }), code].filter(Boolean).join(' ');
}

/** The share `part` is of `total` as a whole number of percent: 0 when there is no total. */
export function pct(part, total) {
  return total ? Math.round(100 * part / total) : 0;
}

/** { value: "17", unit: "%" }, to write the figure big and its unit small. */
export function percentParts(part, total) {
  return figureParts(intl(Intl.NumberFormat, { style: 'percent', maximumFractionDigits: 0 }).formatToParts(pct(part, total) / 100));
}

/** "63 %", as the language writes it. */
export function percent(part, total) {
  return intl(Intl.NumberFormat, { style: 'percent', maximumFractionDigits: 0 }).format(pct(part, total) / 100);
}

/** { value: "16", unit: "días" } for a number of days. */
export function daysParts(count) {
  return figureParts(intl(Intl.NumberFormat, { style: 'unit', unit: 'day', unitDisplay: 'long', maximumFractionDigits: 1 }).formatToParts(count));
}

// The figure and the unit of a formatted number, each on its side, whatever order the language puts them in
function figureParts(parts) {
  const isFigure = p => ['integer', 'decimal', 'fraction', 'group', 'minusSign'].includes(p.type);
  const value = parts.filter(isFigure).map(p => p.value).join('');
  const unit = parts.filter(p => !isFigure(p) && p.type !== 'literal').map(p => p.value).join('');
  return { value, unit, unitFirst: parts.findIndex(p => !isFigure(p) && p.type !== 'literal') < parts.findIndex(isFigure) };
}

/** "16 dic"; with the year when it is not the year of `reference` (a day too). */
export function shortDate(day, reference) {
  const date = toDate(day);
  if (Number.isNaN(date.getTime())) return '';
  const otherYear = reference && String(reference).slice(0, 4) !== String(day).slice(0, 4);
  return intl(Intl.DateTimeFormat, { day: 'numeric', month: 'short', ...(otherYear ? { year: 'numeric' } : {}) }).format(date);
}

/** "miércoles, 16 de diciembre" */
export function longDate(day) {
  const date = toDate(day);
  return Number.isNaN(date.getTime()) ? '' : intl(Intl.DateTimeFormat, { weekday: 'long', day: 'numeric', month: 'long' }).format(date);
}

/** "mié", "Wed", "Mi.": the day of the week of a day, short. */
export function weekdayShort(day) {
  const date = toDate(day);
  return Number.isNaN(date.getTime()) ? '' : intl(Intl.DateTimeFormat, { weekday: 'short' }).format(date);
}

/** A time of the day as the language writes it: "9:05", in English "9:05 AM". `time`: "HH:MM". */
export function clock(time) {
  const found = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(String(time ?? ''));
  return found ? intl(Intl.DateTimeFormat, { hour: 'numeric', minute: '2-digit' }).format(new Date(2024, 0, 1, +found[1], +found[2])) : '';
}

/** A moment's time of the day on this computer's clock, as the language writes it ("8:00"). */
export function momentClock(moment) {
  const date = new Date(moment);
  return Number.isNaN(date.getTime()) ? '' : intl(Intl.DateTimeFormat, { hour: 'numeric', minute: '2-digit' }).format(date);
}

/** How long something lasts: "45 min", "1 h", "1,5 h". */
export function duration(minutes) {
  if (minutes < 60) return intl(Intl.NumberFormat, { style: 'unit', unit: 'minute', unitDisplay: 'short' }).format(minutes);
  return intl(Intl.NumberFormat, { style: 'unit', unit: 'hour', unitDisplay: 'short', maximumFractionDigits: 2 }).format(minutes / 60);
}

/** "dic" */
export function monthName(day) {
  return intl(Intl.DateTimeFormat, { month: 'short' }).format(toDate(day));
}

/** The seven days of the week by their initial, from Monday: L M X J V S D. */
export function weekdayInitials() {
  const format = intl(Intl.DateTimeFormat, { weekday: 'narrow' });
  return Array.from({ length: 7 }, (_, i) => format.format(new Date(2024, 0, 1 + i, 12)));     // 2024-01-01 was a Monday
}

/** A day seen from another one: "hoy", "ayer", "hace 3 días", "dentro de 2 días". */
export function relativeDay(day, reference) {
  const offset = daysBetween(reference, day);
  return Number.isNaN(offset) ? '' : intl(Intl.RelativeTimeFormat, { numeric: 'auto' }).format(offset, 'day');
}

/** A moment seen from now: "ahora", "hace 42 min", "hace 3 h" and, from 24 hours on, by its day: "ayer", "hace 5
 *  días". */
export function ago(moment, now = Date.now()) {
  const minutes = Math.round((new Date(moment).getTime() - now) / 60000);
  if (Number.isNaN(minutes)) return '';
  const format = intl(Intl.RelativeTimeFormat, { numeric: 'auto', style: 'short' });
  if (minutes === 0) return format.format(0, 'second');
  if (Math.abs(minutes) < 60) return format.format(minutes, 'minute');
  if (Math.abs(minutes) < 24 * 60) return format.format(Math.trunc(minutes / 60), 'hour');
  return relativeDay(localDay(moment), localDay(new Date(now)));
}

/** ["a", "b", "c"] → "a, b y c" */
export function list(items) {
  return intl(Intl.ListFormat, { style: 'long', type: 'conjunction' }).format(items);
}

/** ["a", "b"] → "a o b" */
export function either(items) {
  return intl(Intl.ListFormat, { style: 'long', type: 'disjunction' }).format(items);
}

/** Compares two texts as the language sorts them, taking "a", "A" and "á" for the same letter. */
export function compare(a, b) {
  return intl(Intl.Collator, { sensitivity: 'base', numeric: true }).compare(a, b);
}

/** The text with its first letter in upper case ("Sábado, 19 de diciembre" at the start of a line). */
export function capitalize(text) {
  const first = [...String(text)][0] || '';
  return first.toLocaleUpperCase(locale()) + String(text).slice(first.length);
}

// From what hour on each language says good morning, good afternoon and good evening
const GREETS_FROM = { en: [5, 12, 18], de: [5, 11, 18], es: [6, 13, 21] };

/** The part of the day a greeting is for at this hour (0 to 23): "morning", "afternoon" or "night". */
export function partOfDay(hour) {
  const [morning, afternoon, night] = GREETS_FROM[language()] || GREETS_FROM.en;
  return hour < morning || hour >= night ? 'night' : hour < afternoon ? 'morning' : 'afternoon';
}
