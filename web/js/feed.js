// The offers that come from the server: those of the last sync, the sync under way, and what the AI meters say.
//
// The server does the work (it looks for offers in every source and reads them; the meters assess each one): this
// module starts it when asked, follows it while it lasts and keeps what comes back, in `feed`. The screens read it
// and listen with subscribe(listener): listener('progress') when only the progress of a sync or of the meters has
// moved, listener('change') for everything else (other offers, new results, a sync that starts or ends, a notice).
//
//     feed.offers     the last sync (see postings.readOffers), or null while the page does not know it
//     feed.sync       { running, progress, startedAt }: `progress` as the server says it (sync_status() in
//                     listlark/server/payloads_v1.py), `startedAt` in milliseconds
//     feed.scoring    { running, phase, done, total, batch, stopping }: `batch` as the server follows it (what it
//                     assesses, with which engine, what it has spent), or null until it is known
//     feed.meters     the meters and the personal criteria, with what each meter lacks to work (GET /api/v1/meters), or
//                     null while they are not known
//     feed.policy     { automatic, needsConfirmation, again }: whether the meters run by themselves, or every batch is
//                     estimated and confirmed first (an engine paid per use), and how much there is to assess again:
//                     { offers, companies, salaries } for each scope of assessAgain(), or null while nothing can be
//     feed.estimate   { estimate, changed } while a batch waits for the user to confirm what it would cost, or null
//     feed.notice     what the user should be told about the last thing that happened, or null. It is data, not
//                     words (the Offers screen words it), and it is one of:
//                         { kind: 'synced', summary, warnings }    see postings.syncSummary and syncWarnings
//                         { kind: 'sync_failed', error, needsToken }
//                         { kind: 'failed', during, error }         a request the server refused
//                         { kind: 'no_roles' }
//                         { kind: 'no_server' | 'old_server' | 'interrupted', during }    ('old_server': Listlark has
//                                                                   been updated, and the one running is still older)
//                         { kind: 'scoring_failed', reason, error }
//                         { kind: 'assessed', batch, failures }     a batch the user asked for (or that was stopped,
//                                                                   or reached what it may spend) has ended
//                         { kind: 'nothing_to_assess' }
//                         { kind: 'auto_synced', run, shown }       an automatic sync has ended since the user
//                                                                   last heard of one (see autosync.js): `shown`,
//                                                                   how many offers its filter chip shows
//                     `during`: 'sync' or 'scoring'.
//
// When the page opens it asks whether a sync is running (and follows it) or brings the offers again (an excluded
// company, a logo found… change them without a sync); and if the meters are switched on and something is still to be
// assessed, it asks for it, and again when the settings change what they work with. After every sync the meters are
// followed too: the server starts them by itself. With an engine paid per use nothing starts by itself: the page asks
// what it would cost and waits for the user to confirm it. Whatever asks the AI sends the language of the page.
//
// The automatic sync runs on the server, at the times its settings say (see autosync.js). The page looks at how it
// went when it opens, when it is looked at again, and a minute after each time it was due (and every two minutes
// after that, while its result has not come); it never asks over and over in between, so the server can stop when
// nobody uses it. A run the user has not heard of is told in the notice, and the offers it brought are kept for the
// filter chip of the Offers screen.

import { BOOT } from './boot.js';
import {
  ApiError, assessAgain as askAgain, estimateAssessment, getEngine, getMeters, getOffers, getScoring, getSyncStatus, saveEngine, startAssessment,
  startScoring, startSync as askToSync, stopAssessment as askToStop,
} from './api.js';
import { rememberEngine } from './ai.js';
import { language } from './i18n.js';
import { makeContext, mergeResults, missingScores, readOffers, syncSummary, syncWarnings } from './postings.js';
import { data, rememberAutoSync } from './state.js';
import { refreshSchedule, salaryRules, server, settingsMaxAge, subscribe as onServerSettings } from './serversettings.js';
import { SAME_RUN_MS, runOfferIds, unseenRun } from './autosync.js';
import { lookForReplies } from './replywatch.js';

const SYNC_EVERY = 700, SCORING_EVERY = 2000;       // how often each is asked about while it lasts, in milliseconds
const QUIET_FOR = 12000;                            // how long a sync that went well is told about

