// Summary: the job sites where offers are looked for, each with its logo, to open one of them or all at once (a part
// of views/summary.js, which calls mount() and paint()). Which sites, and what each one opens, is in jobsites.js; each
// opens in a new tab, and a logo that does not load gives way to the site's initial.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { BOOT } from '../boot.js';
import { getSources } from '../api.js';
import { maxAgeHours, sitesToShow as sitesFrom } from '../jobsites.js';
import { logo } from '../parts.js';
import { settingsMaxAge } from '../serversettings.js';
import { ageChoice } from '../settingsmodel.js';
import { data } from '../state.js';
import { $, icon, toast } from '../ui.js';
import { openSettings } from './settings.js';

// What each kind of site opens, as the card says it
const KIND_NAMES = { linkedin: 'sites.kind.linkedin', google: 'sites.kind.google', home: 'sites.kind.home', own: 'sites.kind.own' };
const SOURCES_AGAIN_AFTER = 60 * 1000;      // what is searched is asked for again at most this often

let card = null;
let sources = null;         // what GET /api/v1/sources said, or null while it has not answered
let askedAt = 0;
let drawn = '';

/** Once, when the page starts. */
export function mount() {
  card = $('#sum-sites');
  card.addEventListener('click', click);
}

/** Summary is drawn: the card follows what is searched and the user's own list. */
export function paint() {
  if (Date.now() - askedAt > SOURCES_AGAIN_AFTER) {
    askedAt = Date.now();
    getSources().then(found => { sources = found; draw(); }, () => { draw(); });
  }
  draw();
}

const sitesToShow = () => sitesFrom(sources, data.roles, data.jobSites);

// ---------- drawing ----------

function tile(site) {
  return html`<a class="site" href="${site.url}" target="_blank" rel="noopener noreferrer" title="${t('sites.open.one', { site: site.name })}">
    ${logo(site.name, site.icon)}
    <span class="site-t"><b>${site.name}</b><small>${t(KIND_NAMES[site.kind])}</small></span></a>`;
}

function draw() {
  if (!card) return;
  const sites = sitesToShow(), { unit, count } = ageChoice(maxAgeHours(sources || { max_age_hours: settingsMaxAge() ?? BOOT.settings?.max_age_hours }));
  const key = JSON.stringify([sites, unit, count, sources === null, language()]);
  if (key === drawn) return;
  drawn = key;
  const head = html`<div class="card-h"><h2>${t('sites.title')}</h2><p>${t(unit === 'days' ? 'sites.sub_days' : 'sites.sub', { count })}</p>
    ${sites.length > 1 ? html`<button type="button" class="link" data-open-all title="${t('sites.open_all.title')}">${icon('ext')}<span>${t('sites.open_all')}</span></button>` : ''}</div>`;
  const body = sites.length
    ? html`<div class="sites">${sites.map(tile)}</div><p class="sites-foot"><button type="button" class="go-link" data-own-sites>${t('sites.own')}</button></p>`
    : html`<div class="empty"><b>${t('sites.empty.title')}</b>${t('sites.empty.text')} <button type="button" class="go-link" data-own-sites>${t('sites.own')}</button></div>`;
  render(card, html`${head}${sources === null && !sites.length ? '' : body}`);
}

// ---------- what the user does ----------

// Every site in its own tab. Not with "noopener" (the browser would not say which ones it blocked): each new tab
// loses its link back to this page as soon as it is open
function openAll() {
  const blocked = sitesToShow().filter(site => {
    const tab = window.open(site.url, '_blank');
    if (tab) tab.opener = null;
    return !tab;
  });
  if (blocked.length) toast(t('jobsites.blocked', { count: blocked.length, sites: format.list(blocked.map(site => site.name)) }));
}

function click(event) {
  if (event.target.closest('[data-open-all]')) openAll();
  else if (event.target.closest('[data-own-sites]')) openSettings('set-sites');
}
