// How the page follows the AI meters (feed.js), against a pretend server: what it asks for, and when. Every value is
// invented.
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { engineName, rememberEngine } from '../../web/js/ai.js';
import { setLanguage } from '../../web/js/i18n.js';

setLanguage('es', 'es');
const offer = { id: 'a', url: 'https://jobs.example.com/a', site: 'ashby', title: 'Staff Nurse', company: 'Acme', work_mode: 'onsite',
  locations: ['Lisbon'], location_fit: 'yes', is_english: true, roles: [], role_match: true, also_at: [], posted_at: new Date().toISOString() };
// What the server writes into the page, and what the browser gives it, are only read when its modules load
const { fetch: realFetch, BroadcastChannel: realChannel } = globalThis;
globalThis.window = { addEventListener() {}, __LISTLARK_BOOT__: { store: {}, offers: { updated_at: '2031-03-04T10:00:00+01:00', offers: [offer] } } };
globalThis.document = { addEventListener() {} };
globalThis.BroadcastChannel = undefined;        // an open one would keep the tests from ending
const { assessAgain, feed, languageChanged, metersChanged, score, setMeters, start, startSync, stopAssessment, subscribe, tryAgain } = await import('../../web/js/feed.js');
delete globalThis.window; delete globalThis.document;
globalThis.BroadcastChannel = realChannel;
after(() => { globalThis.fetch = realFetch; });

const care = { id: 'care', name: 'Care', description: 'Day shifts', enabled: true };
const meters = (changes = {}) => ({ enabled: true, criteria: [], missing: { fit: null, reputation: null, salary: null }, ...changes,
  meters: { fit: { visible: true }, reputation: { enabled: false }, salary: { enabled: false }, ...changes.meters } });

// The server: `scoring` is how the meters are going now, `meters` how they are set up, `engine` what is said of the AI,
// `estimate` the answer (status and body) to what a batch would cost. Notes down what it is asked for, and what came
// with it
function server(t, { scoring = {}, meters: described = meters() } = {}) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const pretend = { asked: [], sent: {}, scoring: { state: 'idle', automatic: true, needs_confirmation: false, batch: null, ...scoring }, meters: described, engine: {}, estimate: [200, {}] };
  globalThis.fetch = async (path, { method = 'GET', body = null } = {}) => {
    const asked = `${method} ${path.split('?')[0].replace('/api/v1/', '')}`;
    pretend.asked.push(asked);
    pretend.sent[asked] = JSON.parse(body);
    const [status, answer] = asked === 'POST assessment/estimate' ? pretend.estimate
      : [200, asked === 'GET meters' ? pretend.meters : asked === 'GET ai/engine' ? await pretend.engine : pretend.scoring];
    return { ok: status === 200, status, json: async () => structuredClone(answer) };
  };
  feed.meters = meters();
  return pretend;
}

// Let what is under way go on, until nothing is being followed or for a few of the waits between two looks
async function pass(t, looks = 3) {
  for (let i = 0; i < looks; i++) {
    for (let turn = 0; turn < 20; turn++) await new Promise(done => setImmediate(done));
    t.mock.timers.tick(2000);
  }
}
const times = (pretend, what) => pretend.asked.filter(asked => asked === what).length;

test('with another engine, or a profile, what the meters lack is asked for again, and so is what is pending', async t => {
  const pretend = server(t);
  feed.meters = meters({ missing: { fit: { code: 'profile_missing', params: {} }, reputation: null, salary: null } });
  feed.estimate = { estimate: { offers: 0 }, changed: false };
  metersChanged();
  await pass(t);
  assert.deepEqual(pretend.asked, ['GET meters', 'GET scoring', 'POST scoring']);
  assert.equal(feed.meters.missing.fit, null);
  assert.equal(feed.estimate, null, 'it was for another batch');
});

