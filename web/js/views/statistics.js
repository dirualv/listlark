// Statistics: how the search is going, in figures and charts, or the same as tables. Everything is worked out from
// the applications that have been sent (stats.js); what private extensions add goes at the end (#ext-panels).

import { html, render } from '../html.js';
import { t } from '../i18n.js';
import * as format from '../format.js';
import { today } from '../dates.js';
import * as stats from '../stats.js';
import { data } from '../state.js';
import { $, $$ } from '../ui.js';
import { calendarChart, funnelChart, sourcesChart, stat, weeklyChart } from '../charts.js';

const CALENDAR_WEEKS = 52, CHART_WEEKS = 20, CHART_HEIGHT = 250;
let mode = 'charts';        // or "tables"

export function mount() {
  $('#stats-mode').addEventListener('click', event => {
    const button = event.target.closest('[data-mode]');
    if (!button) return;
    mode = button.dataset.mode;
    paint();
  });
}

function replyTime(totals) {
  if (totals.medianDays === null) {
    return stat({ label: t('figure.reply_time'), value: '—', detail: totals.replied ? t('stats.kpi.reply_time.no_dates') : t('stats.kpi.reply_time.none') });
  }
  return stat({ label: t('figure.reply_time'), ...format.daysParts(totals.medianDays), detail: t('stats.kpi.reply_time.detail', { count: totals.timedReplies }) });
}

function figures(totals) {
  const open = [
    totals.byStatus.interview ? t('stats.kpi.active.interview', { count: totals.byStatus.interview }) : '',
    totals.byStatus.offer ? t('stats.kpi.active.offer', { count: totals.byStatus.offer }) : '',
  ].filter(Boolean).join(' · ');
  return html`${stat({
    label: t('figure.interview_rate'), ...format.percentParts(totals.interviews, totals.sent), hero: true,
    detail: t('stats.kpi.interview_rate.detail', { part: totals.interviews, count: totals.sent }),
  })}${stat({ label: t('figure.sent'), value: format.number(totals.sent), detail: t('stats.kpi.sent.detail', { count: totals.thisWeek }) })}${stat({
    label: t('figure.reply_rate'), ...format.percentParts(totals.replied, totals.sent),
    detail: t('stats.kpi.reply_rate.detail', { count: totals.replied, total: totals.sent }),
  })}${replyTime(totals)}${stat({ label: t('figure.active'), value: format.number(totals.active), detail: open || t('stats.kpi.active.none') })}`;
}

export function paint() {
  const now = today(), goal = data.settings.weeklyGoal, totals = stats.figures(data.applications, now);
  const section = $('#view-statistics');
  section.classList.toggle('tables', mode === 'tables');
  for (const button of $$('#stats-mode [data-mode]')) {
    button.classList.toggle('on', button.dataset.mode === mode);
    button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
  }

  $('#stats-sub').textContent = totals.sent && totals.firstSent
    ? [t('stats.sub.sent', { count: totals.sent, date: format.shortDate(totals.firstSent, now) }), t('stats.sub.last', { when: format.relativeDay(totals.lastSent, now) })].join(' · ')
    : '';
  render($('#stats-kpis'), figures(totals));
  $('#stats-empty').hidden = totals.sent > 0;
  $('#stats-charts').hidden = totals.sent === 0;
  if (!totals.sent) return;

  const weekList = stats.weeks(totals.entries, now, CHART_WEEKS), mean = stats.weeklyMean(weekList, totals.firstSent, now);
  $('#stats-weekly-sub').textContent = mean === null ? t('stats.weekly.sub') : t('stats.weekly.sub_mean', { mean: format.number(mean) });
  weeklyChart($('#stats-weekly'), weekList, { goal, height: CHART_HEIGHT, today: now, table: $('#stats-weekly-table') });
  funnelChart($('#stats-funnel'), stats.funnel(totals), $('#stats-funnel-table'));
  calendarChart($('#stats-calendar'), stats.calendar(totals.entries, now, CALENDAR_WEEKS), { streak: stats.streak(totals.entries, now, goal), table: $('#stats-calendar-table') });
  sourcesChart($('#stats-sources'), stats.bySource(totals.entries, format.compare), $('#stats-sources-table'));
}
