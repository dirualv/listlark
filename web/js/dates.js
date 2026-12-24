// Days as the page stores them: the text "2031-03-04", a day of the user's own calendar, with no time and no zone.
//
// All the arithmetic is done on the day number (days since 1970-01-01, counted as if every day had 24 hours), so a
// change of clocks never makes a week of six or eight days. Weeks start on Monday, in every language.

const DAY_MS = 86400000;
const DAY = /^(\d{4})-(\d\d)-(\d\d)$/;

/** Days since 1970-01-01 of "YYYY-MM-DD"; NaN if the text is not a day of the calendar. */
export function dayNumber(day) {
  const found = DAY.exec(String(day ?? ''));
  if (!found) return NaN;
  const [year, month, date] = [+found[1], +found[2], +found[3]];
  const ms = Date.UTC(year, month - 1, date);
  const back = new Date(ms);
  // 2031-02-30 is not a day: Date would silently make it the 2nd of March
  if (back.getUTCFullYear() !== year || back.getUTCMonth() !== month - 1 || back.getUTCDate() !== date) return NaN;
  return Math.round(ms / DAY_MS);
}

export function isDay(day) {
  return !Number.isNaN(dayNumber(day));
}

/** The day with that number, as "YYYY-MM-DD". */
export function dayFromNumber(number) {
  return new Date(number * DAY_MS).toISOString().slice(0, 10);
}

/** The day `count` days after `day` (before, if negative). */
export function addDays(day, count) {
  return dayFromNumber(dayNumber(day) + count);
}

/** How many days go from `from` to `to`: negative if `to` is earlier, NaN if either is not a day. */
export function daysBetween(from, to) {
  return dayNumber(to) - dayNumber(from);
}

function local(date) {
  const pad = n => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** Today, in the user's own calendar. */
export function today(now = new Date()) {
  return local(now);
}

/** The day of the user's calendar on which a moment falls (a Date, or a text such as "2031-03-04T23:30:00Z");
 *  null if it is not a moment. */
export function localDay(moment) {
  const date = moment instanceof Date ? moment : new Date(moment);
  return Number.isNaN(date.getTime()) ? null : local(date);
}

/** 0 for a Monday … 6 for a Sunday. */
export function weekdayIndex(day) {
  return ((dayNumber(day) + 3) % 7 + 7) % 7;      // 1970-01-01 was a Thursday
}

/** The Monday of the week `day` is in. */
export function mondayOf(day) {
  return addDays(day, -weekdayIndex(day));
}

/** Which week `day` is in, counted from the week of `reference`: 0 the same week, -1 the one before… */
export function weekOffset(day, reference) {
  return Math.round(daysBetween(mondayOf(reference), mondayOf(day)) / 7);
}

/** A Date for showing a day with Intl: noon of that day in the user's zone, so no zone can move it to another day. */
export function toDate(day) {
  const found = DAY.exec(String(day ?? ''));
  return found ? new Date(+found[1], +found[2] - 1, +found[3], 12) : new Date(NaN);
}
