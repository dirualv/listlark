// The card of an application: to add one, or to change or delete one that is there.
//
// The link of the posting can fill in the rest: the server reads the page of the posting and says what it found
// (company, role, place…). Only the fields that are empty, or that an earlier reading filled in, are written:
// whatever the user typed is never touched. Pasting a link anywhere on the page opens this card and reads it.
//
// The card also holds the next step of the application (see nextstep.js): what it is, its day, maybe its time and
// how long it lasts, and a short note; it is saved with the rest of the card. Moving the card to "Interview" opens
// it, ready for the date. Once its time has gone by, the card asks whether it was done: "Done" notes it in the
// history at once (with "Undo"), "Change date" goes to its day. "Add to calendar" gives the step as a .ics file.

import { html, join, render } from '../html.js';
import { t } from '../i18n.js';
import * as format from '../format.js';
import { isDay, today } from '../dates.js';
import { FORM_FIELDS, STATUSES, WORK_MODES, editedFields, looksLikeLink, safeUrl } from '../model.js';
import { LENGTHS, NEXT_KINDS, NOTE_MAX, isPassed, makeNext, sameNext, stepDay, stepTime } from '../nextstep.js';
import { fileName } from '../calendar.js';
import { ApiError, readPosting } from '../api.js';
import { BOOT } from '../boot.js';
import { addApplication, completeNext, data, duplicateOf, findApplication, removeApplication, setLogo, sourcesUsed, updateApplication } from '../state.js';
import { $, $$, dialogOpen, icon, openDialog, undoable } from '../ui.js';
import { NEXT_KIND_NAMES, STATUS_ICONS, STATUS_NAMES, WORK_MODE_NAMES, calendarMenu, logo, statusChip, stepLabel } from '../parts.js';

// The fields a reading may fill in, and how each one is called when the page says what it filled in
const READ_FIELDS = ['role', 'company', 'location', 'workMode', 'salary', 'source', 'logo'];
const FIELD_NAMES = { role: 'reader.field.role', company: 'reader.field.company', location: 'reader.field.location', workMode: 'reader.field.work_mode', salary: 'reader.field.salary', logo: 'reader.field.logo' };

const KNOWN_SOURCES = ['LinkedIn'];     // offered in the list of sources besides the ones already used (a name, not a word)

const dialog = () => $('#dlg-application');
const field = name => $('#f-' + name);

let editing = null;         // the id of the application being changed; null for a new one
let picked = 'applied';     // the state chosen in the card
let reading = 0;            // the number of the last reading asked for: an answer to an earlier one is dropped
let readValues = {};        // what a reading wrote in each field, to know whether the user has changed it since
let stepOpen = false;       // the fields of the next step are shown (there is one, or the user is adding it)
let savedStep = null;       // the next step the application had when the card opened
let opened = null;          // what the card held when it opened: { fields, status }

export function mount() {
  const form = $('#form-application');
  form.addEventListener('submit', save);
  form.addEventListener('input', event => event.target.classList.remove('auto'));
  $('#f-status').addEventListener('click', event => {
    const chip = event.target.closest('[data-status]');
    if (chip) pick(chip.dataset.status);
  });
  $('#btn-read').addEventListener('click', read);
  field('link').addEventListener('paste', () => setTimeout(() => { if (looksLikeLink(field('link').value)) read(); }));
  field('link').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); read(); } });
  field('company').addEventListener('input', showLogo);
  $('#btn-delete').addEventListener('click', remove);
  $('#f-next').addEventListener('click', nextClick);
  $('#f-next').addEventListener('input', () => { field('next-date')?.setCustomValidity(''); paintDue(); });
  $('#f-next').addEventListener('change', paintDue);
  dialog().addEventListener('close', () => { if (!dialog().open) forgetReading(); });      // the word of the closing comes late: if it has been opened again, nothing is touched

  // Pasting a link anywhere on the page (not in a field) opens a new application and reads the posting
  document.addEventListener('paste', event => {
    if (dialogOpen()) return;
    const active = document.activeElement;
    if (/INPUT|TEXTAREA|SELECT/.test(active?.tagName) || active?.isContentEditable) return;
    const pasted = (event.clipboardData?.getData('text') || '').trim();
    if (!/^https?:\/\/\S+$/i.test(pasted)) return;
    event.preventDefault();
    openApplication(null, { link: pasted });
    read();
  });
}

