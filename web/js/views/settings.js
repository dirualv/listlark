// The settings page (#settings/<group>): every setting of Listlark, one group at a time: General, You, Search,
// Sources, AI and Your data. The navigation on the left switches the group, and each one has its own address, so the
// browser's Back and Forward go from one to another (#settings alone is General). The gear of the header opens it,
// and the tabs and the logo leave it as they leave any other screen.
//
// A group is its title, a line under it, and its widgets: one topic each, with its title, a plain line that says
// what it is for, and its controls; two columns on a wide screen, one below, and the long ones across both.
//
// Almost everything is applied the moment it is changed, with "Undo" where taking it back makes sense. The list of
// job sites is the exception: it is typed in rows and saved with its own button (what is typed and not saved yet stays
// while the user looks at another group); and so are the token and the mailbox of the
// connections, which the server checks before keeping them, the API key of the engine, the text of a CV and the
// profile.
//
// Most parts live in a module of settings/ each, which sees to its own clicks, changes, typing and forms; this page
// holds the groups, the general preferences, the job sites, the companies not to show, the data taken out to a file
// and brought back, and what is said about this computer.
// The welcome guide (views/welcome.js) draws some of the same parts: only one of the two is on the page at a time.

import { html, render } from '../html.js';
import { languages, t } from '../i18n.js';
import * as format from '../format.js';
import { today } from '../dates.js';
import { BOOT } from '../boot.js';
import { KEYS, MAX_WEEKLY_GOAL, THEMES, cleanJobSite, parseApplications, parseExcluded, parseDayMap, parseJobSites, parseProfile, parseTexts, readImport } from '../model.js';
import { parsePhrases } from '../phrases.js';
import { SETTINGS_GROUPS, mergeExcluded, settingsAddress, settingsGroup, settingsTarget, withoutCompany } from '../settingsmodel.js';
import { loadSettings, saveServerSettings, server, subscribe as onServerSettings } from '../serversettings.js';
import { allowCompany, data, defaults, exportData, importData, setJobSites, updateSettings } from '../state.js';
import { $, $$, copyText, download, icon, toast, undoable } from '../ui.js';
import { mustWait } from '../press.js';
import { shortcutRows } from '../shortcuts.js';
import { failure, keepFocus, sayIn } from '../settings/shared.js';
import * as profile from '../settings/profile.js';
import * as roles from '../settings/roles.js';
import * as whereToWork from '../settings/location.js';
import * as search from '../settings/search.js';
import * as connections from '../settings/connections.js';
import * as engine from '../settings/engine.js';
import * as curriculum from '../settings/curriculum.js';
import * as meters from '../settings/meters.js';
import * as schedule from '../settings/schedule.js';
import * as replies from '../settings/replies.js';
import * as startup from '../settings/startup.js';

// The parts that see to their own clicks, changes, typing and forms: each one says whether the event was its own
const PARTS = [profile, roles, whereToWork, search, connections, schedule, engine, curriculum, meters, replies, startup];
const handled = (name, event) => PARTS.some(part => part[name]?.(event) === true);

export const GROUP_TITLES = { general: 'settings.group.general', you: 'settings.group.you', search: 'settings.group.search', sources: 'settings.group.sources', ai: 'settings.group.ai', data: 'settings.group.data' };
// The line under the title of each group (the one of the sources says how old an offer may be: connections.js writes it)
const GROUP_TEXTS = { general: 'settings.group.general.text', you: 'settings.group.you.text', search: 'settings.group.search.text', ai: 'settings.group.ai.text', data: 'settings.group.data.text' };
const GROUP_ICONS = { general: 'filter', you: 'id', search: 'search', sources: 'inbox', ai: 'spark', data: 'folder' };
const THEME_NAMES = { auto: 'settings.theme.auto', light: 'settings.theme.light', dark: 'settings.theme.dark' };
const USER_MOVES = ['wheel', 'touchstart', 'keydown', 'pointerdown'];      // the user moves about the page

