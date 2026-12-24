// The figures of Analytics, against a few visits counted by hand: the totals, the chart and every list.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { openDb } from '../lib/db.mjs';
import { runReport } from '../lib/reports/index.mjs';
import { inThread } from '../lib/reports/runner.mjs';
import { numberSet } from '../lib/reports/common.mjs';
import { state } from '../public/ui/kit.js';
import { T } from '../public/ui/words.js';
import { trafficFigures } from '../public/ui/blocks/traffic-chart.js';
import { pages, referrers, countries, goals } from '../public/ui/blocks/audience.js';

const MEMORY = 128; // MB of the thread in the test of a flood: less than its 256
const SITE = 'aaaaaaaaaaaa';
const at = (text) => Date.parse(`2026-${text}:00Z`);
const DATES = { period: 'custom', from: '2026-03-02', to: '2026-03-03' }; // compared with 28 February and 1 March

// id, visitor, when, pages, seconds, source, channel, country, region, city, device, browser, system, and the rest
const VISITS = [
  ['v1', 'ann', '03-02T09:00', ['/', '/pricing'], 100, 'google', 'search', 'FR', 'Bretagne', 'Rennes', 'desktop', 'Firefox', 'Linux'],
  ['v2', 'ann', '03-03T10:00', ['/pricing', '/thanks'], 60, 'direct', 'direct', 'FR', 'Bretagne', 'Rennes', 'desktop', 'Firefox', 'Linux'],
  ['v3', 'ben', '03-02T11:00', ['/'], 0, 'newsletter', 'email', 'US', 'Illinois', 'Springfield', 'mobile', 'Safari', 'iOS', { medium: 'email', campaign: 'spring' }],
  ['v4', 'cid', '03-02T12:00', ['/docs', '/'], 30, 'blog.example.com', 'referral', 'US', 'Oregon', 'Springfield', 'desktop', 'Chrome', 'Windows'],
  ['v5', 'dan', '03-03T08:00', ['/docs'], 10, 'blog.example.com', 'referral', null, null, null, 'mobile', 'Chrome', 'Android'],
  ['v6', 'eve', '03-03T20:00', ['/pricing'], 0, 'google', 'search', 'FR', null, null, 'mobile', 'Safari', 'iOS'],
  ['v7', 'fay', '02-28T10:00', ['/'], 0, 'google', 'search', 'FR', null, null, 'mobile', 'Safari', 'iOS'],
  ['v8', 'ann', '03-01T10:00', ['/', '/docs'], 20, 'google', 'search', 'US', null, null, 'desktop', 'Firefox', 'Linux'],
];
// when, visitor, visit, kind, what, text
const EVENTS = [
  ['03-02T09:01', 'ann', 'v1', 'goal', 'signup'], ['03-02T09:02', 'ann', 'v1', 'goal', 'signup'], ['03-02T11:00', 'ben', 'v3', 'goal', 'signup'], ['03-02T12:01', 'cid', 'v4', 'goal', 'contact'],
  ['03-02T09:03', 'ann', 'v1', 'click', 'https://www.docs.example.org/a/', 'The docs'], ['03-03T10:00', 'ann', 'v2', 'click', 'https://www.docs.example.org/a/', 'The docs'],
  ['03-02T12:02', 'cid', 'v4', 'click', 'mailto:hello@example.com', 'Write to us'], ['03-02T12:02', 'cid', 'v4', 'click', 'https://shop.example.com/pricing', 'Prices'], ['03-02T12:02', 'cid', 'v4', 'click', '/pricing', 'Prices'],
];

