// Days imported from another tool, next to the days measured here: the bounce rate, the comparisons, the periods.
import test from 'node:test';
import assert from 'node:assert/strict';
import { openDb } from '../lib/db.mjs';
import { importHistory } from '../lib/history.mjs';
import { vercelRows } from '../lib/import/vercel.mjs';
import { runReport } from '../lib/reports/index.mjs';
import { changeOf } from '../public/ui/bricks/kpi.js';

const DAY = 86_400_000, SITE = 'a1b2c3d4e5f6';
const today = Math.floor(Date.now() / DAY) * DAY;
const ago = (days) => new Date(today - days * DAY).toISOString();

/** A site in UTC, added two days ago, with `days` imported: [[days ago, visitors, page views, bounces?]]. */
function site(t, days) {
  const db = openDb(':memory:');
  t.after(() => db.close());
  db.run("INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES (?, 'One', 'one.example.com', 'UTC', '{}', ?)", SITE, today - 2 * DAY);
  importHistory(db, SITE, 'vercel', days.map(([n, visitors, pageviews, bounces]) => ({ day: ago(n), dim: 'total', visitors, pageviews, ...(bounces == null ? {} : { bounces }) })));
  let id = 0;
  return {
    db,
    visit: (n, visitor, pages = 1) => db.run('INSERT INTO visits (site, id, visitor, started_at, last_at, pages) VALUES (?, ?, ?, ?, ?, ?)', SITE, `v${++id}`, visitor, today - n * DAY + 1000, today - n * DAY + 2000, pages),
    read: (period, dates) => runReport(db, db.get('SELECT * FROM sites'), 'overview', { period, ...dates }),
  };
}

test('the bounce rate counts the imported days, only those for which it is known', (t) => {
  const s = site(t, [[5, 10, 30, 4], [4, 90, 100]]);
  s.visit(1, 'ann'), s.visit(1, 'ben', 3);
  const o = s.read('7d');
  assert.equal(o.current.bounceRate, 5 / 12, '4 of 10 imported, 1 of 2 measured here');
  assert.deepEqual(o.series.map((x) => x.bounceRate).filter((x) => x !== null), [0.4, 0.5], 'a day nobody knows is not 0');
  assert.equal('bouncesOf' in o.series[0], false);
});

test('Vercel: bounces go with their day, and an export without them still imports', (t) => {
  const days = [{ timestamp: ago(5), visitors: 10, pageviews: 30 }, { timestamp: ago(4), visitors: 3, pageviews: 3 }];
  const rows = vercelRows({ days, requestPath: [{ timestamp: ago(5), visitors: 10, pageviews: 30, requestPath: '/' }], bounces: [{ timestamp: ago(5), visitors: 10, bounces: 4 }] });
  assert.deepEqual(rows.map((r) => [r.dim, r.bounces]), [['total', 4], ['total', undefined], ['page', undefined]]);
  const s = site(t, []);
  importHistory(s.db, SITE, 'vercel', rows);
  assert.equal(s.read('7d').current.bounceRate, 0.4);
  importHistory(s.db, SITE, 'vercel', vercelRows({ days }));
  assert.equal(s.read('7d').current.bounceRate, null);
});

test('two periods are compared with visitors counted the same way', (t) => {
  // Ten a day until six days ago. Since then the same ten people come every day: 10 visitors measured here, but 60 counted per day.
  const s = site(t, Array.from({ length: 30 }, (_, i) => [i + 6, 10, 20]));
  for (let d = 5; d >= 0; d--) for (let p = 0; p < 10; p++) s.visit(d, `p${p}`);
  const o = s.read('custom', { from: ago(6).slice(0, 10), to: ago(0).slice(0, 10) }); // whole days, whatever the time is
  assert.equal(o.current.visitors, 20, 'one imported day, and ten people');
  assert.deepEqual(o.byDay, { current: 70, previous: 70 });
  assert.match(changeOf(o, 'visitors'), />0%</, 'nothing changed');
  assert.match(changeOf(o, 'pageviews'), /-43%/, 'the other figures are compared as they are');
  assert.equal(site(t, []).read('7d').byDay, null, 'no imported day: nothing to correct');
});

test('no change is shown against a period of which a part is unknown', (t) => {
  const s = site(t, Array.from({ length: 10 }, (_, i) => [i, 10, 20]));
  const o = s.read('7d');
  assert.ok(o.previous && o.previousPart > 0.3 && o.previousPart < 0.7, String(o.previousPart));
  assert.equal(changeOf(o, 'visitors'), '');
  assert.equal(s.read('30d').previousPart, 0);
  assert.equal(site(t, []).read('30d').previousPart, 0, 'nothing known at all');
  assert.equal(site(t, [[40, 1, 1]]).read('7d').previousPart, 1);
});

test('"Since the beginning" starts at the first day known, and 24 months go back two years', (t) => {
  const s = site(t, [[600, 5, 5], [300, 7, 7], [3, 1, 1]]);
  const all = s.read('all');
  assert.equal(all.current.visitors, 13);
  assert.equal(all.period.from, today - 600 * DAY);
  assert.equal(all.previous, null);
  assert.deepEqual([all.period.step, all.series.reduce((n, x) => n + x.visitors, 0)], ['month', 13]);
  assert.equal(s.read('24m').current.visitors, 13);
  assert.equal(s.read('12m').current.visitors, 8);
  assert.equal(site(t, []).read('all').period.from, today - 2 * DAY, 'nothing imported: the day the site was added');
});
