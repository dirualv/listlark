// The offers as the Offers screen works with them: read, without repeats, sorted into their lists, filtered, ordered,
// counted and written out. Every company, title, place and address here is invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setLanguage } from '../../web/js/i18n.js';
import * as postings from '../../web/js/postings.js';
import { perYear } from '../../web/js/salaryfilter.js';

setLanguage('es', 'es');
const NBSP = '\u00a0', NOW = new Date(2031, 2, 4, 12, 0).getTime();       // Tuesday 4 March 2031, noon
const hoursAgo = hours => new Date(NOW - hours * 3600000).toISOString();

// An offer as the server sends it (see offer() in listlark/server/payloads_v1.py)
function offer(id, changes = {}) {
  return {
    id, url: `https://jobs.example.com/${id}`, site: 'greenhouse', title: 'Staff Nurse', company: 'Acme Health', work_mode: 'onsite',
    locations: ['Lisbon, Portugal'], locations_more: 0, salary: null, logo_url: '', posted_date: '2031-03-04', posted_at: hoursAgo(3),
    location_fit: 'yes', location_reason: null, is_english: true, roles: ['Staff Nurse'], role_match: true, is_new: false, also_at: [],
    ...changes,
  };
}
const read = (...offers) => postings.readOffers({ updated_at: hoursAgo(1), offers }).offers;
const context = (changes = {}) => postings.makeContext({ now: NOW, maxAgeHours: 72, ...changes });
const view = (changes = {}) => ({ place: 'review', chips: new Set(), query: '', sort: 'fit', hideSeen: false, onlyCheck: false, site: '', minSalary: null, ...changes });
const ids = list => list.map(each => each.id);

test('what the server sends is read with care', () => {
  assert.equal(postings.readOffers(null), null);
  assert.equal(postings.readOffers({}), null, 'without a list of offers there is nothing to read');
  const payload = postings.readOffers({ updated_at: 5, offers: [offer('a', { url: 'javascript:alert(1)', locations: ['Porto', 7], also_at: [{ id: 'b', site: 'linkedin', url: 'ftp://x' }, 'odd'] }), { title: 'no id' }, 'odd', null] });
  assert.equal(payload.updated_at, null, 'a moment that is not a text counts as no sync');
  assert.deepEqual(ids(payload.offers), ['a'], 'entries that are not offers are left out');
  const [first] = payload.offers;
  assert.equal(first.url, '', 'only web addresses are kept as links');
  assert.deepEqual(first.locations, ['Porto']);
  assert.deepEqual(first.also_at, [{ id: 'b', site: 'linkedin', url: '' }]);
});

test('the same offer is shown once', () => {
  const list = read(
    offer('greenhouse:1', { also_at: [{ id: 'linkedin:9', site: 'linkedin', url: 'https://www.linkedin.com/jobs/view/9/' }] }),
    offer('greenhouse:1', { title: 'Repeated' }),                                                   // the same id again
    offer('linkedin:9', { site: 'linkedin', url: 'https://www.linkedin.com/jobs/view/9/' }),        // already a copy of the first
    offer('ashby:2', { url: 'https://jobs.example.com/acme/2' }),
    offer('ashby:3', { url: 'https://jobs.example.com/acme/2/apply', site: 'ashby' }),             // the same posting at its address
    offer('lever:4'),
  );
  assert.deepEqual(ids(list), ['greenhouse:1', 'ashby:2', 'lever:4'], 'the first one stays, in the order they came');
  assert.equal(list[0].title, 'Staff Nurse');
  assert.deepEqual(postings.idsOf(list[0]), ['greenhouse:1', 'linkedin:9']);
  assert.deepEqual(postings.idsOf(list[1]), ['ashby:2', 'ashby:3'], 'the other one becomes its copy');
});

test('the offers already among the applications are not offered again', () => {
  const applications = [{ link: 'https://jobs.example.com/acme/2/apply', company: '', role: '' }, { link: '', company: 'Ácme Héalth', role: 'Staff  Nurse' }];
  const ctx = context({ applications });
  assert.equal(postings.whyNotShown(offer('x', { url: 'https://jobs.example.com/acme/2', company: 'Globex' }), ctx), 'applied', 'by its link');
  assert.equal(postings.whyNotShown(offer('y', { url: '' }), ctx), 'applied', 'by its company and title, however they are written');
  assert.equal(postings.whyNotShown(offer('z', { company: 'Globex', also_at: [{ id: 'c', site: 'linkedin', url: 'https://jobs.example.com/acme/2/' }] }), ctx), 'applied', 'or by a copy');
  assert.equal(postings.whyNotShown(offer('w', { company: 'Globex' }), ctx), null);
});

