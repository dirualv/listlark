// Settings: the CV and the profile written from it. Two widgets of the settings page (Settings › You), and one
// section of the welcome guide (see views/settings.js and views/welcome.js).
//
// The CV is uploaded (chosen, or dropped on the section: a PDF, a Word document or a text) and the server takes its
// text out on this computer; when it cannot (a PDF without the library that reads them), the section says how it
// will be read, offers to paste the text and shows the command that installs the library. The profile is written by
// the AI from the CV, in the language of the page (it is said first that the CV is sent to the engine, and the wait
// is shown while it lasts: minutes, with a model of this computer), and is then an ordinary form the user corrects
// and saves. When the CV changes, the profile says it was written from the one before and offers to write it again;
// nothing is written again by itself.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { today } from '../dates.js';
import { deleteCv, generateProfile, getCv, getProfile, saveCvText, saveProfile, uploadCv } from '../api.js';
import { CV_MAX_BYTES, MAX_YEARS, PROFILE_ENTRIES, PROFILE_LISTS, PROFILE_TEXTS, SENIORITY, cvContentType, engineName, profileFromForm, profileProblem, readProfile } from '../ai.js';
import { errorText } from '../errors.js';
import { metersChanged } from '../feed.js';
import { command } from '../parts.js';
import { $, $$, icon, toast } from '../ui.js';
import { mustWait } from '../press.js';
import { currentEngine, onEngineChange } from './engine.js';
import { addRow, elapsed, engineLabel, failure, fit, fitAll, fitOnResize, keepFocus, sayIn } from './shared.js';

const SENIORITY_NAMES = { entry: 'ai.seniority.entry', junior: 'ai.seniority.junior', mid: 'ai.seniority.mid', senior: 'ai.seniority.senior', lead: 'ai.seniority.lead', executive: 'ai.seniority.executive' };
const LIST_LABELS = { skills: 'ai.profile.skills', sectors: 'ai.profile.sectors', wants: 'ai.profile.wants', avoids: 'ai.profile.avoids', locations: 'ai.profile.locations' };
// The languages of the app, as a sentence in the language of the page names them
const LANGUAGE_WORDS = { es: 'ai.language.es', en: 'ai.language.en', de: 'ai.language.de' };
const ACCEPT = '.pdf,.docx,.txt,.md,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown';

let cv = null;                  // GET /api/v1/cv: { cv, pdf_library }, or null while it is not known
let profile = null;             // GET /api/v1/profile, or null while it is not known
let uploading = '';             // the name of the file being uploaded
let pasting = false;            // the box to paste the text of the CV is open
let deleting = false;           // "delete the CV?" waits for its answer
let generating = null;          // { startedAt } while the AI writes the profile
let regenerating = false;       // "write it again?" waits for its answer
let draft = null;               // the profile as it has been corrected, until it is saved: it stays whatever is drawn, or looked at, meanwhile
let clock = null;
let asked = 0;
let ownTitle = false;           // the profile is a widget of its own, with its title (the settings page)

// The section is only on the page while the page that shows it is in sight
const open = () => !!$('#cv-body');

/** Once, when the page starts. */
export function mount() {
  onEngineChange(() => { if (open()) drawProfile(); });
  fitOnResize('#form-prof');
  // A file dropped anywhere else would make the browser leave the page to show it
  for (const type of ['dragover', 'drop']) {
    document.addEventListener(type, event => { if (event.dataTransfer?.types?.includes('Files')) event.preventDefault(); });
  }
}

/** The section, for the welcome guide: the CV and the profile under it. Once it is on the page, paint() fills it in. */
export function section() {
  ownTitle = false;
  return html`<section class="section" id="set-cv"><h3>${t('ai.cv.title')}</h3><p>${t('ai.cv.text')}</p>
    <div class="ai-body" id="cv-body"><span class="none">${t('settings.sources.loading')}</span></div>
    <div class="ai-body" id="prof-body"></div></section>`;
}

/** The CV, a widget of the settings page (files can be dropped on it). */
export function cvSection() {
  return html`<section class="section" id="set-cv"><h3>${t('ai.cv.file.title')}</h3><p>${t('ai.cv.file.text')}</p>
    <div class="ai-body" id="cv-body"><span class="none">${t('settings.sources.loading')}</span></div></section>`;
}

