// What is stored: all of it leaves with its site, and nothing counts twice.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createApp } from '../server.mjs';
import { openDb } from '../lib/db.mjs';
import { runReport } from '../lib/reports/index.mjs';
import { buckets, period } from '../lib/time.mjs';
import { importHistory } from '../lib/history.mjs';
import summary from '../lib/reports/summary.mjs';
import { eraseOld } from '../lib/keep.mjs';
import { collect } from '../lib/collect/index.mjs';

const DAY = 86_400_000;
const [ONE, TWO] = ['aaaaaaaaaaaa', 'bbbbbbbbbbbb'];
const addSite = (db, id, name = 'Shop') => db.run('INSERT INTO sites (id, name, domain, created_at) VALUES (?, ?, ?, 0)', id, name, `${id}.example.com`);

test('a deleted site leaves nothing in any table, and the others keep everything', async (t) => {
  const { server, db } = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', github: {}, trustProxy: 'none' });
  t.after(() => server.close());
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  const login = await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' });
  const cookie = login.headers.get('set-cookie').split(';')[0];
  [ONE, TWO].forEach((id) => addSite(db, id));
  // One row per site in every table that has a `site` column, read from the schema: a table added later is checked too.
  const columns = (table) => db.all(`SELECT * FROM pragma_table_info('${table}')`);
  const tables = db.all("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%'").map((r) => r.name).filter((n) => columns(n).some((c) => c.name === 'site'));
  assert.ok(tables.includes('history') && tables.length >= 6, tables.join());
  for (const table of tables) {
    const needed = columns(table).filter((c) => c.name !== 'site' && c.notnull && c.dflt_value === null); // an automatic id is not `notnull`
    for (const site of [ONE, TWO]) {
      const names = ['site', ...needed.map((c) => c.name)];
      db.run(`INSERT INTO ${table} (${names.join()}) VALUES (${names.map(() => '?').join()})`, site, ...needed.map((c) => (c.type === 'TEXT' ? `x ${site}` : 1)));
    }
  }
  const removed = await fetch(`${base}/api/sites/${ONE}`, { method: 'DELETE', headers: { cookie } });
  assert.equal(removed.status, 200);
  const left = (site) => Object.fromEntries(tables.map((n) => [n, db.get(`SELECT COUNT(*) AS n FROM ${n} WHERE site = ?`, site).n]));
  assert.deepEqual(left(ONE), Object.fromEntries(tables.map((n) => [n, 0])));
  assert.deepEqual(left(TWO), Object.fromEntries(tables.map((n) => [n, 1])));
  // The same rows, too old for a site that keeps 90 days. These tables say nothing about a visitor: a new one is erased by lib/keep.mjs, or written here.
  const stay = ['history', 'left_out', 'past_deploys'];
  db.run('UPDATE history SET ts = ts - ?', 2 * DAY); // before the first visit: such a day counts
  db.run('UPDATE sites SET keep_days = 90 WHERE id = ?', TWO);
  await eraseOld(db);
  assert.deepEqual(tables.filter((n) => left(TWO)[n]).sort(), stay);
});

test('who is online is read from the last minutes, not from every visit of the site', () => {
  const db = openDb(':memory:');
  const plan = db.all('EXPLAIN QUERY PLAN SELECT COUNT(DISTINCT visitor) AS n FROM visits WHERE site = ? AND last_at > ?', ONE, Date.now() - DAY).map((r) => r.detail).join(' | ');
  assert.match(plan, /visits_last \(site=\? AND last_at>\?\)/);
  db.close();
});

