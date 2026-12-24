// The texts of the page: how a key becomes a text, and that the catalogues and the page agree with each other.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { SafeHtml, html } from '../../web/js/html.js';
import { LANGUAGE_NAMES, inEveryLanguage, language, languages, locale, pickLanguage, pickLocale, setLanguage, t, tHtml } from '../../web/js/i18n.js';
import es from '../../web/js/i18n/es.js';

const WEB = join(import.meta.dirname, '..', '..', 'web');
const FORMS = ['zero', 'one', 'two', 'few', 'many', 'other'];

function files(folder, ending) {
  return readdirSync(folder, { withFileTypes: true }).flatMap(entry => entry.isDirectory() ? files(join(folder, entry.name), ending)
    : entry.name.endsWith(ending) ? [join(folder, entry.name)] : []);
}
const scripts = files(join(WEB, 'js'), '.js').filter(file => !file.includes(join('js', 'i18n', '')));
const page = readFileSync(join(WEB, 'index.html'), 'utf8');
const source = Object.fromEntries(scripts.map(file => [file, readFileSync(file, 'utf8')]));
const places = text => new Set([...String(text).matchAll(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g)].map(found => found[1]));
const texts = entry => typeof entry === 'string' ? [entry] : Object.values(entry);

setLanguage('es', 'es');

test('the language is the one of the settings, then the browser\'s, then English', () => {
  assert.equal(pickLanguage('es', ['de-DE']), 'es');
  assert.equal(pickLanguage('de-AT', ['en-US']), 'de');
  assert.equal(pickLanguage('', ['es-MX', 'en']), 'es');
  assert.equal(pickLanguage('', ['fr-FR', 'es-ES']), 'es');
  assert.equal(pickLanguage('', ['fr-FR', 'de-DE']), 'de');
  assert.equal(pickLanguage('', ['EN-gb']), 'en');
  // no catalogue for any of them: English
  assert.equal(pickLanguage('', ['fr-FR', 'pt-BR']), 'en');
  assert.equal(pickLanguage(undefined, []), 'en');
  assert.equal(pickLanguage('not a language!', ['??']), 'en');
  assert.equal(pickLanguage('xx', []), 'en');
  assert.equal(pickLocale('es', ['en-GB', 'es-MX', 'es-ES']), 'es-MX');
  assert.equal(pickLocale('es', ['en-GB']), 'es');
  assert.equal(pickLocale('de', ['en-GB', 'de-CH']), 'de-CH');
  assert.equal(setLanguage('es', 'es'), 'es');
  assert.deepEqual([language(), locale()], ['es', 'es']);
  assert.deepEqual(languages(), [{ code: 'de', name: 'Deutsch' }, { code: 'en', name: 'English' }, { code: 'es', name: 'Español' }]);
});

test('English and German: their own words, plural forms and way of writing numbers', () => {
  try {
    setLanguage('en', 'en-US');
    assert.equal(t('nav.offers'), 'Jobs');
    assert.equal(t('chart.week.sent', { count: 1 }), '1 application');
    assert.equal(t('chart.week.sent', { count: 2 }), '2 applications');
    assert.equal(t('cal.day', { count: 0 }), 'No applications');
    assert.equal(t('apps.sub.this_week', { count: 1234.5 }), '1,234.5 sent this week');
    assert.equal(String(tHtml('cal.streak', { count: 3 })), '<b>3 weeks</b> in a row reaching your goal');
    assert.equal(t('offers.empty.kept_filters', { count: 1 }), 'There’s 1 more hidden by your “More filters”.', 'a plural where Spanish needs none');
    setLanguage('de', 'de-DE');
    assert.equal(t('status.interview'), 'Vorstellungsgespräch');
    assert.equal(t('summary.active.applied', { count: 1 }), '1 wartet');
    assert.equal(t('summary.active.applied', { count: 4 }), '4 warten');
    assert.equal(t('apps.sub.this_week', { count: 1234.5 }), '1.234,5 diese Woche verschickt');
    assert.equal(t('apps.toast.status', { company: 'Acme', status: t('status.offer') }), 'Acme ist jetzt „Angebot“');
  } finally {
    setLanguage('es', 'es');
  }
});

test('a text with places', () => {
  assert.equal(t('apps.toast.status', { company: 'Acme', status: 'Entrevista' }), 'Acme pasa a «Entrevista»');
  assert.equal(t('chart.goal', { goal: 5 }), 'Objetivo: 5');
  assert.equal(t('apps.sub.this_week', { count: 1234.5 }), '1234,5 enviadas esta semana', 'numbers are written as the language writes them');
  assert.equal(t('apps.toast.added', {}), 'Candidatura añadida: {company}', 'a place nobody fills is left in sight');
  assert.equal(t('nav.summary'), 'Resumen');
});

