// Summary: the user's phrases, one at a time (a part of views/summary.js, which calls mount(), paint() and leave()).
//
// A phrase stays in sight for a while (ROTATE_EVERY) and gives way to the next one with a soft fade (at once, for
// whoever asks the system for less motion). They do not change while the pointer is over the card, while the
// keyboard is in it, while the page is hidden or while they are being changed. Each visit to Summary starts on a
// phrase other than the one the visit before started with; the small arrows go back and forth, and the position
// says where in the list the phrase in sight is.
//
// The pencil turns the card into the list itself, in place: each phrase in its own field, saved when the field is
// left (or with Enter); up and down to put them in order; "Remove", which can be undone; and a field to add a new
// one. An empty phrase or one already in the list is not kept, and the card says why. With no phrases at all, the
// card is one quiet line that invites to write one. What is worked out without a page (what may be added, where a
// visit starts) is in phrases.js.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import { newId } from '../model.js';
import { moveItem } from '../settingsmodel.js';
import { MAX_PHRASES, MAX_PHRASE_LENGTH, ROTATE_EVERY, checkPhrase, firstShown, followShown, phraseLimit, startingPhrases, stepShown, withPhrase } from '../phrases.js';
import { data, defaults, lastPhraseShown, rememberPhraseShown, setPhrases } from '../state.js';
import { $, $$, icon, undoable } from '../ui.js';

// The starting phrases in the language of the page, for whoever has none of their own yet
const STARTING = ['phrases.default.1', 'phrases.default.2', 'phrases.default.3', 'phrases.default.4', 'phrases.default.5'];
const LONG = 110;           // a list with a phrase longer than this is written a little smaller

let card = null;
let editing = false;        // the card is the list, to change it
let visiting = false;       // Summary is in sight, and this visit has chosen where to start
let shown = -1;             // the phrase in sight: its place in the list, and its id
let shownId = '';
let drawn = '';             // what the card was last drawn with: it is drawn again only when that changes
let timer = null;
const holds = new Set();    // what keeps the phrase in sight from changing: "pointer", "keyboard", "hidden"

/** The phrases as they are now: the user's or, while none are saved, the starting ones. */
export function phrases() {
  return data.phrases ?? startingPhrases(defaults.phrases.length ? defaults.phrases : STARTING.map(key => t(key)));
}

/** Once, when the page starts. */
export function mount() {
  card = $('#sum-phrases');
  card.addEventListener('click', click);
  card.addEventListener('change', event => { if (event.target.matches('.ph-row textarea')) commit(event.target); });
  card.addEventListener('keydown', keydown);
  card.addEventListener('submit', event => { event.preventDefault(); add($('#ph-new', card)); });
  card.addEventListener('pointerenter', () => hold('pointer', true));
  card.addEventListener('pointerleave', () => hold('pointer', false));
  // the keyboard in the card (not a click on its arrows: the pointer is what holds it then)
  card.addEventListener('focusin', event => hold('keyboard', event.target.matches(':focus-visible')));
  card.addEventListener('focusout', event => { if (!card.contains(event.relatedTarget)) hold('keyboard', false); });
  document.addEventListener('visibilitychange', () => hold('hidden', document.hidden));
  hold('hidden', document.hidden);
}

/** Summary is drawn (it has come into sight, or something has changed): the card follows the list. */
export function paint() {
  const list = phrases();
  if (!visiting) {
    visiting = true;
    shown = firstShown(list, lastPhraseShown());
    rememberPhraseShown(list[shown]?.id);
  } else shown = followShown(list, shownId, shown);
  shownId = list[shown]?.id || '';
  // while something is being typed in the list, a change from another window waits: it is drawn afterwards
  if (state(list) !== drawn && !(editing && typing())) draw();
  schedule();
}

/** Summary leaves the sight: the phrases stop, and the next visit starts somewhere else. The list, if open, closes. */
export function leave() {
  visiting = false;
  editing = false;
  drawn = '';
  schedule();
}

// ---------- drawing ----------

function state(list) {
  return JSON.stringify([language(), editing, list]);
}

function typing() {
  return card.contains(document.activeElement) && /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);
}

function draw() {
  const list = phrases();
  drawn = state(list);
  card.classList.toggle('editing', editing);
  render(card, editing ? editor(list) : display(list));
}