/** The profile written from it, another widget. Once both are on the page, paint() fills them in. */
export function profileSection() {
  ownTitle = true;
  return html`<section class="section" id="set-profile"><h3>${t('ai.profile.title')}</h3><p>${t('ai.profile.text')}</p>
    <div class="ai-body" id="prof-body"><span class="none">${t('settings.sources.loading')}</span></div></section>`;
}

/** Ask the server and draw the section (each time the page is drawn). */
export async function paint() {
  const number = ++asked;
  regenerating = deleting = false;
  try {
    const [found, written] = await Promise.all([getCv(), getProfile()]);
    if (number !== asked) return;
    cv = found;
    profile = written;
    drawCv();
    drawProfile();
  } catch (error) {
    if (number !== asked || !$('#cv-body')) return;
    render($('#cv-body'), html`<p class="said error">${failure(error)}</p>`);
    if (ownTitle && $('#prof-body')) render($('#prof-body'), html``);      // said once, in the widget of the CV
  }
}

const engineNow = () => currentEngine();
// ---------- the CV ----------

function size(bytes) {
  return bytes >= 1024 * 1024 ? t('ai.cv.size_mb', { size: format.number(bytes / (1024 * 1024), { maximumFractionDigits: 1 }) })
    : t('ai.cv.size_kb', { size: format.number(Math.max(1, Math.round(bytes / 1024))) });
}

function readingLine(file) {
  const library = cv?.pdf_library || {};
  if (file.text?.available) {
    return html`<p class="said ok">${t(file.text.method === 'pasted' ? 'ai.cv.read_pasted' : 'ai.cv.read', { count: file.text.chars })}</p>`;
  }
  if (file.reading === 'engine') return html`<p class="said">${t('ai.cv.read_engine', { engine: engineLabel(engineNow()) })}</p>`;
  return html`<p class="said warn">${t(library.installed ? 'ai.cv.read_scan' : 'ai.cv.read_paste')}</p>${!library.installed && library.command ? command(library.command) : ''}`;
}

// `needed`: the CV can only be read this way, so the box cannot be put away
function pasteForm(needed = false) {
  return html`<form class="paste" id="form-cv-text"><label><span>${t('ai.cv.paste.label')}</span><textarea class="in" id="cv-text" maxlength="60000" placeholder="${t('ai.cv.paste.placeholder')}"></textarea></label>
    <div class="line-of"><button class="btn sm primary">${t('ai.cv.paste.save')}</button>${needed ? '' : html`<button type="button" class="btn sm quiet" id="cv-paste-cancel">${t('dialog.cancel')}</button>`}</div></form>`;
}

function drawCv() {
  const body = $('#cv-body');
  if (!body || !cv || mustWait(drawCv)) return;
  const file = cv.cv;
  const picker = html`<input type="file" id="cv-file" accept="${ACCEPT}" hidden>`;
  if (uploading) return render(body, html`<p class="said">${t('ai.cv.uploading', { file: uploading })}</p>${picker}`);
  if (!file) {
    return keepFocus(body, () => render(body, html`<div class="drop" id="cv-drop">${icon('upload')}<div><b>${t('ai.cv.drop')}</b>
        <span>${t('ai.cv.drop.or')} <button type="button" class="go-link" id="cv-choose">${t('ai.cv.choose')}</button> · ${t('ai.cv.kinds')}</span></div></div>${picker}
      <p class="said" id="cv-said" role="status"></p>
      ${pasting ? pasteForm() : html`<p class="fine"><button type="button" class="go-link" id="cv-paste-open">${t('ai.cv.paste.open')}</button></p>`}`));
  }
  const when = file.uploaded_at ? t('ai.cv.uploaded', { when: format.ago(file.uploaded_at) }) : '';
  const facts = [file.kind === 'docx' ? 'Word' : file.kind.toUpperCase(), size(file.size), when].filter(Boolean).join(' · ');
  const needsText = !file.text?.available && file.reading === 'paste';
  keepFocus(body, () => render(body, html`<div class="cv-file drop" id="cv-drop">${icon('id')}<div class="t"><b>${file.name}</b><span>${facts}</span></div>
      <div class="line-of"><button type="button" class="btn sm" id="cv-choose">${icon('upload')}${t('ai.cv.replace')}</button>
        <button type="button" class="btn sm quiet danger" id="cv-delete">${t('ai.cv.delete')}</button></div></div>${picker}
    ${readingLine(file)}
    ${deleting ? html`<div class="note-box"><b>${t('ai.cv.delete.confirm')}</b><div class="line-of"><button type="button" class="btn sm primary" id="cv-delete-yes">${t('ai.cv.delete.yes')}</button><button type="button" class="btn sm" id="cv-delete-no">${t('dialog.cancel')}</button></div></div>` : ''}
    <p class="said" id="cv-said" role="status"></p>
    ${pasting || needsText ? pasteForm(needsText) : html`<p class="fine"><button type="button" class="go-link" id="cv-paste-open">${t('ai.cv.paste.instead')}</button></p>`}`));
}

