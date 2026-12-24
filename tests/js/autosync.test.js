// The automatic sync as the page works with it: its settings read with care and checked before they are sent, the
// times added and taken away, and what the page makes of the last run. Every value here is invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as auto from '../../web/js/autosync.js';
import { readSettings } from '../../web/js/settingsmodel.js';

const SERVER = {
  enabled: true, times: ['18:30', '08:00'], days: 'weekdays', sources: 'all', apify_monthly_cap: 3.25, notify: false, notify_min_fit: 80,
  last_run: { at: '2026-12-21T08:00:04+01:00', trigger: 'schedule', new: 12, good: 3, skipped_paid: null, error: null },
  next_run: '2026-12-21T18:30:00+01:00', how: 'service', notifications: 'system',
};

test('the settings of the server are read with care', () => {
  assert.deepEqual(auto.readSchedule(SERVER), { ...SERVER, times: ['08:00', '18:30'] }, 'the times in order');
  assert.equal(auto.readSchedule(undefined), null, 'the server has not said it');
  assert.equal(auto.readSchedule('on'), null);
  const odd = auto.readSchedule({ enabled: 'yes', times: ['8:00', '25:00', '08:00', 'x', '09:15', '10:00', '11:00', '12:00'], days: 'sundays', sources: 'paid',
    apify_monthly_cap: '4', notify: null, notify_min_fit: 101, last_run: { at: 'yesterday' }, next_run: 'soon', how: 'cron', notifications: 'growl' });
  assert.deepEqual(odd, { enabled: false, times: ['08:00', '09:15', '10:00', '11:00'], days: 'every_day', sources: 'free', apify_monthly_cap: 4.5,
    notify: true, notify_min_fit: 70, last_run: null, next_run: null, how: 'unavailable', notifications: 'none' });
  assert.deepEqual(auto.readSchedule({}).times, ['08:00'], 'never without a time');
  assert.equal(readSettings({ schedule: SERVER }).schedule.how, 'service', 'part of the settings of the server');
  assert.equal(readSettings({}).schedule, null);
});

test('the last run is read with care', () => {
  assert.deepEqual(auto.readRun({ at: '2026-12-21T08:00:00Z', trigger: 'schedule', new: -1, good: 2.5, skipped_paid: 'cap', error: 'no_roles' }),
    { at: '2026-12-21T08:00:00Z', trigger: 'schedule', new: 0, good: null, skipped_paid: 'cap', error: { code: 'no_roles', params: {} } });
  assert.equal(auto.readRun({ at: '2026-12-21T08:00:00Z', skipped_paid: 'because' }).skipped_paid, null);
  assert.equal(auto.readRun({ at: '2026-12-21T08:00:00Z', error: '' }).error, null);
  assert.equal(auto.readRun({ new: 3 }), null, 'without a moment it is no run');
  assert.equal(auto.readRun(null), null);
});

test('times are cleaned, added (at most four, each once) and taken away (never the last)', () => {
  assert.deepEqual(auto.cleanTimes(['9:05', '08:00:00', ' 18:30 ', '08:00', '7.30', '24:00', 7]), ['08:00', '09:05', '18:30']);
  assert.deepEqual(auto.addTime(['08:00'], '13:30'), { times: ['08:00', '13:30'], added: true, reason: null });
  assert.deepEqual(auto.addTime(['08:00', '13:30'], '7:00'), { times: ['07:00', '08:00', '13:30'], added: true, reason: null }, 'kept in order');
  assert.deepEqual(auto.addTime(['08:00'], '08:00'), { times: ['08:00'], added: false, reason: 'repeated' });
  assert.deepEqual(auto.addTime(['08:00'], ''), { times: ['08:00'], added: false, reason: 'invalid' });
  assert.deepEqual(auto.addTime(['08:00', '10:00', '12:00', '14:00'], '16:00').reason, 'full');
  assert.deepEqual(auto.removeTime(['08:00', '13:30'], '08:00'), ['13:30']);
  assert.deepEqual(auto.removeTime(['13:30'], '13:30'), ['13:30'], 'there is always one');
});

test('the form is checked before it is sent, and says the field as the server names it', () => {
  const good = auto.scheduleRequest(auto.readSchedule(SERVER));
  assert.deepEqual(good, { enabled: true, times: ['08:00', '18:30'], days: 'weekdays', sources: 'all', apify_monthly_cap: 3.25, notify: false, notify_min_fit: 80 },
    'only what can be written');
  assert.deepEqual(auto.validateSchedule(good), { value: good, error: null });
  assert.deepEqual(auto.validateSchedule({ ...good, times: ['18:30', '08:00'] }).value.times, ['08:00', '18:30'], 'sent in order');
  const wrong = (changes, field, code) => assert.deepEqual(auto.validateSchedule({ ...good, ...changes }), { value: null, error: { field, code } }, JSON.stringify(changes));
  wrong({ times: [] }, 'times', 'times_none');
  wrong({ times: ['06:00', '08:00', '10:00', '12:00', '14:00'] }, 'times', 'times_too_many');
  wrong({ times: ['08:00', '8:30'] }, 'times[1]', 'time_invalid');
  wrong({ times: ['08:00', '09:00', '08:00'] }, 'times[2]', 'time_repeated');
  wrong({ days: 'weekends' }, 'days', 'invalid');
  wrong({ sources: 'paid' }, 'sources', 'invalid');
  wrong({ apify_monthly_cap: -1 }, 'apify_monthly_cap', 'cap_invalid');
  wrong({ apify_monthly_cap: auto.MAX_CAP + 1 }, 'apify_monthly_cap', 'cap_invalid');
  wrong({ apify_monthly_cap: '4.5' }, 'apify_monthly_cap', 'cap_invalid');
  wrong({ apify_monthly_cap: NaN }, 'apify_monthly_cap', 'cap_invalid');
  wrong({ notify_min_fit: 70.5 }, 'notify_min_fit', 'fit_invalid');
  wrong({ notify_min_fit: 120 }, 'notify_min_fit', 'fit_invalid');
  wrong({ enabled: 'yes' }, 'enabled', 'invalid');
  wrong({ notify: 1 }, 'notify', 'invalid');
  assert.equal(auto.validateSchedule({ ...good, apify_monthly_cap: 0 }).error, null, 'no money at all is a cap too');
  assert.equal(auto.validateSchedule(null).error.field, 'enabled');
  assert.deepEqual(['schedule.times[2]', 'schedule.apify_monthly_cap', 'notify_min_fit', 'schedule.last_run', 'search.max_age_hours', '', null].map(auto.refusedField),
    ['times', 'apify_monthly_cap', 'notify_min_fit', '', '', '', ''], 'what a refusal of the server names');
});

