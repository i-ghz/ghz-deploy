// What someone who wants to do harm could try, and what a big site does to the server. Each test failed before its fix.
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { connect } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { worked } from './clock.mjs';

const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36';
const SITE = 'aaaaaaaaaaaa';
const open = [];
after(() => open.forEach((app) => app.server.close()));

async function start(options = {}) {
  const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', github: {}, trustProxy: 'none', ...options });
  open.push(app);
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  app.db.run("INSERT INTO sites (id, name, domain, created_at) VALUES (?, 'Shop', 'example.com', ?)", SITE, Date.now() - 90 * 86_400_000);
  const port = app.server.address().port, base = `http://127.0.0.1:${port}`;
  const wrong = (headers = {}) => fetch(`${base}/api/login`, { method: 'POST', headers, body: '{"password":"no"}' }).then((r) => r.status);
  const hit = (body, headers = {}) => fetch(`${base}/e`, { method: 'POST', headers: { 'user-agent': UA, ...headers }, body: JSON.stringify({ s: SITE, u: 'https://example.com/', k: 'view', v: 'visitor-0001', x: 'visit-00001', ...body }) }).then((r) => r.status);
  return { ...app, port, base, wrong, hit };
}
/** The last of twelve wrong passwords, one after the other: 429 when they were counted together. */
const twelfth = async (send) => {
  const all = await Promise.all(Array.from({ length: 11 }, (_, i) => send(i)));
  return all.includes(429) ? 429 : send(11);
};

test('wrong passwords sent all together are counted one by one', async () => {
  const { port, db } = await start();
  const body = '{"password":"no"}';
  // The headers first, on 40 connections; the passwords only when all of them are in.
  const sockets = await Promise.all(Array.from({ length: 40 }, () => new Promise((done) => {
    const s = connect(port, '127.0.0.1', () => s.write(`POST /api/login HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: ${body.length}\r\n\r\n`, () => done(s)));
  })));
  await new Promise((r) => setTimeout(r, 100));
  const answers = await Promise.all(sockets.map((s) => new Promise((done) => {
    let text = '';
    s.on('data', (c) => (text += c)).on('end', () => done(Number(text.split(' ')[1])));
    s.write(body);
  })));
  assert.equal(answers.filter((a) => a === 401).length, 10, 'ten tries, whatever the way they are sent');
  assert.equal(db.get('SELECT COUNT(*) AS n FROM login_failures').n, 10);
});

test('a password that cannot be counted is not looked at', async () => {
  // A full disk, a database put back with the wrong owner: wrong tries would be free, and the right one would show among them.
  const { base, db, wrong } = await start();
  const right = () => fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' });
  db.raw.exec('PRAGMA query_only = 1');
  assert.equal(await wrong(), 500);
  const refused = await right();
  assert.deepEqual([refused.status, refused.headers.getSetCookie()], [500, []]);
  db.raw.exec('PRAGMA query_only = 0');
  assert.equal((await right()).status, 200);
  assert.equal(db.get('SELECT COUNT(*) AS n FROM login_failures').n, 0, 'a right one does not count');
});

test('an IPv6 connection owns 2^64 addresses: they count as one', async () => {
  const { wrong } = await start({ trustProxy: 'proxy' });
  assert.equal(await twelfth((i) => wrong({ 'x-forwarded-for': `2001:db8:1:2:${i + 1}::${i + 1}` })), 429);
  assert.equal(await wrong({ 'x-forwarded-for': '2001:db8:1:3::1' }), 401, 'the next network has its own count');
});

test('a site on the same server cannot pick the address it is limited by', async () => {
  // Cloudflare tunnel (10.0.0.2), then Traefik, which only believes the tunnel. A container that talks to Traefik directly keeps
  // the CF-Connecting-IP it wrote, but its X-Forwarded-For is written again: only its own address is left.
  const { wrong } = await start({ trustProxy: '2' });
  assert.equal(await twelfth((i) => wrong({ 'cf-connecting-ip': `198.51.100.${i}`, 'x-forwarded-for': '10.0.1.3' })), 429);
  assert.equal(await wrong({ 'cf-connecting-ip': '203.0.113.5', 'x-forwarded-for': '203.0.113.5, 10.0.0.2' }), 401, 'a visitor through the tunnel has its own count');
  assert.equal(await twelfth((i) => wrong({ 'x-forwarded-for': `198.51.100.${i}, 203.0.113.9, 10.0.0.2` })), 429, 'what a visitor writes comes before what Cloudflare adds');
});

