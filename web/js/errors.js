// What the server says went wrong, in the words of the page.
//
// The neutral API never answers in words (see listlark/server/payloads_v1.py): whatever went wrong comes as a code
// with its details, { code: "http_error", params: { status: 503 } }, and the page says it in the language of its
// reader. Every code the server can send has its text here. A code this page does not know is said by its name,
// so nothing is ever hidden; an error that already is a sentence (the routes of a private extension may answer
// like that) is shown as it is.
//
//     errorText({ code: 'http_error', params: { status: 503 } })     → "La web respondió con error 503"
//     errorText('Algo ha fallado')                                   → "Algo ha fallado"
//
// The errors of the AI name the engine by its kind ("anthropic", "openai_compatible"…): the page writes its name
// (see ai.js, engineName). Amounts of money, sizes of files and the kind of a document are written here too, so every
// text gets them ready.

import { t } from './i18n.js';
import * as format from './format.js';
import { engineName } from './ai.js';

// code → the key of its text
const TEXTS = {
  // reading a posting, or any other page
  invalid_url: 'errors.invalid_url',
  host_not_found: 'errors.host_not_found',
  not_public: 'errors.not_public',
  offer_closed: 'errors.offer_closed',
  blocked: 'errors.blocked',
  rate_limited: 'errors.rate_limited',
  http_error: 'errors.http_error',
  connection_failed: 'errors.connection_failed',
  download_failed: 'errors.download_failed',
  invalid_response: 'errors.invalid_response',
  no_offer_data: 'errors.no_offer_data',
  // Apify, which searches Google and LinkedIn
  apify_token_format: 'errors.apify_token_format',
  apify_token_invalid: 'errors.apify_token_invalid',
  apify_no_credit: 'errors.apify_no_credit',
  apify_error: 'errors.apify_error',
  apify_unreachable: 'errors.apify_unreachable',
  apify_no_answer: 'errors.apify_no_answer',
  google_search_failed: 'errors.google_search_failed',
  // the mailbox the job alerts arrive in
  mail_account_format: 'errors.mail_account_format',
  mail_password_format: 'errors.mail_password_format',
  mail_web_login_required: 'errors.mail_web_login_required',
  mail_login_failed: 'errors.mail_login_failed',
  mail_unreachable: 'errors.mail_unreachable',
  mail_host_format: 'errors.mail_host_format',
  mail_oauth_only: 'errors.mail_oauth_only',
  mail_bridge_only: 'errors.mail_bridge_only',
  replies_disabled: 'errors.replies_disabled',
  replies_no_mailbox: 'errors.replies_no_mailbox',
  // the AI engine of the meters
  ai_engine_missing: 'errors.ai_engine_missing',
  ai_timeout: 'errors.ai_timeout',
  ai_engine_failed_to_start: 'errors.ai_engine_failed_to_start',
  ai_engine_too_old: 'errors.ai_engine_too_old',
  ai_no_session: 'errors.ai_no_session',
  ai_limit: 'errors.ai_limit',
  ai_no_answer: 'errors.ai_no_answer',
  ai_search_failed: 'errors.ai_search_failed',
  ai_bad_answer: 'errors.ai_bad_answer',
  // choosing and reaching any engine
  ai_engine_not_chosen: 'errors.ai_engine_not_chosen',
  ai_engine_unknown: 'errors.ai_engine_unknown',
  ai_cli_missing: 'errors.ai_cli_missing',
  ai_cli_failed_to_start: 'errors.ai_cli_failed_to_start',
  ai_missing_package: 'errors.ai_missing_package',
  ai_no_key: 'errors.ai_no_key',
  ai_key_invalid: 'errors.ai_key_invalid',
  ai_permission_denied: 'errors.ai_permission_denied',
  ai_not_signed_in: 'errors.ai_not_signed_in',
  ai_model_not_found: 'errors.ai_model_not_found',
  ai_rate_limited: 'errors.ai_rate_limited',
  ai_quota_exceeded: 'errors.ai_quota_exceeded',
  ai_unreachable: 'errors.ai_unreachable',
  ai_http_error: 'errors.ai_http_error',
  ai_refusal: 'errors.ai_refusal',
  ai_answer_cut: 'errors.ai_answer_cut',
  ai_base_url_missing: 'errors.ai_base_url_missing',
  ai_base_url_invalid: 'errors.ai_base_url_invalid',
  ai_base_url_not_allowed: 'errors.ai_base_url_not_allowed',
  ai_no_web_search: 'errors.ai_no_web_search',
  ai_reputation_not_allowed: 'errors.ai_reputation_not_allowed',
  ai_salary_not_allowed: 'errors.ai_salary_not_allowed',
  // running the meters
  ai_not_enabled: 'errors.ai_not_enabled',
  ai_already_running: 'errors.ai_already_running',
  ai_confirmation_required: 'errors.ai_confirmation_required',
  ai_estimate_changed: 'errors.ai_estimate_changed',
  ai_budget_reached: 'errors.ai_budget_reached',
  ai_cap_too_low: 'errors.ai_cap_too_low',
  // the CV and the profile
  cv_missing: 'errors.cv_missing',
  file_too_large: 'errors.file_too_large',
  cv_type_unsupported: 'errors.cv_type_unsupported',
  cv_empty: 'errors.cv_empty',
  cv_unreadable: 'errors.cv_unreadable',
  cv_text_needed: 'errors.cv_text_needed',
  cv_text_too_long: 'errors.cv_text_too_long',
  profile_missing: 'errors.profile_missing',
  // what the page sent
  invalid_value: 'errors.invalid_value',
  criteria_too_many: 'errors.criteria_too_many',
  // syncing, the settings and the server itself
  no_roles: 'errors.no_roles',
  sync_already_running: 'errors.sync_already_running',
  no_recent_offers: 'errors.no_recent_offers',
  no_sources: 'errors.no_sources',
  only_paid_sources: 'errors.only_paid_sources',
  notifications_unavailable: 'errors.notifications_unavailable',
  service_unavailable: 'errors.service_unavailable',
  service_change_failed: 'errors.service_change_failed',
  service_not_in_background: 'errors.service_not_in_background',
  apify_token_missing: 'errors.apify_token_missing',
  mail_account_missing: 'errors.mail_account_missing',
  location_profile_invalid: 'errors.location_profile_invalid',
  config_unreadable: 'errors.config_unreadable',
  file_unreadable: 'errors.file_unreadable',
  missing_url: 'errors.missing_url',
  reader_unexpected: 'errors.reader_unexpected',
  store_conflict: 'errors.store_conflict',
  bad_request: 'errors.bad_request',
  forbidden: 'errors.forbidden',
  not_found: 'errors.not_found',
  unexpected: 'errors.unexpected',
};

