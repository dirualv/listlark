// The minimum salary of the settings, and what is done with the offers that do not say a salary (Settings › Search).
// Nothing here touches the page: postings.js asks it where each offer goes, and the settings use it to read and
// write what they keep (`search.min_salary`, `search.without_salary` of GET /api/v1/settings).
//
// An offer is below the minimum only when that can be known for sure: its salary is a figure in the same currency
// as the minimum, and the top of its range, brought to a year, does not reach the minimum brought to a year. A
// salary in another currency, one that is only a text, or one that only says where it starts ("from 50,000") is
// unknown and never hidden. An offer that says no salary at all is shown, marked "No salary" (most offers in many
// countries publish none); the settings may send those last, or hide them.
//
// A working year, to compare salaries paid by the month, the day or the hour: 12 months, 220 days, 1760 hours (and
// so 44 weeks of five days).

/** What is done with the offers that do not say a salary: shown (the default), shown after the rest, hidden. */
export const WITHOUT_SALARY = ['show', 'last', 'hide'];
/** What a minimum salary can be counted by. */
export const SALARY_PERIODS = ['year', 'month', 'day', 'hour'];
const PER_YEAR = { year: 1, month: 12, week: 44, day: 220, hour: 1760 };

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const currencyOf = value => typeof value === 'string' && /^[A-Za-z]{3}$/.test(value.trim()) ? value.trim().toUpperCase() : '';

/** `amount` paid every `period` ("year", "month", "day", "hour", "week"; "" is a year), over a year; NaN if the
 *  period is not one of those or the amount is not a figure. */
export function perYear(amount, period = 'year') {
  const factor = PER_YEAR[String(period ?? '').trim().toLowerCase() || 'year'];
  return Number.isFinite(amount) && factor ? amount * factor : NaN;
}

/** The minimum salary as the settings keep it, checked: { amount, currency, period }, or null for none. */
export function readMinimum(value) {
  if (!isObject(value)) return null;
  const currency = currencyOf(value.currency), period = SALARY_PERIODS.includes(value.period) ? value.period : 'year';
  return Number.isFinite(value.amount) && value.amount > 0 && currency ? { amount: value.amount, currency, period } : null;
}

/** What is done with the offers without a salary, checked ("show" unless the settings say otherwise). */
export function readPolicy(value) {
  return WITHOUT_SALARY.includes(value) ? value : 'show';
}

/** Does an offer say a salary at all (a figure, or the text the site published)? It is the same rule that writes
 *  "No salary" in the list (postings.salaryText). */
export function hasSalary(salary) {
  if (!isObject(salary)) return false;
  if (typeof salary.text === 'string') return salary.text.trim() !== '';
  return Number.isFinite(salary.min) && Number.isFinite(salary.max);
}

/** What an offer's salary says against the minimum: 'none' (it says no salary), 'unknown' (it cannot be compared:
 *  another currency, only a text, a period that is not known, how far it goes; or there is no minimum), 'below' or
 *  'meets'. */
export function salaryVerdict(offer, minimum) {
  const salary = offer?.salary;
  if (!hasSalary(salary)) return 'none';
  if (!minimum) return 'unknown';
  const top = Number.isFinite(salary.max) ? salary.max : salary.min;
  const yearly = perYear(top, salary.period), floor = perYear(minimum.amount, minimum.period);
  if (!Number.isFinite(yearly) || !Number.isFinite(floor) || currencyOf(salary.currency) !== minimum.currency) return 'unknown';
  if (yearly >= floor) return 'meets';
  return salary.only === 'min' ? 'unknown' : 'below';
}

/** What the settings send for a minimum typed in their form: { amount, currency, period }; null when the amount is
 *  left empty (no minimum); undefined when what was typed is not an amount. A dot or a comma before three figures
 *  separates thousands ("45.000", "45,000"); before any other number of them, decimals ("22,5"). */
export function minimumRequest(amountText, currency, period) {
  const typed = String(amountText ?? '').replace(/[\s\u00a0\u202f'’]/g, '').replace(/[.,](?=\d{3}(?!\d))/g, '').replace(',', '.');
  if (!typed) return null;
  const amount = Number(typed), code = currencyOf(currency);
  if (!Number.isFinite(amount) || amount <= 0 || !code || !SALARY_PERIODS.includes(period)) return undefined;
  return { amount: Math.round(amount * 100) / 100, currency: code, period };
}

/** The currencies the form of the minimum offers, the ones of the user's offers and the one already saved first. */
export const CURRENCIES = ['EUR', 'USD', 'GBP', 'CHF', 'CAD', 'AUD', 'NZD', 'SEK', 'NOK', 'DKK', 'PLN', 'CZK', 'HUF', 'RON', 'BGN',
  'MXN', 'BRL', 'ARS', 'CLP', 'COP', 'PEN', 'UYU', 'INR', 'JPY', 'SGD', 'HKD', 'ILS', 'AED', 'ZAR'];

/** The currency the form starts with: the one saved, else the one most offers are paid in, else euros. */
export function startingCurrency(minimum, offers = []) {
  if (minimum?.currency) return minimum.currency;
  const counts = new Map();
  for (const offer of offers) {
    const code = hasSalary(offer?.salary) ? currencyOf(offer.salary.currency) : '';
    if (code) counts.set(code, (counts.get(code) || 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] || 'EUR';
}
