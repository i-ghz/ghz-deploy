// "Continue with GitHub" against a made-up GitHub: who gets in, who does not, and what an attacker could try.
import { test } from 'node:test';
import { spawn } from 'node:child_process';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { createApp } from '../server.mjs';
import { openDb } from '../lib/db.mjs';
import { sessions } from '../lib/auth.mjs';

const listen = (server) => new Promise((r) => server.listen(0, '127.0.0.1', () => r(`http://127.0.0.1:${server.address().port}`)));
const cookieOf = (res, name) => res.headers.getSetCookie().find((c) => c.startsWith(`${name}=`) && !c.startsWith(`${name}=;`));
const pair = (cookie) => cookie.split(';')[0];

/** A GitHub where `profile` is the account of the person, and a dashboard that asks it. */
async function start(t, { users = 'octocat', profile = { id: 583231, login: 'octocat' }, password = '', secret = 'secret', clientSecret = 'cs', broken = false, database = ':memory:' } = {}) {
  const seen = { calls: 0, codes: new Map(), profile };
  const hub = createServer(async (req, res) => {
    seen.calls++;
    const json = (status, body) => (res.writeHead(status, { 'content-type': 'application/json' }), res.end(JSON.stringify(body)));
    if (broken) return json(500, {});
    if (req.url === '/user') return req.headers.authorization === 'Bearer tok' ? json(200, seen.profile) : json(401, {});
    let text = '';
    for await (const c of req) text += c;
    const form = Object.fromEntries(new URLSearchParams(text));
    const challenge = seen.codes.get(form.code);
    seen.codes.delete(form.code); // a code works once
    const good = challenge && form.client_secret === 'cs' && createHash('sha256').update(form.code_verifier).digest('base64url') === challenge;
    json(200, good ? { access_token: 'tok' } : { error: 'bad_verification_code' });
  });
  const web = await listen(hub);
  const app = createApp({ customizeFile: '', database, password, secret, github: { clientId: 'cid', clientSecret, users, web, api: web } });
  const base = await listen(app.server);
  t.after(() => { for (const s of [hub, app.server]) s.closeAllConnections(), s.close(); });
  const get = (path, cookie = '', headers = {}) => fetch(base + path, { redirect: 'manual', headers: { cookie, ...headers } });
  /** Leave for GitHub, and accept there: the code and the state GitHub gives back. */
  const accept = async () => {
    const res = await get('/api/login/github');
    const url = new URL(res.headers.get('location'));
    seen.codes.set('code1', url.searchParams.get('code_challenge'));
    return { res, url, trip: pair(cookieOf(res, 'ghza_github')), state: url.searchParams.get('state') };
  };
  const back = ({ trip, state }, code = 'code1') => get(`/api/login/github/callback?code=${code}&state=${state}`, trip);
  const loggedIn = async (cookie) => (await (await get('/api/me', cookie)).json()).loggedIn;
  return { seen, web, base, get, accept, back, loggedIn };
}
const quiet = (t) => ['warn', 'error'].forEach((m) => t.mock.method(console, m, () => {}));

test('an allowed account gets in, with no permission asked and nothing secret in the address', async (t) => {
  const s = await start(t);
  const trip = await s.accept();
  assert.equal(trip.res.status, 302);
  assert.equal(trip.url.origin + trip.url.pathname, `${s.web}/login/oauth/authorize`);
  assert.deepEqual([...trip.url.searchParams.keys()].sort(), ['allow_signup', 'client_id', 'code_challenge', 'code_challenge_method', 'state']);
  assert.match(cookieOf(trip.res, 'ghza_github'), /; Path=\/api\/login\/github; HttpOnly; SameSite=Lax; Max-Age=600$/);
  assert.ok(!trip.url.href.includes(trip.trip.split('.')[1]), 'the verifier stays in the cookie');

  const res = await s.back(trip);
  assert.equal(res.headers.get('location'), '/');
  const session = cookieOf(res, 'ghza_session');
  assert.match(session, /; Path=\/; HttpOnly; SameSite=Lax; Max-Age=2592000$/);
  assert.ok(await s.loggedIn(pair(session)));
  assert.equal((await s.get('/api/sites', pair(session))).status, 200);
  assert.ok(res.headers.getSetCookie().some((c) => c.startsWith('ghza_github=;')), 'the trip is over');

  // As a browser sends it: the way back starts on GitHub's pages, and this is the one address that another site may lead to.
  const real = await s.accept();
  const home = await s.get(`/api/login/github/callback?code=code1&state=${real.state}`, real.trip, { 'sec-fetch-site': 'cross-site', 'sec-fetch-mode': 'navigate' });
  assert.equal(home.headers.get('location'), '/');
  assert.ok(await s.loggedIn(pair(cookieOf(home, 'ghza_session'))));

  // Over HTTPS, both cookies are Secure.
  const https = await s.get('/api/login/github', '', { 'x-forwarded-proto': 'https' });
  assert.match(cookieOf(https, 'ghza_github'), /; Secure$/);
});

