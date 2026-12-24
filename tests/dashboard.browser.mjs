// The dashboard in a real browser, on the demo data: npm run test:browser (needs Playwright; PLAYWRIGHT=/path/to/playwright/index.mjs).
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';

const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright');
const SHOP = 'a1b2c3d4e5f6', RECIPES = 'c1b2c3d4e5f6';
const SECTIONS = ['overview', 'deployments', 'logs', 'runtime', 'analytics', 'reading', 'speed', 'variables', 'server', 'settings'];
let dir, app, base, browser;

before(async () => {
  dir = mkdtempSync(join(tmpdir(), 'ghza-dashboard-'));
  execFileSync(process.execPath, [new URL('../scripts/demo.mjs', import.meta.url).pathname, join(dir, 'demo.db'), join(dir, 'deploys'), join(dir, 'requests')]);
  app = createApp({ customizeFile: '', database: join(dir, 'demo.db'), deploysDir: join(dir, 'deploys'), requestsDir: join(dir, 'requests'), password: 'demo', secret: 'secret' });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${app.server.address().port}/`;
  browser = await chromium.launch();
});
after(async () => {
  await browser?.close();
  app?.server.closeAllConnections();
  app?.server.close();
  rmSync(dir, { recursive: true });
});

/** A page, logged in unless asked otherwise. Everything the browser complains about is in page.problems. */
async function open(t, { hash = '', width = 1280, login = true } = {}) {
  const ctx = await browser.newContext({ viewport: { width, height: 844 } });
  t.after(() => ctx.close());
  if (login) await ctx.request.post(`${base}api/login`, { data: { password: 'demo' } });
  const page = await ctx.newPage();
  page.setDefaultTimeout(5000);
  page.problems = [];
  page.on('pageerror', (e) => page.problems.push(String(e)));
  page.on('console', (m) => m.type() === 'error' && page.problems.push(m.text()));
  await page.goto(base + hash);
  return page;
}
const hash = (page) => page.evaluate(() => location.hash);
const title = (page, text) => page.locator('.top h1', { hasText: text }).waitFor();
const shown = (page) => page.locator('#view .slot > *, #view form').first().waitFor();

test('the login screen: GitHub first, the password behind it, and what went wrong', async (t) => {
  const start = async (options) => {
    const { server } = createApp({ customizeFile: '', database: ':memory:', secret: 'secret', github: { clientId: 'cid', clientSecret: 'cs', users: 'octocat' }, ...options });
    await new Promise((r) => server.listen(0, '127.0.0.1', r));
    t.after(() => (server.closeAllConnections(), server.close()));
    return `http://127.0.0.1:${server.address().port}/`;
  };
  const [both, githubOnly] = await Promise.all([start({ password: 'demo' }), start({ password: '' })]);
  const page = await open(t, { login: false });
  await page.goto(githubOnly);
  const button = page.locator('a[href="/api/login/github"]');
  await button.waitFor();
  assert.equal(await page.locator('[name=password]').count(), 0);

  await page.goto(`${both}?login=refused`);
  await page.locator('#err', { hasText: 'no access' }).waitFor();
  assert.equal(await page.evaluate(() => location.search), '', 'a reload does not say it again');
  assert.equal(await page.locator('[name=password]').isVisible(), false);
  await page.click('summary');
  await page.fill('[name=password]', 'demo');
  await page.click('button[type=submit]');
  await title(page, 'Projects');
  await page.click('#logout');
  await button.waitFor(); // the same choices after logging out

  // The button leaves for GitHub. The test stops there: it needs no network.
  let leaves = '';
  await page.route('**/api/login/github', async (r) => {
    leaves = (await r.fetch({ maxRedirects: 0 })).headers().location;
    await r.fulfill({ contentType: 'text/html', body: '<p id="gone">GitHub</p>' });
  });
  await button.click();
  await page.locator('#gone').waitFor();
  assert.match(leaves, /^https:\/\/github\.com\/login\/oauth\/authorize\?client_id=cid&/);
  assert.deepEqual(page.problems, []);
});