test('the same job, however each site writes its company and its title', () => {
  // the server does the same (listlark/schedule/notice.py), and its tests read these cases too
  for (const { application: [company, role], offer: [name, title], same } of JSON.parse(readFileSync(new URL('../fixtures/offers/same_job.json', import.meta.url)))) {
    const ctx = context({ applications: [{ link: '', company, role }] });
    assert.equal(postings.whyNotShown(offer('v', { url: '', company: name, title }), ctx), same ? 'applied' : null, `${company} · ${role} / ${name} · ${title}`);
  }
});

test('an offer past the allowed age is not shown any more', () => {
  assert.equal(postings.isExpired(offer('a', { posted_at: hoursAgo(73) }), 72, NOW), true);
  assert.equal(postings.isExpired(offer('a', { posted_at: hoursAgo(71) }), 72, NOW), false);
  // only the day known: valid all of the day the limit falls on (72 h before noon of the 4th is noon of the 1st)
  assert.equal(postings.isExpired(offer('a', { posted_at: '', posted_date: '2031-03-01' }), 72, NOW), false);
  assert.equal(postings.isExpired(offer('a', { posted_at: '', posted_date: '2031-02-28' }), 72, NOW), true);
  assert.equal(postings.isExpired(offer('a', { posted_at: '', posted_date: '' }), 72, NOW), false, 'with no date it stays, to be checked');
  assert.equal(postings.isExpired(offer('a', { posted_at: hoursAgo(500) }), null, NOW), false, 'with no allowed age nothing expires');
});

test('every offer goes in one list, or in none', () => {
  const offers = read(
    offer('ok'), offer('doubt', { location_fit: 'maybe' }), offer('far', { location_fit: 'no' }),
    offer('gone', { also_at: [{ id: 'old-copy', site: 'linkedin', url: '' }] }), offer('excluded', { company: 'GLOBEX s.a.' }),
    offer('other-role', { role_match: false }), offer('spanish', { is_english: false }), offer('unknown-language', { is_english: null }),
  );
  const ctx = context({ discarded: { 'old-copy': '2031-03-01' }, excluded: [{ name: 'Globex SA', since: '' }], onlyRoleMatches: true, onlyEnglish: true });
  const places = Object.fromEntries(offers.map(each => [each.id, postings.placeOf(each, ctx)]));
  assert.deepEqual(places, {
    ok: 'review', doubt: 'review', far: 'nofit', gone: 'discarded', excluded: 'discarded', 'other-role': null, spanish: null, 'unknown-language': 'review',
  });
  assert.deepEqual(postings.placeCounts(offers, ctx), { review: 3, discarded: 2, nofit: 1, below: 0, nosalary: 0 });
  assert.deepEqual(postings.placeCounts(offers, context()), { review: 7, discarded: 0, nofit: 1, below: 0, nosalary: 0 }, 'without what the user has done, nor the filters that are kept');
});

