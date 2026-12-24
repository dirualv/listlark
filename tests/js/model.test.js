// What is saved and how: what was read must be written back exactly as it was.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/js/model.js';
import { defaultLayout } from '../../web/js/dashboard.js';

const MOMENT = { now: '2031-03-04T10:00:00.000Z', today: '2031-03-04' };

// An application as it is saved (invented)
const STORED = {
  id: 'a1', enlace: 'https://careers.example.com/jobs/1001', empresa: 'Acme Health', puesto: 'Staff Nurse', estado: 'entrevista',
  fecha: '2031-02-10', ubicacion: 'Lisboa', modalidad: 'Híbrido', fuente: 'LinkedIn', salario: '45–55k €', contacto: 'Sam Recruiter (ejemplo)',
  notas: 'Preguntar por el equipo.', logo: '', historial: [{ estado: 'aplicado', fecha: '2031-02-10' }, { estado: 'entrevista', fecha: '2031-02-16' }],
  creado: '2031-02-10T10:00:00Z', actualizado: '2031-02-16T10:00:00Z',
};

test('an application is read with English names', () => {
  const application = model.applicationFromStored(STORED);
  assert.deepEqual({ ...application, raw: undefined, history: application.history.map(({ status, date }) => ({ status, date })) }, {
    id: 'a1', link: 'https://careers.example.com/jobs/1001', company: 'Acme Health', role: 'Staff Nurse', status: 'interview',
    sentDate: '2031-02-10', location: 'Lisboa', workMode: 'hybrid', source: 'LinkedIn', salary: '45–55k €', contact: 'Sam Recruiter (ejemplo)',
    notes: 'Preguntar por el equipo.', logo: '', history: [{ status: 'applied', date: '2031-02-10' }, { status: 'interview', date: '2031-02-16' }],
    createdAt: '2031-02-10T10:00:00Z', updatedAt: '2031-02-16T10:00:00Z', logoCheckedOn: '', next: null, raw: undefined,
  });
});

test('what is read and written back is what was there, key by key and in the same order', () => {
  const samples = [
    STORED,
    { id: 'a2', empresa: 'Globex', estado: 'aplicado' },                                             // the least an application has
    { id: 'a3', empresa: 'Initech', estado: 'rechazado', modalidad: 'Remoto', fecha: '', historial: [], logoBuscado: '2031-01-02' },
    { id: 'a4', empresa: 'Umbrella', estado: 'oferta', modalidad: 'Presencial', from_a_newer_page: { x: [1, 2] }, historial: [{ estado: 'oferta', fecha: '2031-01-05', nota: 'algo más' }] },
    { id: 'a5', empresa: 'Hooli', estado: 'guardado', modalidad: 'Teletrabajo parcial', historial: [{ estado: 'guardado', fecha: '2031-03-01' }] },
    { id: 'a6', empresa: 'Wonka', estado: 'rechazado', historial: [{ estado: 'aplicado', fecha: '2030-01-01' }, { estado: 'something else', fecha: '2030-01-09' }, { estado: 'sin-respuesta', fecha: '2030-03-01' }] },
  ];
  for (const stored of samples) {
    const back = model.applicationToStored(model.applicationFromStored(stored));
    assert.deepEqual(back, stored);
    assert.equal(JSON.stringify(back), JSON.stringify(stored), 'same order too');
  }
  const saved = JSON.stringify(samples);
  assert.equal(model.serializeApplications(model.parseApplications(saved)), saved);
});

test('a state this page does not know counts as sent; in a history it stays as it was', () => {
  const read = estado => model.applicationFromStored({ id: 'x', empresa: 'Acme', estado }).status;
  assert.deepEqual(['guardado', 'aplicado', 'entrevista', 'oferta', 'rechazado'].map(read), model.STATUSES);
  assert.deepEqual([...model.STATUSES, 'whatever', undefined].map(read), [...model.STATUSES, 'applied', 'applied']);
  const odd = model.applicationFromStored({ id: 'x', empresa: 'Acme', estado: 'whatever', historial: [{ estado: 'something else', fecha: '2030-01-01' }, { estado: 'sin-respuesta', fecha: '2030-03-01' }] });
  assert.deepEqual(odd.history.map(step => step.status), ['something else', model.NO_REPLY]);
  assert.deepEqual(odd.history.map(step => model.stepStatus(step.status)), ['applied', model.NO_REPLY]);
  assert.equal(model.applicationToStored(odd).estado, 'aplicado', 'the state is saved as the one it counts as');
  assert.deepEqual(model.applicationToStored(odd).historial.map(step => step.estado), ['something else', 'sin-respuesta']);
});

