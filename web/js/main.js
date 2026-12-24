// Where the page starts: it reads what was saved, puts the texts in the language of the user, and shows the screen
// the address asks for (#summary, #offers, #applications, #statistics, #settings/<group>, #guide/<step>), or the
// welcome guide (#welcome) the first time. It also holds what belongs to the whole page: the header, the keys, and
// drawing again whenever something changes.
//
// Each screen is a module of views/ with two functions: mount() listens (once), paint() draws from what state.js
// and feed.js hold (every time). Screens may also have onKey(event, key), onEscape() and focusSearch(), and
// enter() / leave() when they are drawn whole on coming into sight and emptied on leaving it (the settings page and
// the welcome guide, which share their parts); or leave() alone, to stop what they do while in sight (Summary's
// phrases). The settings page shows one group at a time and the setup guide one step, each with its own address
// (#settings/search, #guide/sources…; #settings alone is the first group, #guide the step to do next), so Back and
// Forward go from one to another.

import { BOOT } from './boot.js';
import { language, setLanguage, t } from './i18n.js';
import { today } from './dates.js';
import { KEYS } from './model.js';
import { isPassed } from './nextstep.js';
import { guideAddress, guideStep } from './guide.js';
import { settingsAddress, settingsGroup } from './settingsmodel.js';
import { data, onStoreStatus, start, subscribe, updateSettings } from './state.js';
import { $, $$, applyI18n, dialogOpen, hideTip, closeMenus, initUi, onPopoverOpen, showProblems, showStoreStatus, togglePopover, undoLast } from './ui.js';
import { listenToButton, mustWait } from './press.js';
import { html, render } from './html.js';
import { applyTheme, initTheme } from './theme.js';
import { loadExtensions } from './extensions.js';
import * as feed from './feed.js';
import { shortcutRows } from './shortcuts.js';
import * as summary from './views/summary.js';
import * as offers from './views/offers.js';
import * as applications from './views/applications.js';
import * as statistics from './views/statistics.js';
import * as settings from './views/settings.js';
import * as guide from './views/guide.js';
import * as welcome from './views/welcome.js';
import * as applicationDialog from './views/applicationdialog.js';
import * as profile from './settings/profile.js';
import * as connections from './settings/connections.js';
import * as engine from './settings/engine.js';
import * as curriculum from './settings/curriculum.js';
import * as meters from './settings/meters.js';
import * as replies from './settings/replies.js';
import { showWelcome, subscribe as onServerSettings } from './serversettings.js';

const VIEWS = { summary, offers, applications, statistics, settings, guide, welcome };
const ORDER = ['summary', 'offers', 'applications', 'statistics'];        // the keys 1 to 4
const TITLES = { summary: 'nav.summary', offers: 'nav.offers', applications: 'nav.applications', statistics: 'nav.statistics', guide: 'guide.page', welcome: 'welcome.page' };      // the settings page names its group
// The screens that show one part at a time: the part an address names, the address of a part, and the one in sight
const INNER = {
  settings: { read: settingsGroup, address: settingsAddress, shown: settings.shownGroup },
  guide: { read: guideStep, address: guideAddress, shown: guide.shownStep },
};
const ICONS = { settings: '#btn-settings', guide: '#btn-guide' };         // the screens the icons of the header lead to

let current = '';
let drawing = false;
let paintedOn = '';         // the day the screen in sight was last drawn
let passedOn = '';          // the next steps whose time had gone by when it was drawn
const passedSteps = () => data.applications.filter(application => application.next && isPassed(application.next)).map(application => application.id).join();

// ---------- drawing ----------

function paint() {
  paintedOn = today();
  passedOn = passedSteps();
  const waiting = offers.count();
  $('#offers-count').textContent = waiting === null ? '' : String(waiting);
  VIEWS[current].paint();
}

