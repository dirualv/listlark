// Settings › Search: how old an offer may be, the minimum salary and what is done with the offers that say no salary,
// and whether only the offers written in English are shown. Sections of the settings page; the welcome guide shows
// the one of the salary.
//
// The age and the salary are the server's settings (PUT /api/v1/settings, `search`), saved the moment they change;
// the Offers screen follows them at once (see salaryfilter.js for how an offer is found below the minimum). Showing
// only offers in English is the filter the page keeps (state.js), the same as in "More filters".

import { html, render } from '../html.js';
import { t } from '../i18n.js';
import * as format from '../format.js';
import { feed } from '../feed.js';
import { CURRENCIES, SALARY_PERIODS, minimumRequest, startingCurrency } from '../salaryfilter.js';
import { ageChoice } from '../settingsmodel.js';
import { saveServerSettings, server } from '../serversettings.js';
import { data, setOnlyEnglish } from '../state.js';
import { $, icon, undoable } from '../ui.js';
import { mustWait } from '../press.js';
import { failure, keepFocus, sayIn } from './shared.js';

const PERIOD_NAMES = { year: 'salary.min.per.year', month: 'salary.min.per.month', day: 'salary.min.per.day', hour: 'salary.min.per.hour' };
const POLICY = [
  ['show', 'salary.without.show', 'salary.without.show.text'],
  ['last', 'salary.without.last', 'salary.without.last.text'],
  ['hide', 'salary.without.hide', 'salary.without.hide.text'],
];

let pick = null;            // { currency, period } chosen before an amount is typed

const search = () => server.settings.search;
const known = () => server.loaded;

// ---------- the sections ----------

/** How old an offer may be: the choices the server gives. */
export function ageSection() {
  return html`<section class="section" id="set-age"><h3>${t('age.title')}</h3><p>${t('age.text')}</p>
    <div class="seg wrap-seg" id="age-choices" role="group" aria-label="${t('age.title')}"></div><p class="said" id="age-said" role="status"></p></section>`;
}

/** The minimum salary and the offers without one (`guide`: the welcome guide words it as optional). */
export function salarySection({ guide = false } = {}) {
  return html`<section class="section" id="set-salary"><h3>${guide ? t('salary.min.title_optional') : t('salary.min.title')}</h3><p>${t('salary.min.text')}</p>
    <div class="sal-body" id="sal-body"><span class="none">${t('settings.sources.loading')}</span></div></section>`;
}

/** Only the offers written in English. */
export function englishSection() {
  return html`<section class="section" id="set-english"><h3>${t('english.title')}</h3><p>${t('english.text')}</p>
    <label class="check big"><input type="checkbox" id="set-english-only"><span><b>${t('english.only')}</b><span>${t('english.only.text')}</span></span></label></section>`;
}

/** Draw what the settings say now, keeping what is being typed. */
export function paint() {
  if (mustWait(paint)) return;
  const choices = $('#age-choices');
  if (choices) {
    const now = search().max_age_hours;
    keepFocus(choices, () => render(choices, known() || now ? html`${search().max_age_choices.map(hours => {
      const { unit, count } = ageChoice(hours), on = hours === now;
      return html`<button type="button" data-age="${hours}" class="${on ? 'on' : ''}" aria-pressed="${String(on)}">${t(unit === 'days' ? 'age.days' : 'age.hours', { count })}</button>`;
    })}` : html``));
  }
  const english = $('#set-english-only');
  if (english) english.checked = data.onlyEnglish;
  const body = $('#sal-body');
  if (body) keepFocus(body, () => render(body, salaryForm()));
}

