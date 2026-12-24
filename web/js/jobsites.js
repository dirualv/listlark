// The job sites where offers are looked for, as Summary shows them (views/sitescard.js draws them): which ones, and
// what each one opens.
//
// They come from what Listlark searches (GET /api/v1/sources: the sources that can run, the sites Google looks on, the
// place of LinkedIn, the sites whose alerts arrive by mail, the job boards read directly) and from the user's own list
// (Settings › Sources). Each one opens a search of the user's roles published within the allowed age: LinkedIn, its
// own job search; a site Google looks on (or a job board read directly), a Google search limited to it; a site that
// only sends alerts by mail, its page of offers; one of the user's own, its address as written. Nothing is asked of
// any site from here. The logos are each site's own icon, which the browser loads from that site.

import { isHttp, withoutGender } from './model.js';

// The job sites known by name: where their icon is (not always where browsers look for it), and the addresses that
// are theirs
const BRANDS = [
  { id: 'linkedin', name: 'LinkedIn', icon: "https://www.linkedin.com/favicon.ico", hosts: ["linkedin.com"], home: 'https://www.linkedin.com/jobs/' },
  { id: 'ashby', name: 'Ashby', icon: "https://www.ashbyhq.com/favicon.png", hosts: ["ashbyhq.com"] },
  { id: 'greenhouse', name: 'Greenhouse', icon: "https://job-boards.greenhouse.io/favicon.ico", hosts: ["greenhouse.io", "greenhouse.com"] },
  { id: 'lever', name: 'Lever', icon: "https://jobs.lever.co/favicon.ico", hosts: ["lever.co"] },
  { id: 'workable', name: 'Workable', icon: "https://www.workable.com/favicon.ico", hosts: ["workable.com"] },
  { id: 'rippling', name: 'Rippling', icon: "https://www.rippling.com/favicons/favicon-96x96.png", hosts: ["rippling.com"] },
  { id: 'personio', name: 'Personio', icon: "https://www.personio.com/favicon.ico", hosts: ["personio.com", "personio.de"] },
  { id: 'recruitee', name: 'Recruitee', icon: "https://recruitee.com/favicon.ico", hosts: ["recruitee.com"] },
  { id: 'wellfound', name: 'Wellfound', icon: "https://wellfound.com/favicon.ico", hosts: ["wellfound.com"], home: 'https://wellfound.com/jobs' },
  { id: 'joppy', name: 'Joppy', icon: "https://www.joppy.me/favicon.ico", hosts: ["joppy.me"], home: 'https://www.joppy.me/' },
];
// The job boards Listlark reads directly, and the alerts that arrive by mail, by the name the server gives them
const BOARD_HOSTS = { ashby: "jobs.ashbyhq.com", greenhouse: "job-boards.greenhouse.io", recruitee: "recruitee.com", lever: "jobs.lever.co" };

const hostOf = address => { try { return new URL(/^https?:\/\//i.test(address) ? address : `https://${address}`).hostname.toLowerCase(); } catch { return ''; } };
const iconOf = host => (host ? `https://${host}/favicon.ico` : '');
const brandOf = host => BRANDS.find(brand => brand.hosts.some(own => host === own || host.endsWith(`.${own}`)));

/** The allowed age of an offer, in hours, as GET /api/v1/sources says it (while it has not said, a week: what the server
 *  starts with). */
export function maxAgeHours(found) {
  const value = Number(found?.max_age_hours);
  return Number.isFinite(value) && value > 0 ? value : 24 * 7;
}

const quoted = roles => roles.map(role => `"${withoutGender(role)}"`).join(' OR ');

function googleSearch(hosts, roles, found) {
  const sitePart = hosts.map(host => `site:${host}`).join(' OR ');
  const rolePart = roles.length ? `(${quoted(roles.map(role => role.toLowerCase()))})` : '';
  // Google only reads the first 32 words: the site and the roles go first, the places after them
  const query = [hosts.length > 1 ? `(${sitePart})` : sitePart, rolePart, found?.sources?.google_apify?.location_terms || '']
    .filter(Boolean).join(' ');
  const hours = maxAgeHours(found), age = hours <= 24 ? 'd' : hours <= 24 * 7 ? 'w' : hours <= 24 * 31 ? 'm' : 'y';
  return `https://www.google.com/search?q=${encodeURIComponent(query)}&tbs=qdr:${age}`;
}

function linkedinSearch(roles, found) {
  const place = found?.sources?.linkedin_apify?.location || '';
  const parts = [roles.length ? `keywords=${encodeURIComponent(quoted(roles))}` : '', place ? `location=${encodeURIComponent(place)}` : '',
    `f_TPR=r${Math.round(maxAgeHours(found) * 3600)}`];
  return `https://www.linkedin.com/jobs/search/?${parts.filter(Boolean).join('&')}`;
}

/** Every site to show, without repeating one: [{ key, name, url, icon (its address), kind }], from what GET
 *  /api/v1/sources said (`found`, null while it has not answered), the user's roles and their own list of sites. */
export function sitesToShow(found, roles = [], own = []) {
  const on = name => found?.sources?.[name]?.available === true;
  const shown = new Map();
  const add = (key, site) => { if (!shown.has(key)) shown.set(key, { key, ...site }); };
  const googled = new Map();          // brand (or host) → the hosts Google looks on of it
  if (on('linkedin_apify') || (on('email_alerts') && found.sources.email_alerts.sites?.includes('linkedin'))) {
    add('linkedin', { name: 'LinkedIn', url: linkedinSearch(roles, found), icon: BRANDS[0].icon, kind: 'linkedin' });
  }
  const google = on('google_apify') ? found.sources.google_apify.sites || [] : [];
  const boards = on('boards') ? Object.keys(found.sources.boards.companies || {}).map(name => BOARD_HOSTS[name]).filter(Boolean) : [];
  for (const address of [...google, ...boards]) {
    const host = hostOf(address), brand = brandOf(host), key = brand?.id || host;
    if (!host || key === 'linkedin') continue;
    googled.set(key, [...new Set([...(googled.get(key) || []), address.replace(/^https?:\/\//i, '')])]);
  }
  for (const [key, hosts] of googled) {
    const brand = BRANDS.find(b => b.id === key);
    add(key, { name: brand?.name || key, url: googleSearch(hosts, roles, found), icon: brand?.icon || iconOf(hostOf(hosts[0])), kind: 'google' });
  }
  for (const name of on('email_alerts') ? found.sources.email_alerts.sites || [] : []) {
    const brand = BRANDS.find(b => b.id === name);
    if (brand?.home) add(brand.id, { name: brand.name, url: brand.home, icon: brand.icon, kind: 'home' });
  }
  for (const site of own || []) {
    if (!isHttp(site.url)) continue;
    const host = hostOf(site.url), brand = brandOf(host);
    // the front page of a site already in the card is not shown twice (a search of the user's own, with its query, is)
    if (brand && shown.has(brand.id) && !new URL(site.url).search) continue;
    add(`own:${site.url}`, { name: site.name || brand?.name || host.replace(/^www\./, ''), url: site.url, icon: brand?.icon || iconOf(host), kind: 'own' });
  }
  return [...shown.values()];
}