test('plural forms follow the count, and "zero" is for none at all', () => {
  assert.equal(t('chart.week.sent', { count: 1 }), '1 candidatura');
  assert.equal(t('chart.week.sent', { count: 2 }), '2 candidaturas');
  assert.equal(t('chart.week.sent', { count: 0 }), '0 candidaturas');
  assert.equal(t('cal.day', { count: 0 }), 'Ninguna candidatura');
  assert.equal(t('cal.day', { count: 1 }), '1 candidatura');
  assert.equal(t('cal.day', { count: 21 }), '21 candidaturas');
  assert.equal(t('chart.week.sent', { count: 1000000 }), '1.000.000 candidaturas', 'a form the catalogue lacks ("many") falls back to "other"');
  assert.equal(t('summary.goal.days_left', { count: 1 }), 'queda 1 día');
  assert.equal(t('summary.goal.days_left', { count: 3 }), 'quedan 3 días');
});

test('texts with markup keep it, and their parameters are escaped', () => {
  const streak = tHtml('cal.streak', { count: 4 });
  assert.ok(streak instanceof SafeHtml);
  assert.equal(String(streak), '<b>4 semanas</b> seguidas cumpliendo tu objetivo');
  assert.equal(String(tHtml('cal.streak', { count: 0 })), 'Esta semana aún puedes cumplirlo');
  const figure = count => ({ count: html`<i>${count}</i>` });
  assert.equal(String(tHtml('sync.progress.google', { count: 1 }, figure(1))), 'Google: <i>1</i> página', 'the plural follows the parameter, not its markup');
  assert.equal(String(tHtml('sync.progress.google', { count: 2 }, figure(2))), 'Google: <i>2</i> páginas');
  assert.equal(String(tHtml('apps.toast.added', { company: '<img onerror=x>' })), 'Candidatura añadida: &lt;img onerror=x&gt;');
  assert.equal(t('apps.toast.added', { company: '<b>' }), 'Candidatura añadida: <b>', 't() gives plain text: whoever puts it in the page escapes it');
});

test('a text in every language, to recognise what the page wrote in another one', () => {
  assert.deepEqual(inEveryLanguage('nav.offers'), ['Stellen', 'Jobs', 'Ofertas']);
  assert.deepEqual(inEveryLanguage('no.such.key'), []);
});

test('the note on the other names of a role tells the search that uses them from the one that does not', () => {
  for (const text of inEveryLanguage('ai.searches.note')) assert.match(text, /LinkedIn.*Google/, text);
});

test('a key nobody wrote is shown as it is, so the gap is seen', t_ => {
  const warned = t_.mock.method(console, 'warn', () => {});
  assert.equal(t('no.such.key'), 'no.such.key');
  assert.equal(t('no.such.key'), 'no.such.key');
  assert.equal(warned.mock.callCount(), 1, 'and it is said once');
});

// ---------- the catalogues and the page ----------