test('accounts are recognized by number or by name, and never one for the other', async (t) => {
  quiet(t);
  const cases = [
    ['583231', { id: 583231, login: 'renamed' }, true],
    ['OctoCat', { id: 1, login: 'octocat' }, true],
    ['someone, octocat other', { id: 1, login: 'octocat' }, true],
    ['583231', { id: 7, login: '583231' }, false], // a user name made of the digits of an allowed number
    ['octocat', { id: 1, login: 'octocat2' }, false],
    ['octocat', { id: 1, login: 'octo' }, false],
  ];
  await Promise.all(cases.map(async ([users, profile, allowed]) => {
    const s = await start(t, { users, profile });
    const res = await s.back(await s.accept());
    assert.equal(res.headers.get('location'), allowed ? '/' : '/?login=refused', `${users} / ${profile.login}`);
    assert.equal(!!cookieOf(res, 'ghza_session'), allowed);
  }));
});

test('a return that this browser did not start is refused before GitHub is asked', async (t) => {
  quiet(t);
  const s = await start(t);
  const trip = await s.accept();
  const other = await s.accept();
  const tries = [
    s.back({ trip: '', state: trip.state }), // no cookie: a link sent by someone else
    s.back({ trip: trip.trip, state: other.state }), // the state of another trip
    s.back({ trip: trip.trip, state: '' }),
    s.back({ trip: 'ghza_github=.', state: '' }),
    s.get(`/api/login/github/callback?state=${trip.state}`, trip.trip), // no code: the person said no at GitHub
  ];
  for (const res of await Promise.all(tries)) {
    assert.equal(res.headers.get('location'), '/?login=failed');
    assert.equal(cookieOf(res, 'ghza_session'), undefined);
  }
  assert.equal(s.seen.calls, 0);
});

test('a stolen code, a code used twice, a GitHub that is down: nobody gets in', async (t) => {
  quiet(t);
  const s = await start(t);
  const victim = await s.accept(); // code1 now belongs to this trip
  const thief = await s.get('/api/login/github');
  const own = { trip: pair(cookieOf(thief, 'ghza_github')), state: new URL(thief.headers.get('location')).searchParams.get('state') };
  assert.equal((await s.back(own)).headers.get('location'), '/?login=failed'); // PKCE: the code of another trip
  assert.equal((await s.back(victim)).headers.get('location'), '/?login=failed'); // that code is spent
  const down = await start(t, { broken: true });
  const res = await down.back(await down.accept());
  assert.equal(res.headers.get('location'), '/?login=failed');
  assert.equal(cookieOf(res, 'ghza_session'), undefined);
});

test('profiles that could forge a session are refused', async (t) => {
  quiet(t);
  const far = Date.now() + 1e12;
  for (const profile of [{ id: 1, login: `octocat.${far}` }, { id: 1, login: 'x:octocat' }, { id: '583231', login: 'octocat' }, { login: 'octocat' }, {}]) {
    const s = await start(t, { profile });
    assert.equal((await s.back(await s.accept())).headers.get('location'), '/?login=failed', JSON.stringify(profile));
  }
});

