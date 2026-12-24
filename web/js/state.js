// What the page knows, in memory, and the only place where it changes.
//
// `data` holds everything read from the store, as the page works with it (see model.js for each thing and its
// key). Nobody else writes to `data` or to the store: a change is asked for with one of the functions below, which
// makes it, saves it and tells whoever is listening (`subscribe`), so every screen shows the same thing. When a key
// changes from outside (another tab, another window), it is read again and the listeners are told as well.
//
// A function that changes something the user can regret returns how to take it back (`undo`, a function that
// returns whether it could): the screens hand it to the "Undo" notice (see ui.js). Undoing an application puts back
// that application only, wherever the rest of the list has got to in the meantime.

import { BOOT } from './boot.js';
import { createStore } from './store.js';
import { today } from './dates.js';
import * as model from './model.js';
import { readMemory } from './autosync.js';
import { parsePhrases, phrasesToStored } from './phrases.js';
import { applyReply, heardAt, inOrder } from './replies.js';

const { KEYS } = model;

let reportStatus = () => {};
export const store = createStore(BOOT, { onStatus: status => reportStatus(status) });

/** `listener({ conflict, failing, rejected })` now and whenever what the user must be told about saving changes. */
export function onStoreStatus(listener) {
  reportStatus = listener;
  listener(store.status());
}

const texts = list => (Array.isArray(list) ? list : []).filter(item => typeof item === 'string');

/** What the lists start with until the user changes them: the server's settings say it (all optional). */
export const defaults = {
  roles: texts(BOOT.ui?.default_roles),
  phrases: texts(BOOT.ui?.default_phrases),
  jobSites: model.startingJobSites(BOOT.ui?.default_job_sites),
  profile: model.profileFields(BOOT.profile?.fields),
  onlyEnglish: BOOT.ui?.english_only_default === true,
};

/** The user's CV, if the server has one to download: { name, url }. */
const savedCv = BOOT.profile?.cv;
export const cv = savedCv && typeof savedCv.url === 'string' && typeof savedCv.name === 'string'
  ? { name: savedCv.name, url: savedCv.url } : null;

export const data = {
  applications: [],
  roles: [],
  phrases: null,            // the phrases of Summary: [{id, text}], or null while none are saved (the starting ones show)
  jobSites: [],
  profile: [],
  settings: model.parseSettings(null),
  excluded: [],             // companies whose offers are not shown: [{name, since}]
  discarded: {},            // offers the user discarded: {offer id: day}
  visited: {},              // offers the user has seen (opened, or marked as seen): {offer id: day}
  onlyRoleMatches: false,   // offers: only those whose title is one of the target roles
  onlyEnglish: false,       // offers: only those written in English
  autoSync: readMemory(null),   // what the page made of the last automatic sync: { seen, at, ids } (see autosync.js)
};

// key → how what is saved under it gets into `data`
const READERS = {
  [KEYS.applications]: saved => { data.applications = model.parseApplications(saved); },
  [KEYS.roles]: saved => { data.roles = model.parseTexts(saved) ?? [...defaults.roles]; },
  [KEYS.phrases]: saved => { data.phrases = parsePhrases(saved); },
  [KEYS.jobSites]: saved => { data.jobSites = model.parseJobSites(saved) ?? defaults.jobSites.map(site => ({ ...site })); },
  [KEYS.profile]: saved => { data.profile = model.parseProfile(saved) ?? defaults.profile.map(field => ({ ...field })); },
  [KEYS.settings]: saved => { data.settings = model.parseSettings(saved); },
  [KEYS.excludedCompanies]: saved => { data.excluded = model.parseExcluded(saved); },
  [KEYS.discardedOffers]: saved => { data.discarded = model.parseDayMap(saved); },
  [KEYS.visitedOffers]: saved => { data.visited = model.parseDayMap(saved); },
  [KEYS.onlyRoleMatches]: saved => { data.onlyRoleMatches = saved === '1'; },
  // until it is touched, as the server's settings say
  [KEYS.onlyEnglish]: saved => { data.onlyEnglish = saved === null ? defaults.onlyEnglish : saved !== '0'; },
  [KEYS.autoSync]: saved => { data.autoSync = readMemory(saved); },
};

const listeners = new Set();

/** `listener(key)` after every change, with the key of the store that changed ("*": all of them). */
export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function changed(key) {
  for (const listener of [...listeners]) listener(key);
}

function read(key) {
  READERS[key](store.getItem(key));
}

/** Read everything from the store, and start listening to what changes outside this window. */
export function start() {
  for (const key of Object.keys(READERS)) read(key);
  store.subscribe(key => { if (READERS[key]) { read(key); changed(key); } });
}

function save(key, value) {
  store.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
  changed(key);
}

function moments() {
  return { now: new Date().toISOString(), today: today() };
}

// ---------- applications ----------

function saveApplications() {
  save(KEYS.applications, model.serializeApplications(data.applications));
}

export function findApplication(id) {
  return data.applications.find(application => application.id === id) || null;
}

