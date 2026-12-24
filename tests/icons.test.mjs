// The icon of a site: found in its page, never asked inside the network of the server, kept a day, and served as an image that runs nothing.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import net from 'node:net';
import { setFlagsFromString } from 'node:v8';
import { runInNewContext } from 'node:vm';
import { createApp } from '../server.mjs';
import { openDb } from '../lib/db.mjs';
import { ask, findIcon, iconsOf, imageType, isPublic, keepIcon, publicLookup, siteIcons } from '../lib/icons.mjs';
import { siteIcon } from '../public/ui/bricks/site-icon.js';
import { until, worked } from './clock.mjs';

const PNG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]), SVG = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"/>');
const ip = (...n) => n.join('.'), OUT = ip(104, 16, 1, 1); // an address of the internet: npm run check:public refuses one that is written whole
const HOUR = 3_600_000, DAY = 24 * HOUR;
const soon = () => new Promise((r) => setTimeout(r, 20));
/** A made-up web: { address: [status, body or location] }. Every address that was asked is noted. */
function web(pages) {
  const asked = [];
  const request = async (url, { most, whole }) => {
    asked.push(url.href);
    const [status, what] = pages[url.href] ?? [404, 'nothing here'];
    if (status === 0) throw new Error('no answer');
    const body = Buffer.from(status >= 300 && status < 400 ? '' : what);
    if (whole && body.length > most) throw new Error('too large');
    return { status, location: status >= 300 && status < 400 ? what : undefined, body: body.subarray(0, most) };
  };
  return { asked, request };
}

test('only addresses of the internet are asked', () => {
  for (const a of [OUT, ip(8, 8, 8, 8), ip(172, 15, 0, 1), ip(172, 32, 0, 1), ip(100, 63, 0, 1), ip(100, 128, 0, 1), '2606:4700::1111', '2a01:4f8::1']) assert.ok(isPublic(a), a);
  for (const a of ['127.0.0.1', '10.0.0.5', '172.17.0.2', '172.31.255.255', '192.168.1.1', '169.254.169.254', '100.64.0.1', '100.127.0.1', '0.0.0.0', '224.0.0.1', '255.255.255.255',
    '::1', '::', 'fe80::1', 'fc00::1', 'fd7a:115c:a1e0::1', '::ffff:10.0.0.1', `::ffff:${OUT}`, '64:ff9b::a00:1', '2002:a00:1::1', '2001::1', '2001:db8::1', 'ff02::1', 'localhost', '', undefined]) assert.ok(!isPublic(a), String(a));
});

test('the connection goes to an address that was looked at, and a name that leads inside gets none', async () => {
  const ask = (found, options = {}) => new Promise((resolve) => publicLookup('shop.example.com', options, (e, ...got) => resolve(e ? e.message : got), (host, given, done) => (assert.equal(given.all, true), found instanceof Error ? done(found) : done(null, found))));
  const good = { address: OUT, family: 4 }, bad = { address: '10.0.0.1', family: 4 };
  assert.deepEqual(await ask([bad, good]), [OUT, 4]);
  assert.deepEqual(await ask([bad, good], { all: true }), [[good]]);
  assert.match(await ask([bad]), /not a public address/);
  assert.match(await ask([]), /not a public address/);
  assert.equal(await ask(new Error('ENOTFOUND')), 'ENOTFOUND');
});

test('the request itself goes through that look, and never connects to a name that leads inside', async () => {
  const find = (host, options, done) => publicLookup(host, options, done, (name, given, found) => found(null, [{ address: '127.0.0.1', family: 4 }, { address: '::1', family: 6 }]));
  await assert.rejects(ask(new URL('https://shop.example.com/'), { most: 10, find, signal: AbortSignal.timeout(5000) }), /not a public address/);
});

test('a request always ends, whatever the server does: one that never did would keep its turn for ever', async (t) => {
  let answer;
  const server = net.createServer((s) => s.on('error', () => {}).once('data', () => s.end(answer)));
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  t.after(() => server.close());
  const request = (url, options, done) => http.get(`http://127.0.0.1:${server.address().port}/`, options, done);
  const got = async (patience) => {
    let timer;
    const late = new Promise((r) => (timer = setTimeout(r, patience + 2500, 'still waiting')));
    const asked = ask(new URL('https://example.com/'), { most: 5, request, signal: AbortSignal.timeout(patience) }).then((a) => `${a.status} ${a.body}`, (e) => e.name);
    return Promise.race([asked, late]).finally(() => clearTimeout(timer));
  };
  answer = 'HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: x\r\n\r\n';
  assert.equal(await got(300), 'TimeoutError');
  answer = 'HTTP/1.1 200 OK\r\n\r\nabc'; // no length: it ends when the server closes
  assert.equal(await got(20_000), '200 abc');
  answer = 'HTTP/1.1 200 OK\r\n\r\nabcdefgh';
  assert.equal(await got(20_000), '200 abcde');
});