let groupShown = SETTINGS_GROUPS[0];
let pendingImport = null;       // the file chosen to import, read and checked, waiting for the user to confirm
let pendingSection = '';        // the widget to bring into view once the group is drawn
let sitesDraft = null;          // the rows of job sites as typed and not saved, while another group is in sight
let shown = false;              // the page is drawn and in sight
let following = null;           // stops keeping a widget in view
let painted = Promise.resolve(); // the widgets of the group in sight have filled in what the server says
let navigate = () => {};        // given by main.js: show a screen by its address
let welcomeAgain = () => {};    // given by main.js: the welcome guide, from its start

const body = () => $('#settings-body');
const smoothly = () => (matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth');

/** Once, when the page starts. `go(address)` shows a screen ("settings/search"…), `welcome()` the guide. */
export function mount({ go, welcome }) {
  navigate = go;
  welcomeAgain = welcome;
  const element = $('#view-settings');
  element.addEventListener('click', click);
  element.addEventListener('submit', event => {
    event.preventDefault();
    PARTS.some(part => part.submit?.(event.target) === true);
  });
  element.addEventListener('change', event => { if (!handled('change', event)) change(event); });
  element.addEventListener('input', event => {
    if (handled('input', event)) return;
    if (event.target.closest('#sites-rows')) sitesChanged();
  });
  element.addEventListener('keydown', event => handled('keydown', event));
  for (const type of ['dragover', 'dragleave', 'drop']) element.addEventListener(type, event => curriculum.drag(event));
  // what the server keeps has changed (here, or once asked for): drawn again where it shows
  onServerSettings(() => {
    if (!shown) return;
    search.paint();
    whereToWork.draw();
    connections.draw();
    schedule.paint();
    paintExcluded();
    paintAbout();
  });
}

/** The group in sight (or the one the page will show). */
export function shownGroup() {
  return groupShown;
}

/** What the title of the browser's tab calls the page: the group, then "Settings". */
export function title() {
  return t('settings.title_group', { group: t(GROUP_TITLES[groupShown]) });
}

/** Open the settings page at `target`: a group ("search"), or a widget of one by its id ("set-salary"), which is
 *  brought into view. Nothing: General. */
export function openSettings(target = '') {
  const { group, part } = settingsTarget(target);
  pendingSection = part;
  if (shown && group === groupShown) return reveal({ smooth: true });
  navigate(settingsAddress(group));
}

/** The page comes into sight at a group (or its texts change language: the same group), drawn whole, and the
 *  settings of the server asked for. */
export function enter(group = groupShown) {
  shown = true;
  pendingImport = null;
  groupShown = settingsGroup(group);
  draw();
  reveal();
  loadSettings().catch(error => { if (!server.loaded) sayIn($('#settings-said'), failure(error), 'error'); });
}

/** Another group, with the page in sight (its link in the navigation, or the browser's Back and Forward). */
export function show(group) {
  if (!shown) return enter(group);
  const next = settingsGroup(group);
  if (next !== groupShown) {
    closeGroup();
    if (groupShown === 'sources') sitesDraft = typedRows();
    groupShown = next;
    pendingImport = null;
    draw();
  }
  reveal();
}

/** The page leaves the sight: the page is emptied, as the welcome guide draws some of the same parts. */
export function leave() {
  if (!shown) return;
  shown = false;
  closeGroup();
  sitesDraft = null;
  render(body(), html``);
}

// The group leaves the sight: the fields of keys and passwords are emptied (the parts listen to "close"), and so is
// what was half chosen of where the user can work
function closeGroup() {
  following?.();
  body()?.dispatchEvent(new Event('close', { bubbles: true }));
  whereToWork.forget();
}

/** Escape leaves the field being typed in (the page itself is left with the tabs, the logo or Back). */
export function onEscape() {
  const active = document.activeElement;
  if (active && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName) && body().contains(active)) active.blur();
}

