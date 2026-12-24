// What the server refuses to count, that it says so, and how long it keeps the rest.
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { openDb } from '../lib/db.mjs';
import { rateLimiter } from '../lib/http.mjs';
import tracker from '../routes/tracker.mjs';
import { eraseOld, keepClean } from '../lib/keep.mjs';
import { salt } from '../lib/collect/shared.mjs';
import { importHistory } from '../lib/history.mjs';
import { runReport } from '../lib/reports/index.mjs';
import { REASONS, leftOut } from '../lib/collect/left-out.mjs';
import { T } from '../public/ui/words.js';

const DAY = 86_400_000;
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36';
const [ONE, TWO] = ['aaaaaaaaaaaa', 'bbbbbbbbbbbb'];
const apps = [];
after(() => apps.forEach((app) => app.server.close()));
const addSite = (db, id, domain) => db.run('INSERT INTO sites (id, name, domain, created_at) VALUES (?, ?, ?, 0)', id, domain, domain);

async function start(hits = {}) {
  const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', github: {}, trustProxy: 'proxy', hits: { address: 600, site: 6000, server: 20_000, ...hits } });
  apps.push(app);
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${app.server.address().port}`;
  addSite(app.db, ONE, 'one.example.com');
  addSite(app.db, TWO, 'two.example.com');
  const cookie = (await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' })).headers.getSetCookie()[0].split(';')[0];
  const ask = async (path, method = 'GET', json) => {
    const res = await fetch(base + path, { method, headers: { cookie }, body: json && JSON.stringify(json) });
    return { status: res.status, body: await res.json() };
  };
  let i = 0;
  const hit = (site, { from = `203.0.113.${++i % 250}`, ua = UA, host = site === ONE ? 'one' : 'two', ...body } = {}) => fetch(`${base}/e`, {
    method: 'POST', headers: { 'user-agent': ua, 'x-forwarded-for': from }, body: JSON.stringify({ s: site, u: `https://${host}.example.com/`, k: 'view', v: `visitor-${++i}-x`, x: `visit-${i}-xxx`, ...body }),
  }).then((r) => r.status);
  const views = (site) => app.db.get("SELECT COUNT(*) AS n FROM events WHERE site = ? AND kind = 'view'", site).n;
  const left = async (site) => Object.fromEntries((await ask(`/api/sites/${site}`)).body.leftOut.map((r) => [r.why, r.n]));
  return { db: app.db, ask, hit, views, left };
}
const many = async (n, one) => {
  for (let i = 0; i < n; i++) await one(i);
};

test('many addresses against one site use up its share, not the one of the other sites', async () => {
  const { ask, hit, views, left } = await start({ site: 5 });
  await many(12, () => hit(ONE));
  await many(3, () => hit(TWO));
  assert.deepEqual([views(ONE), views(TWO)], [5, 3]);
  assert.deepEqual([await left(ONE), await left(TWO)], [{ site: 7 }, {}]);
  const { projects } = (await ask('/api/projects')).body;
  assert.deepEqual(projects.map((p) => [p.name, p.paused]), [['one.example.com', 'site'], ['two.example.com', null]], 'what loses visits is said, and comes first');
});

test('all sites together have a limit too', async () => {
  const { hit, views, left } = await start({ server: 6 });
  await many(5, () => hit(ONE));
  await many(5, () => hit(TWO));
  assert.deepEqual([views(ONE), views(TWO)], [5, 1]);
  assert.deepEqual(await left(TWO), { server: 4 });
});

test('each reason is counted apart, and only for a site that exists', async () => {
  const { db, ask, hit, views, left } = await start({ address: 4 });
  await ask(`/api/sites/${ONE}`, 'PATCH', { config: { exclude: ['/admin'] } });
  assert.equal(await hit(ONE, { ua: 'Googlebot/2.1' }), 204);
  assert.equal(await hit(ONE, { host: 'evil' }), 403);
  assert.equal(await hit(ONE, { u: 'https://one.example.com/admin/x' }), 204);
  await many(6, () => hit(ONE, { from: '198.51.100.7' }));
  assert.equal(views(ONE), 4);
  assert.deepEqual(await left(ONE), { address: 2, origin: 1, bot: 1, excluded: 1 });
  assert.equal((await ask('/api/projects')).body.projects.find((p) => p.site === ONE).paused, null, 'robots and one address too eager lose no real visit');
  await many(3, (i) => hit(`${i}`.repeat(12)));
  await hit({ toString: 1 });
  assert.deepEqual(db.all('SELECT DISTINCT site FROM left_out').map((r) => r.site), [ONE], 'an id that someone made up is not written down');
  for (const why of REASONS) assert.ok(T.settings.why[why], why);
});

