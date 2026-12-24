// The replies of employers found in the mail, on invented applications: which ones the page takes, and what each one
// changes (a rejection, an invitation with its day, one that asks to pick a time, an interview that is called off),
// and what it leaves alone.
import test from 'node:test';
import assert from 'node:assert/strict';
import { applyReply, heardAt, inOrder, lastWords, readFound } from '../../web/js/replies.js';
import { googleLink } from '../../web/js/calendar.js';
import { applicationFromStored, applicationToStored } from '../../web/js/model.js';
import { awaited, readNext } from '../../web/js/nextstep.js';
import { waitingOf } from '../../web/js/stats.js';

const NOW = Date.UTC(2026, 11, 21, 12);            // 2026-12-21, midday: the steps below are weeks away from it
const TODAY = '2026-12-21';

function application(more = {}) {
  return { id: 'app-1', company: 'Acme', role: 'Product Manager', status: 'applied', sentDate: '2026-12-01',
    history: [{ status: 'applied', date: '2026-12-01' }], next: null, ...more };
}

function reply(more = {}) {
  const day = more.mail_day || '2026-12-18';
  return readFound([{ id: 'mail-1', application: 'app-1', kind: 'interview', step: 'interview', at: '2027-01-05T10:00',
    minutes: 45, needs_answer: true, mail_day: day, mail_at: `${day}T09:00:00Z`, sender: 'Acme Talent <talent@acme.com>',
    subject: 'Next steps', summary: 'First interview with the team', company: 'Acme', role: 'Product Manager', ...more }])[0];
}

// An application with an interview, and a mail that calls it off (without a day: the company will send another)
function interviewing(next = null, more = {}) {
  return application({ status: 'interview', history: [{ status: 'applied', date: '2026-12-01' }, { status: 'interview', date: '2026-12-10', by: 'mail' }],
    next: next && readNext(next), ...more });
}
function cancellation(more = {}) {
  return reply({ id: 'mail-2', kind: 'cancellation', step: 'call', at: '', needs_answer: false, summary: 'They will send a new invitation', ...more });
}
const OPTIONS = { now: NOW, today: TODAY, answerNote: 'Reply to pick a date' };
const CALLED_OFF = { status: 'interview', step: 'call', cancelled: true, date: '2026-12-18', by: 'mail' };

test('the page takes only the replies that say what it needs, written as it writes them', () => {
  const found = readFound([
    { id: 'a', application: 'app-1', kind: 'rejection', step: 'nonsense', at: '', mail_day: '2026-12-18', summary: '  Not   this time ' },
    { id: 'b', application: 'app-1', kind: 'interview', at: '2027-01-05T10:00', minutes: 9999, mail_day: '2026-12-18' },
    { id: 'c', application: 'app-1', kind: 'interview', at: 'next Tuesday', mail_day: '2026-12-18' },
    { id: '', application: 'app-1', kind: 'rejection', mail_day: '2026-12-18' },
    { id: 'd', application: '', kind: 'rejection', mail_day: '2026-12-18' },
    { id: 'e', application: 'app-1', kind: 'other', mail_day: '2026-12-18' },
    { id: 'f', application: 'app-1', kind: 'rejection', mail_day: 'yesterday' },
    { id: 'g', application: 'app-1', kind: 'rejection', mail_day: '2026-12-18', mail_at: 'at noon' },
    null, 'text', [],
  ].map(entry => entry?.id ? { mail_at: '2026-12-18T09:30:00+01:00', ...entry } : entry));
  assert.deepEqual(found.map(entry => entry.id), ['a', 'b', 'c']);
  assert.equal(found[0].step, 'interview');
  assert.equal(found[0].summary, 'Not this time');
  assert.equal(found[0].mailDay, '2026-12-18');
  assert.deepEqual([found[1].at, found[1].minutes], ['2027-01-05T10:00', null]);     // a length that cannot be one
  assert.deepEqual([found[2].at, found[2].minutes], ['', null]);                     // not a day: no step
  assert.deepEqual(readFound(undefined), []);
  assert.deepEqual(readFound({ id: 'a' }), []);
});

