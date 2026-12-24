// The settings the server keeps, as the page knows them now: the part that came with the page (`search`, `setup`
// and `schedule` of the starting data) and, once asked for, everything GET /api/v1/settings says (see
// settingsmodel.js for the shape). The settings page and the welcome guide change them with saveServerSettings();
// the Offers screen reads from here the minimum salary, what to do with the offers that say no salary and how old an
// offer may be; main.js reads whether the welcome guide is to be shown; feed.js looks at the automatic sync with
// refreshSchedule().
//
// listener() is told after every change, whoever made it.

import { BOOT } from './boot.js';
import { getSettings, saveSettings } from './api.js';
import { readSettings } from './settingsmodel.js';

export const server = {
  settings: readSettings({ search: BOOT.settings?.search, setup: BOOT.settings?.setup, schedule: BOOT.settings?.schedule }),
  loaded: false,        // the whole of them has been asked for (the page starts with only a part)
};

const listeners = new Set();

/** listener() after every change of the settings. */
export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function told() {
  for (const listener of [...listeners]) {
    try { listener(); } catch (error) { console.error(error); }
  }
}

function keep(payload) {
  server.settings = readSettings(payload);
  server.loaded = true;
  told();
  return server.settings;
}

/** Ask the server how the automatic sync is now (its last run, the next one): only that part is taken, and the
 *  listeners are told only if it has changed. Returns it; throws the ApiError if it cannot be asked. */
export async function refreshSchedule() {
  const schedule = readSettings(await getSettings()).schedule;
  if (JSON.stringify(schedule) !== JSON.stringify(server.settings.schedule)) {
    server.settings = { ...server.settings, schedule };
    told();
  }
  return schedule;
}

/** Ask the server for its settings. Throws the ApiError if it cannot be asked. */
export async function loadSettings() {
  return keep(await getSettings());
}

/** Change any part of the settings. Returns them as they are now; throws the ApiError if they were refused, and
 *  then nothing was written. */
export async function saveServerSettings(patch) {
  return keep(await saveSettings(patch));
}

/** The minimum salary ({ amount, currency, period }) and what is done with the offers that say none. */
export function salaryRules() {
  return { minSalary: server.settings.search.min_salary, withoutSalary: server.settings.search.without_salary };
}

/** How old an offer may be, in hours, as the settings say it now; null if they do not say. */
export function settingsMaxAge() {
  return server.settings.search.max_age_hours;
}

/** The server says the welcome guide is to be shown: never set up, and nothing done yet. */
export function showWelcome() {
  return server.settings.setup.show_welcome;
}
