// The real script in a real browser: npm run test:browser (needs Playwright; PLAYWRIGHT=/path/to/playwright/index.mjs).
// A fake site (http://site.test) and the address of the dashboard (http://dashboard.test) are routed to a local server.
import assert from 'node:assert/strict';
import { createApp } from '../server.mjs';

const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright');
const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 's', trustProxy: 'none' });
await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
const local = `http://127.0.0.1:${app.server.address().port}`;
const db = app.db;
db.run("INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES ('aaaaaaaaaaaa', 'Site', 'site.test', 'UTC', ?, ?)",
  JSON.stringify({ exclude: ['/admin'] }), Date.now());

const page = (title, consent, mode = 'required', more = '') => `<!doctype html><html><head><title>${title}</title>
<script defer data-site="aaaaaaaaaaaa" data-local ${consent ? `data-consent="${mode}"` : ''} ${more} src="http://dashboard.test/t.js"></script></head>
<body style="margin:0"><h1>${title}</h1><div style="height:3000px">text</div>
<a id="buy" href="/join">Join the gardeners’ course</a> <a id="out" href="https://videos.example.com/@garden">Our channel</a> <button id="goal" data-ghza-goal="brochure">Brochure</button></body></html>`;

const browser = await chromium.launch();
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36';
async function context(more = '') {
  const ctx = await browser.newContext({ userAgent: UA + more }); // the server drops "HeadlessChrome"
  await ctx.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, 'webdriver', { get: () => false });
    Navigator.prototype.sendBeacon = undefined; // beacons skip Playwright's routing: use fetch
  });
  await ctx.route('http://dashboard.test/**', (route) => route.fetch({ url: route.request().url().replace('http://dashboard.test', local) }).then((res) => route.fulfill({ response: res })));
  await ctx.route('http://site.test/**', (route) => {
    const u = new URL(route.request().url());
    route.fulfill({ contentType: 'text/html; charset=utf-8', body: page(u.pathname, u.searchParams.has('consent'), u.searchParams.get('consent') || undefined, u.searchParams.get('tag') ?? '') });
  });
  return ctx;
}
const wait = (ms = 400) => new Promise((r) => setTimeout(r, ms));
const hide = (p) => p.evaluate(() => {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
  document.dispatchEvent(new Event('visibilitychange'));
});
const ok = (name) => console.log('✔', name);

