// What an install already in service relies on: the fields of the overview report, the summary read by another program, saved links,
// its database, and an install behind a tunnel.
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { request } from 'node:http';
import { DatabaseSync } from 'node:sqlite';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { openDb } from '../lib/db.mjs';
import { importHistory } from '../lib/history.mjs';
import { addressReader } from '../lib/proxy.mjs';
import { runReport } from '../lib/reports/index.mjs';
import { parseAddress, addressOf, itemOf } from '../public/ui/address.js';

const DAY = 86_400_000;
const SITE = 'a1a1a1a1a1a1';
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140 Safari/537.36';
const dir = mkdtempSync(join(tmpdir(), 'ghza-compat-'));
const apps = [];

const addSite = (db, id = SITE, createdAt = Date.now() - 400 * DAY) =>
  db.run("INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES (?, 'Shop', 'shop.example.com', 'UTC', '{}', ?)", id, createdAt);
const addVisit = (db, n, at, more = {}) => {
  const v = { source: 'google', channel: 'search', country: 'FR', device: 'mobile', browser: 'Safari', os: 'iOS', ...more };
  db.run("INSERT INTO visits (site, id, visitor, started_at, last_at, pages, duration, entry, exit, source, channel, country, device, browser, os) VALUES (?, ?, ?, ?, ?, 2, 30000, '/', '/', ?, ?, ?, ?, ?, ?)",
    SITE, `visit-${n}`, `visitor-${n}`, at, at, v.source, v.channel, v.country, v.device, v.browser, v.os);
  db.run("INSERT INTO events (site, ts, visitor, visit, kind, path, ms, depth) VALUES (?, ?, ?, ?, 'view', '/', 30000, 80)", SITE, at, `visitor-${n}`, `visit-${n}`);
};