test('the list the user sees: quick filters that combine, more filters, the search', () => {
  const offers = read(
    offer('a', { title: 'Staff Nurse - Cardiology', is_new: true, work_mode: 'remote', fit: { score: 90 }, salary: { min: 40000, max: 50000, currency: 'EUR', period: 'YEAR' } }),
    offer('b', { title: 'Legal Counsel', company: 'Borealis Légal', is_new: true, fit: { score: 60 }, site: 'ashby' }),
    offer('c', { title: 'Marketing Lead', work_mode: 'remote', location_fit: 'maybe', fit: { score: 80 }, salary: { min: 3000, max: 3500, currency: 'EUR', period: 'MONTH' } }),
    offer('d', { title: 'Staff Nurse', is_new: true, site: 'linkedin', also_at: [{ id: 'e', site: 'wellfound', url: '' }], salary: { min: 90000, max: 95000, currency: 'USD', period: '' } }),
  );
  const ctx = context({ visited: { d: '2031-03-04' } });
  const seen = changes => ids(postings.visibleOffers(offers, ctx, view(changes), postings.placeOptions(null)));
  assert.deepEqual(seen({}), ['a', 'c', 'b', 'd'], 'best fit first; the one without a fit last');
  assert.deepEqual(seen({ chips: new Set(['fresh']) }), ['a', 'b'], 'opened ones are not new any more');
  assert.deepEqual(seen({ chips: new Set(['fresh', 'remote']) }), ['a'], 'quick filters add up');
  assert.deepEqual(seen({ chips: new Set(['goodFit']) }), ['a', 'c']);
  assert.deepEqual(seen({ chips: new Set(['salary']) }), ['a', 'c', 'd']);
  assert.deepEqual(seen({ hideSeen: true }), ['a', 'c', 'b']);
  assert.deepEqual(seen({ onlyCheck: true }), ['c']);
  assert.deepEqual(seen({ site: 'wellfound' }), ['d'], 'a site where one of its copies is');
  assert.deepEqual(seen({ role: 'Legal Counsel' }), []);
  assert.deepEqual(seen({ role: 'Staff Nurse' }), ['a', 'c', 'b', 'd'], 'the roles it was found for');
  assert.deepEqual(seen({ minSalary: { amount: 40000, currency: 'EUR' } }), ['a', 'c'], 'the top of the range reaches it, a month counts twelve times');
  assert.deepEqual(seen({ minSalary: { amount: 45000, currency: 'EUR' } }), ['a']);
  assert.deepEqual(seen({ query: 'legal borealis' }), ['b'], 'every word, in any order, without accents');
  assert.deepEqual(seen({ query: 'remoto' }), ['a', 'c'], 'the work mode in words is searched too');
  assert.deepEqual(seen({ query: 'wellfound' }), ['d'], 'and the sites');
  assert.deepEqual(postings.chipCounts(offers, ctx, view()), { fresh: 2, auto: 0, goodFit: 2, remote: 2, salary: 3 });
  assert.deepEqual(postings.chipCounts(offers, ctx, view({ hideSeen: true })), { fresh: 2, auto: 0, goodFit: 2, remote: 2, salary: 2 }, 'quick filters count within "more filters"');
});

test('orders: the highest first, the unknown last, and equal ones the most recent first', () => {
  const offers = read(
    offer('old', { posted_at: hoursAgo(30), fit: { score: 70 }, criteria: { calm: { score: 20 } }, reputation: { score: 50 }, salary: { min: 28, max: 34, currency: 'GBP', period: 'HOUR' } }),
    offer('new', { posted_at: hoursAgo(2), fit: { score: 70 }, criteria: { calm: { score: 90 } }, reputation: null, salary: { text: 'Competitivo' } }),
    offer('day', { posted_at: '', posted_date: '2031-03-03', reputation: { score: 81 }, salary: { min: 60000, max: 60000, currency: 'EUR', period: '' } }),
    offer('none', { posted_at: '', posted_date: '', fit: { score: 95 } }),
  );
  const order = (sort, criterion) => ids(postings.sortOffers(offers, sort, criterion));
  assert.deepEqual(order('fit'), ['none', 'new', 'old', 'day']);
  assert.deepEqual(order('recent'), ['new', 'old', 'day', 'none'], 'a day alone counts from its start');
  assert.deepEqual(order('salary'), ['day', 'old', 'new', 'none'], 'over a year of 1760 hours: 34 an hour is a little less than 60 000 a year');
  assert.deepEqual(order('company'), ['day', 'old', 'new', 'none']);
  assert.deepEqual(order('criterion', 'calm'), ['new', 'old', 'day', 'none']);
  assert.deepEqual(order('nonsense'), order('fit'));
});