test('taking an account or the password away ends its sessions', async (t) => {
  quiet(t);
  const a = await start(t, { password: 'pw' });
  const byGithub = pair(cookieOf(await a.back(await a.accept()), 'ghza_session'));
  const res = await fetch(`${a.base}/api/login`, { method: 'POST', body: '{"password":"pw"}' });
  const byPassword = pair(cookieOf(res, 'ghza_session'));
  assert.deepEqual([await a.loggedIn(byGithub), await a.loggedIn(byPassword)], [true, true]);

  const b = await start(t, { users: 'someone-else' }); // same secret; no octocat, no password
  assert.deepEqual([await b.loggedIn(byGithub), await b.loggedIn(byPassword)], [false, false]);
  assert.equal((await fetch(`${b.base}/api/login`, { method: 'POST', body: '{"password":""}' })).status, 500);
  // A cookie that is not one, and a session changed by hand.
  for (const broken of ['ghza_session=%', 'ghza_session=admin', 'ghza_session=.']) assert.equal((await a.get('/api/sites', broken)).status, 401, broken);
  assert.equal(await a.loggedIn(byGithub.replace('octocat', 'octocaT')), false);
});

test('logging out ends the session on the server: a copy of the cookie opens nothing, and the other sessions stay', async (t) => {
  const s = await start(t, { password: 'pw' });
  const enter = async () => pair(cookieOf(await fetch(`${s.base}/api/login`, { method: 'POST', body: '{"password":"pw"}' }), 'ghza_session'));
  const leave = (cookie) => fetch(`${s.base}/api/logout`, { method: 'POST', headers: { cookie } });
  const [laptop, phone, github] = [await enter(), await enter(), pair(cookieOf(await s.back(await s.accept()), 'ghza_session'))];
  const res = await leave(laptop);
  assert.equal(res.status, 200);
  assert.match(res.headers.get('set-cookie'), /^ghza_session=;.*Max-Age=0/);
  assert.equal((await s.get('/api/sites', laptop)).status, 401);
  assert.deepEqual([await s.loggedIn(laptop), await s.loggedIn(phone), await s.loggedIn(github)], [false, true, true]);
  await leave(github);
  assert.deepEqual([await s.loggedIn(phone), await s.loggedIn(github)], [true, false]);
  for (const cookie of [laptop, '', 'ghza_session=%', 'ghza_session=x.y']) assert.equal((await leave(cookie)).status, 200, 'twice, or without a session');
  assert.ok(await s.loggedIn(await enter()), 'and the door is still open');
});

test('a cookie that another host of the domain sets under the same name does not hide the real one', async (t) => {
  // shop.example.com can set a cookie for example.com. The browser sends the one with the longest path first.
  const s = await start(t, { password: 'pw' });
  const enter = async () => pair(cookieOf(await fetch(`${s.base}/api/login`, { method: 'POST', body: '{"password":"pw"}' }), 'ghza_session'));
  const session = await enter(), ended = await enter();
  await fetch(`${s.base}/api/logout`, { method: 'POST', headers: { cookie: ended } });
  for (const planted of ['ghza_session=x', 'ghza_session=%', 'ghza_session=a.b.c', ended]) {
    for (const cookie of [`${planted}; ${session}`, `${session}; ${planted}`]) assert.ok(await s.loggedIn(cookie), cookie);
  }
  const trip = await s.accept();
  const res = await s.back({ ...trip, trip: `ghza_github=${'A'.repeat(43)}.${'B'.repeat(43)}; ${trip.trip}` });
  assert.equal(res.headers.get('location'), '/', 'the trip to GitHub too');
  await fetch(`${s.base}/api/logout`, { method: 'POST', headers: { cookie: `ghza_session=x; ${session}` } });
  assert.equal(await s.loggedIn(session), false, 'and logging out ends the real session');
});

test('a page of another host reads nothing with the cookie of the browser, not even whether something exists', async (t) => {
  const s = await start(t, { password: 'pw' });
  const session = pair(cookieOf(await fetch(`${s.base}/api/login`, { method: 'POST', body: '{"password":"pw"}' }), 'ghza_session'));
  for (const path of ['/api/sites', '/api/projects', '/api/sites/aaaaaaaaaaaa/person?email=sam@example.com']) {
    for (const from of ['same-site', 'cross-site']) assert.equal((await s.get(path, session, { 'sec-fetch-site': from })).status, 403, `${path} ${from}`);
  }
  for (const from of ['same-origin', 'none']) assert.equal((await s.get('/api/sites', session, { 'sec-fetch-site': from })).status, 200, `${from}: the dashboard, or an address typed by someone`);
});

