// What the page knows about the AI, as data: engines and their names, the services of a compatible engine, what was
// used, the CV as a file, the profile as its form edits it, the personal criteria, the meters the list shows and what
// has gone out of date. Every service, person and model is invented or a public name.
import test from 'node:test';
import assert from 'node:assert/strict';
import { setLanguage } from '../../web/js/i18n.js';
import * as ai from '../../web/js/ai.js';

setLanguage('es', 'es');

const PRESETS = { openai: 'https://api.openai.com/v1', gemini: 'https://generativelanguage.googleapis.com/v1beta/openai', openrouter: 'https://openrouter.ai/api/v1', ollama: 'http://127.0.0.1:11434/v1', lm_studio: 'http://127.0.0.1:1234/v1' };
const settings = (engine, base_url = null) => ({ engine, base_url, presets: PRESETS });

test('the five choices are the four engines, OpenAI apart from any other compatible service', () => {
  assert.equal(ai.choiceOf(settings(null)), '');
  assert.equal(ai.choiceOf(settings('claude_code')), 'claude_code');
  assert.equal(ai.choiceOf(settings('anthropic')), 'anthropic');
  assert.equal(ai.choiceOf(settings('openai_compatible', 'https://api.openai.com/v1/')), 'openai', 'the same address, however it is written');
  assert.equal(ai.choiceOf(settings('openai_compatible', 'http://127.0.0.1:11434/v1')), 'compatible');
  assert.equal(ai.choiceOf(settings('openai_compatible', 'https://llm.example.com/v1')), 'compatible');
  assert.equal(ai.choiceOf(settings('skynet')), '', 'an engine the page does not know is no choice');
  assert.equal(ai.presetOf('HTTP://127.0.0.1:11434/v1/', PRESETS), 'ollama');
  assert.equal(ai.presetOf('', PRESETS), '');
});

test('the command that installs Claude Code is the one of this system', async t => {
  const real = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  t.after(() => { if (real) Object.defineProperty(globalThis, 'navigator', real); else delete globalThis.navigator; });
  for (const [system, command] of [['Macintosh; Intel Mac OS X 10_15_7', 'curl -fsSL https://claude.ai/install.sh | bash'], ['X11; Linux x86_64', 'curl -fsSL https://claude.ai/install.sh | bash'],
    ['Windows NT 10.0; Win64; x64', 'irm https://claude.ai/install.ps1 | iex']]) {
    Object.defineProperty(globalThis, 'navigator', { value: { userAgent: `Mozilla/5.0 (${system})` }, configurable: true });
    const { COMMANDS } = await import(`../../web/js/ai.js?${encodeURIComponent(system)}`);
    assert.equal(COMMANDS.claude_code.install, command, system);
  }
});

test('what a choice sends: a compatible service starts on this computer, and without the model of another address', () => {
  assert.deepEqual(ai.choiceRequest('codex', settings('anthropic')), { engine: 'codex' });
  assert.deepEqual(ai.choiceRequest('openai', settings('anthropic')), { engine: 'openai_compatible', base_url: PRESETS.openai, model: null });
  assert.deepEqual(ai.choiceRequest('compatible', settings('anthropic')), { engine: 'openai_compatible', base_url: PRESETS.ollama, model: null });
  assert.deepEqual(ai.choiceRequest('compatible', settings('openai_compatible', 'https://llm.example.com/v1')),
    { engine: 'openai_compatible', base_url: 'https://llm.example.com/v1' }, 'the service it was on, with its model');
  assert.deepEqual(ai.choiceRequest('compatible', settings('anthropic', 'https://llm.example.com/v1')),
    { engine: 'openai_compatible', base_url: 'https://llm.example.com/v1' }, 'back from another engine too');
  assert.deepEqual(ai.choiceRequest('compatible', settings('openai_compatible', PRESETS.openai)), { engine: 'openai_compatible', base_url: PRESETS.ollama, model: null });
  assert.deepEqual(ai.addressRequest(PRESETS.gemini, settings('openai_compatible', PRESETS.ollama)), { base_url: PRESETS.gemini, model: null });
  assert.deepEqual(ai.addressRequest(PRESETS.ollama + '/', settings('openai_compatible', PRESETS.ollama)), { base_url: PRESETS.ollama + '/' });
});