function sayCv(text, tone) {
  if (!sayIn($('#cv-said'), text, tone)) toast(text);
}

async function upload(file) {
  if (!file) return;
  const type = cvContentType(file.name, file.type);
  if (!type) return sayCv(errorText({ code: 'cv_type_unsupported', params: { content_type: file.type || file.name.split('.').pop() } }), 'error');
  if (file.size > CV_MAX_BYTES) return sayCv(errorText({ code: 'file_too_large', params: { max_bytes: CV_MAX_BYTES } }), 'error');
  uploading = file.name;
  drawCv();
  try {
    cv = await uploadCv(file);
    pasting = false;
    uploading = '';
    drawCv();
    sayCv(t('ai.cv.uploaded_toast', { file: file.name }), 'ok');
    profile = await getProfile();       // the profile may now be out of date
    drawProfile();
  } catch (error) {
    uploading = '';
    drawCv();
    sayCv(failure(error), 'error');
  }
}

async function sendText() {
  const area = $('#cv-text'), text = area.value.trim();
  if (!text) return area.focus();
  try {
    cv = await saveCvText(text);
    pasting = false;
    drawCv();
    sayCv(t('ai.cv.text_saved'), 'ok');
    profile = await getProfile();
    drawProfile();
  } catch (error) {
    sayCv(failure(error), 'error');
  }
}

async function forget() {
  try {
    cv = await deleteCv();
    deleting = pasting = false;
    drawCv();
    toast(t('ai.cv.deleted'));
    profile = await getProfile();
    drawProfile();
  } catch (error) {
    sayCv(failure(error), 'error');
  }
}

/** Something is dragged over the page, or dropped on it: true if it was over this section. */
export function drag(event) {
  const zone = event.target.closest?.('#set-cv') || event.target.closest?.('.widget:has(#set-cv)');
  if (!zone || !event.dataTransfer?.types?.includes('Files')) return false;
  event.preventDefault();
  const drop = $('#cv-drop');
  if (event.type === 'dragover') drop?.classList.add('over');
  if (event.type === 'dragleave' && !zone.contains(event.relatedTarget)) drop?.classList.remove('over');
  if (event.type === 'drop') { drop?.classList.remove('over'); upload(event.dataTransfer.files?.[0]); }
  return true;
}

// ---------- the profile ----------

const lines = list => list.join('\n');

function removeButton() {
  return html`<button type="button" class="ib" data-remove-entry title="${t('profile.edit.remove')}" aria-label="${t('profile.edit.remove')}">${icon('x')}</button>`;
}

function experienceRow(entry = {}) {
  const limits = PROFILE_ENTRIES.experience[1];
  return html`<div class="xp" data-entry="experience">
    <input class="in xp-role" data-field="role" value="${entry.role || ''}" maxlength="${limits.role}" placeholder="${t('ai.profile.xp.role')}" aria-label="${t('ai.profile.xp.role')}">
    <input class="in" data-field="organisation" value="${entry.organisation || ''}" maxlength="${limits.organisation}" placeholder="${t('ai.profile.xp.organisation')}" aria-label="${t('ai.profile.xp.organisation')}">
    <input class="in" data-field="period" value="${entry.period || ''}" maxlength="${limits.period}" placeholder="${t('ai.profile.xp.period')}" aria-label="${t('ai.profile.xp.period')}">${removeButton()}
    <textarea class="in" data-field="summary" rows="2" maxlength="${limits.summary}" placeholder="${t('ai.profile.xp.summary')}" aria-label="${t('ai.profile.xp.summary')}">${entry.summary || ''}</textarea></div>`;
}

