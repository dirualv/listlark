// Settings › Search: where the user can work, with simple choices instead of rules written by hand. The country they
// live in (a list that can be searched, named in the language of the page: GET /api/v1/countries), three kinds of
// remote work (from that country, open to its whole region, from anywhere), and the cities where they can work on
// site or hybrid; or no location filter at all ("every offer"). The server builds the rules from the choices
// (PUT /api/v1/settings, search.location), and a sync judges with them every offer it reads: the list of the last one
// stays as it is.
//
// An installation whose rules were written by hand in the settings file shows them as "custom rules", with what the
// server says they amount to, and a button to replace them with simple choices: it asks first, and the server keeps
// the old rules aside. A section of the settings page and of the welcome guide.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { getCountries } from '../api.js';
import { addCity, choicesFromSummary, defaultChoices, findCountry, locationRequest, readChoices, readCountries } from '../settingsmodel.js';
import { saveServerSettings, server } from '../serversettings.js';
import { $, icon, toast } from '../ui.js';
import { mustWait } from '../press.js';
import { failure, keepFocus, sayIn } from './shared.js';

const REGION_NAMES = { europe: 'location.region.europe', latin_america: 'location.region.latin_america', north_america: 'location.region.north_america',
  asia_pacific: 'location.region.asia_pacific', middle_east_africa: 'location.region.middle_east_africa' };

let countries = null;           // [{ code, name, region }] in `countriesIn`, or null while they are not known
let countriesIn = '';
let countriesError = '';
let draft = null;               // { mode, choices } as the form holds them; null: as the server has them
let confirming = false;         // "replace the custom rules?" waits for its answer
let replacing = false;          // the custom rules are being replaced: the form is shown in their place
let saving = Promise.resolve();

const where = () => server.settings.search.location;
const countryOf = code => countries?.find(country => country.code === code) || null;
const regionName = region => REGION_NAMES[region] ? t(REGION_NAMES[region]) : '';

/** The section, for the settings page and the welcome guide. Once it is on the page, paint() fills it in. */
export function section() {
  return html`<section class="section" id="set-location"><h3>${t('location.title')}</h3><p>${t('location.text')}</p>
    <div class="loc-body" id="loc-body"><span class="none">${t('settings.sources.loading')}</span></div></section>`;
}

// What the form starts from: what is being typed, or else what the server has
function current() {
  if (draft) return draft;
  const saved = where();
  return { mode: saved.mode === 'any' ? 'any' : 'simple', choices: saved.choices || defaultChoices() };
}

/** Draw the section, asking for the list of countries first if it is not known in the language of the page. */
export async function paint() {
  draw();
  if (countries && countriesIn === language()) return;
  const wanted = language();
  try {
    const found = readCountries(await getCountries(wanted));
    if (wanted !== language()) return;
    countries = found;
    countriesIn = wanted;
    countriesError = '';
  } catch (error) {
    countriesError = failure(error);
  }
  draw();
}

/** Draw what the server says now, keeping what is being typed. */
export function draw() {
  const body = $('#loc-body');
  if (!body || mustWait(draw)) return;
  const saved = where();
  if (!saved.mode) return render(body, html`<span class="none">${t('settings.sources.loading')}</span>`);
  if (saved.mode === 'custom' && !replacing) return keepFocus(body, () => render(body, custom(saved.summary)));
  keepFocus(body, () => render(body, form(current())));
}

