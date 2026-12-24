// The arrangement of the blocks of Summary: what is read back from the settings, and what hiding, showing and
// moving a block do.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as dash from '../../web/js/dashboard.js';
import * as model from '../../web/js/model.js';

const START = { columns: [['offers', 'sites', 'waiting'], ['phrases', 'next', 'activity', 'funnel', 'weekly']], hidden: [] };

test('Listlark starts with every block in sight, in two columns, the figures on top', () => {
  assert.deepEqual(dash.defaultLayout(), START);
  assert.deepEqual(dash.WIDGETS, ['figures', ...START.columns.flat()]);
  assert.ok(dash.isDefault(START));
  assert.equal(dash.placeOf(START, 'figures'), null);
});

test('what is read back is always whole: unknown blocks out, repeated ones once, missing ones at the end of their column', () => {
  for (const odd of [null, undefined, 'x', 3, [], {}, { columns: 'x' }, { columns: [], hidden: 'all' }]) assert.deepEqual(dash.readLayout(odd), START, String(odd));
  const read = dash.readLayout({
    columns: [['weekly', 'offers', 'nonsense', 'offers', 7, 'figures'], 'not a column', ['phrases']],
    hidden: ['funnel', 'nonsense', 'figures', 'funnel'],
  });
  // only two columns count (a third is left out, and its blocks go back to where they start)
  assert.deepEqual(read, { columns: [['weekly', 'offers', 'sites', 'waiting'], ['phrases', 'next', 'activity', 'funnel']], hidden: ['figures', 'funnel'] });
  assert.deepEqual(dash.readLayout({ columns: [[], ['offers', 'sites', 'waiting', 'phrases', 'next', 'activity', 'funnel', 'weekly']] }).columns,
    [[], ['offers', 'sites', 'waiting', 'phrases', 'next', 'activity', 'funnel', 'weekly']], 'a column may be left empty');
});

test('hiding and showing a block, the figures included', () => {
  let layout = dash.toggleWidget(START, 'next');
  assert.deepEqual(layout.hidden, ['next']);
  layout = dash.toggleWidget(layout, 'figures');
  assert.deepEqual(layout.hidden, ['figures', 'next']);
  assert.ok(dash.isHidden(layout, 'figures'));
  assert.deepEqual(dash.toggleWidget(dash.toggleWidget(layout, 'next'), 'figures').hidden, []);
  assert.deepEqual(dash.toggleWidget(START, 'nonsense'), START);
  assert.deepEqual(START.hidden, [], 'the arrangement it starts from is not changed');
});

test('moving a block up, down and to the other column; the arrows that cannot go are said', () => {
  assert.equal(dash.canStep(START, 'offers', 'up'), false);
  assert.equal(dash.canStep(START, 'weekly', 'down'), false);
  assert.equal(dash.canStep(START, 'figures', 'across'), false);
  assert.deepEqual(dash.stepWidget(START, 'sites', 'up').columns[0], ['sites', 'offers', 'waiting']);
  assert.deepEqual(dash.stepWidget(START, 'sites', 'down').columns[0], ['offers', 'waiting', 'sites']);
  assert.deepEqual(dash.stepWidget(START, 'offers', 'up'), START);
  const across = dash.stepWidget(START, 'waiting', 'across');
  assert.deepEqual(across.columns, [['offers', 'sites'], ['phrases', 'next', 'waiting', 'activity', 'funnel', 'weekly']], 'to the same place in the other column');
  assert.deepEqual(dash.stepWidget(START, 'weekly', 'across').columns[0], ['offers', 'sites', 'waiting', 'weekly'], 'or to its end');
  assert.deepEqual(dash.moveWidget(START, 'phrases', 0, 0).columns, [['phrases', 'offers', 'sites', 'waiting'], ['next', 'activity', 'funnel', 'weekly']]);
  assert.deepEqual(dash.moveWidget(START, 'phrases', 0, 99).columns[0], ['offers', 'sites', 'waiting', 'phrases']);
  assert.deepEqual(dash.moveWidget(START, 'figures', 0, 0), START, 'the figures stay on top');
  assert.deepEqual(dash.moveWidget(START, 'offers', 2, 0), START);
  assert.ok(!dash.isDefault(across));
});

test('a column with nothing in sight is empty', () => {
  const layout = ['offers', 'sites', 'waiting'].reduce((current, id) => dash.toggleWidget(current, id), START);
  assert.deepEqual(dash.shownColumns(layout), [[], START.columns[1]]);
});

test('the arrangement is saved with the settings, and what the page does not know of them is kept', () => {
  const moved = dash.toggleWidget(dash.stepWidget(START, 'phrases', 'across'), 'funnel');
  const stored = model.settingsToStored({ ...model.parseSettings('{"theme": "dark", "of_a_later_version": 1}'), dashboard: moved });
  assert.deepEqual(stored.dashboard, moved);
  assert.equal(stored.of_a_later_version, 1);
  assert.deepEqual(model.parseSettings(JSON.stringify(stored)).dashboard, moved);
});
