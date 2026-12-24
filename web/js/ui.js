// The pieces every screen uses: finding elements, the texts of the markup, the notice at the bottom with its "Undo",
// menus, tooltips, dialogs, and the bars that say something is not being saved.
//
//     $(selector), $$(selector)            one element, or all of them as a list
//     icon(name)                           an icon of the sheet in index.html, as markup for html`…`
//     applyI18n(root)                      put the texts into the markup of index.html (data-i18n…)
//     toast(text)                          a notice at the bottom, gone after a few seconds
//     undoable(text, undo, action)         the same with "Undo": `undo` is called by the button or by the Z key;
//                                          `action` ({ label, run }), a button that offers what to do next
//     download(name, text, type)           give the user a file made here (an export, a calendar)
//     undoLast()                           undo the last thing that can be undone
//     togglePopover(id, anchor)            open (or close) one of the menus of index.html under a button
//     onPopoverOpen(id, fill)              what to write in that menu each time it opens
//     menu(anchor, {…})                    a menu made on the spot (the states of an application)
//     closeMenus()                         close whatever menu is open
//     showTip(x, y, title, text), hideTip()
//     refreshTip()                         the page has changed: the tooltip in sight says what its element says now
//     openDialog(dialog), dialogOpen()
//     copyText(text)                       to the clipboard; resolves to whether it worked
//     showStoreStatus(status), showProblems(list)
//
// Menus follow what people expect of them: the arrows move through a menu, Esc closes it and gives the focus back
// to the button that opened it, a click anywhere else closes it. Any element with data-tip (and data-tip-text for a
// second line) gets a tooltip, with the mouse and with the keyboard. A button with data-pop="id" opens that menu,
// and one with data-close closes the dialog it is in.

import { html, raw, render } from './html.js';
import { t } from './i18n.js';

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

/** An icon of the sheet at the top of index.html. `name` and `extra` (more classes) are written by the app. */
export function icon(name, extra = '') {
  return raw(`<svg class="i${extra ? ' ' + extra : ''}" aria-hidden="true"><use href="#i-${name}"/></svg>`);
}

// ---------- the texts of the markup ----------

const ATTRIBUTES = [['data-i18n-title', 'title'], ['data-i18n-label', 'aria-label'], ['data-i18n-placeholder', 'placeholder']];

/** Put the texts of the language in use into everything under `root` that names a key. */
export function applyI18n(root = document) {
  for (const element of $$('[data-i18n]', root)) element.textContent = t(element.dataset.i18n);
  for (const [from, to] of ATTRIBUTES) {
    for (const element of $$(`[${from}]`, root)) element.setAttribute(to, t(element.getAttribute(from)));
  }
}

// ---------- the notice at the bottom, and undoing ----------

const UNDO_KEPT = 30, TOAST_TIME = 9000;
const undoStack = [];
let toastTimer = null;

function hideToast() {
  clearTimeout(toastTimer);
  $('#toast').hidden = true;
}

// While a dialog is open, everything outside it is out of reach (and behind its veil): the notice moves into the
// dialog, so its "Undo" can be clicked, and comes back to the page when the dialog closes
function bringToFront() {
  const host = $('dialog[open]') || document.body;
  for (const element of [$('#toast'), $('#live')]) if (element.parentElement !== host) host.append(element);
}

let toastAction = null;      // what the button of the notice that offers a next thing does

/** Say something at the bottom of the page for a few seconds. `action`: { label, run }, a button that offers what
 *  to do next (it closes the notice). */
export function toast(text, { undo = false, action = null } = {}) {
  bringToFront();
  $('#toast-text').textContent = text;
  $('#toast-undo').hidden = !undo;
  toastAction = action;
  $('#toast-action').hidden = !action;
  $('#toast-action').textContent = action ? action.label : '';
  $('#toast').hidden = false;
  $('#live').textContent = text;          // for screen readers: the notice itself comes and goes
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, TOAST_TIME);
}

/** Say what has just been done and offer to undo it. `undo()` takes it back and returns whether it could; with
 *  no `undo` (nothing changed) it is a plain notice. `action`: as in toast(). */
export function undoable(text, undo, action = null) {
  if (undo) {
    undoStack.push(undo);
    if (undoStack.length > UNDO_KEPT) undoStack.shift();
  }
  toast(text, { undo: !!undo, action });
}