test('a list that is not a list, or entries that are not applications, do not break anything', () => {
  for (const saved of [null, undefined, '', 'not json', '{"a":1}', '7', 'null']) assert.deepEqual(model.parseApplications(saved), []);
  const list = model.parseApplications(JSON.stringify([null, 7, 'text', [], { empresa: 'Acme', estado: 'aplicado' }, { id: 12, empresa: 'Globex' }]));
  assert.deepEqual(list.map(a => a.company), ['Acme', 'Globex']);
  assert.ok(list[0].id, 'an application without an id gets one');
  assert.equal(list[1].id, '12');
});

test('a new application', () => {
  const sent = model.newApplication({ company: '  Acme  ', role: 'Staff Nurse', sentDate: '', link: 'careers.example.com/1', whatever: 'x' }, 'applied', { ...MOMENT, id: 'n1' });
  assert.deepEqual({ ...sent, raw: undefined }, {
    id: 'n1', link: 'careers.example.com/1', company: 'Acme', role: 'Staff Nurse', location: '', workMode: '', source: '', salary: '', contact: '', notes: '', logo: '',
    sentDate: '2031-03-04', status: 'applied', history: [{ status: 'applied', date: '2031-03-04' }], createdAt: MOMENT.now, updatedAt: MOMENT.now, logoCheckedOn: '', next: null, raw: undefined,
  });
  const stored = model.applicationToStored(sent);
  assert.deepEqual(stored, {
    id: 'n1', logo: '', enlace: 'careers.example.com/1', empresa: 'Acme', puesto: 'Staff Nurse', estado: 'aplicado', fecha: '2031-03-04', ubicacion: '',
    modalidad: '', fuente: '', salario: '', contacto: '', notas: '', historial: [{ estado: 'aplicado', fecha: '2031-03-04' }], creado: MOMENT.now, actualizado: MOMENT.now,
  });
  assert.deepEqual(Object.keys(stored), ['id', 'logo', 'enlace', 'empresa', 'puesto', 'estado', 'fecha', 'ubicacion', 'modalidad', 'fuente', 'salario', 'contacto',
    'notas', 'historial', 'creado', 'actualizado'], 'every field, always in the same order');
  assert.deepEqual(model.applicationToStored(model.applicationFromStored(stored)), stored);
  const dated = model.newApplication({ company: 'Acme', sentDate: '2031-02-20' }, 'interview', MOMENT);
  assert.deepEqual([dated.sentDate, dated.history], ['2031-02-20', [{ status: 'interview', date: '2031-02-20' }]]);
  const saved = model.newApplication({ company: 'Acme', sentDate: '2031-02-20' }, 'saved', MOMENT);
  assert.deepEqual([saved.sentDate, saved.history, model.isSent(saved)], ['', [{ status: 'saved', date: '2031-03-04' }], false], 'saved for later: not sent, so no day');
  assert.equal(model.applicationToStored(saved).estado, 'guardado');
  assert.equal(model.newApplication({ company: 'Acme' }, 'nonsense', MOMENT).status, 'applied');
});

test('changing the state adds a step to the history, and sending it for the first time dates it', () => {
  const application = model.newApplication({ company: 'Acme' }, 'saved', MOMENT);
  assert.equal(model.changeStatus(application, 'saved', '2031-03-05'), false);
  assert.equal(model.changeStatus(application, 'nonsense', '2031-03-05'), false);
  assert.equal(model.changeStatus(application, 'applied', '2031-03-06'), true);
  assert.deepEqual([application.status, application.sentDate, model.isSent(application)], ['applied', '2031-03-06', true]);
  assert.equal(model.changeStatus(application, 'interview', '2031-03-20'), true);
  assert.equal(application.sentDate, '2031-03-06', 'the day it was sent does not move');
  assert.deepEqual(application.history, [{ status: 'saved', date: '2031-03-04' }, { status: 'applied', date: '2031-03-06' }, { status: 'interview', date: '2031-03-20' }]);
});

