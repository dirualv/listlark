// The next step of an application, on invented applications: what is kept, when a step has passed, what Summary lists
// as coming up, and that a step ahead keeps an application out of the ones to write to. "Now" is Monday the 21st of
// December of 2026 at 09:00, on the clock of whatever computer runs the tests (steps have no zone).
import test from 'node:test';
import assert from 'node:assert/strict';
import * as next from '../../web/js/nextstep.js';
import * as model from '../../web/js/model.js';
import * as stats from '../../web/js/stats.js';

const at = (day, hour = 0, minute = 0) => { const [y, m, d] = day.split('-').map(Number); return new Date(y, m - 1, d, hour, minute).getTime(); };
const NOW = at('2026-12-21', 9);
const TODAY = '2026-12-21';
let made = 0;

function application(step, more = {}) {
  return { id: 'a' + made++, company: 'Acme', role: 'Product Manager', status: 'interview', sentDate: '2026-11-20', createdAt: '', updatedAt: '',
    history: [{ status: 'applied', date: '2026-11-20' }, { status: 'interview', date: '2026-11-30' }], next: step === null ? null : next.readNext(step), ...more };
}

test('a step is read with care: a valid day, maybe a time, a known kind, a short note', () => {
  assert.deepEqual(next.readNext({ kind: 'interview', at: '2026-12-23T10:00', minutes: 60, note: '  Second  round\nwith the team ' }),
    { kind: 'interview', at: '2026-12-23T10:00', minutes: 60, note: 'Second round with the team' });
  assert.deepEqual(next.readNext({ kind: 'call', at: '2026-12-23' }), { kind: 'call', at: '2026-12-23', minutes: null, note: '' }, 'a whole day');
  assert.deepEqual(next.readNext({ kind: 'test', at: '2026-12-23T10:00:00', minutes: 30 }).at, '2026-12-23T10:00', 'seconds are dropped');
  assert.equal(next.readNext({ kind: 'assessment-centre', at: '2026-12-23' }).kind, 'other', 'a kind of a newer page counts as other');
  assert.equal(next.readNext({ kind: 'call', at: '2026-12-23', minutes: 30 }).minutes, null, 'a length without a time means nothing');
  for (const minutes of [0, -5, 2.5, '60', 100000]) assert.equal(next.readNext({ kind: 'call', at: '2026-12-23T10:00', minutes }).minutes, null, String(minutes));
  assert.equal(next.readNext({ kind: 'call', at: '2026-12-23T10:00', note: 'x'.repeat(500) }).note.length, next.NOTE_MAX);
  for (const value of [null, 'text', [], {}, { at: '' }, { at: '2026-02-30' }, { at: '23/12/2026' }, { at: '2026-12-23T25:00' }, { at: 20261223 }]) {
    assert.equal(next.readNext(value), null, JSON.stringify(value));
  }
});

test('a step from the fields of a form, and the same step written as it is kept', () => {
  assert.deepEqual(next.makeNext({ kind: 'interview', date: '2026-12-23', time: '10:00', minutes: '45', note: ' Bring the portfolio ' }),
    { kind: 'interview', at: '2026-12-23T10:00', minutes: 45, note: 'Bring the portfolio' });
  assert.deepEqual(next.makeNext({ kind: 'follow_up', date: '2026-12-23', time: '', minutes: '' }), { kind: 'follow_up', at: '2026-12-23', minutes: null, note: '' });
  assert.equal(next.makeNext({ kind: 'call', date: '', time: '10:00' }), null, 'no day, no step');
  assert.equal(next.makeNext({ kind: 'call', date: '2026-12-23', time: '7 pm' }).at, '2026-12-23', 'a time that is not one is left out');
  assert.deepEqual(next.nextToStored({ kind: 'call', at: '2026-12-23', minutes: null, note: '' }), { kind: 'call', at: '2026-12-23', note: '' });
  assert.deepEqual(next.nextToStored({ kind: 'call', at: '2026-12-23T10:00', minutes: 30, note: 'n' }), { kind: 'call', at: '2026-12-23T10:00', minutes: 30, note: 'n' });
  assert.ok(next.sameNext({ kind: 'call', at: '2026-12-23T10:00:00', note: '' }, { kind: 'call', at: '2026-12-23T10:00', minutes: null, note: '' }));
  assert.ok(next.sameNext(null, null));
  assert.ok(!next.sameNext(null, { kind: 'call', at: '2026-12-23' }));
  assert.ok(!next.sameNext({ kind: 'call', at: '2026-12-23' }, { kind: 'test', at: '2026-12-23' }));
});