test('login, the list of projects, a project, and back', async (t) => {
  const page = await open(t, { login: false });
  await page.fill('[name=password]', 'wrong');
  await page.click('button[type=submit]');
  await page.locator('#err:not(:empty)').waitFor();
  page.problems = []; // the browser logs the refused login
  await page.fill('[name=password]', 'demo');
  await page.click('button[type=submit]');
  await title(page, 'Projects');
  assert.equal(await page.locator('.project').count(), 6);
  assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'dark');

  // The whole card opens the project, not only its name.
  await page.locator('.project', { hasText: 'Demo garden shop' }).click({ position: { x: 200, y: 200 } });
  await title(page, 'Overview');
  assert.equal(await hash(page), `#${SHOP}/overview/30d`);
  await page.click('.side a:has-text("Analytics")');
  await title(page, 'Analytics');
  await page.reload();
  await title(page, 'Analytics');
  await page.goBack();
  await title(page, 'Overview');
  await page.click('.side-back');
  await title(page, 'Projects');
  assert.deepEqual(page.problems, []);
});

for (const width of [1280, 390]) {
  test(`every page at ${width} px: no error, no missing word, nothing wider than the screen`, async (t) => {
    const page = await open(t, { width });
    await title(page, 'Projects');
    for (const view of ['', 'server', 'login', 'new', 'import', 'import/example/Landing_Page', '@api', '@sandbox', 'c1b2c3d4e5f6', 'b1b2c3d4e5f6', ...SECTIONS.map((s) => `${SHOP}/${s}/30d`), `${SHOP}/analytics/today`, `${SHOP}/analytics/all`]) {
      await page.goto(`${base}#${view}`);
      await shown(page);
      const found = await page.evaluate(() => ({ text: document.body.innerText, over: document.documentElement.scrollWidth - innerWidth }));
      assert.doesNotMatch(found.text, /undefined|NaN|\[object|\bnull\b/, view);
      assert.ok(found.over <= 0, `${view}: ${found.over} px too wide`);
    }
    assert.deepEqual(page.problems, []);
  });
}

test('the sections of the sidebar are the ones of the project', async (t) => {
  const page = await open(t, { hash: `#${SHOP}` });
  await title(page, 'Overview');
  const KNOWN = ['Overview', 'Deployments', 'Build logs', 'Runtime logs', 'Analytics', 'Reading', 'Speed', 'Environment variables', 'Server usage', 'Settings'];
  const names = async () => (await page.locator('#sections a').allInnerTexts()).filter((name) => KNOWN.includes(name)); // one you add is not in KNOWN
  assert.deepEqual(await names(), KNOWN);
  await page.goto(`${base}#@sandbox`);
  await page.locator('.combo-value', { hasText: 'sandbox' }).waitFor();
  assert.deepEqual(await names(), ['Overview', 'Deployments', 'Runtime logs', 'Server usage']);
});

test('analytics: figure of the chart, unfinished day, campaigns, whole list, period', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/analytics/7d` });
  await page.locator('.figures .line.dashed').waitFor();
  const line = () => page.locator('.figures .line').first().getAttribute('d');
  const visitors = await line();
  await page.click('.figures [role=tab]:has-text("Bounce rate")');
  assert.notEqual(await line(), visitors);
  assert.match(await page.locator('.figures .chart text').allTextContents().then((x) => x.join(' ')), /100%/);
  await page.keyboard.press('ArrowLeft');
  assert.equal(await page.locator('[data-figures] [aria-selected=true]').getAttribute('data-tab'), 'avgDuration', 'the arrows move between figures');
  await page.locator('[data-chart=traffic]').hover();
  assert.match(await page.locator('[data-chart=traffic] .tip').textContent(), /Visitors: [\d,]+.*Bounce rate: \d+%/);

  await page.click('text=Campaigns');
  await page.locator('.ranked', { hasText: 'spring-letter' }).waitFor();
  await page.locator('[data-ranking=pages] [data-all]').click();
  await page.locator('dialog .ranked li').first().waitFor();
  assert.ok(await page.locator('dialog .ranked li').count() > 7);
  await page.locator('dialog [data-find]').fill('/workshop');
  assert.equal(await page.locator('dialog .ranked li:not(.hidden)').count(), 1);
  await page.locator('dialog [data-find]').fill(''); // in a search field with text, Escape empties it first
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });

  await page.click('.period .combo-button');
  await page.click('.combo-option:has-text("90 days")');
  await page.waitForFunction((h) => location.hash === h, `#${SHOP}/analytics/90d`);
  assert.deepEqual(page.problems, []);
});

