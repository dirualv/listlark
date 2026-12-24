// What the page saves (applications, roles, phrases, discarded offers…).
//
// The server keeps it, and sends all of it when the page loads (BOOT.store). The store is used like the browser's
// own storage: it is read from a copy in memory, and every change is sent to the server. Changes go out one at a
// time per key: if a key changes several times while it is being sent, only its last value is sent afterwards; and
// if a send fails or gets no answer, it is repeated until it goes through. While something cannot be saved, the
// page says so (`onStatus`).
//
// What another window has saved is never overwritten unknowingly. Every value on the server has a version, and
// every send says which version the change was made on: if the server has another, it saves nothing and answers
// with what it has. If that is something this window already knew (it wrote it itself, or a sibling tab of the
// same browser did: they tell each other), it is sent again on top; if not, another browser has changed it or a
// copy has been restored: this window stops saving that key and asks to be reloaded. When the user comes back to
// the window, it looks for anything newer on the server.
//
// Between sibling tabs the last change wins (each one carries its moment). The tab that makes a change saves it and
// tells the others when it has; if that word does not come soon (the tab was closed, or the server does not
// answer), the others save it too: saving the same thing twice does no harm, and so no change depends on one tab.
//
//     const store = createStore(BOOT, { onStatus });
//     store.getItem(key)            the text saved under a key, or null
//     store.setItem(key, text)      save it
//     store.removeItem(key)         forget it
//     store.keys()                  every key that holds something
//     store.subscribe(fn)           fn(key, text or null) when a key changes from outside this window
//     store.status()                { conflict, failing, rejected }: what the user has to be told
//     store.unsaved()               is anything still on its way to the server?

const UNCONDITIONAL = /^tracking-cache-/;             // copies of what can be asked for again: saved without looking at versions
const FAILURES_BEFORE_WARNING = 3, LONGEST_WAIT = 15000, SEND_TIMEOUT = 30000, KNOWN_VALUES = 8;
const WAIT_FOR_SIBLINGS = 300;      // how long the word of a change made in another tab may take to arrive
const WAIT_FOR_SAVE = 2000;         // how long to wait for the tab that made a change to say it has saved it
const HEADERS = { 'X-Listlark-Request': '1' };
const ADDRESS = '/api/v1/store';                       // where the server keeps the store
const CHANNEL = 'listlark-store';                      // how the tabs of the page tell each other what they change

class Conflict extends Error {}
class Final extends Error {}

/** The store of the page. `boot`: what the server wrote into the page ({ store, store_versions }). `env` replaces
 *  what the browser gives (the tests do that): { fetch, window, document, BroadcastChannel, onStatus }. */
