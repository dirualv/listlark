// What the page asks the server, against a pretend fetch: the neutral routes, how their errors come back, and what
// reading a posting gives the form of an application. Addresses and companies are invented.
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { setLanguage } from '../../web/js/i18n.js';
import * as api from '../../web/js/api.js';

setLanguage('es', 'es');
const realFetch = globalThis.fetch;
after(() => { globalThis.fetch = realFetch; });

// fetch answers with what `answers` says for each "METHOD path", and notes down every request
function pretend(answers) {
  const asked = [];
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || 'GET';
    asked.push({ method, path, headers: options.headers || {}, body: options.body ? JSON.parse(options.body) : null });
    const answer = answers[`${method} ${path}`];
    if (answer === 'down') throw new TypeError('no server');
    if (!answer) return { ok: false, status: 404, json: async () => ({ error: { code: 'not_found', params: {} } }) };
    const [status, body] = answer;
    return { ok: status >= 200 && status < 300, status, json: async () => { if (body === undefined) throw new SyntaxError('not JSON'); return body; } };
  };
  return asked;
}

test('every request goes to the neutral routes and says it comes from the page', async () => {
  const asked = pretend({
    'GET /api/v1/sync': [200, { state: 'idle' }], 'GET /api/v1/offers': [200, { offers: [] }], 'GET /api/v1/sources': [200, { sources: {} }],
    'GET /api/v1/scoring': [200, { state: 'idle' }], 'POST /api/v1/scoring': [202, { state: 'scoring' }], 'POST /api/v1/apify-token': [200, { ok: true }],
  });
  assert.deepEqual(await api.getSyncStatus(), { state: 'idle' });
  await api.getOffers(); await api.getSources(); await api.getScoring(); await api.startScoring(); await api.saveApifyToken('tok');
  assert.deepEqual(asked.map(request => `${request.method} ${request.path}`), ['GET /api/v1/sync', 'GET /api/v1/offers', 'GET /api/v1/sources',
    'GET /api/v1/scoring', 'POST /api/v1/scoring', 'POST /api/v1/apify-token']);
  assert.ok(asked.every(request => request.headers['X-Listlark-Request'] === '1'));
  assert.deepEqual(asked.at(-1).body, { token: 'tok' });
});

test('an error comes back with its code, its details and its sentence', async () => {
  pretend({ 'POST /api/v1/apify-token': [422, { error: { code: 'apify_token_format', params: {} } }], 'GET /api/x/demo': [500, { error: 'Algo ha fallado' }], 'GET /api/v1/offers': [502, undefined] });
  await assert.rejects(api.saveApifyToken('x'), error => error instanceof api.ApiError && error.kind === 'http' && error.status === 422
    && error.code === 'apify_token_format' && error.message === 'Eso no parece una clave de Apify (empiezan por apify_api_)');
  await assert.rejects(api.request('/api/x/demo'), error => error.code === '' && error.message === 'Algo ha fallado', 'a sentence, as private extensions answer, is kept');
  await assert.rejects(api.getOffers(), error => error.status === 502 && error.message === '' && error.code === '');
  pretend({ 'GET /api/v1/sync': 'down' });
  await assert.rejects(api.getSyncStatus(), error => error instanceof api.ApiError && error.kind === 'network');
});

test('a sync already running is followed instead of started; no roles is an error', async () => {
  const running = { state: 'syncing', started_at: '2031-03-04T10:00:00+01:00', progress: null, error: null, needs_apify_token: false };
  const asked = pretend({ 'POST /api/v1/sync': [409, { error: { code: 'sync_already_running', params: {} }, status: running }] });
  assert.deepEqual(await api.startSync(['Staff Nurse'], 'es'), running);
  assert.deepEqual(asked[0].body, { roles: ['Staff Nurse'], language: 'es' });
  pretend({ 'POST /api/v1/sync': [202, { ...running, started_at: null }] });
  assert.equal((await api.startSync(['Staff Nurse'])).state, 'syncing');
  pretend({ 'POST /api/v1/sync': [409, { error: { code: 'store_conflict', params: {} } }] });
  await assert.rejects(api.startSync(['x']), error => error.status === 409, 'another refusal is not taken for a running sync');
  pretend({ 'POST /api/v1/sync': [400, { error: { code: 'no_roles', params: {} } }] });
  await assert.rejects(api.startSync([]), error => error.code === 'no_roles');
});

test('the mailbox: which alerts have arrived already', async () => {
  const asked = pretend({ 'POST /api/v1/mail-account': [200, { ok: true, sites: { linkedin: { mails: 2, offers: 7 } } }] });
  assert.deepEqual(await api.saveMailAccount('a', 'b'), { linkedin: { mails: 2, offers: 7 } });
  assert.deepEqual(asked[0].body, { account: 'a', password: 'b' });
  pretend({ 'POST /api/v1/mail-account': [200, { ok: true }] });
  assert.deepEqual(await api.saveMailAccount('a', 'b'), {});
});

