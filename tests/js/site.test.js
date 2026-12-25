// The download page (site/): its texts, the program it offers to each computer, and that it takes nothing from anywhere
// else. How it looks is checked in a browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import TEXTS from '../../site/texts.js';
import { FILES, NAMES, pickLanguage, pickSystem, pieces } from '../../site/page.js';

const ROOT = join(import.meta.dirname, '..', '..');
const read = name => readFileSync(join(ROOT, name), 'utf8');
const page = read('site/index.html'), script = read('site/page.js'), style = read('site/page.css');
const places = text => [...text.matchAll(/\{(\w+)\}/g)].map(found => found[1]).sort();
const plain = markup => markup.replace(/<\/?b>/g, '**').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');

test('the three languages have the same texts, with the same places to fill in', () => {
  assert.deepEqual(Object.keys(TEXTS).sort(), ['de', 'en', 'es']);
  for (const [name, texts] of Object.entries(TEXTS)) {
    assert.deepEqual(Object.keys(texts), Object.keys(TEXTS.en), name);
    for (const [key, text] of Object.entries(texts)) {
      assert.ok(text.trim(), `${name} ${key}`);
      assert.deepEqual(places(text), places(TEXTS.en[key]), `${name} ${key}`);
      assert.equal(text.split('**').length % 2, 1, `${name} ${key}: bold that is not closed`);
    }
  }
});

test('without the script, the page says in English what texts.js says', () => {
  const written = [...page.matchAll(/<(\w+)\b[^>]*\bdata-t="([^"]+)"[^>]*>([\s\S]*?)<\/\1>/g)];
  assert.equal(written.length, page.split('data-t="').length - 1);
  for (const [, , key, text] of written) assert.equal(plain(text), TEXTS.en[key], key);
  for (const [, key, label] of page.matchAll(/data-t-label="([^"]+)" aria-label="([^"]+)"/g)) assert.equal(plain(label), TEXTS.en[key], key);
  assert.equal(page.split('data-t-label="').length, page.split(/data-t-label="[^"]+" aria-label="/).length);
  for (const [, name, alt] of page.matchAll(/<img [^>]*data-shot="(\w+)"[^>]* alt="([^"]+)"/g)) assert.equal(plain(alt), TEXTS.en[`alt.${name}`], name);
  for (const [, size] of page.matchAll(/data-size>([^<]+)</g)) assert.equal(size, TEXTS.en['size.mac']);
  for (const [, label] of page.matchAll(/data-label>([^<]+)</g)) assert.equal(label, 'Download for Mac');
});

test('no text is left over', () => {
  const used = new Set([...page.matchAll(/data-t(?:-label)?="([^"]+)"/g)].map(found => found[1]));
  for (const key of ['get', 'also', ...Object.keys(NAMES).map(os => `size.${os}`), ...page.matchAll(/data-shot="(\w+)"/g).map(found => `alt.${found[1]}`)]) used.add(key);
  assert.deepEqual(Object.keys(TEXTS.en).filter(key => !used.has(key)), []);
});

test('it offers the same files as the README', () => {
  const files = text => new Set([...text.matchAll(/releases\/latest\/download\/([\w.-]+)/g)].map(found => found[1]));
  assert.deepEqual(files(page), new Set(Object.values(FILES)));
  assert.deepEqual(files(read('README.md')), new Set(Object.values(FILES)));
});

test('the screenshots are there, in each language and theme, and no others', () => {
  const shots = new Set([...page.matchAll(/data-shot="(\w+)"/g)].map(found => found[1]));
  const expected = [...shots].flatMap(shot => Object.keys(TEXTS).flatMap(lang => ['light', 'dark'].map(theme => `${shot}-${lang}-${theme}.webp`)));
  assert.deepEqual(readdirSync(join(ROOT, 'site', 'img')).filter(name => name.endsWith('.webp')).sort(), expected.sort());
});

test('nothing comes from another site, and the browser is told not to allow it', () => {
  const policy = page.match(/http-equiv="Content-Security-Policy" content="([^"]+)"/)[1];
  assert.match(policy, /^default-src 'none';/);
  assert.doesNotMatch(policy, /https?:|\*|unsafe|data:/);
  for (const [, address] of page.matchAll(/\b(?:src|srcset)="([^"]+)"/g)) assert.ok(existsSync(join(ROOT, 'site', address)), address);
  for (const [, address] of page.matchAll(/<link rel="(?:icon|stylesheet)" href="([^"]+)"/g)) assert.ok(existsSync(join(ROOT, 'site', address)), address);
  assert.doesNotMatch(page, / style=|<style| on\w+="/, 'the policy would not let it through');
  assert.doesNotMatch(style, /url\(|@import/);
  assert.doesNotMatch(script, /innerHTML|insertAdjacentHTML|fetch\(|sendBeacon|localStorage|cookie/);
});

test('the language: the one asked for, then the browser\'s, then English', () => {
  assert.equal(pickLanguage('es', ['de-DE']), 'es');
  assert.equal(pickLanguage(null, ['de-AT', 'en']), 'de');
  assert.equal(pickLanguage(null, ['fr-FR', 'ES-mx']), 'es');
  assert.equal(pickLanguage('fr', ['pt-BR']), 'en');
  assert.equal(pickLanguage('constructor', []), 'en');
});

test('the program for each computer', () => {
  const mac = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15';
  assert.deepEqual(pickSystem(null, mac, 0), { os: 'mac', phone: false });
  assert.deepEqual(pickSystem(null, 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 10), { os: 'windows', phone: false });
  assert.deepEqual(pickSystem(null, 'Mozilla/5.0 (X11; Linux x86_64)', 0), { os: 'linux', phone: false });
  assert.equal(pickSystem(null, mac, 5).phone, true, 'an iPad');
  assert.equal(pickSystem(null, 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)', 5).phone, true);
  assert.equal(pickSystem(null, 'Mozilla/5.0 (Linux; Android 16; Pixel 10)', 5).phone, true);
  assert.equal(pickSystem('linux', mac, 0).os, 'linux', 'the one in the address');
  assert.equal(pickSystem('toString', mac, 0).os, 'mac');
});

test('what is between asterisks is bold', () => {
  assert.deepEqual(pieces('press **Done**.'), [{ text: 'press ', bold: false }, { text: 'Done', bold: true }, { text: '.', bold: false }]);
  assert.deepEqual(pieces('**Open it**'), [{ text: 'Open it', bold: true }]);
});