function insert(db, table, row) {
  const names = Object.keys(row);
  db.run(`INSERT INTO ${table} (${names.join()}) VALUES (${names.map(() => '?').join()})`, ...Object.values(row));
}
function report(t, query = {}) {
  const db = openDb(':memory:');
  t.after(() => db.close());
  insert(db, 'sites', { id: SITE, name: 'Shop', domain: 'shop.example.com', timezone: 'UTC', created_at: at('02-28T00:00') });
  for (const [id, visitor, when, paths, seconds, source, channel, country, region, city, device, browser, os, more] of VISITS) {
    const ts = at(when);
    insert(db, 'visits', { site: SITE, id, visitor, started_at: ts, last_at: ts + seconds * 1000, pages: paths.length, duration: seconds * 1000, entry: paths[0], exit: paths.at(-1), source, channel, country, region, city, device, browser, os, ...more });
    paths.forEach((path, i) => insert(db, 'events', { site: SITE, ts: ts + i * 1000, visitor, visit: id, kind: 'view', path }));
  }
  for (const [when, visitor, visit, kind, ref, text = null] of EVENTS) insert(db, 'events', { site: SITE, ts: at(when), visitor, visit, kind, path: '/', ref, text });
  return JSON.parse(JSON.stringify(runReport(db, db.get('SELECT * FROM sites'), 'overview', { ...DATES, ...query })));
}
const pick = (row, names) => names.map((name) => row[name]);
/** A list as { key: visitors }. */
const table = (rows) => Object.fromEntries(rows.map((row) => [row.key ?? row.path ?? 'null', row.visitors]));
const FIGURES = ['visitors', 'visits', 'pageviews', 'avgDuration', 'bounceRate'];

test('the totals', (t) => {
  const { current, previous } = report(t);
  assert.deepEqual(pick(current, FIGURES), [5, 6, 9, 33_333, 0.5]);
  assert.deepEqual(pick(previous, FIGURES), [2, 2, 3, 10_000, 0.5]);
});

test('each step of the chart has every figure', (t) => {
  const { series } = report(t, { from: '2026-02-28', to: '2026-03-04' }); // five dates: a step is a day
  assert.deepEqual(pick(series[2], FIGURES), [3, 3, 5, 43_333, 1 / 3]);
  assert.deepEqual(pick(series[3], FIGURES), [3, 3, 4, 23_333, 2 / 3]);
  assert.deepEqual(pick(series[4], FIGURES), [0, 0, 0, null, null], 'nobody came: no average');
});

test('the lists: the visitors of each row', (t) => {
  const o = report(t);
  assert.deepEqual(table(o.countries), { FR: 2, US: 2, null: 1 });
  assert.deepEqual(table(o.regions), { 'FR~Bretagne': 1, 'US~Oregon': 1, 'US~Illinois': 1 });
  assert.deepEqual(o.cities.map((x) => pick(x, ['key', 'label', 'visitors'])).sort(), [['FR~Bretagne~Rennes', 'Rennes', 1], ['US~Illinois~Springfield', 'Springfield', 1], ['US~Oregon~Springfield', 'Springfield', 1]], 'two towns with one name stay two');
  assert.deepEqual(table(o.devices), { mobile: 3, desktop: 2 });
  assert.deepEqual(table(o.browsers), { Safari: 2, Chrome: 2, Firefox: 1 });
  assert.deepEqual(table(o.systems), { iOS: 2, Linux: 1, Windows: 1, Android: 1 });
  assert.deepEqual(table(o.sources), { google: 2, 'blog.example.com': 2, newsletter: 1, direct: 1 }, 'who came twice, from two sources, is in both');
  assert.deepEqual(table(o.channels), { search: 2, referral: 2, email: 1, direct: 1 });
  assert.deepEqual(table(o.entries), { '/pricing': 2, '/': 2, '/docs': 2 });
  assert.deepEqual(table(o.exits), { '/pricing': 2, '/': 2, '/thanks': 1, '/docs': 1 });
  assert.deepEqual(o.pages.map((p) => pick(p, ['path', 'views', 'visitors', 'entries', 'fromSearch'])), [['/', 3, 3, 2, 1], ['/pricing', 3, 2, 2, 1], ['/docs', 2, 2, 2, 0], ['/thanks', 1, 1, 0, 0]]);
  assert.deepEqual(o.utm.map((x) => pick(x, ['name', 'value', 'visitors'])), [['medium', 'email', 1], ['campaign', 'spring', 1]]);
  assert.deepEqual(o.measures, { regions: true, cities: true });
});