// Bring the widget asked for into view, and mark it for a moment (the group has just been drawn, or `smooth`: it was
// already in sight). A connection asked for opens, and comes into view itself.
function reveal({ smooth = false } = {}) {
  const id = pendingSection;
  pendingSection = '';
  if (!id) return;
  const target = $('#' + id), box = target?.closest('.widget') || target;
  if (!box) return;
  const opened = connections.reveal(id);
  if (!opened) box.scrollIntoView({ block: 'nearest', behavior: smooth ? smoothly() : 'auto' });
  if (!smooth) follow(opened ? target : box, opened ? 'center' : 'nearest');
  box.classList.remove('flash');
  void box.offsetWidth;           // the mark starts again if it was already on
  box.classList.add('flash');
  setTimeout(() => box.classList.remove('flash'), 1600);
  if (id === 'set-roles') $('#role-new')?.focus({ preventScroll: true });
}

// What fills in once the server answers (above all, the widgets above it) does not push it out of view: once the
// group has filled in, it is brought into view again, unless the user has moved in the meantime
function follow(element, block) {
  following?.();
  let stopped = false;
  const stop = () => {
    stopped = true;
    for (const type of USER_MOVES) removeEventListener(type, stop, true);
    if (following === stop) following = null;
  };
  for (const type of USER_MOVES) addEventListener(type, stop, { capture: true, passive: true });
  following = stop;
  painted.then(() => {
    if (!stopped && element.isConnected) element.scrollIntoView({ block });
    stop();
  });
}

// ---------- drawing ----------

// A widget: one topic, a white card of its own. `size`: "wide" (across both columns) or "side" (down the right of
// the rows of the short ones: the list of keys of General)
function widget(content, size = '') {
  return html`<div class="widget${size ? ' ' + size : ''}">${content}</div>`;
}

function navigation() {
  return html`<nav class="set-nav" aria-label="${t('settings.index')}">${SETTINGS_GROUPS.map(group => {
    const on = group === groupShown;
    return html`<a href="#${settingsAddress(group)}" class="${on ? 'on' : ''}"${on ? html` aria-current="page"` : ''}>${icon(GROUP_ICONS[group])}<span>${t(GROUP_TITLES[group])}</span></a>`;
  })}</nav>`;
}

function widgets(group) {
  switch (group) {
    case 'general': return html`${widget(languagePart())}${widget(themePart())}${widget(goalPart())}${widget(startup.section())}${widget(shortcutsPart(), 'side')}`;
    case 'you': return html`${widget(profile.personalSection(), 'wide')}${widget(curriculum.cvSection())}${widget(profile.phrasesSection())}${widget(curriculum.profileSection(), 'wide')}`;
    case 'search': return html`${widget(roles.section(), 'wide')}${widget(whereToWork.section())}${widget(search.salarySection())}${widget(search.ageSection())}${widget(search.englishSection())}`;
    case 'sources': {
      const sources = connections.widgets();
      return html`${widget(sources.boards)}${widget(sources.email_alerts)}${widget(sources.google_apify)}${widget(sources.linkedin_apify)}${widget(sources.apify, 'wide')}
        ${widget(schedule.section(), 'wide')}${widget(sitesPart(), 'wide')}${widget(excludedPart())}${widget(sources.last)}`;
    }
    case 'ai': return html`${widget(engine.section(), 'wide')}${widget(meters.section(), 'wide')}${widget(replies.section(), 'wide')}`;
    default: return html`${widget(dataPart())}${widget(aboutPart())}${widget(welcomePart())}`;
  }
}

function draw() {
  const group = groupShown;
  render(body(), html`${navigation()}
    <section class="set-group" aria-labelledby="set-group-h">
      <div class="set-group-h"><h2 id="set-group-h">${t(GROUP_TITLES[group])}</h2>${group === 'sources' ? html`<p id="sources-text"></p>` : html`<p>${t(GROUP_TEXTS[group])}</p>`}</div>
      <p class="said" id="settings-said" role="status"></p>
      <div class="set-grid">${widgets(group)}</div>
    </section>`);
  paintGroup();
}