test('a version opens its own build log', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/deployments/30d` });
  await page.locator('tr', { hasText: 'New cart (#57)' }).locator('td').nth(3).click();
  await title(page, 'Build logs');
  await page.locator('#log .log', { hasText: 'New cart (#57)' }).waitFor();
  assert.match(await hash(page), /\/logs\/30d\/\d{8}T\d{6}$/);
  await page.click('[data-picker=release] .combo-button');
  await page.fill('.combo-search input', 'three parts');
  await page.keyboard.press('Enter');
  await page.locator('#log .bad', { hasText: 'Failed to compile' }).waitFor();
});

for (const width of [1280, 390]) {
  test(`previews at ${width} px: how to open one, why one failed, and their versions among the others`, async (t) => {
    const page = await open(t, { hash: `#${SHOP}/deployments/30d`, width });
    const card = page.locator('[data-block=deploy-previews]'), one = (name) => card.locator(`[data-preview="${name}"]`);
    await one('pr-61').waitFor();
    assert.deepEqual(await card.locator('h3').allInnerTexts(), ['dev', 'pr-61', 'pr-60']);
    assert.deepEqual(await Promise.all(['dev', 'pr-61', 'pr-60'].map((name) => one(name).locator('.preview-name .tag').allInnerTexts())), [['online', 'building'], ['online'], ['failed']]);
    const link = one('pr-61').getByRole('link', { name: 'Open pr-61' });
    assert.deepEqual([await link.getAttribute('href'), await link.getAttribute('rel')], ['https://pr-61-garden-shop.example.com', 'noopener']);
    assert.equal(await one('pr-60').getByRole('link', { name: 'Open pr-60' }).count(), 0, 'nothing answers there yet');
    assert.match(await one('pr-60').innerText(), /The last build failed\.\s+5ac4e19: SMTP_URL is not set\./);
    assert.match(await card.innerText(), /These variables have no value in previews:\s+SMTP_URL\s+STRIPE_WEBHOOK_SECRET/);
    assert.equal(await card.locator('.copy code').innerText(), 'sudo sites previews garden-shop password');

    // In the table: found, filtered, and only production is live.
    const rows = page.locator('#versions tbody tr');
    assert.equal(await rows.locator('.tag', { hasText: /^live$/ }).count(), 1);
    await page.fill('#find-version', 'one-click');
    assert.deepEqual(await rows.locator('td.title > div:first-child').allInnerTexts(), ['Order again in one click', 'Order again, first try']);
    assert.match(await rows.first().innerText(), /Preview\s*online/);
    assert.equal(await rows.locator('[data-rollback]').count(), 0);
    await page.fill('#find-version', '');
    await page.click('[data-picker=versions-environment] .combo-button');
    await page.click('.combo-option:has-text("Preview")');
    await page.waitForFunction(() => [...document.querySelectorAll('#versions td.environment')].every((td) => td.innerText.startsWith('Preview')));
    assert.equal(await page.locator('#versions .tag', { hasText: /^live$/ }).count(), 0);

    // The log of a preview: the same page, at its own address.
    await one('pr-60').locator('a:has-text("Open the log")').click();
    await page.locator('#log .bad', { hasText: 'SMTP_URL is not set' }).waitFor();
    assert.match(await hash(page), /\/logs\/30d\/pr-60~\d{8}T\d{6}$/);
    await page.reload();
    await page.locator('#log .bad', { hasText: 'SMTP_URL is not set' }).waitFor();
    assert.match(await page.locator('[data-block=deploy-log] header').innerText(), /Preview pr-60/);
    await page.click('[data-picker=release] .combo-button');
    await page.fill('.combo-search input', 'pr-61');
    await page.keyboard.press('Enter');
    await page.locator('#view .note.green', { hasText: 'The preview shows this version.' }).waitFor();
    await page.locator('#log .log', { hasText: 'HEAD is now at Order again in one click' }).waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth) <= 0);
    if (width > 1000) await page.click('#sections a:has-text("Build logs")');
    else await page.evaluate((to) => (location.hash = to), `#${SHOP}/logs/30d`);
    await page.locator('#log .bad', { hasText: 'Failed to compile' }).waitFor(); // the last one of production

    await page.goto(`${base}#${SHOP}/overview`);
    await page.locator('[data-block=deploy-previews-short] [data-preview=dev]').waitFor();
    assert.deepEqual(page.problems, []);
  });
}