test('a page of another site cannot send hits for this one', async () => {
  const { hit, db } = await start();
  for (const origin of ['https://evil.example.net', 'https://example.com.evil.net', 'null']) assert.equal(await hit({}, { origin }), 403, origin);
  assert.equal(db.get('SELECT COUNT(*) AS n FROM events').n, 0);
  for (const origin of ['https://example.com', 'https://www.example.com', 'https://blog.example.com']) assert.equal(await hit({}, { origin }), 204, origin);
  assert.equal(await hit({}), 204, 'old browsers send no Origin');
});

test('no hit makes the server read the whole site', async () => {
  const { hit, db } = await start();
  const asked = [];
  for (const k of ['get', 'all', 'run']) {
    const real = db[k];
    db[k] = (sql, ...p) => (asked.push([sql, p]), real(sql, ...p));
  }
  for (const k of ['view', 'read', 'click', 'goal', 'vitals', 'accept']) await hit({ k, ms: 5000, dp: 50, h: '/x', n: 'x', vt: { lcp: 1000 } });
  await hit({ k: 'read', ms: 5000, x: 'never-seen-visit' });
  for (const [sql, p] of asked) {
    const plan = db.raw.prepare(`EXPLAIN QUERY PLAN ${sql}`).all(...p).map((r) => r.detail);
    for (const line of plan) assert.doesNotMatch(line, /SCAN (events|visits|vitals)|\(site=\?\)$/, `${line}: ${sql}`);
  }
  assert.ok(asked.some(([sql]) => sql.includes("kind = 'view' AND path")), 'the reading time was looked at');
});

test('many addresses do not fill the memory', async () => {
  const { rateLimiter } = await import('../lib/http.mjs');
  const limited = rateLimiter(1000);
  assert.equal(limited('first', 1, 60_000), false);
  assert.equal(limited('first', 1, 60_000), true);
  for (let i = 0; i < 1000; i++) limited(`other ${i}`, 1, 60_000);
  assert.equal(limited('first', 1, 60_000), false, 'the oldest one was dropped');
  assert.equal(limited('other 999', 1, 60_000), true, 'the others are still counted');
});

test('a clock that is put right does not stop the visits', async (t) => {
  t.mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
  const { rateLimiter } = await import('../lib/http.mjs');
  const { roomLeft } = await import('../lib/db.mjs');
  const limited = rateLimiter();
  let looks = 0;
  const room = roomLeft('/data/a.db', { stat: () => (looks++, { bavail: 1e12, bsize: 1 }) });
  room();
  limited('all', 2, 1);
  t.mock.timers.setTime(Date.now() - 3_600_000);
  t.mock.method(performance, 'now', ((now) => () => now + 60_000)(performance.now()));
  assert.deepEqual([1, 2, 3].map(() => limited('all', 2, 1)), [false, false, true], 'counted again from the start');
  room();
  assert.equal(looks, 2, 'and the disk is looked at again');
});

test('hits stop before they fill the disk that the sites share', async () => {
  const { roomLeft } = await import('../lib/db.mjs');
  const said = console.error;
  console.error = () => {};
  try {
    const room = (free, size) => roomLeft('/data/a.db', { least: 500, most: 9000, stat: () => ({ bavail: free, bsize: 1 }), size: () => size })();
    assert.equal(room(200, 10), false, 'the disk is almost full');
    assert.equal(room(20_000, 10), true);
    assert.equal(room(20_000, 9000), false, 'the disk has room, but made-up visits must not take all of it');
  } finally {
    console.error = said;
  }
});

