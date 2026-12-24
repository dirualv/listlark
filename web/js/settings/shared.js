// What the sections of the settings share (engine.js, curriculum.js, connections.js, schedule.js…): the line where each
// one says how something went, how a request that did not work is said, drawing a part again without taking the cursor
// away from the user, adding a row to a list, and boxes of text as tall as what they say.

import { render } from '../html.js';
import { t } from '../i18n.js';
import { $, $$ } from '../ui.js';
import { mustWait } from '../press.js';
import { chosenName, engineName } from '../ai.js';
import { ApiError } from '../api.js';

/** Say something in the line a section has for it ("saved", what went wrong). `tone`: "ok", "error" or nothing. Returns
 *  whether the line is there. A line that fills or empties moves what is under it: it waits for the button of the mouse. */
export function sayIn(line, text, tone = '') {
  if (!line) return false;
  const say = () => {
    if (mustWait(say, line.id || line)) return;
    const now = (line.id && document.getElementById(line.id)) || line;          // it may have been drawn again meanwhile
    now.textContent = text;
    now.className = 'said' + (tone ? ' ' + tone : '');
  };
  say();
  return true;
}

/** What to say when the server could not be asked, or refused: the sentence of its code. */
export function failure(error) {
  if (!(error instanceof ApiError)) { console.error(error); return t('errors.unexpected.plain'); }
  if (error.kind === 'network') return t('settings.connect.no_server');
  if (error.status === 404) return t('settings.connect.old_server');
  return error.message || t('errors.server_status', { status: error.status });
}

/** How an engine (as the server describes it) is called where the page says what it is doing. */
export const engineLabel = engine => chosenName(engine) || engineName(null);

/** How long the user has been waiting for an answer: "0:07". */
export function elapsed(startedAt) {
  const seconds = Math.max(0, Math.round((Date.now() - startedAt) / 1000));
  return t('ai.profile.elapsed', { minutes: Math.floor(seconds / 60), seconds: String(seconds % 60).padStart(2, '0') });
}

/** Add a row to a list, with the cursor in it. */
export function addRow(list, markup) {
  const holder = document.createElement('div');
  render(holder, markup);
  const row = holder.firstElementChild;
  list.append(row);
  $$('textarea', row).forEach(fit);
  $('input, textarea', row).focus();
}

// How to find a control again once it has been drawn: by its id or, without one, by its name (and its value, for a
// choice) or by what it is for (its data-…); "" if another control of the container answers to the same
function pathOf(control, container) {
  const quoted = value => `"${CSS.escape(value)}"`;
  const mark = [...control.attributes].find(({ name }) => name.startsWith('data-'));
  const path = control.id ? `#${CSS.escape(control.id)}`
    : control.name ? `[name=${quoted(control.name)}]${/^(radio|checkbox)$/.test(control.type) ? `[value=${quoted(control.value)}]` : ''}`
      : mark ? `[${mark.name}=${quoted(mark.value)}]` : '';
  return path && container.querySelectorAll(path).length === 1 ? path : '';
}

/** Draw a part of the page again (`draw()`) and give the focus back to the control that had it, with what was being
 *  typed in it and where the cursor was: an answer of the server must not take a field away from under the user. */
export function keepFocus(container, draw) {
  const active = document.activeElement, path = active && container.contains(active) ? pathOf(active, container) : '';
  const had = path ? { value: active.value, start: active.selectionStart, end: active.selectionEnd, typed: /^(INPUT|TEXTAREA)$/.test(active.tagName) && !/^(radio|checkbox)$/.test(active.type) } : null;
  draw();
  const again = had && container.querySelector(path);
  if (!again) return;
  if (had.typed && again.value !== had.value) again.value = had.value;
  again.focus({ preventScroll: true });
  if (had.typed && Number.isInteger(had.start)) { try { again.setSelectionRange(had.start, had.end); } catch { /* not a text field */ } }
}

// Browsers that size a box of text to its content by themselves (CSS "field-sizing", see app.css) need nothing; the
// others get its height here
const sizesItself = typeof CSS !== 'undefined' && !!CSS.supports?.('field-sizing', 'content');

/** A box of text as tall as what it says, so that nothing has to be stretched by hand. */
export function fit(box) {
  if (sizesItself || !box?.isConnected || !box.offsetParent) return;
  box.style.height = 'auto';
  box.style.height = `${box.scrollHeight + box.offsetHeight - box.clientHeight}px`;
}

/** Every box of text inside `selector`. */
export function fitAll(selector) {
  if (!sizesItself) document.querySelectorAll(`${selector} textarea`).forEach(fit);
}

/** Once, when the page starts: a wider or narrower window wraps the texts inside `selector` again, and their height
 *  follows. */
export function fitOnResize(selector) {
  let waiting = 0;
  window.addEventListener('resize', () => { cancelAnimationFrame(waiting); waiting = requestAnimationFrame(() => fitAll(selector)); });
}