async function start(options = {}) {
  const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', ...options });
  apps.push(app);
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${app.server.address().port}`;
  const login = async () => (await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' })).headers.getSetCookie()[0].split(';')[0];
  return { app, db: app.db, base, login };
}
after(() => {
  for (const app of apps) app.server.close();
  rmSync(dir, { recursive: true });
});

/* The overview report */

test('the overview report keeps its fields and their meaning, for every period', async () => {
  const { db, base, login } = await start();
  const now = Date.now();
  addSite(db);
  // Imported until 100 days ago, measured here since. Two visitors today, one 5, 20 and 60 days ago.
  importHistory(db, SITE, 'vercel', [150, 120].flatMap((n) => {
    const day = new Date(now - n * DAY).toISOString();
    return [{ day, dim: 'total', visitors: 10, pageviews: 25 }, { day, dim: 'device', key: 'desktop', visitors: 10, pageviews: 25 }, { day, dim: 'page', key: '/', visitors: 10, pageviews: 25 }];
  }));
  [0, 0, 5, 20, 60, 100].forEach((days, n) => addVisit(db, n, now - days * DAY, n % 2 ? { device: 'desktop', browser: 'other', os: 'other', source: 'link', channel: 'link' } : {}));

  const cookie = await login();
  const read = async (period) => {
    const res = await fetch(`${base}/api/sites/${SITE}/overview?period=${period}`, { headers: { cookie } });
    return { status: res.status, body: await res.json() };
  };
  assert.equal((await fetch(`${base}/api/sites/${SITE}/overview?period=7d`)).status, 401);

  const visitors = { today: 2, '7d': 3, '30d': 4, '90d': 5, '12m': 26 };
  for (const [period, expected] of Object.entries(visitors)) {
    const { status, body: d } = await read(period);
    assert.equal(status, 200, period);
    assert.equal(d.online, 2, period);
    assert.ok(Math.abs(d.trackingSince - (now - 150 * DAY)) < DAY, `${period}: the first day known, imported days included`);
    assert.equal(d.imported.origin, 'vercel');
    assert.ok(Number.isFinite(d.imported.to));
    for (const name of ['visitors', 'pageviews', 'avgDuration', 'bounceRate']) {
      assert.equal(typeof d.current[name], 'number', `${period}: current.${name}`);
      if (period !== '12m') assert.ok(name in d.previous, `${period}: previous.${name}`);
    }
    assert.equal(d.previous === null, period === '12m', 'nothing was measured the year before: no comparison');
    assert.equal(d.current.visitors, expected, period);
    assert.equal(d.current.avgDuration, 30_000);
    assert.equal(d.current.bounceRate, 0);
    assert.equal(d.series.reduce((n, step) => n + step.visitors, 0), expected, `${period}: the chart adds up`);
    assert.match(d.series[0].key, period === 'today' ? /^\d{4}-\d\d-\d\dT\d\d$/ : period === '12m' ? /^\d{4}-\d\d$/ : /^\d{4}-\d\d-\d\d$/);
    for (const step of d.series) assert.equal(typeof step.pageviews, 'number');
    assert.deepEqual(Object.keys(d.pages[0]).filter((k) => ['path', 'visitors', 'views'].includes(k)).sort(), ['path', 'views', 'visitors']);
    assert.equal(d.pages[0].path, '/');
    const google = d.sources.find((s) => s.source === 'google');
    assert.deepEqual([google.label, typeof google.visitors], ['Google', 'number']);
    assert.equal(d.sources.find((s) => s.source === 'link').label, 'Tracked link');
    assert.ok(d.countries.some((c) => c.label === 'FR'), 'countries are codes');
    // The words of these lists: a program that shows them may match on them.
    const labels = (list) => list.map((x) => (assert.equal(typeof x.visitors, 'number'), x.label)).sort();
    assert.deepEqual(labels(d.devices), ['Desktop', 'Mobile']);
    assert.deepEqual(labels(d.browsers), ['Other', 'Safari']);
    assert.deepEqual(labels(d.systems), ['Other', 'iOS']);
  }
});

test('a period without any measure: no average, no comparison, never a made-up zero', async () => {
  const { db } = await start();
  addSite(db);
  const d = runReport(db, db.get('SELECT * FROM sites'), 'overview', { period: '30d' });
  assert.equal(d.trackingSince, null);
  assert.equal(d.imported, null);
  assert.equal(d.previous, null);
  assert.equal(d.current.avgDuration, null);
  assert.equal(d.current.bounceRate, null);
});

test('the summary keeps its fields, and is closed without its token', async () => {
  const { db, base } = await start({ summaryToken: 'for-the-summary' });
  addSite(db);
  addVisit(db, 1, Date.now());
  const read = (token, at = base) => fetch(`${at}/api/summary?days=7`, { headers: { authorization: `Bearer ${token}` } });
  assert.equal((await read('wrong')).status, 401);
  const { generatedAt, sites: [site] } = await (await read('for-the-summary')).json();
  assert.ok(generatedAt > 0);
  assert.deepEqual(Object.keys(site), ['id', 'name', 'domain', 'online', 'today', 'period', 'sources', 'pages']);
  assert.deepEqual(site.today, { visitors: 1 });
  assert.deepEqual(site.period, { days: 7, visitors: 1, previousVisitors: null }, 'nothing was measured the week before: not zero');
  addVisit(db, 2, Date.now() - 20 * DAY);
  db.run("INSERT INTO sites (id, name, domain, created_at) VALUES ('newsite00000', 'New', 'new.example.com', 0)");
  const later = (await (await read('for-the-summary')).json()).sites;
  assert.deepEqual(later.map((s) => [s.today.visitors, s.period.visitors, s.period.previousVisitors]).sort(), [[null, null, null], [1, 1, 0]]);
  assert.equal(site.pages[0].path, '/');
  assert.equal((await read('', (await start({ summaryToken: '' })).base)).status, 401, 'no token set: closed');
});

test('addresses: saved links, projects with and without a site', () => {
  for (const hash of ['', '#', '#/analytics/30d', '#nothing', '#@', '#@../x', '#%']) assert.deepEqual(parseAddress(hash), { view: 'home' }, hash);
  assert.deepEqual(parseAddress('#new/shop.example.com'), { view: 'new', domain: 'shop.example.com' });
  assert.deepEqual(parseAddress(`#${SITE}/analytics/constructor`), { view: 'project', project: SITE, tab: 'analytics' }, 'an unknown period is left out');
  assert.deepEqual(parseAddress('#server'), { view: 'server' });
  assert.deepEqual(parseAddress(`#${SITE}/logs/30d/..%2Fx`), { view: 'project', project: SITE, tab: 'logs', period: '30d' }, 'a release id is never a path');
  for (const item of ['..~20261222T104702', '~x', 'pr-25~', 'pr-25~..%2Fx', 'pr-25~a~b', 'PR~x', '..%2Fshop~x', 'pr_25~x']) assert.equal(parseAddress(`#${SITE}/logs/30d/${item}`).item, undefined, item);
  for (const view of [
    { project: SITE, tab: 'analytics', period: '30d' },
    { project: '@my-app.v2', tab: 'deployments', period: '7d' },
    { project: `@${SITE}`, tab: 'deployments', period: '7d' }, // a project may be named like a site id
    { project: '@my-app', tab: 'logs', period: '30d', item: '20261222T104702' },
    { project: '@my-app', tab: 'logs', period: '30d', item: itemOf({ id: '20261222T104702', preview: 'pr-25' }) },
    { project: SITE, tab: 'speed', period: 'custom', from: '2026-01-01', to: '2026-01-31' },
  ]) assert.deepEqual(parseAddress(addressOf(view)), { view: 'project', ...view });
});