test('changing an application: only a real change marks it as updated', () => {
  const application = model.applicationFromStored(STORED);
  const same = { link: STORED.enlace, company: ' Acme Health ', role: 'Staff Nurse', sentDate: '2031-02-10', location: 'Lisboa', workMode: 'hybrid', source: 'LinkedIn',
    salary: '45–55k €', contact: 'Sam Recruiter (ejemplo)', notes: 'Preguntar por el equipo.', logo: '' };
  assert.equal(model.updateApplication(application, same, 'interview', MOMENT), false);
  assert.equal(application.updatedAt, STORED.actualizado);
  assert.deepEqual(model.applicationToStored(application), STORED);

  assert.equal(model.updateApplication(application, { ...same, notes: 'Segunda ronda el lunes.' }, 'interview', MOMENT), true);
  assert.deepEqual([application.notes, application.updatedAt, application.history.length], ['Segunda ronda el lunes.', MOMENT.now, 2]);

  assert.equal(model.updateApplication(application, { ...same, notes: 'Segunda ronda el lunes.' }, 'offer', { now: '2031-03-09T09:00:00.000Z', today: '2031-03-09' }), true);
  assert.deepEqual([application.status, application.updatedAt, application.history.at(-1)], ['offer', '2031-03-09T09:00:00.000Z', { status: 'offer', date: '2031-03-09' }]);
});

test('a logo found while the form was open is not wiped by the empty one of the form', () => {
  const application = model.applicationFromStored({ ...STORED, logo: 'https://cdn.example.com/acme.png' });
  model.updateApplication(application, { company: 'Acme Health', logo: '' }, 'interview', MOMENT);
  assert.equal(application.logo, 'https://cdn.example.com/acme.png');
});

test('links', () => {
  assert.equal(model.safeUrl(' example.com/jobs/1 '), 'https://example.com/jobs/1');
  assert.equal(model.safeUrl('http://example.com'), 'http://example.com');
  assert.equal(model.safeUrl('javascript:alert(1)'), 'https://javascript:alert(1)', 'whatever it is, it becomes a web address');
  assert.ok(model.isHttp('HTTPS://example.com') && !model.isHttp('ftp://example.com') && !model.isHttp('javascript:alert(1)') && !model.isHttp(null));
  for (const link of ['example.com', 'https://jobs.example.com/a/b?c=d#e', 'sub.example.co.uk:8080/x']) assert.ok(model.looksLikeLink(link), link);
  for (const text of ['', 'two words', 'nodots', 'Staff Nurse at Acme']) assert.ok(!model.looksLikeLink(text), text);
  assert.equal(model.linkedinJobId('https://www.linkedin.com/jobs/view/staff-nurse-at-acme-4000000001/?refId=x'), '4000000001');
  assert.equal(model.linkedinJobId('https://www.linkedin.com/jobs/search/?currentJobId=4000000002&x=1'), '4000000002');
  assert.equal(model.linkedinJobId('https://example.com/jobs/1'), null);
  const same = ['https://www.example.com/jobs/1001/', 'https://example.com/jobs/1001/apply', 'example.com/jobs/1001/application?utm_source=x', 'HTTPS://EXAMPLE.COM/jobs/1001'];
  assert.deepEqual([...new Set(same.map(model.linkKey))], ['example.com/jobs/1001']);
  assert.equal(model.linkKey('https://www.linkedin.com/jobs/view/4000000001'), model.linkKey('https://linkedin.com/jobs/view/staff-nurse-4000000001/?tracking=1'));
  assert.equal(model.linkKey('https://boards.example.io/acme?gh_jid=77&utm=1'), 'boards.example.io/acme?gh_jid=77');
  assert.notEqual(model.linkKey('https://example.com/jobs/1001'), model.linkKey('https://example.com/jobs/1002'));
  // sites that say which posting it is after the "?": two of them are not the same one
  for (const [one, other] of [['https://indeed.example/viewjob?jk=aaaa1111&from=mail', 'https://indeed.example/viewjob?jk=bbbb2222'],
    ['https://acme.example/careers?ashby_jid=1', 'https://acme.example/careers?ashby_jid=2'],
    ['https://acme.example/careersection/2/jobdetail.ftl?job=123&lang=en', 'https://acme.example/careersection/2/jobdetail.ftl?job=456'],
    ['https://career.example/career?company=acme&career_job_req_id=1', 'https://career.example/career?company=acme&career_job_req_id=2']]) {
    assert.notEqual(model.linkKey(one), model.linkKey(other));
  }
  assert.equal(model.linkKey('https://indeed.example/viewjob?jk=aaaa1111&from=mail'), model.linkKey('https://www.indeed.example/viewjob?utm=x&jk=AAAA1111'));
});