test('what a reply says of its moment, of the day it calls off, and of who has to move', () => {
  const off = cancellation({ mail_at: '2026-12-18T09:30:00+01:00', was: '2026-12-22T09:30' });
  assert.deepEqual([off.kind, off.step, off.at, off.was, off.needsAnswer, off.sentAt], ['cancellation', 'call', '', '2026-12-22T09:30', false, Date.UTC(2026, 11, 18, 8, 30)]);
  assert.equal(cancellation({ was: 'Monday' }).was, '');
  assert.equal(cancellation({ needs_answer: true }).needsAnswer, true);
  assert.equal(reply({ needs_answer: true }).needsAnswer, false, 'with its day there is nothing to answer');
});

test('what came in the mail is news of the day it was sent, not of the day it is read', () => {
  const off = cancellation({ mail_at: '2026-12-18T09:30:00+01:00' });                // read three days later
  const heard = (updatedAt, found = off) => heardAt(interviewing(null, { updatedAt }), found, NOW);
  assert.equal(heard('2026-12-10T10:00:00.000Z'), '2026-12-18T08:30:00.000Z');
  assert.equal(heard(''), '2026-12-18T08:30:00.000Z');
  assert.equal(heard('2026-12-20T10:00:00.000Z'), '2026-12-20T10:00:00.000Z', 'the user noted something since then: that is the last news');
  assert.equal(heard('', cancellation({ mail_day: '2026-12-25' })), new Date(NOW).toISOString(), 'a mail dated ahead of time is of today');
  // "no news for N days", and with it when to ask how it is going, count from the mail
  const called = interviewing({ kind: 'call', at: '2026-12-22T09:30' }, { updatedAt: '2026-12-10T10:00:00.000Z' });
  applyReply(called, off, OPTIONS);
  called.updatedAt = heardAt(called, off, NOW);
  assert.deepEqual(waitingOf(called, TODAY), { since: '2026-12-18', days: 3, level: 'ok' });
  assert.deepEqual([waitingOf(called, '2026-12-24').level, waitingOf(called, '2026-12-25').level], ['ok', 'write']);
});

test('a rejection marks the application rejected on the day of the mail, in the order of its history', () => {
  const sent = application({ history: [{ status: 'applied', date: '2026-12-01' }, { status: 'interview', date: '2026-12-10' }], status: 'interview' });
  const changed = applyReply(sent, reply({ kind: 'rejection', at: '' }), { now: NOW, today: TODAY });
  assert.deepEqual(changed, { status: true, next: false });
  assert.equal(sent.status, 'rejected');
  assert.deepEqual(sent.history.at(-1), { status: 'rejected', date: '2026-12-18', by: 'mail' });
});

test('a rejection drops the step still to come, and leaves one already gone by', () => {
  const ahead = application({ next: readNext({ kind: 'interview', at: '2027-01-05T10:00' }) });
  assert.deepEqual(applyReply(ahead, reply({ kind: 'rejection' }), { now: NOW }), { status: true, next: true });
  assert.equal(ahead.next, null);
  const past = application({ next: readNext({ kind: 'follow_up', at: '2026-12-02' }) });
  assert.deepEqual(applyReply(past, reply({ kind: 'rejection' }), { now: NOW }), { status: true, next: false });
  assert.equal(past.next.at, '2026-12-02');
});

test('a reply changes nothing in an application saved for later, rejected, or with an offer', () => {
  for (const status of ['saved', 'rejected', 'offer']) {
    for (const kind of ['rejection', 'interview', 'cancellation']) {
      const one = application({ status });
      assert.equal(applyReply(one, reply({ kind }), { now: NOW, today: TODAY, answerNote: 'Answer' }), null, `${status} ${kind}`);
      assert.equal(one.status, status);
      assert.equal(one.next, null);
    }
  }
});