test('a database opens again as it was, and each step runs once', () => {
  const file = join(dir, 'again.db');
  const read = () => {
    const db = openDb(file), site = db.get('SELECT * FROM sites');
    const d = site && runReport(db, site, 'overview', { period: '30d' });
    return { db, d };
  };
  const { db } = read();
  addSite(db);
  const at = Date.now() - 3_600_000;
  [['desktop', 'other', 'other', 'link'], ['mobile', 'Safari', 'iOS', 'google'], ['tablet', 'Chrome', 'Android', 'direct']].forEach(([device, browser, os, source], n) => addVisit(db, n, at, { device, browser, os, source, channel: 'link' }));
  db.run("INSERT INTO vitals (site, ts, path, device, lcp) VALUES (?, ?, '/', 'desktop', 1200)", SITE, at);
  for (const [dim, key] of [['total', ''], ['device', 'desktop'], ['device', 'tablet'], ['browser', 'other'], ['page', 'other'], ['page', '/'], ['source', 'other']]) {
    db.run("INSERT INTO history (site, ts, dim, key, visitors, pageviews, origin) VALUES (?, ?, ?, ?, 4, 9, 'vercel')", SITE, at - 20 * DAY, dim, key);
  }
  db.close();

  const { db: again, d } = read();
  assert.equal(d.current.visitors, 3 + 4);
  assert.deepEqual(Object.fromEntries(d.devices.map((x) => [x.label, x.visitors])), { Desktop: 1 + 4, Tablet: 1 + 4, Mobile: 1 });
  assert.deepEqual(Object.fromEntries(d.browsers.map((x) => [x.label, x.visitors])), { Other: 1 + 4, Safari: 1, Chrome: 1 });
  assert.equal(d.sources.find((s) => s.source === 'link').label, 'Tracked link');
  assert.equal(d.sources.find((s) => s.source === 'other').label, 'Other');
  assert.equal(d.pages.find((p) => p.path === 'other').label, 'Other');
  assert.equal(runReport(again, again.get('SELECT * FROM sites'), 'speed', { period: '30d' }).devices[0].device, 'Desktop');
  again.close();
  const steps = new DatabaseSync(file);
  assert.deepEqual(steps.prepare('SELECT n FROM schema_steps ORDER BY n').all().map((r) => r.n), [1]);
  steps.close();
});

/* The dashboard, the tracker and the API on one host, behind a tunnel and a reverse proxy */

test('one host serves everything, and nothing depends on its name', async () => {
  const { app, db } = await start({ trustProxy: 'cloudflare' });
  addSite(db);
  const HOST = 'deploy.example.com';
  // What reaches this server behind a tunnel and a reverse proxy: plain HTTP, the visitor's host, forwarded headers.
  const ask = (host, path, { method = 'GET', headers = {}, json } = {}) => new Promise((done, fail) => {
    const req = request({ port: app.server.address().port, path, method, headers: { host, 'cf-connecting-ip': '198.51.100.7', 'cf-visitor': '{"scheme":"https"}', 'x-forwarded-proto': 'http', ...headers } }, (res) => {
      let text = '';
      res.on('data', (c) => (text += c)).on('end', () => done({ status: res.statusCode, headers: res.headers, text, json: () => JSON.parse(text) }));
    });
    req.on('error', fail).end(json && JSON.stringify(json));
  });
  const from = (host, site = 'same-origin') => ({ origin: `https://${host}`, 'sec-fetch-site': site });
  const login = (host, headers) => ask(host, '/api/login', { method: 'POST', json: { password: 'pw' }, headers });

  const page = await ask(HOST, '/');
  assert.match(page.headers['content-security-policy'], /default-src 'self'/, 'only its own host, whichever it is');
  assert.doesNotMatch(page.headers['content-security-policy'], /example\.com/);
  assert.equal((await ask(HOST, '/t.js')).status, 200);
  const set = (await login(HOST, from(HOST))).headers['set-cookie'][0];
  assert.match(set, /; HttpOnly; SameSite=Lax; .*; Secure$/);
  assert.doesNotMatch(set, /domain=/i, 'the session stays on the host it was opened on');
  const cookie = set.split(';')[0];
  assert.deepEqual((await ask(HOST, '/api/me', { headers: { cookie } })).json(), { loggedIn: true, deploys: false, login: { github: false, password: true } });

  // A page of another host, even of the same domain, cannot change anything with this session.
  const change = (headers) => ask(HOST, `/api/sites/${SITE}`, { method: 'PATCH', json: { name: 'Changed' }, headers: { cookie, ...headers } });
  for (const headers of [from('shop.example.com', 'same-site'), from('evil.example.net', 'cross-site'), { origin: 'https://shop.example.com' }, { origin: 'null' }]) assert.equal((await change(headers)).status, 403, JSON.stringify(headers));
  for (const headers of [from(HOST), { origin: `https://${HOST}` }, {}]) assert.equal((await change(headers)).status, 200, JSON.stringify(headers));
  assert.equal((await login(HOST, from('shop.example.com', 'same-site'))).status, 403);

  // The collector answers sites of any host.
  const hit = await ask(HOST, '/e', { method: 'POST', json: { s: SITE, k: 'view', u: 'https://shop.example.com/' }, headers: { 'user-agent': UA, ...from('shop.example.com', 'cross-site') } });
  assert.equal(hit.status, 200);
  assert.equal(hit.headers['access-control-allow-origin'], '*');
});