function display(list) {
  if (!list.length) return html`<button type="button" class="ph-invite" data-ph="start">${icon('plus')}<span>${t('phrases.empty')}</span></button>`;
  const long = list.some(phrase => phrase.text.length > LONG), several = list.length > 1;
  const arrow = (action, label) => html`<button type="button" data-ph="${action}" title="${label}" aria-label="${label}">${icon(action)}</button>`;
  return html`<div class="ph-stage${long ? ' long' : ''}" aria-live="off">${list.map(phrase =>
    html`<p class="ph-text${phrase.id === shownId ? ' on' : ''}" data-id="${phrase.id}">${phrase.text}</p>`)}</div>
    <div class="ph-foot">${several ? html`${arrow('prev', t('phrases.prev'))}<span class="ph-pos">${position(list)}</span>${arrow('next', t('phrases.next'))}` : ''}
      <button type="button" class="ph-edit" data-ph="edit" title="${t('phrases.edit')}" aria-label="${t('phrases.edit')}">${icon('edit')}</button></div>`;
}

function position(list) {
  return t('phrases.position', { at: shown + 1, count: list.length });
}

function editor(list) {
  const full = list.length >= MAX_PHRASES;
  return html`<div class="card-h"><h2>${t('phrases.title')}</h2><p>${t('phrases.sub', { count: ROTATE_EVERY / 1000 })}</p>
      <button type="button" class="link" data-ph="done">${t('phrases.done')}</button></div>
    <div class="ph-list" role="list">${list.map((phrase, index) => row(phrase, index, list.length))}</div>
    <form class="ph-add" novalidate><input class="in" id="ph-new" maxlength="${MAX_PHRASE_LENGTH}" placeholder="${t('phrases.new.placeholder')}" aria-label="${t('phrases.new')}" autocomplete="off"${full ? html` disabled` : ''}>
      <button class="btn"${full ? html` disabled` : ''}>${icon('plus')}${t('phrases.add')}</button></form>
    <p class="said ph-said" id="ph-said" role="status">${full ? problem('full') : ''}</p>`;
}

function row(phrase, index, count) {
  const at = index + 1;
  return html`<div class="ph-row" role="listitem" data-id="${phrase.id}">
    <textarea class="in" rows="2" maxlength="${phraseLimit(phrase.text)}" aria-label="${t('phrases.phrase', { at })}">${phrase.text}</textarea>
    <span class="pf-tools">
      <button type="button" class="ib" data-move="-1" title="${t('personal.up')}" aria-label="${t('phrases.up', { at })}"${index === 0 ? html` disabled` : ''}>${icon('up')}</button>
      <button type="button" class="ib" data-move="1" title="${t('personal.down')}" aria-label="${t('phrases.down', { at })}"${index === count - 1 ? html` disabled` : ''}>${icon('down')}</button>
      <button type="button" class="ib" data-remove title="${t('profile.edit.remove')}" aria-label="${t('phrases.remove', { at })}">${icon('x')}</button></span></div>`;
}

// What is said under the list
function say(text, tone = '') {
  const line = $('#ph-said', card);
  if (!line) return;
  line.textContent = text;
  line.className = 'said ph-said' + (tone ? ' ' + tone : '');
}

// Why a phrase cannot be kept, in words ("emptied": one that was there, left empty)
function problem(what, limit = MAX_PHRASE_LENGTH) {
  switch (what) {
    case 'full': return t('phrases.problem.full', { count: MAX_PHRASES });
    case 'empty': return t('phrases.problem.empty');
    case 'emptied': return t('phrases.problem.emptied');
    case 'long': return t('phrases.problem.long', { count: limit });
    default: return t('phrases.problem.duplicate');
  }
}

// ---------- going round ----------

function hold(reason, on) {
  if (on) holds.add(reason); else holds.delete(reason);
  schedule();
}

// The next phrase comes after a while, counted again from now (after a change, a pause, a click on the arrows)
function schedule() {
  clearTimeout(timer);
  timer = null;
  if (visiting && !editing && !holds.size && phrases().length > 1) timer = setTimeout(turn, ROTATE_EVERY);
}

function turn() {
  timer = null;
  step(1, false);
  schedule();
}