// The rules written by hand: what they amount to, and the way to replace them
function custom(summary) {
  const country = summary?.country ? countryOf(summary.country)?.name || summary.home_label || summary.country : summary?.home_label || '';
  const region = summary?.region ? regionName(summary.region) : summary?.region_label || '';
  const facts = [country ? t('location.custom.country', { country }) : '', region ? t('location.custom.region', { region }) : '',
    summary?.cities?.length ? t('location.custom.cities', { cities: format.list(summary.cities) }) : ''].filter(Boolean);
  return html`<div class="custom-rules"><p><b>${t('location.custom.title')}</b></p>
      ${facts.length ? html`<p class="muted">${facts.join(' · ')}</p>` : ''}
      <p class="fine">${t('location.custom.text')}</p>
      ${confirming ? html`<div class="note-box" role="alert"><b>${t('location.custom.confirm')}</b><div>${t('location.custom.confirm.text')}</div>
          <div class="line-of"><button type="button" class="btn sm primary" id="loc-replace-yes">${t('location.custom.replace.yes')}</button>
            <button type="button" class="btn sm" id="loc-replace-no">${t('dialog.cancel')}</button></div></div>`
        : html`<div class="line-of"><button type="button" class="btn sm" id="loc-replace">${t('location.custom.replace')}</button></div>`}</div>`;
}

const radio = (value, mode, title, text) => html`<label class="choice${mode === value ? ' on' : ''}"><input type="radio" name="loc-mode" value="${value}"${mode === value ? html` checked` : ''}>
  <span><b>${title}</b><span>${text}</span></span></label>`;
const check = (id, on, label) => html`<label class="check multi"><input type="checkbox" id="${id}"${on ? html` checked` : ''}><span>${label}</span></label>`;

function form({ mode, choices }) {
  const country = countryOf(choices.country), region = country?.region ? regionName(country.region) : '';
  const name = country?.name || choices.country;
  // the simple choices come right under the choice they belong to
  return html`<div class="choices" role="radiogroup" aria-label="${t('location.title')}">
      ${radio('simple', mode, t('location.mode.simple'), t('location.mode.simple.text'))}
    <div class="loc-form"${mode === 'any' ? html` hidden` : ''}>
      <label class="field-line loc-country"><span>${t('location.country')}</span>
        <input class="in" id="loc-country" list="loc-countries" value="${name}" placeholder="${t('location.country.placeholder')}" autocomplete="off" spellcheck="false"${countries ? '' : html` disabled`}>
        <datalist id="loc-countries">${(countries || []).map(each => html`<option value="${each.name}"></option>`)}</datalist></label>
      ${countriesError ? html`<p class="said error">${countriesError}</p>` : ''}
      <div class="group"><span class="group-h">${t('location.remote')}</span>
        ${check('loc-remote-home', choices.remote_home, name ? t('location.remote.home', { country: name }) : t('location.remote.home_any'))}
        ${check('loc-remote-region', choices.remote_region, region ? t('location.remote.region', { region }) : t('location.remote.region_any'))}
        ${check('loc-remote-world', choices.remote_world, t('location.remote.world'))}</div>
      <div class="group"><span class="group-h">${t('location.cities')} <small>${t('location.optional')}</small></span>
        <div class="roles" id="loc-cities">${choices.cities.length ? choices.cities.map(city => html`<span class="role"><span class="name">${city}</span>
          <button type="button" class="remove" data-remove-city="${city}" title="${t('location.cities.remove', { city })}" aria-label="${t('location.cities.remove', { city })}">${icon('x')}</button></span>`)
          : html`<span class="none">${t('location.cities.none')}</span>`}</div>
        <form class="add-line" id="form-city"><input class="in" id="loc-city-new" placeholder="${t('location.cities.placeholder')}" aria-label="${t('location.cities.placeholder')}" autocomplete="off">
          <button class="btn">${icon('plus')}${t('settings.add')}</button></form></div></div>
      ${radio('any', mode, t('location.mode.any'), t('location.mode.any.text'))}</div>
    <p class="said" id="loc-said" role="status">${mode === 'simple' && !choices.country && !countriesError ? t('location.needs_country') : ''}</p>`;
}

const say = (text, tone) => sayIn($('#loc-said'), text, tone);

