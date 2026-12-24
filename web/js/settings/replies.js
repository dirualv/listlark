// The widget of the employers' replies, in the AI group of the settings page. Switched on, the server reads the mail
// after every sync, and the page brings the applications up to date (see replywatch.js). The replies are looked for
// in the mailbox of the job alerts, in one of their own, or in both. One of their own may be of any provider: while
// its address is typed, the server of a provider the server knows of is filled in, with what that provider asks for
// (an app password, IMAP allowed in its settings...); for any other, the server looks for it unless the user types
// it. Its password goes to the server once, and never comes back.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { ApiError, forgetRepliesMailbox, getReplies, readRepliesNow, saveRepliesMailbox, setReplies } from '../api.js';
import { engineName } from '../ai.js';
import { errorText } from '../errors.js';
import { lookForReplies, onReplies } from '../replywatch.js';
import { $, icon } from '../ui.js';
import { mustWait } from '../press.js';
import { currentEngine, onEngineChange } from './engine.js';
import { failure, keepFocus, sayIn } from './shared.js';

// What a provider asks of a program that reads the mail (listlark/replies/providers.py), as the hint under the form says it
const HINTS = {
  app_password: 'replies.hint.app_password', enable_imap: 'replies.hint.enable_imap', mail_password: 'replies.hint.mail_password',
  paid: 'replies.hint.paid', oauth: 'replies.hint.oauth', bridge: 'replies.hint.bridge',
};
const CANNOT_READ = ['oauth', 'bridge'];
const MAILBOX_NAMES = { alerts: 'replies.name.alerts', own: 'replies.name.own' };
const FIELDS = ['replies-account', 'replies-password', 'replies-host'];

let state = null;           // what the server said last, or { failed } if it could not be asked
let said = { text: '', tone: '' };
let saving = false;

const open = () => !!$('#replies-body');
const link = (url, text) => html`<a href="${url}" target="_blank" rel="noopener noreferrer">${text}${icon('ext')}</a>`;

/** The domain of an address ("example.com"), or "" while it has none. */
export function domainOf(account) {
  const text = String(account || '');
  const domain = text.includes('@') ? text.split('@').pop().trim().toLowerCase() : '';
  return /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(domain) ? domain : '';
}

/** The provider of an address among `providers` (the server's table), or null. */
export function providerOf(account, providers) {
  const domain = domainOf(account);
  return (domain && (providers || []).find(provider => provider.domains.includes(domain))) || null;
}

/** Once, when the page starts. */
export function mount() {
  onReplies(overview => {
    state = overview;
    if (open()) draw();
  });
  // another engine: the section says at once which one is given the emails
  onEngineChange(engine => {
    if (!open() || !state || state.failed) return;
    if ((engine?.engine || null) === (state.engine || null)) draw(); else paint();
  });
}

/** The section, for the AI group of the settings page. paint() fills it in. */
export function section() {
  return html`<section class="section" id="set-replies">
    <div class="w-h"><div class="w-t"><h3 id="replies-h">${t('replies.title')}</h3></div><span id="replies-switch"></span></div>
    <p>${t('replies.text')}</p>
    <div class="replies-body" id="replies-body"><span class="none">${t('settings.sources.loading')}</span></div>
    <p class="said" id="replies-said" role="status"></p></section>`;
}

/** Ask the server how the replies are, and draw it. */
export async function paint() {
  draw();
  try { state = await getReplies(); } catch (error) { state = { failed: error }; }
  draw();
}

function say(text, tone = '') {
  said = { text, tone };
  sayIn($('#replies-said'), text, tone);
}

// Drawn again whenever the server says something new: what is typed in the form stays
function draw() {
  const body = $('#replies-body');
  if (!body || mustWait(draw)) return;
  const ready = state && !state.failed;
  const master = ready ? html`<label class="switch"><input type="checkbox" role="switch" id="replies-on" aria-labelledby="replies-h"${state.enabled ? html` checked` : ''}><span class="track" aria-hidden="true"></span></label>` : html``;
  const typed = FIELDS.map(id => $(`#${id}`)).filter(Boolean).map(field => [field.id, field.value, field.dataset.typed]);
  keepFocus($('#set-replies'), () => { render($('#replies-switch'), master); render(body, content()); });
  for (const [id, value, mark] of typed) {
    const field = $(`#${id}`);
    if (!field) continue;
    field.value = value;
    if (mark) field.dataset.typed = mark;
  }
  showHint();
  say(said.text, said.tone);
}

function readingError(status) {
  if (status.error?.code === 'mail_login_failed') return t('replies.mail.login_failed');
  if (status.error?.code === 'mail_unreachable') return t('replies.mail.unreachable');
  return errorText(status.error || {});
}