test('a meter or a criterion that is switched on is asked for, if it can work; hiding one, or switching it off, asks for nothing', async t => {
  const pretend = server(t), on = { enabled: true }, lacks = { reputation: { code: 'ai_no_web_search', params: {} } };
  for (const [described, asked] of [[meters({ meters: { reputation: on }, missing: lacks }), 0], [meters({ meters: { reputation: on } }), 1], [meters({ meters: { reputation: on, salary: on } }), 1],
    [meters({ meters: { reputation: on, salary: on }, criteria: [care] }), 1], [meters({ meters: { reputation: { enabled: true, visible: false } }, criteria: [care] }), 0],
    [meters(), 0], [meters({ enabled: false }), 0], [meters(), 1]]) {
    pretend.asked.length = 0;
    setMeters(described);
    await pass(t);
    assert.equal(times(pretend, 'POST scoring'), asked, JSON.stringify(described));
  }
  feed.estimate = { estimate: { offers: 1 }, changed: false };
  setMeters(meters({ enabled: false }));
  assert.equal(feed.estimate, null, 'nothing is left to confirm');
});

test('how much there is to assess again is what the server counts, and it is counted again when what it depends on changes', async t => {
  const pretend = server(t);
  let drawn = 0;
  t.after(subscribe(() => { drawn++; }));
  for (const [offers, change, asked] of [[9, () => setMeters(meters({ criteria: [{ ...care, enabled: false }] })), ['GET scoring']],
    [5, languageChanged, ['PUT ai/engine', 'GET scoring']], [0, () => setMeters(meters({ enabled: false })), ['GET scoring']]]) {
    pretend.asked.length = 0;
    pretend.scoring.again = { outdated: { offers, companies: 1, salaries: 0 } };
    change();
    drawn = 0;
    await pass(t);
    assert.deepEqual(pretend.asked, asked);
    assert.deepEqual(feed.policy.again, pretend.scoring.again);
    assert.equal(drawn, 1, 'the page is told');
  }
});

test('what changes while a batch is running is looked at when it ends', async t => {
  const pretend = server(t), batch = { billing: 'subscription', offers: 9, stopped: false };
  // a criterion that is switched on, another engine, and the criterion switched off
  for (const change of [() => setMeters(meters({ criteria: [care] })), metersChanged, () => setMeters(meters())]) {
    pretend.asked.length = 0;
    pretend.scoring = { ...pretend.scoring, state: 'scoring', batch };
    score();
    await pass(t);
    assert.equal(feed.scoring.running, true);
    change();
    await pass(t);
    assert.equal(times(pretend, 'POST scoring'), 0, 'not in the middle of it');
    pretend.meters = feed.meters;
    pretend.scoring = { ...pretend.scoring, state: 'done', batch: { ...batch, stopped: true } };
    await pass(t);
    assert.equal(times(pretend, 'POST scoring'), 1);
    assert.equal(feed.notice, null, 'the batch that stopped is followed by another one');
    assert.equal(feed.scoring.running, false);
  }
});

test('a batch the user stops is told, and nothing follows it', async t => {
  const pretend = server(t, { scoring: { state: 'scoring', batch: { billing: 'subscription', offers: 9, stopped: false } } });
  score();
  await pass(t);
  setMeters(meters({ criteria: [care] }));
  stopAssessment();
  setMeters(meters({ criteria: [care], meters: { fit: { visible: false } } }));        // a column that is hidden
  pretend.scoring = { ...pretend.scoring, state: 'done', batch: { ...pretend.scoring.batch, stopped: true } };
  await pass(t);
  assert.equal(times(pretend, 'POST scoring'), 0);
  assert.equal(feed.notice.kind, 'assessed');
});

test('a batch that started by itself is only told when nothing of it could be assessed', async t => {
  const pretend = server(t), batch = { billing: 'subscription', offers: 2, companies: 1, salaries: 0, stopped: false };
  for (const [failures, told] of [[2, undefined], [3, 'assessed']]) {
    feed.notice = null;
    pretend.scoring = { ...pretend.scoring, state: 'scoring', batch };
    score();
    await pass(t);
    pretend.scoring = { ...pretend.scoring, state: 'done', failures, batch };
    await pass(t);
    assert.equal(feed.notice?.kind, told, `${failures} failures`);
  }
});

