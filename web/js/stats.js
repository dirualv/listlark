// The figures of the page, worked out from the applications and nothing else. No words, no dates written out, no
// page: every function takes what it needs (the applications, the day it is today) and returns numbers.
//
// What counts: an application that is only saved for later has not been sent, so it is in no figure. Of the rest,
// what happened to each one is read from its history (`journey`), not just from the state it is in now: one that was
// rejected after an interview still counts as having reached the interview.

import { NO_REPLY, STATUSES, isSent, normalize, stepStatus } from './model.js';
import { addDays, daysBetween, isDay, localDay, mondayOf, weekOffset, weekdayIndex } from './dates.js';
import { isAhead } from './nextstep.js';

const REPLIES = ['interview', 'offer', 'rejected'];

/** Days without news from which it is worth writing to the company (`write`), and from which no answer is expected
 *  any more (`lost`). Only applications in these states are waiting for something. */
export const FOLLOW_UP = {
  applied: { write: 14, lost: 30 },
  interview: { write: 7, lost: 21 },
};

/** What has happened to an application, from its history:
 *  { steps: [{status, date}], sentOn, replied, interview, offer, daysToReply }. */
export function journey(application) {
  const steps = (application.history || []).map(step => ({ status: stepStatus(step.status), date: step.date || null }));
  const last = steps.at(-1)?.status;
  if (last !== application.status && last !== NO_REPLY) steps.push({ status: application.status, date: null });     // in case the history lacks it
  const reached = (...statuses) => steps.some(step => statuses.includes(step.status));
  const sinceSent = steps.filter(step => step.status !== 'saved');
  const sentOn = application.sentDate || sinceSent[0]?.date || (application.createdAt && localDay(application.createdAt)) || null;
  // How long they took to answer: only known if applying was noted down, and the answer after it
  const reply = sinceSent[0]?.status === 'applied' && sinceSent.find(step => REPLIES.includes(step.status) && step.date);
  const took = reply && sentOn ? daysBetween(sentOn, reply.date) : -1;
  return {
    steps,
    sentOn: isDay(sentOn) ? sentOn : null,
    replied: reached(...REPLIES),
    interview: reached('interview', 'offer'),
    offer: reached('offer'),
    daysToReply: took >= 0 ? took : null,
  };
}

/** Every application that has been sent, with its journey: what the other figures are worked out from. */
export function sentEntries(applications) {
  return applications.filter(isSent).map(application => ({ application, ...journey(application) }));
}

/** Since when nothing is known of an application: since it was sent or, during interviews, since the last thing
 *  that was noted about it (a change of state, or any change to its card: another round, a note…). What a mail
 *  changes counts from the moment it was sent (see heardAt in replies.js). */
export function lastNews(application, path = journey(application)) {
  if (application.status !== 'interview') return path.sentOn;
  const updated = application.updatedAt && localDay(application.updatedAt);
  return [path.sentOn, ...path.steps.map(step => step.date), updated].filter(isDay).sort().at(-1) || null;
}

/** How an open application is doing after `days` without news: "ok", "write" (time to follow up) or "lost"; null
 *  for a state in which nothing is being waited for. */
export function followUpLevel(status, days) {
  const limits = FOLLOW_UP[status];
  if (!limits) return null;
  if (days === null || days < limits.write) return 'ok';
  return days < limits.lost ? 'write' : 'lost';
}

/** { since, days, level } for an application that is waiting for news; null for the others. While the day of its
 *  next step has not gone by, nothing is to be done but wait for it: its level is "planned" (not "write", not
 *  "lost"), and it is not one to follow up. */
export function waitingOf(application, today) {
  if (!FOLLOW_UP[application.status]) return null;
  const since = lastNews(application);
  const days = since ? Math.max(0, daysBetween(since, today)) : null;
  const planned = !!application.next && isAhead(application.next, today);
  return { since, days, level: planned ? 'planned' : followUpLevel(application.status, days) };
}

/** The day an application has in "most recent": the one it was sent on or, while it has not been sent, the one of the
 *  last thing noted about it; "" if there is none. */
export function recentDay(application) {
  return (isSent(application) && journey(application).sentOn) || application.history.at(-1)?.date || '';
}

/** The applications, the most recent first: the order Applications opens with, and the one Summary shows. */
export function recent(applications) {
  const days = new Map(applications.map(application => [application, recentDay(application)]));
  return [...applications].sort((a, b) => days.get(b).localeCompare(days.get(a)));
}

/** The applications waiting for news, the ones to act on first: those it is time to write to, then those still in
 *  time or with a next step ahead, then those that are probably lost. Within each group, interviews first and the
 *  longest wait first. */
export function waiting(applications, today) {
  const order = { write: 0, ok: 1, planned: 1, lost: 2 };
  return applications.map(application => ({ application, ...waitingOf(application, today) })).filter(entry => entry.level)
    .sort((x, y) => order[x.level] - order[y.level]
      || (y.application.status === 'interview') - (x.application.status === 'interview') || (y.days ?? -1) - (x.days ?? -1));
}

export function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b), middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

