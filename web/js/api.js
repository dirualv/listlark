// What the page asks the server, besides its own store (see store.js). One function per thing the page needs: the
// rest of the page does not know addresses or the names inside the bodies.
//
// The server is the app's own, on this computer, and these are its language-neutral routes (/api/v1/…, see
// listlark/server/api_v1.py): English names, and nothing answered in words. What goes wrong comes as
// { "error": { "code", "params" } } and is put into words here, in the language of the page (see errors.js).
// A refusal that means "that is already under way" (409) is handled by the route that can get it.
//
// Whatever asks the AI to write something sends the language of the page (`language`): it is the language the AI
// writes in, and the server keeps it for what runs unasked (the meters and the replies, after a sync).

import { errorText } from './errors.js';
import { t } from './i18n.js';
import { WORK_MODES } from './model.js';
import { salaryText } from './postings.js';
import { cvContentType } from './ai.js';
import { released } from './press.js';

const HEADERS = { 'X-Listlark-Request': '1' };      // the server refuses any change that does not carry it
const V1 = '/api/v1';

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);

/** A call that did not work. `kind`: "network" (no answer: the server is not running) or "http" (it answered with an
 *  error: `status`, its `code` and `params`, and `message` with it in words). `data`: everything the answer carried
 *  (some refusals bring what the page needs to carry on). */
export class ApiError extends Error {
  constructor({ kind, status = 0, code = '', params = {}, data = {}, message = '' }) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.code = code;
    this.params = params;
    this.data = data;
  }
}

// The error an answer carries. The routes of a private extension may say it with a sentence: it is kept as it is
function answerError(status, data) {
  const error = data.error;
  const coded = isObject(error) && typeof error.code === 'string' && error.code;
  return new ApiError({
    kind: 'http', status, data,
    code: coded ? error.code : '',
    params: coded && isObject(error.params) ? error.params : {},
    message: coded ? errorText(error) : typeof error === 'string' ? error : '',
  });
}

async function ask(path, options) {
  let answer;
  try { answer = await fetch(path, { cache: 'no-store', ...options, headers: { ...HEADERS, ...options.headers } }); }
  catch { throw new ApiError({ kind: 'network' }); }
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok) throw answerError(answer.status, isObject(data) ? data : {});
  return data;
}

/** Ask the server and get its answer as JSON. Any error answer is thrown as ApiError. Either comes once no button of the
 *  mouse is down, as it is going to change the page (see press.js). */
export async function request(path, options = {}) {
  try { return await ask(path, options); } finally { await released(); }
}