test('a database that was full counts visits again once old ones are erased', async () => {
  const { bytesUsed } = await import('../lib/db.mjs');
  const { eraseOld } = await import('../lib/keep.mjs');
  const { db } = await start();
  const old = Date.now() - 200 * 86_400_000;
  db.run('UPDATE sites SET keep_days = 90');
  for (let i = 0; i < 3000; i++) db.run("INSERT INTO events (site, ts, kind, path, visitor, visit) VALUES (?, ?, 'view', ?, 'v', 'x')", SITE, old, `/a-page-with-a-long-address/${i}`);
  const full = bytesUsed(db), pages = db.get('PRAGMA page_count').page_count;
  await eraseOld(db);
  assert.equal(db.get('PRAGMA page_count').page_count, pages, 'SQLite does not make the file smaller');
  assert.ok(bytesUsed(db) < full / 2, `${bytesUsed(db)} of ${full} bytes in use`);
});

test('connections stay open longer than a proxy keeps its own', async () => {
  const { server, base } = await start();
  assert.ok(server.keepAliveTimeout > 90_000);
  assert.ok(server.headersTimeout <= 15_000 && server.requestTimeout <= 30_000);
  assert.equal((await fetch(`${base}/`)).headers.get('x-content-type-options'), 'nosniff');
});

test('an old tracker still sends whole addresses: the server keeps nothing of them, in the database or the log', async (t) => {
  const { db, hit, base } = await start();
  const said = t.mock.method(console, 'error', () => {});
  await hit({ u: 'https://example.com/reset?token=SECRET1#SECRET2', r: 'https://other.example/?q=SECRET3' });
  for (const h of ['/pay?session=SECRET4&utm_source=may', 'https://user:SECRET5@videos.example/watch?v=abc&key=SECRET6#SECRET7', 'mailto:hi@example.com?body=SECRET8', 'javascript:SECRET9', '//x?SECRET10=1']) await hit({ k: 'click', h });
  assert.deepEqual(db.all("SELECT ref FROM events WHERE kind = 'click' ORDER BY id").map((e) => e.ref), ['/pay?utm_source=may', 'https://videos.example/watch?v=abc', 'mailto:hi@example.com', '//x']);
  const everything = ['events', 'visits'].map((n) => JSON.stringify(db.all(`SELECT * FROM ${n}`))).join();
  t.mock.method(db, 'tx', () => { throw new Error('the disk is full'); });
  assert.equal(await fetch(`${base}/e?key=SECRET11`, { method: 'POST', headers: { 'user-agent': UA }, body: JSON.stringify({ s: SITE, u: 'https://example.com/', k: 'view' }) }).then((r) => r.status), 500);
  assert.equal(said.mock.callCount(), 1);
  assert.doesNotMatch(everything + said.mock.calls[0].arguments.join(' '), /SECRET/);
});

test('a visit only changes hands when it has the id of the day of the browser that asks', async () => {
  const { db, hit } = await start();
  const owner = (id) => db.get('SELECT visitor FROM visits WHERE id = ?', id).visitor;
  await hit({});
  await hit({ k: 'accept', v: 'visitor-0002' });
  assert.equal(owner('visit-00001'), 'visitor-0001', 'the visit of someone who has an id');
  await hit({ v: '', x: '' });
  const day = db.get("SELECT id, visitor FROM visits WHERE visitor LIKE 'h%'");
  await hit({ k: 'accept', v: 'visitor-0003', x: day.id }, { 'user-agent': UA.replace('140', '139') });
  assert.equal(owner(day.id), day.visitor, 'another browser');
  await hit({ k: 'accept', v: 'visitor-0003', x: day.id });
  assert.equal(owner(day.id), 'visitor-0003');
});