test('a body that comes byte by byte takes the room of its bytes', async () => {
  setFlagsFromString('--expose-gc');
  const gc = runInNewContext('gc'), all = Buffer.alloc(100_000, 'a'), used = () => (gc(), process.memoryUsage().heapUsed);
  let more;
  const request = (url, options, done) => {
    const res = Object.assign(new http.IncomingMessage(null), { statusCode: 200 }), before = used();
    done(res);
    for (let i = 0; i < all.length; i += 1) res.emit('data', all.subarray(i, i + 1));
    more = used() - before;
    res.emit('end');
    return new http.IncomingMessage(null);
  };
  assert.deepEqual((await ask(new URL('https://example.com/'), { most: 200_000, request })).body, all);
  assert.ok(more < 2_000_000, `${more} bytes more`);
});

test('the best icon of a page: a drawing, then an image large enough, then the one of phones', () => {
  const page = new URL('https://www.example.com/en/');
  const of = (html) => iconsOf(html, page).map((u) => u.href);
  assert.deepEqual(of(`<link rel="apple-touch-icon" href="/phone.png"><link rel="icon" sizes="16x16" href="s.png"><link rel="icon" sizes="192x192" href="/l.png">
    <LINK REL='shortcut icon' HREF=/plain.ico><link rel="icon" sizes="64x64" href="/m.png?a=1&amp;b=2"><link rel="stylesheet" href="/icon.css"><link href="/i.svg?v=1" rel="icon">`), [
    'https://www.example.com/i.svg?v=1', 'https://www.example.com/m.png?a=1&b=2', 'https://www.example.com/l.png', 'https://www.example.com/en/s.png', 'https://www.example.com/plain.ico', 'https://www.example.com/phone.png']);
  assert.deepEqual(of('<link rel="icon" media="(prefers-color-scheme: dark)" href="/d.svg"><link rel="icon" href="/a.png">'), ['https://www.example.com/a.png', 'https://www.example.com/d.svg']);
  assert.deepEqual(of('<link rel="icon"><link rel="icon" href="https://["><link rel="mask-icon" href="/x.svg">'), []);
});

test('a page written to take long does not', () => {
  const page = new URL('https://www.example.com/'), start = worked();
  for (const html of ['<link '.repeat(170_000), `<link rel="icon" ${'a="'.repeat(330_000)}`, `<link ${'a'.repeat(1_000_000)}`, '<link rel=icon href=x>'.repeat(45_000)]) iconsOf(html, page);
  // Twenty long tags that are closed: a tag can be long, for an icon written in it.
  for (const mix of ['"', '=', ' ', '-', 'a', 'a=', 'a="', `a='b="`, 'abcdefghijklmnopqrst', 'abcdefghijklmnopqrst="', '= " a', `"'`]) iconsOf(`<link rel="icon" ${mix.repeat(49_000 / mix.length)}>`.repeat(20), page);
  assert.equal(iconsOf('<link rel=icon href=x>'.repeat(45_000), new URL(`https://www.example.com/${'a'.repeat(15_000)}`)).length, 100, 'an address each: 800 MB');
  for (const text of [`<!--${'-'.repeat(200_000)}`, '<!-- -->'.repeat(25_000), `<?${' '.repeat(200_000)}`]) assert.equal(imageType(Buffer.from(text)), null);
  assert.ok(worked() - start < 3000, `${Math.round(worked() - start)} ms`);
});

test('an image is known by its first bytes, whatever its site says', () => {
  assert.equal(imageType(PNG), 'image/png');
  assert.equal(imageType(Buffer.from([0, 0, 1, 0, 1])), 'image/x-icon');
  assert.equal(imageType(Buffer.from('RIFF1234WEBPVP8 ')), 'image/webp');
  assert.equal(imageType(Buffer.from('RIFF1234WAVEfmt ')), null);
  for (const text of ['<svg>', '\uFEFF <?xml version="1.0"?>\n<!-- made <by> hand -->\n<!DOCTYPE svg>\n<svg xmlns="x">']) assert.equal(imageType(Buffer.from(text)), 'image/svg+xml', text);
  for (const text of ['', '<!doctype html><html><svg></svg>', '<html>', '<svgx>', '<!-- <svg> ', 'svg', '{"a":1}']) assert.equal(imageType(Buffer.from(text)), null, text);
});

