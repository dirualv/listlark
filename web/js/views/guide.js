// The setup guide (#guide, the question mark of the header): how Listlark is set up, in a few short steps. On the left,
// the steps, each with whether this installation already has it; on the right, the one in sight: what it is for, how
// it is done, how the user has it now, and the button that opens the very place where it is done. It changes nothing
// itself: that is the settings page's (and, the first time, the welcome guide's: views/welcome.js). Only the last step
// has no such place: its button has the browser install Listlark as an app (see appwindow.js).
//
// Each step has its address (#guide/sources), so Back returns to it from the settings, done by then. #guide alone
// becomes the address of the first step left before there are offers (see guide.js, which says how each step is from
// what the page and the server know). What the server says is asked for each time the guide comes into sight, and
// drawn as it arrives.

import { html, render } from '../html.js';
import { t, tHtml } from '../i18n.js';
import * as format from '../format.js';
import { getCv, getProfile, getReplies } from '../api.js';
import { chosenName } from '../ai.js';
import { feed } from '../feed.js';
import { appWindow, install, subscribe as onAppWindow } from '../appwindow.js';
import { GUIDE_GROUPS, GUIDE_STEPS, aiParts, allDone, guideAddress, guideNext, guideStates, stepAfter, stepsMissing } from '../guide.js';
import { runWhen } from '../parts.js';
import { SOURCES, SOURCE_NEEDS, ageChoice, settingsAddress, settingsTarget } from '../settingsmodel.js';
import { loadSettings, server } from '../serversettings.js';
import { data } from '../state.js';
import { $, icon } from '../ui.js';
import { mustWait } from '../press.js';
import { SOURCE_NAMES } from '../settings/connections.js';
import { keepFocus } from '../settings/shared.js';
import * as engine from '../settings/engine.js';
import * as whereToWork from '../settings/location.js';
import * as search from '../settings/search.js';
import * as offers from './offers.js';
import { GROUP_TITLES } from './settings.js';

const GROUP_NAMES = { start: 'guide.group.start', more: 'guide.group.more' };
const TITLES = { roles: 'guide.roles.title', where: 'guide.where.title', sources: 'guide.sources.title', search: 'guide.search.title',
  ai: 'guide.ai.title', schedule: 'guide.schedule.title', replies: 'guide.replies.title', details: 'guide.details.title', window: 'guide.window.title' };
const TEXTS = { roles: 'guide.roles.text', where: 'guide.where.text', sources: 'guide.sources.text', search: 'guide.search.text',
  ai: 'guide.ai.text', schedule: 'guide.schedule.text', replies: 'guide.replies.text', details: 'guide.details.text', window: 'guide.window.text' };
// The icons the settings and the lists give the same things
const ICONS = { roles: 'search', where: 'home', sources: 'inbox', search: 'sync', ai: 'spark', schedule: 'clock', replies: 'mail', details: 'id', window: 'window' };
const STATES = { done: 'guide.state.done', todo: 'guide.state.todo', attention: 'guide.state.attention' };
// Where each thing is done: a group of the settings or one of its widgets (as settingsTarget() takes it), and its title
const PLACES = {
  roles: ['set-roles', 'settings.roles.title'], where: ['set-location', 'location.title'], sources: ['sources', 'settings.group.sources'],
  engine: ['set-engine', 'ai.engine.title'], cv: ['set-cv', 'ai.cv.file.title'], profile: ['set-profile', 'ai.profile.title'], meters: ['set-meters', 'ai.meters.title'],
  schedule: ['set-schedule', 'auto.title'], replies: ['set-replies', 'replies.title'], details: ['set-personal', 'personal.title'],
};
const MOST_TAGS = 10;

let navigate = () => {};        // given by main.js: show a screen by its address
let openSettings = () => {};    // given by main.js: the settings page at one of its parts
let shown = false;
let step = '';                  // the step in sight; "" until it is known which one is to be done next
let asked = 0;                  // the number of the last time the server was asked: later answers to an earlier one are dropped
let settled = false;            // it has answered everything it was going to: what is still not known will not be
let drawn = '';                 // the markup on the page
const told = { cv: null, profile: null, replies: null };      // what only this page asks for

const body = () => $('#guide-body');

/** Once, when the page starts. `go(address)` shows a screen in the place of this one ("guide/sources"), and
 *  `settings(target)` opens the settings page at a part of it. */