test('salaries are written as the language writes them', () => {
  const text = postings.salaryText;
  assert.equal(text({ min: 32000, max: 38000, currency: 'EUR', period: 'YEAR' }), '32–38 k €');
  assert.equal(text({ min: 60000, max: 60000, currency: 'EUR', period: '' }), '60 k €');
  assert.equal(text({ min: 95500, max: 135000, currency: 'USD', period: '' }), '95,5–135 k $');
  assert.equal(text({ min: 3200, max: 3900, currency: 'EUR', period: 'MONTH' }), '3,2–3,9 k €/mes');
  assert.equal(text({ min: 28, max: 34.5, currency: 'GBP', period: 'HOUR' }), '28–34,5 £/h');
  assert.equal(text({ min: 800, max: 1200, currency: 'CHF', period: 'WEEK' }), '800–1200 CHF/semana');
  assert.equal(text({ min: 90000, max: 120000, currency: 'CAD', period: 'YEAR' }), '90–120 k CAD', 'not US dollars');
  assert.equal(text({ min: 500, max: 500, currency: '', period: 'DAY' }), '500/día', 'with no currency its place is left empty');
  assert.equal(text({ min: 40000, max: 45000, currency: '€', period: '' }), '40–45 k €', 'a sign instead of a code is written as it is');
  assert.equal(text({ text: '  Competitivo ' }), 'Competitivo');
  assert.equal(text(null), '');
  assert.equal(text({ min: 'many', max: 3 }), '');
  assert.deepEqual(postings.yearlySalary({ min: 20, max: 30, currency: 'gbp', period: 'HOUR' }), { min: 35200, max: 52800, currency: 'GBP' });
  for (const period of ['', 'YEAR', 'MONTH', 'WEEK', 'DAY', 'HOUR']) {
    assert.equal(postings.yearlySalary({ min: 1, max: 1, currency: 'EUR', period }).max, perYear(1, period), 'the same year as the minimum of the settings');
  }
  assert.equal(postings.yearlySalary({ text: 'Competitivo' }), null);
});

test('salaries are written the way each language writes them', () => {
  const text = postings.salaryText;
  try {
    setLanguage('en', 'en-US');
    assert.equal(text({ min: 32000, max: 38000, currency: 'EUR', period: 'YEAR' }), '€32k–38k');
    assert.equal(text({ min: 95500, max: 135000, currency: 'USD', period: '' }), '$95.5k–135k');
    assert.equal(text({ min: 3200, max: 3900, currency: 'EUR', period: 'MONTH' }), '€3.2k–3.9k/month');
    assert.equal(text({ min: 28, max: 34.5, currency: 'GBP', period: 'HOUR' }), '£28–34.5/hr');
    assert.equal(text({ min: 800, max: 1200, currency: 'CHF', period: 'WEEK' }), 'CHF 800–1,200/week', 'a sign made of letters keeps its space');
    assert.equal(text({ min: 90000, max: 120000, currency: 'CAD', period: 'YEAR' }), 'CA$90k–120k');
    assert.equal(text({ min: 45000, max: 45000, currency: 'SEK', period: 'MONTH' }), 'SEK 45k/month');
    assert.equal(text({ min: 60000, max: 60000, currency: '', period: '' }), '60k');
    setLanguage('de', 'de-DE');
    assert.equal(text({ min: 32000, max: 38000, currency: 'EUR', period: 'YEAR' }), '32–38 Tsd. €');
    assert.equal(text({ min: 3200, max: 3900, currency: 'EUR', period: 'MONTH' }), '3,2–3,9 Tsd. €/Monat');
    assert.equal(text({ min: 28, max: 34.5, currency: 'GBP', period: 'HOUR' }), '28–34,5 £/Std.');
    assert.equal(text({ min: 800, max: 1200, currency: 'CHF', period: 'WEEK' }), '800–1.200 CHF/Woche');
  } finally {
    setLanguage('es', 'es');
  }
});

test('the steps of the minimum salary come from the salaries of the list, in the currency most of them use', () => {
  const offers = read(
    offer('a', { salary: { min: 30000, max: 42000, currency: 'EUR', period: '' } }), offer('b', { salary: { min: 4000, max: 5000, currency: 'EUR', period: 'MONTH' } }),
    offer('c', { salary: { min: 90000, max: 120000, currency: 'USD', period: '' } }), offer('d', { salary: { text: 'Competitivo' } }), offer('e'),
  );
  assert.deepEqual(postings.salarySteps(offers), { currency: 'EUR', amounts: [50000, 60000] });
  assert.deepEqual(postings.salarySteps(read(offer('x'))), { currency: '', amounts: [] });
});

