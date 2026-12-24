// What the server says went wrong, in words: every code it can send has a sentence, with its details in it.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { setLanguage } from '../../web/js/i18n.js';
import { KNOWN_CODES, errorText } from '../../web/js/errors.js';

setLanguage('es', 'es');

// The codes the neutral API can answer with, as its own tests list them (tests/test_api_v1.py)
function serverCodes() {
  const source = readFileSync(join(import.meta.dirname, '..', 'test_api_v1.py'), 'utf8');
  const lists = ['READ_CODES', 'APIFY_CODES', 'MAIL_CODES', 'AI_CODES', 'OTHER_CODES'].map(name => {
    const found = source.match(new RegExp(`^${name} = \\[([\\s\\S]*?)\\]`, 'm'));
    assert.ok(found, `${name} in tests/test_api_v1.py`);
    return [...found[1].matchAll(/"([a-z_]+)"/g)].map(code => code[1]);
  });
  return lists.flat();
}

test('every code the server can send has a sentence, and there is no sentence for any other', () => {
  const codes = serverCodes();
  assert.ok(codes.length > 40);
  assert.deepEqual(codes.filter(code => !KNOWN_CODES.includes(code)), [], 'codes of the server this page cannot say');
  assert.deepEqual(KNOWN_CODES.filter(code => !codes.includes(code)), [], 'codes the server never sends');
  for (const code of KNOWN_CODES) {
    const said = errorText({ code, params: { status: 503, host: 'jobs.example.com', detail: 'algo', file: 'config.json', key: 'home' } });
    assert.ok(said && !said.includes(code) && !/\{[a-z_]+\}/.test(said), `${code}: "${said}"`);
  }
});

test('the details go into the sentence', () => {
  assert.equal(errorText({ code: 'http_error', params: { status: 503 } }), 'La web respondió con error 503');
  assert.equal(errorText({ code: 'host_not_found', params: { host: 'jobs.example.com' } }), 'No se encuentra la web jobs.example.com');
  assert.equal(errorText({ code: 'config_unreadable', params: { file: 'config.json' } }),
    'El archivo config.json de los ajustes no se puede leer: tiene un error de formato. Corrígelo y vuelve a intentarlo');
  assert.equal(errorText({ code: 'ai_limit', params: { detail: 'vuelve a las 18:00' } }), 'Tu plan de Claude ha llegado a su límite de uso (vuelve a las 18:00)');
});

test('without its details an error is said all the same: an automatic sync keeps only the code', () => {
  for (const language of ['en', 'de', 'es']) {
    setLanguage(language, language);
    for (const code of KNOWN_CODES) assert.doesNotMatch(errorText({ code, params: {} }), /[{}]|undefined|null/, `${language} ${code}`);
  }
});

test('when an engine stops without saying why, the sentence does without the detail', () => {
  assert.equal(errorText({ code: 'ai_limit', params: {} }), 'Tu plan de Claude ha llegado a su límite de uso');
  assert.equal(errorText({ code: 'ai_no_answer', params: { engine: 'claude_code', detail: '  ' } }), 'Claude Code no ha podido contestar');
  assert.equal(errorText({ code: 'apify_no_credit', params: { detail: null } }), 'Te has quedado sin crédito de Apify este mes');
  assert.equal(errorText({ code: 'unexpected' }), 'Error inesperado');
});

test('a code this page does not know is said by its name, and a sentence as it is', () => {
  assert.equal(errorText({ code: 'brand_new_problem', params: {} }), 'Ha fallado algo que esta página no conoce (brand_new_problem)');
  assert.equal(errorText('  La web respondió con error 503 '), 'La web respondió con error 503', 'what the routes of a private extension may answer');
  for (const nothing of [null, undefined, {}, { code: '' }, { code: 7 }, [], 42]) assert.equal(errorText(nothing), '');
});

test('the errors of the AI name the engine, and say amounts, sizes and kinds of file as the page writes them', async () => {
  const { rememberEngine } = await import('../../web/js/ai.js');
  assert.equal(errorText({ code: 'ai_key_invalid', params: { engine: 'anthropic' } }), 'Anthropic no acepta la clave de API');
  assert.equal(errorText({ code: 'ai_not_signed_in', params: { engine: 'codex' } }), 'No hay ninguna sesión de Codex abierta en este ordenador');
  rememberEngine({ engine: 'openai_compatible', base_url: 'http://127.0.0.1:11434/v1', presets: { ollama: 'http://127.0.0.1:11434/v1' } });
  assert.equal(errorText({ code: 'ai_unreachable', params: { engine: 'openai_compatible', host: '127.0.0.1' } }),
    'No se puede conectar con Ollama (127.0.0.1). Si funciona en tu ordenador, mira que esté abierto');
  assert.equal(errorText({ code: 'ai_timeout', params: { engine: 'openai_compatible' } }), 'Ollama ha tardado demasiado en contestar');
  assert.equal(errorText({ code: 'ai_timeout', params: { engine: 'claude_code' } }), 'Claude Code ha tardado demasiado en contestar');
  assert.equal(errorText({ code: 'ai_model_not_found', params: { engine: 'codex', model: '' } }), 'Codex necesita el nombre de un modelo que conozca');
  assert.equal(errorText({ code: 'ai_missing_package', params: { engine: 'anthropic', package: 'anthropic', command: 'python3 -m pip install anthropic' } }),
    'Para usar Anthropic falta instalar el paquete anthropic de Python: python3 -m pip install anthropic');
  assert.equal(errorText({ code: 'ai_budget_reached', params: { spent: 2.01, cap: 2, currency: 'USD' } }).replace(/\s/g, ' '), 'La tanda se ha parado al llegar a su tope de gasto (2,01 $ de 2 $)');
  assert.equal(errorText({ code: 'file_too_large', params: { max_bytes: 10485760 } }), 'El archivo es demasiado grande: como mucho 10 MB');
  assert.equal(errorText({ code: 'cv_unreadable', params: { kind: 'docx' } }), 'No se ha podido leer el documento de Word');
  assert.equal(errorText({ code: 'cv_unreadable', params: {} }), 'No se ha podido leer el archivo');
  assert.equal(errorText({ code: 'criteria_too_many', params: { max: 10 } }), 'Como mucho puedes tener 10 criterios');
  assert.equal(errorText({ code: 'ai_engine_unknown', params: { engine: 'skynet' } }), 'Los ajustes nombran un motor de IA que no existe (skynet)');
});
