// The Analytics page: what its panel, its chart and its lists get from the overview report, and what they say about it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { openDb } from '../lib/db.mjs';
import { T } from '../public/ui/words.js';
import { state } from '../public/ui/kit.js';
import { change } from '../public/ui/bricks/kpi.js';
import { trafficFigures } from '../public/ui/blocks/traffic-chart.js';
import { referrers, countries, pages } from '../public/ui/blocks/audience.js';
import analytics from '../public/ui/tabs/analytics.js';
import reading from '../public/ui/tabs/reading.js';
import { runReport } from '../lib/reports/index.mjs';

const SITE = 'aaaaaaaaaaaa', DAY = 86_400_000;
const site = { id: SITE, timezone: 'UTC' };

/** Visits made up by `fill`, then query => the overview report, as the page receives it. */
function start(t, fill) {
  const db = openDb(':memory:');
  t.after(() => db.close());
  db.run("INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES (?, 'Shop', 'shop.example.com', 'UTC', '{}', 0)", SITE);
  let n = 0;
  fill((at, { pages: seen = 1, source = 'direct', medium = null, campaign = null, country = 'US', entry = '/' } = {}) => {
    const id = `v${++n}`;
    db.run('INSERT INTO visits (site, id, visitor, started_at, last_at, pages, duration, entry, exit, source, channel, medium, campaign, country) VALUES (?, ?, ?, ?, ?, ?, 1000, ?, ?, ?, ?, ?, ?, ?)', SITE, id, id, at, at, seen, entry, entry, source, 'direct', medium, campaign, country);
    db.run("INSERT INTO events (site, ts, visitor, visit, kind, path) VALUES (?, ?, ?, ?, 'view', ?)", SITE, at, id, id, entry);
  });
  return (query) => JSON.parse(JSON.stringify(runReport(db, db.get('SELECT * FROM sites'), 'overview', Object.fromEntries(new URLSearchParams(query)))));
}

test('a falling bounce rate is good news, a falling number of visitors is not', () => {
  assert.match(change(0.4, 0.5, true), /delta up.*-20%/);
  assert.match(change(0.6, 0.5, true), /delta down.*\+20%/);
  assert.match(change(40, 50), /delta down.*-20%/);

  const d = { current: { visitors: 40, pageviews: 60, bounceRate: 0.4 }, previous: { visitors: 50, pageviews: 60, bounceRate: 0.5 }, period: { from: 0, to: 1, step: 'day' }, series: [] };
  const heads = trafficFigures.view(d, site).split('<button').slice(1);
  assert.equal(heads.length, 5);
  assert.match(heads[0], /Visitors[^]*>40<[^]*delta down/);
  assert.match(heads[4], /Bounce rate[^]*40%[^]*delta up/);
  assert.match(trafficFigures.view({ ...d, current: { visitors: 0, pageviews: 0, bounceRate: null }, previous: null }, site), /not measured/);
});

test('the step going on now is marked unfinished, and steps that have not come are left out', (t) => {
  const now = Date.now();
  const report = start(t, (visit) => (visit(now), visit(now, { pages: 3 }), visit(now - 3 * DAY)));
  for (const period of ['today', '7d', '30d', '90d', '12m']) {
    const { series } = report(`period=${period}`);
    assert.equal(series.at(-1).unfinished, true, period);
    assert.ok(series.slice(0, -1).every((s) => !s.unfinished), period);
  }
  const week = report('period=7d').series;
  assert.deepEqual([week.at(-1).visitors, week.at(-1).visits, week.at(-1).bounceRate], [2, 2, 0.5]);
  assert.equal(week.at(-2).bounceRate, null, 'nobody came: no rate');
  assert.ok(!report('period=yesterday').series.at(-1).unfinished);

  const iso = (at) => new Date(at).toISOString().slice(0, 10);
  const { series } = report(`period=custom&from=${iso(now - 2 * DAY)}&to=${iso(now + 5 * DAY)}`);
  assert.equal(series.at(-1).key, iso(now), 'exact dates past today stop at today');
});

test('the pages that show the overview report of a period ask for the same one: it is computed once', () => {
  const asked = [analytics, reading].map((tab) => tab.data(site, 'period=12m'));
  assert.equal(new Set(asked).size, 1, asked.join(' '));
});

test('UTM parameters, shares, and the whole list on request', (t) => {
  const now = Date.now();
  const report = start(t, (visit) => {
    for (let i = 0; i < 300; i++) visit(now, { source: `site-${i % 20}.example`, entry: `/page-${i % 45}`, country: i ? 'US' : 'FR' });
    visit(now, { medium: 'email', campaign: 'spring-letter' }), visit(now, { medium: 'email', campaign: '<img src=x>' });
  });
  const short = report('period=7d'), full = report('period=7d&full=1');
  assert.deepEqual([short.pages.length, full.pages.length, (report('period=7d&pages=200')).pages.length], [30, 46, 46]);
  assert.equal(short.sources.length, 21, 'sources are always whole');
  assert.deepEqual(full.current, short.current);
  const { name, value, visitors } = short.utm.find((u) => u.name === 'medium');
  assert.deepEqual({ name, value, visitors }, { name: 'medium', value: 'email', visitors: 2 });
  assert.equal(short.utm.filter((u) => u.name === 'campaign').length, 2);

  state.chosen = {};
  assert.match(referrers.view(short), /aria-selected="true"[^>]*>Sources/);
  assert.ok(referrers.view(short).includes(T.showAll) && pages.view(short).includes(T.showAll));
  state.chosen = { referrers: 'utm' };
  const utm = referrers.view(short);
  assert.match(utm, /utm_medium<\/small> email/);
  assert.match(utm, /&lt;img src=x&gt;/);
  assert.doesNotMatch(utm, /<img|Show all/);
  assert.match(referrers.view({ ...short, utm: [] }), /No visit came from a link with utm_/);
  assert.match(countries.view(short), /🇺🇸[^]*United States[^]*100%[^]*🇫🇷[^]*France[^]*&lt;1%/);
});
