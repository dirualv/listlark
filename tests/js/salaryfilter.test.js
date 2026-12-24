// The minimum salary of the settings and the offers that say no salary: which are below it, which are unknown, and
// where the Offers screen puts each one. Every company, title and figure here is invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import { setLanguage } from '../../web/js/i18n.js';
import * as salaries from '../../web/js/salaryfilter.js';
import * as postings from '../../web/js/postings.js';

setLanguage('es', 'es');
const NOW = new Date(2031, 2, 4, 12, 0).getTime();
const hoursAgo = hours => new Date(NOW - hours * 3600000).toISOString();
const MINIMUM = { amount: 40000, currency: 'EUR', period: 'year' };

function offer(id, salary = null, changes = {}) {
  return {
    id, url: `https://jobs.example.com/${id}`, site: 'greenhouse', title: 'Staff Nurse', company: 'Acme Health', work_mode: 'onsite',
    locations: ['Lisbon, Portugal'], locations_more: 0, salary, logo_url: '', posted_date: '2031-03-04', posted_at: hoursAgo(3),
    location_fit: 'yes', location_reason: null, is_english: true, roles: ['Staff Nurse'], role_match: true, is_new: false, also_at: [],
    ...changes,
  };
}
const pay = (min, max, currency = 'EUR', period = 'YEAR') => ({ min, max, currency, period });
const read = (...offers) => postings.readOffers({ updated_at: hoursAgo(1), offers }).offers;
const context = changes => postings.makeContext({ now: NOW, maxAgeHours: 72, ...changes });
const ids = list => list.map(each => each.id);

test('a salary over a year: 12 months, 220 days, 1760 hours', () => {
  assert.equal(salaries.perYear(3000, 'month'), 36000);
  assert.equal(salaries.perYear(200, 'DAY'), 44000);
  assert.equal(salaries.perYear(25, 'hour'), 44000);
  assert.equal(salaries.perYear(1000, 'week'), 44000, 'a week is one fifth of 220 days');
  assert.equal(salaries.perYear(50000, ''), 50000, 'no period: a year');
  assert.equal(salaries.perYear(50000), 50000);
  assert.ok(Number.isNaN(salaries.perYear(50000, 'fortnight')), 'a period nobody knows');
  assert.ok(Number.isNaN(salaries.perYear('50000', 'year')));
});

test('the minimum and the rule for offers without salary are read with care', () => {
  assert.deepEqual(salaries.readMinimum({ amount: 40000, currency: 'eur', period: 'year' }), MINIMUM);
  assert.deepEqual(salaries.readMinimum({ amount: 3000, currency: 'GBP' }), { amount: 3000, currency: 'GBP', period: 'year' }, 'no period: a year');
  for (const nothing of [null, undefined, 40000, { amount: 0, currency: 'EUR' }, { amount: 40000, currency: 'euro' }, { amount: '40000', currency: 'EUR' }, []]) {
    assert.equal(salaries.readMinimum(nothing), null, JSON.stringify(nothing));
  }
  assert.equal(salaries.readPolicy('last'), 'last');
  assert.equal(salaries.readPolicy('hide'), 'hide');
  assert.equal(salaries.readPolicy('nonsense'), 'show', 'the default, recommended');
  assert.equal(salaries.readPolicy(undefined), 'show');
});

test('an offer says a salary with a figure or a text; otherwise it says none', () => {
  assert.equal(salaries.hasSalary(pay(30000, 40000)), true);
  assert.equal(salaries.hasSalary({ text: 'Competitive' }), true);
  assert.equal(salaries.hasSalary({ text: '  ' }), false);
  assert.equal(salaries.hasSalary({ min: 30000 }), false, 'as the list writes it: a range needs both ends');
  assert.equal(salaries.hasSalary(null), false);
  assert.equal(salaries.hasSalary(undefined), false);
});