export function mount({ go, settings }) {
  navigate = go;
  openSettings = settings;
  onAppWindow(paint);
  $('#view-guide').addEventListener('click', event => {
    if (event.target.closest('#guide-install')) return void install();
    const place = event.target.closest('[data-go-section]');
    if (!place || event.metaKey || event.ctrlKey || event.shiftKey) return;        // opened in another tab: the browser sees to it
    event.preventDefault();
    openSettings(place.dataset.goSection);
  });
}

/** The step in sight. */
export function shownStep() {
  return step;
}

/** The guide comes into sight at a step ("": the one to do next), or its texts change language (the same step). */
export function enter(wanted) {
  shown = true;
  drawn = '';
  if (wanted !== undefined) step = wanted;
  draw();
  ask();
}

/** Another step, with the guide in sight. */
export function show(wanted) {
  step = wanted;
  draw();
}

export function leave() {
  shown = false;
}

/** Something has changed (here, in another window, or on the server): what the guide says of it follows. */
export function paint() {
  draw();
}

// ---------- what is known ----------

// Each answer is drawn as it comes; one that does not come leaves what it would say as not known
async function ask() {
  const number = ++asked;
  settled = false;
  const answers = [
    loadSettings(), engine.paint(), whereToWork.paint(),       // the names of the countries, to say where the user can work
    ...Object.entries({ cv: getCv, profile: getProfile, replies: getReplies })
      .map(([name, question]) => question().then(answer => { if (number === asked) told[name] = answer; })),
  ].map(answer => answer.catch(() => { /* no server */ }).then(() => { if (number === asked) draw(); }));
  await Promise.all(answers);
  if (number !== asked) return;
  settled = true;
  draw();
}

const known = () => ({
  roles: data.roles, location: server.settings.search.location, sources: server.settings.sources, syncedAt: feed.offers?.updated_at || null,
  engine: engine.currentEngine(), profile: told.profile, meters: feed.meters, schedule: server.settings.schedule, replies: told.replies, details: data.profile, appWindow: appWindow(),
});

// ---------- drawing ----------

function draw() {
  if (!shown || mustWait(draw)) return;
  const now = known(), states = guideStates(now);
  // which one is next depends on what the server says: chosen once that is known, its address takes the place of
  // #guide, so that the way back leads to this step even when it is no longer the next one
  if (!step && (server.loaded || settled)) {
    step = guideNext(states);
    navigate(guideAddress(step));
  }
  const missing = stepsMissing(states), all = allDone(states);
  $('#guide-sub').textContent = missing === null ? t('guide.sub') : missing ? t('guide.sub.missing', { count: missing }) : all ? t('guide.sub.all') : t('guide.sub.ready');
  const markup = html`${navigation(states)}${step ? card(now, states[step]) : ''}`;
  if (String(markup) === drawn) return;          // nothing new to say: what the user may be selecting stays as it is
  drawn = String(markup);
  keepFocus(body(), () => render(body(), markup));
}

function mark(state, number) {
  const inside = state === 'done' ? icon('check') : state === 'attention' ? '!' : String(number);
  return html`<span class="gd-mark${state === 'done' || state === 'attention' ? ' ' + state : ''}" aria-hidden="true">${inside}</span>`;
}

function navigation(states) {
  const link = each => html`<li><a id="guide-to-${each}" href="#${guideAddress(each)}" class="${each === step ? 'on' : ''}"${each === step ? html` aria-current="step"` : ''}>
    ${mark(states[each], GUIDE_STEPS.indexOf(each) + 1)}<span>${t(TITLES[each])}${STATES[states[each]] ? html`<span class="sr-only"> (${t(STATES[states[each]])})</span>` : ''}</span></a></li>`;
  return html`<nav class="gd-nav" aria-label="${t('guide.index')}">${Object.entries(GUIDE_GROUPS).map(([group, steps]) => html`<h2>${t(GROUP_NAMES[group])}</h2><ol>${steps.map(link)}</ol>`)}</nav>`;
}

function card(now, state) {
  const next = stepAfter(step), button = opener(now, state);
  return html`<section class="gd-card" aria-labelledby="guide-step-h">
    <div class="gd-main"><span class="gd-tile">${icon(ICONS[step])}</span>
      <h2 id="guide-step-h">${t(TITLES[step])}</h2><p class="gd-lead">${t(TEXTS[step])}</p>
      <ol class="gd-how">${HOW[step](now).map(({ text, done = false }, index) => html`<li>${mark(done ? 'done' : '', index + 1)}<span>${text}${done ? html`<span class="sr-only"> (${t('guide.state.done')})</span>` : ''}</span></li>`)}</ol>
      ${button ? html`<div class="gd-go">${button}</div>` : ''}</div>
    <aside class="gd-now" aria-labelledby="guide-now-h"><h3 id="guide-now-h">${t('guide.now')}</h3><dl>${NOW[step](now)}</dl></aside>
    ${next ? html`<a class="gd-next" id="guide-next" href="#${guideAddress(next)}"><span>${t('guide.next', { step: t(TITLES[next]) })}</span>${icon('next')}</a>` : ''}</section>`;
}