test('undoing a choice brings a compatible service back with its address, its model and the prices typed for it', () => {
  const before = { ...settings('openai_compatible', PRESETS.openrouter), engines: [{ kind: 'openai_compatible', chosen_model: 'small-model' }], prices: { custom: { input: 0.05, output: 0.2 } } };
  const service = { engine: 'openai_compatible', base_url: PRESETS.openrouter, model: 'small-model', prices: { input: 0.05, output: 0.2 } };
  assert.deepEqual(ai.undoRequests('openai', before), [service]);
  assert.deepEqual(ai.undoRequests('openai', { ...before, engine: 'anthropic' }), [service, { engine: 'anthropic' }], 'also when it was not the one in use');
  assert.deepEqual(ai.undoRequests('codex', before), [{ engine: 'openai_compatible' }], 'it had not lost anything');
  assert.deepEqual(ai.undoRequests('compatible', settings(null)), [{ engine: 'openai_compatible', base_url: null, model: null, prices: null }, { engine: null }], 'none was chosen');
});

test('an engine is called by its name; a compatible one by its service, or else by its host', () => {
  assert.equal(ai.engineName('claude_code'), 'Claude Code');
  assert.equal(ai.engineName('codex'), 'Codex');
  assert.equal(ai.engineName('anthropic'), 'Anthropic');
  assert.equal(ai.engineName('openai_compatible', null), 'Servicio compatible', 'nothing known of it');
  ai.rememberEngine(settings('openai_compatible', PRESETS.ollama));
  assert.equal(ai.engineName('openai_compatible'), 'Ollama', 'the service of the settings');
  assert.equal(ai.engineName('openai_compatible', 'https://llm.example.com:8443/v1'), 'llm.example.com:8443');
  assert.equal(ai.chosenName(settings('openai_compatible', PRESETS.openrouter)), 'OpenRouter');
  assert.equal(ai.chosenName(settings(null)), '');
});

test('an engine that is set up without a key may still lack one: only the connection test can tell', () => {
  const ready = (kind, needs_key, key_source = null) => ({ ...settings(kind), ready: true, key_source, engines: [{ kind, needs_key }] });
  assert.equal(ai.mayLackKey(ready('anthropic', true)), true, 'unless there is a sign-in, which the server cannot see');
  assert.equal(ai.mayLackKey(ready('openai_compatible', true)), true, 'a service of one’s own may need none');
  assert.equal(ai.mayLackKey(ready('anthropic', true, 'environment')), false);
  assert.equal(ai.mayLackKey(ready('openai_compatible', true, 'saved')), false);
  assert.equal(ai.mayLackKey(ready('claude_code', false)), false);
  assert.equal(ai.mayLackKey({ ...ready('anthropic', true), ready: false }), false, 'what is missing is said by its problem');
});

test('the models to choose from: the default first, standing for "none chosen"', () => {
  assert.deepEqual(ai.modelChoices({ models: ['opus', 'sonnet'] }), [{ value: '', model: 'opus', isDefault: true }, { value: 'sonnet', model: 'sonnet', isDefault: false }]);
  assert.deepEqual(ai.modelChoices({ models: [] }), [], 'any name goes: it is typed');
  assert.equal(ai.engineSummary({ engines: [{ kind: 'codex', installed: false }] }, 'codex').installed, false);
  assert.equal(ai.engineSummary({}, 'codex'), null);
});