test('places are short, in the user\'s own names, and remote work says so first', () => {
  const options = postings.placeOptions({ home_country_pattern: 'portugal', place_aliases: [['^Lisbon$', 'Lisboa', 'i'], ['^Porto$', 'Oporto', 'i'], ['(', 'broken']] });
  const where = changes => postings.whereText(read(offer('a', changes))[0], options);
  assert.equal(where({ locations: ['Lisbon, Lisbon District, Portugal'], work_mode: 'hybrid' }), 'Lisboa · Híbrido');
  assert.equal(where({ locations: ['Greater Porto Area', 'Lisbon, Portugal'], work_mode: '' }), 'Oporto / Lisboa');
  assert.equal(where({ locations: ['Lisbon, Portugal', 'Lisbon', 'Porto, Portugal', 'Faro, Portugal', 'Braga, Portugal'], work_mode: 'onsite', locations_more: 2 }), 'Lisboa / Oporto / Faro y 3 más · Presencial', 'the same place twice is one, and the ones the server left out are counted');
  assert.equal(where({ locations: ['Berlin, Germany'], location_fit: 'no' }), 'Berlin, Germany · Presencial', 'out of the user\'s country, when it does not fit, it is left whole');
  assert.equal(where({ locations: ['Remote - Europe'], work_mode: 'remote' }), 'En remoto · Europe');
  assert.equal(where({ locations: ['Remote (Portugal)', 'Remote'], work_mode: 'remote' }), 'En remoto · Portugal');
  assert.equal(where({ locations: ['Remote'], work_mode: 'remote' }), 'En remoto');
  assert.equal(where({ locations: [], work_mode: '' }), '');
  assert.equal(postings.placesText(read(offer('a', { locations: ['Porto, Portugal'] }))[0]), 'Porto', 'without settings, only the city');
});

test('how long ago an offer was published', () => {
  const age = changes => postings.ageText(read(offer('a', changes))[0], NOW);
  assert.equal(age({ posted_at: hoursAgo(3) }), 'hace 3 h');
  assert.equal(age({ posted_at: new Date(NOW + 600000).toISOString() }), 'ahora', 'a clock a little ahead is not the future');
  assert.equal(age({ posted_at: '', posted_date: '2031-03-03' }), 'ayer');
  assert.equal(age({ posted_at: '', posted_date: '2031-03-01' }), 'hace 3 días');
  assert.equal(age({ posted_at: '', posted_date: '' }), '');
});

test('what the figures amount to', () => {
  assert.deepEqual([80, 79, 60, 59].map(postings.fitBand), ['high', 'mid', 'mid', 'low']);
  assert.deepEqual([{ score: 75 }, { score: 74 }, { score: 50 }, { score: 49 }, { score: 99, tentative: true }].map(postings.fitVerdict), ['good', 'fair', 'fair', 'poor', 'tentative']);
  assert.deepEqual([70, 69, 50, 49].map(postings.reputationVerdict), ['good', 'fair', 'fair', 'poor']);
  assert.deepEqual([75, 74, 55, 54].map(postings.sectionVerdict), [0, 1, 1, 2]);
  assert.equal(postings.siteName('linkedin'), 'LinkedIn');
  assert.equal(postings.siteName('teamtailor'), 'Teamtailor', 'a site this page does not know, by its code');
  assert.equal(postings.siteName(''), '');
});

test('what Summary says, and the offers it shows first', () => {
  const offers = read(
    offer('a', { fit: { score: 92 } }), offer('b', { is_new: true, fit: { score: 60 } }), offer('c', { is_new: true, fit: { score: 80 } }),
    offer('d', { is_new: true }), offer('e', { is_new: true, fit: { score: 99 } }), offer('f', { location_fit: 'no', is_new: true }),
  );
  const ctx = context({ visited: { e: '2031-03-04' } });
  assert.deepEqual(postings.offersSummary(offers, ctx), { fresh: 3, toReview: 5, goodFit: 3 });
  assert.deepEqual(ids(postings.topOffers(offers, ctx, 4)), ['c', 'b', 'd', 'e'], 'the new ones first, then the ones that fit best');
});