// Fill in the widgets of the group in sight: what the page keeps, and what the server is asked for (`painted` says
// when it has answered)
function paintGroup() {
  const asking = [];
  switch (groupShown) {
    case 'general':
      $('#set-language').value = data.settings.language;
      paintTheme();
      asking.push(startup.paint());
      break;
    case 'you':
      profile.paint();
      // what the profile can do depends on the engine chosen
      asking.push(curriculum.paint(), engine.paint());
      break;
    case 'search':
      roles.paint();
      search.paint();
      // the searches it proposes name the engine
      asking.push(whereToWork.paint(), engine.paint());
      break;
    case 'sources':
      schedule.paint();
      paintSites(sitesDraft || data.jobSites);
      sitesDraft = null;
      paintExcluded();
      asking.push(connections.paint(), schedule.refresh());
      break;
    case 'ai':
      asking.push(engine.paint(), meters.paint(), replies.paint());
      break;
    default:
      paintImport();
      paintAbout();
  }
  painted = Promise.allSettled(asking);
}

/** Bring the page up to date with what has changed (here or in another window), without touching what is being
 *  typed in it: the rows of job sites are only drawn again if they had no change waiting to be saved. */
export function paint() {
  if (!shown || !body()?.firstElementChild) return;
  const goal = $('#set-goal'), language = $('#set-language'), save = $('#sites-save');
  if (goal && document.activeElement !== goal) goal.value = data.settings.weeklyGoal;
  if (language) language.value = data.settings.language;
  if ($('#set-theme')) paintTheme();
  roles.paint();
  profile.refresh();
  search.paint();
  paintExcluded();
  if (save?.disabled && !$('#sites-rows').contains(document.activeElement)) paintSites(data.jobSites);
}

// ---------- the widgets of this page ----------

function languagePart() {
  return html`<section class="section" id="pref-language"><h3><label for="set-language">${t('settings.language')}</label></h3><p>${t('settings.language.text')}</p>
    <span class="selw pref-select"><select class="in" id="set-language"><option value="">${t('settings.language.auto')}</option>
      ${languages().map(({ code, name }) => html`<option value="${code}" lang="${code}">${name}</option>`)}</select>${icon('down')}</span></section>`;
}

function themePart() {
  return html`<section class="section" id="pref-theme"><h3 id="set-theme-label">${t('settings.theme')}</h3><p>${t('settings.theme.text')}</p>
    <div class="seg pref-seg" id="set-theme" role="group" aria-labelledby="set-theme-label"></div></section>`;
}

function goalPart() {
  return html`<section class="section" id="pref-goal"><h3><label for="set-goal">${t('settings.goal')}</label></h3><p>${t('settings.goal.text')}</p>
    <input class="in num pref-num" id="set-goal" type="number" min="1" max="${MAX_WEEKLY_GOAL}" step="1" inputmode="numeric" value="${data.settings.weeklyGoal}"></section>`;
}

function shortcutsPart() {
  return html`<section class="section" id="set-shortcuts"><h3>${t('shortcuts.title')}</h3><p>${t('shortcuts.text')}</p><div class="keys">${shortcutRows()}</div></section>`;
}

function sitesPart() {
  return html`<section class="section" id="set-sites"><h3>${t('settings.sites.title')}</h3><p>${t('settings.sites.text')}</p>
    <div class="edit-rows" id="sites-rows"></div>
    <div class="line-of"><button type="button" class="btn sm" id="sites-add">${icon('plus')}${t('settings.sites.add')}</button>
      ${defaults.jobSites.length ? html`<button type="button" class="btn sm quiet" id="sites-restore" title="${t('settings.sites.restore.title', { count: defaults.jobSites.length })}">${t('settings.sites.restore')}</button>` : ''}
      <span class="push"></span><button type="button" class="btn sm primary" id="sites-save" disabled>${t('settings.sites.save')}</button></div></section>`;
}

