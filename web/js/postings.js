// The offers of the last sync, as the page works with them: read from what the server sends, without repeats,
// sorted into the lists of the Offers screen, filtered, ordered and counted; and how their salary, places and age
// are written. Nothing here touches the page: every function takes what it needs and returns data (the few texts it
// makes come from the catalogue, in the language in use).
//
// An offer is kept as the server sends it (see offer() in listlark/server/payloads_v1.py):
//     { id, url, site, title, company, work_mode, locations, locations_more, salary, logo_url, posted_date,
//       posted_at, location_fit, location_reason, is_english, roles, role_match, is_new, also_at, fit?, reputation?,
//       criteria?, salary_lookup? }
// `salary` is what the offer says; `salary_lookup`, what the AI found out when it publishes none (see payOf).
// `also_at` lists the copies of the same offer on other sites, which are not listed apart. What the user does with
// an offer (discard it, open it) is kept under its id and holds for its copies too: the same offer may come back
// another day under the id of one of them.
//
// Where an offer goes (placeOf), with what the page knows (makeContext):
//     null          not shown at all: it is among the applications already, it is past the allowed age, or one of
//                   the two filters the user keeps leaves it out (only my roles, only in English)
//     'review'      to review
//     'discarded'   discarded by the user, or of a company the user does not want to see
//     'nofit'       it cannot be done from where the user can work (location_fit "no")
//     'below'       its salary is below the minimum of the settings (see salaryfilter.js)
//     'nosalary'    it says no salary, and the settings hide those
// The last three are counted, and reached from the list to review, like the discarded ones.

import { t } from './i18n.js';
import * as format from './format.js';
import { localDay, today } from './dates.js';
import { companyKey, isExcluded, isHttp, linkKey, normalize, withoutGender } from './model.js';
import { workModeName } from './parts.js';
import { hasSalary, perYear, readMinimum, readPolicy, salaryVerdict } from './salaryfilter.js';

/** From this fit (%) an offer "fits well": the quick filter, and the figure of Summary. */
export const GOOD_FIT = 75;
/** The tone of the ring of the fit: full from 80 %, softer from 60 %, grey below. */
export const FIT_BANDS = { high: 80, mid: 60 };

/** The job sites offers come from, by their code. Names, not words: they are written the same in every language. */
export const SITE_NAMES = {
  ashby: 'Ashby', greenhouse: 'Greenhouse', lever: 'Lever', workable: 'Workable', rippling: 'Rippling', personio: 'Personio',
  wellfound: 'Wellfound', linkedin: 'LinkedIn', joppy: 'Joppy', recruitee: 'Recruitee',
};

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const texts = value => (Array.isArray(value) ? value : []).filter(item => typeof item === 'string');
const text = value => typeof value === 'string' ? value : '';

export function siteName(site) {
  const code = text(site);
  return SITE_NAMES[code] || (code ? code[0].toUpperCase() + code.slice(1) : '');
}

// ---------- reading what the server sends ----------

const isOffer = entry => isObject(entry) && typeof entry.id === 'string' && entry.id !== '';

function readOffer(offer) {
  return {
    ...offer,
    url: isHttp(offer.url) ? offer.url : '',
    title: text(offer.title), company: text(offer.company), site: text(offer.site), work_mode: text(offer.work_mode),
    locations: texts(offer.locations), roles: texts(offer.roles),
    also_at: (Array.isArray(offer.also_at) ? offer.also_at : []).filter(isOffer)
      .map(copy => ({ id: copy.id, site: text(copy.site), url: isHttp(copy.url) ? copy.url : '' })),
  };
}

/** Every id an offer is known by: its own and those of its copies on other sites. */
export function idsOf(offer) {
  return [offer.id, ...offer.also_at.map(copy => copy.id)];
}

/** The same offer once. The server already folds the copies of an offer on job portals into the one it keeps
 *  (`also_at`); here, for whatever comes twice anyway (the same id, or the same posting at the same address, or an
 *  offer that another one already lists as its copy), the first one stays and the rest become its copies. */
