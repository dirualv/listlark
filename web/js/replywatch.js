// The replies of employers the server finds in the mail after every sync (see replies.js and listlark/replies). The
// page asks for them when it opens, when it comes back into sight, and when a sync ends; while the server is still
// reading, it asks again every few seconds. What it has not taken yet goes into the applications at once
// (state.applyReplies), the server is told so (it does not hand it over again), and the user is told what changed,
// with "Undo".
//
//     lookForReplies({ now })     ask (at most once a minute, unless `now`), and take what has come
//     onReplies(listener)         listener(overview) whenever the server has said how they are (the settings widget)

import { getReplies, markRepliesHandled } from './api.js';
import { inEveryLanguage, t } from './i18n.js';
import { NEXT_KIND_NAMES, stepLabel } from './parts.js';
import { lastWords, readFound } from './replies.js';
import { applyReplies } from './state.js';
import { today } from './dates.js';
import { undoable } from './ui.js';

const EVERY = 4000;                 // while the server reads
const LONGEST = 15 * 60 * 1000;     // a reading is not waited on for longer
const QUIET = 60 * 1000;            // between two looks that nobody asked for

let looking = false, looked = 0;
const listeners = new Set();
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

/** listener(overview) every time the server says how the replies are. Returns how to stop listening. */
export function onReplies(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function tell(overview) {
  for (const listener of listeners) {
    try { listener(overview); } catch { /* one listener does not stop the others */ }
  }
}

/** Ask how the replies are and take the ones that have come. `now`: even if it was asked less than a minute ago
 *  (a sync has just ended, the user pressed "Read now"). */
export async function lookForReplies({ now = false } = {}) {
  if (looking || (!now && Date.now() - looked < QUIET)) return;
  looking = true;
  looked = Date.now();
  try {
    let overview = await getReplies();
    tell(overview);
    const started = Date.now();
    while (overview?.status?.state === 'reading' && Date.now() - started < LONGEST) {
      await pause(EVERY);
      overview = await getReplies();
      tell(overview);
    }
    take(overview);
  } catch { /* no server: looked at again later */ }
  finally { looking = false; }
}

// What one reply has done, in a few words: "Acme: Interview · Tue 5, 10:00". `step` is the next step it left, if it
// changed it (`next`)
function said({ found, application, next, step }) {
  const company = application.company || found.company, kind = t(NEXT_KIND_NAMES[found.step]);
  const set = next ? step : null;
  if (found.kind === 'rejection') return t('replies.said.rejection', { company });
  if (found.kind === 'cancellation') return t(set ? 'replies.said.cancelled_pick' : 'replies.said.cancelled', { company, kind });
  if (set && set.kind !== 'other') return t('replies.said.interview_at', { company, step: stepLabel(set, today()) });
  return t(set ? 'replies.said.interview_pick' : 'replies.said.interview', { company, kind });
}

function take(overview) {
  if (!overview?.enabled) return;             // switched off: nothing in the applications changes by itself
  const found = readFound(overview.found);
  if (!found.length) return;
  const note = 'replies.answer_note';
  const { changes, undo } = applyReplies(found, { answerNote: t(note), answerNotes: inEveryLanguage(note) });
  // every one of them has been looked at, whether it changed anything or not
  markRepliesHandled(found.map(reply => reply.id)).catch(() => { /* handed over again next time: nothing changes twice */ });
  if (!changes.length) return;
  // several mails about the same application (an invitation, and then its cancellation): how it stands now is told
  const news = lastWords(changes);
  const text = news.length === 1 ? t('replies.toast.one', { what: said(news[0]) })
    : t('replies.toast.several', { count: news.length, what: news.map(said).join('; ') });
  undoable(text, undo, { label: t('replies.toast.see'), run: () => { location.hash = '#applications'; } });
}
