// Settings › Sources: where the offers come from, each source with its switch, what it does and what it costs, and
// the connection it needs: company job boards (free, nothing to connect), Google and LinkedIn through Apify (one
// Apify key for both), and the job alerts that arrive by e-mail (a Gmail account and an app password), each with the
// steps to get it. On the settings page each source is a widget, and the Apify key one more, under the two that use
// it (see views/settings.js); in the welcome guide they are one list, the key under LinkedIn (see views/welcome.js).
//
// Switching a source on or off is saved at once (PUT /api/v1/settings), with "Undo". A source that needs a
// connection it does not have yet cannot be switched on: its connection opens instead, and once it is saved the
// source is switched on by itself. What the server says of each source in detail (GET /api/v1/sources: the
// companies of the job boards, the sites the alerts come from, what the last sync brought) is shown under it.
//
// The server never sends a token, an account or a password back: it only says whether a source has what it needs.
// So what is typed here is never shown again: the fields are of the kind that hides what is typed, the browser is
// asked not to remember them, they are emptied once saved and whenever the page that shows them is closed.

import { html, render } from '../html.js';
import { t, tHtml } from '../i18n.js';
import * as format from '../format.js';
import { BOOT } from '../boot.js';
import { getSources, saveApifyToken, saveMailAccount } from '../api.js';
import { feed, maxAgeHours, startSync } from '../feed.js';
import { siteName } from '../postings.js';
import { SOURCES, SOURCE_NEEDS, ageChoice } from '../settingsmodel.js';
import { loadSettings, saveServerSettings, server } from '../serversettings.js';
import { data } from '../state.js';
import { $, icon, toast, undoable } from '../ui.js';
import { failure, sayIn } from './shared.js';

// Where each step is done: the sites of the services themselves
const LINKS = {
  apifySignUp: 'https://console.apify.com/sign-up',
  apifyTokens: 'https://console.apify.com/settings/integrations',
  mailSignUp: 'https://accounts.google.com/signup',
  twoSteps: 'https://myaccount.google.com/signinoptions/twosv',
  appPasswords: 'https://myaccount.google.com/apppasswords',
  linkedinEmail: 'https://www.linkedin.com/mypreferences/d/categories/sign-in-and-security',
  wellfoundSettings: 'https://wellfound.com/settings',
  joppy: 'https://app.joppy.me/',
  linkedinJobs: 'https://www.linkedin.com/jobs/',
  wellfoundJobs: 'https://wellfound.com/jobs',
};
export const SOURCE_NAMES = { boards: 'sources.name.boards', google_apify: 'sources.name.google', linkedin_apify: 'sources.name.linkedin', email_alerts: 'sources.name.mail' };
const SOURCE_TEXTS = { boards: 'settings.sources.boards', google_apify: 'settings.sources.google', linkedin_apify: 'settings.sources.linkedin', email_alerts: 'settings.sources.mail' };
const COSTS = { boards: 'sources.cost.free', google_apify: 'sources.cost.apify', linkedin_apify: 'sources.cost.apify', email_alerts: 'sources.cost.free' };
// The block each source is drawn in: the alerts carry their connection inside, under the id the notices go to
const BLOCKS = { boards: 'source-boards', google_apify: 'source-google', linkedin_apify: 'source-linkedin', email_alerts: 'set-mail' };
const SECRETS = ['apify-token', 'mail-account', 'mail-password'];

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const link = (url, text) => html`<a href="${url}" target="_blank" rel="noopener noreferrer">${text}${icon('ext')}</a>`;
let asked = 0;              // the number of the last time the sources were asked for: an answer to an earlier one is dropped
let overview = null;        // GET /api/v1/sources, or null while it is not known
let pending = '';           // a source the user wanted to switch on, waiting for its connection
let guided = false;         // drawn in the welcome guide: saving the Apify key does not start a sync there
const opened = { apify: false, mail: false };      // connections the user has opened

/** Once, when the page starts. */
export function mount() {
  // the page that shows these fields says it is closed when the user leaves it (see views/settings.js)
  $('main').addEventListener('close', () => {
    for (const id of SECRETS) { const input = document.getElementById(id); if (input) input.value = ''; }
    opened.apify = opened.mail = false;
    pending = '';
  });
}