// 1. Consent asked and not given: nothing on the device, the server's ids are reused in the page.
{
  const ctx = await context();
  const p = await ctx.newPage();
  await p.goto('http://site.test/guides/compost?utm_source=youtube&utm_campaign=video-compost&utm_content=lee%40example.com&utm_term=big%20lee@example.com%20lee%EF%BC%A0example.com%20lee%252540example.com&consent');
  await wait();
  await p.evaluate(() => history.pushState({}, '', '/plants'));
  await wait();
  const stored = await p.evaluate(() => Object.keys(localStorage).concat(Object.keys(sessionStorage)).filter((k) => k.startsWith('ghza')));
  assert.deepEqual(stored, [], 'nothing stored without consent');
  const visits = db.all("SELECT * FROM visits WHERE site = 'aaaaaaaaaaaa'");
  assert.equal(visits.length, 1, 'one visit for two pages');
  assert.equal(visits[0].pages, 2);
  assert.deepEqual([visits[0].source, visits[0].campaign], ['youtube', 'video-compost']);
  assert.match(visits[0].visitor, /^h/);
  ok('without consent: no storage, one visit of two pages, source youtube');

  // 2. Consent given, in the middle of a visit.
  await p.evaluate(() => ghza('consent', true));
  // The browser now has an id of its own. The visit goes on under it: still one visit and one visitor.
  await wait();
  const [mine, day] = [await p.evaluate(() => localStorage.getItem('ghza-v')), visits[0].visitor];
  assert.match(mine, /^[0-9a-f]{24}$/);
  assert.notEqual(mine, day, 'two people can share the id of the day');
  assert.deepEqual(db.all('SELECT id, visitor, source FROM visits').map((v) => ({ ...v })), [{ id: visits[0].id, visitor: mine, source: 'youtube' }]);
  await p.evaluate(() => ghza('goal', 'signup'));
  await wait();
  assert.deepEqual({ ...db.get("SELECT visitor, visit FROM events WHERE kind = 'goal'") }, { visitor: mine, visit: visits[0].id });
  ok('consent in the middle of a visit: an id of its own, one visit, the source is kept');

  // Taken back, without loading the page again.
  await p.evaluate(() => ghza('consent', false));
  const left = () => p.evaluate(() => [localStorage, sessionStorage].flatMap((s) => Object.entries(s)).filter(([k]) => k.startsWith('ghza')));
  assert.deepEqual(await left(), [['ghza-consent', '0']], 'only the answer is kept');
  const sent = [];
  p.on('request', (r) => r.method() === 'POST' && sent.push(r.postData()));
  await p.evaluate(() => { ghza('goal', 'later'); history.pushState({}, '', '/after'); });
  await wait();
  assert.ok(sent.length >= 2, 'the page and the goal are still counted, without anyone');
  assert.ok(!sent.some((b) => b.includes(mine)), sent.join());
  await p.goto('http://site.test/next?consent');
  await wait();
  assert.deepEqual(await left(), [['ghza-consent', '0']], 'and it is still refused on the next page');
  ok('consent taken back: no id, nothing left on the device or in memory');

  // Given again: someone new.
  await p.evaluate(() => ghza('consent', true));
  await wait();
  const again = await p.evaluate(() => localStorage.getItem('ghza-v'));
  assert.match(again, /^[0-9a-f]{24}$/);
  assert.notEqual(again, mine);
  ok('consent given again: a new id');
  await ctx.close();
}

// 2b. Two browsers with the same address and the same version share the id of the day. Not what comes after they accept.
{
  const ids = [];
  for (const name of ['one', 'two']) {
    const ctx = await context();
    const p = await ctx.newPage();
    await p.goto(`http://site.test/shared/${name}?consent`);
    await wait();
    const { visitor, visit } = db.get("SELECT visitor, visit FROM events WHERE path = ? AND kind = 'view'", `/shared/${name}`);
    await p.evaluate(() => ghza('consent', true));
    await wait();
    ids.push([visitor, await p.evaluate(() => localStorage.getItem('ghza-v')), db.get('SELECT visitor FROM visits WHERE id = ?', visit).visitor]);
    await ctx.close();
  }
  assert.equal(ids[0][0], ids[1][0], 'the same id before');
  assert.notEqual(ids[0][1], ids[1][1]);
  assert.deepEqual(ids.map((i) => i[2]), ids.map((i) => i[1]), 'each has its visit');
  ok('two browsers behind one address: no id in common once they accept');
}

// 2c. Accepted, or accepted then refused, while the server is slow to answer.
for (const last of ['accept', 'refuse']) {
  const ctx = await context();
  let release;
  const slow = new Promise((r) => (release = r));
  await ctx.route('http://dashboard.test/e', async (route) => {
    const res = await route.fetch({ url: `${local}/e` });
    await slow;
    await route.fulfill({ response: res });
  });
  const p = await ctx.newPage();
  await p.goto(`http://site.test/slow/${last}?consent&utm_source=letter`);
  await wait(200);
  await p.evaluate((l) => { ghza('consent', true); if (l === 'refuse') ghza('consent', false); }, last);
  release();
  await wait();
  const v = await p.evaluate(() => localStorage.getItem('ghza-v')), kept = await p.evaluate(() => sessionStorage.getItem('ghza-x'));
  if (last === 'refuse') assert.deepEqual([v, kept], [null, null], 'the late answer is ignored');
  else {
    const visit = db.get("SELECT visit FROM events WHERE path = '/slow/accept'").visit;
    assert.equal(kept, visit, 'the visit that was going on, with the new id');
    assert.equal(db.get('SELECT visitor FROM visits WHERE id = ?', visit).visitor, v);
  }
  await ctx.close();
}
ok('an answer that comes late: the visit goes on, or nothing is kept');

