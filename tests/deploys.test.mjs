// Deployments and the list of projects: what the server reads from DEPLOYS_DIR (docs/deploys.md), who may see it, how it is
// joined with the analytics sites, and what the pages do with hostile text.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { state } from '../public/ui/kit.js';
import { tabs } from '../public/ui/tabs/index.js';
import { renderBlocks } from '../public/ui/bricks/layout.js';
import { domainLink, freshness, building, matching, production, recent, releases, variables } from '../public/ui/blocks/deploys.js';
import { buildLog } from '../public/ui/blocks/build-log.js';
import { previews, previewsShort } from '../public/ui/blocks/previews.js';
import home from '../public/ui/tabs/home.js';
import serverTab from '../public/ui/tabs/server.js';
import { looksLikeError } from '../public/ui/bricks/log.js';
import { demoDeploys } from '../scripts/demo-deploys.mjs';

const SITE = 'aaaaaaaaaaaa', OTHER = 'bbbbbbbbbbbb';
const HOSTILE = '<script>alert(1)</script><img src=x onerror=alert(2)>';
// This one takes the whole answer of its page: { deploys, past }.
const wholeReleases = { ...releases, view: (d, site) => releases.view({ deploys: d }, site) };
let root, dir;
const apps = [];
const BLOCKS = [freshness, production, previewsShort, recent, building, previews, wholeReleases, buildLog, variables]; // every block of the project's deployments