test('a new password ends the sessions of the old one, not those of GitHub', async (t) => {
  const before = await start(t, { password: 'old' });
  const byPassword = pair(cookieOf(await fetch(`${before.base}/api/login`, { method: 'POST', body: '{"password":"old"}' }), 'ghza_session'));
  const byGithub = pair(cookieOf(await before.back(await before.accept()), 'ghza_session'));
  const same = await start(t, { password: 'old' }), changed = await start(t, { password: 'new' });
  assert.deepEqual([await same.loggedIn(byPassword), await changed.loggedIn(byPassword), await changed.loggedIn(byGithub)], [true, false, true]);
  assert.ok(!decodeURIComponent(byPassword).includes('old'), 'the cookie says nothing about the password');
});

test('a session nobody uses closes after a week, one in use after a month', (t) => {
  const HOUR = 3_600_000, DAY = 24 * HOUR;
  const db = openDb(':memory:');
  t.after(() => db.close());
  t.mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
  const session = sessions({ db, password: 'pw', secret: 'secret' });
  const enter = () => ({ headers: { cookie: pair(session.cookie({ headers: {}, socket: {} })) } });
  const pass = (ms) => t.mock.timers.setTime(Date.now() + ms);
  let writes = 0;
  const { run } = db;
  db.run = (...a) => (/INTO seen_sessions/.test(a[0]) && writes++, run(...a));
  const used = enter(), forgotten = enter();
  for (let i = 0; i < 50; i++) session.loggedIn(used);
  assert.equal(writes, 0);
  pass(2 * HOUR);
  for (let i = 0; i < 50; i++) assert.ok(session.loggedIn(used));
  assert.equal(writes, 1, 'written once an hour, not at each request');
  pass(6.5 * DAY);
  assert.deepEqual([session.loggedIn(used), session.loggedIn(forgotten)], [true, true]);
  pass(6.9 * DAY);
  assert.ok(session.loggedIn(used), 'a week counts from the last time');
  pass(7.1 * DAY);
  assert.equal(session.loggedIn(forgotten), false);
  assert.equal(session.loggedIn(used), false);
  const daily = enter();
  let days = 0;
  while (session.loggedIn(daily)) (pass(DAY), days++);
  assert.equal(days, 30);
  session.loggedIn(enter());
  pass(2 * HOUR);
  const last = enter();
  pass(2 * HOUR);
  session.loggedIn(last);
  assert.equal(db.get('SELECT COUNT(*) AS n FROM seen_sessions').n, 1, 'the lines of sessions that are over go');
});

test('log out everywhere: every session opened before ends, the next one works', async (t) => {
  const s = await start(t, { password: 'pw' });
  const enter = async () => pair(cookieOf(await fetch(`${s.base}/api/login`, { method: 'POST', body: '{"password":"pw"}' }), 'ghza_session'));
  const everywhere = (headers) => fetch(`${s.base}/api/logout/everywhere`, { method: 'POST', headers });
  const [laptop, phone, github] = [await enter(), await enter(), pair(cookieOf(await s.back(await s.accept()), 'ghza_session'))];
  assert.equal((await everywhere({})).status, 401, 'not by someone who is outside');
  assert.equal((await everywhere({ cookie: laptop, 'sec-fetch-site': 'same-site' })).status, 403, 'nor by a page of another host');
  assert.ok(await s.loggedIn(phone));
  assert.equal((await everywhere({ cookie: laptop })).status, 200);
  assert.deepEqual([await s.loggedIn(laptop), await s.loggedIn(phone), await s.loggedIn(github)], [false, false, false]);
  await new Promise((r) => setTimeout(r, 5));
  assert.ok(await s.loggedIn(await enter()));
});