/** The figures of the strips at the top of the pages. */
export function figures(applications, today) {
  const entries = sentEntries(applications);
  const count = test => entries.filter(test).length;
  const times = entries.map(entry => entry.daysToReply).filter(days => days !== null);
  const byStatus = Object.fromEntries(STATUSES.map(status => [status, applications.filter(a => a.status === status).length]));
  const sentDays = entries.map(entry => entry.sentOn).filter(Boolean).sort();
  return {
    entries,
    total: applications.length,
    sent: entries.length,
    replied: count(entry => entry.replied),
    interviews: count(entry => entry.interview),
    offers: count(entry => entry.offer),
    medianDays: median(times),
    timedReplies: times.length,
    byStatus,
    thisWeek: count(entry => entry.sentOn && weekOffset(entry.sentOn, today) === 0),
    active: byStatus.applied + byStatus.interview + byStatus.offer,
    firstSent: sentDays[0] || null,
    lastSent: sentDays.at(-1) || null,
  };
}

/** How far the applications get: each stage with how many reached it. */
export function funnel(totals) {
  return [
    { stage: 'sent', count: totals.sent },
    { stage: 'replied', count: totals.replied },
    { stage: 'interview', count: totals.interviews },
    { stage: 'offer', count: totals.offers },
  ];
}

/** The last `count` weeks, the current one last: [{ offset (0 this week, -1 the one before…), monday, sent,
 *  interviews (how many of those sent that week reached an interview) }]. */
export function weeks(entries, today, count) {
  const monday = mondayOf(today);
  const list = Array.from({ length: count }, (_, i) => ({ offset: i - count + 1, monday: addDays(monday, 7 * (i - count + 1)), sent: 0, interviews: 0 }));
  for (const entry of entries) {
    const week = entry.sentOn && list[weekOffset(entry.sentOn, today) + count - 1];
    if (week) { week.sent++; if (entry.interview) week.interviews++; }
  }
  return list;
}

/** The mean of the weeks that are already over, counted from the week of the first application; null if none is. */
export function weeklyMean(weekList, firstSent, today) {
  if (!firstSent) return null;
  const first = weekOffset(firstSent, today);
  const over = weekList.filter(week => week.offset < 0 && week.offset >= first);
  return over.length ? over.reduce((sum, week) => sum + week.sent, 0) / over.length : null;
}

/** Weeks in a row in which the goal was met, up to now. The week in progress only counts if it already meets it. */
export function streak(entries, today, goal) {
  const perWeek = new Map();
  for (const entry of entries) {
    if (entry.sentOn) { const offset = weekOffset(entry.sentOn, today); perWeek.set(offset, (perWeek.get(offset) || 0) + 1); }
  }
  let offset = (perWeek.get(0) || 0) >= goal ? 0 : -1, run = 0;
  while ((perWeek.get(offset) || 0) >= goal) { run++; offset--; }
  return run;
}

/** Days of this week that are left after today (0 on a Sunday). */
export function daysLeftInWeek(today) {
  return 6 - weekdayIndex(today);
}

/** How many applications were sent each day of the last `weekCount` weeks:
 *  { weeks: [{ monday, days: [{ day, count, future }] }], perDay: [[day, count]] newest first }. */
export function calendar(entries, today, weekCount) {
  const perDay = new Map();
  for (const entry of entries) if (entry.sentOn) perDay.set(entry.sentOn, (perDay.get(entry.sentOn) || 0) + 1);
  const start = addDays(mondayOf(today), -7 * (weekCount - 1));
  const list = Array.from({ length: weekCount }, (_, w) => {
    const monday = addDays(start, 7 * w);
    return { monday, days: Array.from({ length: 7 }, (_, d) => { const day = addDays(monday, d); return { day, count: perDay.get(day) || 0, future: day > today }; }) };
  });
  return { weeks: list, perDay: [...perDay].sort(([a], [b]) => a < b ? 1 : a > b ? -1 : 0) };
}

/** Where the applications come from and which sources answer: { rows: [{ kind, name, count, sent, replied,
 *  interviews }], named }. `kind` is "source", "others" (the least used ones together: `count` says how many) or
 *  "none" (applications without a source). `named`: is there any source at all? `compare` sorts names. */
export function bySource(entries, compare = (a, b) => a < b ? -1 : a > b ? 1 : 0) {
  const groups = new Map();
  for (const entry of entries) {
    const name = String(entry.application.source || '').trim(), key = normalize(name);
    if (!groups.has(key)) groups.set(key, { kind: name ? 'source' : 'none', name, sent: 0, replied: 0, interviews: 0 });
    const group = groups.get(key);
    group.sent++; group.replied += entry.replied ? 1 : 0; group.interviews += entry.interview ? 1 : 0;
  }
  const rows = [...groups.values()].filter(group => group.kind === 'source').sort((x, y) => y.sent - x.sent || compare(x.name, y.name));
  const named = rows.length > 0;
  if (rows.length > 6) {
    const rest = rows.splice(5);
    rows.push(rest.reduce((sum, group) => ({ ...sum, sent: sum.sent + group.sent, replied: sum.replied + group.replied, interviews: sum.interviews + group.interviews }),
      { kind: 'others', name: '', count: rest.length, sent: 0, replied: 0, interviews: 0 }));
  }
  if (named && groups.has('')) rows.push(groups.get(''));
  return { rows, named };
}

/** The top of the scale of a chart that has to show `max`: a round number, so the lines fall on whole values. */
export function scaleTop(max) {
  return [2, 4, 6, 8, 10, 12, 16, 20, 30, 40, 50, 60, 80, 100].find(top => top >= max) || Math.ceil(max / 20) * 20;
}