test('nor in one that changed after the mail was sent: the user knows better', () => {
  const later = application({ history: [{ status: 'applied', date: '2026-12-01' }, { status: 'interview', date: '2026-12-19' }], status: 'interview' });
  assert.equal(applyReply(later, reply({ kind: 'rejection' }), { now: NOW }), null);
  assert.equal(later.status, 'interview');
  const sentLater = application({ sentDate: '2026-12-20', history: [] });
  assert.equal(applyReply(sentLater, reply(), { now: NOW }), null);
});

test('an invitation with its day: the application has an interview, and the interview is its next step', () => {
  const sent = application();
  const changed = applyReply(sent, reply({ step: 'call' }), { now: NOW, today: TODAY });
  assert.deepEqual(changed, { status: true, next: true });
  assert.equal(sent.status, 'interview');
  assert.deepEqual(sent.history.at(-1), { status: 'interview', date: '2026-12-18', by: 'mail' });
  assert.deepEqual([sent.next.kind, sent.next.at, sent.next.minutes, sent.next.note], ['call', '2027-01-05T10:00', 45, 'First interview with the team']);
});

test('an invitation already known, or for a day gone by, changes no step', () => {
  const known = application({ status: 'interview', next: readNext({ kind: 'interview', at: '2027-01-05T10:00', minutes: 45, note: 'First interview with the team' }) });
  assert.equal(applyReply(known, reply(), { now: NOW }), null);
  const gone = application();
  assert.deepEqual(applyReply(gone, reply({ at: '2026-12-19T10:00' }), { now: NOW }), { status: true, next: false });
  assert.equal(gone.next, null);
  assert.equal(gone.status, 'interview');
});

test('an interview the user has written down keeps their own note and length when its mail is read', () => {
  const own = { kind: 'call', at: '2027-01-05T10:00', minutes: 30, note: 'With Anna: bring the portfolio' };
  const known = application({ status: 'interview', next: readNext(own) });
  assert.equal(applyReply(known, reply({ minutes: 60 }), { now: NOW }), null);
  assert.deepEqual(known.next, readNext(own));
});

test('an invitation that moves the interview moves the step', () => {
  const moved = application({ status: 'interview', next: readNext({ kind: 'interview', at: '2027-01-04T09:00' }) });
  assert.deepEqual(applyReply(moved, reply(), { now: NOW }), { status: false, next: true });
  assert.equal(moved.next.at, '2027-01-05T10:00');
});

test('an invitation that asks to pick a time: the next step is to answer it, today, unless there is one', () => {
  const sent = application();
  assert.deepEqual(applyReply(sent, reply({ at: '' }), { now: NOW, today: TODAY, answerNote: 'Reply to pick a date' }), { status: true, next: true });
  assert.deepEqual([sent.next.kind, sent.next.at, sent.next.note], ['other', TODAY, 'Reply to pick a date']);
  const busy = application({ status: 'interview', next: readNext({ kind: 'test', at: '2027-01-02' }) });
  assert.equal(applyReply(busy, reply({ at: '' }), { now: NOW, today: TODAY, answerNote: 'Reply to pick a date' }), null);
  assert.equal(busy.next.kind, 'test');
});

test('once a mail fixes the day, there is nothing left to answer, even if the day has gone by', () => {
  const options = { now: NOW, today: TODAY, answerNote: 'Reply to pick a date' };
  const fixed = application();
  applyReply(fixed, reply({ at: '' }), options);
  assert.deepEqual(applyReply(fixed, reply({ at: '2026-12-19T10:00' }), options), { status: false, next: true });
  assert.equal(fixed.next, null);
  const ahead = application();
  applyReply(ahead, reply({ at: '' }), options);
  assert.deepEqual(applyReply(ahead, reply(), options), { status: false, next: true });
  assert.deepEqual([ahead.next.kind, ahead.next.at], ['interview', '2027-01-05T10:00']);
  const own = application({ status: 'interview', next: readNext({ kind: 'other', at: '2027-01-02', note: 'Call Ana back' }) });
  assert.equal(applyReply(own, reply({ at: '2026-12-19T10:00' }), options), null);           // a step of the user's stays
  assert.equal(own.next.note, 'Call Ana back');
});