function excludedPart() {
  return html`<section class="section" id="set-excluded"><h3>${t('settings.excluded.title')}</h3><p>${t('settings.excluded.text')}</p><div class="excluded" id="excluded-list"></div></section>`;
}

function dataPart() {
  return html`<section class="section" id="set-data"><h3>${t('settings.data.title')}</h3><p>${t('settings.data.text')}</p>
    <div class="line-of"><button type="button" class="btn sm" id="data-export">${icon('download')}${t('settings.data.export')}</button>
      <button type="button" class="btn sm" id="data-import">${icon('upload')}${t('settings.data.import')}</button>
      <input type="file" id="data-file" accept="application/json,.json" hidden></div>
    <div id="import-box"></div></section>`;
}

function aboutPart() {
  return html`<section class="section" id="set-about"><h3>${t('settings.about.title')}</h3><p>${t('settings.about.text')}</p><div class="about" id="about-body"></div></section>`;
}

function welcomePart() {
  return html`<section class="section" id="set-welcome"><h3>${t('settings.welcome.title')}</h3><p>${t('settings.welcome.text')}</p>
    <div class="line-of"><button type="button" class="btn sm" id="welcome-again">${t('settings.welcome.again')}</button></div></section>`;
}

// ---------- job sites ----------

function siteRow(site) {
  return html`<div class="edit-row"><input class="in" data-part="name" value="${site.name}" placeholder="${t('settings.sites.name.placeholder')}" aria-label="${t('settings.sites.name')}" autocomplete="off">
    <input class="in" data-part="url" value="${site.url}" placeholder="https://…" aria-label="${t('settings.sites.url')}" autocomplete="off">
    <button type="button" class="ib" data-remove-site title="${t('settings.sites.remove')}" aria-label="${t('settings.sites.remove')}">${icon('x')}</button></div>`;
}

function paintSites(sites) {
  render($('#sites-rows'), html`${(sites.length ? sites : [{ name: '', url: '' }]).map(siteRow)}`);
  sitesChanged();
}

// The rows as they are typed, if they have a change waiting to be saved (null if not, or if they are not in sight)
function typedRows() {
  if (!$('#sites-rows') || $('#sites-save').disabled) return null;
  return $$('#sites-rows .edit-row').map(row => ({ name: $('[data-part="name"]', row).value, url: $('[data-part="url"]', row).value }));
}

// The sites as the rows have them now: a row without an address is not a site
function typedSites() {
  return $$('#sites-rows .edit-row').map(row => [$('[data-part="name"]', row).value, $('[data-part="url"]', row).value.trim()])
    .filter(([, url]) => url).map(([name, url]) => cleanJobSite(name, url));
}

function sitesChanged() {
  $('#sites-save').disabled = JSON.stringify(typedSites()) === JSON.stringify(data.jobSites);
}

function saveSites() {
  const sites = typedSites();
  const undo = setJobSites(sites);
  paintSites(sites);
  undoable(t('settings.sites.saved'), () => { const done = undo(); if (shown && $('#sites-rows')) paintSites(data.jobSites); return done; });
}

// ---------- language, theme, goal ----------

function paintTheme() {
  if (mustWait(paintTheme)) return;
  keepFocus($('#set-theme'), () => render($('#set-theme'), html`${THEMES.map(theme => html`<button type="button" data-theme-choice="${theme}" class="${data.settings.theme === theme ? 'on' : ''}" aria-pressed="${String(data.settings.theme === theme)}">${t(THEME_NAMES[theme])}</button>`)}`));
}