/** Give the user a file made here: `name`, its text and its type. The browser saves it as it saves any download. */
export function download(name, text, type) {
  const address = URL.createObjectURL(new Blob([text], { type }));
  const link = Object.assign(document.createElement('a'), { href: address, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(address), 10000);
}

/** Take back the last thing that can be undone (the button of the notice, or the Z key). */
export function undoLast() {
  const undo = undoStack.pop();
  if (!undo) return toast(t('undo.nothing'));
  toast(undo() ? t('undo.done') : t('undo.gone'));
}

// ---------- menus ----------

let opened = null;      // the menu that is open: { element, anchor, transient }
const openers = new Map();

/** Close the menu that is open. `returnFocus`: give the focus back to the button that opened it. */
export function closeMenus(returnFocus = false) {
  if (!opened) return;
  const { element, anchor, transient } = opened;
  opened = null;
  if (transient) element.remove(); else element.hidden = true;
  anchor?.setAttribute('aria-expanded', 'false');
  if (returnFocus) anchor?.focus();
}

// Under its button or, `over` it, with its first choice where the button is (two clicks without moving the mouse)
function place(element, anchor, align, over = false) {
  const box = anchor.getBoundingClientRect(), width = element.offsetWidth;
  const left = over ? box.right + 18 - width : align === 'left' ? box.left : box.right - width;
  element.style.left = Math.max(12, Math.min(innerWidth - width - 12, left)) + 'px';
  element.style.top = Math.max(12, Math.min(innerHeight - element.offsetHeight - 12, over ? box.top - 12 : box.bottom + 6)) + 'px';
}

const isMenu = element => element.getAttribute('role') === 'menu';
const menuItems = element => $$('[role^="menuitem"]', element);

function show(element, anchor, { align = 'right', transient = false, over = false } = {}) {
  closeMenus();
  hideTip();
  element.hidden = false;
  place(element, anchor, align, over);
  anchor.setAttribute('aria-expanded', 'true');
  opened = { element, anchor, transient };
  const first = isMenu(element) ? $('[aria-checked="true"]', element) || menuItems(element)[0] : element;
  first?.focus({ preventScroll: true });
}

/** What to write in one of the menus of index.html each time it is about to open: fill(element). */
export function onPopoverOpen(id, fill) {
  openers.set(id, fill);
}

/** Open the menu of index.html with that id under `anchor`, or close it if it is the one that is open. */
export function togglePopover(id, anchor) {
  const element = document.getElementById(id);
  if (!element) return;
  if (opened?.element === element) return closeMenus(true);
  openers.get(id)?.(element);
  show(element, anchor);
}

/** A menu made on the spot under `anchor` (or `over` it). `items`: markup whose choices carry data-value;
 *  `onPick(value)` gets the one that is chosen. `label` names it for screen readers; `heading` is shown at its top.
 *  A choice with the class "hot" stands out until the pointer moves to another one. */
export function menu(anchor, { label, heading = '', items, onPick, width = 200, align = 'left', over = false }) {
  if (opened?.anchor === anchor) return closeMenus(true);      // a second click on its button closes it
  const element = document.createElement('div');
  element.className = 'pop';
  element.setAttribute('role', 'menu');
  element.setAttribute('aria-label', label);
  element.style.minWidth = width + 'px';
  render(element, html`${heading ? html`<h4>${heading}</h4>` : ''}${items}`);
  element.addEventListener('click', event => {
    const item = event.target.closest('[data-value]');
    if (!item) return;
    closeMenus(true);
    onPick(item.dataset.value);
  });
  element.addEventListener('pointerover', event => {
    const item = event.target.closest('.mi');
    if (item) for (const choice of $$('.mi', element)) choice.classList.toggle('hot', choice === item);
  });
  // inside a dialog, the menu goes into it: everything outside an open dialog is out of reach
  ($('dialog[open]') || document.body).append(element);
  show(element, anchor, { align, transient: true, over });
}

function menuKeys(event) {
  if (!opened) return;
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); return closeMenus(true); }      // (an open dialog stays open)
  if (!isMenu(opened.element)) return;
  if (event.key === 'Tab') return closeMenus(true);              // it goes on from the button of the menu
  const items = menuItems(opened.element), at = items.indexOf(document.activeElement);
  const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[event.key];
  if (to === undefined || !items.length) return;
  event.preventDefault();
  items[(to + items.length) % items.length].focus();
}

// ---------- tooltips ----------

let tipped = null;          // the element whose tooltip is in sight

/** Show a tooltip centred above the point (x, y) of the window: a title and, under it, a text. */
export function showTip(x, y, title, text = '') {
  tipped = null;
  const tip = $('#tip'), strong = document.createElement('b');
  strong.textContent = title;
  tip.replaceChildren(strong, document.createTextNode(text));
  tip.hidden = false;
  const half = tip.offsetWidth / 2;
  tip.style.left = Math.max(half + 8, Math.min(innerWidth - half - 8, x)) + 'px';
  tip.style.top = Math.max(tip.offsetHeight + 16, y) + 'px';
}

export function hideTip() {
  tipped = null;
  $('#tip').hidden = true;
}