test('what a sync that has just finished brought, and what it left out', () => {
  const payload = postings.readOffers({
    updated_at: hoursAgo(0), too_old_count: 12, closed_count: 0,
    offers: [offer('a', { is_new: true }), offer('b'), offer('c', { location_fit: 'no' }), offer('d', { is_english: false }), offer('e')],
  });
  const summary = postings.syncSummary(payload, context({ discarded: { e: '2031-03-04' }, onlyEnglish: true }));
  assert.deepEqual(summary, { total: 2, fresh: 1, out: { location: 1, language: 1, discarded: 1, old: 12 } });
});

test('what went wrong in a sync is told by kind', () => {
  const kinds = changes => postings.syncWarnings({ offers: [], ...changes }).map(warning => warning.kind);
  assert.deepEqual(kinds({}), []);
  assert.deepEqual(postings.syncWarnings({ incomplete: true, google_error: { code: 'apify_no_credit', params: {} } }), [{ kind: 'google_failed', error: { code: 'apify_no_credit', params: {} } }]);
  assert.deepEqual(kinds({ incomplete: true }), ['incomplete']);
  const offline = { code: 'host_not_found', params: { host: 'greenhouse.io' } };
  assert.deepEqual(postings.syncWarnings({ boards_error: offline, unread_boards: 101 }), [{ kind: 'boards_failed', error: offline }], 'said once');
  assert.deepEqual(kinds({ unread_boards: 100 }), [], 'some boards always fail');
  assert.deepEqual(postings.syncWarnings({ unread_boards: 101 }), [{ kind: 'boards', count: 101 }]);
  assert.deepEqual(kinds({ email: null, linkedin: null }), [], 'a source that did not run says nothing');
  assert.deepEqual(kinds({ email: { sites: {}, error: { code: 'mail_unreachable', params: {} } } }), ['mail_failed']);
  assert.deepEqual(kinds({ email: { sites: {}, error: null } }), ['mail_none']);
  assert.deepEqual(postings.syncWarnings({ email: { sites: { linkedin: { mails: 2, offers: 5 }, wellfound: { mails: 1, offers: 0 } }, error: null } }), [{ kind: 'mail_empty', sites: ['wellfound'] }]);
  assert.deepEqual(kinds({ linkedin: { error: { code: 'apify_unreachable', params: {} }, incomplete: true } }), ['linkedin_failed']);
  assert.deepEqual(kinds({ linkedin: { error: null, incomplete: true } }), ['linkedin_incomplete']);
  assert.deepEqual(postings.syncWarnings({ skipped_sources: { google_apify: 'apify_token', linkedin_apify: 'apify_token', email_alerts: 'mail_account' } }), [
    { kind: 'skipped', missing: 'apify_token', sources: ['google_apify', 'linkedin_apify'] }, { kind: 'skipped', missing: 'mail_account', sources: ['email_alerts'] }]);
  assert.deepEqual(kinds({ incomplete: true, google_error: { code: 'apify_token_invalid', params: {} } }, true), ['google_failed']);
  assert.deepEqual(postings.syncWarnings({ incomplete: true, google_error: { code: 'apify_token_invalid', params: {} } }, true).map(warning => warning.kind), ['google_failed', 'token']);
});

test('what the AI meters say is put on the offers, and what is still to be assessed is known', () => {
  const offers = read(offer('a'), offer('b', { location_fit: 'no' }), offer('c', { company: '', fit: { score: 50 } }));
  assert.equal(postings.missingScores(offers, context()), true);
  assert.equal(postings.mergeResults(offers, { fit: { a: { score: 70 } }, reputation: { a: null, zzz: null } }), true);
  assert.deepEqual([offers[0].fit, offers[0].reputation], [{ score: 70 }, null]);
  assert.equal(postings.mergeResults(offers, { fit: { a: { score: 70 } } }), false, 'the same again changes nothing');
  assert.equal(postings.missingScores(offers, context()), false, 'one that does not fit is not assessed, and a company without a name cannot be looked up');
  assert.equal(postings.missingScores(read(offer('x')), context({ discarded: { x: '2031-03-04' } })), false, 'nor one the user has discarded');
  assert.equal(postings.mergeResults(offers, null), false);
});

// What the AI found out about the pay of an offer that publishes none (salary_lookup() in listlark/server/payloads_v1.py)
const yearly = (min, max, currency = 'EUR') => ({ min, max, currency, period: 'YEAR' });
const lookup = (salary, basis = 'market', changes = {}) => ({ basis, salary, why: 'Similar clinics pay that.', source_links: [], outdated: [], ...changes });

