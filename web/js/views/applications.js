// Applications: the list of everything saved or sent, to search, filter by state, sort, and change. A click on a
// row opens its card; the chip of the state opens a menu to change it without going in. Each row says its next
// step (see nextstep.js): what it is and when, or, once its time has gone by, asks whether it was done; and, after an
// interview was called off, that its new date is awaited. Moving a row to "Interview" without a step ahead offers to
// add its date.

import { html, render } from '../html.js';
import { t } from '../i18n.js';
import * as format from '../format.js';
import { isDay, today } from '../dates.js';
import { STATUSES, isSent, normalize, safeUrl } from '../model.js';
import * as stats from '../stats.js';
import { awaited, compareSteps, isPassed, stepDay } from '../nextstep.js';
import { data, setStatus } from '../state.js';
import { $, icon, menu, undoable } from '../ui.js';
import { NEXT_KIND_NAMES, STATUS_ICONS, STATUS_NAMES, hint, hintText, logo, nearDay, statusChip, stepName, stepWhen, stepWhenLong, wait, workModeName } from '../parts.js';
import { openApplication } from './applicationdialog.js';

// What the list shows now: the text searched, the state it is filtered by ("all": none), whether only the ones
// with a next step, and its order
const view = { query: '', status: 'all', withNext: false, sort: 'recent' };
const STATUS_ORDER = { interview: 0, offer: 1, applied: 2, saved: 3, rejected: 4 };       // sorted by state: what is moving, first

export function mount() {
  $('#apps-chips').addEventListener('click', event => {
    const chip = event.target.closest('[data-status]');
    if (chip) { view.status = chip.dataset.status; paint(); }
    if (event.target.closest('[data-with-next]')) { view.withNext = !view.withNext; paint(); }
  });
  // "search" too: some browsers empty a search box on Esc without saying it as an "input"
  for (const type of ['input', 'search']) {
    $('#apps-search').addEventListener(type, event => { if (event.target.value !== view.query) { view.query = event.target.value; paint(); } });
  }
  $('#apps-sort').addEventListener('change', event => { view.sort = event.target.value; paint(); });
  const list = $('#apps-list');
  list.addEventListener('click', event => {
    const row = event.target.closest('.row[data-id]');
    if (!row || event.target.closest('a')) return;
    const chip = event.target.closest('[data-status-menu]');
    if (chip) return statusMenu(chip, row.dataset.id);
    openApplication(row.dataset.id);
  });
  list.addEventListener('keydown', event => {
    if ((event.key === 'Enter' || event.key === ' ') && event.target.matches('.row')) { event.preventDefault(); openApplication(event.target.dataset.id); }
  });
}

/** Put the cursor in the search box (the "/" key). */
export function focusSearch() {
  $('#apps-search').focus();
}

// The menu of states under the chip of a row
function statusMenu(chip, id) {
  const application = data.applications.find(a => a.id === id);
  if (!application) return;
  menu(chip, {
    label: t('status.change'), heading: t('status.change'),
    items: STATUSES.map(status => html`<button type="button" class="mi" role="menuitemradio" aria-checked="${String(application.status === status)}" data-value="${status}" style="grid-template-columns:1fr auto">${statusChip(status)}${application.status === status ? icon('check') : html`<span></span>`}</button>`),
    onPick: status => {
      const result = setStatus(id, status);
      if (!result) return;
      // an interview has a day: without a step ahead, the notice offers to add it
      const step = result.application.next;
      const addDate = status === 'interview' && (!step || isPassed(step))
        ? { label: t('apps.toast.add_date'), run: () => openApplication(id, {}, { next: 'interview' }) } : null;
      undoable(t('apps.toast.status', { company: result.application.company, status: t(STATUS_NAMES[status]) }), result.undo, addDate);
      // the list has been drawn again: the focus goes back to the chip of the same row
      setTimeout(() => $(`#apps-list .row[data-id="${CSS.escape(id)}"] [data-status-menu]`)?.focus());
    },
  });
}

const lastStep = application => application.history.at(-1)?.date || '';

function visible(now) {
  // every word of the search has to be somewhere in the application, in any order
  const words = normalize(view.query).split(/\s+/).filter(Boolean);
  const matches = a => {
    if (!words.length) return true;
    const text = normalize([a.company, a.role, a.location, workModeName(a.workMode), a.source, a.contact, a.salary, a.notes].join(' '));
    return words.every(word => text.includes(word));
  };
  // the most recent first (as Summary shows them); any other order keeps that one between the ones that tie
  const list = stats.recent(data.applications.filter(a => (view.status === 'all' || a.status === view.status) && (!view.withNext || a.next) && matches(a)));
  const days = new Map(list.map(a => [a, stats.waitingOf(a, now)?.days ?? -1]));
  const orders = {
    waiting: (a, b) => days.get(b) - days.get(a),
    status: (a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status] || lastStep(b).localeCompare(lastStep(a)),
    company: (a, b) => format.compare(a.company, b.company),
    // the soonest step first (one whose time has gone by, before all); the ones without a step, last
    next: (a, b) => (a.next && b.next ? compareSteps(a.next, b.next) : a.next ? -1 : b.next ? 1 : 0),
  };
  return orders[view.sort] ? list.sort(orders[view.sort]) : list;
}