/** A running server with two sites, and get(path) as the logged-in dashboard. */
async function start(deploysDir) {
  const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', deploysDir });
  apps.push(app);
  for (const [id, domain] of [[SITE, 'shop.test'], [OTHER, 'nothing.test']]) {
    app.db.run("INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES (?, ?, ?, 'UTC', '{}', 0)", id, domain, domain);
  }
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${app.server.address().port}`;
  const login = await fetch(`${base}/api/login`, { method: 'POST', body: JSON.stringify({ password: 'pw' }) });
  const cookie = login.headers.get('set-cookie').split(';')[0];
  return { base, db: app.db, get: (path) => fetch(base + path, { headers: { cookie } }), json: async (path) => (await fetch(base + path, { headers: { cookie } })).json() };
}

const release = (id, more = {}) => ({ id, at: Date.now() - 60_000, status: 'ready', seconds: 73, commit: '1f2e3d4', title: 'New home page (#24)', pr: 24, log: true, ...more });
const shop = (more = {}) => ({
  name: 'shop', domain: 'www.shop.test', status: 'online', repo: 'me/shop', branch: 'main', auto: true, current: '20261222T104702', building: null, alert: null,
  env: { runtime: ['API_KEY'], build: ['NEXT_PUBLIC_API'] },
  releases: [release('20261222T104702'), release('20261221T090000', { log: false }), release('20261220T090000')],
  ...more,
});
const secret = { name: 'secret', domain: 'secret.test', status: 'online', current: 'other1', releases: [release('other1'), release('other0')] };
const write = (content) => writeFileSync(join(dir, 'state.json'), typeof content === 'string' ? content : JSON.stringify(content));
const good = (more = {}, project = {}) => ({ version: 1, at: Date.now(), server: { name: 'box', disk: 0.06, memory: 0.06, load: 1, cpus: 8 }, projects: [shop(project), secret], ...more });

before(() => {
  root = mkdtempSync(join(tmpdir(), 'ghza-deploys-'));
  dir = join(root, 'deploys');
  for (const name of ['shop', 'secret']) mkdirSync(join(dir, 'logs', name), { recursive: true });
  writeFileSync(join(root, 'outside.log'), 'OUTSIDE');
  writeFileSync(join(dir, 'logs', 'outside.log'), 'OUTSIDE');
  writeFileSync(join(dir, 'logs', 'shop', '20261222T104702.log'), `\x1b[32mBuilt\x1b[0m\n${HOSTILE}`);
  writeFileSync(join(dir, 'logs', 'shop', '20261221T090000.log'), 'not offered: log is false');
  writeFileSync(join(dir, 'logs', 'shop', 'unlisted.log'), 'not in the release list');
  writeFileSync(join(dir, 'logs', 'secret', 'other1.log'), 'OTHER PROJECT');
});
after(() => {
  for (const app of apps) app.server.close();
  rmSync(root, { recursive: true });
});

test('off by default, and when the folder is missing: the projects are the analytics sites', async () => {
  for (const deploysDir of ['', join(root, 'nowhere')]) {
    const { get, json } = await start(deploysDir);
    assert.deepEqual(await json('/api/me'), { loggedIn: true, deploys: false, login: { github: false, password: true } });
    for (const path of [`/api/sites/${SITE}`, '/api/projects/shop']) {
      assert.equal((await get(`${path}/deploys`)).status, 404);
      assert.equal((await get(`${path}/deploys/20261222T104702/log`)).status, 404);
    }
    const d = await json('/api/projects');
    assert.equal(d.deploys, false);
    assert.equal(d.server, null);
    assert.deepEqual(d.projects.map((p) => [p.key, p.project, p.status, p.last]), [[SITE, null, null, null], [OTHER, null, null, null]]);
    state.deploys = false;
    assert.doesNotMatch(renderBlocks(home.blocks, d, null), /cannot be read|Not deployed/, 'nothing about deployments on a server without them');
  }
});

test('the project of the site, by its domain; a project without a site, by its name', async () => {
  write(good());
  const { base, get, json } = await start(dir);
  assert.deepEqual(await json('/api/me'), { loggedIn: true, deploys: true, login: { github: false, password: true } });
  const d = await json(`/api/sites/${SITE}/deploys`);
  assert.deepEqual(Object.keys(d), ['at', 'stale', 'project', 'requests'], 'only its own project');
  assert.deepEqual(d.requests, { allowed: [], last: null }, 'nothing to ask without REQUESTS_DIR');
  assert.equal(d.stale, false);
  assert.equal(d.project.name, 'shop', 'www. is ignored');
  assert.equal(d.project.releases.length, 3);
  assert.equal(d.project.releases[0].title, 'New home page (#24)');
  assert.equal((await json(`/api/sites/${OTHER}/deploys`)).project, null);
  assert.equal((await get('/api/sites/000000000000/deploys')).status, 404);
  assert.equal((await json('/api/projects/secret/deploys')).project.releases[0].id, 'other1');
  for (const name of ['nothing', '..', '%2e%2e', '..%2Fshop', 'shop%00', '%']) {
    const res = await get(`/api/projects/${name}/deploys`);
    assert.ok(res.status === 404 || (await res.json()).project === null, name);
  }

  // Logged out: nothing, not even whether the feature is on.
  for (const path of ['/api/projects', '/api/projects/shop/deploys', '/api/projects/shop/deploys/20261222T104702/log', `/api/sites/${SITE}/deploys`, `/api/sites/${SITE}/deploys/20261222T104702/log`]) assert.equal((await fetch(base + path)).status, 401, path);
  assert.deepEqual(await (await fetch(`${base}/api/me`)).json(), { loggedIn: false, deploys: false, login: { github: false, password: true } });
});

test('the list of projects joins the server and analytics, and never shows an unknown as zero', async () => {
  write(good());
  const { db, json } = await start(dir);
  const now = Date.now();
  const visit = (site, visitor, at) => db.run("INSERT INTO visits (site, id, visitor, started_at, last_at, pages, duration, entry, exit, source, channel) VALUES (?, ?, ?, ?, ?, 1, 0, '/', '/', 'direct', 'direct')", site, `${visitor}-${at}`, visitor, at, at);
  visit(SITE, 'a', now - 1000), visit(SITE, 'a', now - 2 * 86_400_000), visit(SITE, 'b', now - 3 * 86_400_000), visit(SITE, 'c', now - 30 * 86_400_000);

  const d = await json('/api/projects');
  assert.equal(d.deploys, true);
  assert.deepEqual(d.server, { name: 'box', disk: 0.06, memory: 0.06, load: 1, cpus: 8 });
  const of = Object.fromEntries(d.projects.map((p) => [p.key, p]));
  assert.deepEqual(Object.keys(of).sort(), [SITE, OTHER, '@secret'].sort());

  // Known to both.
  const both = of[SITE];
  assert.deepEqual([both.name, both.domain, both.status, both.last.title, both.last.pr], ['shop', 'www.shop.test', 'online', 'New home page (#24)', 24]);
  assert.deepEqual([both.visitors, both.online], [2, 1], 'people of the last 7 days, once each');
  assert.equal(both.visitors, (await json(`/api/sites/${SITE}/overview?period=7d`)).current.visitors, 'the same number as in its report');
  // Known to analytics only, without a visit.
  assert.deepEqual([of[OTHER].project, of[OTHER].status, of[OTHER].last, of[OTHER].visitors, of[OTHER].online], [null, null, null, null, null]);
  // Known to the server only.
  assert.deepEqual([of['@secret'].site, of['@secret'].status, of['@secret'].visitors, of['@secret'].online], [null, 'online', null, null]);

  state.deploys = true;
  const cards = renderBlocks(home.blocks, d, null).split('<article').slice(1);
  const cardOf = (name) => cards.find((c) => c.includes(`>${name}</a>`));
  assert.match(cardOf('shop'), /<b class="num">2<\/b> visitors in 7 days/);
  assert.match(cardOf('shop'), new RegExp(`href="#${SITE}"`));
  assert.match(cardOf('nothing.test'), /Not deployed from this server/);
  assert.match(cardOf('nothing.test'), /No visit measured yet/);
  assert.match(cardOf('secret'), /href="#@secret"/);
  assert.match(cardOf('secret'), /Visitors not measured/);
  for (const name of ['nothing.test', 'secret']) assert.doesNotMatch(cardOf(name), />0</, name);

  // The sidebar has the sections that have something to show, and none of the others. A section you add is not in KNOWN.
  const KNOWN = ['overview', 'deployments', 'logs', 'analytics', 'reading', 'speed', 'variables', 'server', 'settings'];
  const sections = (key) => (Object.assign(state, { home: d, project: key }), tabs().flat().map((t) => t.key).filter((k) => KNOWN.includes(k)));
  assert.deepEqual(sections(SITE), ['overview', 'deployments', 'logs', 'analytics', 'reading', 'variables', 'server', 'settings']);
  assert.deepEqual(sections(OTHER), ['server', 'settings']);
  assert.deepEqual(sections('@secret'), ['overview', 'deployments', 'logs', 'server']);
});

test('a failed or refused deployment is said on the card and comes first; an old state is not shown as the present', async () => {
  const failed = shop({ name: 'broken', domain: 'broken.test', releases: [release('20261222T104702', { status: 'failed', at: 1 })], alert: null });
  const refused = shop({ name: 'blocked', domain: 'blocked.test', alert: { kind: 'refused', commit: 'abcdef1', reason: 'pushed directly' } });
  write(good({ projects: [secret, refused, failed] }));
  const { json } = await start(dir);
  const d = await json('/api/projects');
  assert.deepEqual(d.projects.slice(0, 2).map((p) => p.project).sort(), ['blocked', 'broken']);
  const html = renderBlocks(home.blocks, d, null);
  assert.match(html, /The last deployment failed\./);
  assert.match(html, /A commit is blocked[^]*pushed directly/);

  write(good({ at: Date.now() - 6 * 60_000 }, { building: { since: 1, commit: null, title: null, pr: null } }));
  const old = await json('/api/projects');
  assert.equal(old.stale, true);
  const p = old.projects.find((x) => x.project === 'shop');
  assert.deepEqual([p.status, p.building, p.last.title], [null, null, 'New home page (#24)']);
  assert.match(renderBlocks(home.blocks, old, null), /state unknown/);
  assert.doesNotMatch(renderBlocks(home.blocks, old, null), />online</);
});

test('a state that is missing, broken or from another version is "not available", never an error', async () => {
  const { get, json } = await start(dir);
  const nothing = { at: null, stale: false, project: null, requests: { allowed: [], last: null } };
  rmSync(join(dir, 'state.json'));
  assert.deepEqual(await json(`/api/sites/${SITE}/deploys`), nothing);
  for (const broken of ['', '{"version": 1, "at": 17', 'null', '[]', '{"version":1}', good({ projects: 'x' }), good({ at: 'now' }), good({ version: 3 })]) {
    write(broken);
    const which = JSON.stringify(broken).slice(0, 40);
    assert.deepEqual(await json(`/api/sites/${SITE}/deploys`), nothing, which);
    assert.deepEqual(await json('/api/projects/shop/deploys'), nothing, which);
    assert.equal((await get(`/api/sites/${SITE}/deploys/20261222T104702/log`)).status, 404);
    const list = await json('/api/projects');
    assert.deepEqual([list.deploys, list.at, list.server, list.projects.length], [true, null, null, 2], which);
    assert.ok(list.projects.every((p) => p.has.deploys), 'nobody knows: the section stays, and says it cannot be read');
    assert.match(renderBlocks(home.blocks, list, null), /cannot be read right now/);
  }
  const site = { id: SITE, domain: 'shop.test', timezone: 'UTC' };
  assert.match(freshness.view(nothing), /cannot be read right now/);
  for (const block of BLOCKS.slice(1)) assert.equal(block.view(nothing, site), '', block.id);

  // Wrong types inside are dropped one by one.
  write(good({ server: 'x', projects: [null, 3, { name: '../shop' }, shop({ env: { runtime: ['OK', 'KEY=value', 7, 'a b'] }, alert: 'x', building: [], releases: [null, { id: '../x' }, { id: 5 }, { id: 'ok', at: 'x', status: 'x', pr: '1' }] })] }));
  const list = await json('/api/projects');
  assert.equal(list.server, null);
  assert.deepEqual(list.projects.map((p) => p.project), ['shop', null], 'one project, on its site');
  const mixed = await json(`/api/sites/${SITE}/deploys`);
  assert.deepEqual(mixed.project.env, { runtime: ['OK', 'KEY'], build: [] }, 'names only');
  assert.deepEqual(mixed.project.releases, [{ id: 'ok', at: null, status: null, seconds: null, environment: 'production', commit: null, title: null, pr: null, branch: null, author: null, log: false }]);
});

test('older than 5 minutes: shown, and said to be out of date', async () => {
  write(good({ at: Date.now() - 6 * 60_000 }));
  const { json } = await start(dir);
  const d = await json(`/api/sites/${SITE}/deploys`);
  assert.equal(d.stale, true);
  assert.equal(d.project.name, 'shop');
  assert.match(freshness.view(d), /6\s*min/);
  assert.equal(freshness.view({ ...d, stale: false }), '');
});

test('build log: only a listed release of the site’s own project, never a path', async () => {
  write(good());
  const { get } = await start(dir);
  const log = (id, site = SITE) => get(`/api/sites/${site}/deploys/${id}/log`);
  const ok = await log('20261222T104702');
  assert.equal(ok.status, 200);
  assert.match(ok.headers.get('content-type'), /^text\/plain/);
  assert.equal(await ok.text(), `Built\n${HOSTILE}`, 'raw text, without terminal colors');

  const refused = ['20261221T090000', '20261220T090000', 'unlisted', 'other1', 'nope', '..%2Foutside', '..%2F..%2F..%2Foutside', '..%2Fsecret%2Fother1', '%2e%2e%2foutside', '..%5Coutside', '20261222T104702.log', '20261222T104702%00', '%2Fetc%2Fpasswd', '%'];
  for (const id of refused) assert.equal((await log(id)).status, 404, id);
  assert.equal((await log('20261222T104702', OTHER)).status, 404, 'a site without a project');

  // The same rules by the name of a project.
  const named = (id, name = 'shop') => get(`/api/projects/${name}/deploys/${id}/log`);
  assert.equal(await (await named('20261222T104702')).text(), `Built\n${HOSTILE}`);
  for (const id of refused) assert.equal((await named(id)).status, 404, id);
  for (const name of ['nothing', '..', '%2e%2e', '..%2Fshop', 'shop%2F..%2Fsecret', '.', 'shop%00']) assert.equal((await named('20261222T104702', name)).status, 404, name);

  // Even a state that names such a path gives nothing.
  write(good({}, { releases: [release('../outside')], current: '../outside' }));
  assert.equal((await log('..%2Foutside')).status, 404);
  write(good({ projects: [shop({ name: '..', releases: [release('outside')] })] }));
  assert.equal((await log('outside')).status, 404);
});

/* Previews */

const preview = (more = {}) => ({
  name: 'pr-25', domain: 'pr-25-shop.example.com', branch: 'new-footer', pr: 25, status: 'online', current: '20261222T113015', building: null, alert: null,
  releases: [release('20261222T113015', { title: 'New footer', pr: 25, branch: 'new-footer', environment: 'preview' })],
  ...more,
});
const withPreviews = (more = {}) => good({}, { previews: { missing: ['STRIPE_KEY'], problem: null, list: [preview()], past: [{ name: 'pr-24', ...release('20261222T101200', { title: 'Old footer', environment: 'preview' }) }], ...more } });
const PLACE = { id: SITE, domain: 'shop.test', timezone: 'UTC' };
const VERSIONS = '20261222T104702', PREVIEWED = '20261222T113015';

test('previews: only the fields of the contract, and a wrong one is dropped alone', async () => {
  const { json } = await start(dir);
  const read = async () => (await json(`/api/sites/${SITE}/deploys`)).project;
  for (const project of [{}, { previews: null }, { previews: 'x' }, { previews: [] }]) {
    write(good({}, project));
    assert.equal((await read()).previews, null, `${JSON.stringify(project)}: an older engine, or none turned on`);
  }
  write(good({}, { previews: {} }));
  assert.deepEqual((await read()).previews, { missing: [], problem: null, list: [], past: [] });

  write(withPreviews({ missing: ['STRIPE_KEY', 'KEY=value', 'a b', 7, null], problem: 'No domain for previews.', password: 'secret' }));
  const { previews: got, status, current, releases: production } = await read();
  assert.deepEqual([got.missing, got.problem, Object.keys(got)], [['STRIPE_KEY', 'KEY'], 'No domain for previews.', ['missing', 'problem', 'list', 'past']], 'names only, and nothing more');
  assert.deepEqual(Object.keys(got.list[0]).sort(), ['alert', 'branch', 'building', 'current', 'domain', 'name', 'pr', 'releases', 'status']);
  assert.deepEqual([got.list[0].releases[0].title, got.past[0].name, got.past[0].log], ['New footer', 'pr-24', false], 'one that left has no log');
  assert.deepEqual([status, current, production.length], ['online', VERSIONS, 3], 'production says what it said');

  const names = ['..', '../shop', 'a/b', 'pr_25', 'pr__25', 'PR-25', '-pr', 'pr-', 'pr.25', '', ' pr-25', 'pr-25\n', HOSTILE, 'a'.repeat(64), 7, null, undefined];
  write(withPreviews({
    list: [null, 3, 'pr-1', ...names.map((name) => preview({ name })), preview({ name: 'a'.repeat(63) }), preview({ name: '7', status: 'x', pr: '1', building: [], alert: 'x', current: 9, releases: [null, { id: '../x' }, { id: 'ok', environment: 'production' }] })],
    past: [null, { name: 'pr-1', id: '../x' }, ...names.map((name) => ({ name, ...release('ok') })), { name: 'pr-2', id: 'ok' }],
  }));
  const { list, past } = (await read()).previews;
  assert.deepEqual([list.map((v) => v.name), past.map((r) => r.name)], [['a'.repeat(63), '7'], ['pr-2']]);
  assert.deepEqual([list[1].status, list[1].pr, list[1].building, list[1].alert, list[1].current], [null, null, null, null, null]);
  assert.deepEqual(list[1].releases.map((r) => [r.id, r.environment]), [['ok', 'preview']], 'a preview never passes for production');

  write(withPreviews({ list: [preview({ alert: { kind: 'refused', commit: 'abcdef1' } }), preview({ name: 'pr-26', alert: { kind: 'failed', commit: 'abcdef1' } })] }));
  assert.deepEqual((await read()).previews.list.map((v) => v.alert?.kind ?? null), [null, 'failed']);

  for (const domain of ['evil.test/x', 'evil.test?x', 'me@evil.test', 'evil.test:80', 'javascript:alert(1)', '"onmouseover="x', 'evil', '.evil.test', '-x.evil.test', 'evil.test\n', HOSTILE, 5]) {
    write(withPreviews({ list: [preview({ domain })] }));
    const project = await read();
    assert.deepEqual([project.previews.list.length, project.previews.list[0].domain], [1, null], String(domain));
    assert.doesNotMatch(previews.view({ project }, PLACE), /id="open-|evil/);
    if (domain === '-x.evil.test') continue; // no real domain, but nothing else than a domain either
    // Checked again where the link is made.
    project.previews.list[0].domain = domain;
    assert.doesNotMatch(previews.view({ project }, PLACE) + previewsShort.view({ project }, PLACE), /id="open-|https:\/\/(?!github\.com\/me\/shop\/)/, String(domain));
  }
});

test('the log of a preview is never the one of production, nor the other way round', async () => {
  const log = (folder, id, content) => (mkdirSync(join(dir, 'logs', folder), { recursive: true }), writeFileSync(join(dir, 'logs', folder, `${id}.log`), content));
  log('shop__pr-25', PREVIEWED, 'the preview');
  log('shop__pr-25', VERSIONS, 'the same id, in the preview');
  log('shop__pr-25', 'unlisted', 'not in the list');
  log('shop__pr-26', 'r9', 'another preview');
  log('shop__pr-24', '20261222T101200', 'one that left');
  log('shop__..', 'r1', 'OUTSIDE');
  write(withPreviews({ list: [
    preview({ building: { id: 'r7', since: Date.now() }, releases: [release(PREVIEWED), release(VERSIONS), release('r6', { log: false })] }),
    preview({ name: 'pr-26', releases: [release('r9')] }), preview({ name: '..', releases: [release('r1')] }),
  ] }));
  const { base, get } = await start(dir);
  const both = [`/api/sites/${SITE}`, '/api/projects/shop'];
  for (const path of both) {
    const read = async (id, query = '') => {
      const res = await get(`${path}/deploys/${id}/log${query}`);
      return res.status === 200 ? res.text() : res.status;
    };
    assert.equal(await read(PREVIEWED, '?preview=pr-25'), 'the preview');
    assert.equal(await read('r9', '?preview=pr-26'), 'another preview');
    assert.equal(await read(VERSIONS, '?preview=pr-25'), 'the same id, in the preview');
    assert.match(await read(VERSIONS), /^Built/, 'and in production');
    assert.equal(await read('r7', '?preview=pr-25'), '', 'being built: no line yet');
    assert.equal(await read(PREVIEWED), 404, 'only in the preview');
    assert.equal(await read('r7'), 404, 'being built in the preview only');
    for (const id of ['r6', 'r9', 'unlisted', 'r1', '..%2Fr1', '..%2Fshop%2F20261222T104702', '%2e%2e']) assert.equal(await read(id, '?preview=pr-25'), 404, id);
    assert.equal(await read(VERSIONS, '?preview=pr-26'), 404, 'only in production, or in another preview');
    assert.equal(await read('20261222T101200', '?preview=pr-24'), 404, 'a preview that left');
    for (const name of ['', '..', '.', '../shop', '..%2Fshop', 'pr-25%2F..%2Fpr-26', 'pr-25%00', '%00', '__', 'PR-25', 'pr-99', '%3Cscript%3E', 'pr-25&preview=']) {
      for (const id of [VERSIONS, PREVIEWED, 'r1']) assert.equal(await read(id, `?preview=${name}`), 404, `${id} of "${name}"`);
    }
    assert.equal((await fetch(`${base}${path}/deploys/${PREVIEWED}/log?preview=pr-25`)).status, 401, 'logged out');
  }

  // A build that goes on: the text when it has changed, nothing when it has not.
  const follow = (tag) => fetch(`${base}/api/projects/shop/deploys/r7/log?preview=pr-25`, { headers: { cookie, 'if-none-match': tag } });
  const cookie = (await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' })).headers.get('set-cookie').split(';')[0];
  log('shop__pr-25', 'r7', 'one\n');
  const first = await follow('');
  assert.equal(await first.text(), 'one\n');
  assert.equal((await follow(first.headers.get('etag'))).status, 304);
});

test('a project whose only log is the one of a preview has the section Build logs', async () => {
  const has = async (list) => {
    write(good({}, { releases: [release(VERSIONS, { log: false })], previews: { missing: [], problem: null, list, past: [] } }));
    return (await (await start(dir)).json('/api/projects')).projects.find((p) => p.project === 'shop').has.logs;
  };
  assert.deepEqual([await has([]), await has([preview()]), await has([preview({ releases: [], building: { id: 'r7', since: 1 } })])], [false, true, true]);
});

test('the card of the previews: what is online, what is built, what failed and why', () => {
  const view = (list, more = {}) => previews.view({ project: shop({ previews: { missing: [], problem: null, past: [], list, ...more } }) }, PLACE);
  const failed = release('r8', { status: 'failed', commit: 'abcdef1', title: 'Gift cards' });
  Object.assign(state, { project: SITE, tab: 'deployments', item: '' });
  assert.equal(previews.view({ project: shop({ previews: null }) }, PLACE), '', 'none turned on: nothing');
  assert.equal(previews.view({ project: null }, PLACE), '');
  assert.match(view([]), /No preview right now/);
  assert.doesNotMatch(view([]), /password/);

  const online = view([preview()]);
  assert.match(online, /<h3>pr-25<\/h3>[^]*>online<[^]*New footer[^]*pull\/25"[^]*new-footer/);
  assert.match(online, /href="https:\/\/pr-25-shop\.example\.com" target="_blank" rel="noopener"/);
  assert.match(online, /asks for a password[^]*sites previews shop password<\/code>/);
  assert.doesNotMatch(online, /no value in previews|building|failed/);

  const built = view([preview({ building: { id: 'r7', since: Date.now(), title: 'Wider footer', commit: 'abcdef1' } })]);
  assert.match(built, /New footer[^]*Building a new version[^]*Wider footer/);
  assert.match(built, /href="#aaaaaaaaaaaa\/logs\/30d\/pr-25~r7"/);
  const first = view([preview({ status: 'stopped', current: null, releases: [], building: { id: 'r7', since: Date.now(), title: 'Wider footer' } })]);
  assert.doesNotMatch(first, /id="open-|not online yet|undefined|null/, 'nothing to open before the first version');

  const never = view([preview({ status: 'stopped', current: null, releases: [failed], alert: { kind: 'failed', commit: 'abcdef1', reason: 'No SMTP_URL.' } })]);
  assert.match(never, />failed<[^]*Gift cards[^]*The last build failed\.[^]*No SMTP_URL\.[^]*pr-25~r8"/);
  assert.doesNotMatch(never, /id="open-|still online/);
  assert.match(view([preview({ status: 'stopped', current: null, releases: [failed] })]), /The last build failed\./, 'without an alert too');
  const later = preview({ releases: [failed, ...preview().releases], alert: { kind: 'failed', commit: 'abcdef1', reason: 'x' } });
  assert.match(view([later]), /New footer[^]*still online/);
  assert.doesNotMatch(view([{ ...later, alert: { ...later.alert, broken: true } }]), /still online/);
  assert.match(view([preview({ status: 'down' })]), /not answering properly/);
  const old = view([preview({ current: 'r0', releases: [failed], alert: { kind: 'failed', commit: 'abcdef1', reason: 'x' } })]);
  assert.match(old, /<div>r0<\/div>[^]*still online/, 'the version it shows is older than the list');
  assert.doesNotMatch(old, /Gift cards/, 'a version that failed is not the one it shows');

  assert.match(view([], { missing: ['SMTP_URL', 'STRIPE_KEY'] }), /These variables have no value in previews:[^]*SMTP_URL[^]*STRIPE_KEY/);
  const none = view([], { problem: `Because ${HOSTILE}` });
  assert.match(none, /cannot have previews[^]*Because &lt;script&gt;/);
  assert.doesNotMatch(none, /No preview right now|<script/);

  const many = Array.from({ length: 8 }, (_, i) => preview({ name: `pr-${i}` }));
  assert.equal(view(many).split('<li').length - 1, 5);
  assert.match(view(many), /Show more \(3\)/);
});

test('the versions of previews: in the table, never "live", never to put back', () => {
  const same = release(VERSIONS, { title: 'Same id in a preview', commit: '1234567' });
  const project = shop({ previews: { missing: [], problem: null, list: [
    preview({ releases: [release('r2', { title: 'The one online', environment: 'preview' }), { ...same, environment: 'preview' }], current: 'r2' }),
    preview({ name: 'pr-26', status: 'down', current: 'r3', releases: [release('r3', { title: 'The one down', environment: 'preview' })] }),
  ], past: [{ name: 'pr-24', ...release('r4', { title: 'One that left', environment: 'preview', log: false }) }] } });
  state.versions = {};
  const html = releases.view({ deploys: { at: 1, project, requests: { allowed: ['redeploy', 'rollback'], last: null } } }, PLACE);
  const row = (title) => html.split('<tr').find((x) => x.includes(title)) ?? assert.fail(title);
  assert.equal(html.match(/>live</g).length, 1, 'production has one, and nothing else');
  assert.match(row('The one online'), />Preview<[^]*>online</);
  for (const title of ['Same id in a preview', 'The one down', 'One that left']) assert.match(row(title), />Preview</), assert.doesNotMatch(row(title), />online<|>live</, title);
  for (const title of ['The one online', 'Same id in a preview', 'The one down', 'One that left']) assert.doesNotMatch(row(title), /data-rollback/, title);
  assert.match(row('Same id in a preview'), /id="release-pr-25~20261222T104702" data-log="[^"]*\/pr-25~20261222T104702"/);
  assert.doesNotMatch(row('One that left'), /data-log/);
  const ids = [...html.matchAll(/ id="([^"]+)"/g)].map((m) => m[1]);
  assert.equal(new Set(ids).size, ids.length, 'each id once');
  assert.deepEqual(matching([{ preview: 'pr-26' }, { title: 'x' }], { find: 'PR-26' }).length, 1, 'found by the name of the preview');
});

test('the page of a log: which one is open, and what is said about it', () => {
  const list = [
    preview({ building: { id: 'r7', since: Date.now(), title: 'Wider footer' }, releases: [release(VERSIONS, { title: 'Same id' }), release('r1', { title: 'Older' }), release('r8', { status: 'failed', title: 'Gift cards', commit: 'abcdef1' })], current: VERSIONS, alert: { kind: 'failed', commit: 'abcdef1', reason: 'No SMTP_URL.' } }),
  ];
  const project = shop({ previews: { missing: [], problem: null, list, past: [{ name: 'pr-24', ...release('r4', { title: 'One that left', log: false }) }] } });
  const open = (item) => ((state.item = item), buildLog.view({ at: 1, project }, PLACE));
  assert.match(open(''), /Visitors see this version/, 'the newest one of production');
  assert.match(open(VERSIONS), /Visitors see this version/);
  assert.match(open(`pr-25~${VERSIONS}`), /Same id[^]*Preview pr-25[^]*The preview shows this version\.[^]*https:\/\/pr-25-shop\.example\.com/);
  assert.doesNotMatch(open(`pr-25~${VERSIONS}`), /Visitors|www\.shop\.test/);
  assert.match(open('pr-25~r1'), /shows another version now/);
  assert.match(open('pr-25~r8'), /did not get this version[^]*No SMTP_URL\.[^]*still online/);
  assert.match(open('pr-25~r7'), /data-release="pr-25~r7"/);
  assert.match(open('pr-25~r7'), /Building for/);
  assert.match(open('pr-24~r4'), /One that left[^]*This preview is gone/);
  assert.match(open('pr-9~r4'), /This preview is gone/);
  assert.match(open('pr-25~r99'), /No log for this version/);
  for (const item of ['pr-9~r4', 'pr-25~r99', 'pr-24~r4']) assert.doesNotMatch(open(item), /Visitors see/, 'not the log of production in its place');
  state.item = '';
});

test('hostile titles, reasons, names and links are shown as text', async () => {
  const site = { id: SITE, domain: 'shop.test', timezone: 'UTC' };
  state.sites = [site];
  write(good({ server: { name: HOSTILE } }, {
    domain: 'www.shop.test', status: 'online', repo: 'me/shop"><script>',
    alert: { kind: 'failed', commit: HOSTILE, reason: HOSTILE }, blocked: { since: 1, reason: HOSTILE },
    building: { since: Date.now() - 5000, commit: 'javascript:alert(1)', title: HOSTILE, pr: 3 },
    releases: [release('20261222T104702', { title: HOSTILE, commit: '"onmouseover="x' })],
    previews: { missing: [HOSTILE], problem: HOSTILE, past: [{ name: 'pr-1', ...release('r1', { title: HOSTILE, branch: HOSTILE, author: HOSTILE }) }], list: [
      preview({ branch: HOSTILE, domain: `x.test/${HOSTILE}`, releases: [release('20261222T113015', { title: HOSTILE, branch: HOSTILE, author: HOSTILE, commit: 'javascript:alert(1)' })], building: { id: 'r7', since: 1, title: HOSTILE, commit: HOSTILE } }),
      preview({ name: 'pr-2', status: 'stopped', current: null, releases: [], alert: { kind: 'failed', commit: HOSTILE, reason: HOSTILE } }), preview({ name: HOSTILE }),
    ] },
  }));
  const { json } = await start(dir);
  const d = await json(`/api/sites/${SITE}/deploys`);
  assert.equal(d.project.releases[0].title, HOSTILE, 'the server passes the text as it is');
  const all = (data) => BLOCKS.map((b) => b.view(data, site)).join('');
  assert.doesNotMatch(all(d), /<script|<img|"onmouseover|href="javascript/i);
  assert.match(all(d), /&lt;script&gt;/);
  assert.doesNotMatch(all(d), /github\.com/, 'no link from a repo that is not owner/repo');
  assert.ok(d.project.building);
  for (const item of ['pr-25~20261222T113015', 'pr-25~r7', 'pr-1~r1']) {
    state.item = item;
    assert.doesNotMatch(buildLog.view(d, site), /<script|<img|"onmouseover|href="javascript/i, item);
  }
  state.item = '';

  // The first page and the server page show the same text.
  const list = await json('/api/projects');
  for (const page of [home, serverTab]) {
    const html = renderBlocks(page.blocks, list, null);
    assert.doesNotMatch(html, /<script|<img|"onmouseover|href="javascript|github\.com/i, page.key);
    assert.match(html, /&lt;script&gt;/, page.key);
  }

  for (const domain of ['evil.test/"><script>', 'evil.test/path', 'user@evil.test', 'javascript:alert(1)']) assert.doesNotMatch(domainLink(domain), /<|href/, domain);

  write(good());
  const html = all(await json(`/api/sites/${SITE}/deploys`));
  assert.match(html, /href="https:\/\/github\.com\/me\/shop\/commit\/1f2e3d4"/);
  assert.match(html, /href="https:\/\/github\.com\/me\/shop\/pull\/24"/);
  assert.match(renderBlocks(home.blocks, await json('/api/projects'), null), /href="https:\/\/www\.shop\.test"/);
});

test('"the old version still serves visitors" is said only when it is true', () => {
  const site = { id: SITE, domain: 'shop.test', timezone: 'UTC' };
  const view = (more) => production.view({ at: 1, project: shop({ alert: { kind: 'failed', commit: 'abcdef1', reason: 'x' }, ...more }) }, site);
  assert.match(view({}), /still serves visitors/);
  assert.doesNotMatch(view({ status: 'down' }), /still serves visitors/);
  assert.doesNotMatch(view({ current: null, releases: [] }), /still serves visitors/);
  const broken = view({ alert: { kind: 'failed', commit: 'abcdef1', reason: 'x', broken: true } });
  assert.doesNotMatch(broken, /still serves visitors/);
  assert.match(broken, /The site does not work/);
});

test('why merges no longer arrive is said, from the server to the page', async () => {
  const site = { id: SITE, domain: 'shop.test', timezone: 'UTC' };
  write(good({}, { auto: false, blocked: { since: Date.now() - 3 * 3_600_000, reason: HOSTILE, more: 'x' } }));
  const { json } = await start(dir);
  const d = await json(`/api/sites/${SITE}/deploys`);
  assert.deepEqual(Object.keys(d.project.blocked), ['since', 'reason']);
  const html = production.view(d, site);
  assert.match(html, /no longer arrive\. It started 3/);
  assert.match(html, /&lt;script&gt;/);
  assert.doesNotMatch(html, /<script|do not start a deployment yet/);
  write(good({}, { auto: false }));
  assert.match(production.view(await json(`/api/sites/${SITE}/deploys`), site), /do not start a deployment yet/, 'a pause, or not connected');
});

test('log lines that look like errors', () => {
  for (const line of ['Error: boom', 'TypeError: x is not a function', 'npm ERR! code 1', '[ERROR] no', 'Failed to compile.', 'Module not found: x', 'process exited with code 1', '2 errors']) assert.ok(looksLikeError(line), line);
  for (const line of ['found 0 errors', 'Compiled without errors', '10 pages', '├ ○ /_error', 'app/error.tsx', 'search for "<img src=x onerror=alert(1)>"']) assert.ok(!looksLikeError(line), line);
});

test('the demo data follows the contract', async () => {
  const demo = join(root, 'demo');
  demoDeploys(demo);
  const { get, json } = await start(demo);
  const d = await json('/api/projects');
  assert.equal(d.stale, false);
  assert.deepEqual(d.projects.filter((p) => p.project).map((p) => [p.project, p.status, !!p.building, p.alert?.kind ?? null]).sort(), [
    ['api', 'down', false, null], ['docs', 'online', false, 'refused'], ['garden-shop', 'online', false, 'failed'], ['journal', 'online', true, null], ['sandbox', 'stopped', false, null],
  ]);
  const shop = (await json('/api/projects/garden-shop/deploys')).project;
  for (const r of shop.releases.filter((r) => r.log)) assert.equal((await get(`/api/projects/garden-shop/deploys/${r.id}/log`)).status, 200, r.id);
  assert.ok((await json('/api/projects/journal/deploys')).project.building.id);

  const of = async (name) => (await json(`/api/projects/${name}/deploys`)).project.previews;
  const demoShop = await of('garden-shop');
  assert.deepEqual(demoShop.list.map((v) => [v.name, v.status, !!v.building, v.alert?.kind ?? null]), [['dev', 'online', true, null], ['pr-61', 'online', false, null], ['pr-60', 'stopped', false, 'failed']]);
  assert.ok(demoShop.missing.length && demoShop.past.length && demoShop.list.every((v) => v.domain));
  for (const v of demoShop.list) for (const id of [...v.releases.map((r) => r.id), ...(v.building ? [v.building.id] : [])]) assert.equal((await get(`/api/projects/garden-shop/deploys/${id}/log?preview=${v.name}`)).status, 200, `${v.name} ${id}`);
  assert.deepEqual([(await of('journal')).list, typeof (await of('api')).problem, await of('docs'), await of('sandbox')], [[], 'string', null, null]);
});
