// What the dashboard asks of the engine: who may ask, what is checked before a file is written, what is in the file, and
// what is known of it afterwards. Then the log of a build that goes on, and the made-up engine of the demo.
import { test, before, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, mkdtempSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { demoDeploys } from '../scripts/demo-deploys.mjs';
import { demoEngine } from '../scripts/demo-engine.mjs';

const MINUTE = 60_000;
const ID = 'a'.repeat(32);
let root, dir, inbox;
const apps = [];

const release = (id, more = {}) => ({ id, at: Date.now() - MINUTE, status: 'ready', seconds: 70, commit: '1f2e3d4', title: 'New home page (#24)', pr: 24, log: true, ...more });
const shop = (more = {}) => ({ name: 'shop', domain: 'www.example.com', status: 'online', repo: 'me/shop', branch: 'main', auto: true, current: 'r3', building: null, alert: null, env: {}, releases: [release('r4', { status: 'failed' }), release('r3'), release('r2')], ...more });
const idle = { name: 'idle', domain: 'idle.example.com', status: 'stopped', repo: 'me/idle', current: null, releases: [] };
const ALL = ['new', 'redeploy', 'rollback'];
const state = ({ requests = { allowed: ALL, last: [] }, project = {}, ...more } = {}) => writeFileSync(join(dir, 'state.json'), JSON.stringify({ version: 2, at: Date.now(), server: null, projects: [shop(project), idle], requests, ...more }));
const repos = (more = {}) => writeFileSync(join(dir, 'repos.json'), JSON.stringify({ version: 1, at: Date.now(), install: 'https://github.com/apps/my-server/installations/new', repos: [{ name: 'me/shop', branch: 'main', private: true, project: 'shop' }, { name: 'me/blog', branch: 'trunk', private: false, project: null }], ...more }));
const NEW = { kind: 'new', project: 'blog', repo: 'me/blog', branch: 'trunk', domain: 'blog.example.com', aliases: ['www.blog.example.com'] };
const files = () => readdirSync(inbox);
const written = () => files().map((f) => JSON.parse(readFileSync(join(inbox, f), 'utf8')));

async function start(options = {}) {
  const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', deploysDir: dir, requestsDir: inbox, ...options });
  apps.push(app);
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${app.server.address().port}`;
  const login = await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' });
  const headers = { cookie: login.headers.get('set-cookie').split(';')[0] };
  const get = (path, more = {}) => fetch(base + path, { headers: { ...headers, ...more } });
  const ask = async (body, more = {}) => {
    const res = await fetch(`${base}/api/requests`, { method: 'POST', headers: { ...headers, ...more }, body: typeof body === 'string' ? body : JSON.stringify(body) });
    return { ...(await res.json()), code: res.status };
  };
  return { base, get, ask, json: async (path) => (await get(path)).json() };
}

before(() => (root = mkdtempSync(join(tmpdir(), 'ghza-requests-'))));
beforeEach(() => {
  [dir, inbox] = ['deploys', 'requests'].map((name) => join(root, name));
  for (const folder of [dir, inbox]) (rmSync(folder, { recursive: true, force: true }), mkdirSync(folder));
  mkdirSync(join(dir, 'logs', 'shop'), { recursive: true });
  state();
  repos();
});
after(() => {
  for (const app of apps) app.server.close();
  rmSync(root, { recursive: true });
});

test('a request is known by the name of its file, whatever it says inside', async () => {
  const { ask } = await start();
  const outside = join(root, 'precious.json');
  writeFileSync(outside, '{}');
  writeFileSync(join(inbox, `${ID}.json`), JSON.stringify({ version: 1, id: '../precious', at: Date.now() - 60 * MINUTE, by: 'x', kind: 'redeploy', project: 'other' }));
  assert.equal((await ask({ kind: 'redeploy', project: 'shop' })).code, 202);
  assert.equal(statSync(outside).isFile(), true, 'only files of the folder are removed when they are old');
  assert.equal(files().includes(`${ID}.json`), false, 'and that one was');
});

test('off without REQUESTS_DIR, without its folder, or when the engine does not take that kind', async () => {
  const nothing = async (options, why) => {
    const { get, ask, json } = await start(options);
    assert.deepEqual((await json('/api/projects')).can, [], why);
    if (options.deploysDir !== '') assert.deepEqual((await json('/api/projects/shop/deploys')).requests, { allowed: [], last: null }, why);
    assert.equal((await get('/api/repos')).status, 404, why);
    for (const body of [NEW, { kind: 'redeploy', project: 'shop' }, { kind: 'rollback', project: 'shop', release: 'r2' }]) assert.equal((await ask(body)).code, 404, `${why}: ${body.kind}`);
  };
  await nothing({ requestsDir: '' }, 'no setting');
  await nothing({ requestsDir: join(root, 'nowhere') }, 'no folder');
  await nothing({ deploysDir: '' }, 'no deployments');
  state({ requests: { allowed: [], last: [] } });
  await nothing({}, 'off in the engine');
  state({ version: 1, requests: null });
  await nothing({}, 'an engine from before');
  state({ at: Date.now() - 6 * MINUTE });
  await nothing({}, 'a server that has gone silent');
  assert.deepEqual(files(), []);

  state({ requests: { allowed: ['redeploy', 'format-the-disk', 7], last: [] } });
  const { ask, json, get } = await start();
  assert.deepEqual((await json('/api/projects')).can, ['redeploy'], 'only what this version knows');
  assert.equal((await get('/api/repos')).status, 404);
  assert.equal((await ask(NEW)).code, 404);
  assert.equal((await ask({ kind: 'format-the-disk', project: 'shop' })).code, 404);
  assert.equal((await ask({ kind: 'constructor', project: 'shop' })).code, 404);
  assert.equal((await ask({ kind: 'redeploy', project: 'shop' })).code, 202);
});

test('only from the dashboard, logged in, on its own pages', async () => {
  const { base, ask } = await start();
  const body = JSON.stringify({ kind: 'redeploy', project: 'shop' });
  assert.equal((await fetch(`${base}/api/requests`, { method: 'POST', body })).status, 401);
  for (const path of ['/api/repos', `/api/requests/${ID}`]) assert.equal((await fetch(base + path)).status, 401, path);
  assert.equal((await ask(body, { 'sec-fetch-site': 'same-site' })).code, 403, 'another host of the same domain');
  assert.equal((await ask(body, { origin: 'https://evil.example.com' })).code, 403);
  assert.deepEqual(files(), []);
});

test('the file has the fields of the contract and nothing else, and `by` comes from the session', async () => {
  const { ask, json } = await start();
  const sent = await ask({ ...NEW, id: ID, by: 'someone', at: 1, version: 9, domain: ' https://Blog.example.com/ ', command: 'rm' });
  assert.equal(sent.code, 202);
  assert.deepEqual([sent.status, sent.kind, sent.project, sent.by], ['waiting', 'new', 'blog', 'admin']);
  assert.match(sent.id, /^[0-9a-f]{32}$/);
  assert.notEqual(sent.id, ID);
  assert.deepEqual(files(), [`${sent.id}.json`], 'nothing is left aside');
  assert.equal(statSync(join(inbox, files()[0])).mode & 0o777, 0o600);
  const [file] = written();
  assert.deepEqual(Object.keys(file), ['version', 'id', 'at', 'by', 'kind', 'project', 'repo', 'branch', 'domain', 'aliases']);
  assert.ok(Math.abs(file.at - Date.now()) < 5000);
  assert.deepEqual({ ...file, at: 0 }, { version: 1, id: sent.id, at: 0, by: 'admin', kind: 'new', project: 'blog', repo: 'me/blog', branch: 'trunk', domain: 'blog.example.com', aliases: ['www.blog.example.com'] });

  assert.equal((await ask({ kind: 'rollback', project: 'shop', release: 'r2', force: true })).code, 202);
  const back = written().find((r) => r.kind === 'rollback');
  assert.deepEqual(Object.keys(back), ['version', 'id', 'at', 'by', 'kind', 'project', 'release']);
  assert.equal(back.release, 'r2');
  const { requests } = await json('/api/projects/shop/deploys');
  assert.deepEqual([requests.allowed, requests.last.kind, requests.last.status], [ALL, 'rollback', 'waiting']);
  assert.equal((await json('/api/projects/idle/deploys')).requests.last, null, 'only the requests of this project');
});

test('a new project: every field is checked, and the answer names the wrong one', async () => {
  const { ask } = await start();
  const wrong = async (more, field, status = 400) => {
    const res = await ask({ ...NEW, ...more });
    assert.deepEqual([res.code, res.field], [status, field], JSON.stringify(more));
    assert.ok(res.error.length > 10);
  };
  for (const project of ['', 'Blog', '-blog', 'blog-', 'a b', '../blog', 'b'.repeat(41), 7, null, ['blog']]) await wrong({ project }, 'project');
  await wrong({ project: 'shop' }, 'project', 409);
  for (const repo of ['me/other', 'shop', '', null, 'https://github.com/me/blog', { name: 'me/blog' }]) await wrong({ repo }, 'repo');
  for (const branch of ['', '-x', 'a..b', 'a b', '--upload-pack=x', 'a//b', 'x@{1}', null]) await wrong({ branch }, 'branch');
  for (const domain of ['', 'localhost', 'example', 'a b.example.com', 'blog.example.com/page', 'blog.example.com:8080', 'user@blog.example.com', '-a.example.com', '`x`.example.com', "x'.example.com", null, 5]) await wrong({ domain }, 'domain');
  await wrong({ domain: 'www.example.com' }, 'domain', 409);
  await wrong({ aliases: ['ok.example.com', 'no'] }, 'aliases');
  await wrong({ aliases: ['www.example.com'] }, 'aliases', 409);
  await wrong({ aliases: ['blog.example.com'] }, 'aliases');
  await wrong({ aliases: ['a.example.com', 'A.example.com'] }, 'aliases');
  await wrong({ aliases: Array.from({ length: 11 }, (_, i) => `a${i}.example.com`) }, 'aliases');
  for (const body of ['', '[]', 'null', '{', '"new"']) assert.equal((await ask(body)).code, 404, body);
  assert.deepEqual(files(), []);
  assert.equal((await ask({ ...NEW, aliases: 'x' })).code, 202, 'no list of other domains: none');
  assert.deepEqual(written()[0].aliases, []);
});

test('redeploy and rollback: only what makes sense for the project as it is now', async () => {
  const { ask } = await start();
  const refused = async (body, status) => assert.equal((await ask(body)).code, status, JSON.stringify(body));
  await refused({ kind: 'redeploy', project: 'nothing' }, 404);
  await refused({ kind: 'redeploy' }, 404);
  await refused({ kind: 'redeploy', project: 'idle' }, 409);
  for (const wrong of ['r4', 'r9', '../r2', '', null]) await refused({ kind: 'rollback', project: 'shop', release: wrong }, 400);
  await refused({ kind: 'rollback', project: 'shop', release: 'r3' }, 409);
  state({ project: { building: { id: 'r5', since: 1 } } });
  await refused({ kind: 'redeploy', project: 'shop' }, 409);
  await refused({ kind: 'rollback', project: 'shop', release: 'r2' }, 409);
  // A version of a preview cannot be put in production, and the build of a preview does not hold production back.
  const inPreview = { id: 'p1', at: 1, status: 'ready', commit: 'abcdef1', log: true };
  state({ project: { previews: { missing: [], problem: null, past: [], list: [{ name: 'pr-25', status: 'online', current: 'p1', building: { id: 'p2', since: 1 }, releases: [inPreview] }] } } });
  for (const release of ['p1', 'p2', 'pr-25~p1']) await refused({ kind: 'rollback', project: 'shop', release }, 400);
  assert.deepEqual(files(), []);
  assert.equal((await ask({ kind: 'redeploy', project: 'shop' })).code, 202);
});

test('one request at a time for a project, five that wait at most, and old ones do not count', async () => {
  const names = Array.from({ length: 7 }, (_, i) => `site-${i}`);
  const projects = names.map((name) => shop({ name, domain: `${name}.example.com` }));
  state({ projects });
  const { ask, json } = await start();
  const answers = await Promise.all([1, 2, 3].map(() => ask({ kind: 'redeploy', project: names[0] })));
  assert.deepEqual(answers.map((a) => a.code).sort(), [202, 409, 409], 'even when they arrive together');
  for (const name of names.slice(1, 5)) assert.equal((await ask({ kind: 'redeploy', project: name })).code, 202);
  assert.equal((await ask({ kind: 'redeploy', project: names[5] })).code, 429);
  assert.equal(files().length, 5);

  // The engine was off: what it would refuse now no longer blocks anybody, and goes away with the next request.
  for (const f of files()) {
    const request = JSON.parse(readFileSync(join(inbox, f), 'utf8'));
    writeFileSync(join(inbox, f), JSON.stringify({ ...request, at: Date.now() - 11 * MINUTE }));
  }
  const { ask: again, json: read } = await start(); // another process: it only knows the files
  const { last } = (await read(`/api/projects/${names[0]}/deploys`)).requests;
  assert.equal(last.status, 'failed');
  assert.match(last.message, /10 minutes/);
  assert.equal((await again({ kind: 'redeploy', project: names[5] })).code, 202);
  assert.equal(files().length, 1);

  // The same for the engine that stopped in the middle of one.
  const running = (at) => state({ projects, requests: { allowed: ALL, last: [{ id: ID, kind: 'redeploy', project: names[6], at, by: 'octocat', status: 'running', message: null }] } });
  running(Date.now() - 20 * MINUTE);
  assert.equal((await again({ kind: 'redeploy', project: names[6] })).code, 409);
  running(Date.now() - 61 * MINUTE);
  assert.equal((await json(`/api/projects/${names[6]}/deploys`)).requests.last.status, 'failed');
  assert.equal((await again({ kind: 'redeploy', project: names[6] })).code, 202);
});

test('a request from the click to its end, and the moment when nobody has written anything about it', async () => {
  const { ask, json, get } = await start();
  const { id } = await ask(NEW);
  const known = async () => (await json(`/api/requests/${id}`)).request;
  assert.equal((await known()).status, 'waiting');
  rmSync(join(inbox, `${id}.json`)); // taken, and state.json does not say so yet
  assert.equal((await known()).status, 'waiting');
  const last = (more) => ({ id, kind: 'new', project: 'blog', at: Date.now(), by: 'admin', status: 'running', message: null, secret: 'x', ...more });
  state({ requests: { allowed: ALL, last: [last()] } });
  assert.deepEqual([(await known()).status, (await known()).domain, (await known()).secret], ['running', 'blog.example.com', undefined]);
  const blog = { ...idle, name: 'blog', domain: 'blog.example.com' };
  state({ projects: [shop(), blog], requests: { allowed: ALL, last: [last({ status: 'done' })] } });
  const done = await json(`/api/requests/${id}`);
  assert.deepEqual([done.request.status, done.project.name, done.project.status, done.request.aliases], ['done', 'blog', 'stopped', ['www.blog.example.com']]);
  state({ requests: { allowed: ALL, last: [last({ status: 'refused', message: 'blog.example.com is used.' })] } });
  assert.deepEqual([(await known()).status, (await known()).message], ['refused', 'blog.example.com is used.']);

  for (const wrong of [ID, 'x', '..%2F..%2Fstate', `${id}.json`]) assert.equal((await get(`/api/requests/${wrong}`)).status, 404, wrong);
});

test('a folder that cannot be read or written: said, and the deployments still show', async (t) => {
  if (process.getuid?.() === 0) return t.skip('root writes everywhere');
  const { ask, get } = await start();
  t.mock.method(console, 'error', () => {});
  chmodSync(inbox, 0o500);
  const res = await ask({ kind: 'redeploy', project: 'shop' });
  assert.equal(res.code, 500);
  assert.match(res.error, /REQUESTS_DIR/);
  chmodSync(inbox, 0o000);
  assert.equal((await get('/api/projects/shop/deploys')).status, 200);
  chmodSync(inbox, 0o700);
  assert.deepEqual(files(), []);
});

test('the repos: only what the contract allows, and a link only to the page of a GitHub App', async () => {
  repos({ repos: [{ name: 'me/blog', branch: 'trunk', private: 'yes', project: '../x', token: 'x' }, { name: 'no-owner' }, { name: 'me/x"><script>' }, null, 3], install: 'https://evil.example.com/apps/x/installations/new' });
  const { json } = await start();
  assert.deepEqual((await json('/api/repos')).repos, [{ name: 'me/blog', branch: 'trunk', private: false, project: null }]);
  for (const install of ['javascript:alert(1)', 'https://github.com/apps/x/installations/new?x', 'https://github.com/login', 7, null]) {
    repos({ install });
    assert.equal((await json('/api/repos')).install, null, String(install));
  }
  repos();
  assert.equal((await json('/api/repos')).install, 'https://github.com/apps/my-server/installations/new');
  rmSync(join(dir, 'repos.json'));
  assert.deepEqual(await json('/api/repos'), { at: null, repos: null, install: null }, 'no GitHub App');
});

test('the log of a build that goes on: empty at first, then only sent when it has changed', async () => {
  state({ project: { building: { id: 'r5', since: Date.now(), commit: 'abcdef1', title: 'x', pr: 1 } } });
  const { get, json } = await start();
  assert.equal((await json('/api/projects/shop/deploys')).project.building.id, 'r5');
  const log = (tag) => get('/api/projects/shop/deploys/r5/log', tag ? { 'if-none-match': tag } : {});
  const first = await log();
  assert.deepEqual([first.status, await first.text()], [200, '']);
  writeFileSync(join(dir, 'logs', 'shop', 'r5.log'), 'one\n');
  const second = await log(first.headers.get('etag'));
  assert.deepEqual([second.status, await second.text()], [200, 'one\n']);
  const tag = second.headers.get('etag');
  for (const same of [tag, `W/${tag}`]) assert.equal((await log(same)).status, 304);
  writeFileSync(join(dir, 'logs', 'shop', 'r5.log'), 'one\ntwo\n');
  assert.equal((await log(tag)).status, 200);
  assert.equal((await get('/api/projects/shop/deploys/r6/log')).status, 404, 'another id is not offered');
  state({ project: { building: { id: '../../state', since: 1 } } });
  assert.equal((await json('/api/projects/shop/deploys')).project.building.id, null);
});

test('the made-up engine of the demo answers every request', async (t) => {
  demoDeploys(dir);
  const stop = demoEngine(dir, inbox, { pace: 4, startsAfter: 40 });
  t.after(stop);
  const { ask, json } = await start();
  const until = async (path, good) => {
    for (let i = 0; i < 400; i++) {
      const d = await json(path);
      if (good(d)) return d;
      await new Promise((r) => setTimeout(r, 5));
    }
    assert.fail(`never: ${path} ${good}`);
  };
  const ended = (d) => ['done', 'failed', 'refused'].includes(d.request.status);
  await until('/api/projects/journal/deploys', (d) => !d.project.building && d.project.releases[0].status === 'ready');

  // The preview being built ends in its own place: production does not move, and it does not fail as production does.
  const { project: seen } = await until('/api/projects/garden-shop/deploys', (d) => !d.project.previews.list[0].building);
  const dev = seen.previews.list[0];
  assert.deepEqual([dev.status, dev.releases[0].status, dev.current, dev.releases[0].title, dev.releases[0].branch], ['online', 'ready', dev.releases[0].id, 'Winter opening hours', 'dev']);
  assert.ok(seen.releases.every((r) => r.id !== dev.current) && seen.current !== dev.current);

  const again = await ask({ kind: 'redeploy', project: 'garden-shop' });
  const failed = await until(`/api/requests/${again.id}`, ended);
  assert.equal(failed.request.status, 'failed');
  assert.match(failed.request.message, /Type error/);
  const old = failed.project.releases.find((r) => r.title.startsWith('New cart'));
  const back = await ask({ kind: 'rollback', project: 'garden-shop', release: old.id });
  const restored = await until(`/api/requests/${back.id}`, ended);
  assert.deepEqual([restored.request.status, restored.project.releases[0].status, restored.project.releases[0].commit], ['done', 'restored', old.commit]);

  const no = await ask({ kind: 'new', project: 'news', repo: 'example/newsletter', branch: 'master', domain: 'taken.example.com' });
  assert.equal((await until(`/api/requests/${no.id}`, ended)).request.status, 'refused');
  const yes = await ask({ kind: 'new', project: 'news', repo: 'example/newsletter', branch: 'master', domain: 'news.example.com' });
  assert.equal((await until(`/api/requests/${yes.id}`, ended)).project.status, 'stopped');
  assert.equal((await json('/api/repos')).repos.find((r) => r.name === 'example/newsletter').project, 'news');
  await until('/api/projects/news/deploys', (d) => d.project.current && d.project.status === 'online');
});