function toggle(name) {
  return html`<label class="switch"><input type="checkbox" role="switch" id="source-${name}-on" data-source="${name}" aria-label="${t('sources.switch', { source: t(SOURCE_NAMES[name]) })}"><span class="track" aria-hidden="true"></span></label>`;
}

function head(name) {
  return html`<div class="src-h">${toggle(name)}<label class="src-t" for="source-${name}-on"><b>${t(SOURCE_NAMES[name])}</b><span class="cost">${t(COSTS[name])}</span></label>
    <span class="state missing" data-state="${name}" hidden></span></div>
    ${about(name)}`;
}

// What a source does, what it searched (filled in by draw()), and what is said when switching it fails
function about(name) {
  return html`<p class="src-p" data-text="${name}">${t(SOURCE_TEXTS[name])}</p><div class="tags" data-tags="${name}"></div><p class="said" data-said="${name}" role="status"></p>`;
}

// The connection to Apify (`intro`: with the line that says what Apify is; its widget says it under its title)
function apifyConnection({ intro = true } = {}) {
  return html`<div class="conn" id="set-apify" role="group" aria-label="${t('settings.apify.title')}"><p class="conn-line">${icon('id')}<span id="apify-status">${t('settings.sources.loading')}</span>
      <button type="button" class="go-link" id="apify-open"></button></p><p class="said" id="apify-said" role="status"></p>
    <div class="conn-body" id="apify-body" hidden>${intro ? html`<p>${t('settings.apify.text')}</p>` : ''}<p class="note-line" id="apify-kept"></p>
      <ol class="steps">
        <li>${tHtml('settings.apify.step1', { link: link(LINKS.apifySignUp, t('settings.apify.step1.link')) })}</li>
        <li>${tHtml('settings.apify.step2', { link: link(LINKS.apifyTokens, t('settings.apify.step2.link')) })}</li>
        <li>${t('settings.apify.step3')}</li>
      </ol>
      <form class="secret" id="form-apify" autocomplete="off">
        <label><span>${t('settings.apify.field')}</span><input class="in" id="apify-token" type="password" autocomplete="off" spellcheck="false" placeholder="${t('settings.apify.placeholder')}" required></label>
        <button class="btn primary" id="apify-save">${guided ? t('sources.apify.save') : t('settings.apify.save')}</button></form>
      <p class="fine">${t('settings.apify.kept')}</p></div></div>`;
}

// The connection to the mailbox the alerts arrive at
function mailConnection() {
  return html`<div class="conn" role="group" aria-label="${t('settings.mail.title')}"><p class="conn-line">${icon('mail')}<span id="mail-status">${t('settings.sources.loading')}</span>
      <button type="button" class="go-link" id="mail-open"></button></p><p class="said" id="mail-said" role="status"></p>
    <div class="conn-body" id="mail-body" hidden><p>${t('settings.mail.text')}</p><p class="note-line" id="mail-kept"></p>
      <ol class="steps">
        <li>${tHtml('settings.mail.step1', { link: link(LINKS.mailSignUp, t('settings.mail.step1.link')) })}</li>
        <li>${tHtml('settings.mail.step2', { two_steps: link(LINKS.twoSteps, t('settings.mail.step2.two_steps')), password: link(LINKS.appPasswords, t('settings.mail.step2.password')) })}</li>
        <li>${tHtml('settings.mail.step3', { linkedin: link(LINKS.linkedinEmail, 'LinkedIn'), wellfound: link(LINKS.wellfoundSettings, 'Wellfound'), joppy: link(LINKS.joppy, 'Joppy') })}</li>
        <li>${tHtml('settings.mail.step4', { linkedin: link(LINKS.linkedinJobs, 'LinkedIn'), wellfound: link(LINKS.wellfoundJobs, 'Wellfound') })}</li>
      </ol>
      <form class="secret two" id="form-mail" autocomplete="off">
        <label><span>${t('settings.mail.account')}</span><input class="in" id="mail-account" type="email" autocomplete="off" spellcheck="false" placeholder="${t('settings.mail.account.placeholder')}" required></label>
        <label><span>${t('settings.mail.password')}</span><input class="in" id="mail-password" type="password" autocomplete="off" spellcheck="false" placeholder="${t('settings.mail.password.placeholder')}" required></label>
        <button class="btn primary" id="mail-save">${t('settings.mail.save')}</button></form>
      <p class="fine">${t('settings.mail.kept')}</p></div></div>`;
}

