// The phrases of Summary: how they are saved, what may be added or changed, and which one is in sight. Every phrase here is invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as phrases from '../../web/js/phrases.js';
import { KEYS, KEY_PATTERN, readImport } from '../../web/js/model.js';

const counter = () => { let made = 0; return () => `new${++made}`; };
const list = (...texts) => texts.map((text, index) => ({ id: `p${index + 1}`, text }));

test('the key of the phrases is one the server takes, and an import file may bring it', () => {
  assert.equal(KEYS.phrases, 'tracking-motivation-v1');
  assert.match(KEYS.phrases, KEY_PATTERN);
  assert.match(KEYS.phraseShown, /^tracking-cache-/, 'the phrase a visit started with is a copy, not data: left out of an export');
  const file = JSON.stringify({ format: 'listlark-export-v1', keys: { [KEYS.phrases]: '[{"id":"p1","text":"Uno"}]', 'tracking-motivation-v2': 'x' } });
  assert.deepEqual(readImport(file).keys[KEYS.phrases], '[{"id":"p1","text":"Uno"}]');
  assert.deepEqual(readImport(JSON.stringify({ keys: { [KEYS.phrases]: '{"not": "a list"}' } })).skipped, [KEYS.phrases]);
});

test('saved phrases are read with care: plain texts count, empty ones and missing or repeated ids do not', () => {
  const saved = JSON.stringify([{ id: 'a', text: '  One   step\nat a time ' }, 'Plain text', { id: 'a', text: 'Same id' }, { text: 'No id' },
    { id: 7, text: 'Number id' }, { id: 'b', text: '   ' }, { id: 'c' }, null, 42, { id: 'd', text: 5 }]);
  assert.deepEqual(phrases.parsePhrases(saved, counter()), [
    { id: 'a', text: 'One step at a time' }, { id: 'new1', text: 'Plain text' }, { id: 'new2', text: 'Same id' },
    { id: 'new3', text: 'No id' }, { id: '7', text: 'Number id' },
  ]);
  for (const nothing of [null, undefined, '', 'not json', '{}', '"text"', 'null']) assert.equal(phrases.parsePhrases(nothing), null, String(nothing));
  assert.deepEqual(phrases.parsePhrases('[]'), [], 'an empty list is a list: the user removed them all');
  assert.deepEqual(phrases.phrasesToStored([{ id: 'x', text: 'Hi', extra: true }]), [{ id: 'x', text: 'Hi' }]);
});

test('the starting phrases keep their ids whatever the language', () => {
  assert.deepEqual(phrases.startingPhrases(['Uno', ' Dos ', '']), [{ id: 'd1', text: 'Uno' }, { id: 'd2', text: 'Dos' }]);
  assert.deepEqual(phrases.startingPhrases(['One', 'Two']).map(phrase => phrase.id), ['d1', 'd2']);
});

