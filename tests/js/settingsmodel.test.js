// The settings the server keeps, as the settings page and the welcome guide read them and send them back: where the
// user can work, the companies not to show, the user's own data. Every name, place and folder here is invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import * as settings from '../../web/js/settingsmodel.js';

const COUNTRIES = [
  { code: 'PT', name: 'Portugal', region: 'europe' }, { code: 'ES', name: 'España', region: 'europe' },
  { code: 'US', name: 'Estados Unidos', region: 'north_america' }, { code: 'MX', name: 'México', region: 'latin_america' },
];

test('what the server says of its settings is read with care', () => {
  const read = settings.readSettings({
    search: {
      max_roles: 15, max_age_hours: 168, max_age_choices: [24, 72, 'x', 168, -1], min_salary: { amount: 40000, currency: 'EUR', period: 'year' }, without_salary: 'last',
      location: { mode: 'simple', choices: { country: 'pt', remote_home: true, remote_region: 'yes', remote_world: false, cities: [' Lisbon ', 'Porto', 'lisbon', 7] },
        summary: { country: 'PT', region: 'europe', cities: ['Lisbon'], home_label: 'Portugal', region_label: null } },
    },
    sources: { boards: { enabled: true, ready: true }, google_apify: { enabled: 1, ready: false }, other: { enabled: true } },
    personal: { fields: [{ label: 'E-mail', value: 'alex@example.com', display: '' }, { label: 'Phone' }, 'odd'] },
    excluded_companies: [{ name: 'Acme', reason: 'Not again' }, 'Globex', { name: '  ' }],
    setup: { completed_at: null, show_welcome: true },
    data_folder: '/Users/alex/Listlark',
  });
  assert.deepEqual(read.search, {
    max_roles: 15, max_age_hours: 168, max_age_choices: [24, 72, 168], min_salary: { amount: 40000, currency: 'EUR', period: 'year' }, without_salary: 'last',
    location: { mode: 'simple', choices: { country: 'PT', remote_home: true, remote_region: false, remote_world: false, cities: ['Lisbon', 'Porto'] },
      summary: { country: 'PT', region: 'europe', cities: ['Lisbon'], home_label: 'Portugal', region_label: '' } },
  });
  assert.deepEqual(read.sources, { boards: { enabled: true, ready: true }, google_apify: { enabled: false, ready: false } }, 'only the sources it names, and only true is true');
  assert.deepEqual(read.personal.fields, [{ label: 'E-mail', value: 'alex@example.com' }]);
  assert.deepEqual(read.excluded_companies, [{ name: 'Acme', reason: 'Not again' }, { name: 'Globex', reason: '' }]);
  assert.deepEqual(read.setup, { completed_at: null, show_welcome: true });
  assert.equal(read.data_folder, '/Users/alex/Listlark');
});

test('without settings (or with only the part the page starts with) everything has its default', () => {
  const read = settings.readSettings(undefined);
  assert.deepEqual(read.search, { max_roles: null, max_age_hours: null, max_age_choices: [24, 72, 168, 336, 720], min_salary: null, without_salary: 'show',
    location: { mode: null, choices: null, summary: null } });
  assert.deepEqual(read.sources, {});
  assert.deepEqual(read.setup, { completed_at: null, show_welcome: false }, 'the guide is only shown when the server says so');
  assert.equal(settings.readSettings({ search: { location: { mode: 'regex' } } }).search.location.mode, null);
  assert.deepEqual(settings.readSettings({ search: { location: { mode: 'custom', choices: null, summary: { country: null, region: null, cities: [], home_label: 'Lusitania', region_label: 'Iberia' } } } }).search.location,
    { mode: 'custom', choices: null, summary: { country: '', region: '', cities: [], home_label: 'Lusitania', region_label: 'Iberia' } }, 'rules written by hand: only their own words may be known');
});

test('how old an offer may be is said in hours, or in whole days from two days up', () => {
  assert.deepEqual(settings.AGE_CHOICES.map(settings.ageChoice), [
    { unit: 'hours', count: 24 }, { unit: 'days', count: 3 }, { unit: 'days', count: 7 }, { unit: 'days', count: 14 }, { unit: 'days', count: 30 }]);
  assert.deepEqual(settings.ageChoice(36), { unit: 'hours', count: 36 });
  assert.deepEqual(settings.ageChoice(60), { unit: 'hours', count: 60 }, 'not a whole number of days');
});