/** The list of sources, for the welcome guide. Once it is on the page, paint() fills in what the server says. */
export function sections() {
  guided = true;
  return html`
    <section class="section">
      <div class="src-list" id="sources-list">
        <div class="source" id="${BLOCKS.boards}">${head('boards')}</div>
        <div class="source" id="${BLOCKS.google_apify}">${head('google_apify')}</div>
        <div class="source" id="${BLOCKS.linkedin_apify}">${head('linkedin_apify')}${apifyConnection()}</div>
        <div class="source" id="${BLOCKS.email_alerts}">${head('email_alerts')}${mailConnection()}</div>
      </div></section>`;
}

// A source as a widget of the settings page: its name is the title, with what it costs; its switch on the right
function sourceWidget(name, extra = '') {
  return html`<section class="section src-w" id="${BLOCKS[name]}">
    <div class="w-h"><div class="w-t"><h3><label for="source-${name}-on">${t(SOURCE_NAMES[name])}</label></h3><span class="cost">${t(COSTS[name])}</span>
      <span class="state missing" data-state="${name}" hidden></span></div>${toggle(name)}</div>
    ${about(name)}${extra}</section>`;
}

/** The widgets of the settings page: one per source (the alerts with their mailbox), the Apify key that Google and
 *  LinkedIn share, and what the last sync brought (empty until there has been one). Once they are on the page,
 *  paint() fills in what the server says. */
export function widgets() {
  guided = false;
  return {
    boards: sourceWidget('boards'),
    google_apify: sourceWidget('google_apify'),
    linkedin_apify: sourceWidget('linkedin_apify'),
    email_alerts: sourceWidget('email_alerts', mailConnection()),
    apify: html`<section class="section" id="source-apify"><h3>${t('settings.apify.title')}</h3><p>${t('settings.apify.text')}</p>${apifyConnection({ intro: false })}</section>`,
    last: html`<section class="section src-last" id="sources-last"></section>`,
  };
}

// What is said under a form: `tone` "ok", "error" or "" (plain)
const say = (which, text, tone) => sayIn(document.getElementById(which + '-said'), text, tone);
const sayFor = (name, text, tone) => sayIn($(`[data-said="${name}"]`), text, tone);

/** Say, under the Apify key, why it is needed (a sync could not search without a valid one). */
export function showApifyError(text) {
  openConnection('apify');
  say('apify', text, 'error');
}

// ---------- what the server says ----------

// Whether a source is switched on and has what it needs, { enabled, ready }: null until the settings of the server come
const stateOf = name => server.settings.sources[name] || null;

const connectionReady = which => SOURCES.filter(name => SOURCE_NEEDS[name] === which).some(name => stateOf(name)?.ready);
// The sources are on the page (the settings page or the welcome guide)
const drawn = () => !!$('[data-source]');

/** Fill in what the server says about the sources (each time the page is drawn). */
export async function paint() {
  const hours = maxAgeHours(), { unit, count } = ageChoice(hours), text = $('#sources-text');
  if (text) text.textContent = hours ? t(unit === 'days' ? 'settings.sources.text_days' : 'settings.sources.text', { count }) : t('settings.sources.text_plain');
  draw();
  const number = ++asked;
  try {
    const found = await getSources();
    if (number !== asked || !drawn()) return;
    overview = isObject(found) ? found : {};
  } catch (error) {
    if (number !== asked || !drawn()) return;
    if (!Object.keys(server.settings.sources).length) sayFor('boards', failure(error), 'error');
  }
  draw();
}

