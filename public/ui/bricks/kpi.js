// Key figures, their change against the previous period.
import { T } from '../words.js';
import { pct } from '../kit.js';

export function change(value, before, invert = false) {
  if (before == null || value == null) return '';
  if (before === 0) return value > 0 ? `<span class="delta up">${T.isNew}</span>` : '';
  const ch = (value - before) / Math.abs(before);
  const flat = Math.abs(ch) < 0.005;
  const good = invert ? ch < 0 : ch > 0;
  return `<span class="delta ${flat ? '' : good ? 'up' : 'down'}" title="${T.vsPrevious}">${flat ? pct(0) : (ch > 0 ? '+' : '') + pct(ch)}</span>`;
}

/** The change of one figure of a report. None when less than nine tenths of the period before were measured: it would tell nothing. */
export function changeOf(d, key, lowerIsBetter) {
  if (d.previousPart < 0.9) return '';
  const days = key === 'visitors' && d.byDay; // both periods counted the same way (lib/reports/overview.mjs)
  return days ? change(days.current, days.previous, lowerIsBetter) : change(d.current[key], d.previous?.[key], lowerIsBetter);
}

export const kpi = ({ label, value, below = '' }) =>
  `<div class="kpi"><div class="label">${label}</div><div class="reading"><div class="value num">${value}</div>${below}</div></div>`;

export const kpiGrid = (items, style = '') => `<section class="kpis ${style}">${items.join('')}</section>`;