test('a posting read for the form: its fields with the names and the values the form keeps', async () => {
  const asked = pretend({
    'POST /api/v1/read-posting': [200, { origin: 'job_data', data: {
      company: 'Acme Health', title: 'Staff Nurse', location: 'Lisbon', work_mode: 'hybrid', logo: 'https://jobs.example.com/logo.png',
      salary: { min: 41000, max: 57000, currency: 'EUR', period: 'YEAR' }, source: 'company_site', link: '' } }],
  });
  assert.deepEqual(await api.readPosting('https://jobs.example.com/42'), {
    company: 'Acme Health', role: 'Staff Nurse', location: 'Lisbon', workMode: 'hybrid', salary: '41–57 k €', source: 'Web de la empresa',
    logo: 'https://jobs.example.com/logo.png',
  });
  assert.deepEqual(asked[0], { method: 'POST', path: '/api/v1/read-posting', headers: { 'X-Listlark-Request': '1', 'Content-Type': 'application/json' }, body: { url: 'https://jobs.example.com/42' } });
  pretend({ 'POST /api/v1/read-posting': [200, { data: { title: 'Nurse', work_mode: 'teletrabajo', salary: { text: 'Competitivo' }, source: 'LinkedIn' } }] });
  assert.deepEqual(await api.readPosting('x'), { role: 'Nurse', salary: 'Competitivo', source: 'LinkedIn' }, 'a work mode the form does not have is left out');
});

test('a posting that cannot be read still tells its source, and whether to try another day', async () => {
  pretend({ 'POST /api/v1/read-posting': [422, { error: { code: 'http_error', params: { status: 503 } }, data: { company: '', title: '', location: '', work_mode: '', salary: null, logo: '', source: 'LinkedIn', link: '' } }] });
  await assert.rejects(api.readPosting('https://www.linkedin.com/jobs/view/1/'), error => error.message === 'La web respondió con error 503'
    && JSON.stringify(error.fields) === JSON.stringify({ source: 'LinkedIn' }) && error.retryLater === false);
  for (const [answer, later] of [[[422, { error: { code: 'rate_limited', params: {} }, data: {} }], true], ['down', true],
    [[403, { error: { code: 'forbidden', params: {} } }], true], [[500, { error: { code: 'reader_unexpected', params: { detail: 'boom' } } }], false]]) {
    pretend({ 'POST /api/v1/read-posting': answer });
    await assert.rejects(api.readPosting('https://jobs.example.com/1'), error => error.retryLater === later, JSON.stringify(answer));
  }
  pretend({});      // a server without the route: Listlark has been updated, and the one running is still older
  await assert.rejects(api.readPosting('https://jobs.example.com/1'), error => error.status === 404 && error.retryLater === true);
});

test('whatever asks the AI to write sends the language of the page', async () => {
  const asked = pretend({
    'POST /api/v1/scoring': [202, { state: 'idle' }], 'POST /api/v1/profile/generate': [200, { profile: {} }], 'POST /api/v1/searches/propose': [200, { roles: [] }],
    'POST /api/v1/assessment/estimate': [200, { offers: 1 }], 'POST /api/v1/assessment/start': [202, { outcome: 'started' }], 'POST /api/v1/assessment/again': [202, { outcome: 'nothing' }],
    'POST /api/v1/ai/engine/test': [200, { ok: true }], 'PUT /api/v1/ai/engine': [200, { engine: 'codex' }], 'GET /api/v1/meters?language=de': [200, { criteria: [] }],
    'POST /api/v1/sync': [202, { state: 'syncing' }], 'POST /api/v1/replies/read': [202, { outcome: 'started' }], 'PUT /api/v1/meters?language=de': [200, { criteria: [] }],
  });
  await api.startScoring('de'); await api.generateProfile('de'); await api.proposeSearches(['Staff Nurse'], 'de');
  await api.estimateAssessment(null, 'de'); await api.startAssessment('language', 'tok', 'de'); await api.assessAgain('outdated', 'de');
  await api.testEngine('de'); await api.saveEngine({ engine: 'codex' }, 'de'); await api.getMeters('de');
  assert.deepEqual(asked.map(request => request.body), [
    { language: 'de' }, { language: 'de' }, { current_roles: ['Staff Nurse'], language: 'de' },
    { scope: 'pending', language: 'de' }, { scope: 'language', confirm: 'tok', language: 'de' }, { scope: 'outdated', language: 'de' },
    { language: 'de' }, { engine: 'codex', language: 'de' }, null,
  ]);
  assert.deepEqual(asked.slice(-2).map(request => `${request.method} ${request.path}`), ['PUT /api/v1/ai/engine', 'GET /api/v1/meters?language=de']);
  // a sync too: the meters, and the replies of employers, come after it unasked
  await api.startSync(['Staff Nurse'], 'de'); await api.readRepliesNow('de'); await api.saveMeters({ enabled: true }, 'de');
  assert.deepEqual(asked.slice(-3).map(request => request.body), [{ roles: ['Staff Nurse'], language: 'de' }, { language: 'de' }, { enabled: true }]);
  const withoutToken = pretend({ 'POST /api/v1/assessment/start': [202, {}] });
  await api.startAssessment(null, '', 'es');
  assert.deepEqual(withoutToken[0].body, { scope: 'pending', language: 'es' }, 'no confirmation is sent without an estimate');
});

