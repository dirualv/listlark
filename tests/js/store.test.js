// The store of the page against a pretend server that follows the real protocol (versions, and 409 when what is
// saved is not what the change was made on). Each case opens one or two windows of the page: "sibling" tabs hear
// each other (same browser), the others do not (another browser, or a copy that was restored).
//
// These cases wait in real time (the store retries and waits for its siblings), so they run side by side.
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createStore } from '../../web/js/store.js';
import { setLanguage } from '../../web/js/i18n.js';

const sleep = ms => new Promise(done => setTimeout(done, ms));
const KEY = 'tracking-aplicaciones-v1', PHRASES = 'tracking-motivation-v1', CACHE = 'tracking-cache-anything-v2';
const versionOf = value => value == null ? '' : createHash('sha256').update(Buffer.from(value, 'utf8')).digest('hex').slice(0, 16);
const A1 = JSON.stringify([{ id: '1', empresa: 'Acme', estado: 'aplicado' }]);
const A2 = JSON.stringify([{ id: '1', empresa: 'Acme', estado: 'entrevista' }]);
const A3 = JSON.stringify([{ id: '1', empresa: 'Acme', estado: 'aplicado' }, { id: '2', empresa: 'Globex', estado: 'aplicado' }]);

// The server: what it holds, what was asked of it, and switches to make it fail
function server(initial = {}) {
  const it = { up: true, data: new Map(Object.entries(initial)), log: [], refuse: null, closed: new Set() };
  it.fetch = tab => async (url, options = {}) => {
    const answer = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body });
    const method = options.method || 'GET';
    if (it.closed.has(tab)) return new Promise(() => {});      // a closed tab does nothing any more
    if (!it.up) { it.log.push([tab, method, url, 'DOWN']); throw new TypeError('down'); }
    if (url === '/api/v1/store') { it.log.push([tab, 'GET', url, 200]); return answer(200, { versions: Object.fromEntries([...it.data].map(([key, value]) => [key, versionOf(value)])) }); }
    assert.ok(url.startsWith('/api/v1/store/'), url);
    assert.equal(options.headers?.['X-Listlark-Request'], '1', 'every request says it comes from the page');
    const key = decodeURIComponent(url.slice('/api/v1/store/'.length));
    const held = it.data.has(key) ? it.data.get(key) : null;
    if (method === 'GET') { it.log.push([tab, 'GET', key, 200]); return answer(200, { value: held, version: versionOf(held) }); }
    if (it.refuse && it.refuse(key)) { it.log.push([tab, method, key, 400]); return answer(400, { error: { code: 'bad_request', params: {} } }); }
    if (method === 'DELETE') { it.data.delete(key); it.log.push([tab, method, key, 200]); return answer(200, { ok: true }); }
    const body = JSON.parse(options.body);
    if (body.value === held) { it.log.push([tab, method, key, 200, 'same']); return answer(200, { ok: true, version: versionOf(held) }); }
    if ('base' in body && body.base !== null && body.base !== versionOf(held)) {
      it.log.push([tab, method, key, 409]);
      return answer(409, { error: { code: 'store_conflict', params: {} }, version: versionOf(held), value: held });
    }
    it.data.set(key, body.value);
    it.log.push([tab, method, key, 200]);
    return answer(200, { ok: true, version: versionOf(body.value) });
  };
  it.puts = (key, status) => it.log.filter(line => line[1] === 'PUT' && line[2] === key && (status === undefined || line[3] === status)).length;
  return it;
}

// A window of the page: its store, with a browser around it that the test controls
function open(from, name, saved) {
  const heard = { window: {}, document: {} }, changes = [], messages = [];
  const listen = where => (type, listener) => { (heard[where][type] ||= []).push(listener); };
  class Channel {
    constructor(channelName) { this.name = channelName; this.listeners = []; tab.channel = this; }
    addEventListener(type, listener) { this.listeners.push(listener); }
    postMessage(data) { messages.push(data); this.deliver?.(data); }
  }
  const tab = { name, messages, changes };
  tab.store = createStore({ store: saved, store_versions: Object.fromEntries(Object.entries(saved).map(([key, value]) => [key, versionOf(value)])) }, {
    fetch: from.fetch(name), BroadcastChannel: Channel,
    window: { addEventListener: listen('window') }, document: { hidden: false, addEventListener: listen('document') },
  });
  tab.store.subscribe((key, value) => changes.push([key, value]));
  tab.focus = () => (heard.window.focus || []).forEach(listener => listener());
  // would the browser ask before closing it?
  tab.blocksClosing = () => { let blocked = false; (heard.window.beforeunload || []).forEach(listener => listener({ preventDefault() { blocked = true; } })); return blocked; };
  tab.warnings = () => Object.entries(tab.store.status()).filter(([, on]) => on).map(([what]) => what);
  return tab;
}

