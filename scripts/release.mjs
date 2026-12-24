// Is this version ready to be released? How a release is made: CONTRIBUTING.md.
//   node scripts/release.mjs v0.1.0    the tag, package.json and CHANGELOG.md say the same, the commit is on main
//   node scripts/release.mjs notes     what changed in the version of package.json, for the release on GitHub
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HEADING = /^## (?:(Unreleased)|(\d+\.\d+\.\d+) \((\d{4}-\d{2}-\d{2})\))$/;

/** The versions of a changelog, newest first: [{ version, date, text }]. `version` is null for what is not released yet. */
export function versions(changelog) {
  const found = [];
  for (const line of changelog.split('\n')) {
    if (line.startsWith('## ')) {
      const m = HEADING.exec(line);
      if (!m) throw new Error(`CHANGELOG.md: "${line}" is neither "## Unreleased" nor "## 1.2.3 (2027-01-31)"`);
      found.push({ version: m[2] ?? null, date: m[3] ?? null, text: '' });
    } else if (found.length) {
      found.at(-1).text += `${line}\n`;
    }
  }
  return found.map((v) => ({ ...v, text: v.text.trim() }));
}

/** What stops this release, in words. Empty when nothing does. `placeholders`: the documents where OWNER/REPO is still written. */
export function problems({ tag, version, changelog, onMain, placeholders = [], today = new Date().toISOString().slice(0, 10) }) {
  const list = versions(changelog), last = list.find((v) => v.version), waiting = list.find((v) => !v.version && v.text);
  return [
    tag !== `v${version}` && `the tag is ${tag}, and package.json says ${version}: the tag should be v${version}`,
    !last && 'CHANGELOG.md has no version yet: give "Unreleased" its number and its date',
    last && last.version !== version && `the last version of CHANGELOG.md is ${last.version}, and package.json says ${version}`,
    last && !last.text && `CHANGELOG.md says nothing about ${last.version}`,
    last && last.date > today && `CHANGELOG.md dates ${last.version} from ${last.date}, which has not come yet`,
    waiting && 'CHANGELOG.md still has changes under "Unreleased": they belong to a version',
    !onMain && 'this commit is not on main',
    ...placeholders.map((file) => `${file} still says OWNER/REPO: write the address of the project`),
  ].filter(Boolean);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const root = join(dirname(fileURLToPath(import.meta.url)), '..');
  const read = (file) => readFileSync(join(root, file), 'utf8');
  const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
  const works = (...args) => {
    try {
      git(...args);
      return true;
    } catch {
      return false;
    }
  };
  const { version } = JSON.parse(read('package.json')), changelog = read('CHANGELOG.md'), [asked] = process.argv.slice(2);
  if (asked === 'notes') {
    const text = versions(changelog).find((v) => v.version === version)?.text;
    if (!text) throw new Error(`CHANGELOG.md says nothing about ${version}`);
    console.log(text);
  } else if (asked) {
    const placeholders = git('ls-files', '-z').split('\0').filter((f) => /\.(?:md|ya?ml)$/.test(f) && read(f).includes('OWNER/REPO'));
    const found = problems({ tag: asked, version, changelog, onMain: works('merge-base', '--is-ancestor', 'HEAD', 'origin/main'), placeholders });
    for (const line of found) console.log(line);
    console.log(found.length ? `${asked} is not ready.` : `${asked} is ready.`);
    process.exitCode = found.length ? 1 : 0;
  } else {
    console.log('node scripts/release.mjs v0.1.0, or node scripts/release.mjs notes');
    process.exitCode = 1;
  }
}
