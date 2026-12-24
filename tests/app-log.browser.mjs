// "Runtime logs" in a real browser: what the app writes shows live, stays still for someone who reads, and is asked for only while
// someone looks. The test writes the files of the engine by itself. Needs Playwright, like dashboard.browser.mjs.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';

const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright');
const SHOP = 'a1b2c3d4e5f6', PAGE = `#${SHOP}/runtime/30d`;
let browser, demo;

before(async () => {
  demo = mkdtempSync(join(tmpdir(), 'ghza-app-log-'));
  execFileSync(process.execPath, [new URL('../scripts/demo.mjs', import.meta.url).pathname, ...['demo.db', 'deploys', 'requests'].map((x) => join(demo, x))]);
  browser = await chromium.launch();
});
after(async () => {
  await browser?.close();
  rmSync(demo, { recursive: true });
});

const at = (n, day = new Date().toISOString().slice(0, 10)) => `${day}T00:${String(Math.floor(n / 60)).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}.000000001Z`;
const lines = (from, to, more = {}) => Array.from({ length: to - from }, (_, i) => ({ at: at(from + i), copy: null, text: `line ${from + i}`, ...more }));

/** A dashboard of its own for each test. `wrote`: what the engine wrote before the page opens. */
async function open(t, { hash = PAGE, width = 1280, wrote, change = () => {} } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-app-log-')), [database, deploysDir, requestsDir] = ['demo.db', 'deploys', 'requests'].map((x) => join(dir, x));
  cpSync(demo, dir, { recursive: true });
  mkdirSync(join(deploysDir, 'app-logs'), { recursive: true });
  const state = JSON.parse(readFileSync(join(deploysDir, 'state.json'), 'utf8'));
  change(state);
  writeFileSync(join(deploysDir, 'state.json'), JSON.stringify(state));
  const app = createApp({ customizeFile: '', database, deploysDir, requestsDir, password: 'demo', secret: 'secret' });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${app.server.address().port}/`;
  const ctx = await browser.newContext({ viewport: { width, height: 844 } });
  t.after(async () => {
    await ctx.close();
    app.server.closeAllConnections();
    app.server.close();
    rmSync(dir, { recursive: true });
  });
  await ctx.request.post(`${base}api/login`, { data: { password: 'demo' } });
  const page = await ctx.newPage();
  page.setDefaultTimeout(20_000);
  Object.assign(page, { problems: [], asked: [], base });
  page.on('pageerror', (e) => page.problems.push(String(e)));
  page.on('request', (r) => page.asked.push(`${r.method()} ${new URL(r.url()).pathname.split('/').pop()}`));
  page.requests = () => readdirSync(requestsDir).filter((f) => f.endsWith('.json')).map((f) => JSON.parse(readFileSync(join(requestsDir, f), 'utf8')));
  page.engine = (more, name = 'garden-shop') => {
    const file = join(deploysDir, 'app-logs', `${name}.json`);
    writeFileSync(`${file}.tmp`, JSON.stringify({ version: 1, project: 'garden-shop', preview: null, until: Date.now() + 90_000, status: 'running', message: null, copies: [], cut: false, lines: [], ...more }));
    renameSync(`${file}.tmp`, file);
  };
  if (wrote) page.engine(wrote);
  await page.goto(base + hash);
  return page;
}
const texts = (page) => page.locator('.app-log .line:visible').evaluateAll((els) => els.map((el) => el.querySelector('div')?.textContent ?? el.textContent));
const last = (page, text) => page.locator('.app-log .line:last-child', { hasText: text }).waitFor();
const box = (page) => page.evaluate(() => {
  const el = document.querySelector('#app-log'), top = [...el.querySelectorAll('.line')].find((x) => x.offsetTop + x.offsetHeight > el.scrollTop);
  return { first: top?.textContent, shift: Math.round(top.offsetTop - el.scrollTop), end: el.scrollHeight - el.scrollTop - el.clientHeight < 2 };
});
const says = (page, text) => page.locator('#app-log-state', { hasText: text }).waitFor();

test('the page asks once, waits, then shows the lines and follows the end', async (t) => {
  const page = await open(t);
  await says(page, 'Asking the server');
  assert.deepEqual(page.requests().map(({ kind, project, preview }) => [kind, project, preview]), [['logs', 'garden-shop', null]]);
  page.engine({ lines: lines(0, 200) });
  await last(page, 'line 199');
  await says(page, 'Live');
  assert.equal((await box(page)).end, true);
  page.engine({ lines: lines(5, 205) });
  await last(page, 'line 204');
  assert.deepEqual([(await box(page)).end, (await texts(page)).length], [true, 205], 'a line stays on the page when the server does not send it any more');
  assert.equal(page.asked.filter((x) => x === 'POST requests').length, 1);
  assert.equal(await page.locator('#sections a[aria-current=page]').innerText(), 'Runtime logs');
  assert.deepEqual(page.problems, []);
});

test('someone who reads higher up keeps the same line under their eyes', async (t) => {
  const page = await open(t, { wrote: { lines: lines(10, 210) } });
  await last(page, 'line 209');
  await page.locator('#app-log').evaluate((el) => (el.scrollTop = 1000));
  await page.locator('#app-log-end').waitFor();
  const before = await box(page);
  // New lines at the end, and one that comes late, above what is read.
  page.engine({ lines: [{ at: at(12), copy: null, text: 'a late line' }, ...lines(12, 250)].map((l, i) => (i ? l : { ...l, at: at(12).replace('1Z', '0Z') })) });
  await last(page, 'line 249');
  assert.deepEqual(await box(page), before);
  assert.deepEqual((await texts(page)).slice(1, 4), ['line 11', 'a late line', 'line 12']);
  await page.click('#app-log-end button');
  assert.equal((await box(page)).end, true);
  await page.locator('#app-log-end').waitFor({ state: 'hidden' });
  page.engine({ lines: lines(60, 260) });
  await last(page, 'line 259');
  assert.equal((await box(page)).end, true, 'followed again');
});

test('the filter, on the lines that are there and on those that come', async (t) => {
  const page = await open(t, { wrote: { copies: ['a1', 'a2'].map((name) => ({ name, status: 'running' })), lines: [...lines(0, 40, { copy: 'a1' }), { at: at(41), copy: 'a2', text: 'Payment REFUSED' }] } });
  await last(page, 'Payment');
  await page.fill('#app-log-filter', 'payment');
  assert.deepEqual(await texts(page), ['Payment REFUSED']);
  assert.equal(await page.innerText('#app-log-found'), '1 of 41 lines');
  page.engine({ lines: [{ at: at(41), copy: 'a2', text: 'Payment REFUSED' }, { at: at(42), copy: null, text: 'other' }, { at: at(43), copy: null, text: 'payment done' }] });
  await page.locator('#app-log-found', { hasText: '2 of 43' }).waitFor();
  assert.deepEqual(await texts(page), ['Payment REFUSED', 'payment done']);
  await page.fill('#app-log-filter', 'nowhere');
  await page.locator('#app-log-empty', { hasText: 'No line has this text' }).waitFor();
  await page.fill('#app-log-filter', 'a2 pay');
  assert.deepEqual(await texts(page), ['Payment REFUSED'], 'the copy is part of the line');
  await page.fill('#app-log-filter', '');
  assert.equal((await texts(page)).length, 43);
});

test('what an app writes is text, and a value that is hidden later leaves the page', async (t) => {
  const evil = '<img src=x onerror="window.owned=1"><script>window.owned=1</script>';
  const page = await open(t, { wrote: { message: evil, lines: [{ at: at(1), copy: null, text: evil }, { at: at(2), copy: null, text: 'token new-value' }] } });
  await last(page, 'token new-value');
  assert.deepEqual([await page.locator('#view img, #view script').count(), await page.evaluate(() => window.owned)], [0, undefined]);
  assert.equal((await texts(page))[0], evil);
  page.engine({ lines: [{ at: at(1), copy: null, text: evil }, { at: at(2), copy: null, text: 'token ***' }] });
  await last(page, 'token ***');
  assert.equal((await texts(page)).length, 2);
  assert.doesNotMatch(await page.innerText('#view'), /new-value/);
});

test('the lines that could not be read are not passed over in silence', async (t) => {
  const page = await open(t, { wrote: { lines: lines(0, 50) } });
  await last(page, 'line 49');
  page.engine({ cut: true, lines: lines(300, 350) });
  await last(page, 'line 349');
  assert.match((await texts(page))[50], /Some lines are missing here/);
  page.engine({ cut: true, lines: lines(301, 351) });
  await last(page, 'line 350');
  assert.equal((await texts(page)).filter((x) => x.startsWith('Some lines')).length, 1);
});

test('a log that the server dropped for another one is asked for again at once', async (t) => {
  const page = await open(t, { wrote: { lines: lines(0, 3) } });
  await last(page, 'line 2');
  page.engine({ until: 0 });
  await page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/api/requests'), { timeout: 8000 });
  assert.equal((await texts(page)).length, 3, 'what was read stays on the page');
  page.engine({ until: 0, version: 0 });
  page.asked.length = 0;
  await page.waitForTimeout(3000);
  assert.equal(page.asked.filter((x) => x === 'POST requests').length, 0, 'once');
});

test('nothing is asked for a page that nobody looks at', async (t) => {
  const page = await open(t, { wrote: { lines: lines(0, 3) } });
  await last(page, 'line 2');
  await page.evaluate(() => Object.defineProperty(document, 'hidden', { get: () => window.away ?? true, configurable: true }));
  await page.waitForTimeout(2500); // what was already on its way
  page.asked.length = 0;
  await page.waitForTimeout(3500);
  assert.deepEqual(page.asked, []);
  page.engine({ lines: lines(0, 5) });
  await page.evaluate(() => ((window.away = false), document.dispatchEvent(new Event('visibilitychange'))));
  await last(page, 'line 4');
});

test('each state of the app has its sentence, and a preview has its own log', async (t) => {
  const page = await open(t, { wrote: { status: 'absent' } });
  await says(page, 'no container on the server');
  for (const [wrote, said] of [
    [{ status: 'stopped' }, 'The app is stopped.'], [{ status: 'restarting', lines: lines(0, 2) }, 'Its last lines often say why'], [{ status: 'unknown', message: 'docker failed: no answer' }, 'docker failed: no answer'],
    [{ copies: [{ name: 'a1', status: 'running' }, { name: 'a2', status: 'restarting' }], lines: lines(0, 3, { copy: 'a1' }) }, 'a1 runs, a2 stops and starts again'],
  ]) {
    page.engine(wrote);
    await says(page, said);
  }
  page.engine({ lines: [{ at: at(1), copy: null, text: 'from the preview' }] }, 'garden-shop__pr-61');
  await page.click('[data-picker=app] .combo-button');
  await page.click('.combo-option:has-text("pr-61")');
  await last(page, 'from the preview');
  assert.deepEqual(await texts(page), ['from the preview']);
  assert.match(page.url(), /\/runtime\/30d\/pr-61$/);
  assert.deepEqual(page.requests().map((r) => r.preview).sort(), ['pr-61', null].sort());
  await page.goto(`${page.base}${PAGE}/pr-7`);
  await page.locator('#view', { hasText: 'This preview is gone' }).waitFor();
  await page.goto(`${page.base}#@sandbox/runtime/30d`);
  await says(page, 'Asking the server');
  assert.deepEqual(page.problems, []);
});