export function dedupe(offers) {
  const kept = [], byId = new Map(), byLink = new Map();
  const links = offer => [offer.url, ...offer.also_at.map(copy => copy.url)].filter(Boolean).map(linkKey);
  for (const offer of offers) {
    const same = idsOf(offer).map(id => byId.get(id)).find(Boolean) || links(offer).map(key => byLink.get(key)).find(Boolean);
    let holder = same;
    if (same) {
      const known = new Set(idsOf(same));
      for (const copy of [{ id: offer.id, site: offer.site, url: offer.url }, ...offer.also_at]) {
        if (!known.has(copy.id)) { same.also_at.push(copy); known.add(copy.id); }
      }
    } else {
      holder = { ...offer, also_at: [...offer.also_at] };
      kept.push(holder);
    }
    for (const id of idsOf(holder)) if (!byId.has(id)) byId.set(id, holder);
    for (const key of links(holder)) if (!byLink.has(key)) byLink.set(key, holder);
  }
  return kept;
}

/** The last sync as the server sent it, safe to work with: null if there is nothing to read; otherwise the same
 *  object with its offers checked and without repeats. `updated_at` is null until the first sync. */
export function readOffers(payload) {
  if (!isObject(payload) || !Array.isArray(payload.offers)) return null;
  return {
    ...payload,
    updated_at: typeof payload.updated_at === 'string' ? payload.updated_at : null,
    roles: texts(payload.roles),
    offers: dedupe(payload.offers.filter(isOffer).map(readOffer)),
  };
}

/** Put what the AI meters have said (GET /api/v1/scoring: { fit: {id: …}, reputation: {id: … or null}, criteria:
 *  {id: {criterion id: …}}, salary: {id: …} }) on the offers. Returns whether anything changed. */
export function mergeResults(offers, results) {
  const fits = isObject(results?.fit) ? results.fit : {}, reputations = isObject(results?.reputation) ? results.reputation : {};
  const criteria = isObject(results?.criteria) ? results.criteria : null, lookups = isObject(results?.salary) ? results.salary : {};
  const said = offer => JSON.stringify([offer.fit, offer.reputation, offer.criteria, offer.salary_lookup]);
  let changed = false;
  for (const offer of offers) {
    const before = said(offer);
    if (offer.id in fits) offer.fit = fits[offer.id];
    if (offer.id in reputations) offer.reputation = reputations[offer.id];
    // the results of the criteria come whole: one that is no longer there (its criterion was deleted) goes
    if (criteria) { if (isObject(criteria[offer.id])) offer.criteria = criteria[offer.id]; else delete offer.criteria; }
    if (offer.id in lookups) {
      offer.salary_lookup = lookups[offer.id];
      // the offer says it in its text: that is its salary, as the server gives it with the offers
      if (lookups[offer.id]?.basis === 'offer') offer.salary = lookups[offer.id].salary;
    }
    if (said(offer) !== before) changed = true;
  }
  return changed;
}

// ---------- where each offer goes ----------

// Legal forms and words that do not tell one company from another: a site may leave them out ("Acme GmbH"). The same list
// as listlark/text.py
const LEGAL_FORMS = new Set([
  'gmbh', 'ggmbh', 'ag', 'se', 'kg', 'kgaa', 'ug', 'ohg', 'gbr', 'ev', 'sl', 'slu', 'sa', 'sau', 'cb', 'sas', 'sarl', 'srl', 'spa', 'bv', 'nv', 'inc', 'llc', 'llp', 'ltd', 'limited', 'plc',
  'co', 'corp', 'corporation', 'company', 'oy', 'oyj', 'ab', 'as', 'aps', 'kft', 'sp', 'zoo', 'sro', 'doo', 'pty', 'pte', 'pvt', 'lda', 'ltda', 'ek', 'eg', 'eu', 'lp', 'na', 'ca', 'sc',
  'cv', 'kk', 'gk', 'de']);

// The words that name a company, without its legal form, which may come as single letters: "S.L.U." (company_words of
// listlark/text.py)
function companyWords(name) {
  const words = normalize(name).match(/[\p{L}\p{N}]+/gu) || [];
  const isForm = rest => LEGAL_FORMS.has(rest.join('')) && (rest.length === 1 || rest.every(word => word.length === 1));
  for (;;) {
    const form = words.findIndex((_, n) => n > 0 && isForm(words.slice(n)));
    if (form < 0) return words;
    words.length = form;
  }
}