test('below the minimum only when it can be known for sure: the top of the range, in the same currency', () => {
  const verdict = (salary, minimum = MINIMUM) => salaries.salaryVerdict({ salary }, minimum);
  assert.equal(verdict(pay(30000, 39999)), 'below');
  assert.equal(verdict(pay(30000, 40000)), 'meets', 'the top of the range reaching it is enough');
  assert.equal(verdict(pay(30000, 45000)), 'meets');
  assert.equal(verdict(pay(3000, 3500, 'EUR', 'MONTH')), 'meets', '3500 a month is 42000 a year');
  assert.equal(verdict(pay(2800, 3200, 'EUR', 'MONTH')), 'below', '3200 a month is 38400 a year');
  assert.equal(verdict(pay(150, 180, 'eur', 'DAY')), 'below', '180 a day is 39600 a year');
  assert.equal(verdict(pay(20, 25, 'EUR', 'HOUR')), 'meets', '25 an hour is 44000 a year');
  assert.equal(verdict(pay(23500, 31500, 'USD')), 'unknown', 'another currency is never compared');
  assert.equal(verdict(pay(23500, 31500, '')), 'unknown', 'nor an unknown one');
  assert.equal(verdict(pay(23500, 31500, 'EUR', 'FORTNIGHT')), 'unknown', 'nor an unknown period');
  assert.equal(verdict({ text: 'Up to 30k' }), 'unknown', 'a text cannot be read: it is never hidden');
  assert.equal(verdict(pay(23500, 31500), null), 'unknown', 'without a minimum nothing is below it');
  assert.equal(verdict(null), 'none');
  assert.equal(verdict(undefined, null), 'none');
  assert.equal(verdict(pay(2500, 2500, 'EUR', 'MONTH'), { amount: 3000, currency: 'EUR', period: 'month' }), 'below', 'a minimum by the month');
  assert.equal(verdict(pay(36000, 36000), { amount: 3000, currency: 'EUR', period: 'month' }), 'meets');
});

test('what the form of the minimum sends', () => {
  assert.deepEqual(salaries.minimumRequest('40000', 'EUR', 'year'), MINIMUM);
  assert.deepEqual(salaries.minimumRequest(' 40000 ', 'eur', 'year'), MINIMUM);
  assert.deepEqual(salaries.minimumRequest('40.000', 'EUR', 'year'), MINIMUM);
  assert.deepEqual(salaries.minimumRequest('40,000', 'EUR', 'year'), MINIMUM);
  assert.deepEqual(salaries.minimumRequest("40'000", 'EUR', 'year'), MINIMUM);
  assert.deepEqual(salaries.minimumRequest('40.000,00', 'EUR', 'year'), MINIMUM);
  assert.deepEqual(salaries.minimumRequest('1,250.50', 'EUR', 'month'), { amount: 1250.5, currency: 'EUR', period: 'month' });
  assert.deepEqual(salaries.minimumRequest('40 000', 'EUR', 'year'), MINIMUM, 'thousands apart with spaces');
  assert.deepEqual(salaries.minimumRequest('22,5', 'EUR', 'hour'), { amount: 22.5, currency: 'EUR', period: 'hour' }, 'a decimal comma');
  assert.deepEqual(salaries.minimumRequest('22.5', 'EUR', 'hour'), { amount: 22.5, currency: 'EUR', period: 'hour' }, 'a decimal point');
  assert.equal(salaries.minimumRequest('', 'EUR', 'year'), null, 'empty: no minimum');
  assert.equal(salaries.minimumRequest('  ', 'EUR', 'year'), null);
  assert.equal(salaries.minimumRequest('lots', 'EUR', 'year'), undefined);
  assert.equal(salaries.minimumRequest('-5', 'EUR', 'year'), undefined);
  assert.equal(salaries.minimumRequest('40000', 'EUR', 'decade'), undefined);
  assert.equal(salaries.minimumRequest('40000', '€', 'year'), undefined);
});

test('the currency the form starts with', () => {
  assert.equal(salaries.startingCurrency({ amount: 1, currency: 'CHF', period: 'year' }, []), 'CHF', 'the one saved');
  assert.equal(salaries.startingCurrency(null, [offer('a', pay(1, 2, 'GBP')), offer('b', pay(1, 2, 'gbp')), offer('c', pay(1, 2, 'EUR')), offer('d')]), 'GBP', 'the one most offers are paid in');
  assert.equal(salaries.startingCurrency(null, []), 'EUR');
  assert.ok(salaries.CURRENCIES.includes('EUR') && salaries.CURRENCIES.every(code => /^[A-Z]{3}$/.test(code)));
});

