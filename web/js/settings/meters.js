// Settings: the meters. What the AI assesses of each offer, each one saying something the others do not: how well it
// fits the profile, what the company is like as a place to work (an opinion the AI writes from the internet), what
// it pays when it does not say so (read in its text or estimated from the internet), and the user's own criteria,
// described in plain words. A section of the settings page (see views/settings.js); the welcome guide shows only its
// master switch (see views/welcome.js).
//
// Everything applies the moment it changes (PUT /api/v1/meters), and the list of offers follows at once (feed.js):
// the master switch (off until the user turns it on: no job is sent to the AI before), whether each meter is shown,
// whether the reputation is assessed and the missing salaries estimated (and also with engines paid per use), and the
// criteria: added from a template in the language of the page or blank, named, described, switched on (off at first),
// shown or hidden, deleted (with "Undo"), at most as many as the server says. A criterion is saved as soon as it has
// a name and a description; until then it stays here as a draft.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { getMeters, saveMeters } from '../api.js';
import { CRITERION_DESCRIPTION, CRITERION_NAME, MAX_CRITERIA, chosenName, criteriaToSend, criterionReady, newCriterion } from '../ai.js';
import { setMeters } from '../feed.js';
import { $, $$, icon, menu, toast, undoable } from '../ui.js';
import { mustWait } from '../press.js';
import { currentEngine, onEngineChange } from './engine.js';
import { failure, fit, fitAll, fitOnResize, keepFocus, sayIn } from './shared.js';

let meters = null;          // GET /api/v1/meters, or null while it is not known
let rows = [];              // the criteria as the section has them: the saved ones and the drafts, in order
let drafts = 0;             // to tell drafts apart before they have an id
let saving = Promise.resolve();
let asked = 0;
let guided = false;         // drawn in the welcome guide: only the master switch
let said = { text: '', tone: '' };          // the line under the section: it stays when the section is drawn again

// The section is only on the page while the page that shows it is in sight
const open = () => !!$('#meters-body');

/** Once, when the page starts. */
export function mount() {
  onEngineChange(() => { if (open() && meters) paint(); });         // what the meters lack depends on it
  fitOnResize('#meters-body');
}

/** The section, for the settings page (its master switch by the title, as in the other widgets that are switched on)
 *  and the welcome guide (`guide`: only its master switch). Once it is on the page, paint() fills it in. */
export function section({ guide = false } = {}) {
  guided = guide;
  return html`<section class="section" id="set-meters">${guide ? html`<h3>${t('ai.meters.title')}</h3>`
    : html`<div class="w-h"><div class="w-t"><h3>${t('ai.meters.title')}</h3></div><span id="meters-switch"></span></div>`}<p>${t('ai.meters.text')}</p>
    <div class="ai-body" id="meters-body"><span class="none">${t('settings.sources.loading')}</span></div></section>`;
}

// What the server says of the criteria, and the ones being written that have not been saved yet
function keep(described) {
  meters = described;
  rows = [...(Array.isArray(described?.criteria) ? described.criteria : []).map(criterion => ({ ...criterion, key: criterion.id })), ...rows.filter(row => !row.id)];
}

/** Ask the server and draw the section (each time the page is drawn). */
export async function paint() {
  const number = ++asked;
  try {
    const described = await getMeters(language());
    if (number !== asked) return;
    said = { text: '', tone: '' };
    keep(described);
    draw();
  } catch (error) {
    if (number !== asked || !$('#meters-body')) return;
    render($('#meters-body'), html`<p class="said error">${failure(error)}</p>`);
  }
}

// ---------- drawing ----------

// The meters that search the internet, and what each one says of itself
const LOOKUPS = [
  { name: 'reputation', title: 'offers.col.company', verb: 'ai.meters.assess', text: 'ai.meters.reputation', paid: 'ai.meters.reputation.paid',
    noSearch: 'ai.meters.reputation.no_search', paidOff: 'ai.meters.reputation.paid_off' },
  { name: 'salary', title: 'offers.col.salary', verb: 'ai.meters.estimate', text: 'ai.meters.salary', paid: 'ai.meters.salary.paid',
    noSearch: 'ai.meters.salary.no_search', paidOff: 'ai.meters.salary.paid_off' },
];

