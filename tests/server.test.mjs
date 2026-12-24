// End to end: a real server on a random port, an in-memory database, requests like a browser would send.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createApp } from '../server.mjs';
import { channelOf, sourceFromHost, sourceFromUserAgent } from '../lib/sources.mjs';
import { cleanConfig, pageName } from '../lib/config.mjs';
import { bucket, bucketer } from '../lib/time.mjs';

let app, base, cookie = '', site;
const UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const pause = (ms = 15) => new Promise((r) => setTimeout(r, ms));

async function api(path, opts = {}) {
  const res = await fetch(base + path, { ...opts, headers: { 'content-type': 'application/json', cookie, ...(opts.headers ?? {}) }, body: opts.json ? JSON.stringify(opts.json) : opts.body });
  const set = res.headers.get('set-cookie');
  if (set) cookie = set.split(';')[0];
  const t = await res.text();
  let body = t;
  try { body = JSON.parse(t); } catch {}
  return { status: res.status, body };
}
const hit = (payload, headers = {}) =>
  fetch(base + '/e', { method: 'POST', headers: { 'content-type': 'text/plain', 'user-agent': UA, ...headers }, body: JSON.stringify({ s: site.id, w: 390, ...payload }) });

before(async () => {
  app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', summaryToken: 'sum', trustProxy: 'proxy' });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${app.server.address().port}`;
});
after(() => app.server.close());

test('sources: referrers, AI, in-app browsers, channels', () => {
  assert.equal(sourceFromHost('www.google.co.uk'), 'google');
  assert.equal(sourceFromHost('gemini.google.com'), 'gemini');
  assert.equal(sourceFromHost('mail.google.com'), 'gmail');
  assert.equal(sourceFromHost('t.co'), 'x');
  assert.equal(sourceFromUserAgent('Mozilla/5.0 ... Instagram 300.0'), 'instagram');
  assert.equal(sourceFromUserAgent('... Telegram-Android/10'), 'telegram');
  assert.equal(channelOf('chatgpt'), 'ai');
  assert.equal(channelOf('google'), 'search');
  assert.equal(channelOf('youtube'), 'social');
  assert.equal(channelOf('google', 'cpc'), 'paid');
  assert.equal(channelOf('direct'), 'direct');
});

test('config is cleaned and names pages', () => {
  const c = cleanConfig({ pages: { '/join': 'Join us', '/guides/*': 'Guide', '/n': 3 }, exclude: ['/admin', 'account', ' https://example.com/private/* ', 3, '', '/account'], junk: 1 });
  assert.deepEqual(c, { pages: { '/join': 'Join us', '/guides/*': 'Guide' }, exclude: ['/admin', '/account', '/private/*'] });
  assert.equal(pageName(c, '/join'), 'Join us');
  assert.equal(pageName(c, '/guides/tools'), 'Guide tools');
  assert.equal(pageName(c, '/'), 'Home');
});

test('HEAD answers like GET, without the body', async () => {
  for (const path of ['/', '/t.js', '/theme.css']) {
    const r = await fetch(base + path, { method: 'HEAD' });
    assert.equal(r.status, 200, path);
    assert.equal(r.headers.get('content-type'), (await fetch(base + path)).headers.get('content-type'));
    assert.equal(await r.text(), '');
  }
  assert.equal((await fetch(base + '/api/sites', { method: 'HEAD' })).status, 401);
  assert.equal((await fetch(base + '/e', { method: 'HEAD' })).status, 405);
});

