// Settings › Sources › Automatic sync: whether Listlark looks for offers by itself, at which times (one to four),
// on which days, with which sources (only the free ones, or all those switched on up to a monthly amount of Apify), and
// whether it tells the user when good offers arrive (with a button that shows a sample notice, so they see how one
// looks and, on a Mac, are asked to allow them; and, when the AI does not score the jobs by itself, why none can come).
// It says how it runs on this computer, how the last run went and when the next one is.
//
// These are the server's settings (PUT /api/v1/settings, `schedule`, sent whole), checked here first (autosync.js)
// and saved the moment they change; the server checks them again and says which one it refused.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { feed, loadMeters, readScoring } from '../feed.js';
import { MAX_CAP, MAX_TIMES, addTime, noticeOutcome, readCap, refusedField, removeTime, scheduleRequest, validateSchedule } from '../autosync.js';
import { ApiError, testNotice } from '../api.js';
import { saveServerSettings, server } from '../serversettings.js';
import { $, icon } from '../ui.js';
import { mustWait } from '../press.js';
import { runWhen } from '../parts.js';
import { errorText } from '../errors.js';
import { failure, keepFocus, sayIn } from './shared.js';

const HOW_TEXTS = { service: 'auto.how.service', while_open: 'auto.how.while_open', unavailable: 'auto.how.unavailable' };
const DAY_NAMES = [['every_day', 'auto.days.every_day'], ['weekdays', 'auto.days.weekdays']];
const SKIPPED = { cap: 'auto.skipped.cap', unknown_credit: 'auto.skipped.unknown_credit' };
// what each refusal says, and the field it belongs to
const PROBLEMS = {
  times_none: 'auto.error.times_none', times_too_many: 'auto.error.times_too_many', time_invalid: 'auto.error.time_invalid',
  time_repeated: 'auto.error.time_repeated', cap_invalid: 'auto.error.cap_invalid', fit_invalid: 'auto.error.fit_invalid', invalid: 'auto.error.invalid',
};
const FIELD_INPUTS = { times: 'schedule-time', apify_monthly_cap: 'schedule-cap', notify_min_fit: 'schedule-fit' };
const ADD_REASONS = { invalid: 'auto.error.time_invalid', repeated: 'auto.error.time_repeated', full: 'auto.error.times_too_many' };

const APIFY_FREE_PLAN = 5;          // dollars of use a month in Apify's free plan, as Apify says it today
// how each outcome of the sample notice is told
const NOTICE_TONES = { sent: 'ok', failed: 'error', none: '', error: 'error' };

let noticeTest = null;              // the last sample notice: { running: true } while it is asked, then { outcome, problem }

const schedule = () => server.settings.schedule;
// the cap as the language writes a number, without grouping (readCap reads it back)
const capText = cap => format.number(cap, { maximumFractionDigits: 2, useGrouping: false });

/** The section, in the group of sources of the settings page. paint() fills it in. */
export function section() {
  return html`<section class="section" id="set-schedule">
    <div class="sch-h"><h3 id="schedule-h">${t('auto.title')}</h3><span id="schedule-switch"></span></div>
    <p>${t('auto.text')}</p>
    <div class="sch-body" id="schedule-body"><span class="none">${t('settings.sources.loading')}</span></div>
    <p class="said" id="schedule-said" role="status"></p></section>`;
}

/** Draw what the settings say now, keeping what is being typed. */
export function paint() {
  const body = $('#schedule-body');
  if (!body || mustWait(paint)) return;
  const now = schedule();
  const master = now ? html`<label class="switch"><input type="checkbox" role="switch" id="schedule-on" aria-labelledby="schedule-h"${now.enabled ? html` checked` : ''}><span class="track" aria-hidden="true"></span></label>` : html``;
  keepFocus($('#schedule-switch'), () => render($('#schedule-switch'), master));
  // once the server has answered, there is nothing only if it could not read what it keeps
  if (!now) return render(body, html`<span class="none">${t(server.loaded ? 'errors.file_unreadable.plain' : 'settings.sources.loading')}</span>`);
  keepFocus(body, () => render(body, form(now)));
}

/** Ask how the AI scores the jobs, which is chosen in another group, and draw it again: the notification depends on it. */
export async function refresh() {
  await Promise.all([loadMeters(), readScoring()]);
  paint();
}