function languageRow(entry = {}) {
  const limits = PROFILE_ENTRIES.languages[1];
  return html`<div class="lang" data-entry="languages">
    <input class="in" data-field="language" value="${entry.language || ''}" maxlength="${limits.language}" placeholder="${t('ai.profile.lang.language')}" aria-label="${t('ai.profile.lang.language')}">
    <input class="in" data-field="level" value="${entry.level || ''}" maxlength="${limits.level}" placeholder="${t('ai.profile.lang.level')}" aria-label="${t('ai.profile.lang.level')}">${removeButton()}</div>`;
}

function listBox(name, content, wide = false) {
  return html`<label${wide ? html` class="full"` : ''}><span>${t(LIST_LABELS[name])} <small>${t('ai.profile.one_per_line')}</small></span><textarea class="in" name="${name}" rows="2">${lines(content[name])}</textarea></label>`;
}

// The profile in four parts, one under the other, each with its title: who the person is, what they have done, the
// languages they speak, and what they know and want. Every text grows with what it says (see `fit`)
function form(content) {
  return html`<form class="prof" id="form-prof" autocomplete="off">
    <section class="prof-part"><h4 class="prof-h">${t('ai.profile.part.about')}</h4><div class="prof-grid">
      <label class="full"><span>${t('ai.profile.headline')}</span><input class="in" name="headline" value="${content.headline}" maxlength="${PROFILE_TEXTS.headline}"></label>
      <label class="full"><span>${t('ai.profile.summary')}</span><textarea class="in" name="summary" rows="2" maxlength="${PROFILE_TEXTS.summary}">${content.summary}</textarea></label>
      <label><span>${t('ai.profile.seniority')}</span><span class="selw"><select class="in" name="seniority"><option value="">${t('ai.seniority.none')}</option>
        ${SENIORITY.map(level => html`<option value="${level}"${content.seniority === level ? html` selected` : ''}>${t(SENIORITY_NAMES[level])}</option>`)}</select>${icon('down')}</span></label>
      <label><span>${t('ai.profile.years')}</span><input class="in" name="years_experience" type="number" min="0" max="${MAX_YEARS}" step="1" inputmode="numeric" value="${content.years_experience ?? ''}"></label>
    </div></section>
    <section class="prof-part"><h4 class="prof-h">${t('ai.profile.experience')}</h4>
      <div class="prof-rows xp-rows" id="prof-experience">${content.experience.map(experienceRow)}</div>
      <div class="line-of"><button type="button" class="btn sm" id="prof-add-experience">${icon('plus')}${t('ai.profile.experience.add')}</button></div></section>
    <section class="prof-part"><h4 class="prof-h">${t('ai.profile.languages')}</h4>
      <div class="prof-rows lang-rows" id="prof-languages">${content.languages.map(languageRow)}</div>
      <div class="line-of"><button type="button" class="btn sm" id="prof-add-language">${icon('plus')}${t('ai.profile.languages.add')}</button></div></section>
    <section class="prof-part"><h4 class="prof-h">${t('ai.profile.part.looking')}</h4><div class="prof-grid">
      ${listBox('skills', content)}${listBox('sectors', content)}${listBox('wants', content)}${listBox('avoids', content)}${listBox('locations', content, true)}
      <label class="full"><span>${t('ai.profile.notes')}</span><textarea class="in" name="notes" rows="2" maxlength="${PROFILE_TEXTS.notes}" placeholder="${t('ai.profile.notes.placeholder')}">${content.notes}</textarea></label>
    </div></section>
    <div class="prof-actions line-of"><button class="btn primary" id="prof-save" disabled>${t('ai.profile.save')}</button>
      <button type="button" class="btn quiet" id="prof-generate">${t('ai.profile.again')}</button><p class="said" id="prof-said" role="status"></p></div></form>`;
}

