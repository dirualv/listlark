// The welcome guide (#welcome): the first time Listlark opens, five calm steps instead of the whole settings page.
// Welcome (what it does, that everything stays on this computer, the language); what the user is looking for (the
// roles, where they can work, the minimum salary); where to find offers (the sources); the AI, if they want it (the
// engine, the CV and the profile, the meters), or "Not now"; and ready (what has been set up, and the first search).
//
// It is shown when the server says so (setup.show_welcome: never set up, nothing done yet), and again from Settings ›
// Your data. Every step saves at once, through the same parts as the settings page (settings/), drawn in a simpler
// way; "Back" and "Skip" move between steps, and finishing (or leaving the guide) tells the server it has been done
// (PUT /api/v1/settings {"setup": {"completed": true}}), so it does not come back by itself.

import { html, render } from '../html.js';
import { languages, t } from '../i18n.js';
import { WELCOME_STEPS } from '../settingsmodel.js';
import { saveServerSettings, loadSettings, server } from '../serversettings.js';
import { startSync } from '../feed.js';
import { data, updateSettings } from '../state.js';
import { $, $$, icon, toast } from '../ui.js';
import { chosenName } from '../ai.js';
import { failure } from '../settings/shared.js';
import * as roles from '../settings/roles.js';
import * as whereToWork from '../settings/location.js';
import * as search from '../settings/search.js';
import * as connections from '../settings/connections.js';
import * as engine from '../settings/engine.js';
import * as curriculum from '../settings/curriculum.js';
import * as meters from '../settings/meters.js';

const PARTS = [roles, whereToWork, search, connections, engine, curriculum, meters];
const handled = (name, what) => PARTS.some(part => part[name]?.(what) === true);
const TITLES = { welcome: 'welcome.welcome.title', search: 'welcome.search.title', sources: 'welcome.sources.title', ai: 'welcome.ai.title', ready: 'welcome.ready.title' };
const TEXTS = { welcome: 'welcome.welcome.text', search: 'welcome.search.text', sources: 'welcome.sources.text', ai: 'welcome.ai.text', ready: 'welcome.ready.text' };

let step = 0;
let shown = false;
let navigate = () => {};        // given by main.js: show a screen by its name
let finishing = false;

const body = () => $('#welcome-body');
const name = () => WELCOME_STEPS[step];

/** Once, when the page starts. `go(name)` shows a screen. */
export function mount({ go }) {
  navigate = go;
  const element = $('#view-welcome');
  element.addEventListener('click', click);
  element.addEventListener('submit', event => {
    event.preventDefault();
    handled('submit', event.target);
  });
  element.addEventListener('change', event => {
    if (handled('change', event)) return;
    if (event.target.id === 'wz-language' && event.target.value !== data.settings.language) updateSettings({ language: event.target.value });
  });
  element.addEventListener('input', event => handled('input', event));
  for (const type of ['dragover', 'dragleave', 'drop']) element.addEventListener(type, event => curriculum.drag(event));
  // the engine chosen (or none) decides whether the CV and the meters are offered in the step of the AI
  engine.onEngineChange(() => { if (shown && name() === 'ai') paintAiExtras(); });
}

/** Start the guide again from its first step (Settings › Your data). */
export function restart() {
  step = 0;
}

/** The guide comes into sight (or its texts change language): the step it is at, drawn whole. */
export function enter() {
  shown = true;
  document.body.classList.add('welcoming');
  draw();
  if (!server.loaded) loadSettings().then(() => { if (shown && name() !== 'welcome') drawParts(); }).catch(() => {});
}

/** The guide leaves the sight: the fields of keys and passwords are emptied, and the guide is emptied. */
export function leave() {
  if (!shown) return;
  shown = false;
  document.body.classList.remove('welcoming');
  body()?.dispatchEvent(new Event('close', { bubbles: true }));
  whereToWork.forget();
  render(body(), html``);
}

/** Something has changed elsewhere (here, in another window): what the guide shows of it is brought up to date. */
export function paint() {
  if (!shown) return;
  if (name() === 'search') { roles.paint(); search.paint(); }
  if (name() === 'ready') paintSummary();
}

/** Escape does not leave the guide by accident: it only leaves a field. */
export function onEscape() {
  document.activeElement?.blur?.();
}

function dots() {
  return html`<ol class="wz-dots" aria-label="${t('welcome.progress', { step: step + 1, count: WELCOME_STEPS.length })}">${WELCOME_STEPS.map((each, index) =>
    html`<li class="${index < step ? 'done' : index === step ? 'on' : ''}"${index === step ? html` aria-current="step"` : ''}><span class="sr-only">${t(TITLES[each])}</span></li>`)}</ol>`;
}

function stepContent() {
  switch (name()) {
    case 'welcome': return html`
      <ul class="wz-points">
        <li>${icon('search')}<span>${t('welcome.welcome.point1')}</span></li>
        <li>${icon('check')}<span>${t('welcome.welcome.point2')}</span></li>
        <li>${icon('home')}<span><b>${t('welcome.welcome.private')}</b> ${t('welcome.welcome.private.text')}</span></li></ul>
      <label class="wz-language"><span>${t('settings.language')}</span><span class="selw"><select class="in" id="wz-language">
        <option value="">${t('settings.language.auto')}</option>${languages().map(({ code, name: language }) => html`<option value="${code}" lang="${code}">${language}</option>`)}</select>${icon('down')}</span></label>`;
    case 'search': return html`${roles.section({ guide: true })}${whereToWork.section()}${search.salarySection({ guide: true })}`;
    case 'sources': return html`${connections.sections()}<p class="fine">${t('welcome.sources.later')}</p>`;
    case 'ai': return html`${engine.section({ guide: true })}<div id="wz-ai-extras"></div>`;
    default: return html`<dl class="wz-summary" id="wz-summary"></dl><p class="said" id="wz-said" role="status"></p>`;
  }
}