test('saving a form changes only what was changed in it, whatever has changed elsewhere since it was opened', () => {
  const opened = { company: 'Acme', role: 'Staff Nurse', notes: '' };
  assert.deepEqual(model.editedFields(opened, { ...opened, notes: 'Ask about the shifts' }), { notes: 'Ask about the shifts' });
  assert.deepEqual(model.editedFields(opened, opened), {});
  // an invitation arrived by mail while the card was open: the interview and its step stay
  const application = model.newApplication({ company: 'Acme' }, 'applied', MOMENT);
  model.changeStatus(application, 'interview', '2031-03-05');
  application.next = { kind: 'call', at: '2031-03-10T10:00', minutes: 30, note: '' };
  model.updateApplication(application, { notes: 'x' }, null, MOMENT);
  assert.deepEqual([application.status, application.next.at, application.notes], ['interview', '2031-03-10T10:00', 'x']);
});

test('taking back a change of a list leaves alone what has changed since', () => {
  const nurse = 'Staff Nurse', head = 'Head of Nursing', ward = 'Ward Manager';
  assert.deepEqual(model.undoneList([nurse, ward], [ward], [ward]), [nurse, ward], 'nothing else has changed: as it was');
  assert.deepEqual(model.undoneList([nurse, ward], [ward], [ward, head]), [nurse, ward, head], 'a removed one comes back to its place, and one added since stays');
  assert.deepEqual(model.undoneList([nurse], [nurse, ward], [nurse, ward, head]), [nurse, head], 'an added one goes, and one added since stays');
  assert.deepEqual(model.undoneList([nurse, ward], [ward, nurse], [ward, nurse]), [nurse, ward], 'a change of order');
  assert.deepEqual(model.undoneList([nurse, ward], [ward], [nurse, ward]), [nurse, ward], 'back already: it is not there twice');
  const phone = { label: 'Phone', value: '1' }, mail = { label: 'E-mail', value: 'a@example.com' }, corrected = { ...mail, value: 'b@example.com' };
  assert.deepEqual(model.undoneList([phone, mail], [mail], [corrected]), [phone, corrected]);
});

test('a logo is only asked of a public site, over https', () => {
  for (const url of ['https://cdn.example.com/logo.png', 'HTTPS://logos.example.org/a.svg']) assert.ok(model.publicLogo(url), url);
  for (const url of ['http://cdn.example.com/logo.png', 'https://localhost/logo.png', 'https://printer/logo.png', 'https://192.168.1.1/logo.png', 'https://127.0.0.1/x.png',
    'https://[::1]/x.png', 'https://nas.local/x.png', 'https://router.lan/x.png', 'https://intranet.internal/x.png', 'https://box.home.arpa/x.png', 'https://app.localhost/x.png',
    'data:image/png;base64,AAAA', 'javascript:alert(1)', '//cdn.example.com/x.png', '', null, undefined]) assert.ok(!model.publicLogo(url), String(url));
});

test('texts are compared without case or accents', () => {
  assert.equal(model.normalize('  Diseñadora SÉNIOR '), '  disenadora senior ');
  assert.equal(model.companyKey(' Açme-Health, S.L. '), 'acmehealthsl');
  assert.ok(model.sameText(' Staff   Nurse', 'staff nurse') && !model.sameText('Staff Nurse', 'Staff Nurses'));
  assert.ok(model.isExcluded('ACME health', [{ name: 'Acme Health', since: '' }]));
  assert.ok(!model.isExcluded('Acme', [{ name: 'Acme Health', since: '' }]) && !model.isExcluded('', [{ name: 'Acme', since: '' }]));
});

test('a role joins the list under a name a sync can search for, and only once', () => {
  const problem = typed => model.checkRole(typed, ['Staff Nurse']).problem;
  assert.deepEqual(model.checkRole('  Legal   Counsel ', ['Staff Nurse']), { role: 'Legal Counsel', problem: '' });
  assert.deepEqual(model.checkRole('  ', []), { role: '', problem: 'unsearchable' });
  assert.equal(problem('staff  NURSE'), 'repeated');
  assert.equal(problem('y'.repeat(60)), '');
  assert.equal(problem('Gesundheits- und Krankenpfleger für die Intensivstation in Teilzeit'), 'unsearchable', 'more than 60 characters');
  for (const typed of ['x', '&&', '...']) assert.equal(problem(typed), 'unsearchable', typed);
  for (const typed of ['C++', 'R&D', 'Ñu', '看護師', '3D']) assert.equal(problem(typed), '', typed);
});