// The links to the places of the settings are real ones, to their group; a click goes on to the very widget
const groupOf = place => '#' + settingsAddress(settingsTarget(place).group);

// The button that opens where the step is done (it stands out once the step is known not to be), and how to find that
// place again. A window of its own is the browser's to give: a button only when it lets the page ask for it
function opener(now, state) {
  const tone = state && state !== 'done' ? ' primary' : '';
  if (step === 'window') return state === 'todo' ? html`<button type="button" class="btn primary" id="guide-install">${t('guide.window.install')}</button>` : '';
  if (step === 'search') return html`<a class="btn${tone}" id="guide-open" href="#offers">${t('guide.open', { place: t('offers.title') })}</a>`;
  const [target, name] = PLACES[step === 'ai' ? aiPlace(now) : step];
  return html`<a class="btn${tone}" id="guide-open" href="${groupOf(target)}" data-go-section="${target}">${t('guide.open', { place: t(name) })}</a>
    <span class="muted">${t('guide.place', { group: t(GROUP_TITLES[settingsTarget(target).group]) })}</span>`;
}

// The first part of the AI that is not there yet; with all of them, the meters, which is where there is most to choose
function aiPlace(now) {
  const parts = aiParts(now);
  if (parts.engine === false) return 'engine';
  if (parts.profile === false) return told.cv?.cv ? 'profile' : 'cv';
  return 'meters';
}

// ---------- how each step is done ----------

// A link inside a sentence to where that is done
const go = (place, text) => html`<a class="go-link" href="${groupOf(place)}" data-go-section="${place}">${text}</a>`;

// What to do, one thing after another. Those of the AI are three things in three places: each says whether it is there
const HOW = {
  roles: () => [{ text: t('guide.roles.how1') }, { text: t('guide.roles.how2') }, { text: t('guide.roles.how3') }],
  where: () => [{ text: t('guide.where.how1') }, { text: t('guide.where.how2') },
    { text: tHtml('guide.where.how3', { salary: go('set-salary', t('guide.where.how3.salary')), age: go('set-age', t('guide.where.how3.age')) }) }],
  sources: () => [{ text: t('guide.sources.how1') }, { text: tHtml('guide.sources.how2', { apify: go('set-apify', t('guide.sources.how2.apify')) }) },
    { text: tHtml('guide.sources.how3', { mail: go('set-mail', t('guide.sources.how3.mail')) }) }],
  search: () => [{ text: t('guide.search.how1') }, { text: t('guide.search.how2') }, { text: t('guide.search.how3') }],
  ai(now) {
    const parts = aiParts(now);
    return [{ done: parts.engine === true, text: tHtml('guide.ai.how1', { engine: go('set-engine', t('guide.ai.how1.engine')) }) },
      { done: parts.profile === true, text: tHtml('guide.ai.how2', { cv: go('set-cv', t('guide.ai.how2.cv')) }) },
      { done: parts.meters === true, text: tHtml('guide.ai.how3', { meters: go('set-meters', t('guide.ai.how3.meters')) }) }];
  },
  schedule: () => [{ text: t('guide.schedule.how1') }, { text: t('guide.schedule.how2') }, { text: t('guide.schedule.how3') }],
  replies: () => [{ text: tHtml('guide.replies.how1', { engine: go('set-engine', t('guide.replies.how1.engine')) }) },
    { text: t('guide.replies.how2') }, { text: t('guide.replies.how3') }],
  details: () => [{ text: t('guide.details.how1') }, { text: t('guide.details.how2') }],
  // one press where the browser lets the page ask; elsewhere, where each browser has it
  window: ({ appWindow: { offered } }) => [...offered ? [{ text: t('guide.window.how.offered') }] : [{ text: t('guide.window.how.chrome') }, { text: t('guide.window.how.safari') }],
    { text: t('guide.window.how.running') }],
};

// ---------- how the user has it now ----------

const fact = (label, value) => html`<div><dt>${label}</dt><dd>${value}</dd></div>`;
const muted = text => html`<span class="muted">${text}</span>`;
const none = () => muted(t('guide.none'));
const inUse = on => on ? html`<span class="state on">${t('settings.sources.state.on')}</span>` : html`<span class="state off">${t('guide.off')}</span>`;
// Something the server has not said: it is still being asked, or it will not say
const unknown = () => muted(settled ? t('settings.about.folder.unknown') : t('settings.sources.loading'));