function send(method, path, body) {
  return request(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}
const post = (path, body) => send('POST', path, body);

// ---------- looking for offers ----------

/** How the sync is going: { state, started_at, progress, error, needs_apify_token }. */
export function getSyncStatus() {
  return request(`${V1}/sync`);
}

/** Start a sync for these roles. Returns how it is going; if one was already running, how that one is going.
 *  `language`: the one of the page, for what the AI writes unasked once the sync has ended. */
export async function startSync(roles, language) {
  try {
    return await post(`${V1}/sync`, { roles, language });
  } catch (error) {
    // only one at a time: the refusal carries the status of the one that is running, and the page follows that one
    if (error instanceof ApiError && error.status === 409 && error.code === 'sync_already_running' && isObject(error.data.status)) {
      return error.data.status;
    }
    throw error;
  }
}

/** The offers of the last sync, with what the AI meters have said about them. */
export function getOffers() {
  return request(`${V1}/offers`);
}

/** Where offers are looked for, and which of those sources are in use (never a token or a password). */
export function getSources() {
  return request(`${V1}/sources`);
}

// ---------- the AI meters ----------

/** How the meters are going, and what they have said so far ({ …, results: { fit, reputation, criteria,
 *  salary } }). */
export function getScoring() {
  return request(`${V1}/scoring`);
}

/** Ask the meters to assess whatever is pending, if that may be done unasked. Returns how they are going (without
 *  the results). */
export function startScoring(language) {
  return post(`${V1}/scoring`, { language });
}

/** The meters, the personal criteria and their templates in `language`: { enabled, meters, criteria, templates,
 *  max_criteria, levels, missing: { fit, reputation, salary } (the error that keeps each meter from working, or null) }. */
export function getMeters(language) {
  return request(`${V1}/meters?language=${encodeURIComponent(language)}`);
}

/** Change the meters: any of { enabled, meters, criteria (the whole list) }. Returns as getMeters(). */
export function saveMeters(patch, language) {
  return send('PUT', `${V1}/meters?language=${encodeURIComponent(language)}`, patch);
}

/** What a batch would assess and cost: scope null (what is pending) or "all" | "outdated" | "language" | "profile".
 *  { offers, companies, salaries, left_out, input_tokens, output_tokens, searches, cost, currency, prices_date,
 *  max_cost_per_batch, max_items_per_batch, engine, model, billing, language, scope, notices, token }. */
export function estimateAssessment(scope, language) {
  return post(`${V1}/assessment/estimate`, { scope: scope || 'pending', language });
}

/** Start a batch because the user asked: `token`, the estimate it confirms (a pay-per-use engine needs one).
 *  Returns how the meters are going, with `outcome` "started" or "nothing". A refusal because the estimate must be
 *  confirmed (again) carries the new one in `error.data.estimate`. */
export function startAssessment(scope, token, language) {
  return post(`${V1}/assessment/start`, { scope: scope || 'pending', ...(token ? { confirm: token } : {}), language });
}

/** Assess again what the user chose: "outdated", "language", "profile" or "all". As startAssessment. */
export function assessAgain(scope, language) {
  return post(`${V1}/assessment/again`, { scope, language });
}

/** Stop the batch that is running, once the questions already asked have their answer. */
export function stopAssessment() {
  return post(`${V1}/assessment/stop`, {});
}

// ---------- the AI engine ----------

/** The engine chosen and how it is set up (never a key: only whether there is one, and where it comes from), with
 *  the engines there are and the services an OpenAI-compatible one can start from. */
export function getEngine() {
  return request(`${V1}/ai/engine`);
}

/** Change the engine settings: any of { engine, model, base_url, api_key (only ever written), max_cost_per_batch,
 *  max_items_per_batch, prices }. The language of the page goes with them. Returns them as they are now. */
export function saveEngine(patch, language) {
  return send('PUT', `${V1}/ai/engine`, { ...patch, ...(language ? { language } : {}) });
}

/** Forget the key saved for the engine chosen. */
export function forgetEngineKey() {
  return request(`${V1}/ai/engine/key`, { method: 'DELETE' });
}

/** Check that the engine of the settings answers: { ok, engine, model, models, capabilities }. */
export function testEngine(language) {
  return post(`${V1}/ai/engine/test`, { language });
}

/** What the engines used, month by month: { currency, months: { "2026-12": { "engine:model": {…} } } }. */
export function getUsage() {
  return request(`${V1}/ai/usage`);
}

// ---------- the CV and the profile ----------

/** The CV (or null) and whether PDFs can be read on this computer: { cv, pdf_library }. */
export function getCv() {
  return request(`${V1}/cv`);
}

/** Upload the CV: the file itself is the body, with its type and its name (URL-encoded: a header is plain text).
 *  Returns as getCv(). */
export function uploadCv(file) {
  return request(`${V1}/cv`, {
    method: 'PUT', body: file,
    headers: { 'Content-Type': cvContentType(file.name, file.type), 'X-Listlark-Filename': encodeURIComponent(file.name || '') },
  });
}

/** Keep the text of the CV as the user pasted it. Returns as getCv(). */
export function saveCvText(text) {
  return send('PUT', `${V1}/cv/text`, { text });
}

/** Forget the CV. Returns as getCv(). */
export function deleteCv() {
  return request(`${V1}/cv`, { method: 'DELETE' });
}

/** The profile (or null), whether the CV changed since it was written, and who wrote it and when. */
export function getProfile() {
  return request(`${V1}/profile`);
}

/** Write the profile from the CV with the AI, in `language`. It waits for the AI: minutes, with a model of this
 *  computer. Returns as getProfile(), with `usage`. */
export function generateProfile(language) {
  return post(`${V1}/profile/generate`, { language });
}

/** Keep the profile as the user edited it. Returns as getProfile(). */
export function saveProfile(profile) {
  return send('PUT', `${V1}/profile`, { profile });
}

// ---------- searches ----------

/** Target roles proposed from the profile, building on the roles already searched for: { roles: [{ name,
 *  other_names, why }], language, usage }. */
export function proposeSearches(currentRoles, language) {
  return post(`${V1}/searches/propose`, { current_roles: currentRoles, language });
}

/** Keep the other names of the roles the user accepted ([{ name, other_names }]), which a sync uses. The names
 *  themselves go into the target roles, which the page keeps. */
export function acceptSearches(roles) {
  return post(`${V1}/searches/accept`, { roles });
}

// ---------- the settings the server keeps ----------

/** The settings of the server the settings page and the welcome guide show (see settingsmodel.js for the shape):
 *  how old an offer may be, the minimum salary, where the user can work, the sources and whether they are
 *  connected, the user's data, the companies excluded, the first-run guide, the data folder. Never a key. */
export function getSettings() {
  return request(`${V1}/settings`);
}

/** Change any part of them ({ search: { min_salary: null } }…): checked as a whole and written at once, or not at
 *  all. Returns them as they are now. */
export function saveSettings(patch) {
  return send('PUT', `${V1}/settings`, patch);
}

/** Show a sample notice of the system, worded in `language`: { sent, channel: "system" }. Where this computer
 *  cannot show any, the server refuses it (409 notifications_unavailable, with channel "none"). */
export function testNotice(language) {
  return post(`${V1}/schedule/notice-test`, { language });
}

/** How Listlark runs on this computer: { available: it can start by itself here, enabled: it does, can_quit: this page
 *  can end it (it runs in the background until the session ends) }. */
export function getService() {
  return request(`${V1}/service`);
}

/** Have it start by itself from the next login on, or no longer. Returns how it runs, as getService(). */
export function changeService(enabled) {
  return send('PUT', `${V1}/service`, { enabled });
}

/** End the server: nothing of the page works after this. */
export function quitServer() {
  return post(`${V1}/service/quit`, {});
}

/** The countries the user can say they live in, named and sorted in `language`: { countries: [{ code, name,
 *  region }] }. */
export function getCountries(language) {
  return request(`${V1}/countries?language=${encodeURIComponent(language)}`);
}

// ---------- connecting the sources that need an account ----------

/** Keep the Apify token, once Apify has accepted it. */
export function saveApifyToken(token) {
  return post(`${V1}/apify-token`, { token });
}

/** Keep the mailbox of the job alerts, once it can be entered. Returns which alert mails are already there:
 *  { job site: { mails, offers } }. */
export async function saveMailAccount(account, password) {
  const answer = await post(`${V1}/mail-account`, { account, password });
  return isObject(answer.sites) ? answer.sites : {};
}

// ---------- the replies of employers, read in the mail ----------

/** How they are set up, how the last reading went, and the replies not taken yet (see listlark/replies). */
export function getReplies() {
  return request(`${V1}/replies`);
}

/** Switch them on or off ({ enabled }), or choose their mailboxes ({ mailboxes: ["alerts", "own"] }). */
export function setReplies(changes) {
  return send('PUT', `${V1}/replies`, changes);
}

/** Read the mail now. */
export function readRepliesNow(language) {
  return post(`${V1}/replies/read`, { language });
}

/** The page has brought these replies into the applications: the server does not hand them over again. */
export function markRepliesHandled(ids) {
  return post(`${V1}/replies/handled`, { ids });
}

/** A mailbox of their own for the replies, kept once it opens. */
export function saveRepliesMailbox(account, password, host) {
  return post(`${V1}/replies/mailbox`, { account, password, ...(host ? { host } : {}) });
}

/** Forget it: it is not read any more. */
export function forgetRepliesMailbox() {
  return request(`${V1}/replies/mailbox`, { method: 'DELETE' });
}

// ---------- reading one posting ----------

// What the reader found, as the form of an application keeps it: the work mode as one of the page's codes, the
// salary written out, and the company's own site under the name the page gives it
function postingFields(found) {
  const data = isObject(found) ? found : {};
  const fields = {
    company: data.company, role: data.title, location: data.location,
    workMode: WORK_MODES.includes(data.work_mode) ? data.work_mode : '',
    salary: salaryText(data.salary), source: data.source === 'company_site' ? t('source.company_site') : data.source,
    logo: data.logo, link: data.link,
  };
  return Object.fromEntries(Object.entries(fields).filter(([, value]) => typeof value === 'string' && value.trim()));
}

/** Read a job posting from its address, to fill in the form of an application.
 *  Returns { company, role, location, workMode, salary, source, logo, link }: only what was found.
 *  If it cannot be read, the ApiError carries in `fields` what is known anyway (the source, from the address) and
 *  in `retryLater` whether it is worth trying another day (no server, or the site is turning requests away). */
export async function readPosting(url) {
  try {
    return postingFields((await post(`${V1}/read-posting`, { url })).data);
  } catch (error) {
    if (error instanceof ApiError) {
      error.fields = postingFields(error.data?.data);
      error.retryLater = error.kind === 'network' || error.status === 404 || error.status === 403 || error.code === 'rate_limited';
    }
    throw error;
  }
}