test('where the user can work: what is sent', () => {
  assert.deepEqual(settings.locationRequest('any', null), { mode: 'any' });
  assert.deepEqual(settings.locationRequest('simple', { country: 'pt', remote_home: true, remote_region: true, remote_world: false, cities: ['Lisbon', ' porto ', 'Porto'] }),
    { mode: 'simple', choices: { country: 'PT', remote_home: true, remote_region: true, remote_world: false, cities: ['Lisbon', 'porto'] } });
  assert.equal(settings.locationRequest('simple', { ...settings.defaultChoices() }), null, 'nothing can be built without the country');
  assert.equal(settings.locationRequest('custom', { country: 'PT' }), null, 'rules written by hand are never sent');
  assert.equal(settings.locationRequest('simple', null), null);
});

test('rules written by hand are replaced by the simple choices closest to them', () => {
  assert.deepEqual(settings.choicesFromSummary({ country: 'it', region: 'europe', cities: ['Milan', 'Turin'] }),
    { country: 'IT', remote_home: true, remote_region: true, remote_world: false, cities: ['Milan', 'Turin'] });
  assert.deepEqual(settings.choicesFromSummary({ country: '', region: '', cities: [] }), { ...settings.defaultChoices(), remote_region: false });
  assert.deepEqual(settings.choicesFromSummary(null), { ...settings.defaultChoices(), remote_region: false });
});

test('the country typed is found by its name however it is written, or by its code', () => {
  assert.equal(settings.findCountry(COUNTRIES, 'espana')?.code, 'ES');
  assert.equal(settings.findCountry(COUNTRIES, '  MÉXICO ')?.code, 'MX');
  assert.equal(settings.findCountry(COUNTRIES, 'us')?.code, 'US');
  assert.equal(settings.findCountry(COUNTRIES, 'Portu'), null, 'half a name is no country');
  assert.equal(settings.findCountry(COUNTRIES, ''), null);
  assert.equal(settings.findCountry(null, 'Portugal'), null);
  assert.deepEqual(settings.readCountries({ countries: [...COUNTRIES, { code: 'XX1', name: 'Nowhere' }, { code: 'FR', name: '' }, 'odd', { code: 'de', name: 'Alemania', region: 'mars' }] }),
    [...COUNTRIES, { code: 'DE', name: 'Alemania', region: '' }]);
  assert.deepEqual(settings.readCountries(null), []);
});

test('a city is added once however it is written', () => {
  assert.deepEqual(settings.addCity(['Lisbon'], ' porto '), { cities: ['Lisbon', 'porto'], added: true });
  assert.deepEqual(settings.addCity(['Lisbon'], 'LISBON'), { cities: ['Lisbon'], added: false });
  assert.deepEqual(settings.addCity(['Lisbon'], '  '), { cities: ['Lisbon'], added: false });
  assert.deepEqual(settings.cleanCities(['Lisbon', 'lisbón', ' São  Paulo ', null]), ['Lisbon', 'São Paulo']);
});

test('one list of excluded companies from the page and the server, each company once', () => {
  const merged = settings.mergeExcluded(
    [{ name: 'Globex', since: '2031-03-01' }, { name: 'acme', since: '2031-02-01' }],
    [{ name: 'ACME', reason: 'Not again' }, { name: 'Initech', reason: '' }],
  );
  assert.deepEqual(merged, [
    { name: 'acme', since: '2031-02-01', reason: 'Not again', inPage: true, inServer: true },
    { name: 'Globex', since: '2031-03-01', reason: '', inPage: true, inServer: false },
    { name: 'Initech', since: '', reason: '', inPage: false, inServer: true },
  ]);
  assert.deepEqual(settings.mergeExcluded(null, undefined), []);
  assert.deepEqual(settings.withoutCompany([{ name: 'Acme', reason: '' }, { name: 'Initech', reason: '' }], 'ACME'), [{ name: 'Initech', reason: '' }]);
});

test('the user\'s own data: only complete rows are kept, and a half-written one is pointed out', () => {
  const { fields, half } = settings.fieldsFromRows([
    { label: ' E-mail ', value: 'alex@example.com', display: '' }, { label: '', value: '', display: '' },
    { label: 'Portfolio', value: 'https://example.com/alex', display: 'example.com/alex' }, { label: 'Phone', value: ' ', display: '' }, { label: '', value: 'x' },
  ]);
  assert.deepEqual(fields, [{ label: 'E-mail', value: 'alex@example.com' }, { label: 'Portfolio', value: 'https://example.com/alex', display: 'example.com/alex' }]);
  assert.equal(half, 3, 'the first row with only one half');
  assert.equal(settings.fieldsFromRows([]).half, -1);
  assert.deepEqual(settings.moveItem(['a', 'b', 'c'], 0, 1), ['b', 'a', 'c']);
  assert.deepEqual(settings.moveItem(['a', 'b', 'c'], 2, -1), ['a', 'c', 'b']);
  const list = ['a', 'b'];
  assert.equal(settings.moveItem(list, 0, -1), list, 'the first one cannot go up');
  assert.equal(settings.moveItem(list, 1, 1), list);
});