// The column in the middle: how long without news and what to do about it or, when nothing is being waited for,
// where the application stands
function news(application, now) {
  const waiting = stats.waitingOf(application, now);
  if (waiting) {
    const title = [waiting.since ? t('apps.row.last_news', { date: format.shortDate(waiting.since, now) }) : '', hintText(application.status, waiting)].filter(Boolean).join(' · ');
    return html`<span class="waitc" title="${title}">${wait(waiting, now)}${hint(application.status, waiting)}</span>`;
  }
  if (application.status === 'saved') return html`<span class="muted nw">${t('apps.row.pending')}</span>`;
  if (application.status === 'offer') return html`<span class="muted nw">${oneLine(application.notes) || t('apps.row.offer')}</span>`;
  const closed = lastStep(application);
  return html`<span class="muted nw">${isDay(closed) ? t('apps.row.closed', { date: format.shortDate(closed, now) }) : t('apps.row.closed_plain')}</span>`;
}

const oneLine = text => String(text || '').replace(/\s+/g, ' ').trim();
const dash = html`<span class="faint">—</span>`;

// The column of the next step: what it is and when; once its time has gone by, "Was it done?"; without one, what the
// company has called off and has to give a new date for
function nextStep(application, now) {
  const step = application.next, off = awaited(application);
  if (off) {
    const kind = t(NEXT_KIND_NAMES[off]), waits = t('next.awaited');
    return html`<span class="nxc" title="${kind} · ${waits}"><b>${kind}</b><span>${waits}</span></span>`;
  }
  if (!step) return dash;
  const name = stepName(step), when = stepWhen(step, now);
  const title = [t(NEXT_KIND_NAMES[step.kind]), stepWhenLong(step), step.note].filter(Boolean).join(' · ');
  // once it has gone by, its day is enough (the time is in the tooltip)
  return isPassed(step)
    ? html`<span class="nxc due" title="${title}"><b>${icon('alert')}${t('next.due')}</b><span>${t('next.label', { kind: name, when: nearDay(stepDay(step), now) })}</span></span>`
    : html`<span class="nxc" title="${title}"><b>${name}</b><span>${format.capitalize(when)}</span></span>`;
}

function row(application, now) {
  const notes = application.status === 'offer' ? '' : oneLine(application.notes);
  const place = [application.location, workModeName(application.workMode)].filter(Boolean).join(' · ');
  const sentOn = isSent(application) ? stats.journey(application).sentOn : null;
  const open = t('apps.row.open');
  const under = [application.role, notes].filter(Boolean).join(' · ');
  return html`<div class="row" role="listitem" data-id="${application.id}" tabindex="0" data-go>${logo(application.company, application.logo)}
    <div class="t" title="${[application.company, under].filter(Boolean).join(' · ')}"><b>${application.company}</b><span>${under}</span></div>
    <span>${statusChip(application.status, { menu: true })}</span>${news(application, now)}${nextStep(application, now)}
    <span class="muted nw" title="${place}">${place || dash}</span><span class="num nw" title="${application.salary || ''}">${application.salary || dash}</span>
    <span class="muted num nw" title="${sentOn ? format.longDate(sentOn) : ''}">${sentOn ? format.shortDate(sentOn, now) : '—'}</span>
    ${application.link ? html`<span class="acts"><a href="${safeUrl(application.link)}" target="_blank" rel="noopener noreferrer" title="${open}" aria-label="${open}">${icon('ext')}</a></span>` : ''}</div>`;
}

export function paint() {
  const now = today(), totals = stats.figures(data.applications, now), list = visible(now);
  $('#apps-sub').textContent = data.applications.length ? t('apps.sub.this_week', { count: totals.thisWeek }) : '';
  const withNext = data.applications.filter(a => a.next).length;
  render($('#apps-chips'), html`<button type="button" class="chip" data-status="all" aria-pressed="${String(view.status === 'all')}">${t('apps.filter.all')}<b>${totals.total}</b></button>${
    STATUSES.map(status => html`<button type="button" class="chip status s-${status}" data-status="${status}" aria-pressed="${String(view.status === status)}">${icon(STATUS_ICONS[status])}${t(STATUS_NAMES[status])}<b>${totals.byStatus[status]}</b></button>`)}${
    withNext || view.withNext ? html`<span class="chip-gap" aria-hidden="true"></span><button type="button" class="chip" data-with-next aria-pressed="${String(view.withNext)}">${icon('calendar')}${t('apps.filter.with_next')}<b>${withNext}</b></button>` : ''}`);
  const empty = data.applications.length
    ? html`<div class="empty"><b>${t('apps.empty.filter.title')}</b>${t('apps.empty.filter.text')}</div>`
    : html`<div class="empty"><b>${t('apps.empty.none.title')}</b>${t('apps.empty.none.text')}</div>`;
  render($('#apps-list'), html`<div class="rowh" role="presentation"><span></span><span>${t('apps.col.company')}</span><span>${t('apps.col.status')}</span>
    <span><span class="hlp" tabindex="0" data-tip="${t('apps.col.waiting')}" data-tip-text="${t('apps.col.waiting.tip', { applied: stats.FOLLOW_UP.applied.write, interview: stats.FOLLOW_UP.interview.write })}">${t('apps.col.waiting')}</span></span>
    <span>${t('apps.col.next')}</span><span>${t('apps.col.place')}</span><span>${t('apps.col.salary')}</span><span>${t('apps.col.sent')}</span></div>${list.length ? list.map(application => row(application, now)) : empty}`);
}
