// Where reports are computed: in a thread of their own, so a visit never waits for one, and a report that goes wrong is alone.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createApp } from '../server.mjs';
import { openDb, openToRead } from '../lib/db.mjs';
import { keptReports, reports } from '../lib/reports/index.mjs';
import { inline, inThread } from '../lib/reports/runner.mjs';

const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36';
let dir, file;
before(() => {
  dir = mkdtempSync(join(tmpdir(), 'ghza-reports-'));
  file = join(dir, 'demo.db');
  execFileSync(process.execPath, [new URL('../scripts/demo.mjs', import.meta.url).pathname, file]);
});
after(() => rmSync(dir, { recursive: true }));
/** A thread that does something else than reports. */
const script = (name, code) => (writeFileSync(join(dir, name), `import { parentPort } from 'node:worker_threads';\nparentPort.on('message', (job) => { ${code} });\n`), pathToFileURL(join(dir, name)));
const steady = (text) => text.replace(/"(online|from|to|now|lastSeen|generatedAt)":\d+/g, ''); // what moves with the clock

test('the thread gives the same reports, and cannot write', async (t) => {
  const db = openDb(file), thread = inThread(file);
  t.after(() => (thread.stop(), db.close()));
  const site = db.get('SELECT * FROM sites');
  const asked = [...Object.keys(reports).map((name) => ({ site, name, query: { period: 'custom', from: '2026-01-01', to: '2030-01-01' } })),
    { site: null, name: 'summary', query: { days: 7 } }, { site, name: 'nothing', query: {} }, { site, name: 'constructor', query: {} }];
  for (const job of asked) {
    const [here, there] = await Promise.all([inline(db)(job), thread(job)]);
    assert.equal(there.text === null, ['nothing', 'constructor'].includes(job.name), job.name);
    if (here.text) assert.equal(steady(there.text), steady(here.text), job.name);
    assert.ok(there.ms >= 0);
  }
  const reader = openToRead(file);
  assert.throws(() => reader.run('UPDATE sites SET name = ?', 'x'), /readonly/);
  // Sorting a million long addresses takes 600 MB, more than the container has: past 16 MB it goes to a file, not in the memory.
  assert.deepEqual([reader.get('PRAGMA temp_store').temp_store, reader.get('PRAGMA cache_size').cache_size], [1, -16384]);
  assert.ok(process.env.SQLITE_TMPDIR, 'in a folder that can be written');
  reader.raw.close();
});

