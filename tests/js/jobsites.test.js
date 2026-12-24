// The job sites of Summary: which ones are shown, from what Listlark searches and the user's own list, and what each
// one opens. Every role, place and site of the user here is invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import { maxAgeHours, sitesToShow } from '../../web/js/jobsites.js';

const ready = extra => ({ enabled: true, available: true, missing: null, ...extra });
const off = extra => ({ enabled: false, available: false, missing: null, ...extra });
const found = (sources, hours = 24) => ({ max_age_hours: hours, excluded_companies: [], sources });
const ALL = found({
  boards: ready({ companies: { ashby: 10, greenhouse: 20, recruitee: 3 } }),
  google_apify: ready({ sites: ['jobs.ashbyhq.com', 'boards.greenhouse.io', 'job-boards.greenhouse.io', 'jobs.lever.co', 'careers.example.org'], location_terms: '(lyon OR france)' }),
  linkedin_apify: ready({ location: 'France' }),
  email_alerts: ready({ sites: ['linkedin', 'wellfound', 'joppy'] }),
});
const ROLES = ['Head of Pastry', 'Bakery Manager'];
const query = url => new URL(url).searchParams;

test('every site Listlark searches is shown once, by its name, with what it opens', () => {
  const sites = sitesToShow(ALL, ROLES, []);
  assert.deepEqual(sites.map(site => [site.key, site.name, site.kind]), [
    ['linkedin', 'LinkedIn', 'linkedin'],
    ['ashby', 'Ashby', 'google'],
    ['greenhouse', 'Greenhouse', 'google'],
    ['lever', 'Lever', 'google'],
    ['careers.example.org', 'careers.example.org', 'google'],
    ['recruitee', 'Recruitee', 'google'],
    ['wellfound', 'Wellfound', 'home'],
    ['joppy', 'Joppy', 'home'],
  ]);
  for (const site of sites) {
    assert.match(site.url, /^https:\/\//);
    assert.match(site.icon, /^https:\/\/[^/]+\//, `${site.name} has the address of its icon`);
  }
});

test('LinkedIn opens its own search of the roles, in the place of the settings, within the allowed age', () => {
  const linkedin = sitesToShow(ALL, ROLES, []).find(site => site.key === 'linkedin');
  const asked = query(linkedin.url);
  assert.equal(new URL(linkedin.url).origin + new URL(linkedin.url).pathname, 'https://www.linkedin.com/jobs/search/');
  assert.equal(asked.get('keywords'), '"Head of Pastry" OR "Bakery Manager"');
  assert.equal(asked.get('location'), 'France');
  assert.equal(asked.get('f_TPR'), 'r86400');
  assert.equal(query(sitesToShow(found(ALL.sources, 72), ROLES, []).find(site => site.key === 'linkedin').url).get('f_TPR'), 'r259200');
});

test('a site Google looks on opens a Google search limited to it: every address of the same site in one search', () => {
  const sites = sitesToShow(ALL, ROLES, []);
  const greenhouse = query(sites.find(site => site.key === 'greenhouse').url);
  assert.equal(greenhouse.get('q'), '(site:boards.greenhouse.io OR site:job-boards.greenhouse.io) ("head of pastry" OR "bakery manager") (lyon OR france)');
  assert.equal(greenhouse.get('tbs'), 'qdr:d');
  assert.equal(query(sites.find(site => site.key === 'ashby').url).get('q'), 'site:jobs.ashbyhq.com ("head of pastry" OR "bakery manager") (lyon OR france)');
  // a job board read directly that Google does not look on is searched the same way
  assert.match(query(sites.find(site => site.key === 'recruitee').url).get('q'), /^site:recruitee\.com /);
  // a longer allowed age is a longer Google range
  assert.equal(query(sitesToShow(found(ALL.sources, 24 * 5), ROLES, []).find(site => site.key === 'lever').url).get('tbs'), 'qdr:w');
});

test('a role is searched without the marks of gender it was copied with', () => {
  const sites = sitesToShow(ALL, ['Pflegefachkraft (m/w/d)', 'Enfermero/a'], []);
  assert.equal(query(sites.find(site => site.key === 'linkedin').url).get('keywords'), '"Pflegefachkraft" OR "Enfermero"');
  assert.equal(query(sites.find(site => site.key === 'lever').url).get('q'), 'site:jobs.lever.co ("pflegefachkraft" OR "enfermero") (lyon OR france)');
});

test('without roles, the searches go on without them', () => {
  const sites = sitesToShow(ALL, [], []);
  assert.equal(query(sites.find(site => site.key === 'linkedin').url).get('keywords'), null);
  assert.equal(query(sites.find(site => site.key === 'lever').url).get('q'), 'site:jobs.lever.co (lyon OR france)');
});

test('only sources that can run count: switched off, or lacking what they need, they show nothing', () => {
  const none = found({
    boards: off({ companies: { ashby: 10 } }),
    google_apify: { ...ready({ sites: ['jobs.lever.co'] }), available: false, missing: 'apify_token' },
    linkedin_apify: off({ location: 'France' }),
    email_alerts: off({ sites: ['linkedin', 'wellfound'] }),
  });
  assert.deepEqual(sitesToShow(none, ROLES, []), []);
  // while the server has not answered, only the user's own sites
  assert.deepEqual(sitesToShow(null, ROLES, [{ name: 'Bakers Board', url: 'https://jobs.example.net/bakery' }]).map(site => site.name), ['Bakers Board']);
  // the alerts by mail of LinkedIn bring LinkedIn even when its search is off
  const alerts = found({ email_alerts: ready({ sites: ['linkedin'] }) });
  assert.deepEqual(sitesToShow(alerts, ROLES, []).map(site => site.kind), ['linkedin']);
});

test("the user's own sites come last, as written; the front page of a site already shown is not repeated", () => {
  const own = [
    { name: 'LinkedIn Jobs', url: 'https://www.linkedin.com/jobs/' },
    { name: 'Bakers Board', url: 'https://jobs.example.net/bakery' },
    { name: 'My saved search', url: 'https://www.linkedin.com/jobs/search/?keywords=croissant' },
    { name: 'Wellfound', url: 'https://wellfound.com/jobs' },
    { name: 'Not an address', url: 'javascript:alert(1)' },
    { name: '', url: 'https://www.example.com/careers' },
  ];
  const sites = sitesToShow(ALL, ROLES, own).filter(site => site.kind === 'own');
  assert.deepEqual(sites.map(site => [site.name, site.url]), [
    ['Bakers Board', 'https://jobs.example.net/bakery'],
    ['My saved search', 'https://www.linkedin.com/jobs/search/?keywords=croissant'],
    ['example.com', 'https://www.example.com/careers'],
  ]);
  assert.equal(sites[0].icon, 'https://jobs.example.net/favicon.ico');
  assert.equal(sites[1].icon, sitesToShow(ALL, ROLES, []).find(site => site.key === 'linkedin').icon);
  // with nothing searched, the front pages are the user's sites
  assert.equal(sitesToShow(found({}), ROLES, own).length, 5);
});

test('the allowed age is what the server says, a week otherwise', () => {
  assert.equal(maxAgeHours(found({}, 48)), 48);
  for (const odd of [null, {}, { max_age_hours: 0 }, { max_age_hours: 'x' }, { max_age_hours: -3 }]) assert.equal(maxAgeHours(odd), 168);
});