/** The application that is already saved with the same posting as `link` (apart from the one with `exceptId`). */
export function duplicateOf(link, exceptId = null) {
  const key = model.linkKey(link);
  return data.applications.find(a => a.id !== exceptId && a.link && model.linkKey(a.link) === key) || null;
}

function putBack(before) {
  const index = data.applications.findIndex(a => a.id === before.id);
  if (index < 0) return false;
  data.applications[index] = model.cloneApplication(before);
  saveApplications();
  return true;
}

/** Add an application with what the form holds. Returns { application, undo }. */
export function addApplication(fields, status) {
  const application = model.newApplication(fields, status, moments());
  data.applications.push(application);
  saveApplications();
  return { application, undo: () => removeApplication(application.id) !== null };
}

/** Change an application with what the form holds. Returns { application, changed, undo }, or null if it is gone. */
export function updateApplication(id, fields, status) {
  const application = findApplication(id);
  if (!application) return null;
  const before = model.cloneApplication(application);
  if (!model.updateApplication(application, fields, status, moments())) return { application, changed: false, undo: null };
  saveApplications();
  return { application, changed: true, undo: () => putBack(before) };
}

/** Give an application another state. Returns { application, undo }, or null if it already had it. */
export function setStatus(id, status) {
  const application = findApplication(id);
  if (!application) return null;
  const before = model.cloneApplication(application), { now, today: day } = moments();
  if (!model.changeStatus(application, status, day)) return null;
  application.updatedAt = now;
  saveApplications();
  return { application, undo: () => putBack(before) };
}

/** The next step of an application has been done: it goes into its history (see model.completeNext). Returns
 *  { application, step, undo }, or null if it had none. */
export function completeNext(id) {
  const application = findApplication(id);
  if (!application?.next) return null;
  const before = model.cloneApplication(application), { now, today: day } = moments(), step = application.next;
  model.completeNext(application, day);
  application.updatedAt = now;
  saveApplications();
  return { application, step, undo: () => putBack(before) };
}

/** Bring the applications up to date with the replies found in the mail (see replies.js), in the order they were sent.
 *  `notes`: the note of a step "answer to pick a time", in the page's language and in every other (answerNote and
 *  answerNotes of applyReply). Returns { changes: [{ found, application, status, next, step }], undo }: `step` is the
 *  next step each change left (a later one may have taken it away), and undo is null when nothing changed. */
export function applyReplies(found, notes = {}) {
  const { now, today: day } = moments(), befores = new Map(), changes = [];
  for (const reply of inOrder(found)) {
    const application = findApplication(reply.application);
    if (!application) continue;
    const before = model.cloneApplication(application);
    const changed = applyReply(application, reply, { ...notes, now: Date.parse(now), today: day });
    if (!changed) continue;
    if (!befores.has(application.id)) befores.set(application.id, before);
    application.updatedAt = heardAt(application, reply, Date.parse(now));
    changes.push({ found: reply, application, ...changed, step: application.next });
  }
  if (!changes.length) return { changes, undo: null };
  saveApplications();
  return { changes, undo: () => [...befores.values()].map(putBack).every(Boolean) };
}

/** Delete an application. Returns { application, undo }, or null if it is not there. */
export function removeApplication(id) {
  const index = data.applications.findIndex(a => a.id === id);
  if (index < 0) return null;
  const [application] = data.applications.splice(index, 1);
  saveApplications();
  const undo = () => {
    if (findApplication(application.id)) return false;
    data.applications.splice(Math.min(index, data.applications.length), 0, model.cloneApplication(application));
    saveApplications();
    return true;
  };
  return { application, undo };
}

/** Note down the logo found for an application (or that none was found), and the day it was looked for. */
export function setLogo(id, logo, checkedOn) {
  const application = findApplication(id);
  if (!application) return;
  if (logo && !application.logo) application.logo = logo;
  application.logoCheckedOn = checkedOn;
  saveApplications();
}

/** The sources the user has given to applications so far, each once. */
export function sourcesUsed() {
  return [...new Set(data.applications.map(a => a.source.trim()).filter(Boolean))];
}

// ---------- the lists, the settings ----------

// Its undo takes back this change alone: what has been added, changed or removed since then stays
function setList(name, key, list) {
  const before = data[name];
  data[name] = list;
  save(key, key === KEYS.jobSites ? model.jobSitesToStored(list) : list);
  return () => {
    const back = model.undoneList(before, list, data[name]);
    if (JSON.stringify(back) === JSON.stringify(data[name])) return false;
    setList(name, key, back);
    return true;
  };
}

export function setRoles(roles) { return setList('roles', KEYS.roles, roles); }
export function setProfile(fields) { return setList('profile', KEYS.profile, fields); }
export function setJobSites(sites) { return setList('jobSites', KEYS.jobSites, sites); }

/** Save the phrases of Summary as they are now ([{id, text}]). Returns how to undo it: back to what was saved before,
 *  or to the starting phrases if nothing was. (Removing one is undone in its own way: see views/phrasecard.js.) */
