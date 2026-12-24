// Speed felt by real visitors: Core Web Vitals at the 75th percentile, overall, by device and by page (speed report).
import { T } from '../words.js';
import { esc, n, tag } from '../kit.js';
import { card, empty } from '../bricks/card.js';
import { table } from '../bricks/table.js';
import { kpi, kpiGrid } from '../bricks/kpi.js';

const METRICS = Object.keys(T.vitals);
const value = (m, v) => (v?.p75 == null ? '–' : m === 'cls' ? String(v.p75) : n(v.p75) + ' ms');
const cell = (m, v) => (v?.p75 == null ? '–' : `${value(m, v)} ${tag(...T.rating[v.rating])}`);
const byMetric = (first) => [first, ...METRICS.map((m) => ({ label: m.toUpperCase(), html: (x) => cell(m, x[m]) })), { label: T.samples, right: true, text: (x) => n(x.samples) }];

export const speedOverall = {
  id: 'speed-overall',
  view: (d) => (!d.samples
    ? card({ body: empty(T.none) })
    : card({
        title: T.speed,
        hint: `${T.speedHint} ${n(d.samples)} ${T.samples}.`,
        body: kpiGrid(METRICS.map((m) => kpi({ label: T.vitals[m], value: value(m, d.overall[m]), below: d.overall[m].rating ? tag(...T.rating[d.overall[m].rating]) : '' }))),
      })),
};

export const speedDevices = {
  id: 'speed-devices',
  view: (d) => (!d.samples ? '' : card({ title: T.devices, body: table({ records: true, rows: d.devices, empty: T.none, columns: byMetric({ label: '', text: (x) => x.device }) }) })),
};

export const speedPages = {
  id: 'speed-pages',
  view: (d) => (!d.samples ? '' : card({ title: T.pages, hint: T.slowestFirst, body: table({ records: true, rows: d.pages, empty: T.none, columns: byMetric({ label: T.col.page, text: (x) => x.label, title: (x) => x.path }) }) })),
};