// Several changes in a row (an import writes many keys) are drawn once, and never under a button being pressed
function paintSoon() {
  if (drawing) return;
  drawing = true;
  queueMicrotask(() => { drawing = false; if (!mustWait(paint)) paint(); });
}

// What the tab of the browser says: the screen in sight (the settings page names its group too)
function pageTitle() {
  return t('page.title', { view: current === 'settings' ? settings.title() : t(TITLES[current] || 'nav.summary') });
}

// A link of the header says whether its screen is the one in sight
function markCurrent(link, on) {
  link.classList.toggle('on', on);
  if (on) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
}

/** Show a screen, by its address: its name, and for the settings page and the setup guide the part of them
 *  ("settings/search", "guide/sources"). An unknown screen shows Summary, an unknown group the first one, an unknown
 *  step the one to do next. `push`: the address is a new step of the history (the browser's Back button comes back),
 *  not the same one written again. */
function go(address, { push = false } = {}) {
  const [name, part] = String(address ?? '').split('/');
  const view = Object.hasOwn(VIEWS, name) ? name : 'summary';
  const inner = INNER[view], inside = inner ? inner.read(part) : '';
  const wanted = inner ? inner.address(inside) : view;
  // the address says which screen is in sight (a plain address, with nothing after it, is Summary too)
  if (location.hash !== '#' + wanted && (location.hash || wanted !== 'summary')) history[push ? 'pushState' : 'replaceState'](null, '', '#' + wanted);
  if (view === current && VIEWS[view].enter) {
    // a screen drawn whole is not drawn again: it only shows another of its parts
    if (inner && inside !== inner.shown()) {
      closeMenus();
      hideTip();
      scrollTo(0, 0);
      VIEWS[view].show(inside);
      document.title = pageTitle();
    }
    return;
  }
  if (current && current !== view) VIEWS[current].leave?.();
  current = view;
  closeMenus();
  hideTip();
  for (const section of $$('.view')) section.hidden = section.id !== 'view-' + view;
  for (const tab of $$('.tabs a')) markCurrent(tab, tab.dataset.view === view);
  for (const [name, button] of Object.entries(ICONS)) markCurrent($(button), name === view);
  scrollTo(0, 0);
  if (inner) VIEWS[view].enter(inside); else VIEWS[view].enter?.();
  document.title = pageTitle();
  paint();
}

// ---------- language ----------

// Put every text of the page in the language of the settings (or, without one, of the browser)
function applyLanguage() {
  setLanguage(data.settings.language);
  document.documentElement.lang = language();
  applyI18n();
  applyTheme(data.settings.theme);          // the button of the theme says what it does, in words
  document.title = pageTitle();
}

// ---------- keys ----------

function focusSearch() {
  if (!VIEWS[current].focusSearch) go(offers.focusSearch ? 'offers' : 'applications');
  VIEWS[current].focusSearch();
}

// Where something is typed (or chosen with the letters): a box that is ticked is not one of those places
const TYPING = 'textarea, select, input:not([type="checkbox"], [type="radio"])';

function keys(event) {
  if (event.defaultPrevented) return;           // an open menu, or a list, has already answered to it
  if (event.key === 'Escape') {
    // in a search box: the search is dropped and the box is left, the same in every browser
    const box = document.activeElement?.closest?.('.field') ? document.activeElement : null;
    if (box) {
      if (box.value) { box.value = ''; box.dispatchEvent(new Event('input', { bubbles: true })); }
      box.blur();
    }
    if (!dialogOpen()) VIEWS[current].onEscape?.();
    return;
  }
  const target = event.target;
  if (event.metaKey || event.ctrlKey || event.altKey || target.matches?.(TYPING) || target.isContentEditable) return;
  const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  if (dialogOpen()) {           // inside a dialog only "undo" works: what was just done there can be taken back
    if (key === 'z') undoLast();
    return;
  }
  if (current === 'welcome') { if (key === 'z') undoLast(); return; }        // the guide is followed with its own buttons
  if (key.length === 1 && '1234'.includes(key)) return go(ORDER[+key - 1], { push: current in INNER });
  if (key === '/') { event.preventDefault(); return focusSearch(); }
  if (key === 'n') { event.preventDefault(); return applicationDialog.openApplication(); }
  if (key === 's') return offers.sync();
  if (key === 'z') return undoLast();
  if (key === 'm') return togglePopover('pop-profile', $('#btn-profile'));
  if (key === ',') return settings.openSettings();
  if (key === '?') return togglePopover('pop-shortcuts', $('#btn-settings'));
  VIEWS[current].onKey?.(event, key);
}

