// Summary: what there is to do today. The figures of the week, the applications (the most recent, as Applications
// has them, or the ones that have gone longest without news), what is coming up (the next steps of the next days, and the ones whose time has gone by without saying
// whether they were done), and how the search is going (activity, funnel, weeks). The offers to review are drawn by
// views/offers.js, the user's phrases by views/phrasecard.js and the job sites by views/sitescard.js; which blocks
// are in sight, and where, is views/dashedit.js.

import { html, render } from '../html.js';
import { t } from '../i18n.js';
import * as format from '../format.js';
import { today } from '../dates.js';
import * as stats from '../stats.js';
import { COMING_UP_DAYS, comingUp, isTimed, stepDay, stepTime, upcoming } from '../nextstep.js';
import { fileName } from '../calendar.js';
import { completeNext, data, findApplication, firstName } from '../state.js';
import { $, $$, icon, undoable } from '../ui.js';
import { calendarChart, funnelChart, stat, weeklyChart } from '../charts.js';
import { NEXT_KIND_NAMES, awaitedHint, calendarMenu, downloadSteps, hint, logo, nearDay, statusChip, stepName, stepWhenLong, wait } from '../parts.js';
import { openApplication } from './applicationdialog.js';
import * as offers from './offers.js';
import * as phraseCard from './phrasecard.js';
import * as sitesCard from './sitescard.js';
import * as dashEdit from './dashedit.js';

const APPLICATIONS_SHOWN = 5;      // the ones that fit in the card; the rest are in Applications
const CALENDAR_WEEKS = 26, CHART_WEEKS = 12, CHART_HEIGHT = 200;

let appsView = 'recent';      // the applications in the card: "recent", or "waiting" (without news)

export function mount() {
  phraseCard.mount();
  sitesCard.mount();
  dashEdit.mount();
  const open = event => {
    const row = event.target.closest('.row[data-id]');
    if (row) openApplication(row.dataset.id);
  };
  for (const list of [$('#sum-apps'), $('#sum-next')]) {
    list.addEventListener('keydown', event => {
      if ((event.key === 'Enter' || event.key === ' ') && event.target.matches('.row')) { event.preventDefault(); open(event); }
    });
  }
  $('#sum-apps').addEventListener('click', open);
  $('#sum-apps-view').addEventListener('click', event => {
    const button = event.target.closest('[data-view]');
    if (button) { appsView = button.dataset.view; paintApplications(today()); }
  });
  $('#sum-next').addEventListener('click', event => {
    const button = event.target.closest('[data-step]'), row = event.target.closest('.row[data-id]');
    if (!button) return open(event);
    if (row) stepAction(button.dataset.step, row.dataset.id, button);
  });
  $('#sum-next-ics').addEventListener('click', () => {
    const list = upcoming(data.applications).map(entry => entry.application);
    if (list.length) downloadSteps(list, fileName(t('summary.next.file')));
  });
}

// The buttons of a row of "Coming up": its calendar file, "Done", "Change date"
function stepAction(what, id, button) {
  const application = findApplication(id);
  if (!application?.next) return;
  if (what === 'calendar') return calendarMenu(button, application, fileName(application.company, stepDay(application.next)));
  if (what === 'change') return openApplication(id, {}, { next: application.next.kind });
  if (what === 'done') {
    const result = completeNext(id);
    if (result) undoable(t('apps.toast.step_done', { company: result.application.company, kind: t(NEXT_KIND_NAMES[result.step.kind]) }), result.undo);
  }
}

// "Good morning, Alex": the greeting of the time of day, with the user's name if their own data says it
function greeting() {
  const part = format.partOfDay(new Date().getHours()), name = firstName();
  const plain = { morning: 'summary.greeting.morning', afternoon: 'summary.greeting.afternoon', night: 'summary.greeting.night' };
  const named = { morning: 'summary.greeting.morning_name', afternoon: 'summary.greeting.afternoon_name', night: 'summary.greeting.night_name' };
  return name ? t(named[part], { name }) : t(plain[part]);
}