test('visits do not wait for a report, and see it when it is done', async (t) => {
  const app = createApp({ customizeFile: '', database: file, password: 'pw', secret: 's', github: {}, trustProxy: 'none' });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  t.after(() => (app.server.closeAllConnections(), app.server.close()));
  const base = `http://127.0.0.1:${app.server.address().port}`, site = app.db.get('SELECT * FROM sites');
  const headers = { cookie: (await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' })).headers.getSetCookie()[0].split(';')[0] };
  const read = (more = '') => fetch(`${base}/api/sites/${site.id}/overview?period=today${more}`, { headers }).then((r) => (assert.equal(r.headers.get('content-type'), 'application/json; charset=utf-8'), r.json()));
  const before = await read();
  const hit = (i) => fetch(`${base}/e`, { method: 'POST', headers: { 'user-agent': UA }, body: JSON.stringify({ s: site.id, u: `https://${site.domain}/`, k: 'view', v: `new-visitor-${i}`, x: `new-visit-000${i}` }) }).then((r) => r.status);
  assert.deepEqual(await Promise.all([1, 2, 3].map(hit)), [204, 204, 204]);
  // Another question: on a slow machine the first answer may have been kept.
  assert.equal((await read('&full=1')).current.visitors, before.current.visitors + 3, 'the other connection sees them at once');
  assert.equal((await fetch(`${base}/api/sites/${site.id}/nothing`, { headers })).status, 404);
});

test('a report that takes long, asks too much memory or breaks fails alone: the server answers meanwhile, and the next one works', async (t) => {
  const bad = script('bad.mjs', `
    if (job.name === 'quick') parentPort.postMessage({ text: '"ok"', ms: 1 });
    if (job.name === 'breaks') throw new Error('broken');
    if (job.name === 'ends') process.exit(3);
    if (job.name === 'long') for (;;);
    if (job.name === 'big') { const all = []; for (;;) all.push(new Array(1e5).fill(job.name + all.length)); }`);
  const run = inThread(file, { script: bad, limit: 1500, memory: 32 });
  t.after(run.stop);
  for (const [name, said] of [['breaks', /broken/], ['ends', /ended \(3\)/], ['long', /took more than/], ['big', /memory/i]]) {
    let turns = 0;
    const alive = setInterval(() => turns++, 5);
    const [failed, next] = await Promise.allSettled([run({ name }), run({ name: 'quick' })]);
    clearInterval(alive);
    assert.match(String(failed.reason), said, name);
    assert.deepEqual(next.value, { text: '"ok"', ms: 1 }, name);
    if (name === 'long') assert.ok(turns > 100, `the server had ${turns} turns meanwhile`);
  }
});

test('what a report that failed left in memory does not stop the next ones', async (t) => {
  const full = script('full.mjs', `
    globalThis.full ||= job.name === 'too large';
    parentPort.postMessage(globalThis.full ? { error: 'this report needs too much memory' } : { text: '"ok"', ms: 1 });`);
  const run = inThread(file, { script: full });
  t.after(run.stop);
  await assert.rejects(run({ name: 'too large' }), /too much memory/);
  assert.equal((await run({ name: 'small' })).text, '"ok"');
});

test('one report at a time, a limit on those that wait, and no thread left when nobody asks', async (t) => {
  const slow = script('slow.mjs', "setTimeout(() => parentPort.postMessage({ text: job.name, ms: 1 }), 30);");
  const run = inThread(file, { script: slow, most: 2, idle: 40 });
  t.after(run.stop);
  const all = await Promise.allSettled(['a', 'b', 'c', 'd'].map((name) => run({ name })));
  assert.deepEqual(all.map((r) => r.value?.text ?? r.reason.status), ['a', 'b', 'c', 503]);
  await new Promise((r) => setTimeout(r, 120));
  assert.equal((await run({ name: 'e' })).text, 'e', 'and it starts again');
});

test('a slow report is kept for a while, a quick one never, and the same question is computed once', async () => {
  let at = 0, ms = 0, asked = 0, wait = null;
  const report = keptReports(async () => { const n = ++asked; await wait; if (ms < 0) throw new Error('no'); return { text: n, ms }; }, () => at);
  const site = { id: 'a', config: '{}' };
  assert.deepEqual([await report(site, 'overview', {}), await report(site, 'overview', {})], [1, 2], 'quick: computed each time');
  ms = 1000;
  assert.deepEqual(await Promise.all([report(site, 'overview', {}), report(site, 'overview', {})]), [3, 3], 'asked twice together');
  assert.equal(await report(site, 'overview', {}), 3, 'kept');
  assert.equal(await report(site, 'overview', { period: '90d' }), 4, 'another question');
  assert.equal(await report({ ...site, config: '{"pages":{}}' }, 'overview', {}), 5, 'a changed setting shows at once');
  at += 20_000;
  assert.equal(await report(site, 'overview', {}), 6, 'ten times what it cost, then computed again');
  ms = -1;
  await assert.rejects(report(site, 'speed', {}));
  ms = 1000;
  assert.equal(await report(site, 'speed', {}), 8, 'a failure is not kept');
});

test('a flood of made-up visits, pages and sources does not end the server, nor hide the reports', async (t) => {
  const flooded = join(dir, 'flood.db'), db = openDb(flooded), now = Date.now(), n = 150_000, long = 'x'.repeat(60);
  db.run("INSERT INTO sites (id, name, domain, created_at) VALUES ('s', 's', 'example.com', ?)", now - 90 * 86_400_000);
  // What one address can send in a few hours.
  db.raw.exec(`WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ${n}) INSERT INTO events (site, ts, visitor, visit, kind, path) SELECT 's', ${now - 200_000} + i, 'v1', 'x' || i, 'view', '/${long}' || i FROM n`);
  db.raw.exec("INSERT INTO visits (site, id, visitor, started_at, last_at, pages, entry, source, medium, campaign, country) SELECT 's', visit, 'visitor-' || id, ts, ts, 1, path, path, path, path, path FROM events");
  const site = db.get('SELECT * FROM sites'), run = inThread(flooded, { memory: 64 }), small = inThread(flooded, { memory: 16 });
  t.after(() => (run.stop(), small.stop(), db.close()));
  const report = async (name) => JSON.parse((await run({ site, name, query: { period: '7d' } })).text);
  assert.equal((await report('pages')).length, 200);
  const { current, sources } = await report('overview');
  assert.equal(current.visitors, n);
  assert.deepEqual([sources[0].source, sources[0].visitors], ['other', n - 10_000], 'what is past ten thousand names counts together');
  await assert.rejects(small({ site, name: 'overview', query: { period: '7d' } }), /needs too much memory/, 'with less memory it stops by itself');
});