/** Draw again what changes (the settings of the server have changed): never the fields being typed in. */
export function draw() {
  if (!drawn()) return;
  for (const name of SOURCES) {
    const state = stateOf(name), input = $(`#source-${name}-on`), pill = $(`[data-state="${name}"]`);
    if (!input) continue;
    input.checked = !!state?.enabled;
    input.disabled = !state;
    // the switch says whether it is on: a word only when it is on and cannot run
    pill.hidden = !state?.enabled || state.ready;
    pill.textContent = pill.hidden ? '' : t(SOURCE_NEEDS[name] === 'mail' ? 'settings.sources.state.no_mail' : 'settings.sources.state.no_token');
    render($(`[data-tags="${name}"]`), tags(name));
  }
  const detail = isObject(overview?.sources?.linkedin_apify) ? overview.sources.linkedin_apify : {};
  const place = typeof detail.location === 'string' && detail.location ? (BOOT.ui?.place_labels?.[detail.location] || detail.location) : '';
  $('[data-text="linkedin_apify"]').textContent = place ? t('settings.sources.linkedin_in', { place: String(place) }) : t('settings.sources.linkedin');
  connection('apify');
  connection('mail');
  const last = $('#sources-last');
  if (last) render(last, lastSync());
}

function tags(name) {
  const detail = isObject(overview?.sources?.[name]) ? overview.sources[name] : {};
  const list = name === 'boards'
    ? Object.entries(isObject(detail.companies) ? detail.companies : {}).filter(([, count]) => count > 0).map(([site, count]) => html`<span class="tag">${siteName(site)} · ${t('settings.sources.companies', { count })}</span>`)
    : name === 'linkedin_apify' ? (overview ? [html`<span class="tag">linkedin.com/jobs</span>`] : [])
      : (Array.isArray(detail.sites) ? detail.sites : []).map(site => html`<span class="tag">${name === 'email_alerts' ? siteName(site) : site}</span>`);
  return html`${list}`;
}

// The line of a connection: whether it is saved, and the button that opens (or closes) its steps and its form
function connection(which) {
  const ready = connectionReady(which), status = $(`#${which}-status`), button = $(`#${which}-open`), body = $(`#${which}-body`);
  if (!status) return;
  const known = SOURCES.some(name => SOURCE_NEEDS[name] === which && stateOf(name));
  status.textContent = !known ? '' : which === 'apify' ? t(ready ? 'sources.apify.ready' : 'sources.apify.missing') : t(ready ? 'sources.mail.ready' : 'settings.sources.state.no_mail');
  status.className = ready ? 'ok' : '';
  body.hidden = !opened[which];
  button.textContent = opened[which] ? t('sources.connection.close')
    : which === 'apify' ? t(ready ? 'sources.apify.replace' : 'sources.apify.connect') : t(ready ? 'sources.mail.replace' : 'sources.mail.connect');
  $(`#${which}-kept`).textContent = ready ? t(which === 'apify' ? 'settings.apify.saved_already' : 'settings.mail.saved_already') : '';
  button.setAttribute('aria-expanded', String(opened[which]));
  button.setAttribute('aria-controls', `${which}-body`);
}

// What the last sync brought, site by site (the offers that fit, or are to check)
function lastSync() {
  if (!feed.offers?.updated_at) return html``;
  const bySite = new Map();
  for (const offer of feed.offers.offers) if (offer.location_fit !== 'no') bySite.set(offer.site, (bySite.get(offer.site) || 0) + 1);
  return html`<h3>${t('settings.sources.last')}</h3><p>${t('settings.sources.last.text', { when: format.ago(feed.offers.updated_at) })}</p>
    <div class="tags">${[...bySite].sort((a, b) => b[1] - a[1]).map(([site, count]) => html`<span class="tag">${siteName(site)} · ${format.number(count)}</span>`)}</div>`;
}

/** Open the steps and the form of a connection ("apify" or "mail"), bring it into view and put the cursor in it. */
export function openConnection(which) {
  opened[which] = true;
  connection(which);
  const field = $(which === 'apify' ? '#apify-token' : '#mail-account');
  (which === 'apify' ? $('#set-apify') : $('#set-mail'))?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  field?.focus({ preventScroll: true });
}

/** The settings page brings a part into view: the connection opens with it (from the notices of a sync). True if
 *  one opened (and came into view). */
export function reveal(id) {
  if (id === 'set-apify' || id === 'source-apify') { openConnection('apify'); return true; }
  if (id === 'set-mail' && !connectionReady('mail')) { openConnection('mail'); return true; }
  return false;
}