function goalFigure(totals, goal, now) {
  const missing = Math.max(0, goal - totals.thisWeek), left = stats.daysLeftInWeek(now);
  // what is missing is already in sight (the figure, out of the goal): only the time left is said
  const detail = !missing ? t('summary.goal.met') : left ? t('summary.goal.days_left', { count: left }) : t('summary.goal.ends_today');
  return stat({
    label: t('summary.goal'), value: format.number(totals.thisWeek), unit: `/ ${format.number(goal)}`, detail,
    ringPercent: format.pct(totals.thisWeek, goal), href: '#applications',
    tip: [t('summary.goal'), t('summary.goal.tip', { sent: totals.thisWeek, count: goal })],
  });
}

function activeFigure(totals) {
  const lines = { applied: 'summary.active.applied', interview: 'summary.active.interview', offer: 'summary.active.offer' };
  const detail = Object.entries(lines).filter(([status]) => totals.byStatus[status])
    .map(([status, key]) => html`<span class="s-${status}"><i></i>${t(key, { count: totals.byStatus[status] })}</span>`);
  return stat({ label: t('figure.active'), value: format.number(totals.active), detail: detail.length ? detail : t('summary.active.none'), href: '#applications' });
}

function offersFigure() {
  const found = offers.summary();
  return stat({
    label: t('summary.offers.new'), href: '#offers',
    value: found ? format.number(found.fresh) : '—',
    detail: !found ? t('summary.offers.none') : found.goodFit === null ? t('summary.offers.detail_plain', { count: found.toReview })
      : t('summary.offers.detail', { count: found.toReview, good: found.goodFit }),
  });
}

// A row of the applications: `when` is the day it was sent, or how long it has gone without news
function applicationRow(application, waiting, when) {
  return html`<div class="row" role="listitem" data-id="${application.id}" tabindex="0" data-go>${logo(application.company, application.logo)}
    <div class="t"><b>${application.company}</b><span>${application.role}</span></div>
    <span>${statusChip(application.status)}</span>${when}<span style="min-width:0">${hint(application.status, waiting, application.next) || awaitedHint(application)}</span></div>`;
}

function recentRow(application, now) {
  const day = stats.recentDay(application);
  return applicationRow(application, stats.waitingOf(application, now),
    html`<span class="muted num nw" title="${day ? format.longDate(day) : ''}">${day ? format.capitalize(nearDay(day, now)) : '—'}</span>`);
}

function paintApplications(now) {
  const waiting = stats.waiting(data.applications, now), toWrite = waiting.filter(entry => entry.level === 'write').length;
  for (const button of $$('#sum-apps-view [data-view]')) {
    const on = button.dataset.view === appsView;
    button.classList.toggle('on', on);
    button.setAttribute('aria-pressed', String(on));
  }
  // how many there are to write to is said in both: it is what there is to do
  $('#sum-apps-sub').textContent = toWrite ? t('summary.waiting.to_write', { count: toWrite })
    : waiting.length ? t('summary.waiting.count', { count: waiting.length }) : '';
  const rows = appsView === 'waiting' ? waiting.map(entry => () => applicationRow(entry.application, entry, wait(entry, now)))
    : stats.recent(data.applications).map(application => () => recentRow(application, now));
  render($('#sum-apps'), rows.length ? html`${rows.slice(0, APPLICATIONS_SHOWN).map(row => row())}`
    : data.applications.length ? html`<div class="empty"><b>${t('summary.waiting.empty.title')}</b>${t('summary.waiting.empty.text')}</div>`
      : html`<div class="empty"><b>${t('apps.empty.none.title')}</b>${t('apps.empty.none.text')}</div>`);
}

