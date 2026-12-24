// Dates and numbers as Spanish writes them. (The rules are Intl's: these tests pin what the page relies on.)
import test from 'node:test';
import assert from 'node:assert/strict';
import { setLanguage } from '../../web/js/i18n.js';
import * as format from '../../web/js/format.js';

setLanguage('es', 'es');
const NBSP = '\u00a0';

test('numbers and shares', () => {
  assert.equal(format.number(8.5), '8,5');
  assert.equal(format.number(2.75), '2,8');
  assert.equal(format.number(3), '3');
  assert.equal(format.pct(8, 48), 17);
  assert.equal(format.pct(1, 3), 33);
  assert.equal(format.pct(0, 0), 0, 'no total: nothing');
  assert.equal(format.percent(30, 48), `63${NBSP}%`);
  assert.equal(format.percent(5, 0), `0${NBSP}%`);
  assert.deepEqual(format.percentParts(8, 48), { value: '17', unit: '%', unitFirst: false });
});

test('days', () => {
  assert.deepEqual(format.daysParts(8.5), { value: '8,5', unit: 'días', unitFirst: false });
  assert.deepEqual(format.daysParts(1), { value: '1', unit: 'día', unitFirst: false });
});

test('dates', () => {
  assert.equal(format.shortDate('2026-12-16'), '16 dic');
  assert.equal(format.shortDate('2026-12-16', '2026-12-19'), '16 dic', 'this year: no year');
  assert.equal(format.shortDate('2025-09-16', '2026-12-19'), '16 sept 2025', 'another year: said');
  assert.equal(format.shortDate('nothing'), '');
  assert.equal(format.longDate('2026-12-16'), 'miércoles, 16 de diciembre');
  assert.equal(format.capitalize(format.longDate('2026-12-19')), 'Sábado, 19 de diciembre');
  assert.equal(format.monthName('2026-09-07'), 'sept');
  assert.deepEqual(format.weekdayInitials(), ['L', 'M', 'X', 'J', 'V', 'S', 'D'], 'from Monday');
});

test('how long ago', () => {
  assert.equal(format.relativeDay('2026-12-19', '2026-12-19'), 'hoy');
  assert.equal(format.relativeDay('2026-12-18', '2026-12-19'), 'ayer');
  assert.equal(format.relativeDay('2026-12-16', '2026-12-19'), 'hace 3 días');
  assert.equal(format.relativeDay('2026-12-22', '2026-12-19'), 'dentro de 3 días');
  assert.equal(format.relativeDay('', '2026-12-19'), '');
  const now = new Date(2026, 11, 19, 12, 0).getTime(), minutes = n => now - n * 60000;
  assert.equal(format.ago(minutes(0), now), 'ahora');
  assert.equal(format.ago(minutes(42), now), 'hace 42 min');
  assert.equal(format.ago(minutes(3 * 60 + 20), now), 'hace 3 h');
  assert.equal(format.ago(minutes(30 * 60), now), 'ayer');
  assert.equal(format.ago(minutes(5 * 24 * 60), now), 'hace 5 días');
  assert.equal(format.ago('not a moment', now), '');
  // from a day on, by the calendar: Monday at 9:00 seen on Wednesday at 8:00 (47 hours later) is not "yesterday"
  assert.equal(format.ago(new Date(2031, 2, 3, 9), new Date(2031, 2, 5, 8).getTime()), 'anteayer');
  assert.equal(format.ago(new Date(2031, 2, 3, 23), new Date(2031, 2, 5, 1).getTime()), 'anteayer');
  assert.equal(format.ago(new Date(2031, 2, 4, 1), new Date(2031, 2, 5, 23).getTime()), 'ayer');
});

test('money', () => {
  assert.deepEqual(['EUR', 'usd', 'GBP', 'CHF'].map(format.currencySymbol), ['€', '$', '£', 'CHF']);
  assert.deepEqual(['CAD', 'AUD', 'MXN', 'SEK', 'NOK', 'JPY', 'CNY', 'KRW', 'BRL', 'RON', 'PKR'].map(format.currencySymbol),
    ['CAD', 'AUD', 'MXN', 'SEK', 'NOK', '¥', 'CNY', '₩', 'R$', 'RON', 'PKR'], 'a sign that several currencies share says whose it is');
  assert.equal(format.money(40000, 'CAD', 0), `40.000${NBSP}CAD`);
  for (const [language, country, own] of [['en', 'CA', 'CAD'], ['en', 'AU', 'AUD'], ['es', 'MX', 'MXN'], ['es', 'CO', 'COP']]) {
    setLanguage(language, `${language}-${country}`);
    assert.equal(format.currencySymbol(own), '$', `in ${country}, "$" is its own currency`);
    assert.match(format.currencySymbol('USD'), /^USD?/, `and the dollar of the United States says so in ${country}`);
  }
  setLanguage('en', 'en-AU');
  assert.notEqual(format.currencySymbol('SEK'), format.currencySymbol('ISK'));
  setLanguage('es', 'es');
  assert.equal(format.currencySymbol('€'), '€', 'a sign already is given back as it is');
  assert.equal(format.currencySymbol(''), '');
  assert.equal(format.money(1.37, 'USD'), `1,37${NBSP}$`);
  assert.equal(format.money(5, 'USD'), `5${NBSP}$`);
  assert.equal(format.money(40000, 'EUR', 0), `40.000${NBSP}€`);
  assert.equal(format.money(40000, '', 0), '40.000', 'without a currency, the figure');
  assert.equal(format.money(1234.5, '€'), '1234,5 €');
});

test('lists and order', () => {
  assert.equal(format.list(['puesto', 'empresa', 'ubicación']), 'puesto, empresa y ubicación');
  assert.equal(format.list(['puesto']), 'puesto');
  assert.deepEqual(['Zeta', 'ábaco', 'Acme', 'acme 10', 'acme 9'].sort(format.compare), ['ábaco', 'Acme', 'acme 9', 'acme 10', 'Zeta']);
});

test('each language greets by its own hours', () => {
  const said = [4, 5, 11, 12, 13, 18, 21];
  for (const [language, parts] of [['es', 'night night morning morning afternoon afternoon night'], ['en', 'night morning morning afternoon afternoon night night'],
    ['de', 'night morning afternoon afternoon afternoon night night']]) {
    setLanguage(language, language);
    assert.equal(said.map(format.partOfDay).join(' '), parts, language);
  }
  setLanguage('es', 'es');
});
