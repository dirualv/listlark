// While a button of the mouse is down nothing on the page changes: the control under it would be another one by the time
// it comes up, or be somewhere else, and the browser would send it no click. What was going to be drawn or said waits
// until then, and so do the answers of the server, which bring the changes (see request() in api.js).
//
//     listenToButton()          once, when the page starts
//     mustWait(act, key)        whether something that changes the page has to wait
//     released()                a promise: now or, with a button down, after its release

let pressed = false;
const waiting = new Map();          // what waits, in the order it was last asked for: its key → what does it

/** Whether something that changes the page has to wait: `act()` is then called right after the release. Asked for again
 *  meanwhile (with the same `key`), only the last one is. */
export function mustWait(act, key = act) {
  waiting.delete(key);
  if (pressed) waiting.set(key, act);
  return pressed;
}

/** Resolves once no button is down. */
export const released = () => new Promise(resolve => { if (!mustWait(resolve)) resolve(); });

function release() {
  pressed = false;
  if (waiting.size) setTimeout(actWaiting);         // after the click
}

function actWaiting() {
  for (const [key, act] of [...waiting]) {
    waiting.delete(key);
    act();
  }
}

/** Start listening. The system may keep the release for itself (its menu on a right click, the bar of a scroll): a pointer
 *  that moves with no button down tells it too. */
export function listenToButton() {
  window.addEventListener('pointerdown', event => { pressed = event.button === 0; }, true);
  for (const type of ['pointerup', 'pointercancel', 'contextmenu']) window.addEventListener(type, release, true);
  window.addEventListener('pointermove', event => { if (pressed && !event.buttons) release(); }, true);
  window.addEventListener('blur', release);         // of the window: heard on its way down, it would be that of any field
}