test('an invitation that leaves the day to the company asks for nothing', () => {
  const sent = application();
  assert.deepEqual(applyReply(sent, reply({ at: '', needs_answer: false }), OPTIONS), { status: true, next: false });
  assert.deepEqual([sent.status, sent.next], ['interview', null]);
});

test('an interview called off is no longer the next step: the history says so, and its new date is awaited', () => {
  const app = interviewing({ kind: 'interview', at: '2026-12-28T12:00', minutes: 50 });
  assert.equal(awaited(app), '');
  assert.deepEqual(applyReply(app, cancellation(), OPTIONS), { status: false, next: true });
  assert.deepEqual([app.status, app.next, awaited(app)], ['interview', null, 'call']);
  assert.deepEqual(app.history.at(-1), CALLED_OFF);
  const stored = applicationToStored(app);
  assert.deepEqual(stored.historial.at(-1), { estado: 'entrevista', fecha: '2026-12-18', step: 'call', cancelled: true, by: 'mail' });
  assert.equal(awaited(applicationFromStored(stored)), 'call', 'and it is still so when it is read back');
});

test('nobody is asked whether an interview that was called off was done, even if the mail is read once its time has gone by', () => {
  const read = { ...OPTIONS, now: Date.UTC(2026, 11, 24, 12), today: '2026-12-24' };
  const app = interviewing({ kind: 'interview', at: '2026-12-22T09:30', minutes: 50 });
  assert.deepEqual(applyReply(app, cancellation({ mail_day: '2026-12-19', mail_at: '2026-12-19T08:00:00Z' }), read), { status: false, next: true });
  assert.equal(app.next, null);
  // one that had already taken place when they wrote is not the one they call off, unless the mail says it is
  const done = interviewing({ kind: 'interview', at: '2026-12-15T12:00' });
  assert.deepEqual(applyReply(done, cancellation(), read), { status: false, next: false });
  assert.equal(done.next.at, '2026-12-15T12:00');
  assert.deepEqual(done.history.at(-1), CALLED_OFF);
  const missed = interviewing({ kind: 'interview', at: '2026-12-15T12:00' });
  assert.deepEqual(applyReply(missed, cancellation({ was: '2026-12-15' }), read), { status: false, next: true });
  assert.equal(missed.next, null);
});

test('an interview called off while a time was still to be picked: there is nothing left to answer', () => {
  const app = application();
  applyReply(app, reply({ at: '', mail_day: '2026-12-14' }), OPTIONS);
  assert.equal(app.next.note, 'Reply to pick a date');
  // even days later, when the step to answer has gone by and the page was asking about it
  assert.deepEqual(applyReply(app, cancellation(), { ...OPTIONS, now: Date.UTC(2026, 11, 24, 12), today: '2026-12-24' }), { status: false, next: true });
  assert.deepEqual([app.status, app.next, awaited(app)], ['interview', null, 'call']);
});

test('the step to answer is known by its note, in whatever language the page wrote it', () => {
  const spanish = { kind: 'other', at: '2026-12-22', note: 'Contestar para elegir fecha' };
  const options = { ...OPTIONS, answerNotes: ['Reply to pick a date', spanish.note] };
  const app = interviewing(spanish);
  assert.deepEqual(applyReply(app, cancellation(), options), { status: false, next: true });
  assert.equal(app.next, null);
  const own = interviewing({ kind: 'other', at: '2026-12-22' });           // a step without a note is the user's
  assert.deepEqual(applyReply(own, cancellation(), { ...options, answerNote: '', answerNotes: [''] }), { status: false, next: false });
  assert.equal(own.next.at, '2026-12-22');
});