test('the counters are written together, forgotten after 90 days, and a full disk does not stop the server', (t) => {
  const db = openDb(':memory:');
  addSite(db, ONE, 'one.example.com');
  const left = leftOut(db), now = Date.now();
  t.after(() => (left.stop(), db.close()));
  let writes = 0;
  const { run } = db;
  db.run = (sql, ...p) => (/INSERT INTO left_out/.test(sql) && writes++, run(sql, ...p));
  for (let i = 0; i < 10_000; i++) left.add(ONE, 'bot', now);
  left.add(ONE, 'disk', now - 8 * DAY);
  left.add(ONE, 'disk', now - 120 * DAY);
  assert.deepEqual(left.of(ONE, now).map((r) => [r.why, r.n]), [['bot', 10_000]]);
  assert.equal(writes, 3);
  left.add(ONE, 'bot', now);
  assert.equal(left.of(ONE, now)[0].n, 10_001);
  assert.equal(db.all('SELECT * FROM left_out').length, 2, 'the one of 120 days ago is gone');
  const said = t.mock.method(console, 'error', () => {});
  db.run = () => { throw new Error('database or disk is full'); };
  left.add(ONE, 'disk', now);
  assert.doesNotThrow(() => left.of(ONE, now));
  assert.equal(said.mock.callCount(), 1);
});

/** Visits `days` ago, each with its page, its speed and its browser. */
function visits(db, site, name, days, now) {
  const at = now - days * DAY;
  db.run('INSERT INTO visits (site, id, visitor, started_at, last_at) VALUES (?, ?, ?, ?, ?)', site, `x-${name}`, name, at, at);
  db.run("INSERT INTO events (site, ts, visitor, visit, kind, path) VALUES (?, ?, ?, ?, 'view', '/')", site, at, name, `x-${name}`);
  db.run("INSERT INTO vitals (site, ts, path) VALUES (?, ?, '/')", site, at);
}

test('what is older than a site keeps is erased, in small batches, and nothing else', async () => {
  const db = openDb(':memory:'), now = Date.now();
  for (const [id, domain] of [[ONE, 'one.example.com'], [TWO, 'two.example.com']]) {
    addSite(db, id, domain);
    db.tx(() => {
      for (let i = 0; i < 50; i++) visits(db, id, `old-${i}`, 91 + i, now);
      for (let i = 0; i < 20; i++) visits(db, id, `new-${i}`, i * 4, now);
      db.run("INSERT INTO history (site, ts, dim, key, visitors, pageviews, origin) VALUES (?, ?, 'total', '', 4, 9, 'vercel')", id, now - 200 * DAY);
    });
  }
  const count = (site) => ['events', 'visits', 'vitals', 'history'].map((t) => db.get(`SELECT COUNT(*) AS n FROM ${t} WHERE site = ?`, site).n);
  const whole = [70, 70, 70, 1];
  assert.equal(await eraseOld(db, { now }), 0, 'nothing is erased until someone asks for it');
  assert.deepEqual(count(ONE), whole);
  db.run('UPDATE sites SET keep_days = 90 WHERE id = ?', ONE);
  let turns = 0, erasing = true;
  const alive = () => erasing && (turns++, setImmediate(alive));
  setImmediate(alive);
  assert.equal(await eraseOld(db, { now, batch: 7 }), 50 * 3);
  erasing = false;
  assert.ok(turns > 5, 'the server answers between two batches');
  assert.deepEqual(count(ONE), [20, 20, 20, 1], 'the imported days stay');
  assert.deepEqual(count(TWO), whole, 'the other site keeps everything');
  assert.equal(await eraseOld(db, { now, batch: 7 }), 0);
  db.close();
});

