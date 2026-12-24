// What must stay true of the repository itself: the workflow cannot be used against us, no link in the documents is dead, and the
// changelog follows the version.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { problems, versions } from '../scripts/release.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const read = (file) => readFileSync(join(ROOT, file), 'utf8');
const { version, engines } = JSON.parse(read('package.json'));

/* The workflows run the code of people we do not know. */

/** What is wrong with a workflow, in words. */
function dangers(text) {
  const lines = text.split('\n').map((l) => l.replace(/(^|\s)#(?! v\d).*$/, '$1')); // comments may name what is forbidden
  const found = [], code = lines.join('\n');
  for (const word of ['pull_request_target', 'workflow_run', 'self-hosted', 'secrets.', 'secrets[', 'github.token', ': write', 'write-all', 'inherit']) if (code.includes(word)) found.push(word);
  if (!/^permissions:\n {2}contents: read\n(?! )/m.test(code)) found.push('rights are not "contents: read" alone');
  if ((code.match(/permissions:/g) ?? []).length !== 1) found.push('a job has rights of its own');
  for (const [, action] of code.matchAll(/uses:\s*(.*)/g)) if (!/^[\w.-]+\/[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$/.test(action.trim())) found.push(`not fixed to a commit: ${action}`);
  if ((code.match(/uses: actions\/checkout@/g) ?? []).length !== (code.match(/persist-credentials: false/g) ?? []).length) found.push('a checkout keeps its token');
  for (const [, system] of code.matchAll(/runs-on:\s*(.*)/g)) if (/latest/.test(system)) found.push(`changes by itself: ${system}`);
  // What an event says (a title, the name of a branch) becomes part of the script when it is written in it.
  let script = null;
  for (const line of lines) {
    const indent = line.search(/\S/), run = /^\s*(?:- )?run:(.*)/.exec(line);
    if (run) script = line.indexOf('run:');
    else if (script != null && indent >= 0 && indent <= script) script = null;
    if (script != null && line.includes('${{')) found.push(`an expression in a script: ${line.trim()}`);
  }
  return found;
}

test('the workflows: no secret, no right to write, actions fixed to a commit, nothing of an event in a script', () => {
  const files = readdirSync(join(ROOT, '.github/workflows'));
  assert.ok(files.length);
  for (const file of files) assert.deepEqual(dangers(read(`.github/workflows/${file}`)), [], file);
});

test('each of these rules says no', () => {
  const good = read('.github/workflows/check.yml');
  const bad = {
    'pull_request_target': [/^ {2}pull_request:/m, '  pull_request_target:'],
    'secrets.': ["CHECK_ALL: '1'", 'KEY: ${{ secrets.KEY }}'],
    ': write': ['contents: read', 'contents: write'],
    'a job has rights of its own': ['    timeout-minutes: 15', '    permissions:\n      issues: read'],
    'not fixed to a commit': [/actions\/checkout@.*/, 'actions/checkout@v7'],
    'a checkout keeps its token': ['persist-credentials: false', 'fetch-depth: 1'],
    'changes by itself': ['ubuntu-24.04', 'ubuntu-latest'],
    'an expression in a script': ['npm run check', 'echo ${{ github.head_ref }}'],
  };
  for (const [what, [from, to]] of Object.entries(bad)) {
    const text = good.replace(from, () => to);
    assert.notEqual(text, good, what);
    assert.ok(dangers(text).some((d) => d.startsWith(what)), `${what}: ${JSON.stringify(dangers(text))}`);
  }
  assert.ok(dangers(good.replace('touch engine', () => 'echo "${{ github.head_ref }}" engine')).length, 'in a script of several lines too');
});

test('the check runs on the oldest Node that is allowed, and on the one of the image', () => {
  const nodes = /node: \[(.*)\]/.exec(read('.github/workflows/check.yml'))[1].match(/[\d.]+/g);
  assert.deepEqual(nodes, [`${/^>=(\d+\.\d+)$/.exec(engines.node)[1]}.0`, /^FROM node:(\d+)/m.exec(read('Dockerfile'))[1]]);
});

/* Links in the documents */

const documents = readdirSync(ROOT, { recursive: true }).map(String).filter((f) => f.endsWith('.md') && !/(^|\/)(node_modules|data|\.git)\//.test(f));
const prose = (file) => read(file).replace(/^( *)```[^]*?^\1```/gm, '');
/** The anchors GitHub gives to the headings of a page. */
function anchors(file) {
  const seen = new Map();
  return [...prose(file).matchAll(/^#{1,6} (.+)$/gm)].map(([, title]) => {
    const slug = title.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').replace(/\s/g, '-'), n = seen.get(slug) ?? 0;
    seen.set(slug, n + 1);
    return n ? `${slug}-${n}` : slug;
  });
}

test('every link to a file or a heading of the project leads somewhere', () => {
  assert.ok(documents.includes('README.md') && documents.includes(join('engine', 'README.md')));
  const dead = [];
  for (const file of documents) {
    const text = prose(file).replace(/`[^`\n]*`/g, '');
    for (const [, link] of text.matchAll(/(?:\]\(|src="|href=")([^)"\s]+)/g)) {
      if (/^[a-z]+:/i.test(link)) continue;
      const [path, anchor] = link.split('#'), target = path ? relative(ROOT, join(ROOT, dirname(file), path)) : file;
      if (target.startsWith('..') || !existsSync(join(ROOT, target))) dead.push(`${file}: ${link}`);
      else if (anchor && !anchors(target).includes(anchor)) dead.push(`${file}: ${link}, no such heading`);
    }
  }
  assert.deepEqual(dead, []);
});

/* Pictures */

/** The parts of a PNG that are not the picture: who took it, on what, when. [] when there is none. */
function besides(bytes) {
  const found = [];
  let at = 8;
  while (at + 8 <= bytes.length) {
    const type = bytes.toString('latin1', at + 4, at + 8);
    if (!['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IEND'].includes(type)) found.push(type);
    at += 12 + bytes.readUInt32BE(at);
    if (type === 'IEND') break;
  }
  return at === bytes.length ? found : [...found, 'something after its end'];
}

test('the pictures hold a picture and nothing else', () => {
  const pictures = readdirSync(join(ROOT, 'docs'), { recursive: true }).map(String).filter((f) => /\.(png|jpe?g|gif|webp)$/i.test(f));
  assert.ok(pictures.length);
  for (const file of pictures) {
    const bytes = readFileSync(join(ROOT, 'docs', file));
    assert.ok(file.endsWith('.png') && bytes.toString('latin1', 1, 4) === 'PNG', `${file}: a PNG, the format this test reads`);
    assert.deepEqual(besides(bytes), [], file);
  }
  const chunk = (type, text) => {
    const size = Buffer.alloc(4);
    size.writeUInt32BE(text.length);
    return Buffer.concat([size, Buffer.from(`${type}${text}0000`, 'latin1')]);
  };
  const start = Buffer.alloc(8), end = chunk('IEND', '');
  assert.deepEqual(besides(Buffer.concat([start, chunk('IHDR', 'x'), chunk('tEXt', 'Author Ann'), chunk('eXIf', 'x'), end])), ['tEXt', 'eXIf']);
  assert.deepEqual(besides(Buffer.concat([start, end, Buffer.from('more')])), ['something after its end']);
});

/* Commands in the documents, that a person pastes on a server */

test('the copy of the database before an update, and going back: a command that finds nothing to copy erases nothing', (t) => {
  const commands = [...read('docs/versions.md').matchAll(/ -c '([^']*\brm\b[^']*)'/g)].map((m) => m[1]);
  assert.equal(commands.length, 3, 'one copy, then going back next to the engine, and with Docker alone');
  const [copy, ...back] = commands;
  const inside = (files) => {
    const data = mkdtempSync(join(tmpdir(), 'ghza-back-'));
    t.after(() => rmSync(data, { recursive: true }));
    mkdirSync(join(data, 'before'));
    for (const [name, text] of Object.entries(files)) writeFileSync(join(data, name), text);
    return data;
  };
  const run = (command, data) => {
    const here = command.replaceAll('/data', data);
    assert.ok(!here.replaceAll(data, '').includes('/data') && /^[\w/.-]+$/.test(data), 'it only touches the folder of this test');
    return spawnSync('sh', ['-c', here], { encoding: 'utf8' });
  };
  const files = (data) => Object.fromEntries(readdirSync(data, { recursive: true, withFileTypes: true }).filter((e) => e.isFile()).map((e) => [relative(data, join(e.parentPath, e.name)), readFileSync(join(e.parentPath, e.name), 'utf8')]));
  const nothing = (command, before) => {
    const data = inside(before), done = run(command, data);
    assert.deepEqual(files(data), before, command);
    assert.ok(done.status && done.stderr, 'it says so');
  };
  nothing(copy, { 'before/analytics.db': 'old' });
  for (const command of back) nothing(command, { 'analytics.db': 'new', 'analytics.db-wal': 'new too' });

  // A journal of another moment next to a database would be read with it, and spoil it.
  const data = inside({ 'analytics.db': 'now', 'before/analytics.db': 'older', 'before/analytics.db-wal': 'older' });
  assert.equal(run(copy, data).status, 0);
  assert.deepEqual(files(data), { 'analytics.db': 'now', 'before/analytics.db': 'now' });
  for (const command of back) {
    const data = inside({ 'analytics.db': 'new', 'analytics.db-wal': 'new', 'before/analytics.db': 'old' });
    assert.equal(run(command, data).status, 0);
    assert.deepEqual(files(data), { 'analytics.db': 'old', 'before/analytics.db': 'old' });
  }
});

/* Releases */

test('the last version of the changelog is the one of package.json, and versions only go up', () => {
  const list = versions(read('CHANGELOG.md')), released = list.filter((v) => v.version);
  assert.match(version, /^\d+\.\d+\.\d+$/);
  if (released.length) assert.equal(released[0].version, version);
  assert.ok(list.slice(1).every((v) => v.version), '"Unreleased" is the first one');
  const number = (v) => v.split('.').reduce((n, part) => n * 1000 + Number(part), 0);
  for (const [i, v] of released.slice(1).entries()) assert.ok(number(v.version) < number(released[i].version) && v.date <= released[i].date, v.version);
});

test('what stops a release', () => {
  const ready = { tag: 'v1.2.0', version: '1.2.0', changelog: '# Changelog\n\n## 1.2.0 (2027-01-31)\n\n- New.\n\n## 1.1.0 (2027-01-02)\n\n- Old.\n', onMain: true, today: '2027-01-31' };
  assert.deepEqual(problems(ready), []);
  assert.deepEqual(versions(ready.changelog).map((v) => [v.version, v.date, v.text]), [['1.2.0', '2027-01-31', '- New.'], ['1.1.0', '2027-01-02', '- Old.']]);
  const stopped = (change, what) => {
    const found = problems({ ...ready, ...change });
    assert.equal(found.length, 1, JSON.stringify(found));
    assert.match(found[0], what);
  };
  stopped({ tag: 'v1.3.0' }, /should be v1\.2\.0/);
  stopped({ tag: '1.2.0' }, /should be v1\.2\.0/);
  stopped({ changelog: '# Changelog\n' }, /no version yet/);
  stopped({ changelog: ready.changelog.replace('1.2.0', '1.1.9') }, /1\.1\.9, and package\.json says 1\.2\.0/);
  stopped({ changelog: ready.changelog.replace('- New.', '') }, /says nothing about 1\.2\.0/);
  stopped({ today: '2027-01-30' }, /has not come yet/);
  stopped({ changelog: ready.changelog.replace('## 1.2.0', '## Unreleased\n\n- Later.\n\n## 1.2.0') }, /under "Unreleased"/);
  stopped({ onMain: false }, /not on main/);
  stopped({ placeholders: ['engine/README.md'] }, /^engine\/README\.md still says OWNER\/REPO/);
  assert.throws(() => versions('## v1.2.0\n'), /neither "## Unreleased" nor/);
});
