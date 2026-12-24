// The pages that ask something of the server: which buttons show and when, what is said of a request, and hostile text in
// what comes from GitHub and the engine. The clicks are in requests.browser.mjs.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { state } from '../public/ui/kit.js';
import { building, production, recent, releases } from '../public/ui/blocks/deploys.js';
import { buildLog, logPace } from '../public/ui/blocks/build-log.js';
import { pace } from '../public/ui/blocks/actions.js';
import { steps } from '../public/ui/blocks/steps.js';
import { answer, answerPace, chooseRepo, nameFor } from '../public/ui/blocks/import.js';
import { parseAddress } from '../public/ui/address.js';

const HOSTILE = '<script>alert(1)</script><img src=x onerror=alert(2)>';
const site = { id: 'aaaaaaaaaaaa', domain: 'www.example.com', timezone: 'UTC' };
const release = (id, more = {}) => ({ id, at: Date.now() - 60_000, status: 'ready', seconds: 72, commit: `abcdef${id.slice(1)}`, title: `Version ${id}`, pr: null, log: true, ...more });
const project = (more = {}) => ({ name: 'shop', domain: 'www.example.com', status: 'online', repo: 'me/shop', branch: 'main', auto: true, blocked: null, current: 'r3', building: null, alert: null, env: { runtime: [], build: [] }, releases: [release('r4', { status: 'failed' }), release('r3'), release('r2'), release('r1')], ...more });
const ALL = ['new', 'redeploy', 'rollback'];
const deploys = (more = {}, last = null, allowed = ALL) => ({ at: Date.now(), stale: false, project: project(more), requests: { allowed, last } });
const asked = (status, more = {}) => ({ id: 'a'.repeat(32), kind: 'rollback', project: 'shop', at: Date.now() - 2000, by: 'octocat', status, message: null, ...more });
const rollbacks = (d) => [...releases.view({ deploys: d }, site).matchAll(/data-rollback="(\w+)"/g)].map((m) => m[1]);

beforeEach(() => Object.assign(state, { home: { projects: [] }, project: site.id, tab: 'deployments', period: '30d', item: '', repo: '', request: '', shown: 0 }));

test('no button without the right, for a project that never ran, or in the other tables', () => {
  assert.match(releases.view({ deploys: deploys() }, site), /data-redeploy/);
  assert.match(production.view(deploys(), site), /data-redeploy/);
  assert.doesNotMatch(recent.view(deploys(), site), /data-rollback/);
  for (const d of [deploys({}, null, []), { ...deploys(), requests: undefined }, deploys({ current: null, releases: [] })]) {
    const html = releases.view({ deploys: d }, site) + production.view(d, site) + building.view(d, site);
    assert.doesNotMatch(html, /data-redeploy|data-rollback/);
  }
  assert.doesNotMatch(releases.view({ deploys: deploys({}, null, ['redeploy']) }, site), /data-rollback/);
  assert.doesNotMatch(releases.view({ deploys: deploys({}, null, ['rollback']) }, site), /data-redeploy/);
});

test('roll back: on the versions that went live before, not on the one that is live, whatever put it there', () => {
  assert.deepEqual(rollbacks(deploys()), ['r2', 'r1']);
  // r5 put r2 back: r3 is offered again, r2 is what visitors see.
  const back = release('r5', { status: 'restored', commit: 'abcdef2', log: false });
  assert.deepEqual(rollbacks(deploys({ current: 'r5', releases: [back, ...project().releases] })), ['r3', 'r1']);
});

