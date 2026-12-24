// What an app writes, on the way from the engine to the page: who may ask, what is left in the folder of the engine, and what is
// kept of the file it writes. The page itself is in app-log.browser.mjs.
import { test, before, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, existsSync, mkdtempSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { demoDeploys } from '../scripts/demo-deploys.mjs';
import { demoEngine } from '../scripts/demo-engine.mjs';

const MINUTE = 60_000;
const AT = '2026-12-23T10:00:00.000000001Z';
let root, dir, inbox;
const apps = [];

const release = { id: 'r1', at: Date.now(), status: 'ready', seconds: 7, commit: '1f2e3d4', title: 'Home', pr: 1, log: true };
const project = (name, more = {}) => ({ name, domain: `${name}.example.com`, status: 'online', current: 'r1', building: null, releases: [release], ...more });
const PREVIEWS = { missing: [], problem: null, past: [], list: [{ name: 'pr-25', domain: 'pr-25-shop.example.dev', status: 'online', current: 'r1', releases: [release] }] };
const state = (allowed = ['logs'], more = {}) => writeFileSync(join(dir, 'state.json'), JSON.stringify({
  version: 2, at: Date.now(), server: null, requests: { allowed, last: [] }, projects: [project('shop', { previews: PREVIEWS }), ...[1, 2, 3, 4, 5].map((n) => project(`site-${n}`))], ...more }));
const engineWrote = (name, more = {}) => writeFileSync(join(dir, 'app-logs', `${name}.json`), JSON.stringify({
  version: 1, project: 'shop', preview: null, until: Date.now() + 90_000, status: 'running', message: null, copies: [], cut: false, lines: [{ at: AT, copy: null, text: `from ${name}` }], ...more }));
const written = () => readdirSync(inbox).map((f) => JSON.parse(readFileSync(join(inbox, f), 'utf8')));

async function start(options = {}) {
  const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', deploysDir: dir, requestsDir: inbox, ...options });
  apps.push(app);
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${app.server.address().port}`;
  const login = await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' });
  const headers = { cookie: login.headers.get('set-cookie').split(';')[0] };
  const get = (path, more = {}) => fetch(base + path, { headers: { ...headers, ...more } });
  const ask = async (body) => {
    const res = await fetch(`${base}/api/requests`, { method: 'POST', headers, body: JSON.stringify(body) });
    return { ...(await res.json()), code: res.status };
  };
  return { base, get, ask, json: async (path) => (await get(path)).json() };
}
const LOGS = { kind: 'logs', project: 'shop' };

before(() => (root = mkdtempSync(join(tmpdir(), 'ghza-app-log-'))));
beforeEach(() => {
  [dir, inbox] = ['deploys', 'requests'].map((name) => join(root, name));
  for (const folder of [dir, inbox]) (rmSync(folder, { recursive: true, force: true }), mkdirSync(folder));
  mkdirSync(join(dir, 'app-logs'));
  state();
});
after(() => {
  for (const app of apps) app.server.close();
  rmSync(root, { recursive: true });
});

test('without the right, there is no section, no request and no answer, even with a file', async () => {
  engineWrote('shop');
  const nothing = async (why, options) => {
    const { get, ask, json } = await start(options);
    assert.equal((await get('/api/projects/shop/app-log')).status, 404, why);
    assert.equal((await ask(LOGS)).code, 404, why);
    assert.ok((await json('/api/projects')).projects.every((p) => !p.has.runtime), why);
    assert.deepEqual(written(), [], why);
  };
  await nothing('no folder for the requests', { requestsDir: '' });
  await nothing('no deployments', { deploysDir: '' });
  state(['new', 'redeploy', 'rollback']);
  await nothing('off in the engine');
  state(['logs'], { at: Date.now() - 6 * MINUTE });
  await nothing('a server that has gone silent');
  state();
  const { base, json } = await start();
  assert.equal((await fetch(`${base}/api/projects/shop/app-log`)).status, 401);
  assert.equal((await fetch(`${base}/api/requests`, { method: 'POST', body: JSON.stringify(LOGS) })).status, 401);
  const { can, projects } = await json('/api/projects');
  assert.deepEqual([can, projects[0].has.runtime], [[], true]);
  assert.deepEqual((await json('/api/projects/shop/deploys')).requests, { allowed: [], last: null }, 'it gives no button, and no first step to do');
});

test('the request names an app that exists, and holds nothing else', async () => {
  const { ask } = await start();
  for (const wrong of [{ project: 'nope' }, { project: 'shop__pr-25' }, { project: ['shop'] }, { preview: 'pr-26' }, { preview: '' }, { preview: '../pr-25' }, { preview: 7 }, { project: 'site-1', preview: 'pr-25' }]) {
    assert.equal((await ask({ ...LOGS, ...wrong })).code, 404, JSON.stringify(wrong));
  }
  assert.deepEqual(written(), []);
  assert.equal((await ask({ ...LOGS, preview: 'pr-25', by: 'someone', lines: 9999, id: 'x' })).code, 202);
  const [request] = written();
  assert.deepEqual({ ...request, id: '', at: 0 }, { version: 1, id: '', at: 0, by: request.by, kind: 'logs', project: 'shop', preview: 'pr-25' });
  assert.notEqual(request.by, 'someone');
  assert.match(request.id, /^[0-9a-f]{32}$/);
});

test('any number of pages leave one file for one log, and five logs are the most', async (t) => {
  const { ask } = await start();
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  await ask(LOGS);
  const [first] = written();
  for (let i = 0; i < 30; i++) assert.equal((await ask(LOGS)).code, 202);
  assert.deepEqual(written().map((r) => r.id), [first.id], 'the same file: each new one would wake the engine up');
  now += 30_000;
  state();
  await ask(LOGS);
  assert.equal(written().length, 1, 'the server did not take the one before: they never add up');
  assert.notEqual(written()[0].id, first.id);
  for (const n of [1, 2, 3, 4]) assert.equal((await ask({ ...LOGS, project: `site-${n}` })).code, 202);
  const more = await ask({ ...LOGS, project: 'site-5' });
  assert.equal(more.code, 429);
  assert.match(more.error, /5 logs/);
  assert.equal((await ask(LOGS)).code, 202, 'one that is open stays open');
  now += 90_000;
  state();
  assert.equal((await ask({ ...LOGS, project: 'site-5' })).code, 202, 'the pages of the others were closed');
});

test('one person who opens one log after the other is never told to close a page', async (t) => {
  const { ask, get } = await start();
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  const look = async (n) => {
    assert.equal((await ask({ ...LOGS, project: `site-${n}` })).code, 202, `site-${n}`);
    assert.equal((await get(`/api/projects/site-${n}/app-log`)).status, 200);
  };
  await ask(LOGS);
  for (const n of [1, 2, 3, 4]) (await look(n), now += 4000);
  await get('/api/projects/shop/app-log'); // this page stays open
  await look(5);
  assert.deepEqual(written().map((r) => r.project).sort(), ['site-1', 'site-2', 'site-3', 'site-4', 'site-5'], 'the engine follows the five last ones, and so does this list');
  assert.equal((await ask(LOGS)).code, 202, 'the page that is open takes its place back');
  assert.deepEqual(written().map((r) => r.project).sort(), ['shop', 'site-2', 'site-3', 'site-4', 'site-5']);
  now += 11_000;
  for (const n of [2, 3, 4, 5]) await get(`/api/projects/site-${n}/app-log`);
  assert.equal((await ask({ ...LOGS, project: 'site-1' })).code, 202, 'nobody has read the first one for 11 seconds');
});

test('a folder that the dashboard may not open is said, not waited for', { skip: process.getuid?.() === 0 }, async (t) => {
  const { json } = await start();
  chmodSync(join(dir, 'app-logs'), 0);
  t.after(() => chmodSync(join(dir, 'app-logs'), 0o700));
  assert.match((await json('/api/projects/shop/app-log')).message, /may not open the folder app-logs/);
});

test('a log that is open is never in the way of a redeploy', async () => {
  state(['redeploy', 'logs']);
  const { ask, json } = await start();
  for (const name of ['shop', 'site-1', 'site-2', 'site-3', 'site-4']) await ask({ ...LOGS, project: name });
  assert.deepEqual((await json('/api/projects/shop/deploys')).requests, { allowed: ['redeploy'], last: null }, 'it is not the last request of the project');
  assert.equal((await ask({ kind: 'redeploy', project: 'shop' })).code, 202);
  assert.equal((await ask(LOGS)).code, 202);
  assert.equal((await json('/api/projects/shop/deploys')).requests.last.kind, 'redeploy');
  assert.equal((await start().then((other) => other.json('/api/projects/shop/deploys'))).requests.last.kind, 'redeploy', 'nor for a dashboard that has just started');
});

test('what is read: this app only, while its time is not over, and nothing when it is the same', async () => {
  const { get, json } = await start();
  assert.deepEqual(await json('/api/projects/shop/app-log'), { status: 'waiting' });
  engineWrote('shop');
  engineWrote('shop__pr-25');
  assert.equal((await json('/api/projects/shop/app-log')).lines[0].text, 'from shop');
  assert.equal((await json('/api/projects/shop/app-log?preview=pr-25')).lines[0].text, 'from shop__pr-25');
  for (const preview of ['pr-26', '', '..%2Fshop', 'pr-25%00']) assert.equal((await get(`/api/projects/shop/app-log?preview=${preview}`)).status, 404, preview);
  assert.equal((await get('/api/projects/shop__pr-25/app-log')).status, 404);

  const tag = (await get('/api/projects/shop/app-log')).headers.get('etag');
  engineWrote('shop', { until: Date.now() + 80_000 });
  for (const sent of [tag, `W/${tag}`]) assert.equal((await get('/api/projects/shop/app-log', { 'if-none-match': sent })).status, 304, 'only its time moved');
  engineWrote('shop', { status: 'stopped' });
  assert.equal((await get('/api/projects/shop/app-log', { 'if-none-match': tag })).status, 200);
  for (const broken of [{ until: Date.now() - 1 }, { until: null }, { version: 2 }]) {
    engineWrote('shop', broken);
    assert.deepEqual(await json('/api/projects/shop/app-log'), { status: 'waiting' }, JSON.stringify(broken));
  }
  writeFileSync(join(dir, 'app-logs', 'shop.json'), '{"version": 1, "lines": [');
  assert.deepEqual(await json('/api/projects/shop/app-log'), { status: 'waiting' });
});

test('only the fields of the contract, and no character that moves or hides the others', async () => {
  const { json } = await start();
  engineWrote('shop', {
    status: 'on fire', message: '\u202e' + 'x'.repeat(900), secret: 'no', copies: [{ name: 'a1', status: 'running', env: 'no' }, { name: '<b>', status: 'running' }, { name: 'b2', status: '<i>' }],
    lines: [
      { at: AT, copy: 'a1', text: 'a\u202eb\u200bc\x1b[31md\ne\tf\u2066', env: 'no' }, { at: AT, copy: '<b>', text: 7 }, { at: '<b>', copy: null, text: 'no time' }, 'text', null,
      { at: AT, copy: null, text: 'y'.repeat(9000) },
    ],
  });
  const d = await json('/api/projects/shop/app-log');
  assert.deepEqual(Object.keys(d), ['status', 'message', 'copies', 'cut', 'lines']);
  assert.deepEqual([d.status, d.message, d.copies], ['unknown', 'x'.repeat(499), [{ name: 'a1', status: 'running' }, { name: 'b2', status: 'unknown' }]]);
  assert.deepEqual(d.lines.slice(0, 2), [{ at: AT, copy: 'a1', text: 'abc[31mde\tf' }, { at: AT, copy: null, text: '' }]);
  assert.ok(d.lines.length === 3 && d.lines[2].text.length < 5000);
  engineWrote('shop', { lines: Array.from({ length: 700 }, (_, n) => ({ at: AT, copy: null, text: String(n) })) });
  assert.deepEqual((await json('/api/projects/shop/app-log')).lines.map((l) => l.text).filter((_, n) => n % 499 === 0), ['200', '699']);
});

test('the engine and the dashboard count the same', { skip: !existsSync(new URL('../engine/sites/applogs.py', import.meta.url)) }, () => {
  const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
  const [engine, asks, page] = ['../engine/sites/applogs.py', '../lib/requests.mjs', '../public/ui/blocks/app-log.js'].map(read);
  const number = (text, name) => Number(new RegExp(`\\b${name} = ([\\d_]+)`).exec(text)[1].replaceAll('_', ''));
  assert.equal(number(asks, 'KEPT'), number(engine, 'HOLD'));
  assert.equal(number(asks, 'MOST_LOGS'), number(engine, 'MOST'));
  assert.ok(number(asks, 'AGAIN') < number(page, 'ASK') && 2 * number(page, 'ASK') < number(engine, 'HOLD'), 'a request can be lost, and the log stays');
});

test('the made-up engine of the demo shows the logs of its apps', async (t) => {
  demoDeploys(dir);
  t.after(demoEngine(dir, inbox, { pace: 4 }));
  const { ask, json } = await start();
  const until = async (path) => {
    for (let i = 0; i < 400; i++) {
      const d = await json(path);
      if (d.status !== 'waiting') return d;
      await new Promise((r) => setTimeout(r, 5));
    }
    assert.fail(`never: ${path}`);
  };
  const status = {};
  for (const [name, preview] of [['garden-shop', null], ['garden-shop', 'pr-60'], ['api', null], ['sandbox', null]]) {
    assert.equal((await ask({ kind: 'logs', project: name, preview })).code, 202);
    const d = await until(`/api/projects/${name}/app-log${preview ? `?preview=${preview}` : ''}`);
    status[preview ?? name] = d.status;
    assert.deepEqual(d.lines.map((l) => l.at), d.lines.map((l) => l.at).sort());
  }
  assert.deepEqual(status, { 'garden-shop': 'running', 'pr-60': 'absent', api: 'restarting', sandbox: 'absent' });
  assert.deepEqual(JSON.parse(readFileSync(join(dir, 'state.json'), 'utf8')).requests.last, []);
});