// Another phrase in sight. `byUser`: the arrows (a screen reader says it); going round by itself is not announced
function step(by, byUser) {
  const list = phrases(), stage = $('.ph-stage', card);
  if (list.length < 2 || !stage) return;
  shown = stepShown(shown, by, list.length);
  shownId = list[shown].id;
  stage.setAttribute('aria-live', byUser ? 'polite' : 'off');
  for (const text of $$('.ph-text', stage)) text.classList.toggle('on', text.dataset.id === shownId);
  $('.ph-pos', card).textContent = position(list);
}

// ---------- changing them ----------

function open(focusNew = false) {
  editing = true;
  draw();
  schedule();
  if (focusNew) $('#ph-new', card)?.focus();
  else $('.ph-row textarea', card)?.focus();
}

function close() {
  editing = false;
  draw();
  schedule();
  $('[data-ph="edit"], [data-ph="start"]', card)?.focus();
}

// A phrase changed in its field: kept if it can be, put back as it was if not (and said why)
function commit(area) {
  const list = phrases(), phrase = list.find(each => each.id === area.closest('.ph-row').dataset.id);
  if (!phrase) return;
  const limit = phraseLimit(phrase.text), found = checkPhrase(area.value, list, { id: phrase.id, limit });
  if (found.text === phrase.text || found.problem) {
    area.value = phrase.text;
    if (found.problem) say(problem(found.problem === 'empty' ? 'emptied' : found.problem, limit), 'error');
    return;
  }
  const next = list.map(each => each.id === phrase.id ? { ...each, text: found.text } : each);
  setPhrases(next);
  area.value = found.text;
  drawn = state(next);          // the rows stay as they are: the field keeps the focus
  say(t('phrases.saved'), 'ok');
}

function add(input) {
  if (!input) return;
  const list = phrases(), found = checkPhrase(input.value, list);
  if (found.problem) { say(problem(found.problem), 'error'); return input.focus(); }
  const phrase = { id: newId(), text: found.text };
  setPhrases([...list, phrase]);
  shownId = phrase.id;          // the new phrase is the one in sight once the list closes
  draw();
  const field = $('#ph-new', card);
  if (field.disabled) return $('[data-ph="done"]', card).focus();       // that was the last one there can be: said under the list
  field.focus();
  say(t('phrases.added'), 'ok');
}

function remove(id) {
  const list = phrases(), index = list.findIndex(each => each.id === id), phrase = list[index];
  if (!phrase) return;
  setPhrases(list.filter(each => each.id !== id));
  draw();
  const rows = $$('.ph-row', card), next = rows[Math.min(index, rows.length - 1)];
  (next ? $('[data-remove]', next) : $('#ph-new', card))?.focus();
  // undone where it was, whatever else has changed since
  undoable(t('phrases.removed'), () => {
    const now = phrases(), back = withPhrase(now, phrase, index);
    if (back === now) return false;
    setPhrases(back);
    return true;
  });
}

function move(id, by) {
  const list = phrases(), index = list.findIndex(each => each.id === id), next = moveItem(list, index, by);
  if (next === list) return;
  setPhrases(next);
  draw();
  const row = $$('.ph-row', card)[index + by];
  ($(`[data-move="${by}"]:not([disabled])`, row) || $(`[data-move="${-by}"]`, row))?.focus();
}

function click(event) {
  const on = selector => event.target.closest(selector);
  const action = on('[data-ph]')?.dataset.ph;
  if (action === 'prev' || action === 'next') { step(action === 'next' ? 1 : -1, true); return schedule(); }
  if (action === 'edit' || action === 'start') return open(action === 'start' || !phrases().length);
  if (action === 'done') return close();
  const row = on('.ph-row');
  if (row && on('[data-move]')) return move(row.dataset.id, Number(on('[data-move]').dataset.move));
  if (row && on('[data-remove]')) return remove(row.dataset.id);
}

// Enter keeps the phrase being written (a phrase is one paragraph); Esc puts back what the field had, or, with
// nothing to put back, closes the list
function keydown(event) {
  if (!editing) return;
  const area = event.target.matches('.ph-row textarea') ? event.target : null;
  if (event.key === 'Enter' && area && !event.shiftKey) {
    event.preventDefault();
    return commit(area);
  }
  if (event.key !== 'Escape') return;
  const phrase = area && phrases().find(each => each.id === area.closest('.ph-row').dataset.id);
  if (phrase && area.value !== phrase.text) { area.value = phrase.text; return; }
  const input = event.target.id === 'ph-new' ? event.target : null;
  if (input?.value) { input.value = ''; return; }
  close();
}
