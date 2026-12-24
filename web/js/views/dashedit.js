// Summary: its blocks where the user wants them, and the edit mode to change that (a part of views/summary.js, which
// calls mount(), paint(), leave() and onEscape()).
//
// Each block of Summary is in a wrapper with its name ("data-widget"); what is hidden, and where each one goes, is
// in the settings (see dashboard.js). Outside the edit mode a hidden block is not there at all, and a column with
// nothing in sight gives its room to the other. "Customize" turns the edit mode on: every block gets a bar on top,
// with its name, the arrows to move it (up, down, to the other column) and the eye that hides or shows it, and the
// whole block can be dragged with the pointer to another place, in either column. A hidden block stays in sight in
// the edit mode, folded to its bar, so it can be shown again. Nothing inside the blocks reacts while they are being
// arranged. Every change is saved at once; "Reset" goes back to the starting arrangement (and can be undone), and
// "Done" (or Escape, or leaving Summary) ends the edit mode.

import { html, raw, render } from '../html.js';
import { t } from '../i18n.js';
import { FIXED, canStep, defaultLayout, isDefault, isHidden, placeOf, shownColumns, stepWidget, toggleWidget } from '../dashboard.js';
import { data, updateSettings } from '../state.js';
import { $, $$, icon, undoable } from '../ui.js';

// The name of each block, as its bar says it
const NAMES = {
  figures: 'summary.edit.figures', offers: 'summary.offers.title', sites: 'sites.title', waiting: 'summary.apps.title',
  phrases: 'phrases.title', next: 'summary.next.title', activity: 'chart.activity.title', funnel: 'chart.funnel.title',
  weekly: 'chart.weekly.title',
};

const UNTITLED = ['figures', 'phrases'];   // the blocks with no title of their own in sight

let view = null;
let editing = false;
let dragged = null;           // the block being dragged
let dropped = false;          // … and whether it was let go of in a column

const layout = () => data.settings.dashboard;
const wrapperOf = id => $(`#view-summary [data-widget="${id}"]`);
const columnsInPage = () => [$('#sum-col-0'), $('#sum-col-1')];
const order = column => [...column.children].filter(child => child.matches('[data-widget]')).map(child => child.dataset.widget);

/** Once, when the page starts. */
export function mount() {
  view = $('#view-summary');
  for (const wrapper of $$('[data-widget]', view)) wrapper.prepend(Object.assign(document.createElement('div'), { className: 'dw-bar' }));
  view.addEventListener('click', click);
  const dash = $('#sum-dash');
  dash.addEventListener('dragstart', dragStart);
  dash.addEventListener('dragover', dragOver);
  dash.addEventListener('drop', event => { if (dragged) { event.preventDefault(); dropped = true; } });
  dash.addEventListener('dragend', dragEnd);
  place();
}

/** Summary is drawn: the blocks follow the arrangement (it may have changed elsewhere: an import, another tab). */
export function paint() {
  place();
}

/** Summary leaves the sight: the edit mode ends. */
export function leave() {
  if (editing) { editing = false; place(); }
}

/** Escape ends it too. */
export function onEscape() {
  if (editing) finish();
}

// ---------- putting the blocks in their place ----------

function place() {
  if (!view) return;
  const current = layout(), shown = shownColumns(current), focused = document.activeElement;
  const held = editing && focused?.closest('.dw-bar') ? { id: focused.closest('[data-widget]').dataset.widget, what: focused.dataset.dash } : null;
  columnsInPage().forEach((column, index) => {
    if (order(column).join() !== current.columns[index].join()) for (const id of current.columns[index]) column.append(wrapperOf(id));
    column.hidden = !editing && !shown[index].length;
  });
  $('#sum-dash').classList.toggle('one', !editing && shown.some(column => !column.length));
  view.classList.toggle('editing', editing);
  $('#sum-edit-restore').hidden = isDefault(current);
  for (const wrapper of $$('[data-widget]', view)) {
    const id = wrapper.dataset.widget, off = isHidden(current, id);
    wrapper.hidden = off && !editing;
    wrapper.classList.toggle('off', off);
    wrapper.draggable = editing && id !== FIXED;
    for (const child of wrapper.children) if (!child.matches('.dw-bar')) child.inert = editing;
    render(wrapper.firstElementChild, editing ? bar(id, current) : html``);
  }
  if (held) {
    // the bars are new: the keyboard stays on the same button of the same block, wherever it went (or on its eye, if
    // that arrow can go no further)
    const again = $(`[data-dash="${held.what}"]`, wrapperOf(held.id));
    (again && !again.disabled ? again : $('[data-dash="toggle"]', wrapperOf(held.id))).focus({ preventScroll: true });
  } else if (focused && focused !== document.activeElement && focused.isConnected && !focused.closest('[inert]')) focused.focus({ preventScroll: true });
}