test('an engine paid per use that cannot be used says so instead of what a batch would cost', async t => {
  const pretend = server(t, { scoring: { automatic: false, needs_confirmation: true } });
  feed.notice = null;
  const nothing = { offers: 0, companies: 0, salaries: 0 }, estimate = { ...nothing, offers: 1, token: 'tok' };
  const opened = async (...answer) => {
    pretend.estimate = answer;
    feed.estimate = null;
    await score();
    return [feed.notice, feed.estimate?.estimate];
  };
  const refused = (code, engine, details) => opened(422, { error: { code, params: { engine, ...details } } });
  const told = (code, engine) => [{ kind: 'scoring_failed', reason: 'missing', error: { code, params: { engine } } }, undefined];
  assert.deepEqual(await refused('ai_no_key', 'openai_compatible'), told('ai_no_key', 'openai_compatible'));
  assert.deepEqual(await refused('ai_missing_package', 'anthropic', { package: 'anthropic', command: 'pip install anthropic' }),
    told('ai_missing_package', 'anthropic'), 'the command to run is for its settings to give');
  assert.deepEqual(await opened(200, estimate), [null, estimate], 'it can be used: that it cannot is not said any more');
  assert.deepEqual(await opened(200, nothing), [null, undefined], 'nobody asked for it: that there is nothing to score is not said');
  for (const other of [{ kind: 'synced' }, { kind: 'scoring_failed', reason: 'limit', error: null }]) {
    feed.notice = other;
    assert.deepEqual(await opened(200, estimate), [other, estimate], 'any other notice stays');
    assert.deepEqual(await refused('ai_no_key', 'openai_compatible'), [other, undefined], 'and is not hidden by this one');
  }
  feed.notice = null;
});

test('a sync and a batch say the language of the page, and so does the page when it opens, if the AI writes in another one', async t => {
  const pretend = server(t);
  startSync(['Staff Nurse']);
  score();
  await pass(t);
  assert.deepEqual([pretend.sent['POST sync'], pretend.sent['POST scoring']], [{ roles: ['Staff Nurse'], language: 'es' }, { language: 'es' }]);
  globalThis.document = { hidden: true, addEventListener() {} };
  t.after(() => { delete globalThis.document; });
  for (const [writes, told] of [['de', 1], ['es', 0]]) {
    pretend.asked.length = 0;
    pretend.engine = { language: writes };
    start();
    await pass(t);
    assert.equal(times(pretend, 'PUT ai/engine'), told, writes);
  }
  assert.deepEqual(pretend.sent['PUT ai/engine'], { language: 'es' });
});

test('trying again after a failure asks for the same: what the user wanted assessed again, or what is pending', async t => {
  const pretend = server(t), failed = { state: 'error', reason: 'connection', error: { code: 'ai_timeout', params: {} } };
  Object.assign(pretend.scoring, failed);
  await assessAgain('all');
  assert.equal(feed.notice.kind, 'scoring_failed');
  pretend.asked.length = 0;
  await tryAgain();
  assert.deepEqual([pretend.asked, pretend.sent['POST assessment/again']?.scope], [['POST assessment/again'], 'all']);
  await score();
  pretend.asked.length = 0;
  await tryAgain();
  assert.deepEqual(pretend.asked, ['GET scoring', 'POST scoring']);
});

test('what the page says is drawn again when it learns how the engine is called', async t => {
  const pretend = server(t);
  let describe, drawn;
  pretend.engine = new Promise(done => { describe = done; });
  globalThis.document = { hidden: true, addEventListener() {} };
  t.after(() => { delete globalThis.document; rememberEngine({}); });
  t.after(subscribe(() => { drawn = engineName('openai_compatible'); }));
  start();
  await pass(t);
  describe({ engine: 'openai_compatible', base_url: 'https://llm.example.com/v1', language: 'es' });
  await pass(t);
  assert.equal(drawn, 'llm.example.com');
});

test('after a sync, what the meters lack is asked for again', async t => {
  server(t, { scoring: { state: 'done' } });
  feed.meters = meters({ missing: { fit: { code: 'ai_engine_missing', params: {} }, reputation: null, salary: null } });
  startSync(['Staff Nurse']);
  await pass(t);
  assert.equal(feed.meters.missing.fit, null, 'the program has been installed in the meantime');
});
