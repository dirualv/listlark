// Pieces of markup that several screens share: the logo of a company, the chip of a state, how long an application
// has gone without news and what to do about it, a command to copy into a terminal, and the next step of an
// application (when it is, in words, and its calendar file).

import { html } from './html.js';
import { t } from './i18n.js';
import * as format from './format.js';
import { daysBetween, localDay, today } from './dates.js';
import { NO_REPLY, publicLogo } from './model.js';
import { awaited, isTimed, stepDay, stepTime } from './nextstep.js';
import { calendarText, googleLink, stepEvent } from './calendar.js';
import { download, icon, menu } from './ui.js';

/** The states of an application: the key of the name of each one, and its icon. */
export const STATUS_NAMES = { saved: 'status.saved', applied: 'status.applied', interview: 'status.interview', offer: 'status.offer', rejected: 'status.rejected' };
export const STATUS_ICONS = { saved: 'save', applied: 'send', interview: 'chat', offer: 'star', rejected: 'ban' };

/** Ways of working: the key of the name of each one. */
export const WORK_MODE_NAMES = { remote: 'work_mode.remote', hybrid: 'work_mode.hybrid', onsite: 'work_mode.onsite' };

/** "Remote", "Hybrid"…: the name of a way of working, or the text itself if it is any other that was saved. */
export function workModeName(mode) {
  return WORK_MODE_NAMES[mode] ? t(WORK_MODE_NAMES[mode]) : String(mode || '');
}

// One of the six tones of the letter tiles, always the same for the same company
function tone(name) {
  return [...name].reduce((sum, letter) => (sum * 31 + letter.charCodeAt(0)) % 997, 7) % 6;
}

/** The logo of a company; if there is none, it is not of a public site or it does not load, its initial. */
export function logo(company, url) {
  const name = String(company || '').trim(), initial = ([...name][0] || '?').toUpperCase(), tile = `logo h${tone(name)}`;
  return publicLogo(url)
    ? html`<img class="${tile}" src="${url}" alt="" loading="lazy" referrerpolicy="no-referrer" data-initial="${initial}">`
    : html`<span class="${tile}" aria-hidden="true">${initial}</span>`;
}

/** The chip of a state. As a button (`menu`), it opens the menu to change it. States that only old histories
 *  have are shown in grey, by their name. */
export function statusChip(status, { menu = false } = {}) {
  if (!STATUS_NAMES[status]) return html`<span class="st s-grey">${status === NO_REPLY ? t('status.no_reply') : status}</span>`;
  const inside = html`${icon(STATUS_ICONS[status])}${t(STATUS_NAMES[status])}`;
  return menu
    ? html`<button type="button" class="st s-${status}" data-status-menu aria-haspopup="menu" aria-expanded="false" title="${t('status.change')}">${inside}${icon('down', 'cv')}</button>`
    : html`<span class="st s-${status}">${inside}</span>`;
}

const HINTS = {
  applied: { write: 'follow_up.applied.write', lost: 'follow_up.applied.lost' },
  interview: { write: 'follow_up.interview.write', lost: 'follow_up.interview.lost' },
};

/** What to do about an application that has gone long without news ("Follow up", "It has gone cold"); "" while
 *  it is still in time. `waiting`: what stats.waitingOf() says of it. */
export function hintText(status, waiting) {
  const key = HINTS[status]?.[waiting?.level];
  return key ? t(key) : '';
}

/** The same as a chip: marked when it is time to act, plain when it is probably lost. With `next` (the step of
 *  an application whose day has not gone by), what that step is and when. */
export function hint(status, waiting, next = null) {
  if (waiting?.level === 'planned' && next) {
    const label = stepLabel(next, today());
    return html`<span class="hint" title="${label}">${icon('calendar')}${label}</span>`;
  }
  const text = hintText(status, waiting);
  if (!text) return '';
  return waiting.level === 'write' ? html`<span class="hint do">${icon('mail')}${text}</span>` : html`<span class="hint">${icon('clock')}${text}</span>`;
}

/** As a chip, that the new date of an interview that was called off is awaited; "" when none is. */
export function awaitedHint(application) {
  return awaited(application) ? html`<span class="hint">${icon('clock')}${t('next.awaited')}</span>` : '';
}

