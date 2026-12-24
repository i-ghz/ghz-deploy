// The large panel: the figures of the period are its headers, each with its change against the period before. The one that
// is selected is drawn below, per hour, day or month (overview report).
import { T, LOCALE } from '../words.js';
import { esc, n, pct, dur, day, state } from '../kit.js';
import { changeOf } from '../bricks/kpi.js';
import { chartBox, drawChart } from '../bricks/chart.js';
import { bindTabs } from '../bricks/ranking.js';

const TIMES = [1, 2, 5, 10, 15, 20, 30, 60, 120, 180, 300, 600, 900, 1800, 3600].map((s) => s * 1000);
// `key` is read in d.current, d.previous and each step of d.series. top, round: see ../bricks/chart.js.
const FIGURES = [
  { key: 'visitors', format: n },
  { key: 'pageviews', format: n },
  { key: 'visits', format: n },
  { key: 'avgDuration', format: dur, round: (interval) => TIMES.find((t) => t >= interval) },
  { key: 'bounceRate', format: (v) => pct(v), lowerIsBetter: true, top: 1 },
];
const chosen = () => FIGURES.find((f) => f.key === state.chosen.traffic) ?? FIGURES[0];

const stepLabel = (key, step) => {
  if (step === 'hour') return T.hour(key.slice(11, 13));
  if (step === 'day') return new Date(key + 'T12:00:00Z').toLocaleDateString(LOCALE, { day: 'numeric', month: 'short' });
  return new Date(key + '-15T12:00:00Z').toLocaleDateString(LOCALE, { month: 'short', year: '2-digit' });
};

/** What the numbers cannot say: nothing to compare with, days imported from another tool. */
function remarks(d, site) {
  const lines = [
    (!d.previous || d.previousPart < 0.9) && d.trackingSince && T.noComparison(day(d.trackingSince, site.timezone)),
    d.imported && d.imported.to > d.period.from && d.imported.from < d.period.to && T.imported(day(d.imported.to - 43_200_000, site.timezone)),
  ].filter(Boolean);
  return lines.length ? `<p class="remarks">${lines.join('<br>')}</p>` : '';
}

/** A step from before the first visit was measured, and that no import fills: nobody knows, so it is a gap and not a zero. */
const known = (x) => (x.measured === false && !x.visitors ? Object.fromEntries(Object.entries(x).map(([key, v]) => [key, v === 0 ? null : v])) : x);

function draw(d) {
  const { key, format, top, round } = chosen();
  const told = (x) => FIGURES.map((f) => `<span>${T.kpi[f.key]}: </span><b>${esc(x[f.key] == null ? T.notMeasured : f.format(x[f.key]))}</b>`).join('');
  drawChart(document.querySelector('[data-chart="traffic"]'), {
    rows: d.series.map(known), value: key, format, top, round, label: T.chartOf(T.kpi[key]),
    xLabel: (x) => stepLabel(x.key, d.period.step),
    tip: (x) => `<strong>${stepLabel(x.key, d.period.step)}${x.unfinished ? ` · ${T.unfinished}` : ''}</strong><div class="tip-figures">${told(x)}</div>`,
  });
}

function view(d, site) {
  const open = chosen();
  const head = (f) => {
    const value = d.current[f.key];
    return `<button role="tab" id="traffic-${f.key}" data-tab="${f.key}" aria-selected="${f === open}" tabindex="${f === open ? 0 : -1}">
      <span class="label">${T.kpi[f.key]}</span>
      <span class="reading"><span class="value num">${value == null ? `<span class="dim small">${T.notMeasured}</span>` : esc(f.format(value))}</span>${changeOf(d, f.key, f.lowerIsBetter)}</span></button>`;
  };
  return `<section class="card figures" data-figures>
    <div class="heads" role="tablist" aria-label="${T.figures}">${FIGURES.map(head).join('')}</div>
    <div role="tabpanel" aria-labelledby="traffic-${open.key}">${chartBox('traffic')}</div>${remarks(d, site)}</section>`;
}

function bind(d, site) {
  const card = document.querySelector('[data-figures]');
  bindTabs(card, (key) => {
    state.chosen.traffic = key;
    card.outerHTML = view(d, site);
    bind(d, site);
    document.getElementById(`traffic-${key}`).focus();
  });
  draw(d);
}

export const trafficFigures = { id: 'traffic', view, bind, resize: draw };
