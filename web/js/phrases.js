// The phrases of Summary: a few lines of encouragement the user writes for themselves, shown one at a time and
// changing every so often (views/phrasecard.js draws them). This module holds what can be worked out without a page:
// how they are saved, what may be added, and which one is shown.
//
//     key                         stored as          in memory
//     tracking-motivation-v1      [{id, text}]       data.phrases (null while nothing is saved there)
//
// While none are saved, a few starting phrases are shown: the ones of the server's settings (ui.default_phrases) or,
// if there are none, some in the language of the page, which follow the language until the list is first changed and
// are saved then.

import { newId, normalize } from './model.js';

/** The longest a phrase can be written (one that came longer, in an import, is kept whole). */
export const MAX_PHRASE_LENGTH = 200;
/** The most phrases there can be (more that came in an import are kept, but no more can be added). */
export const MAX_PHRASES = 30;
/** How long each phrase stays in sight, in milliseconds. */
export const ROTATE_EVERY = 30000;

/** A phrase as it is kept: spaces and line breaks made single spaces, nothing around it. */
export function cleanPhrase(text) {
  return String(text ?? '').replace(/\s+/g, ' ').trim();
}

// A phrase as it is compared: its words only, without capitals, accents or punctuation (one made only of symbols,
// an emoji, is compared as it is written)
function phraseKey(text) {
  const clean = normalize(cleanPhrase(text));
  return clean.replace(/[^\p{L}\p{N}]+/gu, ' ').trim() || clean;
}

/** Two texts are the same phrase if they have the same words, whatever their capitals, accents, punctuation and
 *  spaces. */
export function samePhrase(a, b) {
  return phraseKey(a) === phraseKey(b);
}

// ---------- in the store ----------

/** The phrases saved under their key, as [{id, text}]; null if nothing is saved there, or what is there is not a
 *  list (then the starting phrases are shown). An entry that is a plain text is a phrase too; one without text is
 *  left out, and an id that is missing or repeated is given a new one. */
export function parsePhrases(saved, makeId = newId) {
  let list;
  try { list = JSON.parse(saved); } catch { return null; }
  if (!Array.isArray(list)) return null;
  const ids = new Set(), phrases = [];
  for (const entry of list) {
    const object = typeof entry === 'object' && entry !== null;
    const text = cleanPhrase(object ? (typeof entry.text === 'string' ? entry.text : '') : typeof entry === 'string' ? entry : '');
    if (!text) continue;
    let id = object && (typeof entry.id === 'string' || typeof entry.id === 'number') ? String(entry.id) : '';
    while (!id || ids.has(id)) id = makeId();
    ids.add(id);
    phrases.push({ id, text });
  }
  return phrases;
}

/** The phrases as they are written in the store. */
export function phrasesToStored(phrases) {
  return phrases.map(({ id, text }) => ({ id, text }));
}

/** The starting phrases, from their texts. Their ids do not change with the language: the one in sight stays in
 *  sight when the language changes. */
export function startingPhrases(texts) {
  return texts.map((text, index) => ({ id: `d${index + 1}`, text: cleanPhrase(text) })).filter(phrase => phrase.text);
}

// ---------- changing them ----------

/** How long a phrase can be once changed: MAX_PHRASE_LENGTH, or as long as it already is if it came longer. */
export function phraseLimit(text = '') {
  return Math.max(MAX_PHRASE_LENGTH, cleanPhrase(text).length);
}

/** Whether `text` can go into `phrases`: { text (as it would be kept), problem }. `problem` is "" if it can, or
 *  "full" (adding one when there are MAX_PHRASES already), "empty", "long" (over `limit` characters) or "duplicate"
 *  (the list already has that phrase). `id`: the phrase being changed (it is not its own duplicate, and changing a
 *  phrase never makes the list longer). */
export function checkPhrase(text, phrases, { id = null, limit = MAX_PHRASE_LENGTH } = {}) {
  const clean = cleanPhrase(text);
  const problem = id === null && phrases.length >= MAX_PHRASES ? 'full'
    : !clean ? 'empty'
      : clean.length > limit ? 'long'
        : phrases.some(each => each.id !== id && samePhrase(each.text, clean)) ? 'duplicate' : '';
  return { text: clean, problem };
}

/** The list with `phrase` put back at `index` (or at the end, if the list is shorter now); the same list if that
 *  phrase is in it already. What "Undo" does after one is removed, whatever has changed since. */
export function withPhrase(phrases, phrase, index) {
  if (phrases.some(each => each.id === phrase.id)) return phrases;
  const list = [...phrases];
  list.splice(Math.max(0, Math.min(index, list.length)), 0, phrase);
  return list;
}

// ---------- which one is in sight ----------

/** Where a visit starts: any phrase but the one the visit before started with (`lastId`), when there is another.
 *  `random()` gives a number from 0 to 1, 1 not included. -1 if there are none. */
export function firstShown(phrases, lastId = '', random = Math.random) {
  const count = phrases.length;
  if (count < 2) return count - 1;
  const last = phrases.findIndex(phrase => phrase.id === lastId);
  const choices = last < 0 ? count : count - 1;
  const pick = Math.min(choices - 1, Math.floor(random() * choices));
  return last >= 0 && pick >= last ? pick + 1 : pick;
}

/** The phrase `step` places away from `index` (1 the next one, -1 the one before), going round. -1 if none. */
export function stepShown(index, step, count) {
  return count > 0 ? (((index + step) % count) + count) % count : -1;
}

/** Where the phrase in sight is once the list has changed: the same one (`id`) if it is still there; if not, the one
 *  that took its place (`index`), or the last one. -1 if there are none. */
export function followShown(phrases, id, index) {
  const at = phrases.findIndex(phrase => phrase.id === id);
  if (at >= 0) return at;
  return phrases.length ? Math.max(0, Math.min(index, phrases.length - 1)) : -1;
}
