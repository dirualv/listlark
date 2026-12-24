// "My details": what the user copies again and again into application forms (name, e-mail, phone, LinkedIn,
// portfolio…). The menu of the header shows them, and a click on a line copies it; Settings › You is where they are
// added, changed, put in order and removed, each change saved at once.
//
// Each line of data has its name, its value (what is copied) and, if the user wants, another text to show instead
// of the value (a short "example.com/alex" for a long link). They start as the settings of the server list them
// (personal.fields) and, once changed here, are kept by the page like everything else, and written to the settings
// of the server too, so they are there for whoever opens Listlark next. The CV is a file the server holds: it can be
// downloaded, not changed from here.

import { html, render } from '../html.js';
import { t } from '../i18n.js';
import { fieldsFromRows, moveItem } from '../settingsmodel.js';
import { saveServerSettings } from '../serversettings.js';
import { cv, data, setProfile } from '../state.js';
import { $, $$, closeMenus, copyText, icon, onPopoverOpen, toast, undoable } from '../ui.js';
import { addRow, sayIn } from './shared.js';

let openSettings = () => {};          // given by main.js: the settings page at one of its parts

/** Once, when the page starts; `goToSettings(section)` opens the settings page at a part. */
export function mount(goToSettings) {
  openSettings = goToSettings;
  onPopoverOpen('pop-profile', fillMenu);
  $('#pop-profile').addEventListener('click', menuClick);
}

// ---------- the menu of the header ----------

function fillMenu(element) {
  const download = cv && cv.url.startsWith('/') ? html`<a class="copy" href="${cv.url}" download="${cv.name}" title="${t('profile.cv.download')}">
    <span>${t('profile.cv')}</span><b class="nw">${cv.name}</b><span class="ico">${icon('download')}</span></a>` : '';
  render(element, html`<h4>${t('profile.data.heading')}</h4>
    ${data.profile.map(field => html`<button type="button" class="copy" data-copy="${field.value}" title="${t('profile.copy', { label: field.label })}">
      <span class="nw">${field.label}</span><b class="nw">${field.display || field.value}</b><span class="ico">${icon('copy')}</span></button>`)}
    ${download}${data.profile.length || download ? '' : html`<p class="none">${t('profile.data.none')}</p>`}
    <div class="line"></div>
    <button type="button" class="mi plain" data-edit>${icon('gear')}<span><b>${t('profile.edit')}</b></span></button>`);
}

async function menuClick(event) {
  if (event.target.closest('[data-edit]')) { closeMenus(); return openSettings('set-personal'); }
  const line = event.target.closest('[data-copy]');
  if (!line) return;
  const copied = await copyText(line.dataset.copy);
  toast(copied ? t('copy.done') : t('copy.failed'));
  if (!copied) return;
  line.classList.add('copied');
  render($('.ico', line), icon('check'));
  setTimeout(() => { line.classList.remove('copied'); render($('.ico', line), icon('copy')); }, 1500);
}

// ---------- the widgets of the settings page ----------

/** The lines of data, a widget of the settings page. */
export function personalSection() {
  return html`<section class="section" id="set-personal"><h3>${t('personal.title')}</h3><p>${t('personal.text')}</p>
      <div class="pf-head" aria-hidden="true"><span>${t('profile.edit.label')}</span><span>${t('profile.edit.value')}</span><span>${t('personal.display')}</span></div>
      <div class="pf-rows" id="personal-fields"></div>
      <div class="line-of"><button type="button" class="btn sm" id="personal-add">${icon('plus')}${t('profile.edit.data.add')}</button></div>
      <p class="said" id="personal-said" role="status"></p></section>`;
}

/** Where the phrases are changed: in Summary itself. A small widget, for whoever looks for them here. */
export function phrasesSection() {
  return html`<section class="section" id="set-phrases"><h3>${t('settings.phrases.title')}</h3><p>${t('settings.phrases.text')}</p>
      <div class="line-of"><a class="btn sm" href="#summary">${t('settings.phrases.go')}</a></div></section>`;
}