test('a page few people read now, and many in the old tool, keeps all its views in every list', () => {
  const db = openDb(':memory:');
  addSite(db, ONE);
  const site = db.get('SELECT * FROM sites'), now = Date.now();
  const view = (path, i) => db.run("INSERT INTO events (site, ts, visitor, visit, kind, path) VALUES (?, ?, ?, ?, 'view', ?)", ONE, now - 3_600_000, `v${i}`, `x${i}`, path);
  db.run("INSERT INTO visits (site, id, visitor, started_at, last_at) VALUES (?, 'x0', 'v0', ?, ?)", ONE, now - 3_600_000, now - 3_600_000);
  for (let p = 0; p < 40; p++) for (let i = 0; i < 3; i++) view(`/page-${p}`, i);
  view('/famous', 1);
  db.run("INSERT INTO history (site, ts, dim, key, visitors, pageviews, origin) VALUES (?, ?, 'page', '/famous', 80, 100, 'vercel')", ONE, now - 5 * DAY);
  const views = (report) => report.find((p) => p.path === '/famous')?.views;
  assert.deepEqual([views(runReport(db, site, 'overview', { period: '30d' }).pages), views(runReport(db, site, 'pages', { period: '30d' }))], [101, 101]);
  db.close();
});

test('a date lasts as long as it does where the site is, also when the clocks change', () => {
  const HOUR = 3_600_000;
  const dates = (timezone, from, to = from) => period({ period: 'custom', from, to }, { timezone, created_at: 0 });
  const hours = (r) => (r.to - r.from) / HOUR;
  for (const [timezone, date, length, starts] of [
    ['Europe/Paris', '2026-03-29', 23, '2026-03-28T23:00Z'], ['Europe/Paris', '2026-10-25', 25, '2026-10-24T22:00Z'], ['Europe/Paris', '2026-06-01', 24, '2026-05-31T22:00Z'],
    ['UTC', '2026-03-29', 24, '2026-03-29T00:00Z'], ['Asia/Kathmandu', '2026-03-29', 24, '2026-03-28T18:15Z'],
    ['America/New_York', '2026-03-08', 23, '2026-03-08T05:00Z'], ['Pacific/Auckland', '2026-04-05', 25, '2026-04-04T11:00Z'],
    ['America/Santiago', '2026-09-06', 23, '2026-09-06T04:00Z'], // there, the clocks go from midnight to one
  ]) {
    const r = dates(timezone, date);
    assert.deepEqual([hours(r), r.from, r.step], [length, Date.parse(starts), 'hour'], `${timezone} ${date}`);
    // Every moment is in one date only: the next one starts where this one ends.
    assert.equal(dates(timezone, new Date(Date.parse(date) + DAY).toISOString().slice(0, 10)).from, r.to);
  }
  const paris = { timezone: 'Europe/Paris', created_at: 0 };
  // Late in the evening of each change: today starts at midnight, and the 7 days at the midnight of the first.
  assert.equal(period({ period: 'today' }, paris, Date.parse('2026-03-29T20:00Z')).from, Date.parse('2026-03-28T23:00Z'));
  assert.equal(period({ period: 'today' }, paris, Date.parse('2026-10-25T20:00Z')).from, Date.parse('2026-10-24T22:00Z'));
  assert.equal(period({ period: '7d' }, paris, Date.parse('2026-04-01T10:00Z')).from, Date.parse('2026-03-25T23:00Z'));
  assert.equal(hours(period({ period: 'yesterday' }, paris, Date.parse('2026-10-26T10:00Z'))), 25);
  // Whole dates are compared with as many whole dates; two of them are still drawn by the hour.
  assert.deepEqual(dates('Europe/Paris', '2026-03-29', '2026-03-30').previous, { from: Date.parse('2026-03-26T23:00Z'), to: Date.parse('2026-03-28T23:00Z') });
  assert.equal(dates('Europe/Paris', '2026-10-24', '2026-10-25').step, 'hour');
  const week = dates('Europe/Paris', '2026-10-22', '2026-10-28');
  assert.deepEqual(buckets(week, 'Europe/Paris'), [22, 23, 24, 25, 26, 27, 28].map((d) => `2026-10-${d}`));
  assert.equal(dates('UTC', '2026-02-99').from, period({ period: 'today' }, { timezone: 'UTC' }).from, 'not a date');
  for (const p of ['constructor', '__proto__', 'nothing', '']) assert.equal(period({ period: p }, paris).from, period({ period: '30d' }, paris).from, 'a period that does not exist is 30 days');
  assert.ok(Number.isFinite(dates('UTC', '2026-05-10', '2026-05-01').previous.from), 'the wrong way round');
});