test('log out everywhere does not look at the clock: it can be wrong, then put right', (t) => {
  const HOUR = 3_600_000;
  const db = openDb(':memory:');
  t.after(() => db.close());
  t.mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
  const session = sessions({ db, password: 'pw', secret: 'secret' });
  const enter = () => ({ headers: { cookie: pair(session.cookie({ headers: {}, socket: {} })) } });
  const pass = (ms) => t.mock.timers.setTime(Date.now() + ms);
  const before = enter();
  pass(HOUR);
  const ahead = enter();
  session.endAll();
  const after = enter();
  assert.deepEqual([before, ahead, after].map(session.loggedIn), [false, false, true], 'a login in the same millisecond is a new one');
  const during = enter();
  pass(-HOUR);
  assert.ok(session.loggedIn(enter()), 'nobody waits for an hour to get in');
  session.endAll();
  assert.deepEqual([before, ahead, after, during].map(session.loggedIn), [false, false, false, false]);
  const last = enter(), renewed = { headers: { cookie: pair(session.renew({ headers: last.headers, socket: {} })) } };
  assert.deepEqual([last, renewed].map(session.loggedIn), [false, true]);
  pass(29 * 24 * HOUR);
  const later = enter();
  session.end(renewed);
  pass(2 * 24 * HOUR);
  session.end(enter());
  assert.ok(session.loggedIn(later), 'what was ended for all long ago is not a reason to close the others');
});

test('a session closes a month after the login, and cannot make itself younger', (t) => {
  const db = openDb(':memory:');
  t.after(() => db.close());
  t.mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
  const session = sessions({ db, password: 'pw', secret: 'secret' });
  const enter = () => ({ headers: { cookie: pair(session.cookie({ headers: {}, socket: {} })) } });
  const pass = (ms) => t.mock.timers.setTime(Date.now() + ms);
  const one = enter();
  pass(16 * 60_000);
  assert.ok(session.loggedIn(one));
  const renewed = { headers: { cookie: pair(session.renew({ headers: one.headers, socket: {} })) } };
  assert.ok(session.loggedIn(renewed));
  const other = enter();
  session.end(other);
  assert.deepEqual([other, { headers: {} }, { headers: { cookie: 'ghza_session=admin.9999999999999.x' } }].map(session.loggedIn), [false, false, false]);
  pass(30 * 86_400_000 - 17 * 60_000);
  assert.equal(session.loggedIn(renewed), false, 'the month starts at the login');
});

test('GitHub without its three settings, or without a session secret, is off', async (t) => {
  quiet(t);
  for (const settings of [{ users: '' }, { users: ' , ' }, { clientSecret: '' }, { secret: '' }]) {
    const s = await start(t, settings);
    assert.equal((await s.get('/api/login/github')).status, 404, JSON.stringify(settings));
    assert.equal((await s.get('/api/login/github/callback?code=a&state=b')).status, 404);
    assert.deepEqual((await (await s.get('/api/me')).json()).login, { github: false, password: false });
  }
  assert.ok(console.warn.mock.calls.some((c) => /still to set: GITHUB_USERS/.test(c.arguments[0])));
});

test('a secret short enough to be guessed opens nothing', async () => {
  // With GitHub, the rest of the session is public (the number and the name of the account): who guesses the secret is in.
  const said = (more) => new Promise((done) => {
    const env = { PATH: process.env.PATH, PORT: '0', DATABASE: ':memory:', ADMIN_PASSWORD: 'pw', ...more };
    const server = spawn(process.execPath, [new URL('../server.mjs', import.meta.url).pathname], { env });
    let text = '';
    for (const out of [server.stdout, server.stderr]) out.on('data', (c) => /\[http\]/.test((text += c)) && server.kill());
    server.on('close', () => done(text));
  });
  const long = 'k'.repeat(64);
  const [short, good] = await Promise.all([said({ SESSION_SECRET: 'my-secret', SUMMARY_TOKEN: 'token' }), said({ SESSION_SECRET: long, SUMMARY_TOKEN: long })]);
  assert.match(short, /SESSION_SECRET is short/);
  assert.match(short, /nobody can log in: set SESSION_SECRET/, 'the server starts, still counts, and has no login');
  assert.match(short, /SUMMARY_TOKEN is short/);
  assert.match(short, /summary stays closed/);
  assert.doesNotMatch(short, /my-secret/);
  assert.doesNotMatch(good, /short|nobody can log in/);
});

test('returns that ask GitHub are counted: 20 in 10 minutes from one address', async (t) => {
  quiet(t);
  const s = await start(t);
  const trip = await s.accept();
  for (let i = 0; i < 25; i++) await s.back(trip, 'wrong');
  assert.equal(s.seen.calls, 20);
});
