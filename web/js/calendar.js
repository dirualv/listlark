// The next steps as a calendar file (.ics, RFC 5545) that any calendar app imports: one event per step. Nothing here
// touches the page or knows a word: the words of each event (what kind of step it is) come from whoever asks.
//
// What the standard asks, and how it is met:
//   - lines end in CRLF, and none is longer than 75 octets of UTF-8: a longer one is folded (CRLF and a space), never
//     in the middle of a character;
//   - in texts, "\" ";" "," and line breaks are escaped (\\ \; \, \n), and control characters are left out;
//   - every event has a UID that stays the same for the same application and step (`<id>-<at>@listlark.local`), so
//     importing the file again updates the event instead of adding another, and a DTSTAMP in UTC;
//   - a step with a time starts and ends at that wall time wherever the computer is ("floating" time, no zone): the
//     interview is at 10:00 where it takes place; a step of a whole day is a DATE, and ends the next day;
//   - a step with a time reminds 30 minutes before (VALARM).

import { addDays } from './dates.js';
import { isHttp, safeUrl } from './model.js';
import { DEFAULT_MINUTES, isTimed, stepDay, stepTime } from './nextstep.js';

export const CRLF = '\r\n';
export const MAX_OCTETS = 75;
export const ALARM_MINUTES = 30;
export const PRODUCT = '-//Listlark//Next steps//EN';
export const UID_DOMAIN = `listlark.local`;     // (not quoted as a key of the catalogue would be)

const octets = codePoint => codePoint < 0x80 ? 1 : codePoint < 0x800 ? 2 : codePoint < 0x10000 ? 3 : 4;

/** A content line folded as the standard asks: every physical line at most 75 octets (a continuation line counts its
 *  leading space), cut only between characters. */
export function fold(line) {
  const out = [];
  let current = '', size = 0;
  for (const character of line) {
    const length = octets(character.codePointAt(0));
    const room = out.length ? MAX_OCTETS - 1 : MAX_OCTETS;
    if (size + length > room) {
      out.push(current);
      current = '';
      size = 0;
    }
    current += character;
    size += length;
  }
  out.push(current);
  return out.join(CRLF + ' ');
}

/** A text as a value of type TEXT: backslash, semicolon, comma and line breaks escaped; other control characters
 *  left out. */
export function escapeText(value) {
  return String(value ?? '')
    .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, '')
    .replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,')
    .replace(/\r\n|\r|\n/g, '\\n');
}

const pad = (number, size = 2) => String(number).padStart(size, '0');

/** A moment in UTC, as DTSTAMP wants it: "20261221T091500Z". */
export function utcStamp(moment) {
  const date = new Date(moment);
  return `${date.getUTCFullYear()}${pad(date.getUTCMonth() + 1)}${pad(date.getUTCDate())}T${pad(date.getUTCHours())}${pad(date.getUTCMinutes())}${pad(date.getUTCSeconds())}Z`;
}

const basicDay = day => day.replace(/-/g, '');

/** A wall time with no zone, `minutes` after "2026-12-23" at "10:00": "20261223T110000" (it may fall on another day). */
export function floatingTime(day, time, minutes = 0) {
  const [hour, minute] = time.split(':').map(Number);
  const total = hour * 60 + minute + minutes, days = Math.floor(total / 1440), rest = total - days * 1440;
  return `${basicDay(addDays(day, days))}T${pad(Math.floor(rest / 60))}${pad(rest % 60)}00`;
}

/** An address that can go in URL: only web addresses, written whole (no spaces, no line breaks); "" otherwise. A
 *  link typed without its "https://" is made whole; one of another scheme (an e-mail address, a script…) is not a web
 *  address, and neither is one that carries a user or a password. */
