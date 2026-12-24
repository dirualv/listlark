// The automatic sync, as the page works with it: the settings of when it runs (the `schedule` part of GET
// /api/v1/settings) read with care and checked before they are sent, and what the page makes of the last run (whether
// the user has seen it, and which offers it brought). Nothing here touches the page or knows a word.
//
//     schedule = { enabled, times: ["08:00", …] (1 to 4, "HH:MM", each once, in order), days: "every_day" | "weekdays",
//                  sources: "free" | "all", apify_monthly_cap (dollars), notify, notify_min_fit (0 to 100),
//                  and, only read: last_run, next_run, how, notifications }
//     last_run = { at (when it started: the `updated_at` of the offers it stored), trigger, new, good,
//                  skipped_paid: "cap" | "unknown_credit" | "free_only" | null, error: a code | null }
//
// The page reads the error of a run as { code, params }, as errors are told everywhere else.
//
// `how` says how it runs on this computer: "service" (Listlark starts by itself, so it runs even with the page
// closed), "while_open" (only while Listlark is open) or "unavailable". `notifications`: "system" or "none". The user
// can ask for a sample notice to see how they look (`noticeOutcome` reads what came of it).

export const MAX_TIMES = 4;
export const SCHEDULE_DAYS = ['every_day', 'weekdays'];
export const SCHEDULE_SOURCES = ['free', 'all'];
export const HOW = ['service', 'while_open', 'unavailable'];
export const SKIPPED_PAID = ['cap', 'unknown_credit', 'free_only'];
/** The highest monthly cap the form takes, in dollars. */
export const MAX_CAP = 1000;
/** What the settings are before anything is chosen (as the server's own defaults). */
export const DEFAULT_SCHEDULE = Object.freeze({
  enabled: false, times: ['08:00'], days: 'every_day', sources: 'free', apify_monthly_cap: 4.5, notify: true, notify_min_fit: 70,
});
/** What can be sent: the rest is only read. */
export const WRITABLE = ['enabled', 'times', 'days', 'sources', 'apify_monthly_cap', 'notify', 'notify_min_fit'];

const TIME = /^([01]\d|2[0-3]):([0-5]\d)$/;
const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const count = value => Number.isInteger(value) && value >= 0 ? value : 0;
const moment = value => typeof value === 'string' && !Number.isNaN(Date.parse(value)) ? value : null;

export function isTime(value) {
  return typeof value === 'string' && TIME.test(value);
}

/** "8:5", "08:05:00" or " 8:05 " → "08:05"; "" if it is not a time of the day. */
export function cleanTime(value) {
  const found = /^\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*$/.exec(String(value ?? ''));
  if (!found) return '';
  const time = `${found[1].padStart(2, '0')}:${found[2]}`;
  return isTime(time) ? time : '';
}

/** The times as they are kept: valid, each once, in order. */
export function cleanTimes(list) {
  return [...new Set((Array.isArray(list) ? list : []).map(cleanTime).filter(Boolean))].sort();
}

/** The last run, checked; null if there has been none (or it cannot be read). */
export function readRun(value) {
  if (!isObject(value) || !moment(value.at)) return null;
  return {
    at: value.at,
    trigger: typeof value.trigger === 'string' ? value.trigger : 'schedule',
    new: count(value.new),
    good: Number.isInteger(value.good) && value.good >= 0 ? value.good : null,
    skipped_paid: SKIPPED_PAID.includes(value.skipped_paid) ? value.skipped_paid : null,
    error: typeof value.error === 'string' && value.error ? { code: value.error, params: {} } : null,
  };
}

/** The `schedule` of the server's settings, safe to work with; null if the server says nothing of it (what it keeps of
 *  the automatic sync cannot be read). */
export function readSchedule(value) {
  if (!isObject(value)) return null;
  const times = cleanTimes(value.times).slice(0, MAX_TIMES);
  const cap = Number(value.apify_monthly_cap), fit = value.notify_min_fit;
  return {
    enabled: value.enabled === true,
    times: times.length ? times : [...DEFAULT_SCHEDULE.times],
    days: SCHEDULE_DAYS.includes(value.days) ? value.days : DEFAULT_SCHEDULE.days,
    sources: SCHEDULE_SOURCES.includes(value.sources) ? value.sources : DEFAULT_SCHEDULE.sources,
    apify_monthly_cap: typeof value.apify_monthly_cap === 'number' && Number.isFinite(cap) && cap >= 0 ? cap : DEFAULT_SCHEDULE.apify_monthly_cap,
    notify: value.notify !== false,
    notify_min_fit: Number.isInteger(fit) && fit >= 0 && fit <= 100 ? fit : DEFAULT_SCHEDULE.notify_min_fit,
    last_run: readRun(value.last_run),
    next_run: moment(value.next_run),
    how: HOW.includes(value.how) ? value.how : 'unavailable',
    notifications: value.notifications === 'system' ? 'system' : 'none',
  };
}

/** A monthly cap as typed ("4,5", "4.50 $", " 10 "): a number of dollars with at most two decimals; null if it is
 *  not one. */
export function readCap(typed) {
  if (typeof typed === 'number') return Number.isFinite(typed) ? Math.round(typed * 100) / 100 : null;
  const text = String(typed ?? '').replace(/[$\s]|USD/gi, '').replace(',', '.');
  if (!/^\d+(?:\.\d{0,2})?$/.test(text)) return null;
  return Math.round(Number(text) * 100) / 100;
}

/** Check the settings before they are sent: { value, error } with `value` the part that can be sent and `error`
 *  null, or { field, code } for the first thing that is wrong, named as the server names it inside `schedule`
 *  ("times", "times[1]", "apify_monthly_cap"…). */