test('a site is asked over https, and its icon is the first of the list that is an image', async () => {
  const { asked, request } = web({
    'https://example.com/': [301, 'https://www.example.com/'], 'https://www.example.com/': [200, '<link rel="icon" href="/gone.svg"><link rel="icon" sizes="64x64" href="/page.png"><link rel="icon" href="https://files.example.net/a.png">'],
    'https://www.example.com/page.png': [200, '<html>not an image'], 'https://files.example.net/a.png': [302, '/b.png'], 'https://files.example.net/b.png': [200, PNG],
  });
  assert.deepEqual(await findIcon('example.com', request), { type: 'image/png', body: PNG });
  assert.deepEqual(asked, ['https://example.com/', 'https://www.example.com/', 'https://www.example.com/gone.svg', 'https://www.example.com/page.png', 'https://files.example.net/a.png', 'https://files.example.net/b.png']);
  const named = await findIcon('example.com', web({ 'https://example.com/': [200, `<link rel="icon" href="data:image/svg+xml,${encodeURIComponent(SVG)}">`] }).request);
  assert.deepEqual(named, { type: 'image/svg+xml', body: SVG });
  const long = Buffer.from(`<svg>${' '.repeat(9000)}</svg>`);
  assert.deepEqual((await findIcon('example.com', web({ 'https://example.com/': [200, `<link rel="icon" href="data:image/svg+xml;base64,${long.toString('base64')}">`] }).request)).body, long);
  assert.deepEqual((await findIcon('example.com', web({ 'https://example.com/': [200, '<p>'], 'https://example.com/favicon.ico': [200, PNG] }).request)).body, PNG);
});

test('nothing sends the server inside: not a domain, not a redirection, not the address of an icon', async () => {
  for (const domain of ['localhost', '127.0.0.1', '0x7f.1', '2130706433', '[::1]', 'traefik', 'example.com:8080', 'user@example.com']) {
    const { asked, request } = web({});
    assert.equal(await findIcon(domain, request), null, domain);
    assert.deepEqual(asked, [], domain);
  }
  for (const to of ['http://example.com/x', 'https://127.0.0.1/', 'https://10.0.0.1/x.png', 'https://traefik/', 'https://example.com:8443/x', 'https://a:b@example.com/x', 'file:///etc/passwd', 'https://[fd00::1]/']) {
    const start = web({ 'https://example.com/': [302, to] });
    assert.equal(await findIcon('example.com', start.request), null, to);
    assert.deepEqual(start.asked, ['https://example.com/'], to);
    const icon = web({ 'https://example.com/': [200, `<link rel="icon" href="${to}">`] });
    assert.equal(await findIcon('example.com', icon.request), null, to);
    assert.deepEqual(icon.asked, ['https://example.com/', 'https://example.com/favicon.ico'], to);
  }
  const round = web({ 'https://example.com/': [302, '/'] });
  assert.equal(await findIcon('example.com', round.request), null);
  assert.equal(round.asked.length, 5);
});

test('a domain that sends everyone to another site has no icon of its own, and one that is down keeps what is known', async () => {
  const other = { 'https://old.example.org/': [301, 'https://example.com/'], 'https://example.com/': [200, '<link rel="icon" href="/a.png">'], 'https://example.com/a.png': [200, PNG] };
  assert.equal(await findIcon('old.example.org', web(other).request), null);
  await assert.rejects(findIcon('example.com', web({ 'https://example.com/': [0] }).request), /no answer/);
  await assert.rejects(findIcon('example.com', web({ 'https://example.com/': [503, ''] }).request), /503/);
  const large = web({ 'https://example.com/': [200, '<link rel="icon" href="/a.png">'], 'https://example.com/a.png': [200, Buffer.concat([PNG, Buffer.alloc(200_000)])] });
  assert.equal(await findIcon('example.com', large.request), null);
});

