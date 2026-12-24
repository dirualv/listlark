// What the page keeps, and how it is written in the store.
//
// The store (see store.js) holds texts under keys. Some of its keys, fields and values are in Spanish, the language
// Listlark was first written in: people's data is saved like that, so they stay exactly as they are. In memory the
// page works with English names: everything is translated here when it is read and when it is written, and nowhere
// else (the replies in the mail are matched on the server: listlark/replies/mails.py reads some of these fields too).
//
//     key                                 stored as                                    in memory
//     tracking-aplicaciones-v1            [{id, enlace, empresa, puesto, estado, fecha, ubicacion, modalidad, fuente,
//                                           salario, contacto, notas, logo, historial: [{estado, fecha, step?,
//                                           cancelled?, by?}],
//                                           creado, actualizado, logoBuscado, next?}]   applications (see below)
//     tracking-roles-objetivo-v1          ["Staff Nurse", …]                           roles
//     tracking-motivation-v1              [{id, text}]                                 the phrases of Summary (see
//                                                                                      phrases.js)
//     tracking-webs-empleo-v1             [{nombre, url}]                              job sites: [{name, url}]
//     tracking-ofertas-descartadas-v1     {offer id: "2031-03-04"}                     discarded offers
//     tracking-ofertas-visitadas-v1       {offer id: "2031-03-04"}                     offers already seen
//     tracking-ofertas-solo-coinciden-v1  "1" | "0"                                    offers: only those of my roles
//     tracking-ofertas-solo-ingles-v1     "1" | "0"                                    offers: only in English
//     tracking-settings-v1                {language, theme, weekly_goal, dashboard}    settings (the arrangement of
//                                                                                      Summary: see dashboard.js)
//     tracking-excluded-companies-v1      [{name, since}]                              companies not to be shown
//     tracking-profile-v1                 [{label, value, display?}]                   the user's own data
//     tracking-cache-auto-sync-v1         {seen, at, ids}                              what the page made of the last
//                                                                                      automatic sync (see autosync.js;
//                                                                                      not part of an export)
//     tracking-cache-phrase-shown-v1      "an id"                                      the phrase the last visit to
//                                                                                      Summary started with (not part
//                                                                                      of an export either)
//
// An application in memory:
//     { id, link, company, role, status, sentDate, location, workMode, source, salary, contact, notes, logo,
//       history: [{status, date, step?, cancelled?, by?}], createdAt, updatedAt, logoCheckedOn, next, raw }
// `status` is one of STATUSES. `workMode` is "remote", "hybrid", "onsite", "" or any other text that was saved. `next`
// is its next step ({ kind, at, minutes, note }, see nextstep.js) or null; it is stored under `next` too. A step of the
// history with `step` (the kind of a next step) notes a step that was done, dated the day it took place, or,
// with `cancelled`, one that was called off, dated the day the company said so; its state is the one the application
// had then, so it counts in no figure. `by` is "mail" for what a reply in the mail wrote (see replies.js). `raw` is
// the object as it was stored: whatever it holds that this page does not know is written back untouched, so a newer
// page and an older one can share the same list.

import { dayNumber, isDay } from './dates.js';
import { NEXT_KINDS, nextToStored, readNext, sameNext, stepDay } from './nextstep.js';
import { layoutToStored, readLayout } from './dashboard.js';

export const KEYS = {
  applications: 'tracking-aplicaciones-v1',
  roles: 'tracking-roles-objetivo-v1',
  jobSites: 'tracking-webs-empleo-v1',
  discardedOffers: 'tracking-ofertas-descartadas-v1',
  visitedOffers: 'tracking-ofertas-visitadas-v1',
  onlyRoleMatches: 'tracking-ofertas-solo-coinciden-v1',
  onlyEnglish: 'tracking-ofertas-solo-ingles-v1',
  settings: 'tracking-settings-v1',
  excludedCompanies: 'tracking-excluded-companies-v1',
  profile: 'tracking-profile-v1',
  autoSync: 'tracking-cache-auto-sync-v1',
  phrases: 'tracking-motivation-v1',
  phraseShown: 'tracking-cache-phrase-shown-v1',
};
/** What the server accepts as a key. */
export const KEY_PATTERN = /^tracking-[a-z0-9-]{1,80}$/;
/** Copies of things that can be asked for again: not part of the user's data (they are left out of an export). */
export const CACHE_KEY = /^tracking-cache-/;

// ---------- applications ----------