test('goals and links: who, how many times, from where', (t) => {
  const { goals: reached, links } = report(t);
  assert.deepEqual(reached, [
    { name: 'signup', visitors: 2, count: 3, sources: [{ source: 'google', label: 'Google', visitors: 1 }, { source: 'newsletter', label: 'newsletter', visitors: 1 }] },
    { name: 'contact', visitors: 1, count: 1, sources: [{ source: 'blog.example.com', label: 'blog.example.com', visitors: 1 }] },
  ]);
  assert.deepEqual(links, [
    { href: 'https://www.docs.example.org/a/', label: 'docs.example.org/a', text: 'The docs', visitors: 1, clicks: 2 },
    { href: 'mailto:hello@example.com', label: 'mailto:hello@example.com', text: 'Write to us', visitors: 1, clicks: 1 },
  ], 'the pages of the site itself are not links to follow outside');
});

test('made-up sources, pages, goals and links by the thousand: the report still fits in its memory', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-overview-')), file = join(dir, 'flood.db'), db = openDb(file), n = 110_000, from = Date.now() - 3_600_000;
  insert(db, 'sites', { id: SITE, name: 'Shop', domain: 'shop.example.com', created_at: from });
  const rows = `WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ${n}), x AS (SELECT i, i || '${'x'.repeat(280)}' AS made FROM n)`;
  db.raw.exec(`${rows} INSERT INTO visits (site, id, visitor, started_at, last_at, pages, entry, exit, source, channel, medium, campaign, country, region, city) SELECT '${SITE}', 'v' || i, 'p' || i, ${from} + i, ${from} + i, 1, made, made, made, 'referral', made, made, made, made, made FROM x`);
  for (const [kind, ref] of [['goal', "'signup'"], ['goal', 'made'], ['click', "'https://' || made"]]) db.raw.exec(`${rows} INSERT INTO events (site, ts, visitor, visit, kind, path, ref, text) SELECT '${SITE}', ${from} + i, 'p' || i, 'v' || i, '${kind}', '/', ${ref}, made FROM x`);
  const run = inThread(file, { memory: MEMORY });
  t.after(() => (run.stop(), db.close(), rmSync(dir, { recursive: true })));
  const o = JSON.parse((await run({ site: db.get('SELECT * FROM sites'), name: 'overview', query: { period: '7d' } })).text);
  assert.deepEqual([o.current.visitors, o.goals.length, o.goals[0].name, o.goals[0].visitors, o.links.length, o.cities.length], [n, 12, 'signup', n, 12, 12]);
  assert.deepEqual([o.entries[0].key, o.entries[0].visitors], ['other', n - 10_000]);
});

test('the set of numbers of a report stops before it takes all the memory', () => {
  const set = numberSet(2 ** 13), known = new Set();
  for (let i = 0; i < 4000; i += 1) {
    const n = (i % 3000) * 851_968 + (i % 7);
    assert.equal(set.add(n), !known.has(n));
    known.add(n);
  }
  assert.throws(() => Array.from({ length: 10_000 }, (_, i) => set.add(i)), /too much memory/);
});

test('the page: every list, what is not measured, and names that try to be markup', (t) => {
  const site = { id: SITE, timezone: 'UTC' }, d = report(t);
  state.chosen = {};
  assert.match(trafficFigures.view(d, site), /Visitors[^]*>5<[^]*Bounce rate[^]*50%/);
  state.chosen = { countries: 'cities' };
  assert.match(countries.view(d, site), /Springfield <small>Oregon, United States<\/small>/);
  assert.match(goals.view(d, site), /signup <small>Google 1 · newsletter 1<\/small>/);

  const none = { ...d, regions: [], cities: [], goals: [], measures: { regions: false, cities: false } };
  const shown = countries.view(none, site);
  assert.doesNotMatch(shown, /Cities</, 'a list that this site never had is not shown empty');
  assert.ok(shown.includes(T.lists.noPlaces));
  assert.match(goals.view(none, site), /No goal reached/);

  const bad = '<img src=x>';
  state.chosen = { pages: 'links' };
  assert.doesNotMatch(pages.view({ ...d, links: [{ href: bad, label: bad, text: bad, visitors: 1, clicks: 1 }] }, site), /<img/);
  assert.doesNotMatch(referrers.view({ ...d, sources: [{ source: bad, label: bad, channel: bad, visitors: 1 }] }, site), /<img/);
  assert.doesNotMatch(goals.view({ ...d, goals: [{ name: bad, visitors: 1, count: 1, sources: [{ label: bad, visitors: 1 }] }] }, site), /<img/);
  state.chosen = {};
});