test('what was used in a month: by engine and in all, with a cost only where a price was known', () => {
  const usage = { currency: 'USD', months: { '2031-03': {
    'anthropic:claude-haiku-5-5': { input_tokens: 1000, output_tokens: 500, cache_read_tokens: 2000, cache_write_tokens: 0, searches: 3, requests: 4, cost: 0.25 },
    'claude_code:opus': { input_tokens: 9000, output_tokens: 1000, cache_read_tokens: 0, cache_write_tokens: 0, searches: 0, requests: 10 },
  }, '2031-02': { 'codex': { requests: 1, input_tokens: 5 } } } };
  const { lines, total } = ai.monthUsage(usage, '2031-03');
  assert.deepEqual(lines.map(line => [line.kind, line.model, line.requests, line.tokens, line.cost, line.priced]),
    [['claude_code', 'opus', 10, 10000, null, false], ['anthropic', 'claude-haiku-5-5', 4, 3500, 0.25, true]]);
  assert.deepEqual(total, { requests: 14, tokens: 13500, searches: 3, cost: 0.25, priced: false });
  assert.deepEqual(ai.monthUsage(usage, '2031-04'), { lines: [], total: { requests: 0, tokens: 0, searches: 0, cost: null, priced: true } });
  assert.deepEqual(ai.monthUsage(null, '2031-03').lines, []);
  assert.equal(ai.monthOf(new Date(2031, 2, 4)), '2031-03');
});