test('the sample notice goes with the language of the page, and where there is none the refusal says so', async () => {
  const asked = pretend({ 'POST /api/v1/schedule/notice-test': [200, { sent: true, channel: 'system' }] });
  assert.deepEqual(await api.testNotice('de'), { sent: true, channel: 'system' });
  assert.deepEqual(asked, [{ method: 'POST', path: '/api/v1/schedule/notice-test', headers: { 'X-Listlark-Request': '1', 'Content-Type': 'application/json' }, body: { language: 'de' } }]);
  pretend({ 'POST /api/v1/schedule/notice-test': [409, { error: { code: 'notifications_unavailable', params: {} }, sent: false, channel: 'none' }] });
  await assert.rejects(api.testNotice('es'), error => error.status === 409 && error.code === 'notifications_unavailable'
    && error.data.channel === 'none' && error.message === 'Este ordenador no puede mostrar avisos de Listlark');
});

test('how Listlark starts is asked, changed and ended on its own route', async () => {
  const now = { available: true, enabled: true, can_quit: true };
  const asked = pretend({ 'GET /api/v1/service': [200, { ...now, enabled: false }], 'PUT /api/v1/service': [200, now], 'POST /api/v1/service/quit': [202, { outcome: 'stopping' }] });
  assert.equal((await api.getService()).enabled, false);
  assert.deepEqual(await api.changeService(true), now);
  await api.quitServer();
  assert.deepEqual(asked.map(({ method, body }) => [method, body]), [['GET', null], ['PUT', { enabled: true }], ['POST', {}]]);
});

test('a batch paid per use that must be confirmed (again) comes back with its new estimate', async () => {
  const estimate = { offers: 3, companies: 1, cost: 0.12, token: 'new' };
  pretend({ 'POST /api/v1/assessment/start': [409, { error: { code: 'ai_estimate_changed', params: {} }, estimate }] });
  await assert.rejects(api.startAssessment('pending', 'old', 'es'), error => error.status === 409 && error.code === 'ai_estimate_changed'
    && JSON.stringify(error.data.estimate) === JSON.stringify(estimate) && error.message === 'Lo que hay que valorar ha cambiado desde la estimación: revisa la nueva');
});

test('the CV goes as the file itself, with its type and its name in a header; the key is only ever written', async () => {
  const asked = [];
  globalThis.fetch = async (path, options = {}) => {
    asked.push({ path, method: options.method || 'GET', headers: options.headers, body: options.body });
    return { ok: true, status: 200, json: async () => ({ cv: { name: 'x' }, pdf_library: { installed: false } }) };
  };
  const file = new File(['Ana Example, nurse'], 'Mi CV (2031).txt', { type: '' });
  await api.uploadCv(file);
  assert.equal(asked[0].path, '/api/v1/cv');
  assert.equal(asked[0].method, 'PUT');
  assert.equal(asked[0].body, file, 'the body is the file, not JSON');
  assert.deepEqual(asked[0].headers, { 'X-Listlark-Request': '1', 'Content-Type': 'text/plain', 'X-Listlark-Filename': 'Mi%20CV%20(2031).txt' });
  await api.saveCvText('Ana Example'); await api.deleteCv(); await api.forgetEngineKey(); await api.saveProfile({ headline: 'Nurse' }); await api.acceptSearches([{ name: 'Nurse', other_names: ['RN'] }]);
  assert.deepEqual(asked.slice(1).map(request => `${request.method} ${request.path} ${request.body ?? ''}`), [
    'PUT /api/v1/cv/text {"text":"Ana Example"}', 'DELETE /api/v1/cv ', 'DELETE /api/v1/ai/engine/key ',
    'PUT /api/v1/profile {"profile":{"headline":"Nurse"}}', 'POST /api/v1/searches/accept {"roles":[{"name":"Nurse","other_names":["RN"]}]}',
  ]);
});