export function webAddress(link) {
  const text = String(link ?? '').trim();
  if (!text || (/^[a-z][a-z0-9+.-]*:(?!\d)/i.test(text) && !isHttp(text))) return '';
  try {
    const url = new URL(safeUrl(text));
    return isHttp(url.href) && url.hostname && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}

/** The lines of one event. `event`: { uid, at, minutes, summary, description, url }; `stamp`: the DTSTAMP. */
function eventLines(event, stamp) {
  const day = event.at.slice(0, 10), timed = event.at.length > 10;
  const lines = ['BEGIN:VEVENT', `UID:${escapeText(event.uid)}`, `DTSTAMP:${stamp}`];
  if (timed) {
    const time = event.at.slice(11, 16), length = event.minutes || DEFAULT_MINUTES;
    lines.push(`DTSTART:${floatingTime(day, time)}`, `DTEND:${floatingTime(day, time, length)}`);
  } else {
    lines.push(`DTSTART;VALUE=DATE:${basicDay(day)}`, `DTEND;VALUE=DATE:${basicDay(addDays(day, 1))}`);
  }
  lines.push(`SUMMARY:${escapeText(event.summary)}`);
  if (event.description) lines.push(`DESCRIPTION:${escapeText(event.description)}`);
  const url = webAddress(event.url);
  if (url) lines.push(`URL:${url}`);
  if (timed) {
    lines.push('BEGIN:VALARM', 'ACTION:DISPLAY', `DESCRIPTION:${escapeText(event.summary)}`, `TRIGGER:-PT${ALARM_MINUTES}M`, 'END:VALARM');
  }
  lines.push('END:VEVENT');
  return lines;
}

/** The whole file for these events: text with CRLF line endings, every line folded. `now`: the moment of DTSTAMP. */
export function calendarText(events, { now = Date.now() } = {}) {
  const stamp = utcStamp(now);
  const lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', `PRODID:${PRODUCT}`, 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH',
    ...events.flatMap(event => eventLines(event, stamp)), 'END:VCALENDAR'];
  return lines.map(fold).join(CRLF) + CRLF;
}

const oneLine = value => String(value ?? '').replace(/\s+/g, ' ').trim();

/** The UID of an application's step: the same every time for the same application and the same day and time. */
export function stepUid(application) {
  return `${application.id}-${application.next.at}@${UID_DOMAIN}`;
}

/** The event of an application's next step. `kindName`: what the step is called in the language of the page
 *  ("Interview"). Its title is "Interview · <role> · <company>" (without what is missing); its description, the
 *  note and the link of the posting. */
export function stepEvent(application, kindName) {
  const next = application.next, url = webAddress(application.link);
  return {
    uid: stepUid(application),
    at: isTimed(next) ? `${stepDay(next)}T${stepTime(next)}` : stepDay(next),
    minutes: next.minutes,
    summary: [kindName, application.role, application.company].map(oneLine).filter(Boolean).join(' · '),
    description: [next.note, url].filter(Boolean).join('\n'),
    url,
  };
}

// Where Google Calendar opens an event to be saved (its own page: nothing is sent anywhere until the user saves it)
export const GOOGLE_CALENDAR = `https://calendar.google.com/calendar/render`;

/** The address that opens Google Calendar with `event` filled in, ready to be saved there: a step with a time at its
 *  wall time (Google takes it in the zone of the user's own calendar, as the file does), a step of a whole day as
 *  that day. */
export function googleLink(event) {
  const day = event.at.slice(0, 10), time = event.at.slice(11, 16);
  const dates = time ? `${floatingTime(day, time)}/${floatingTime(day, time, event.minutes || DEFAULT_MINUTES)}`
    : `${basicDay(day)}/${basicDay(addDays(day, 1))}`;
  const params = new URLSearchParams({ action: 'TEMPLATE', text: event.summary, dates });
  if (event.description) params.set('details', event.description);
  return `${GOOGLE_CALENDAR}?${params}`;
}

/** A name for the file: "listlark-acme-2026-12-23.ics", from words that can be anything (only letters and digits of
 *  the Latin alphabet are kept, accents taken away). */
export function fileName(...words) {
  const slug = words.map(word => String(word ?? '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)).filter(Boolean).join('-');
  return `listlark${slug ? '-' + slug : ''}.ics`;
}