/** Open the card of an application (`id`), or of a new one that starts with what `base` holds. `next`: the kind of
 *  next step to suggest (the fields of the step open, and the cursor goes to its day). */
export function openApplication(id = null, base = {}, { next = '' } = {}) {
  const application = id ? findApplication(id) : null;
  if (id && !application) return;
  editing = application ? application.id : null;
  const values = application || { status: 'applied', sentDate: today(), ...base };
  $('#form-application').reset();
  workModes(values.workMode);
  for (const name of FORM_FIELDS) field(name).value = values[name] ?? '';
  picked = STATUSES.includes(values.status) ? values.status : 'applied';
  opened = { fields: formFields(), status: picked };
  $('#dlg-application-title').textContent = application ? t('app.title.edit') : t('app.title.new');
  $('#btn-delete').hidden = !application;
  // the examples of places may come from the server's settings: they are the user's own
  const places = BOOT.ui?.location_placeholder;
  field('location').placeholder = typeof places === 'string' && places ? places : t('app.location.placeholder');
  render($('#sources'), html`${[...new Set([...sourcesUsed(), ...KNOWN_SOURCES, t('source.company_site'), t('source.referral')])].map(source => html`<option value="${source}">`)}`);
  showHistory(application);
  savedStep = application?.next || null;
  stepOpen = !!savedStep || NEXT_KINDS.includes(next);
  drawNext(savedStep ? stepValues(savedStep) : { kind: NEXT_KINDS.includes(next) ? next : 'interview' });
  forgetReading();
  showLogo();
  showStatus();
  openDialog(dialog());
  if (stepOpen && next) focusDate();
  else (application || values.company ? field('company') : field('link')).focus();
}

// The ways of working of the list; any other text that was saved is offered too, so it is kept
function workModes(saved) {
  const other = saved && !WORK_MODES.includes(saved) ? html`<option value="${saved}">${saved}</option>` : '';
  render(field('workMode'), html`<option value="">—</option>${WORK_MODES.map(mode => html`<option value="${mode}">${t(WORK_MODE_NAMES[mode])}</option>`)}${other}`);
}

function showStatus() {
  render($('#f-status'), html`${STATUSES.map(status => html`<button type="button" class="st s-${status}" data-status="${status}" aria-pressed="${String(picked === status)}">${icon(STATUS_ICONS[status])}${t(STATUS_NAMES[status])}</button>`)}`);
  field('sentDate').disabled = picked === 'saved';        // what is only saved for later has not been sent
}

function pick(status) {
  const wasSaved = picked === 'saved', before = picked;
  picked = status;
  if (wasSaved && status !== 'saved' && !field('sentDate').value) field('sentDate').value = today();
  showStatus();
  // moving to "Interview" suggests its next step: the fields open, ready for the date
  if (status === 'interview' && before !== 'interview' && (!stepOpen || !field('next-date')?.value)) {
    if (!stepOpen) { stepOpen = true; drawNext({ kind: 'interview' }); } else field('next-kind').value = 'interview';
    return focusDate();
  }
  $(`#f-status [data-status="${status}"]`)?.focus();
}