const idleSync = () => ({ running: false, progress: null, startedAt: 0 });
const idleScoring = () => ({ running: false, phase: null, done: 0, total: 0, batch: null, stopping: false });
const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);

export const feed = {
  offers: readOffers(BOOT.offers),
  sync: idleSync(),
  scoring: idleScoring(),
  meters: null,
  policy: { automatic: BOOT.features?.scoring === true, needsConfirmation: false, again: null },
  estimate: null,
  notice: null,
};

const listeners = new Set();
const pause = ms => new Promise(done => setTimeout(done, ms));

/** listener(kind) whenever something of `feed` changes: 'progress' or 'change' (see the top of this file). */
export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function tell(kind = 'change') {
  for (const listener of [...listeners]) {
    try { listener(kind); } catch (error) { console.error(error); }
  }
}

/** How old an offer may be, in hours: what the last sync applied or, before the first one, the server's setting;
 *  null if neither says. When the settings have been lowered since the sync, the lower one: the list follows the
 *  settings at once (a higher one only brings older offers with the next sync). */
export function maxAgeHours() {
  const valid = hours => Number.isFinite(hours) && hours > 0 ? hours : null;
  const synced = valid(feed.offers?.max_age_hours), setting = valid(settingsMaxAge() ?? BOOT.settings?.max_age_hours);
  return synced && setting ? Math.min(synced, setting) : synced ?? setting;
}

/** What decides where each offer goes, now (see postings.makeContext). */
export function context(now = Date.now()) {
  return makeContext({
    discarded: data.discarded, visited: data.visited, excluded: data.excluded, applications: data.applications,
    onlyRoleMatches: data.onlyRoleMatches, onlyEnglish: data.onlyEnglish, maxAgeHours: maxAgeHours(), ...salaryRules(),
    autoIds: data.autoSync.ids, now,
  });
}

// ---------- notices ----------

let quietTimer = null;

function setNotice(notice, { quiet = false } = {}) {
  clearTimeout(quietTimer);
  feed.notice = notice;
  if (notice && quiet) quietTimer = setTimeout(() => { if (feed.notice === notice) { feed.notice = null; tell(); } }, QUIET_FOR);
}

/** The user has read the notice. */
export function dismissNotice() {
  if (!feed.notice) return;
  setNotice(null);
  tell();
}

// What to tell when asking the server did not work
function failure(error, during) {
  if (!(error instanceof ApiError)) {
    console.error(error);
    return { kind: 'failed', during, error: { code: 'unexpected', params: { detail: String(error?.message || error) } } };
  }
  if (error.kind === 'network') return { kind: 'no_server', during };
  if (error.status === 404) return { kind: 'old_server', during };
  if (error.code === 'no_roles') return { kind: 'no_roles' };
  return { kind: 'failed', during, error: error.code ? { code: error.code, params: error.params } : error.message || null, status: error.status };
}

// ---------- the offers ----------

// Keep the offers of an answer of the server. Returns whether they are other than the ones there were
function keep(payload) {
  const offers = readOffers(payload);
  if (!offers || JSON.stringify(offers) === JSON.stringify(feed.offers)) return false;
  feed.offers = offers;
  return true;
}

// ---------- the sync ----------

/** Look for offers of these roles. While a sync is running, nothing else is started. */
export function startSync(roles) {
  if (feed.sync.running) return Promise.resolve();
  return follow(() => askToSync(roles, language()));
}

// Follow a sync until it ends: `begin()` starts it (or says how the one already running is going)
async function follow(begin) {
  feed.sync = { running: true, progress: null, startedAt: Date.now() };
  setNotice(null);
  tell();
  try {
    let status = await begin();
    const started = Date.parse(status?.started_at);
    if (!Number.isNaN(started)) feed.sync.startedAt = started;
    while (status?.state === 'syncing') {
      feed.sync.progress = status.progress || null;
      tell('progress');
      await pause(SYNC_EVERY);
      status = await getSyncStatus();
    }
    if (status?.state === 'error') {
      setNotice({ kind: 'sync_failed', error: status.error, needsToken: status.needs_apify_token === true });
      return;
    }
    if (status?.state !== 'done') {      // the server stopped in the middle (it was closed and opened again)
      setNotice({ kind: 'interrupted', during: 'sync' });
      return;
    }
    await loadMeters();          // what they lack may have changed outside the page: a program that has been installed
    keep(await getOffers());
    const offers = feed.offers || readOffers({ offers: [] });
    const warnings = syncWarnings(offers, status.needs_apify_token === true);
    setNotice({ kind: 'synced', summary: syncSummary(offers, context()), warnings }, { quiet: !warnings.length });
    score();
  } catch (error) {
    setNotice(failure(error, 'sync'));
  } finally {
    feed.sync = idleSync();
    tell();
    // the server reads the replies of employers once a sync has ended (also one that found nothing)
    lookForReplies({ now: true });
  }
}