/** The states of an application, in the order they are listed. */
export const STATUSES = ['saved', 'applied', 'interview', 'offer', 'rejected'];
const STATUS_FROM_STORED = { guardado: 'saved', aplicado: 'applied', entrevista: 'interview', oferta: 'offer', rechazado: 'rejected' };
const STATUS_TO_STORED = Object.fromEntries(Object.entries(STATUS_FROM_STORED).map(([stored, status]) => [status, stored]));
/** In a history only: the company never answered. It counts as a rejection, but not as an answer. */
export const NO_REPLY = 'no-reply';
const NO_REPLY_STORED = 'sin-respuesta';

export const WORK_MODES = ['remote', 'hybrid', 'onsite'];
const WORK_MODE_FROM_STORED = { Remoto: 'remote', 'Híbrido': 'hybrid', Presencial: 'onsite' };
const WORK_MODE_TO_STORED = Object.fromEntries(Object.entries(WORK_MODE_FROM_STORED).map(([stored, mode]) => [mode, stored]));

// stored name → name in memory, for the fields that are plain text
const TEXT_FIELDS = [['enlace', 'link'], ['empresa', 'company'], ['puesto', 'role'], ['fecha', 'sentDate'], ['ubicacion', 'location'],
  ['fuente', 'source'], ['salario', 'salary'], ['contacto', 'contact'], ['notas', 'notes'], ['logo', 'logo'],
  ['creado', 'createdAt'], ['actualizado', 'updatedAt'], ['logoBuscado', 'logoCheckedOn']];

/** What a state found in the data counts as: one of STATUSES. */
export function currentStatus(stored) {
  return STATUS_FROM_STORED[stored] || (STATUSES.includes(stored) ? stored : 'applied');
}

/** A step of a history as the figures count it: one of STATUSES, or NO_REPLY. */
export function stepStatus(status) {
  return STATUSES.includes(status) || status === NO_REPLY ? status : 'applied';
}

function text(value) {
  return value === null || value === undefined ? '' : String(value);
}

