// What a person asks of the server from the dashboard, in a real browser: a new project from a repo, redeploy, roll back, and
// the log of a build that goes on. The fake engine of `npm run demo` answers. Needs Playwright, like dashboard.browser.mjs.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, mkdtempSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { demoEngine } from '../scripts/demo-engine.mjs';

const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright');
const SHOP = 'a1b2c3d4e5f6';
let browser, demo;

before(async () => {
  demo = mkdtempSync(join(tmpdir(), 'ghza-asks-'));
  execFileSync(process.execPath, [new URL('../scripts/demo.mjs', import.meta.url).pathname, ...['demo.db', 'deploys', 'requests'].map((x) => join(demo, x))]);
  browser = await chromium.launch();
});
after(async () => {
  await browser?.close();
  rmSync(demo, { recursive: true });
});

/** A dashboard of its own for each test, with an engine that answers fast, or none (`engine: false`). `on: false`: no REQUESTS_DIR. */
async function open(t, { hash = '', width = 1280, engine = true, on = true, pace = 60, startsAfter = 5000 } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-asks-')), [database, deploysDir, requestsDir] = ['demo.db', 'deploys', 'requests'].map((x) => join(dir, x));
  cpSync(demo, dir, { recursive: true }); // the demo data takes seconds to make: once is enough
  const app = createApp({ customizeFile: '', database, deploysDir, requestsDir: on ? requestsDir : null, password: 'demo', secret: 'secret' });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  const stop = engine ? demoEngine(deploysDir, requestsDir, { pace, startsAfter }) : () => {};
  const base = `http://127.0.0.1:${app.server.address().port}/`;
  const ctx = await browser.newContext({ viewport: { width, height: 844 }, permissions: ['clipboard-read', 'clipboard-write'] });
  t.after(async () => {
    stop();
    await ctx.close();
    app.server.closeAllConnections();
    app.server.close();
    rmSync(dir, { recursive: true });
  });
  await ctx.request.post(`${base}api/login`, { data: { password: 'demo' } });
  const page = await ctx.newPage();
  page.setDefaultTimeout(20_000);
  page.problems = [];
  page.asked = [];
  page.on('pageerror', (e) => page.problems.push(String(e)));
  page.on('request', (r) => page.asked.push(`${r.method()} ${new URL(r.url()).pathname}`));
  page.waiting = () => readdirSync(requestsDir).filter((f) => f.endsWith('.json')).length;
  await page.goto(base + hash);
  return page;
}
const focused = (page) => page.evaluate(() => document.activeElement.id || document.activeElement.name || document.activeElement.textContent);
const tooWide = (page) => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
const row = (page, text) => page.locator('#view tr', { hasText: text });

for (const width of [1280, 390]) {
  test(`a new project at ${width} px: from the first page to the first version online`, async (t) => {
    const page = await open(t, { width });
    if (width < 1000) await page.click('main a[href="#import"]');
    else { // the other way in, from the list of projects
      await page.locator('main a[href="#import"]').waitFor();
      await page.click('[data-picker=project] .combo-button');
      await page.click('.combo-action[data-value=import]');
    }
    await page.fill('#find-repo', 'no such repo');
    await page.locator('#no-repo').waitFor();
    await page.fill('#find-repo', 'NEWSL');
    assert.equal(await page.locator('[data-repo]:visible').count(), 1);
    await page.press('#find-repo', 'Enter');
    await page.locator('#import').waitFor();
    assert.deepEqual([await page.inputValue('[name=project]'), await page.inputValue('[name=branch]')], ['newsletter', 'master']);
    assert.equal(await tooWide(page), 0);

    await page.click('#import [type=submit]');
    await page.locator('#problem-domain', { hasText: 'Write a domain' }).waitFor();
    assert.equal(await focused(page), 'import-domain');
    assert.equal(page.waiting(), 0, 'nothing was asked');

    // The engine refuses, and what was typed is still there.
    await page.fill('[name=domain]', 'taken.example.com');
    await page.press('[name=domain]', 'Enter');
    await page.locator('#view .note', { hasText: 'already used by another site' }).waitFor();
    await page.click('#view a.primary');
    assert.equal(await page.inputValue('[name=domain]'), 'taken.example.com');
    await page.fill('[name=domain]', 'www.news.example.com');
    await page.fill('.chips input', 'news.example.com'); // not confirmed with Enter
    await page.click('#import [type=submit]');

    await page.locator('.steps').waitFor();
    assert.deepEqual(await page.locator('.copy code').allTextContents(), ['www.news.example.com', 'news.example.com', 'sudo sites env newsletter edit', 'sudo sites start newsletter']);
    assert.equal(await tooWide(page), 0);
    await page.locator('[data-copy]').last().click();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'sudo sites start newsletter');

    if (width < 1000) return assert.deepEqual(page.problems, []); // the rest is the same on a phone
    await page.locator('#view h2', { hasText: 'newsletter is online' }).waitFor();
    await page.click('#view a[href="#@newsletter"]');
    await page.locator('#view', { hasText: 'First version' }).waitFor();
    assert.deepEqual(page.problems, []);
  });
}