test('a cap as typed: dollars with at most two decimals', () => {
  assert.equal(auto.readCap('4,5'), 4.5);
  assert.equal(auto.readCap(' 10 '), 10);
  assert.equal(auto.readCap('$ 3.75'), 3.75);
  assert.equal(auto.readCap('2.5 USD'), 2.5);
  assert.equal(auto.readCap(1.239), 1.24);
  for (const typed of ['', 'free', '-1', '1.234', '1,2,3', null]) assert.equal(auto.readCap(typed), null, String(typed));
});

test('a run the user has not been told about', () => {
  const run = auto.readRun(SERVER.last_run);
  assert.equal(auto.unseenRun(run, ''), true);
  assert.equal(auto.unseenRun(run, '2026-12-20T18:30:00+01:00'), true, 'the one seen is older');
  assert.equal(auto.unseenRun(run, run.at), false);
  assert.equal(auto.unseenRun(run, '2026-12-21T07:00:04Z'), false, 'the same moment, written in UTC');
  assert.equal(auto.unseenRun(null, ''), false);
  assert.equal(auto.unseenRun({ ...run, trigger: 'page' }, ''), false, 'only the automatic ones');
});

test('the offers a run brought: the new ones, when the offers on screen are the ones of that run', () => {
  const run = auto.readRun(SERVER.last_run);
  const offers = [{ id: 'a', is_new: true, also_at: [{ id: 'a2' }] }, { id: 'b', is_new: false, also_at: [] }, { id: 'c', is_new: true }];
  assert.deepEqual(auto.runOfferIds(offers, run, run.at), ['a', 'a2', 'c'], 'the offers it stored carry its moment');
  assert.deepEqual(auto.runOfferIds(offers, run, '2026-12-21T07:00:05Z'), ['a', 'a2', 'c'], 'the same moment in UTC, a second apart');
  assert.equal(auto.runOfferIds(offers, run, '2026-12-21T09:15:00+01:00'), null, 'a sync after it has written the offers since');
  assert.equal(auto.runOfferIds(offers, run, '2026-12-20T18:30:00+01:00'), null, 'the offers on screen are older than the run');
  assert.equal(auto.runOfferIds(offers, run, null), null);
  assert.deepEqual(auto.runOfferIds(offers, { ...run, new: 0 }, '2026-12-21T08:00:05+01:00'), [], 'nothing new');
  assert.deepEqual(auto.runOfferIds(offers, { ...run, error: { code: 'no_roles', params: {} } }, '2026-12-21T08:00:05+01:00'), [], 'a run that failed brought nothing');
});

test('what the page keeps of the last run is read with care', () => {
  assert.deepEqual(auto.readMemory(JSON.stringify({ seen: '2026-12-21T08:00:04+01:00', at: '2026-12-21T08:00:04+01:00', ids: ['a', 7, '', 'b'] })),
    { seen: '2026-12-21T08:00:04+01:00', at: '2026-12-21T08:00:04+01:00', ids: ['a', 'b'] });
  for (const saved of [null, '', 'not json', '[]', '{"seen": "never"}']) assert.deepEqual(auto.readMemory(saved), { seen: '', at: '', ids: [] }, String(saved));
});

test('what the sample notice came to', () => {
  assert.equal(auto.noticeOutcome({ sent: true, channel: 'system' }), 'sent');
  assert.equal(auto.noticeOutcome({ sent: false, channel: 'system' }), 'failed', 'the system did not take it');
  assert.equal(auto.noticeOutcome({ sent: 'yes', channel: 'system' }), 'failed', 'only a true "sent" is one');
  assert.equal(auto.noticeOutcome({ sent: false, channel: 'none' }), 'none');
  assert.equal(auto.noticeOutcome(null, { status: 409, code: 'notifications_unavailable', data: {} }), 'none');
  assert.equal(auto.noticeOutcome(null, { status: 409, code: '', data: { channel: 'none' } }), 'none', 'told by what the refusal carries');
  assert.equal(auto.noticeOutcome(null, { kind: 'network', code: '', data: {} }), 'error');
  assert.equal(auto.noticeOutcome(null, { status: 404, code: 'not_found', data: {} }), 'error');
  for (const answer of [null, undefined, [], 'sent']) assert.equal(auto.noticeOutcome(answer), 'error', String(answer));
});
