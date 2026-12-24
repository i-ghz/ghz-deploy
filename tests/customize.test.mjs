// customize.json: the example, a wrong value in every field, and what reaches the page.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { DEFAULTS, accentCss, readCustomize, ownBrand, logoUrl } from '../lib/customize.mjs';
import { tabs } from '../public/ui/tabs/index.js';
import { custom } from '../public/ui/custom.js';
import { state } from '../public/ui/kit.js';

let dir;
before(() => (dir = mkdtempSync(join(tmpdir(), 'ghza-customize-'))));
after(() => rmSync(dir, { recursive: true }));

const write = (content) => {
  const file = join(dir, 'customize.json');
  writeFileSync(file, typeof content === 'string' ? content : JSON.stringify(content));
  return file;
};
/** The server started with this file: its page, and what it said. */
async function start(t, customizeFile, options = {}) {
  const said = t.mock.method(console, 'warn', () => {}).mock;
  const app = createApp({ customizeFile, database: ':memory:', password: 'pw', secret: 'secret', theme: '', ...options });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  t.after(() => app.server.close());
  const get = async (path) => (await fetch(`http://127.0.0.1:${app.server.address().port}${path}`)).text();
  const page = await get('/');
  return { page, get, said: said.calls.map((c) => c.arguments[0]), custom: JSON.parse(/id="customize">(.*?)<\/script>/.exec(page)[1]) };
}

test('without a file, and with the example as it is: the defaults, and nothing to say', async (t) => {
  assert.deepEqual(readCustomize(join(dir, 'nothing.json')), { settings: DEFAULTS, problems: [] });
  const { settings, problems } = readCustomize(new URL('../customize.example.json', import.meta.url).pathname);
  assert.deepEqual(problems, []);
  state.home = { server: {}, projects: [{ key: 'x', has: new Proxy({}, { get: () => true }) }] };
  state.project = 'x';
  const order = tabs().map((group) => group.map((s) => s.key));
  const example = settings.sections.map((group) => group.filter((key) => order.flat().includes(key)));
  assert.deepEqual(order.map((group) => group.filter((key) => example.flat().includes(key))), example, 'the example lists the sections in the order of the sidebar');
  assert.deepEqual({ ...settings, sections: null }, DEFAULTS);
  const { page, said } = await start(t, join(dir, 'nothing.json'));
  assert.match(page, /<html lang="en" data-theme="dark">[^]*<title>GHZ Deploy<\/title>/);
  assert.match(page, /<style><\/style>/);
  assert.deepEqual(said, []);
});

test('a wrong value: one line that names the field, its default, and the other fields still count', async (t) => {
  const wrong = {
    name: ['', '   ', 'x'.repeat(41), 5, null],
    logo: ['', 'ABCD', '<b>', '../secret.png', 'customize.missing.svg', '.env', 7],
    accent: ['blue', '#12345', 'red;} body{display:none', { light: '#112233' }, { light: '#112233', dark: 'x' }, 3, []],
    theme: ['nope', '../ghz', '', null],
    mode: ['auto', true],
    sections: ['overview', [], ['overview'], [['overview', 'nope']], [['overview'], ['overview']], [[5]]],
  };
  for (const [field, values] of Object.entries(wrong)) for (const value of values) {
    const { settings, problems } = readCustomize(write({ [field]: value, ...(field === 'mode' ? {} : { mode: 'light' }) }));
    assert.equal(problems.length, 1, `${field}: ${JSON.stringify(value)}`);
    assert.ok(problems[0].startsWith(`customize.json: "${field}" `), problems[0]);
    assert.deepEqual(settings[field], DEFAULTS[field]);
    if (field !== 'mode') assert.equal(settings.mode, 'light');
  }
  const { problems } = readCustomize(write({ colour: 'hunter2' }));
  assert.match(problems[0], /"colour" is not a field.*Fields: name, logo, accent, theme, mode, sections/);
  assert.doesNotMatch(problems[0], /hunter2/, 'the value of an unknown field is not repeated');

  for (const broken of ['', '{ "name": "x", }', '[]', '"x"', 'null']) {
    const { page, said } = await start(t, write(broken));
    assert.equal(said.length, 1, broken);
    assert.match(said[0], /^\[customize\] customize\.json cannot be read, so every default is used: /);
    assert.match(page, /<title>GHZ Deploy<\/title>/, 'the server starts');
    t.mock.restoreAll();
  }
});

