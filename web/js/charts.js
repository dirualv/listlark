// The charts of the page, drawn by hand as SVG and HTML (no library): a ring, the figures of the strips, the weekly
// curve with its goal, the funnel, the calendar of activity and the sources.
//
// Every chart that takes a `table` element writes there the same numbers as a table: what "Tables" shows in
// Statistics, and what a screen reader or a copy-and-paste needs. The numbers come worked out from stats.js; here
// they only get their shape and their words.

import { html, raw, render } from './html.js';
import { t, tHtml } from './i18n.js';
import * as format from './format.js';
import { scaleTop } from './stats.js';
import { $, $$, hideTip, showTip } from './ui.js';

/** A ring filled up to `percent`, `size` pixels wide with a line of `stroke` pixels. */
export function ring(percent, size, stroke) {
  const radius = (size - stroke) / 2, around = 2 * Math.PI * radius, middle = size / 2;
  const circle = `cx="${middle}" cy="${middle}" r="${radius}" fill="none" stroke-width="${stroke}"`;
  return raw(`<svg class="ring" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true"><circle class="track" ${circle}/>`
    + (percent > 0 ? `<circle class="val" ${circle} stroke-dasharray="${(around * Math.min(100, percent) / 100).toFixed(1)} ${around.toFixed(1)}"/>` : '') + '</svg>');
}

/** One figure of a strip: its name, the figure (with its unit in small), a line under it and, if `ringPercent` is
 *  given, a ring beside it. With `href` the whole figure is a link; `tip` ([title, text]) gives it a tooltip. */
export function stat({ label, value, unit = '', unitFirst = false, detail = '', ringPercent = null, href = '', tip = null, hero = false }) {
  const small = unit ? html`<small>${unit}</small>` : '';
  const figure = unitFirst ? html`${small} ${value}` : html`${value} ${small}`;
  const inside = html`${ringPercent === null ? '' : ring(ringPercent, 64, 7)}<div><span class="k">${label}</span><b class="v">${figure}</b><span class="d">${detail}</span></div>`;
  const tooltip = tip ? html` data-tip="${tip[0]}" data-tip-text="${tip[1]}"` : '';
  return href
    ? html`<a class="stat${hero ? ' hero' : ''}" href="${href}"${tooltip}>${inside}</a>`
    : html`<div class="stat${hero ? ' hero' : ''}"${tooltip}>${inside}</div>`;
}