function isObject(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function newId() {
  return globalThis.crypto?.randomUUID?.() || Date.now().toString(36) + Math.random().toString(36).slice(2);
}

/** An application of the stored list as the page works with it; null if the entry is not an application at all. */
export function applicationFromStored(raw) {
  if (!isObject(raw)) return null;
  const application = { id: raw.id === undefined || raw.id === null || raw.id === '' ? newId() : String(raw.id), raw };
  for (const [stored, name] of TEXT_FIELDS) application[name] = text(raw[stored]);
  application.status = currentStatus(raw.estado);
  application.workMode = WORK_MODE_FROM_STORED[raw.modalidad] || text(raw.modalidad);
  application.history = (Array.isArray(raw.historial) ? raw.historial : []).filter(isObject).map(step => ({
    status: STATUS_FROM_STORED[step.estado] || (step.estado === NO_REPLY_STORED ? NO_REPLY : text(step.estado)),
    date: text(step.fecha),
    ...(NEXT_KINDS.includes(step.step) ? { step: step.step, ...(step.cancelled === true ? { cancelled: true } : {}) } : {}),
    ...(step.by === 'mail' ? { by: 'mail' } : {}),
    raw: step,
  }));
  application.next = readNext(raw.next);
  return application;
}

// A field that is empty and was not in the stored object is not added to it: saving the list after changing one
// application leaves the others exactly as they were
function put(target, raw, key, value) {
  if (value === '' && !(key in raw)) delete target[key]; else target[key] = value;
}

/** The application as it is written in the store. */
export function applicationToStored(application) {
  const raw = isObject(application.raw) ? application.raw : {};
  const stored = 'id' in raw ? { ...raw } : { id: application.id, ...raw };
  stored.id = application.id;
  for (const [key, name] of TEXT_FIELDS) put(stored, raw, key, text(application[name]));
  stored.estado = STATUS_TO_STORED[application.status] || 'aplicado';
  put(stored, raw, 'modalidad', WORK_MODE_TO_STORED[application.workMode] ?? text(application.workMode));
  const history = (application.history || []).map(step => ({
    ...(isObject(step.raw) ? step.raw : {}),
    estado: STATUS_TO_STORED[step.status] || (step.status === NO_REPLY ? NO_REPLY_STORED : text(step.status)),
    fecha: text(step.date),
    ...(step.step ? { step: step.step } : {}),
    ...(step.cancelled ? { cancelled: true } : {}),
    ...(step.by ? { by: step.by } : {}),
  }));
  if (history.length || 'historial' in raw) stored.historial = history; else delete stored.historial;
  // the step as it was stored when it has not changed (it may hold what a newer page added); one this page could
  // not read is left as it was
  const before = readNext(raw.next);
  if (application.next) stored.next = before && sameNext(before, application.next) ? raw.next : nextToStored(application.next);
  else if (before) delete stored.next;
  return stored;
}

/** The list of applications saved under its key: [] if there is none, or if what is there is not a list. */
export function parseApplications(saved) {
  let list;
  try { list = JSON.parse(saved); } catch { return []; }
  return Array.isArray(list) ? list.map(applicationFromStored).filter(Boolean) : [];
}

export function serializeApplications(applications) {
  return JSON.stringify(applications.map(applicationToStored));
}

/** A copy that shares nothing with the original: what "undo" keeps of an application before it changes. */
export function cloneApplication(application) {
  return structuredClone(application);
}

/** Has it been sent? Everything except what is only saved for later. */
export function isSent(application) {
  return application.status !== 'saved';
}

/** Give the application another state, as of `today`. Returns false if it already had it. The first time it stops
 *  being "saved" without a date, today becomes the day it was sent. */
export function changeStatus(application, status, today) {
  if (!STATUSES.includes(status) || application.status === status) return false;
  application.status = status;
  application.history = [...(application.history || []), { status, date: today }];
  if (!application.sentDate && status !== 'saved') application.sentDate = today;
  return true;
}

/** The fields a form can change, in the order the dialog shows them. */
export const FORM_FIELDS = ['link', 'company', 'role', 'sentDate', 'location', 'workMode', 'source', 'salary', 'contact', 'notes', 'logo'];

function formValues(fields) {
  return Object.fromEntries(FORM_FIELDS.filter(name => name in fields).map(name => [name, text(fields[name]).trim()]));
}

// A new application is written with every field of the form, filled in or not, and always in this order: whatever
// reads the saved list finds the same fields in every application
const NEW_RAW = { logo: '', enlace: '', empresa: '', puesto: '', estado: '', fecha: '', ubicacion: '', modalidad: '', fuente: '', salario: '',
  contacto: '', notas: '', historial: [], creado: '', actualizado: '' };

/** A new application from what a form holds (`fields.next`: its next step, if any). `now`: the moment, as an ISO
 *  text; `today`: the day. */
export function newApplication(fields, status, { now, today, id = newId() }) {
  const values = formValues(fields);
  const state = STATUSES.includes(status) ? status : 'applied';
  const sentDate = state === 'saved' ? '' : values.sentDate || today;
  return {
    id, link: '', company: '', role: '', location: '', workMode: '', source: '', salary: '', contact: '', notes: '', logo: '',
    ...values, sentDate, status: state, history: [{ status: state, date: sentDate || today }],
    createdAt: now, updatedAt: now, logoCheckedOn: '', next: readNext(fields.next), raw: structuredClone(NEW_RAW),
  };
}

/** Change an application with what a form holds (`fields.next`, when it is there: its next step, or null for
 *  none). Returns whether anything changed. Saving without changing anything does not mark it as updated: in "no
 *  news", an update counts as news of an interview. */
export function updateApplication(application, fields, status, { now, today }) {
  const values = formValues(fields);
  if (!values.logo) delete values.logo;         // the logo may have arrived while the form was open
  const next = 'next' in fields ? readNext(fields.next) : application.next;
  const changes = (STATUSES.includes(status) && status !== application.status)
    || Object.entries(values).some(([name, value]) => text(application[name]) !== value) || !sameNext(next, application.next);
  Object.assign(application, values);
  application.next = next;
  if (changes) application.updatedAt = now;
  changeStatus(application, status, today);
  return changes;
}

/** What has been changed in a form: the fields of `now` that are not as they were when it was opened (`opened`). Only
 *  those are saved: whatever has changed elsewhere in the meantime (a reply in the mail, another tab) stays. */
export function editedFields(opened, now) {
  return Object.fromEntries(Object.entries(now).filter(([name, value]) => value !== opened[name]));
}

/** The next step has been done: it goes into the history, on the day it took place (today at the latest), among
 *  the steps in the order of their days and with the state the application had then; and the application has no
 *  next step any more. Returns false if it had none. */
export function completeNext(application, today) {
  if (!application.next) return false;
  const day = stepDay(application.next) < today ? stepDay(application.next) : today;
  const history = [...(application.history || [])];
  const later = history.findIndex(step => isDay(step.date) && step.date > day);
  const at = later < 0 ? history.length : later;
  const status = at > 0 && STATUSES.includes(history[at - 1].status) ? history[at - 1].status : application.status;
  history.splice(at, 0, { status, date: day, step: application.next.kind });
  application.history = history;
  application.next = null;
  return true;
}

// ---------- links ----------

/** A link as the user typed it, made into an address: "example.com/jobs/1" → "https://example.com/jobs/1". */
export function safeUrl(link) {
  const trimmed = text(link).trim();
  return /^https?:\/\//i.test(trimmed) ? trimmed : 'https://' + trimmed;
}

export function isHttp(link) {
  return /^https?:\/\//i.test(text(link));
}

export function looksLikeLink(value) {
  return /^(https?:\/\/)?[\w-]+(\.[\w-]+)+(:\d+)?([/?#]\S*)?$/i.test(text(value).trim());
}

/** The number of a LinkedIn posting, from any of the addresses LinkedIn gives it. */
export function linkedinJobId(link) {
  const found = text(link).match(/(?:jobs\/view\/(?:[^/?#]*-)?|currentJobId=)(\d+)/);
  return found && found[1];
}

// What says which posting it is in an address that has it after the "?" (Greenhouse, Indeed, Ashby, Taleo,
// SuccessFactors…); everything else there (where the visitor comes from) is not part of it
const POSTING_PARAMETERS = ['gh_jid', 'jk', 'vjk', 'ashby_jid', 'job', 'jobid', 'job_id', 'career_job_req_id'];

/** The same posting has the same key however its link is written (/apply at the end, tracking parameters…). The
 *  server has this same rule (listlark/schedule/notice.py, link_key). */
export function linkKey(link) {
  const id = linkedinJobId(link);
  if (id) return 'linkedin:' + id;
  try {
    const url = new URL(safeUrl(link));
    const posting = [...url.searchParams].find(([name, value]) => value && POSTING_PARAMETERS.includes(name.toLowerCase()));
    return (url.hostname.replace(/^www\./, '') + url.pathname.replace(/\/(application|apply)\/?$/i, '').replace(/\/+$/, '')
      + (posting ? `?${posting[0]}=${posting[1]}` : '')).toLowerCase();
  } catch { return text(link).trim().toLowerCase(); }
}

/** The address of a logo comes from somebody else's page. The browser is only asked for it if it is https and of a
 *  public site, so it cannot be used to make requests to this computer or to the devices of the home network (not
 *  an IP, not a name without a dot, not the names that only exist inside a network). */
export function publicLogo(url) {
  if (!/^https:\/\//i.test(text(url))) return false;
  let host;
  try { host = new URL(url).hostname.toLowerCase().replace(/\.$/, ''); } catch { return false; }
  if (!host.includes('.') || host.startsWith('[') || /^[\d.]+$/.test(host)) return false;
  return !/(?:^|\.)(?:local|lan|internal|home\.arpa|localhost)$/.test(host);
}

// ---------- text ----------

/** Lower case and without accents, to search and compare. */
export function normalize(value) {
  return text(value).toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '');
}

/** A company's name however it is written: letters and digits only, lower case, without accents. */
export function companyKey(name) {
  return normalize(name).replace(/[^\p{L}\p{N}]+/gu, '');
}

/** A role as it is compared with the ones already in the list. */
export function sameText(a, b) {
  return normalize(a).replace(/\s+/g, ' ').trim() === normalize(b).replace(/\s+/g, ' ').trim();
}

/** The most characters the name of a role may have. */
export const MAX_ROLE_LENGTH = 60;

/** Whether what was typed can join the target roles: { role (as it would be kept), problem }. `problem` is "" if it
 *  can, "repeated", or "unsearchable" for a name that a sync leaves out (`clean_roles`, in listlark/sync.py). */
export function checkRole(typed, roles) {
  const role = text(typed).trim().replace(/\s+/g, ' ');
  const problem = role.length < 2 || role.length > MAX_ROLE_LENGTH || !/[\p{L}\p{N}]/u.test(role) ? 'unsearchable'
    : roles.some(saved => sameText(saved, role)) ? 'repeated' : '';
  return { role, problem };
}

// How an advert says that a job is for every gender (listlark/offers/roles.py has the same): letters, as in "(m/w/d)"
// or "H/F"; a few words; or a second ending of the word, as in "Enfermero/a", "Lehrer:in" or "Infirmier(e)"
const GENDER_LETTERS = /(?:^|[\s,([–-]{1,4})(\p{L}{1,2}(?:\s*[/|,]\s*(?:\p{L}{1,2}|\*|divers))+)(?![\p{L}\p{N}/])(?:\s*[)\]])?/giu;
const GENDER_WORDS = /[\s,([–-]{0,4}\b(?:(?:all|any) genders?|alle geschlechter|gn(?=[)\]]))\b[)\]]?/gi;
// ("Angestellte/r": the "r" only after an "e", as in capitals "SAS/R" is something else)
const ENDING = '(?:[iI]n(?:nen)?|[aoeAOE]s?|[ns]e|[eè]re|euse|t?rice|frau|mann|s)', APART = '(?:[:*_·•.]|/-?)';
const SECOND_ENDING = `(?:(\\p{L}{2}e)(?:${APART}r|\\(r\\))|(\\p{L}{3})(?:${APART}${ENDING}|\\(${ENDING}\\))+)(?![\\p{L}\\p{N}_-])`;

/** "Pflegefachkraft (m/w/d)" → "Pflegefachkraft", "Infirmier H/F" → "Infirmier", "Enfermero/a" → "Enfermero". */
export function withoutGender(name) {
  const written = text(name).replace(GENDER_LETTERS, (found, letters) => {      // a man's and a woman's: not "H/W" or "I/O"
    const has = letter => letters.toLowerCase().split(/[^\p{L}]+/u).includes(letter);
    return (has('m') && [...'wfvkh'].some(has)) || (has('h') && has('f')) ? '' : found;
  }).replace(GENDER_WORDS, '');
  const capitals = written === written.toUpperCase();
  return written.replace(new RegExp(SECOND_ENDING, capitals ? 'giu' : 'gu'), '$1$2').replace(/^[ ,/–-]+|[ ,/–-]+$/g, '');
}

// ---------- the other lists ----------

function parse(saved) {
  if (typeof saved !== 'string') return undefined;
  try { return JSON.parse(saved); } catch { return undefined; }
}

/** A list with one change taken back (`before` → `after`), whatever has changed since then: what the change had taken
 *  away comes back to its place, what it had added goes, and the rest stays as it is `now`. */
export function undoneList(before, after, now) {
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b), has = (list, item) => list.some(each => same(each, item));
  if (same(now, after)) return before;
  const list = now.filter(item => has(before, item) || !has(after, item));
  before.forEach((item, index) => {
    if (!has(after, item) && !has(list, item)) list.splice(Math.min(index, list.length), 0, item);
  });
  return list;
}

/** A saved list of texts (the target roles); null if nothing valid is saved, and the starting list applies. */
export function parseTexts(saved) {
  const list = parse(saved);
  return Array.isArray(list) ? list.filter(item => typeof item === 'string' || typeof item === 'number').map(String) : null;
}

/** The saved job sites as [{name, url}]; null if nothing valid is saved. */
export function parseJobSites(saved) {
  const list = parse(saved);
  return Array.isArray(list) ? readJobSites(list, 'nombre') : null;
}

/** The ones the server's settings start with: [{ name, url }]. */
export function startingJobSites(list) {
  return readJobSites(Array.isArray(list) ? list : [], 'name');
}

// `name`: the field each one has its name in
function readJobSites(list, name) {
  return list.filter(isObject).filter(site => text(site.url).trim()).map(site => ({ name: text(site[name]), url: text(site.url) }));
}

export function jobSitesToStored(sites) {
  return sites.map(site => ({ nombre: site.name, url: site.url }));
}

/** A job site as typed in the form: its address made whole, and the name of its site if it was given none. */
export function cleanJobSite(name, url) {
  const address = safeUrl(url);
  let host = address;
  try { host = new URL(address).hostname.replace(/^www\./, ''); } catch { /* shown as typed */ }
  return { name: text(name).trim() || host, url: address };
}

/** {id: day} as saved for the offers that were discarded or opened; {} if nothing valid is saved. */
export function parseDayMap(saved) {
  const map = parse(saved);
  return isObject(map) ? Object.fromEntries(Object.entries(map).filter(([, day]) => typeof day === 'string')) : {};
}

/** Forget the entries older than `days` days: those offers are not going to come up again. */
export function pruneDayMap(map, today, days = 90) {
  const limit = dayNumber(today) - days;
  return Object.fromEntries(Object.entries(map).filter(([, day]) => !(dayNumber(day) < limit)));
}

export const THEMES = ['auto', 'light', 'dark'];
export const DEFAULT_WEEKLY_GOAL = 5;
export const MAX_WEEKLY_GOAL = 99;

/** The settings of the page: { language: "" (the browser's) or a code, theme, weeklyGoal, dashboard (see dashboard.js),
 *  raw }. Anything missing or of the wrong kind takes its default. */
export function parseSettings(saved) {
  const found = parse(saved), raw = isObject(found) ? found : {};
  const goal = raw.weekly_goal;
  return {
    language: typeof raw.language === 'string' ? raw.language : '',
    theme: THEMES.includes(raw.theme) ? raw.theme : 'auto',
    weeklyGoal: Number.isInteger(goal) && goal >= 1 && goal <= MAX_WEEKLY_GOAL ? goal : DEFAULT_WEEKLY_GOAL,
    dashboard: readLayout(raw.dashboard),
    raw,
  };
}

export function settingsToStored(settings) {
  return { ...(isObject(settings.raw) ? settings.raw : {}), language: settings.language, theme: settings.theme, weekly_goal: settings.weeklyGoal,
    dashboard: layoutToStored(settings.dashboard) };
}

/** The companies the user does not want to see offers of: [{name, since}]. */
export function parseExcluded(saved) {
  const list = parse(saved);
  return (Array.isArray(list) ? list : []).map(entry => isObject(entry) ? entry : { name: entry })
    .filter(entry => typeof entry.name === 'string' && companyKey(entry.name))
    .map(entry => ({ name: entry.name.trim(), since: isDay(entry.since) ? entry.since : '' }));
}

export function isExcluded(company, excluded) {
  const key = companyKey(company);
  return key !== '' && excluded.some(entry => companyKey(entry.name) === key);
}

/** The user's own data, to copy into forms: [{label, value, display?}]; null if nothing valid is saved. */
export function parseProfile(saved) {
  const list = parse(saved);
  return Array.isArray(list) ? profileFields(list) : null;
}

/** The same list from wherever it comes (the store, or the settings of the server): entries without a label or
 *  a value are left out. */
export function profileFields(list) {
  return (Array.isArray(list) ? list : []).filter(isObject)
    .filter(field => text(field.label).trim() && text(field.value).trim())
    .map(field => ({ label: text(field.label).trim(), value: text(field.value).trim(), ...(text(field.display).trim() ? { display: text(field.display).trim() } : {}) }));
}

/** A switch, saved as "1" or "0"; null if it was never touched. */
export function parseFlag(saved) {
  return saved === '1' ? true : saved === '0' ? false : null;
}

// ---------- everything at once: a file to keep or to take to another computer ----------

export const EXPORT_FORMAT = 'listlark-export-v1';

/** What goes into an export: every saved text except the copies that can be asked for again. */
export function buildExport(entries, { created, version }) {
  const wanted = ([key, value]) => KEY_PATTERN.test(key) && !CACHE_KEY.test(key) && typeof value === 'string';
  const keys = Object.fromEntries(entries.filter(wanted).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
  return { format: EXPORT_FORMAT, created, app_version: version || '', keys };
}

// What each known key must hold for the page to be able to read it
const SHAPES = {
  [KEYS.applications]: Array.isArray, [KEYS.roles]: Array.isArray, [KEYS.jobSites]: Array.isArray,
  [KEYS.discardedOffers]: isObject, [KEYS.visitedOffers]: isObject, [KEYS.settings]: isObject,
  [KEYS.excludedCompanies]: Array.isArray, [KEYS.profile]: Array.isArray, [KEYS.phrases]: Array.isArray,
};

/** Read a file to import: an export of this page ({format, keys}). Returns { keys: {key: text} to save, skipped:
 *  [key] that cannot be read }, or null if the file is something else. Copies that can be asked for again are not
 *  taken. */
export function readImport(content) {
  const file = parse(content);
  if (!isObject(file) || !isObject(file.keys)) return null;
  const keys = {}, skipped = [];
  for (const [key, value] of Object.entries(file.keys)) {
    if (CACHE_KEY.test(key)) continue;
    const known = SHAPES[key];
    const readable = KEY_PATTERN.test(key) && typeof value === 'string'
      && (!known || known(parse(value))) && (![KEYS.onlyRoleMatches, KEYS.onlyEnglish].includes(key) || parseFlag(value) !== null);
    if (readable) keys[key] = value; else skipped.push(key);
  }
  return { keys, skipped };
}
