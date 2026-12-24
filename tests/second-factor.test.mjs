// The second factor of the password: the codes, what an attacker could try, and the way back from the server.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { connect } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { createApp } from '../server.mjs';
import { openDb } from '../lib/db.mjs';
import { sessions } from '../lib/auth.mjs';
import { WRONG, codeAt, fromBase32, secondFactor, stepOf, toBase32 } from '../lib/second-factor.mjs';
import { W } from '../lib/words.mjs';
import { qrRows } from '../public/ui/bricks/qr.js';
import { otpauth } from '../public/ui/blocks/second-factor.js';

const STEP = 30_000;
const GITHUB = { clientId: 'cid', clientSecret: 'cs', users: 'octocat' };
const code = (key, away = 0) => codeAt(fromBase32(key), stepOf(Date.now()) + away);
/** Far enough from the end of a step: a code made now is still of this step when it arrives. */
const calm = () => new Promise((r) => setTimeout(r, STEP - (Date.now() % STEP) < 2000 ? 2100 : 0));
const folder = (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-factor-'));
  t.after(() => rmSync(dir, { recursive: true }));
  return dir;
};

async function start(t, { password = 'pw', secret = 'secret', ...options } = {}) {
  t.mock.method(console, 'warn', () => {});
  const app = createApp({ customizeFile: '', database: ':memory:', password, secret, github: GITHUB, trustProxy: 'proxy', ...options });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  t.after(() => (app.server.closeAllConnections(), app.server.close()));
  const port = app.server.address().port, base = `http://127.0.0.1:${port}`;
  const post = async (path, body, headers = {}) => {
    const res = await fetch(base + path, { method: 'POST', headers, body: JSON.stringify(body) });
    return { status: res.status, body: await res.json(), cookie: res.headers.getSetCookie()[0]?.split(';')[0] };
  };
  const login = (body, from = '203.0.113.1') => post('/api/login', { password, ...body }, { 'x-forwarded-for': from });
  const opens = async (cookie) => (await fetch(`${base}/api/sites`, { headers: { cookie } })).status === 200;
  const me = async () => (await fetch(`${base}/api/me`)).json();
  /** Turned on with the code of the step before, so the ones of now and after are still to be used. */
  const turnOn = async (cookie) => {
    cookie ??= (await login()).cookie;
    const { key } = (await post('/api/second-factor/start', { password }, { cookie })).body;
    await calm();
    const on = await post('/api/second-factor/on', { password, code: code(key, -1) }, { cookie });
    assert.equal(on.status, 200);
    return { key, codes: on.body.codes, before: cookie, cookie: on.cookie };
  };
  const factor = secondFactor({ db: app.db, password, secret }); // reads the same database: the server keeps nothing of its own
  return { ...app, factor, port, base, post, login, opens, me, turnOn };
}
/** The cookie of someone who came in with GitHub. */
const byGithub = (db, secret = 'secret') => sessions({ db, secret }).cookie({ headers: {}, socket: {} }, { id: 1, login: 'octocat' }).split(';')[0];

