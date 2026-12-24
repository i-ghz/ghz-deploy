// Is this change good? npm run check runs everything at the same time, then says what failed and where.
//   syntax         every .js and .mjs file can be read by Node, every .json too
//   customize.json has no wrong field (when there is one)
//   private        nothing private in the files git would share (./check-public.mjs)
//   tests          tests/*.test.mjs
//   engine         the tests of engine/, when the folder is there
//   browser        tests/*.browser.mjs, when Playwright is found (installed, or PLAYWRIGHT=/path/to/playwright/index.mjs)
// CHECK_ALL=1, set on GitHub: a step that is skipped counts as failed, and a slow machine gets more time.
import { execFile } from 'node:child_process';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { CUSTOMIZE_FILE, readCustomize } from '../lib/customize.mjs';
import { checkPublic } from './check-public.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const ALL = process.env.CHECK_ALL === '1';
const LIMIT = 300_000; // they take about a minute, and several on a small or busy machine
const run = (args, program = process.execPath) => new Promise((done) => execFile(program, args, { cwd: root, timeout: LIMIT, maxBuffer: 50_000_000 }, (error, out, err) => done({ failed: !!error, late: !!error?.killed, text: `${out}\n${err}` })));

/** A result is { ok, note, where: [line, ...] }; ok is null when the step was skipped. */
async function syntax() {
  const files = readdirSync(root, { recursive: true }).map(String).filter((f) => /\.(m?js|json)$/.test(f) && !/(^|\/)(node_modules|data|\.git)\//.test(f));
  const where = [];
  const queue = files.slice();
  await Promise.all(Array.from({ length: Math.max(2, availableParallelism()) }, async () => {
    for (let file; (file = queue.pop());) {
      if (file.endsWith('.json')) {
        try {
          JSON.parse(readFileSync(join(root, file), 'utf8'));
        } catch (e) {
          where.push(`${file}  ${e.message}`);
        }
        continue;
      }
      const { failed, text } = await run(['--check', file]);
      if (failed) where.push(`${/:(\d+)\n/.exec(text)?.[1] ? `${file}:${/:(\d+)\n/.exec(text)[1]}` : file}  ${/^\w*Error: .*/m.exec(text)?.[0] ?? 'cannot be read'}`);
    }
  }));
  return { ok: !where.length, note: `${files.length} files`, where: where.sort() };
}

function customize() {
  const { problems } = readCustomize(CUSTOMIZE_FILE);
  return { ok: !problems.length, note: problems.length ? '' : 'no wrong field', where: problems };
}

function isPrivate() {
  const { files, words, found } = checkPublic(root);
  return { ok: !found.length, note: `${files} files${words == null ? ', no .private-words file' : ''}`, where: found };
}

async function tests(end) {
  const files = readdirSync(join(root, 'tests')).filter((f) => f.endsWith(end)).map((f) => `tests/${f}`);
  const { failed, late, text } = await run(['--test', '--test-reporter=spec', ...files]);
  const count = (name) => Number(new RegExp(`^ℹ ${name} (\\d+)`, 'm').exec(text)?.[1] ?? 0);
  // "test at tests/x.test.mjs:12:1", its name, then the message.
  const failing = text.split(/^✖ failing tests:$/m)[1] ?? '';
  const where = [...failing.matchAll(/^test at (\S+?):(\d+):\d+\n✖ (.*?) \([\d.]+ms\)\n([^]*?)(?=\n\ntest at |$(?![^]))/gm)].map(([, file, line, name, message]) => {
    const said = message.split('\n').map((l) => l.trim()).filter((l) => l && !/^at |^[{}[\]]*$|^(?:generatedMessage|code|actual|expected|operator|diff): /.test(l)).slice(0, 4).map((l) => l.slice(0, 200));
    return [`${file}:${line}  ${name}`, ...said.map((l) => `    ${l}`)].join('\n');
  });
  if (late) where.unshift(`stopped after ${LIMIT / 1000} seconds: a test never ends`);
  else if (failed && !where.length) where.push(text.trim().split('\n').slice(-8).join('\n'));
  return { ok: !failed, note: `${count('pass')} passed${count('fail') ? `, ${count('fail')} failed` : ''}`, where };
}

async function browser() {
  const found = await import(process.env.PLAYWRIGHT || 'playwright').then(() => true, () => false);
  return found ? tests('.browser.mjs') : { ok: null, note: 'Playwright is not installed: look at the pages yourself with npm run demo', where: [] };
}

async function engine() {
  const { failed, late, text } = await run(['engine/tests/run.py'], 'python3');
  const lines = text.trim().split('\n');
  return { ok: !failed, note: lines.at(-1), where: failed ? [...(late ? [`stopped after ${LIMIT / 1000} seconds`] : []), ...lines.filter((l) => /^(FAIL|ERROR): |^\w*(Error|Exception)\b/.test(l)).slice(0, 20), 'python3 engine/tests/run.py says more'] : [] };
}

const started = Date.now();
const steps = { syntax, 'customize.json': customize, private: isPrivate, tests: () => tests('.test.mjs'), ...(existsSync(join(root, 'engine/tests/run.py')) ? { engine } : {}), browser };
const results = await Promise.all(Object.entries(steps).map(async ([name, step]) => {
  try {
    return [name, await step()];
  } catch (e) {
    return [name, { ok: false, note: 'the check itself stopped', where: [e.stack] }];
  }
}));

for (const [name, { ok, note, where }] of results) {
  console.log(`${ok ? 'ok     ' : ok === null ? 'skipped' : 'FAILED '}  ${name.padEnd(14)}  ${note}`);
  for (const line of where) console.log(line.replace(/^/gm, '         '));
}
const bad = results.filter(([, r]) => r.ok === false || (ALL && r.ok === null)).map(([name]) => name);
console.log(`\n${bad.length ? `Not good yet: ${bad.join(', ')}.` : 'Good.'} (${Math.round((Date.now() - started) / 1000)} s)`);
process.exitCode = bad.length ? 1 : 0;
