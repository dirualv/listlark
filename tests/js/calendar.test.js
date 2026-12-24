// The next steps as a calendar file (RFC 5545), on invented applications: line endings, folding at 75 octets without
// cutting a character, escaping of texts, a UID that stays the same, a day with or without a time, the reminder.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as calendar from '../../web/js/calendar.js';
import { readNext } from '../../web/js/nextstep.js';

const NOW = Date.UTC(2026, 11, 21, 8, 5, 9);        // 2026-12-21 08:05:09 UTC
const octets = text => Buffer.byteLength(text, 'utf8');

function application(step, more = {}) {
  return { id: 'app-1', company: 'Acme', role: 'Product Manager', link: 'https://careers.example.com/jobs/42', next: readNext(step), ...more };
}

/** The content lines of a file, unfolded, as a reader of the standard sees them. */
function unfold(text) {
  return text.replace(/\r\n[ \t]/g, '').split('\r\n').slice(0, -1);
}

/** { NAME: [value, …] } of the lines of one component (parameters kept with the name, "DTSTART;VALUE=DATE"). */
function properties(lines) {
  const found = {};
  for (const line of lines) {
    const colon = line.indexOf(':');
    (found[line.slice(0, colon)] ||= []).push(line.slice(colon + 1));
  }
  return found;
}

/** Read a TEXT value back: what escapeText wrote. */
function unescape(value) {
  return value.replace(/\\([\\;,nN])/g, (_, c) => (c === 'n' || c === 'N' ? '\n' : c));
}

test('lines end in CRLF, and none is longer than 75 octets: longer ones are folded, never inside a character', () => {
  const plain = 'DESCRIPTION:' + 'a'.repeat(200);
  const folded = calendar.fold(plain);
  for (const line of folded.split('\r\n')) assert.ok(octets(line) <= 75, `${octets(line)} octets`);
  assert.equal(folded.split('\r\n')[0].length, 75, 'the first line takes all 75');
  assert.ok(folded.split('\r\n').slice(1).every(line => line.startsWith(' ')), 'continuation lines start with a space');
  assert.equal(folded.replace(/\r\n /g, ''), plain, 'unfolding gives the line back');
  const wide = 'SUMMARY:' + 'Entrevista técnica · 面接 · 🙂 '.repeat(8);
  const parts = calendar.fold(wide).split('\r\n');
  for (const line of parts) {
    assert.ok(octets(line) <= 75, `${octets(line)} octets`);
    assert.equal(Buffer.from(line, 'utf8').toString('utf8'), line, 'no character is cut in two');
    assert.ok(!/[\ud800-\udbff]$/.test(line), 'no half of a pair of surrogates at the end');
  }
  assert.equal(calendar.fold(wide).replace(/\r\n /g, ''), wide);
  assert.equal(calendar.fold('SHORT:line'), 'SHORT:line', 'a short line stays whole');
  assert.equal(calendar.fold('X:' + 'a'.repeat(73)), 'X:' + 'a'.repeat(73), 'exactly 75 octets: not folded');
});

test('texts are escaped: backslash, semicolon, comma and line breaks; control characters are left out', () => {
  assert.equal(calendar.escapeText('a\\b;c,d\ne\r\nf\rg'), 'a\\\\b\\;c\\,d\\ne\\nf\\ng');
  assert.equal(calendar.escapeText('bell\x07 tab\t ok: 10:00'), 'bell tab\t ok: 10:00', 'a colon needs nothing; a tab may stay');
  assert.equal(calendar.escapeText(null), '');
  assert.equal(unescape(calendar.escapeText('Ask about \\N; pay, team\nand more')), 'Ask about \\N; pay, team\nand more', 'and it reads back as it was');
});