const check = (id, on, label, extra = '') => html`<label class="check"><input type="checkbox" id="${id}"${on ? html` checked` : ''}${extra}><span>${label}</span></label>`;

// How much of the description is written, once it comes near the most it may have (typing stops there)
const lengthText = text => (text.length >= CRITERION_DESCRIPTION * .8 ? t('ai.criteria.length', { count: format.number(text.length), max: format.number(CRITERION_DESCRIPTION) }) : '');

// On the left, its name and what is done with it; beside them, what the AI should look at, as tall as what it says
function criterionRow(row) {
  const ready = criterionReady(row), key = row.key;
  return html`<div class="criterion" data-row="${key}">
    <div class="crit-h"><input class="in" id="crit-name-${key}" data-crit="name" value="${row.name}" maxlength="${CRITERION_NAME}" placeholder="${t('ai.criteria.name')}" aria-label="${t('ai.criteria.name')}">
      <div class="crit-on">${check(`crit-enabled-${key}`, row.enabled, t('ai.meters.assess'), html` data-crit="enabled"`)}${check(`crit-visible-${key}`, row.visible !== false, t('ai.meters.show'), html` data-crit="visible"`)}</div></div>
    <div class="crit-d"><textarea class="in" id="crit-description-${key}" data-crit="description" rows="1" maxlength="${CRITERION_DESCRIPTION}" placeholder="${t('ai.criteria.description')}" aria-label="${t('ai.criteria.description.label')}" aria-describedby="crit-length-${key}">${row.description}</textarea>
      <p class="fine crit-length" id="crit-length-${key}">${lengthText(row.description || '')}</p>
      ${ready ? '' : html`<p class="fine crit-draft">${t('ai.criteria.draft')}</p>`}</div>
    <button type="button" class="ib" data-crit-remove title="${t('ai.criteria.remove')}" aria-label="${t('ai.criteria.remove_named', { name: row.name || t('ai.criteria.untitled') })}">${icon('x')}</button></div>`;
}

function draw() {
  const body = $('#meters-body');
  if (!body || !meters || mustWait(draw)) return;
  const engine = currentEngine(), settings = meters.meters || {}, max = meters.max_criteria || MAX_CRITERIA;
  const searches = engine?.capabilities ? engine.capabilities.web_search !== false : true;
  const paid = engine?.capabilities?.billing === 'pay_per_use';
  const on = meters.enabled ? html` checked` : '', onText = t(meters.enabled ? 'ai.meters.on.text_on' : 'ai.meters.on.text_off');
  const needs = (text, section, action) => html`<p class="fine">${t(text)} <button type="button" class="go-link" data-go-section="${section}">${t(action)}</button></p>`;
  const needsEngine = !engine?.engine ? needs('ai.meters.needs_engine', 'set-engine', 'ai.profile.choose_engine') : '';
  if (guided) {
    return keepFocus(body, () => render(body, html`<label class="check big"><input type="checkbox" id="meters-on"${on}><span><b>${t('ai.meters.on')}</b><span>${onText}</span></span></label>
      ${needsEngine}<p class="said" id="meters-said" role="status"></p>`));
  }
  // only with an engine that can search and, if it is paid per use, once the user says so
  const lookup = ({ name, title, verb, text, paid: also, noSearch, paidOff }) => {
    const own = settings[name] || {};
    return html`<div class="meter"><div class="meter-h"><b>${t(title)}</b>${check(`meter-${name}-enabled`, own.enabled !== false, t(verb))}${check(`meter-${name}-visible`, own.visible !== false, t('ai.meters.show'))}</div>
      <p>${t(text)}</p>
      ${check(`meter-${name}-paid`, own.with_paid_engines === true, t(also))}
      ${engine?.engine && !searches ? html`<p class="fine">${t(noSearch, { engine: chosenName(engine) })}</p>`
        : paid && own.with_paid_engines !== true ? html`<p class="fine">${t(paidOff, { engine: chosenName(engine) })}</p>` : ''}</div>`;
  };
  const master = html`<label class="switch"><input type="checkbox" role="switch" id="meters-on" aria-label="${t('ai.meters.on')}" aria-describedby="meters-on-text"${on}><span class="track" aria-hidden="true"></span></label>`;
  keepFocus($('#set-meters'), () => { render($('#meters-switch'), master); render(body, html`
    <p class="meters-state${meters.enabled ? ' on' : ''}" id="meters-on-text">${onText}</p>
    ${needsEngine || (meters.missing?.fit?.code === 'profile_missing' ? needs('ai.meters.needs_profile', 'set-cv', 'ai.searches.go_profile') : '')}
    <div class="meter"><div class="meter-h"><b>${t('offers.col.fit')}</b>${check('meter-fit-visible', settings.fit?.visible !== false, t('ai.meters.show'))}</div>
      <p>${t('ai.meters.fit')}</p></div>
    ${LOOKUPS.map(lookup)}
    <div class="meter"><div class="meter-h"><b>${t('ai.criteria.title')}</b><span class="muted">${t('ai.criteria.count', { count: rows.length, max })}</span></div>
      <p>${t('ai.meters.criteria')}</p>
      <div class="criteria">${rows.map(criterionRow)}</div>
      <div class="line-of"><button type="button" class="btn sm" id="crit-add" aria-haspopup="menu" aria-expanded="false"${rows.length >= max ? html` disabled` : ''}>${icon('plus')}${t('ai.criteria.add')}</button>
        ${rows.length >= max ? html`<span class="fine">${t('ai.criteria.full', { count: max })}</span>` : ''}</div></div>
    <p class="said" id="meters-said" role="status"></p>`); });
  sayIn($('#meters-said'), said.text, said.tone);
  fitAll('#meters-body');
}