// What BroadcastChannel does between tabs of the same site: what one posts, the others receive a moment later
function siblings(...tabs) {
  for (const from of tabs) {
    from.channel.deliver = data => {
      const copy = JSON.parse(JSON.stringify(data));
      for (const to of tabs) if (to !== from) setTimeout(() => to.channel.listeners.forEach(listener => listener({ data: copy })), 1);
    };
  }
}

describe('the store of the page', { concurrency: true }, () => {
  it('one tab: several changes in a row leave the last one, and each send says which version it was made on', async () => {
    const remote = server({ [KEY]: '[]' }), tab = open(remote, 'A', { [KEY]: '[]' });
    await sleep(20);
    tab.store.setItem(KEY, 'v1'); tab.store.setItem(KEY, 'v2'); tab.store.setItem(KEY, 'v3');
    assert.equal(tab.store.getItem(KEY), 'v3', 'what is read is the last thing written, at once');
    assert.equal(tab.store.unsaved(), true);
    await sleep(40);
    assert.equal(remote.data.get(KEY), 'v3');
    assert.deepEqual([remote.puts(KEY, 200), remote.puts(KEY, 409)], [2, 0], 'two sends, no conflict');
    tab.store.setItem('tracking-roles-objetivo-v1', '["x"]');      // a key that was not there
    await sleep(30);
    assert.equal(remote.data.get('tracking-roles-objetivo-v1'), '["x"]');
    assert.deepEqual([tab.warnings(), tab.store.unsaved(), tab.blocksClosing()], [[], false, false]);
    assert.deepEqual(tab.store.keys().sort(), [KEY, 'tracking-roles-objetivo-v1']);
  });

  it('server down: the user is told, and when it comes back the last change is saved', async () => {
    const remote = server({ [KEY]: '[]' }), tab = open(remote, 'A', { [KEY]: '[]' });
    await sleep(20);
    remote.up = false; tab.store.setItem(KEY, 'v4'); await sleep(1700);
    assert.deepEqual([tab.warnings(), tab.blocksClosing()], [['failing'], true]);
    tab.store.setItem(KEY, 'v5'); remote.up = true; await sleep(2400);
    assert.deepEqual([remote.data.get(KEY), tab.warnings(), tab.blocksClosing()], ['v5', [], false]);
  });

  it('two sibling tabs and the server down for a moment: the newest change wins', async () => {
    const saved = { [KEY]: '[]' }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    siblings(a, b);
    await sleep(20);
    remote.up = false;
    a.store.setItem(KEY, A1);                     // it fails; it will be repeated
    await sleep(1600);
    assert.equal(b.store.getItem(KEY), A1, 'B already shows the change of A');
    assert.deepEqual(b.changes.at(-1), [KEY, A1], 'and was told, to draw it');
    b.store.setItem(KEY, A2);                     // B changes it on top
    await sleep(200);
    remote.up = true;
    await sleep(4500);
    assert.equal(remote.data.get(KEY), A2);
    assert.deepEqual([a.store.getItem(KEY), b.store.getItem(KEY)], [A2, A2]);
    assert.deepEqual([a.warnings(), b.warnings(), a.blocksClosing(), b.blocksClosing()], [[], [], false, false]);
  });

  it('two windows that do not hear each other: the one that is behind does NOT overwrite the other, and says so', async () => {
    const saved = { [KEY]: A1 }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    await sleep(20);
    a.store.setItem(KEY, A3);                     // A adds Globex
    await sleep(40);
    assert.equal(remote.data.get(KEY), A3);
    b.store.setItem(KEY, A2);                     // B, which has not seen Globex, changes Acme
    await sleep(500);
    assert.equal(remote.data.get(KEY), A3, 'the server keeps what A saved (Globex is still there)');
    assert.deepEqual([b.warnings(), remote.puts(KEY, 409)], [['conflict'], 1], 'B says there is a conflict and stops saving that key');
    b.store.setItem(KEY, '[]');                   // another change in the window that is behind: not sent either
    await sleep(40);
    assert.deepEqual([remote.data.get(KEY), b.blocksClosing()], [A3, false]);
    b.store.setItem(PHRASES, '["Keep going"]');
    await sleep(30);
    assert.equal(remote.data.get(PHRASES), '["Keep going"]', 'the other keys of B are still saved');
  });

  it('on coming back to a window, what another one changed is brought (and then it can be changed on top)', async () => {
    const saved = { [KEY]: A1 }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    await sleep(20);
    a.store.setItem(KEY, A3);
    await sleep(40);
    b.focus();                                    // the user goes back to window B
    await sleep(60);
    assert.equal(b.store.getItem(KEY), A3);
    assert.ok(b.changes.some(([key, value]) => key === KEY && value === A3), 'and B is told, to draw it again');
    const next = JSON.stringify([{ id: '1', empresa: 'Acme', estado: 'aplicado' }, { id: '2', empresa: 'Globex', estado: 'entrevista' }]);
    b.store.setItem(KEY, next);
    await sleep(40);
    assert.deepEqual([remote.data.get(KEY), b.warnings(), remote.puts(KEY, 409)], [next, [], 0]);
  });

  it('a key removed in another window disappears here too', async () => {
    const saved = { [KEY]: A1, [PHRASES]: '["Keep going"]' }, remote = server(saved), tab = open(remote, 'A', saved);
    await sleep(20);
    remote.data.delete(PHRASES);
    tab.focus();
    await sleep(60);
    assert.equal(tab.store.getItem(PHRASES), null);
    assert.deepEqual(tab.changes, [[PHRASES, null]]);
  });

  it('a value the server does not take (400) is not repeated for ever', async () => {
    const remote = server({}), tab = open(remote, 'A', {});
    await sleep(20);
    remote.refuse = () => true;
    tab.store.setItem(CACHE, 'x'.repeat(100));     // a working copy: if it does not fit, nothing happens
    tab.store.setItem(KEY, 'y'.repeat(100));
    await sleep(2600);
    assert.deepEqual([remote.log.filter(line => line[3] === 400 && line[2] === CACHE).length, remote.log.filter(line => line[3] === 400 && line[2] === KEY).length], [1, 1]);
    assert.deepEqual([tab.warnings(), tab.blocksClosing()], [['rejected'], false], 'only what is the user\'s is reported');
    remote.refuse = null;
    tab.store.setItem(KEY, 'z');
    await sleep(40);
    assert.deepEqual([remote.data.get(KEY), tab.warnings()], ['z', []]);
  });

  it('two sibling tabs change the same thing almost at once: they end up the same, and that is what is saved', async () => {
    const saved = { [KEY]: '[]' }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    siblings(a, b);
    await sleep(20);
    a.store.setItem(KEY, A1); b.store.setItem(KEY, A2);      // neither has heard the other yet
    await sleep(700);
    assert.equal(a.store.getItem(KEY), b.store.getItem(KEY));
    assert.equal(remote.data.get(KEY), a.store.getItem(KEY));
    assert.deepEqual([a.warnings(), b.warnings()], [[], []]);
  });

  it('a sibling saves while the other has an old version: it sorts itself out, with no warning', async () => {
    const saved = { [KEY]: '[]' }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    siblings(a, b);
    await sleep(20);
    for (let i = 0; i < 6; i++) { (i % 2 ? a : b).store.setItem(KEY, 'change ' + i); await sleep(8); }
    await sleep(120);
    assert.deepEqual([a.store.getItem(KEY), b.store.getItem(KEY), remote.data.get(KEY)], ['change 5', 'change 5', 'change 5']);
    assert.deepEqual([a.warnings(), b.warnings()], [[], []]);
  });

  it('several changes at once in one tab all reach the other: the last one is what both have', async () => {
    const saved = { [KEY]: '[]' }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    siblings(a, b);
    await sleep(20);
    for (const value of ['one', 'two', 'three', 'four']) a.store.setItem(KEY, value);      // within a millisecond
    await sleep(60);
    assert.deepEqual([a.store.getItem(KEY), b.store.getItem(KEY), remote.data.get(KEY)], ['four', 'four', 'four']);
  });

  it('a tab opened while a change of another one was waiting for the server gets it, and does not write over it', async () => {
    const saved = { [KEY]: A1 }, remote = server(saved), a = open(remote, 'A', saved);
    await sleep(20);
    remote.up = false;
    a.store.setItem(KEY, A3);                     // A adds Globex, with the server stopped
    await sleep(100);
    const b = open(remote, 'B', saved);           // B opens with what the server had, and never hears of the change
    siblings(a, b);
    remote.up = true;
    await sleep(1200);
    assert.equal(remote.data.get(KEY), A3, 'the change of A is saved');
    assert.deepEqual([b.store.getItem(KEY), b.changes], [A3, [[KEY, A3]]], 'and B has it, and has drawn it');
    b.store.setItem(KEY, A2);
    await sleep(60);
    assert.deepEqual([remote.data.get(KEY), a.store.getItem(KEY), remote.puts(KEY, 409)], [A2, A2, 0]);
  });

  it('removing, and reading what is not there', async () => {
    const saved = { 'tracking-borrable-v1': 'x', [KEY]: '[]' }, remote = server(saved), tab = open(remote, 'A', saved);
    await sleep(40);
    tab.store.removeItem('tracking-borrable-v1');
    tab.store.removeItem('tracking-nunca-estuvo');
    await sleep(40);
    assert.equal(remote.data.has('tracking-borrable-v1'), false);
    assert.equal(remote.log.filter(line => line[1] === 'DELETE').length, 1, 'what was never there is not removed');
    assert.equal(tab.store.getItem('tracking-no-existe'), null);
  });

  it('the tab that made the change is closed before saving it: its sibling saves it', async () => {
    const saved = { [KEY]: '[]' }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    siblings(a, b);
    await sleep(20);
    remote.up = false;
    a.store.setItem(KEY, A1);                     // A changes it and cannot save it
    await sleep(300);
    assert.deepEqual([b.store.getItem(KEY), b.blocksClosing()], [A1, true], 'B shows it and knows it is not safe yet');
    remote.closed.add('A');                       // the user closes A
    remote.up = true;                             // and the server comes back
    await sleep(2600);
    assert.equal(remote.data.get(KEY), A1, 'B has saved it for her');
    assert.deepEqual([b.blocksClosing(), b.warnings()], [false, []]);
  });

  it('in the usual case the sibling does not send it again', async () => {
    const saved = { [KEY]: '[]' }, remote = server(saved), a = open(remote, 'A', saved), b = open(remote, 'B', saved);
    siblings(a, b);
    await sleep(20);
    a.store.setItem(KEY, A1);
    await sleep(2600);
    assert.deepEqual(remote.log.filter(line => line[1] === 'PUT' && line[2] === KEY).map(line => line[0]), ['A'], 'one send, by the one that changed it');
    assert.deepEqual([b.store.getItem(KEY), b.blocksClosing()], [A1, false]);
    b.store.setItem(KEY, A2);                     // and B can change it afterwards with no conflict
    await sleep(60);
    assert.deepEqual([remote.data.get(KEY), remote.puts(KEY, 409)], [A2, 0]);
  });

});

