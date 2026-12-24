// What a few sections of the settings page say and do (what waits while a button of the mouse is down, what goes back when
// it cannot be saved…), drawn without a browser: the page is a pretend one, that only keeps the markup put into each
// element, and so is the server. Every value is invented.
import { after, before, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { setLanguage } from '../../web/js/i18n.js';

const real = { fetch: globalThis.fetch, BroadcastChannel: globalThis.BroadcastChannel };
const page = {}, answers = { '/api/v1/ai/usage': {} }, heard = {};         // `heard`: what listens on the window

// An element, as far as drawing goes: nothing in it has the focus
const element = () => ({ innerHTML: '', textContent: '', className: '', dataset: {}, append() {}, addEventListener() {}, contains: () => false, querySelector: () => null, querySelectorAll: () => [] });
const open = (...ids) => { for (const id of ids) page[id] = element(); };
const choose = (engine, billing, base_url = null) => { answers['/api/v1/ai/engine'] = { engine, base_url, engines: [], capabilities: { billing } }; };

describe('the sections of the settings, without a browser', () => {
  let connections, curriculum, engine, feed, listenToButton, meters, mustWait, place, replies, schedule, settings, shared, ui;

  before(async () => {
    globalThis.fetch = async path => ({ ok: true, status: 200, json: async () => answers[path.split('?')[0]] });
    globalThis.BroadcastChannel = undefined;            // the store would keep one open
    globalThis.addEventListener = () => {};
    globalThis.window = { __LISTLARK_BOOT__: { store: {} }, addEventListener(type, listener) { heard[type] = listener; } };
    globalThis.document = { activeElement: null, body: element(), addEventListener() {}, querySelector: selector => page[selector] || null, querySelectorAll: () => [] };
    setLanguage('en', 'en-US');
    connections = await import('../../web/js/settings/connections.js');
    curriculum = await import('../../web/js/settings/curriculum.js');
    engine = await import('../../web/js/settings/engine.js');
    ({ feed } = await import('../../web/js/feed.js'));
    meters = await import('../../web/js/settings/meters.js');
    place = await import('../../web/js/settings/location.js');
    replies = await import('../../web/js/settings/replies.js');
    schedule = await import('../../web/js/settings/schedule.js');
    settings = await import('../../web/js/serversettings.js');
    shared = await import('../../web/js/settings/shared.js');
    ui = await import('../../web/js/ui.js');
    ({ listenToButton, mustWait } = await import('../../web/js/press.js'));
    open('#toast', '#toast-text', '#toast-undo', '#toast-action', '#toast-close', '#live');
    listenToButton();
    ui.initUi();
    replies.mount();
  });
  after(() => {
    Object.assign(globalThis, real);
    delete globalThis.addEventListener;
    delete globalThis.window;
    delete globalThis.document;
    setLanguage('es', 'es');
  });

  it('the AI engine: what a connection test says goes with the service and the key it was made with', async t => {
    const { fetch } = globalThis, chosen = { engine: 'openai_compatible', base_url: 'https://llm.example.com/v1', key_source: null };
    let underWay = null;          // while there is one, the test of the connection does not end
    t.mock.timers.enable({ apis: ['setTimeout'] });               // the notice of what was done goes away by itself
    globalThis.fetch = async (path, { method, body } = {}) => {
      const { engine: kind, base_url, api_key } = body ? JSON.parse(body) : {};
      if (kind) chosen.engine = kind;
      if (base_url) chosen.base_url = base_url;
      if (api_key || method === 'DELETE') chosen.key_source = api_key ? 'saved' : null;
      if (path.endsWith('/test')) await underWay;
      const described = { ...chosen, ready: true, model: 'small-model', engines: ['anthropic', 'openai_compatible'].map(each => ({ kind: each, needs_key: true })) };
      return { ok: true, status: 200, json: async () => path.includes('/ai/engine') ? described : {} };
    };
    t.after(() => { globalThis.fetch = fetch; });
    open('#engine-body', '#toast', '#toast-text', '#toast-undo', '#toast-action', '#live');

    const settled = () => new Promise(done => setImmediate(done));
    const press = selector => { engine.click({ target: { closest: each => each === selector } }); return settled(); };
    const set = field => { engine.change({ target: { ...field, closest: () => null } }); return settled(); };
    const choice = value => set({ name: 'engine-choice', value });
    const send = (form, field, value) => { page[field] = { ...element(), value }; engine.submit({ id: form }); return settled(); };
    const said = () => { const { innerHTML } = page['#engine-body']; return [/"said (ok|warn|error)"/.exec(innerHTML)[1], /✓ [^<]*/.exec(innerHTML)?.[0]]; };
    const answers = name => ['ok', `✓ ${name} answers. Model: small-model.`], untested = ['warn', undefined];

    await engine.paint();
    assert.deepEqual(said(), untested);
    await press('#engine-test');
    assert.deepEqual(said(), answers('llm.example.com'));
    await set({ id: 'engine-model-input', value: 'large-model' });
    assert.deepEqual(said(), ['ok', undefined], 'another model of the same service: it answers, but it was not this one');
    await send('form-engine-url', '#engine-url', 'https://ai.example.org/v1');
    assert.deepEqual(said(), untested, 'another address');

    await choice('anthropic');
    await press('#engine-test');
    assert.deepEqual(said(), answers('Anthropic'));
    ui.undoLast();
    await settled();
    assert.deepEqual(said(), untested, 'the choice undone');

    await send('form-engine-key', '#engine-key', 'invented');
    await press('#engine-test');
    assert.deepEqual(said(), answers('ai.example.org'));
    await send('form-engine-key', '#engine-key', 'invented too');
    assert.deepEqual(said(), ['ok', undefined], 'another key');
    await press('#engine-test');
    await press('#engine-key-forget');
    assert.deepEqual(said(), untested, 'the key forgotten');

    let end;
    underWay = new Promise(done => { end = done; });
    await press('#engine-test');
    await choice('anthropic');
    end();
    await settled();
    assert.deepEqual(said(), untested, 'another engine chosen before the test ends');
  });

  it('the sources: how old a job may be is said in days when they are whole ones', async () => {
    open('#sources-text');
    for (const [hours, said] of [[168, /in the last 7 days are kept/], [36, /in the last 36 hours are kept/], [null, /searched by your roles\.$/]]) {
      feed.offers = { max_age_hours: hours };
      await connections.paint();
      assert.match(page['#sources-text'].textContent, said);
    }
    feed.offers = null;
  });

  it('the replies: paid per use, every email costs money at every sync and nobody is asked', async () => {
    open('#set-replies', '#replies-switch', '#replies-body', '#replies-said');
    for (const [kind, billing, address, name] of [['anthropic', 'pay_per_use', null, 'Anthropic'], ['openai_compatible', 'pay_per_use', 'https://ai.example.com/v1', 'ai.example.com'],
      ['openai_compatible', 'local', 'http://127.0.0.1:1234/v1', ''], ['claude_code', 'subscription', null, '']]) {
      choose(kind, billing, address);
      answers['/api/v1/replies'] = { enabled: false, ready: false, engine: kind, max_per_check: 5, mailboxes: {}, status: { state: 'idle' }, found: [] };
      await Promise.all([engine.paint(), replies.paint()]);
      const said = page['#replies-body'].innerHTML;
      assert.match(said, /only passes to/, kind);
      if (name) assert.match(said, new RegExp(`paid to ${name}[^<]* up to 5 at every sync[^<]*without an estimate`), kind);
      else assert.doesNotMatch(said, /paid|estimate/, `${kind}, ${billing}`);
    }
  });

  // ---------- while a button of the mouse is down ----------

  const soon = () => new Promise(done => setTimeout(done));
  const press = (button = 0) => heard.pointerdown({ button });
  // Every drawing of an element puts new controls in it: `controls` ({ id: what is new in it })
  const drawsInto = (id, controls) => {
    let markup = '';
    Object.defineProperty(page[id], 'innerHTML', { get: () => markup, set(now) { markup = now; for (const [control, fresh] of Object.entries(controls)) page[control] = { ...element(), id: control.slice(1), ...fresh }; } });
  };

  it('nothing is drawn under a button of the mouse, however its release is told', async () => {
    let drawn = 0;
    const draw = () => { if (!mustWait(draw)) drawn++; };
    draw();
    assert.equal(drawn, 1, 'no button is down');
    for (const [release, event] of [['pointerup'], ['pointercancel'], ['blur'], ['contextmenu'], ['pointermove', { buttons: 0 }]]) {
      drawn = 0;
      press();
      draw();
      draw();
      heard.pointermove({ buttons: 1 });
      await soon();
      assert.equal(drawn, 0, `before ${release}`);
      heard[release](event);
      assert.equal(drawn, 0, 'after the click, which comes right after the release');
      await soon();
      assert.equal(drawn, 1, `once, after ${release}`);
    }
    press(2);                       // the right button opens a menu of the system, which keeps its release
    draw();
    assert.equal(drawn, 2);
  });

  it('what the server answers under a button comes after its release', async () => {
    const order = [], asked = settings.loadSettings().then(() => order.push('the answer'));
    press();
    await soon();
    await soon();
    order.push('the click');
    heard.pointerup();
    await asked;
    assert.deepEqual(order, ['the click', 'the answer']);
  });

  it('what is said under a button waits too, in its order: a line that fills or empties would move the button', async t => {
    const line = { ...element(), id: 'x-said', textContent: 'an old notice', className: 'said' };
    const draw = () => { if (!mustWait(draw)) line.textContent = ''; };
    const { getElementById } = document;
    t.after(() => { document.getElementById = getElementById; });
    document.getElementById = id => (id === line.id ? line : null);
    press();
    draw();
    shared.sayIn(line, 'Saved', 'ok');
    assert.equal(line.textContent, 'an old notice');
    heard.pointerup();
    await soon();
    assert.deepEqual([line.textContent, line.className], ['Saved', 'said ok']);
    press();
    shared.sayIn(line, 'Saved again', 'ok');
    draw();
    heard.pointerup();
    await soon();
    assert.equal(line.textContent, '', 'it was said before the drawing');
  });

  it('the replies: what is typed in the form of the mailbox stays, also when the answer comes under a button', async () => {
    open('#set-replies', '#replies-switch', '#replies-body', '#replies-said');
    drawsInto('#replies-body', { '#replies-account': { value: '' }, '#replies-host': { value: '' } });
    answers['/api/v1/replies'] = { enabled: false, ready: false, mailboxes: { own: { read: true } }, status: { state: 'idle' }, found: [] };
    await replies.paint();
    page['#replies-account'].value = 'alex@example.org';
    press();
    const painted = replies.paint();
    await soon();
    page['#replies-host'].value = 'imap.example.org';
    heard.pointerup();
    await painted;
    assert.deepEqual(['#replies-account', '#replies-host'].map(id => page[id].value), ['alex@example.org', 'imap.example.org']);
    delete page['#replies-account'];
    delete page['#replies-host'];
  });

  it('the replies: a choice of mailboxes that could not be saved goes back to how it was', async t => {
    open('#set-replies', '#replies-switch', '#replies-body', '#replies-said');
    answers['/api/v1/replies'] = { enabled: true, ready: true, mailboxes: { alerts: { read: true, set: true }, own: { read: false } }, status: { state: 'idle' }, found: [] };
    await replies.paint();
    const { fetch } = globalThis, { querySelectorAll } = document;
    const ticked = () => [...page['#replies-body'].innerHTML.matchAll(/id="replies-mailbox-(\w+)"[^>]* checked/g)].map(found => found[1]);
    assert.deepEqual(ticked(), ['alerts']);
    t.after(() => { globalThis.fetch = fetch; document.querySelectorAll = querySelectorAll; });
    document.querySelectorAll = () => [{ value: 'alerts' }, { value: 'own' }];
    globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };
    replies.change({ target: { name: 'replies-mailbox' } });
    assert.deepEqual(ticked(), ['alerts', 'own'], 'what was just ticked, while it is being saved');
    await soon();
    assert.deepEqual(ticked(), ['alerts']);
    assert.match(page['#replies-said'].className, /error/);
  });

  it('the profile: one that arrives under a button is drawn after it', async () => {
    open('#cv-body', '#prof-body');
    drawsInto('#prof-body', { '#prof-save': { disabled: false } });
    answers['/api/v1/cv'] = { cv: null, library: {} };
    answers['/api/v1/profile'] = { profile: { headline: 'Product designer' }, engine: 'claude_code', language: 'en' };
    press();
    const painted = curriculum.paint();
    await soon();
    assert.equal(page['#prof-save'], undefined);
    heard.pointerup();
    await painted;
    assert.equal(page['#prof-save'].disabled, true, 'there is nothing to save yet');
    assert.match(page['#prof-body'].innerHTML, /Product designer/);
    for (const id of ['#cv-body', '#prof-body', '#prof-save']) delete page[id];
  });

  it('the criteria: what could not be saved goes back to how it was, except what has been typed', async t => {
    const { fetch } = globalThis, criterion = id => ({ id, name: id, description: `About ${id}`, enabled: false, visible: true });
    let kept = { enabled: true, meters: {}, criteria: [criterion('hours'), criterion('travel')] }, offline = false;
    globalThis.fetch = async (path, { method, body } = {}) => {
      if (offline) throw new TypeError('Failed to fetch');
      if (path.includes('/meters') && method === 'PUT') kept = { ...kept, ...JSON.parse(body) };
      return { ok: true, status: 200, json: async () => (path.includes('/meters') ? kept : answers[path.split('?')[0]] || {}) };
    };
    t.after(() => { globalThis.fetch = fetch; });
    const inRow = (id, control) => ({ ...control, closest: selector => (selector === '[data-row]' ? { dataset: { row: id } } : selector === '[data-crit-remove]' && control.remove ? inRow(id, {}) : null) });
    const change = (id, crit, control) => { meters.change({ target: inRow(id, { dataset: { crit }, ...control }) }); return soon(); };
    const drawn = () => { const { innerHTML } = page['#meters-body']; return [...innerHTML.matchAll(/id="crit-enabled-(\w+)"( checked)?/g)].map(([, id, on]) => id + (on || '')); };
    open('#set-meters', '#meters-switch', '#meters-body', '#meters-said');
    await meters.paint();

    offline = true;
    await change('hours', 'enabled', { checked: true });
    assert.deepEqual(drawn(), ['hours', 'travel']);
    meters.click({ target: inRow('travel', { remove: true }) });
    assert.deepEqual(drawn(), ['hours']);
    await soon();
    assert.deepEqual(drawn(), ['hours', 'travel']);
    assert.match(page['#meters-said'].className, /error/, 'and why is still said');
    await change('hours', 'description', { value: 'No nights' });
    assert.match(page['#meters-said'].className, /error/);

    offline = false;
    await change('travel', 'enabled', { checked: true });
    assert.deepEqual(kept.criteria.map(({ id, description, enabled }) => [id, description, enabled]),
      [['hours', 'No nights', false], ['travel', 'About travel', true]]);
    assert.equal(page['#meters-said'].textContent, '');
  });

  it('the place: a choice that could not be saved goes back to how it was', async t => {
    const { fetch } = globalThis;
    let offline = false;
    answers['/api/v1/settings'] = { search: { location: { mode: 'simple', choices: { country: 'PT', remote_home: true, remote_region: false, remote_world: false, cities: ['Porto'] } } } };
    answers['/api/v1/countries'] = { countries: [{ code: 'PT', name: 'Portugal', region: 'europe' }] };
    globalThis.fetch = async (...asked) => { if (offline) throw new TypeError('Failed to fetch'); return fetch(...asked); };
    t.after(() => { globalThis.fetch = fetch; });
    open('#loc-body', '#loc-said');
    await settings.loadSettings();
    await place.paint();
    const ticked = () => / id="loc-remote-world" checked/.test(page['#loc-body'].innerHTML);
    assert.equal(ticked(), false);
    offline = true;
    place.change({ target: { id: 'loc-remote-world', checked: true } });
    await soon();
    await soon();
    assert.equal(ticked(), false);
    assert.match(page['#loc-said'].className, /error/);
  });

  it('the criteria: undoing a removal brings back that one, and the others stay as they are now', async t => {
    const { fetch } = globalThis, criterion = (id, description) => ({ id, name: id, description, enabled: true, visible: true });
    let kept = { enabled: true, meters: {}, criteria: [criterion('hours', 'Fixed hours'), criterion('travel', 'No travel'), criterion('team', 'A small team')] };
    globalThis.fetch = async (path, { method, body } = {}) => {
      if (path.includes('/meters') && method === 'PUT') kept = { ...kept, ...JSON.parse(body) };
      return { ok: true, status: 200, json: async () => (path.includes('/meters') ? kept : answers[path.split('?')[0]] || {}) };
    };
    t.after(() => { globalThis.fetch = fetch; });
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const settled = async () => { for (let turn = 0; turn < 5; turn++) await new Promise(done => setImmediate(done)); };
    const inRow = (id, control) => ({ ...control, closest: selector => (selector === '[data-row]' ? { dataset: { row: id } } : selector === '[data-crit-remove]' && control.remove ? inRow(id, {}) : null) });
    open('#set-meters', '#meters-switch', '#meters-body', '#meters-said');
    await meters.paint();
    meters.click({ target: inRow('travel', { remove: true }) });
    await settled();
    meters.change({ target: inRow('hours', { dataset: { crit: 'description' }, value: 'Fixed hours, no shifts' }) });
    await settled();
    ui.undoLast();
    await settled();
    assert.deepEqual(kept.criteria.map(({ id, description }) => [id, description]),
      [['hours', 'Fixed hours, no shifts'], ['travel', 'No travel'], ['team', 'A small team']]);
  });

  it('the automatic sync: when what it keeps cannot be read, that is what it says', async () => {
    open('#schedule-switch', '#schedule-body', '#schedule-said');
    answers['/api/v1/settings'] = { schedule: null };
    await settings.loadSettings();
    schedule.paint();
    assert.match(page['#schedule-body'].innerHTML, /can’t read one of the files in its data folder/);
  });

  it('the automatic sync: its notification only comes if the AI scores the jobs by itself', async () => {
    open('#schedule-switch', '#schedule-body', '#schedule-said');
    const draw = async ({ scoring = true, fit = null, automatic, needs_confirmation = false, ...chosen }) => {
      answers['/api/v1/meters'] = { enabled: scoring, missing: { fit } };
      answers['/api/v1/scoring'] = { state: 'idle', automatic, needs_confirmation, results: {} };
      answers['/api/v1/settings'] = { schedule: { enabled: true, times: ['08:00'], how: 'service', notify: true, notifications: 'system', ...chosen } };
      await settings.loadSettings();
      await schedule.refresh();
      return page['#schedule-body'].innerHTML;
    };
    const silent = /no notification comes/;
    const says = (reason, place) => new RegExp(`${reason}[^<]*no notification comes[^<]*<button[^>]* data-go-section="${place}"`);
    assert.doesNotMatch(await draw({ automatic: true }), silent);
    assert.match(await draw({ automatic: false, needs_confirmation: true }), says('pay-per-use engine', 'set-engine'));
    assert.match(await draw({ automatic: true, fit: { code: 'profile_missing', params: {} } }), says('isn’t scoring jobs', 'set-cv'), 'without a profile');
    assert.match(await draw({ automatic: false }), says('isn’t scoring jobs', 'set-engine'), 'the engine cannot be used');
    for (const needs_confirmation of [false, true]) {         // with the scoring off there is no estimate to confirm
      assert.match(await draw({ scoring: false, automatic: false, needs_confirmation }), says('isn’t scoring jobs', 'set-meters'));
    }
    assert.doesNotMatch(await draw({ automatic: true }), silent, 'the engine has been changed since');
    assert.doesNotMatch(await draw({ automatic: false, enabled: false }), silent, 'no automatic sync is asked for');
    assert.doesNotMatch(await draw({ automatic: false, notify: false }), silent, 'no notification is asked for');
    const cannot = await draw({ automatic: false, notifications: 'none' });
    assert.match(cannot, /This computer cannot show notifications/);
    assert.doesNotMatch(cannot, silent, 'said once');
  });
});
