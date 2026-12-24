// The figures of the page, on invented applications. "Today" is Saturday the 19th of December of 2026.
import test from 'node:test';
import assert from 'node:assert/strict';
import { NO_REPLY } from '../../web/js/model.js';
import * as stats from '../../web/js/stats.js';

const TODAY = '2026-12-19';
let made = 0;

// An application in memory: its state, the day it was sent, and its history as [state, day] pairs
function application(status, sentDate, steps = [], more = {}) {
  return { id: 'a' + made++, company: 'Acme', role: '', source: '', notes: '', createdAt: '', updatedAt: '', status, sentDate,
    history: steps.map(([step, date]) => ({ status: step, date })), ...more };
}

test('the journey of an application is read from its history', () => {
  const rejectedAfterInterview = application('rejected', '2026-11-02', [['applied', '2026-11-02'], ['interview', '2026-11-10'], ['rejected', '2026-11-19']]);
  assert.deepEqual(stats.journey(rejectedAfterInterview), {
    steps: [{ status: 'applied', date: '2026-11-02' }, { status: 'interview', date: '2026-11-10' }, { status: 'rejected', date: '2026-11-19' }],
    sentOn: '2026-11-02', replied: true, interview: true, offer: false, daysToReply: 8,
  });
  const waiting = stats.journey(application('applied', '2026-12-01', [['applied', '2026-12-01']]));
  assert.deepEqual([waiting.replied, waiting.interview, waiting.offer, waiting.daysToReply], [false, false, false, null]);
  const offered = stats.journey(application('offer', '2026-10-01', [['applied', '2026-10-01'], ['offer', '2026-10-20']]));
  assert.deepEqual([offered.replied, offered.interview, offered.offer, offered.daysToReply], [true, true, true, 19], 'an offer counts as having been called to an interview');
});

test('a history that lacks the state of now is completed, but the time they took is only known from dated steps', () => {
  const noHistory = stats.journey(application('interview', '2026-11-02'));
  assert.deepEqual([noHistory.steps, noHistory.replied, noHistory.interview, noHistory.daysToReply], [[{ status: 'interview', date: null }], true, true, null]);
  const jumped = stats.journey(application('rejected', '2026-11-02', [['applied', '2026-11-02']]));
  assert.deepEqual([jumped.replied, jumped.daysToReply], [true, null], 'it is rejected, but nobody noted when');
  const startedLate = stats.journey(application('interview', '2026-11-02', [['interview', '2026-11-12']]));
  assert.equal(startedLate.daysToReply, null, 'applying was not noted down: no way to tell');
  const backwards = stats.journey(application('rejected', '2026-11-10', [['applied', '2026-11-10'], ['rejected', '2026-11-05']]));
  assert.equal(backwards.daysToReply, null, 'an answer dated before it was sent is not a time');
});

test('"no reply" counts as closed, not as an answer, and a state the page does not know as sent', () => {
  const silent = application('rejected', '2026-06-01', [['something else', '2026-05-28'], [NO_REPLY, '2026-08-01']]);
  const path = stats.journey(silent);
  assert.deepEqual(path.steps.map(step => step.status), ['applied', NO_REPLY]);
  assert.deepEqual([path.replied, path.interview, path.daysToReply], [false, false, null]);
  const odd = stats.journey(application('interview', '', [['something else', '2026-05-28'], ['interview', '2026-06-03']]));
  assert.deepEqual([odd.steps.map(step => step.status), odd.sentOn, odd.daysToReply], [['applied', 'interview'], '2026-05-28', 6]);
});

test('the day it was sent: the one noted, else the first step after saving it, else the day it was created', () => {
  assert.equal(stats.journey(application('applied', '2026-12-01', [['applied', '2026-11-30']])).sentOn, '2026-12-01');
  assert.equal(stats.journey(application('applied', '', [['saved', '2026-11-20'], ['applied', '2026-11-30']])).sentOn, '2026-11-30');
  assert.equal(stats.journey(application('applied', '', [], { createdAt: '2026-11-25T12:00:00' })).sentOn, '2026-11-25');
  assert.equal(stats.journey(application('applied', '')).sentOn, null);
  assert.equal(stats.journey(application('applied', 'not a day')).sentOn, null);
  const afterSaving = stats.journey(application('interview', '2026-11-30', [['saved', '2026-11-20'], ['applied', '2026-11-30'], ['interview', '2026-12-05']]));
  assert.equal(afterSaving.daysToReply, 5, 'the time saved for later is not waiting time');
});

