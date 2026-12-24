// Rows of key figures, each against the period before (overview report). The large panel is in traffic-chart.js.
import { T } from '../words.js';
import { esc, n, pct, dur, state } from '../kit.js';
import { addressOf } from '../address.js';
import { card } from '../bricks/card.js';
import { kpi, kpiGrid, changeOf } from '../bricks/kpi.js';

// Every figure of a report, and how to write it. The second value: lower is better.
const FORMAT = {
  visitors: [n],
  pageviews: [n],
  avgDuration: [dur],
  bounceRate: [(v) => pct(v), true],
};

const row = (keys, d) => kpiGrid(keys.map((key) => {
  const [format, lowerIsBetter] = FORMAT[key];
  const value = d.current[key];
  return kpi({
    label: T.kpi[key],
    value: value == null ? `<span class="dim small">${T.notMeasured}</span>` : format(value),
    below: changeOf(d, key, lowerIsBetter),
  });
}));

/** In the overview of a project: its last 7 days, and the way to the rest. */
export const lastWeek = {
  id: 'last-week',
  view: (d) => card({
    title: T.lastWeek,
    actions: `<a class="pill" href="${esc(addressOf({ ...state, tab: 'analytics', period: '7d', item: '' }))}">${T.openAnalytics}</a>`,
    body: row(['visitors', 'pageviews', 'avgDuration', 'bounceRate'], d),
  }),
};

export const visitDetails = { id: 'visit-details', view: (d) => card({ body: row(['pageviews', 'avgDuration', 'bounceRate'], d) }) };