test('the page names all its files, and browsers keep them until the next version', async () => {
  const html = await (await fetch(base + '/')).text();
  const files = [...html.matchAll(/(?:href|src)="(\/v\/[a-f0-9]{12}\/[^"]+)"/g)].map((m) => m[1]);
  assert.ok(files.length > 30);
  const seen = new Set(files.map((f) => f.replace(/^\/v\/\w+/, '')));
  for (const f of new Set(files)) {
    const r = await fetch(base + f);
    assert.equal(r.status, 200, f);
    assert.match(r.headers.get('cache-control'), /immutable/, f);
    // What a file imports is named in the page too: nothing is discovered late.
    const text = await r.text();
    for (const [, to] of text.matchAll(f.endsWith('.js') ? /^(?:import|export)\b[^'"]*?from '(\.[^']+)'/gm : /@import url\('([^']+)'\)/g)) {
      const path = new URL(to, 'http://x' + f).pathname.replace(/^\/v\/\w+/, '');
      assert.ok(seen.has(path), `${f} imports ${path}`);
    }
  }
  const old = await fetch(base + '/v/000000000000/ui/app.js');
  assert.deepEqual([old.status, old.headers.get('cache-control')], [404, 'no-store']);
  assert.equal((await fetch(base + '/ui/app.js')).headers.get('cache-control'), 'no-cache');
});

test('chart steps kept by quarter of an hour are the exact ones, also when the clocks change', () => {
  for (const tz of ['UTC', 'Europe/Paris', 'Asia/Kathmandu', 'Australia/Lord_Howe', 'America/St_Johns', 'Pacific/Chatham'])
    for (const step of ['hour', 'day', 'month']) {
      const quick = bucketer(step, tz);
      for (const start of ['2026-03-28T22:00Z', '2026-04-04T12:00Z', '2026-10-24T22:00Z', '2026-12-31T08:00Z'])
        for (let t = Date.parse(start), n = 0; n < 500; n++, t += 7 * 60_000 + 13_000) assert.equal(quick(t), bucket(t, step, tz), `${tz} ${step} ${new Date(t).toISOString()}`);
    }
});

test('login and site creation', async () => {
  assert.equal((await api('/api/sites')).status, 401);
  assert.equal((await api('/api/login', { method: 'POST', json: { password: 'no' } })).status, 401);
  assert.equal((await api('/api/login', { method: 'POST', json: { password: 'pw' } })).status, 200);
  const r = await api('/api/sites', {
    method: 'POST',
    json: {
      name: 'Test', domain: 'https://www.shop.example.com/', timezone: 'Europe/Paris', config: { pages: { '/join': 'Join us' }, exclude: ['/admin'] },
    },
  });
  site = r.body;
  assert.equal(site.domain, 'shop.example.com');
});

test('a visit with consent: its source, pages, reading, clicks and goals', async () => {
  const v = 'a1b2c3d4e5f6a7b8c9d0', x = 'f0e1d2c3b4a5f6e7d8c9';
  const send = (body, u = 'https://shop.example.com/guides/compost') => hit({ v, x, u, ...body });
  assert.equal((await send({ k: 'view', a: { source: 'youtube', medium: 'video', campaign: 'video-42' } })).status, 204);
  await send({ k: 'read', ms: 40_000, dp: 60 });
  await send({ k: 'read', ms: 20_000, dp: 98 });
  await send({ k: 'click', h: '/join', t: 'Join the gardeners’ course' });
  await send({ k: 'click', h: 'https://seeds.example.net/', t: 'Our supplier' });
  await send({ k: 'view', a: { source: 'google' } }, 'https://shop.example.com/join');
  await send({ k: 'goal', n: 'signup', d: { plan: 'pro' } }, 'https://shop.example.com/join');
  await send({ k: 'goal', n: 'signup' }, 'https://shop.example.com/join');
  assert.equal((await send({ k: 'view' }, 'https://shop.example.com/admin/secret')).status, 204, 'excluded page ignored');
  assert.equal((await send({ k: 'view' }, 'https://evil.com/')).status, 403);
  await pause();

  const o = (await api(`/api/sites/${site.id}/overview?period=today`)).body;
  assert.deepEqual([o.current.visitors, o.current.pageviews, o.current.visits], [1, 2, 1]);
  assert.equal(o.systems[0].visitors, 1);
  assert.equal(o.systems[0].label, 'iOS');
  assert.deepEqual(o.sources.map((s) => [s.source, s.visitors]), [['youtube', 1]], 'the source of a visit is the one of its first page');
  assert.deepEqual(o.utm.map((u) => [u.name, u.value]), [['medium', 'video'], ['campaign', 'video-42']]);
  assert.deepEqual([o.entries[0].key, o.exits[0].key, o.exits[0].label], ['/guides/compost', '/join', 'Join us']);
  assert.deepEqual(o.goals, [{ name: 'signup', visitors: 1, count: 2, sources: [{ source: 'youtube', label: 'YouTube', visitors: 1 }] }]);
  assert.deepEqual(o.links.map((l) => [l.label, l.text, l.clicks]), [['seeds.example.net', 'Our supplier', 1]], 'a link inside the site is not one that leaves it');
  const guide = o.pages.find((p) => p.path === '/guides/compost');
  assert.deepEqual([guide.avgTime, guide.avgDepth, guide.readThrough], [60_000, 98, 1]);
  assert.equal(app.db.get("SELECT data FROM events WHERE kind = 'goal' AND data IS NOT NULL").data, '{"plan":"pro"}');
});

test('without consent: the server derives a visitor of the day, the page keeps it in memory', async () => {
  const h = { 'x-forwarded-for': '198.51.100.20', 'cf-ipcountry': 'AE' };
  const r1 = await hit({ k: 'view', u: 'https://shop.example.com/', a: { source: 'chatgpt' } }, h);
  assert.equal(r1.status, 200);
  const ids = await r1.json();
  assert.match(ids.v, /^h[0-9a-f]{30}$/);
  const r2 = await hit({ k: 'view', u: 'https://shop.example.com/plants' }, h);
  assert.deepEqual(await r2.json(), ids, 'same visitor, same visit');
  const r3 = await hit({ k: 'view', u: 'https://shop.example.com/' }, { ...h, 'x-forwarded-for': '198.51.100.21' });
  assert.notEqual((await r3.json()).v, ids.v);
  await pause();
  const o = (await api(`/api/sites/${site.id}/overview?period=today`)).body;
  assert.equal(o.channels.find((c) => c.channel === 'ai')?.visitors, 1);
  assert.ok(o.countries.some((c) => c.label === 'AE'));
});

test('speed, bots, summary of every site', async () => {
  for (const lcp of [1000, 2000, 3000, 5000]) await hit({ k: 'vitals', u: 'https://shop.example.com/', v: 'c1b2c3d4e5f6a7b8c9d0', x: 'c0e1d2c3b4a5f6e7d8c9', vt: { lcp, cls: 0.05, inp: 90, ttfb: 200 } });
  await pause();
  const sp = (await api(`/api/sites/${site.id}/speed?period=today`)).body;
  assert.equal(sp.samples, 4);
  assert.equal(sp.overall.lcp.p75, 3000);
  assert.equal(sp.overall.lcp.rating, 'fair');

  const bot = await fetch(base + '/e', { method: 'POST', headers: { 'user-agent': 'Googlebot/2.1' }, body: JSON.stringify({ s: site.id, k: 'view', u: 'https://shop.example.com/' }) });
  assert.equal(bot.status, 204);

  assert.equal((await fetch(base + '/api/summary')).status, 401);
  const all = await (await fetch(base + '/api/summary', { headers: { authorization: 'Bearer sum' } })).json();
  const mine = all.sites.find((s) => s.id === site.id);
  assert.deepEqual([mine.today.visitors, mine.period.visitors, mine.period.previousVisitors], [3, 3, null]);
  assert.ok(mine.pages.some((p) => p.path === '/guides/compost' && p.avgDepth === 98));
});

test('the script and the dashboard are served', async () => {
  const js = await fetch(base + '/t.js');
  assert.ok((await js.clone().text()).length < 17_500, 'the script goes in the pages of other sites: keep it small');
  assert.equal(js.status, 200);
  assert.match(js.headers.get('content-type'), /javascript/);
  // A visitor who comes back later does not download it again. The cache must be told to keep it for another hour.
  const etag = js.headers.get('etag');
  for (const tag of [etag, `W/${etag}`, etag.replace(/"$/, '-gzip"'), etag.replace(/"$/, '-zstd"')]) { // as a proxy that compresses gives it back
    const again = await fetch(base + '/t.js', { headers: { 'If-None-Match': tag } });
    assert.deepEqual([again.status, (await again.text()).length, again.headers.get('cache-control')], [304, 0, 'public, max-age=3600'], tag);
  }
  assert.equal((await fetch(base + '/t.js', { headers: { 'If-None-Match': '"an-older-one"' } })).status, 200);
  assert.equal((await fetch(base + '/')).status, 200);
});

test('themes, dashboard files, unknown routes', async () => {
  assert.match(await (await fetch(base + '/theme.css')).text(), /--accent/);
  assert.equal((await fetch(base + '/themes/mono.css')).status, 200);
  assert.equal((await fetch(base + '/ui/bricks/table.js')).headers.get('content-type'), 'text/javascript; charset=utf-8');
  const themes = (await api('/api/themes')).body;
  for (const name of ['ghz', 'mono', 'ocean']) assert.ok(themes.themes.includes(name), name);
  assert.equal(themes.default, 'ghz');
  assert.equal((await api(`/api/sites/${site.id}/nope`)).status, 404);
  assert.equal((await api('/api/sites/000000000000')).status, 404);
  assert.equal((await api('/api/nothing-here')).status, 404);
  const pages = (await api(`/api/sites/${site.id}/pages?period=today`)).body;
  assert.ok(Array.isArray(pages) && pages.length > 0);
  // The login cookie is required for every site route.
  assert.equal((await fetch(`${base}/api/sites/${site.id}/overview`)).status, 401);
  assert.equal((await fetch(`${base}/api/themes`)).status, 401);
});

test('history imported from Vercel counts only before tracking started', async () => {
  const { openDb } = await import('../lib/db.mjs');
  const { importHistory } = await import('../lib/history.mjs');
  const { vercelRows, normalize } = await import('../lib/import/vercel.mjs');
  const { reports } = await import('../lib/reports/index.mjs');
  assert.equal(normalize('browser', 'Chrome Mobile'), 'Chrome');
  assert.equal(normalize('os', 'Mac'), 'macOS');
  assert.equal(normalize('source', 'www.google.com', 'shop.test'), 'google');
  assert.equal(normalize('source', 'shop.test', 'shop.test'), 'direct');
  assert.equal(normalize('source', ''), 'direct');

  const db = openDb(':memory:');
  const DAY = 86_400_000;
  const today = Math.floor(Date.now() / DAY) * DAY;
  const d = (n) => new Date(today - n * DAY).toISOString();
  db.run("INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES ('h1h1h1h1h1h1', 'H', 'shop.test', 'UTC', '{}', ?)", today - 20 * DAY);
  const files = {
    days: [{ timestamp: d(5), visitors: 10, pageviews: 30 }, { timestamp: d(4), visitors: 20, pageviews: 50 }, { timestamp: d(1), visitors: 99, pageviews: 999 }],
    requestPath: [{ timestamp: d(5), visitors: 10, pageviews: 30, requestPath: '/a' }, { timestamp: d(4), visitors: 20, pageviews: 50, requestPath: '/a' }],
    referrerHostname: [{ timestamp: d(5), visitors: 4, pageviews: 9, referrerHostname: 'youtube.com' }],
  };
  assert.ok(importHistory(db, 'h1h1h1h1h1h1', 'vercel', vercelRows(files, 'shop.test')) > 0);
  // Tracking starts 2 days ago: the imported day 1 is dropped, days 5 and 4 count.
  db.run("INSERT INTO visits (site, id, visitor, started_at, last_at, pages) VALUES ('h1h1h1h1h1h1', 'v1', 'p1', ?, ?, 3)", today - 2 * DAY + 1000, today - 2 * DAY + 2000);
  const site = db.get("SELECT * FROM sites WHERE id = 'h1h1h1h1h1h1'");
  const o = reports.overview(db, site, { period: '7d' });
  assert.equal(o.current.pageviews, 30 + 50 + 3);
  assert.equal(o.current.visitors, 10 + 20 + 1);
  assert.equal(o.series.reduce((n, b) => n + b.pageviews, 0), 83);
  assert.equal(o.sources.find((s) => s.source === 'youtube').visitors, 4);
  assert.equal(o.pages.find((p) => p.path === '/a').views, 80);
  assert.ok(o.imported && o.imported.origin === 'vercel');
  // A second import replaces the first, it does not add to it.
  importHistory(db, 'h1h1h1h1h1h1', 'vercel', vercelRows(files, 'shop.test'));
  assert.equal(reports.overview(db, site, { period: '7d' }).current.pageviews, 83);
  db.close();
});