test('the steps of the welcome guide and the sources are named once', () => {
  assert.deepEqual(settings.WELCOME_STEPS, ['welcome', 'search', 'sources', 'ai', 'ready']);
  assert.deepEqual(settings.SOURCES, Object.keys(settings.SOURCE_NEEDS));
});

// ---------- the groups of the settings page ----------

test('each group of the settings page has its address, and #settings alone is General', () => {
  assert.deepEqual(settings.SETTINGS_GROUPS, ['general', 'you', 'search', 'sources', 'ai', 'data']);
  for (const group of settings.SETTINGS_GROUPS) {
    assert.equal(settings.settingsGroup(group), group);
    assert.equal(settings.settingsAddress(group), `settings/${group}`);
  }
  assert.equal(settings.settingsGroup(''), 'general', '#settings alone');
  assert.equal(settings.settingsGroup(undefined), 'general');
  assert.equal(settings.settingsGroup(' Search '), 'search', 'however it is written');
});

test('a group the page does not know is General', () => {
  for (const unknown of ['nope', 'set-search', 'search/extra', 'constructor', '__proto__', 'toString', 7, null, {}]) {
    assert.equal(settings.settingsGroup(unknown), 'general', String(unknown));
  }
  assert.equal(settings.settingsAddress('nope'), 'settings/general');
});

test('a way into the settings leads to its group, and to the widget it names', () => {
  assert.deepEqual(settings.settingsTarget('search'), { group: 'search', part: '' });
  assert.deepEqual(settings.settingsTarget('set-salary'), { group: 'search', part: 'set-salary' });
  assert.deepEqual(settings.settingsTarget('set-location'), { group: 'search', part: 'set-location' });
  assert.deepEqual(settings.settingsTarget('set-personal'), { group: 'you', part: 'set-personal' }, '"Edit my details"');
  assert.deepEqual(settings.settingsTarget('set-apify'), { group: 'sources', part: 'set-apify' });
  assert.deepEqual(settings.settingsTarget('set-schedule'), { group: 'sources', part: 'set-schedule' }, 'a notice of the automatic sync');
  assert.deepEqual(settings.settingsTarget('set-engine'), { group: 'ai', part: 'set-engine' });
  assert.deepEqual(settings.settingsTarget('set-welcome'), { group: 'data', part: 'set-welcome' });
  for (const unknown of ['', undefined, 'set-nothing', 'hasOwnProperty', 'constructor']) {
    assert.deepEqual(settings.settingsTarget(unknown), { group: 'general', part: '' }, String(unknown));
  }
});

test('every widget a way in names is drawn by the page, and in one group only', () => {
  const web = join(import.meta.dirname, '..', '..', 'web', 'js');
  const read = (...path) => readFileSync(join(web, ...path), 'utf8');
  const code = [read('views', 'settings.js'), ...readdirSync(join(web, 'settings')).map(name => read('settings', name))].join('\n');
  const drawn = new Set([...code.matchAll(/\bid="([a-z][a-z-]*)"/g)].map(found => found[1]));
  // the blocks of the sources take their ids from a table
  for (const found of (code.match(/const BLOCKS = \{([^}]*)\}/)?.[1] || '').matchAll(/'([a-z][a-z-]*)'/g)) drawn.add(found[1]);
  const seen = new Set();
  for (const group of settings.SETTINGS_GROUPS) {
    for (const part of settings.groupParts(group)) {
      assert.ok(drawn.has(part), `${part} (${group}) is not drawn by the settings page`);
      assert.ok(!seen.has(part), `${part} is in two groups`);
      seen.add(part);
    }
  }
  // and every way in that the rest of the page has leads to a group, or to a widget of one
  const linking = [read('views', 'offers.js'), read('views', 'sitescard.js'), read('views', 'guide.js'), read('settings', 'profile.js'), read('settings', 'searches.js'), read('settings', 'curriculum.js'), read('settings', 'meters.js')].join('\n');
  const targets = new Set([...linking.matchAll(/['"](set-[a-z-]+)['"]/g)].map(found => found[1]));
  assert.ok(targets.size > 8);
  for (const target of targets) {
    const { group, part } = settings.settingsTarget(target);
    assert.ok(part === target, `${target} (${group}) leads nowhere`);
  }
});