test('when they ask for another time, the next step is to answer; hearing again that it is off changes nothing', () => {
  const app = interviewing({ kind: 'interview', at: '2026-12-28T12:00' });
  assert.deepEqual(applyReply(app, cancellation({ needs_answer: true }), OPTIONS), { status: false, next: true });
  assert.deepEqual([app.next.kind, app.next.at, app.next.note, awaited(app)], ['other', TODAY, 'Reply to pick a date', '']);
  const before = structuredClone(app);
  assert.equal(applyReply(app, cancellation({ id: 'calendar', was: '2026-12-28T12:00' }), OPTIONS), null);        // the calendar writes too
  assert.deepEqual(app, before);
  // the other way round: first the calendar, and then the company asks for another time
  const other = interviewing({ kind: 'interview', at: '2026-12-28T12:00' });
  applyReply(other, cancellation({ was: '2026-12-28T12:00' }), OPTIONS);
  assert.deepEqual(applyReply(other, cancellation({ needs_answer: true }), OPTIONS), { status: false, next: true });
  assert.equal(other.next.note, 'Reply to pick a date');
  assert.equal(other.history.filter(step => step.cancelled).length, 1);
});

test('the new day set before the old one is called off stays', () => {
  const app = interviewing({ kind: 'interview', at: '2027-01-07T10:00' });
  assert.equal(applyReply(app, cancellation({ was: '2026-12-28T12:00' }), OPTIONS), null);
  assert.equal(app.next.at, '2027-01-07T10:00');
  assert.equal(app.history.length, 2);
});

test('a new invitation after one that was called off: they are inviting again', () => {
  const later = { mail_day: '2026-12-20' };
  const fixed = interviewing();
  applyReply(fixed, cancellation(), OPTIONS);
  assert.deepEqual(applyReply(fixed, reply({ ...later, step: 'call' }), OPTIONS), { status: false, next: true });
  assert.deepEqual([fixed.next.kind, fixed.next.at, awaited(fixed)], ['call', '2027-01-05T10:00', '']);
  assert.deepEqual(fixed.history.slice(-2), [CALLED_OFF, { status: 'interview', date: '2026-12-20', by: 'mail' }]);
  // read once its day has gone by: there is no step, but no new date is awaited either
  const gone = interviewing();
  applyReply(gone, cancellation(), OPTIONS);
  assert.deepEqual(applyReply(gone, reply({ ...later, at: '2026-12-20T18:00' }), { ...OPTIONS, now: Date.UTC(2026, 11, 24) }), { status: false, next: false });
  assert.deepEqual([gone.next, awaited(gone)], [null, '']);
  // "I will send you the invitation tomorrow": still awaited
  const waits = interviewing();
  applyReply(waits, cancellation(), OPTIONS);
  assert.equal(applyReply(waits, reply({ ...later, at: '', needs_answer: false }), OPTIONS), null);
  assert.equal(awaited(waits), 'call');
});

test('a cancellation is also news of an application only sent, and leaves the steps of the user alone', () => {
  const sent = application();
  assert.deepEqual(applyReply(sent, cancellation(), OPTIONS), { status: true, next: false });
  assert.deepEqual([sent.status, sent.history.map(step => step.status), awaited(sent)], ['interview', ['applied', 'interview', 'interview'], 'call']);
  for (const next of [{ kind: 'follow_up', at: '2026-12-28' }, { kind: 'other', at: '2026-12-28', note: 'Call Ana back' }]) {
    const own = interviewing(next);
    assert.deepEqual(applyReply(own, cancellation({ needs_answer: true }), OPTIONS), { status: false, next: false });
    assert.equal(own.next.at, '2026-12-28');
  }
});