// A mailbox that could not be read, while another could (or neither)
function mailboxTrouble(status) {
  return Object.entries(status.mailbox_errors || {}).map(([name, error]) =>
    t('replies.failed.mailbox', { mailbox: t(MAILBOX_NAMES[name] || MAILBOX_NAMES.alerts), error: readingError({ error }) }));
}

// When the last reading was, or how the one under way is going
function lastReading() {
  const status = state.status || {};
  if (status.state === 'reading') return status.total ? t('replies.reading.count', { done: status.done, count: status.total }) : t('replies.reading');
  const trouble = mailboxTrouble(status);
  if (status.state === 'error') return trouble.length ? trouble.join(' · ') : t('replies.failed', { error: readingError(status) });
  if (!state.checked_at) return t(!state.enabled ? 'replies.off' : !state.ready ? 'replies.not_ready' : 'replies.never');
  const recent = Number.isInteger(state.recent) ? state.recent : 0;
  return [t('replies.last', { when: format.ago(state.checked_at) }), t('replies.recent', { count: recent }), ...trouble].join(' · ');
}

function mailboxPart() {
  const alerts = state.mailboxes?.alerts || {}, own = state.mailboxes?.own || {};
  const choice = (name, on, title, text) => html`<label class="choice"><input type="checkbox" name="replies-mailbox" id="replies-mailbox-${name}" value="${name}"${on ? html` checked` : ''}><span><b>${title}</b><span>${text}</span></span></label>`;
  return html`<h4 class="sub-h" id="replies-mailbox-h">${t('replies.mailbox')}</h4>
    <div class="choices" role="group" aria-labelledby="replies-mailbox-h">
      ${choice('alerts', alerts.read, t('replies.mailbox.alerts'), alerts.set ? t('replies.mailbox.alerts.text') : t('replies.mailbox.alerts.missing'))}
      ${!alerts.set ? html`<p class="replies-go"><button type="button" class="go-link" data-go-section="set-mail">${t('replies.mailbox.alerts.go')}</button></p>` : ''}
      ${choice('own', own.read, t('replies.mailbox.own'), t('replies.mailbox.own.text'))}
    </div>
    ${own.read ? html`<div class="replies-mailbox">${ownMailbox(own)}</div>` : ''}
    ${!alerts.read && !own.read ? html`<p class="replies-need">${icon('alert')}<span>${t('replies.mailbox.none')}</span></p>` : ''}`;
}

function ownMailbox(own) {
  if (own.set) {
    return html`<p class="replies-own">${icon('check')}<span>${t('replies.own.connected', { host: own.host })}</span>
      <button type="button" class="go-link" id="replies-forget">${t('replies.own.forget')}</button></p>`;
  }
  return html`<form class="secret replies-form" id="form-replies-mail" autocomplete="off">
      <label><span>${t('replies.own.account')}</span><input class="in" id="replies-account" type="email" autocomplete="off" spellcheck="false" placeholder="${t('replies.own.account.placeholder')}" required></label>
      <label><span>${t('replies.own.password')}</span><input class="in" id="replies-password" type="password" autocomplete="off" spellcheck="false" required></label>
      <label><span>${t('replies.own.host')}</span><input class="in" id="replies-host" autocomplete="off" spellcheck="false" placeholder="imap.…"></label>
      <button class="btn primary" id="replies-save"${saving ? html` aria-disabled="true"` : ''}>${saving ? t('replies.own.connecting') : t('replies.own.connect')}</button></form>
    <p class="fine replies-hint" id="replies-hint"></p>
    <p class="fine">${t('replies.own.fine')}</p>`;
}

// What the provider of the address being typed asks for, under the form. A provider no program can open with a
// password keeps Connect from being pressed
function showHint() {
  const place = $('#replies-hint');
  if (!place) return;
  const account = $('#replies-account')?.value || '';
  const domain = domainOf(account), known = providerOf(account, state?.providers);
  const cannot = !!known && CANNOT_READ.includes(known.needs);
  const key = known ? HINTS[known.needs] : '';
  render(place, !domain ? html``
    : !known ? html`${t('replies.hint.unknown', { domain })}`
    : key ? html`${t(key, { provider: known.name })}${known.needs === 'app_password' && known.link ? html` ${link(known.link, t('replies.hint.app_password.link'))}` : ''}`
    : html``);
  place.classList.toggle('warn', cannot);
  const host = $('#replies-host');
  if (host) host.placeholder = domain && !known ? t('replies.own.host.auto') : 'imap.…';
  const button = $('#replies-save');
  if (button && !saving) {
    if (cannot && !host?.value.trim()) button.setAttribute('aria-disabled', 'true');
    else button.removeAttribute('aria-disabled');
  }
}