test('the same version in production and in a preview: each opens its own log', async (t) => {
  const page = await open(t);
  await title(page, 'Projects');
  const d = await (await page.context().request.get(`${base}api/sites/${SHOP}/deploys`)).json();
  const { id } = d.project.releases[0];
  Object.assign(d.project.previews.list[1].releases[0], { id }), (d.project.previews.list[1].current = id);
  const asked = [];
  await page.route('**/deploys', (route) => route.fulfill({ json: d }));
  await page.route('**/log*', (route) => (asked.push(new URL(route.request().url()).search), route.fulfill({ contentType: 'text/plain', headers: { etag: '"same"' }, body: route.request().url().includes('preview=') ? 'of the preview' : 'of production' })));
  await page.goto(`${base}#${SHOP}/logs/30d/${id}`);
  await page.locator('#log .log', { hasText: 'of production' }).waitFor();
  await page.goto(`${base}#${SHOP}/logs/30d/pr-61~${id}`);
  await page.locator('#log .log', { hasText: 'of the preview' }).waitFor();
  await page.goBack();
  await page.locator('#log .log', { hasText: 'of production' }).waitFor();
  assert.deepEqual(asked, ['', '?preview=pr-61', '']);
  assert.deepEqual(page.problems, []);
});

test('find a section or a project, and switch project', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/speed/30d` });
  await title(page, 'Speed');
  await page.keyboard.press('f');
  await page.keyboard.type('recipes');
  await page.keyboard.press('Enter');
  await page.locator('.combo-value', { hasText: 'Demo recipes' }).waitFor();
  await page.click('[data-picker=project] .combo-button');
  await page.click('.combo-option:has-text("api")');
  await page.locator('.combo-value', { hasText: 'api' }).waitFor();
  assert.match(await hash(page), /^#@api\//);
});

test('what is typed while the page loads is kept', async (t) => {
  const page = await open(t);
  await title(page, 'Projects');
  let release;
  await page.route('**/overview?*', async (route) => (await new Promise((r) => (release = r)), route.continue()));
  await page.goto(`${base}#${SHOP}/analytics/30d`);
  await page.fill('#side-find', 'spe');
  release();
  await page.locator('.figures').waitFor();
  assert.equal(await page.inputValue('#side-find'), 'spe');
  assert.deepEqual(await page.locator('#sections a').allInnerTexts(), ['Speed']);
});