function tags(list) {
  return html`<span class="tags">${list.slice(0, MOST_TAGS).map(each => html`<span class="tag">${each}</span>`)}${list.length > MOST_TAGS ? html`<span class="tag">+${format.number(list.length - MOST_TAGS)}</span>` : ''}</span>`;
}

function sourceState(name, { enabled, ready }) {
  if (!enabled) return html`<span class="state off">${t('settings.sources.state.off')}</span>`;
  if (ready) return inUse(true);
  return html`<span class="state missing">${t(SOURCE_NEEDS[name] === 'mail' ? 'settings.sources.state.no_mail' : 'settings.sources.state.no_token')}</span>`;
}

const NOW = {
  roles: () => fact(t('welcome.summary.roles'), data.roles.length ? tags(data.roles) : none()),
  where({ location }) {
    const hours = server.settings.search.max_age_hours, age = hours ? ageChoice(hours) : null;
    return html`${fact(t('welcome.summary.where'), location.mode ? whereToWork.summaryText() : unknown())}
      ${fact(t('welcome.summary.salary'), server.loaded ? search.minimumText() || muted(t('welcome.summary.salary.none')) : unknown())}
      ${fact(t('age.title'), age ? t(age.unit === 'days' ? 'age.days' : 'age.hours', { count: age.count }) : unknown())}`;
  },
  sources({ sources }) {
    const there = SOURCES.filter(name => sources[name]);
    return there.length ? there.map(name => fact(t(SOURCE_NAMES[name]), sourceState(name, sources[name]))) : fact(t('welcome.summary.sources'), unknown());
  },
  search({ syncedAt }) {
    const waiting = offers.count();
    return html`${fact(t('guide.search.last'), feed.sync.running ? muted(t('offers.empty.searching')) : syncedAt ? format.ago(syncedAt) : none())}
      ${syncedAt && waiting !== null ? fact(t('offers.place.review'), format.number(waiting)) : ''}`;
  },
  ai(now) {
    const parts = aiParts(now), name = chosenName(now.engine), cv = told.cv?.cv;
    return html`${fact(t('ai.engine.title'), parts.engine === null ? unknown() : !name ? none() : parts.engine ? name : html`${name}<span class="gd-warn">${t('ai.engine.not_ready')}</span>`)}
      ${fact(t('ai.cv.file.title'), !told.cv ? unknown() : cv ? cv.name : none())}
      ${fact(t('ai.profile.title'), parts.profile === null ? unknown() : parts.profile ? t('guide.state.done') : none())}
      ${fact(t('ai.meters.title'), parts.meters === null ? unknown() : inUse(parts.meters))}`;
  },
  schedule({ schedule }) {
    if (!schedule) return fact(t('auto.title'), unknown());
    if (!schedule.enabled) return fact(t('auto.title'), inUse(false));
    return html`${fact(t('auto.times'), format.list(schedule.times.map(format.clock)))}
      ${fact(t('auto.days'), t(schedule.days === 'weekdays' ? 'auto.days.weekdays' : 'auto.days.every_day'))}
      ${fact(t('guide.schedule.next'), schedule.next_run ? format.capitalize(runWhen(schedule.next_run))
        : schedule.how === 'unavailable' ? html`<span class="gd-warn">${format.capitalize(t('auto.next.unavailable'))}</span>` : none())}`;
  },
  replies({ replies }) {
    if (!replies) return fact(t('replies.title'), unknown());
    if (!replies.enabled) return fact(t('replies.title'), inUse(false));
    const boxes = [replies.mailboxes?.alerts?.read ? t('replies.mailbox.alerts') : '', replies.mailboxes?.own?.read ? t('replies.mailbox.own') : ''].filter(Boolean);
    return html`${fact(t('replies.mailbox'), !boxes.length ? none() : html`${boxes.map(box => html`<span class="gd-line">${box}</span>`)}${replies.ready ? '' : html`<span class="gd-warn">${t('settings.sources.state.no_mail')}</span>`}`)}
      ${replies.engine ? '' : fact(t('ai.engine.title'), none())}
      ${fact(t('guide.replies.last'), replies.checked_at ? format.ago(replies.checked_at) : none())}`;
  },
  window: ({ appWindow: { own } }) => fact(t('guide.window.where'), t(own ? 'guide.window.where.own' : 'guide.window.where.tab')),
  details: () => fact(t('personal.title'), data.profile.length ? tags(data.profile.map(field => field.label)) : none()),
};