function buttons() {
  const last = step === WELCOME_STEPS.length - 1, first = step === 0;
  if (last) {
    const canSearch = data.roles.length > 0;
    return html`<div class="wz-actions">
      <button type="button" class="btn quiet" id="wz-back">${t('welcome.back')}</button><span class="push"></span>
      <button type="button" class="btn${canSearch ? '' : ' primary'}" id="wz-finish">${t('welcome.finish')}</button>
      ${canSearch ? html`<button type="button" class="btn primary" id="wz-search">${icon('sync')}${t('welcome.search_now')}</button>` : ''}</div>`;
  }
  return html`<div class="wz-actions">
    ${first ? html`<span></span>` : html`<button type="button" class="btn quiet" id="wz-back">${t('welcome.back')}</button>`}<span class="push"></span>
    ${first ? '' : html`<button type="button" class="btn quiet" id="wz-skip">${name() === 'ai' ? t('welcome.ai.not_now') : t('welcome.skip')}</button>`}
    <button type="button" class="btn primary" id="wz-next">${first ? t('welcome.start') : t('welcome.next')}</button></div>`;
}

function draw() {
  render(body(), html`
    <div class="wz-top">${dots()}${name() === 'ready' ? '' : html`<button type="button" class="go-link" id="wz-leave">${t('welcome.leave')}</button>`}</div>
    <div class="wz-step" data-step="${name()}">
      <h1 tabindex="-1" id="wz-title">${t(TITLES[name()])}</h1>
      <p class="wz-lead">${t(TEXTS[name()])}</p>
      <div class="wz-parts">${stepContent()}</div>
    </div>
    ${buttons()}`);
  const language = $('#wz-language');
  if (language) language.value = data.settings.language;
  drawParts();
}

function drawParts() {
  switch (name()) {
    case 'search': roles.paint(); whereToWork.paint(); search.paint(); break;
    case 'sources': connections.paint(); break;
    case 'ai': engine.paint(); paintAiExtras(); break;
    case 'ready': paintSummary(); break;
  }
}

// With an engine chosen, the CV and the profile, and whether the meters are on; without one, nothing more
function paintAiExtras() {
  const box = $('#wz-ai-extras');
  if (!box) return;
  const chosen = !!engine.currentEngine()?.engine;
  if (chosen === box.hasChildNodes()) return;
  if (!chosen) return render(box, html``);
  render(box, html`${curriculum.section()}${meters.section({ guide: true })}`);
  curriculum.paint();
  meters.paint();
}

function paintSummary() {
  const list = $('#wz-summary');
  if (!list) return;
  const sources = connections.sourcesOn(), chosen = engine.currentEngine();
  const row = (label, value, empty) => html`<dt>${t(label)}</dt><dd>${value || html`<span class="muted">${t(empty)}</span>`}</dd>`;
  render(list, html`
    ${row('welcome.summary.roles', data.roles.join(' · '), 'welcome.summary.roles.none')}
    ${row('welcome.summary.where', whereToWork.summaryText(), 'location.short.none')}
    ${row('welcome.summary.salary', search.minimumText(), 'welcome.summary.salary.none')}
    ${row('welcome.summary.sources', sources.join(' · '), 'welcome.summary.sources.none')}
    ${row('welcome.summary.ai', chosenName(chosen), 'welcome.summary.ai.none')}`);
  if (!data.roles.length) {
    const line = $('#wz-said');
    if (line) line.textContent = t('welcome.ready.no_roles');
  }
}

function goTo(index) {
  body()?.dispatchEvent(new Event('close', { bubbles: true }));       // keys typed and not saved are not kept
  whereToWork.forget();
  step = Math.max(0, Math.min(WELCOME_STEPS.length - 1, index));
  draw();
  scrollTo(0, 0);
  $('#wz-title')?.focus({ preventScroll: true });
}

// Tell the server the guide has been done, and go on to Listlark (`searchNow`: to Offers, with the first search)
async function finish(searchNow) {
  if (finishing) return;
  finishing = true;
  try {
    await saveServerSettings({ setup: { completed: true } });
  } catch (error) {
    // Listlark can be used all the same; the guide would only come back next time
    toast(failure(error));
  } finally {
    finishing = false;
  }
  step = 0;
  if (searchNow && data.roles.length) {
    navigate('offers');
    startSync(data.roles);
  } else navigate('summary');
}

// A role (or a city) typed and not added with its button is added on the way: every step says that all is saved at once
function addTyped() {
  for (const form of $$('#view-welcome .add-line')) if ($('input', form)?.value.trim()) handled('submit', form);
}

function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#wz-next')) { addTyped(); return goTo(step + 1); }
  if (on('#wz-skip')) return goTo(step + 1);
  if (on('#wz-back')) return goTo(step - 1);
  if (on('#wz-finish') || on('#wz-leave')) return finish(false);
  if (on('#wz-search')) return finish(true);
  if (on('[data-go-section]')) {
    const id = on('[data-go-section]').dataset.goSection;
    connections.reveal(id);
    return $('#' + id)?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  handled('click', event);
}