test('logging out: the lines and the filter are gone, on the page and in its memory', async (t) => {
  const page = await open(t, { wrote: { lines: lines(0, 3) } });
  await last(page, 'line 2');
  await page.fill('#app-log-filter', 'sam@example.com');
  await page.evaluate(() => (window.before = true));
  await page.click('#logout');
  await page.locator('#login').waitFor();
  assert.equal(await page.evaluate(() => window.before), undefined, 'the page has started again');
  await page.fill('[name=password]', 'demo');
  await page.click('#login button[type=submit]');
  await last(page, 'line 2');
  assert.equal(await page.inputValue('#app-log-filter'), '');
  assert.deepEqual(page.problems, []);
});

test('a server that does not allow it: no section, and its address opens another page', async (t) => {
  const page = await open(t, { change: (state) => (state.requests.allowed = ['redeploy']), wrote: { lines: lines(0, 3) } });
  await page.locator('#sections a[aria-current=page]', { hasText: 'Overview' }).waitFor();
  assert.equal(await page.locator('#sections a', { hasText: 'Runtime logs' }).count(), 0);
  assert.deepEqual([page.requests(), page.asked.filter((x) => /app-log$|POST/.test(x))], [[], []]);
});

test('on a phone, a long line stays in the page', async (t) => {
  const page = await open(t, { width: 390, wrote: { lines: [{ at: at(1), copy: null, text: 'x'.repeat(2000) }, ...lines(2, 60)] } });
  await last(page, 'line 59');
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth) <= 0);
  assert.equal((await box(page)).end, true);
});