function fieldRow(field, index, count) {
  const name = field.label || t('personal.untitled');
  return html`<div class="pf-row">
    <input class="in" data-part="label" value="${field.label}" placeholder="${t('profile.edit.label.placeholder')}" aria-label="${t('profile.edit.label')}" autocomplete="off">
    <input class="in" data-part="value" value="${field.value}" placeholder="${t('profile.edit.value.placeholder')}" aria-label="${t('profile.edit.value')}" autocomplete="off">
    <input class="in" data-part="display" value="${field.display || ''}" placeholder="${t('personal.display.placeholder')}" aria-label="${t('personal.display')}" autocomplete="off">
    <span class="pf-tools">
      <button type="button" class="ib" data-move="-1" title="${t('personal.up')}" aria-label="${t('personal.up_named', { name })}"${index === 0 ? html` disabled` : ''}>${icon('up')}</button>
      <button type="button" class="ib" data-move="1" title="${t('personal.down')}" aria-label="${t('personal.down_named', { name })}"${index === count - 1 ? html` disabled` : ''}>${icon('down')}</button>
      <button type="button" class="ib" data-remove-field title="${t('profile.edit.remove')}" aria-label="${t('personal.remove_named', { name })}">${icon('x')}</button></span></div>`;
}

/** Draw the lines of data as they are kept now (when the page is drawn, and after Undo). */
export function paint() {
  const fields = $('#personal-fields');
  if (fields) render(fields, html`${data.profile.map((field, index) => fieldRow(field, index, data.profile.length))}`);
}

/** Draw them again if they do not say what is kept (something else has changed it) and nothing is being typed in them.
 *  While the focus goes from one field to the next it is in neither: rows that are right are left as they are. */
export function refresh() {
  const widget = $('#set-personal');
  if (widget && !widget.contains(document.activeElement) && JSON.stringify(typed().fields) !== JSON.stringify(data.profile)) paint();
}

function rows() {
  return $$('#personal-fields .pf-row').map(row => ({ row, label: $('[data-part="label"]', row), value: $('[data-part="value"]', row), display: $('[data-part="display"]', row) }));
}

// What the rows say: { fields, half } (see fieldsFromRows)
function typed() {
  return fieldsFromRows(rows().map(({ label, value, display }) => ({ label: label.value, value: value.value, display: display.value })));
}

// The place of a row among the lines that are kept: a line with only its name or only its value is on screen and not
// among them (-1)
function keptIndex(row) {
  return rows().filter(({ label, value }) => label.value.trim() && value.value.trim()).findIndex(each => each.row === row);
}

// What is said under the lines of data
const say = (text, tone) => sayIn($('#personal-said'), text, tone);

// The server keeps a copy for whoever opens Listlark next; that it cannot be asked now is no reason to say anything
function mirror(fields) {
  saveServerSettings({ personal: { fields: fields.map(({ label, value, display }) => ({ label, value, display: display || '' })) } }).catch(() => {});
}

function keep(fields, said, { undo = true } = {}) {
  if (JSON.stringify(fields) === JSON.stringify(data.profile)) return;
  const back = setProfile(fields);
  mirror(fields);
  if (undo) undoable(said, () => { const done = back(); mirror(data.profile); paint(); return done; });
  else say(said, 'ok');
}

// Save what the rows say: a line with only its name or only its value is half written, and it is pointed out
function saveRows() {
  const list = rows(), { fields, half } = typed();
  for (const { label, value } of list) { label.setCustomValidity(''); value.setCustomValidity(''); }
  if (half >= 0) {
    const { label, value } = list[half], missing = label.value.trim() ? value : label;
    missing.setCustomValidity(t('profile.edit.incomplete'));
    missing.reportValidity();
  }
  keep(fields, t('personal.saved'), { undo: false });
}

/** A change inside the page: true if it was one of this section's. */
export function change(event) {
  if (event.target.closest('#personal-fields')) { saveRows(); return true; }
  return false;
}

/** Typing inside the page: true if it was in this section. */
export function input(event) {
  if (!event.target.closest('#personal-fields')) return false;
  event.target.setCustomValidity('');
  return true;
}

/** A click inside the page: true if it was one of this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#personal-add')) {
    addRow($('#personal-fields'), fieldRow({ label: '', value: '' }, data.profile.length, data.profile.length + 1));
    return true;
  }
  const row = on('.pf-row');
  if (row && (on('[data-move]') || on('[data-remove-field]'))) {
    const index = keptIndex(row), field = data.profile[index];
    if (!field) { row.remove(); return true; }           // a line that is not kept: it goes, nothing to undo
    if (on('[data-move]')) {
      const step = Number(on('[data-move]').dataset.move);
      keep(moveItem(data.profile, index, step), t('personal.moved', { name: field.label }));
      paint();
      $$('#personal-fields .pf-row')[index + step]?.querySelector(`[data-move="${step}"]:not([disabled])`)?.focus();
    } else {
      keep(data.profile.filter((_, at) => at !== index), t('personal.removed', { name: field.label }));
      paint();
    }
    return true;
  }
  return false;
}