test('while something goes on, the buttons wait and the page is read often', () => {
  const running = deploys({ building: { id: 'r5', since: Date.now() - 5000, commit: 'abcdef5', title: 'x', pr: null } });
  for (const d of [running, deploys({}, asked('waiting')), deploys({}, asked('running'))]) {
    const html = releases.view({ deploys: d }, site);
    assert.equal([...html.matchAll(/data-(?:redeploy|rollback)/g)].length, 3);
    assert.equal([...html.matchAll(/ disabled /g)].length, 3);
    assert.ok(pace(d) <= 4000);
  }
  assert.equal(pace(deploys({}, asked('done'))), 30_000);
  assert.match(building.view(running, site), new RegExp(`href="#${site.id}/logs/30d/r5"`), 'the way to the log');
  assert.doesNotMatch(building.view(deploys({ building: { ...running.project.building, id: null } }), site), /href="#/, 'an engine that gives no id');
});

test('what is said of a request, until it is old', () => {
  const said = (r, more) => building.view(deploys(more, r), site);
  assert.match(said(asked('waiting')), /Rollback asked.*by octocat[^]*Waiting for the server/);
  assert.match(said(asked('waiting', { at: Date.now() - 90_000 })), /longer than usual/);
  assert.match(said(asked('running')), /being put back/);
  assert.match(said(asked('done')), /note green[^]*Rolled back/);
  assert.match(said(asked('refused', { message: 'r1 is no longer kept.' })), /refused to roll back[^]*r1 is no longer kept\./);
  assert.match(said(asked('failed', { message: HOSTILE })), /note red[^]*&lt;script&gt;/);
  assert.doesNotMatch(said(asked('failed', { message: HOSTILE, by: HOSTILE })), /<script|<img/);
  assert.equal(said(asked('done', { at: Date.now() - 16 * 60_000 })), '');
  assert.equal(said(asked('done', { kind: 'new' })), '', 'its own page says it');
  const alert = { kind: 'failed', commit: 'abcdef4', reason: 'Type error', broken: false };
  const once = said(asked('failed', { kind: 'redeploy', message: 'Type error' }), { alert });
  assert.equal([...once.matchAll(/Type error/g)].length, 1, 'the alert says it already');
});

test('a project that was never started says what is left to do, on a server that takes requests', () => {
  const d = deploys({ current: null, status: 'stopped', releases: [] });
  const html = production.view(d, site);
  for (const text of ['www.example.com', 'sudo sites env shop edit', 'sudo sites start shop']) assert.ok(html.includes(`<code>${text}</code>`), text);
  assert.doesNotMatch(production.view({ ...d, requests: { allowed: [], last: null } }, site), /sudo/, 'another tool may write the folder');
  const failed = production.view(deploys({ current: null, status: 'stopped', releases: [release('r1', { status: 'failed' })] }), site);
  assert.match(failed, /The last deployment failed\.[^]*Open the log[^]*sudo sites start shop/);
});

test('hostile text in what is copied stays text', () => {
  const bad = `"><img src=x onerror=alert(1)>'`;
  const html = steps({ project: bad, domains: [bad] });
  assert.doesNotMatch(html, /<img|=""?>/);
  assert.equal([...html.matchAll(/<code>&quot;&gt;&lt;img|&quot;&gt;&lt;img src=x onerror=alert\(1\)&gt;/g)].length >= 6, true, 'three texts, each shown and read aloud');
});

test('the log of a build: live, then how it ended and why', () => {
  const going = { id: 'r5', since: Date.now() - 65_000, commit: 'abcdef5', title: HOSTILE, pr: null };
  const live = deploys({ building: going });
  const html = buildLog.view(live, site);
  assert.match(html, /Building for <span[^>]*>1 min 05 s/);
  assert.match(html, /data-release="r5"/, 'the newest, without asking');
  assert.doesNotMatch(html, /<script|<img/);
  assert.equal(logPace(live), 2000);
  state.item = 'r3';
  assert.match(buildLog.view(live, site), /data-release="r3"/, 'another version stays open meanwhile');
  assert.equal(logPace(live), 0);

  state.item = 'r5';
  const end = (status, more = {}) => buildLog.view(deploys({ releases: [release('r5', { status }), ...project().releases], ...more }), site);
  assert.match(end('ready', { current: 'r5' }), /note deploy-note green[^]*Ready in 1 min 12 s[^]*href="https:\/\/www\.example\.com"/);
  const alert = { kind: 'failed', commit: 'abcdef5', reason: HOSTILE, broken: false };
  assert.match(end('failed', { alert }), /Failed after 1 min 12 s[^]*&lt;script&gt;[^]*still serves visitors/);
  assert.doesNotMatch(end('failed', { alert }), /<script|<img/);
  assert.match(end('failed'), /The log below says why/, 'no reason was given');
  assert.doesNotMatch(end('failed', { alert: { ...alert, broken: true } }), /still serves visitors/);
  state.item = 'r2';
  assert.match(end('ready'), /Another version is live now/);
  assert.equal(logPace({ at: null, project: null }), 4000);
});

test('the repos: the ones to deploy first, an old list, no app, hostile names', () => {
  const repo = (name, more) => ({ name, branch: 'main', private: true, project: null, ...more });
  const view = (more) => chooseRepo.view({ at: Date.now() - 60_000, install: 'https://github.com/apps/x/installations/new', repos: [repo('me/shop', { project: 'shop' }), repo('me/blog')], ...more });
  const html = view();
  assert.ok(html.indexOf('me/blog') < html.indexOf('me/shop'));
  assert.match(html, /href="#import\/me\/blog"[^]*deployed as shop[^]*href="https:\/\/github\.com\/apps\/x\/installations\/new"/);
  assert.doesNotMatch(html, /This list is old/);
  assert.match(view({ at: Date.now() - 2 * 3_600_000 }), /This list is old/);
  assert.match(view({ repos: [] }), /reads no repo yet/);
  assert.match(view({ repos: null, at: null, install: null }), /not connected to GitHub yet/);
  assert.doesNotMatch(view({ install: null }), /github\.com/);
  assert.doesNotMatch(view({ repos: [repo('me/x', { branch: HOSTILE, project: HOSTILE })] }), /<script|<img/);

  state.repo = 'me/blog';
  assert.match(view(), /name="project" value="blog"[^]*name="branch" value="main"[^]*name="domain" value=""/);
  state.repo = 'me/other';
  assert.match(view(), /cannot read me\/other/);
});

test('a name and an address for a new project', () => {
  assert.equal(nameFor('me/My_Shop.js'), 'my-shop-js');
  assert.equal(nameFor('me/shop', ['shop', 'shop-2']), 'shop-3');
  assert.equal(nameFor('me/---'), 'site');
  const long = nameFor(`me/${'long-name-'.repeat(9)}`, ['x']);
  assert.match(long, /^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])$/);
  assert.deepEqual(parseAddress('#import'), { view: 'import' });
  assert.deepEqual(parseAddress('#import/me/shop.js'), { view: 'import', repo: 'me/shop.js' });
  assert.deepEqual(parseAddress(`#import/${'a'.repeat(32)}`), { view: 'import', request: 'a'.repeat(32) });
  for (const wrong of ['#import/me', '#import/me/%3Cscript%3E', '#import/../x', `#import/${'A'.repeat(32)}`]) assert.deepEqual(parseAddress(wrong), { view: 'import' }, wrong);
});