test('what is only saved for later is in no figure', () => {
  const list = [application('saved', '', [['saved', '2026-12-18']]), application('applied', '2026-12-18', [['applied', '2026-12-18']])];
  assert.equal(stats.sentEntries(list).length, 1);
  const totals = stats.figures(list, TODAY);
  assert.deepEqual([totals.total, totals.sent, totals.byStatus.saved, totals.active, totals.thisWeek], [2, 1, 1, 1, 1]);
  assert.equal(stats.waitingOf(list[0], TODAY), null);
});

test('when to follow up: the thresholds of each state', () => {
  assert.deepEqual(stats.FOLLOW_UP, { applied: { write: 14, lost: 30 }, interview: { write: 7, lost: 21 } });
  assert.deepEqual([0, 13, 14, 29, 30, 90].map(days => stats.followUpLevel('applied', days)), ['ok', 'ok', 'write', 'write', 'lost', 'lost']);
  assert.deepEqual([0, 6, 7, 20, 21].map(days => stats.followUpLevel('interview', days)), ['ok', 'ok', 'write', 'write', 'lost']);
  assert.equal(stats.followUpLevel('applied', null), 'ok', 'no date: nothing to say');
  for (const status of ['saved', 'offer', 'rejected']) assert.equal(stats.followUpLevel(status, 99), null);
});

test('the last news: since it was sent or, in interviews, the last thing noted about it', () => {
  const applied = application('applied', '2026-12-01', [['applied', '2026-12-01']], { updatedAt: '2026-12-15T10:00:00' });
  assert.deepEqual(stats.waitingOf(applied, TODAY), { since: '2026-12-01', days: 18, level: 'write' }, 'a note on an application that is only sent is not news');
  const interview = application('interview', '2026-11-01', [['applied', '2026-11-01'], ['interview', '2026-11-20']]);
  assert.deepEqual(stats.waitingOf(interview, TODAY), { since: '2026-11-20', days: 29, level: 'lost' });
  const noted = { ...interview, updatedAt: '2026-12-16T09:00:00' };
  assert.deepEqual(stats.waitingOf(noted, TODAY), { since: '2026-12-16', days: 3, level: 'ok' }, 'another round was noted on the card');
  assert.deepEqual(stats.waitingOf(application('applied', '', []), TODAY), { since: null, days: null, level: 'ok' });
  assert.equal(stats.waitingOf(application('applied', '2026-12-25', [['applied', '2026-12-25']]), TODAY).days, 0, 'a day in the future is today');
});

test('waiting for news: what to act on first', () => {
  const list = [
    application('applied', '2026-12-18', [['applied', '2026-12-18']], { company: 'fresh' }),
    application('applied', '2026-11-01', [['applied', '2026-11-01']], { company: 'lost' }),
    application('applied', '2026-12-03', [['applied', '2026-12-03']], { company: 'write 16' }),
    application('interview', '2026-11-20', [['applied', '2026-11-20'], ['interview', '2026-12-10']], { company: 'interview, write 9' }),
    application('applied', '2026-11-25', [['applied', '2026-11-25']], { company: 'write 24' }),
    application('interview', '2026-12-01', [['applied', '2026-12-01'], ['interview', '2026-12-17']], { company: 'interview, fresh' }),
    application('rejected', '2026-10-01', [['applied', '2026-10-01'], ['rejected', '2026-10-09']], { company: 'closed' }),
    application('offer', '2026-10-01', [['applied', '2026-10-01'], ['offer', '2026-11-09']], { company: 'offer' }),
    application('saved', '', [['saved', '2026-12-10']], { company: 'saved' }),
  ];
  assert.deepEqual(stats.waiting(list, TODAY).map(entry => [entry.application.company, entry.days, entry.level]), [
    ['interview, write 9', 9, 'write'], ['write 24', 24, 'write'], ['write 16', 16, 'write'],
    ['interview, fresh', 2, 'ok'], ['fresh', 1, 'ok'], ['lost', 48, 'lost'],
  ]);
});