test('what an offer pays: what it says or, if it says no figure, what the AI estimates, always written as an estimate', () => {
  const [stated, estimated, words, unknown, nothing] = read(
    offer('stated', { salary: yearly(40000, 50000), salary_lookup: lookup(yearly(70000, 80000)) }),
    offer('estimated', { salary_lookup: lookup(yearly(45000, 55000)) }),
    offer('words', { salary: { text: 'Competitive' }, salary_lookup: lookup(yearly(60000, 70000), 'company') }),
    offer('unknown', { salary: { text: 'Competitive' }, salary_lookup: lookup(null, 'unknown') }),
    offer('nothing'),
  );
  assert.deepEqual(postings.payOf(stated), { salary: yearly(40000, 50000), estimated: false }, 'what the offer says comes first');
  assert.equal(postings.payText(stated), postings.salaryText(yearly(40000, 50000)));
  assert.deepEqual(postings.payOf(estimated), { salary: yearly(45000, 55000), estimated: true });
  assert.equal(postings.payText(estimated), '≈ ' + postings.salaryText(yearly(45000, 55000)));
  assert.equal(postings.payOf(words).estimated, true, 'a figure says more than "competitive"');
  assert.deepEqual([stated, estimated, words, unknown, nothing].map(postings.replacedText), ['', '', 'Competitive', '', ''],
    'what the site published is still said');
  assert.deepEqual([postings.payText(unknown), postings.payOf(unknown).estimated], ['Competitive', false]);
  assert.deepEqual([postings.payOf(nothing), postings.payText(nothing)], [null, '']);
  // with the estimates hidden, everything is as if there were none
  assert.deepEqual([postings.payOf(estimated, false), postings.payText(estimated, false), postings.payText(words, false)], [null, '', 'Competitive']);
});

test('an offer that only says where its salary starts, or how far it goes, is written so, and its unknown top hides nothing', () => {
  const only = end => ({ ...yearly(50000, 50000), only: end });
  const [from, upTo] = read(offer('from', { salary: only('min') }), offer('up_to', { salary: only('max') }));
  assert.deepEqual([postings.payText(from), postings.payText(upTo)], [`desde ${postings.salaryText(yearly(50000, 50000))}`, `hasta ${postings.salaryText(yearly(50000, 50000))}`]);
  assert.equal(postings.salaryText({ min: 20, max: 20, currency: 'EUR', period: 'HOUR', only: 'min' }), `desde ${postings.salaryText({ min: 20, max: 20, currency: 'EUR', period: 'HOUR' })}`);
  const minimum = amount => context({ minSalary: { amount, currency: 'EUR', period: 'YEAR' } });
  assert.deepEqual([from, upTo].map(each => postings.placeOf(each, minimum(55000))), ['review', 'below']);
  assert.deepEqual([from, upTo].map(each => postings.placeOf(each, minimum(40000))), ['review', 'review']);
});

test('an estimate counts to sort and to filter in the list, but it never hides an offer nor passes for a stated salary', () => {
  const offers = read(offer('low', { salary: yearly(30000, 40000) }), offer('guess', { salary_lookup: lookup(yearly(60000, 70000)) }), offer('high', { salary: yearly(80000, 90000) }), offer('none'));
  assert.deepEqual(ids(postings.sortOffers(offers, 'salary')), ['high', 'guess', 'low', 'none']);
  assert.deepEqual(ids(postings.sortOffers(offers, 'salary', '', { estimates: false })), ['high', 'low', 'guess', 'none']);
  assert.deepEqual(ids(postings.sortOffers(offers, 'salary', '', { withoutSalaryLast: true })), ['high', 'low', 'guess', 'none'], 'those that say no salary, last if the settings ask for it');
  const from = { amount: 65000, currency: 'EUR' };
  assert.deepEqual(ids(offers.filter(each => postings.reachesSalary(each, from))), ['guess', 'high']);
  assert.deepEqual(ids(offers.filter(each => postings.reachesSalary(each, from, false))), ['high']);
  const [low, guess] = offers;
  assert.deepEqual(postings.salarySteps([low, guess]), { currency: 'EUR', amounts: [40000, 50000, 60000, 70000] });
  assert.deepEqual(postings.salarySteps([low, guess], undefined, false), { currency: 'EUR', amounts: [40000] });
  assert.equal(postings.chipCounts(offers, context(), view()).salary, 2, 'the quick filter is for the ones that say it');
  // the minimum of the settings, and leaving out the offers without a salary: only what an offer says counts
  const minimum = context({ minSalary: { amount: 100000, currency: 'EUR', period: 'YEAR' } });
  assert.deepEqual(offers.map(each => postings.placeOf(each, minimum)), ['below', 'review', 'below', 'review'], 'an estimate below the minimum stays');
  assert.equal(postings.placeOf(offers[1], context({ withoutSalary: 'hide' })), 'nosalary', 'and it does not bring back one that says none');
});