/* The visitor's address behind a proxy */

test('TRUST_PROXY: which header holds the address, and one line in the log when it looks wrong', () => {
  const read = (trust, headers) => {
    const said = [];
    const reader = addressReader(trust, (line) => said.push(line));
    const address = reader({ headers, socket: { remoteAddress: '172.18.0.2' } });
    reader({ headers, socket: { remoteAddress: '172.18.0.2' } });
    assert.ok(said.length <= 1, 'said once');
    return [address, said[0] ?? ''];
  };
  const cf = { 'cf-connecting-ip': '198.51.100.7' };
  // Cloudflare tunnel, then a reverse proxy: the last X-Forwarded-For is the tunnel, not the visitor.
  const tunnel = { ...cf, 'x-forwarded-for': '198.51.100.7, 172.20.0.5' };
  assert.deepEqual(read('cloudflare', tunnel), ['198.51.100.7', '']);
  assert.deepEqual(read('proxy', { 'x-forwarded-for': '203.0.113.9, 198.51.100.7' }), ['198.51.100.7', ''], 'what the visitor wrote comes first, what the proxy added comes last');
  assert.deepEqual(read('none', {}), ['172.18.0.2', '']);

  for (const [trust, headers, address] of [['none', tunnel, '172.18.0.2'], ['none', { 'x-forwarded-for': '198.51.100.7' }, '172.18.0.2'], ['proxy', tunnel, '172.20.0.5'], ['cloudflare', { 'x-forwarded-for': '198.51.100.7' }, '172.18.0.2']]) {
    const [got, line] = read(trust, headers);
    assert.equal(got, address, `${trust} ${JSON.stringify(headers)}`);
    assert.match(line, /TRUST_PROXY/);
  }
  assert.deepEqual(read('2', tunnel), ['198.51.100.7', '']);
  assert.deepEqual(read('2', { ...cf, 'x-forwarded-for': '10.0.1.3' }), ['10.0.1.3', ''], 'came in past the tunnel');
  assert.deepEqual(read('2', {}), ['172.18.0.2', '']);
  assert.deepEqual(read('cloudflare', {}), ['172.18.0.2', ''], 'a health check from inside is fine');
  assert.throws(() => addressReader('yes'), /TRUST_PROXY must be none, proxy, cloudflare or a number/);
});

test('by default nobody can pick the address that limits wrong passwords', async () => {
  const wrong = (base, ip) => fetch(`${base}/api/login`, { method: 'POST', headers: { 'x-forwarded-for': ip, 'cf-connecting-ip': ip, 'x-real-ip': ip }, body: '{"password":"no"}' }).then((r) => r.status);
  const twelve = (base) => Promise.all(Array.from({ length: 10 }, (_, i) => wrong(base, `198.51.100.${i}`))).then(() => wrong(base, '198.51.100.99'));
  const warn = console.warn;
  console.warn = () => {};
  try {
    assert.equal(await twelve((await start({ trustProxy: 'none' })).base), 429);
    assert.equal(await twelve((await start({ trustProxy: 'cloudflare' })).base), 401, 'behind the proxy, each visitor has its own count');
  } finally {
    console.warn = warn;
  }
});