function form(now) {
  const credit = feed.offers?.apify_credit;
  const known = credit && Number.isFinite(credit.used) && Number.isFinite(credit.max);
  const fitOff = now.notifications === 'none';
  return html`
    <p class="sch-how">${icon(now.how === 'service' ? 'check' : now.how === 'while_open' ? 'clock' : 'alert')}<span>${t(HOW_TEXTS[now.how])}</span></p>
    <div class="sch-grid">
      <span class="sch-k" id="schedule-times-k">${t('auto.times')}</span>
      <div class="sch-v"><div class="sch-times" role="group" aria-labelledby="schedule-times-k">${now.times.map(time => html`<span class="tag sch-time">${format.clock(time)}${now.times.length > 1
        ? html`<button type="button" data-remove-time="${time}" title="${t('auto.times.remove', { time: format.clock(time) })}" aria-label="${t('auto.times.remove', { time: format.clock(time) })}">${icon('x')}</button>` : ''}</span>`)}
        ${now.times.length < MAX_TIMES ? html`<span class="sch-add"><input class="in" type="time" id="schedule-time" aria-label="${t('auto.times.new')}"><button type="button" class="btn sm" id="schedule-add">${icon('plus')}${t('auto.times.add')}</button></span>` : ''}</div>
        <p class="fine">${t('auto.times.hint', { count: MAX_TIMES })}</p></div>
      <span class="sch-k" id="schedule-days-k">${t('auto.days')}</span>
      <div class="sch-v"><div class="seg" role="group" aria-labelledby="schedule-days-k">${DAY_NAMES.map(([value, name]) => html`<button type="button" data-days="${value}" class="${now.days === value ? 'on' : ''}" aria-pressed="${String(now.days === value)}">${t(name)}</button>`)}</div></div>
    </div>
    <h4 class="sub-h">${t('auto.sources')}</h4>
    <div class="choices" role="radiogroup" aria-label="${t('auto.sources')}">
      <label class="choice${now.sources === 'free' ? ' on' : ''}"><input type="radio" name="schedule-sources" value="free"${now.sources === 'free' ? html` checked` : ''}><span><b>${t('auto.sources.free')}</b><span>${t('auto.sources.free.text')}</span></span></label>
      <label class="choice${now.sources === 'all' ? ' on' : ''}"><input type="radio" name="schedule-sources" value="all"${now.sources === 'all' ? html` checked` : ''}><span><b>${t('auto.sources.all', { cap: format.money(now.apify_monthly_cap, 'USD') })}</b><span>${t('auto.sources.all.text')}</span></span></label>
    </div>
    ${now.sources === 'all' ? html`<div class="sch-cap">
      <label class="field-line"><span>${t('auto.cap')}</span><input class="in num" id="schedule-cap" inputmode="decimal" autocomplete="off" value="${capText(now.apify_monthly_cap)}" aria-describedby="schedule-cap-fine"></label>
      <p class="fine" id="schedule-cap-fine">${known ? t('auto.cap.used', { used: format.money(credit.used, 'USD'), max: format.money(credit.max, 'USD') }) + ' ' : ''}${t('auto.cap.free_plan', { amount: format.money(APIFY_FREE_PLAN, 'USD') })}</p>
    </div>` : ''}
    <h4 class="sub-h">${t('auto.notify.title')}</h4>
    <label class="check big"><input type="checkbox" id="schedule-notify"${now.notify ? html` checked` : ''}${fitOff ? html` disabled` : ''}><span><b>${t('auto.notify')}</b><span>${fitOff ? t('auto.notify.none') : t('auto.notify.text')}</span></span></label>
    ${now.enabled && now.notify && !fitOff && (!feed.policy.automatic || feed.meters?.missing?.fit) ? noneComes() : ''}
    <label class="field-line sch-fit"><span>${t('auto.notify.min_fit')}</span><span class="sch-pct"><input class="in num" type="number" id="schedule-fit" min="0" max="100" step="1" inputmode="numeric" value="${String(now.notify_min_fit)}"${fitOff || !now.notify ? html` disabled` : ''}><span aria-hidden="true">%</span></span></label>
    ${noticeLine()}
    <div class="sch-runs">${runsLine(now)}</div>`;
}

// The notification goes by how well the new jobs fit, and nothing has scored them when an automatic sync ends: the
// scoring is off or, if it is on, its engine cannot be used or waits for the user to confirm what each batch costs
function noneComes() {
  const on = feed.meters?.enabled !== false, text = on && feed.policy.needsConfirmation ? 'auto.notify.paid' : 'auto.notify.unscored';
  const [place, name] = !on ? ['set-meters', 'ai.action.meters'] : feed.meters?.missing?.fit?.code === 'profile_missing' ? ['set-cv', 'ai.searches.go_profile'] : ['set-engine', 'ai.action.engine'];
  return html`<p class="ai-note warn sch-note">${icon('alert')}<span>${t(text)} <button type="button" class="go-link" data-go-section="${place}">${t(name)}</button></span></p>`;
}

// The button that shows a sample notice, and what came of the last one
function noticeLine() {
  const running = noticeTest?.running === true;
  const said = running ? t('auto.notify.test.running') : noticeTest ? noticeText(noticeTest) : '';
  const tone = running ? '' : NOTICE_TONES[noticeTest?.outcome] || '';
  return html`<div class="sch-test"><button type="button" class="btn sm quiet" id="schedule-notice-test" aria-describedby="schedule-notice-said"${running ? html` aria-disabled="true"` : ''}>${t('auto.notify.test')}</button><p class="said${tone ? ' ' + tone : ''}" id="schedule-notice-said" role="status">${said}</p></div>`;
}