// ---------- start ----------

start();
listenToButton();
initUi();
applyLanguage();
initTheme(() => data.settings.theme, theme => updateSettings({ theme }));
for (const part of [summary, offers, applications, statistics, applicationDialog, connections, engine, curriculum, meters, replies]) part.mount();
profile.mount(section => settings.openSettings(section));
settings.mount({ go: address => go(address, { push: true }), welcome: () => { welcome.restart(); go('welcome', { push: true }); } });
guide.mount({ go, settings: section => settings.openSettings(section) });
welcome.mount({ go: name => go(name, { push: true }) });
onPopoverOpen('pop-shortcuts', element => render(element, html`<h4>${t('shortcuts.title')}</h4><div class="keys">${shortcutRows()}</div>`));

onStoreStatus(showStoreStatus);
showProblems(BOOT.problems);

let shownLanguage = data.settings.language;
subscribe(key => {
  if (key === KEYS.settings || key === '*') {
    if (data.settings.language !== shownLanguage) {
      shownLanguage = data.settings.language;
      applyLanguage();
      feed.languageChanged();
      VIEWS[current].enter?.();         // the settings page and the guides are drawn whole, in the new language
    } else applyTheme(data.settings.theme);
  }
  paintSoon();
});
// The settings the server keeps (the minimum salary, how old an offer may be…) decide what the lists show
onServerSettings(paintSoon);
// The offers from the server: a mere step of the progress is drawn by the Offers screen itself (the buttons, the line
// under its title); anything else, by the whole page
feed.subscribe(kind => { if (kind !== 'progress') paintSoon(); });

document.addEventListener('keydown', keys);
document.addEventListener('click', event => {
  if (event.target.closest('.js-new')) applicationDialog.openApplication();
  if (event.target.closest('.js-sync')) offers.sync();
});
// the gear opens the settings at General (from a group of their own too): a new step of the history, as a link
$('#btn-settings').addEventListener('click', event => {
  event.preventDefault();
  settings.openSettings();
});
// the question mark opens the guide at the step to do next; pressed in the guide, it leaves the step in sight, as a tab
$('#btn-guide').addEventListener('click', event => { if (current === 'guide') event.preventDefault(); });
addEventListener('hashchange', () => go(location.hash.slice(1)));
// the charts are drawn to the width they have: when it changes, they are drawn again
let resizing;
addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(paint, 120); });
// the line under the header, only once the page has been scrolled
addEventListener('scroll', () => $('#bar').classList.toggle('scrolled', scrollY > 6), { passive: true });
// the days go by even if the page stays open: what "today" and "this week" mean is brought up to date when the
// page is looked at again, and when midnight passes with the page in sight; so is a next step whose time goes by
document.addEventListener('visibilitychange', () => { if (!document.hidden) paintSoon(); });
setInterval(() => { if (!document.hidden && (today() !== paintedOn || passedSteps() !== passedOn)) paintSoon(); }, 60000);

// The first time (nothing set up, nothing done), the welcome guide; otherwise the screen the address asks for
go(showWelcome() ? 'welcome' : location.hash.slice(1));

loadExtensions(BOOT.extensions);
feed.start();
if (BOOT.features?.auto_logo_recovery) applicationDialog.recoverLogos();