test('a step with a time: floating local time, its length, a reminder 30 minutes before', () => {
  const text = calendar.calendarText([calendar.stepEvent(application({ kind: 'interview', at: '2026-12-23T10:00', minutes: 45, note: 'Second round' }), 'Interview')], { now: NOW });
  assert.ok(text.endsWith('\r\n'));
  assert.doesNotMatch(text.replace(/\r\n/g, ''), /[\r\n]/, 'no bare CR or LF anywhere');
  const lines = unfold(text);
  assert.deepEqual(lines.slice(0, 5), ['BEGIN:VCALENDAR', 'VERSION:2.0', `PRODID:${calendar.PRODUCT}`, 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH']);
  assert.equal(lines.at(-1), 'END:VCALENDAR');
  const event = lines.slice(lines.indexOf('BEGIN:VEVENT') + 1, lines.indexOf('END:VEVENT'));
  const alarm = event.slice(event.indexOf('BEGIN:VALARM') + 1, event.indexOf('END:VALARM'));
  const found = properties(event.filter(line => !alarm.includes(line) && !/VALARM$/.test(line)));
  assert.deepEqual(found.UID, ['app-1-2026-12-23T10:00@listlark.local']);
  assert.deepEqual(found.DTSTAMP, ['20261221T080509Z'], 'the moment it was made, in UTC');
  assert.deepEqual(found.DTSTART, ['20261223T100000'], 'no Z and no zone: 10:00 wherever the calendar is');
  assert.deepEqual(found.DTEND, ['20261223T104500']);
  assert.deepEqual(found.SUMMARY, ['Interview · Product Manager · Acme']);
  assert.deepEqual(found.DESCRIPTION.map(unescape), ['Second round\nhttps://careers.example.com/jobs/42']);
  assert.deepEqual(found.URL, ['https://careers.example.com/jobs/42']);
  assert.deepEqual(properties(alarm), { ACTION: ['DISPLAY'], DESCRIPTION: ['Interview · Product Manager · Acme'], TRIGGER: ['-PT30M'] });
});

test('a step of a whole day: DATE values, the next day as its end, and no reminder', () => {
  const text = calendar.calendarText([calendar.stepEvent(application({ kind: 'follow_up', at: '2026-12-31' }, { link: '' }), 'Follow-up')], { now: NOW });
  const found = properties(unfold(text));
  assert.deepEqual(found['DTSTART;VALUE=DATE'], ['20261231']);
  assert.deepEqual(found['DTEND;VALUE=DATE'], ['20270101'], 'across the end of the year');
  assert.equal(found.DTSTART, undefined);
  assert.equal(found.TRIGGER, undefined);
  assert.equal(found.URL, undefined, 'no link, no URL');
  assert.equal(found.DESCRIPTION, undefined, 'no note and no link: no description');
  assert.doesNotMatch(text, /VALARM/);
});

test('a step with a time and no length lasts an hour; one late at night ends the next day', () => {
  const event = at => calendar.stepEvent(application({ kind: 'call', at }), 'Call');
  const found = properties(unfold(calendar.calendarText([event('2026-12-23T23:30')], { now: NOW })));
  assert.deepEqual([found.DTSTART[0], found.DTEND[0]], ['20261223T233000', '20261224T003000']);
  assert.equal(calendar.floatingTime('2026-12-31', '23:00', 90), '20270101T003000');
  assert.equal(calendar.floatingTime('2028-02-28', '12:00', 24 * 60), '20280229T120000', 'a leap year');
});

test('the UID stays the same for the same application and step, and changes with the day or the application', () => {
  const one = application({ kind: 'interview', at: '2026-12-23T10:00' });
  assert.equal(calendar.stepUid(one), calendar.stepUid({ ...one, company: 'Renamed', next: { ...one.next, note: 'changed' } }), 'what it says does not change it');
  assert.notEqual(calendar.stepUid(one), calendar.stepUid({ ...one, next: { ...one.next, at: '2026-12-24T10:00' } }));
  assert.notEqual(calendar.stepUid(one), calendar.stepUid({ ...one, id: 'app-2' }));
  const odd = calendar.calendarText([calendar.stepEvent(application({ kind: 'call', at: '2026-12-23' }, { id: 'old;id,1' }), 'Call')], { now: NOW });
  assert.match(odd, /\r\nUID:old\\;id\\,1-2026-12-23@listlark\.local\r\n/, 'an id the page did not make is escaped as a text');
  const twice = [calendar.calendarText([calendar.stepEvent(one, 'Interview')], { now: NOW }), calendar.calendarText([calendar.stepEvent(one, 'Interview')], { now: NOW + 3600000 })];
  assert.equal(twice[0].match(/UID:.*/)[0], twice[1].match(/UID:.*/)[0], 'made again later: the same UID');
});

test('several steps in one file, and words that need escaping in their titles', () => {
  const list = [
    application({ kind: 'interview', at: '2026-12-23T10:00' }, { id: 'a', company: 'Acme, Inc.', role: 'Lead; Platform' }),
    application({ kind: 'test', at: '2026-12-24' }, { id: 'b', company: 'Globex', role: '' }),
  ];
  const lines = unfold(calendar.calendarText(list.map(app => calendar.stepEvent(app, app.next.kind === 'test' ? 'Test' : 'Interview')), { now: NOW }));
  assert.equal(lines.filter(line => line === 'BEGIN:VEVENT').length, 2);
  assert.equal(lines.filter(line => line === 'BEGIN:VALARM').length, 1, 'only the one with a time reminds');
  const summaries = lines.filter(line => line.startsWith('SUMMARY:')).map(line => unescape(line.slice(8)));
  assert.deepEqual(summaries, ['Interview · Lead; Platform · Acme, Inc.', 'Test · Globex'], 'a missing role is left out');
  assert.ok(lines.includes('SUMMARY:Interview · Lead\\; Platform · Acme\\, Inc.'));
  assert.deepEqual(unfold(calendar.calendarText([], { now: NOW })), ['BEGIN:VCALENDAR', 'VERSION:2.0', `PRODID:${calendar.PRODUCT}`, 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH', 'END:VCALENDAR']);
});

test('only web addresses go in URL, written whole; a link without its https is made whole', () => {
  assert.equal(calendar.webAddress('careers.example.com/jobs/1 '), 'https://careers.example.com/jobs/1');
  assert.equal(calendar.webAddress('https://example.com/a b'), 'https://example.com/a%20b', 'no spaces');
  for (const link of ['', 'javascript:alert(1)', 'mailto:a@example.com', 'ftp://example.com/x', 'not a link at all\n']) assert.equal(calendar.webAddress(link), '', link);
  const event = calendar.stepEvent(application({ kind: 'call', at: '2026-12-23' }, { link: 'javascript:alert(1)' }), 'Call');
  assert.equal(event.url, '');
  assert.equal(event.description, '');
});

test('a long note is folded, and reads back whole', () => {
  const note = 'Ask about the team, the roadmap; the budget\\headcount — and bring the portfolio (Ñandú, Zürich, 東京).';
  const text = calendar.calendarText([calendar.stepEvent(application({ kind: 'interview', at: '2026-12-23T10:00', note }, { link: '' }), 'Entrevista')], { now: NOW });
  for (const line of text.split('\r\n')) assert.ok(octets(line) <= 75, line);
  const description = unfold(text).find(line => line.startsWith('DESCRIPTION:') && !line.includes('Entrevista ·'));
  assert.equal(unescape(description.slice(12)), note.replace(/\s+/g, ' '));
});

test('the name of the file: plain letters and digits', () => {
  assert.equal(calendar.fileName('Acme Pañales, S.L.', '2026-12-23'), 'listlark-acme-panales-s-l-2026-12-23.ics');
  assert.equal(calendar.fileName('東京', '2026-12-23'), 'listlark-2026-12-23.ics');
  assert.equal(calendar.fileName(''), 'listlark.ics');
});