test('what the AI finds out about the pay is put on the offers, and only the ones that need it are waited for', () => {
  const offers = read(offer('a'), offer('b', { salary: yearly(40000, 50000) }), offer('c'), offer('d', { location_fit: 'no' }));
  for (const each of offers) { each.fit = { score: 70 }; each.reputation = null; }
  assert.equal(postings.missingScores(offers, context()), false, 'nobody looks salaries up');
  assert.equal(postings.missingScores(offers, context(), { salary: true }), true);
  const results = { fit: {}, reputation: {}, salary: { a: lookup(yearly(45000, 55000)), c: lookup(yearly(50000, 60000), 'offer') } };
  assert.equal(postings.mergeResults(offers, results), true);
  assert.equal(postings.mergeResults(offers, results), false, 'the same again changes nothing');
  assert.equal(offers[0].salary, null, 'an estimate is never the salary of the offer');
  assert.deepEqual([offers[2].salary, postings.payOf(offers[2]).estimated], [yearly(50000, 60000), false], 'what its text says is');
  assert.equal(postings.missingScores(offers, context(), { salary: true }), false, 'one with figures and one that does not fit are not looked up');
  offers[0].salary_lookup = lookup(null, 'unknown');
  assert.equal(postings.missingScores(offers, context(), { salary: true }), false, 'nor one for which nothing was found');
  // only the offers that are listed: each one takes several searches
  const [other] = read(offer('other', { is_english: false, fit: { score: 70 }, reputation: null }));
  const waits = changes => postings.missingScores([other], context(changes), { salary: true });
  assert.deepEqual([waits(), waits({ onlyEnglish: true })], [true, false]);
  assert.deepEqual([waits({ discarded: { other: '2031-03-04' } }), waits({ withoutSalary: 'hide' })], [false, true], 'the text of one hidden for saying no salary may say it');
});

test('the personal criteria: their results come whole, an order can follow one, and one switched on is still to assess', () => {
  const offers = read(offer('a'), offer('b'), offer('c'));
  assert.equal(postings.mergeResults(offers, { fit: {}, reputation: {}, criteria: { a: { care: { score: 80 } }, b: { care: { score: 20 } } } }), true);
  assert.deepEqual(offers.map(each => each.criteria?.care?.score ?? null), [80, 20, null]);
  assert.equal(postings.mergeResults(offers, { fit: {}, reputation: {}, criteria: { a: { care: { score: 80 } } } }), true, 'the one of b is gone (its criterion was deleted)');
  assert.equal(offers[1].criteria, undefined);
  assert.equal(postings.mergeResults(offers, { fit: { c: { score: 50 } } }), true, 'an answer without criteria leaves them as they are');
  assert.equal(offers[0].criteria.care.score, 80);
  offers[1].criteria = { care: { score: 95 } };
  assert.deepEqual(postings.sortOffers(offers, 'criterion', 'care').map(each => each.id), ['b', 'a', 'c'], 'the highest first; without one, last');
  const ctx = context();
  for (const each of offers) { each.fit = { score: 70 }; each.reputation = null; }
  assert.equal(postings.missingScores(offers, ctx), false);
  assert.equal(postings.missingScores(offers, ctx, { criteria: ['care'] }), true, 'c has no result for a criterion switched on');
  delete offers[2].reputation;
  assert.equal(postings.missingScores(offers, ctx, { reputation: false }), false, 'a reputation that is not assessed is not waited for');
});
