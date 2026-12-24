// Lessons from Coolify, Dokploy and Portainer, tried on the dashboard: the kinds of flaw they published, with the id of an advisory
// next to each (github.com/<owner>/<repo>/security/advisories). A problem that is still there would be marked `todo`, with its fix.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { connect } from 'node:net';
import { readFileSync, readdirSync } from 'node:fs';
import { createApp } from '../server.mjs';
import { reports } from '../lib/reports/index.mjs';

const folder = new URL('../routes/', import.meta.url);
const TOKEN = 'a-token-for-another-program-of-yours';
let app, base, port, session, site;

/** Every route of routes/*.mjs, as its file writes it: ['GET /api/sites/:id', ...]. */
const written = readdirSync(folder).flatMap((name) => {
  const text = readFileSync(new URL(name, folder), 'utf8').replace(/^\s*(?:\/\/|import ).*$/gm, '');
  const found = [...text.matchAll(/\broute\('(\S+)', (['`])(.+?)\2/g)];
  assert.equal(found.length, text.match(/\broute\(/g).length, `${name}: a route is written in a way this test does not read`);
  const prefixes = [...text.matchAll(/\.\.\.routes\('([^']+)'/g)].map((m) => m[1]); // deploys.mjs: the same routes under two addresses
  return found.flatMap(([, method, , path]) => (path.includes('${path}') ? prefixes : ['']).map((prefix) => `${method} ${path.replace('${path}', prefix)}`));
});
const address = (path) => path.replace(':id', site.id).replace(':report', 'overview').replace(/:\w+/g, 'x');

/** The routes that answer without a session, and what stands there instead. Whoever adds one writes it here, and why. */
const OPEN = {
  'GET /t.js': 'the tracker', '* /e': 'visits: any site of the list may send them', 'GET /theme.css': 'the login page needs it', 'GET *': 'the files of the page, which hold no data',
  'GET /api/summary': 'SUMMARY_TOKEN',
  'POST /api/login': 'the password', 'GET /api/login/github': 'the way to GitHub', 'GET /api/login/github/callback': 'a trip that this browser started',
  'POST /api/logout': 'ends the session of its own cookie', '* /api/me': 'whether this browser is logged in',
};

before(async () => {
  app = createApp({ customizeFile: '', database: ':memory:', password: 'pw', secret: 'secret', summaryToken: TOKEN });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  port = app.server.address().port;
  base = `http://127.0.0.1:${port}`;
  const login = await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"pw"}' });
  session = login.headers.getSetCookie()[0].split(';')[0];
  const ask = async (path, body) => (await fetch(base + path, { method: 'POST', headers: { cookie: session }, body: JSON.stringify(body) })).json();
  site = await ask('/api/sites', { domain: 'shop.example.com' });
});
after(() => (app.server.closeAllConnections(), app.server.close(), app.db.close()));

test('no route is open without being on the list', async () => {
  // GHSA-9w72-9qww-qj6g, GHSA-fx4f-j8fj-2q69, GHSA-g9pp-xcf2-ph7x: one address among hundreds that forgot to ask who is there. Most of what they published is this.
  assert.ok(written.length > 20);
  for (const open of Object.keys(OPEN)) assert.ok(written.includes(open), `${open} has left: take it out of the list`);
  for (const line of written.filter((r) => !Object.hasOwn(OPEN, r))) {
    const [method, path] = line.split(' ');
    const ask = (headers) => fetch(base + address(path), { method, headers, body: method === 'GET' ? undefined : '{}' });
    assert.equal((await ask({})).status, 401, `${line}, without a session`);
    assert.equal((await ask({ authorization: `Bearer ${TOKEN}` })).status, 401, `${line}, with SUMMARY_TOKEN`);
    assert.equal((await ask({ cookie: session, 'sec-fetch-site': 'same-site' })).status, 403, `${line}, from another host of the domain`);
  }
});

test('reading changes nothing', async () => {
  // GHSA-f47p-xrgc-977v: a GET that acts can be asked by an image in a page.
  const changes = () => app.db.get('SELECT total_changes() AS n').n;
  const was = changes();
  const paths = written.filter((r) => /^(?:GET|\*) \/api\//.test(r)).map((r) => address(r.split(' ')[1]));
  for (const path of [...paths, ...Object.keys(reports).map((name) => `/api/sites/${site.id}/${name}`)]) {
    const res = await fetch(base + path, { redirect: 'manual', headers: { cookie: session } });
    assert.ok(res.status < 500, `${path} answered ${res.status}`);
  }
  assert.equal(changes(), was);
});

test('the same address written another way is the same address', async () => {
  // GHSA-57hg-3pv9-jf7g: the guard looked at the text of the request, the router at the address in it.
  const raw = (target, cookie = '') => new Promise((done, fail) => {
    const socket = connect(port, '127.0.0.1', () => socket.write(`GET ${target} HTTP/1.1\r\nHost: deploy.example.com\r\nConnection: close\r\n${cookie && `Cookie: ${cookie}\r\n`}\r\n`));
    let text = '';
    socket.on('data', (d) => (text += d)).on('end', () => done({ status: Number(text.split(' ')[1]), text })).on('error', fail);
  });
  const path = `/api/sites/${site.id}`;
  assert.match((await raw(path, session)).text, /shop\.example\.com/, 'with the session, the domain is there');
  for (const target of [path, `http://deploy.example.com${path}`, `HTTP://x${path}`, `//x${path}`, `/x/..${path}`, `/x/%2e%2e${path}`, `/.${path}`, `${path}/`, `${path}?`, `${path}#x`, `${path}/.`,
    `/api//sites/${site.id}`, `/api%2fsites%2f${site.id}`, `\\api\\sites\\${site.id}`, path.toUpperCase(), `/api/sites;/${site.id}`]) {
    const { status, text } = await raw(target);
    assert.ok(status < 500, `${target} answered ${status}`);
    assert.doesNotMatch(text, /shop\.example\.com/, target);
  }
});

test('a secret written in an address opens nothing', async () => {
  // GHSA-jvp4-q659-95mj: an address stays in the logs of a proxy, in the history of a browser and in what it tells the next site.
  const cookie = session.split('=')[1];
  for (const name of ['token', 'key', 'access_token', 'authorization', 'ghza_session']) {
    for (const [path, secret] of [['/api/summary', TOKEN], ['/api/sites', cookie]]) {
      assert.equal((await fetch(`${base}${path}?${name}=${encodeURIComponent(secret)}`)).status, 401, `${path}?${name}=`);
    }
  }
  assert.equal((await fetch(`${base}/api/summary`, { headers: { authorization: `Bearer ${TOKEN}` } })).status, 200, 'where it belongs');
});