function salaryForm() {
  const minimum = search().min_salary, policy = search().without_salary;
  const currency = minimum?.currency || pick?.currency || startingCurrency(null, feed.offers?.offers || []);
  const period = minimum?.period || pick?.period || 'year';
  const currencies = [...new Set([currency, ...CURRENCIES])];
  return html`<div class="sal-row">
      <label class="field-line"><span>${t('salary.min.amount')}</span><input class="in num" id="sal-amount" inputmode="decimal" autocomplete="off" value="${minimum ? String(minimum.amount) : ''}" placeholder="${t('salary.min.none')}"></label>
      <label class="field-line"><span>${t('salary.min.currency')}</span><span class="selw"><select class="in" id="sal-currency">${currencies.map(code => html`<option value="${code}"${code === currency ? html` selected` : ''}>${[...new Set([code, format.currencySymbol(code)])].join(' · ')}</option>`)}</select>${icon('down')}</span></label>
      <label class="field-line"><span>${t('salary.min.period')}</span><span class="selw"><select class="in" id="sal-period">${SALARY_PERIODS.map(each => html`<option value="${each}"${each === period ? html` selected` : ''}>${t(PERIOD_NAMES[each])}</option>`)}</select>${icon('down')}</span></label>
      ${minimum ? html`<button type="button" class="btn sm quiet" id="sal-clear">${t('salary.min.clear')}</button>` : ''}</div>
    <p class="said" id="sal-said" role="status"></p>
    <h4 class="sub-h">${t('salary.without.title')}</h4><p class="sub-p">${t('salary.without.text')}</p>
    <div class="choices" role="radiogroup" aria-label="${t('salary.without.title')}">${POLICY.map(([value, title, text]) => html`<label class="choice${policy === value ? ' on' : ''}">
      <input type="radio" name="sal-policy" value="${value}"${policy === value ? html` checked` : ''}><span><b>${t(title)}</b><span>${t(text)}</span></span></label>`)}</div>
    <p class="said" id="sal-policy-said" role="status"></p>`;
}

const say = (id, text, tone) => sayIn($('#' + id), text, tone);

// ---------- changing them ----------

async function save(patch, line, { undo = null, said = '' } = {}) {
  try {
    await saveServerSettings({ search: patch });
  } catch (error) {
    paint();
    say(line, failure(error), 'error');
    return false;
  }
  paint();
  if (undo) undoable(said, undo);
  else if (said) say(line, said, 'ok');
  return true;
}

function saveMinimum() {
  const amount = $('#sal-amount'), currency = $('#sal-currency').value, period = $('#sal-period').value;
  pick = { currency, period };
  const request = minimumRequest(amount.value, currency, period);
  if (request === undefined) {
    amount.setCustomValidity(t('salary.min.invalid'));
    amount.reportValidity();
    return;
  }
  const before = search().min_salary;
  if (JSON.stringify(request) === JSON.stringify(before)) return;
  // the minimum there was before can come back with Undo (above all when it is removed)
  save({ min_salary: request }, 'sal-said', {
    said: request ? t('salary.min.saved') : t('salary.min.cleared'),
    undo: before ? () => { save({ min_salary: before }, 'sal-said'); return true; } : null,
  });
  if (!request && before) pick = { currency: before.currency, period: before.period };
}

/** A change inside the page: true if it was one of these sections'. */
export function change(event) {
  const target = event.target;
  if (target.id === 'sal-amount') { saveMinimum(); return true; }
  if (target.id === 'sal-currency' || target.id === 'sal-period') {
    if ($('#sal-amount').value.trim()) saveMinimum(); else pick = { currency: $('#sal-currency').value, period: $('#sal-period').value };
    return true;
  }
  if (target.name === 'sal-policy') {
    const before = search().without_salary;
    if (before === target.value) return true;
    save({ without_salary: target.value }, 'sal-policy-said', { said: t('salary.without.saved'), undo: () => { save({ without_salary: before }, 'sal-policy-said'); return true; } });
    return true;
  }
  if (target.id === 'set-english-only') { setOnlyEnglish(target.checked); return true; }
  return false;
}

/** Typing inside the page: true if it was in these sections. */
export function input(event) {
  if (event.target.id !== 'sal-amount') return false;
  event.target.setCustomValidity('');
  return true;
}

/** A click inside the page: true if it was one of these sections'. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('[data-age]')) {
    const hours = Number(on('[data-age]').dataset.age), before = search().max_age_hours;
    if (hours !== before) {
      const { unit, count } = ageChoice(hours);
      save({ max_age_hours: hours }, 'age-said', {
        said: t('age.saved', { age: t(unit === 'days' ? 'age.days' : 'age.hours', { count }) }),
        undo: before ? () => { save({ max_age_hours: before }, 'age-said'); return true; } : null,
      });
    }
    return true;
  }
  if (on('#sal-clear')) {
    $('#sal-amount').value = '';
    saveMinimum();
    return true;
  }
  return false;
}

/** The minimum salary in a few words, or "" if there is none (the summary of the welcome guide). */
export function minimumText() {
  const minimum = search().min_salary;
  return minimum ? t('salary.min.short', { amount: format.money(minimum.amount, minimum.currency, 0), period: t(PERIOD_NAMES[minimum.period]) }) : '';
}