function say(text, tone = '') {
  said = { text, tone };
  if (!sayIn($('#meters-said'), text, tone) && text) toast(text);
}

// ---------- changing them ----------

// Send a change; one at a time, in the order they were made. Returns the answer, or null if it was refused
function send(patch) {
  const next = saving.then(async () => {
    try {
      const described = await saveMeters(patch, language());
      meters = described;
      setMeters(described);
      say('');
      return described;
    } catch (error) {
      say(failure(error), 'error');
      return null;
    }
  });
  saving = next;
  return next;
}

// Save the criteria as the rows have them. The ones that were drafts get the id the server gave them, in place: the
// fields stay as they are under the user's cursor. If they cannot be saved, whoever changed them puts them back as they
// were, except what has been typed: that stays, and goes with the next change
async function saveCriteria() {
  const sent = rows.filter(criterionReady);
  const described = await send({ criteria: criteriaToSend(sent) });
  if (!described) return false;
  const kept = Array.isArray(described.criteria) ? described.criteria : [];
  sent.forEach((row, index) => { if (kept[index]) { row.id = kept[index].id; } });
  if (open()) for (const element of $$('.criterion .crit-draft', $('#meters-body'))) {
    const row = rows.find(each => each.key === element.closest('[data-row]').dataset.row);
    if (row && criterionReady(row)) element.remove();
  }
  return true;
}

function rowOf(element) {
  const key = element.closest('[data-row]')?.dataset.row;
  return rows.find(row => String(row.key) === key) || null;
}

// Take a criterion out of the section (the server is told apart)
function takeOut(row) {
  rows = rows.filter(each => each !== row);
  if (open()) draw();
}

function addCriterion(template) {
  const row = { ...newCriterion(template), key: `draft${++drafts}` };
  rows.push(row);
  draw();
  if (criterionReady(row)) {
    saveCriteria().then(saved => {
      if (saved) toast(t('ai.criteria.added', { name: row.name }));
      else takeOut(row);
    });
  }
  document.getElementById(`crit-${template ? 'description' : 'name'}-${row.key}`)?.focus();
}

function addMenu(anchor) {
  const templates = Array.isArray(meters.templates) ? meters.templates : [];
  const taken = new Set(rows.map(row => row.template).filter(Boolean));
  menu(anchor, {
    label: t('ai.criteria.add'), heading: t('ai.criteria.templates'), width: 320,
    items: html`${templates.map(template => html`<button type="button" class="mi${taken.has(template.id) ? ' used' : ''}" role="menuitem" data-value="${template.id}">${icon('plus')}<span><b>${template.name}</b><span>${template.description}</span></span></button>`)}
      <button type="button" class="mi" role="menuitem" data-value="">${icon('plus')}<span><b>${t('ai.criteria.blank')}</b><span>${t('ai.criteria.blank.text')}</span></span></button>`,
    onPick: value => addCriterion(templates.find(template => template.id === value) || null),
  });
}