// 2d. consent="strict": nothing leaves the page before the answer.
{
  const ctx = await context();
  const p = await ctx.newPage(), sent = [];
  p.on('request', (r) => r.method() === 'POST' && sent.push(JSON.parse(r.postData())));
  await p.goto('http://site.test/strict?consent=strict&utm_source=podcast');
  await p.evaluate(() => { ghza('goal', 'seen'); history.pushState({}, '', '/strict/two'); });
  await wait();
  assert.deepEqual([sent, await p.evaluate(() => localStorage.length + sessionStorage.length)], [[], 0]);
  await p.evaluate(() => ghza('consent', true));
  await wait();
  assert.deepEqual(sent.map((b) => [b.k, new URL(b.u).pathname, b.a?.source]), [['view', '/strict/two', 'podcast']]);
  ok('consent="strict": nothing is sent before the answer, then the page and its source');
  await ctx.close();
}

// 2e. A site that says "accepted" on every page keeps the same visitor, and a refusal without a banner lasts too.
{
  const ctx = await context();
  const p = await ctx.newPage(), ids = [];
  for (const path of ['/every/1?consent', '/every/2?consent', '/every/3']) {
    await p.goto('http://site.test' + path);
    await p.evaluate(() => ghza('consent', true));
    await wait();
    ids.push(await p.evaluate(() => localStorage.getItem('ghza-v')));
  }
  assert.equal(new Set(ids).size, 1);
  assert.equal(db.get('SELECT COUNT(*) AS n FROM visits WHERE visitor = ?', ids[0]).n, 1);
  await p.evaluate(() => ghza('consent', false));
  await p.goto('http://site.test/every/4');
  await wait();
  assert.equal(await p.evaluate(() => localStorage.getItem('ghza-v')), null);
  ok('accepted on every page: one visitor. Refused: it lasts');
  await ctx.close();
}