// ---------- the AI meters ----------

// What the server says of how the meters may run (every answer about them says it)
function keepPolicy(status) {
  if (!isObject(status)) return;
  feed.policy = { automatic: status.automatic === true, needsConfirmation: status.needs_confirmation === true,
    again: isObject(status.again) ? status.again : null };
}

// What the meters still have to assess: the ones that are switched on and lack nothing to work
function wanted() {
  const { meters, missing, criteria } = feed.meters || {};
  const works = name => meters?.[name]?.enabled === true && !missing?.[name];
  return { reputation: works('reputation'), salary: works('salary'),
    criteria: (Array.isArray(criteria) ? criteria : []).filter(criterion => criterion?.enabled === true).map(criterion => criterion.id) };
}

const pending = () => !!feed.offers && missingScores(feed.offers.offers, context(), wanted());

let lookAgain = false;          // score() was asked for while a batch was running: it is done when the batch ends
let scopeAsked = null;          // what the last batch was to assess again, if the user asked for that (see tryAgain)

/** Ask how the meters are going and how they may run, and keep what they have said so far. */
export async function readScoring() {
  const status = await getScoring(), before = JSON.stringify(feed.policy);
  keepPolicy(status);
  const news = feed.offers && mergeResults(feed.offers.offers, status?.results);
  if (news || JSON.stringify(feed.policy) !== before) tell();
  return status || {};
}

/** Whether nothing of a batch could be assessed. */
export const allFailed = (batch, failures) => failures > 0 && failures >= (batch.offers || 0) + (batch.companies || 0) + (batch.salaries || 0);

// Follow a batch while it runs, and tell how it ended. `asked`: the user started it (its end is always told)
async function watch(status, asked = false) {
  let watched = false;
  while (status.state === 'scoring') {
    watched = true;
    Object.assign(feed.scoring, { phase: status.phase || null, done: status.done || 0, total: status.total || 0, batch: isObject(status.batch) ? status.batch : null });
    tell('progress');
    await pause(SCORING_EVERY);
    status = await readScoring();
  }
  // An error is told if it ended a run followed here, or if what it stopped is still waiting
  if (status.state === 'error' && (watched || asked || (status.automatic === true && pending()))) {
    setNotice({ kind: 'scoring_failed', reason: status.reason || 'other', error: status.error });
    return;
  }
  // One that a change in the settings stopped is followed by another one with what it left, which tells its own end
  const batch = isObject(status.batch) ? status.batch : null, stopped = !!batch?.stopped && !lookAgain;
  const failures = Number.isInteger(status.failures) ? status.failures : 0;
  if (watched && status.state === 'done' && batch && (asked || batch.billing === 'pay_per_use' || stopped || batch.notice || allFailed(batch, failures))) {
    setNotice({ kind: 'assessed', batch, failures }, { quiet: !batch.notice && !batch.stopped && !failures && !Object.values(batch.left_out || {}).some(Boolean) });
  }
}

// The batch that was followed has ended
function ended() {
  feed.scoring = idleScoring();
  tell();
  if (lookAgain) { lookAgain = false; score(); }
}

/** Bring what the meters have said and, if something is still to be assessed and they are switched on, ask for it
 *  and follow them until they finish; with an engine paid per use, ask what it would cost instead (feed.estimate).
 *  While a batch is running, that waits until it ends. Without a server the offers are shown as they are. */
export async function score() {
  if (feed.scoring.running) { lookAgain = true; return; }
  scopeAsked = null;
  feed.scoring = { ...idleScoring(), running: true };
  tell();
  try {
    let status = await readScoring();
    if (status.state !== 'scoring' && pending()) {
      if (status.automatic === true) status = await startScoring(language());
      else if (status.needs_confirmation === true && feed.meters?.enabled === true && !feed.estimate) await askEstimate();
    }
    await watch(status);
  } catch { /* no server: what the meters have said already is what is shown */ }
  finally { ended(); }
}