function showHistory(application) {
  const steps = application ? application.history : [];
  $('#f-history').hidden = !steps.length;
  const now = today();
  const shown = step => {
    if (!step.step) return statusChip(step.status);
    const kind = t(NEXT_KIND_NAMES[step.step]);
    return step.cancelled ? html`<span class="hist-done">${icon('x')}${t('app.history.cancelled', { kind })}</span>`
      : html`<span class="hist-done">${icon('check')}${t('app.history.done', { kind })}</span>`;
  };
  // what a reply in the mail wrote (see replies.js) says so
  const byMail = step => step.by === 'mail' ? html`<span class="hist-mail" title="${t('app.history.by_mail')}" aria-label="${t('app.history.by_mail')}" role="img">${icon('mail')}</span>` : '';
  render($('#f-history'), html`<b>${t('app.history')}</b>${join(steps.map(step => html`${shown(step)}${byMail(step)}${isDay(step.date) ? format.shortDate(step.date, now) : ''}`), html`<span aria-hidden="true">→</span>`)}`);
}

// ---------- the next step ----------

// What the fields of a step start with
function stepValues(step) {
  return { kind: step.kind, date: stepDay(step), time: stepTime(step), minutes: step.minutes ? String(step.minutes) : '', note: step.note };
}

function drawNext(values = {}) {
  const block = $('#f-next');
  const label = html`<span class="nx-t" id="f-next-label">${t('app.next')}</span>`;
  if (!stepOpen) {
    return render(block, html`<div class="nx-h">${label}<button type="button" class="go-link" data-next="add">${icon('plus')}${t('app.next.add')}</button></div>`);
  }
  const lengths = [...new Set([...LENGTHS, ...(values.minutes ? [Number(values.minutes)] : [])])].sort((a, b) => a - b);
  render(block, html`<div class="nx-h">${label}<span class="push"></span>
      ${editing ? html`<button type="button" class="go-link" data-next="calendar">${icon('calendar')}${t('app.next.calendar')}</button>` : ''}
      <button type="button" class="go-link quiet-link" data-next="remove">${t('app.next.remove')}</button></div>
    <div class="nx-due" id="f-next-due" role="status" hidden></div>
    <div class="nx-fields">
      <label><span>${t('app.next.kind')}</span><span class="selw"><select class="in" id="f-next-kind">${NEXT_KINDS.map(kind => html`<option value="${kind}"${kind === values.kind ? html` selected` : ''}>${t(NEXT_KIND_NAMES[kind])}</option>`)}</select>${icon('down')}</span></label>
      <label><span>${t('app.next.date')}</span><input class="in" type="date" id="f-next-date" value="${values.date || ''}"></label>
      <label><span>${t('app.next.time')}</span><input class="in" type="time" id="f-next-time" value="${values.time || ''}"></label>
      <label><span>${t('app.next.length')}</span><span class="selw"><select class="in" id="f-next-minutes"><option value="">—</option>${lengths.map(minutes => html`<option value="${minutes}"${String(minutes) === values.minutes ? html` selected` : ''}>${format.duration(minutes)}</option>`)}</select>${icon('down')}</span></label>
      <label class="nx-note"><span>${t('app.next.note')}</span><input class="in" id="f-next-note" maxlength="${NOTE_MAX}" autocomplete="off" placeholder="${t('app.next.note.placeholder')}" value="${values.note || ''}"></label>
    </div>`);
  paintDue();
}

// The step as the fields have it now: { next (null without a day), missing (something was typed, but no day) }
function typedStep() {
  if (!stepOpen || !field('next-date')) return { next: null, missing: false };
  const date = field('next-date').value, time = field('next-time').value, minutes = field('next-minutes').value, note = field('next-note').value;
  const next = makeNext({ kind: field('next-kind').value, date, time, minutes, note });
  return { next, missing: !next && !!(time || minutes || note.trim()) };
}

// "Was it done?", while the step of the card is the saved one and its time has gone by
function paintDue() {
  const line = $('#f-next-due');
  if (!line) return;
  const { next } = typedStep(), due = !!editing && !!next && !!savedStep && sameNext(next, savedStep) && isPassed(next);
  line.hidden = !due;
  render(line, due ? html`${icon('alert')}<span class="txt"><b>${t('next.due')}</b> ${stepLabel(next, today())}</span>
    <button type="button" class="btn sm" data-next="done">${icon('check')}${t('app.next.done')}</button>
    <button type="button" class="btn sm" data-next="change">${t('app.next.change')}</button>` : html``);
}

