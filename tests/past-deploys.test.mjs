// The deployments another host made before this server: read from an export of Vercel, kept in the database, listed after the
// ones of this server, with filters.
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { openDb } from '../lib/db.mjs';
import { importDeploys, pastDeploys } from '../lib/past-deploys.mjs';
import { vercelDeploys } from '../lib/import/vercel.mjs';
import { matching, releases } from '../public/ui/blocks/deploys.js';
import { state } from '../public/ui/kit.js';

const SITE = 'a1b2c3d4e5f6', AT = Date.UTC(2026, 10, 3, 9);
const HOSTILE = '<img src=x onerror=alert(1)>';
const root = mkdtempSync(join(tmpdir(), 'ghza-past-'));
after(() => rmSync(root, { recursive: true }));
const addSite = (db) => db.run("INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES (?, 'Shop', 'shop.test', 'UTC', '{}', 0)", SITE);

const deployment = (uid, more = {}, meta = {}) => ({
  uid, state: 'READY', target: 'production', created: AT, buildingAt: AT + 1000, ready: AT + 51_000, creator: { username: 'ann' },
  meta: { githubCommitRef: 'main', githubCommitSha: '1f2e3d4c5b6a79880123456789abcdef01234567', githubCommitMessage: 'New cart (#24)\n\nlong text', githubCommitAuthorLogin: 'ben', ...meta }, ...more,
});

test('a deployment of Vercel, in the words of this server', () => {
  const [live, merged, preview, canceled, blocked, bare, gitlab] = vercelDeploys([
    deployment('d1'),
    deployment('d2', {}, { githubCommitMessage: 'Merge pull request #61 from me/dev\n\nLeave the old host' }),
    deployment('d3', { target: null }, { githubCommitRef: 'dev', githubCommitMessage: 'Try a cart', githubPrId: '25' }),
    deployment('d4', { state: 'CANCELED', target: null, buildingAt: null, ready: AT }),
    deployment('d5', { state: 'BLOCKED', target: null }),
    { uid: 'd6', state: 'ERROR', created: AT },
    deployment('d7', { target: 'staging', meta: { gitlabCommitRef: 'next', gitlabCommitAuthorName: 'Cy' } }),
  ]);
  assert.deepEqual(live, { id: 'd1', at: AT, status: 'ready', seconds: 50, environment: 'production', branch: 'main', commit: '1f2e3d4', title: 'New cart (#24)', pr: 24, author: 'ben' });
  assert.deepEqual([merged.title, merged.pr], ['Leave the old host', 61]);
  assert.deepEqual([preview.environment, preview.branch, preview.pr], ['preview', 'dev', 25]);
  assert.deepEqual([canceled.status, canceled.seconds, blocked.status, blocked.seconds], ['canceled', null, 'blocked', null], 'nothing was built');
  assert.deepEqual(bare, { id: 'd6', at: AT, status: 'failed', seconds: null, environment: 'preview', branch: null, commit: null, title: null, pr: null, author: null }, 'unknown is null');
  assert.deepEqual([gitlab.environment, gitlab.branch, gitlab.author], ['preview', 'next', 'Cy']);
  assert.deepEqual(vercelDeploys([null, {}, { uid: 'x' }, deployment('d8', { state: 'BUILDING' })]), [], 'broken, or not over');
});

test('import: a second one replaces the first, newest first, and the command takes a folder without visits', () => {
  const file = join(root, 'a.db'), folder = join(root, 'export');
  mkdirSync(folder);
  let db = openDb(file);
  addSite(db);
  importDeploys(db, SITE, 'vercel', vercelDeploys([deployment('gone')]));
  db.close();
  writeFileSync(join(folder, 'deployments.json'), JSON.stringify([deployment('d1'), deployment('d2', { created: AT + 5 })]));
  const run = () => execFileSync(process.execPath, ['scripts/vercel.mjs', 'import', folder, SITE, file], { encoding: 'utf8', stdio: 'pipe' });
  assert.match(run(), /2 deployments imported for shop\.test/);
  run();
  db = openDb(file);
  assert.deepEqual(pastDeploys(db, SITE).map((r) => [r.id, r.origin, r.log]), [['d2', 'vercel', false], ['d1', 'vercel', false]]);
  assert.deepEqual(pastDeploys(db, 'bbbbbbbbbbbb'), []);
  db.close();
});