export function createStore(boot, env = {}) {
  const fetch = env.fetch || globalThis.fetch.bind(globalThis);
  const win = env.window || globalThis.window;
  const doc = env.document || globalThis.document;
  const Channel = 'BroadcastChannel' in env ? env.BroadcastChannel : globalThis.BroadcastChannel;
  const onStatus = env.onStatus || (() => {});

  const copy = new Map(Object.entries(boot.store));
  const version = new Map(Object.entries(boot.store_versions || {}));      // the version the server has, as far as this window knows ('' = not there)
  const me = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  const stamp = new Map();          // key → [moment, window] of the change that left what is in `copy`
  const known = new Map();          // key → the last values this window and its siblings have had (null = removed)
  const pending = new Map();        // key → { value, stamp }: its last value, not sent yet (value null: it has to be removed)
  const backups = new Map();        // key → { value, stamp, timer }: changes of a sibling that has not yet said it saved them
  const sending = new Set();        // keys with a send under way
  const failing = new Set();        // keys that have gone several attempts without being saved
  const conflicted = new Set();     // keys another window changed without this one knowing: they are not saved here any more
  const rejected = new Set();       // keys whose last value the server does not take (it is too big)
  const listeners = new Set();

  const current = key => copy.has(key) ? copy.get(key) : null;
  const later = (a, b) => !b || a[0] > b[0] || (a[0] === b[0] && a[1] > b[1]);
  function remember(key, value) {
    const seen = known.get(key) || known.set(key, []).get(key);
    if (!seen.includes(value)) { seen.push(value); if (seen.length > KNOWN_VALUES) seen.shift(); }
  }
  for (const [key, value] of copy) if (!UNCONDITIONAL.test(key)) remember(key, value);
  function put(key, value) {
    if (value === null) copy.delete(key); else copy.set(key, value);
    if (!UNCONDITIONAL.test(key)) remember(key, value);
  }

  function status() {
    return {
      conflict: conflicted.size > 0,
      failing: failing.size > 0 && !conflicted.size,
      rejected: rejected.size > 0 && !conflicted.size && !failing.size,
    };
  }
  function report() { onStatus(status()); }
  function tell(key, value) {
    for (const listener of [...listeners]) {
      try { listener(key, value); } catch (error) { console.error(error); }
    }
  }

  const address = key => ADDRESS + '/' + encodeURIComponent(key);
  const timeLimit = () => globalThis.AbortSignal?.timeout?.(SEND_TIMEOUT);      // a send that gets no answer counts as failed, and is repeated
  // What is now saved on the server, and the word to the siblings that the change of that moment is safe
  function note(key, saved, moment) { version.set(key, saved); channel?.postMessage({ key, version: saved, saved: moment || null }); }

  // 'saved', or 'again' if it has to be repeated on top of the version the server has just told
  async function send(key, value, moment) {
    const remove = value === null, conditional = !remove && !UNCONDITIONAL.test(key);
    const answer = await fetch(address(key), {
      method: remove ? 'DELETE' : 'PUT', cache: 'no-store', signal: timeLimit(),
      headers: { ...HEADERS, ...(remove ? {} : { 'Content-Type': 'application/json' }) },
      ...(remove ? {} : { body: JSON.stringify(conditional ? { value, base: version.get(key) ?? '' } : { value }) }),
    });
    if (answer.status === 409) {       // the server has something else than this window thought
      const data = await answer.json().catch(() => ({}));
      if (typeof data.version !== 'string') throw new Error('incomplete answer');
      const theirs = data.value ?? null;
      const isKnown = () => (known.get(key) || []).includes(theirs);
      if (!isKnown()) await new Promise(done => setTimeout(done, WAIT_FOR_SIBLINGS));      // is it a sibling's that has not told yet?
      if (!isKnown()) throw new Conflict();
      version.set(key, data.version);      // it is this window's or a sibling's: it is written on top
      return 'again';
    }
    if (answer.status === 400 || answer.status === 413) throw new Final(`error ${answer.status}`);      // repeating it is no use
    if (!answer.ok && !(remove && answer.status === 404)) throw new Error(`error ${answer.status}`);     // removing what is not there is not a failure
    const data = remove ? { version: '' } : await answer.json().catch(() => ({}));
    if (typeof data.version === 'string') note(key, data.version, moment);
    return 'saved';
  }
  // Sends what is pending of a key until nothing is left. There is only one send under way per key
  async function drain(key) {
    if (sending.has(key)) return;      // the send under way takes what is left pending afterwards
    sending.add(key);
    try {
      for (let failures = 0; pending.has(key);) {
        const { value, stamp: moment } = pending.get(key);
        pending.delete(key);
        // it is repeated, unless something newer is already waiting (from here or from a sibling)
        const repeat = () => { if (!pending.has(key) && current(key) === value) pending.set(key, { value, stamp: moment }); };
        try {
          if (await send(key, value, moment) === 'again') { repeat(); continue; }
          failures = 0;
          failing.delete(key); rejected.delete(key);
        } catch (error) {
          if (error instanceof Conflict) { conflicted.add(key); pending.delete(key); failing.delete(key); break; }
          if (error instanceof Final) { failing.delete(key); if (!UNCONDITIONAL.test(key)) rejected.add(key); report(); continue; }
          repeat();
          if (++failures >= FAILURES_BEFORE_WARNING) failing.add(key);
          report();
          await new Promise(done => setTimeout(done, Math.min(LONGEST_WAIT, 500 * 2 ** (failures - 1))));
          continue;
        }
        report();
      }
    } finally {
      sending.delete(key);
      if (!pending.has(key)) failing.delete(key);
      report();
    }
  }
  function enqueue(key, value, moment) {
    pending.set(key, { value, stamp: moment });
    drain(key);
  }

  // The other tabs of the page (same browser) hear of every change
  const channel = Channel ? new Channel(CHANNEL) : null;
  function release(key) { clearTimeout(backups.get(key)?.timer); backups.delete(key); }
  if (channel) channel.addEventListener('message', ({ data }) => {
    if (!data || typeof data.key !== 'string') return;
    const { key } = data;
    if (!('value' in data)) {        // a sibling has saved: that is now the version of the server
      // … of a change this tab never heard of (it was opened while the change was waiting): it is brought from there
      if (Array.isArray(data.saved) && later(data.saved, stamp.get(key))) return void catchUp();
      if (typeof data.version === 'string') version.set(key, data.version);
      const backup = backups.get(key);
      if (backup && Array.isArray(data.saved) && !later(backup.stamp, data.saved)) release(key);      // what this tab was waiting for is safe
      return;
    }
    if (!Array.isArray(data.stamp)) return;
    const value = typeof data.value === 'string' ? data.value : null;
    if (!UNCONDITIONAL.test(key)) remember(key, value);
    if (!later(data.stamp, stamp.get(key))) return;      // what is here is later: it stays, and is sent
    stamp.set(key, data.stamp);
    put(key, value);
    failing.delete(key); rejected.delete(key);
    release(key);
    if (!conflicted.has(key)) {
      if (pending.has(key) || sending.has(key)) pending.set(key, { value, stamp: data.stamp });      // this tab was already sending: let it send the latest
      else {
        // the sibling saves it; if it does not say soon that it has, this one saves it
        const timer = setTimeout(() => {
          if (backups.get(key)?.timer !== timer) return;
          backups.delete(key);
          if (!conflicted.has(key) && current(key) === value) enqueue(key, value, data.stamp);
        }, WAIT_FOR_SAVE);
        backups.set(key, { value, stamp: data.stamp, timer });
      }
    }
    report();
    tell(key, value);
  });
  // No two changes of a window have the same moment, however fast they come: the siblings would hear only the first
  let last = 0;
  const now = () => [last = Math.max(Date.now(), last + 1), me];
  function change(key, value) {
    put(key, value);
    if (conflicted.has(key)) return;        // it is not saved here any more (the page has to be reloaded), nor told to the siblings
    const moment = now();
    stamp.set(key, moment);
    release(key);
    channel?.postMessage({ key, value, stamp: moment });
    enqueue(key, value, moment);
  }

  // On coming back to the window: what another window (another browser, a restored copy) has changed is brought from the server
  let looking = false, lookAgain = false;
  async function catchUp() {
    if (doc?.hidden) return;
    if (looking) { lookAgain = true; return; }
    looking = true;
    try {
      const answer = await fetch(ADDRESS, { cache: 'no-store', headers: HEADERS, signal: timeLimit() });
      if (!answer.ok) return;
      const theirs = (await answer.json()).versions || {};
      const free = key => !UNCONDITIONAL.test(key) && !pending.has(key) && !sending.has(key)
        && !backups.has(key) && !conflicted.has(key);
      for (const key of new Set([...Object.keys(theirs), ...version.keys()])) {
        const their = theirs[key] ?? '';
        if (!free(key) || (version.get(key) ?? '') === their) continue;
        let value = null;
        if (their) {
          const got = await fetch(address(key), { cache: 'no-store', headers: HEADERS, signal: timeLimit() });
          if (!got.ok) continue;
          const data = await got.json();
          if (typeof data.version !== 'string' || !free(key)) continue;      // it has changed here in the meantime
          version.set(key, data.version);
          value = data.value ?? null;
        } else version.set(key, '');
        if (current(key) === value) continue;
        stamp.set(key, now());
        put(key, value);
        tell(key, value);
      }
    } catch { /* no server right now: it will be looked at later */ } finally {
      looking = false;
      if (lookAgain) { lookAgain = false; catchUp(); }
    }
  }
  doc?.addEventListener('visibilitychange', catchUp);
  win?.addEventListener('focus', catchUp);
  win?.addEventListener('pageshow', event => { if (event.persisted) catchUp(); });
  // If the page is closed or reloaded with something unsaved, the browser asks first
  const unsaved = () => pending.size > 0 || sending.size > 0 || backups.size > 0;
  win?.addEventListener('beforeunload', event => { if (unsaved()) event.preventDefault(); });

  return {
    getItem(key) { return current(String(key)); },
    setItem(key, value) { change(String(key), String(value)); },
    removeItem(key) { if (copy.has(String(key))) change(String(key), null); },
    keys() { return [...copy.keys()]; },
    subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); },
    status,
    unsaved,
    catchUp,
  };
}