function meta(written) {
  const parts = [];
  if (written.generated_at) parts.push(t('ai.profile.written', { engine: engineName(written.engine), date: format.shortDate(written.generated_at.slice(0, 10), today()) }));
  if (written.edited_at) parts.push(t('ai.profile.edited', { date: format.shortDate(written.edited_at.slice(0, 10), today()) }));
  if (LANGUAGE_WORDS[written.language] && written.language !== language()) parts.push(t('ai.profile.in_language', { language: t(LANGUAGE_WORDS[written.language]) }));
  return parts.length ? html`<p class="fine">${parts.join(' · ')}</p>` : '';
}

function drawProfile() {
  const body = $('#prof-body');
  if (!body || !profile || mustWait(drawProfile)) return;
  const engine = engineNow(), hasCv = !!cv?.cv, ready = !!engine?.engine;
  const heading = ownTitle ? '' : html`<h4>${t('ai.profile.title')}</h4>`;
  if (generating) {
    return render(body, html`${heading}<div class="working" role="status">${icon('sync', 'spin')}<div><b>${t('ai.profile.writing', { engine: engineLabel(engineNow()) })}</b>
      <span id="prof-elapsed">${elapsed(generating?.startedAt || Date.now())}</span><span>${t('ai.profile.writing.text')}</span></div></div>`);
  }
  const confirm = regenerating ? html`<div class="note-box"><b>${t('ai.profile.again.confirm')}</b><div class="line-of">
      <button type="button" class="btn sm primary" id="prof-generate-yes">${t('ai.profile.again.yes')}</button><button type="button" class="btn sm" id="prof-generate-no">${t('dialog.cancel')}</button></div></div>` : '';
  if (!profile.profile) {
    const why = !hasCv ? t('ai.profile.needs_cv') : !ready ? t('ai.profile.needs_engine') : t('ai.profile.sent', { engine: engineLabel(engineNow()) });
    return keepFocus(body, () => render(body, html`${heading}<p class="muted">${t('ai.profile.none')}</p>
      <div class="line-of"><button type="button" class="btn primary" id="prof-generate"${hasCv && ready ? '' : html` disabled`}>${t('ai.profile.generate')}</button>
        ${!ready ? html`<button type="button" class="go-link" data-go-section="set-engine">${t('ai.profile.choose_engine')}</button>` : ''}</div>
      <p class="fine">${why}</p><p class="said" id="prof-said" role="status"></p>`));
  }
  keepFocus(body, () => render(body, html`${heading}${meta(profile)}
    ${profile.out_of_date ? html`<p class="ai-note warn">${icon('alert')}<span>${t('ai.profile.out_of_date')} <button type="button" class="go-link" id="prof-generate-old">${t('ai.profile.again')}</button></span></p>` : ''}
    ${confirm}${form(draft || readProfile(profile.profile))}`));
  $('#prof-save').disabled = !draft;
  fitAll('#form-prof');
}

function sayProfile(text, tone) {
  if (!open() || !sayIn($('#prof-said'), text, tone)) toast(text);
}

async function generate() {
  if (generating) return;
  regenerating = false;
  generating = { startedAt: Date.now() };
  drawProfile();
  clock = setInterval(() => { const line = $('#prof-elapsed'); if (line) line.textContent = elapsed(generating?.startedAt || Date.now()); }, 1000);
  try {
    profile = await generateProfile(language());
    draft = null;
    generating = null;
    if (open()) drawProfile();
    metersChanged();
    toast(t('ai.profile.written_toast'));
  } catch (error) {
    generating = null;
    if (open()) drawProfile();
    sayProfile(failure(error), 'error');
  } finally {
    clearInterval(clock);
  }
}

// The profile as the form holds it now
function typed() {
  const formElement = $('#form-prof');
  const field = name => formElement.elements[name]?.value ?? '';
  const entries = kind => $$(`[data-entry="${kind}"]`, formElement).map(row => Object.fromEntries($$('[data-field]', row).map(input => [input.dataset.field, input.value])));
  return profileFromForm({
    ...Object.fromEntries([...Object.keys(PROFILE_TEXTS), ...Object.keys(PROFILE_LISTS), 'seniority', 'years_experience'].map(name => [name, field(name)])),
    experience: entries('experience'), languages: entries('languages'),
  });
}