function keysUsed() {
  const used = new Map();        // key → where it is read
  const note = (key, how) => { if (!used.has(key)) used.set(key, new Set()); used.get(key).add(how); };
  for (const text of Object.values(source)) {
    for (const found of text.matchAll(/(tHtml\(\s*)?'([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)'/g)) {
      if (!found[2].endsWith('.js')) note(found[2], found[1] ? 'markup' : 'text');
    }
  }
  for (const found of page.matchAll(/data-i18n(?:-[a-z]+)?="([^"]+)"/g)) note(found[1], 'text');
  return used;
}

test('every text the page asks for is in the catalogue, and the catalogue has nothing nobody asks for', () => {
  const used = keysUsed();
  assert.deepEqual([...used.keys()].filter(key => !(key in es)).sort(), [], 'asked for, but not in i18n/es.js');
  assert.deepEqual(Object.keys(es).filter(key => !used.has(key)).sort(), [], 'in i18n/es.js, but never asked for');
  assert.ok(Object.keys(es).length > 300);
});

test('keys are whole: none is put together from pieces', () => {
  for (const [file, text] of Object.entries(source)) {
    assert.doesNotMatch(text, /\bt(?:Html)?\(\s*(?:`|'[^']*'\s*\+)/, `${file} builds a key`);
  }
});

test('texts with markup are read as markup, and plain ones have none', () => {
  const used = keysUsed();
  for (const [key, entry] of Object.entries(es)) {
    const marked = texts(entry).some(text => /<[a-z]/.test(text));
    if (marked) assert.deepEqual([...used.get(key)], ['markup'], `${key} has markup: it has to be read with tHtml()`);
    else assert.ok(!texts(entry).some(text => /&[a-z]+;/.test(text)), `${key}: no HTML entities in a plain text`);
  }
});

test('plural entries of the Spanish catalogue are well formed', () => {
  for (const [key, entry] of Object.entries(es)) {
    if (typeof entry === 'string') { assert.ok(entry.trim(), key); continue; }
    assert.ok(typeof entry.other === 'string', `${key} needs the form "other"`);
    for (const [form, text] of Object.entries(entry)) {
      assert.ok(FORMS.includes(form), `${key}: "${form}" is not a plural form`);
      assert.ok(typeof text === 'string' && text.trim(), `${key}.${form}`);
    }
  }
});

async function catalogues() {
  const folder = join(WEB, 'js', 'i18n');
  const codes = readdirSync(folder).filter(name => name.endsWith('.js')).map(name => name.slice(0, -3)).sort();
  return Promise.all(codes.map(async code => [code, (await import(`../../web/js/i18n/${code}.js`)).default]));
}
const allPlaces = entry => [...new Set(texts(entry).flatMap(text => [...places(text)]))].sort();
const tags = entry => [...new Set(texts(entry).flatMap(text => [...text.matchAll(/<\/?[a-z]+/g)].map(found => found[0])))].sort();
// The key a text names in brackets at its end, "(G)", "(⇧X)": the same key in every language
const keyHint = entry => texts(entry).map(text => text.match(/\((?:⇧?\S)\)$/u)?.[0] || '').join('|');

test('every catalogue has the keys of the Spanish one, and fills the same places with the same markup', async () => {
  const found = await catalogues();
  assert.deepEqual(found.map(([code]) => code), languages().map(entry => entry.code).sort(), 'every file in i18n/ is a language of i18n.js, and the other way round');
  for (const [code, catalogue] of found) {
    assert.ok(LANGUAGE_NAMES[code], `${code} has no name in LANGUAGE_NAMES`);
    assert.match(page, new RegExp(`<link rel="modulepreload" href="/js/i18n/${code}\\.js">`), `${code}.js is announced in index.html`);
    assert.deepEqual(Object.keys(catalogue).sort(), Object.keys(es).sort(), `i18n/${code}.js`);
    for (const [key, entry] of Object.entries(catalogue)) {
      assert.deepEqual(allPlaces(entry), allPlaces(es[key]), `${code}: ${key} has to fill the places of the Spanish text`);
      assert.deepEqual(tags(entry), tags(es[key]), `${code}: ${key} has to keep the markup of the Spanish text`);
      if (keyHint(es[key]).replace(/\|/g, '')) assert.equal(new Set(keyHint(entry).split('|')).size, 1, `${code}: ${key}`);
      assert.equal(keyHint(entry).split('|')[0], keyHint(es[key]).split('|')[0], `${code}: ${key} names the same key as in Spanish`);
    }
  }
});

test('the plural forms of each catalogue are the ones its language has', async () => {
  for (const [code, catalogue] of await catalogues()) {
    const rules = new Intl.PluralRules(code), forms = rules.resolvedOptions().pluralCategories;
    // the forms the counts of the page can ask for (a million and more may have a form of its own: "other" stands in)
    const needed = [...new Set(Array.from({ length: 1001 }, (_, count) => rules.select(count)))];
    for (const [key, entry] of Object.entries(catalogue)) {
      if (typeof entry === 'string') {
        assert.ok(entry.trim(), `${code}: ${key}`);
        assert.ok(typeof es[key] === 'string', `${code}: ${key} needs plural forms, as in Spanish`);
        continue;
      }
      assert.ok(texts(es[key]).some(text => places(text).has('count')), `${code}: ${key} has plural forms, but no count to choose them`);
      for (const [form, text] of Object.entries(entry)) {
        assert.ok(form === 'zero' || forms.includes(form), `${code}: ${key}: "${form}" is not a plural form of the language`);
        assert.ok(typeof text === 'string' && text.trim(), `${code}: ${key}.${form}`);
      }
      for (const form of needed) assert.ok(typeof entry[form] === 'string', `${code}: ${key} lacks the form "${form}"`);
    }
  }
});

test('English is written the American way', async () => {
  const { default: en } = await import('../../web/js/i18n/en.js');
  const british = Object.entries(en).filter(([, text]) => /organis|summaris|recognis|analys(e|ing)\b|cancelled|colour|favourite|centre|behaviour|licence|\bticks?\b|\bticked/i.test(JSON.stringify(text)));
  assert.deepEqual(british, []);
});

test('the page itself has no words: only the name of the app and the names of two keys', () => {
  const visible = page.replace(/<!--[\s\S]*?-->/g, '').replace(/<(script|style|svg)\b[\s\S]*?<\/\1>/g, '').replace(/<[^>]+>/g, '\n')
    .split('\n').map(line => line.trim()).filter(Boolean);
  assert.deepEqual(visible.sort(), ['/', 'Listlark', 'Z']);
  for (const attribute of ['title', 'placeholder', 'aria-label', 'alt']) {
    assert.doesNotMatch(page.replace(/<svg\b[\s\S]*?<\/svg>/g, ''), new RegExp(`\\s${attribute}="[^"]`), `a text is written in an attribute "${attribute}" of index.html`);
  }
});

test('markup is only ever written into the page through html.js', () => {
  for (const [file, text] of Object.entries(source)) {
    if (file.endsWith(join('js', 'html.js'))) continue;
    assert.doesNotMatch(text, /\.innerHTML\s*=|\.outerHTML\s*=|insertAdjacentHTML|document\.write/, file);
  }
});