test('the marks of gender of an advert are no part of the name of a job', () => {
  for (const [written, name] of [['Pflegefachkraft (m/w/d)', 'Pflegefachkraft'], ['Pflegefachkraft - m|w|divers', 'Pflegefachkraft'], ['Pflegefachkraft (gn)', 'Pflegefachkraft'],
    ['Staff Nurse (all genders), Night Shift', 'Staff Nurse, Night Shift'], ['Infirmier H/F', 'Infirmier'], ['INFIRMIER/ÈRE', 'INFIRMIER'], ['Infirmier(e) de nuit', 'Infirmier de nuit'],
    ['Enfermeros/as', 'Enfermeros'], ['Contable/A', 'Contable'], ['Lehrer:in', 'Lehrer'], ['Lehrer*innen', 'Lehrer'], ['Angestellte/r', 'Angestellte']]) assert.equal(model.withoutGender(written), name);
  for (const name of ['H/W Engineer', 'I/O Specialist', 'C/C++ Developer', 'Sales/e-commerce Manager', 'Camarero y/o Cocinero', 'Nurse/Midwife', 'Linux/OS Engineer', 'SAS/R PROGRAMMER', '']) assert.equal(model.withoutGender(name), name);
});

test('the other lists: what is saved, or nothing at all when it cannot be read', () => {
  assert.deepEqual(model.parseTexts('["Staff Nurse", 7, null, {"a":1}, "Legal Counsel"]'), ['Staff Nurse', '7', 'Legal Counsel']);
  assert.deepEqual(model.parseTexts('[]'), [], 'an empty list is a list: the user removed everything');
  for (const saved of [null, 'x', '{"a":1}', '"text"']) assert.equal(model.parseTexts(saved), null, 'nothing valid saved: the starting list applies');

  const sites = [{ nombre: 'Example Jobs', url: 'https://jobs.example.com/' }, { nombre: 'Sin dirección', url: ' ' }, 'x', { url: 'https://bolsa.example.org/' }];
  assert.deepEqual(model.parseJobSites(JSON.stringify(sites)), [{ name: 'Example Jobs', url: 'https://jobs.example.com/' }, { name: '', url: 'https://bolsa.example.org/' }]);
  assert.equal(model.parseJobSites('nothing'), null);
  assert.deepEqual(model.startingJobSites([{ name: 'Example Jobs', url: 'https://jobs.example.com/' }, { name: 'No address' }, 7]), [{ name: 'Example Jobs', url: 'https://jobs.example.com/' }]);
  assert.deepEqual(model.startingJobSites(undefined), []);
  assert.deepEqual(model.jobSitesToStored([{ name: 'Example Jobs', url: 'https://jobs.example.com/' }]), [{ nombre: 'Example Jobs', url: 'https://jobs.example.com/' }]);
  assert.deepEqual(model.cleanJobSite('', 'www.jobs.example.com/search'), { name: 'jobs.example.com', url: 'https://www.jobs.example.com/search' });
  assert.deepEqual(model.cleanJobSite(' Mi bolsa ', 'https://bolsa.example.org'), { name: 'Mi bolsa', url: 'https://bolsa.example.org' });

  assert.deepEqual(model.parseDayMap('{"linkedin:1": "2031-03-01", "x": 7}'), { 'linkedin:1': '2031-03-01' });
  for (const saved of [null, '[]', 'x']) assert.deepEqual(model.parseDayMap(saved), {});
  assert.deepEqual(model.pruneDayMap({ old: '2030-11-01', edge: '2030-12-04', recent: '2031-03-01', odd: 'x' }, '2031-03-04'), { edge: '2030-12-04', recent: '2031-03-01', odd: 'x' });

  assert.deepEqual(model.parseExcluded('[{"name": " Globex ", "since": "2031-03-01"}, "Initech", {"name": ""}, {"name": "Hooli", "since": "ayer"}, 7]'),
    [{ name: 'Globex', since: '2031-03-01' }, { name: 'Initech', since: '' }, { name: 'Hooli', since: '' }]);
  assert.deepEqual(model.parseExcluded('x'), []);

  assert.deepEqual(model.parseProfile('[{"label": "E-mail", "value": "alex@example.com"}, {"label": "Web", "value": "https://example.com/", "display": "example.com"}, {"label": "", "value": "x"}, {"label": "Vacío"}]'),
    [{ label: 'E-mail', value: 'alex@example.com' }, { label: 'Web', value: 'https://example.com/', display: 'example.com' }]);
  assert.equal(model.parseProfile(null), null);
  assert.deepEqual([model.parseFlag('1'), model.parseFlag('0'), model.parseFlag(null), model.parseFlag('yes')], [true, false, null, null]);
});