// The same job however its company and title are written: how an offer is found among the applications when it
// was saved from another site (job_key of listlark/schedule/notice.py)
function jobKey(company, title) {
  const clean = value => normalize(value).replace(/[^\p{L}\p{N}#+]+/gu, ' ').trim();
  const who = companyWords(text(company)).join(''), what = clean(withoutGender(title));
  return who && what ? `${who} · ${what}` : '';
}

/** What tells the offers already among the applications: their links, and their company with their title. */
export function applicationKeys(applications) {
  return new Set(applications.flatMap(a => [a.link ? linkKey(a.link) : '', jobKey(a.company, a.role)]).filter(Boolean));
}

/** What decides where each offer goes and how it is marked: what the user has done with the offers and the two
 *  filters they keep (see state.js), the applications already saved, the allowed age in hours (none: nothing
 *  expires), the minimum salary of the settings and what is done with the offers that say none ("show", "last",
 *  "hide"), the ids of the offers the last automatic sync brought as new (see autosync.js), and the moment it is. */
export function makeContext({ discarded = {}, visited = {}, excluded = [], applications = [], onlyRoleMatches = false,
  onlyEnglish = false, maxAgeHours = null, minSalary = null, withoutSalary = 'show', autoIds = [], now = Date.now() } = {}) {
  return { discarded, visited, excluded, applied: applicationKeys(applications), onlyRoleMatches, onlyEnglish, maxAgeHours,
    minSalary: readMinimum(minSalary), withoutSalary: readPolicy(withoutSalary), autoIds: new Set(autoIds), now };
}

export function isApplied(offer, context) {
  const links = [offer.url, ...offer.also_at.map(copy => copy.url)].filter(Boolean);
  return links.some(link => context.applied.has(linkKey(link))) || context.applied.has(jobKey(offer.company, offer.title));
}

/** Has it gone past the allowed age since the sync (the page may stay open for hours)? If the moment it was
 *  published is known, that is what counts; if only the day, it is valid all of the day the limit falls on. */
export function isExpired(offer, hours, now = Date.now()) {
  if (!(hours > 0)) return false;
  const limit = now - hours * 3600000, published = Date.parse(offer.posted_at);
  if (offer.posted_at && !Number.isNaN(published)) return published < limit;
  return !!offer.posted_date && offer.posted_date < localDay(limit);
}

/** Seen by the user (under any of its ids): opened, or marked as seen. */
export function isSeen(offer, context) {
  return idsOf(offer).some(id => id in context.visited);
}

/** New since the sync before, and not seen yet. */
export function isFresh(offer, context) {
  return offer.is_new === true && !isSeen(offer, context);
}

/** Brought as new by the last automatic sync (under any of its ids), opened or not. */
export function isFromAutoSync(offer, context) {
  return !!context.autoIds?.size && idsOf(offer).some(id => context.autoIds.has(id));
}

/** Discarded by the user (under any of its ids), or of a company the user does not want to see. */
export function isOut(offer, context) {
  return idsOf(offer).some(id => id in context.discarded) || isExcluded(offer.company, context.excluded);
}

/** Why an offer is not to review, the first reason that holds: 'applied', 'expired', 'role', 'language',
 *  'discarded', 'location', 'salary' (below the minimum), 'no_salary' (it says none, and those are hidden); null if
 *  it is to review. */
export function whyNotShown(offer, context) {
  if (isApplied(offer, context)) return 'applied';
  if (isExpired(offer, context.maxAgeHours, context.now)) return 'expired';
  if (context.onlyRoleMatches && offer.role_match !== true) return 'role';
  if (context.onlyEnglish && offer.is_english === false) return 'language';
  if (isOut(offer, context)) return 'discarded';
  if (offer.location_fit === 'no') return 'location';
  const pay = salaryVerdict(offer, context.minSalary);
  if (pay === 'below') return 'salary';
  if (pay === 'none' && context.withoutSalary === 'hide') return 'no_salary';
  return null;
}

// The list each reason that is counted sends an offer to
const PLACES = { discarded: 'discarded', location: 'nofit', salary: 'below', no_salary: 'nosalary' };

/** The list an offer goes in: 'review', 'discarded', 'nofit', 'below', 'nosalary', or null (see the top of this
 *  file). */
export function placeOf(offer, context) {
  const why = whyNotShown(offer, context);
  return why === null ? 'review' : PLACES[why] || null;
}

/** How many offers each list has: { review, discarded, nofit, below, nosalary }. */
export function placeCounts(offers, context) {
  const counts = { review: 0, discarded: 0, nofit: 0, below: 0, nosalary: 0 };
  for (const offer of offers) { const place = placeOf(offer, context); if (place) counts[place]++; }
  return counts;
}

// ---------- the figures of an offer ----------

/** A salary over a whole year (the same one the minimum of the settings is compared with: salaryfilter.js), gross, in
 *  its own currency: { min, max, currency }; null if it is not a figure. */
export function yearlySalary(salary) {
  if (!isObject(salary) || !Number.isFinite(salary.min) || !Number.isFinite(salary.max)) return null;
  const factor = perYear(1, salary.period) || 1;
  return { min: salary.min * factor, max: salary.max * factor, currency: text(salary.currency).toUpperCase() };
}

/** What an offer pays, as far as it is known: { salary, estimated }, or null. The figures the offer says come first;
 *  if it says none, what the AI estimates (unless `estimates` are hidden) and, without that, the text the site
 *  published ("Competitive"). An estimate is always written as one, and it never hides an offer: the minimum of the
 *  settings only looks at what the offers say (salaryfilter.js). */
export function payOf(offer, estimates = true) {
  if (yearlySalary(offer.salary)) return { salary: offer.salary, estimated: false };
  const found = isObject(offer.salary_lookup) ? offer.salary_lookup : null;
  if (estimates && found && yearlySalary(found.salary)) return { salary: found.salary, estimated: found.basis !== 'offer' };
  return hasSalary(offer.salary) ? { salary: offer.salary, estimated: false } : null;
}

/** The text the site published ("Competitive", "38.5–52 USD") when an estimate takes its place; "" otherwise. */
export function replacedText(offer) {
  return payOf(offer)?.estimated && hasSalary(offer.salary) ? salaryText(offer.salary) : '';
}

/** The moment an offer was published, in milliseconds (only its day known: the start of that day); NaN if unknown. */
export function publishedAt(offer) {
  const moment = Date.parse(offer.posted_at);
  if (offer.posted_at && !Number.isNaN(moment)) return moment;
  const day = /^(\d{4})-(\d\d)-(\d\d)$/.exec(text(offer.posted_date));
  return day ? new Date(+day[1], +day[2] - 1, +day[3]).getTime() : NaN;
}

/** 'high', 'mid' or 'low': the tone of the ring of a fit. */
export function fitBand(score) {
  return score >= FIT_BANDS.high ? 'high' : score >= FIT_BANDS.mid ? 'mid' : 'low';
}

/** What a fit amounts to: 'tentative' (assessed without the description), 'good', 'fair' or 'poor'. */
export function fitVerdict(fit) {
  if (fit.tentative) return 'tentative';
  return fit.score >= GOOD_FIT ? 'good' : fit.score >= 50 ? 'fair' : 'poor';
}

/** What a reputation amounts to (its score from 0 to 100): 'good', 'fair' or 'poor'. */
export function reputationVerdict(score) {
  return score >= 70 ? 'good' : score >= 50 ? 'fair' : 'poor';
}

/** How one part of a fit (from 0 to 100) reads: 0 the best phrase, 1 the middle one, 2 the worst. */
export function sectionVerdict(value) {
  return value >= 75 ? 0 : value >= 55 ? 1 : 2;
}

const fitScore = offer => Number.isFinite(offer.fit?.score) ? offer.fit.score : NaN;
const reputationScore = offer => Number.isFinite(offer.reputation?.score) ? offer.reputation.score : NaN;

// ---------- how an offer is written ----------

const PERIOD_KEYS = { MONTH: 'salary.per.month', WEEK: 'salary.per.week', DAY: 'salary.per.day', HOUR: 'salary.per.hour' };

/** "32–38 k €", "3,2–3,9 k €/mes", "28–34 £/h" (in English "€32k–38k"), "desde 46 k €" when the offer gives one end
 *  alone, or the text the site published; "" if there is no salary. */
export function salaryText(salary) {
  if (!isObject(salary)) return '';
  if (typeof salary.text === 'string') return salary.text.trim();
  const { min, max } = salary;
  if (!Number.isFinite(min) || !Number.isFinite(max)) return '';
  // a sign made of letters ("CHF") is kept apart from a figure written right after it ("CHF 32k"); the spaces left
  // over where it goes last, or where there is none, are taken away below
  const sign = format.currencySymbol(text(salary.currency)), currency = /\p{L}$/u.test(sign) ? sign + ' ' : sign;
  const thousands = min >= 1000 && max >= 1000;
  const figure = value => format.number(thousands ? value / 1000 : value, { maximumFractionDigits: thousands ? 1 : 2 });
  const amount = (min === max
    ? t(thousands ? 'salary.thousands' : 'salary.amount', { amount: figure(min), currency })
    : t(thousands ? 'salary.thousands_range' : 'salary.range', { min: figure(min), max: figure(max), currency })
  ).replace(/\s+/g, ' ').trim();         // with no currency known, its place is left empty
  const period = PERIOD_KEYS[text(salary.period).toUpperCase()], written = period ? t(period, { salary: amount }) : amount;
  return salary.only === 'min' ? t('salary.from', { salary: written }) : salary.only === 'max' ? t('salary.up_to', { salary: written }) : written;
}

/** What an offer pays (see payOf) as the list shows it: "45–55 k €", or "≈ 45–55 k €" when it is an estimate; "" if
 *  nothing is known. */
export function payText(offer, estimates = true) {
  const pay = payOf(offer, estimates), written = pay ? salaryText(pay.salary) : '';
  return written && pay.estimated ? t('salary.estimated', { salary: written }) : written;
}

/** How places are shortened, from the server's settings (`ui`): a place that ends like `home_country_pattern`
 *  is in the user's own country (only its city is shown), and `place_aliases` ([pattern, name, flags]) are the
 *  user's own names for some places. */
export function placeOptions(ui) {
  const settings = isObject(ui) ? ui : {};
  const pattern = (source, flags = '') => { try { return new RegExp(source, flags); } catch { return null; } };
  const home = typeof settings.home_country_pattern === 'string' && settings.home_country_pattern
    ? pattern(`(?:${settings.home_country_pattern})$`, 'i') : null;
  const aliases = (Array.isArray(settings.place_aliases) ? settings.place_aliases : [])
    .map(alias => Array.isArray(alias) ? [pattern(String(alias[0] ?? ''), String(alias[2] ?? '')), String(alias[1] ?? '')] : [null, ''])
    .filter(([found]) => found);
  return { home, aliases };
}

const WORK_WORDS = /^(?:remote|remoto|hybrid|híbrido|hibrido|on-?site|presencial)?$/i;
const REMOTE_PREFIX = /^(?:fully\s+|100\s*%\s*)?(?:remote|remoto)(?:\s*[-–—:,/|(]\s*|\s+(?:in|from|en|desde)\s+)/i;

/** "Lisbon, Lisbon District, Portugal" → "Lisboa" (its city, under the user's own name for it). A place outside the
 *  user's country is left whole when the offer does not fit: it is what says why. */
function shortPlace(place, offer, options) {
  const [, name, note = ''] = place.match(/^(.*?)( \([^)]*\))?$/s);
  const city = name.split(',')[0].trim();
  if (WORK_WORDS.test(city)) return place;
  if (offer.location_fit === 'no' && !options.home?.test(name)) return place;
  const short = city.replace(/^(?:greater )?(.+?)(?: metropolitan)? area$/i, '$1').replace(/^(?:community of|comunidad de) /i, '');
  return options.aliases.reduce((found, [pattern, alias]) => found.replace(pattern, alias), short) + note;
}

/** The places of an offer, short: "Lisboa / Oporto", or "Lisboa / Oporto / Faro y 2 más". For a remote job, "Remote"
 *  itself is left out ("Remote - Europe" → "Europe"): the work mode already says it. */
export function placesText(offer, options = { home: null, aliases: [] }) {
  const remote = offer.work_mode === 'remote';
  const shown = offer.locations.map(place => {
    const trimmed = place.trim();
    if (!remote) return shortPlace(trimmed, offer, options);
    if (/^(?:fully\s+)?(?:remote|remoto)$/i.test(trimmed)) return '';
    return shortPlace(trimmed.replace(REMOTE_PREFIX, '').replace(/^\((.*)\)$/, '$1').replace(/\)$/, '').trim(), offer, options);
  }).filter(Boolean);
  const unique = [...new Set(shown)], more = Math.max(0, unique.length - 3) + (Number.isInteger(offer.locations_more) ? offer.locations_more : 0);
  const places = unique.slice(0, 3).join(' / ');
  return more && places ? t('offers.place.more', { places, count: more }) : places;
}

/** Where and how: "Lisboa · Híbrido", "En remoto · Europe" (for a remote job the work mode comes first). */
export function whereText(offer, options) {
  const places = placesText(offer, options), mode = workModeName(offer.work_mode);
  return (offer.work_mode === 'remote' ? [mode, places] : [places, mode]).filter(Boolean).join(' · ');
}

/** How long ago it was published: "hace 3 h", "ayer", "hace 2 días"; "" if nobody knows. */
export function ageText(offer, now = Date.now()) {
  const moment = Date.parse(offer.posted_at);
  if (offer.posted_at && !Number.isNaN(moment)) return format.ago(Math.min(moment, now), now);
  return /^\d{4}-\d\d-\d\d$/.test(text(offer.posted_date)) ? format.relativeDay(offer.posted_date, today(new Date(now))) : '';
}

// The words an offer can be found by
function searchText(offer, options) {
  return normalize([offer.title, offer.company, whereText(offer, options), offer.locations.join(' '),
    siteName(offer.site), ...offer.also_at.map(copy => siteName(copy.site))].join(' '));
}

// ---------- the list the user sees ----------

/** The quick filters of the list, which can be combined: each one says whether an offer passes it. */
export const QUICK_FILTERS = {
  fresh: (offer, context) => isFresh(offer, context),
  auto: (offer, context) => isFromAutoSync(offer, context),
  goodFit: offer => fitScore(offer) >= GOOD_FIT,
  remote: offer => offer.work_mode === 'remote',
  salary: offer => isObject(offer.salary),
};

// What a personal criterion said of an offer (0 to 100)
function criterionScore(offer, id) {
  const score = offer.criteria?.[id]?.score;
  return Number.isFinite(score) ? score : NaN;
}

// The value an order looks at; NaN (unknown) always goes last
const SORT_VALUES = {
  fit: fitScore,
  recent: publishedAt,
  salary: (offer, criterion, estimates) => yearlySalary(payOf(offer, estimates)?.salary)?.max ?? NaN,
  company: reputationScore,
  criterion: criterionScore,
};

/** The offers in that order, the highest first; equal ones (and the unknown, at the end), the most recent first.
 *  `criterion`: the id of the personal criterion the order "criterion" looks at. `withoutSalaryLast`: the offers
 *  that say no salary go after all the others, in the same order among themselves (a setting). `estimates`: does the
 *  order "salary" count what the AI estimates? */
export function sortOffers(offers, sort, criterion = '', { withoutSalaryLast = false, estimates = true } = {}) {
  const of = SORT_VALUES[sort] || SORT_VALUES.fit, value = offer => of(offer, criterion, estimates);
  const keyed = offers.map(offer => [offer, value(offer), publishedAt(offer), withoutSalaryLast && !hasSalary(offer.salary) ? 1 : 0]);
  const order = (a, b) => (Number.isNaN(a) ? 1 : 0) - (Number.isNaN(b) ? 1 : 0) || (Number.isNaN(a) ? 0 : b - a);
  return keyed.sort((x, y) => x[3] - y[3] || order(x[1], y[1]) || order(x[2], y[2])).map(([offer]) => offer);
}

/** The salary an offer must reach, over a year and in that currency: { amount, currency }, or null for any. An offer
 *  passes if the top of its range reaches it (an estimated one too, unless `estimates` are hidden). */
export function reachesSalary(offer, minimum, estimates = true) {
  if (!minimum) return true;
  const yearly = yearlySalary(payOf(offer, estimates)?.salary);
  return !!yearly && yearly.currency === minimum.currency && yearly.max >= minimum.amount;
}

/** What the "minimum salary" filter can offer: the currency most offers are paid in and round figures (over a year)
 *  between their lowest and highest salaries, at most `count`. */
export function salarySteps(offers, count = 5, estimates = true) {
  const yearly = offers.map(offer => yearlySalary(payOf(offer, estimates)?.salary)).filter(Boolean);
  const byCurrency = new Map();
  for (const salary of yearly) byCurrency.set(salary.currency, (byCurrency.get(salary.currency) || 0) + 1);
  const currency = [...byCurrency].sort((a, b) => b[1] - a[1])[0]?.[0];
  if (currency === undefined) return { currency: '', amounts: [] };
  const tops = yearly.filter(salary => salary.currency === currency).map(salary => salary.max);
  const step = Math.max(...tops) >= 200000 ? 50000 : 10000;
  const amounts = [];
  for (let amount = Math.ceil(Math.min(...tops) / step) * step; amount <= Math.max(...tops) && amounts.length < count; amount += step) {
    if (amount > 0) amounts.push(amount);
  }
  return { currency, amounts };
}

/** The sites the offers of a list are published on, each once, by their code: for the "source" filter. */
export function sitesOf(offers) {
  return [...new Set(offers.flatMap(offer => [offer.site, ...offer.also_at.map(copy => copy.site)]).filter(Boolean))]
    .sort((a, b) => format.compare(siteName(a), siteName(b)));
}

/** The offers the user sees: those of one list, through the filters of the moment, in their order.
 *  `view`: { place, chips (a Set of QUICK_FILTERS), query, hideSeen, onlyCheck, role, site, minSalary, sort,
 *  criterion (the id the order "criterion" looks at) }. */
export function visibleOffers(offers, context, view, options) {
  const words = normalize(view.query || '').split(/\s+/).filter(Boolean);
  const list = narrowed(offers, context, view).filter(offer => [...(view.chips || [])].every(chip => QUICK_FILTERS[chip]?.(offer, context) ?? true))
    .filter(offer => !words.length || words.every(word => searchText(offer, options).includes(word)));
  return sortOffers(list, view.sort, view.criterion, { withoutSalaryLast: context.withoutSalary === 'last', estimates: view.estimates !== false });
}

/** The offers of one list through the filters of "more filters" (not the quick ones, nor the search): what the
 *  quick filters count. */
export function narrowed(offers, context, view) {
  return offers.filter(offer => placeOf(offer, context) === view.place)
    .filter(offer => !view.hideSeen || !isSeen(offer, context))
    .filter(offer => !view.onlyCheck || offer.location_fit === 'maybe')
    .filter(offer => !view.role || offer.roles.includes(view.role))
    .filter(offer => !view.site || offer.site === view.site || offer.also_at.some(copy => copy.site === view.site))
    .filter(offer => reachesSalary(offer, view.minSalary, view.estimates !== false));
}

/** How many offers of the list each quick filter would leave. */
export function chipCounts(offers, context, view) {
  const base = narrowed(offers, context, view);
  return Object.fromEntries(Object.entries(QUICK_FILTERS).map(([name, passes]) => [name, base.filter(offer => passes(offer, context)).length]));
}

// ---------- what other screens say about the offers ----------

/** What Summary says: { fresh, toReview, goodFit } of the offers to review. */
export function offersSummary(offers, context) {
  const review = offers.filter(offer => placeOf(offer, context) === 'review');
  return {
    fresh: review.filter(offer => isFresh(offer, context)).length,
    toReview: review.length,
    goodFit: review.filter(offer => fitScore(offer) >= GOOD_FIT).length,
  };
}

/** The offers Summary shows first: to review, the new ones first and then the ones that fit best (the ones without
 *  a salary after the rest, when the settings send them last). */
export function topOffers(offers, context, count = 5) {
  const review = offers.filter(offer => placeOf(offer, context) === 'review');
  const fit = offer => Number.isNaN(fitScore(offer)) ? -1 : fitScore(offer);
  const last = offer => context.withoutSalary === 'last' && !hasSalary(offer.salary) ? 1 : 0;
  return review.map((offer, index) => [offer, index])
    .sort(([a, i], [b, j]) => last(a) - last(b) || isFresh(b, context) - isFresh(a, context) || fit(b) - fit(a) || i - j)
    .slice(0, count).map(([offer]) => offer);
}

/** What a sync that has just finished brought: how many offers there are to review and how many of them are new,
 *  and how many were left out, by reason ({ discarded, location, salary, no_salary, language, role, applied,
 *  expired }: only the reasons with any; besides, the ones the sync itself left out for being too old or closed). */
export function syncSummary(payload, context) {
  const out = {};
  let total = 0, fresh = 0;
  for (const offer of payload.offers) {
    const why = whyNotShown(offer, context);
    if (why === null) { total++; if (isFresh(offer, context)) fresh++; } else out[why] = (out[why] || 0) + 1;
  }
  const count = value => Number.isInteger(value) && value > 0 ? value : 0;
  if (count(payload.too_old_count)) out.old = count(payload.too_old_count);
  if (count(payload.closed_count)) out.closed = count(payload.closed_count);
  return { total, fresh, out };
}

/** Below this many company boards that did not answer, it is not worth a word (some always fail). */
export const MANY_UNREAD_BOARDS = 100;

/** What went wrong or was left out in a sync that finished, for the user to know: a list of { kind, … }.
 *      'google_failed'        { error }    the Google search did not work: offers may be missing
 *      'incomplete'                        Google did not answer every search
 *      'boards_failed'        { error }    no company board could be read
 *      'boards'               { count }    many of them did not answer
 *      'mail_failed'          { error }    the alert mails could not be read
 *      'mail_none'                         no alert has arrived in the mailbox yet
 *      'mail_empty'           { sites }    alerts came from those sites, with no offer in them
 *      'linkedin_failed'      { error }    the LinkedIn search failed
 *      'linkedin_incomplete'               the LinkedIn search did not have time to finish
 *      'skipped'              { missing, sources }  sources switched on that could not run, for lack of `missing`
 *                                          ("apify_token" or "mail_account")
 *      'token'                             the Apify token is missing or not valid (what failed already says why)
 *  `needsToken`: what the status of the sync said. */
export function syncWarnings(payload, needsToken = false) {
  const warnings = [];
  if (payload.incomplete === true) {
    warnings.push(payload.google_error ? { kind: 'google_failed', error: payload.google_error } : { kind: 'incomplete' });
  }
  if (payload.boards_error) warnings.push({ kind: 'boards_failed', error: payload.boards_error });
  else if (payload.unread_boards > MANY_UNREAD_BOARDS) warnings.push({ kind: 'boards', count: payload.unread_boards });
  const mail = payload.email;
  if (isObject(mail)) {
    const sites = isObject(mail.sites) ? Object.entries(mail.sites) : [];
    const empty = sites.filter(([, counts]) => !(counts?.offers > 0)).map(([site]) => site);
    if (mail.error) warnings.push({ kind: 'mail_failed', error: mail.error });
    else if (!sites.length) warnings.push({ kind: 'mail_none' });
    else if (empty.length) warnings.push({ kind: 'mail_empty', sites: empty });
  }
  const linkedin = payload.linkedin;
  if (isObject(linkedin) && linkedin.error) warnings.push({ kind: 'linkedin_failed', error: linkedin.error });
  else if (isObject(linkedin) && linkedin.incomplete === true) warnings.push({ kind: 'linkedin_incomplete' });
  const skipped = isObject(payload.skipped_sources) ? payload.skipped_sources : {};
  for (const missing of ['apify_token', 'mail_account']) {
    const sources = Object.keys(skipped).filter(name => skipped[name] === missing);
    if (sources.length) warnings.push({ kind: 'skipped', missing, sources });
  }
  if (needsToken && !warnings.some(warning => warning.kind === 'skipped' && warning.missing === 'apify_token')) warnings.push({ kind: 'token' });
  return warnings;
}

/** Does the AI find out what this offer pays, if it publishes no figure? Only while the page lists it, or leaves it out
 *  just for saying no salary (its text may say it): each one takes several searches (listlark/schedule/notice.py). */
export const paysLookedUp = (offer, context) => [null, 'no_salary'].includes(whyNotShown(offer, context)) && !yearlySalary(offer.salary);

/** The offers that still lack what the AI meters say, among the ones worth assessing (to review or to check):
 *  their fit, the reputation of a company that can be looked up, a personal criterion that is switched on, or what
 *  they pay if they publish no figure (see paysLookedUp). `wanted`: { reputation, salary (is each one looked up?), criteria
 *  (the ids switched on) }. */
export function missingScores(offers, context, { reputation = true, criteria = [], salary = false } = {}) {
  return offers.some(offer => offer.location_fit !== 'no' && !isOut(offer, context)
    && (!isObject(offer.fit) || (reputation && offer.reputation === undefined && companyKey(offer.company) !== '')
      || (salary && offer.salary_lookup === undefined && paysLookedUp(offer, context))
      || criteria.some(id => !isObject(offer.criteria?.[id]))));
}