// The control where a part of the profile is written: "skills", "experience[2].role"…
function controlOf(field) {
  const formElement = $('#form-prof'), entry = field.match(/^(experience|languages)(?:\[(\d+)\](?:\.(\w+))?)?$/);
  if (entry) {
    const rows = $$(`[data-entry="${entry[1]}"]`, formElement).filter(row => $$('[data-field]', row).some(input => input.value.trim()));
    const row = rows[Number(entry[2] || 0)];
    return (row && $(`[data-field="${entry[3] || Object.keys(PROFILE_ENTRIES[entry[1]][1])[0]}"]`, row)) || $(`#prof-add-${entry[1] === 'experience' ? 'experience' : 'language'}`);
  }
  return formElement.elements[field.replace(/\[\d+\]$/, '')] || null;
}

function point(problem) {
  const control = controlOf(problem.field);
  const text = problem.kind === 'count' ? t('ai.profile.too_many', { count: problem.max })
    : problem.kind === 'years' ? t('ai.profile.years_range', { max: problem.max })
      : problem.kind === 'length' ? t('ai.profile.too_long', { count: problem.max }) : t('ai.profile.invalid');
  if (!control?.setCustomValidity) return sayProfile(text, 'error');
  control.setCustomValidity(text);
  control.reportValidity();
}

async function save() {
  const content = typed(), problem = profileProblem(content);
  if (problem) return point(problem);
  const button = $('#prof-save');
  button.disabled = true;
  try {
    profile = await saveProfile(content);
    draft = null;
    metersChanged();
    drawProfile();
    sayProfile(t('ai.profile.saved'), 'ok');
  } catch (error) {
    button.disabled = false;
    if (error.code === 'invalid_value' && typeof error.params?.field === 'string' && controlOf(error.params.field)) point({ field: error.params.field, kind: 'invalid' });
    else sayProfile(failure(error), 'error');
  }
}

function dirty() {
  draft = typed();
  $('#prof-save').disabled = false;
}

// ---------- what the user does ----------

/** A click inside the page: true if it was one of this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#cv-choose')) { $('#cv-file')?.click(); return true; }
  if (on('#cv-paste-open')) { pasting = true; drawCv(); $('#cv-text')?.focus(); return true; }
  if (on('#cv-paste-cancel')) { pasting = false; drawCv(); return true; }
  if (on('#cv-delete')) { deleting = true; drawCv(); $('#cv-delete-yes')?.focus(); return true; }
  if (on('#cv-delete-no')) { deleting = false; drawCv(); return true; }
  if (on('#cv-delete-yes')) { forget(); return true; }
  if (on('#prof-generate, #prof-generate-old')) {
    if (profile?.profile) { regenerating = true; drawProfile(); $('#prof-generate-yes')?.focus(); } else generate();
    return true;
  }
  if (on('#prof-generate-yes')) { generate(); return true; }
  if (on('#prof-generate-no')) { regenerating = false; drawProfile(); return true; }
  if (on('#prof-add-experience')) { addRow($('#prof-experience'), experienceRow()); dirty(); return true; }
  if (on('#prof-add-language')) { addRow($('#prof-languages'), languageRow()); dirty(); return true; }
  if (on('[data-remove-entry]')) { on('[data-entry]').remove(); dirty(); return true; }
  return false;
}

/** A change inside the page: true if it was one of this section's. */
export function change(event) {
  if (event.target.id !== 'cv-file') return false;
  const file = event.target.files?.[0];
  event.target.value = '';
  upload(file);
  return true;
}

/** Typing inside the page: true if it was in this section. */
export function input(event) {
  if (!event.target.closest('#form-prof')) return false;
  event.target.setCustomValidity?.('');
  if (event.target.matches('textarea')) fit(event.target);
  dirty();
  return true;
}

/** A form of this section sent: true if it was one of them. */
export function submit(form) {
  if (form.id === 'form-cv-text') { sendText(); return true; }
  if (form.id === 'form-prof') { save(); return true; }
  return false;
}