/** Is the box of the log still the same one when its next line comes? Looked at in the page, at that very moment: on a busy computer the build can end before the next question. */
const growsInPlace = (page) => page.evaluate(() => new Promise((done) => {
  const box = document.querySelector('#log'), lines = () => document.querySelector('#log .log')?.children.length ?? 0, first = lines();
  new MutationObserver(() => lines() > first && done(document.querySelector('#log') === box)).observe(document.body, { childList: true, subtree: true });
}));

test('redeploy: a question first, then the log grows and says why it failed', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/deployments/30d`, pace: 400 });
  page.on('dialog', () => page.problems.push('a dialog of the browser'));
  await page.click('#redeploy');
  await page.locator('dialog', { hasText: 'Visitors keep the version that is live' }).waitFor();
  await page.click('[data-no]');
  await page.locator('dialog').waitFor({ state: 'detached' });
  assert.ok(!page.asked.includes('POST /api/requests'), 'cancelled');

  await page.click('#redeploy');
  await page.click('[data-yes]');
  await page.click('[data-block=deploy-building] a:has-text("Follow the log")'); // a preview is being built too
  await page.locator('#log .log').waitFor();
  assert.equal(await growsInPlace(page), true, 'the box was not drawn again');

  await page.locator('#view .note.red', { hasText: "Property 'installments' does not exist" }).waitFor();
  assert.match(await page.locator('#say').textContent(), /^Failed after/);
  assert.ok(await page.locator('#log .bad').first().isVisible());
  assert.deepEqual(page.problems, []);
});

test('the build of a preview: its log grows, then the preview shows the new version, and production does not move', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/deployments/30d`, pace: 60 });
  const dev = page.locator('[data-preview=dev]');
  await dev.locator('text=Building a new version').waitFor();
  await dev.locator('a:has-text("Follow the log")').click();
  await page.locator('#log .log', { hasText: 'git checkout dev' }).waitFor();
  assert.match(await page.evaluate(() => location.hash), /\/logs\/30d\/dev~\d{8}T\d{6}$/);
  assert.equal(await growsInPlace(page), true, 'the box was not drawn again');

  await page.locator('#view .note.green', { hasText: 'The preview shows this version.' }).waitFor();
  assert.match(await page.locator('#say').textContent(), /^Ready in .*The preview shows this version\./);
  assert.ok(page.asked.every((x) => !x.startsWith('POST')), 'nothing was asked of the server');
  await page.click('#sections a:has-text("Deployments")');
  await dev.locator('text=Winter opening hours').waitFor();
  assert.equal(await dev.locator('.deploy-building').count(), 0);
  assert.match(await row(page, 'Winter opening hours').innerText(), /Preview\s+online/);
  assert.match(await row(page, 'Lighter photos').first().innerText(), /Production\s+live/);
  assert.deepEqual(page.problems, []);
});