test('a step with a time has passed once it is over; a step of a whole day, once the day is over', () => {
  const timed = next.readNext({ kind: 'interview', at: '2026-12-21T08:00', minutes: 30 });
  assert.equal(next.isPassed(timed, at('2026-12-21', 8, 29)), false, 'still on');
  assert.equal(next.isPassed(timed, at('2026-12-21', 8, 30)), true);
  const noLength = next.readNext({ kind: 'call', at: '2026-12-21T08:30' });
  assert.equal(next.isPassed(noLength, NOW), false, `taken to last ${next.DEFAULT_MINUTES} minutes`);
  assert.equal(next.isPassed(noLength, at('2026-12-21', 9, 30)), true);
  const today = next.readNext({ kind: 'follow_up', at: TODAY });
  assert.equal(next.isPassed(today, at('2026-12-21', 23, 59)), false, 'the whole of its day');
  assert.equal(next.isPassed(today, at('2026-12-22')), true);
  const lateNight = next.readNext({ kind: 'call', at: '2026-12-21T23:30', minutes: 60 });
  assert.equal(next.endOf(lateNight), at('2026-12-22', 0, 30), 'a step can end on the next day');
  assert.equal(next.startOf(lateNight), at('2026-12-21', 23, 30));
  assert.deepEqual([next.stepDay(lateNight), next.stepTime(lateNight), next.stepTime(today), next.isTimed(today)], ['2026-12-21', '23:30', '', false]);
});

test('coming up: what has passed and waits for an answer first, then the next seven days in order', () => {
  const list = [
    application({ kind: 'interview', at: '2026-12-23T10:00' }, { company: 'Later in the week' }),
    application({ kind: 'call', at: '2026-12-28T10:00' }, { company: 'Next week' }),
    application({ kind: 'test', at: '2026-12-27' }, { company: 'Last day of the window' }),
    application({ kind: 'interview', at: '2026-12-21T08:00', minutes: 30 }, { company: 'This morning, over' }),
    application({ kind: 'follow_up', at: '2026-12-02' }, { company: 'Weeks ago' }),
    application({ kind: 'call', at: '2026-12-21T16:00' }, { company: 'This afternoon' }),
    application({ kind: 'other', at: TODAY }, { company: 'Today, all day' }),
    application(null, { company: 'No step' }),
    application({ kind: 'call', at: '2026-12-23T09:00' }, { company: 'Earlier the same day' }),
  ];
  const listed = next.comingUp(list, NOW);
  assert.deepEqual(listed.map(entry => [entry.application.company, entry.overdue]), [
    ['Weeks ago', true], ['This morning, over', true],
    ['Today, all day', false], ['This afternoon', false], ['Earlier the same day', false], ['Later in the week', false], ['Last day of the window', false],
  ]);
  assert.equal(next.comingUp(list, NOW, 2).length, 4, 'today and tomorrow');
  assert.deepEqual(next.upcoming(list, NOW).map(entry => entry.application.company),
    ['Today, all day', 'This afternoon', 'Earlier the same day', 'Later in the week', 'Last day of the window', 'Next week'], 'every step ahead, however far');
  assert.deepEqual(next.comingUp([], NOW), []);
});

test('the order of steps: by day, a whole day before the ones with a time, then by time', () => {
  const steps = ['2026-12-23T10:00', '2026-12-22T18:00', '2026-12-23', '2026-12-23T09:15'].map(when => next.readNext({ kind: 'call', at: when }));
  assert.deepEqual(steps.sort(next.compareSteps).map(step => step.at), ['2026-12-22T18:00', '2026-12-23', '2026-12-23T09:15', '2026-12-23T10:00']);
});