// Ask what a batch of what is pending would assess and cost, and keep it for the user to confirm. An engine that cannot
// be used (without its key, its package…) is told like one that stops a batch, as no batch will start to tell it; the
// details (the command to run…) are in its settings, one click away
async function askEstimate() {
  if (feed.notice?.reason === 'missing') setNotice(null);       // it is told again if it still holds
  try {
    const estimate = await estimateAssessment(null, language());
    if (estimate.offers + estimate.companies + (estimate.salaries || 0) > 0) feed.estimate = { estimate, changed: false };
  } catch (error) {
    const engine = error.params?.engine;
    // the notice of a sync stays: how it went is told nowhere else
    if (engine && !feed.notice) setNotice({ kind: 'scoring_failed', reason: 'missing', error: { code: error.code, params: { engine } } });
  }
  tell();
}

/** The user does not want the batch of the estimate now. */
export function dropEstimate() {
  feed.estimate = null;
  tell();
}

// Start a batch the user asked for and follow it: `begin()` asks the server
async function run(begin) {
  if (feed.scoring.running) return;
  feed.scoring = { ...idleScoring(), running: true };
  feed.estimate = null;
  setNotice(null);
  tell();
  try {
    const status = await begin();
    keepPolicy(status);
    if (status?.outcome === 'nothing') setNotice({ kind: 'nothing_to_assess' }, { quiet: true });
    else await watch(status || {}, true);
  } catch (error) {
    // a batch paid per use is never started without the confirmation of what it would cost now
    if (error instanceof ApiError && error.status === 409 && isObject(error.data?.estimate)) {
      feed.estimate = { estimate: error.data.estimate, changed: error.code === 'ai_estimate_changed' };
    } else if (error instanceof ApiError && error.code === 'ai_already_running') {
      try { await watch(await readScoring(), true); } catch { /* no server */ }
    } else setNotice(failure(error, 'scoring'));
  } finally { ended(); }
}

/** Start the batch of an estimate the user has confirmed. */
export function confirmEstimate(estimate) {
  scopeAsked = estimate.scope === 'pending' ? null : estimate.scope;
  return run(() => startAssessment(estimate.scope, estimate.token, language()));
}

/** Assess again: "outdated", "language", "profile" or "all". With an engine paid per use, its estimate comes first. */
export function assessAgain(scope) {
  scopeAsked = scope;
  return run(() => askAgain(scope, language()));
}

/** Try again after a batch that failed or was refused: what the user had asked for, or what is pending. */
export function tryAgain() {
  return scopeAsked ? assessAgain(scopeAsked) : score();
}

/** Stop the batch that is running: what it has assessed so far is kept. */
export async function stopAssessment() {
  if (!feed.scoring.running) return;
  lookAgain = false;
  feed.scoring.stopping = true;
  tell('progress');
  try { await askToStop(); } catch (error) {
    feed.scoring.stopping = false;
    setNotice(failure(error, 'scoring'));
    tell();
  }
}

// ---------- the meters, as the settings leave them ----------

/** Ask for the meters and the personal criteria again. */
export async function loadMeters() {
  try {
    feed.meters = await getMeters(language());
    tell();
  } catch { /* no server: the list shows what it showed */ }
}

/** The meters as the settings have just saved them. If they have just been switched on, or one of them or a criterion
 *  has, what is pending is asked for (or, with an engine paid per use, what it would cost). */
export function setMeters(meters) {
  const before = feed.meters?.enabled === true ? wanted() : null;
  feed.meters = meters;
  const now = wanted(), started = name => now[name] && !before[name];
  const more = !before || started('reputation') || started('salary') || now.criteria.some(id => !before.criteria.includes(id));
  if (meters?.enabled !== true || more) feed.estimate = null;          // what it would cost has changed
  tell();
  // what a batch that is running was doing may have been switched off: what it leaves is looked at when it ends, unless
  // the user has stopped it
  if (meters?.enabled === true && (more || (feed.scoring.running && !feed.scoring.stopping))) score();
  else readScoring().catch(() => { /* no server */ });        // how much there is to assess again has changed
}

/** What the meters work with has changed (their engine, the profile): what they lack is asked for again, and so is
 *  what is pending (or, with an engine paid per use, what it would cost). */
