// The next step of an application: one at most, on a day and maybe at a time (an interview, a call, a test…).
// Nothing here touches the page or knows a word: what a step is, whether it is still ahead or has passed, and which
// ones Summary lists as coming up.
//
//     next = { kind, at, minutes, note }
//         kind     one of NEXT_KINDS
//         at       "2026-12-23" (a whole day) or "2026-12-23T10:00" (a day and a time): the user's own wall time,
//                  with no zone, as the days of the page are (see dates.js)
//         minutes  how long it lasts, or null (only for a step with a time)
//         note     a short text, "" if none
//
// A step with a time has passed once it is over: its time plus its length (DEFAULT_MINUTES when it has none). A step
// of a whole day has passed once that day is over. Until then it is ahead. For the applications to write to, only the
// day counts: while the day of its step has not gone by, an application is not one to follow up (see stats.js).

import { addDays, isDay, today as dayOf } from './dates.js';

/** The kinds of step, in the order the form offers them. */
export const NEXT_KINDS = ['interview', 'call', 'test', 'follow_up', 'other'];
/** How many days Summary looks ahead, today included. */
export const COMING_UP_DAYS = 7;
/** The longest note a step keeps. */
export const NOTE_MAX = 200;
/** The longest a step can last, in minutes. */
export const MAX_MINUTES = 12 * 60;
/** How long a step with a time and no length is taken to last (also in the calendar). */
export const DEFAULT_MINUTES = 60;
/** The lengths the form offers, in minutes. */
export const LENGTHS = [15, 30, 45, 60, 90, 120];

const AT = /^(\d{4}-\d\d-\d\d)(?:[T ]([01]\d|2[0-3]):([0-5]\d)(?::[0-5]\d(?:\.\d+)?)?)?$/;
const TIME = /^([01]\d|2[0-3]):([0-5]\d)$/;
const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);

/** A next step as it is kept, checked: { kind, at, minutes, note }; null if it has no valid day. A kind this page
 *  does not know counts as "other"; a length out of range, or on a step without a time, is dropped. */
export function readNext(value) {
  if (!isObject(value)) return null;
  const found = AT.exec(typeof value.at === 'string' ? value.at.trim() : '');
  if (!found || !isDay(found[1])) return null;
  const timed = found[2] !== undefined;
  const at = timed ? `${found[1]}T${found[2]}:${found[3]}` : found[1];
  const minutes = timed && Number.isInteger(value.minutes) && value.minutes > 0 && value.minutes <= MAX_MINUTES ? value.minutes : null;
  const note = typeof value.note === 'string' ? value.note.replace(/\s+/g, ' ').trim().slice(0, NOTE_MAX) : '';
  return { kind: NEXT_KINDS.includes(value.kind) ? value.kind : 'other', at, minutes, note };
}

/** The step as it is written in the store: the length only when there is one. */
export function nextToStored(next) {
  return { kind: next.kind, at: next.at, ...(next.minutes ? { minutes: next.minutes } : {}), note: next.note };
}

/** Do the two say the same step (either may be null)? */
export function sameNext(a, b) {
  const one = a ? readNext(a) : null, other = b ? readNext(b) : null;
  return JSON.stringify(one && nextToStored(one)) === JSON.stringify(other && nextToStored(other));
}

/** A step from what the fields of a form hold: { kind, date, time, minutes, note } (all texts). null when there is
 *  no valid day; a time that is not one is left out. */
export function makeNext({ kind = 'other', date = '', time = '', minutes = '', note = '' } = {}) {
  const day = String(date).trim(), hour = String(time).trim();
  if (!isDay(day)) return null;
  return readNext({ kind, at: TIME.test(hour) ? `${day}T${hour}` : day, minutes: Number(minutes) || null, note });
}

/** "2026-12-23" */
export function stepDay(next) {
  return next.at.slice(0, 10);
}

/** "10:00", or "" for a step of a whole day. */
export function stepTime(next) {
  return next.at.length > 10 ? next.at.slice(11, 16) : '';
}

export function isTimed(next) {
  return next.at.length > 10;
}

function parts(next) {
  const [year, month, day] = stepDay(next).split('-').map(Number);
  const [hour, minute] = isTimed(next) ? stepTime(next).split(':').map(Number) : [0, 0];
  return { year, month, day, hour, minute };
}

/** When the step starts, in milliseconds, on the clock of this computer (a whole day: when that day starts). */
export function startOf(next) {
  const { year, month, day, hour, minute } = parts(next);
  return new Date(year, month - 1, day, hour, minute).getTime();
}

/** When the step is over, in milliseconds: its time plus its length, or the end of its day. */
export function endOf(next) {
  const { year, month, day } = parts(next);
  return isTimed(next) ? startOf(next) + (next.minutes || DEFAULT_MINUTES) * 60000 : new Date(year, month - 1, day + 1).getTime();
}

/** Has the step gone by? Then the page asks whether it was done. */
export function isPassed(next, now = Date.now()) {
  return now >= endOf(next);
}

/** The interview (or call, or test) whose new date is awaited: the kind of the one that was called off, while nothing
 *  has taken its place; "" when there is none. The history says it (see replies.js): it is the last thing in it. */
export function awaited(application) {
  const last = (application.history || []).at(-1);
  return application.status === 'interview' && !application.next && last?.cancelled ? last.step : '';
}

/** Is its day today or later? While it is, the application is not one to write to. */
export function isAhead(next, today) {
  return stepDay(next) >= today;
}

/** The order of two steps: by day; on the same day, a whole day first, then by time. */
export function compareSteps(a, b) {
  const day = stepDay(a).localeCompare(stepDay(b));
  if (day) return day;
  if (isTimed(a) !== isTimed(b)) return isTimed(a) ? 1 : -1;
  return stepTime(a).localeCompare(stepTime(b));
}

function entries(applications, now) {
  return applications.filter(application => application.next).map(application => ({
    application, next: application.next, overdue: isPassed(application.next, now),
  }));
}

const byStep = (x, y) => compareSteps(x.next, y.next) || String(x.application.company).localeCompare(String(y.application.company));

/** What Summary lists as coming up: the steps that have passed and still wait for an answer ("Was it done?"),
 *  first, then those of the next `days` days (today included), in order. [{ application, next, overdue }]. */
export function comingUp(applications, now = Date.now(), days = COMING_UP_DAYS) {
  const limit = addDays(dayOf(new Date(now)), days);
  return entries(applications, now).filter(entry => entry.overdue || stepDay(entry.next) < limit)
    .sort((x, y) => (y.overdue - x.overdue) || byStep(x, y));
}

/** Every step that is still ahead, whenever it is, in order: what "Add all to calendar" takes. */
export function upcoming(applications, now = Date.now()) {
  return entries(applications, now).filter(entry => !entry.overdue).sort(byStep);
}