test('the last imported day counts when the first visit measured here is at midnight sharp, and never twice', () => {
  const midnight = Math.floor(Date.now() / DAY) * DAY - 2 * DAY;
  for (const [first, views] of [[midnight, 22], [midnight + 1, 22], [midnight - 1, 0]]) {
    const db = openDb(':memory:');
    addSite(db, ONE);
    db.run("UPDATE sites SET timezone = 'UTC'");
    db.run("INSERT INTO history (site, ts, dim, key, visitors, pageviews, origin) VALUES (?, ?, 'total', '', 20, 22, 'vercel')", ONE, midnight - DAY / 2);
    db.run("INSERT INTO visits (site, id, visitor, started_at, last_at, pages) VALUES (?, 'x1', 'v1', ?, ?, 1)", ONE, first, first);
    const o = runReport(db, db.get('SELECT * FROM sites'), 'overview', { period: '30d' });
    assert.equal(o.current.pageviews, views + 1, `${first - midnight} ms after midnight`);
    db.close();
  }
});

test('an imported day is the same date wherever the site is, and the days before anything was measured are not zero', () => {
  for (const timezone of ['Pacific/Auckland', 'Pacific/Kiritimati', 'Pacific/Pago_Pago', 'America/New_York', 'UTC']) {
    const db = openDb(':memory:');
    addSite(db, ONE);
    db.run('UPDATE sites SET timezone = ?', timezone);
    importHistory(db, ONE, 'other', ['2026-03-10', '2026-03-11'].flatMap((day, i) => [
      { day, dim: 'total', visitors: 10 + i, pageviews: 20 + i, bounces: 5 }, { day, dim: 'page', key: '/old', visitors: 10 + i, pageviews: 20 + i }]));
    const noon = Date.parse('2026-03-14T00:00Z');
    db.run("INSERT INTO visits (site, id, visitor, started_at, last_at, pages, duration, entry) VALUES (?, 'x1', 'v1', ?, ?, 1, 0, '/')", ONE, noon, noon);
    const read = (from, to = from) => runReport(db, db.get('SELECT * FROM sites'), 'overview', { period: 'custom', from, to });
    const totals = (o) => ['visitors', 'pageviews', 'visits', 'avgDuration', 'bounceRate'].map((k) => o.current[k]);
    assert.deepEqual(read('2026-03-09', '2026-03-12').series.map((s) => [s.key, s.visitors]), [['2026-03-09', 0], ['2026-03-10', 10], ['2026-03-11', 11], ['2026-03-12', 0]], timezone);
    assert.deepEqual(totals(read('2026-03-10')), [10, 20, null, null, 0.5], `${timezone}: the other tool counts no visit`);
    assert.deepEqual(read('2026-03-10').pages.map((p) => [p.path, p.views, p.entries, p.fromSearch, p.fromAi]), [['/old', 20, null, null, null]]);
    for (const empty of ['2026-03-01', '2026-03-12']) assert.deepEqual(totals(read(empty)), [null, null, null, null, null], `${timezone} ${empty}`);
    assert.deepEqual(totals(read('2026-03-20')), [0, 0, 0, null, null], 'measured, and nobody came');
    const { from, to } = read('2026-03-20').imported, local = (ts) => new Date(ts).toLocaleString('sv', { timeZone: timezone });
    assert.deepEqual([from, to].map(local), ['2026-03-10 00:00:00', '2026-03-12 00:00:00']);
    db.close();
  }
});

