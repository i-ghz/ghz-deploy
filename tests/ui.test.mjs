// What a change to the dashboard forgets most often: a word, an icon, a variable of a theme.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createApp } from '../server.mjs';
import { T } from '../public/ui/words.js';
import { W } from '../lib/words.mjs';
import { icon } from '../public/ui/bricks/icon.js';
import { sectionKeys, themes } from '../lib/customize.mjs';
import { tabs } from '../public/ui/tabs/index.js';
import { state, current, currentProject } from '../public/ui/kit.js';
import { renderBlocks } from '../public/ui/bricks/layout.js';

const root = new URL('../', import.meta.url);
const read = (path) => readFileSync(new URL(path, root), 'utf8');
const under = (folder, end) => readdirSync(new URL(folder, root), { recursive: true }).map(String).filter((f) => f.endsWith(end)).map((f) => `${folder}/${f}`);

test('every word used by the dashboard and the server exists', () => {
  const missing = [];
  const look = (file, words, letter) => {
    let code = read(file);
    // const D = T.deploys: D.failed is T.deploys.failed.
    for (const [, short, group] of code.matchAll(new RegExp(`const (\\w+) = ${letter}\\.(\\w+);`, 'g'))) code = code.replace(new RegExp(`(?<![\\w.$])${short}\\.(?=\\w)`, 'g'), `${letter}.${group}.`);
    for (const [, a, b] of code.matchAll(new RegExp(`(?<![\\w.$])${letter}\\.(\\w+)(?:\\.(\\w+))?`, 'g'))) {
      const group = words[a];
      if (group === undefined || (b && typeof group === 'object' && !Array.isArray(group) && group[b] === undefined)) missing.push(`${file}: ${letter}.${a}${b ? `.${b}` : ''}`);
    }
  };
  for (const file of under('public/ui', '.js')) if (!file.endsWith('words.js')) look(file, T, 'T');
  for (const file of [...under('lib', '.mjs'), ...under('routes', '.mjs')]) if (!file.endsWith('words.mjs')) look(file, W, 'W');
  assert.deepEqual(missing, [], 'add them to public/ui/words.js or lib/words.mjs');
});

test('every section is listed, named after its file, with a label, an icon and blocks', () => {
  state.home = { server: {}, projects: [{ key: 'x', has: new Proxy({}, { get: () => true }) }] };
  state.project = 'x';
  const all = tabs().flat();
  assert.deepEqual(all.map((s) => s.key).sort(), sectionKeys(), 'public/ui/tabs/index.js lists every file of public/ui/tabs/, under its name');
  for (const s of all) {
    assert.ok(s.label, `${s.key}: no label under "tabs" in public/ui/words.js`);
    assert.ok(icon(s.key), `${s.key}: no icon in public/ui/bricks/icon.js`);
    assert.ok(s.needs, `${s.key}: say what it needs`);
    for (const b of s.blocks) assert.ok(b?.id && typeof b.view === 'function', `${s.key}: a block without id or view`);
  }
});

test('every icon that is asked for exists', () => {
  for (const file of under('public/ui', '.js')) for (const [, name] of read(file).matchAll(/\bicon(?:: |\()'(\w+)'/g)) assert.ok(icon(name), `${file}: icon ${name}`);
});

test('themes hold every variable, and styles hold no color of their own', () => {
  const styles = [...under('public/styles', '.css'), ...under('public/ui', '.js')];
  const used = new Set(styles.flatMap((file) => [...read(file).matchAll(/var\((--[\w-]+)\)/g)].map((m) => m[1])));
  used.delete('--w'); // the width of a bar, set on its element
  for (const name of themes()) {
    const theme = read(`public/themes/${name}.css`);
    const defined = new Set([...theme.matchAll(/(--[\w-]+):/g)].map((m) => m[1]));
    assert.deepEqual([...used].filter((v) => !defined.has(v)), [], `missing in public/themes/${name}.css`);
    assert.ok(theme.includes("html[data-theme='dark']"), `${name} has no dark part`);
  }
  for (const file of under('public/styles', '.css')) assert.doesNotMatch(read(file).replace(/\/\*[^]*?\*\//g, ''), /#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(/i, `${file}: use a variable of the theme`);
});

test('every section shows the demo data without a hole', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'ghza-ui-'));
  execFileSync(process.execPath, [new URL('scripts/demo.mjs', root).pathname, join(dir, 'demo.db'), join(dir, 'deploys')]);
  const app = createApp({ customizeFile: '', database: join(dir, 'demo.db'), deploysDir: join(dir, 'deploys'), password: 'demo', secret: 'secret' });
  await new Promise((r) => app.server.listen(0, '127.0.0.1', r));
  t.after(() => (app.server.close(), app.db.close(), rmSync(dir, { recursive: true })));
  const base = `http://127.0.0.1:${app.server.address().port}`;
  const cookie = (await fetch(`${base}/api/login`, { method: 'POST', body: '{"password":"demo"}' })).headers.get('set-cookie').split(';')[0];
  const get = async (path) => {
    const res = await fetch(base + path, { headers: { cookie } });
    assert.equal(res.status, 200, path);
    return res.json();
  };
  globalThis.location = { origin: base }; // the settings show the address of the dashboard
  state.sites = await get('/api/sites');
  state.home = await get('/api/projects');
  for (const { key } of state.home.projects) {
    state.project = key;
    for (const section of tabs().flat()) {
      const where = `${currentProject().name}, ${section.key}`;
      const paths = section.data(current(), 'period=30d', currentProject());
      const data = typeof paths === 'string' ? await get(paths) : Object.fromEntries(await Promise.all(Object.entries(paths).map(async ([name, path]) => [name, await get(path)])));
      const text = renderBlocks(section.blocks, data, current()).replace(/<[^>]*>/g, ' ');
      assert.ok(text.trim(), `${where}: an empty page`);
      assert.doesNotMatch(text, /undefined|NaN|\[object|\bnull\b/, where);
    }
  }
});