function tipOf(element) {
  const box = element.getBoundingClientRect();
  showTip(box.left + box.width / 2, box.top, element.dataset.tip, element.dataset.tipText || '');
  tipped = element;
}

/** The page has changed: the tooltip in sight says what its element says now, or goes away with it. */
export function refreshTip() {
  if (!tipped) return;
  if (tipped.isConnected) tipOf(tipped);
  else hideTip();
}

// ---------- dialogs ----------

/** Open a dialog on top of the page. The browser keeps the focus inside it, closes it with Esc and gives the
 *  focus back to where it was. */
export function openDialog(dialog) {
  closeMenus();
  hideTip();
  if (!dialog.open) dialog.showModal();
}

export function dialogOpen() {
  return !!$('dialog[open]');
}

// ---------- the clipboard ----------

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; }
  catch {
    const area = Object.assign(document.createElement('textarea'), { value: text });
    area.style.position = 'fixed'; area.style.opacity = '0';
    document.body.appendChild(area); area.select();
    const copied = document.execCommand('copy'); area.remove(); return copied;
  }
}

// ---------- the bars that stay in sight ----------

const bars = {};

function bar(name, visible, text, { reload = false, bottom = false } = {}) {
  if (!bars[name] && visible) {
    const element = bars[name] = Object.assign(document.createElement('div'), { className: 'alert-bar' + (bottom ? ' bottom' : '') });
    element.setAttribute('role', 'alert');
    element.append(document.createElement('span'));
    if (reload) {
      const button = Object.assign(document.createElement('button'), { type: 'button' });
      button.addEventListener('click', () => location.reload());
      element.append(button);
    }
    document.body.append(element);
  }
  if (!bars[name]) return;
  bars[name].hidden = !visible;
  bars[name].firstChild.textContent = text;
  if (reload) bars[name].lastChild.textContent = t('store.reload');
}

/** Say, at the top of the page and for as long as it lasts, that changes are not being saved (see store.js). */
export function showStoreStatus(status) {
  bar('conflict', status.conflict, t('store.conflict'), { reload: true });
  bar('failing', status.failing, t('store.failing'));
  bar('rejected', status.rejected, t('store.rejected'));
}

// What the server may report when it starts, by its code: the key of the text that says it
const PROBLEMS = { config_unreadable: 'problems.config_unreadable', file_unreadable: 'problems.file_unreadable' };

/** What the server reports when it starts (a settings file it cannot read): it stays in sight, at the bottom.
 *  Each problem is a code with its details, { code, params }. */
export function showProblems(problems) {
  const said = ({ code, params }) => PROBLEMS[code] ? t(PROBLEMS[code], params) : t('problems.unknown', { code });
  const list = (Array.isArray(problems) ? problems : []).map(said);
  bar('problems', list.length > 0, list.join(' · '), { bottom: true });
}

// ---------- what listens on the whole page ----------

/** Start listening. Called once, when the page starts. */
export function initUi() {
  document.addEventListener('click', event => {
    const closer = event.target.closest('dialog [data-close]');
    if (closer) return closer.closest('dialog').close();
    const trigger = event.target.closest('[data-pop]');
    if (trigger) return togglePopover(trigger.dataset.pop, trigger);
    // a click outside the menu closes it (the button that opened it sees to its own clicks)
    if (!event.target.closest('.pop') && !opened?.anchor.contains(event.target)) closeMenus();
  });
  document.addEventListener('keydown', menuKeys, true);
  document.addEventListener('pointerover', event => { const element = event.target.closest?.('[data-tip]'); if (element) tipOf(element); });
  document.addEventListener('pointerout', event => { if (event.target.closest?.('[data-tip]')) hideTip(); });
  document.addEventListener('focusin', event => { if (event.target.matches?.('[data-tip]:focus-visible')) tipOf(event.target); });
  document.addEventListener('focusout', event => { if (event.target.matches?.('[data-tip]')) hideTip(); });
  // a menu made on the spot is tied to a row that moves when the page scrolls
  addEventListener('scroll', () => { if (opened?.transient) closeMenus(); hideTip(); }, { passive: true });
  addEventListener('resize', () => { closeMenus(); hideTip(); });
  document.addEventListener('close', bringToFront, true);      // a dialog has closed ("close" does not bubble: it is caught on its way down)
  $('#toast-undo').addEventListener('click', undoLast);
  $('#toast-action').addEventListener('click', () => { const action = toastAction; hideToast(); action?.run(); });
  $('#toast-close').addEventListener('click', hideToast);
  // a logo that does not load gives way to the initial of the company
  document.addEventListener('error', event => {
    const image = event.target;
    if (image.tagName !== 'IMG' || !image.classList.contains('logo')) return;
    image.replaceWith(Object.assign(document.createElement('span'), { className: image.className, textContent: image.dataset.initial || '?' }));
  }, true);
}