// A smooth curve through every point that never invents a peak between two of them
function smoothPath(points) {
  const n = points.length;
  if (n < 3) return 'M' + points.map(point => point.join(' ')).join('L');
  const dx = [], slope = [], tangent = [];
  for (let i = 0; i < n - 1; i++) { dx[i] = points[i + 1][0] - points[i][0]; slope[i] = (points[i + 1][1] - points[i][1]) / dx[i]; }
  tangent[0] = slope[0]; tangent[n - 1] = slope[n - 2];
  for (let i = 1; i < n - 1; i++) tangent[i] = slope[i - 1] * slope[i] <= 0 ? 0 : (slope[i - 1] + slope[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (slope[i] === 0) { tangent[i] = tangent[i + 1] = 0; continue; }
    const a = tangent[i] / slope[i], b = tangent[i + 1] / slope[i], size = a * a + b * b;
    if (size > 9) { const scale = 3 / Math.sqrt(size); tangent[i] = scale * a * slope[i]; tangent[i + 1] = scale * b * slope[i]; }
  }
  const round = value => +value.toFixed(1);
  let path = `M${points[0][0]} ${points[0][1]}`;
  for (let i = 0; i < n - 1; i++) {
    path += `C${round(points[i][0] + dx[i] / 3)} ${round(points[i][1] + tangent[i] * dx[i] / 3)} ${round(points[i + 1][0] - dx[i] / 3)} ${round(points[i + 1][1] - tangent[i + 1] * dx[i] / 3)} ${points[i + 1][0]} ${points[i + 1][1]}`;
  }
  return path;
}

/** Applications sent each week, as a curve, with the goal as a dashed line. The week in progress is drawn apart
 *  (a dotted stretch and an open dot): it is not over yet. `weekList` comes from stats.weeks(). */
export function weeklyChart(element, weekList, { goal, height, today, table = null }) {
  const count = weekList.length;
  const name = week => week.offset === 0 ? t('chart.week.current') : t('chart.week.of', { date: format.shortDate(week.monday, today) });
  const value = week => [t('chart.week.sent', { count: week.sent }), week.interviews ? t('chart.week.interviews', { count: week.interviews }) : '']
    .filter(Boolean).join(' · ');
  if (table) {
    const met = week => week.sent >= goal ? t('chart.goal.met') : week.offset === 0 ? t('chart.goal.missing', { count: goal - week.sent }) : '—';
    render(table, html`<table class="tbl" aria-label="${t('chart.weekly.title')}"><thead><tr><th>${t('chart.table.week')}</th><th>${t('chart.table.sent')}</th><th>${t('chart.table.interviews')}</th><th>${t('chart.table.goal')}</th></tr></thead>
      <tbody>${[...weekList].reverse().map(week => html`<tr><td>${name(week)}</td><td>${week.sent}</td><td>${week.interviews}</td><td>${met(week)}</td></tr>`)}</tbody></table>`);
  }
  if (!element.clientWidth) return;       // not in sight (the tables are): it is drawn when it is shown, at its real width

  const style = getComputedStyle(element);
  const W = Math.max(320, element.clientWidth - (parseFloat(style.paddingLeft) + parseFloat(style.paddingRight) || 0));
  const H = height, L = 24, R = 10, T = 18, B = 24;
  const top = scaleTop(Math.max(goal, ...weekList.map(week => week.sent)));
  const x = i => +(L + i * (W - L - R) / (count - 1)).toFixed(1), y = mark => +(T + (1 - mark / top) * (H - T - B)).toFixed(1);
  const points = weekList.map((week, i) => [x(i), y(week.sent)]), over = points.slice(0, -1), path = smoothPath(over);
  const before = over.at(-1), last = points.at(-1), every = Math.ceil(count / 7);
  const label = t('chart.weekly.label', { weeks: weekList.map(week => t('chart.weekly.label_item', { week: name(week), count: week.sent })).join('; '), goal });
  render(element, html`<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${label}">
    ${[0, top / 2, top].map(mark => html`<line class="grid-l" x1="${L}" x2="${W - R}" y1="${y(mark)}" y2="${y(mark)}"/><text class="tick" x="${L - 8}" y="${y(mark) + 4}" text-anchor="end">${format.number(mark)}</text>`)}
    ${weekList.map((week, i) => i > 0 && i < count - 1 && (count - 1 - i) % every === 0 ? html`<text class="tick week" x="${x(i)}" y="${H - 4}" text-anchor="middle">${format.shortDate(week.monday, today)}</text>` : '')}
    <text class="tick this" x="${W - R + 6}" y="${H - 4}" text-anchor="end">${t('chart.week.this')}</text>
    <path class="area" d="${path}L${last[0]} ${last[1]}L${last[0]} ${y(0)}L${points[0][0]} ${y(0)}Z"/>
    <line class="goal" x1="${L}" x2="${W - R}" y1="${y(goal)}" y2="${y(goal)}"/><text class="goal-t" x="${L + 6}" y="${y(goal) - 6}">${t('chart.goal', { goal })}</text>
    <path class="line" d="${path}"/><path class="line now" d="M${before[0]} ${before[1]}L${last[0]} ${last[1]}"/>
    <line class="cross" y1="${T}" y2="${y(0)}" hidden/><circle class="dot hov" r="4.500" hidden/>
    <circle class="dot now" cx="${last[0]}" cy="${last[1]}" r="4.500"/>
    <rect class="hit" x="${L - 12}" y="0" width="${W - L - R + 24}" height="${H}" fill="transparent"/></svg>`);

  // A date that would run into "this week" at the right end is left out
  const svg = $('svg', element), limit = $('.tick.this', element).getBBox().x - 10;
  for (const tick of $$('.tick.week', element)) { const box = tick.getBBox(); if (box.x + box.width > limit) tick.remove(); }

  const cross = $('.cross', element), dot = $('.hov', element), hit = $('.hit', element);
  hit.addEventListener('pointermove', event => {
    const box = svg.getBoundingClientRect(), at = (event.clientX - box.left) * W / box.width;
    const i = Math.max(0, Math.min(count - 1, Math.round((at - L) / ((W - L - R) / (count - 1)))));
    cross.setAttribute('x1', points[i][0]); cross.setAttribute('x2', points[i][0]); cross.removeAttribute('hidden');
    dot.setAttribute('cx', points[i][0]); dot.setAttribute('cy', points[i][1]); dot.toggleAttribute('hidden', i === count - 1);
    showTip(box.left + points[i][0] * box.width / W, box.top + points[i][1] * box.height / H, name(weekList[i]), value(weekList[i]));
  });
  hit.addEventListener('pointerleave', () => { cross.setAttribute('hidden', ''); dot.setAttribute('hidden', ''); hideTip(); });
}

// Each stage of the funnel: the key of its name, its tone, and the key of the line that says what share it is of
// the stage before
const STAGES = {
  sent: { name: 'funnel.sent', tone: 's-applied', step: '' },
  replied: { name: 'funnel.replied', tone: 's-grey', step: 'funnel.step.replied' },
  interview: { name: 'funnel.interview', tone: 's-interview', step: 'funnel.step.interview' },
  offer: { name: 'funnel.offer', tone: 's-offer', step: 'funnel.step.offer' },
};

/** How far the applications get: a bar per stage. `stages` comes from stats.funnel(). */
export function funnelChart(element, stages, table = null) {
  const total = stages[0].count;
  const share = (stage, i) => i && stages[i - 1].count ? format.percent(stage.count, stages[i - 1].count) : '';
  render(element, html`<div class="fn">${stages.map((stage, i) => {
    const look = STAGES[stage.stage];
    return html`${i ? html`<div class="step">${share(stage, i) ? t(look.step, { percent: share(stage, i) }) : ''}</div>` : ''}
      <div class="st-row ${look.tone}" data-tip="${t(look.name)}" data-tip-text="${t('funnel.tip', { part: stage.count, count: total, percent: format.percent(stage.count, total) })}">
        <span class="name">${t(look.name)}</span><span><i class="bar" style="display:block;width:${Math.max(1, format.pct(stage.count, total))}%"></i></span><b class="v">${stage.count}</b></div>`;
  })}</div>`);
  if (table) {
    render(table, html`<table class="tbl" aria-label="${t('chart.funnel.title')}"><thead><tr><th>${t('funnel.table.stage')}</th><th>${t('funnel.table.count')}</th><th>${t('funnel.table.of_previous')}</th><th>${t('funnel.table.of_total')}</th></tr></thead>
      <tbody>${stages.map((stage, i) => html`<tr><td>${t(STAGES[stage.stage].name)}</td><td>${stage.count}</td><td>${share(stage, i) || '—'}</td><td>${format.percent(stage.count, total)}</td></tr>`)}</tbody></table>`);
  }
}

const SHADES = ['var(--surface-2)', 'var(--cal-1)', 'var(--cal-2)', 'var(--cal-3)', 'var(--cal-4)'];

/** A square per day, darker the more applications were sent on it; a column per week, Monday at the top.
 *  `calendar` comes from stats.calendar(); `streak` from stats.streak(). */
export function calendarChart(element, calendar, { streak, table = null }) {
  const count = calendar.weeks.length, initials = format.weekdayInitials();
  const months = calendar.weeks.map((week, w) => +week.monday.slice(8) <= 7
    ? html`<span style="left:${(100 * w / count).toFixed(2)}%">${format.monthName(week.monday)}</span>` : '');
  const cells = calendar.weeks.map(week => week.days.map(day => day.future ? html`<i class="fut"></i>`
    : html`<i data-n="${Math.min(4, day.count)}" data-tip="${t('cal.day', { count: day.count })}" data-tip-text="${format.longDate(day.day)}"></i>`));
  render(element, html`<div class="cal" style="max-width:${count > 30 ? 1180 : 640}px"><div class="months" aria-hidden="true">${months}</div>
    <div class="days" aria-hidden="true">${initials.map((initial, i) => html`<span>${i === 0 || i === 2 || i === 4 ? initial : ''}</span>`)}</div>
    <div class="cells" style="grid-auto-columns:minmax(0,1fr)" role="img" aria-label="${t('cal.label', { count })}">${cells}</div></div>
    <div class="cal-foot">${t('cal.less')} ${SHADES.map(shade => html`<i style="background:${shade}"></i>`)} ${t('cal.more')}<span class="streak">${tHtml('cal.streak', { count: streak })}</span></div>`);
  if (table) {
    render(table, html`<table class="tbl" aria-label="${t('chart.activity.title')}"><thead><tr><th>${t('cal.table.day')}</th><th>${t('cal.table.sent')}</th></tr></thead>
      <tbody>${calendar.perDay.slice(0, 12).map(([day, sent]) => html`<tr><td>${format.longDate(day)}</td><td>${sent}</td></tr>`)}</tbody></table>`);
  }
}

/** Where the applications come from, and which sources answer. `sources` comes from stats.bySource(). */
export function sourcesChart(element, sources, table = null) {
  if (!sources.named) {
    const empty = html`<div class="empty"><b>${t('source.empty.title')}</b>${t('source.empty.text')}</div>`;
    render(element, empty);
    if (table) render(table, empty);
    return;
  }
  const most = Math.max(1, ...sources.rows.map(row => row.sent));
  const name = row => row.kind === 'others' ? t('source.others', { count: row.count }) : row.kind === 'none' ? t('source.none') : row.name;
  const heads = [t('source.table.source'), t('source.table.sent'), t('source.table.replied'), t('source.table.interviews')];
  render(element, html`<div class="src"><div class="rh">${heads.map(head => html`<span>${head}</span>`)}</div>${sources.rows.map(row => html`
    <div class="r${row.kind === 'source' ? '' : ' muted'}" data-tip="${name(row)}" data-tip-text="${t('source.tip', { count: row.sent, replied: row.replied, interviews: row.interviews })}">
      <span class="nw">${name(row)}</span><span class="b"><i style="width:${(72 * row.sent / most).toFixed(0)}%"></i><b>${row.sent}</b></span>
      <span>${format.percent(row.replied, row.sent)}</span><span>${format.percent(row.interviews, row.sent)}</span></div>`)}</div>`);
  if (table) {
    const withShare = (part, whole) => t('source.table.share', { count: part, percent: format.percent(part, whole) });
    render(table, html`<table class="tbl" aria-label="${t('chart.sources.title')}"><thead><tr>${heads.map(head => html`<th>${head}</th>`)}</tr></thead>
      <tbody>${sources.rows.map(row => html`<tr><td>${name(row)}</td><td>${row.sent}</td><td>${withShare(row.replied, row.sent)}</td><td>${withShare(row.interviews, row.sent)}</td></tr>`)}</tbody></table>`);
  }
}