// ---------- switching a source on or off ----------

async function setEnabled(name, on, { undo = true } = {}) {
  const input = $(`#source-${name}-on`);
  sayFor(name, '');
  try {
    await saveServerSettings({ sources: { [name]: { enabled: on } } });
  } catch (error) {
    if (input) input.checked = !on;
    sayFor(name, failure(error), 'error');
    return false;
  }
  draw();
  const said = t(on ? 'sources.turned_on' : 'sources.turned_off', { source: t(SOURCE_NAMES[name]) });
  if (undo) undoable(said, () => { setEnabled(name, !on, { undo: false }); return true; });
  else toast(said);
  return true;
}

/** A change inside the page: true if it was one of this section's. */
export function change(event) {
  const target = event.target;
  if (!target.dataset?.source) return false;
  const name = target.dataset.source, state = stateOf(name), needs = SOURCE_NEEDS[name];
  if (target.checked && needs && !state?.ready) {
    // it cannot work without its connection: that comes first, and then it is switched on by itself
    target.checked = false;
    pending = name;
    openConnection(needs);
    say(needs, t('sources.connect_first', { source: t(SOURCE_NAMES[name]) }));
    return true;
  }
  setEnabled(name, target.checked);
  return true;
}

/** A click inside the page: true if it was one of this section's. */
export function click(event) {
  const button = event.target.closest('#apify-open, #mail-open');
  if (!button) return false;
  const which = button.id === 'apify-open' ? 'apify' : 'mail';
  if (opened[which]) { opened[which] = false; connection(which); } else openConnection(which);
  return true;
}

/** A form of this section sent: true if it was one of them. */
export function submit(form) {
  if (form.id === 'form-apify') { sendToken(); return true; }
  if (form.id === 'form-mail') { sendMailbox(); return true; }
  return false;
}

// Once a connection is saved: what the server says now, and the source that was waiting for it, switched on
async function connected(which) {
  try { await loadSettings(); } catch { /* no server: it is said when something else is asked */ }
  const waiting = pending && SOURCE_NEEDS[pending] === which ? pending : '';
  pending = '';
  if (waiting && stateOf(waiting)?.enabled === false) await setEnabled(waiting, true, { undo: false });
  paint();
}

async function sendToken() {
  const input = $('#apify-token'), button = $('#apify-save'), token = input.value.trim();
  if (!token) return input.focus();
  button.disabled = true;
  say('apify', t('settings.apify.checking'));
  try {
    await saveApifyToken(token);
    input.value = '';
    say('apify', t('sources.apify.saved_here'), 'ok');
    opened.apify = false;
    await connected('apify');
    if (guided || !data.roles.length) toast(t('sources.apify.saved'));
    else {
      toast(t('settings.apify.saved'));
      startSync(data.roles);           // "save and sync"
    }
  } catch (error) {
    say('apify', failure(error), 'error');
  } finally {
    button.disabled = false;
  }
}

async function sendMailbox() {
  const account = $('#mail-account'), password = $('#mail-password'), button = $('#mail-save');
  if (!account.value.trim()) return account.focus();
  if (!password.value.trim()) return password.focus();
  button.disabled = true;
  button.textContent = t('settings.mail.connecting');
  say('mail', '');
  try {
    const sites = await saveMailAccount(account.value, password.value);
    account.value = password.value = '';
    const arrived = Object.entries(sites).filter(([, counts]) => counts?.mails > 0)
      .map(([site, counts]) => t('settings.mail.arrived.site', { count: counts.mails, site: siteName(site) }));
    say('mail', arrived.length ? t('settings.mail.connected_with', { list: format.list(arrived) }) : t('settings.mail.connected'), 'ok');
    toast(t('settings.mail.saved'));
    opened.mail = false;
    await connected('mail');
  } catch (error) {
    say('mail', failure(error), 'error');
  } finally {
    button.disabled = false;
    button.textContent = t('settings.mail.save');
  }
}

/** The sources switched on now, by their names in words (for the summary of the welcome guide). */
export function sourcesOn() {
  return SOURCES.filter(name => stateOf(name)?.enabled).map(name => t(SOURCE_NAMES[name]));
}