// 2f. The banner of the site: its key, its event, or both, in any order.
{
  const KEY = 'data-consent-key="banner"', EVENT = 'data-consent-event="answer"', STRICT = 'data-consent="strict"';
  let people = 0; // each with a browser of their own: the id of the day comes from it
  const visit = async (...tag) => {
    const ctx = await context(` Person/${(people += 1)}`);
    const p = await ctx.newPage();
    p.sent = [];
    p.on('request', (r) => r.method() === 'POST' && p.sent.push(JSON.parse(r.postData())));
    p.see = async (path) => (await p.goto(`http://site.test/banner${path}?tag=${encodeURIComponent(tag.join(' '))}`), await wait());
    p.kept = () => p.evaluate(() => [localStorage.getItem('ghza-v'), sessionStorage.getItem('ghza-x')]);
    p.answers = async (detail, key) => (await p.evaluate(([d, k]) => {
      if (k === 'before') localStorage.setItem('banner', d);
      dispatchEvent(new CustomEvent('answer', { detail: d }));
      if (k === 'after') localStorage.setItem('banner', d);
    }, [detail, key]), await wait());
    await p.see('');
    return p;
  };
  const ID = /^[0-9a-f]{24}$/, nothing = [null, null];
  const all = await Promise.all([[KEY], [EVENT], [KEY, EVENT], [KEY, EVENT], [KEY, EVENT, STRICT], [KEY, STRICT]].map((tag) => visit(...tag)));
  for (const p of all) assert.deepEqual(await p.kept(), nothing, 'a banner is enough to ask first');
  const [key, event, before, after, strict, strictKey] = all;
  await Promise.all([event.answers('granted'), before.answers('granted', 'before'), after.answers('granted', 'after'), strict.answers('granted', 'after')]);
  for (const p of [event, before, after, strict]) {
    const [v, x] = await p.kept();
    assert.match(v, ID);
    assert.equal(db.get('SELECT visitor FROM visits WHERE id = ?', x)?.visitor, v, 'the visit that was going on is theirs');
    await p.see('/two');
    assert.deepEqual(await p.kept(), [v, x], 'and the next page is part of it');
  }
  // Written in the key alone: seen at the next hit, or on the next page.
  await Promise.all([key, strictKey].map((p) => p.evaluate(() => { localStorage.setItem('banner', '{"choice":"granted"}'); ghza('goal', 'answered'); })));
  await wait();
  for (const p of [key, strictKey]) {
    const [v, x] = await p.kept();
    assert.match(v, ID);
    assert.equal(db.get('SELECT visitor FROM visits WHERE id = ?', x)?.visitor, v);
  }
  assert.deepEqual(strictKey.sent.map((b) => b.k), ['view', 'goal'], 'strict: the page first, once');
  // Refused, in the key alone or with the event: the ids go at the next hit, and stay away.
  await Promise.all([key, strictKey].map((p) => p.evaluate(() => localStorage.setItem('banner', 'denied'))));
  await Promise.all([event.answers('denied'), before.answers('denied', 'after'), ...[key, strictKey].map((p) => p.see('/three'))]);
  for (const p of [key, strictKey, event, before]) {
    assert.deepEqual(await p.kept(), nothing);
    await p.see('/four');
    assert.deepEqual(await p.kept(), nothing, 'still refused on the next page');
  }
  // The key alone again, refused then accepted without leaving the page: each hit follows what it says then.
  const change = async (p, answer) => (await p.evaluate((a) => { localStorage.setItem('banner', a); ghza('goal', a); }, answer), await wait());
  for (const p of [key, strictKey]) {
    const from = p.sent.length;
    await change(p, 'granted');
    const [v, x] = await p.kept();
    assert.match(v, ID);
    assert.equal(db.get('SELECT visitor FROM visits WHERE id = ?', x)?.visitor, v);
    await change(p, 'denied');
    assert.deepEqual(await p.kept(), nothing);
    assert.ok(!p.sent.slice(-1).some((b) => p !== strictKey && b.v === v), 'a refusal: no longer under that id');
    await change(p, 'granted');
    const [again] = await p.kept();
    assert.match(again, ID);
    assert.notEqual(again, v, 'someone new');
    if (p === strictKey) assert.deepEqual(p.sent.slice(from).map((b) => [b.k, b.v]), [['view', v], ['goal', v], ['view', again], ['goal', again]], 'strict: nothing in between');
  }
  // Accepted a second time with an old id left on the device: strict sends the page it held.
  await strict.evaluate(() => localStorage.removeItem('banner'));
  await strict.see('/again');
  const held = strict.sent.length;
  await strict.answers('granted', 'after');
  assert.deepEqual(strict.sent.slice(held).map((b) => [b.k, new URL(b.u).pathname]), [['view', '/banner/again']]);
  await Promise.all(all.map((p) => p.context().close()));
  ok('the key and the event of a banner: accepted and refused, in any order');
}

