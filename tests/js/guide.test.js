// The setup guide, as data: its steps and their addresses, and which of them an installation already has. Every name
// and address here is invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as guide from '../../web/js/guide.js';

const ON = { enabled: true, ready: true }, OFF = { enabled: false, ready: false }, NO_KEY = { enabled: true, ready: false };
const simple = country => ({ mode: 'simple', choices: { country, remote_home: true, remote_region: true, remote_world: false, cities: [] }, summary: null });

// An installation just made, once the server has answered everything
const NEW = {
  roles: [], location: { mode: 'any', choices: null, summary: null }, sources: { boards: ON, google_apify: OFF, linkedin_apify: OFF, email_alerts: OFF },
  syncedAt: null, engine: { engine: null, ready: false }, profile: { profile: null }, meters: { enabled: false },
  schedule: { enabled: false, how: 'service' }, replies: { enabled: false, ready: false, engine: null }, details: [],
  appWindow: { own: false, installed: false, offered: true },
};
// One with everything in use
const WHOLE = {
  roles: ['Staff Nurse'], location: simple('PT'), sources: { boards: ON, google_apify: ON, linkedin_apify: ON, email_alerts: ON },
  syncedAt: '2031-03-04T08:00:00+01:00', engine: { engine: 'claude_code', ready: true }, profile: { profile: { headline: 'Nurse' } }, meters: { enabled: true },
  schedule: { enabled: true, how: 'service' }, replies: { enabled: true, ready: true, engine: 'claude_code' }, details: [{ label: 'E-mail', value: 'alex@example.com' }],
  appWindow: { own: true, installed: false, offered: false },
};
const state = (step, changes, from = WHOLE) => guide.guideStates({ ...from, ...changes })[step];

test('each step has its address, and #guide alone names none', () => {
  assert.deepEqual(guide.GUIDE_STEPS, ['roles', 'where', 'sources', 'search', 'ai', 'schedule', 'replies', 'details', 'window']);
  for (const step of guide.GUIDE_STEPS) {
    assert.equal(guide.guideStep(step), step);
    assert.equal(guide.guideAddress(step), `guide/${step}`);
  }
  assert.equal(guide.guideStep(' Sources '), 'sources', 'however it is written');
  assert.equal(guide.guideAddress(''), 'guide');
  for (const unknown of ['', undefined, null, 7, 'nope', 'roles/extra', 'constructor', '__proto__']) {
    assert.equal(guide.guideStep(unknown), '', String(unknown));
    assert.equal(guide.guideAddress(unknown), 'guide', String(unknown));
  }
});

test('the steps follow one another, and the last one has none after it', () => {
  assert.equal(guide.stepAfter('roles'), 'where');
  assert.equal(guide.stepAfter('search'), 'ai', 'from what is needed to what is optional');
  assert.equal(guide.stepAfter('window'), '');
});

test('a new installation: what is left before there are offers, and nothing else', () => {
  const states = guide.guideStates(NEW);
  assert.deepEqual(states, { roles: 'todo', where: 'as_is', sources: 'done', search: 'todo', ai: 'todo', schedule: 'todo', replies: 'todo', details: 'todo', window: 'todo' });
  assert.equal(guide.stepsMissing(states), 2, 'no location filter is no step left: every offer is shown');
  assert.equal(guide.guideNext(states), 'roles');
  const withRoles = guide.guideStates({ ...NEW, roles: ['Staff Nurse'] });
  assert.equal(guide.stepsMissing(withRoles), 1);
  assert.equal(guide.guideNext(withRoles), 'search', 'the next one of those left, not the next in the list');
});

test('with everything in use every step is done, and the guide opens at its beginning', () => {
  const states = guide.guideStates(WHOLE);
  assert.ok(Object.values(states).every(each => each === 'done'), JSON.stringify(states));
  assert.equal(guide.stepsMissing(states), 0);
  assert.equal(guide.guideNext(states), 'roles');
});