export async function metersChanged() {
  await loadMeters();
  feed.estimate = null;
  score();
}

/** The page speaks another language than the AI writes in unasked (the meters and the replies, after a sync): it is
 *  told, and what it wrote in the other one is marked. */
export async function languageChanged() {
  if (!feed.meters) return;
  try {
    await saveEngine({}, language());
    await readScoring();
  } catch { /* the settings cannot be written now: it is said again next time */ }
}

// ---------- the automatic sync ----------

const AUTO_AFTER = 60 * 1000;           // looked at this long after the time it was due
const AUTO_AGAIN = 2 * 60 * 1000;       // and again every so often while its result has not come
const AUTO_WAIT = 40 * 60 * 1000;       // for at most this long (a sync, and the meters after it: up to 20 minutes)
const AUTO_QUIET = 30 * 1000;           // the page looked at again: not asked again sooner than this
const DAY = 24 * 60 * 60 * 1000;
let autoTimer = null, autoDue = 0, autoLooking = false, autoLooked = 0;

/** Look whether an automatic sync has ended since the user last heard of one, and tell it. While the page is not
 *  in sight it waits to be looked at. */
export async function lookForAutoSync() {
  if (autoLooking || document.hidden) return;
  autoLooking = true;
  autoLooked = Date.now();
  let schedule = null;
  try {
    schedule = await refreshSchedule();
    if (schedule && !feed.sync.running) {
      const status = await getSyncStatus();
      if (status?.state === 'syncing') follow(() => status);        // an automatic one, under way: its progress is shown
    }
    if (schedule) await tellRun(schedule.last_run);
  } catch { /* no server: looked at again when the page is */ }
  finally {
    autoLooking = false;
    plan(schedule);
  }
}

// Tell a run the user has not heard of: its notice, and the offers it brought for the filter chip
async function tellRun(run) {
  const memory = data.autoSync;
  if (!unseenRun(run, memory.seen) || feed.sync.running) return;
  await loadMeters();
  try { keep(await getOffers()); } catch { /* the offers there are */ }
  const ids = runOfferIds(feed.offers?.offers, run, feed.offers?.updated_at);
  // a sync after it has already written its offers: what was known of it is kept
  const kept = ids ?? (memory.at === run.at ? memory.ids : []);
  rememberAutoSync({ seen: run.at, at: run.at, ids: kept });
  setNotice({ kind: 'auto_synced', run, shown: kept.length });
  tell();
  score();
  lookForReplies({ now: true });
}

// When to look again: a minute after the next time it runs, or soon while the result of a time that has just gone by
// has not come
function plan(schedule) {
  clearTimeout(autoTimer);
  if (!schedule?.enabled || schedule.how === 'unavailable') return;
  const now = Date.now(), next = Date.parse(schedule.next_run), last = Date.parse(schedule.last_run?.at);
  const waiting = autoDue && now >= autoDue && now < autoDue + AUTO_WAIT && !(last >= autoDue - SAME_RUN_MS);
  if (!waiting && !Number.isNaN(next)) autoDue = next;
  const wait = waiting ? AUTO_AGAIN : Number.isNaN(next) ? null : next - now + AUTO_AFTER;
  if (wait !== null) autoTimer = setTimeout(lookForAutoSync, Math.min(Math.max(wait, 5000), DAY));
}

// ---------- when the page opens ----------

/** Called once, when the page starts. */
export async function start() {
  const meters = loadMeters();
  try {
    const status = await getSyncStatus();
    if (status?.state === 'syncing') await follow(() => status);
    else if (keep(await getOffers())) tell();
  } catch { /* no server: the offers that came with the page are shown */ }
  await meters;
  if (BOOT.features?.scoring === true || feed.meters?.enabled === true) score();
  if (feed.meters?.enabled === true) getEngine().then(engine => {
    rememberEngine(engine);       // its name, for what the page says while it works (a compatible service is called by its own)
    tell();
    if (engine.language !== language()) languageChanged();
  }).catch(() => { /* named in general terms */ });
  lookForAutoSync();
  lookForReplies({ now: true });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    if (Date.now() - autoLooked > AUTO_QUIET) lookForAutoSync();
    lookForReplies();
  });
  // the times changed in the settings: the next look follows them
  onServerSettings(() => { if (!autoLooking) plan(server.settings.schedule); });
}