test('the answer to a new project, from the wait to the site online', () => {
  const view = (status, more = {}, p = null) => answer.view({ request: asked(status, { kind: 'new', domain: 'www.example.com', aliases: ['example.com'], ...more }), project: p });
  assert.match(view('waiting'), /Waiting for the server/);
  assert.match(view('running'), /is preparing the project/);
  const refused = view('refused', { message: HOSTILE, project: 'shop' });
  assert.match(refused, /The server refused\.[^]*&lt;script&gt;[^]*href="#import"/);
  assert.doesNotMatch(refused, /<script|<img/);
  const idle = project({ current: null, status: 'stopped', releases: [] });
  const done = view('done', {}, idle);
  for (const text of ['www.example.com', 'example.com', 'sudo sites env shop edit', 'sudo sites start shop']) assert.ok(done.includes(`<code>${text}</code>`), text);
  assert.match(view('done', { domain: undefined, aliases: undefined }, idle), /<code>www\.example\.com<\/code>/, 'the dashboard was started again: from the project');
  assert.match(view('done', {}, { ...idle, building: { id: 'r1', since: 1, commit: null, title: null, pr: null } }), /being built[^]*href="#@shop\/logs\/30d\/r1"/);
  assert.match(view('done', {}, project()), /shop is online/);
  const wait = (status, p) => answerPace({ request: asked(status), project: p });
  assert.deepEqual([wait('waiting'), wait('done', idle), wait('done', project()), wait('refused')], [1500, 4000, 0, 0]);
});