describe('without its data the page does not start', () => {
  for (const [what, boot] of [['nothing', undefined], ['no store', {}], ['an empty store', { store: null }]]) {
    it(`${what}: it stops, and says why, in the language of the browser`, async () => {
      const body = { textContent: 'the page' }, documentElement = { lang: 'xx' };
      globalThis.window = { __LISTLARK_BOOT__: boot };
      globalThis.document = { body, documentElement };
      try {
        await assert.rejects(import(`../../web/js/boot.js?case=${encodeURIComponent(what)}`), /without its data/);
        const { default: said } = await import(`../../web/js/i18n/${documentElement.lang}.js`);
        assert.equal(body.textContent, said['boot.no_data']);
        assert.match(body.textContent, /Listlark/);
      } finally { delete globalThis.window; delete globalThis.document; setLanguage('es', 'es'); }
    });
  }

  it('with its data, it starts', async () => {
    globalThis.window = { __LISTLARK_BOOT__: { store: {} } };
    globalThis.document = { body: { textContent: 'the page' } };
    try {
      const { BOOT } = await import('../../web/js/boot.js?case=fine');
      assert.deepEqual(BOOT, { store: {} });
      assert.equal(globalThis.document.body.textContent, 'the page');
    } finally { delete globalThis.window; delete globalThis.document; }
  });
});