test('a rejection leaves nothing to answer, nor an interview that was still to come when it was sent', () => {
  const read = { ...OPTIONS, now: Date.UTC(2026, 11, 24, 12), today: '2026-12-24' };
  const asked = interviewing({ kind: 'other', at: '2026-12-12', note: 'Reply to pick a date' });
  assert.deepEqual(applyReply(asked, reply({ kind: 'rejection', at: '' }), read), { status: true, next: true });
  assert.equal(asked.next, null);
  const ahead = interviewing({ kind: 'interview', at: '2026-12-22T09:30' });
  assert.deepEqual(applyReply(ahead, reply({ kind: 'rejection', at: '' }), read), { status: true, next: true });
  assert.equal(ahead.next, null);
});

test('the replies are taken in the order they were sent, and only the last word on each application is told', () => {
  const sent = (day, hour) => new Date(2026, 11, day, hour).toISOString();       // wherever the test runs
  const list = readFound([
    { id: 'cancels', kind: 'cancellation', mail_day: '2026-12-18', mail_at: sent(18, 16) },
    { id: 'fixes', kind: 'interview', at: '2027-01-05T10:00', mail_day: '2026-12-18', mail_at: sent(18, 9) },
    { id: 'early fixes', kind: 'interview', at: '2027-01-04T10:00', mail_day: '2026-12-18', mail_at: sent(18, 8) },
    { id: 'early asks', kind: 'interview', at: '', mail_day: '2026-12-18', mail_at: sent(18, 8) },
    { id: 'first', kind: 'interview', at: '', mail_day: '2026-12-11', mail_at: sent(11, 23) },
  ].map(entry => ({ application: 'app-1', ...entry })));
  assert.deepEqual(inOrder(list).map(found => found.id), ['first', 'early asks', 'early fixes', 'fixes', 'cancels']);
  const one = { id: 'app-1' }, other = { id: 'app-2' };
  assert.deepEqual(lastWords([{ application: one, n: 1 }, { application: other, n: 2 }, { application: one, n: 3 }]).map(change => change.n), [3, 2]);
});

test('weeks of mails read at once end where the last one says', () => {
  const read = { ...OPTIONS, now: Date.UTC(2026, 11, 24, 12), today: '2026-12-24' }, app = application();
  for (const found of inOrder([
    cancellation({ mail_day: '2026-12-20', mail_at: '2026-12-20T15:10:00Z' }),
    reply({ at: '2026-12-22T09:30', minutes: 50, mail_day: '2026-12-16', mail_at: '2026-12-16T13:00:00Z' }),
    reply({ at: '', mail_day: '2026-12-16', mail_at: '2026-12-16T11:00:00Z' }),
  ])) applyReply(app, found, read);
  assert.deepEqual([app.status, app.next, awaited(app)], ['interview', null, 'call']);
  assert.deepEqual(app.history.map(({ status, date, cancelled }) => [status, date, !!cancelled]),
    [['applied', '2026-12-01', false], ['interview', '2026-12-16', false], ['interview', '2026-12-20', true]]);
});

test('Google Calendar opens with the step filled in: its wall time, or its whole day', () => {
  const timed = new URL(googleLink({ at: '2027-01-05T10:00', minutes: 45, summary: 'Interview · Acme', description: 'Product Manager\nhttps://example.com/jobs/42' }));
  assert.equal(timed.origin + timed.pathname, 'https://calendar.google.com/calendar/render');
  assert.equal(timed.searchParams.get('action'), 'TEMPLATE');
  assert.equal(timed.searchParams.get('text'), 'Interview · Acme');
  assert.equal(timed.searchParams.get('dates'), '20270105T100000/20270105T104500');
  assert.equal(timed.searchParams.get('details'), 'Product Manager\nhttps://example.com/jobs/42');
  const late = new URL(googleLink({ at: '2027-01-05T23:30', summary: 'Call' }));
  assert.equal(late.searchParams.get('dates'), '20270105T233000/20270106T003000');      // an hour, into the next day
  assert.equal(late.searchParams.has('details'), false);
  const day = new URL(googleLink({ at: '2027-12-31', summary: 'Test' }));
  assert.equal(day.searchParams.get('dates'), '20271231/20280101');
});