function focusDate() {
  const input = field('next-date');
  if (!input) return;
  input.focus();
  try { input.showPicker?.(); } catch { /* the browser only opens it on a click: the field has the cursor */ }
}

function nextClick(event) {
  const button = event.target.closest('[data-next]');
  if (!button) return;
  const what = button.dataset.next;
  if (what === 'add') {
    stepOpen = true;
    drawNext({ kind: picked === 'interview' || picked === 'applied' ? 'interview' : 'other' });
    return focusDate();
  }
  if (what === 'remove') {
    stepOpen = false;
    drawNext();
    return $('#f-next [data-next="add"]')?.focus();
  }
  if (what === 'change') return focusDate();
  if (what === 'calendar') return stepToCalendar(button);
  if (what === 'done') return stepDone();
}

// The step of the card, as a calendar file: what the card says now, saved or not
function stepToCalendar(button) {
  const application = findApplication(editing), { next } = typedStep();
  if (!application) return;
  if (!next) {
    field('next-date').setCustomValidity(t('app.next.date_missing'));
    return field('next-date').reportValidity();
  }
  const company = field('company').value.trim() || application.company;
  calendarMenu(button, { ...application, company, role: field('role').value.trim(), link: field('link').value.trim(), next }, fileName(company, stepDay(next)));
}

// It was done: into the history at once, with "Undo"
function stepDone() {
  const id = editing, result = completeNext(id);
  if (!result) return;
  savedStep = null;
  stepOpen = false;
  drawNext();
  showHistory(result.application);
  $('#f-next [data-next="add"]')?.focus();
  undoable(t('apps.toast.step_done', { company: result.application.company, kind: t(NEXT_KIND_NAMES[result.step.kind]) }), () => {
    const undone = result.undo();
    // the card may still be open on it: it shows the step again
    if (undone && dialog().open && editing === id) {
      const application = findApplication(id);
      savedStep = application?.next || null;
      stepOpen = !!savedStep;
      drawNext(savedStep ? stepValues(savedStep) : {});
      showHistory(application);
    }
    return undone;
  });
}

function showLogo() {
  const url = field('logo').value;
  $('#f-logo-shown').hidden = !url;
  render($('#f-logo-shown'), url ? logo(field('company').value, url) : html``);
}

// The lists are drawn again after a change, so the row that opened the card is another element by then: once
// everything is in place, the focus goes to the row of that application in the screen in sight
function focusRow(id) {
  setTimeout(() => $(`.view:not([hidden]) .row[data-id="${CSS.escape(id)}"]`)?.focus({ preventScroll: true }));
}

const formFields = () => Object.fromEntries(FORM_FIELDS.map(name => [name, field(name).value]));

function save(event) {
  event.preventDefault();
  const fields = formFields();
  const company = fields.company.trim();
  if (!company) return field('company').focus();
  const step = typedStep();
  if (step.missing) {
    field('next-date').setCustomValidity(t('app.next.date_missing'));
    return field('next-date').reportValidity();
  }
  if (findApplication(editing)) {
    // only what was changed here: a reply in the mail, or another tab, may have changed the rest while it was open
    const edited = { ...editedFields(opened.fields, fields), ...(sameNext(step.next, savedStep) ? {} : { next: step.next }) };
    const result = updateApplication(editing, edited, picked === opened.status ? null : picked);
    dialog().close();
    if (result?.changed) undoable(t('apps.toast.saved', { company }), result.undo);
    focusRow(editing);
  } else {
    // a new one, or one that another tab has deleted meanwhile: what the card holds is not lost
    const { application, undo } = addApplication({ ...fields, next: step.next }, picked);
    dialog().close();
    undoable(t('apps.toast.added', { company }), undo);
    focusRow(application.id);
  }
}