test('what can be added or changed: not empty, not too long, not twice, not one too many', () => {
  const now = list('One step at a time', 'Rest counts too');
  assert.deepEqual(phrases.checkPhrase('  Something   new ', now), { text: 'Something new', problem: '' });
  assert.equal(phrases.checkPhrase(' \n ', now).problem, 'empty');
  assert.equal(phrases.checkPhrase('rest COUNTS  too', now).problem, 'duplicate');
  assert.equal(phrases.checkPhrase('Rest counts, too!', now).problem, 'duplicate', 'punctuation makes no other phrase');
  assert.ok(phrases.samePhrase('¡Ánimo!', 'animo'));
  assert.ok(!phrases.samePhrase('💪', '🙂'), 'a phrase of symbols only is compared as it is written');
  assert.ok(phrases.samePhrase(' 💪 ', '💪'));
  assert.equal(phrases.checkPhrase('x'.repeat(phrases.MAX_PHRASE_LENGTH), now).problem, '');
  assert.equal(phrases.checkPhrase('x'.repeat(phrases.MAX_PHRASE_LENGTH + 1), now).problem, 'long');
  // changing one: it is not its own duplicate, and a full list can still be changed
  assert.equal(phrases.checkPhrase('Rest counts too!', now, { id: 'p2' }).problem, '');
  assert.equal(phrases.checkPhrase('rest counts too', now, { id: 'p2' }).problem, '');
  assert.equal(phrases.checkPhrase('One step at a time', now, { id: 'p2' }).problem, 'duplicate');
  const full = Array.from({ length: phrases.MAX_PHRASES }, (_, index) => ({ id: `f${index}`, text: `Phrase ${index}` }));
  assert.equal(phrases.checkPhrase('One more', full).problem, 'full');
  assert.equal(phrases.checkPhrase('Phrase 3, changed', full, { id: 'f3' }).problem, '');
  // a phrase that came longer in an import can be changed without being cut, but not made longer still
  const long = 'y'.repeat(250);
  assert.equal(phrases.phraseLimit(long), 250);
  assert.equal(phrases.phraseLimit('short'), phrases.MAX_PHRASE_LENGTH);
  assert.equal(phrases.checkPhrase(long.slice(1), [{ id: 'l', text: long }], { id: 'l', limit: phrases.phraseLimit(long) }).problem, '');
  assert.equal(phrases.checkPhrase(long + 'y', [{ id: 'l', text: long }], { id: 'l', limit: phrases.phraseLimit(long) }).problem, 'long');
});

test('Undo puts a removed phrase back where it was, whatever has changed since', () => {
  const removed = { id: 'p2', text: 'Two' };
  const left = [{ id: 'p1', text: 'One' }, { id: 'p3', text: 'Three' }];
  assert.deepEqual(phrases.withPhrase(left, removed, 1).map(phrase => phrase.text), ['One', 'Two', 'Three']);
  assert.deepEqual(phrases.withPhrase([], removed, 3), [removed], 'a list that got shorter: at its end');
  const already = [removed];
  assert.equal(phrases.withPhrase(already, removed, 0), already, 'back already: nothing to do');
});

test('each visit starts on another phrase, and the arrows go round', () => {
  const five = list('a', 'b', 'c', 'd', 'e');
  // whatever chance says, never the one the last visit started with
  for (const chance of [0, 0.2, 0.5, 0.75, 0.999999]) {
    for (const last of five) assert.notEqual(phrases.firstShown(five, last.id, () => chance), five.findIndex(each => each.id === last.id));
  }
  // and every other one can come up
  const reached = new Set([0, 0.25, 0.5, 0.75].map(chance => phrases.firstShown(five, 'p3', () => chance)));
  assert.deepEqual([...reached].sort(), [0, 1, 3, 4]);
  assert.equal(phrases.firstShown(five, 'gone', () => 0.999999), 4, 'a phrase no longer there avoids nothing');
  assert.equal(phrases.firstShown(list('only'), 'p1'), 0, 'with one phrase, that one');
  assert.equal(phrases.firstShown([], ''), -1);
  assert.deepEqual([phrases.stepShown(4, 1, 5), phrases.stepShown(0, -1, 5), phrases.stepShown(2, 1, 5), phrases.stepShown(0, 1, 0)], [0, 4, 3, -1]);
});

test('after a change, the phrase in sight stays in sight; if it went, the one that took its place', () => {
  const three = list('a', 'b', 'c');
  assert.equal(phrases.followShown([three[2], three[0], three[1]], 'p1', 0), 1, 'moved: it is followed');
  assert.equal(phrases.followShown([three[0], three[2]], 'p2', 1), 1, 'removed: the next one');
  assert.equal(phrases.followShown([three[0]], 'p3', 2), 0, 'the last one removed: the one before');
  assert.equal(phrases.followShown([], 'p1', 0), -1);
});

test('a phrase stays in sight for half a minute, and there can be thirty of up to two hundred characters', () => {
  assert.deepEqual([phrases.ROTATE_EVERY, phrases.MAX_PHRASES, phrases.MAX_PHRASE_LENGTH], [30000, 30, 200]);
});