test('on a phone the sidebar is a menu', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/overview/30d`, width: 390 });
  await title(page, 'Overview');
  const side = page.locator('.side');
  assert.equal(await side.isVisible(), false);
  await page.click('#menu-open');
  assert.equal(await side.isVisible(), true);
  await page.keyboard.press('Escape');
  assert.equal(await side.isVisible(), false);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'menu-open', 'the focus is back on the button');
  await page.click('#menu-open');
  await page.click('.side a:has-text("Speed")');
  await title(page, 'Speed');
  assert.equal(await side.isVisible(), false);
  await page.click('#menu-open');
  await page.click('.side [aria-current=page]');
  assert.equal(await side.isVisible(), false, 'the open section closes the menu too');
});

test('light or dark is remembered', async (t) => {
  const page = await open(t);
  await page.click('#theme');
  await page.reload();
  await title(page, 'Projects');
  assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'light');
});

test('measure a project of the server: its domain is filled in, and the script has the address of this dashboard', async (t) => {
  const page = await open(t, { hash: '#@docs' });
  await page.click('main a:has-text("Measure a site")');
  assert.equal(await page.inputValue('[name=domain]'), 'docs.example.com');
  await page.click('button[type=submit]');
  await title(page, 'Settings');
  assert.match(await page.locator('pre.code').first().innerText(), new RegExp(`src="${base}t.js"`));
  await page.locator('#sections a', { hasText: 'Deployments' }).waitFor();
  assert.deepEqual(page.problems, []);
});

test('each page asks once for what it shows', async (t) => {
  const page = await open(t, { login: false });
  const asked = [];
  page.on('request', (r) => r.url().includes('/api/') && !r.url().includes('/api/icons/') && asked.push(r.url().replace(base, '/').replace(/period=\w+/, 'period')));
  const during = async (go) => (asked.splice(0), await go(), await page.waitForLoadState('networkidle'), [...asked].sort());
  await page.fill('[name=password]', 'demo');
  assert.deepEqual(await during(async () => (await page.click('button[type=submit]'), await title(page, 'Projects'))), ['/api/login', '/api/me', '/api/projects', '/api/sites']);
  const report = `/api/sites/${SHOP}/overview?period&pages=200`;
  assert.deepEqual(await during(async () => (await page.goto(`${base}#${SHOP}/reading/30d`), await page.locator('[data-block=pages] tbody tr, [data-block=all-pages] tbody tr').first().waitFor())), [report]);
  assert.deepEqual(await during(async () => (await page.click('#sections a:has-text("Analytics")'), await page.locator('.figures').waitFor())), [report], 'the server has already computed that one');
  assert.deepEqual(page.problems, []);
});

test('while a version is built, only the deployment is asked again', async (t) => {
  const page = await open(t);
  await title(page, 'Projects');
  const now = await (await page.context().request.get(`${base}api/sites/${SHOP}/deploys`)).json();
  now.project.building = { since: Date.now(), commit: 'abcdef1', title: 'A change', pr: 1 };
  let deploys = 0, week = 0;
  await page.route('**/deploys', (route) => (deploys++, route.fulfill({ json: now })));
  await page.route('**/overview?*', (route) => (week++, route.continue()));
  await page.goto(`${base}#${SHOP}/overview`);
  await page.locator('.deploy-building').waitFor();
  const figures = await page.locator('#view').innerText();
  for (let i = 0; i < 150 && deploys < 3; i++) await page.waitForTimeout(100); // twice more: this computer may be busy
  assert.deepEqual([deploys, week], [3, 1]);
  assert.equal((await page.locator('#view').innerText()).split('\n').length, figures.split('\n').length, 'the figures of the week are still there');
});

test('logging out: a server that does not answer is said, and nothing of the last session stays', async (t) => {
  const page = await open(t);
  await title(page, 'Projects');
  await page.route('**/api/logout', (route) => route.abort());
  await page.click('#logout');
  await page.locator('#logout-problem', { hasText: 'still logged in' }).waitFor();
  assert.equal(await page.locator('.top h1').innerText(), 'Projects');
  const [cookie] = await page.context().cookies();
  await page.unroute('**/api/logout');
  await page.click('#logout');
  await page.locator('#login').waitFor();
  assert.equal(await page.locator('.side').count(), 0);
  const copy = await fetch(`${base}api/sites`, { headers: { cookie: `${cookie.name}=${cookie.value}` } });
  assert.equal(copy.status, 401, 'a copy of the cookie');

  // Logging out while a page is still loading: its answer does not come back on the login page.
  const busy = await open(t);
  await title(busy, 'Projects');
  let release;
  await busy.route('**/overview?*', async (route) => (await new Promise((r) => (release = r)), route.fulfill({ json: {} }).catch(() => {})));
  await busy.goto(`${base}#${SHOP}/analytics/30d`);
  await busy.click('#logout');
  await busy.locator('#login').waitFor();
  release();
  await busy.waitForTimeout(150);
  assert.equal(await busy.locator('#login').count(), 1);
  assert.deepEqual(busy.problems, []);
});