function remove() {
  const result = editing && removeApplication(editing);
  dialog().close();
  if (result) undoable(t('apps.toast.deleted', { company: result.application.company }), result.undo);
}

// ---------- reading the posting from its link ----------

// What is said under the link: `kind` is "reading", "ok", "error" or "" (plain); `warning` is added on its own line
function showReading(kind, text, warning = '') {
  const status = $('#read-status'), button = $('#btn-read');
  status.className = 'full read-status' + (kind === 'ok' || kind === 'error' ? ' ' + kind : '');
  render(status, html`${text}${warning ? html`<span class="warn">${warning}</span>` : ''}`);
  status.hidden = !text && !warning;
  button.disabled = kind === 'reading';
  button.firstElementChild.textContent = kind === 'reading' ? t('app.read.busy') : t('app.read');
}

function forgetReading() {
  reading++;                  // drops the reading that may be under way
  readValues = {};
  for (const input of $$('#form-application .auto')) input.classList.remove('auto');
  showReading('', '');
}

// Only fills in the fields that are empty or that an earlier reading filled in. Returns the ones it wrote
function fill(found) {
  const written = [];
  for (const name of READ_FIELDS) {
    const value = String(found[name] || '').trim(), input = field(name);
    if (!value || (input.value.trim() && input.value !== readValues[name])) continue;
    input.value = value;
    if (input.value !== value) continue;      // a value the list does not have
    readValues[name] = value;
    input.classList.add('auto');
    if (FIELD_NAMES[name]) written.push(name);
  }
  if (found.link) field('link').value = found.link;
  showLogo();
  return written;
}

const named = names => format.list(names.map(name => t(FIELD_NAMES[name])));

async function read() {
  const link = field('link').value.trim();
  if (!link) return field('link').focus();
  if (!looksLikeLink(link)) return showReading('error', t('reader.not_a_link'));
  const number = ++reading;
  const same = duplicateOf(link, editing);
  const warning = same ? t('reader.duplicate', { company: same.company, status: t(STATUS_NAMES[same.status]) }) : '';
  showReading('reading', t('reader.reading'), warning);
  try {
    const found = await readPosting(safeUrl(link));
    if (number !== reading) return;
    const written = fill(found);
    const missing = ['role', 'company'].filter(name => !field(name).value.trim());
    const lines = [written.length ? t('reader.filled', { fields: named(written) }) : t('reader.nothing_new')];
    if (missing.length) lines.push(t('reader.missing', { fields: named(missing) }));
    showReading(written.length ? 'ok' : '', lines.join(' '), warning);
  } catch (error) {
    if (number !== reading) return;
    if (!(error instanceof ApiError)) throw error;
    fill(error.fields || {});
    const text = error.kind === 'network' ? t('reader.no_server') : error.status === 404 ? t('reader.old_server')
      : error.message ? t('reader.failed', { reason: error.message }) : t('reader.failed_status', { status: error.status });
    showReading('error', text, warning);
  }
}

// ---------- logos of the applications saved without one ----------

/** Look for the logo of every saved application that has a link and no logo: once per application, one at a time,
 *  by reading its posting. Only when the settings of the server ask for it (reader.auto_logo_recovery). */
export async function recoverLogos() {
  const pause = ms => new Promise(done => setTimeout(done, ms));
  for (const id of data.applications.filter(a => a.link && !a.logo && !a.logoCheckedOn).map(a => a.id)) {
    const application = findApplication(id);      // the list may have changed in the meantime
    if (!application) continue;
    let found = '';
    try { found = (await readPosting(safeUrl(application.link))).logo || ''; }
    catch (error) { if (error.retryLater) return; }      // no server, or the site is turning requests away: on another visit
    setLogo(id, found, today());
    await pause(1000);
  }
}