test('settings: what is saved, and the defaults for the rest', () => {
  assert.deepEqual(model.parseSettings(null), { language: '', theme: 'auto', weeklyGoal: 5, dashboard: defaultLayout(), raw: {} });
  assert.deepEqual({ ...model.parseSettings('{"language": "de", "theme": "dark", "weekly_goal": 8}'), raw: 0 }, { language: 'de', theme: 'dark', weeklyGoal: 8, dashboard: defaultLayout(), raw: 0 });
  for (const goal of [0, -3, 2.5, 100, '7 or so', null, true]) assert.equal(model.parseSettings(JSON.stringify({ weekly_goal: goal })).weeklyGoal, 5, String(goal));
  assert.equal(model.parseSettings('{"theme": "pink", "language": 7}').theme, 'auto');
  assert.equal(model.parseSettings('{"theme": "pink", "language": 7}').language, '');
  const settings = model.parseSettings('{"theme": "light", "of_a_later_version": [1]}');
  assert.deepEqual(model.settingsToStored({ ...settings, weeklyGoal: 3 }), { theme: 'light', of_a_later_version: [1], language: '', weekly_goal: 3, dashboard: defaultLayout() }, 'what this page does not know is kept');
});

test('everything goes out to a file, except the copies that can be asked for again', () => {
  const file = model.buildExport([
    ['tracking-roles-objetivo-v1', '["Staff Nurse"]'], ['tracking-aplicaciones-v1', '[]'], ['tracking-cache-anything-v2', '{}'],
    ['tracking-ofertas-descartadas-v1', '{"x":"2031-03-01"}'],
    ['tracking-excluded-companies-v1', '[{"name":"Globex","since":""}]'], ['Not a key', 'x'], ['tracking-nothing', null],
  ], { created: MOMENT.now, version: '0.1.0' });
  assert.deepEqual(file, { format: 'listlark-export-v1', created: MOMENT.now, app_version: '0.1.0', keys: {
    'tracking-aplicaciones-v1': '[]', 'tracking-excluded-companies-v1': '[{"name":"Globex","since":""}]',
    'tracking-ofertas-descartadas-v1': '{"x":"2031-03-01"}', 'tracking-roles-objetivo-v1': '["Staff Nurse"]' } });
  assert.deepEqual(model.readImport(JSON.stringify(file)), { keys: file.keys, skipped: [] }, 'and it comes back as it went');
});

test('what cannot be read in a file is left out and said; a file that is something else is refused whole', () => {
  const read = model.readImport(JSON.stringify({ format: 'listlark-export-v1', keys: {
    'tracking-aplicaciones-v1': '{"not": "a list"}', 'tracking-roles-objetivo-v1': 'not json', 'tracking-motivation-v1': '["Keep going"]', 'tracking-settings-v1': '[]',
    'tracking-ofertas-solo-ingles-v1': '1', 'tracking-ofertas-solo-coinciden-v1': 'maybe', 'tracking-cache-anything': '{}',
    'tracking-of-an-extension-v1': 'free text', 'Tracking-Bad': 'x', 'tracking-numero': 7 } }));
  assert.deepEqual(read.keys, { 'tracking-motivation-v1': '["Keep going"]', 'tracking-ofertas-solo-ingles-v1': '1', 'tracking-of-an-extension-v1': 'free text' });
  assert.deepEqual(read.skipped.sort(), ['Tracking-Bad', 'tracking-aplicaciones-v1', 'tracking-numero', 'tracking-ofertas-solo-coinciden-v1', 'tracking-roles-objetivo-v1', 'tracking-settings-v1']);
  for (const content of ['', 'not json', '[]', '{}', '{"keys": []}', '{"other": {}}', '"text"', 'null']) assert.equal(model.readImport(content), null, content);
});

