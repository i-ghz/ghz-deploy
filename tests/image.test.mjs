// What goes in the Docker image of the dashboard: the files it runs on, and nothing that lies next to them.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

const ROOT = new URL('../', import.meta.url);
const lines = (name) => readFileSync(new URL(name, ROOT), 'utf8').split('\n').map((l) => l.trim()).filter((l) => l && !l.startsWith('#'));
/** As Docker reads a pattern: `*` stops at a folder but takes a name that starts with a dot, `**` crosses folders. */
const regex = (pattern) => new RegExp(`^${pattern.split('**/').map((p) => p.replace(/[.+^${}()|[\]\\]/g, '\\$&').replaceAll('*', '[^/]*')).join('(?:.*/)?')}$`);
/** Is this path given to Docker? The last line of .dockerignore that matches it, or one of its folders, decides. */
const given = (path) => {
  const parts = path.split('/'), names = parts.map((_, i) => parts.slice(0, i + 1).join('/'));
  return lines('.dockerignore').reduce((yes, line) => {
    const back = line.startsWith('!'), pattern = back ? line.slice(1) : line;
    return names.some((n) => regex(pattern).test(n)) ? back : yes;
  }, true);
};

test('the image gets what the server runs on, and no secret, database or note', () => {
  const copied = lines('Dockerfile').filter((l) => l.startsWith('COPY')).flatMap((l) => l.split(/\s+/).slice(1, -1)).map((p) => p.replace('./', ''));
  for (const path of copied) assert.ok(given(path.replaceAll('*', path.includes('json*') ? '' : 'logo')), `${path} is copied, so Docker needs it`);
  for (const folder of ['lib', 'routes', 'public', 'scripts']) {
    assert.ok(copied.includes(folder), folder);
    for (const f of readdirSync(new URL(folder, ROOT), { recursive: true })) if (!String(f).includes('.DS_Store')) assert.ok(given(`${folder}/${f}`), `${folder}/${f}`);
  }
  for (const path of ['.env', '.env.local', '.private-words', '.git/config', 'data/analytics.db', 'analytics.db', 'lib/copy.db', 'lib/copy.db-wal', 'tests/login.test.mjs', 'engine/install.sh', 'customize.json.old', 'customize.notes.txt', 'notes.txt', 'vercel-export/a/days.json']) {
    assert.ok(!given(path), path);
  }
});