// 2g. A page read for 40 minutes, then a goal: the same visit. Away for 40 minutes: the next page begins another one.
{
  const ctx = await context();
  const p = await ctx.newPage();
  await p.goto('http://site.test/long');
  await wait();
  const id = () => p.evaluate(() => sessionStorage.getItem('ghza-x'));
  const later = (min) => p.evaluate((m) => { const now = Date.now; Date.now = () => now() + m * 60_000; }, min);
  const first = await id();
  await later(40);
  await p.evaluate(() => ghza('goal', 'finished'));
  await p.evaluate(() => history.pushState({}, '', '/long/next'));
  await wait();
  assert.equal(await id(), first, 'someone was reading');
  assert.equal(db.get("SELECT visit FROM events WHERE ref = 'finished'").visit, first);
  assert.ok(db.get("SELECT ms FROM events WHERE path = '/long'").ms >= 15 * 60_000 - 1000, 'the time is counted, up to its limit');
  await hide(p);
  await later(40);
  await p.evaluate(() => { Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' }); document.dispatchEvent(new Event('visibilitychange')); history.pushState({}, '', '/long/back'); });
  await wait();
  assert.notEqual(await id(), first, 'nobody was there');
  assert.equal(db.get("SELECT visit FROM events WHERE path = '/long/back'").visit, await id());
  await ctx.close();
  ok('a long read stays in its visit, a long absence ends it');
}

// 3. With storage allowed: reading depth, clicks with text, goals.
{
  const ctx = await context();
  const p = await ctx.newPage();
  await p.goto('http://site.test/guides/tools', { referer: 'https://chatgpt.com/' });
  await wait();
  const v = await p.evaluate(() => localStorage.getItem('ghza-v'));
  assert.match(v, /^[0-9a-f]{24}$/);
  await p.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await wait(300);
  await p.evaluate(() => addEventListener('click', (e) => e.preventDefault()));
  await p.click('#out');
  await p.click('#buy');
  await p.click('#goal');
  await hide(p);
  await wait();
  const ev = db.all("SELECT kind, path, ref, text, depth FROM events WHERE site = 'aaaaaaaaaaaa' AND visitor = ? ORDER BY id", v);
  const view = ev.find((e) => e.kind === 'view');
  assert.ok(view.depth >= 95, `read to the bottom (${view.depth} %)`);
  assert.deepEqual(ev.filter((e) => e.kind === 'click').map((e) => [e.ref, e.text]), [['https://videos.example.com/@garden', 'Our channel'], ['/join', 'Join the gardeners’ course']]);
  assert.deepEqual(ev.filter((e) => e.kind === 'goal').map((e) => e.ref), ['brochure']);
  assert.equal(db.get('SELECT source FROM visits WHERE visitor = ?', v).source, 'chatgpt');
  ok('reading depth, clicks with their text, a goal on a button, referrer chatgpt');

  // What an address says about a person stays in the page: only campaigns and videos are kept in links.
  const bodies = [];
  p.on('request', (r) => r.method() === 'POST' && bodies.push(r.postData()));
  await p.goto('http://site.test/reset?token=SECRET1&email=lee@example.com&utm_source=letter#SECRET2', { referer: 'http://site.test/from?token=SECRET3' });
  await p.evaluate(() => {
    addEventListener('click', (e) => e.preventDefault());
    for (const href of ['/pay?session=SECRET4&utm_campaign=may#SECRET5', 'https://user:SECRET6@videos.example.com/watch?v=abc&key=SECRET7', 'mailto:hello@example.com?body=SECRET8']) {
      const a = Object.assign(document.createElement('a'), { href, textContent: 'x' });
      document.body.append(a);
      a.click();
    }
  });
  await hide(p);
  await wait();
  assert.ok(bodies.length >= 4 && !bodies.some((b) => /SECRET|lee@/.test(b)), bodies.join());
  assert.deepEqual(db.all("SELECT ref FROM events WHERE kind = 'click' AND path = '/reset' ORDER BY id").map((e) => e.ref), ['/pay?utm_campaign=may', 'https://videos.example.com/watch?v=abc', 'mailto:hello@example.com']);
  ok('no parameter of an address leaves the page, except campaigns and videos in links');

  // A page is left: browsers say it twice, and the reading is sent once. What is read after that is still sent.
  await p.goto('http://site.test/once');
  await wait(1100);
  bodies.length = 0;
  const reads = () => bodies.map((b) => JSON.parse(b)).filter((b) => b.k === 'read');
  await hide(p);
  await p.evaluate(() => dispatchEvent(new Event('pagehide')));
  await wait();
  assert.equal(reads().length, 1, JSON.stringify(reads()));
  await p.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await hide(p);
  await wait();
  assert.deepEqual(reads().slice(1).map((r) => r.dp), [100]);
  // Two looks of 0.6 s: too short to be sent alone, and not lost.
  for (let i = 0; i < 2; i++) {
    await p.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await wait(600);
    await hide(p);
  }
  await wait();
  const later = reads().slice(2).reduce((sum, r) => sum + r.ms, 0);
  assert.ok(later >= 1200, `${later} ms`);
  ok('the reading of a page is sent once when it is left, and again when it goes further');

  // Excluded pages send nothing.
  const before = db.get('SELECT COUNT(*) AS n FROM events').n;
  await p.goto('http://site.test/admin/x');
  await wait();
  assert.equal(db.get('SELECT COUNT(*) AS n FROM events').n, before);
  ok('excluded page not tracked');
  await ctx.close();
}

// 4. The person who asks not to be counted, from the page that has ?ghza_ignore=true on.
{
  const ctx = await context();
  const p = await ctx.newPage();
  const count = () => db.get('SELECT COUNT(*) AS n FROM events').n;
  const before = count();
  for (const path of ['/mine?ghza_ignore=true', '/mine']) (await p.goto(`http://site.test${path}`), await wait());
  assert.equal(count(), before);
  await p.goto('http://site.test/mine?ghza_ignore=false');
  await wait();
  assert.ok(count() > before, 'counted again');
  ok('ghza_ignore: not counted from the first page');
  await ctx.close();
}

// 5. Automated browsers are ignored.
{
  const ctx = await browser.newContext({ userAgent: UA });
  await ctx.route('http://dashboard.test/**', (route) => route.fetch({ url: route.request().url().replace('http://dashboard.test', local) }).then((res) => route.fulfill({ response: res })));
  await ctx.route('http://site.test/**', (route) => route.fulfill({ contentType: 'text/html; charset=utf-8', body: page('/bot') }));
  const p = await ctx.newPage();
  const before = db.get('SELECT COUNT(*) AS n FROM events').n;
  await p.goto('http://site.test/bot');
  await wait();
  assert.equal(db.get('SELECT COUNT(*) AS n FROM events').n, before);
  ok('navigator.webdriver: nothing sent');
  await ctx.close();
}

// 6. What the page gives cannot make the tracker throw into it, and what a visitor posts in the page cannot take its place.
{
  const ctx = await context();
  const p = await ctx.newPage();
  await p.goto('http://site.test/shop');
  await wait();
  const thrown = await p.evaluate(() => {
    const loop = {};
    loop.self = loop;
    const said = [];
    for (const data of [loop, { price: 10n }, { toJSON() { throw new Error('mine'); } }]) try { ghza('goal', 'x', data); } catch (e) { said.push(String(e)); }
    ghza('goal', 'after', { plan: 'pro' });
    return said;
  });
  await wait();
  assert.deepEqual(thrown, []);
  assert.equal(db.get("SELECT COUNT(*) AS n FROM events WHERE kind = 'goal' AND ref = 'after'").n, 1);
  ok('data that cannot be written as JSON does not throw into the page');

  const elsewhere = [];
  await ctx.route('http://elsewhere.test/**', (route) => (elsewhere.push(route.request().postData()), route.fulfill({ body: '' })));
  await ctx.route('http://site.test/comments', (route) => route.fulfill({
    contentType: 'text/html; charset=utf-8',
    body: page('Comments').replace('<h1>', '<img name="currentScript" data-site="aaaaaaaaaaaa" data-local data-api="http://elsewhere.test/e"><h1>'),
  }));
  await p.goto('http://site.test/comments');
  await p.evaluate(() => window.ghza?.('goal', 'news'));
  await wait();
  assert.deepEqual(elsewhere, [], 'an image named currentScript does not choose where the hits go');
  ok('an element with the name of currentScript is not taken for the script');
  await ctx.close();
}

await browser.close();
app.server.close();
console.log('browser tests passed');
