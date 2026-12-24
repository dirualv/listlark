import test from 'node:test';
import assert from 'node:assert/strict';
import { addDays, dayFromNumber, dayNumber, daysBetween, isDay, localDay, mondayOf, toDate, today, weekOffset, weekdayIndex } from '../../web/js/dates.js';

test('a day is a text like 2031-03-04, and nothing else', () => {
  for (const day of ['2031-03-04', '2024-02-29', '1999-12-31']) assert.ok(isDay(day), day);
  for (const not of ['', null, undefined, '2031-3-4', '04/03/2031', '2031-02-30', '2031-13-01', '2031-00-10', '2031-03-04T10:00', 20310304, 'hoy']) {
    assert.ok(!isDay(not), String(not));
    assert.ok(Number.isNaN(dayNumber(not)));
  }
});

test('adding and counting days does not depend on the clocks changing', () => {
  assert.equal(dayNumber('1970-01-01'), 0);
  assert.equal(dayFromNumber(dayNumber('2031-03-04')), '2031-03-04');
  assert.equal(addDays('2031-03-29', 2), '2031-03-31');          // the clocks change that weekend in much of Europe
  assert.equal(addDays('2031-10-25', 2), '2031-10-27');
  assert.equal(addDays('2031-12-31', 1), '2032-01-01');
  assert.equal(addDays('2032-03-01', -1), '2032-02-29');
  assert.equal(daysBetween('2031-03-28', '2031-03-31'), 3);
  assert.equal(daysBetween('2031-10-24', '2031-10-27'), 3);
  assert.equal(daysBetween('2031-03-04', '2031-03-01'), -3);
  assert.ok(Number.isNaN(daysBetween('', '2031-03-04')));
});

test('weeks start on Monday', () => {
  assert.equal(weekdayIndex('2026-12-14'), 0);     // a Monday
  assert.equal(weekdayIndex('2026-12-19'), 5);     // a Saturday
  assert.equal(weekdayIndex('2026-12-20'), 6);     // a Sunday
  assert.equal(mondayOf('2026-12-19'), '2026-12-14');
  assert.equal(mondayOf('2026-12-20'), '2026-12-14');
  assert.equal(mondayOf('2026-12-14'), '2026-12-14');
  assert.equal(mondayOf('2027-01-01'), '2026-12-28');
  assert.equal(weekOffset('2026-12-20', '2026-12-14'), 0);
  assert.equal(weekOffset('2026-12-13', '2026-12-19'), -1);
  assert.equal(weekOffset('2026-12-21', '2026-12-19'), 1);
  assert.equal(weekOffset('2026-06-22', '2026-12-19'), -25);
});

test('the day of a moment is the one of the user\'s own calendar', () => {
  assert.equal(today(new Date(2031, 2, 4, 0, 5)), '2031-03-04');
  assert.equal(today(new Date(2031, 2, 4, 23, 55)), '2031-03-04');
  assert.equal(localDay(new Date(2031, 11, 31, 23, 59)), '2031-12-31');
  assert.equal(localDay('2031-03-04T12:00:00'), '2031-03-04');
  assert.equal(localDay('not a moment'), null);
  const noon = toDate('2031-03-04');
  assert.deepEqual([noon.getFullYear(), noon.getMonth(), noon.getDate(), noon.getHours()], [2031, 2, 4, 12]);
  assert.ok(Number.isNaN(toDate('nothing').getTime()));
});