test('while the day of its step has not gone by, an application is not one to write to', () => {
  // applied on the 20th of November: 31 days without news, long past the day to follow up
  const silent = application(null, { status: 'applied', history: [{ status: 'applied', date: '2026-11-20' }] });
  assert.equal(stats.waitingOf(silent, TODAY).level, 'lost');
  const writeTo = application(null, { status: 'applied', sentDate: '2026-12-01', history: [{ status: 'applied', date: '2026-12-01' }] });
  assert.equal(stats.waitingOf(writeTo, TODAY).level, 'write');
  const planned = { ...writeTo, next: next.readNext({ kind: 'follow_up', at: '2026-12-28' }) };
  assert.equal(stats.waitingOf(planned, TODAY).level, 'planned');
  assert.equal(stats.waitingOf(planned, TODAY).days, 20, 'the days without news are still counted');
  const todayStep = { ...writeTo, next: next.readNext({ kind: 'call', at: '2026-12-21T08:00' }) };
  assert.equal(stats.waitingOf(todayStep, TODAY).level, 'planned', 'its day has not gone by yet');
  const gone = { ...writeTo, next: next.readNext({ kind: 'call', at: '2026-12-18T10:00' }) };
  assert.equal(stats.waitingOf(gone, TODAY).level, 'write', 'once its day has gone by, it counts again');
  const list = [writeTo, planned, gone, silent];
  assert.equal(stats.waiting(list, TODAY).filter(entry => entry.level === 'write').length, 2, 'the follow-up count leaves the planned one out');
  assert.deepEqual(stats.waiting(list, TODAY).map(entry => entry.level), ['write', 'write', 'planned', 'lost']);
  assert.equal(stats.waitingOf({ ...planned, status: 'offer' }, TODAY), null, 'an offer waits for nothing, step or not');
});

test('an interview that was called off: its new date is awaited until something takes its place, and it counts in no figure', () => {
  const stored = { id: 'c1', empresa: 'Acme', estado: 'entrevista', fecha: '2026-11-20', historial: [{ estado: 'aplicado', fecha: '2026-11-20' },
    { estado: 'entrevista', fecha: '2026-11-30' }, { estado: 'entrevista', fecha: '2026-12-18', step: 'call', cancelled: true, by: 'mail' }] };
  const app = model.applicationFromStored(stored);
  assert.deepEqual(model.applicationToStored(app), stored, 'written back as it was');
  assert.equal(next.awaited(app), 'call');
  assert.equal(next.awaited({ ...app, next: next.readNext({ kind: 'interview', at: '2027-01-07T10:00' }) }), '', 'there is a new date');
  assert.equal(next.awaited({ ...app, status: 'rejected' }), '');
  assert.equal(next.awaited(application(null)), '');
  assert.equal(next.awaited({ status: 'interview' }), '');
  const { interview, replied, daysToReply } = stats.journey(app);
  assert.deepEqual([interview, replied, daysToReply], [true, true, 10]);
  // a week without a new date: it is time to ask about it
  assert.equal(stats.waitingOf(app, '2026-12-24').level, 'ok');
  assert.equal(stats.waitingOf(app, '2026-12-25').level, 'write');
  // the new one took place: nothing is awaited any more
  app.next = next.readNext({ kind: 'call', at: '2026-12-20T10:00' });
  model.completeNext(app, TODAY);
  assert.equal(next.awaited(app), '');
  assert.equal(model.applicationFromStored({ historial: [{ estado: 'entrevista', cancelled: true }] }).history[0].cancelled, undefined, 'only a step can be called off');
});

test('a step that was done goes into the history on its day, with the state of then, and counts in no figure', () => {
  const app = model.applicationFromStored({ id: 'd1', empresa: 'Acme', estado: 'oferta', fecha: '2026-11-20',
    historial: [{ estado: 'aplicado', fecha: '2026-11-20' }, { estado: 'entrevista', fecha: '2026-11-30' }, { estado: 'oferta', fecha: '2026-12-18' }],
    next: { kind: 'interview', at: '2026-12-14T10:00', minutes: 60, note: '' } });
  const before = stats.journey(app);
  assert.equal(model.completeNext(app, TODAY), true);
  assert.equal(app.next, null);
  assert.deepEqual(app.history.map(({ status, date, step }) => [status, date, step]), [
    ['applied', '2026-11-20', undefined], ['interview', '2026-11-30', undefined], ['interview', '2026-12-14', 'interview'], ['offer', '2026-12-18', undefined]]);
  const after = stats.journey(app);
  assert.deepEqual([after.replied, after.interview, after.offer, after.daysToReply], [before.replied, before.interview, before.offer, before.daysToReply]);
  assert.equal(model.completeNext(app, TODAY), false, 'nothing to complete any more');
  const stored = model.applicationToStored(app);
  assert.deepEqual(stored.historial[2], { estado: 'entrevista', fecha: '2026-12-14', step: 'interview' });
  assert.equal('next' in stored, false, 'the step is gone from what is stored');
  assert.deepEqual(model.applicationFromStored(stored).history[2].step, 'interview', 'and it is read back');
  const early = model.applicationFromStored({ id: 'd2', empresa: 'Acme', estado: 'entrevista', next: { kind: 'call', at: '2026-12-30' } });
  model.completeNext(early, TODAY);
  assert.deepEqual(early.history.at(-1), { status: 'interview', date: TODAY, step: 'call' }, 'done before its day: dated today');
});