test('the name, the logo, the accent, the theme and the sections reach the page, as data', async (t) => {
  const name = '</script><b>Ann & Bob</b>';
  writeFileSync(join(dir, 'customize.logo.svg'), '<svg xmlns="http://www.w3.org/2000/svg"/>');
  const { page, get, custom: sent, said } = await start(t, write({ name, logo: 'customize.logo.svg', accent: { light: '#112233', dark: '#ffee00' }, theme: 'mono', mode: 'light', sections: [['analytics'], ['settings']] }));
  assert.deepEqual(said, []);
  assert.doesNotMatch(page, /<b>|<\/script><b/);
  assert.equal(sent.name, name);
  assert.deepEqual(sent.sections, [['analytics'], ['settings']]);
  assert.deepEqual(Object.keys(sent), ['name', 'logo', 'sections'], 'nothing else is sent');
  assert.match(sent.logo, /^data:image\/svg\+xml;base64,/);
  assert.match(page, /data-theme="light"/);
  assert.match(page, /:root\{--accent:#112233;--on-accent:#ffffff\}html\[data-theme='dark'\]\{--accent:#ffee00;--on-accent:#000000\}/);
  assert.match(await get('/theme.css'), /Theme "mono"/);
  assert.equal(accentCss({ accent: '#112233' }).match(/#112233/g).length, 2, 'one color for both modes');
});

test('THEME= is still read, and wins', async (t) => {
  assert.match(await (await start(t, write({ theme: 'mono' }), { theme: 'ocean' })).get('/theme.css'), /Theme "ocean"/);
  t.mock.restoreAll();
  assert.match(await (await start(t, write({ theme: 'mono' }), { theme: 'nope' })).get('/theme.css'), /Theme "mono"/);
});

test('the chosen sections are the sidebar, minus the ones without data', (t) => {
  t.after(() => (custom.sections = null));
  const has = { site: true, visits: true };
  Object.assign(state, { home: { server: null, projects: [{ key: 'x', has }] }, project: 'x' });
  const keys = () => tabs().map((group) => group.map((s) => s.key));
  custom.sections = [['settings', 'analytics'], ['speed', 'server']];
  assert.deepEqual(keys(), [['settings', 'analytics']]);
  custom.sections = [['deployments']];
  assert.ok(keys().flat().includes('analytics'), 'a project with none of them still opens');
});

test('no secret has a place in the file: git ignores it and the example says so', () => {
  const read = (name) => readFileSync(new URL(`../${name}`, import.meta.url), 'utf8');
  assert.match(read('.gitignore'), /^\/customize\.\*$/m);
  assert.match(read('.gitignore'), /^!\/customize\.example\.json$/m);
  assert.match(read('customize.example.json'), /Never put a password or a key here/);
});

test('the wordmark of GHZ Deploy shows until there is a name or a logo of your own', () => {
  assert.equal(ownBrand({ ...DEFAULTS }), false);
  assert.equal(ownBrand({ ...DEFAULTS, name: 'Acme Hosting' }), true);
  assert.equal(ownBrand({ ...DEFAULTS, logo: 'AH' }), true);
  const [, image] = logoUrl({ ...DEFAULTS, name: 'Acme Hosting' }, '').split('base64,');
  assert.match(Buffer.from(image, 'base64').toString(), />AH</, 'the initials of the name');
});