// The texts that name a detail the server may leave out (an engine that stops without a word, an automatic sync, of which
// only the code is kept): the details they need, and the text to say instead when one of them is missing
const PLAIN = {
  host_not_found: [['host'], 'errors.host_not_found.plain'],
  blocked: [['status'], 'errors.blocked.plain'],
  http_error: [['status'], 'errors.http_error.plain'],
  connection_failed: [['host'], 'errors.connection_failed.plain'],
  apify_no_credit: [['detail'], 'errors.apify_no_credit.plain'],
  apify_error: [['detail'], 'errors.apify_error.plain'],
  google_search_failed: [['detail'], 'errors.google_search_failed.plain'],
  ai_engine_failed_to_start: [['detail'], 'errors.ai_engine_failed_to_start.plain'],
  ai_limit: [['detail'], 'errors.ai_limit.plain'],
  ai_no_answer: [['detail'], 'errors.ai_no_answer.plain'],
  reader_unexpected: [['detail'], 'errors.reader_unexpected.plain'],
  unexpected: [['detail'], 'errors.unexpected.plain'],
  ai_engine_unknown: [['engine'], 'errors.ai_engine_unknown.plain'],
  ai_cli_failed_to_start: [['detail'], 'errors.ai_cli_failed_to_start.plain'],
  ai_missing_package: [['package', 'command'], 'errors.ai_missing_package.plain'],
  ai_model_not_found: [['model'], 'errors.ai_model_not_found.plain'],
  ai_unreachable: [['host'], 'errors.ai_unreachable.plain'],
  ai_http_error: [['status'], 'errors.ai_http_error.plain'],
  ai_base_url_not_allowed: [['host'], 'errors.ai_base_url_not_allowed.plain'],
  ai_budget_reached: [['spent', 'cap'], 'errors.ai_budget_reached.plain'],
  file_too_large: [['max_bytes'], 'errors.file_too_large.plain'],
  cv_type_unsupported: [['content_type'], 'errors.cv_type_unsupported.plain'],
  cv_text_too_long: [['max_chars'], 'errors.cv_text_too_long.plain'],
  invalid_value: [['field'], 'errors.invalid_value.plain'],
  criteria_too_many: [['max'], 'errors.criteria_too_many.plain'],
  location_profile_invalid: [['key'], 'errors.location_profile_invalid.plain'],
  config_unreadable: [['file'], 'errors.config_unreadable.plain'],
  file_unreadable: [['file'], 'errors.file_unreadable.plain'],
};

// A document that cannot be read, by its kind
const UNREADABLE = { pdf: 'errors.cv_unreadable.pdf', docx: 'errors.cv_unreadable.docx', text: 'errors.cv_unreadable.text' };

/** The codes this page has a text for. */
export const KNOWN_CODES = Object.keys(TEXTS);

const isObject = value => typeof value === 'object' && value !== null && !Array.isArray(value);

const missing = value => value === undefined || value === null || String(value).trim() === '';

// The details as the sentence says them: the engine by its name, money in its currency, a size in megabytes
function wordedParams(code, params) {
  const worded = { ...params };
  if (code.startsWith('ai_') && code !== 'ai_engine_unknown') worded.engine = engineName(params.engine || null);
  for (const name of ['spent', 'cap']) {
    if (Number.isFinite(params[name])) worded[name] = format.money(params[name], params.currency || 'USD');
  }
  if (Number.isFinite(params.max_bytes)) worded.max_bytes = format.number(params.max_bytes / (1024 * 1024), { maximumFractionDigits: 1 });
  return worded;
}

/** The sentence for an error: { code, params } as the server sends it, or a sentence already (shown as it is).
 *  Anything else, or nothing, is "". */
export function errorText(error) {
  if (typeof error === 'string') return error.trim();
  if (!isObject(error) || typeof error.code !== 'string' || !error.code) return '';
  const params = isObject(error.params) ? error.params : {};
  const key = TEXTS[error.code];
  if (!key) return t('errors.unknown', { code: error.code });
  const worded = wordedParams(error.code, params);
  if (error.code === 'cv_unreadable') return t(UNREADABLE[params.kind] || key, worded);
  const [needed, plain] = PLAIN[error.code] || [[], ''];
  if (needed.some(name => missing(params[name]))) return t(plain, worded);
  return t(key, worded);
}
