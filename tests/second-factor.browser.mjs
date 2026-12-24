// The second factor of the password in a real browser: the whole path, and the QR code read back from the picture on screen.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createApp } from '../server.mjs';
import { sessions } from '../lib/auth.mjs';
import { codeAt, fromBase32, secondFactor, stepOf } from '../lib/second-factor.mjs';

const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright');
const SITE = 'aaaaaaaaaaaa';
let browser;
before(async () => (browser = await chromium.launch()));
after(() => browser?.close());

/** A server with one site, and a page on it. */
async function start(t, { width = 1280, sites = true, ...options } = {}) {
  t.mock.method(console, 'warn', () => {});
  const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', github: {}, ...options });
  if (sites) app.db.run("INSERT INTO sites (id, name, domain, created_at) VALUES (?, 'Shop', 'example.com', ?)", SITE, Date.now());
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  t.after(() => (app.server.closeAllConnections(), app.server.close()));
  const base = `http://127.0.0.1:${app.server.address().port}/`;
  const open = async (hash = `${SITE}/settings`) => {
    const ctx = await browser.newContext({ viewport: { width, height: 844 } });
    t.after(() => ctx.close());
    const page = await ctx.newPage();
    page.setDefaultTimeout(5000);
    page.problems = [];
    page.on('pageerror', (e) => page.problems.push(String(e)));
    page.on('console', (m) => m.type() === 'error' && !/status of 40[13]/.test(m.text()) && page.problems.push(m.text())); // the browser logs each refusal
    page.on('request', (r) => !r.url().startsWith(base) && !r.url().startsWith('data:') && page.problems.push(`asked ${r.url()}`));
    await page.goto(`${base}#${hash}`);
    return page;
  };
  return { ...app, base, open };
}
const enter = async (page, given = {}) => {
  await page.fill('[name=password]', 'pw');
  if (given.code) await page.fill('[name=code]', given.code);
  await page.click('#login button[type=submit]');
};
const fits = (page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('dialog')].every((d) => d.scrollWidth <= d.clientWidth));
/** What is in the QR code of the page, read by the browser on a picture of it. Null when this browser has no reader. */
const readBack = async (page) => {
  const picture = (await page.locator('.qr').screenshot()).toString('base64');
  return page.evaluate(async (png) => {
    if (!(await globalThis.BarcodeDetector?.getSupportedFormats())?.includes('qr_code')) return null;
    const image = await createImageBitmap(new Blob([Uint8Array.from(atob(png), (c) => c.charCodeAt(0))], { type: 'image/png' }));
    return (await new BarcodeDetector({ formats: ['qr_code'] }).detect(image)).map((x) => x.rawValue).join('|');
  }, picture);
};

for (const width of [1280, 390]) {
  test(`at ${width} px: turned on, asked at the login, used up, turned off`, async (t) => {
    const s = await start(t, { width });
    const page = await s.open(), early = await s.open(); // `early`: a login page opened before
    assert.equal(await page.locator('[name=code]').isVisible(), false);
    await enter(page);
    const turn = page.locator('#factor-turn');
    await turn.click();
    await page.fill('#factor-password', 'no');
    await page.keyboard.press('Enter');
    await page.locator('dialog .error', { hasText: 'Wrong password' }).waitFor();
    await page.fill('#factor-password', 'pw');
    await page.keyboard.press('Enter');

    await page.locator('.qr').waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), 'factor-code');
    const key = await page.locator('dialog .copy code').textContent();
    assert.match(key, /^[A-Z2-7]{32}$/, 'what is copied has no space');
    const read = await readBack(page);
    if (read === null) t.diagnostic('this browser has no BarcodeDetector: the QR code was not read back');
    else assert.equal(read, `otpauth://totp/GHZ%20Deploy:127.0.0.1?secret=${key}&issuer=GHZ%20Deploy`);
    assert.ok(await fits(page));
    const code = (away) => codeAt(fromBase32(key), stepOf(Date.now()) + away);
    await page.fill('#factor-code', code(9));
    await page.click('[data-yes]');
    await page.locator('dialog .error', { hasText: 'not the right code' }).waitFor();
    await page.fill('#factor-code', code(0));
    await page.click('[data-yes]');

    const list = page.locator('dialog pre.code');
    await list.waitFor();
    const codes = (await list.textContent()).split('\n');
    assert.equal(codes.length, 10);
    assert.ok(await fits(page));
    assert.equal(await page.locator('[data-no]').isVisible(), false);
    await page.keyboard.press('Escape');
    await list.waitFor(); // closed by mistake: they come back
    await page.click('[data-yes]');
    await page.locator('#factor', { hasText: '10 recovery codes left' }).waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), 'factor-turn');
    assert.ok(!(await page.content()).includes(key) && !(await page.content()).includes(codes[0]), 'nothing of it stays in the page');

    // The page that was open before learns that a code is asked now.
    await enter(early);
    await early.locator('#err', { hasText: 'Wrong password or code' }).waitFor();
    assert.equal(await early.evaluate(() => document.activeElement.name), 'code');
    await enter(early, { code: codes[0] });
    await early.locator('#factor', { hasText: '9 recovery codes left' }).waitFor();