// A Mac says where its notifications are allowed; any other system, only that they have to be
const onMac = () => /Mac/i.test(globalThis.navigator?.userAgent || '');

// Worded when it is drawn, so it follows a change of language
function noticeText({ outcome, problem }) {
  if (outcome === 'sent') return onMac() ? t('auto.notify.test.sent_mac') : t('auto.notify.test.sent');
  if (outcome === 'failed') return t('auto.notify.test.failed');
  if (outcome === 'none') return t('errors.notifications_unavailable');
  return failure(problem);
}

async function testTheNotice() {
  if (noticeTest?.running) return;
  noticeTest = { running: true };
  paint();
  let answer = null, problem = null;
  try { answer = await testNotice(language()); } catch (error) { problem = error; }
  noticeTest = { outcome: noticeOutcome(answer, problem), problem };
  paint();
}

// The last run and the next one
function runsLine(now) {
  const run = now.last_run, lines = [];
  if (run) {
    const result = run.error ? t('auto.last.failed', { reason: errorText(run.error) || t('errors.unexpected.plain') })
      : !run.new ? t('auto.notice.none') : run.good ? t('auto.notice.good', { count: run.new, good: run.good }) : t('auto.notice.new', { count: run.new });
    lines.push(html`<p><b>${t('auto.last')}</b> ${runWhen(run.at)} · ${result}${SKIPPED[run.skipped_paid] ? html`<br><span class="warn">${t(SKIPPED[run.skipped_paid])}</span>` : ''}</p>`);
  }
  const next = !now.enabled ? t('auto.next.off') : now.next_run ? runWhen(now.next_run) : now.how === 'unavailable' ? t('auto.next.unavailable') : '';
  if (next) lines.push(html`<p><b>${t('auto.next')}</b> ${next}</p>`);
  return lines;
}

const say = (text, tone) => sayIn($('#schedule-said'), text, tone);

// The field a problem belongs to: marked, and told
function refuse(field, text) {
  const id = FIELD_INPUTS[refusedField(field)], input = id && $('#' + id);      // not every problem is of a field
  if (input && !input.disabled) {
    input.setCustomValidity(text);
    input.reportValidity();
  }
  say(text, 'error');
}

// ---------- changing them ----------

async function save(changes) {
  const now = schedule();
  if (!now) return;
  const { value, error } = validateSchedule({ ...scheduleRequest(now), ...changes });
  if (error) return refuse(error.field, t(PROBLEMS[error.code] || PROBLEMS.invalid));
  say('');
  try {
    await saveServerSettings({ schedule: value });
  } catch (problem) {
    paint();
    const field = problem instanceof ApiError ? problem.params?.field : '';
    return refuse(field, failure(problem));
  }
  paint();
  const after = schedule();
  say(after.enabled && after.next_run ? t('auto.saved_next', { when: runWhen(after.next_run) }) : t('auto.saved'), 'ok');
}

function addTyped() {
  const input = $('#schedule-time');
  if (!input) return;
  const { times, added, reason } = addTime(schedule().times, input.value);
  if (!added) return refuse('times', t(ADD_REASONS[reason]));
  input.value = '';               // for the next one
  save({ times });
}

/** A change inside the page: true if it was this section's. */
export function change(event) {
  const target = event.target;
  if (target.id === 'schedule-on') { save({ enabled: target.checked }); return true; }
  if (target.name === 'schedule-sources') { save({ sources: target.value }); return true; }
  if (target.id === 'schedule-notify') { save({ notify: target.checked }); return true; }
  if (target.id === 'schedule-cap') {
    const cap = readCap(target.value);
    if (cap === null || cap > MAX_CAP) refuse('apify_monthly_cap', t(PROBLEMS.cap_invalid));
    else if (cap !== schedule().apify_monthly_cap) save({ apify_monthly_cap: cap });
    return true;
  }
  if (target.id === 'schedule-fit') {
    const fit = target.value.trim() === '' ? NaN : Number(target.value);
    if (fit !== schedule().notify_min_fit) save({ notify_min_fit: fit });
    return true;
  }
  return target.id === 'schedule-time';
}

/** Typing inside the page: true if it was in this section. */
export function input(event) {
  if (!event.target.closest('#set-schedule')) return false;
  event.target.setCustomValidity?.('');
  return true;
}

/** A click inside the page: true if it was this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#schedule-add')) { addTyped(); return true; }
  if (on('#schedule-notice-test')) { testTheNotice(); return true; }
  if (on('[data-remove-time]')) { save({ times: removeTime(schedule().times, on('[data-remove-time]').dataset.removeTime) }); return true; }
  if (on('[data-days]')) {
    const days = on('[data-days]').dataset.days;
    if (days !== schedule()?.days) save({ days });
    return true;
  }
  return false;
}

/** Enter in the field of a new time adds it. */
export function keydown(event) {
  if (event.target.id !== 'schedule-time' || event.key !== 'Enter') return false;
  event.preventDefault();
  addTyped();
  return true;
}