test('what the server has not said is not known, instead of missing', () => {
  const states = guide.guideStates({ ...NEW, location: { mode: null, choices: null, summary: null }, sources: {}, engine: null, profile: null, meters: null, schedule: null, replies: null });
  assert.deepEqual(states, { roles: 'todo', where: null, sources: null, search: 'todo', ai: null, schedule: null, replies: null, details: 'todo', window: 'todo' });
  assert.equal(guide.stepsMissing(states), null, 'how many are left cannot be said yet');
  assert.equal(state('sources', { sources: null }), null);
  assert.equal(state('ai', { profile: null }), null, 'one of its three parts is enough not to know');
});

test('where the user can work', () => {
  assert.equal(state('where', { location: simple('PT') }), 'done');
  assert.equal(state('where', { location: simple('') }), 'todo', 'the simple choices need the country');
  assert.equal(state('where', { location: { mode: 'custom', choices: null, summary: null } }), 'done', 'rules written by hand');
  assert.equal(state('where', { location: { mode: 'any', choices: null, summary: null } }), 'as_is');
});

test('the sources: one that works is enough, and one switched on that cannot work is pointed out', () => {
  assert.equal(state('sources', { sources: { boards: ON, linkedin_apify: OFF } }), 'done');
  assert.equal(state('sources', { sources: { boards: ON, linkedin_apify: NO_KEY } }), 'attention');
  assert.equal(state('sources', { sources: { boards: { enabled: false, ready: true }, linkedin_apify: NO_KEY } }), 'todo', 'nothing to look with');
  assert.equal(state('sources', { sources: { boards: { enabled: false, ready: true } } }), 'todo');
  const states = guide.guideStates({ ...WHOLE, sources: { boards: ON, linkedin_apify: NO_KEY } });
  assert.equal(guide.stepsMissing(states), 0, 'offers come in all the same');
  assert.equal(guide.guideNext(states), 'roles');
});

test('the AI takes an engine that works, a profile and the meters on', () => {
  assert.deepEqual(guide.aiParts(WHOLE), { engine: true, profile: true, meters: true });
  assert.deepEqual(guide.aiParts(NEW), { engine: false, profile: false, meters: false });
  assert.deepEqual(guide.aiParts({ engine: null, profile: null, meters: null }), { engine: null, profile: null, meters: null });
  assert.equal(state('ai', { profile: { profile: null } }), 'todo');
  assert.equal(state('ai', { meters: { enabled: false } }), 'todo');
  assert.equal(state('ai', { engine: { engine: 'codex', ready: false } }), 'attention', 'chosen, but it cannot be used yet');
  assert.equal(state('ai', { engine: { engine: null, ready: false } }), 'attention', 'the meters are on with nothing to assess with');
  assert.equal(state('ai', { engine: { engine: 'codex', ready: false } }, NEW), 'attention');
});

test('the automatic sync and the replies: off, on, or on without what they need', () => {
  assert.equal(state('schedule', { schedule: { enabled: false, how: 'unavailable' } }), 'todo');
  assert.equal(state('schedule', { schedule: { enabled: true, how: 'while_open' } }), 'done');
  assert.equal(state('schedule', { schedule: { enabled: true, how: 'unavailable' } }), 'attention');
  assert.equal(state('replies', { replies: { enabled: true, ready: false, engine: 'codex' } }), 'attention', 'no mailbox');
  assert.equal(state('replies', { replies: { enabled: true, ready: true, engine: null } }), 'attention', 'no engine to read with');
  assert.equal(state('replies', { replies: { enabled: false, ready: true, engine: 'codex' } }), 'todo');
});

test('a window of its own: there, offered by the browser, or not to be told from a tab', () => {
  const tab = { own: false, installed: false, offered: false };
  assert.equal(state('window', { appWindow: { ...tab, own: true } }), 'done');
  assert.equal(state('window', { appWindow: { ...tab, installed: true } }), 'done');
  assert.equal(state('window', { appWindow: { ...tab, offered: true } }), 'todo');
  assert.equal(state('window', { appWindow: tab }), null);
  const all = appWindow => guide.allDone(guide.guideStates({ ...WHOLE, appWindow }));
  assert.equal(all({ ...tab, own: true }), true);
  assert.equal(all(tab), true, 'what cannot be known does not keep the rest from being done');
  assert.equal(all({ ...tab, offered: true }), false);
  assert.equal(guide.allDone(guide.guideStates({ ...WHOLE, meters: null })), false, 'any other step has to be known');
});