test('the codes are the ones of RFC 6238, appendix B, and of RFC 4226, appendix D', () => {
  const key = Buffer.from('12345678901234567890');
  const at = { 59: '94287082', 1111111109: '07081804', 1111111111: '14050471', 1234567890: '89005924', 2000000000: '69279037', 20000000000: '65353130' };
  for (const [seconds, expected] of Object.entries(at)) assert.equal(codeAt(key, stepOf(seconds * 1000), 8), expected, seconds);
  assert.deepEqual(Array.from({ length: 10 }, (_, i) => codeAt(key, i)), ['755224', '287082', '359152', '969429', '338314', '254676', '287922', '162583', '399871', '520489']);
  assert.equal(toBase32(key), 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ');
  assert.deepEqual(fromBase32(toBase32(key)), key);
});

test('a phone can be 30 seconds early or late, not more, and no code works twice', (t) => {
  t.mock.method(console, 'warn', () => {});
  t.mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
  const accepted = (away) => {
    const db = openDb(':memory:'), factor = secondFactor({ db, password: 'pw', secret: 'secret' });
    const key = factor.start();
    assert.ok(factor.confirm(code(key)));
    t.mock.timers.setTime(Date.now() + 10 * STEP);
    const given = code(key, away), answers = [factor.check(given), factor.check(given)];
    if (away === 1) assert.equal(factor.check(code(key)), false, 'nor one from before the last');
    db.close();
    return answers;
  };
  assert.deepEqual([-2, -1, 0, 1, 2].map(accepted), [[false, false], [true, false], [true, false], [true, false], [false, false]]);
});

test('the code that turned it on is spent, and a key that waits too long is dropped', (t) => {
  t.mock.method(console, 'warn', () => {});
  t.mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
  const db = openDb(':memory:'), factor = secondFactor({ db, password: 'pw', secret: 'secret' });
  t.after(() => db.close());
  assert.equal(factor.isStarted(), false);
  const key = factor.start();
  assert.equal(factor.confirm('000000'.replace(code(key), '111111')), null);
  assert.equal(factor.on(), false);
  t.mock.timers.setTime(Date.now() + 11 * 60_000);
  assert.equal(factor.isStarted(), false);
  const next = factor.start(), first = code(next);
  assert.equal(factor.confirm(first).length, 10);
  assert.equal(factor.check(first), false);
  assert.equal(factor.isStarted(), false, 'and the key does not stay in memory');
});

test('the password alone opens nothing, and nothing says that it was the right one', async (t) => {
  const s = await start(t);
  assert.equal((await s.login()).status, 200, 'off by default');
  assert.deepEqual((await s.me()).login, { github: true, password: true });
  const { key } = await s.turnOn();
  assert.deepEqual((await s.me()).login, { github: true, password: true, code: true });
  await calm();
  const right = code(key);
  const refused = await Promise.all([{}, { code: '' }, { code: null }, { code: [right] }, { code: '12345' }, { code: code(key, 5) }, { password: 'no' }, { password: 'no', code: right }].map((body) => s.login(body)));
  for (const r of refused) assert.deepEqual(r, { status: 401, body: { error: W.factor.wrong, field: 'code' }, cookie: undefined });
  assert.equal(s.db.get('SELECT COUNT(*) AS n FROM wrong_codes').n, 1, 'a code is only looked at with the right password');
  const spaced = await s.login({ code: `${right.slice(0, 3)} ${right.slice(3)}` });
  assert.equal(spaced.status, 200, 'that code was not spent by the wrong password');
  assert.ok(await s.opens(spaced.cookie));
  assert.equal((await s.login({ code: right })).status, 401, 'it is now');
});

test('the same code twice at the same instant opens once: a code, then a recovery code', async (t) => {
  const s = await start(t);
  const { key, codes } = await s.turnOn();
  await calm();
  for (const given of [code(key), codes[0]]) {
    const all = await Promise.all(Array.from({ length: 5 }, (_, i) => s.login({ code: given }, `203.0.113.${i}`)));
    assert.deepEqual(all.map((r) => r.status).sort(), [200, 401, 401, 401, 401]);
  }
  assert.equal((await s.login({ code: codes[1].replaceAll('-', '') })).status, 200, 'the others still work, without their dashes too');
  assert.equal(s.factor.state().left, 8);
});

test('two servers on one database: a code still opens once', async (t) => {
  t.mock.method(console, 'warn', () => {});
  const file = join(folder(t), 'a.db');
  const [one, two] = [openDb(file), openDb(file)].map((db) => ({ db, factor: secondFactor({ db, password: 'pw', secret: 'secret' }) }));
  await calm();
  const key = one.factor.start(), [recovery] = one.factor.confirm(code(key, -1));
  // The second one takes the same code between the moment the first one reads and the moment it writes.
  const { run } = one.db;
  let between = 0;
  one.db.run = (sql, ...p) => (/^UPDATE second_factor/.test(sql) && !between++ && assert.ok(two.factor.check(code(key))), run(sql, ...p));
  assert.equal(one.factor.check(code(key)), false);
  assert.equal(between, 1);
  assert.deepEqual([two.factor.check(recovery), one.factor.check(recovery)], [true, false]);
  one.db.close(), two.db.close();
});

test('wrong codes sent all together are counted one by one, recovery codes too, at the login and in Settings', async (t) => {
  const s = await start(t);
  const { cookie } = await s.turnOn();
  const cases = [['/api/login', '000000'], ['/api/login', '0000-0000-0000-0000'], ['/api/second-factor/off', '0000-0000-0000-0000']];
  for (const [i, [path, given]] of cases.entries()) {
    const body = JSON.stringify({ password: 'pw', code: given }), from = `203.0.113.${50 + i}`;
    // The headers first, on 40 connections; the codes only when all of them are in.
    const sockets = await Promise.all(Array.from({ length: 40 }, () => new Promise((done) => {
      const socket = connect(s.port, '127.0.0.1', () => socket.write(`POST ${path} HTTP/1.1\r\nHost: x\r\nCookie: ${cookie}\r\nX-Forwarded-For: ${from}\r\nConnection: close\r\nContent-Length: ${body.length}\r\n\r\n`, () => done(socket)));
    })));
    await new Promise((r) => setTimeout(r, 100));
    const answers = await Promise.all(sockets.map((socket) => new Promise((done) => {
      let text = '';
      socket.on('data', (c) => (text += c)).on('end', () => done(Number(text.split(' ')[1])));
      socket.write(body);
    })));
    assert.deepEqual([answers.filter((a) => a === 429).length, answers.filter((a) => a === 401 || a === 403).length], [30, 10], `${path} ${given}`);
    assert.equal((await s.login({ password: 'no' }, from)).status, 429, 'the login and Settings count together');
  }
});

test('someone who knows the password cannot try codes from many addresses, and the owner still gets in', async (t) => {
  const file = join(folder(t), 'a.db');
  const s = await start(t, { database: file });
  const { key, codes } = await s.turnOn();
  await calm();
  const wrong = code(key, 5);
  const tries = await Promise.all(Array.from({ length: WRONG.most + 10 }, (_, i) => s.login({ code: wrong }, `198.51.100.${i}`)));
  assert.ok(tries.every((r) => r.status === 401));
  assert.equal(s.db.get('SELECT COUNT(*) AS n FROM wrong_codes').n, WRONG.most);
  assert.equal(s.factor.state().held, true);
  const answers = [...tries, await s.login({ code: code(key) }, '192.0.2.1'), await s.login({ password: 'no' }, '192.0.2.1')];
  for (const r of answers) assert.deepEqual(r, { status: 401, body: { error: W.factor.wrong, field: 'code' }, cookie: undefined }, 'a right code is refused too, and nothing tells it: the password was right');
  assert.equal(console.warn.mock.calls.filter((c) => /right password came with a wrong code/.test(c.arguments[0])).length, WRONG.most, 'the owner can read it in the log');
  assert.ok(console.warn.mock.calls.every((c) => !c.arguments.join(' ').includes(wrong) && !c.arguments.join(' ').includes(key)));
  assert.equal((await s.login({ code: codes[0] }, '192.0.2.1')).status, 200, 'a recovery code cannot be guessed: it still opens');
  const changed = await start(t, { database: file, password: 'new' });
  assert.equal((await changed.login({ code: code(key, 1) })).status, 200, 'a new password: what was tried with the old one no longer counts');
});

test('the wrong codes of yesterday no longer count', (t) => {
  t.mock.method(console, 'warn', () => {});
  t.mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
  const db = openDb(':memory:'), factor = secondFactor({ db, password: 'pw', secret: 'secret' });
  t.after(() => db.close());
  const key = factor.start();
  factor.confirm(code(key));
  for (let i = 0; i < WRONG.most; i++) factor.check(code(key, 9));
  t.mock.timers.setTime(Date.now() + WRONG.during - STEP);
  assert.deepEqual([factor.check(code(key)), factor.state().held], [false, true]);
  t.mock.timers.setTime(Date.now() + 2 * STEP);
  assert.deepEqual([factor.check(code(key)), factor.state().held], [true, false]);
});

test('with a stolen session, nobody can turn it on, change its key or turn it off', async (t) => {
  const s = await start(t);
  const thieves = [(await s.login()).cookie, byGithub(s.db)];
  for (const cookie of thieves) {
    for (const body of [{}, { password: '' }, { password: 'no' }]) assert.deepEqual(await s.post('/api/second-factor/start', body, { cookie }), { status: 403, body: { error: W.wrongPassword }, cookie: undefined });
    assert.equal((await s.post('/api/second-factor/on', { password: 'pw', code: '000000' }, { cookie })).status, 409, 'no key was asked');
  }
  // The owner is on the page of the QR code: the thief cannot finish in their place.
  const owner = (await s.login()).cookie;
  const { key } = (await s.post('/api/second-factor/start', { password: 'pw' }, { cookie: owner })).body;
  await calm();
  assert.equal((await s.post('/api/second-factor/on', { password: 'no', code: code(key) }, { cookie: thieves[0] })).status, 403);
  assert.equal(s.factor.on(), false, 'and nothing is on before the first right code');
  assert.equal((await s.login()).status, 200);

  const { codes } = await s.turnOn(owner);
  await new Promise((r) => setTimeout(r, 5));
  const thief = byGithub(s.db);
  assert.ok(await s.opens(thief), 'a session opened with GitHub since');
  for (const path of ['start', 'on']) assert.deepEqual(await s.post(`/api/second-factor/${path}`, { password: 'pw', code: '000000' }, { cookie: thief }), { status: 409, body: { error: W.factor.isOn }, cookie: undefined });
  for (const body of [{}, { code: codes[0] }, { password: 'no', code: codes[0] }, { password: 'pw' }]) assert.deepEqual(await s.post('/api/second-factor/off', body, { cookie: thief, 'x-forwarded-for': '203.0.113.7' }), { status: 403, body: { error: W.factor.wrong, field: 'code' }, cookie: undefined });
  assert.deepEqual([s.factor.on(), s.factor.state().left], [true, 10]);
  for (const path of ['start', 'on', 'off']) {
    assert.equal((await s.post(`/api/second-factor/${path}`, { password: 'pw', code: codes[0] })).status, 401, 'without a session');
    assert.equal((await s.post(`/api/second-factor/${path}`, { password: 'pw', code: codes[0] }, { cookie: byGithub(s.db), 'sec-fetch-site': 'same-site' })).status, 403, 'from a page of another host');
  }
  assert.ok(s.factor.on());
});

test('turning it on or off ends the other sessions, and this one goes on under a new cookie', async (t) => {
  const s = await start(t);
  const [phone, github] = [(await s.login()).cookie, byGithub(s.db)];
  const on = await s.turnOn(github);
  assert.deepEqual(await Promise.all([phone, github, on.cookie].map(s.opens)), [false, false, true], 'a copy of the cookie of before is worth nothing');
  assert.match(decodeURIComponent(on.cookie), /=github:1:octocat\./, 'still the same person');
  const other = (await s.login({ code: on.codes[0] })).cookie;
  assert.ok(await s.opens(other));
  await calm();
  const off = await s.post('/api/second-factor/off', { password: 'pw', code: code(on.key) }, { cookie: on.cookie });
  assert.equal(off.status, 200);
  assert.deepEqual(await Promise.all([other, on.cookie, off.cookie].map(s.opens)), [false, false, true]);
  assert.equal((await s.login()).status, 200, 'the password alone again');
  for (const table of ['second_factor', 'recovery_codes', 'wrong_codes']) assert.equal(s.db.get(`SELECT COUNT(*) AS n FROM ${table}`).n, 0, table);
});

test('a session that ended while the request was on its way gets nothing', async (t) => {
  const s = await start(t);
  const { cookie, codes } = await s.turnOn();
  const body = JSON.stringify({ password: 'pw', code: codes[0] });
  const answer = await new Promise((done) => {
    let text = '';
    const socket = connect(s.port, '127.0.0.1', () => socket.write(`POST /api/second-factor/off HTTP/1.1\r\nHost: x\r\nCookie: ${cookie}\r\nConnection: close\r\nContent-Length: ${body.length}\r\n\r\n`));
    socket.on('data', (c) => (text += c)).on('end', () => done(text));
    setTimeout(() => (sessions({ db: s.db }).endAll(), socket.write(body)), 100);
  });
  assert.match(answer, /^HTTP\/1\.1 401 /);
  assert.ok(s.factor.on());
});

test('without a password there is nothing to protect: not offered, and refused', async (t) => {
  const s = await start(t, { password: '' });
  const cookie = byGithub(s.db);
  assert.ok(await s.opens(cookie));
  assert.equal((await fetch(`${s.base}/api/second-factor`, { headers: { cookie } })).status, 404);
  for (const path of ['start', 'on', 'off']) assert.equal((await s.post(`/api/second-factor/${path}`, { password: '' }, { cookie })).status, 404, path);
  assert.deepEqual((await s.me()).login, { github: true, password: false });
});

test('a copy of the database makes no code, and another SESSION_SECRET closes the password instead of opening it', async (t) => {
  const dir = folder(t), file = join(dir, 'a.db');
  const s = await start(t, { database: file });
  const { key, codes, cookie } = await s.turnOn();
  const state = await (await fetch(`${s.base}/api/second-factor`, { headers: { cookie } })).json();
  assert.deepEqual({ ...state, since: 0 }, { on: true, since: 0, left: 10, wrong: 0, held: false, readable: true }, 'the key and the codes are never given again');
  for (const f of readdirSync(dir)) {
    const bytes = readFileSync(join(dir, f));
    for (const secret of [key, fromBase32(key), fromBase32(key).toString('base64url'), fromBase32(key).toString('hex'), ...codes, ...codes.map((c) => c.replaceAll('-', ''))]) assert.ok(!bytes.includes(secret), f);
    const marks = codes.flatMap((c) => [c, c.replaceAll('-', '')]).flatMap((c) => ['hex', 'base64', 'base64url'].map((as) => createHash('sha256').update(c).digest(as)));
    for (const mark of marks) assert.ok(!bytes.includes(mark), 'nor a mark that can be tried without SESSION_SECRET');
  }
  s.db.raw.exec('PRAGMA wal_checkpoint(TRUNCATE)');
  copyFileSync(file, join(dir, 'copy.db'));
  const said = t.mock.method(console, 'error', () => {});
  const other = await start(t, { database: join(dir, 'copy.db'), secret: 'another' });
  assert.match(said.mock.calls[0].arguments[0], /SESSION_SECRET is not the one.*second-factor\.mjs off/);
  await calm();
  for (const given of [undefined, code(key), codes[0]]) assert.deepEqual(await other.login({ code: given }), { status: 401, body: { error: W.factor.unreadable, field: 'code' }, cookie: undefined });
  assert.equal(other.factor.state().readable, false);
  assert.equal((await s.login({ code: code(key) })).status, 200, 'the first secret still opens');
});

test('the command turns it off while the server runs, ends the sessions, and does not take another database for the right one', async (t) => {
  const dir = folder(t), file = join(dir, 'a.db');
  const s = await start(t, { database: file });
  const { cookie, key } = await s.turnOn();
  const script = (args, env = {}) => {
    const { status, stdout, stderr } = spawnSync(process.execPath, ['--no-warnings', new URL('../scripts/second-factor.mjs', import.meta.url).pathname, ...args], { encoding: 'utf8', cwd: dir, env: { PATH: process.env.PATH, ...env } });
    return { status, stdout, stderr };
  };
  const lost = script(['off']);
  assert.deepEqual([lost.status, lost.stdout], [1, '']);
  assert.match(lost.stderr, /no database at data\/analytics\.db/);
  assert.equal(existsSync(join(dir, 'data')), false, 'and none was made');
  assert.equal(script([]).status, 1);
  assert.equal(s.factor.on(), true);
  assert.equal(script(['code', key]).stdout.length, 7);

  const done = script(['off'], { DATABASE: file }); // as in the container, without SESSION_SECRET
  assert.deepEqual([done.status, done.stderr], [0, '']);
  assert.match(done.stdout, /^Off, in /);
  assert.equal(await s.opens(cookie), false, 'the open sessions are over');
  await new Promise((r) => setTimeout(r, 5));
  const back = await s.login();
  assert.ok(back.status === 200 && await s.opens(back.cookie), 'without a new start');
  assert.match(script(['off', file]).stdout, /^It was not on in /);
});

test('the command leaves a file that is not the database of the dashboard as it was', (t) => {
  const dir = folder(t), script = new URL('../scripts/second-factor.mjs', import.meta.url).pathname;
  const other = new DatabaseSync(join(dir, 'shop.db'));
  other.exec('CREATE TABLE orders (id INTEGER)');
  other.close();
  writeFileSync(join(dir, 'empty.db'), '');
  for (const name of ['shop.db', 'empty.db']) {
    const file = join(dir, name), before = readFileSync(file);
    const { status, stdout, stderr } = spawnSync(process.execPath, ['--no-warnings', script, 'off', file], { encoding: 'utf8' });
    assert.deepEqual([status, stdout], [1, ''], name);
    assert.match(stderr, /is not the database of a dashboard/);
    assert.ok(readFileSync(file).equals(before), `${name}: nothing was written in it`);
  }
});

const EXPECTED = [
  ['20de283202a1a98b', '2a69ac34a37d502d', '26802c214594c894', 'cf32f370609d21f9', '2c650a6501e366e5', 'ff771d9feea67c62', '2657c8e12cb2ca37', 'c3e571b4d78200dc'],
  ['2a3caa83c2988b65', 'b7e5efff52a0974c', 'b22fd22015e27bbf', 'adec55743032661e', '66d66daad3355420', '6f48253f688cbc66', 'ce23ead7dedb9808', 'd32e7b31f4a26dc2'],
];
test('the QR code is the one that another program draws, and it always has room', () => {
  // The rows that node-qrcode 1.5.4 gives for the same text, version and mask (bytes, level M). Every length from 1 to 213 and every
  // mask were compared with it when this was written, and read back with jsQR and with the detector of Chromium.
  const text = 'otpauth://totp/GHZ%20Deploy:deploy.example.com?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=GHZ%20Deploy';
  const mark = (rows) => createHash('sha256').update(rows.map((r) => r.join('')).join('\n')).digest('hex').slice(0, 16);
  assert.equal(otpauth('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ', 'GHZ Deploy', 'deploy.example.com'), text);
  assert.deepEqual([text, text.padEnd(213, 'x')].map((x) => [0, 1, 2, 3, 4, 5, 6, 7].map((mask) => mark(qrRows(x, mask)))), EXPECTED);
  const key = 'A'.repeat(32);
  for (const [name, host] of [['é'.repeat(40), `${'a'.repeat(200)}.example.com`], ['\u{1f331}'.repeat(20), 'x'], ['A: B', '::1'], ['x'.repeat(40), 'y'.repeat(253)]]) {
    const held = otpauth(key, name, host);
    assert.ok(qrRows(held).length <= 57, name);
    const url = new URL(held);
    assert.equal(url.searchParams.get('secret'), key);
    assert.equal(decodeURIComponent(url.pathname).split(':')[0].replace('/', ''), url.searchParams.get('issuer'), 'the two names of the issuer are the same');
    assert.equal(held.split('?')[0].slice('otpauth://totp/'.length).split(':').length, 2, 'one ":", between the two names');
  }
  assert.throws(() => qrRows('x'.repeat(214)), /too long/);
});