test('the most recent applications: by the day they were sent, whatever their state; the saved ones, by the day they were saved', () => {
  const list = [
    application('applied', '2026-12-03', [['applied', '2026-12-03']], { company: 'long ago' }),
    application('offer', '2026-12-17', [['applied', '2026-12-17'], ['offer', '2026-12-19']], { company: 'offer' }),
    application('rejected', '2026-12-17', [['applied', '2026-12-17'], ['rejected', '2026-12-18']], { company: 'rejected, same day' }),
    application('saved', '', [['saved', '2026-12-18']], { company: 'saved' }),
    application('applied', '', [], { company: 'no day' }),
    application('applied', '2026-12-19', [['applied', '2026-12-19']], { company: 'today' }),
  ];
  const before = list.map(each => each.company);
  assert.deepEqual(stats.recent(list).map(each => each.company), ['today', 'saved', 'offer', 'rejected, same day', 'long ago', 'no day']);
  assert.deepEqual(list.map(each => each.company), before, 'the list of the page keeps its own order');
});

// Sent over nine weeks: enough for every figure to mean something
const SAMPLE = [
  application('rejected', '2026-10-19', [['applied', '2026-10-19'], ['rejected', '2026-10-23']], { source: 'LinkedIn' }),                                // 4 days
  application('rejected', '2026-10-20', [['applied', '2026-10-20'], ['interview', '2026-10-30'], ['rejected', '2026-11-12']], { source: 'linkedin' }),   // 10
  application('applied', '2026-11-03', [['applied', '2026-11-03']], { source: 'Web de la empresa' }),
  application('offer', '2026-11-04', [['applied', '2026-11-04'], ['interview', '2026-11-10'], ['offer', '2026-12-01']], { source: 'Referido' }),         // 6
  application('interview', '2026-11-30', [['applied', '2026-11-30'], ['interview', '2026-12-08']], { source: 'LinkedIn' }),                             // 8
  application('applied', '2026-12-07', [['applied', '2026-12-07']], { source: '' }),
  application('applied', '2026-12-09', [['applied', '2026-12-09']], { source: 'Web de la empresa' }),
  application('applied', '2026-12-14', [['applied', '2026-12-14']], { source: 'LinkedIn' }),
  application('applied', '2026-12-14', [['applied', '2026-12-14']], { source: 'Web de la empresa' }),
  application('rejected', '2026-12-16', [['applied', '2026-12-16']], { source: 'Otra bolsa' }),          // rejected, nobody noted when
  application('saved', '', [['saved', '2026-12-18']], { source: 'LinkedIn' }),
];

test('the figures of the strips', () => {
  const totals = stats.figures(SAMPLE, TODAY);
  assert.deepEqual({ ...totals, entries: totals.entries.length }, {
    entries: 10, total: 11, sent: 10, replied: 5, interviews: 3, offers: 1, medianDays: 7, timedReplies: 4,
    byStatus: { saved: 1, applied: 5, interview: 1, offer: 1, rejected: 3 }, thisWeek: 3, active: 7, firstSent: '2026-10-19', lastSent: '2026-12-16',
  });
  assert.deepEqual(stats.funnel(totals), [{ stage: 'sent', count: 10 }, { stage: 'replied', count: 5 }, { stage: 'interview', count: 3 }, { stage: 'offer', count: 1 }]);
  const none = stats.figures([], TODAY);
  assert.deepEqual([none.sent, none.medianDays, none.firstSent, none.lastSent, none.active], [0, null, null, null, 0]);
});

test('the median', () => {
  assert.equal(stats.median([]), null);
  assert.equal(stats.median([9]), 9);
  assert.equal(stats.median([10, 4, 6]), 6);
  assert.equal(stats.median([10, 4, 6, 8]), 7);
});

test('weeks, counted from Monday', () => {
  const entries = stats.sentEntries(SAMPLE), weekList = stats.weeks(entries, TODAY, 10);
  assert.deepEqual(weekList.map(week => week.offset), [-9, -8, -7, -6, -5, -4, -3, -2, -1, 0]);
  assert.deepEqual([weekList[0].monday, weekList.at(-2).monday, weekList.at(-1).monday], ['2026-10-12', '2026-12-07', '2026-12-14']);
  assert.deepEqual(weekList.map(week => week.sent), [0, 2, 0, 2, 0, 0, 0, 1, 2, 3]);
  assert.deepEqual(weekList.map(week => week.interviews), [0, 1, 0, 1, 0, 0, 0, 1, 0, 0]);
  assert.equal(stats.weeks(entries, TODAY, 2).reduce((sum, week) => sum + week.sent, 0), 5, 'what was sent before the first week shown is left out');
  // the mean: of the weeks that are over, since the first application (8 weeks: 2 0 2 0 0 0 1 2)
  assert.equal(stats.weeklyMean(weekList, '2026-10-19', TODAY), 7 / 8);
  assert.equal(stats.weeklyMean(stats.weeks(entries, TODAY, 3), '2026-10-19', TODAY), 1.5, 'only the weeks shown');
  assert.equal(stats.weeklyMean(weekList, null, TODAY), null);
  assert.equal(stats.weeklyMean(weekList, '2026-12-15', TODAY), null, 'it all started this week: no week is over yet');
});