test('a source has the channel most of its visits came by: an ad on a search engine is an ad', () => {
  const db = openDb(':memory:');
  addSite(db, ONE);
  const now = Date.now();
  [['google', 'paid'], ['google', 'paid'], ['google', 'search'], ['bing', 'search']].forEach(([source, channel], i) =>
    db.run('INSERT INTO visits (site, id, visitor, started_at, last_at, source, channel) VALUES (?, ?, ?, ?, ?, ?, ?)', ONE, `x${i}`, `v${i}`, now - 60_000, now - 60_000, source, channel));
  const site = db.get('SELECT * FROM sites'), want = [['google', 'paid', 3], ['bing', 'search', 1]];
  assert.deepEqual(runReport(db, site, 'overview', { period: '7d' }).sources.map((s) => [s.source, s.channel, s.visitors]), want);
  assert.deepEqual(summary(db)[0].sources.map((s) => [s.source, s.channel, s.visitors]), want);
  db.close();
});

test('the summary counts the imported days too', () => {
  const db = openDb(':memory:');
  addSite(db, ONE);
  const now = Date.now(), date = (days) => new Date(now - days * DAY).toISOString().slice(0, 10);
  importHistory(db, ONE, 'other', [3, 10].flatMap((days) => [{ day: date(days), dim: 'total', visitors: 40, pageviews: 90 }, { day: date(days), dim: 'source', key: 'google', visitors: 30, pageviews: 60 }]));
  db.run("INSERT INTO visits (site, id, visitor, started_at, last_at, source, channel) VALUES (?, 'x1', 'v1', ?, ?, 'google', 'search')", ONE, now, now);
  const [site] = summary(db);
  assert.deepEqual([site.period, site.sources], [{ days: 7, visitors: 41, previousVisitors: 40 }, [{ source: 'google', channel: 'search', visitors: 31 }]]);
  db.close();
});

test('the speed of a page counts every measure of the period', () => {
  const db = openDb(':memory:');
  addSite(db, ONE);
  db.raw.exec(`WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 40000)
    INSERT INTO vitals (site, ts, path, device, lcp, cls) SELECT '${ONE}', ${Date.now() - DAY} + i, CASE WHEN i <= 20000 THEN '/slow' ELSE '/fast' END, 'mobile', CASE WHEN i <= 20000 THEN 9000 ELSE 1000 END, 0.0514 FROM n`);
  const { samples, overall, devices, pages } = runReport(db, db.get('SELECT * FROM sites'), 'speed', { period: '7d' });
  assert.deepEqual([samples, overall.lcp, overall.cls, overall.inp], [40000, { p75: 9000, rating: 'poor' }, { p75: 0.051, rating: 'good' }, { p75: null, rating: null }]);
  assert.deepEqual([devices.map((d) => d.samples), pages.map((p) => [p.path, p.samples, p.lcp.p75])], [[40000], [['/slow', 20000, 9000], ['/fast', 20000, 1000]]]);
  db.close();
});

test('a page on the computer of who writes the site counts when its tag asks for it, not a page of another site', () => {
  const db = openDb(':memory:');
  addSite(db, ONE);
  db.run('UPDATE sites SET config = ?', JSON.stringify({ exclude: ['/private/*'] }));
  const send = (u, origin = new URL(u).origin) => collect(db, { s: ONE, u, k: 'view', v: 'abcdef0123456789abcdef01', x: 'bbcdef0123456789abcdef01' }, { ip: '192.0.2.1', headers: { origin, 'user-agent': 'x' } });
  for (const u of ['http://localhost:3000/a', 'http://127.0.0.1:8080/a', 'http://[::1]/a', 'http://my-mac.local/a', `https://www.${ONE}.example.com/a`]) assert.equal(send(u).status, 204, u);
  for (const u of ['https://localhost.example.net/a', 'https://127.0.0.1.example.net/a', 'https://example.net/a']) assert.equal(send(u).status, 403, u);
  assert.equal(send('http://localhost/a', 'https://example.net').status, 403, 'the browser says where the page is');
  assert.deepEqual([send('http://localhost/private/notes').why, send('http://localhost/privately').why], ['excluded', undefined]);
  db.close();
});