test('a preview that leaves while its log is open: the page says so, and does not show another log', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/deployments/30d`, engine: false });
  let left = false;
  await page.route(/\/deploys$/, async (route) => {
    const d = await (await route.fetch()).json();
    if (left) d.project.previews.list.shift();
    await route.fulfill({ json: d });
  });
  await page.click('[data-preview=dev] a:has-text("Follow the log")');
  await page.locator('#log .log', { hasText: 'git checkout dev' }).waitFor();
  left = true;
  await page.locator('#view', { hasText: 'This preview is gone' }).waitFor();
  assert.equal(await page.locator('#log').count(), 0);
  assert.deepEqual(page.problems, []);
});

test('roll back with the keyboard: Escape changes nothing, then the older version is live', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/deployments/30d` });
  const button = row(page, 'New cart').locator('[data-rollback]');
  await button.focus();
  await page.keyboard.press('Enter');
  await page.locator('dialog', { hasText: 'New cart (#57)' }).waitFor();
  assert.equal(await focused(page), 'Cancel', 'the safe answer first');
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  assert.match(await focused(page), /^back-/);
  assert.match(await page.evaluate(() => location.hash), /\/deployments\//, 'the row did not open');

  await page.keyboard.press('Enter');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await page.locator('#request .green', { hasText: 'Rolled back.' }).waitFor();
  await row(page, 'New cart').first().locator('.tag', { hasText: 'live' }).waitFor();
  assert.equal(await row(page, 'New cart').locator('[data-rollback]').count(), 0);
  assert.deepEqual(page.problems, []);
});

test('without REQUESTS_DIR nothing can be asked: no button, no steps, and the page of a new project says so', async (t) => {
  const page = await open(t, { on: false, engine: false });
  await page.locator('.project').first().waitFor();
  assert.equal(await page.locator('a[href="#import"]').count(), 0);
  await page.click('[data-picker=project] .combo-button');
  await page.locator('.combo-action[data-value=new]').waitFor(); // the list is open
  assert.equal(await page.locator('.combo-action[data-value=import]').count(), 0);
  await page.keyboard.press('Escape');
  for (const [address, text] of [[`${SHOP}/deployments/30d`, 'New cart'], [`${SHOP}/overview/30d`, 'Lighter photos'], ['@sandbox/overview/30d', 'No version is live yet']]) {
    await page.evaluate((to) => (location.hash = to), address);
    await page.locator('#view', { hasText: text }).waitFor();
    assert.equal(await page.locator('[data-redeploy], [data-rollback], .steps').count(), 0, address);
  }
  await page.evaluate(() => (location.hash = 'import'));
  await page.locator('#view', { hasText: 'it is off on this server' }).waitFor();
  assert.deepEqual(page.problems, []);
});

test('no engine to answer: the page says it waits, and asks nothing twice', async (t) => {
  const page = await open(t, { hash: '#@docs/deployments/30d', engine: false });
  await page.click('#redeploy');
  await page.locator('[data-yes]').dblclick();
  await page.locator('#request', { hasText: 'Waiting for the server' }).waitFor();
  assert.equal(await focused(page), 'request');
  assert.ok(await page.locator('#redeploy').isDisabled());
  assert.equal(page.waiting(), 1);

  // Nobody looks at the page: it stops asking. Back on it, it asks at once.
  const look = (hidden) => page.evaluate((h) => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => h });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
  await look(true);
  await page.waitForTimeout(300); // what was already on its way
  page.asked.length = 0;
  await page.waitForTimeout(3500);
  assert.deepEqual(page.asked, []);
  const back = page.waitForRequest(/\/api\/projects\/docs\/deploys$/);
  await look(false);
  await back;
  assert.deepEqual(page.problems, []);
});

test('the dashboard stops answering: what is shown stays, and says so until it is back', async (t) => {
  const page = await open(t, { hash: '#@docs/deployments/30d', engine: false });
  await page.locator('#redeploy').waitFor();
  const again = () => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await page.route('**/api/**', (r) => r.abort());
  await again();
  await page.locator('#offline', { hasText: 'does not answer' }).waitFor();
  await page.click('#redeploy');
  await page.click('[data-yes]');
  await page.locator('dialog .error', { hasText: 'does not answer' }).waitFor();
  await page.click('[data-no]');
  await page.unroute('**/api/**');
  await again();
  await page.waitForFunction(() => !document.querySelector('#offline').textContent);
  assert.deepEqual(page.problems, []);
});