// A row of "Coming up": its day (and time), the company, what the step is; one whose time has gone by asks whether
// it was done
function nextRow({ application, overdue }, now) {
  const step = application.next, name = stepName(step), day = stepDay(step);
  const title = [application.company, t(NEXT_KIND_NAMES[step.kind]), stepWhenLong(step), step.note].filter(Boolean).join(' · ');
  const when = html`<span class="when${overdue ? ' due' : ''}"><b>${format.capitalize(nearDay(day, now))}</b><small>${isTimed(step) ? format.clock(stepTime(step)) : ''}</small></span>`;
  const under = overdue ? html`<span class="due">${t('next.due')} · ${name}</span>` : html`<span>${[name, application.role].filter(Boolean).join(' · ')}</span>`;
  const download = t('summary.next.ics_one');
  const acts = overdue
    ? html`<span class="step-acts"><button type="button" class="btn sm" data-step="done">${icon('check')}${t('app.next.done')}</button><button type="button" class="btn sm quiet" data-step="change">${t('app.next.change')}</button></span>`
    : html`<span class="acts"><button type="button" data-step="calendar" title="${download}" aria-label="${download}">${icon('calendar')}</button></span>`;
  return html`<div class="row${overdue ? ' due' : ''}" role="listitem" data-id="${application.id}" tabindex="0" data-go title="${title}">${when}<div class="t"><b>${application.company}</b>${under}</div>${acts}</div>`;
}

function paintComingUp(now) {
  const list = comingUp(data.applications), ahead = upcoming(data.applications).length;
  const due = list.filter(entry => entry.overdue).length, soon = list.length - due;
  // short, beside the title: what waits for an answer, or else how many are coming up
  $('#sum-next-sub').textContent = due ? t('summary.next.sub_due', { count: due }) : soon ? t('summary.next.sub', { count: soon }) : '';
  const button = $('#sum-next-ics');
  button.hidden = !ahead;
  button.title = ahead ? t('summary.next.ics_tip', { count: ahead }) : '';
  render($('#sum-next'), list.length ? html`${list.map(entry => nextRow(entry, now))}`
    : html`<p class="next-none">${icon('calendar')}${t('summary.next.empty', { count: COMING_UP_DAYS })}</p>`);
}

export function paint() {
  const now = today(), goal = data.settings.weeklyGoal;
  const totals = stats.figures(data.applications, now);

  // only the date: the new offers have their figure, and the applications to write to their card
  $('#sum-greeting').textContent = greeting();
  $('#sum-sub').textContent = format.capitalize(format.longDate(now));

  render($('#sum-kpis'), html`${goalFigure(totals, goal, now)}${stat({
    label: t('figure.interview_rate'), ...format.percentParts(totals.interviews, totals.sent),
    detail: t('summary.interview_rate.detail', { part: totals.interviews, count: totals.sent }),
    ringPercent: format.pct(totals.interviews, totals.sent), href: '#statistics',
    tip: [t('figure.interview_rate.tip'), t('figure.interview_rate.tip.text', { part: totals.interviews, count: totals.sent })],
  })}${activeFigure(totals)}${offersFigure()}`);

  offers.paintSummaryCard($('#sum-offers'), $('#sum-offers-link'));
  phraseCard.paint();
  sitesCard.paint();
  dashEdit.paint();
  paintComingUp(now);
  paintApplications(now);

  calendarChart($('#sum-calendar'), stats.calendar(totals.entries, now, CALENDAR_WEEKS), { streak: stats.streak(totals.entries, now, goal) });
  funnelChart($('#sum-funnel'), stats.funnel(totals));
  const weekList = stats.weeks(totals.entries, now, CHART_WEEKS), mean = stats.weeklyMean(weekList, totals.firstSent, now);
  $('#sum-weekly-sub').textContent = mean === null ? t('summary.weekly.sub') : t('summary.weekly.sub_mean', { mean: format.number(mean) });
  weeklyChart($('#sum-weekly'), weekList, { goal, height: CHART_HEIGHT, today: now });
}

/** Summary leaves the sight: the phrases stop going round, and the edit mode ends. */
export function leave() {
  phraseCard.leave();
  dashEdit.leave();
}

export const onEscape = dashEdit.onEscape;
