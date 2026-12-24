// The Offers screen: what the last sync found, to review one by one. Each offer shows its company, how long ago it
// was published, where and how it is done, its salary and what the AI meters that are visible say: how well it fits,
// the reputation of the company (an opinion the AI writes, over 10) and the first personal criterion shown (its column
// is named after it); a click opens why (the detail, with every criterion and its explanation, and the date and the
// sources of the reputation), and from there or from the row it is opened, saved for later, marked as applied (both
// make it an application) or discarded. The row also marks it as seen without opening it, or takes that back. A meter that is hidden takes its column and its order with it; what was
// assessed in another language, with an older profile or with an older criterion is marked quietly, with the way to
// assess it again. While the AI assesses, the card says how far it has got and lets it be stopped; with an engine
// paid per use it first shows what a batch would cost, and nothing starts until the user confirms it. Above the list: which list (to review, discarded,
// and the ones that do not fit where the user can work), quick filters that combine, more filters, a search and
// the order. Several offers can be ticked and dealt with at once, and everything has its key.
//
// The page asks this module for what it shows elsewhere, by these names:
//
//     mount()                      once, when the page starts: listen to what is inside #offers-card, and to the
//                                  offers that come from the server (feed.js)
//     paint()                      draw the screen (#offers-title, #offers-sub, #offers-credit and #offers-card);
//                                  called whenever it is shown or something changes
//     count()                      how many offers there are to review, for the tab of the header; null: no figure
//                                  (no sync yet, or none to review)
//     summary()                    what Summary says about the offers: { fresh, toReview, goodFit } (how many are new,
//                                  how many are waiting to be reviewed, how many of those fit well); null: no sync yet
//     paintSummaryCard(list, link) draw the "offers to review" card of Summary: `list` is its list (#sum-offers),
//                                  `link` the link at its top right (#sum-offers-link)
//     sync()                       start looking for offers (the Sync buttons, class js-sync, and the S key).
//                                  While it runs: class "going" on the buttons, and how far it has got in the
//                                  .js-sync-ring of the button that is only an icon and of the line under the title
//     shortcuts                    the keys of this screen for the list of shortcuts: [[key, …], key of the text]
//     onKey(event, key)            a key pressed while this screen is shown and nothing else took it
//     onEscape()                   Esc pressed while this screen is shown
//     focusSearch()                "/" puts the cursor in the search box
//
// Where each offer goes and how the list is filtered and ordered is decided in postings.js; the offers, the sync and
// the AI meters are followed in feed.js; what the user does with an offer is kept in state.js (discarded and seen
// offers, the two filters that are kept, the excluded companies).

import { html, join, raw, render } from '../html.js';
import { t, tHtml } from '../i18n.js';
import * as format from '../format.js';
import { today } from '../dates.js';
import { BOOT } from '../boot.js';
import { companyKey, isExcluded } from '../model.js';
import * as stats from '../stats.js';
import * as postings from '../postings.js';
import { ageChoice } from '../settingsmodel.js';
import { errorText } from '../errors.js';
import { allFailed, assessAgain, confirmEstimate, context, dismissNotice, dropEstimate, feed, maxAgeHours, score, startSync, stopAssessment, subscribe, tryAgain } from '../feed.js';
import { COMMANDS, criterionResult, engineName, shownMeters } from '../ai.js';
import { addApplication, allowCompany, data, excludeCompany, setDiscarded, setOnlyEnglish, setOnlyRoleMatches, setSeen } from '../state.js';
import { $, $$, closeMenus, dialogOpen, icon, menu, onPopoverOpen, refreshTip, toast, undoable } from '../ui.js';
import { mustWait } from '../press.js';
import { logo, runWhen, workModeName } from '../parts.js';
import { ring } from '../charts.js';
import { openSettings } from './settings.js';
import { showApifyError } from '../settings/connections.js';
import * as searches from '../settings/searches.js';

export const shortcuts = [
  [['J', 'K'], 'shortcuts.offers.move'], [['↵'], 'shortcuts.offers.why'], [['O'], 'shortcuts.offers.open'], [['V'], 'shortcuts.offers.seen'],
  [['G'], 'shortcuts.offers.save'], [['A'], 'shortcuts.offers.applied'], [['X'], 'shortcuts.offers.discard'],
  [['⇧', 'X'], 'shortcuts.offers.exclude'], [['S'], 'shortcuts.offers.sync'],
];

const PLACES = postings.placeOptions(BOOT.ui);      // how places are shortened: the server's settings say it
const SUMMARY_SHOWN = 5;                              // the offers that fit in the card of Summary

// What the list shows now
const view = {
  place: 'review',            // which list: 'review', 'discarded', or one of those the settings leave out (HIDDEN)
  chips: new Set(),           // the quick filters that are on (see postings.QUICK_FILTERS)
  query: '',                  // the words searched
  sort: 'fit',                // the order (see SORT_VALUES in postings.js)
  hideSeen: false,            // "more filters" that are not kept: hide the ones already seen, only the ones to
  onlyCheck: false,           // check, one of the roles, one site, a salary
  role: '',
  site: '',
  minSalary: null,            // { amount, currency } over a year, or null
  selected: null,             // the offer the keys act on
  open: null,                 // the offer whose detail is open
  checked: new Set(),         // the offers ticked, to deal with several at once
  lastChecked: null,          // the last one ticked or unticked: Shift+click reaches from there
};
let shown = [];               // the offers of the list as it was last drawn, in that order
let reorderLater = false;     // the list did not change its order under the pointer: it does when the pointer leaves
let revealing = null;         // an offer to bring into view once the screen is drawn (it was chosen in Summary)

const PLACE_NAMES = { review: 'offers.place.review', discarded: 'offers.place.discarded', nofit: 'offers.place.nofit', below: 'offers.place.below', nosalary: 'offers.place.nosalary' };
// The lists of what the settings leave out (where the user works, the minimum salary, offers without a salary):
// reached from the end of the list and from "More filters", and shown among the others only while one is open
const HIDDEN = ['nofit', 'below', 'nosalary'];
const HIDDEN_FEET = { nofit: 'offers.foot.nofit', below: 'offers.foot.below', nosalary: 'offers.foot.nosalary' };
const HIDDEN_SETTINGS = { nofit: 'set-location', below: 'set-salary', nosalary: 'set-salary' };
const CHIP_NAMES = { fresh: 'offers.chip.fresh', auto: 'offers.chip.auto', goodFit: 'offers.chip.good_fit', remote: 'offers.chip.remote', salary: 'offers.chip.salary' };
const SORT_NAMES = { fit: 'offers.sort.fit', recent: 'offers.sort.recent', salary: 'offers.sort.salary', company: 'offers.sort.company', criterion: 'offers.sort.criterion' };
// The columns of the list, by what they show: the ones of the meters are only there while the meter is visible
const COLUMNS = { check: '22px', logo: '40px', offer: 'minmax(260px, 2.6fr)', place: 'minmax(150px, 1fr)', salary: 'minmax(110px, .7fr)',
  fit: '98px', reputation: '78px', criterion: '120px', acts: '168px' };
// Why a result may be worth assessing again, as a quiet mark says it
const OUTDATED_NAMES = { language: 'offers.outdated.language', profile: 'offers.outdated.profile', criterion: 'offers.outdated.criterion' };
// What a batch of the meters is made of, and how each part of it is told while it goes on
const COUNT_NAMES = { offers: 'ai.count.offers', companies: 'ai.count.companies', salaries: 'ai.count.salaries' };
const BATCH_PHASES = { offers: 'ai.batch.offers', companies: 'ai.batch.companies', salaries: 'ai.batch.salaries' };
// What has to be done before a batch the server refused, by the code of the refusal: where, and the text of its button
const FIRST = { ai_not_enabled: ['set-meters', 'ai.action.meters'], ai_engine_not_chosen: ['set-engine', 'ai.searches.go_engine'], profile_missing: ['set-cv', 'ai.searches.go_profile'],
  ai_cap_too_low: ['set-engine', 'ai.action.engine'] };