test('the keys are the ones the server takes', () => {
  for (const key of Object.values(model.KEYS)) assert.match(key, model.KEY_PATTERN);
  assert.equal(model.KEYS.applications, 'tracking-aplicaciones-v1');
  assert.equal(new Set(Object.values(model.KEYS)).size, Object.keys(model.KEYS).length);
});

test('the next step is kept under "next", and nothing is added to an application without one', () => {
  const step = { kind: 'interview', at: '2031-03-10T10:00', minutes: 60, note: 'Segunda ronda' };
  const stored = { ...STORED, next: step };
  const application = model.applicationFromStored(stored);
  assert.deepEqual(application.next, step);
  const back = model.applicationToStored(application);
  assert.deepEqual(back, stored);
  assert.equal(JSON.stringify(back), JSON.stringify(stored), 'same order too');
  assert.equal(model.applicationFromStored(STORED).next, null);
  assert.equal('next' in model.applicationToStored(model.applicationFromStored(STORED)), false);
  // a step of a newer page is written back as it was while it does not change; one that cannot be read is left alone
  const newer = { ...STORED, next: { kind: 'assessment', at: '2031-03-10', note: '', room: 'B2' } };
  assert.deepEqual(model.applicationToStored(model.applicationFromStored(newer)), newer);
  const unreadable = { ...STORED, next: { at: 'next Tuesday' } };
  assert.deepEqual(model.applicationToStored(model.applicationFromStored(unreadable)), unreadable);
});

test('a step is set, changed and taken away with the form, and that counts as a change', () => {
  const application = model.applicationFromStored(STORED);
  const same = { company: 'Acme Health', role: 'Staff Nurse', link: STORED.enlace, sentDate: '2031-02-10', location: 'Lisboa', workMode: 'hybrid', source: 'LinkedIn',
    salary: '45–55k €', contact: 'Sam Recruiter (ejemplo)', notes: 'Preguntar por el equipo.', logo: '' };
  const step = { kind: 'call', at: '2031-03-10T09:30', minutes: 30, note: '' };
  assert.equal(model.updateApplication(application, { ...same, next: step }, 'interview', MOMENT), true);
  assert.deepEqual([application.next, application.updatedAt], [step, MOMENT.now]);
  assert.deepEqual(model.applicationToStored(application).next, { kind: 'call', at: '2031-03-10T09:30', minutes: 30, note: '' });
  assert.equal(model.updateApplication(application, { ...same, next: { ...step } }, 'interview', { now: 'later', today: MOMENT.today }), false, 'the same step: no change');
  assert.equal(model.updateApplication(application, same, 'interview', { now: 'later', today: MOMENT.today }), false, 'a form that does not say: the step stays');
  assert.deepEqual(application.next, step);
  assert.equal(model.updateApplication(application, { ...same, next: null }, 'interview', MOMENT), true);
  assert.equal(application.next, null);
  assert.equal('next' in model.applicationToStored(application), false, 'taken away from what is stored');
  const fresh = model.newApplication({ company: 'Globex', next: { kind: 'test', at: '2031-03-12' } }, 'interview', { ...MOMENT, id: 'n2' });
  assert.deepEqual(model.applicationToStored(fresh).next, { kind: 'test', at: '2031-03-12', note: '' });
});

test('an export keeps the next steps, and they come back with the import', () => {
  const list = [{ ...STORED, next: { kind: 'interview', at: '2031-03-10T10:00', minutes: 45, note: 'Llevar el portfolio' } }, { id: 'a2', empresa: 'Globex', estado: 'aplicado' }];
  const file = model.buildExport([[model.KEYS.applications, JSON.stringify(list)], [model.KEYS.autoSync, '{"seen":"2031-03-04T08:00:00Z","at":"","ids":[]}']],
    { created: MOMENT.now, version: '0.1.0' });
  assert.deepEqual(Object.keys(file.keys), [model.KEYS.applications], 'what the page makes of the automatic sync is not part of an export');
  const read = model.readImport(JSON.stringify(file));
  const back = model.parseApplications(read.keys[model.KEYS.applications]);
  assert.deepEqual(back.map(application => application.next), [{ kind: 'interview', at: '2031-03-10T10:00', minutes: 45, note: 'Llevar el portfolio' }, null]);
});