// Keep a change of the form and send it, once the choices can be built (the simple ones need the country)
function changed(next) {
  draft = { mode: next.mode, choices: readChoices(next.choices) || defaultChoices() };
  const request = locationRequest(draft.mode, draft.choices);
  // a moment later: the focus may be on its way to the next field
  setTimeout(() => { draw(); if (!request) say(t('location.needs_country')); });
  if (!request) return;
  const sent = draft;
  saving = saving.then(async () => {
    let problem = '';
    try { await saveServerSettings({ search: { location: request } }); } catch (error) { problem = failure(error); }
    if (draft === sent) { draft = null; replacing = false; }        // what could not be saved goes back to how it was
    draw();
    if (!say(problem || t('location.saved'), problem ? 'error' : 'ok') && problem) toast(problem);
  });
}

/** A change inside the page: true if it was one of this section's. */
export function change(event) {
  const target = event.target, now = current();
  if (target.name === 'loc-mode') { changed({ ...now, mode: target.value }); return true; }
  const flags = { 'loc-remote-home': 'remote_home', 'loc-remote-region': 'remote_region', 'loc-remote-world': 'remote_world' };
  if (flags[target.id]) { changed({ ...now, choices: { ...now.choices, [flags[target.id]]: target.checked } }); return true; }
  if (target.id === 'loc-country') {
    const typed = target.value.trim(), found = findCountry(countries, typed);
    if (typed && !found) {
      target.setCustomValidity(t('location.country.unknown'));
      target.reportValidity();
      return true;
    }
    changed({ ...now, choices: { ...now.choices, country: found?.code || '' } });
    return true;
  }
  return false;
}

/** Typing inside the page: true if it was in this section. */
export function input(event) {
  if (event.target.id !== 'loc-country' && event.target.id !== 'loc-city-new') return false;
  event.target.setCustomValidity('');
  return true;
}

/** A form of this section sent: true if it was its own. */
export function submit(form) {
  if (form.id !== 'form-city') return false;
  const field = $('#loc-city-new'), now = current(), { cities, added } = addCity(now.choices.cities, field.value);
  if (!field.value.trim()) { field.focus(); return true; }
  if (!added) {
    field.setCustomValidity(t('location.cities.repeated'));
    field.reportValidity();
    return true;
  }
  field.value = '';               // for the next one
  changed({ ...now, choices: { ...now.choices, cities } });
  $('#loc-city-new')?.focus();
  return true;
}

/** A click inside the page: true if it was one of this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#loc-replace')) { confirming = true; draw(); $('#loc-replace-yes')?.focus(); return true; }
  if (on('#loc-replace-no')) { confirming = false; draw(); return true; }
  if (on('#loc-replace-yes')) {
    // the simple choices closest to the rules take their place; the server keeps the rules aside
    confirming = false;
    replacing = true;
    changed({ mode: 'simple', choices: choicesFromSummary(where().summary) });
    $('#loc-country')?.focus();
    return true;
  }
  if (on('[data-remove-city]')) {
    const city = on('[data-remove-city]').dataset.removeCity, now = current();
    changed({ ...now, choices: { ...now.choices, cities: now.choices.cities.filter(each => each !== city) } });
    return true;
  }
  return false;
}

/** Where the user can work, in a few words (the summary of the welcome guide). */
export function summaryText() {
  const saved = where();
  if (saved.mode === 'any') return t('location.short.any');
  if (saved.mode === 'custom') return t('location.short.custom');
  const choices = saved.choices;
  if (!choices?.country) return t('location.short.none');
  const country = countryOf(choices.country), name = country?.name || choices.country, region = regionName(country?.region);
  return [name, choices.remote_home ? t('location.short.remote_home') : '',
    choices.remote_region && region ? t('location.short.remote_region', { region }) : '',
    choices.remote_world ? t('location.short.remote_world') : '',
    choices.cities.length ? t('location.short.cities', { cities: format.list(choices.cities) }) : ''].filter(Boolean).join(' · ');
}

/** The page has been left: what was being typed and not saved is dropped. */
export function forget() {
  draft = null;
  confirming = replacing = false;
}