// What "assess again" can take
const AGAIN_NAMES = { outdated: 'offers.again.outdated', language: 'offers.again.language', profile: 'offers.again.profile', all: 'offers.again.all' };
const ACTIONS = {
  seen: ['check', 'offers.action.seen'], unseen: ['check', 'offers.action.unseen'],
  open: ['ext', 'offers.action.open'], save: ['save', 'offers.action.save'], applied: ['send', 'offers.action.applied'],
  discard: ['x', 'offers.action.discard'], recover: ['undo', 'offers.action.recover'],
};
const FIT_VERDICTS = { tentative: 'offers.fit.tentative', good: 'offers.fit.good', fair: 'offers.fit.fair', poor: 'offers.fit.poor' };
const REPUTATION_VERDICTS = { good: 'offers.reputation.good', fair: 'offers.reputation.fair', poor: 'offers.reputation.poor' };
const LEVEL_NAMES = ['offers.level.low', 'offers.level.medium', 'offers.level.high'];
// The parts of a fit: its name, and how it reads when it is high, middling or low
const FIT_SECTIONS = [
  ['skills', 'offers.section.skills', ['offers.section.skills.0', 'offers.section.skills.1', 'offers.section.skills.2']],
  ['role', 'offers.section.role', ['offers.section.role.0', 'offers.section.role.1', 'offers.section.role.2']],
  ['seniority', 'offers.section.seniority', ['offers.section.seniority.0', 'offers.section.seniority.1', 'offers.section.seniority.2']],
  ['sector', 'offers.section.sector', ['offers.section.sector.0', 'offers.section.sector.1', 'offers.section.sector.2']],
];
const REPUTATION_SECTIONS = [['treatment', 'offers.company.treatment'], ['stability', 'offers.company.stability'], ['pay', 'offers.company.pay'], ['hiring', 'offers.company.hiring']];
// Where a salary that is not next to the title of the offer comes from
const SALARY_BASES = { offer: 'offers.detail.salary.offer', company: 'offers.detail.salary.company', market: 'offers.detail.salary.market' };
// Why an offer may not fit where the user can work, by its code ({home}, {region}, {cities_neg}: the user's places)
const REASONS = {
  title_other_region: 'offers.reason.title_other_region',
  title_mentions_home_or_region: 'offers.reason.title_mentions_home_or_region',
  check_remote_from_home: 'offers.reason.check_remote_from_home',
  remote_not_from_home: 'offers.reason.remote_not_from_home',
  description_mentions_home: 'offers.reason.description_mentions_home',
  remote_region_unspecified: 'offers.reason.remote_region_unspecified',
  check_city_in_home: 'offers.reason.check_city_in_home',
  title_mentions_home: 'offers.reason.title_mentions_home',
  not_in_target_cities: 'offers.reason.not_in_target_cities',
  remote_unspecified: 'offers.reason.remote_unspecified',
  location_unspecified: 'offers.reason.location_unspecified',
  unreadable: 'offers.reason.unreadable',
  joppy_account_only: 'offers.reason.joppy_account_only',
};
// What was left out of the list after a sync, by reason
const LEFT_OUT = {
  discarded: 'sync.out.discarded', location: 'sync.out.location', language: 'sync.out.language', role: 'sync.out.role',
  applied: 'sync.out.applied', expired: 'sync.out.expired', old: 'sync.out.old', closed: 'sync.out.closed',
  salary: 'sync.out.salary', no_salary: 'sync.out.no_salary',
};
const SOURCE_NAMES = { boards: 'sources.name.boards', google_apify: 'sources.name.google', linkedin_apify: 'sources.name.linkedin', email_alerts: 'sources.name.mail' };

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
// A text of the server's settings for this page (`ui`), or "" if they do not give one
const uiText = name => { const value = BOOT.ui?.[name]; return typeof value === 'string' ? value.trim() : ''; };
const noFitText = () => uiText('location_no_fit') || t('offers.place.nofit.title');
const hiddenTitle = place => place === 'nofit' ? noFitText() : place === 'below' ? t('offers.place.below.title') : t('offers.place.nosalary.title');
const offers = () => feed.offers?.offers || [];
const find = id => offers().find(offer => offer.id === id) || null;
const visible = () => !$('#view-offers').hidden;
const outOfTen = value => format.number(value / 10, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const dayOf = moment => typeof moment === 'string' && /^\d{4}-\d\d-\d\d/.test(moment) ? moment.slice(0, 10) : '';
let meters = shownMeters(null);   // which meters the list shows now (see ai.shownMeters)

// ---------- starting ----------

export function mount() {
  render($('#offers-card'), html`<div id="offers-notice"></div><div id="offers-ai"></div>
    <div class="tools">
      <div class="seg" id="offers-places" role="group"></div>
      <div class="chips" id="offers-chips" role="group"></div>
      <button type="button" class="chip" id="offers-more" data-pop="pop-offer-filters" aria-haspopup="dialog" aria-expanded="false">${icon('filter')}<span></span><b></b></button>
      <div class="right"><label class="field">${icon('search')}<input id="offers-search" type="search" autocomplete="off"><kbd>/</kbd></label>
        <label class="selw"><select id="offers-sort"></select>${icon('down')}</label></div>
    </div>
    <div class="list offers" id="offers-list"></div>
    <div class="bulk" id="offers-bulk" hidden role="status"></div>`);

  $('#offers-places').addEventListener('click', event => {
    const button = event.target.closest('[data-place]');
    if (!button || button.dataset.place === view.place) return;
    Object.assign(view, { place: button.dataset.place, selected: null, open: null, lastChecked: null });
    view.checked.clear();
    paint();
  });
  $('#offers-chips').addEventListener('click', event => {
    const chip = event.target.closest('[data-chip]');
    if (!chip) return;
    if (!view.chips.delete(chip.dataset.chip)) view.chips.add(chip.dataset.chip);
    paint();
  });
  // "search" too: some browsers empty a search box on Esc without saying it as an "input"
  for (const type of ['input', 'search']) {
    $('#offers-search').addEventListener(type, event => { if (event.target.value !== view.query) { view.query = event.target.value; paint(); } });
  }
  $('#offers-sort').addEventListener('change', event => { view.sort = event.target.value; paint(); });

  const list = $('#offers-list');
  list.addEventListener('click', listClick);
  list.addEventListener('auxclick', event => { if (event.button === 1) opening(event); });
  list.addEventListener('mousedown', event => { if (event.shiftKey && event.target.closest('.ck')) event.preventDefault(); });   // Shift+click ticks, it does not select text
  list.addEventListener('pointerleave', () => { if (reorderLater) paint(); });
  list.addEventListener('focusin', event => {
    const row = event.target.closest('.row[data-id]');
    if (row && row.dataset.id !== view.selected) select(row.dataset.id);
  });
  $('#offers-bulk').addEventListener('click', bulkClick);
  $('#offers-notice').addEventListener('click', noticeClick);
  $('#offers-ai').addEventListener('click', aiClick);
  $('#offers-sub').addEventListener('click', event => { const button = event.target.closest('[data-again]'); if (button) againMenu(button); });
  onPopoverOpen('pop-offer-filters', paintFilters);
  $('#pop-offer-filters').addEventListener('change', filterChange);
  $('#pop-offer-filters').addEventListener('click', hiddenClick);

  // Summary: its card of offers is drawn here, and its figure of new offers shows them
  $('#sum-offers').addEventListener('click', summaryClick);
  $('#sum-offers').addEventListener('auxclick', event => { if (event.button === 1) opening(event); });
  $('#sum-offers').addEventListener('keydown', event => {
    if ((event.key === 'Enter' || event.key === ' ') && event.target.matches('.row[data-id]')) { event.preventDefault(); reveal(event.target.dataset.id); }
  });
  $('#sum-kpis').addEventListener('click', event => {
    if (!event.target.closest('a[href="#offers"]')) return;
    clearFilters();
    view.chips.add('fresh');
  });

  subscribe(fed);
  paintSyncButtons();
  // "synced 5 min ago" stays true while the page is open
  setInterval(() => { if (visible() && !feed.sync.running) paintSub(); }, 30000);
}

// ---------- what other screens ask ----------

export function count() {
  if (!feed.offers) return null;
  return postings.placeCounts(offers(), context()).review || null;
}

export function summary() {
  if (!feed.offers?.updated_at) return null;
  const found = postings.offersSummary(offers(), context());
  return shownMeters(feed.meters, offers()).fit ? found : { ...found, goodFit: null };      // a hidden fit says nothing
}

export function paintSummaryCard(list, link) {
  meters = shownMeters(feed.meters, offers());
  list.classList.toggle('no-fit', !meters.fit);
  const ctx = context(), top = postings.topOffers(offers(), ctx, SUMMARY_SHOWN), total = postings.placeCounts(offers(), ctx).review;
  link.textContent = total > top.length ? t('summary.offers.link_count', { count: total }) : t('summary.offers.link');
  if (top.length) return render(list, html`${top.map(offer => compactRow(offer, ctx))}`);
  render(list, feed.sync.running ? html`<div class="empty"><b>${t('offers.empty.searching')}</b></div>`
    : html`<div class="empty"><b>${t('summary.offers.empty.title')}</b>${t('summary.offers.empty.text')}</div>`);
}

export function focusSearch() {
  $('#offers-search').focus();
}

// ---------- drawing ----------

function filters() {
  return { place: view.place, chips: view.chips, query: view.query, sort: view.sort, hideSeen: view.hideSeen, onlyCheck: view.onlyCheck, role: view.role, site: view.site, minSalary: view.minSalary,
    criterion: meters.criterion?.id || '', estimates: meters.salary };
}

// The orders there are now: those of hidden meters are not
function sorts() {
  return Object.keys(SORT_NAMES).filter(sort => sort === 'fit' ? meters.fit : sort === 'company' ? meters.reputation : sort === 'criterion' ? !!meters.criterion : true);
}

export function paint() {
  meters = shownMeters(feed.meters, offers());
  if (!sorts().includes(view.sort)) view.sort = sorts()[0];
  if (!meters.fit) view.chips.delete('goodFit');
  const ctx = context(), counts = postings.placeCounts(offers(), ctx);
  if (HIDDEN.includes(view.place) && !counts[view.place]) view.place = 'review';      // those lists are only there while they have offers
  paintSub();
  paintNotice();
  paintAi();
  paintTools(ctx, counts);

  let order = postings.visibleOffers(offers(), ctx, filters(), PLACES);
  // Under the pointer the list keeps its order (results arriving would move it while it is being read): the new
  // order comes when the pointer leaves
  reorderLater = false;
  if ($('#offers-list').matches(':hover') && shown.length) {
    const before = new Map(shown.map((offer, index) => [offer.id, index]));
    const kept = order.filter(offer => before.has(offer.id)).sort((a, b) => before.get(a.id) - before.get(b.id));
    const frozen = [...kept, ...order.filter(offer => !before.has(offer.id))];
    if (frozen.some((offer, index) => offer !== order[index])) { order = frozen; reorderLater = true; }
  }
  shown = order;
  // What is no longer in the list is no longer ticked: nothing is discarded without being seen
  const ids = new Set(shown.map(offer => offer.id));
  view.checked = new Set([...view.checked].filter(id => ids.has(id)));
  if (!ids.has(view.selected)) view.selected = null;
  if (!ids.has(view.open)) view.open = null;
  paintList(ctx, counts);
  paintBulk();
  if (revealing) {
    const id = revealing;
    revealing = null;
    setTimeout(() => {       // once the page has finished showing the screen (it scrolls to the top)
      const row = $(`#offers-list .row[data-id="${CSS.escape(id)}"]`);
      row?.scrollIntoView({ block: 'center' });
      row?.focus({ preventScroll: true });
    });
  }
}

// What Apify has cost this month, after its logo, a link to its page of use and billing: next to the button to sync,
// which is what spends it. It stays there during a sync, when this runs every second: it is only drawn again when
// it says something else, so the link keeps the focus
const APIFY_USAGE = 'https://console.apify.com/billing';
let creditDrawn = null;

function paintCredit() {
  const slot = $('#offers-credit'), credit = feed.offers?.updated_at ? feed.offers.apify_credit : null;
  const known = isObject(credit) && Number.isFinite(credit.used) && Number.isFinite(credit.max);
  slot.hidden = !known;
  if (!known) return;
  const open = t('offers.sub.credit.open');
  const text = t('offers.sub.credit', { used: format.money(credit.used, 'USD'), max: format.money(credit.max, 'USD') });
  if (creditDrawn === open + text) return;
  creditDrawn = open + text;
  render(slot, html`<a href="${APIFY_USAGE}" target="_blank" rel="noopener noreferrer" title="${open}" aria-label="${open}">${icon('apify')}</a><span title="${t('offers.sub.credit.title')}">${text}</span>`);
}

// The line under the title: how fresh the offers are (how many there are, the table says), or how the sync is going
function paintSub() {
  if (mustWait(paintSub)) return;
  paintCredit();
  const sub = $('#offers-sub'), hours = maxAgeHours(), last = feed.offers?.updated_at, { unit, count } = ageChoice(hours);
  // the title says how old the offers can be
  $('#offers-title').textContent = hours ? t(unit === 'days' ? 'offers.title.days' : 'offers.title.hours', { count }) : t('offers.title');
  if (feed.sync.running) return paintSyncing(sub);
  const parts = last ? [t('offers.sub.synced', { when: format.ago(last) })] : [t('offers.sub.never'), uiText('location_summary')];
  // what was assessed in another language, or with an older profile: said quietly, with the way to assess it again
  const old = last && feed.meters?.enabled === true && !feed.scoring.running ? sizeOf(feed.policy.again?.outdated) : 0;
  render(sub, html`${join(parts, ' · ')}${old ? html` · <button type="button" class="go-link quiet-link" data-again aria-haspopup="menu" aria-expanded="false" title="${t('offers.sub.outdated.title')}">${t('offers.sub.outdated', { count: old })}</button>` : ''}`);
  refreshTip();
}

function paintTools(ctx, counts) {
  $('#offers-card .tools').hidden = !feed.offers?.updated_at;        // before the first sync there is nothing to filter
  // the offers the settings leave out are reached from the end of the list; their list shows here while it is open
  const places = ['review', 'discarded', ...(HIDDEN.includes(view.place) ? [view.place] : [])];
  $('#offers-places').setAttribute('aria-label', t('offers.place.label'));
  render($('#offers-places'), html`${places.map(place => html`<button type="button" data-place="${place}" class="${view.place === place ? 'on' : ''}" aria-pressed="${String(view.place === place)}"${HIDDEN.includes(place) ? html` title="${hiddenTitle(place)}"` : ''}>${t(PLACE_NAMES[place])} <b>${counts[place]}</b></button>`)}`);

  const chipCounts = postings.chipCounts(offers(), ctx, filters());
  // the quick filters have little to say of offers that cannot be done from where the user works (they are not even assessed)
  $('#offers-chips').hidden = view.place === 'nofit';
  if (view.place === 'nofit') view.chips.clear();
  $('#offers-chips').setAttribute('aria-label', t('offers.chip.label'));
  // the offers of the last automatic sync: a chip only while there are some (or while it is on)
  const shownChip = name => name === 'goodFit' ? meters.fit : name === 'auto' ? ctx.autoIds.size > 0 || view.chips.has('auto') : true;
  const chipTitle = name => name === 'auto' ? t('offers.chip.auto.title') : name === 'salary' && meters.salary ? t('offers.chip.salary.title') : '';
  render($('#offers-chips'), html`${Object.keys(CHIP_NAMES).filter(shownChip).map(name => html`<button type="button" class="chip" data-chip="${name}" aria-pressed="${String(view.chips.has(name))}"${chipTitle(name) ? html` title="${chipTitle(name)}"` : ''}>${view.chips.has(name) ? icon('check') : ''}${t(CHIP_NAMES[name])}<b>${chipCounts[name]}</b></button>`)}`);

  const more = $('#offers-more'), active = [data.onlyRoleMatches, data.onlyEnglish, view.hideSeen, view.onlyCheck, !!view.role, !!view.site, !!view.minSalary].filter(Boolean).length;
  $('span', more).textContent = t('offers.filters.button');
  $('b', more).textContent = active ? format.number(active) : '';
  $('b', more).hidden = !active;
  more.title = t('offers.filters.button.title');

  const search = $('#offers-search');
  search.placeholder = t('offers.search.placeholder');
  search.setAttribute('aria-label', t('offers.search.label'));
  if (search.value !== view.query) search.value = view.query;
  const sort = $('#offers-sort');
  sort.setAttribute('aria-label', t('offers.sort.label'));
  render(sort, html`${sorts().map(name => html`<option value="${name}">${name === 'criterion' ? t('offers.sort.criterion', { name: meters.criterion.name }) : t(SORT_NAMES[name])}</option>`)}`);
  sort.value = view.sort;
}

function paintList(ctx, counts) {
  const list = $('#offers-list'), focus = focused();
  list.style.setProperty('--offer-cols', ['check', 'logo', 'offer', 'place', 'salary', meters.fit && 'fit', meters.reputation && 'reputation', meters.criterion && 'criterion', 'acts']
    .filter(Boolean).map(name => COLUMNS[name]).join(' '));
  list.classList.toggle('selecting', view.checked.size > 0);
  list.classList.toggle('scoring', feed.scoring.running);
  if (!feed.offers?.updated_at) {
    render(list, firstTime());
  } else {
    const rows = shown.map(offer => html`${row(offer, ctx)}${view.open === offer.id ? detail(offer) : ''}`);
    render(list, html`${header()}${rows.length ? rows : empty(ctx, counts)}${foot(counts)}`);
    const all = $('#offers-all');
    all.checked = shown.length > 0 && shown.every(offer => view.checked.has(offer.id));
    all.indeterminate = view.checked.size > 0 && !all.checked;
    all.disabled = !shown.length;
  }
  restoreFocus(focus);
}

function header() {
  const help = (title, text, label = title) => html`<span><span class="hlp" tabindex="0" data-tip="${title}" data-tip-text="${text}">${label}</span></span>`;
  return html`<div class="rowh"><label class="ck"><input type="checkbox" id="offers-all" aria-label="${t('offers.select_all')}"></label><span></span>
    <span>${t('offers.col.offer')}</span><span>${t('offers.col.place')}</span>${meters.salary ? help(t('offers.col.salary'), t('offers.col.salary.tip')) : html`<span>${t('offers.col.salary')}</span>`}
    ${meters.fit ? help(t('offers.col.fit'), t('offers.col.fit.tip')) : ''}${meters.reputation ? help(t('offers.col.company'), t('offers.col.company.tip')) : ''}
    ${meters.criterion ? help(t('offers.col.criterion.title', { name: meters.criterion.name }), meters.criterion.description, meters.criterion.name) : ''}<span></span></div>`;
}

function foot(counts) {
  const left = view.place === 'review' ? HIDDEN.filter(place => counts[place]) : [];
  return html`<div class="foot"><span><kbd>J</kbd><kbd>K</kbd> ${t('offers.foot.move')}</span><span><kbd>↵</kbd> ${t('offers.foot.why')}</span>
    <span><kbd>X</kbd> ${t('offers.foot.discard')}</span><span><kbd>Z</kbd> ${t('offers.foot.undo')}</span>
    ${left.map((place, index) => html`<button type="button" class="${index ? 'more next' : 'more'}" data-place="${place}" title="${hiddenTitle(place)}">${t(HIDDEN_FEET[place], { count: counts[place] })}</button>`)}
    <button type="button" data-pop="pop-shortcuts" aria-haspopup="dialog" aria-expanded="false">${t('offers.foot.all')}</button></div>`;
}

// Before the first sync
function firstTime() {
  if (feed.sync.running) return html`<div class="empty"><b>${t('offers.empty.searching')}</b>${t('offers.empty.searching.text')}</div>`;
  if (!data.roles.length) {
    return html`<div class="empty"><b>${t('offers.empty.first.title')}</b>${t('offers.empty.first.no_roles')}
      <div class="empty-acts"><button type="button" class="btn sm" data-notice="set-roles">${icon('plus')}${t('sync.action.roles')}</button>
        <button type="button" class="btn sm" data-notice="propose">${t('ai.searches.from_offers')}</button></div></div>`;
  }
  return html`<div class="empty"><b>${t('offers.empty.first.title')}</b>${t('offers.empty.first.text')}</div>`;
}

// A list with nothing in it: why
function empty(ctx, counts) {
  const box = (title, text) => html`<div class="empty"><b>${title}</b>${text}</div>`;
  if (view.place === 'discarded') return box(t('offers.empty.discarded.title'), t('offers.empty.discarded.text'));
  if (view.place === 'nofit') return box(t('offers.empty.nofit.title'), t('offers.empty.nofit.text'));
  if (view.place === 'below') return box(t('offers.empty.nofit.title'), t('offers.empty.below.text'));
  if (view.place === 'nosalary') return box(t('offers.empty.nofit.title'), t('offers.empty.nosalary.text'));
  if (view.chips.size || view.query.trim() || view.hideSeen || view.onlyCheck || view.role || view.site || view.minSalary) {
    return box(t('offers.empty.filtered.title'), t('offers.empty.filtered.text'));
  }
  if (feed.sync.running) return box(t('offers.empty.searching'), t('offers.empty.searching.text'));
  // the two filters that are kept may be what leaves the list empty
  const kept = postings.placeCounts(offers(), { ...ctx, onlyEnglish: false, onlyRoleMatches: false }).review;
  const hint = kept ? t('offers.empty.kept_filters', { count: kept }) : '';
  if (counts.discarded) return box(t('offers.empty.all_discarded.title'), [t('offers.empty.all_discarded.text'), hint].filter(Boolean).join(' '));
  return box(t('offers.empty.none.title'), hint || t('offers.empty.none.text'));
}

// ---------- one offer ----------

function row(offer, ctx) {
  const id = offer.id, seen = postings.isSeen(offer, ctx), age = postings.ageText(offer, ctx.now);
  const classes = ['row', view.selected === id && 'sel', view.open === id && 'open', seen && 'seen'].filter(Boolean).join(' ');
  const under = [offer.company, age || t('offers.age.unknown')].filter(Boolean).join(' · ');
  // one already seen is told by its look (.row.seen, dimmed); the words are left for the tooltip and for screen readers
  const title = offer.title || t('offers.row.untitled'), said = seen ? t('offers.row.seen') : '';
  return html`<div class="${classes}" data-id="${id}" tabindex="0" aria-expanded="${String(view.open === id)}">
    <label class="ck"><input type="checkbox"${view.checked.has(id) ? html` checked` : ''} aria-label="${t('offers.row.select', { title })}"></label>
    ${logo(offer.company, offer.logo_url)}
    <div class="t" title="${[title, offer.company, said].filter(Boolean).join(' · ')}"><b>${title}${postings.isFresh(offer, ctx) ? html`<span class="new">${t('offers.new')}</span>` : ''}</b><span>${under}${said ? html`<span class="sr-only"> · ${said}</span>` : ''}</span></div>
    ${placeCell(offer)}${salaryCell(offer, ctx)}${meters.fit ? fitCell(offer) : ''}${meters.reputation ? reputationCell(offer) : ''}${meters.criterion ? criterionCell(offer, meters.criterion) : ''}
    <div class="acts">${view.place === 'discarded' ? action('recover', offer)
      : html`${action('seen', offer, seen)}${action('open', offer)}${action('save', offer)}${action('applied', offer)}${action('discard', offer)}`}</div></div>`;
}

// A row of the card of Summary: shorter, with what can be done without going to Offers
function compactRow(offer, ctx) {
  const where = offer.work_mode === 'remote' ? workModeName('remote') : postings.placesText(offer, PLACES) || workModeName(offer.work_mode);
  const under = [offer.company, where, postings.ageText(offer, ctx.now)].filter(Boolean).join(' · ');
  const title = offer.title || t('offers.row.untitled');
  return html`<div class="row" data-id="${offer.id}" tabindex="0" data-go>${logo(offer.company, offer.logo_url)}
    <div class="t" title="${[title, offer.company].filter(Boolean).join(' · ')}"><b>${title}${postings.isFresh(offer, ctx) ? html`<span class="new">${t('offers.new')}</span>` : ''}</b><span>${under}</span></div>
    ${salaryCell(offer, ctx)}${meters.fit ? fitCell(offer) : ''}<div class="acts">${action('save', offer)}${action('applied', offer)}${action('discard', offer)}</div></div>`;
}

function action(name, offer, on = false) {
  const [symbol, key] = ACTIONS[name === 'seen' && on ? 'unseen' : name], label = t(key);
  if (name === 'open') {
    return offer.url ? html`<a href="${offer.url}" target="_blank" rel="noopener noreferrer" data-visit="${offer.id}" title="${label}" aria-label="${label}">${icon(symbol)}</a>` : '';
  }
  const look = name === 'discard' || name === 'recover' ? 'keep' : on ? 'on' : '';
  return html`<button type="button" data-action="${name}"${look ? html` class="${look}"` : ''} title="${label}" aria-label="${label}"${name === 'discard' ? html` aria-haspopup="menu" aria-expanded="false"` : ''}>${icon(symbol)}</button>`;
}

// Why an offer may not fit where the user can work, in the user's own names for their places
function reasonText(offer) {
  const reason = offer.location_reason;
  if (isObject(reason) && REASONS[reason.code]) {
    const params = isObject(reason.params) ? reason.params : {};
    return t(REASONS[reason.code], {
      home: params.home || t('offers.reason.home'), region: params.region || t('offers.reason.region'), cities_neg: params.cities_neg || t('offers.reason.cities'),
    });
  }
  if (offer.location_fit === 'no') return noFitText();
  return offer.posted_date || offer.posted_at ? t('offers.reason.check') : t('offers.reason.no_date');
}

// Is the only doubt about an offer that nobody knows when it was published? (the reader leaves it "to be checked" without a
// reason: the date is missing, not anything about the place)
function onlyTheDateIsMissing(offer) {
  const reason = offer.location_reason;
  return offer.location_fit === 'maybe' && !(isObject(reason) && REASONS[reason.code]) && !offer.posted_date && !offer.posted_at;
}

// Where and how: when the places do not fit, they are cut and the work mode stays in sight. A missing date is not said
// here: the line under the job title already says it
function placeCell(offer) {
  const where = postings.whereText(offer, PLACES), places = postings.placesText(offer, PLACES), mode = workModeName(offer.work_mode);
  const doubt = (offer.location_fit === 'maybe' || offer.location_fit === 'no') && !onlyTheDateIsMissing(offer) ? reasonText(offer) : '';
  const parts = !places || !mode ? html`<span class="pl">${where || '—'}</span>`
    : offer.work_mode === 'remote' ? html`<span class="md">${mode} · </span><span class="pl">${places}</span>`
      : html`<span class="pl">${places}</span><span class="md"> · ${mode}</span>`;
  return html`<span class="place" title="${[where, doubt].filter(Boolean).join(' · ')}"><span class="where">${parts}</span>${doubt ? html`<small class="${offer.location_fit}">${doubt}</small>` : ''}</span>`;
}

// What it pays: what the offer says or, if it says nothing, what the AI estimates, always written as an estimate and
// with what it rests on
function salaryCell(offer, ctx) {
  const pay = postings.payOf(offer, meters.salary), written = postings.payText(offer, meters.salary), found = offer.salary_lookup;
  if (written && pay.estimated) {
    return html`<span class="num nw est" data-tip="${t('offers.salary.estimated')}" data-tip-text="${[found.why, outdatedText(found)].filter(Boolean).join(' · ')}">${written}</span>`;
  }
  if (written) return html`<span class="num nw" title="${written}">${written}</span>`;
  // nothing is known: why, if the AI has looked for it or is going to
  const [title, why] = !meters.salary ? []
    : isObject(found) ? [t('offers.no_salary'), found.why || t('offers.salary.unknown')]
      : feed.meters?.meters?.salary?.enabled === true && postings.paysLookedUp(offer, ctx) ? [t('offers.salary.pending'), pendingText('salary')] : [];
  return html`<span><span class="tag"${title ? html` data-tip="${title}" data-tip-text="${why}"` : ''}>${t('offers.no_salary')}</span></span>`;
}

// Why a meter says nothing of an offer yet, in words. `meter`: "fit" (the criteria too), "reputation" or "salary";
// `on`: whether it is switched on
function pendingText(meter, on = feed.meters?.meters?.[meter]?.enabled !== false) {
  const lacks = feed.meters?.missing?.[meter];
  if (feed.meters && feed.meters.enabled !== true) return t('offers.pending.off');
  if (!on) return t('offers.pending.this_off');
  if (lacks) return sentence(errorText(lacks));
  if (feed.scoring.running) return t('offers.pending.running');
  if (feed.policy.needsConfirmation) return t('offers.pending.confirm');
  return feed.policy.automatic ? t('offers.pending.waiting') : t('offers.pending.off');
}

// "Assessed in another language, with an older profile": the reasons of a result, in a few words; "" if it has none
function outdatedText(result) {
  const reasons = (Array.isArray(result?.outdated) ? result.outdated : []).filter(reason => OUTDATED_NAMES[reason]);
  return reasons.length ? t('offers.outdated', { reasons: format.list(reasons.map(reason => t(OUTDATED_NAMES[reason]))) }) : '';
}

// The same under a part of the detail, with the way to assess it again
function outdatedLine(result) {
  const said = outdatedText(result);
  return said ? html`<p class="old-line">${icon('clock')}<span>${said} · <button type="button" class="go-link" data-again aria-haspopup="menu" aria-expanded="false">${t('offers.again')}</button></span></p>` : '';
}

function fitCell(offer) {
  const fit = offer.fit;
  if (!isObject(fit) || !Number.isFinite(fit.score)) {
    if (offer.location_fit === 'no') return html`<span></span>`;
    return html`<span class="fit pending" data-tip="${t('offers.fit.pending')}" data-tip-text="${pendingText('fit')}">${ring(25, 32, 4)}</span>`;
  }
  const band = fit.tentative ? 'tentative' : postings.fitBand(fit.score), old = outdatedText(fit) !== '';
  const said = [fit.tentative ? t('offers.fit.tentative.text') : fit.summary, outdatedText(fit)].filter(Boolean).join(' · ');
  return html`<div class="fit${band === 'high' ? '' : ' ' + band}${old ? ' old' : ''}" data-tip="${t(FIT_VERDICTS[postings.fitVerdict(fit)])}" data-tip-text="${said}">${ring(fit.score, 32, 4)}<b>${format.percent(fit.score, 100)}</b></div>`;
}

function reputationCell(offer) {
  const reputation = offer.reputation;
  if (reputation === undefined) {
    return offer.location_fit === 'no' ? html`<span></span>` : html`<span class="faint" data-tip="${t('offers.reputation.pending')}" data-tip-text="${pendingText('reputation')}">—</span>`;
  }
  if (!isObject(reputation) || !Number.isFinite(reputation.score)) {
    return html`<span class="faint" data-tip="${t('offers.reputation.none.title')}" data-tip-text="${t('offers.reputation.none', { company: offer.company })}">—</span>`;
  }
  return html`<span class="num rep" data-tip="${t(REPUTATION_VERDICTS[postings.reputationVerdict(reputation.score)])}" data-tip-text="${t('offers.reputation.ai_tip', { summary: reputation.summary })}">${outOfTen(reputation.score)}</span>`;
}

const levelBars = level => raw('<svg class="lvl" width="16" height="12" viewBox="0 0 16 12" aria-hidden="true">'
  + [0, 1, 2].map(bar => `<rect x="${bar * 6}" y="${8 - bar * 4}" width="4" height="${4 + bar * 4}" rx="1"${bar <= level ? ' class="on"' : ''}/>`).join('') + '</svg>');

function criterionCell(offer, criterion) {
  const found = criterionResult(offer, criterion);
  if (!found) {
    return offer.location_fit === 'no' ? html`<span></span>`
      : html`<span class="faint" data-tip="${criterion.name}" data-tip-text="${pendingText('fit', criterion.enabled)}">—</span>`;
  }
  const said = [found.explanation, outdatedText(found)].filter(Boolean).join(' · ');
  return html`<span class="crit" data-tip="${t('offers.criterion.tip', { name: criterion.name, score: format.number(found.score) })}" data-tip-text="${said}">${levelBars(found.level)}<span class="nw">${t(LEVEL_NAMES[found.level])}</span></span>`;
}

const items = list => (Array.isArray(list) ? list : []).filter(item => typeof item === 'string' && item.trim());

// A list of short points under a small heading
function points(list, heading) {
  return items(list).length ? html`<h4>${t(heading)}</h4><ul>${items(list).map(item => html`<li>${item}</li>`)}</ul>` : '';
}

// The same in one line, where there is less room: "Pros: one · another"
function pointsLine(list, key) {
  return items(list).length ? html`<p class="line">${t(key, { list: items(list).join(' · ') })}</p>` : '';
}

// ---------- the detail: why it fits, the company, the criterion, where it is published ----------

function detail(offer) {
  const columns = [meters.fit ? fitDetail(offer) : '', html`${meters.reputation ? companyDetail(offer) : ''}${criteriaDetail(offer)}`, whereDetail(offer)]
    .filter(part => String(part).trim());
  return html`<div class="detail${columns.length < 3 ? ' n' + columns.length : ''}" data-detail="${offer.id}">${columns.map(part => html`<div>${part}</div>`)}</div>`;
}

function fitDetail(offer) {
  const fit = offer.fit;
  if (!isObject(fit) || !Number.isFinite(fit.score)) {
    return html`<h3>${t('offers.detail.fit')}</h3><p class="muted">${offer.location_fit === 'no' ? t('offers.detail.fit.no_fit') : pendingText('fit')}</p>`;
  }
  const sections = FIT_SECTIONS.filter(([name]) => Number.isFinite(fit.sections?.[name])).map(([name, label, phrases]) => {
    const value = Math.max(0, Math.min(100, fit.sections[name]));
    return html`<div class="asp"><span>${t(label)}</span><span class="m"><i style="width:${Math.max(4, value)}%"></i></span><span>${t(phrases[postings.sectionVerdict(value)])}</span></div>`;
  });
  return html`<h3>${t('offers.detail.fit.title', { percent: format.percent(fit.score, 100) })}</h3>${sections}
    ${fit.missing ? html`<p class="warn">${t('offers.detail.missing', { missing: fit.missing })}</p>` : ''}
    ${fit.summary ? html`<p class="gist">${fit.summary}</p>` : ''}
    ${points(fit.pros, 'offers.detail.pros')}${points(fit.cons, 'offers.detail.cons')}
    ${fit.tentative ? html`<small>${t('offers.fit.tentative.text')}</small>` : ''}${outdatedLine(fit)}`;
}

function companyDetail(offer) {
  const reputation = offer.reputation, heading = html`<h3>${t('offers.detail.company')}</h3>`;
  if (reputation === undefined) return offer.location_fit === 'no' ? '' : html`${heading}<p class="muted">${pendingText('reputation')}</p>`;
  if (!isObject(reputation) || !Number.isFinite(reputation.score)) return html`${heading}<p>${t('offers.reputation.none', { company: offer.company })}</p>`;
  const sections = REPUTATION_SECTIONS.filter(([name]) => Number.isFinite(reputation.sections?.[name])).map(([name, label]) => {
    const value = Math.max(0, Math.min(100, reputation.sections[name]));
    return html`<div class="asp short"><span>${t(label)}</span><span class="m"><i style="width:${Math.max(4, value)}%"></i></span><b>${outOfTen(value)}</b></div>`;
  });
  // where it read all that: the pages themselves when they are known, or their names
  const links = pagesOf(reputation);
  const sources = links.length ? [] : (Array.isArray(reputation.sources) ? reputation.sources : []).filter(source => typeof source === 'string' && source.trim());
  const day = dayOf(reputation.assessed_at);
  const note = [reputation.identified_as ? t('offers.detail.company.identified', { name: reputation.identified_as.replace(/\.$/, '') }) : '',
    links.length ? t('offers.detail.company.ai_links', { count: links.length }) : t('offers.detail.company.ai', { count: sources.length, sources: format.list(sources) }),
    day ? t('offers.detail.company.date', { date: format.shortDate(day, today()) }) : ''].filter(Boolean).join(' · ');
  return html`${heading}<p>${tHtml('offers.detail.company.score', { score: outOfTen(reputation.score) })} ${reputation.summary}</p>${sections}
    ${pointsLine(reputation.pros, 'offers.detail.pros_line')}${pointsLine(reputation.cons, 'offers.detail.cons_line')}<small>${note}</small>
    ${pageLinks(links)}${outdatedLine(reputation)}`;
}

// The pages the AI read for a result, and the links to them
const hostOf = url => { try { return new URL(url).host.replace(/^www\./, ''); } catch { return url; } };
const pagesOf = found => (Array.isArray(found.source_links) ? found.source_links : []).filter(page => isObject(page) && /^https?:\/\//i.test(page.url || ''));
const pageLinks = pages => pages.length ? html`<div class="sources-links">${pages.map(page => html`<a href="${page.url}" target="_blank" rel="noopener noreferrer">${page.title || hostOf(page.url)}${icon('ext')}</a>`)}</div>` : '';

// What it pays when it is not next to its title: the figure, what it rests on and where it comes from
function salaryDetail(offer) {
  const found = offer.salary_lookup;
  if (!meters.salary || !isObject(found)) return '';
  const pay = postings.payOf(offer), written = postings.payText(offer), day = dayOf(found.assessed_at);
  // no figure was found: what the site published, if it said something ("Competitive"), is not the AI's
  if (!SALARY_BASES[found.basis]) {
    return html`<h3>${t('offers.detail.salary')}</h3>${written ? html`<p>${written}</p>` : ''}<p class="muted">${found.why || t('offers.salary.unknown')}</p>${outdatedLine(found)}`;
  }
  const note = [t(SALARY_BASES[found.basis]), pay.estimated && found.tentative ? t('offers.detail.salary.tentative') : '',
    pay.estimated && day ? t('offers.detail.salary.date', { date: format.shortDate(day, today()) }) : ''].filter(Boolean).join(' · ');
  const published = postings.replacedText(offer);
  return html`${published ? html`<h3>${t('offers.detail.salary')}</h3><p>${published}</p>` : ''}
    <h3${published ? html` class="next"` : ''}>${t(pay.estimated ? 'offers.detail.salary.estimated' : 'offers.detail.salary')}</h3><p><b class="num">${written}</b>${found.why ? html` · ${found.why}` : ''}</p>
    <small>${note}</small>${pageLinks(pagesOf(found))}${outdatedLine(found)}`;
}

// Every personal criterion shown, with what it said and why
function criteriaDetail(offer) {
  return meters.criteria.map((criterion, index) => {
    const found = criterionResult(offer, criterion);
    const heading = (meters.reputation || index) ? 'next' : '';
    if (!found) {
      if (offer.location_fit === 'no') return '';
      return html`<h3 class="${heading}">${criterion.name}</h3><p class="muted">${pendingText('fit', criterion.enabled)}</p>`;
    }
    return html`<h3 class="${heading}">${t('offers.detail.criterion', { name: criterion.name, level: t(LEVEL_NAMES[found.level]), score: format.number(found.score) })}</h3>
      ${found.explanation ? html`<p>${found.explanation}</p>` : ''}${outdatedLine(found)}`;
  });
}

function whereDetail(offer) {
  // every site it is published on; the same site twice (two postings of the same job there) is told apart by number
  const seen = new Map(), copies = [{ site: offer.site, url: offer.url }, ...offer.also_at].map(copy => {
    const name = postings.siteName(copy.site), times = (seen.get(name) || 0) + 1;
    seen.set(name, times);
    return { ...copy, name: times > 1 ? t('offers.detail.where.again', { site: name, count: times }) : name };
  });
  const doubt = offer.location_fit === 'maybe' || offer.location_fit === 'no' ? html`<p class="doubt ${offer.location_fit}">${reasonText(offer)}</p>` : '';
  const buttons = view.place === 'discarded' && postings.placeOf(offer, context()) === 'discarded'
    ? html`<button type="button" class="btn sm" data-action="recover">${icon('undo')}${t('offers.detail.recover')}</button>`
    : html`${offer.url ? html`<a class="btn sm primary" href="${offer.url}" target="_blank" rel="noopener noreferrer" data-visit="${offer.id}">${icon('ext')}${t('offers.detail.open')}</a>` : ''}
      <button type="button" class="btn sm" data-action="save">${icon('save')}${t('offers.detail.save')}</button>
      <button type="button" class="btn sm" data-action="applied">${icon('send')}${t('offers.detail.applied')}</button>`;
  // the places as the posting gives them, whole
  const more = Number.isInteger(offer.locations_more) ? offer.locations_more : 0, named = offer.locations.join(' / ');
  const places = named ? (more ? t('offers.place.more', { places: named, count: more }) : named) : '';
  const pay = salaryDetail(offer);
  return html`${pay}<h3${pay ? html` class="next"` : ''}>${t('offers.detail.where')}</h3><div class="where">${copies.map(copy => copy.url
    ? html`<a href="${copy.url}" target="_blank" rel="noopener noreferrer" data-visit="${offer.id}">${copy.name}${icon('ext')}</a>`
    : html`<span>${copy.name}</span>`)}</div>
    ${places ? html`<p class="places">${t('offers.detail.places', { places })}</p>` : ''}${doubt}<div class="go">${buttons}</div>`;
}

// ---------- the notice about the last thing that happened (feed.notice) ----------

const sentence = text => t('notice.sentence', { text });

// What a notice says: its tone, its lines and the buttons that deal with it ([what it does, its text])
function noticeContent(notice) {
  if (notice.kind === 'synced') {
    const { summary: found, warnings } = notice, lines = [], actions = [];
    lines.push(join([tHtml('sync.done', { count: found.total }), found.fresh ? tHtml('sync.done.fresh', { count: found.fresh }) : ''], ' · '));
    const out = Object.entries(LEFT_OUT).filter(([why]) => found.out[why]).map(([why, key]) => t(key, { count: found.out[why] }));
    if (out.length) lines.push(t('sync.out', { list: format.list(out) }));
    for (const warning of warnings) {
      if (warning.kind === 'google_failed') lines.push(t('sync.warn.google_failed', { reason: errorText(warning.error) }));
      if (warning.kind === 'incomplete') lines.push(t('sync.warn.google_incomplete'));
      if (warning.kind === 'boards_failed') lines.push(t('sync.warn.boards_failed', { reason: errorText(warning.error) }));
      if (warning.kind === 'boards') lines.push(t('sync.warn.boards', { count: warning.count }));
      if (warning.kind === 'mail_failed') lines.push(t('sync.warn.mail_failed', { reason: errorText(warning.error) }));
      if (warning.kind === 'mail_none') lines.push(t('sync.warn.mail_none'));
      if (warning.kind === 'mail_empty') lines.push(t('sync.warn.mail_empty', { sites: format.list(warning.sites.map(postings.siteName)) }));
      if (warning.kind === 'linkedin_failed') lines.push(t('sync.warn.linkedin_failed', { reason: errorText(warning.error) }));
      if (warning.kind === 'linkedin_incomplete') lines.push(t('sync.warn.linkedin_incomplete'));
      if (warning.kind === 'skipped' && warning.missing === 'apify_token') {
        lines.push(t('sync.warn.skipped_apify', { sources: format.list(warning.sources.map(name => SOURCE_NAMES[name] ? t(SOURCE_NAMES[name]) : name)) }));
        actions.push(['set-apify', t('sync.action.apify')]);
      }
      if (warning.kind === 'skipped' && warning.missing === 'mail_account') {
        lines.push(t('sync.warn.skipped_mail'));
        actions.push(['set-mail', t('sync.action.mail')]);
      }
      if (warning.kind === 'token') actions.push(['set-apify', t('sync.action.apify_check')]);
    }
    return { tone: warnings.length ? 'warn' : 'ok', lines, actions };
  }
  if (notice.kind === 'sync_failed') {
    const code = notice.error?.code, actions = [];
    if (notice.needsToken || code === 'apify_token_missing') actions.push(['set-apify', t('sync.action.apify')]);
    if (code === 'mail_account_missing') actions.push(['set-mail', t('sync.action.mail')]);
    if (code === 'no_sources') actions.push(['sources', t('sync.action.sources')]);
    return { tone: 'error', lines: [sentence(errorText(notice.error) || t('sync.interrupted'))], actions };
  }
  if (notice.kind === 'no_roles') return { tone: 'warn', lines: [t('sync.no_roles')], actions: [['set-roles', t('sync.action.roles')]] };
  if (notice.kind === 'no_server') return { tone: 'error', lines: [notice.during === 'scoring' ? t('scoring.no_server') : tHtml('sync.no_server')], actions: [] };
  if (notice.kind === 'old_server') return { tone: 'error', lines: [tHtml('sync.old_server')], actions: [] };
  if (notice.kind === 'interrupted') return { tone: 'error', lines: [t('sync.interrupted')], actions: [] };
  if (notice.kind === 'scoring_failed') {
    const error = notice.error, tooOld = error?.code === 'ai_engine_too_old';
    // the advice is for Claude Code, whose own errors name no engine; any other engine is put right in its settings.
    // What a limit left out is scored unasked only with an engine that is not paid per use
    const claude = !error?.params?.engine || error.params.engine === 'claude_code';
    const line = tooOld ? sentence(errorText(error))
      : claude && notice.reason === 'login' ? tHtml('scoring.advice.login', { command: COMMANDS.claude_code.login })
        : claude && notice.reason === 'missing' ? tHtml('scoring.advice.missing', { command: COMMANDS.claude_code.install })
          : notice.reason === 'limit' && feed.policy.automatic ? [sentence(errorText(error) || t('errors.ai_limit.plain')), t('scoring.advice.limit')].join(' ')
            : sentence(errorText(error) || t('errors.unexpected.plain'));
    const actions = [['retry', t('scoring.retry')]];
    if (!claude && (notice.reason === 'login' || notice.reason === 'missing' || notice.reason === 'connection')) actions.push(['set-engine', t('ai.action.engine')]);
    return { tone: 'error', lines: [line], actions };
  }
  if (notice.kind === 'assessed') {
    const batch = notice.batch, lines = [], engine = engineName(batch.engine);
    const what = counted(batch);
    // a batch that reached what it may spend did not assess all it had planned: its notice says so instead
    if (batch.stopped) lines.push(t('ai.assessed.stopped'));
    else if (!batch.notice && !allFailed(batch, notice.failures)) lines.push(what ? t('ai.assessed.done', { what, engine }) : t('ai.assessed.nothing'));
    if (batch.billing === 'pay_per_use' && Number.isFinite(batch.cost)) lines.push(t('ai.assessed.cost', { cost: format.money(batch.cost, 'USD') }));
    if (batch.notice) lines.push(sentence(errorText(batch.notice)));
    if (notice.failures) lines.push(t('ai.assessed.failures', { count: notice.failures }));
    const left = counted(batch.left_out);
    if (left) lines.push(t('ai.assessed.left_out', { what: left }));
    return { tone: batch.notice || batch.stopped || notice.failures || left ? 'warn' : 'ok', lines, actions: [] };
  }
  if (notice.kind === 'nothing_to_assess') return { tone: 'ok', lines: [t('ai.assessed.nothing')], actions: [] };
  if (notice.kind === 'auto_synced') return autoSyncedContent(notice);
  // a request the server refused
  const said = errorText(notice.error) || (notice.status ? t('errors.server_status', { status: notice.status }) : t('errors.unexpected.plain'));
  const first = FIRST[notice.error?.code];
  return { tone: 'error', lines: [sentence(said)],
    actions: first ? [[first[0], t(first[1])]] : notice.during === 'scoring' ? [['retry', t('scoring.retry')]] : [] };
}

// "Automatic sync at 08:00: 12 new, 3 with a good fit", with "Show them"; what it left out, or why it failed
function autoSyncedContent({ run, shown }) {
  const when = runWhen(run.at);
  if (run.error) {
    return { tone: 'error', lines: [t('auto.notice.failed', { when, reason: errorText(run.error) || t('errors.unexpected.plain') })], actions: [['set-schedule', t('auto.action.settings')]] };
  }
  const found = !run.new ? t('auto.notice.none') : run.good ? t('auto.notice.good', { count: run.new, good: run.good }) : t('auto.notice.new', { count: run.new });
  const lines = [t('auto.notice.done', { when, found })];
  if (run.skipped_paid === 'cap') lines.push(t('auto.skipped.cap'));
  if (run.skipped_paid === 'unknown_credit') lines.push(t('auto.skipped.unknown_credit'));
  const actions = shown ? [['show-auto', t('auto.action.show')]] : [];
  return { tone: run.skipped_paid && run.skipped_paid !== 'free_only' ? 'warn' : 'ok', lines, actions };
}

function paintNotice() {
  const slot = $('#offers-notice'), notice = feed.notice;
  if (!notice) return render(slot, html``);
  const { tone, lines, actions } = noticeContent(notice);
  render(slot, html`<div class="notice ${tone}" role="${tone === 'error' ? 'alert' : 'status'}">${icon(tone === 'ok' ? 'check' : 'alert')}
    <div class="txt">${lines.map(line => html`<p>${line}</p>`)}</div>
    ${actions.length ? html`<div class="acts-line">${actions.map(([what, label]) => html`<button type="button" class="btn sm" data-notice="${what}">${label}</button>`)}</div>` : ''}
    <button type="button" class="x" data-notice="dismiss" title="${t('notice.dismiss')}" aria-label="${t('notice.dismiss')}">${icon('x')}</button></div>`);
}

// The same notice, as plain text, for when it happens while another screen is in sight
function noticeToast(notice) {
  if (notice.kind === 'synced') return notice.summary.fresh ? t('sync.toast.fresh', { count: notice.summary.fresh }) : t('sync.toast.done', { count: notice.summary.total });
  if (notice.kind === 'scoring_failed' || notice.kind === 'nothing_to_assess') return '';
  if (notice.kind === 'auto_synced' && !notice.run.error && !notice.run.new) return '';     // nothing new: no need to interrupt
  const { lines } = noticeContent(notice);
  return String(lines[0] ?? '').replace(/<[^>]+>/g, '');
}

function noticeClick(event) {
  const button = event.target.closest('[data-notice]');
  if (!button) return;
  const what = button.dataset.notice;
  if (what === 'dismiss') return dismissNotice();
  if (what === 'retry') { dismissNotice(); return tryAgain(); }
  if (what === 'propose') { openSettings('set-roles'); return searches.start(); }
  if (what === 'show-auto') return showAutoOffers();
  openSettings(what);
}

// ---------- the AI at work: what a batch would cost, how far it has got ----------

// The batch the card follows, with its progress and its button to stop it
const batchShown = () => feed.scoring.running && !!feed.scoring.batch;

// How many results a batch is made of
const sizeOf = what => Object.keys(COUNT_NAMES).reduce((sum, kind) => sum + (what?.[kind] || 0), 0);

// What a batch or an estimate is made of, in words: "3 offers, 2 companies and 1 salary"
function counted(what) {
  return format.list(Object.entries(COUNT_NAMES).filter(([kind]) => what?.[kind] > 0).map(([kind, key]) => t(key, { count: what[kind] })));
}

function paintAi() {
  if (mustWait(paintAi)) return;
  const slot = $('#offers-ai');
  if (batchShown()) {
    const { batch, phase, done, total, stopping } = feed.scoring, engine = engineName(batch.engine);
    const progress = !total ? t('ai.batch.start', { engine })
      : steadily(BATCH_PHASES[phase] || BATCH_PHASES.offers, { engine, done, count: total });
    const spent = batch.billing === 'pay_per_use' && Number.isFinite(batch.cost) && Number.isFinite(batch.cap)
      ? t('ai.batch.spent', { cost: format.money(batch.cost, 'USD'), cap: format.money(batch.cap, 'USD') }) : '';
    return render(slot, html`<div class="notice ai working-line" role="status">${icon('sync', 'spin')}<div class="txt"><p>${join([progress, spent], ' · ')}</p></div>
      <div class="acts-line"><button type="button" class="btn sm" data-ai="stop"${stopping ? html` disabled` : ''}>${stopping ? t('ai.batch.stopping') : t('ai.batch.stop')}</button></div></div>`);
  }
  if (feed.estimate && !feed.scoring.running) {
    const { estimate, changed } = feed.estimate, engine = engineName(estimate.engine);
    const tokens = format.number((estimate.input_tokens || 0) + (estimate.output_tokens || 0), { notation: 'compact', maximumFractionDigits: 1 });
    const cost = Number.isFinite(estimate.cost) ? format.money(estimate.cost, estimate.currency || 'USD') : '';
    const lines = [];
    if (changed) lines.push(t('ai.estimate.changed'));
    lines.push(t(estimate.scope && estimate.scope !== 'pending' ? 'ai.estimate.again' : 'ai.estimate.what', { what: counted(estimate), engine }));
    lines.push(cost ? t('ai.estimate.cost', { tokens, cost }) : t('ai.estimate.tokens', { tokens }));
    // without the price of the model there is no cap in dollars, only on how many items a batch takes
    const count = estimate.max_items_per_batch;
    lines.push(Number.isFinite(estimate.max_cost_per_batch)
      ? t('ai.estimate.cap', { cap: format.money(estimate.max_cost_per_batch, estimate.currency || 'USD'), count }) : t('ai.estimate.cap_items', { count }));
    const left = counted(estimate.left_out);
    if (left) lines.push(t('ai.estimate.left_out', { what: left }));
    for (const said of (Array.isArray(estimate.notices) ? estimate.notices : []).map(errorText).filter(Boolean)) lines.push(sentence(said));
    if (estimate.prices_date && cost) lines.push(t('ai.estimate.approx', { date: format.shortDate(estimate.prices_date, today()) }));
    return render(slot, html`<div class="notice ai ask" role="status">${icon('alert')}<div class="txt">${lines.map(line => html`<p>${line}</p>`)}</div>
      <div class="acts-line"><button type="button" class="btn sm primary" data-ai="confirm">${cost ? t('ai.estimate.confirm_cost', { cost }) : t('ai.estimate.confirm')}</button>
        <button type="button" class="btn sm" data-ai="later">${t('ai.estimate.later')}</button></div></div>`);
  }
  render(slot, html``);
}

function aiClick(event) {
  const button = event.target.closest('[data-ai]');
  if (!button) return;
  const what = button.dataset.ai;
  if (what === 'stop') return stopAssessment();
  if (what === 'later') return dropEstimate();
  if (what === 'confirm' && feed.estimate) return confirmEstimate(feed.estimate.estimate);
}

// "Assess again": what was assessed in another language, with an older profile… or everything, and how much each is
function againMenu(anchor) {
  const { again } = feed.policy;
  menu(anchor, {
    label: t('offers.again.label'), heading: t('offers.again.heading'), width: 300, align: 'left',
    items: html`${Object.keys(AGAIN_NAMES).map(scope => html`<button type="button" class="mi" role="menuitem" data-value="${scope}">${icon('sync')}<span><b>${t(AGAIN_NAMES[scope])}</b>${again ? html`<span>${counted(again[scope]) || t('offers.again.nothing')}</span>` : ''}</span></button>`)}`,
    onPick: scope => feed.scoring.running ? toast(errorText({ code: 'ai_already_running' })) : assessAgain(scope),
  });
}

// ---------- the sync ----------

export function sync() {
  if (feed.sync.running) return;
  if (!data.roles.length) {       // nothing to look for: the place to say it
    toast(t('sync.no_roles'));
    return openSettings('set-roles');
  }
  startSync(data.roles);
}

// The text of `key` as markup where "done" keeps the room of the widest it will get to, "count" (class steady), so
// what is around it stays still
function steadily(key, params) {
  return tHtml(key, params, { done: html`<span class="steady" data-widest="${format.number(params.count)}">${format.number(params.done)}</span>` });
}

// What a sync is doing and, after it, how each part of that is going: only the tooltips say it
function progressParts(progress) {
  if (!isObject(progress)) return [t('sync.progress.connecting')];
  if (progress.phase === 'reading') return [t('sync.progress.reading'), t('sync.progress.offers', { done: progress.done, count: progress.total })];
  return [
    t('sync.progress.sources'),
    progress.total ? t('sync.progress.boards', { done: progress.done, count: progress.total }) : '',
    progress.google_pages ? t('sync.progress.google', { count: progress.google_pages }) : '',
    progress.linkedin_total ? t('sync.progress.linkedin', { done: progress.linkedin_done, count: progress.linkedin_total }) : '',
  ].filter(Boolean);
}

// How far the sync has got, from 0 to 99, as the server says it (0 until it says something)
const syncPercent = progress => Number.isFinite(progress?.percent) ? Math.max(0, Math.min(99, Math.round(progress.percent))) : 0;

function paintSyncButtons() {
  const { running, progress } = feed.sync;
  const label = t(running ? 'sync.button.searching' : 'sync.button'), title = running ? progressParts(progress).join(' · ') : t('sync.title');
  for (const button of $$('.js-sync')) {
    const slot = $('.js-sync-ring', button);         // the button that is only an icon: a ring takes its place
    const said = running && slot ? `${format.percent(syncPercent(progress), 100)} · ` : '';
    button.classList.toggle('going', running);
    button.setAttribute('aria-busy', String(running));
    button.title = said + title;
    const text = $('.js-sync-label', button);
    if (text) text.textContent = said + label;
    if (slot) paintSyncRing(slot, running ? syncPercent(progress) : null);
  }
}

// The line under the title during a sync: only that it is looking, and the ring of Summary. What it is looking at is in
// the tooltip of the ring, which goes on changing in sight: the ring is drawn once, and then changed where it is
function paintSyncing(sub) {
  if (!$('.js-sync-ring', sub)) {
    render(sub, html`<span class="syncing"><span></span><span class="js-sync-ring sync-ring" role="progressbar" aria-valuemin="0" aria-valuemax="100" tabindex="0"></span></span>`);
  }
  const { progress, startedAt } = feed.sync, percent = syncPercent(progress), [doing, ...parts] = progressParts(progress);
  const seconds = Math.max(0, Math.round((Date.now() - startedAt) / 1000)), slot = $('.js-sync-ring', sub);
  $('.syncing > span', sub).textContent = t('sync.progress.searching');
  slot.dataset.tip = doing;
  slot.dataset.tipText = [...parts, t('sync.progress.elapsed', { seconds })].join('\n');
  slot.setAttribute('aria-label', doing);
  slot.setAttribute('aria-valuenow', String(percent));
  slot.setAttribute('aria-valuetext', [format.percent(percent, 100), ...parts].join(' · '));
  paintSyncRing(slot, percent);
  refreshTip();
}

// The ring with its figure inside; null: no sync, no ring. Drawn only when the figure changes
function paintSyncRing(slot, percent) {
  const now = percent === null ? '' : String(percent);
  if ((slot.dataset.percent ?? '') === now) return;
  slot.dataset.percent = now;
  render(slot, percent === null ? html`` : html`${ring(percent, 36, 3)}<b>${now}<small>%</small></b>`);
}

let clock = null, wasSyncing = false, toldNotice = null, toldEstimate = null;

// Something of feed.js has changed. A whole change draws the page again (main.js sees to that); here, the buttons,
// the line under the title, and what the user must hear about at once
function fed() {
  paintSyncButtons();
  if (visible()) { paintSub(); paintAi(); }
  if (feed.sync.running !== wasSyncing) {
    wasSyncing = feed.sync.running;
    clearInterval(clock);
    if (wasSyncing) clock = setInterval(() => { if (visible()) paintSub(); }, 1000);
  }
  // a batch that waits for the user to confirm what it would cost: said at once if the list is not in sight
  if (feed.estimate && feed.estimate !== toldEstimate) {
    toldEstimate = feed.estimate;
    const { estimate } = feed.estimate;
    if (!visible()) toast(t('ai.estimate.toast', { what: counted(estimate) }));
  }
  const notice = feed.notice;
  if (!notice || notice === toldNotice) return;
  toldNotice = notice;
  // Without a valid Apify token nothing of what it searches can run: the place to give it
  if (notice.kind === 'sync_failed' && notice.needsToken && !dialogOpen() && $('#view-welcome').hidden) {
    openSettings('set-apify');
    showApifyError(errorText(notice.error));
  } else if (notice.kind === 'no_roles' && !dialogOpen() && $('#view-welcome').hidden) openSettings('set-roles');
  if (!visible()) {
    const said = noticeToast(notice);
    // the offers of an automatic sync can be shown from the notice itself
    const show = notice.kind === 'auto_synced' && notice.shown ? { label: t('auto.action.show'), run: showAutoOffers } : null;
    if (said) toast(said, { action: show });
  }
}

// ---------- what is done with the offers ----------

function select(id) {
  view.selected = id;
  for (const row of $$('#offers-list .row[data-id]')) row.classList.toggle('sel', row.dataset.id === id);
}

// An offer has been opened: noted down once the browser has followed the link (drawing the list again at once
// would take the link away from under its own click)
function visit(offer) {
  if (offer && !postings.isSeen(offer, context())) setTimeout(() => setSeen([offer.id], true));
}

function opening(event) {
  const link = event.target.closest('a[data-visit]');
  if (link) visit(find(link.dataset.visit));
}

function openOffer(offer) {
  if (!offer.url) return toast(t('offers.toast.no_link'));
  const tab = window.open(offer.url, '_blank');
  if (tab) tab.opener = null; else return toast(t('offers.toast.blocked'));
  visit(offer);
}

// Once some offers leave the list, the selection goes to the next one, as in a mailbox
function moveOn(gone) {
  const ids = new Set(gone.map(offer => offer.id));
  const at = shown.findIndex(offer => ids.has(offer.id)), left = shown.filter(offer => !ids.has(offer.id));
  if (ids.has(view.selected)) view.selected = left[Math.min(Math.max(at, 0), left.length - 1)]?.id ?? null;
  if (ids.has(view.open)) view.open = null;
  for (const id of ids) view.checked.delete(id);
}

const together = undos => () => undos.reverse().map(undo => undo()).every(Boolean);

// The fields of an application made from an offer
function applicationFields(offer) {
  return {
    link: offer.url, company: offer.company, role: offer.title, location: postings.placesText(offer, PLACES), workMode: offer.work_mode,
    source: postings.siteName(offer.site), salary: salaryToKeep(offer), logo: offer.logo_url,
  };
}

// The salary an application keeps: an estimate says so in words, for whoever reads it there
function salaryToKeep(offer) {
  const written = postings.payText(offer, meters.salary);
  return postings.payOf(offer, meters.salary)?.estimated ? t('offers.salary.saved', { salary: written }) : written;
}

function toApplications(list, status) {
  const undos = list.map(offer => addApplication(applicationFields(offer), status).undo);
  moveOn(list);
  const [first] = list;
  const said = list.length > 1 ? t('offers.toast.saved_many', { count: list.length })
    : status === 'applied' ? t('offers.toast.applied', { company: first.company || first.title, sent: stats.figures(data.applications, today()).thisWeek, goal: data.settings.weeklyGoal })
      : t('offers.toast.saved', { title: first.title, company: first.company });
  undoable(said, together(undos));
}

// Mark an offer as seen without opening it, or as not seen if it was. Its row says it by itself; only when the filters
// of the moment take it out of the list (the new ones, or hiding the seen ones) is it told, with the way back
function toggleSeen(offer) {
  const seen = !postings.isSeen(offer, context());
  const undo = setSeen(seen ? [offer.id] : postings.idsOf(offer), seen);
  if (!seen || !(view.hideSeen || view.chips.has('fresh'))) return;
  moveOn([offer]);
  undoable(t('offers.toast.seen', { title: offer.title, company: offer.company }), undo);
}

function discard(list) {
  const undo = setDiscarded(list.map(offer => offer.id), true);
  moveOn(list);
  undoable(list.length > 1 ? t('offers.toast.discarded_many', { count: list.length }) : t('offers.toast.discarded', { title: list[0].title, company: list[0].company }), undo);
}

function exclude(offer) {
  if (!companyKey(offer.company)) return toast(t('offers.toast.no_company'));
  const ctx = context(), key = companyKey(offer.company);
  const gone = offers().filter(other => companyKey(other.company) === key && ['review', ...HIDDEN].includes(postings.placeOf(other, ctx)));
  const undo = excludeCompany(offer.company);
  if (!undo) return toast(t('offers.toast.already_excluded', { company: offer.company }));
  moveOn(gone);
  undoable(t('offers.toast.excluded', { company: offer.company, count: gone.length }), undo);
}

function recover(list) {
  const undos = [setDiscarded(list.flatMap(postings.idsOf), false)];
  const companies = new Map(list.filter(offer => isExcluded(offer.company, data.excluded)).map(offer => [companyKey(offer.company), offer.company]));
  for (const company of companies.values()) undos.push(allowCompany(company));
  moveOn(list);
  const [first] = list;
  const said = list.length > 1 ? t('offers.toast.recovered_many', { count: list.length })
    : companies.size ? t('offers.toast.recovered_company', { title: first.title, company: first.company })
      : t('offers.toast.recovered', { title: first.title, company: first.company });
  undoable(said, together(undos));
}

function discardMenu(anchor, offer) {
  const hasCompany = !!companyKey(offer.company);
  menu(anchor, {
    label: t('offers.discard.label', { title: offer.title }), width: 312, align: 'right', over: true,
    items: html`<button type="button" class="mi hot" role="menuitem" data-value="one">${icon('x')}<span><b>${t('offers.discard.one')}</b><span>${t('offers.discard.one.text')}</span></span><kbd>X</kbd></button>
      ${hasCompany ? html`<button type="button" class="mi" role="menuitem" data-value="company">${icon('ban')}<span><b>${t('offers.discard.company', { company: offer.company })}</b><span>${t('offers.discard.company.text')}</span></span><kbd>⇧X</kbd></button>` : ''}`,
    onPick: choice => choice === 'company' ? exclude(offer) : discard([offer]),
  });
}

function act(what, list, anchor = null) {
  if (what === 'seen') return toggleSeen(list[0]);
  if (what === 'save') return toApplications(list, 'saved');
  if (what === 'applied') return toApplications(list, 'applied');
  if (what === 'discard') return anchor ? discardMenu(anchor, list[0]) : discard(list);
  if (what === 'recover') return recover(list);
}

function tick(id, on, range) {
  const ids = shown.map(offer => offer.id), to = ids.indexOf(id), from = range && view.lastChecked ? ids.indexOf(view.lastChecked) : -1;
  const [start, end] = from < 0 ? [to, to] : [Math.min(from, to), Math.max(from, to)];
  for (const each of ids.slice(start, end + 1)) { if (on) view.checked.add(each); else view.checked.delete(each); }
  view.lastChecked = id;
  paint();
}

function listClick(event) {
  const target = event.target;
  if (target.id === 'offers-all') {
    view.checked = new Set(target.checked ? shown.map(offer => offer.id) : []);
    view.lastChecked = null;
    return paint();
  }
  if (target.closest('[data-notice]')) return noticeClick(event);       // the button of an empty list
  if (target.closest('[data-again]')) return againMenu(target.closest('[data-again]'));     // a result that is out of date
  const place = target.closest('.foot [data-place]');
  if (place) {
    Object.assign(view, { place: place.dataset.place, selected: null, open: null, lastChecked: null });
    view.checked.clear();
    return paint();
  }
  const host = target.closest('[data-id], [data-detail]'), id = host?.dataset.id || host?.dataset.detail;
  if (target.matches('.ck input') && id) return tick(id, target.checked, event.shiftKey);
  if (target.closest('.ck, [data-pop]')) return;
  if (target.closest('a[data-visit]')) return opening(event);      // the browser opens it
  const offer = id && find(id);
  if (!offer) return;
  const button = target.closest('[data-action]');
  if (button) {
    select(offer.id);
    return act(button.dataset.action, [offer], button.closest('.acts') ? button : null);
  }
  if (target.closest('.row')) {
    view.selected = offer.id;
    view.open = view.open === offer.id ? null : offer.id;
    paint();
  }
}

function bulkClick(event) {
  const button = event.target.closest('[data-bulk]');
  if (!button) return;
  const list = shown.filter(offer => view.checked.has(offer.id));
  if (button.dataset.bulk === 'clear') { view.checked.clear(); return paint(); }
  if (!list.length) return;
  if (button.dataset.bulk === 'discard') discard(list);
  if (button.dataset.bulk === 'save') toApplications(list, 'saved');
  if (button.dataset.bulk === 'recover') recover(list);
}

function paintBulk() {
  const bar = $('#offers-bulk'), count = view.checked.size;
  bar.hidden = !count;
  if (!count) return;
  const buttons = view.place === 'discarded'
    ? html`<button type="button" data-bulk="recover">${icon('undo')}${t('offers.bulk.recover')}</button>`
    : html`<button type="button" data-bulk="discard">${icon('x')}${t('offers.bulk.discard')}</button><button type="button" data-bulk="save">${icon('save')}${t('offers.bulk.save')}</button>`;
  render(bar, html`<span>${t('offers.bulk.count', { count })}</span>${buttons}<button type="button" class="x" data-bulk="clear" title="${t('offers.bulk.clear')}" aria-label="${t('offers.bulk.clear')}">${icon('x')}</button>`);
}

// ---------- the filters that do not fit among the quick ones ----------

function paintFilters(element) {
  const ctx = context(), base = offers().filter(offer => postings.placeOf(offer, ctx) === view.place);
  const sites = postings.sitesOf(base), steps = postings.salarySteps(base, undefined, meters.salary);
  if (view.site && !sites.includes(view.site)) sites.push(view.site);
  const roles = [...new Set([...(feed.offers?.roles || []), ...(view.role ? [view.role] : [])])];
  const currency = view.minSalary?.currency ?? steps.currency;
  const amounts = [...new Set([...(currency === steps.currency ? steps.amounts : []), ...(view.minSalary ? [view.minSalary.amount] : [])])].sort((a, b) => a - b);
  const checked = on => on ? html` checked` : '';
  render(element, html`<h4>${t('offers.filters.title')}</h4>
    <label class="opt" title="${t('offers.filters.roles.title')}"><input type="checkbox" data-filter="roles"${checked(data.onlyRoleMatches)}>${t('offers.filters.roles')}</label>
    <label class="opt" title="${t('offers.filters.english.title')}"><input type="checkbox" data-filter="english"${checked(data.onlyEnglish)}>${t('offers.filters.english')}</label>
    <label class="opt"><input type="checkbox" data-filter="seen"${checked(view.hideSeen)}>${t('offers.filters.seen')}</label>
    <label class="opt" title="${t('offers.filters.check.title')}"><input type="checkbox" data-filter="check"${checked(view.onlyCheck)}>${t('offers.filters.check')}</label>
    <div class="line"></div>
    ${roles.length > 1 ? html`<label class="opt">${t('offers.filters.role')}<span class="selw" style="margin-left:auto"><select data-filter="role"><option value="">${t('offers.filters.role.all')}</option>
      ${roles.map(role => html`<option value="${role}"${view.role === role ? html` selected` : ''}>${role}</option>`)}</select>${icon('down')}</span></label>` : ''}
    <label class="opt">${t('offers.filters.site')}<span class="selw" style="margin-left:auto"><select data-filter="site"><option value="">${t('offers.filters.site.all')}</option>
      ${sites.map(site => html`<option value="${site}"${view.site === site ? html` selected` : ''}>${postings.siteName(site)}</option>`)}</select>${icon('down')}</span></label>
    <label class="opt">${t('offers.filters.salary')}<span class="selw" style="margin-left:auto"><select data-filter="salary" data-currency="${currency}"${amounts.length ? '' : html` disabled`}><option value="">${t('offers.filters.salary.any')}</option>
      ${amounts.map(amount => html`<option value="${amount}"${view.minSalary?.amount === amount ? html` selected` : ''}>${format.money(amount, currency, 0)}</option>`)}</select>${icon('down')}</span></label>
    <p class="pop-note">${t('offers.filters.salary.note')}</p>
    ${hiddenLists(ctx)}`);
}

// What the settings leave out of the list, each with the way to see it, and to the settings that decide it
function hiddenLists(ctx) {
  const counts = postings.placeCounts(offers(), ctx), places = HIDDEN.filter(place => counts[place] || view.place === place);
  if (!feed.offers?.updated_at) return '';
  return html`<div class="line"></div><h4>${t('offers.filters.hidden')}</h4>
    ${places.length ? places.map(place => html`<button type="button" class="opt hidden-list${view.place === place ? ' on' : ''}" data-hidden-place="${place}" title="${hiddenTitle(place)}"${view.place === place ? html` aria-pressed="true"` : ''}>
      <span>${t(PLACE_NAMES[place])}</span><b>${format.number(counts[place])}</b></button>`) : html`<p class="pop-note">${t('offers.filters.hidden.none')}</p>`}
    <button type="button" class="go-link pop-link" data-hidden-settings="${places.length === 1 ? HIDDEN_SETTINGS[places[0]] : 'search'}">${t('offers.filters.hidden.settings')}</button>`;
}

function hiddenClick(event) {
  const list = event.target.closest('[data-hidden-place]'), settings = event.target.closest('[data-hidden-settings]');
  if (settings) { closeMenus(); return openSettings(settings.dataset.hiddenSettings); }
  if (!list) return;
  const place = view.place === list.dataset.hiddenPlace ? 'review' : list.dataset.hiddenPlace;
  Object.assign(view, { place, selected: null, open: null, lastChecked: null });
  view.checked.clear();
  closeMenus();
  paint();
}

function filterChange(event) {
  const control = event.target.closest('[data-filter]');
  if (!control) return;
  const what = control.dataset.filter;
  // the two that are kept: the store tells every window, and the screen is drawn again. The offers they bring back
  // may lack what the AI says of the ones that are listed
  if (what === 'roles') { setOnlyRoleMatches(control.checked); return score(); }
  if (what === 'english') { setOnlyEnglish(control.checked); return score(); }
  if (what === 'seen') view.hideSeen = control.checked;
  if (what === 'check') view.onlyCheck = control.checked;
  if (what === 'role') view.role = control.value;
  if (what === 'site') view.site = control.value;
  if (what === 'salary') view.minSalary = control.value ? { amount: Number(control.value), currency: control.dataset.currency || '' } : null;
  paint();
}

function clearFilters() {
  Object.assign(view, { place: 'review', query: '', hideSeen: false, onlyCheck: false, role: '', site: '', minSalary: null, open: null, lastChecked: null });
  view.chips.clear();
  view.checked.clear();
}

/** Show the offers of the last automatic sync: the list to review, with only its chip on. */
export function showAutoOffers() {
  clearFilters();
  view.chips.add('auto');
  dismissNotice();
  if (visible()) paint();
  else location.hash = '#offers';
}

// ---------- Summary ----------

// Show an offer chosen in Summary, with its detail open, in the list of Offers
function reveal(id) {
  clearFilters();
  view.selected = view.open = revealing = id;
  location.hash = '#offers';
}

function summaryClick(event) {
  const row = event.target.closest('.row[data-id]'), offer = row && find(row.dataset.id);
  if (!offer) return;
  const button = event.target.closest('[data-action]');
  if (button) return act(button.dataset.action, [offer], button);
  if (!event.target.closest('a')) reveal(offer.id);
}

// ---------- keys ----------

function move(step) {
  if (!shown.length) return;
  const at = shown.findIndex(offer => offer.id === view.selected);
  const next = shown[at < 0 ? 0 : Math.max(0, Math.min(shown.length - 1, at + step))];
  if (view.open && view.open === view.selected) view.open = next.id;       // an open detail follows the selection
  const inside = $('#offers-list').contains(document.activeElement);
  view.selected = next.id;
  paint();
  const row = $(`#offers-list .row[data-id="${CSS.escape(next.id)}"]`);
  row?.scrollIntoView({ block: 'nearest' });
  if (inside) row?.focus({ preventScroll: true });
}

export function onKey(event, key) {
  if (key === 'j' || key === 'k' || key === 'ArrowDown' || key === 'ArrowUp') {
    event.preventDefault();
    return move(key === 'j' || key === 'ArrowDown' ? 1 : -1);
  }
  const offer = shown.find(each => each.id === view.selected);
  if (!offer) return;
  if (key === 'Enter') {
    if (event.target.closest?.('a, button')) return;      // Enter is for the link or the button that has the focus
    event.preventDefault();
    view.open = view.open === offer.id ? null : offer.id;
    return paint();
  }
  if (view.place === 'discarded') return;
  if (key === 'o') return openOffer(offer);
  if (key === 'v') return toggleSeen(offer);
  if (key === 'g') return toApplications([offer], 'saved');
  if (key === 'a') return toApplications([offer], 'applied');
  if (key === 'x') { closeMenus(); return event.shiftKey ? exclude(offer) : discard([offer]); }
}

export function onEscape() {
  if (view.open) { view.open = null; return paint(); }
  if (view.checked.size) { view.checked.clear(); paint(); }
}

// ---------- the focus, kept across drawings ----------

function focused() {
  const active = document.activeElement, host = active?.closest?.('#offers-list [data-id], #offers-list [data-detail]');
  if (!host) return null;
  const part = active === host ? '' : active.matches('.ck input') ? '.ck input'
    : active.dataset.action ? `[data-action="${active.dataset.action}"]` : active.dataset.visit ? `[data-visit="${CSS.escape(active.dataset.visit)}"]` : '';
  return { id: host.dataset.id || host.dataset.detail, detail: !!host.dataset.detail, part };
}

function restoreFocus(focus) {
  if (!focus) return;
  const at = id => $(`#offers-list ${focus.detail ? '.detail' : '.row'}[${focus.detail ? 'data-detail' : 'data-id'}="${CSS.escape(id)}"]`);
  const host = at(focus.id);
  if (host) return ((focus.part && $(focus.part, host)) || host).focus({ preventScroll: true });
  // what had the focus has left the list: the row now selected takes it
  if (view.selected) $(`#offers-list .row[data-id="${CSS.escape(view.selected)}"]`)?.focus({ preventScroll: true });
}