test('keeping visits for less time asks first, and what was not counted is said', async (t) => {
  const page = await open(t);
  const asked = [];
  let answer = 'dismiss';
  page.on('dialog', (d) => (asked.push(d.message()), d[answer]()));
  const kept = () => app.db.get('SELECT keep_days FROM sites WHERE id = ?', RECIPES).keep_days;
  const choose = async (label) => {
    await page.click('[data-picker=site-keep] .combo-button');
    await page.getByRole('option', { name: label, exact: true }).click();
    await page.click('#siteform button[type=submit]');
  };
  assert.equal(await fetch(`${base}e`, { method: 'POST', headers: { 'user-agent': 'Googlebot/2.1' }, body: JSON.stringify({ s: RECIPES, u: 'https://recipes.example.com/', k: 'view' }) }).then((r) => r.status), 204);
  await page.goto(`${base}#${RECIPES}/settings`);
  assert.match(await page.locator('[data-block=left-out] tbody').innerText(), /Known robots\s+1/);
  await choose('13 months');
  assert.match(asked[0], /13 months.*for good/);
  assert.equal(kept(), 0, 'refused: nothing changes');
  answer = 'accept';
  await page.click('#siteform button[type=submit]');
  await page.locator('#saved', { hasText: 'Saved' }).waitFor();
  assert.equal(kept(), 395);
  await choose('For ever');
  await page.locator('#saved', { hasText: 'Saved' }).waitFor();
  await page.waitForFunction(() => document.querySelector('#siteform [name=keepDays]').value === '0');
  assert.equal(asked.length, 2, 'keeping longer erases nothing: no question');
  assert.equal(kept(), 0);
  assert.deepEqual(page.problems, []);
});

test('a session ended elsewhere leaves nothing on the screen: not the list that was open, nor what was read', async (t) => {
  const page = await open(t, { hash: `#${SHOP}/analytics/30d` });
  await page.locator('[data-ranking=pages] [data-all]').click();
  await page.locator('dialog .ranked li').first().waitFor();
  const read = '/journal/sowing-dates';
  assert.ok((await page.content()).includes(read));
  const [cookie] = await page.context().cookies();
  await fetch(`${base}api/logout`, { method: 'POST', headers: { cookie: `${cookie.name}=${cookie.value}` } });
  // What the page does by itself once a minute.
  const kit = await page.evaluateHandle(() => import(document.querySelector('script[src$="/ui/app.js"]').src.replace('app.js', 'kit.js')));
  await kit.evaluate((k) => k.api('/api/projects').catch(() => {}));
  await page.locator('#login').waitFor();
  await page.locator('dialog').waitFor({ state: 'detached' });
  assert.ok(!(await page.content()).includes(read));
  assert.ok(!(await kit.evaluate((k) => JSON.stringify(k.state))).includes(read), 'nor in what the page remembers');
});

test('logging out everywhere closes the other browser too', async (t) => {
  const [here, there] = [await open(t), await open(t)];
  here.on('dialog', (d) => d.accept());
  await here.goto(`${base}#${SHOP}/settings`);
  await here.click('#everywhere');
  await here.locator('#login').waitFor();
  await there.goto(`${base}#${SHOP}/speed/7d`);
  await there.locator('#login').waitFor();
  assert.deepEqual(here.problems, []);
});
