// Replies of employers found in the user's mail (the server reads them, see listlark/replies): what each one changes in
// its application. Nothing here touches the page or knows a word.
//
//     found = { id, application, kind, step, at, minutes, was, needsAnswer, mailDay, sentAt, sender, subject, summary,
//               company, role }
//         kind         "interview" (an invitation, or one confirmed or moved), "cancellation" (one that was set is off,
//                      and has no other day yet) or "rejection"
//         step         the kind of next step an interview is: "interview", "call" or "test"
//         at           "2027-01-05T10:00", "2027-01-05", or "" when the mail does not fix it
//         was          the day a cancellation was set for, written the same way; "" if the mail does not say it
//         needsAnswer  without a day: the user has to answer to get one (to pick a time); if not, the company has to
//                      give it, and there is nothing to do but wait
//         mailDay      the day the mail was sent: the day its change goes into the history
//         sentAt       the moment it was sent (ms): what was still to come is judged by then, not by when it is read
//
// What a reply changes (applyReply), and what it leaves alone:
//   - a rejection: an application sent, or with an interview, becomes "rejected" on the day of the mail, and loses a
//     next step that was still to come (it will not take place) and a time still to be picked;
//   - an invitation: an application sent becomes "interview" on the day of the mail; its interview becomes the next
//     step when the mail fixes its day (and it has not gone by); when the mail asks to pick a time instead, the next
//     step is to answer it, today (only if there is no other step); and once a mail fixes the day, there is nothing
//     left to answer: the step to answer goes, even if that day has gone by;
//   - a cancellation: the interview it calls off stops being the next step, even if its time has gone by (it did not
//     take place, so nobody has to say whether it was done), and so does answering an earlier invitation. It goes into
//     the history as called off; until there is another step, the page says that a new date is awaited (see awaited in
//     nextstep.js). When the mail asks to pick another time, the next step is to answer it. A company may set the new
//     day first and call off the old one afterwards: an interview on another day than the one called off stays;
//   - nothing changes in an application that has changed state after the mail was sent (the user knows better), nor
//     in one saved for later, rejected or with an offer.
// Everything a reply writes in the history is marked (`by: "mail"`), so the page can say where it came from.

import { isDay } from './dates.js';
import { NOTE_MAX, isPassed, readNext, sameNext, stepDay } from './nextstep.js';

const KINDS = ['interview', 'cancellation', 'rejection'];
const STEP_KINDS = ['interview', 'call', 'test'];
const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value, limit) => (typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '').slice(0, limit);
const moment = (at, minutes = null) => typeof at === 'string' && at ? readNext({ kind: 'interview', at, minutes }) : null;

/** The replies the server hands over, checked: what is not one is left out. */
export function readFound(list) {
  return (Array.isArray(list) ? list : []).filter(isObject).map(entry => {
    const next = moment(entry.at, entry.minutes), mailDay = isDay(entry.mail_day) ? entry.mail_day : '';
    const sentAt = Date.parse(typeof entry.mail_at === 'string' ? entry.mail_at : '');
    return {
      id: text(entry.id, 80), application: text(entry.application, 120), kind: entry.kind,
      step: STEP_KINDS.includes(entry.step) ? entry.step : 'interview', at: next ? next.at : '',
      minutes: next ? next.minutes : null, was: moment(entry.was)?.at || '',
      needsAnswer: !next && entry.needs_answer === true, mailDay, sentAt,
      sender: text(entry.sender, 120), subject: text(entry.subject, 160), summary: text(entry.summary, 240),
      company: text(entry.company, 120), role: text(entry.role, 160),
    };
  }).filter(found => found.id && found.application && KINDS.includes(found.kind) && found.mailDay && !Number.isNaN(found.sentAt));
}

/** The replies in the order they were sent: the last word is the one that counts. Of two of the same moment, one that
 *  asks to pick a time goes before the one that fixes it. */
export function inOrder(found) {
  return [...found].sort((a, b) => a.mailDay.localeCompare(b.mailDay) || a.sentAt - b.sentAt || Number(!!a.at) - Number(!!b.at));
}

/** What is told of these changes ([{ application, … }], in the order they were made): only the last of each application. */
export function lastWords(changes) {
  return [...new Map(changes.map(change => [change.application.id, change])).values()];
}