test('the streak: weeks in a row meeting the goal', () => {
  const entries = stats.sentEntries(SAMPLE);
  assert.equal(stats.streak(entries, TODAY, 2), 2, 'this week (3) and the one before (2)');
  assert.equal(stats.streak(entries, TODAY, 3), 1, 'only this week');
  assert.equal(stats.streak(entries, TODAY, 4), 0);
  assert.equal(stats.streak(entries, TODAY, 1), 3, 'this week and the two before it: the one before those had none');
  const lastWeeks = [application('applied', '2026-12-08', [['applied', '2026-12-08']]), application('applied', '2026-12-02', [['applied', '2026-12-02']])];
  assert.equal(stats.streak(stats.sentEntries(lastWeeks), TODAY, 1), 2, 'the week in progress has not broken it yet');
  assert.equal(stats.streak([], TODAY, 1), 0);
});

test('days left this week', () => {
  assert.deepEqual(['2026-12-14', '2026-12-18', '2026-12-19', '2026-12-20'].map(stats.daysLeftInWeek), [6, 2, 1, 0]);
});

test('the calendar of activity', () => {
  const calendar = stats.calendar(stats.sentEntries(SAMPLE), TODAY, 3);
  assert.deepEqual(calendar.weeks.map(week => week.monday), ['2026-11-30', '2026-12-07', '2026-12-14']);
  assert.deepEqual(calendar.weeks.map(week => week.days.map(day => day.count)), [[1, 0, 0, 0, 0, 0, 0], [1, 0, 1, 0, 0, 0, 0], [2, 0, 1, 0, 0, 0, 0]]);
  assert.deepEqual(calendar.weeks.at(-1).days.map(day => day.future), [false, false, false, false, false, false, true], 'Sunday has not come yet');
  assert.deepEqual(calendar.weeks.at(-1).days.at(-1).day, '2026-12-20');
  assert.deepEqual(calendar.perDay.slice(0, 3), [['2026-12-16', 1], ['2026-12-14', 2], ['2026-12-09', 1]], 'newest first, whatever the weeks shown');
  assert.equal(calendar.perDay.length, 9);
});

test('by source: the same source however it is written, and the ones without at the end', () => {
  const sources = stats.bySource(stats.sentEntries(SAMPLE));
  assert.equal(sources.named, true);
  assert.deepEqual(sources.rows, [
    { kind: 'source', name: 'LinkedIn', sent: 4, replied: 3, interviews: 2 },
    { kind: 'source', name: 'Web de la empresa', sent: 3, replied: 0, interviews: 0 },
    { kind: 'source', name: 'Otra bolsa', sent: 1, replied: 1, interviews: 0 },
    { kind: 'source', name: 'Referido', sent: 1, replied: 1, interviews: 1 },
    { kind: 'none', name: '', sent: 1, replied: 0, interviews: 0 },
  ]);
  assert.deepEqual(stats.bySource(stats.sentEntries([application('applied', '2026-12-01')])), { rows: [], named: false }, 'no source noted anywhere: nothing to compare');
});

test('by source: the least used ones are put together', () => {
  const list = ['A', 'A', 'A', 'B', 'B', 'C', 'C', 'D', 'E', 'F', 'G', 'H'].map(source => application('applied', '2026-12-01', [['applied', '2026-12-01']], { source }));
  const rows = stats.bySource(stats.sentEntries(list)).rows;
  assert.deepEqual(rows.map(row => [row.kind, row.name, row.sent]), [['source', 'A', 3], ['source', 'B', 2], ['source', 'C', 2], ['source', 'D', 1], ['source', 'E', 1], ['others', '', 3]]);
  assert.equal(rows.at(-1).count, 3);
  const six = stats.bySource(stats.sentEntries(list.slice(0, 10))).rows;
  assert.deepEqual(six.map(row => row.name), ['A', 'B', 'C', 'D', 'E', 'F'], 'six fit as they are');
});

test('the top of a chart is a round number', () => {
  assert.deepEqual([0, 1, 2, 3, 5, 7, 12, 13, 21, 100, 101, 250].map(stats.scaleTop), [2, 2, 2, 4, 6, 8, 12, 16, 30, 100, 120, 260]);
});