function bar(id, current) {
  const name = t(NAMES[id]), off = isHidden(current, id), spot = placeOf(current, id);
  // the name, where the block does not show its own title (or is folded)
  const named = off || UNTITLED.includes(id);
  const button = (what, glyph, label, enabled = true) =>
    html`<button type="button" class="ib dw-b" data-dash="${what}" title="${label}" aria-label="${label}" ${enabled ? '' : raw('disabled')}>${icon(glyph)}</button>`;
  return html`${id === FIXED ? '' : icon('grip', 'dw-grip')}${named ? html`<b class="dw-name">${name}</b>` : ''}${off ? html`<span class="dw-off">${t('summary.edit.hidden')}</span>` : ''}
    <span class="dw-acts">${spot ? html`
      ${button('up', 'up', t('summary.edit.up', { widget: name }), canStep(current, id, 'up'))}
      ${button('down', 'down', t('summary.edit.down', { widget: name }), canStep(current, id, 'down'))}
      ${button('across', spot.column === 0 ? 'next' : 'prev', spot.column === 0 ? t('summary.edit.right', { widget: name }) : t('summary.edit.left', { widget: name }))}` : ''}
      ${button('toggle', off ? 'eye-off' : 'eye', off ? t('summary.edit.show', { widget: name }) : t('summary.edit.hide', { widget: name }))}</span>`;
}

// ---------- what the user does ----------

// Saved at once (and Summary is drawn again, as after any change of the settings)
function save(next) {
  updateSettings({ dashboard: next });
  place();
}

function start() {
  editing = true;
  place();
  $('[data-dash="done"]', view).focus({ preventScroll: true });
}

function finish() {
  editing = false;
  place();
  $('[data-dash="edit"]', view).focus({ preventScroll: true });
}

function restore() {
  const before = layout();
  save(defaultLayout());
  undoable(t('summary.edit.restored'), () => { save(before); return true; });
}

function click(event) {
  const button = event.target.closest('[data-dash]');
  if (!button || button.disabled) return;
  const what = button.dataset.dash;
  if (what === 'edit') return start();
  if (what === 'done') return finish();
  if (what === 'restore') return restore();
  const id = button.closest('[data-widget]')?.dataset.widget;
  if (!editing || !id) return;
  save(what === 'toggle' ? toggleWidget(layout(), id) : stepWidget(layout(), id, what));
}

// The block follows the pointer while it is dragged; where it is let go of, in a column, is saved. A drag given up
// (Escape, or let go of outside the columns) puts everything back. Whether it was let go of in a column is what the
// drop says: not every browser tells it when the drag ends.
function dragStart(event) {
  const wrapper = event.target.closest?.('[data-widget]');
  if (!editing || !wrapper || wrapper.dataset.widget === FIXED) return event.preventDefault();
  dragged = wrapper;
  dropped = false;
  event.dataTransfer.effectAllowed = 'move';
  event.dataTransfer.setData('text/plain', wrapper.dataset.widget);
  requestAnimationFrame(() => wrapper.classList.add('dragging'));
}

function dragOver(event) {
  const column = dragged && event.target.closest('#sum-dash > .stack');
  if (!column) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = 'move';
  const before = [...column.children].find(other => other !== dragged && other.matches('[data-widget]')
    && event.clientY < other.getBoundingClientRect().top + other.getBoundingClientRect().height / 2) || null;
  if (dragged.parentElement !== column || dragged.nextElementSibling !== before) column.insertBefore(dragged, before);
}

function dragEnd() {
  if (!dragged) return;
  dragged.classList.remove('dragging');
  dragged = null;
  if (!dropped) {
    // given up: the blocks go back to where the settings say
    for (const [index, column] of columnsInPage().entries()) for (const id of layout().columns[index]) column.append(wrapperOf(id));
    return place();
  }
  const moved = { ...layout(), columns: columnsInPage().map(order) };
  if (JSON.stringify(moved.columns) !== JSON.stringify(layout().columns)) save(moved);
}
