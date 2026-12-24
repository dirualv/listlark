// The blocks of Summary, as the user arranges them: which are hidden, and in which column and order each one is
// (views/dashedit.js lets the user change it; views/summary.js puts the blocks where this says).
//
// The figures go first, across the page, and can only be hidden; every other block goes in one of the two columns.
// The arrangement is saved with the settings, as { columns: [[ids], [ids]], hidden: [ids] }. What is read back is
// always whole: a block the saved arrangement does not name (one a newer version brought) goes at the end of its
// column, one it names twice is kept once, and one this version does not know is left out.

export const FIXED = 'figures';
export const COLUMNS = [
  ['offers', 'sites', 'waiting'],
  ['phrases', 'next', 'activity', 'funnel', 'weekly'],
];
export const WIDGETS = [FIXED, ...COLUMNS.flat()];

const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const copy = layout => ({ columns: layout.columns.map(column => [...column]), hidden: [...layout.hidden] });

/** The arrangement Listlark starts with: every block in sight. */
export function defaultLayout() {
  return { columns: COLUMNS.map(column => [...column]), hidden: [] };
}

/** The arrangement as it was saved (anything else gives the starting one), always whole. */
export function readLayout(saved) {
  const layout = { columns: [[], []], hidden: [] }, placed = new Set([FIXED]);
  const columns = isObject(saved) && Array.isArray(saved.columns) ? saved.columns : [];
  columns.slice(0, 2).forEach((column, index) => {
    for (const id of Array.isArray(column) ? column : []) {
      if (!WIDGETS.includes(id) || placed.has(id)) continue;
      placed.add(id);
      layout.columns[index].push(id);
    }
  });
  COLUMNS.forEach((column, index) => { for (const id of column) if (!placed.has(id)) layout.columns[index].push(id); });
  const hidden = isObject(saved) && Array.isArray(saved.hidden) ? saved.hidden : [];
  layout.hidden = WIDGETS.filter(id => hidden.includes(id));
  return layout;
}

/** What is saved of it. */
export function layoutToStored(layout) {
  return copy(readLayout(layout));
}

export function isDefault(layout) {
  return JSON.stringify(readLayout(layout)) === JSON.stringify(defaultLayout());
}

export const isHidden = (layout, id) => layout.hidden.includes(id);

/** Where a block is: { column, index }, or null for the figures (and for what is not a block). */
export function placeOf(layout, id) {
  for (const [column, ids] of layout.columns.entries()) {
    const index = ids.indexOf(id);
    if (index >= 0) return { column, index };
  }
  return null;
}

/** The block hidden if it was in sight, and in sight if it was hidden. */
export function toggleWidget(layout, id) {
  const next = copy(layout);
  if (!WIDGETS.includes(id)) return next;
  next.hidden = isHidden(layout, id) ? next.hidden.filter(other => other !== id) : WIDGETS.filter(other => other === id || next.hidden.includes(other));
  return next;
}

/** The block taken to a column (0 or 1), at a place in it (at the end if the place is past it). */
export function moveWidget(layout, id, column, index) {
  const from = placeOf(layout, id);
  if (!from || ![0, 1].includes(column)) return copy(layout);
  const next = copy(layout);
  next.columns[from.column].splice(from.index, 1);
  const target = next.columns[column];
  target.splice(Math.max(0, Math.min(Number.isInteger(index) ? index : target.length, target.length)), 0, id);
  return next;
}

/** What the arrows can do with a block: "up", "down" (in its column), "across" (to the same place in the other). */
export function canStep(layout, id, direction) {
  const place = placeOf(layout, id);
  if (!place) return false;
  if (direction === 'up') return place.index > 0;
  if (direction === 'down') return place.index < layout.columns[place.column].length - 1;
  return direction === 'across';
}

export function stepWidget(layout, id, direction) {
  if (!canStep(layout, id, direction)) return copy(layout);
  const { column, index } = placeOf(layout, id);
  if (direction === 'up') return moveWidget(layout, id, column, index - 1);
  if (direction === 'down') return moveWidget(layout, id, column, index + 1);
  return moveWidget(layout, id, 1 - column, index);
}

/** The columns with only the blocks in sight: an empty one gives its room to the other. */
export function shownColumns(layout) {
  return layout.columns.map(column => column.filter(id => !isHidden(layout, id)));
}