export function validateSchedule(draft) {
  const fail = (field, code) => ({ value: null, error: { field, code } });
  const given = isObject(draft) ? draft : {};
  if (typeof given.enabled !== 'boolean') return fail('enabled', 'invalid');
  const times = Array.isArray(given.times) ? given.times : [];
  if (times.length < 1) return fail('times', 'times_none');
  if (times.length > MAX_TIMES) return fail('times', 'times_too_many');
  for (const [index, time] of times.entries()) {
    if (!isTime(time)) return fail(`times[${index}]`, 'time_invalid');
    if (times.indexOf(time) !== index) return fail(`times[${index}]`, 'time_repeated');
  }
  if (!SCHEDULE_DAYS.includes(given.days)) return fail('days', 'invalid');
  if (!SCHEDULE_SOURCES.includes(given.sources)) return fail('sources', 'invalid');
  const cap = given.apify_monthly_cap;
  if (typeof cap !== 'number' || !Number.isFinite(cap) || cap < 0 || cap > MAX_CAP) return fail('apify_monthly_cap', 'cap_invalid');
  if (typeof given.notify !== 'boolean') return fail('notify', 'invalid');
  const fit = given.notify_min_fit;
  if (!Number.isInteger(fit) || fit < 0 || fit > 100) return fail('notify_min_fit', 'fit_invalid');
  return { value: { enabled: given.enabled, times: [...times].sort(), days: given.days, sources: given.sources,
    apify_monthly_cap: Math.round(cap * 100) / 100, notify: given.notify, notify_min_fit: fit }, error: null };
}

/** The setting a refusal of the server names ("schedule.times[2]" → "times"), or "" if it names none of them. */
export function refusedField(field) {
  const name = /^(?:schedule\.)?([a-z_]+)/.exec(String(field ?? ''))?.[1] || '';
  return WRITABLE.includes(name) ? name : '';
}

/** The part of the settings that is sent (PUT /api/v1/settings takes the whole `schedule` at once). */
export function scheduleRequest(schedule) {
  return Object.fromEntries(WRITABLE.map(name => [name, Array.isArray(schedule[name]) ? [...schedule[name]] : schedule[name]]));
}

/** Add a time to the list: { times, added, reason } (reason "invalid", "repeated" or "full" when it is not added). */
export function addTime(times, typed) {
  const time = cleanTime(typed), list = cleanTimes(times);
  if (!time) return { times: list, added: false, reason: 'invalid' };
  if (list.includes(time)) return { times: list, added: false, reason: 'repeated' };
  if (list.length >= MAX_TIMES) return { times: list, added: false, reason: 'full' };
  return { times: [...list, time].sort(), added: true, reason: null };
}

/** Take a time away: never the last one (there is always at least one). */
export function removeTime(times, time) {
  const list = cleanTimes(times);
  return list.length > 1 ? list.filter(each => each !== time) : list;
}

// ---------- the sample notice ----------

/** What the test of the notice came to, from the answer of POST /api/v1/schedule/notice-test ({ sent, channel }) or
 *  the error it was refused with (an ApiError: its `code`, and `data`, all the answer carried): "sent" (handed to the
 *  system), "failed" (the system did not take it), "none" (this computer cannot show notices) or "error" (anything
 *  else: the error says what). */
export function noticeOutcome(answer, error = null) {
  if (error) return error.code === 'notifications_unavailable' || error.data?.channel === 'none' ? 'none' : 'error';
  if (!isObject(answer)) return 'error';
  if (answer.channel === 'none') return 'none';
  return answer.sent === true ? 'sent' : 'failed';
}

// ---------- the last run, as the page tells it ----------

/** Is this a run the user has not been told about? `seen`: the moment of the last run they saw (or ""). */
export function unseenRun(run, seen) {
  return !!run && run.trigger === 'schedule' && Date.parse(run.at) > (Date.parse(seen) || 0);
}

/** How far apart the moment of a run and the moment the offers file says its sync started may be, for both to be
 *  the same sync (the server gives both the same moment; this leaves room for the two to be written apart). */
export const SAME_RUN_MS = 2 * 60 * 1000;

/** The ids of the offers the run brought as new: those marked new in the offers on screen, when those offers are the
 *  ones of that run (the run ended well, and no other sync has written the offers since); [] when the run brought
 *  nothing new; null when it cannot be known from these offers. `updatedAt`: when the sync of the offers started. */
export function runOfferIds(offers, run, updatedAt) {
  if (!run || run.error) return [];
  if (!run.new) return [];
  const written = Date.parse(updatedAt), at = Date.parse(run.at);
  if (Number.isNaN(written) || Number.isNaN(at) || Math.abs(written - at) > SAME_RUN_MS) return null;
  return (Array.isArray(offers) ? offers : []).filter(offer => offer?.is_new === true)
    .flatMap(offer => [offer.id, ...(Array.isArray(offer.also_at) ? offer.also_at.map(copy => copy?.id) : [])]).filter(id => typeof id === 'string' && id);
}

/** What the page keeps of the last automatic run (in a key of the store that is not part of an export):
 *  { seen: the moment of the last run the user was told about, at: the moment of the run `ids` belong to, ids }. */
export function readMemory(saved) {
  let found = null;
  try { found = JSON.parse(saved); } catch { /* nothing kept yet */ }
  const value = isObject(found) ? found : {};
  return {
    seen: moment(value.seen) || '',
    at: moment(value.at) || '',
    ids: (Array.isArray(value.ids) ? value.ids : []).filter(id => typeof id === 'string' && id),
  };
}
