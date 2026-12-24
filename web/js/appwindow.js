// Listlark as an app: installed from the browser, it opens in a window of its own, with its icon and without tabs or an
// address bar. What makes it possible is app.webmanifest; here, only what the page can know of it: whether it is in
// such a window now, and whether the browser offers to install it (Chrome and Edge do, and let the page ask; the
// others have it in their own menus, and say nothing).

const query = globalThis.matchMedia?.('(display-mode: standalone)') ?? null;
const listeners = new Set();
let offer = null;           // the browser's offer to install, kept until it is used
let installed = false;      // it has just been installed, from this very page

const changed = () => { for (const listener of listeners) listener(); };

/** { own: in a window of its own, installed: just installed from here, offered: the browser lets the page ask }. */
export function appWindow() {
  return { own: !!query?.matches, installed, offered: !!offer };
}

/** Call `listener` whenever any of that changes. */
export function subscribe(listener) {
  listeners.add(listener);
}

/** Ask the browser to install it: it shows its own question. An offer is good for one time only; if the user says no,
 *  the browser makes another when it sees fit. */
export async function install() {
  const asking = offer;
  if (!asking) return;
  offer = null;
  await asking.prompt();
  changed();
}

globalThis.addEventListener?.('beforeinstallprompt', event => {
  event.preventDefault();       // the guide asks, not a banner over the page
  offer = event;
  changed();
});
globalThis.addEventListener?.('appinstalled', () => { installed = true; offer = null; changed(); });
query?.addEventListener('change', changed);       // Chrome moves the page to its new window without loading it again