test('a site is asked once a day, four at the same time, and the icons of the sites that left go after a month', async (t) => {
  t.mock.timers.enable({ apis: ['Date'], now: Date.UTC(2030, 0, 1) });
  const db = openDb(':memory:'), asked = [];
  let answer = async () => ({ type: 'image/png', body: PNG }), together = 0, most = 0;
  const icons = siteIcons(db, async (domain) => {
    asked.push(domain), (most = Math.max(most, (together += 1)));
    try {
      return await answer(domain);
    } finally {
      together -= 1;
    }
  });
  assert.equal(icons.mark('example.com'), null, 'not known yet: the page does not wait');
  await soon();
  const mark = icons.mark('example.com');
  assert.match(mark, /^[a-f0-9]{24}$/);
  assert.deepEqual([asked.length, icons.read(mark).type, Buffer.from(icons.read(mark).body)], [1, 'image/png', PNG]);
  answer = async () => { throw new Error('down'); };
  t.mock.timers.tick(DAY);
  assert.equal(icons.mark('example.com'), mark);
  await soon();
  assert.deepEqual([icons.mark('example.com'), asked.length], [mark, 2], 'it did not answer: what is known stays, and it is left alone');
  t.mock.timers.tick(HOUR);
  answer = async () => null;
  icons.mark('example.com'), await soon();
  assert.deepEqual([icons.mark('example.com'), asked.length], [null, 3], 'it has none any more');
  t.mock.timers.tick(31 * DAY);
  answer = () => new Promise((r) => setTimeout(() => r({ type: 'image/svg+xml', body: SVG }), 5));
  for (let i = 0; i < 12; i += 1) icons.mark(`s${i}.example.com`);
  const kept = () => db.get('SELECT COUNT(*) AS n FROM icons').n;
  await until(() => kept() === 12);
  assert.deepEqual([asked.length, most, kept()], [15, 4, 12]);
  assert.equal(icons.mark(null), null);
  icons.mark('late.example.com'), icons.stop(), db.close();
  await soon(); // an answer that comes after the end writes nothing
});

test('the list names the icons, and they are images for someone who is logged in', async (t) => {
  const asked = [];
  const app = createApp({ customizeFile: '', database: ':memory:', deploysDir: '', password: 'demo', secret: 'secret', icons: async (domain) => (asked.push(domain), { type: 'image/svg+xml', body: Buffer.from('<svg><script>alert(1)</script></svg>') }) });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  t.after(() => (app.server.close(), app.db.close()));
  const base = `http://127.0.0.1:${app.server.address().port}`;
  const cookie = (await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"demo"}' })).headers.get('set-cookie').split(';')[0];
  const get = (path, headers = { cookie }) => fetch(base + path, { headers });
  app.db.run("INSERT INTO sites (id, name, domain, created_at) VALUES ('aaaaaaaaaaaa', 'Shop', 'shop.example.com', 1)");
  assert.equal((await (await get('/api/projects')).json()).projects[0].icon, null);
  await soon();
  const { icon } = (await (await get('/api/projects')).json()).projects[0], res = await get(`/api/icons/${icon}`);
  assert.deepEqual([asked, res.status, res.headers.get('content-type'), res.headers.get('x-content-type-options')], [['shop.example.com'], 200, 'image/svg+xml', 'nosniff']);
  assert.match(res.headers.get('content-security-policy'), /default-src 'none'.*sandbox$/);
  assert.match(res.headers.get('cache-control'), /^private/);
  assert.equal((await get(`/api/icons/${icon}`, {})).status, 401);
  assert.equal((await get(`/api/icons/${icon}`, { cookie, 'sec-fetch-site': 'cross-site' })).status, 403);
  for (const wrong of ['0'.repeat(24), 'x', '%27', 'null']) assert.equal((await get(`/api/icons/${wrong}`)).status, 404, wrong);
});

test('without a way to ask, no site is asked: a test never goes on the internet', () => {
  const db = openDb(':memory:'), icons = siteIcons(db);
  assert.equal(icons.mark('example.com'), null);
  keepIcon(db, 'example.com', { type: 'image/png', body: PNG }, 1);
  assert.match(icons.mark('example.com'), /^[a-f0-9]{24}$/);
  db.close();
});

test('a site without an icon has its letter, and its name is text', () => {
  assert.match(siteIcon({ name: ' été', icon: null }), />É<\/span>$/);
  assert.match(siteIcon({ name: '<b>', icon: null }), />&lt;<\/span>$/);
  assert.match(siteIcon({ name: null }), /><\/span>$/);
  assert.match(siteIcon({ name: 'a', icon: '"><b>' }), /src="\/api\/icons\/&quot;&gt;&lt;b&gt;"/);
});