test('what is erased cannot be read in the file any more, nor the value of the day once it is over', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-erase-')), file = join(dir, 'a.db'), db = openDb(file), now = Date.now();
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  const stop = keepClean(db);
  t.after(() => (stop(), db.close(), rmSync(dir, { recursive: true })));
  const inFile = (text) => ['', '-wal'].some((end) => readFileSync(file + end).includes(text));
  addSite(db, ONE, 'one.example.com');
  db.run('UPDATE sites SET keep_days = 90');
  const old = salt(db, now - 5 * DAY); // and nobody came without consent since
  db.tx(() => {
    for (let i = 0; i < 1000; i++) db.run("INSERT INTO events (site, ts, visitor, visit, kind, path, text) VALUES (?, ?, '', '', 'click', '/', ?)", ONE, now - 200 * DAY, `what-${i}-said`);
  });
  db.raw.exec('PRAGMA wal_checkpoint(TRUNCATE)');
  assert.ok(inFile(old) && inFile('what-500-said'));
  t.mock.method(console, 'log', () => {});
  t.mock.timers.tick(60_000);
  while (db.get('SELECT COUNT(*) AS n FROM events').n) await new Promise((r) => setImmediate(r));
  for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r));
  assert.equal(db.get('SELECT COUNT(*) AS n FROM salts').n, 0);
  assert.equal(inFile(old), false, 'the value that made the ids of that day');
  assert.equal(Array.from({ length: 1000 }, (_, i) => `what-${i}-said`).filter(inFile).length, 0, 'what the visitors did');
});

test('imported days that were measured here too do not come back once the visits are erased', async () => {
  const db = openDb(':memory:'), now = Date.now();
  addSite(db, ONE, 'one.example.com');
  // Imported from 200 to 100 days ago, 10 visitors a day. Measured here since 150 days ago, one a day.
  importHistory(db, ONE, 'vercel', Array.from({ length: 101 }, (_, i) => ({ day: new Date(now - (200 - i) * DAY).toISOString(), dim: 'total', visitors: 10, pageviews: 20 })));
  for (let d = 150; d >= 0; d--) visits(db, ONE, `v-${d}`, d, now - 60_000);
  const all = () => runReport(db, db.get('SELECT * FROM sites'), 'overview', { period: 'all' });
  const before = all(), old = db.get('SELECT COUNT(*) AS n FROM visits WHERE started_at < ?', now - 90 * DAY).n;
  assert.ok(old > 50);
  db.run('UPDATE sites SET keep_days = 90');
  await eraseOld(db, { now });
  assert.equal(all().current.visitors, before.current.visitors - old);
  assert.ok(Math.abs(all().imported.to - before.imported.to) < DAY, 'they stop where they did');
  await eraseOld(db, { now: now + 100 * DAY }); // nobody came since: only the imported days are left
  assert.equal(all().current.visitors, before.current.visitors - 151);
  db.close();
});

test('a flood of new addresses does not reset the share of a site', async (t) => {
  const db = openDb(':memory:');
  t.after(() => db.close());
  addSite(db, ONE, 'one.example.com');
  const refused = [];
  // The list of the addresses only holds two here, instead of 50,000: each new one pushes an old one out.
  const app = { db, limited: rateLimiter(2), roomLeft: () => true, left: { add: (site, why) => refused.push(why) }, hits: { address: 600, site: 3, server: 100 } };
  const { handle } = tracker(app).find((r) => r.match('/e'));
  await many(10, (i) => handle({
    req: { ip: `203.0.113.${i}`, network: `203.0.113.${i}`, headers: { 'user-agent': UA } }, method: 'POST', send() {},
    json: async () => ({ s: ONE, u: 'https://one.example.com/', k: 'view', v: `visitor-${i}`, x: `visit-${i}-x` }),
  }));
  assert.equal(db.get('SELECT COUNT(*) AS n FROM events').n, 3);
  assert.deepEqual(refused, Array(7).fill('site'));
});

test('how long to keep is one of the choices, and is left as it is when nobody says', async () => {
  const { db, ask } = await start();
  const kept = () => db.get('SELECT keep_days FROM sites WHERE id = ?', ONE).keep_days;
  assert.equal((await ask(`/api/sites/${ONE}`)).body.keepDays, 0);
  assert.equal((await ask(`/api/sites/${ONE}`, 'PATCH', { keepDays: 395 })).body.keepDays, 395);
  for (const wrong of [1, -1, '90', 'x', [90], {}]) assert.equal((await ask(`/api/sites/${ONE}`, 'PATCH', { keepDays: wrong })).status, 400, JSON.stringify(wrong));
  await ask(`/api/sites/${ONE}`, 'PATCH', { name: 'One' });
  assert.equal(kept(), 395);
  for (const days of [0, 90, 180, 395, 760]) assert.ok(T.settings.keepFor[days], String(days));
});