// The latest day the application changed state on
function lastChange(application) {
  const days = (application.history || []).map(step => step.date).filter(isDay);
  if (isDay(application.sentDate)) days.push(application.sentDate);
  return days.sort().at(-1) || '';
}

// What a reply says goes into the history among the rest, in the order of their days
function note(application, entry, day) {
  const history = [...(application.history || [])];
  const later = history.findIndex(step => isDay(step.date) && step.date > day);
  history.splice(later < 0 ? history.length : later, 0, { ...entry, date: day, by: 'mail' });
  application.history = history;
}

/** When `application` was last heard of (its updatedAt) once `found` has been applied, at `now` (ms): what came in the
 *  mail is news of the moment it was sent, not of when it is read, and "no news for N days" counts from it. It never
 *  goes back: what the user has noted since then is the last news. */
export function heardAt(application, found, now = Date.now()) {
  return new Date(Math.min(now, Math.max(Date.parse(application.updatedAt) || 0, found.sentAt))).toISOString();
}

// Is this the step the mail calls off? The one on the day it says or, when it says none, the one still to come when it
// was sent
function isCalledOff(step, found) {
  return found.was ? stepDay(step) === found.was.slice(0, 10) : !isPassed(step, found.sentAt);
}

/** Bring `application` up to date with `found`. `now`: the moment (ms), `today`: the day, `answerNote`: the note of
 *  the step "answer to pick a time" (in the page's language), `answerNotes`: that note in every language the page may
 *  have written it in. Returns what changed: { status, next } (each true or false; both false when only the history
 *  did), or null when nothing did. */
export function applyReply(application, found, { now = Date.now(), today, answerNote = '', answerNotes = [answerNote] } = {}) {
  if (!application || !found || found.mailDay < lastChange(application)) return null;
  if (!['applied', 'interview'].includes(application.status)) return null;
  const changed = { status: false, next: false };
  const setStatus = status => { application.status = status; note(application, { status }, found.mailDay); changed.status = true; };
  const setNext = next => { application.next = next; changed.next = true; };
  const isAnswer = step => step?.kind === 'other' && !!step.note && answerNotes.includes(step.note);
  const answer = () => {
    if (found.needsAnswer && !application.next && answerNote && today) setNext(readNext({ kind: 'other', at: today, note: answerNote }));
  };
  const wasOff = (application.history || []).at(-1)?.cancelled === true;       // the last thing known: an interview called off

  if (found.kind === 'rejection') {
    setStatus('rejected');
    if (application.next && (isAnswer(application.next) || !isPassed(application.next, found.sentAt))) setNext(null);
    return changed;
  }

  if (found.kind === 'cancellation') {
    const isMeeting = STEP_KINDS.includes(application.next?.kind);
    // once it is known to be off, a step to answer is about the new day: a second mail that only says it again (the
    // company writes, and so does its calendar) does not take it away
    const off = isMeeting ? isCalledOff(application.next, found) : !wasOff && isAnswer(application.next);
    if (isMeeting && !off && !isPassed(application.next, now)) return null;      // there is another day already
    if (application.status === 'applied') setStatus('interview');
    if (off) setNext(null);
    const isNew = off || !wasOff;
    if (isNew) note(application, { status: 'interview', step: found.step, cancelled: true }, found.mailDay);
    answer();
    return isNew || changed.next ? changed : null;
  }

  const step = found.at ? readNext({ kind: found.step, at: found.at, minutes: found.minutes, note: found.summary.slice(0, NOTE_MAX) }) : null;
  const isOn = wasOff && (!!step || found.needsAnswer);       // after one that was called off, they are inviting again
  if (application.status === 'applied') setStatus('interview');
  else if (isOn) note(application, { status: 'interview' }, found.mailDay);
  // a meeting already written down for that moment stays as it is: with the note and the length the user gave it
  const isKnown = !!step && STEP_KINDS.includes(application.next?.kind) && application.next.at === step.at;
  if (step && !isPassed(step, now) && !isKnown && !sameNext(application.next, step)) setNext(step);
  else if (step && isAnswer(application.next)) setNext(null);
  else if (!step) answer();
  return isOn || changed.status || changed.next ? changed : null;
}