export function setPhrases(phrases) {
  const before = data.phrases;
  data.phrases = phrases;
  save(KEYS.phrases, phrasesToStored(phrases));
  return () => {
    data.phrases = before;
    if (before) save(KEYS.phrases, phrasesToStored(before));
    else { store.removeItem(KEYS.phrases); changed(KEYS.phrases); }
    return true;
  };
}

/** The phrase the last visit to Summary started with, and noting the one this visit starts with. It is nothing any
 *  screen shows: nobody is told when it changes. */
export function lastPhraseShown() { return store.getItem(KEYS.phraseShown) || ''; }
export function rememberPhraseShown(id) { if (id && id !== lastPhraseShown()) store.setItem(KEYS.phraseShown, id); }

/** Change some of the settings: updateSettings({ theme: 'dark' }). */
export function updateSettings(patch) {
  data.settings = { ...data.settings, ...patch };
  save(KEYS.settings, model.settingsToStored(data.settings));
}

/** Do not show offers of this company any more. Returns how to undo it, or null if it was already excluded. */
export function excludeCompany(name) {
  if (model.isExcluded(name, data.excluded) || !model.companyKey(name)) return null;
  return setList('excluded', KEYS.excludedCompanies, [...data.excluded, { name: String(name).trim(), since: today() }]);
}

/** Show the offers of this company again. Returns how to undo it. */
export function allowCompany(name) {
  const key = model.companyKey(name);
  return setList('excluded', KEYS.excludedCompanies, data.excluded.filter(entry => model.companyKey(entry.name) !== key));
}

// ---------- what the offers screen keeps ----------

// How to give these offers back, in one of the maps of days, what they had `before`: the other ones are left alone
function putDaysBack(name, key, ids, before) {
  return () => {
    const back = { ...data[name] };
    for (const id of ids) { if (id in before) back[id] = before[id]; else delete back[id]; }
    data[name] = back;
    save(key, back);
    return true;
  };
}

/** Discard these offers (or, with `discarded` false, take them back). Returns how to undo it, which leaves alone what
 *  was discarded since. */
export function setDiscarded(ids, discarded) {
  const before = data.discarded, next = { ...before };
  for (const id of ids) { if (discarded) next[id] = today(); else delete next[id]; }
  data.discarded = next;
  save(KEYS.discardedOffers, next);
  return putDaysBack('discarded', KEYS.discardedOffers, ids, before);
}

/** Remember that these offers have been seen, opened or not (or, with `seen` false, forget it). Those of more than
 *  three months ago are forgotten on the way. Returns how to undo it, which leaves alone what was seen since. */
export function setSeen(ids, seen) {
  const before = data.visited, next = { ...before };
  for (const id of ids) { if (!seen) delete next[id]; else if (!(id in next)) next[id] = today(); }
  data.visited = model.pruneDayMap(next, today());
  save(KEYS.visitedOffers, data.visited);
  return putDaysBack('visited', KEYS.visitedOffers, ids, before);
}

/** Note what the page made of the last automatic sync: any of { seen, at, ids }. */
export function rememberAutoSync(patch) {
  const next = { ...data.autoSync, ...patch };
  if (JSON.stringify(next) === JSON.stringify(data.autoSync)) return;
  data.autoSync = next;
  save(KEYS.autoSync, next);
}

export function setOnlyRoleMatches(on) { data.onlyRoleMatches = !!on; save(KEYS.onlyRoleMatches, on ? '1' : '0'); }
export function setOnlyEnglish(on) { data.onlyEnglish = !!on; save(KEYS.onlyEnglish, on ? '1' : '0'); }

// ---------- everything at once ----------

/** What an export file holds: every saved text, as it is saved. */
export function exportData() {
  return model.buildExport(store.keys().map(key => [key, store.getItem(key)]), { created: new Date().toISOString(), version: BOOT.version });
}

/** Save what an import file holds ({key: text}, already checked by model.readImport) over what there is under
 *  those keys. Returns how to undo it. */
export function importData(keys) {
  const before = Object.fromEntries(Object.keys(keys).map(key => [key, store.getItem(key)]));
  const write = values => {
    for (const [key, value] of Object.entries(values)) { if (value === null) store.removeItem(key); else store.setItem(key, value); }
    for (const key of Object.keys(READERS)) read(key);
    changed('*');
  };
  write(keys);
  return () => { write(before); return true; };
}

// ---------- small things the screens ask ----------

const NAME_LABELS = ['nombre', 'name', 'first name', 'given name', 'vorname', 'nombre completo', 'full name', 'vollstandiger name'];

/** The user's first name, to greet them: taken from their own data if one of the fields is their name. */
export function firstName() {
  const field = NAME_LABELS.map(label => data.profile.find(f => model.normalize(f.label).trim() === label)).find(Boolean);
  return field ? field.value.trim().split(/\s+/)[0] : '';
}