test('a CV is sent as a PDF, a Word document or a text, whatever the browser says of it', () => {
  assert.equal(ai.cvContentType('cv.pdf', 'application/pdf'), 'application/pdf');
  assert.equal(ai.cvContentType('CV.DOCX', ''), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document');
  assert.equal(ai.cvContentType('notes.md', ''), 'text/markdown');
  assert.equal(ai.cvContentType('cv.txt', 'text/plain; charset=utf-8'), 'text/plain');
  assert.equal(ai.cvContentType('cv.doc', 'application/msword'), '', 'the old Word format is not read');
  assert.equal(ai.cvContentType('photo.png', 'image/png'), '');
});

test('the profile as its form holds it: lists one per line, empty entries left out, the level and the years checked', () => {
  const read = ai.readProfile({ headline: 'Paediatric nurse', skills: ['Triage', 7], experience: [{ role: 'Nurse', organisation: 'Example Hospital', extra: 'x' }, 'no'], seniority: 'guru', years_experience: 8 });
  assert.equal(read.headline, 'Paediatric nurse');
  assert.deepEqual(read.skills, ['Triage']);
  assert.deepEqual(read.experience, [{ role: 'Nurse', organisation: 'Example Hospital', period: '', summary: '' }]);
  assert.equal(read.seniority, '');
  assert.equal(read.years_experience, 8);
  assert.deepEqual(ai.readProfile(null).languages, []);
  assert.deepEqual(ai.linesOf(' Triage \n\n triage\nPatient   care\n'), ['Triage', 'Patient care'], 'each once, whatever its case');
  const sent = ai.profileFromForm({ headline: '  Nurse   lead ', summary: 'A', notes: ' line one\nline two ', skills: 'Triage\nCare', sectors: '', wants: '', avoids: '', locations: 'Porto',
    experience: [{ role: ' Nurse ', organisation: '', period: '', summary: '' }, { role: '', organisation: '', period: '', summary: '' }],
    languages: [{ language: 'Portuguese', level: 'native' }], seniority: 'senior', years_experience: '' });
  assert.equal(sent.headline, 'Nurse lead');
  assert.equal(sent.notes, 'line one\nline two', 'the notes keep their lines');
  assert.deepEqual(sent.experience, [{ role: 'Nurse', organisation: '', period: '', summary: '' }]);
  assert.deepEqual(sent.locations, ['Porto']);
  assert.equal(sent.years_experience, null);
  assert.equal(ai.profileProblem(sent), null);
});

test('what the server would refuse of a profile is found before it is sent', () => {
  const base = ai.profileFromForm({ seniority: '', years_experience: '' });
  assert.deepEqual(ai.profileProblem({ ...base, headline: 'x'.repeat(201) }), { field: 'headline', kind: 'length', max: 200 });
  assert.deepEqual(ai.profileProblem({ ...base, sectors: Array.from({ length: 16 }, (_, i) => `Sector ${i}`) }), { field: 'sectors', kind: 'count', max: 15 });
  assert.deepEqual(ai.profileProblem({ ...base, skills: ['ok', 'y'.repeat(81)] }), { field: 'skills[1]', kind: 'length', max: 80 });
  assert.deepEqual(ai.profileProblem({ ...base, experience: [{ role: 'r', organisation: 'o', period: 'p'.repeat(61), summary: '' }] }), { field: 'experience[0].period', kind: 'length', max: 60 });
  assert.deepEqual(ai.profileProblem({ ...base, years_experience: 71 }), { field: 'years_experience', kind: 'years', max: 70 });
  assert.deepEqual(ai.profileProblem({ ...base, years_experience: 2.5 }), { field: 'years_experience', kind: 'years', max: 70 });
});

test('a criterion: from a template or blank, switched off, and only sent once it has a name and a description', () => {
  const template = { id: 'work_life_balance', name: 'Equilibrio con la vida personal', description: 'Horarios razonables.' };
  assert.deepEqual(ai.newCriterion(template), { id: null, name: template.name, description: template.description, enabled: false, visible: true, template: 'work_life_balance' });
  assert.deepEqual(ai.newCriterion(), { id: null, name: '', description: '', enabled: false, visible: true });
  assert.equal(ai.criterionReady(ai.newCriterion()), false);
  assert.equal(ai.criterionReady({ name: 'x'.repeat(61), description: 'd' }), false);
  const kept = { id: 'growth', name: ' Room   to grow ', description: ' What I can learn. ', enabled: true, visible: false };
  assert.deepEqual(ai.criteriaToSend([kept, ai.newCriterion(), ai.newCriterion(template)]), [
    { id: 'growth', name: 'Room to grow', description: 'What I can learn.', enabled: true, visible: false },
    { id: null, name: template.name, description: template.description, enabled: false, visible: true, template: 'work_life_balance' },
  ], 'the draft stays out');
});

const offer = (id, extra = {}) => ({ id, location_fit: 'yes', ...extra });

test('the list shows the meters that are visible, and a column for the first criterion that has something to show', () => {
  assert.deepEqual(ai.shownMeters(null), { fit: true, reputation: true, salary: true, criteria: [], criterion: null }, 'while the meters are not known');
  const meters = { meters: { fit: { visible: false }, reputation: { visible: true } }, criteria: [
    { id: 'off_empty', name: 'Off', enabled: false, visible: true },
    { id: 'hidden', name: 'Hidden', enabled: true, visible: false },
    { id: 'off_with_results', name: 'Old', enabled: false, visible: true },
    { id: 'on', name: 'On', enabled: true, visible: true },
  ] };
  const shown = ai.shownMeters(meters, [offer('a', { criteria: { off_with_results: { score: 40 } } })]);
  assert.equal(shown.fit, false);
  assert.equal(shown.reputation, true);
  assert.equal(shown.salary, true, 'a server that does not know the meter hides nothing');
  assert.equal(ai.shownMeters({ meters: { salary: { visible: false } } }).salary, false);
  assert.deepEqual(shown.criteria.map(c => c.id), ['off_with_results', 'on']);
  assert.equal(shown.criterion.id, 'off_with_results');
});

test('what a criterion said of an offer', () => {
  const said = { score: 72, level: 'high', explanation: 'Sobre todo personas.', outdated: ['language'], assessed_at: '2031-03-04T10:00:00+01:00', language: 'en' };
  assert.deepEqual(ai.criterionResult(offer('a', { criteria: { calm: said } }), { id: 'calm' }), { ...said, level: 2 });
  assert.equal(ai.criterionResult(offer('b', { criteria: { calm: said } }), { id: 'other' }), null);
  assert.equal(ai.criterionResult(offer('c'), { id: 'calm' }), null);
  assert.deepEqual([60, 59, 35, 34].map(score => ai.criterionResult(offer('d', { criteria: { x: { score, level: null } } }), { id: 'x' }).level), [2, 1, 1, 0], 'without its level, by its figure');
});