function remove(row) {
  const index = rows.indexOf(row);
  const back = () => { rows.splice(Math.min(index, rows.length), 0, row); if (open()) draw(); };
  takeOut(row);
  if (!row.id) return toast(t('ai.criteria.removed', { name: row.name || t('ai.criteria.untitled') }));
  saveCriteria().then(saved => {
    if (!saved) return back();
    undoable(t('ai.criteria.removed', { name: row.name }), () => {
      // it comes back to its place, and the others stay as they are now
      if (rows.length >= (meters.max_criteria || MAX_CRITERIA) || rows.some(each => each.id === row.id)) return false;
      back();
      saveCriteria().then(again => { if (!again) takeOut(row); });
      return true;
    });
  });
}

/** A change inside the page: true if it was one of this section's. */
export function change(event) {
  const target = event.target;
  if (target.id === 'meters-on') {
    send({ enabled: target.checked }).then(described => {
      if (!described) { target.checked = !target.checked; return; }
      draw();
      toast(t(described.enabled ? 'ai.meters.switched_on' : 'ai.meters.switched_off'));
    });
    return true;
  }
  const meterFlags = { 'meter-fit-visible': ['fit', 'visible'], 'meter-reputation-enabled': ['reputation', 'enabled'], 'meter-reputation-visible': ['reputation', 'visible'], 'meter-reputation-paid': ['reputation', 'with_paid_engines'],
    'meter-salary-enabled': ['salary', 'enabled'], 'meter-salary-visible': ['salary', 'visible'], 'meter-salary-paid': ['salary', 'with_paid_engines'] };
  if (meterFlags[target.id]) {
    const [meter, flag] = meterFlags[target.id];
    send({ meters: { [meter]: { [flag]: target.checked } } }).then(described => { if (described) draw(); else target.checked = !target.checked; });
    return true;
  }
  const part = target.dataset?.crit;
  if (!part) return false;
  const row = rowOf(target);
  if (!row) return true;
  if (part === 'enabled' || part === 'visible') {
    const was = row[part];
    row[part] = target.checked;
    if (criterionReady(row)) saveCriteria().then(saved => { if (!saved) { row[part] = was; if (open()) draw(); } });
    return true;
  }
  // a name or a description: saved once the criterion has both; a saved criterion is never left without one
  const value = target.value.trim();
  if (!value && row.id) {
    target.value = row[part];
    if (part === 'description') fitDescription(target);
    target.setCustomValidity(t(part === 'name' ? 'ai.criteria.needs_name' : 'ai.criteria.needs_description'));
    target.reportValidity();
    return true;
  }
  row[part] = target.value;
  if (criterionReady(row)) {
    const said = row.id ? 'ai.criteria.saved' : 'ai.criteria.added';
    saveCriteria().then(saved => { if (saved) toast(t(said, { name: row.name.trim() })); });
  }
  return true;
}

// The box of a description follows what it says, and how much is written is said near the end
function fitDescription(box) {
  fit(box);
  const line = $('.crit-length', box.closest('[data-row]'));
  if (line) line.textContent = lengthText(box.value);
}

/** Typing inside the page: true if it was in this section. */
export function input(event) {
  if (!event.target.dataset?.crit) return false;
  event.target.setCustomValidity('');
  if (event.target.dataset.crit === 'description') fitDescription(event.target);
  const row = rowOf(event.target);
  if (row && (event.target.dataset.crit === 'name')) {
    const remove = $('[data-crit-remove]', event.target.closest('[data-row]'));
    remove?.setAttribute('aria-label', t('ai.criteria.remove_named', { name: event.target.value.trim() || t('ai.criteria.untitled') }));
  }
  return true;
}

/** A click inside the page: true if it was one of this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#crit-add')) { addMenu(on('#crit-add')); return true; }
  if (on('[data-crit-remove]')) { const row = rowOf(on('[data-crit-remove]')); if (row) remove(row); return true; }
  return false;
}