/** "16 days" with the figure in bold, or "today". */
export function wait(waiting, today) {
  if (waiting.days === null) return html`<span class="wait">—</span>`;
  if (!waiting.days) return html`<span class="wait">${format.relativeDay(today, today)}</span>`;
  const { value, unit, unitFirst } = format.daysParts(waiting.days);
  return unitFirst ? html`<span class="wait">${unit} <b>${value}</b></span>` : html`<span class="wait"><b>${value}</b> ${unit}</span>`;
}

/** A command to paste into a terminal, with a button that copies it (whoever shows it listens to [data-copy-command]). */
export function command(text) {
  return html`<span class="cmd"><code>${text}</code><button type="button" class="ib" data-copy-command="${text}" title="${t('ai.command.copy')}" aria-label="${t('ai.command.copy')}">${icon('copy')}</button></span>`;
}

// ---------- the next step of an application ----------

/** The kinds of next step: the key of the name of each one. */
export const NEXT_KIND_NAMES = { interview: 'next.kind.interview', call: 'next.kind.call', test: 'next.kind.test', follow_up: 'next.kind.follow_up', other: 'next.kind.other' };

/** What a step is called: its kind or, for one of no kind in particular, its note ("Reply to pick a date"), which says
 *  more than "Other". */
export function stepName(next) {
  return next.kind === 'other' && next.note ? next.note : t(NEXT_KIND_NAMES[next.kind]);
}

/** A day seen from `today`, short: "today", "tomorrow", "Wed 23" within the week, "8 Jan" further away. */
export function nearDay(day, today) {
  const offset = daysBetween(today, day);
  if (Number.isNaN(offset)) return '';
  if (offset >= -1 && offset <= 1) return format.relativeDay(day, today);
  if (offset > 1 && offset < 7) return t('next.weekday_day', { weekday: format.weekdayShort(day), day: Number(day.slice(8, 10)) });
  return format.shortDate(day, today);
}

/** When a step is, short: "Wed 23, 10:00", "tomorrow", "8 Jan". */
export function stepWhen(next, today) {
  const day = nearDay(stepDay(next), today);
  return isTimed(next) ? t('next.when.timed', { day, time: format.clock(stepTime(next)) }) : day;
}

/** When a step is, whole (for a tooltip): "Wednesday, 23 December · 10:00 · 45 min". */
export function stepWhenLong(next) {
  return [format.capitalize(format.longDate(stepDay(next))), isTimed(next) ? format.clock(stepTime(next)) : '',
    next.minutes ? format.duration(next.minutes) : ''].filter(Boolean).join(' · ');
}

/** What a step is and when: "Interview · Wed 23, 10:00". */
export function stepLabel(next, today) {
  return t('next.label', { kind: stepName(next), when: stepWhen(next, today) });
}

/** Give the user the calendar file of the next steps of these applications (each must have one). */
export function downloadSteps(applications, name) {
  const events = applications.map(application => stepEvent(application, t(NEXT_KIND_NAMES[application.next.kind])));
  download(name, calendarText(events), 'text/calendar;charset=utf-8');
}

/** Offer the next step of one application to a calendar, from `anchor`: Apple Calendar, Outlook and Windows take the
 *  file (it opens in the calendar of the computer); Google Calendar opens in a new tab with the event filled in. */
export function calendarMenu(anchor, application, name) {
  menu(anchor, {
    label: t('calendar.menu'), width: 260, align: 'right',
    items: html`<button type="button" class="mi plain" role="menuitem" data-value="file">${icon('download')}<span><b>${t('calendar.file')}</b><span>${t('calendar.file.text')}</span></span></button>
      <button type="button" class="mi plain" role="menuitem" data-value="google">${icon('ext')}<span><b>${t('calendar.google')}</b><span>${t('calendar.google.text')}</span></span></button>`,
    onPick: value => {
      if (value === 'google') window.open(googleLink(stepEvent(application, t(NEXT_KIND_NAMES[application.next.kind]))), '_blank', 'noopener');
      else downloadSteps([application], name);
    },
  });
}

// ---------- the automatic sync ----------

/** When a moment of the automatic sync is or was: "today at 08:00", "yesterday at 18:30", "tomorrow at 08:00",
 *  "on 23 Dec at 08:00". */
export function runWhen(moment) {
  const day = localDay(moment), now = today(), time = format.momentClock(moment);
  if (!day) return '';
  const offset = daysBetween(now, day);
  if (offset === 0) return t('auto.when.today', { time });
  if (offset === -1) return t('auto.when.yesterday', { time });
  if (offset === 1) return t('auto.when.tomorrow', { time });
  return t('auto.when.day', { day: format.shortDate(day, now), time });
}