test('offers below the minimum leave the list to review: they are counted, and have a list of their own', () => {
  const offers = read(
    offer('low', pay(30000, 35000)), offer('fine', pay(40000, 50000)), offer('dollars', pay(10000, 20000, 'USD')),
    offer('text', { text: 'Competitive' }), offer('none'), offer('far', pay(10000, 20000), { location_fit: 'no' }),
  );
  const ctx = context({ minSalary: MINIMUM });
  assert.equal(postings.whyNotShown(offers[0], ctx), 'salary');
  assert.equal(postings.placeOf(offers[0], ctx), 'below');
  assert.equal(postings.placeOf(offers[5], ctx), 'nofit', 'not fitting where the user works comes first');
  assert.deepEqual(postings.placeCounts(offers, ctx), { review: 4, discarded: 0, nofit: 1, below: 1, nosalary: 0 });
  assert.deepEqual(ids(postings.visibleOffers(offers, ctx, { place: 'below', chips: new Set(), query: '', sort: 'recent' })), ['low']);
  assert.deepEqual(postings.syncSummary({ offers }, ctx).out, { location: 1, salary: 1 });
  // the minimum as the settings keep it is checked: something that is not one is no minimum
  assert.deepEqual(postings.placeCounts(offers, context({ minSalary: { amount: 'lots' } })), { review: 5, discarded: 0, nofit: 1, below: 0, nosalary: 0 });
});

test('offers without a salary: shown (the default), shown last, or hidden and counted', () => {
  const offers = read(
    offer('none-new', null, { posted_at: hoursAgo(1) }), offer('paid-old', pay(40000, 50000), { posted_at: hoursAgo(10) }),
    offer('none-old', null, { posted_at: hoursAgo(20) }), offer('paid-new', pay(45000, 55000), { posted_at: hoursAgo(2) }),
    offer('text', { text: 'Competitive' }, { posted_at: hoursAgo(30) }),
  );
  const view = { place: 'review', chips: new Set(), query: '', sort: 'recent' };
  assert.deepEqual(ids(postings.visibleOffers(offers, context(), view)), ['none-new', 'paid-new', 'paid-old', 'none-old', 'text'], 'shown as they come');
  assert.deepEqual(ids(postings.visibleOffers(offers, context({ withoutSalary: 'last' }), view)), ['paid-new', 'paid-old', 'text', 'none-new', 'none-old'],
    'after the ones with a salary (a text is a salary), in the same order among themselves');
  assert.deepEqual(ids(postings.visibleOffers(offers, context({ withoutSalary: 'last' }), { ...view, sort: 'salary' })), ['paid-new', 'paid-old', 'text', 'none-new', 'none-old'],
    'whatever the order chosen');
  const hidden = context({ withoutSalary: 'hide' });
  assert.equal(postings.whyNotShown(offers[0], hidden), 'no_salary');
  assert.deepEqual(postings.placeCounts(offers, hidden), { review: 3, discarded: 0, nofit: 0, below: 0, nosalary: 2 });
  assert.deepEqual(ids(postings.visibleOffers(offers, hidden, { ...view, place: 'nosalary' })), ['none-new', 'none-old']);
  assert.deepEqual(postings.syncSummary({ offers }, hidden).out, { no_salary: 2 });
  assert.deepEqual(ids(postings.topOffers(offers, context({ withoutSalary: 'last' }), 3)), ['paid-old', 'paid-new', 'text'], 'Summary shows the ones with a salary first too');
});

test('a minimum and hidden offers without a salary work together', () => {
  const offers = read(offer('low', pay(1000, 2000, 'EUR', 'MONTH')), offer('none'), offer('fine', pay(4000, 5000, 'EUR', 'MONTH')));
  const ctx = context({ minSalary: { amount: 3000, currency: 'EUR', period: 'month' }, withoutSalary: 'hide' });
  assert.deepEqual(postings.placeCounts(offers, ctx), { review: 1, discarded: 0, nofit: 0, below: 1, nosalary: 1 });
  assert.equal(postings.offersSummary(offers, ctx).toReview, 1);
});