function change(event) {
  const { id, value } = event.target;
  if (id === 'set-goal') {
    const goal = Math.max(1, Math.min(MAX_WEEKLY_GOAL, Math.round(Number(value)) || data.settings.weeklyGoal));
    event.target.value = goal;
    if (goal !== data.settings.weeklyGoal) updateSettings({ weeklyGoal: goal });
  }
  if (id === 'set-language' && value !== data.settings.language) updateSettings({ language: value });     // main.js puts every text in the new language
  if (id === 'data-file') chooseFile(event.target);
}

// ---------- excluded companies: the page's own list and the one of the server's settings, as one ----------

function paintExcluded() {
  const list = $('#excluded-list');
  if (!list) return;
  const now = today(), merged = mergeExcluded(data.excluded, server.settings.excluded_companies);
  render(list, merged.length ? html`${merged.map(entry => html`<div class="item">
    <span class="nw">${entry.name}</span>${entry.since ? html`<small class="muted">${t('settings.excluded.since', { date: format.shortDate(entry.since, now) })}</small>` : ''}
    ${entry.reason ? html`<small class="muted reason" title="${entry.reason}">${entry.reason}</small>` : ''}
    <button type="button" class="btn sm" data-allow="${entry.name}">${t('settings.excluded.allow')}</button></div>`)}`
    : html`<span class="none">${t('settings.excluded.none')}</span>`);
}

async function allow(name) {
  const entry = mergeExcluded(data.excluded, server.settings.excluded_companies).find(each => each.name === name);
  if (!entry) return;
  const undos = [];
  if (entry.inServer) {
    const before = server.settings.excluded_companies;
    try {
      await saveServerSettings({ excluded_companies: withoutCompany(before, name) });
    } catch (error) {
      return toast(failure(error));
    }
    undos.push(() => { saveServerSettings({ excluded_companies: before }).catch(error => toast(failure(error))); });
  }
  if (entry.inPage) undos.push(allowCompany(name));
  paintExcluded();
  undoable(t('settings.excluded.allowed', { company: name }), () => { for (const undo of undos.reverse()) undo(); paintExcluded(); return true; });
}

// ---------- this computer: the data folder, the version, the welcome guide ----------

function paintAbout() {
  const about = $('#about-body');
  if (!about) return;
  const folder = server.settings.data_folder;
  render(about, html`<dl>
    <dt>${t('settings.about.folder')}</dt><dd>${folder ? html`<code class="nw" title="${folder}">${folder}</code>
      <button type="button" class="ib" data-copy-folder="${folder}" title="${t('settings.about.folder.copy')}" aria-label="${t('settings.about.folder.copy')}">${icon('copy')}</button>`
      : html`<span class="muted">${t('settings.about.folder.unknown')}</span>`}</dd>
    <dt>${t('settings.about.version')}</dt><dd>${BOOT.version ? html`<code>${String(BOOT.version)}</code>` : html`<span class="muted">${t('settings.about.folder.unknown')}</span>`}</dd></dl>`);
}

async function showWelcomeAgain() {
  const button = $('#welcome-again');
  button.disabled = true;
  try {
    await saveServerSettings({ setup: { completed: false } });
  } catch (error) {
    // the guide can be shown all the same: only whether it shows by itself next time could not be changed
    console.warn(failure(error));
  }
  button.disabled = false;
  welcomeAgain();
}

// ---------- everything to a file, and back ----------

function exportToFile() {
  const file = exportData();
  download(`listlark-export-${today()}.json`, JSON.stringify(file, null, 2), 'application/json');
  toast(t('settings.data.exported', { count: Object.keys(file.keys).length }));
}

async function chooseFile(input) {
  const file = input.files?.[0];
  input.value = '';
  if (!file) return;
  let found = null;
  try { found = readImport(await file.text()); } catch { /* not a text file: said below */ }
  pendingImport = found && Object.keys(found.keys).length ? { name: file.name, ...found } : { name: file.name, error: true };
  paintImport();
}