function content() {
  if (!state) return html`<span class="none">${t('settings.sources.loading')}</span>`;
  if (state.failed) return html`<p class="sub-p">${failure(state.failed)}</p>`;
  const engine = state.engine ? engineName(state.engine) : '';
  const chosen = currentEngine(), paid = chosen?.engine === state.engine && chosen?.capabilities?.billing === 'pay_per_use';
  const reading = state.status?.state === 'reading';
  const canRead = state.enabled && state.ready && !!state.engine && !reading;
  return html`
    ${state.engine ? html`<p class="fine replies-privacy">${t('replies.privacy', { engine })}</p>`
      : html`<p class="replies-need">${icon('alert')}<span>${t('replies.need_engine')}</span></p>`}
    ${paid ? html`<p class="ai-note warn">${icon('alert')}<span>${t('replies.paid', { engine, count: state.max_per_check })}</span></p>` : ''}
    ${mailboxPart()}
    <div class="replies-run"><button type="button" class="btn sm quiet" id="replies-read"${canRead ? '' : html` aria-disabled="true"`}>${icon('sync')}${t('replies.read_now')}</button>
      <span class="replies-last">${lastReading()}</span></div>`;
}

// ---------- what the user does ----------

async function save(changes, before = state) {
  try {
    state = await setReplies(changes);
    say('');
  } catch (error) {
    state = before;
    say(failure(error), 'error');
  }
  draw();
  if (changes.enabled) lookForReplies({ now: true });
}

async function connect() {
  if (saving) return;
  const account = $('#replies-account').value.trim(), password = $('#replies-password').value;
  const host = $('#replies-host').value.trim();
  if (!account || !password) return say(t('replies.own.missing'), 'error');
  const known = providerOf(account, state?.providers);
  if (known && CANNOT_READ.includes(known.needs) && !host) return say(t(HINTS[known.needs], { provider: known.name }), 'error');
  saving = true;
  say(t('replies.own.connecting'));
  draw();
  try {
    state = await saveRepliesMailbox(account, password, host);
    say(t('replies.own.saved', { host: state.mailboxes?.own?.host || host }), 'ok');
  } catch (error) {
    const code = error instanceof ApiError ? error.code : '';
    const hosts = error instanceof ApiError ? error.params?.hosts : '';
    say(code === 'mail_login_failed' ? t('replies.mail.login_failed')
      : code === 'mail_unreachable' ? (hosts ? t('replies.mail.unreachable_hosts', { hosts: format.either(String(hosts).split(', ')) }) : t('replies.mail.unreachable'))
      : failure(error), 'error');
  } finally {
    saving = false;
    draw();
  }
}

async function forget() {
  try {
    state = await forgetRepliesMailbox();
    say(t('replies.own.forgotten'));
  } catch (error) {
    say(failure(error), 'error');
  }
  draw();
}

async function readNow() {
  try {
    const answer = await readRepliesNow(language());
    if (state) state.status = answer.status;
    say('');
    draw();
    lookForReplies({ now: true });
  } catch (error) {
    say(failure(error), 'error');
  }
}

/** A change inside the page: true if it was this section's. */
export function change(event) {
  const target = event.target;
  if (target.id === 'replies-on') { save({ enabled: target.checked }); return true; }
  if (target.name === 'replies-mailbox') {
    const wanted = [...document.querySelectorAll('#replies-body input[name="replies-mailbox"]:checked')].map(box => box.value);
    const before = structuredClone(state);
    for (const [name, mailbox] of Object.entries(state?.mailboxes || {})) mailbox.read = wanted.includes(name);
    draw();
    save({ mailboxes: wanted }, before);
    return true;
  }
  return false;
}

/** Typing the address fills in the server of its provider, while the user has not typed one there, and says what that
 * provider asks for. */
export function input(event) {
  if (event.target.id === 'replies-host') {
    event.target.dataset.typed = event.target.value.trim() ? '1' : '';
    showHint();
    return true;
  }
  if (event.target.id !== 'replies-account') return false;
  const host = $('#replies-host');
  const known = providerOf(event.target.value, state?.providers);
  if (host && !host.dataset.typed) host.value = known && !CANNOT_READ.includes(known.needs) ? known.host : '';
  showHint();
  return true;
}

/** A click inside the page: true if it was this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#replies-read')) {
    if (on('#replies-read').getAttribute('aria-disabled') !== 'true') readNow();
    return true;
  }
  if (on('#replies-forget')) { forget(); return true; }
  return false;
}

/** The form of the own mailbox: true if it was this section's. */
export function submit(form) {
  if (form.id !== 'form-replies-mail') return false;
  if ($('#replies-save')?.getAttribute('aria-disabled') !== 'true') connect();
  else showHint();
  return true;
}