test('the address of the past deployments: with a session, for a site, and only on a server with deployments', async (t) => {
  for (const deploysDir of ['', root]) {
    const app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', deploysDir });
    t.after(() => app.server.close());
    addSite(app.db);
    await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
    const base = `http://127.0.0.1:${app.server.address().port}`, path = `${base}/api/sites/${SITE}/deploys/past`;
    const cookie = (await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' })).headers.get('set-cookie').split(';')[0];
    const has = async () => (await (await fetch(`${base}/api/projects`, { headers: { cookie } })).json()).projects[0].has;
    writeFileSync(join(root, 'state.json'), JSON.stringify({ version: 2, at: Date.now(), server: null, projects: [] }));
    assert.equal((await has()).versions, false, 'nothing to list');
    importDeploys(app.db, SITE, 'vercel', vercelDeploys([deployment('d1')]));
    const on = !!deploysDir, { versions, deploys } = await has();
    assert.deepEqual([versions, deploys], [on, false], 'the list of versions, without a project on this server');
    assert.equal((await fetch(path)).status, 401);
    const res = await fetch(path, { headers: { cookie } });
    assert.equal(res.status, on ? 200 : 404);
    if (on) assert.deepEqual((await res.json()).releases.map((r) => [r.id, r.branch]), [['d1', 'main']]);
  }
});

test('the list: both hosts, newest first; the filters; canceled ones only when they are asked for', () => {
  const site = { id: SITE, domain: 'shop.test', timezone: 'UTC' };
  const mine = { id: '20261222T104702', at: AT + 9e6, status: 'ready', seconds: 73, environment: 'production', commit: '1f2e3d4', title: 'Here now', pr: 30, branch: 'main', author: 'ann', log: true };
  const past = vercelDeploys([deployment('d1'), deployment('d2', { target: null }, { githubCommitRef: 'dev', githubCommitMessage: HOSTILE, githubCommitAuthorLogin: HOSTILE }), deployment('d3', { state: 'CANCELED', target: null })]).map((r) => ({ ...r, origin: 'vercel', log: false }));
  const all = {
    deploys: { at: 1, requests: { allowed: ['redeploy', 'rollback'], last: null }, project: { name: 'shop', repo: 'me/shop', current: mine.id, building: null, releases: [mine] } },
    past: { releases: past },
  };
  Object.assign(state, { project: SITE, versions: {}, shown: 0 });
  const html = releases.view(all, site);
  assert.ok(html.indexOf('Here now') < html.indexOf('New cart'));
  assert.doesNotMatch(html, /<img|data-rollback="d/, 'data is text, and nothing of another host can be put back');
  assert.match(html, /Until November 3, 2026, the deployments were made by Vercel/);
  assert.equal(html.match(/<tr /g).length, 1 + 2, 'the canceled one is left out');
  for (const id of ['branch', 'environment', 'status']) assert.match(html, new RegExp(`data-picker="versions-${id}"`));

  const rows = [mine, ...past], ids = (w) => matching(rows, { find: '', branch: '', environment: '', status: '', ...w }).map((r) => r.id);
  assert.deepEqual(ids({ branch: 'dev' }), ['d2']);
  assert.deepEqual(ids({ environment: 'production' }), [mine.id, 'd1']);
  assert.deepEqual(ids({ status: 'canceled' }), ['d3']);
  assert.deepEqual(ids({ find: ' #24 ' }), ['d1']);
  assert.deepEqual(ids({ find: 'DEV' }), ['d2']);

  state.versions = { of: SITE, find: 'nothing like it', branch: '', environment: '', status: '' };
  assert.match(releases.view(all, site), /No version matches/);
  state.project = 'another';
  assert.doesNotMatch(releases.view(all, site), /No version matches/, 'the filters are those of one project');

  // A site this server does not deploy: only the past.
  const only = releases.view({ deploys: { at: 1, project: null, requests: { allowed: [], last: null } }, past: all.past }, site);
  assert.match(only, /New cart/);
  assert.doesNotMatch(only, /data-redeploy|github\.com/);
  assert.equal(releases.view({ deploys: { at: 1, project: null }, past: { releases: [] } }, site), '');
});