test('what is not the right type is cleaned or refused, never an error of the server', async (t) => {
  const { base, db, hit } = await start();
  const said = t.mock.method(console, 'error', () => {});
  const odd = { toString: 1, valueOf: 1 }; // JSON that JavaScript cannot turn into text or a number
  for (const v of [odd, ['visitor-0001'], 12345678, null]) {
    for (const body of [{ v }, { x: v }, { k: 'read', ms: v, dp: v }, { w: v }, { k: 'vitals', vt: { lcp: v, cls: 0.1 } }, { k: v }, { a: v }, { a: { source: v, medium: v, referrer: v } }, { k: 'goal', n: v, d: v }]) {
      assert.ok((await hit(body)) < 300, JSON.stringify(body));
    }
    assert.equal((await hit({ u: v })), 400);
    assert.equal((await fetch(`${base}/api/login`, { method: 'POST', body: JSON.stringify({ password: v }) })).status, 401);
  }
  assert.equal(db.get("SELECT COUNT(*) AS n FROM events WHERE visitor LIKE '%object%' OR typeof(visitor) != 'text'").n, 0);
  assert.equal(said.mock.callCount(), 0);
});

/** Sends text as it is on a connection, and gives what came back. */
const raw = (port, text, cut) => new Promise((done) => {
  let back = '';
  const s = connect(port, '127.0.0.1', () => s.write(text, () => cut && setTimeout(() => s.destroy(), 50)));
  s.on('data', (c) => (back += c)).on('close', () => done(back)).on('error', () => {});
});

test('nobody can fill the disk through the log', async (t) => {
  const { base, port, db } = await start();
  const said = t.mock.method(console, 'error', () => {});
  for (const path of ['//', '//:', 'http://[']) assert.match(await raw(port, `GET ${path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n`), /^HTTP\/1\.1 400 /, path);
  await raw(port, 'POST /e HTTP/1.1\r\nHost: x\r\nContent-Length: 500\r\n\r\n{', true); // gone before the end
  await new Promise((r) => setTimeout(r, 100));
  assert.equal(said.mock.callCount(), 0, 'an address or a body that is wrong says nothing about the server');
  t.mock.method(db, 'get', () => { throw new Error('the disk is full'); });
  for (let i = 0; i < 100; i++) assert.equal((await fetch(`${base}/e`, { method: 'POST', body: '{}' })).status, 500);
  assert.ok(said.mock.callCount() >= 10 && said.mock.callCount() <= 61, `${said.mock.callCount()} errors written in a minute`);
});

test('a visit or a browser with hundreds of thousands of events costs what the others cost', async () => {
  const { db } = await start();
  const { collect } = await import('../lib/collect/index.mjs');
  const now = Date.now();
  // A night of hits from one address, within its limit.
  db.raw.exec(`WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 300000) INSERT INTO events (site, ts, visitor, visit, kind, path) SELECT '${SITE}', ${now - 40_000_000} + i * 100, 'visitor-0001', 'visit-00001', 'view', '/p' || (i % 7) FROM n`);
  const from = worked();
  for (let i = 0; i < 200; i++) collect(db, { s: SITE, u: 'https://example.com/p3', k: 'read', v: 'visitor-0001', x: 'visit-00001', ms: 10 }, { ip: '203.0.113.1', headers: { 'user-agent': UA } });
  assert.ok(worked() - from < 2000, `200 hits took ${Math.round(worked() - from)} ms`);
  assert.equal(db.get('SELECT ms FROM events WHERE ms IS NOT NULL').ms, 2000, 'the time went to one view');
  assert.equal(db.get("SELECT MAX(id) AS id FROM events WHERE path = '/p3'").id, db.get('SELECT id FROM events WHERE ms IS NOT NULL').id, 'the last one of that page');
});

test('made-up visits of the last half hour do not slow down the visitors who gave no consent', async () => {
  const { db } = await start();
  const { collect } = await import('../lib/collect/index.mjs');
  const now = Date.now();
  // What the limit of a site lets in: 5000 a minute.
  db.raw.exec(`WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 150000) INSERT INTO visits (site, id, visitor, started_at, last_at) SELECT '${SITE}', 'visit-' || i, 'visitor-' || i, ${now} - i * 10, ${now} - i * 10 FROM n`);
  const from = worked();
  for (let i = 0; i < 200; i++) collect(db, { s: SITE, u: 'https://example.com/', k: 'click', h: '/x' }, { ip: `203.0.113.${i}`, headers: { 'user-agent': UA } });
  assert.ok(worked() - from < 1000, `200 hits took ${Math.round(worked() - from)} ms`);
});