// What each kind of thing in a file amounts to, in the words of the page: [the key of the text, how many]
function contents(keys) {
  const count = (key, parse, size = list => list.length) => key in keys ? size(parse(keys[key]) || []) : null;
  const known = [
    ['settings.data.has.applications', count(KEYS.applications, parseApplications)],
    ['settings.data.has.roles', count(KEYS.roles, parseTexts)],
    ['settings.data.has.phrases', count(KEYS.phrases, parsePhrases)],
    ['settings.data.has.sites', count(KEYS.jobSites, parseJobSites)],
    ['settings.data.has.profile', count(KEYS.profile, parseProfile)],
    ['settings.data.has.discarded', count(KEYS.discardedOffers, parseDayMap, map => Object.keys(map).length)],
    ['settings.data.has.excluded', count(KEYS.excludedCompanies, parseExcluded)],
  ].filter(([, size]) => size !== null);
  const named = [KEYS.applications, KEYS.roles, KEYS.phrases, KEYS.jobSites, KEYS.profile, KEYS.discardedOffers, KEYS.excludedCompanies];
  const others = Object.keys(keys).filter(key => !named.includes(key)).length;
  return [...known.map(([key, size]) => t(key, { count: size })), ...(others ? [t('settings.data.has.others', { count: others })] : [])];
}

function paintImport() {
  const box = $('#import-box');
  if (!box) return;
  if (!pendingImport) return render(box, html``);
  if (pendingImport.error) return render(box, html`<div class="note-box" role="alert">${t('settings.data.not_an_export', { file: pendingImport.name })}</div>`);
  render(box, html`<div class="note-box"><b>${t('settings.data.file', { file: pendingImport.name })}</b>
    <ul>${contents(pendingImport.keys).map(line => html`<li>${line}</li>`)}</ul>
    ${pendingImport.skipped.length ? html`<div>${t('settings.data.skipped', { count: pendingImport.skipped.length, keys: format.list(pendingImport.skipped) })}</div>` : ''}
    <div>${t('settings.data.replaces')}</div>
    <div class="line-of"><button type="button" class="btn sm primary" id="import-confirm">${t('settings.data.import.confirm')}</button>
      <button type="button" class="btn sm" id="import-cancel">${t('dialog.cancel')}</button></div></div>`);
}

function confirmImport() {
  const undo = importData(pendingImport.keys);
  pendingImport = null;
  draw();
  undoable(t('settings.data.imported'), () => { undo(); if (shown) draw(); return true; });
}

// ---------- clicks ----------

async function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('[data-copy-command]')) return toast(await copyText(on('[data-copy-command]').dataset.copyCommand) ? t('copy.done') : t('copy.failed'));
  if (on('[data-copy-folder]')) return toast(await copyText(on('[data-copy-folder]').dataset.copyFolder) ? t('copy.done') : t('copy.failed'));
  // a widget that needs another first ("Choose an engine"…): in this group, or in another one
  if (on('[data-go-section]')) return openSettings(on('[data-go-section]').dataset.goSection);
  if (handled('click', event)) return;
  if (on('#sites-add')) {
    const holder = document.createElement('div');
    render(holder, siteRow({ name: '', url: '' }));
    $('#sites-rows').append(holder.firstElementChild);
    return $('#sites-rows .edit-row:last-child input').focus();
  }
  if (on('[data-remove-site]')) { on('.edit-row').remove(); return sitesChanged(); }
  if (on('#sites-restore')) return paintSites(defaults.jobSites);
  if (on('#sites-save')) return saveSites();
  if (on('[data-theme-choice]')) { updateSettings({ theme: on('[data-theme-choice]').dataset.themeChoice }); return paintTheme(); }
  if (on('[data-allow]')) return allow(on('[data-allow]').dataset.allow);
  if (on('#data-export')) return exportToFile();
  if (on('#data-import')) return $('#data-file').click();
  if (on('#import-confirm')) return confirmImport();
  if (on('#import-cancel')) { pendingImport = null; return paintImport(); }
  if (on('#welcome-again')) return showWelcomeAgain();
}