assert.doesNotMatch(await early.locator('#factor').innerText(), /wrong code/, 'an empty code is not a guess');

    if (width < 900) await early.click('#menu-open');
    await early.click('#logout');
    await early.locator('[name=code]').waitFor();
    assert.ok(await fits(early));
    await turn.click();
    await page.fill('#factor-password', 'pw');
    await page.fill('#factor-code', codes[1]);
    await page.click('[data-yes]');
    await page.locator('#factor-turn', { hasText: 'Turn on' }).waitFor();
    if (width < 900) await page.click('#menu-open');
    await page.click('#logout');
    await page.locator('#login').waitFor();
    assert.equal(await page.locator('[name=code]').isVisible(), false);
    assert.deepEqual([...page.problems, ...early.problems], []);
  });
}

test('Enter kept down is one answer, not many wrong tries', async (t) => {
  const s = await start(t, { sites: false });
  const page = await s.open('login');
  await enter(page);
  await page.locator('#factor-turn').focus();
  const hold = async () => {
    for (let i = 0; i < 30; i++) await page.keyboard.down('Enter').then(() => page.waitForTimeout(30)); // after the first one, the browser says "repeat"
    await page.keyboard.up('Enter');
  };
  const tries = () => s.db.get('SELECT COUNT(*) AS n FROM login_failures').n;
  await hold(); // the button opens the question, and the field is empty
  assert.equal(tries(), 0);
  await page.fill('#factor-password', 'pw');
  await hold(); // the password is right, and the next question asks for a code
  await page.locator('.qr').waitFor();
  assert.equal(tries(), 0);
  // Enter that ends a word in an input method (Japanese, Chinese) is not an answer either.
  await page.locator('#factor-code').dispatchEvent('keydown', { key: 'Enter', isComposing: true });
  await page.waitForTimeout(100);
  assert.equal(tries(), 0);
});

test('closed while the server was turning it on: the recovery codes are shown all the same', async (t) => {
  const s = await start(t, { sites: false });
  const page = await s.open('login');
  await enter(page);
  await page.click('#factor-turn');
  await page.fill('#factor-password', 'pw');
  await page.keyboard.press('Enter');
  const key = await page.locator('dialog .copy code').textContent();
  await page.route('**/api/second-factor/on', async (route) => {
    const response = await route.fetch();
    await new Promise((r) => setTimeout(r, 500));
    await route.fulfill({ response });
  });
  await page.fill('#factor-code', codeAt(fromBase32(key), stepOf(Date.now())));
  await page.keyboard.press('Enter');
  await page.evaluate(() => document.querySelector('dialog').close()); // what a second Escape does, whatever the page says
  await page.locator('dialog pre.code').waitFor();
  await page.click('[data-yes]');
  await page.locator('#factor', { hasText: '10 recovery codes left' }).waitFor();
});

test('a dashboard without any site has it too, under Login, and says what was tried with the right password', async (t) => {
  const s = await start(t, { sites: false });
  const page = await s.open('login');
  await enter(page);
  await page.locator('.top h1', { hasText: 'Login' }).waitFor();
  assert.equal(await page.locator('#sections [aria-current]').innerText(), 'Login');
  await page.locator('#factor-turn', { hasText: 'Turn on' }).waitFor();
  const factor = secondFactor({ db: s.db, password: 'pw', secret: 'secret' }), key = factor.start();
  factor.confirm(codeAt(fromBase32(key), stepOf(Date.now())));
  factor.check('000000');
  await page.reload();
  await page.locator('#factor .note', { hasText: 'a wrong code came with the right password' }).waitFor();
  assert.ok(await page.locator('#everywhere').isVisible());

  const github = await start(t, { sites: false, password: '', github: { clientId: 'cid', clientSecret: 'cs', users: 'octocat' } });
  const [name, value] = sessions({ db: github.db, secret: 'secret' }).cookie({ headers: {}, socket: {} }, { id: 1, login: 'octocat' }).split(';')[0].split('=');
  const other = await github.open('login');
  await other.context().addCookies([{ name, value: decodeURIComponent(value), url: github.base }]);
  await other.reload();
  await other.locator('#everywhere').waitFor();
  assert.equal(await other.locator('#factor').count(), 0, 'no password: nothing to turn on');
  assert.deepEqual([...page.problems, ...other.problems], []);
});
